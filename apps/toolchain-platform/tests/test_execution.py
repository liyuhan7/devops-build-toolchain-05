"""Docker 执行平面、资源账本持久化、密钥环境变量剥离与取消逻辑单元测试。"""

from __future__ import annotations

from pathlib import Path
import subprocess
import threading
import time

import pytest

from toolchain_platform.errors import ExecutionError
from toolchain_platform.execution.docker import DockerClient
from toolchain_platform.execution.resources import ResourceLedger, build_ownership_labels
from toolchain_platform.execution.workspace import NamedVolumeWorkspace


def test_resource_ledger_persistence_and_labels(tmp_path: Path) -> None:
    ledger_path = tmp_path / "ledger.json"
    ledger = ResourceLedger(ledger_path)
    labels = build_ownership_labels(
        installation_id="inst-1",
        job_id="job-123",
        stage_job_id="stage-1",
        resource_type="container",
    )
    rec = ledger.register(
        job_id="job-123",
        stage_job_id="stage-1",
        resource_type="container",
        external_id="tc-run-1",
        ownership_labels=labels,
    )
    assert len(ledger.list_uncleaned("job-123")) == 1

    ledger.update_status(rec.resource_id, "CLEANED")
    reloaded = ResourceLedger(ledger_path)
    assert len(reloaded.list_uncleaned("job-123")) == 0
    assert reloaded.list_by_job("job-123")[0].cleaned_at is not None


def test_sanitized_env_strips_llm_keys_and_blocks_container_injection(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DRAFT_LLM_API_KEY", "not-a-real-secret-token")
    monkeypatch.setenv("DRAFT_LLM_BASE_URL", "https://api.example.invalid/v1")
    monkeypatch.setenv("SAFE_BUILD_VAR", "ok")

    client = DockerClient(installation_id="unit-test")
    env = client._sanitized_env()
    assert "DRAFT_LLM_API_KEY" not in env
    assert "DRAFT_LLM_BASE_URL" not in env
    assert env["SAFE_BUILD_VAR"] == "ok"

    with pytest.raises(ExecutionError) as exc:
        client.create_container(
            name="tc-forbidden",
            image="alpine:3",
            command=["true"],
            job_id="job-1",
            env={"DRAFT_LLM_API_KEY": "blocked"},
        )
    assert exc.value.code == "FORBIDDEN_CONTAINER_ENV"


def test_workspace_volume_naming() -> None:
    client = DockerClient(installation_id="Local Dev!")
    ws = NamedVolumeWorkspace(client, job_id="Job_ABC-1")
    assert ws.volume_name == "local-dev-_job_abc-1_workspace"


def test_run_container_triggers_real_stop_and_remove_on_cancel(monkeypatch: pytest.MonkeyPatch) -> None:
    ledger = ResourceLedger()
    client = DockerClient(installation_id="unit-test", ledger=ledger)
    cli_calls: list[list[str]] = []

    def fake_run_cli(args: list[str], **kwargs):
        cli_calls.append(args)
        if args[0] == "create":
            return subprocess.CompletedProcess(["docker", *args], 0, "abcdef123456\n", "")
        if args[0] == "inspect":
            return subprocess.CompletedProcess(["docker", *args], 1, "", "Error: No such object")
        return subprocess.CompletedProcess(["docker", *args], 0, "", "")

    class FakePopen:
        def __init__(self, *args, **kwargs) -> None:
            self._killed = False
            self.returncode = None

        def poll(self):
            return self.returncode

        def wait(self, timeout=None):
            self.returncode = 137
            return self.returncode

        def communicate(self, timeout=None):
            self.returncode = 137
            return ("", "stopped")

        def kill(self) -> None:
            self._killed = True
            self.returncode = -9

    monkeypatch.setattr(client, "_run_cli", fake_run_cli)
    monkeypatch.setattr(subprocess, "Popen", FakePopen)

    cancel_event = threading.Event()
    timer = threading.Timer(0.15, cancel_event.set)
    timer.start()
    try:
        res = client.run_container(
            name="tc-cancel-unit",
            image="debian:bookworm-slim",
            command=["sleep", "30"],
            job_id="job-cancel-1",
            stage_job_id="stage-cancel",
            timeout_seconds=10,
            cancel_event=cancel_event,
        )
    finally:
        timer.cancel()

    assert res.cancelled is True
    assert any(call[:2] == ["stop", "-t"] and "tc-cancel-unit" in call for call in cli_calls)
    assert any(call[:2] == ["rm", "-f"] and "tc-cancel-unit" in call for call in cli_calls)
    assert len(ledger.list_uncleaned("job-cancel-1")) == 0
