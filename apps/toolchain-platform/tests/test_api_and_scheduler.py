"""阶段 4 统一应用层、SQLite 持久化、幂等、取消、重试、重启恢复与安全报告测试。"""

from __future__ import annotations

import hashlib
from pathlib import Path
import threading
import time

from fastapi.testclient import TestClient

from toolchain_platform.api import create_app
from toolchain_platform.storage import PlatformStorage

BASE_SHA = "a" * 40
TARGET_SHA = "b" * 40


def _sample_spec() -> dict:
    return {
        "schema_version": "toolchain-project-1",
        "name": "calc-demo",
        "repository": {"kind": "local_git", "locator": "/imports/calc"},
        "source": {"base_commit": BASE_SHA, "target_commit": TARGET_SHA},
        "build": {
            "system": "gnu_make",
            "workdir": ".",
            "clean_command": ["make", "clean"],
            "command": ["make", "-j1", "all"],
            "test_command": ["make", "check"],
        },
        "draft": {"mode": "existing_dockerfile", "dockerfile_path": "Dockerfile"},
    }


class _SimulatedExecutor:
    """可控多阶段执行器，用于真实测试异步状态流转、产物发布、取消与报告。"""

    def __init__(self, *, sleep_step: float = 0.02) -> None:
        self.sleep_step = sleep_step

    def execute(self, *, job: dict, storage: PlatformStorage, cancel_event: threading.Event) -> dict:
        job_id = job["job_id"]
        for stage in job["stages"]:
            if cancel_event.is_set():
                return {"cancelled": True}
            sid = stage["stage_job_id"]
            storage.update_stage(sid, status="RUNNING")
            storage.append_log(job_id, sid, f"开始执行阶段 {stage['stage_name']}")
            for _ in range(5):
                if cancel_event.is_set():
                    storage.update_stage(sid, status="CANCELLED")
                    return {"cancelled": True}
                time.sleep(self.sleep_step)
            if stage["stage_name"] == "mdfixer_repair":
                patch_bytes = b"--- a/Makefile\n+++ b/Makefile\n@@ -1 +1 @@\n-a.o: a.c\n+a.o: a.c extra.h\n"
                storage.publish_artifact(
                    job_id=job_id,
                    stage_job_id=sid,
                    kind="REPAIR_PATCH",
                    filename="repair.patch",
                    content=patch_bytes,
                    media_type="text/x-diff",
                    source_commit=TARGET_SHA,
                    configuration_id="cfg-demo",
                    patch_sha256=hashlib.sha256(patch_bytes).hexdigest(),
                )
            storage.update_stage(sid, status="SUCCEEDED", result={"ok": True})
            storage.append_log(job_id, sid, f"完成阶段 {stage['stage_name']}")

        return {
            "configuration_id": "cfg-demo",
            "project_image_id": "sha256:" + "1" * 64,
            "analyzer_image_id": "sha256:" + "2" * 64,
            "analysis": {
                "analysis_mode": "incremental",
                "fallback_reason": None,
                "reused_targets": ["build/main.o"],
                "refreshed_targets": ["build/format.o"],
                "findings": [
                    {"category": "MISSING", "target": "build/format.o", "dependency": "include/version.h"},
                    {"category": "REDUNDANT", "target": "build/main.o", "dependency": "include/unused.h"},
                ],
                "delta": {
                    "introduced": [["MISSING", "build/format.o", "make", "include/version.h", None]],
                    "resolved": [],
                    "unchanged": [["REDUNDANT", "build/main.o", "make", "include/unused.h", None]],
                },
            },
            "repair": {
                "status": "PLANNED",
                "unified_diff": "--- a/Makefile\n+++ b/Makefile\n+<script>alert(1)</script>\n",
            },
            "verification": {
                "outcome": "ACCEPTED",
                "gates": {
                    "patch_applies": True,
                    "fresh_build": True,
                    "project_test": True,
                    "noop_make": True,
                    "header_freshness": True,
                    "full_recheck": True,
                },
            },
            "cleanup": {"all_cleaned": True},
        }


