"""单槽流水线调度器：后台领取 QUEUED 任务、维护取消信号、驱动五阶段执行与重启清理。"""

from __future__ import annotations

import json
import threading
import time
from typing import Any, Protocol

from toolchain_platform.errors import PlatformError
from toolchain_platform.execution.pipeline_runner import DockerPipelineExecutor
from toolchain_platform.storage import PlatformStorage


class PipelineExecutorProtocol(Protocol):
    """抽象流水线执行器接口，使调度器与具体容器运行实现解耦。"""

    def execute(
        self,
        *,
        job: dict[str, Any],
        storage: PlatformStorage,
        cancel_event: threading.Event,
    ) -> dict[str, Any]: ...


class PipelineScheduler:
    """受控后台单槽调度器：串行领取任务，提供实时 cancel_event 传递与优雅停止。"""

    def __init__(
        self,
        storage: PlatformStorage,
        *,
        executor: PipelineExecutorProtocol | None = None,
        poll_interval: float = 0.1,
    ) -> None:
        self.storage = storage
        self.executor = executor or DockerPipelineExecutor()
        self.poll_interval = poll_interval
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._lock = threading.Lock()
        self._active_cancel_events: dict[str, threading.Event] = {}
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self.storage.reconcile_on_startup()
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, name="toolchain-scheduler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        self._wake_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=5.0)

    def notify(self) -> None:
        self._wake_event.set()

    def request_cancel(self, job_id: str) -> dict[str, Any]:
        job = self.storage.request_cancel(job_id)
        with self._lock:
            ev = self._active_cancel_events.get(job_id)
            if ev is not None:
                ev.set()
        return job

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            job = self.storage.claim_next_queued_job("scheduler-slot-1")
            if job is None:
                self._wake_event.wait(timeout=self.poll_interval)
                self._wake_event.clear()
                continue
            self._run_claimed_job(job)

    def _run_claimed_job(self, job: dict[str, Any]) -> None:
        job_id = job["job_id"]
        cancel_event = threading.Event()
        if self.storage.is_cancel_requested(job_id):
            cancel_event.set()
        with self._lock:
            self._active_cancel_events[job_id] = cancel_event

        try:
            outcome = self.executor.execute(job=job, storage=self.storage, cancel_event=cancel_event)
            if cancel_event.is_set() or outcome.get("cancelled"):
                self._mark_remaining_stages(job_id, "CANCELLED")
                self.storage.finish_job(
                    job_id,
                    status="CANCELLED",
                    outcome=outcome,
                    error={"code": "JOB_CANCELLED", "message": "任务已响应取消请求并完成清理", "retryable": True},
                )
            else:
                self.storage.finish_job(job_id, status="SUCCEEDED", outcome=outcome)
        except PlatformError as exc:
            self._mark_remaining_stages(job_id, "CANCELLED" if cancel_event.is_set() else "FAILED", error=exc.to_dict())
            self.storage.finish_job(
                job_id,
                status="CANCELLED" if cancel_event.is_set() else "FAILED",
                error=exc.to_dict(),
            )
        except Exception as exc:
            err = {"code": "INTERNAL_EXECUTION_ERROR", "message": str(exc), "retryable": False}
            self._mark_remaining_stages(job_id, "FAILED", error=err)
            self.storage.finish_job(job_id, status="FAILED", error=err)
        finally:
            with self._lock:
                self._active_cancel_events.pop(job_id, None)

    def _mark_remaining_stages(self, job_id: str, status: str, *, error: dict[str, Any] | None = None) -> None:
        current = self.storage.get_job(job_id)
        for stage in current["stages"]:
            if stage["status"] in ("QUEUED", "RUNNING"):
                self.storage.update_stage(stage["stage_job_id"], status=status, error=error)
