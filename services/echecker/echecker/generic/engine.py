"""通用 EChecker 增量分析器：保留 C0 基线、动态 IBGraph、命令/编译探针刷新与 5 元组 delta。"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import hashlib
import json
import posixpath
from typing import Any, Literal, Protocol

try:
    from services.buildchecker.buildchecker.generic.engine import (
        DeclaredTargetInfo,
        compare_generic_graphs,
        finding_identity_tuple,
    )
except ImportError:
    from buildchecker.generic.engine import (
        DeclaredTargetInfo,
        compare_generic_graphs,
        finding_identity_tuple,
    )

AnalysisMode = Literal["incremental", "full_fallback"]
TargetEdgeSource = Literal["reused", "incremental_trace", "compiler_projection", "targeted_trace", "full_fallback"]


class BaselineIntegrityError(ValueError):
    """基线摘要损坏或提交/身份错配，严禁静默回退掩盖完整性问题。"""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.code = "BASELINE_ARTIFACT_INTEGRITY_ERROR"


@dataclass
class TargetSnapshot:
    target: str
    actual_deps: list[str]
    declared_deps: list[str]
    compile_argv: list[str] = field(default_factory=list)
    compile_cwd: str = ""
    recipe_digest: str = ""


@dataclass
class BaselineManifest:
    schema_version: str
    engine_version: str
    repo_identity: str
    base_commit: str
    configuration_id: str
    config_hash: str
    analyzer_digest: str
    compiler_fingerprint: str
    targets: dict[str, TargetSnapshot]
    file_digests: dict[str, str]
    findings: list[dict[str, Any]]
    complete: bool = True
    manifest_sha256: str = ""

    def compute_digest(self) -> str:
        payload = {
            "schema_version": self.schema_version,
            "engine_version": self.engine_version,
            "repo_identity": self.repo_identity,
            "base_commit": self.base_commit,
            "configuration_id": self.configuration_id,
            "config_hash": self.config_hash,
            "analyzer_digest": self.analyzer_digest,
            "compiler_fingerprint": self.compiler_fingerprint,
            "targets": {k: asdict(v) for k, v in sorted(self.targets.items())},
            "file_digests": dict(sorted(self.file_digests.items())),
            "findings": self.findings,
            "complete": self.complete,
        }
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    def seal(self) -> "BaselineManifest":
        self.manifest_sha256 = self.compute_digest()
        return self

    def verify_integrity(self, *, expected_base_commit: str, expected_repo_identity: str) -> None:
        if self.manifest_sha256 and self.manifest_sha256 != self.compute_digest():
            raise BaselineIntegrityError("基线 Manifest 内容摘要校验失败，疑似损坏或被篡改")
        if self.base_commit != expected_base_commit:
            raise BaselineIntegrityError(
                f"基线提交与请求 base_commit 不一致: baseline={self.base_commit}, expected={expected_base_commit}"
            )
        if self.repo_identity != expected_repo_identity:
            raise BaselineIntegrityError(
                f"基线仓库身份不匹配: baseline={self.repo_identity}, expected={expected_repo_identity}"
            )

    def input_to_targets_index(self) -> dict[str, set[str]]:
        index: dict[str, set[str]] = {}
        for target, snap in self.targets.items():
            for dep in set(snap.actual_deps) | set(snap.declared_deps):
                index.setdefault(dep, set()).add(target)
        return index


class TargetRefreshProvider(Protocol):
    """对受影响但增量构建未重编译的目标执行编译器依赖探针或目标级动态刷新。"""

    def probe_compiler_deps(self, target: str, compile_argv: list[str], compile_cwd: str) -> list[str] | None: ...

    def targeted_dynamic_refresh(self, target: str) -> list[str] | None: ...


class FullFallbackProvider(Protocol):
    """显式全量回退提供器（调用通用 BuildChecker 采集 C1 全量实际图）。"""

    def run_full_check(self) -> dict[str, dict[str, Any]]: ...


@dataclass(frozen=True)
class IncrementalRequest:
    repo_identity: str
    base_commit: str
    target_commit: str
    configuration_id: str
    config_hash: str
    analyzer_digest: str
    compiler_fingerprint: str
    changed_paths: list[str]
    added_paths: list[str]
    deleted_paths: list[str]
    current_declared: dict[str, DeclaredTargetInfo]
    current_recipe_digests: dict[str, str]
    current_compile_commands: dict[str, tuple[list[str], str]]
    ibgraph_actual: dict[str, list[str]]
    refresh_cost_ratio: float = 0.8
    fallback_policy: Literal["full", "fail"] = "full"


@dataclass
class IncrementalAnalysisResult:
    analysis_mode: AnalysisMode
    fallback_reason: str | None
    base_commit: str
    target_commit: str
    actual: dict[str, list[str]]
    declared: dict[str, list[str]]
    target_sources: dict[str, TargetEdgeSource]
    reused_targets: list[str]
    refreshed_targets: list[str]
    findings: list[dict[str, Any]]
    delta: dict[str, list[list[str | None]]]
    affected_ratio: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def compute_five_tuple_delta(
    previous_findings: list[dict[str, Any]],
    current_findings: list[dict[str, Any]],
) -> dict[str, list[list[str | None]]]:
    """严格按 5 元组 (category, target, ecosystem, name, scope) 计算 introduced / resolved / unchanged。"""
    def _key(item: dict[str, Any]) -> tuple[str, str, str, str, str | None]:
        raw = item.get("identity_key")
        if isinstance(raw, list) and len(raw) == 5:
            return (str(raw[0]), str(raw[1]), str(raw[2]), str(raw[3]), raw[4])
        return (
            str(item["category"]),
            str(item["target"]),
            str(item.get("ecosystem", "make")),
            str(item["dependency"]),
            item.get("scope"),
        )

    prev_keys = {_key(item) for item in previous_findings}
    curr_keys = {_key(item) for item in current_findings}
    sort_fn = lambda k: (k[0], k[1], k[2], k[3], "" if k[4] is None else k[4])
    return {
        "introduced": [list(k) for k in sorted(curr_keys - prev_keys, key=sort_fn)],
        "resolved": [list(k) for k in sorted(prev_keys - curr_keys, key=sort_fn)],
        "unchanged": [list(k) for k in sorted(prev_keys & curr_keys, key=sort_fn)],
    }


def _header_search_shadowing_risk(added_paths: list[str]) -> bool:
    """新增头文件可能改变同名 include 搜索优先级（头遮蔽），需保守刷新相关目标。"""
    return any(posixpath.splitext(p)[1].lower() in {".h", ".hpp", ".hh", ".hxx", ".inc"} for p in added_paths)


def analyze_incremental(
    *,
    baseline: BaselineManifest | None,
    request: IncrementalRequest,
    refresher: TargetRefreshProvider | None = None,
    fallback_provider: FullFallbackProvider | None = None,
) -> IncrementalAnalysisResult:
    """执行通用增量依赖分析，严格区分安全增量复用与显式有界全量回退。"""
    if baseline is not None:
        baseline.verify_integrity(
            expected_base_commit=request.base_commit,
            expected_repo_identity=request.repo_identity,
        )

    fallback_reason: str | None = None
    if baseline is None or not baseline.complete:
        fallback_reason = "BASELINE_UNAVAILABLE"
    elif baseline.config_hash != request.config_hash or baseline.configuration_id != request.configuration_id:
        fallback_reason = "CONFIGURATION_CHANGED"
    elif (
        baseline.analyzer_digest != request.analyzer_digest
        or baseline.compiler_fingerprint != request.compiler_fingerprint
    ):
        fallback_reason = "ENVIRONMENT_CHANGED"

    if fallback_reason is not None:
        return _execute_full_fallback(baseline, request, fallback_provider, fallback_reason, affected_ratio=1.0)

    assert baseline is not None
    reverse_index = baseline.input_to_targets_index()
    all_current_targets = sorted(request.current_declared.keys())
    if not all_current_targets:
        return _execute_full_fallback(baseline, request, fallback_provider, "NO_DECLARED_TARGETS", affected_ratio=1.0)

    # 三路影响面筛选：1) 变更输入反向闭包；2) 展开 recipe/编译命令变化；3) 新增目标或头遮蔽风险
    affected: set[str] = set()
    changed_set = set(request.changed_paths) | set(request.added_paths) | set(request.deleted_paths)
    for path in changed_set:
        affected.update(reverse_index.get(path, set()))

    if _header_search_shadowing_risk(request.added_paths):
        # 新增头文件可能通过 -I 顺序遮蔽原有头，保守把全部编译目标纳入刷新评估
        for target in all_current_targets:
            if target in request.current_compile_commands:
                affected.add(target)

    for target in all_current_targets:
        old_snap = baseline.targets.get(target)
        if old_snap is None:
            affected.add(target)
            continue
        new_recipe = request.current_recipe_digests.get(target, "")
        if old_snap.recipe_digest != new_recipe:
            affected.add(target)
            continue
        new_cmd = request.current_compile_commands.get(target)
        if new_cmd is not None and (list(new_cmd[0]) != old_snap.compile_argv or new_cmd[1] != old_snap.compile_cwd):
            affected.add(target)

    # 被增量实际构建重编译的目标直接纳入更新集
    affected.update(t for t in request.ibgraph_actual if t in request.current_declared)
    affected_in_scope = sorted(t for t in affected if t in request.current_declared)
    affected_ratio = len(affected_in_scope) / len(all_current_targets)

    # 性能有界策略：受影响未由增量构建覆盖的目标比例过高时，回退一次完整全量检测更划算
    unrebuilt_affected = [t for t in affected_in_scope if t not in request.ibgraph_actual]
    if unrebuilt_affected and (len(unrebuilt_affected) / len(all_current_targets)) > request.refresh_cost_ratio:
        return _execute_full_fallback(
            baseline,
            request,
            fallback_provider,
            "REFRESH_COST_LIMIT",
            affected_ratio=affected_ratio,
        )

    # 逐目标构造 A1，确保完整覆盖且每条边来源可审计
    actual_map: dict[str, dict[str, Any]] = {}
    target_sources: dict[str, TargetEdgeSource] = {}
    reused_targets: list[str] = []
    refreshed_targets: list[str] = []

    for target in all_current_targets:
        if target in request.ibgraph_actual:
            actual_map[target] = {"dependencies": sorted(set(request.ibgraph_actual[target]))}
            target_sources[target] = "incremental_trace"
            refreshed_targets.append(target)
            continue

        if target not in affected_in_scope and target in baseline.targets:
            actual_map[target] = {"dependencies": list(baseline.targets[target].actual_deps)}
            target_sources[target] = "reused"
            reused_targets.append(target)
            continue

        # 受影响但增量构建未触发重编译（典型原因：Makefile 缺少头文件依赖！）
        deps: list[str] | None = None
        source_kind: TargetEdgeSource | None = None
        if refresher is not None:
            cmd_info = request.current_compile_commands.get(target)
            if cmd_info is not None:
                deps = refresher.probe_compiler_deps(target, cmd_info[0], cmd_info[1])
                if deps is not None:
                    source_kind = "compiler_projection"
            if deps is None:
                deps = refresher.targeted_dynamic_refresh(target)
                if deps is not None:
                    source_kind = "targeted_trace"

        if deps is None or source_kind is None:
            return _execute_full_fallback(
                baseline,
                request,
                fallback_provider,
                f"TARGET_REFRESH_UNSUPPORTED:{target}",
                affected_ratio=affected_ratio,
            )

        actual_map[target] = {"dependencies": sorted(set(deps))}
        target_sources[target] = source_kind
        refreshed_targets.append(target)

    compared = compare_generic_graphs(actual_map, request.current_declared)
    delta = compute_five_tuple_delta(baseline.findings, compared["findings"])
    return IncrementalAnalysisResult(
        analysis_mode="incremental",
        fallback_reason=None,
        base_commit=request.base_commit,
        target_commit=request.target_commit,
        actual={k: v["dependencies"] for k, v in sorted(actual_map.items())},
        declared={k: list(v.regular_deps) for k, v in sorted(request.current_declared.items())},
        target_sources=target_sources,
        reused_targets=sorted(reused_targets),
        refreshed_targets=sorted(refreshed_targets),
        findings=compared["findings"],
        delta=delta,
        affected_ratio=round(affected_ratio, 4),
    )


def _execute_full_fallback(
    baseline: BaselineManifest | None,
    request: IncrementalRequest,
    fallback_provider: FullFallbackProvider | None,
    reason: str,
    *,
    affected_ratio: float,
) -> IncrementalAnalysisResult:
    if request.fallback_policy == "fail" or fallback_provider is None:
        raise ValueError(f"INCREMENTAL_FALLBACK_BLOCKED: {reason}")
    full_actual = fallback_provider.run_full_check()
    compared = compare_generic_graphs(full_actual, request.current_declared)
    prev_findings = baseline.findings if baseline is not None else []
    delta = compute_five_tuple_delta(prev_findings, compared["findings"])
    return IncrementalAnalysisResult(
        analysis_mode="full_fallback",
        fallback_reason=reason,
        base_commit=request.base_commit,
        target_commit=request.target_commit,
        actual={k: list(v["dependencies"]) for k, v in sorted(full_actual.items())},
        declared={k: list(v.regular_deps) for k, v in sorted(request.current_declared.items())},
        target_sources={k: "full_fallback" for k in sorted(full_actual.keys())},
        reused_targets=[],
        refreshed_targets=sorted(full_actual.keys()),
        findings=compared["findings"],
        delta=delta,
        affected_ratio=round(affected_ratio, 4),
    )


def verify_against_shadow_full(
    incremental_result: IncrementalAnalysisResult,
    shadow_full_actual: dict[str, dict[str, Any]],
    declared: dict[str, DeclaredTargetInfo],
    previous_findings: list[dict[str, Any]],
) -> dict[str, Any]:
    """验收专用 shadow-full 对照：验证增量结果与 C1 独立全量分析 100% 一致。"""
    shadow_cmp = compare_generic_graphs(shadow_full_actual, declared)
    shadow_delta = compute_five_tuple_delta(previous_findings, shadow_cmp["findings"])
    shadow_actual_plain = {k: sorted(v["dependencies"]) for k, v in sorted(shadow_full_actual.items())}
    inc_actual_plain = {k: sorted(v) for k, v in sorted(incremental_result.actual.items())}

    actual_match = inc_actual_plain == shadow_actual_plain
    findings_match = incremental_result.findings == shadow_cmp["findings"]
    delta_match = incremental_result.delta == shadow_delta
    return {
        "consistent": actual_match and findings_match and delta_match,
        "actual_match": actual_match,
        "findings_match": findings_match,
        "delta_match": delta_match,
    }
