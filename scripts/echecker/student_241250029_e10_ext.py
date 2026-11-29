"""241250029 E10 个人扩展：间接头文件包含的五次增量/全量对照。

公共矩阵只在 main.c 中直接包含 extra.h。本场景改为让 config.h 内部
包含 extra.h，用于验证实际依赖边是否沿头文件链增长、缓存键是否因
头文件指令变化而保守刷新，以及增量结果是否仍与同提交全量扫描一致。
"""
import argparse
import csv
from pathlib import Path
from statistics import median

from scripts.echecker.scenarios import commit, fixture
from services.echecker.echecker.core import TARGETS, save, scan


CASE = "indirect-include"
CHANGE = ("config.h", "#define VALUE 1", '#include "extra.h"\n#define VALUE 1')
# 先于运行写出的独立预期：声明图未变，因此发现只多一条 extra.h 的 MISSING。
EXPECTED_ACTUAL = {
    "main.o": ["config.h", "extra.h", "main.c"],
    "helper.o": ["helper.c"],
}
EXPECTED_DECLARED = {"main.o": ["main.c", "unused.h"], "helper.o": ["helper.c"]}
EXPECTED_FINDINGS = [
    {"type": "MISSING", "target": "main.o", "dependency": "config.h"},
    {"type": "MISSING", "target": "main.o", "dependency": "extra.h"},
    {"type": "REDUNDANT", "target": "main.o", "dependency": "unused.h"},
]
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
        "added": [["MISSING", "main.o", "extra.h"]],
        "resolved": [],
        "reason": "config.h 的预处理指令变化使缓存键失效；声明图未变，只新增头文件链上的 extra.h 依赖",
    })


def verify(report, case, repeat):
    """逐字段核对独立预期，任一偏差立即失败并保留已有证据。"""
    assert report["actual"] == EXPECTED_ACTUAL, f"{case} 第 {repeat} 次实际图不符"
    assert report["declared"] == EXPECTED_DECLARED, f"{case} 第 {repeat} 次声明图不符"
    assert report["findings"] == EXPECTED_FINDINGS, f"{case} 第 {repeat} 次发现不符"
    assert report["reused"] == [], f"{case} 第 {repeat} 次不应复用"
    assert report["refreshed"] == list(TARGETS), f"{case} 第 {repeat} 次应刷新两个目标"
    assert report["added"] == [["MISSING", "main.o", "extra.h"]], f"{case} 第 {repeat} 次新增发现不符"
    assert report["resolved"] == [], f"{case} 第 {repeat} 次不应有解决发现"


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
