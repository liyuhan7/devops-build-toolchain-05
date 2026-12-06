"""在共享任务目录中运行 05 组 E14 的五个阶段。"""

import hashlib
import json

from scripts.e12 import fzy, pipeline
from scripts.echecker.handoff import (
    BASELINE_FILES, INCREMENTAL_FILES, HandoffError, artifact, read_baseline, write_stage,
)
from scripts.mdfixer.e11_pipeline import finding_set, workspace_digest
from services.buildchecker.buildchecker.fullcheck import full_check
from services.draft.draft.autobuild import auto_build
from services.echecker.echecker.core import build_baseline, scan
from services.mdfixer.mdfixer.teaching import patch, validate


STAGES = {
    "draft": "draft",
    "full-check": "buildchecker",
    "incremental-check": "echecker",
    "repair": "mdfixer",
    "recheck": "buildchecker",
}
STATE = "stage-state.json"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def run_stage(name, out, state):
    profile = state["profile"]
    base_sha, target_sha = state["base_commit"], state["target_commit"]
    target = pipeline.project_at(out / "target-project", profile)
    is_fzy = profile["project_kind"] == "fzy"
    collect = fzy.collect if is_fzy else full_check
    baseline_for = fzy.baseline if is_fzy else build_baseline
    scan_project = fzy.scan if is_fzy else scan

    if name == "draft":
        extra = {"broken_dockerfile": pipeline.ROOT / "fixtures/e12/fzy/Dockerfile.broken"} if is_fzy else {}
        report = auto_build(target, out / "candidate.Dockerfile", out / "draft-build",
                            profile["expected_output"], timeout=state["build_timeout"], **extra)
        if report["status"] == "TIMED_OUT":
            raise TimeoutError(report.get("error", "DRAFT 构建超时"))
        state["image_id"] = pipeline.image_from(report)
        write_stage(out, state, name, target_sha, report, ("draft-build/result.json",))
        return

    if name == "full-check":
        base = pipeline.project_at(out / "base-project", profile)
        baseline = baseline_for(base, out / "baseline-full")
        pipeline.save(out / "baseline-cache.json", baseline)
        report = pipeline.load(out / "baseline-full/findings.json")
        reference = baseline_for(target, out / "target-full")
        reference_path = out / "target-reference.json"
        pipeline.save(reference_path, reference)
        state["target_reference"] = artifact(reference_path.name, reference_path.read_bytes(), state["job_id"])
        write_stage(out, state, name, base_sha, report, (*BASELINE_FILES, "target-reference.json"))
        return

    if name == "incremental-check":
        report = scan_project(target, read_baseline(out, state))
        # 全量基准由 BuildChecker 容器写入。EChecker 只消费基准和计算增量。
        reference_path = out / "target-reference.json"
        contents = reference_path.read_bytes()
        if state["target_reference"] != artifact(reference_path.name, contents, state["job_id"]):
            raise HandoffError("ARTIFACT_HASH_MISMATCH")
        reference = json.loads(contents)
        if report["commit"] != target_sha or reference["commit"] != target_sha:
            raise HandoffError("STALE_REPORT")
        if any(report[key] != reference[key] for key in ("key", "actual", "declared")):
            raise HandoffError("GRAPH_MISMATCH")
        if report["findings"] != reference["findings"]:
            raise HandoffError("FINDINGS_MISMATCH")
        report["image_id"] = state["image_id"]
        pipeline.save(out / "incremental-report.json", report)
        write_stage(out, state, name, target_sha, report, (*INCREMENTAL_FILES, "target-reference.json"))
        return

    if name == "repair":
        report, contents, source = pipeline.read_stage(out, state, "incremental-check", target_sha)
        if report["commit"] != target_sha:
            raise HandoffError("STALE_REPORT")
        if report["image_id"] != state["image_id"]:
            raise HandoffError("IMAGE_MISMATCH")
        state["input_report"] = source
        (out / "repair-input.json").write_bytes(contents)
        if finding_set(report) != finding_set(scan_project(target)):
            raise HandoffError("FINDINGS_MISMATCH")
        diff, edits = patch(target, report)
        if not diff:
            raise HandoffError("NO_MISSING_DEPENDENCY")
        candidate = out / "candidate.patch"
        candidate.write_text(diff, encoding="utf-8", newline="")
        pipeline.save(out / "repair-plan.json", edits)
        options = {"verify": fzy.verify_repair} if is_fzy else {
            key: profile[key] for key in ("expected_output", "changed_header", "changed_output")
        }
        verdict = validate(target, candidate, out / "validation",
                           lambda path: collect(path, out / "validation-full"), **options)
        if not verdict["accepted"]:
            raise HandoffError("REPAIR_REJECTED")
        write_stage(out, state, name, target_sha, {
            "edits": edits, "input_report": source, "image_id": state["image_id"],
            "patch_sha256": digest(candidate), "workspace_digest": workspace_digest(target),
        }, ("candidate.patch", "repair-plan.json", "repair-input.json", "validation/validation.json"))
        return

    repair, _, _ = pipeline.read_stage(out, state, "repair", target_sha)
    candidate = out / "candidate.patch"
    if repair["patch_sha256"] != digest(candidate) or repair["workspace_digest"] != workspace_digest(target):
        raise HandoffError("ARTIFACT_HASH_MISMATCH")
    final = collect(target, out / "final-full")
    if final["status"] != "SUCCEEDED" or any(item["type"] == "MISSING" for item in final["findings"]):
        raise HandoffError("RECHECK_FAILED")
    write_stage(out, state, name, target_sha, {
        "validation": pipeline.load(out / "validation/validation.json"),
        "findings": final["findings"], "image_id": state["image_id"],
        "patch_sha256": repair["patch_sha256"], "workspace_digest": repair["workspace_digest"],
    }, ("final-full/findings.json", "validation/validation.json"))
