"""编排 E11-A 的 BuildChecker 历史产物交接与目标全量对照。"""
import hashlib
import json
import subprocess
import uuid

from services.echecker.echecker.core import TARGETS, build_baseline, run, save, scan


SCHEMA = "e11e12-1"
BASELINE_FILES = (
    "baseline-cache.json", "baseline-full/actual-graph.json",
    "baseline-full/declared-graph.json", "baseline-full/findings.json",
)
INCREMENTAL_FILES = (
    "incremental-report.json", "target-full/actual-graph.json",
    "target-full/declared-graph.json", "target-full/findings.json",
)


class HandoffError(ValueError):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def artifact(name, data, job_id):
    return {"uri": f"artifact://{job_id}/{name}",
            "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}


def write_stage(output, result, kind, commit, data, files):
    job_id = result["job_id"]
    name = kind + ".json"
    save(output / name, {
        "schema_version": SCHEMA, "job_id": job_id, "trace_id": result["trace_id"],
        "kind": kind, "commit": commit, "status": "SUCCEEDED", "data": data,
        "artifacts": [artifact(file, (output / file).read_bytes(), job_id) for file in files],
    })
    result["stages"].append({"name": kind, "artifact": artifact(name, (output / name).read_bytes(), job_id)})


def read_baseline(output, result):
    report_bytes = (output / "full-check.json").read_bytes()
    envelope = json.loads(report_bytes)
    if envelope.get("schema_version") != SCHEMA:
        raise HandoffError("SCHEMA_MISMATCH")
    if envelope.get("kind") != "full-check":
        raise HandoffError("ARTIFACT_TYPE_MISMATCH")
    if envelope.get("commit") != result["base_commit"]:
        raise HandoffError("STALE_REPORT")
    if envelope.get("status") != "SUCCEEDED" or envelope["data"].get("status") != "SUCCEEDED":
        raise HandoffError("UPSTREAM_FAILED")
    if any(envelope.get(key) != result[key] for key in ("job_id", "trace_id")):
        raise HandoffError("TRACE_MISMATCH")

    job_id = result["job_id"]
    stage = next(item for item in result["stages"] if item["name"] == "full-check")
    if stage["artifact"] != artifact("full-check.json", report_bytes, job_id):
        raise HandoffError("ARTIFACT_HASH_MISMATCH")
    references = {item["uri"]: item for item in envelope["artifacts"]}
    files = {name: (output / name).read_bytes() for name in BASELINE_FILES}
    for name, data in files.items():
        expected = artifact(name, data, job_id)
        if references.get(expected["uri"]) != expected:
            raise HandoffError("ARTIFACT_HASH_MISMATCH")

    baseline = json.loads(files["baseline-cache.json"])
    if baseline.get("commit") != result["base_commit"]:
        raise HandoffError("STALE_REPORT")
    if baseline.get("baseline_trace_id") != envelope["data"].get("trace_id"):
        raise HandoffError("TRACE_MISMATCH")
    return baseline


def verify_revisions(project, base_commit, target_commit):
    for revision in (base_commit, target_commit):
        command = ["git", "rev-parse", "--verify", "--end-of-options", revision + "^{commit}"]
        if run(command, project).strip() != revision:
            raise HandoffError("INVALID_COMMIT_SHA")
    if base_commit == target_commit:
        raise HandoffError("INVALID_COMMIT_RELATION")
    ancestry = subprocess.run(
        ["git", "merge-base", "--is-ancestor", base_commit, target_commit],
        cwd=project, capture_output=True, timeout=30,
    )
    if ancestry.returncode == 1:
        raise HandoffError("INVALID_COMMIT_RELATION")
    ancestry.check_returncode()


def checkout_snapshot(project, snapshot, revision):
    run(["git", "clone", "--local", "--no-hardlinks", "--no-checkout",
         str(project.resolve()), snapshot.name], snapshot.parent)
    run(["git", "checkout", "--detach", revision], snapshot)


def check_dependencies(base_project, target_project, output, result, *,
                       scan_project=None, collect=None):
    scan_project = scan if scan_project is None else scan_project
    collect = build_baseline if collect is None else collect
    baseline = collect(base_project, output / "baseline-full")
    save(output / "baseline-cache.json", baseline)
    raw = json.loads((output / "baseline-full/findings.json").read_bytes())
    write_stage(output, result, "full-check", result["base_commit"], raw, BASELINE_FILES)

    incremental = scan_project(target_project, read_baseline(output, result))
    save(output / "incremental-report.json", incremental)
    reference = collect(target_project, output / "target-full")
    if incremental["commit"] != result["target_commit"] or reference["commit"] != result["target_commit"]:
        raise HandoffError("STALE_REPORT")
    if any(incremental[key] != reference[key] for key in ("key", "actual", "declared")):
        raise HandoffError("GRAPH_MISMATCH")
    if incremental["findings"] != reference["findings"]:
        raise HandoffError("FINDINGS_MISMATCH")
    return incremental


def run_e11(project, output, base_commit, target_commit):
    request = {"mode": "e11-a", "repo": project.name, "base": base_commit, "target": target_commit}
    result = {"schema_version": SCHEMA, "job_id": "job-" + uuid.uuid4().hex,
              "trace_id": "trace-" + uuid.uuid4().hex, "status": "RUNNING", "stages": [],
              "base_commit": base_commit, "target_commit": target_commit}
    save(output / "request.json", request)
    try:
        # 从提交对象构建快照，避免源工作区的文件进入阶段产物。
        verify_revisions(project, base_commit, target_commit)
        base_project = output / "base-project"
        target_project = output / "target-project"
        checkout_snapshot(project, base_project, base_commit)
        checkout_snapshot(project, target_project, target_commit)
        incremental = check_dependencies(base_project, target_project, output, result)
        if (incremental["added"] != [["MISSING", "main.o", "extra.h"]] or incremental["resolved"]
                or incremental["reused"] or incremental["refreshed"] != list(TARGETS)):
            raise HandoffError("UNEXPECTED_TARGET_RESULT")

        write_stage(output, result, "incremental-check", target_commit, incremental, INCREMENTAL_FILES)
        result.update(status="SUCCEEDED", equal=True)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        result.update(status="FAILED", error={"code": getattr(error, "code", "EXECUTION_FAILED"),
                                             "message": str(error)})
        raise
    finally:
        save(output / "result.json", result)
