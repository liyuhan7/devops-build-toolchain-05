"""平台统一 FastAPI 应用层：项目管理、流水线与单工具入口、SSE 日志流、报告与静态前端托管。"""

from __future__ import annotations

from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import time
from typing import Any, Iterator, Literal

from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from toolchain_platform.adapters.legacy_contracts import stage_to_public_job_view
from toolchain_platform.config import ProjectSpecV1, parse_project_spec
from toolchain_platform.errors import ConfigValidationError, PlatformError
from toolchain_platform.reporting import build_json_report, render_html_report
from toolchain_platform.scheduler import PipelineExecutorProtocol, PipelineScheduler
from toolchain_platform.storage import PIPELINE_STAGES, TERMINAL_STATUSES, PlatformStorage

SINGLE_TOOL_STAGES: dict[str, tuple[tuple[str, str | None], ...]] = {
    "draft": (("repository_prepare", None), ("draft", "DRAFT")),
    "buildchecker": (("repository_prepare", None), ("buildchecker_c0", "BUILD_CHECKER")),
    "echecker": (("repository_prepare", None), ("echecker_c1", "E_CHECKER")),
    "mdfixer": (("repository_prepare", None), ("mdfixer_repair", "MD_FIXER")),
}


class ProjectUpdatePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: int = Field(ge=1)
    spec: dict[str, Any]


class PipelineJobCreatePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_id: str = Field(min_length=1)
    base_commit: str | None = None
    target_commit: str | None = None
    draft_mode: Literal["auto", "replay", "existing_dockerfile"] | None = None
    shadow_full_check: bool | None = None


class RetryJobPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    from_stage: str = "repository_prepare"


def _error_response(exc: PlatformError) -> JSONResponse:
    status_map = {
        "INVALID_PROJECT_CONFIG": 422,
        "PROJECT_NOT_FOUND": 404,
        "JOB_NOT_FOUND": 404,
        "ARTIFACT_NOT_FOUND": 404,
        "CONFIG_VERSION_CONFLICT": 409,
        "IDEMPOTENCY_CONFLICT": 409,
        "RESULT_NOT_READY": 409,
    }
    return JSONResponse(status_code=status_map.get(exc.code, 400), content={"error": exc.to_dict()})


