"""复用 A/B 服务，在 DRAFT 实际验证的镜像中完成 E12 检测、修复和复验。"""

import hashlib
import json
from pathlib import Path
import re
import subprocess
import uuid

from scripts.buildchecker.runtime import ROOT, docker_user_args, run_logged
from scripts.echecker.handoff import (
    HandoffError, INCREMENTAL_FILES, SCHEMA, artifact, check_dependencies,
    checkout_snapshot, verify_revisions, write_stage,
)
from scripts.e12 import fzy
from services.buildchecker.buildchecker.fullcheck import full_check
from services.draft.draft.autobuild import auto_build
from services.echecker.echecker.core import run, save, scan
from services.mdfixer.mdfixer.teaching import patch, validate


STAGE_STATE = "stage-state.json"
PROFILE = {"project_subdir": ".", "expected_output": "1",
           "changed_header": "#define VALUE 2\n", "changed_output": "2"}


def load(path):
    return json.loads(path.read_bytes())


def profile_for(request):
    kind = request.get("project_kind", "sample")
    if kind not in ("sample", "fzy"):
        raise HandoffError("INVALID_PROJECT_PROFILE")
    defaults = PROFILE if kind == "sample" else {
        "project_subdir": "fixtures/e3/echecker/project", "expected_output": "apple",
    }
    profile = {field: request.get(field, default) for field, default in defaults.items()}
    if not all(isinstance(value, str) and value for value in profile.values()):
        raise HandoffError("INVALID_PROJECT_PROFILE")
    if kind == "sample" and profile["expected_output"] == profile["changed_output"]:
        raise HandoffError("INVALID_PROJECT_PROFILE")
    subdir = Path(profile["project_subdir"])
    if subdir.is_absolute() or ".." in subdir.parts:
        raise HandoffError("INVALID_PROJECT_PROFILE")
    profile["project_subdir"] = subdir.as_posix()
    profile["project_kind"] = kind
    return profile


def input_path(request, field, inputs=None):
    value = request.get(field)
    if not isinstance(value, str) or not value:
        raise HandoffError("INVALID_REQUEST")
    path = (ROOT / value).resolve()
    if inputs is not None and not path.is_relative_to(inputs):
        raise HandoffError("INPUT_OUTSIDE_ROOT")
    return path


def validate_request(request, inputs=None):
    if not isinstance(request, dict) or request.get("mode") != "e12":
        raise HandoffError("INVALID_REQUEST")
    for field in ("base", "target"):
        sha = request.get(field)
        if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{40}", sha):
            raise HandoffError("INVALID_COMMIT_SHA")
    timeout = request.get("build_timeout", 600)
    if type(timeout) is not int or timeout <= 0:
        raise HandoffError("INVALID_BUILD_TIMEOUT")
    repo = input_path(request, "repo", inputs)
    candidate = input_path(request, "candidate", inputs)
    if not repo.is_dir() or not candidate.is_file():
        raise HandoffError("INVALID_REQUEST")
    return repo, candidate, profile_for(request)


def project_at(snapshot, profile):
    project = (snapshot / profile["project_subdir"]).resolve()
    if not project.is_relative_to(snapshot.resolve()) or not project.is_dir():
        raise HandoffError("UNSUPPORTED_PROJECT")
    if profile["project_kind"] == "fzy":
        if not all((project / name).is_file() for name in ("Makefile", fzy.SOURCE, "src/config.def.h")):
            raise HandoffError("UNSUPPORTED_PROJECT")
        return project
    required = {"main.c", "helper.c", "config.h", "Makefile"}
    if ({path.name for path in project.glob("*.c")} != {"main.c", "helper.c"}
            or any(not (project / name).is_file() for name in required)):
        raise HandoffError("UNSUPPORTED_PROJECT")
    return project


def read_stage(source, result, kind, commit):
    name = kind + ".json"
    entry = next((item for item in result["stages"] if item["name"] == kind), None)
    if entry is None:
        raise HandoffError("ARTIFACT_TYPE_MISMATCH")
    contents = (source / name).read_bytes()
    if entry["artifact"] != artifact(name, contents, result["job_id"]):
        raise HandoffError("ARTIFACT_HASH_MISMATCH")
    envelope = json.loads(contents)
    if envelope.get("schema_version") != SCHEMA:
        raise HandoffError("SCHEMA_MISMATCH")
    if envelope.get("kind") != kind:
        raise HandoffError("ARTIFACT_TYPE_MISMATCH")
    if envelope.get("commit") != commit:
        raise HandoffError("STALE_REPORT")
    if envelope.get("status") != "SUCCEEDED":
        raise HandoffError("UPSTREAM_FAILED")
    if any(envelope.get(key) != result[key] for key in ("job_id", "trace_id")):
        raise HandoffError("TRACE_MISMATCH")
    return envelope["data"], contents, entry["artifact"]


