"""E11-B 教学流程：DRAFT 构建、固定 MD 输入、MDFixer 修复与复检。"""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import uuid


ROOT = Path(__file__).resolve().parents[2]
for service in ("draft", "mdfixer", "buildchecker"):
    sys.path.insert(0, str(ROOT / "services" / service))

from draft.autobuild import auto_build
from mdfixer.teaching import patch
from scripts.mdfixer.scenarios import scan, validate
from buildchecker.fullcheck import full_check


class Failure(ValueError):
    def __init__(self, code, message):
        self.code = code
        super().__init__(f"{code}: {message}")


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def artifact(path, out, job_id):
    return {
        "uri": f"artifact://{job_id}/{path.relative_to(out).as_posix()}",
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "bytes": path.stat().st_size,
    }


def read_artifact(path, expected_sha256):
    payload = path.read_bytes()
    if hashlib.sha256(payload).hexdigest() != expected_sha256:
        raise Failure("ARTIFACT_HASH_MISMATCH", str(path))
    return json.loads(payload)


def check_fixed_report(report, target_sha):
    if not isinstance(report, dict) or not isinstance(report.get("data"), dict):
        raise Failure("SCHEMA_MISMATCH", "固定报告必须是对象")
    if report.get("schema_version") != "e11e12-1" or report.get("kind") != "fixed-md":
        raise Failure("SCHEMA_MISMATCH", "需要 e11e12-1 fixed-md 报告")
    if report.get("commit") != target_sha or report.get("data", {}).get("commit") != target_sha:
        raise Failure("STALE_REPORT", "固定报告与目标提交不一致")
    if report.get("status") != "SUCCEEDED":
        raise Failure("UPSTREAM_FAILED", "固定报告未成功")
    findings = report["data"].get("findings", [])
    if not isinstance(findings, list) or not all(
        isinstance(f, dict) and all(isinstance(f.get(k), str) for k in ("type", "target", "dependency"))
        for f in findings
    ):
        raise Failure("SCHEMA_MISMATCH", "Finding 结构无效")
    if not any(f.get("type") == "MISSING" for f in findings):
        raise Failure("NO_MISSING_DEPENDENCY", "固定报告没有可修复的 MD")
    return report["data"]


def git(argv, cwd, log):
    result = subprocess.run(["git", *argv], cwd=cwd, text=True, capture_output=True, timeout=120)
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text(result.stdout + result.stderr, encoding="utf-8")
    if result.returncode:
        raise Failure("GIT_FAILED", f"查看 {log.name}")
    return result.stdout.strip()


def snapshot(repo, revision, dest, logs):
    sha = git(["rev-parse", "--verify", revision + "^{commit}"], repo, logs / f"{dest.name}-resolve.log")
    git(["clone", "--no-hardlinks", "--no-checkout", str(repo), str(dest)], repo, logs / f"{dest.name}-clone.log")
    git(["checkout", "--detach", sha], dest, logs / f"{dest.name}-checkout.log")
    if {p.name for p in dest.glob("*.c")} != {"main.c", "helper.c"} or not (dest / "config.h").is_file():
        raise Failure("UNSUPPORTED_PROJECT", "需要 main.c、helper.c、config.h 和显式 Make 规则")
    return sha


def check_request(request):
    if not isinstance(request, dict) or request.get("mode") != "e11-b":
        raise Failure("INVALID_REQUEST", "只接受 e11-b 对象请求")
    for field in ("repo", "candidate", "fixed_report"):
        if not isinstance(request.get(field), str) or not request[field]:
            raise Failure("INVALID_REQUEST", f"{field} 必须是非空路径")
    for field in ("base", "target"):
        if not isinstance(request.get(field), str) or not re.fullmatch(r"[a-f0-9]{40}", request[field]):
            raise Failure("INVALID_REQUEST", f"{field} 必须是完整提交 SHA")
    digest = request.get("fixed_report_sha256")
    if not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest):
        raise Failure("INVALID_REQUEST", "固定报告 SHA256 无效")
    timeout = request.get("build_timeout", 600)
    if type(timeout) is not int or timeout <= 0:
        raise Failure("INVALID_REQUEST", "build_timeout 必须是正整数")
    if not isinstance(request.get("expected_output", "1"), str):
        raise Failure("INVALID_REQUEST", "expected_output 必须是字符串")


def finding_set(report):
    return {(f["type"], f["target"], f["dependency"]) for f in report["findings"]}


def workspace_digest(project):
    paths = subprocess.check_output(["git", "ls-files", "-z"], cwd=project).split(b"\0")
    digest = hashlib.sha256()
    for raw in paths:
        if raw:
            digest.update(raw + b"\0")
            digest.update((project / raw.decode()).read_bytes())
    return digest.hexdigest()


