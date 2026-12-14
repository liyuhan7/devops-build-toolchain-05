"""阶段任务到公共 Job 契约投影器：保持公共根字段与终态枚举完全兼容。"""

from __future__ import annotations

from typing import Any

PUBLIC_JOB_STATUSES = frozenset({"QUEUED", "RUNNING", "SUCCEEDED", "FAILED", "CANCELLED"})


def stage_to_public_job_view(job: dict[str, Any], stage: dict[str, Any]) -> dict[str, Any]:
    """将单个工具阶段映射为公共 Job 契约结构，由 stage_job_id 充当工具生产者标识。"""
    raw_status = str(stage["status"])
    public_status = raw_status if raw_status in PUBLIC_JOB_STATUSES else "FAILED"
    stage_artifacts = [
        {
            "artifact_id": art["artifact_id"],
            "kind": art["kind"],
            "uri": f"/v1/artifacts/{art['artifact_id']}/download",
            "media_type": art["media_type"],
            "sha256": art["sha256"],
            "size_bytes": art["size_bytes"],
            "produced_by_job_id": art["stage_job_id"],
            "source_commit": art["source_commit"],
            "configuration_id": art["configuration_id"],
        }
        for art in job.get("artifacts", [])
        if art["stage_job_id"] == stage["stage_job_id"]
    ]
    payload: dict[str, Any] = {
        "contract_version": "1.0.0",
        "job_id": stage["stage_job_id"],
        "trace_id": job["trace_id"],
        "job_type": stage["job_type"] or "DRAFT",
        "status": public_status,
        "created_at": stage.get("started_at") or job["created_at"],
        "updated_at": stage.get("finished_at") or stage.get("started_at") or job["created_at"],
        "output_artifacts": stage_artifacts,
    }
    if stage.get("error"):
        payload["error"] = stage["error"]
    return payload
