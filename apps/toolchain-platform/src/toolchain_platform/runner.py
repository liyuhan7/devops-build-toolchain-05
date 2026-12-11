"""阶段 1 最小端到端执行骨架：配置校验 → 只读快照 → 现有 Dockerfile 构建 → 命名卷实跑与探测。"""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import shlex
import tarfile
import tempfile
import threading
from typing import Any
import uuid

from toolchain_platform.config import ProjectSpecV1
from toolchain_platform.errors import ExecutionError
from toolchain_platform.execution.docker import DockerClient
from toolchain_platform.execution.resources import ResourceLedger
from toolchain_platform.execution.workspace import NamedVolumeWorkspace
from toolchain_platform.repository import GitRepositoryManager


@dataclass(frozen=True)
class SmokeExecutionResult:
    trace_id: str
    job_id: str
    configuration_id: str
    config_hash: str
    base_commit: str
    target_commit: str
    base_manifest_sha256: str
    target_manifest_sha256: str
    changed_paths: list[str]
    project_image_id: str
    project_image_tag: str
    build_exit_code: int
    test_exit_code: int
    make_version: str
    strace_available: bool
    cleanup_report: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "trace_id": self.trace_id,
            "job_id": self.job_id,
            "configuration_id": self.configuration_id,
            "config_hash": self.config_hash,
            "base_commit": self.base_commit,
            "target_commit": self.target_commit,
            "base_manifest_sha256": self.base_manifest_sha256,
            "target_manifest_sha256": self.target_manifest_sha256,
            "changed_paths": self.changed_paths,
            "project_image_id": self.project_image_id,
            "project_image_tag": self.project_image_tag,
            "build_exit_code": self.build_exit_code,
            "test_exit_code": self.test_exit_code,
            "make_version": self.make_version,
            "strace_available": self.strace_available,
            "cleanup_report": self.cleanup_report,
        }


def _extract_tar_safely(archive_path: Path, dest_dir: Path) -> None:
    """将 Git archive 解压到临时构建上下文，阻断越界路径条目。"""
    dest_resolved = dest_dir.resolve()
    with tarfile.open(archive_path, "r") as tf:
        for member in tf.getmembers():
            target_path = (dest_resolved / member.name).resolve()
            if target_path != dest_resolved and dest_resolved not in target_path.parents:
                raise ExecutionError("UNSAFE_ARCHIVE_ENTRY", f"归档包含非法越界路径: {member.name}")
        tf.extractall(dest_resolved)