def _wait_terminal(client: TestClient, job_id: str, timeout: float = 5.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        resp = client.get(f"/v1/jobs/{job_id}")
        assert resp.status_code == 200
        data = resp.json()
        if data["status"] in ("SUCCEEDED", "FAILED", "CANCELLED"):
            return data
        time.sleep(0.05)
    raise AssertionError(f"任务 {job_id} 在超时内未进入终态")


def test_full_api_lifecycle_idempotency_artifacts_reports_and_retry(tmp_path: Path) -> None:
    app = create_app(data_dir=tmp_path / "data", executor=_SimulatedExecutor(sleep_step=0.01))
    with TestClient(app) as client:
        # 1. 创建与乐观并发更新项目
        proj_resp = client.post("/v1/projects", json=_sample_spec())
        assert proj_resp.status_code == 201
        project_id = proj_resp.json()["project_id"]

        conflict = client.patch(
            f"/v1/projects/{project_id}",
            json={"expected_version": 99, "spec": _sample_spec()},
        )
        assert conflict.status_code == 409

        # 2. 幂等键创建流水线任务：同 key 同参数返回同 job，不同参数返回 409
        job_resp1 = client.post(
            "/v1/pipeline-jobs",
            json={"project_id": project_id},
            headers={"Idempotency-Key": "idem-001"},
        )
        assert job_resp1.status_code == 202
        job_id = job_resp1.json()["job_id"]
        trace_id = job_resp1.json()["trace_id"]

        job_resp2 = client.post(
            "/v1/pipeline-jobs",
            json={"project_id": project_id},
            headers={"Idempotency-Key": "idem-001"},
        )
        assert job_resp2.status_code == 202
        assert job_resp2.json()["job_id"] == job_id

        idem_conflict = client.post(
            "/v1/pipeline-jobs",
            json={"project_id": project_id, "draft_mode": "auto"},
            headers={"Idempotency-Key": "idem-001"},
        )
        assert idem_conflict.status_code == 409

        # 3. 等待完成，核对报告、HTML XSS 转义、日志、产物下载与公共阶段映射
        finished = _wait_terminal(client, job_id)
        assert finished["status"] == "SUCCEEDED"
        assert len(finished["public_stage_jobs"]) == 4

        report_resp = client.get(f"/v1/jobs/{job_id}/report")
        assert report_resp.status_code == 200
        report = report_resp.json()
        assert report["trace_id"] == trace_id
        assert report["summary"]["missing_count"] == 1
        assert report["verification"]["outcome"] == "ACCEPTED"

        html_resp = client.get(f"/v1/jobs/{job_id}/report.html")
        assert html_resp.status_code == 200
        assert "<script>alert(1)</script>" not in html_resp.text
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html_resp.text

        logs_resp = client.get(f"/v1/jobs/{job_id}/logs")
        assert logs_resp.status_code == 200
        assert logs_resp.json()["total"] >= 10

        art_list = client.get(f"/v1/jobs/{job_id}/artifacts").json()["items"]
        assert len(art_list) == 1
        dl = client.get(f"/v1/artifacts/{art_list[0]['artifact_id']}/download")
        assert dl.status_code == 200
        assert hashlib.sha256(dl.content).hexdigest() == art_list[0]["sha256"]

        # 4. 重试：必须复用 trace_id 并生成全新 job_id 与 retry_of_job_id
        retry_resp = client.post(f"/v1/jobs/{job_id}/retry", json={"from_stage": "echecker_c1"})
        assert retry_resp.status_code == 202
        retried = retry_resp.json()
        assert retried["trace_id"] == trace_id
        assert retried["job_id"] != job_id
        assert retried["retry_of_job_id"] == job_id
        _wait_terminal(client, retried["job_id"])

        # 5. 单工具入口
        tool_resp = client.post("/v1/tools/buildchecker/jobs", json={"project_id": project_id})
        assert tool_resp.status_code == 202
        assert len(tool_resp.json()["stages"]) == 2
        _wait_terminal(client, tool_resp.json()["job_id"])


def test_running_cancel_and_restart_reconciliation(tmp_path: Path) -> None:
    data_dir = tmp_path / "cancel-data"
    app = create_app(data_dir=data_dir, executor=_SimulatedExecutor(sleep_step=0.1))
    with TestClient(app) as client:
        project_id = client.post("/v1/projects", json=_sample_spec()).json()["project_id"]
        job_id = client.post("/v1/pipeline-jobs", json={"project_id": project_id}).json()["job_id"]
        time.sleep(0.08)

        # 运行中查询报告返回 409 RESULT_NOT_READY
        not_ready = client.get(f"/v1/jobs/{job_id}/report")
        assert not_ready.status_code == 409

        cancel_resp = client.post(f"/v1/jobs/{job_id}/cancel")
        assert cancel_resp.status_code == 202
        final = _wait_terminal(client, job_id)
        assert final["status"] == "CANCELLED"

    # 模拟服务崩溃后重启对账：人为将某任务置于 RUNNING 状态
    storage = PlatformStorage(data_dir)
    proj = storage.list_projects()[0]
    orphan, _ = storage.create_pipeline_job(project_id=proj["project_id"], request_snapshot=_sample_spec())
    claimed = storage.claim_next_queued_job("crashed-worker")
    assert claimed is not None and claimed["job_id"] == orphan["job_id"]

    recovered = storage.reconcile_on_startup()
    assert orphan["job_id"] in recovered
    reloaded = storage.get_job(orphan["job_id"])
    assert reloaded["status"] == "FAILED"
    assert reloaded["error"]["code"] == "WORKER_LOST"


def test_env_web_dist_dir_and_packaged_migration_loading(tmp_path: Path, monkeypatch) -> None:
    fake_dist = tmp_path / "custom-dist"
    fake_dist.mkdir()
    (fake_dist / "index.html").write_text("<html><body><div id='root'></div></body></html>", encoding="utf-8")
    monkeypatch.setenv("TOOLCHAIN_WEB_DIST_DIR", str(fake_dist))

    app = create_app(data_dir=tmp_path / "spa-data")
    with TestClient(app) as client:
        resp = client.get("/")
        assert resp.status_code == 200
        assert "id='root'" in resp.text
