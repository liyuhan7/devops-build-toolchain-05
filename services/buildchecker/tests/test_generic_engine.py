"""通用 BuildChecker 引擎测试：递归 Make、-MMD 辅助 .d、ar+ranlib 多步写、order-only 与 5 元组 Finding。"""

from __future__ import annotations

from pathlib import Path

from buildchecker.generic.engine import (
    analyze_generic_trace,
    compare_generic_graphs,
    merge_make_databases,
)


def _write_trace(trace_dir: Path, pid: int, lines: list[str]) -> None:
    (trace_dir / f"t.{pid}").write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_recursive_make_depfile_and_multi_step_archive(tmp_path: Path) -> None:
    root = "/workspace/repo"
    trace_dir = tmp_path / "trace"
    trace_dir.mkdir()

    # PID 100: 顶层 make 触发子目录递归 make (PID 200) 和归档打包 (PID 300/301)
    _write_trace(
        trace_dir,
        100,
        [
            'execve("/usr/bin/make", ["make", "-j1", "all"], 0x0) = 0',
            'clone(child_stack=NULL, flags=SIGCHLD) = 200',
            'clone(child_stack=NULL, flags=SIGCHLD) = 300',
            'clone(child_stack=NULL, flags=SIGCHLD) = 301',
        ],
    )
    # PID 200: 递归子目录 make -C sublib，并启动编译进程 PID 210（带 -MMD -MF）
    _write_trace(
        trace_dir,
        200,
        [
            'chdir("/workspace/repo/sublib") = 0',
            'execve("/usr/bin/make", ["make", "-C", "sublib"], 0x0) = 0',
            'clone(child_stack=NULL, flags=SIGCHLD) = 210',
        ],
    )
    # PID 210: 在 sublib 中编译 foo.c -> foo.o，同时写出 -MMD 辅助文件 foo.d
    _write_trace(
        trace_dir,
        210,
        [
            'chdir("/workspace/repo/sublib") = 0',
            'execve("/usr/bin/gcc", ["gcc", "-MMD", "-MF", "foo.d", "-c", "foo.c", "-o", "foo.o"], 0x0) = 0',
            'openat(AT_FDCWD, "foo.c", O_RDONLY) = 3',
            'openat(AT_FDCWD, "extra.h", O_RDONLY) = 4',
            'openat(AT_FDCWD, "foo.o", O_WRONLY|O_CREAT|O_TRUNC, 0666) = 5',
            'openat(AT_FDCWD, "foo.d", O_WRONLY|O_CREAT|O_TRUNC, 0666) = 6',
        ],
    )
    # PID 300 + 301: ar 与 ranlib 两步共同写入 libdemo.a
    _write_trace(
        trace_dir,
        300,
        [
            'execve("/usr/bin/ar", ["ar", "rcs", "libdemo.a", "sublib/foo.o"], 0x0) = 0',
            'openat(AT_FDCWD, "sublib/foo.o", O_RDONLY) = 3',
            'openat(AT_FDCWD, "libdemo.a", O_WRONLY|O_CREAT|O_TRUNC, 0666) = 4',
        ],
    )
    _write_trace(
        trace_dir,
        301,
        [
            'execve("/usr/bin/ranlib", ["ranlib", "libdemo.a"], 0x0) = 0',
            'openat(AT_FDCWD, "libdemo.a", O_RDWR) = 3',
        ],
    )

    traced = analyze_generic_trace(trace_dir, root)
    assert len(traced["make_invocations"]) == 2
    assert traced["unsupported_jobs"] == []
    assert traced["actual"]["sublib/foo.o"]["dependencies"] == ["sublib/extra.h", "sublib/foo.c"]
    assert traced["actual"]["sublib/foo.o"]["side_depfiles"] == ["sublib/foo.d"]
    assert traced["actual"]["libdemo.a"]["dependencies"] == ["sublib/foo.o"]
    assert traced["actual"]["libdemo.a"]["step_count"] == 2

    # 合并顶层与 sublib 两份 make -p 数据库（sublib/foo.o 缺 extra.h，带 order-only 目录）
    root_db = """# Files
.PHONY: all
libdemo.a: sublib/foo.o unused.h
# files hash-table stats
"""
    sub_db = """# Files
# Not a target:
foo.c:

foo.o: foo.c | outdir
# files hash-table stats
"""
    declared = merge_make_databases([(root, root_db), (f"{root}/sublib", sub_db)], root)
    assert declared["sublib/foo.o"].regular_deps == ["sublib/foo.c"]
    assert declared["sublib/foo.o"].order_only_deps == ["sublib/outdir"]

    compared = compare_generic_graphs(traced["actual"], declared)
    assert compared["summary"] == {"covered_count": 2, "missing_count": 1, "redundant_count": 1}
    keys = [item["identity_key"] for item in compared["findings"]]
    assert ["MISSING", "sublib/foo.o", "make", "sublib/extra.h", None] in keys
    assert ["REDUNDANT", "libdemo.a", "make", "unused.h", None] in keys


def test_ambiguous_multi_output_recipe_is_reported_as_unsupported(tmp_path: Path) -> None:
    root = "/workspace/repo"
    trace_dir = tmp_path / "trace_multi"
    trace_dir.mkdir()
    _write_trace(
        trace_dir,
        10,
        [
            'execve("/usr/bin/make", ["make"], 0x0) = 0',
            'clone(child_stack=NULL, flags=SIGCHLD) = 20',
        ],
    )
    _write_trace(
        trace_dir,
        20,
        [
            'execve("/bin/sh", ["sh", "-c", "gen"], 0x0) = 0',
            'openat(AT_FDCWD, "a.o", O_WRONLY|O_CREAT|O_TRUNC, 0666) = 3',
            'openat(AT_FDCWD, "b.o", O_WRONLY|O_CREAT|O_TRUNC, 0666) = 4',
        ],
    )
    traced = analyze_generic_trace(trace_dir, root)
    assert traced["actual"] == {}
    assert len(traced["unsupported_jobs"]) == 1
    assert traced["unsupported_jobs"][0]["reason"] == "UNSUPPORTED_TRACE_ATTRIBUTION"
