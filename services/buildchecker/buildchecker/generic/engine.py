"""通用 BuildChecker 引擎：exec epoch 归属、多目录 Make 数据库与可控多输出分析。"""

from __future__ import annotations

from dataclasses import dataclass, field
import posixpath
import re
from pathlib import Path
from typing import Any

from ..fullcheck import Unsupported, project_path, quoted_path, split_args, trace_events

MAKE_BINARIES = frozenset({"make", "gmake"})
COMPILER_BINARIES = frozenset({"gcc", "g++", "cc", "c++", "clang", "clang++"})
WRITE_OPEN_FLAGS = ("O_WRONLY", "O_RDWR", "O_CREAT", "O_TRUNC")
DEPFILE_FLAGS = ("-MMD", "-MD")


@dataclass
class MakeInvocation:
    invocation_id: str
    pid: int
    epoch_index: int
    cwd: str
    argv: list[str]
    parent_invocation_id: str | None = None


@dataclass
class DeclaredTargetInfo:
    target: str
    regular_deps: list[str] = field(default_factory=list)
    order_only_deps: list[str] = field(default_factory=list)
    is_phony: bool = False
    make_cwd: str = ""
    makefile_hint: str = ""


def _parse_execve_argv(args: list[str]) -> list[str]:
    """从 strace execve/execveat 的 argv 参数槽提取字符串列表。"""
    argv_slot = ""
    for item in args[1:]:
        if item.startswith("["):
            argv_slot = item
            break
    if not argv_slot:
        return []
    inner = argv_slot.strip()[1:-1]
    result: list[str] = []
    for part in split_args(inner):
        if part.startswith('"'):
            try:
                result.append(quoted_path(part))
            except Unsupported:
                continue
    return result


def _extract_compiler_depfiles(argv: list[str], cwd: str, root: str) -> set[str]:
    """根据编译命令行识别 -MMD/-MD/-MF 生成的已知辅助 .d 路径，不盲目忽略任意 .d。"""
    if not argv:
        return set()
    exe = posixpath.basename(argv[0])
    if exe not in COMPILER_BINARIES:
        return set()
    has_md = any(tok in DEPFILE_FLAGS for tok in argv[1:])
    if not has_md:
        return set()

    depfiles: set[str] = set()
    output_obj: str | None = None
    idx = 1
    while idx < len(argv):
        tok = argv[idx]
        if tok == "-MF" and idx + 1 < len(argv):
            rel = project_path(argv[idx + 1], cwd, root)
            if rel:
                depfiles.add(rel)
            idx += 2
            continue
        if tok.startswith("-MF") and len(tok) > 3:
            rel = project_path(tok[3:], cwd, root)
            if rel:
                depfiles.add(rel)
        elif tok == "-o" and idx + 1 < len(argv):
            output_obj = argv[idx + 1]
            idx += 2
            continue
        idx += 1

    if not depfiles and output_obj:
        stem, _ = posixpath.splitext(output_obj)
        rel = project_path(stem + ".d", cwd, root)
        if rel:
            depfiles.add(rel)
    return depfiles


def parse_make_database_single(db_text: str, make_cwd: str, root: str) -> dict[str, DeclaredTargetInfo]:
    """解析单次 GNU Make (`make -p`) 数据库输出，并将目标与依赖归一化为仓库根相对路径。"""
    root_norm = posixpath.normpath(root)
    cwd_norm = posixpath.normpath(make_cwd)
    in_files = False
    not_a_target = False
    phony_names: set[str] = set()
    declared: dict[str, DeclaredTargetInfo] = {}

    # 第一遍先收集 .PHONY 集合
    for raw in db_text.splitlines():
        if raw.startswith("# Files"):
            in_files = True
            continue
        if in_files and raw.startswith("# files hash-table stats"):
            break
        if in_files and raw.startswith(".PHONY:"):
            for item in raw.split(":", 1)[1].split():
                phony_names.add(item)

    in_files = False
    for raw in db_text.splitlines():
        if raw.startswith("# Files"):
            in_files = True
            continue
        if in_files and raw.startswith("# files hash-table stats"):
            break
        if not in_files:
            continue
        stripped = raw.strip()
        if not stripped:
            not_a_target = False
            continue
        if stripped == "# Not a target:":
            not_a_target = True
            continue
        if stripped.startswith("#") or raw.startswith("\t") or ":" not in raw:
            continue
        if not_a_target:
            not_a_target = False
            continue
        if "::" in raw:
            lhs, rhs = raw.split("::", 1)
        else:
            lhs, rhs = raw.split(":", 1)
        lhs = lhs.strip()
        if not lhs or lhs.startswith(".") or "%" in lhs:
            continue

        regular_part, _, order_only_part = rhs.partition("|")
        reg_deps: list[str] = []
        oo_deps: list[str] = []
        for dep in regular_part.split():
            rel = project_path(dep, cwd_norm, root_norm)
            if rel:
                reg_deps.append(rel)
        for dep in order_only_part.split():
            rel = project_path(dep, cwd_norm, root_norm)
            if rel:
                oo_deps.append(rel)

        for target_tok in lhs.split():
            if target_tok in phony_names:
                continue
            rel_target = project_path(target_tok, cwd_norm, root_norm)
            if not rel_target:
                continue
            info = declared.setdefault(
                rel_target,
                DeclaredTargetInfo(target=rel_target, make_cwd=cwd_norm),
            )
            for dep in reg_deps:
                if dep != rel_target and dep not in info.regular_deps:
                    info.regular_deps.append(dep)
            for dep in oo_deps:
                if dep != rel_target and dep not in info.order_only_deps:
                    info.order_only_deps.append(dep)

    for info in declared.values():
        info.regular_deps.sort()
        info.order_only_deps.sort()
    return declared


