"""跨平台 Docker-out-of-Docker 客户端封装，支持资源登记、隔离执行与真实取消。"""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
from typing import Any

from toolchain_platform.errors import ExecutionError
from toolchain_platform.execution.resources import (
    ExecutionResourceRecord,
    ResourceLedger,
    build_ownership_labels,
)

SENSITIVE_ENV_PREFIXES = ("DRAFT_LLM_",)


@dataclass(frozen=True)
class DockerEngineInfo:
    client_version: str
    server_version: str
    server_os: str
    server_arch: str
    buildx_version: str | None
    supports_buildx_container_driver: bool


@dataclass(frozen=True)
class ContainerRunResult:
    container_name: str
    exit_code: int
    stdout: str
    stderr: str
    timed_out: bool = False
    cancelled: bool = False


@dataclass(frozen=True)
class ImageBuildResult:
    image_id: str
    image_tag: str
    stdout: str
    stderr: str
    cancel_mode: str
    cancelled: bool = False


class DockerClient:
    """封装 Docker CLI 调用，强制剔除模型密钥变量并执行资源入账与清理。"""

    def __init__(
        self,
        *,
        installation_id: str = "local-dev",
        ledger: ResourceLedger | None = None,
        docker_executable: str = "docker",
    ) -> None:
        self.installation_id = installation_id
        self.ledger = ledger or ResourceLedger()
        self.docker_executable = docker_executable

    def _sanitized_env(self) -> dict[str, str]:
        """剔除模型 API 密钥相关环境变量，避免传入任何 Docker 子进程。"""
        return {
            key: value
            for key, value in os.environ.items()
            if not key.upper().startswith(SENSITIVE_ENV_PREFIXES)
        }

    def _run_cli(
        self,
        args: list[str],
        *,
        timeout: int = 60,
        input_bytes: bytes | None = None,
        binary_output: bool = False,
        check: bool = True,
    ) -> subprocess.CompletedProcess[Any]:
        cmd = [self.docker_executable, *args]
        try:
            proc = subprocess.run(
                cmd,
                env=self._sanitized_env(),
                input=input_bytes,
                capture_output=True,
                timeout=timeout,
                text=not binary_output,
                encoding=None if binary_output else "utf-8",
                errors=None if binary_output else "replace",
            )
        except FileNotFoundError as exc:
            raise ExecutionError("DOCKER_CLI_NOT_FOUND", f"未找到 Docker CLI: {self.docker_executable}") from exc
        except subprocess.TimeoutExpired as exc:
            raise ExecutionError(
                "DOCKER_CLI_TIMEOUT",
                f"Docker 命令超时: {' '.join(args)}",
                retryable=True,
            ) from exc

        if check and proc.returncode != 0:
            stderr = proc.stderr.decode("utf-8", errors="replace") if binary_output else (proc.stderr or "")
            raise ExecutionError(
                "DOCKER_COMMAND_FAILED",
                f"Docker 命令失败 (exit={proc.returncode}): {stderr.strip()}",
                details={"args": args, "exit_code": proc.returncode, "stderr": stderr.strip()},
            )
        return proc

    def probe_engine(self) -> DockerEngineInfo:
        """探测 Docker Engine 连通性、后端系统架构与 Buildx 版本。"""
        proc = self._run_cli(
            ["version", "--format", "{{json .}}"],
            timeout=15,
            check=False,
        )
        if proc.returncode != 0:
            raise ExecutionError(
                "DOCKER_DAEMON_UNAVAILABLE",
                f"无法连接 Docker Daemon: {(proc.stderr or proc.stdout).strip()}",
                retryable=True,
            )
        data = json.loads(proc.stdout)
        server = data.get("Server") or {}
        client = data.get("Client") or {}
        if not server:
            raise ExecutionError(
                "DOCKER_DAEMON_UNAVAILABLE",
                "Docker Daemon 未运行或未返回服务端信息",
                retryable=True,
            )
        server_os = str(server.get("Os") or "")
        if server_os.lower() != "linux":
            raise ExecutionError(
                "UNSUPPORTED_DOCKER_BACKEND",
                f"分析执行平面要求 Linux 容器后端，当前为: {server_os}",
            )

        bx = self._run_cli(["buildx", "version"], timeout=10, check=False)
        buildx_version = bx.stdout.strip() if bx.returncode == 0 else None
        return DockerEngineInfo(
            client_version=str(client.get("Version") or ""),
            server_version=str(server.get("Version") or ""),
            server_os=server_os,
            server_arch=str(server.get("Arch") or ""),
            buildx_version=buildx_version,
            supports_buildx_container_driver=bool(buildx_version),
        )

    def create_volume(self, name: str, *, job_id: str) -> ExecutionResourceRecord:
        labels = build_ownership_labels(
            installation_id=self.installation_id,
            job_id=job_id,
            resource_type="volume",
        )
        args = ["volume", "create"]
        for key, value in labels.items():
            args.extend(["--label", f"{key}={value}"])
        args.append(name)
        self._run_cli(args, timeout=30)
        return self.ledger.register(
            job_id=job_id,
            resource_type="volume",
            external_id=name,
            ownership_labels=labels,
        )

    def remove_volume(self, name: str, *, record_id: str | None = None) -> bool:
        proc = self._run_cli(["volume", "rm", "-f", name], timeout=30, check=False)
        ok = proc.returncode == 0 or "no such volume" in (proc.stderr or "").lower()
        if record_id:
            self.ledger.update_status(
                record_id,
                "CLEANED" if ok else "CLEANUP_PENDING",
                last_error=None if ok else (proc.stderr or "").strip(),
            )
        return ok

    def create_container(
        self,
        *,
        name: str,
        image: str,
        command: list[str],
        job_id: str,
        stage_job_id: str | None = None,
        volume_mounts: list[tuple[str, str]] | None = None,
        workdir: str | None = None,
        network: str = "none",
        entrypoint: str | None = None,
        env: dict[str, str] | None = None,
        cap_add: list[str] | None = None,
        memory_limit: str = "2g",
        cpus_limit: str = "2.0",
        pids_limit: int = 256,
    ) -> ExecutionResourceRecord:
        """先创建容器并登记至资源账本，再由调用方启动，避免崩溃窗口泄漏容器。"""
        labels = build_ownership_labels(
            installation_id=self.installation_id,
            job_id=job_id,
            stage_job_id=stage_job_id,
            resource_type="container",
        )
        args = ["create", "--name", name, "--init", "--network", network]
        if memory_limit:
            args.extend(["--memory", memory_limit])
        if cpus_limit:
            args.extend(["--cpus", cpus_limit])
        if pids_limit > 0:
            args.extend(["--pids-limit", str(pids_limit)])
        if workdir:
            args.extend(["--workdir", workdir])
        if entrypoint is not None:
            args.extend(["--entrypoint", entrypoint])
        for key, value in labels.items():
            args.extend(["--label", f"{key}={value}"])
        for src_vol, dst_path in volume_mounts or []:
            args.extend(["--mount", f"type=volume,src={src_vol},dst={dst_path}"])
        for cap in cap_add or []:
            args.extend(["--cap-add", cap])
        for key, value in (env or {}).items():
            if key.upper().startswith(SENSITIVE_ENV_PREFIXES):
                raise ExecutionError("FORBIDDEN_CONTAINER_ENV", f"禁止向容器注入敏感环境变量: {key}")
            args.extend(["-e", f"{key}={value}"])
        args.append(image)
        args.extend(command)

        proc = self._run_cli(args, timeout=30)
        container_id = proc.stdout.strip() or name
        return self.ledger.register(
            job_id=job_id,
            stage_job_id=stage_job_id,
            resource_type="container",
            external_id=name,
            ownership_labels={**labels, "toolchain.container_id": container_id[:12]},
        )

    def stop_and_remove_container(
        self,
        name: str,
        *,
        record_id: str | None = None,
        grace_seconds: int = 5,
    ) -> bool:
        """先温和停止容器，超时强杀并删除，最后核实容器已从 Daemon 消失。"""
        self._run_cli(["stop", "-t", str(grace_seconds), name], timeout=grace_seconds + 15, check=False)
        rm_proc = self._run_cli(["rm", "-f", name], timeout=30, check=False)
        inspect = self._run_cli(["inspect", name], timeout=10, check=False)
        gone = inspect.returncode != 0
        if record_id:
            self.ledger.update_status(
                record_id,
                "CLEANED" if gone else "CLEANUP_PENDING",
                last_error=None if gone else (rm_proc.stderr or "容器清理未确认").strip(),
            )
        return gone

    def run_container(
        self,
        *,
        name: str,
        image: str,
        command: list[str],
        job_id: str,
        stage_job_id: str | None = None,
        volume_mounts: list[tuple[str, str]] | None = None,
        workdir: str | None = None,
        network: str = "none",
        entrypoint: str | None = None,
        env: dict[str, str] | None = None,
        cap_add: list[str] | None = None,
        timeout_seconds: int = 600,
        cancel_event: threading.Event | None = None,
        remove_after: bool = True,
    ) -> ContainerRunResult:
        """以 create→register→start→wait/cancel→cleanup 生命周期运行受控容器。"""
        record = self.create_container(
            name=name,
            image=image,
            command=command,
            job_id=job_id,
            stage_job_id=stage_job_id,
            volume_mounts=volume_mounts,
            workdir=workdir,
            network=network,
            entrypoint=entrypoint,
            env=env,
            cap_add=cap_add,
        )
        self.ledger.update_status(record.resource_id, "RUNNING")

        # 使用临时文件承接子进程输出，彻底避免大日志写满 OS 管道缓冲区导致 poll 循环死锁
        with tempfile.TemporaryFile(mode="w+b") as out_fh, tempfile.TemporaryFile(mode="w+b") as err_fh:
            proc = subprocess.Popen(
                [self.docker_executable, "start", "--attach", name],
                env=self._sanitized_env(),
                stdout=out_fh,
                stderr=err_fh,
            )
            timed_out = False
            cancelled = False
            deadline = time.monotonic() + timeout_seconds

            try:
                while True:
                    if proc.poll() is not None:
                        break
                    if cancel_event is not None and cancel_event.is_set():
                        cancelled = True
                        # 真正向 Docker Daemon 发出停止与删除命令，避免孤儿容器继续在后台运行
                        self.stop_and_remove_container(name, record_id=record.resource_id, grace_seconds=3)
                        break
                    if time.monotonic() >= deadline:
                        timed_out = True
                        self.stop_and_remove_container(name, record_id=record.resource_id, grace_seconds=3)
                        break
                    time.sleep(0.15)

                try:
                    proc.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=10)
                exit_code = proc.returncode if proc.returncode is not None else -1
            finally:
                if remove_after:
                    self.stop_and_remove_container(name, record_id=record.resource_id, grace_seconds=3)

            out_fh.seek(0)
            err_fh.seek(0)
            stdout = out_fh.read().decode("utf-8", errors="replace")
            stderr = err_fh.read().decode("utf-8", errors="replace")

        return ContainerRunResult(
            container_name=name,
            exit_code=exit_code,
            stdout=stdout,
            stderr=stderr,
            timed_out=timed_out,
            cancelled=cancelled,
        )

    def copy_to_container(self, local_path: Path, container_name: str, container_dest: str) -> None:
        self._run_cli(["cp", str(local_path), f"{container_name}:{container_dest}"], timeout=120)

    def copy_from_container(self, container_name: str, container_src: str, local_dest: Path) -> None:
        local_dest.parent.mkdir(parents=True, exist_ok=True)
        self._run_cli(["cp", f"{container_name}:{container_src}", str(local_dest)], timeout=120)

    def build_image(
        self,
        *,
        context_dir: Path,
        dockerfile_path: Path,
        tag: str,
        target: str | None = None,
        timeout_seconds: int = 900,
        cancel_event: threading.Event | None = None,
    ) -> ImageBuildResult:
        """从客户端可见目录流式上传上下文构建镜像，无需宿主机 bind 路径映射。"""
        args = ["build", "-f", str(dockerfile_path), "-t", tag]
        if target:
            args.extend(["--target", target])
        args.append(str(context_dir))

        # 使用临时文件承接构建日志，防止 apt-get/编译大输出撑爆 PIPE 缓冲区死锁
        with tempfile.TemporaryFile(mode="w+b") as out_fh, tempfile.TemporaryFile(mode="w+b") as err_fh:
            proc = subprocess.Popen(
                [self.docker_executable, *args],
                env=self._sanitized_env(),
                stdout=out_fh,
                stderr=err_fh,
            )
            cancelled = False
            timed_out = False
            deadline = time.monotonic() + timeout_seconds

            while proc.poll() is None:
                if cancel_event is not None and cancel_event.is_set():
                    cancelled = True
                    proc.terminate()
                    break
                if time.monotonic() >= deadline:
                    timed_out = True
                    proc.terminate()
                    break
                time.sleep(0.2)

            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=10)

            out_fh.seek(0)
            err_fh.seek(0)
            stdout = out_fh.read().decode("utf-8", errors="replace")
            stderr = err_fh.read().decode("utf-8", errors="replace")

        if cancelled:
            return ImageBuildResult(
                image_id="",
                image_tag=tag,
                stdout=stdout,
                stderr=stderr,
                cancel_mode="cli_signal_terminate",
                cancelled=True,
            )
        if timed_out:
            raise ExecutionError(
                "BUILD_TIMEOUT",
                f"镜像构建超时 ({timeout_seconds}s)",
                phase="draft",
                details={"tag": tag, "stderr_tail": stderr[-2000:]},
            )
        if proc.returncode != 0:
            raise ExecutionError(
                "IMAGE_BUILD_FAILED",
                f"Docker 镜像构建失败 (exit={proc.returncode})",
                phase="draft",
                details={"tag": tag, "exit_code": proc.returncode, "stderr_tail": stderr[-4000:]},
            )

        inspect = self._run_cli(["image", "inspect", "--format", "{{.Id}}", tag], timeout=15)
        return ImageBuildResult(
            image_id=inspect.stdout.strip(),
            image_tag=tag,
            stdout=stdout,
            stderr=stderr,
            cancel_mode="cli_signal_terminate",
            cancelled=False,
        )

    def cleanup_job_resources(self, job_id: str) -> dict[str, Any]:
        """按账本与 Docker Label 双向清理某任务遗留容器与命名卷，返回清理核验结果。"""
        cleaned: list[str] = []
        pending: list[str] = []

        # 优先按标签反查可能处于 create 后未入账窗口的容器
        label_filter = [
            "ps",
            "-a",
            "--filter",
            f"label=toolchain.installation={self.installation_id}",
            "--filter",
            f"label=toolchain.job={job_id}",
            "--format",
            "{{.Names}}",
        ]
        probe = self._run_cli(label_filter, timeout=15, check=False)
        discovered_containers = (
            [line.strip() for line in probe.stdout.splitlines() if line.strip()]
            if probe.returncode == 0
            else []
        )

        recorded = self.ledger.list_by_job(job_id)
        recorded_by_ext = {rec.external_id: rec for rec in recorded}

        for name in discovered_containers:
            rec = recorded_by_ext.get(name)
            ok = self.stop_and_remove_container(name, record_id=rec.resource_id if rec else None)
            (cleaned if ok else pending).append(f"container:{name}")

        for rec in recorded:
            if rec.lifecycle_status == "CLEANED":
                continue
            if rec.resource_type == "container":
                ok = self.stop_and_remove_container(rec.external_id, record_id=rec.resource_id)
                (cleaned if ok else pending).append(f"container:{rec.external_id}")
            elif rec.resource_type == "volume":
                ok = self.remove_volume(rec.external_id, record_id=rec.resource_id)
                (cleaned if ok else pending).append(f"volume:{rec.external_id}")

        return {
            "job_id": job_id,
            "cleaned": sorted(set(cleaned)),
            "pending": sorted(set(pending)),
            "all_cleaned": len(pending) == 0,
        }
