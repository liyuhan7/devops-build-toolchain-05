"""通用 EChecker 增量分析引擎测试：真实复用、shadow-full 对照、基线完整性校验与显式回退。"""

from __future__ import annotations

import pytest

try:
    from services.buildchecker.buildchecker.generic.engine import DeclaredTargetInfo
except ImportError:
    from buildchecker.generic.engine import DeclaredTargetInfo
from echecker.generic.engine import (
    BaselineIntegrityError,
    BaselineManifest,
    IncrementalRequest,
    TargetSnapshot,
    analyze_incremental,
    verify_against_shadow_full,
)


def _baseline_fixture() -> BaselineManifest:
    return BaselineManifest(
        schema_version="echecker-generic-1",
        engine_version="0.1.0",
        repo_identity="local:/repo/calc",
        base_commit="a" * 40,
        configuration_id="cfg-1111111111111111",
        config_hash="1" * 64,
        analyzer_digest="sha256:analyzer1",
        compiler_fingerprint="gcc-12.2",
        targets={
            "build/main.o": TargetSnapshot(
                target="build/main.o",
                actual_deps=["include/ops.h", "src/main.c"],
                declared_deps=["include/ops.h", "src/main.c"],
                compile_argv=["gcc", "-Iinclude", "-c", "src/main.c", "-o", "build/main.o"],
                compile_cwd="/workspace/c1",
                recipe_digest="r-main",
            ),
            "build/math_ops.o": TargetSnapshot(
                target="build/math_ops.o",
                actual_deps=["include/ops.h", "include/version.h", "src/math_ops.c"],
                declared_deps=["include/ops.h", "include/version.h", "src/math_ops.c"],
                compile_argv=["gcc", "-Iinclude", "-c", "src/math_ops.c", "-o", "build/math_ops.o"],
                compile_cwd="/workspace/c1",
                recipe_digest="r-math",
            ),
            "build/format.o": TargetSnapshot(
                target="build/format.o",
                actual_deps=["include/ops.h", "src/format.c"],
                declared_deps=["include/ops.h", "src/format.c"],
                compile_argv=["gcc", "-Iinclude", "-c", "src/format.c", "-o", "build/format.o"],
                compile_cwd="/workspace/c1",
                recipe_digest="r-format",
            ),
        },
        file_digests={"src/main.c": "h1", "src/math_ops.c": "h2", "src/format.c": "h3"},
        findings=[],
        complete=True,
    ).seal()


def test_incremental_reuses_unaffected_targets_and_matches_shadow_full() -> None:
    baseline = _baseline_fixture()
    current_declared = {
        "build/main.o": DeclaredTargetInfo("build/main.o", ["include/ops.h", "src/main.c"]),
        "build/math_ops.o": DeclaredTargetInfo("build/math_ops.o", ["include/ops.h", "include/version.h", "src/math_ops.c"]),
        "build/format.o": DeclaredTargetInfo("build/format.o", ["include/ops.h", "src/format.c"]),
    }

    # C1 仅修改 src/format.c 引入 include/version.h，Makefile 漏写声明；增量构建仅重编了 build/format.o
    req = IncrementalRequest(
        repo_identity="local:/repo/calc",
        base_commit="a" * 40,
        target_commit="b" * 40,
        configuration_id="cfg-1111111111111111",
        config_hash="1" * 64,
        analyzer_digest="sha256:analyzer1",
        compiler_fingerprint="gcc-12.2",
        changed_paths=["src/format.c"],
        added_paths=[],
        deleted_paths=[],
        current_declared=current_declared,
        current_recipe_digests={"build/main.o": "r-main", "build/math_ops.o": "r-math", "build/format.o": "r-format"},
        current_compile_commands={
            "build/main.o": (["gcc", "-Iinclude", "-c", "src/main.c", "-o", "build/main.o"], "/workspace/c1"),
            "build/math_ops.o": (["gcc", "-Iinclude", "-c", "src/math_ops.c", "-o", "build/math_ops.o"], "/workspace/c1"),
            "build/format.o": (["gcc", "-Iinclude", "-c", "src/format.c", "-o", "build/format.o"], "/workspace/c1"),
        },
        ibgraph_actual={"build/format.o": ["include/ops.h", "include/version.h", "src/format.c"]},
    )
    res = analyze_incremental(baseline=baseline, request=req)
    assert res.analysis_mode == "incremental"
    assert res.fallback_reason is None
    assert res.reused_targets == ["build/main.o", "build/math_ops.o"]
    assert res.refreshed_targets == ["build/format.o"]
    assert res.target_sources["build/main.o"] == "reused"
    assert res.target_sources["build/format.o"] == "incremental_trace"
    assert res.delta["introduced"] == [["MISSING", "build/format.o", "make", "include/version.h", None]]
    assert res.delta["resolved"] == []

    # 独立 shadow-full 对照必须 100% 一致
    shadow_actual = {
        "build/main.o": {"dependencies": ["include/ops.h", "src/main.c"]},
        "build/math_ops.o": {"dependencies": ["include/ops.h", "include/version.h", "src/math_ops.c"]},
        "build/format.o": {"dependencies": ["include/ops.h", "include/version.h", "src/format.c"]},
    }
    shadow = verify_against_shadow_full(res, shadow_actual, current_declared, baseline.findings)
    assert shadow["consistent"] is True


def test_tampered_baseline_raises_integrity_error_and_env_change_triggers_fallback() -> None:
    tampered = _baseline_fixture()
    tampered.findings.append({"category": "MISSING", "target": "fake.o", "dependency": "x.h"})

    current_declared = {
        "build/main.o": DeclaredTargetInfo("build/main.o", ["include/ops.h", "src/main.c"]),
    }
    base_req = IncrementalRequest(
        repo_identity="local:/repo/calc",
        base_commit="a" * 40,
        target_commit="b" * 40,
        configuration_id="cfg-1111111111111111",
        config_hash="1" * 64,
        analyzer_digest="sha256:analyzer1",
        compiler_fingerprint="gcc-12.2",
        changed_paths=["src/main.c"],
        added_paths=[],
        deleted_paths=[],
        current_declared=current_declared,
        current_recipe_digests={"build/main.o": "r-main"},
        current_compile_commands={},
        ibgraph_actual={},
    )
    with pytest.raises(BaselineIntegrityError):
        analyze_incremental(baseline=tampered, request=base_req)

    # 编译器指纹变化必须显式回退全量，标注 ENVIRONMENT_CHANGED
    valid_base = _baseline_fixture()
    env_changed_req = IncrementalRequest(
        repo_identity="local:/repo/calc",
        base_commit="a" * 40,
        target_commit="b" * 40,
        configuration_id="cfg-1111111111111111",
        config_hash="1" * 64,
        analyzer_digest="sha256:analyzer2",
        compiler_fingerprint="gcc-13.1",
        changed_paths=["src/main.c"],
        added_paths=[],
        deleted_paths=[],
        current_declared=current_declared,
        current_recipe_digests={"build/main.o": "r-main"},
        current_compile_commands={},
        ibgraph_actual={},
    )

    class FakeFallback:
        def run_full_check(self):
            return {"build/main.o": {"dependencies": ["include/ops.h", "src/main.c"]}}

    res = analyze_incremental(baseline=valid_base, request=env_changed_req, fallback_provider=FakeFallback())
    assert res.analysis_mode == "full_fallback"
    assert res.fallback_reason == "ENVIRONMENT_CHANGED"
    assert res.reused_targets == []
