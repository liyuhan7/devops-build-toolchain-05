"""平台运行环境体检工具：验证标准库无冲突、Docker Linux 后端、命名卷流转与容器真实取消。"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import platform as stdlib_platform
import sys
import tarfile
import tempfile
import threading
import time
from typing import Any
import uuid

REPO_ROOT = Path(__file__).resolve().parents[2]
PLATFORM_SRC = REPO_ROOT / "apps" / "toolchain-platform" / "src"
if str(PLATFORM_SRC) not in sys.path:
    sys.path.insert(0, str(PLATFORM_SRC))

import toolchain_platform  # noqa: E402
from toolchain_platform.errors import PlatformError  # noqa: E402
from toolchain_platform.execution.docker import DockerClient  # noqa: E402
from toolchain_platform.execution.resources import ResourceLedger  # noqa: E402
from toolchain_platform.execution.workspace import NamedVolumeWorkspace  # noqa: E402


def _check_python_isolation() -> dict[str, Any]:
    std_file = Path(stdlib_platform.__file__ or "").resolve()
    repo_root = REPO_ROOT.resolve()
    shadowed = repo_root in std_file.parents
    return {
        "ok": (not shadowed) and bool(stdlib_platform.system()),
        "stdlib_platform_file": str(std_file),
        "system": stdlib_platform.system(),
        "toolchain_platform_version": toolchain_platform.__version__,
    }


def _pick_probe_image(docker: DockerClient, explicit_image: str | None) -> str:
    if explicit_image:
        return explicit_image
    proc = docker._run_cli(["images", "--format", "{{.Repository}}:{{.Tag}}"], timeout=15, check=False)
    candidates = [
        line.strip()
        for line in (proc.stdout or "").splitlines()
        if line.strip() and "<none>" not in line
    ]
    preferred = ("alpine", "debian", "ubuntu", "busybox")
    for keyword in preferred:
        for img in candidates:
            if keyword in img.lower():
                return img
    if candidates:
        return candidates[0]
    return "debian:bookworm-slim"


def _check_volume_roundtrip(docker: DockerClient, image: str) -> dict[str, Any]:
    job_id = f"doctor-vol-{uuid.uuid4().hex[:8]}"
    workspace = NamedVolumeWorkspace(docker, job_id=job_id)
    marker = f"probe-{uuid.uuid4().hex}"
    try:
        workspace.create()
        with tempfile.TemporaryDirectory(prefix="tc-doctor-") as tmp:
            tmp_dir = Path(tmp)
            archive_path = tmp_dir / "seed.tar"
            payload_file = tmp_dir / "probe.txt"
            payload_file.write_text(marker, encoding="utf-8")
            with tarfile.open(archive_path, "w") as tf:
                tf.add(payload_file, arcname="probe.txt")

            workspace.seed_tar_archive(archive_path, target_subdir="roundtrip", helper_image=image)
            out_dir = tmp_dir / "exported"
            workspace.export_path(
                relative_path="roundtrip/probe.txt",
                host_destination=out_dir / "probe.txt",
                helper_image=image,
            )
            exported_text = (out_dir / "probe.txt").read_text(encoding="utf-8").strip()
            return {"ok": exported_text == marker, "image": image, "volume": workspace.volume_name}
    finally:
        cleanup = docker.cleanup_job_resources(job_id)
        if not cleanup["all_cleaned"]:
            raise RuntimeError(f"命名卷清理未完成: {cleanup}")


def _check_container_cancel(docker: DockerClient, image: str) -> dict[str, Any]:
    job_id = f"doctor-cancel-{uuid.uuid4().hex[:8]}"
    cancel_event = threading.Event()
    timer = threading.Timer(0.6, cancel_event.set)
    started = time.monotonic()
    timer.start()
    try:
        result = docker.run_container(
            name=f"tc-doctor-cancel-{job_id[-6:]}",
            image=image,
            entrypoint="/bin/sh",
            command=["-lc", "sleep 30"],
            job_id=job_id,
            stage_job_id="doctor-cancel",
            timeout_seconds=15,
            cancel_event=cancel_event,
        )
    finally:
        timer.cancel()
        cleanup = docker.cleanup_job_resources(job_id)

    elapsed = round(time.monotonic() - started, 2)
    return {
        "ok": result.cancelled and cleanup["all_cleaned"] and elapsed < 10.0,
        "cancelled": result.cancelled,
        "elapsed_seconds": elapsed,
        "cleanup": cleanup,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="检查平台运行环境与 Docker 执行平面")
    parser.add_argument("--docker", action="store_true", help="检查 Docker Linux 后端与 Buildx")
    parser.add_argument("--workspace-volume", action="store_true", help="实测命名卷导入与导出闭环")
    parser.add_argument("--cancel", action="store_true", help="实测运行中容器的真实停止与清理")
    parser.add_argument("--probe-image", default=None, help="命名卷与取消探针使用的本地 Linux 镜像")
    args = parser.parse_args()

    report: dict[str, Any] = {"python_isolation": _check_python_isolation()}
    all_ok = bool(report["python_isolation"]["ok"])

    need_docker = args.docker or args.workspace_volume or args.cancel
    if need_docker:
        docker = DockerClient(installation_id="doctor-probe", ledger=ResourceLedger())
        try:
            engine = docker.probe_engine()
            report["docker_engine"] = {
                "ok": True,
                "client_version": engine.client_version,
                "server_version": engine.server_version,
                "server_os": engine.server_os,
                "server_arch": engine.server_arch,
                "buildx_version": engine.buildx_version,
            }
            probe_image = _pick_probe_image(docker, args.probe_image)
            if args.workspace_volume:
                vol_res = _check_volume_roundtrip(docker, probe_image)
                report["workspace_volume"] = vol_res
                all_ok = all_ok and bool(vol_res["ok"])
            if args.cancel:
                cancel_res = _check_container_cancel(docker, probe_image)
                report["container_cancel"] = cancel_res
                all_ok = all_ok and bool(cancel_res["ok"])
        except (PlatformError, Exception) as exc:
            report["docker_error"] = exc.to_dict() if isinstance(exc, PlatformError) else str(exc)
            all_ok = False

    report["overall_ok"] = all_ok
    sys.stdout.buffer.write((json.dumps(report, indent=2, ensure_ascii=False) + "\n").encode("utf-8", errors="replace"))
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