def image_from(draft):
    if draft.get("status") != "SUCCEEDED":
        raise HandoffError("DRAFT_FAILED")
    attempts = draft.get("attempts", [])
    image_id = attempts[-1].get("image_id") if attempts else None
    if not isinstance(image_id, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", image_id):
        raise HandoffError("INVALID_IMAGE_ID")
    return image_id


def receive_report(source, upstream, result):
    if upstream.get("schema_version") != SCHEMA:
        raise HandoffError("SCHEMA_MISMATCH")
    if any(upstream.get(field) != result[field] for field in ("base_commit", "target_commit", "profile")):
        raise HandoffError("STALE_REPORT")
    if upstream.get("toolchain_commit") != result["toolchain_commit"]:
        raise HandoffError("TOOLCHAIN_VERSION_MISMATCH")
    target = result["target_commit"]
    draft, _, _ = read_stage(source, upstream, "draft", target)
    image_id = image_from(draft)
    report, contents, reference = read_stage(source, upstream, "incremental-check", target)
    if report.get("commit") != target:
        raise HandoffError("STALE_REPORT")
    if report.get("image_id") != image_id:
        raise HandoffError("IMAGE_MISMATCH")
    return contents, reference, image_id


def repair(out, target, result):
    from scripts.mdfixer.e11_pipeline import finding_set, workspace_digest

    contents = (out / "repair-input.json").read_bytes()
    if hashlib.sha256(contents).hexdigest() != result["input_report"]["sha256"]:
        raise HandoffError("ARTIFACT_HASH_MISMATCH")
    report = json.loads(contents)["data"]
    profile = result["profile"]
    is_fzy = profile["project_kind"] == "fzy"
    scan_project = fzy.scan if is_fzy else scan
    collect = fzy.collect if is_fzy else full_check
    if finding_set(report) != finding_set(scan_project(target)):
        raise HandoffError("FINDINGS_MISMATCH")
    diff, edits = patch(target, report)
    if not diff:
        raise HandoffError("NO_MISSING_DEPENDENCY")
    patch_file = out / "candidate.patch"
    patch_file.write_text(diff, encoding="utf-8", newline="")
    patch_sha = hashlib.sha256(patch_file.read_bytes()).hexdigest()
    save(out / "repair-plan.json", edits)
    commit = result["target_commit"]
    image = result["image_id"]
    write_stage(out, result, "repair", commit,
                {"edits": edits, "input_report": result["input_report"], "image_id": image,
                 "patch_sha256": patch_sha},
                ("candidate.patch", "repair-plan.json", "repair-input.json"))

    def recheck(path):
        checked = collect(path, out / "validation-full")
        if checked["status"] != "SUCCEEDED":
            raise HandoffError("RECHECK_FAILED")
        return checked

    options = {"verify": fzy.verify_repair} if is_fzy else {
        key: profile[key] for key in ("expected_output", "changed_header", "changed_output")
    }
    verdict = validate(target, patch_file, out / "validation", recheck, **options)
    if not verdict["accepted"]:
        raise HandoffError("REPAIR_REJECTED")
    final = collect(target, out / "final-full")
    if final["status"] != "SUCCEEDED" or any(item["type"] == "MISSING" for item in final["findings"]):
        raise HandoffError("RECHECK_FAILED")
    files = ["validation/validation.json", "final-full/findings.json"]
    if is_fzy:
        files.extend(f"validation/{name}.log" for name in ("test", "functional", "incremental", "version"))
    write_stage(out, result, "recheck", commit, {
        "validation": verdict, "findings": final["findings"], "image_id": image,
        "patch_sha256": patch_sha, "workspace_digest": workspace_digest(target),
        "patched_makefile_sha256": hashlib.sha256((target / "Makefile").read_bytes()).hexdigest(),
    }, files)


def failure(result, error):
    timeout = isinstance(error, (TimeoutError, subprocess.TimeoutExpired))
    result.update(status="TIMED_OUT" if timeout else "FAILED",
                  error={"code": getattr(error, "code", "EXECUTION_FAILED"), "message": str(error)})


def worker(phase, out):
    result = load(out / STAGE_STATE)
    try:
        profile = result["profile"]
        target = project_at(out / "target-project", profile)
        if phase == "detect":
            base = project_at(out / "base-project", profile)
            detector = {"scan_project": fzy.scan, "collect": fzy.baseline} if profile["project_kind"] == "fzy" else {}
            report = check_dependencies(base, target, out, result, **detector)
            report["image_id"] = result["image_id"]
            write_stage(out, result, "incremental-check", result["target_commit"], report, INCREMENTAL_FILES)
        else:
            repair(out, target, result)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        failure(result, error)
    save(out / STAGE_STATE, result)
    return 1 if result["status"] in ("FAILED", "TIMED_OUT") else 0


def in_image(phase, out, result):
    save(out / STAGE_STATE, result)
    logs = out / ("docker-" + phase)
    command = [
        "docker", "run", "--rm", "--network", "none", "--cap-add", "SYS_PTRACE",
        *docker_user_args(), "--env", "PYTHONDONTWRITEBYTECODE=1",
        "--volume", f"{ROOT}:/repo:ro", "--volume", f"{out}:/e12",
        "--workdir", "/repo", "--cidfile", str(logs / "container-id.txt"),
        "--entrypoint", "python3", result["image_id"],
        "-m", "scripts.e12.lab", "worker", phase, "--out", "/e12",
    ]
    code = run_logged(command, logs, timeout=480)
    result.update(load(out / STAGE_STATE))
    if code == 124:
        raise TimeoutError("检测或复验容器超时")
    if code and result["status"] == "RUNNING":
        raise HandoffError("STAGE_CONTAINER_FAILED")


def published_artifacts(out, result):
    references = {}
    for stage in result["stages"]:
        reference = stage["artifact"]
        name = reference["uri"].removeprefix(f"artifact://{result['job_id']}/")
        references[name] = reference
        for item in load(out / name)["artifacts"]:
            references[item["uri"]] = item
    for path in sorted(out.glob("docker-*/command.json")):
        name = path.relative_to(out).as_posix()
        references[name] = artifact(name, path.read_bytes(), result["job_id"])
    return list(references.values())


def execute(request, out, action="run", handoff=None, job_id=None, inputs=None):
    out = out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    result = {"schema_version": SCHEMA, "mode": "e12", "action": action,
              "job_id": job_id or "job-" + uuid.uuid4().hex, "trace_id": "trace-" + uuid.uuid4().hex,
              "status": "RUNNING", "stages": []}
    save(out / "request.json", request)
    try:
        repo, candidate, profile = validate_request(request, inputs)
        base, target = request["base"], request["target"]
        result.update(base_commit=base, target_commit=target, profile=profile)
        result["toolchain_commit"] = run(["git", "rev-parse", "HEAD"], ROOT).strip()
        result["toolchain_dirty"] = bool(run(["git", "status", "--porcelain=v1"], ROOT).strip())
        verify_revisions(repo, base, target)
        target_snapshot = out / "target-project"
        checkout_snapshot(repo, target_snapshot, target)
        if action == "consume":
            upstream = load(handoff / "result.json")
            if upstream.get("status") != "SUCCEEDED" or upstream.get("action") not in ("produce", "run"):
                raise HandoffError("UPSTREAM_FAILED")
            contents, reference, image = receive_report(handoff, upstream, result)
            result.update(image_id=image, input_report=reference)
            (out / "repair-input.json").write_bytes(contents)
        else:
            checkout_snapshot(repo, out / "base-project", base)
            project_at(out / "base-project", profile)
            target_dir = project_at(target_snapshot, profile)
            build_options = {}
            if profile["project_kind"] == "fzy":
                build_options["broken_dockerfile"] = ROOT / "fixtures/e12/fzy/Dockerfile.broken"
            draft = auto_build(target_dir, candidate, out / "draft-build", profile["expected_output"],
                               timeout=request.get("build_timeout", 600), **build_options)
            if draft.get("status") == "TIMED_OUT":
                raise TimeoutError(draft.get("error", "DRAFT 构建超时"))
            result["image_id"] = image_from(draft)
            write_stage(out, result, "draft", target, draft, ("draft-build/result.json",))
            in_image("detect", out, result)
            if action == "run" and result["status"] == "RUNNING":
                contents, reference, _ = receive_report(out, result, result)
                result["input_report"] = reference
                (out / "repair-input.json").write_bytes(contents)
        if action != "produce" and result["status"] == "RUNNING":
            in_image("repair", out, result)
        if result["status"] == "RUNNING":
            result["status"] = "SUCCEEDED"
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        failure(result, error)
    result["artifacts"] = published_artifacts(out, result)
    manifest = out / "result.tmp"
    save(manifest, result)
    manifest.replace(out / "result.json")
    return result
