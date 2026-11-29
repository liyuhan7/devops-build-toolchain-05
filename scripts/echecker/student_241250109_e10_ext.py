"""孙鲲华 241250109 E10 个人扩展：删除 config.h 包含后的五次增量/全量对照。

公共矩阵覆盖 main.c 新增 include；本场景删除 main.c 对 config.h 的包含，
验证实际图减少一条边、MD config.h 被解决、缓存键失效后两目标刷新。
"""
import argparse
import csv
from pathlib import Path
from statistics import median

from scripts.echecker.scenarios import commit, fixture
from services.echecker.echecker.core import TARGETS, save, scan


CASE = "remove-include"
CHANGE = ("main.c", '#include "config.h"\n', '')
# 先于运行写出的独立预期：声明图未变，删除实际图上的 config.h 后 MD 被解决。
EXPECTED_ACTUAL = {"main.o": ["main.c"], "helper.o": ["helper.c"]}
EXPECTED_DECLARED = {"main.o": ["main.c", "unused.h"], "helper.o": ["helper.c"]}
EXPECTED_FINDINGS = [{"type": "REDUNDANT", "target": "main.o", "dependency": "unused.h"}]
FIELDS = ("commit", "key", "actual", "declared", "findings")


def identity(findings):
    return {(item["type"], item["target"], item["dependency"]) for item in findings}


def write_expectations(output):
    save(output / "expectations.json", {
        "case": CASE,
        "change": {"file": CHANGE[0], "before": CHANGE[1], "after": CHANGE[2]},
        "actual": EXPECTED_ACTUAL,
        "declared": EXPECTED_DECLARED,
        "findings": EXPECTED_FINDINGS,
        "reused": [],
        "refreshed": list(TARGETS),
        "added": [],
        "resolved": [["MISSING", "main.o", "config.h"]],
        "reason": "main.c 的预处理指令变化使缓存键失效；声明图未变，实际图少了 config.h",
    })


def verify(report, case, repeat):
    """逐字段核对独立预期，任一偏差立即失败并保留已有证据。"""
    assert report["actual"] == EXPECTED_ACTUAL, f"{case} 第 {repeat} 次实际图不符"
    assert report["declared"] == EXPECTED_DECLARED, f"{case} 第 {repeat} 次声明图不符"
    assert report["findings"] == EXPECTED_FINDINGS, f"{case} 第 {repeat} 次发现不符"
    assert report["reused"] == [], f"{case} 第 {repeat} 次不应复用"
    assert report["refreshed"] == list(TARGETS), f"{case} 第 {repeat} 次应刷新两个目标"
    assert report["added"] == [], f"{case} 第 {repeat} 次不应新增发现"
    assert report["resolved"] == [["MISSING", "main.o", "config.h"]], f"{case} 第 {repeat} 次解决发现不符"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    output = args.out
    if output.exists():
        raise ValueError("请使用新的输出目录")
    output.mkdir(parents=True)
    write_expectations(output)

    project = output / "project"
    fixture(project)
    baseline = scan(project)
    save(output / "baseline.json", baseline)

    name, before, after = CHANGE
    path = project / name
    original = path.read_text(encoding="utf-8")
    updated = original.replace(before, after, 1)
    assert updated != original, "样例缺少预期的修改位置"
    path.write_text(updated, encoding="utf-8")
    commit(project, CASE)

    inc_times, full_times = [], []
    with (output / "results.csv").open("w", newline="", encoding="utf-8") as handle:
        rows = csv.writer(handle)
        rows.writerow(("case", "repeat", "equal", "incremental_s", "full_s", "reused", "refreshed"))
        for repeat in range(1, 6):
            incremental = scan(project, baseline)
            full = scan(project)
            differences = [field for field in FIELDS if incremental[field] != full[field]]
            verify(incremental, CASE, repeat)
            save(output / f"{CASE}-r{repeat}-incremental.json", incremental)
            save(output / f"{CASE}-r{repeat}-full.json", full)
            rows.writerow((CASE, repeat, not differences, incremental["elapsed_s"], full["elapsed_s"],
                           len(incremental["reused"]), len(incremental["refreshed"])))
            assert not differences, f"{CASE} 第 {repeat} 次增量与全量不一致: {', '.join(differences)}"
            inc_times.append(incremental["elapsed_s"])
            full_times.append(full["elapsed_s"])

    save(output / f"{CASE}.json", incremental)
    with (output / "summary.csv").open("w", newline="", encoding="utf-8") as handle:
        rows = csv.writer(handle)
        rows.writerow(("case", "n", "inc_median_s", "full_median_s", "inc_min_s", "inc_max_s",
                       "full_min_s", "full_max_s", "full_over_inc"))
        rows.writerow((CASE, len(inc_times), median(inc_times), median(full_times), min(inc_times),
                       max(inc_times), min(full_times), max(full_times),
                       median(full_times) / median(inc_times)))
    save(output / "gate.json", {"stage": "e10-personal", "case": CASE, "rows": len(inc_times),
                                "passed": True})
    print("E10 个人场景通过：" + CASE)


if __name__ == "__main__":
    raise SystemExit(main())