def merge_make_databases(databases: list[tuple[str, str]], root: str) -> dict[str, DeclaredTargetInfo]:
    """合并多个 Make invocation（含递归子目录 Make）的声明数据库。"""
    merged: dict[str, DeclaredTargetInfo] = {}
    for make_cwd, db_text in databases:
        parsed = parse_make_database_single(db_text, make_cwd, root)
        for target, info in parsed.items():
            if target not in merged:
                merged[target] = info
            else:
                existing = merged[target]
                existing.regular_deps = sorted(set(existing.regular_deps) | set(info.regular_deps))
                existing.order_only_deps = sorted(set(existing.order_only_deps) | set(info.order_only_deps))
    return merged


def _resolve_initial_cwd(pid: int, processes: dict[int, dict[str, Any]], parent: dict[int, int], default_cwd: str) -> str:
    cur: int | None = pid
    seen: set[int] = set()
    while cur is not None and cur not in seen:
        seen.add(cur)
        for ev in processes[cur]["events"]:
            if ev["call"] == "chdir" and ev["return"] == 0:
                return posixpath.normpath(quoted_path(ev["args"][0]))
            if ev["call"] == "getcwd" and ev["return"] > 0:
                return posixpath.normpath(quoted_path(ev["args"][0]))
        cur = parent.get(cur)
    return default_cwd


