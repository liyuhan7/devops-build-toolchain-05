"""Analyzer Overlay 双镜像分层、发行版适配、缓存复用与指纹变化检测测试。"""

from __future__ import annotations

import subprocess

import pytest

from toolchain_platform.errors import ExecutionError
from toolchain_platform.execution.analyzer_image import (
    AnalyzerOverlayBuilder,
    compute_analyzer_cache_tag,
    parse_probe_output,
    render_analyzer_dockerfile,
)
from toolchain_platform.execution.docker import ContainerRunResult, DockerClient, ImageBuildResult
from toolchain_platform.execution.mirrors import MirrorPolicy


def _probe_text(
    *,
    os_id: str = "debian",
    pkg_mgr: str = "apt",
    make_ver: str = "GNU Make 4.3",
    gcc_ver: str = "gcc (Debian 12.2.0) 12.2.0",
    has_git: int = 0,
    has_strace: int = 0,
    has_py3: int = 0,
) -> str:
    return (
        f"OS_ID={os_id}\nOS_VERSION=12\nPKG_MGR={pkg_mgr}\n"
        f"MAKE_VER={make_ver}\nGCC_VER={gcc_ver}\nGPP_VER=\nLD_VER=GNU ld 2.40\nLDD_VER=ldd 2.36\n"
        f"HAS_GIT={has_git}\nHAS_STRACE={has_strace}\nHAS_PY3={has_py3}\n"
    )


def test_render_analyzer_dockerfile_debian_ubuntu_alpine_and_reject_unsupported() -> None:
    mirror = MirrorPolicy(
        apt_mirror="https://mirrors.example.edu.cn",
        apk_mirror="https://mirrors.example.edu.cn/alpine",
    )
    deb_fp = parse_probe_output(_probe_text(os_id="debian", pkg_mgr="apt"))
    deb_df = render_analyzer_dockerfile(
        project_image_ref="sha256:abc",
        fingerprint=deb_fp,
        mirror_policy=mirror,
    )
    assert "FROM sha256:abc" in deb_df
    assert "deb\\.debian\\.org" in deb_df
    assert "git strace python3 ca-certificates" in deb_df

    ubu_fp = parse_probe_output(_probe_text(os_id="ubuntu", pkg_mgr="apt"))
    ubu_df = render_analyzer_dockerfile(
        project_image_ref="sha256:abc",
        fingerprint=ubu_fp,
        mirror_policy=mirror,
    )
    assert "ubuntu\\.com/ubuntu" in ubu_df

    alp_fp = parse_probe_output(_probe_text(os_id="alpine", pkg_mgr="apk"))
    alp_df = render_analyzer_dockerfile(
        project_image_ref="sha256:abc",
        fingerprint=alp_fp,
        mirror_policy=mirror,
    )
    assert "apk add --no-cache git strace python3 ca-certificates" in alp_df
    assert "dl-cdn\\.alpinelinux\\.org" in alp_df

    distroless_fp = parse_probe_output(_probe_text(os_id="distroless", pkg_mgr="none"))
    with pytest.raises(ExecutionError) as exc:
        render_analyzer_dockerfile(
            project_image_ref="sha256:abc",
            fingerprint=distroless_fp,
            mirror_policy=mirror,
        )
    assert exc.value.code == "ANALYZER_BASE_UNSUPPORTED"


def test_overlay_builder_cache_hit_and_fingerprint_change_detection(monkeypatch: pytest.MonkeyPatch) -> None:
    docker = DockerClient(installation_id="unit")
    policy = MirrorPolicy()
    builder = AnalyzerOverlayBuilder(docker, mirror_policy=policy)

    # 1. 项目镜像缺少 GNU Make 时拒绝
    monkeypatch.setattr(
        docker,
        "run_container",
        lambda **kwargs: ContainerRunResult("c", 0, _probe_text(make_ver=""), ""),
    )
    with pytest.raises(ExecutionError) as no_make:
        builder.ensure_analyzer_image(project_image_id="sha256:111", job_id="job-1")
    assert no_make.value.code == "ANALYZER_BASE_UNSUPPORTED"

    # 2. 缓存命中直接离线复用，且准确识别安装前后 gcc 指纹变化
    probe_outputs = [
        _probe_text(gcc_ver="gcc 12.2.0", has_git=0, has_strace=0, has_py3=0),
        _probe_text(gcc_ver="gcc 12.3.0", has_git=1, has_strace=1, has_py3=1),
    ]
    monkeypatch.setattr(
        docker,
        "run_container",
        lambda **kwargs: ContainerRunResult("c", 0, probe_outputs.pop(0), ""),
    )
    monkeypatch.setattr(
        docker,
        "_run_cli",
        lambda args, **kwargs: subprocess.CompletedProcess(["docker", *args], 0, "sha256:cached999\n", ""),
    )
    res = builder.ensure_analyzer_image(project_image_id="sha256:111", job_id="job-2")
    assert res.cache_hit is True
    assert res.overlay_applied is True
    assert res.analyzer_image_id == "sha256:cached999"
    assert res.toolchain_fingerprint_changed is True

    # 3. 缓存未命中触发构建且工具链一致
    probe_outputs2 = [
        _probe_text(gcc_ver="gcc 12.2.0", has_git=0, has_strace=0, has_py3=0),
        _probe_text(gcc_ver="gcc 12.2.0", has_git=1, has_strace=1, has_py3=1),
    ]
    monkeypatch.setattr(
        docker,
        "run_container",
        lambda **kwargs: ContainerRunResult("c", 0, probe_outputs2.pop(0), ""),
    )
    monkeypatch.setattr(
        docker,
        "_run_cli",
        lambda args, **kwargs: subprocess.CompletedProcess(["docker", *args], 1, "", "No such image"),
    )
    monkeypatch.setattr(
        docker,
        "build_image",
        lambda **kwargs: ImageBuildResult("sha256:built777", kwargs["tag"], "", "", "cli_signal_terminate"),
    )
    res2 = builder.ensure_analyzer_image(project_image_id="sha256:222", job_id="job-3")
    assert res2.cache_hit is False
    assert res2.analyzer_image_id == "sha256:built777"
    assert res2.toolchain_fingerprint_changed is False
    assert res2.analyzer_image_tag == compute_analyzer_cache_tag(
        project_image_id="sha256:222", mirror_policy=policy
    )
