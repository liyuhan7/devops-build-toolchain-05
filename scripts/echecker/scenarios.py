"""在 work 独立副本中执行 E8—E11，课程外层仓库只读。"""
import csv
from pathlib import Path
import shutil
from statistics import median
import time

from scripts.echecker.handoff import run_e11
from services.echecker.echecker.core import TARGETS, build_baseline, run, save, scan


ROOT = Path(__file__).resolve().parents[2]


def commit(project, message):
    """提交仅限本次受测样例的内部 Git 历史。"""
    run(["git", "add", "."], project)
    run(["git", "commit", "-m", message], project)
    return run(["git", "rev-parse", "HEAD"], project).strip()


def fixture(project):
    project = Path(project)
    shutil.copytree(ROOT / "fixtures/echecker", project)
    run(["git", "init", "-b", "main"], project)
    run(["git", "config", "user.name", "TeachingFixture"], project)
    run(["git", "config", "user.email", "fixture@localhost"], project)
    commit(project, "C0 baseline")


def run_e10(project, output):
    baseline = scan(project)
    save(output / "baseline.json", baseline)
    redundant = {("REDUNDANT", "main.o", "unused.h")}
    initial = redundant | {("MISSING", "main.o", "config.h")}
    extra = initial | {("MISSING", "main.o", "extra.h")}
    cases = (
        ("unchanged", None, True, initial),
        ("body", ("helper.c", "return 0;", "return 0+0;"), True, initial),
        ("include", ("main.c", '#include "config.h"', '#include "extra.h"\n#include "config.h"'), False, extra),
        ("declaration", ("Makefile", "main.c unused.h", "main.c unused.h config.h extra.h"), True, redundant),
        ("flags", ("Makefile", "CFLAGS = -O0", "CFLAGS = -O1"), False, redundant),
        ("header", ("config.h", "#define VALUE 1", '#include "extra.h"\n#define VALUE 1'), False, redundant),
    )
    fields = ("commit", "key", "actual", "declared", "findings")
    previous = baseline
    count = 0
    with (output / "results.csv").open("w", newline="", encoding="utf-8") as results, \
         (output / "performance-summary.csv").open("w", newline="", encoding="utf-8") as summary:
        rows = csv.writer(results)
        rows.writerow(("case", "repeat", "equal", "incremental_s", "full_s", "reused", "refreshed"))
        timings = csv.writer(summary)
        timings.writerow(("case", "n", "inc_median_s", "full_median_s", "inc_min_s", "inc_max_s",
                          "full_min_s", "full_max_s", "full_over_inc"))
        for case, change, reuse, expected in cases:
            if change is not None:
                name, before, after = change
                path = project / name
                original = path.read_text(encoding="utf-8")
                updated = original.replace(before, after, 1)
                assert updated != original, f"{case}: 样例缺少预期的修改位置"
                path.write_text(updated, encoding="utf-8")
                commit(project, case)

            inc_times, full_times = [], []
            for repeat in range(1, 6):
                incremental = scan(project, previous)
                full = scan(project)
                differences = [field for field in fields if incremental[field] != full[field]]
                save(output / f"{case}-r{repeat}-incremental.json", incremental)
                save(output / f"{case}-r{repeat}-full.json", full)
                rows.writerow((case, repeat, not differences, incremental["elapsed_s"], full["elapsed_s"],
                               len(incremental["reused"]), len(incremental["refreshed"])))
                assert not differences, f"{case} 第 {repeat} 次增量与全量不一致: {', '.join(differences)}"
                assert incremental["reused"] == (list(TARGETS) if reuse else []), f"{case}: 复用目标不符"
                assert incremental["refreshed"] == ([] if reuse else list(TARGETS)), f"{case}: 刷新目标不符"
                findings = {(f["type"], f["target"], f["dependency"]) for f in incremental["findings"]}
                assert findings == expected, f"{case}: 当前发现与独立预期不符"
                inc_times.append(incremental["elapsed_s"])
                full_times.append(full["elapsed_s"])
                count += 1

            inc_median, full_median = median(inc_times), median(full_times)
            timings.writerow((case, len(inc_times), inc_median, full_median, min(inc_times), max(inc_times),
                              min(full_times), max(full_times), full_median / inc_median))
            save(output / f"{case}.json", incremental)
            # 同一场景的五次测量共用上一场景基线，避免变成测量当前状态复用。
            previous = incremental

    dynamic = build_baseline(project, output / "final-buildchecker")
    assert all(dynamic[field] == previous[field] for field in fields), "BuildChecker 动态重检与最终扫描不一致"
    return count