def execute(request, out):
    if out.exists() and any(out.iterdir()):
        raise Failure("OUTPUT_EXISTS", "请使用新的证据目录")
    out.mkdir(parents=True, exist_ok=True)
    job_id, trace_id = "job-" + uuid.uuid4().hex, "trace-" + uuid.uuid4().hex
    result = {"schema_version": "e11e12-1", "mode": "e11-b", "job_id": job_id,
              "trace_id": trace_id, "status": "RUNNING", "stages": []}
    save(out / "request.json", request)

    def stage(name, commit, data, files):
        envelope = {"schema_version": "e11e12-1", "kind": name, "job_id": job_id,
                    "trace_id": trace_id, "commit": commit, "status": "SUCCEEDED",
                    "data": data, "artifacts": [artifact(p, out, job_id) for p in files]}
        path = out / f"{name}.json"
        save(path, envelope)
        result["stages"].append({"name": name, "artifact": artifact(path, out, job_id)})
        return envelope

    try:
        check_request(request)
        repo = (ROOT / request["repo"]).resolve()
        candidate = (ROOT / request["candidate"]).resolve()
        fixed = (ROOT / request["fixed_report"]).resolve()
        if not repo.is_dir() or not candidate.is_file() or not fixed.is_file():
            raise Failure("INVALID_REQUEST", "项目、候选或固定报告不存在")
        digest = request["fixed_report_sha256"]
        base_sha = snapshot(repo, request["base"], out / "base-project", out / "logs")
        target = out / "target-project"
        target_sha = snapshot(repo, request["target"], target, out / "logs")
        result.update(base_commit=base_sha, target_commit=target_sha)
        fixed_data = check_fixed_report(read_artifact(fixed, digest), target_sha)
        if finding_set(fixed_data) != finding_set(scan(target)):
            raise Failure("FINDINGS_MISMATCH", "固定报告与目标快照的 Finding 不一致")
        (out / "fixed-md-input.json").write_bytes(fixed.read_bytes())

        draft = auto_build(target, candidate, out / "draft-build",
                           request.get("expected_output", "1"), timeout=request.get("build_timeout", 600))
        if draft["status"] != "SUCCEEDED":
            raise Failure("DRAFT_FAILED", draft.get("error", "查看 draft-build 日志"))
        stage("draft", target_sha, draft, [out / "draft-build/result.json"])
        stage("fixed-md", target_sha, fixed_data, [out / "fixed-md-input.json"])
        fixed_stage_path = out / "fixed-md.json"
        source = read_artifact(fixed_stage_path, result["stages"][-1]["artifact"]["sha256"])
        report = check_fixed_report(source, target_sha)

        diff, edits = patch(target, report)
        if not diff:
            raise Failure("NO_MISSING_DEPENDENCY", "未产生 MD 补丁")
        patch_path = out / "candidate.patch"
        patch_path.write_text(diff, encoding="utf-8")
        patch_sha = hashlib.sha256(patch_path.read_bytes()).hexdigest()
        save(out / "repair-plan.json", edits)
        stage("repair", target_sha, {"edits": edits, "patch_sha256": patch_sha,
                                     "input_report": artifact(fixed_stage_path, out, job_id)},
              [patch_path, out / "repair-plan.json"])

        verdict = validate(target, patch_path, out / "validation")
        if not verdict["accepted"]:
            raise Failure("REPAIR_REJECTED", str(verdict.get("error") or verdict["checks"]))
        checked = full_check(target, out / "final-full")
        if checked.get("status") != "SUCCEEDED" or any(f["type"] == "MISSING" for f in checked["findings"]):
            raise Failure("RECHECK_FAILED", "BuildChecker 全量重检仍有 MD 或执行失败")
        stage("recheck", target_sha, {"validation": verdict, "findings": checked["findings"],
                                      "patch_sha256": patch_sha, "workspace_digest": workspace_digest(target),
                                      "patched_makefile_sha256": hashlib.sha256((target / "Makefile").read_bytes()).hexdigest()},
              [out / "validation/validation.json", out / "final-full/findings.json"])
        result["status"] = "SUCCEEDED"
    except (Failure, ValueError, OSError, KeyError, subprocess.TimeoutExpired) as exc:
        result.update(status="TIMED_OUT" if isinstance(exc, subprocess.TimeoutExpired) else "FAILED",
                      error={"code": getattr(exc, "code", "EXECUTION_FAILED"), "message": str(exc)})
    result["artifacts"] = [artifact(p, out, job_id) for p in sorted(out.rglob("*"))
                           if p.is_file() and ".git" not in p.parts and not p.is_symlink()]
    save(out / "result.json", result)
    return result


def main():
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--request", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    request = json.loads(args.request.read_text(encoding="utf-8"))
    result = execute(request, args.out.resolve())
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["status"] == "SUCCEEDED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