class Stage1SmokeRunner:
    """以 existing_dockerfile 模式验证统一配置、只读快照与命名卷容器闭环。"""

    def __init__(
        self,
        *,
        data_dir: Path,
        installation_id: str = "local-dev",
        allowed_local_roots: list[Path] | None = None,
    ) -> None:
        self.data_dir = Path(data_dir).resolve()
        self.installation_id = installation_id
        self.repo_manager = GitRepositoryManager(
            self.data_dir / "git-cache",
            allowed_local_roots=allowed_local_roots,
        )

    def run(
        self,
        spec: ProjectSpecV1,
        *,
        output_dir: Path | None = None,
        cancel_event: threading.Event | None = None,
    ) -> SmokeExecutionResult:
        if spec.draft.mode != "existing_dockerfile":
            raise ExecutionError(
                "MODE_NOT_ENABLED_IN_STAGE1",
                f"最小执行骨架当前仅运行 existing_dockerfile 模式，收到: {spec.draft.mode}",
                phase="draft",
            )

        trace_id = f"trace-{uuid.uuid4().hex[:16]}"
        job_id = f"job-{uuid.uuid4().hex[:16]}"
        ledger = ResourceLedger(self.data_dir / "ledgers" / f"{job_id}.json")
        docker = DockerClient(installation_id=self.installation_id, ledger=ledger)
        docker.probe_engine()

        prepared = self.repo_manager.prepare(spec, snapshot_dir=self.data_dir / "snapshots" / job_id)
        image_tag = f"toolchain-smoke/{spec.name.lower()}:{job_id[-8:]}"
        dockerfile_rel = spec.draft.dockerfile_path or "Dockerfile"

        with tempfile.TemporaryDirectory(prefix=f"tc-ctx-{job_id[-6:]}-") as tmp_ctx:
            ctx_root = Path(tmp_ctx)
            _extract_tar_safely(prepared.target_archive, ctx_root)
            context_dir = (ctx_root / spec.draft.docker_context).resolve()
            dockerfile_abs = (ctx_root / dockerfile_rel).resolve()
            if not dockerfile_abs.is_file():
                raise ExecutionError(
                    "DOCKERFILE_NOT_FOUND",
                    f"目标提交 {spec.source.target_commit} 中未找到 Dockerfile: {dockerfile_rel}",
                    phase="draft",
                )
            build_result = docker.build_image(
                context_dir=context_dir,
                dockerfile_path=dockerfile_abs,
                tag=image_tag,
                target=spec.draft.docker_target,
                timeout_seconds=spec.draft.total_timeout_seconds,
                cancel_event=cancel_event,
            )
            if build_result.cancelled:
                raise ExecutionError("JOB_CANCELLED", "镜像构建阶段已响应取消", phase="draft")

        workspace = NamedVolumeWorkspace(docker, job_id=job_id)
        try:
            workspace.create()
            workspace.seed_tar_archive(
                prepared.base_archive,
                target_subdir="c0",
                helper_image=build_result.image_id,
            )
            workspace.seed_tar_archive(
                prepared.target_archive,
                target_subdir="c1",
                helper_image=build_result.image_id,
            )

            workdir_suffix = "" if spec.build.workdir == "." else f"/{spec.build.workdir}"
            c1_workdir = f"/workspace/c1{workdir_suffix}"

            # 1. 探测容器内 GNU Make 与 strace 可用性
            probe = docker.run_container(
                name=f"tc-probe-{job_id[-8:]}",
                image=build_result.image_id,
                entrypoint="/bin/sh",
                command=[
                    "-lc",
                    "make --version | head -n 1; if command -v strace >/dev/null 2>&1; then echo STRACE_OK; else echo STRACE_MISSING; fi",
                ],
                job_id=job_id,
                stage_job_id=f"{job_id}-probe",
                volume_mounts=[(workspace.volume_name, "/workspace")],
                workdir=c1_workdir,
                network="none",
                cap_add=["SYS_PTRACE"],
                timeout_seconds=60,
                cancel_event=cancel_event,
            )
            probe_lines = [line.strip() for line in probe.stdout.splitlines() if line.strip()]
            make_version = probe_lines[0] if probe_lines else ""
            strace_available = "STRACE_OK" in probe_lines

            # 2. 在无网络命名卷容器内实际执行项目构建与测试命令
            build_parts: list[str] = ["set -e"]
            if spec.build.prepare_command:
                build_parts.append(shlex.join(spec.build.prepare_command))
            if spec.build.clean_command:
                build_parts.append(shlex.join(spec.build.clean_command))
            build_parts.append(shlex.join(spec.build.command))
            build_run = docker.run_container(
                name=f"tc-build-{job_id[-8:]}",
                image=build_result.image_id,
                entrypoint="/bin/sh",
                command=["-lc", " && ".join(build_parts)],
                job_id=job_id,
                stage_job_id=f"{job_id}-build",
                volume_mounts=[(workspace.volume_name, "/workspace")],
                workdir=c1_workdir,
                network="none",
                env=spec.build.environment,
                timeout_seconds=spec.build.timeout_seconds,
                cancel_event=cancel_event,
            )
            if build_run.exit_code != 0:
                raise ExecutionError(
                    "PROJECT_BUILD_FAILED",
                    f"项目构建命令执行失败 (exit={build_run.exit_code})",
                    phase="build",
                    details={"stdout_tail": build_run.stdout[-2000:], "stderr_tail": build_run.stderr[-2000:]},
                )

            test_run = docker.run_container(
                name=f"tc-test-{job_id[-8:]}",
                image=build_result.image_id,
                entrypoint="/bin/sh",
                command=["-lc", shlex.join(spec.build.test_command)],
                job_id=job_id,
                stage_job_id=f"{job_id}-test",
                volume_mounts=[(workspace.volume_name, "/workspace")],
                workdir=c1_workdir,
                network="none",
                env=spec.build.environment,
                timeout_seconds=spec.build.timeout_seconds,
                cancel_event=cancel_event,
            )
            if test_run.exit_code != 0:
                raise ExecutionError(
                    "PROJECT_TEST_FAILED",
                    f"项目测试命令执行失败 (exit={test_run.exit_code})",
                    phase="test",
                    details={"stdout_tail": test_run.stdout[-2000:], "stderr_tail": test_run.stderr[-2000:]},
                )
        finally:
            cleanup_report = docker.cleanup_job_resources(job_id)

        result = SmokeExecutionResult(
            trace_id=trace_id,
            job_id=job_id,
            configuration_id=spec.configuration_id(),
            config_hash=spec.config_hash(),
            base_commit=spec.source.base_commit,
            target_commit=spec.source.target_commit,
            base_manifest_sha256=prepared.base_manifest.manifest_sha256,
            target_manifest_sha256=prepared.target_manifest.manifest_sha256,
            changed_paths=list(prepared.diff.changed_paths),
            project_image_id=build_result.image_id,
            project_image_tag=build_result.image_tag,
            build_exit_code=build_run.exit_code,
            test_exit_code=test_run.exit_code,
            make_version=make_version,
            strace_available=strace_available,
            cleanup_report=cleanup_report,
        )
        if output_dir:
            output_dir.mkdir(parents=True, exist_ok=True)
            (output_dir / "smoke_result.json").write_text(
                json.dumps(result.to_dict(), indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
        return result
