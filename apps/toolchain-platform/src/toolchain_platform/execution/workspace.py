"""基于 Docker 命名卷的跨平台隔离工作区，彻底消除宿主机 bind 路径错配。"""

from __future__ import annotations

from pathlib import Path
import uuid

from toolchain_platform.errors import ExecutionError
from toolchain_platform.execution.docker import DockerClient
from toolchain_platform.execution.resources import ExecutionResourceRecord


class NamedVolumeWorkspace:
    """管理单个流水线任务专属的 Docker 命名卷与源码/产物进出流。"""

    def __init__(
        self,
        docker: DockerClient,
        *,
        job_id: str,
        mount_root: str = "/workspace",
    ) -> None:
        self.docker = docker
        self.job_id = job_id
        self.mount_root = mount_root.rstrip("/")
        safe_job = "".join(ch if ch.isalnum() or ch in ("-", "_") else "-" for ch in job_id).lower()
        safe_install = "".join(
            ch if ch.isalnum() or ch in ("-", "_") else "-" for ch in docker.installation_id
        ).lower()
        self.volume_name = f"{safe_install}_{safe_job}_workspace"
        self._volume_record: ExecutionResourceRecord | None = None

    def create(self) -> str:
        self._volume_record = self.docker.create_volume(self.volume_name, job_id=self.job_id)
        return self.volume_name

    def destroy(self) -> bool:
        return self.docker.remove_volume(
            self.volume_name,
            record_id=self._volume_record.resource_id if self._volume_record else None,
        )

    def seed_tar_archive(
        self,
        archive_path: Path,
        *,
        target_subdir: str,
        helper_image: str,
    ) -> str:
        """通过无网络临时容器将 git archive tar 归档无损解压至命名卷内目标子目录。"""
        if not archive_path.is_file():
            raise ExecutionError("ARCHIVE_NOT_FOUND", f"源码归档不存在: {archive_path}")

        clean_sub = target_subdir.strip("/")
        dest_dir = f"{self.mount_root}/{clean_sub}" if clean_sub else self.mount_root
        helper_name = f"tc-seed-{uuid.uuid4().hex[:10]}"
        script = (
            f"set -e; rm -rf '{dest_dir}' && mkdir -p '{dest_dir}' && "
            f"tar -xf /tmp/source.tar -C '{dest_dir}'"
        )
        record = self.docker.create_container(
            name=helper_name,
            image=helper_image,
            command=["-lc", script],
            entrypoint="/bin/sh",
            job_id=self.job_id,
            stage_job_id="workspace-seed",
            volume_mounts=[(self.volume_name, self.mount_root)],
            network="none",
        )
        try:
            self.docker.copy_to_container(archive_path, helper_name, "/tmp/source.tar")
            proc = self.docker._run_cli(["start", "--attach", helper_name], timeout=120, check=False)
            if proc.returncode != 0:
                raise ExecutionError(
                    "WORKSPACE_SEED_FAILED",
                    f"向命名卷导入源码归档失败: {(proc.stderr or proc.stdout).strip()}",
                    details={"volume": self.volume_name, "target_subdir": clean_sub},
                )
            return dest_dir
        finally:
            self.docker.stop_and_remove_container(helper_name, record_id=record.resource_id, grace_seconds=2)

    def export_path(
        self,
        *,
        relative_path: str,
        host_destination: Path,
        helper_image: str,
    ) -> Path:
        """从命名卷导出指定文件或目录到宿主机/控制平面目录。"""
        clean_rel = relative_path.strip("/")
        container_src = f"{self.mount_root}/{clean_rel}" if clean_rel else self.mount_root
        helper_name = f"tc-export-{uuid.uuid4().hex[:10]}"
        record = self.docker.create_container(
            name=helper_name,
            image=helper_image,
            command=["true"],
            entrypoint="/bin/sh",
            job_id=self.job_id,
            stage_job_id="workspace-export",
            volume_mounts=[(self.volume_name, self.mount_root)],
            network="none",
        )
        try:
            self.docker.copy_from_container(helper_name, container_src, host_destination)
            return host_destination
        finally:
            self.docker.stop_and_remove_container(helper_name, record_id=record.resource_id, grace_seconds=2)