def create_app(
    *,
    data_dir: str | Path | None = None,
    executor: PipelineExecutorProtocol | None = None,
    web_dist_dir: str | Path | None = None,
) -> FastAPI:
    resolved_data = Path(
        data_dir or os.environ.get("TOOLCHAIN_DATA_DIR") or (Path.cwd() / ".toolchain-data")
    ).resolve()
    storage = PlatformStorage(resolved_data)
    scheduler = PipelineScheduler(storage, executor=executor)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        scheduler.start()
        try:
            yield
        finally:
            scheduler.stop()

    app = FastAPI(
        title="DevOps Build Toolchain Platform",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.state.storage = storage
    app.state.scheduler = scheduler

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(PlatformError)
    async def _handle_platform_error(_request, exc: PlatformError):
        return _error_response(exc)

    @app.get("/v1/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "data_dir": str(storage.data_dir),
            "local_import_root": os.environ.get("TOOLCHAIN_LOCAL_IMPORT_ROOT", "host"),
        }

    # ---- 项目管理 ----

    @app.post("/v1/projects", status_code=201)
    def create_project(payload: dict[str, Any]) -> dict[str, Any]:
        spec: ProjectSpecV1 = parse_project_spec(payload)
        return storage.create_project(spec)

    @app.get("/v1/projects")
    def list_projects() -> dict[str, Any]:
        return {"items": storage.list_projects()}

    @app.get("/v1/projects/{project_id}")
    def get_project(project_id: str) -> dict[str, Any]:
        return storage.get_project(project_id)

    @app.patch("/v1/projects/{project_id}")
    def update_project(project_id: str, payload: ProjectUpdatePayload) -> dict[str, Any]:
        spec = parse_project_spec(payload.spec)
        return storage.update_project(project_id, spec, expected_version=payload.expected_version)

    # ---- 流水线与单工具任务 ----

    def _build_job_spec_snapshot(project: dict[str, Any], payload: PipelineJobCreatePayload) -> ProjectSpecV1:
        cfg = json.loads(json.dumps(project["config"]))
        if payload.base_commit:
            cfg["source"]["base_commit"] = payload.base_commit
        if payload.target_commit:
            cfg["source"]["target_commit"] = payload.target_commit
        if payload.draft_mode:
            cfg["draft"]["mode"] = payload.draft_mode
        if payload.shadow_full_check is not None:
            cfg["validation"]["shadow_full_check"] = payload.shadow_full_check
        return parse_project_spec(cfg)

    @app.post("/v1/pipeline-jobs", status_code=202)
    def create_pipeline_job(
        payload: PipelineJobCreatePayload,
        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ) -> dict[str, Any]:
        project = storage.get_project(payload.project_id)
        spec = _build_job_spec_snapshot(project, payload)
        job, created = storage.create_pipeline_job(
            project_id=payload.project_id,
            request_snapshot=spec.model_dump(mode="json"),
            idempotency_key=idempotency_key,
            tool_scope="pipeline",
            stage_defs=PIPELINE_STAGES,
        )
        if created:
            scheduler.notify()
        return job

    @app.post("/v1/tools/{tool}/jobs", status_code=202)
    def create_single_tool_job(
        tool: str,
        payload: PipelineJobCreatePayload,
        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ) -> dict[str, Any]:
        stage_defs = SINGLE_TOOL_STAGES.get(tool.lower())
        if stage_defs is None:
            raise HTTPException(status_code=404, detail=f"不支持的工具名称: {tool}")
        project = storage.get_project(payload.project_id)
        spec = _build_job_spec_snapshot(project, payload)
        job, created = storage.create_pipeline_job(
            project_id=payload.project_id,
            request_snapshot=spec.model_dump(mode="json"),
            idempotency_key=idempotency_key,
            tool_scope=tool.lower(),
            stage_defs=stage_defs,
        )
        if created:
            scheduler.notify()
        return job

    @app.get("/v1/pipeline-jobs")
    def list_pipeline_jobs(
        project_id: str | None = Query(default=None),
        limit: int = Query(default=50, ge=1, le=200),
    ) -> dict[str, Any]:
        return {"items": storage.list_jobs(project_id=project_id, limit=limit)}

    @app.get("/v1/jobs/{job_id}")
    def get_job(job_id: str) -> dict[str, Any]:
        job = storage.get_job(job_id)
        job["public_stage_jobs"] = [
            stage_to_public_job_view(job, st) for st in job["stages"] if st.get("job_type")
        ]
        return job

    @app.get("/v1/jobs/{job_id}/logs")
    def get_job_logs(
        job_id: str,
        stage_job_id: str | None = Query(default=None),
        offset: int = Query(default=0, ge=0),
        limit: int = Query(default=200, ge=1, le=1000),
    ) -> dict[str, Any]:
        storage.get_job(job_id)
        return storage.read_logs(job_id, stage_job_id=stage_job_id, offset=offset, limit=limit)

    @app.get("/v1/jobs/{job_id}/events")
    def stream_job_events(job_id: str) -> StreamingResponse:
        storage.get_job(job_id)

        def _event_gen() -> Iterator[str]:
            seq = 0
            last_digest = ""
            while True:
                current = storage.get_job(job_id)
                snapshot = {
                    "job_id": current["job_id"],
                    "trace_id": current["trace_id"],
                    "status": current["status"],
                    "display_status": current["display_status"],
                    "stages": [
                        {
                            "stage_job_id": s["stage_job_id"],
                            "stage_name": s["stage_name"],
                            "status": s["status"],
                        }
                        for s in current["stages"]
                    ],
                }
                encoded = json.dumps(snapshot, ensure_ascii=False)
                if encoded != last_digest:
                    seq += 1
                    last_digest = encoded
                    yield f"id: {seq}\nevent: job_update\ndata: {encoded}\n\n"
                if current["status"] in TERMINAL_STATUSES:
                    yield f"id: {seq + 1}\nevent: done\ndata: {encoded}\n\n"
                    break
                time.sleep(0.2)

        return StreamingResponse(_event_gen(), media_type="text/event-stream")

    @app.get("/v1/jobs/{job_id}/report")
    def get_job_report(job_id: str) -> dict[str, Any]:
        job = storage.get_job(job_id)
        if job["status"] not in TERMINAL_STATUSES:
            raise PlatformError("RESULT_NOT_READY", f"任务 {job_id} 尚未完成，当前状态: {job['display_status']}", phase="api")
        return build_json_report(job)

    @app.get("/v1/jobs/{job_id}/report.html")
    def get_job_report_html(job_id: str) -> HTMLResponse:
        job = storage.get_job(job_id)
        if job["status"] not in TERMINAL_STATUSES:
            raise PlatformError("RESULT_NOT_READY", f"任务 {job_id} 尚未完成，当前状态: {job['display_status']}", phase="api")
        return HTMLResponse(content=render_html_report(build_json_report(job)))

    @app.get("/v1/jobs/{job_id}/artifacts")
    def list_job_artifacts(job_id: str) -> dict[str, Any]:
        job = storage.get_job(job_id)
        return {"job_id": job_id, "items": job["artifacts"]}

    @app.get("/v1/artifacts/{artifact_id}/download")
    def download_artifact(artifact_id: str) -> FileResponse:
        info, abs_path = storage.get_artifact_with_file(artifact_id)
        return FileResponse(path=str(abs_path), media_type=info["media_type"], filename=info["filename"])

    @app.post("/v1/jobs/{job_id}/cancel", status_code=202)
    def cancel_job(job_id: str) -> dict[str, Any]:
        return scheduler.request_cancel(job_id)

    @app.post("/v1/jobs/{job_id}/retry", status_code=202)
    def retry_job(job_id: str, payload: RetryJobPayload) -> dict[str, Any]:
        origin = storage.get_job(job_id)
        if origin["status"] not in TERMINAL_STATUSES:
            raise ConfigValidationError(f"仅已结束任务支持重试，当前状态: {origin['status']}")
        stage_defs = SINGLE_TOOL_STAGES.get(origin["tool_scope"], PIPELINE_STAGES)
        retried, _ = storage.create_pipeline_job(
            project_id=origin["project_id"],
            request_snapshot=origin["request"],
            trace_id=origin["trace_id"],
            retry_of_job_id=origin["job_id"],
            from_stage=payload.from_stage,
            tool_scope=origin["tool_scope"],
            stage_defs=stage_defs,
        )
        scheduler.notify()
        return retried

    # ---- 可选静态前端托管（显式参数 > 环境变量 > 当前工作目录 > 源码树回退） ----
    candidate_dists: list[Path] = []
    if web_dist_dir:
        candidate_dists.append(Path(web_dist_dir).resolve())
    env_dist = os.environ.get("TOOLCHAIN_WEB_DIST_DIR", "").strip()
    if env_dist:
        candidate_dists.append(Path(env_dist).resolve())
    candidate_dists.append((Path.cwd() / "web" / "dist").resolve())
    try:
        candidate_dists.append((Path(__file__).resolve().parents[4] / "web" / "dist").resolve())
    except IndexError:
        pass

    dist_path = next(
        (p for p in candidate_dists if p.is_dir() and (p / "index.html").is_file()),
        None,
    )
    if dist_path is not None:
        assets_dir = dist_path / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="web-assets")

        @app.get("/{full_path:path}")
        def serve_spa(full_path: str):
            if full_path.startswith("v1/"):
                raise HTTPException(status_code=404, detail="Not Found")
            return FileResponse(str(dist_path / "index.html"))

    return app


app = create_app()
