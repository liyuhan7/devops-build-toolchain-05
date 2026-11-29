"""241250029 E11 个人扩展：更换目标提交为仅函数体变化，并记录旧报告拒绝。"""
import argparse
import json
from pathlib import Path
import uuid

from scripts.echecker import handoff
from scripts.echecker.scenarios import commit, fixture
from services.echecker.echecker.core import build_baseline, run, save, scan


SCHEMA = handoff.SCHEMA
CHANGE = ("helper.c", "return 0;", "return 0+0;")


def stale_check(output, result):
    """用阶段报告副本制造过期版本，确认消费端拒绝而不是静默复用。"""
    path = output / "full-check.json"
    original = path.read_bytes()
    envelope = json.loads(original)
    envelope["commit"] = "0" * 40
    save(path, envelope)
    try:
        handoff.read_baseline(output, result)
        raise AssertionError("过期报告未被拒绝")
    except handoff.HandoffError as error:
        record = {"case": "stale-report-on-personal-target", "expected": "STALE_REPORT",
                  "actual": error.code, "message": str(error)}
    finally:
        path.write_bytes(original)
    save(output / "rejected.json", record)
    assert record["actual"] == record["expected"], "拒绝原因与预期不符"
    return record


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    output = args.out
    if output.exists():
        raise ValueError("请使用新的输出目录")
    output.mkdir(parents=True)

    project = output / "project"
    fixture(project)
    base_commit = run(["git", "rev-parse", "HEAD"], project).strip()

    baseline = build_baseline(project, output / "baseline-full")
    save(output / "baseline-cache.json", baseline)

    name, before, after = CHANGE
    path = project / name
    original = path.read_text(encoding="utf-8")
    updated = original.replace(before, after, 1)
    assert updated != original, "样例缺少预期的修改位置"
    path.write_text(updated, encoding="utf-8")
    target_commit = commit(project, "helper body only")

    request = {"mode": "e11-personal", "repo": project.name, "base": base_commit,
               "target": target_commit, "change": {"file": name, "before": before, "after": after}}
    save(output / "request.json", request)
    # 先写独立预期：仅函数体变化不改变预处理指令、配方、编译选项和编译器，
    # 因此缓存键保持一致，两个目标都复用，发现集合与 C0 相同。
    save(output / "expectations.json", {
        "reused": ["main.o", "helper.o"], "refreshed": [],
        "added": [], "resolved": [],
        "actual": baseline["actual"], "declared": baseline["declared"],
        "findings": baseline["findings"],
        "reason": "函数体不在缓存键的预处理指令集合内，依赖图应完全复用",
    })

    result = {"schema_version": SCHEMA, "job_id": "job-" + uuid.uuid4().hex,
              "trace_id": "trace-" + uuid.uuid4().hex, "status": "RUNNING", "stages": [],
              "base_commit": base_commit, "target_commit": target_commit}
    raw = json.loads((output / "baseline-full/findings.json").read_bytes())
    handoff.write_stage(output, result, "full-check", base_commit, raw, handoff.BASELINE_FILES)

    incremental = scan(project, handoff.read_baseline(output, result))
    save(output / "incremental-report.json", incremental)
    reference = build_baseline(project, output / "target-full")

    assert incremental["commit"] == target_commit == reference["commit"], "目标提交不一致"
    assert incremental["key"] == reference["key"] == baseline["key"], "缓存键不应变化"
    assert incremental["reused"] == ["main.o", "helper.o"] and incremental["refreshed"] == []
    assert incremental["added"] == [] and incremental["resolved"] == []
    for field in ("actual", "declared", "findings"):
        assert incremental[field] == reference[field] == baseline[field], f"{field} 与预期不符"

    handoff.write_stage(output, result, "incremental-check", target_commit, incremental, (
        "incremental-report.json", "target-full/actual-graph.json",
        "target-full/declared-graph.json", "target-full/findings.json",
    ))
    result.update(status="SUCCEEDED", equal=True)
    save(output / "result.json", result)
    stale_check(output, result)

    save(output / "gate.json", {"stage": "e11-personal", "track": "A", "passed": True,
                                "reused": incremental["reused"], "refreshed": incremental["refreshed"]})
    (output / "sample-history.txt").write_text(
        run(["git", "log", "--reverse", "--format=%H %s"], project), encoding="utf-8")
    run(["git", "bundle", "create", str((output / "sample-history.bundle").resolve()), "--all"], project)
    print("E11 个人场景通过：仅函数体变化复用两个目标，旧报告返回 STALE_REPORT")


if __name__ == "__main__":
    raise SystemExit(main())
