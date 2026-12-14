"""执行资源账本与统一所有权 Label 管理，支撑真实取消与重启清理。"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import threading
from typing import Any, Literal
import uuid

ResourceType = Literal["container", "volume", "builder"]
LifecycleStatus = Literal["REGISTERED", "RUNNING", "CLEANED", "CLEANUP_PENDING"]


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def build_ownership_labels(
    *,
    installation_id: str,
    job_id: str,
    resource_type: ResourceType,
    stage_job_id: str | None = None,
) -> dict[str, str]:
    """为平台创建的 Docker 资源生成统一所有权标签，用于精确识别与恢复清理。"""
    labels = {
        "toolchain.managed": "true",
        "toolchain.installation": installation_id,
        "toolchain.job": job_id,
        "toolchain.resource_type": resource_type,
    }
    if stage_job_id:
        labels["toolchain.stage"] = stage_job_id
    return labels


@dataclass
class ExecutionResourceRecord:
    resource_id: str
    job_id: str
    stage_job_id: str | None
    resource_type: ResourceType
    external_id: str
    ownership_labels: dict[str, str]
    lifecycle_status: LifecycleStatus = "REGISTERED"
    created_at: str = field(default_factory=utc_now_iso)
    cleaned_at: str | None = None
    last_error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class ResourceLedger:
    """线程安全的执行资源账本，支持可选 JSON 持久化并在容器启动前先入账。"""

    def __init__(self, persist_path: Path | None = None) -> None:
        self._lock = threading.Lock()
        self._records: dict[str, ExecutionResourceRecord] = {}
        self._persist_path = persist_path
        if persist_path and persist_path.is_file():
            self._load()

    def _load(self) -> None:
        assert self._persist_path is not None
        raw = json.loads(self._persist_path.read_text(encoding="utf-8"))
        for item in raw.get("resources", []):
            rec = ExecutionResourceRecord(**item)
            self._records[rec.resource_id] = rec

    def _flush_unlocked(self) -> None:
        if not self._persist_path:
            return
        self._persist_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._persist_path.with_suffix(self._persist_path.suffix + ".tmp")
        payload = {"resources": [rec.to_dict() for rec in self._records.values()]}
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self._persist_path)

    def register(
        self,
        *,
        job_id: str,
        resource_type: ResourceType,
        external_id: str,
        ownership_labels: dict[str, str],
        stage_job_id: str | None = None,
    ) -> ExecutionResourceRecord:
        record = ExecutionResourceRecord(
            resource_id=f"res-{uuid.uuid4().hex[:12]}",
            job_id=job_id,
            stage_job_id=stage_job_id,
            resource_type=resource_type,
            external_id=external_id,
            ownership_labels=dict(ownership_labels),
        )
        with self._lock:
            self._records[record.resource_id] = record
            self._flush_unlocked()
        return record

    def update_status(
        self,
        resource_id: str,
        status: LifecycleStatus,
        *,
        last_error: str | None = None,
    ) -> None:
        with self._lock:
            rec = self._records[resource_id]
            rec.lifecycle_status = status
            rec.last_error = last_error
            if status == "CLEANED":
                rec.cleaned_at = utc_now_iso()
            self._flush_unlocked()

    def list_by_job(self, job_id: str) -> list[ExecutionResourceRecord]:
        with self._lock:
            return [rec for rec in self._records.values() if rec.job_id == job_id]

    def list_uncleaned(self, job_id: str | None = None) -> list[ExecutionResourceRecord]:
        with self._lock:
            return [
                rec
                for rec in self._records.values()
                if rec.lifecycle_status != "CLEANED" and (job_id is None or rec.job_id == job_id)
            ]