def demo(stage, output):
    output = Path(output)
    if output.exists():
        raise ValueError("OUTPUT_MUST_BE_NEW")
    output.mkdir(parents=True)
    project = output / "project"
    fixture(project)
    gate = {"stage": stage, "track": "A", "passed": True}
    if stage == "e8":
        baseline = build_baseline(project, output / "buildchecker")
        save(output / "baseline.json", baseline)
        incremental = scan(project, baseline)
        assert incremental["actual"] == baseline["actual"]
        assert incremental["findings"] == baseline["findings"]
        assert incremental["reused"] == ["main.o", "helper.o"] and not incremental["refreshed"]
        save(output / "incremental.json", incremental)
        (output / "结论.txt").write_text("main.o 缺 config.h、冗余 unused.h；本仓库 BuildChecker 实采基线；两目标复用。\n", encoding="utf-8")
    elif stage == "e9":
        baseline = scan(project)
        save(output / "baseline.json", baseline)
        (output / "C0-build.log").write_text(run(["make", "app"], project), encoding="utf-8")
        assert run(["./app"], project).strip() == "1"
        time.sleep(1.05)
        source = project / "main.c"
        source.write_text(source.read_text().replace("VALUE+helper()", "VALUE+helper()+0"), encoding="utf-8")
        commit(project, "C1 body change")
        log = run(["make", "app"], project)
        (output / "C1-build.log").write_text(log, encoding="utf-8")
        assert " -c main.c -o main.o" in log and "main.o helper.o -o app" in log
        one = scan(project, baseline)
        assert one["reused"] == ["main.o", "helper.o"] and not one["refreshed"]
        assert one["findings"] == baseline["findings"] and not one["added"] and not one["resolved"]
        save(output / "C1.json", one)
        time.sleep(1.05)
        source.write_text('#include "extra.h"\n' + source.read_text(), encoding="utf-8")
        commit(project, "C2 include change")
        (output / "C2-build.log").write_text(run(["make", "app"], project), encoding="utf-8")
        two = scan(project, one)
        assert set(two["refreshed"]) == {"main.o", "helper.o"}
        assert two["added"] == [["MISSING", "main.o", "extra.h"]]
        save(output / "C2.json", two)
        makefile = project / "Makefile"
        makefile.write_text(makefile.read_text().replace("main.c unused.h", "main.c unused.h config.h extra.h"), encoding="utf-8")
        commit(project, "C3 repair declarations")
        three = scan(project, two)
        assert three["actual"] == two["actual"]
        assert sorted(three["resolved"]) == [["MISSING", "main.o", "config.h"], ["MISSING", "main.o", "extra.h"]]
        assert three["findings"] == [{"type": "REDUNDANT", "target": "main.o", "dependency": "unused.h"}]
        save(output / "C3.json", three)
    elif stage == "e10":
        gate["rows"] = run_e10(project, output)
    elif stage == "e11":
        base_commit = run(["git", "rev-parse", "HEAD"], project).strip()
        source = project / "main.c"
        source.write_text('#include "extra.h"\n' + source.read_text(encoding="utf-8"), encoding="utf-8")
        target_commit = commit(project, "C1 include extra.h")
        run_e11(project, output, base_commit, target_commit)
    else:
        raise ValueError("UNSUPPORTED_STAGE")
    (output / "sample-history.txt").write_text(run(["git", "log", "--reverse", "--format=%H %s"], project), encoding="utf-8")
    run(["git", "bundle", "create", str((output / "sample-history.bundle").resolve()), "--all"], project)
    save(output / "gate.json", gate)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["e8", "e9", "e10", "e11"])
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    demo(args.stage, args.out)