def analyze_generic_trace(
    trace_dir: str | Path,
    root: str,
    *,
    initial_cwd: str | None = None,
) -> dict[str, Any]:
    """解析支持多 Make 递归调用、辅助 .d 排除与合法多步同目标合并的通用 strace 目录。"""
    if not root.startswith("/"):
        raise ValueError("Project root 必须为 Linux 绝对路径")
    root_norm = posixpath.normpath(root)
    base_cwd = posixpath.normpath(initial_cwd or root_norm)

    processes: dict[int, dict[str, Any]] = {}
    parent: dict[int, int] = {}
    for path in sorted(Path(trace_dir).iterdir()):
        match = re.fullmatch(r"t\.(\d+)", path.name)
        if not match:
            continue
        pid = int(match[1])
        processes[pid] = {"pid": pid, "trace_file": path.name, "events": trace_events(path)}
    if not processes:
        raise Unsupported("未找到任何 per-process t.PID trace 文件")

    # 第一遍：记录进程父子关系与每次 exec epoch，识别全部 make/gmake invocation
    make_invocations: dict[int, list[MakeInvocation]] = {}
    proc_exec_epochs: dict[int, list[dict[str, Any]]] = {}

    for pid, proc in processes.items():
        cwd = base_cwd
        epochs: list[dict[str, Any]] = [{"epoch": 0, "exe": "", "argv": [], "cwd": cwd, "is_make": False}]
        for ev in proc["events"]:
            name, args, ret = ev["call"], ev["args"], ev["return"]
            if name in {"clone", "clone3", "fork", "vfork"} and ret > 0:
                if "CLONE_FS" in ev["raw"]:
                    raise Unsupported("不支持共享工作目录的 CLONE_FS 线程")
                parent[ret] = pid
            elif name == "chdir" and ret == 0:
                target_dir = quoted_path(args[0])
                cwd = posixpath.normpath(target_dir if target_dir.startswith("/") else posixpath.join(cwd, target_dir))
                epochs[-1]["cwd"] = cwd
            elif name in {"execve", "execveat"} and ret == 0:
                exe = quoted_path(args[0 if name == "execve" else 1])
                argv = _parse_execve_argv(args)
                is_make = posixpath.basename(exe) in MAKE_BINARIES
                epoch_idx = len(epochs)
                epochs.append({"epoch": epoch_idx, "exe": exe, "argv": argv, "cwd": cwd, "is_make": is_make})
                if is_make:
                    inv = MakeInvocation(
                        invocation_id=f"make-{pid}-{epoch_idx}",
                        pid=pid,
                        epoch_index=epoch_idx,
                        cwd=cwd,
                        argv=argv,
                    )
                    make_invocations.setdefault(pid, []).append(inv)
        proc_exec_epochs[pid] = epochs

    for child in parent:
        if child not in processes:
            raise Unsupported(f"缺失子进程 trace 文件: PID {child}")

    if not make_invocations:
        raise Unsupported("trace 中未观察到任何 make 或 gmake 进程")

    make_pids = set(make_invocations.keys())

    def nearest_make_and_job_root(pid: int) -> tuple[int | None, int | None]:
        """沿父进程链向上查找最近祖先 Make PID 及其直接派生的 recipe job 根 PID。"""
        cur = pid
        child_below = pid
        while cur in parent:
            p = parent[cur]
            if p in make_pids:
                return p, child_below
            child_below = p
            cur = p
        return None, None

    # 第二遍：按 (make_pid, job_root_pid) 聚合每个 recipe 的输入、主输出与已知辅助 .d 输出
    jobs: dict[tuple[int, int], dict[str, Any]] = {}
    for pid, proc in processes.items():
        if pid in make_pids:
            continue
        owner_make, job_root = nearest_make_and_job_root(pid)
        if owner_make is None or job_root is None:
            continue

        job = jobs.setdefault(
            (owner_make, job_root),
            {
                "make_pid": owner_make,
                "job_root_pid": job_root,
                "reads": set(),
                "writes": set(),
                "side_depfiles": set(),
                "compile_commands": [],
                "evidence": [],
            },
        )
        cwd = _resolve_initial_cwd(pid, processes, parent, base_cwd)
        for ev in proc["events"]:
            name, args, ret = ev["call"], ev["args"], ev["return"]
            if name == "chdir" and ret == 0:
                target_dir = quoted_path(args[0])
                cwd = posixpath.normpath(target_dir if target_dir.startswith("/") else posixpath.join(cwd, target_dir))
                continue
            if name in {"execve", "execveat"} and ret == 0:
                argv = _parse_execve_argv(args)
                if argv and posixpath.basename(argv[0]) in COMPILER_BINARIES:
                    job["compile_commands"].append({"cwd": cwd, "argv": argv})
                    job["side_depfiles"].update(_extract_compiler_depfiles(argv, cwd, root_norm))
                continue
            if ret < 0:
                continue

            if name in {"open", "openat"}:
                if name == "openat" and args[0] != "AT_FDCWD":
                    raw_path = quoted_path(args[1])
                    if not raw_path.startswith("/"):
                        raise Unsupported(f"不支持相对路径的 numeric dirfd openat: {ev['raw']}")
                path_arg = args[0] if name == "open" else args[1]
                flags_arg = args[1] if name == "open" else args[2]
                rel = project_path(quoted_path(path_arg), cwd, root_norm)
                if not rel:
                    continue
                is_write = any(flag in flags_arg for flag in WRITE_OPEN_FLAGS)
                if is_write:
                    job["writes"].add(rel)
                    job["evidence"].append({"pid": pid, "line": ev["line"], "op": "write", "path": rel})
                elif "O_RDONLY" in flags_arg and "O_DIRECTORY" not in flags_arg:
                    job["reads"].add(rel)
                    job["evidence"].append({"pid": pid, "line": ev["line"], "op": "read", "path": rel})
            elif name in {"rename", "renameat", "renameat2"}:
                old_idx, new_idx = (0, 1) if name == "rename" else (1, 3)
                src_rel = project_path(quoted_path(args[old_idx]), cwd, root_norm)
                dst_rel = project_path(quoted_path(args[new_idx]), cwd, root_norm)
                if dst_rel:
                    job["writes"].add(dst_rel)
                    if src_rel and src_rel in job["writes"]:
                        job["writes"].discard(src_rel)
                    job["evidence"].append({"pid": pid, "line": ev["line"], "op": "rename", "path": dst_rel})

    # 第三遍：剔除编译辅助 .d，归并合法单目标多步写入（如 ar + ranlib、gcc + strip）
    actual_targets: dict[str, dict[str, Any]] = {}
    unsupported_jobs: list[dict[str, Any]] = []

    for job in jobs.values():
        primary_outputs = sorted(job["writes"] - job["side_depfiles"])
        if not primary_outputs:
            continue
        if len(primary_outputs) > 1:
            unsupported_jobs.append(
                {
                    "reason": "UNSUPPORTED_TRACE_ATTRIBUTION",
                    "make_pid": job["make_pid"],
                    "job_root_pid": job["job_root_pid"],
                    "outputs": primary_outputs,
                }
            )
            continue
        target = primary_outputs[0]
        deps = sorted(d for d in job["reads"] if d != target and d not in job["side_depfiles"])
        entry = actual_targets.setdefault(
            target,
            {
                "dependencies": set(),
                "side_depfiles": set(),
                "compile_commands": [],
                "make_pids": set(),
                "step_count": 0,
            },
        )
        entry["dependencies"].update(deps)
        entry["side_depfiles"].update(job["side_depfiles"])
        entry["compile_commands"].extend(job["compile_commands"])
        entry["make_pids"].add(job["make_pid"])
        entry["step_count"] += 1

    normalized_actual: dict[str, dict[str, Any]] = {}
    for target, data in sorted(actual_targets.items()):
        normalized_actual[target] = {
            "dependencies": sorted(data["dependencies"]),
            "side_depfiles": sorted(data["side_depfiles"]),
            "compile_commands": data["compile_commands"],
            "make_pids": sorted(data["make_pids"]),
            "step_count": data["step_count"],
        }

    return {
        "make_invocations": [
            {
                "invocation_id": inv.invocation_id,
                "pid": inv.pid,
                "cwd": inv.cwd,
                "argv": inv.argv,
            }
            for inv_list in make_invocations.values()
            for inv in inv_list
        ],
        "actual": normalized_actual,
        "unsupported_jobs": unsupported_jobs,
    }


