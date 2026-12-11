"""SQLite 六表持久化存储层：WAL 短事务、幂等创建、乐观并发、原子产物发布与重启对账。"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
from importlib import resources as importlib_resources
import json
import os
from pathlib import Path
import sqlite3
from typing import Any, Iterator
import uuid

from toolchain_platform.config import ProjectSpecV1, parse_project_spec
from toolchain_platform.errors import PlatformError

TERMINAL_STATUSES = frozenset({"SUCCEEDED", "FAILED", "CANCELLED"})
PIPELINE_STAGES: tuple[tuple[str, str | None], ...] = (
    ("repository_prepare", None),
    ("draft", "DRAFT"),
    ("buildchecker_c0", "BUILD_CHECKER"),
    ("echecker_c1", "E_CHECKER"),
    ("mdfixer_repair", "MD_FIXER"),
)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def canonical_json(data: Any) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _load_migration_sql() -> str:
    """优先从包内资源读取初始化 SQL，确保 wheel 非 editable 安装和源码运行均可用。"""
    try:
        packaged = importlib_resources.files("toolchain_platform").joinpath("migrations", "001_init.sql")
        if packaged.is_file():
            return packaged.read_text(encoding="utf-8")
    except Exception:
        pass
    fallback = Path(__file__).resolve().parents[2] / "migrations" / "001_init.sql"
    return fallback.read_text(encoding="utf-8")


class PlatformStorage:
    """控制平面唯一持久层：管理项目、流水线、阶段、不可变产物、执行资源与基线索引。"""

    def __init__(self, data_dir: str | Path) -> None:
        self.data_dir = Path(data_dir).resolve()
        self.db_path = self.data_dir / "platform.db"
        self.artifacts_root = self.data_dir / "artifacts"
        self.logs_root = self.data_dir / "logs"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.artifacts_root.mkdir(parents=True, exist_ok=True)
        self.logs_root.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _connect(self, *, immediate: bool = False) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA busy_timeout = 5000")
            conn.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self) -> None:
        sql = _load_migration_sql()
        with self._connect(immediate=True) as conn:
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version < 1:
                conn.executescript(sql)
                conn.execute("PRAGMA user_version = 1")

    # ---- 项目管理 ----

    def create_project(self, spec: ProjectSpecV1) -> dict[str, Any]:
        project_id = f"proj-{uuid.uuid4().hex[:12]}"
        now = utc_now_iso()
        config_dict = spec.model_dump(mode="json")
        with self._connect(immediate=True) as conn:
            conn.execute(
                """
                INSERT INTO projects(project_id, name, repository_kind, repository_locator, config_json, config_version, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, 1, ?, ?)
                """,
                (
                    project_id,
                    spec.name,
                    spec.repository.kind,
                    spec.repository.locator,
                    json.dumps(config_dict, ensure_ascii=False),
                    now,
                    now,
                ),
            )
        return self.get_project(project_id)

    def get_project(self, project_id: str) -> dict[str, Any]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM projects WHERE project_id = ?", (project_id,)).fetchone()
        if row is None:
            raise PlatformError("PROJECT_NOT_FOUND", f"项目不存在: {project_id}", phase="api")
        return self._row_to_project(row)

    def list_projects(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM projects ORDER BY updated_at DESC").fetchall()
        return [self._row_to_project(row) for row in rows]

    def update_project(self, project_id: str, spec: ProjectSpecV1, *, expected_version: int) -> dict[str, Any]:
        now = utc_now_iso()
        config_dict = spec.model_dump(mode="json")
        with self._connect(immediate=True) as conn:
            existing = conn.execute(
                "SELECT config_version FROM projects WHERE project_id = ?", (project_id,)
            ).fetchone()
            if existing is None:
                raise PlatformError("PROJECT_NOT_FOUND", f"项目不存在: {project_id}", phase="api")
            if int(existing["config_version"]) != expected_version:
                raise PlatformError(
                    "CONFIG_VERSION_CONFLICT",
                    f"项目配置版本冲突: expected={expected_version}, actual={existing['config_version']}",
                    phase="api",
                )
            conn.execute(
                """
                UPDATE projects
                SET name = ?, repository_kind = ?, repository_locator = ?, config_json = ?,
                    config_version = config_version + 1, updated_at = ?
                WHERE project_id = ? AND config_version = ?
                """,
                (
                    spec.name,
                    spec.repository.kind,
                    spec.repository.locator,
                    json.dumps(config_dict, ensure_ascii=False),
                    now,
                    project_id,
                    expected_version,
                ),
            )
        return self.get_project(project_id)

    def _row_to_project(self, row: sqlite3.Row) -> dict[str, Any]:
        config = json.loads(row["config_json"])
        spec = parse_project_spec(config)
        return {
            "project_id": row["project_id"],
            "name": row["name"],
            "repository_kind": row["repository_kind"],
            "repository_locator": row["repository_locator"],
            "config": config,
            "config_version": int(row["config_version"]),
            "configuration_id": spec.configuration_id(),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    # ---- 任务与阶段生命周期 ----

    def create_pipeline_job(
        self,
        *,
        project_id: str,
        request_snapshot: dict[str, Any],
        idempotency_key: str | None = None,
        trace_id: str | None = None,
        retry_of_job_id: str | None = None,
        from_stage: str | None = None,
        tool_scope: str = "pipeline",
        stage_defs: tuple[tuple[str, str | None], ...] = PIPELINE_STAGES,
    ) -> tuple[dict[str, Any], bool]:
        """创建流水线任务，返回 (job_dict, created_new)。同幂等键同请求直接返回旧任务，不同请求冲突报错。"""
        req_json = canonical_json(request_snapshot)
        req_digest = hashlib.sha256(req_json.encode("utf-8")).hexdigest()

        with self._connect(immediate=True) as conn:
            if idempotency_key:
                existing = conn.execute(
                    "SELECT job_id, request_digest FROM pipeline_jobs WHERE idempotency_key = ?",
                    (idempotency_key,),
                ).fetchone()
                if existing is not None:
                    if existing["request_digest"] != req_digest:
                        raise PlatformError(
                            "IDEMPOTENCY_CONFLICT",
                            f"Idempotency-Key '{idempotency_key}' 已被不同请求参数占用",
                            phase="api",
                        )
                    return self._load_job_with_conn(conn, existing["job_id"]), False

            job_id = f"job-{uuid.uuid4().hex[:16]}"
            actual_trace_id = trace_id or f"trace-{uuid.uuid4().hex[:16]}"
            now = utc_now_iso()
            conn.execute(
                """
                INSERT INTO pipeline_jobs(
                    job_id, project_id, trace_id, retry_of_job_id, from_stage, tool_scope,
                    request_json, request_digest, idempotency_key, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'QUEUED', ?)
                """,
                (
                    job_id,
                    project_id,
                    actual_trace_id,
                    retry_of_job_id,
                    from_stage,
                    tool_scope,
                    req_json,
                    req_digest,
                    idempotency_key,
                    now,
                ),
            )
            for idx, (stage_name, job_type) in enumerate(stage_defs, start=1):
                stage_job_id = f"stg-{uuid.uuid4().hex[:14]}"
                conn.execute(
                    """
                    INSERT INTO job_stages(
                        stage_job_id, job_id, stage_name, ordinal, attempt_no, job_type, status
                    ) VALUES (?, ?, ?, ?, 1, ?, 'QUEUED')
                    """,
                    (stage_job_id, job_id, stage_name, idx, job_type),
                )
            return self._load_job_with_conn(conn, job_id), True

    def claim_next_queued_job(self, lease_owner: str) -> dict[str, Any] | None:
        now = utc_now_iso()
        with self._connect(immediate=True) as conn:
            row = conn.execute(
                "SELECT job_id FROM pipeline_jobs WHERE status = 'QUEUED' ORDER BY created_at ASC LIMIT 1"
            ).fetchone()
            if row is None:
                return None
            job_id = row["job_id"]
            updated = conn.execute(
                """
                UPDATE pipeline_jobs
                SET status = 'RUNNING', started_at = ?, lease_owner = ?, heartbeat_at = ?, runner_pid = ?
                WHERE job_id = ? AND status = 'QUEUED'
                """,
                (now, lease_owner, now, os.getpid(), job_id),
            )
            if updated.rowcount != 1:
                return None
            return self._load_job_with_conn(conn, job_id)

    def get_job(self, job_id: str) -> dict[str, Any]:
        with self._connect() as conn:
            return self._load_job_with_conn(conn, job_id)

    def list_jobs(self, *, project_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if project_id:
                rows = conn.execute(
                    "SELECT job_id FROM pipeline_jobs WHERE project_id = ? ORDER BY created_at DESC LIMIT ?",
                    (project_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT job_id FROM pipeline_jobs ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            return [self._load_job_with_conn(conn, row["job_id"]) for row in rows]

    def _load_job_with_conn(self, conn: sqlite3.Connection, job_id: str) -> dict[str, Any]:
        row = conn.execute("SELECT * FROM pipeline_jobs WHERE job_id = ?", (job_id,)).fetchone()
        if row is None:
            raise PlatformError("JOB_NOT_FOUND", f"任务不存在: {job_id}", phase="api")
        stage_rows = conn.execute(
            "SELECT * FROM job_stages WHERE job_id = ? ORDER BY ordinal ASC, attempt_no ASC",
            (job_id,),
        ).fetchall()
        art_rows = conn.execute(
            "SELECT * FROM artifacts WHERE job_id = ? ORDER BY created_at ASC",
            (job_id,),
        ).fetchall()

        status = row["status"]
        cancel_requested_at = row["cancel_requested_at"]
        display_status = "CANCELLING" if (status == "RUNNING" and cancel_requested_at) else status

        return {
            "job_id": row["job_id"],
            "project_id": row["project_id"],
            "trace_id": row["trace_id"],
            "retry_of_job_id": row["retry_of_job_id"],
            "from_stage": row["from_stage"],
            "tool_scope": row["tool_scope"],
            "status": status,
            "display_status": display_status,
            "cancel_requested_at": cancel_requested_at,
            "request": json.loads(row["request_json"]),
            "request_digest": row["request_digest"],
            "idempotency_key": row["idempotency_key"],
            "created_at": row["created_at"],
            "started_at": row["started_at"],
            "finished_at": row["finished_at"],
            "outcome": json.loads(row["outcome_json"]) if row["outcome_json"] else None,
            "error": json.loads(row["error_json"]) if row["error_json"] else None,
            "stages": [
                {
                    "stage_job_id": st["stage_job_id"],
                    "stage_name": st["stage_name"],
                    "ordinal": int(st["ordinal"]),
                    "attempt_no": int(st["attempt_no"]),
                    "job_type": st["job_type"],
                    "status": st["status"],
                    "result": json.loads(st["result_json"]) if st["result_json"] else None,
                    "started_at": st["started_at"],
                    "finished_at": st["finished_at"],
                    "error": json.loads(st["error_json"]) if st["error_json"] else None,
                }
                for st in stage_rows
            ],
            "artifacts": [self._row_to_artifact(ar) for ar in art_rows],
        }

    def update_stage(
        self,
        stage_job_id: str,
        *,
        status: str,
        result: dict[str, Any] | None = None,
        error: dict[str, Any] | None = None,
    ) -> None:
        now = utc_now_iso()
        with self._connect(immediate=True) as conn:
            if status == "RUNNING":
                conn.execute(
                    "UPDATE job_stages SET status = ?, started_at = ? WHERE stage_job_id = ?",
                    (status, now, stage_job_id),
                )
            else:
                conn.execute(
                    """
                    UPDATE job_stages
                    SET status = ?, result_json = ?, error_json = ?, finished_at = ?
                    WHERE stage_job_id = ?
                    """,
                    (
                        status,
                        json.dumps(result, ensure_ascii=False) if result is not None else None,
                        json.dumps(error, ensure_ascii=False) if error is not None else None,
                        now,
                        stage_job_id,
                    ),
                )

    def request_cancel(self, job_id: str) -> dict[str, Any]:
        """幂等取消请求：QUEUED 直接置 CANCELLED，RUNNING 标记 cancel_requested_at 交由执行器安全清理。"""
        now = utc_now_iso()
        with self._connect(immediate=True) as conn:
            row = conn.execute(
                "SELECT status, cancel_requested_at FROM pipeline_jobs WHERE job_id = ?", (job_id,)
            ).fetchone()
            if row is None:
                raise PlatformError("JOB_NOT_FOUND", f"任务不存在: {job_id}", phase="api")
            status = row["status"]
            if status in TERMINAL_STATUSES:
                return self._load_job_with_conn(conn, job_id)
            if status == "QUEUED":
                conn.execute(
                    """
                    UPDATE pipeline_jobs
                    SET status = 'CANCELLED', cancel_requested_at = ?, finished_at = ?
                    WHERE job_id = ? AND status = 'QUEUED'
                    """,
                    (now, now, job_id),
                )
                conn.execute(
                    "UPDATE job_stages SET status = 'CANCELLED', finished_at = ? WHERE job_id = ? AND status = 'QUEUED'",
                    (now, job_id),
                )
            elif not row["cancel_requested_at"]:
                conn.execute(
                    "UPDATE pipeline_jobs SET cancel_requested_at = ? WHERE job_id = ? AND status = 'RUNNING'",
                    (now, job_id),
                )
            return self._load_job_with_conn(conn, job_id)

    def is_cancel_requested(self, job_id: str) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT status, cancel_requested_at FROM pipeline_jobs WHERE job_id = ?", (job_id,)
            ).fetchone()
        if row is None:
            return True
        return row["status"] == "CANCELLED" or bool(row["cancel_requested_at"])

    def finish_job(
        self,
        job_id: str,
        *,
        status: str,
        outcome: dict[str, Any] | None = None,
        error: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """条件更新终态，避免取消与完成竞态导致终态互相覆盖。"""
        now = utc_now_iso()
        with self._connect(immediate=True) as conn:
            row = conn.execute(
                "SELECT status, cancel_requested_at FROM pipeline_jobs WHERE job_id = ?", (job_id,)
            ).fetchone()
            if row is None:
                raise PlatformError("JOB_NOT_FOUND", f"任务不存在: {job_id}", phase="api")
            if row["status"] in TERMINAL_STATUSES:
                return self._load_job_with_conn(conn, job_id)
            final_status = "CANCELLED" if (row["cancel_requested_at"] and status != "SUCCEEDED") else status
            conn.execute(
                """
                UPDATE pipeline_jobs
                SET status = ?, outcome_json = ?, error_json = ?, finished_at = ?
                WHERE job_id = ? AND status NOT IN ('SUCCEEDED', 'FAILED', 'CANCELLED')
                """,
                (
                    final_status,
                    json.dumps(outcome, ensure_ascii=False) if outcome is not None else None,
                    json.dumps(error, ensure_ascii=False) if error is not None else None,
                    now,
                    job_id,
                ),
            )
            return self._load_job_with_conn(conn, job_id)

    def reconcile_on_startup(self) -> list[str]:
        """服务重启恢复：对遗留 RUNNING 任务标记 WORKER_LOST 或按取消标记收尾，保护历史证据不变。"""
        now = utc_now_iso()
        recovered: list[str] = []
        with self._connect(immediate=True) as conn:
            rows = conn.execute(
                "SELECT job_id, cancel_requested_at FROM pipeline_jobs WHERE status = 'RUNNING'"
            ).fetchall()
            for row in rows:
                job_id = row["job_id"]
                recovered.append(job_id)
                if row["cancel_requested_at"]:
                    final_status = "CANCELLED"
                    err = {"code": "JOB_CANCELLED", "message": "服务重启前已收到取消请求，任务已终止", "retryable": True}
                else:
                    final_status = "FAILED"
                    err = {"code": "WORKER_LOST", "message": "控制平面重启，中断中的任务需通过 retry 重新执行", "retryable": True}
                conn.execute(
                    "UPDATE pipeline_jobs SET status = ?, error_json = ?, finished_at = ? WHERE job_id = ?",
                    (final_status, json.dumps(err, ensure_ascii=False), now, job_id),
                )
                conn.execute(
                    """
                    UPDATE job_stages
                    SET status = ?, error_json = ?, finished_at = ?
                    WHERE job_id = ? AND status IN ('RUNNING', 'QUEUED')
                    """,
                    (final_status, json.dumps(err, ensure_ascii=False), now, job_id),
                )
        return recovered

    # ---- 产物原子发布与日志 ----

    def publish_artifact(
        self,
        *,
        job_id: str,
        stage_job_id: str,
        kind: str,
        filename: str,
        content: bytes,
        media_type: str,
        source_commit: str,
        configuration_id: str,
        patch_sha256: str | None = None,
    ) -> dict[str, Any]:
        artifact_id = f"art-{uuid.uuid4().hex[:14]}"
        safe_name = Path(filename).name
        rel_path = Path(job_id) / stage_job_id / f"{artifact_id}_{safe_name}"
        abs_path = self.artifacts_root / rel_path
        abs_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = abs_path.with_suffix(abs_path.suffix + ".tmp")
        tmp_path.write_bytes(content)
        os.replace(tmp_path, abs_path)

        sha = hashlib.sha256(content).hexdigest()
        now = utc_now_iso()
        with self._connect(immediate=True) as conn:
            conn.execute(
                """
                INSERT INTO artifacts(
                    artifact_id, job_id, stage_job_id, kind, filename, relative_path,
                    media_type, sha256, size_bytes, source_commit, configuration_id, patch_sha256, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    artifact_id,
                    job_id,
                    stage_job_id,
                    kind,
                    safe_name,
                    rel_path.as_posix(),
                    media_type,
                    sha,
                    len(content),
                    source_commit,
                    configuration_id,
                    patch_sha256,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM artifacts WHERE artifact_id = ?", (artifact_id,)).fetchone()
        return self._row_to_artifact(row)

    def get_artifact_with_file(self, artifact_id: str) -> tuple[dict[str, Any], Path]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM artifacts WHERE artifact_id = ?", (artifact_id,)).fetchone()
        if row is None:
            raise PlatformError("ARTIFACT_NOT_FOUND", f"产物不存在: {artifact_id}", phase="api")
        info = self._row_to_artifact(row)
        abs_path = (self.artifacts_root / info["relative_path"]).resolve()
        if self.artifacts_root not in abs_path.parents or not abs_path.is_file():
            raise PlatformError("ARTIFACT_FILE_MISSING", f"产物文件缺失: {artifact_id}", phase="api")
        actual_sha = hashlib.sha256(abs_path.read_bytes()).hexdigest()
        if actual_sha != info["sha256"]:
            raise PlatformError("ARTIFACT_INTEGRITY_ERROR", f"产物内容哈希校验失败: {artifact_id}", phase="api")
        return info, abs_path

    def _row_to_artifact(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "artifact_id": row["artifact_id"],
            "job_id": row["job_id"],
            "stage_job_id": row["stage_job_id"],
            "kind": row["kind"],
            "filename": row["filename"],
            "relative_path": row["relative_path"],
            "media_type": row["media_type"],
            "sha256": row["sha256"],
            "size_bytes": int(row["size_bytes"]),
            "source_commit": row["source_commit"],
            "configuration_id": row["configuration_id"],
            "patch_sha256": row["patch_sha256"],
            "created_at": row["created_at"],
        }

    def append_log(self, job_id: str, stage_job_id: str, line: str) -> None:
        log_file = self.logs_root / f"{job_id}.jsonl"
        entry = {
            "ts": utc_now_iso(),
            "stage_job_id": stage_job_id,
            "message": line.rstrip("\r\n"),
        }
        with log_file.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def read_logs(
        self,
        job_id: str,
        *,
        stage_job_id: str | None = None,
        offset: int = 0,
        limit: int = 200,
    ) -> dict[str, Any]:
        log_file = self.logs_root / f"{job_id}.jsonl"
        if not log_file.is_file():
            return {"job_id": job_id, "offset": offset, "total": 0, "entries": []}
        entries: list[dict[str, Any]] = []
        for idx, raw in enumerate(log_file.read_text(encoding="utf-8", errors="replace").splitlines()):
            if not raw.strip():
                continue
            item = json.loads(raw)
            if stage_job_id and item.get("stage_job_id") != stage_job_id:
                continue
            item["seq"] = idx + 1
            entries.append(item)
        total = len(entries)
        sliced = entries[offset : offset + max(1, min(limit, 1000))]
        return {"job_id": job_id, "offset": offset, "total": total, "entries": sliced}
