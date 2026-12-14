"""通用 MDFixer 六步固定顺序多门禁验证器（含 no-op 对照、逐 header 普通 make 增量验证与全量复检）。"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal, Protocol

VerificationOutcome = Literal["ACCEPTED", "REJECTED"]

FORBIDDEN_FRESHNESS_FLAGS = frozenset({"-B", "--always-make", "-W", "--what-if", "-t", "--touch"})


@dataclass(frozen=True)
class HeaderProbeResult:
    header: str
    target: str
    old_mtime_ns: int
    new_mtime_ns: int
    header_hash_unchanged: bool
    rebuilt_observed: bool
    exit_code: int

    @property
    def passed(self) -> bool:
        return (
            self.exit_code == 0
            and self.new_mtime_ns > self.old_mtime_ns
            and self.header_hash_unchanged
            and self.rebuilt_observed
        )


@dataclass(frozen=True)
class RecheckOutcome:
    status: Literal["SUCCEEDED", "FAILED"]
    remaining_missing: int
    remaining_redundant: int
    error_message: str = ""


class RepairSandboxExecutor(Protocol):
    """在独立隔离沙箱副本上执行修复验证门禁，任一步失败即丢弃副本实现回滚。"""

    def apply_patch(self, unified_diff: str) -> tuple[bool, str]: ...

    def run_fresh_build(self) -> tuple[bool, str]: ...

    def run_tests(self) -> tuple[bool, str]: ...

    def run_noop_make(self, targets: list[str]) -> tuple[bool, str]: ...

    def probe_header_incremental_rebuild(self, header: str, targets: list[str]) -> list[HeaderProbeResult]: ...

    def run_full_recheck(self) -> RecheckOutcome: ...

    def discard_sandbox(self) -> None: ...


@dataclass
class RepairVerificationReport:
    outcome: VerificationOutcome
    reason_code: str | None
    message: str
    gates: dict[str, bool] = field(default_factory=dict)
    header_probes: list[dict[str, Any]] = field(default_factory=list)
    remaining_missing: int | None = None
    remaining_redundant: int | None = None
    rolled_back: bool = False
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def validate_normal_build_command(build_command: list[str]) -> tuple[bool, str]:
    """确保用于增量 freshness 验证的 build 命令不含 -B/-W/-t 等会绕过依赖检查的标志。"""
    for tok in build_command:
        if tok in FORBIDDEN_FRESHNESS_FLAGS or tok.startswith("--what-if="):
            return False, f"build_command 包含会绕过增量新鲜度检查的参数: {tok}"
    return True, ""


def verify_repair_patch(
    *,
    unified_diff: str,
    build_command: list[str],
    repaired_pairs: list[tuple[str, str]],  # (target, dependency_header)
    executor: RepairSandboxExecutor,
) -> RepairVerificationReport:
    """按固定六步门禁验证补丁，全部通过才返回 ACCEPTED，任一步失败自动丢弃沙箱回滚。"""
    gates: dict[str, bool] = {
        "patch_applies": False,
        "fresh_build": False,
        "project_test": False,
        "noop_make": False,
        "header_freshness": False,
        "full_recheck": False,
    }
    header_probes: list[dict[str, Any]] = []

    def _reject(code: str, message: str, *, details: dict[str, Any] | None = None) -> RepairVerificationReport:
        executor.discard_sandbox()
        return RepairVerificationReport(
            outcome="REJECTED",
            reason_code=code,
            message=message,
            gates=gates,
            header_probes=header_probes,
            rolled_back=True,
            details=details or {},
        )

    cmd_ok, cmd_err = validate_normal_build_command(build_command)
    if not cmd_ok:
        return _reject("FRESHNESS_BUILD_CMD_UNSUPPORTED", cmd_err)

    # 门禁 1：独立副本应用补丁
    ok, msg = executor.apply_patch(unified_diff)
    gates["patch_applies"] = ok
    if not ok:
        return _reject("PATCH_APPLY_FAILED", f"补丁应用失败: {msg}")

    # 门禁 2：全新构建
    ok, msg = executor.run_fresh_build()
    gates["fresh_build"] = ok
    if not ok:
        return _reject("REPAIR_BUILD_FAILED", f"修复后构建失败: {msg}")

    # 门禁 3：运行项目功能测试
    ok, msg = executor.run_tests()
    gates["project_test"] = ok
    if not ok:
        return _reject("REPAIR_TEST_FAILED", f"修复后测试失败: {msg}")

    # 门禁 4：普通 make no-op 对照，确认目标不会无条件重编译
    unique_targets = sorted({t for t, _ in repaired_pairs})
    ok, msg = executor.run_noop_make(unique_targets)
    gates["noop_make"] = ok
    if not ok:
        return _reject("NOOP_MAKE_UNSTABLE", f"普通 make 空跑对照不满足幂等条件: {msg}")

    # 门禁 5：按 header 分组，在独立副本中 touch header + 普通 make 验证 mtime 与写事件
    header_to_targets: dict[str, list[str]] = {}
    for target, header in repaired_pairs:
        header_to_targets.setdefault(header, []).append(target)

    all_probes_ok = True
    for header, targets in sorted(header_to_targets.items()):
        probes = executor.probe_header_incremental_rebuild(header, sorted(set(targets)))
        if not probes:
            all_probes_ok = False
        for probe in probes:
            header_probes.append(asdict(probe))
            if not probe.passed:
                all_probes_ok = False
    gates["header_freshness"] = all_probes_ok
    if not all_probes_ok:
        return _reject("HEADER_INCREMENTAL_VERIFY_FAILED", "修改修复的头文件后，普通 make 未触发对应目标重编译")

    # 门禁 6：完整 BuildChecker 复检，确认 remaining_missing == 0（保留 RD）
    recheck = executor.run_full_recheck()
    recheck_ok = recheck.status == "SUCCEEDED" and recheck.remaining_missing == 0
    gates["full_recheck"] = recheck_ok
    if not recheck_ok:
        return _reject(
            "RECHECK_REMAINING_MISSING" if recheck.status == "SUCCEEDED" else "RECHECK_FAILED",
            recheck.error_message or f"全量复检仍存在 {recheck.remaining_missing} 项缺失依赖",
            details={
                "remaining_missing": recheck.remaining_missing,
                "remaining_redundant": recheck.remaining_redundant,
            },
        )

    return RepairVerificationReport(
        outcome="ACCEPTED",
        reason_code=None,
        message="修复补丁已通过全部六项验证门禁",
        gates=gates,
        header_probes=header_probes,
        remaining_missing=recheck.remaining_missing,
        remaining_redundant=recheck.remaining_redundant,
        rolled_back=False,
    )