def finding_identity_tuple(category: str, target: str, dependency: str, scope: str | None = None) -> list[str | None]:
    """统一 5 元组跨版本 Finding 身份键：(category, target, ecosystem, name, scope)。"""
    return [category, target, "make", dependency, scope]


def compare_generic_graphs(
    actual_targets: dict[str, dict[str, Any]],
    declared_targets: dict[str, DeclaredTargetInfo],
) -> dict[str, Any]:
    """对比通用动态实际图与 GNU Make 声明图，区分普通依赖与 order-only 依赖并输出 5 元组 Finding。"""
    findings: list[dict[str, Any]] = []
    covered_targets: list[str] = []
    uncovered_actual: list[str] = []

    for target, actual_info in sorted(actual_targets.items()):
        if target not in declared_targets:
            uncovered_actual.append(target)
            continue
        covered_targets.append(target)
        actual_deps = set(actual_info["dependencies"])
        # order-only 依赖不保证头文件变化触发重编译，不能替代普通 freshness 依赖
        declared_regular = set(declared_targets[target].regular_deps)

        for dep in sorted(actual_deps - declared_regular):
            findings.append(
                {
                    "category": "MISSING",
                    "target": target,
                    "ecosystem": "make",
                    "dependency": dep,
                    "scope": None,
                    "identity_key": finding_identity_tuple("MISSING", target, dep, None),
                }
            )
        for dep in sorted(declared_regular - actual_deps):
            findings.append(
                {
                    "category": "REDUNDANT",
                    "target": target,
                    "ecosystem": "make",
                    "dependency": dep,
                    "scope": None,
                    "identity_key": finding_identity_tuple("REDUNDANT", target, dep, None),
                }
            )

    return {
        "covered_targets": covered_targets,
        "uncovered_actual_targets": uncovered_actual,
        "findings": findings,
        "summary": {
            "covered_count": len(covered_targets),
            "missing_count": sum(1 for item in findings if item["category"] == "MISSING"),
            "redundant_count": sum(1 for item in findings if item["category"] == "REDUNDANT"),
        },
    }
