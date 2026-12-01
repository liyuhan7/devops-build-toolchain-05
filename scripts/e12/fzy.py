"""将 E3 的 fzy 对象范围、构建和行为判据接到 E12。"""

import subprocess
import time

from services.buildchecker.buildchecker.fullcheck import full_check
from services.echecker.echecker.core import (
    preprocessor_directives, project_baseline, run, scan_dependencies,
)


TARGET = "src/options.o"
SOURCE = "src/options.c"
MARKER = "src/e3_c1_marker.h"
BUILD = ["make", "CC=gcc"]
TARGET_COMMAND = ["gcc", "-MM", "-MT", TARGET, SOURCE]


def scan(project, old=None):
    started = time.perf_counter()
    run([*BUILD, "config.h"], project)
    database = run([*BUILD, "-pn", TARGET], project)
    rule = next((line for line in database.splitlines() if line.startswith(f"{TARGET}:")), None)
    if rule is None:
        raise ValueError("UNSUPPORTED_RULE " + TARGET)
    declared = {TARGET: sorted(set(rule.split(":", 1)[1].split()))}
    files = [project / "config.h"]
    for folder in ("src", "deps"):
        files.extend(sorted(path for path in (project / folder).rglob("*") if path.suffix in (".c", ".h")))
    key = {
        "directives": {path.relative_to(project).as_posix(): preprocessor_directives(
            path.read_text(encoding="utf-8")) for path in files},
        "recipe": run([*BUILD, "-n", "-B", TARGET], project).splitlines(),
        "compiler": run(["gcc", "--version"], project).splitlines()[0],
    }
    return scan_dependencies(project, old, "FZY_E3_OPTIONS", key, {TARGET: TARGET_COMMAND}, declared, started)


def collect(project, evidence):
    # 其他对象会同时写出 .o 和 .d，受控目标的显式规则只产生一个对象文件。
    raw = full_check(project, evidence, build_command=[*BUILD, TARGET])
    return dict(raw, findings=[item for item in raw["findings"] if item["target"] == TARGET])


def baseline(project, evidence):
    return project_baseline(scan(project), collect(project, evidence), evidence)


def verify_repair(project, evidence):
    build = run([*BUILD, "clean"], project) + run(BUILD, project)
    (evidence / "build.log").write_text(build, encoding="utf-8")
    tests = run([*BUILD, "check"], project)
    (evidence / "test.log").write_text(tests, encoding="utf-8")
    completed = subprocess.run(["./fzy", "-e", "apple"], cwd=project, input="apple\nbanana\n",
                               text=True, capture_output=True, check=False, timeout=30)
    (evidence / "functional.log").write_text(completed.stdout + completed.stderr, encoding="utf-8")
    before = run(["./fzy", "--version"], project)
    object_time = (project / TARGET).stat().st_mtime_ns
    header = project / MARKER
    contents = header.read_text(encoding="utf-8")
    if "E3_C1_MARKER=one" not in contents:
        raise ValueError("UNEXPECTED_FZY_HEADER")
    # 普通 make 必须看到头文件时间晚于旧对象文件。
    time.sleep(1.05)
    header.write_text(contents.replace("E3_C1_MARKER=one", "E3_C1_MARKER=two"), encoding="utf-8")
    incremental = run(BUILD, project)
    (evidence / "incremental.log").write_text(incremental, encoding="utf-8")
    after = run(["./fzy", "--version"], project)
    (evidence / "version.log").write_text(before + after, encoding="utf-8")
    return {
        "build": True,
        "test": completed.returncode == 0 and completed.stdout == "apple\n",
        "header_change": (
            "E3_C1_MARKER=one" in before and "E3_C1_MARKER=two" in after
            and (project / TARGET).stat().st_mtime_ns > object_time
        ),
    }
