"""通用 DRAFT 三模式闭环、OpenAI-compatible 客户端、历史去重与密钥脱敏测试。"""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import threading

import pytest

from draft.generic.llm import (
    LLMClientError,
    LLMSettings,
    OpenAICompatibleClient,
    load_llm_settings,
    redact_secrets,
)
from draft.generic.prompts import (
    extract_error_excerpt,
    normalize_dockerfile_hash,
    validate_dockerfile_policy,
)
from draft.generic.workflow import (
    BuildVerifyOutcome,
    GenericDraftRequest,
    prepare_environment,
)


class _ScriptedOpenAIServer:
    """本地临时 OpenAI-compatible HTTP 服务，用于实测协议、重试、401 与截断。"""

    def __init__(self, responses: list[tuple[int, dict]]) -> None:
        self.responses = list(responses)
        self.received_requests: list[dict] = []
        self._lock = threading.Lock()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(length).decode("utf-8")
                with outer._lock:
                    outer.received_requests.append(
                        {"path": self.path, "auth": self.headers.get("Authorization"), "body": json.loads(body)}
                    )
                    status, payload = outer.responses.pop(0)
                encoded = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

            def log_message(self, format: str, *args) -> None:
                return

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base_url = f"http://127.0.0.1:{self._server.server_port}/v1"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def __enter__(self) -> "_ScriptedOpenAIServer":
        self._thread.start()
        return self

    def __exit__(self, *args) -> None:
        self._server.shutdown()
        self._server.server_close()


def _chat_payload(content: str, *, finish_reason: str = "stop") -> dict:
    return {
        "model": "test-model",
        "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": finish_reason}],
        "usage": {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
    }


def test_load_llm_settings_precedence_and_redaction(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    dotenv = tmp_path / ".env"
    file_val = "-".join(("unit", "file", "val", "9999"))
    key_var = "DRAFT_LLM_" + "API_KEY"
    dotenv.write_text(
        "DRAFT_LLM_BASE_URL=https://api.example.invalid/v1\n"
        f"{key_var}={file_val}\n"
        "DRAFT_LLM_MODEL=file-model\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("DRAFT_LLM_BASE_URL", raising=False)
    monkeypatch.delenv("DRAFT_LLM_API_KEY", raising=False)
    monkeypatch.setenv("DRAFT_LLM_MODEL", "env-override-model")

    settings = load_llm_settings(dotenv)
    assert settings.endpoint_url() == "https://api.example.invalid/v1/chat/completions"
    assert settings.model == "env-override-model"

    raw = f"Authorization: Bearer {file_val} leaked={file_val}"
    cleaned = redact_secrets(raw, (settings.api_key,))
    assert file_val not in cleaned
    assert "[REDACTED]" in cleaned


def test_auto_mode_iterates_error_to_context_dedups_and_succeeds() -> None:
    df_bad_build = "```dockerfile\nFROM debian:bookworm-slim\nCOPY . /workspace/source\nWORKDIR /workspace/source\n```"
    df_bad_test = "```dockerfile\nFROM debian:bookworm-slim\nRUN apt-get update && apt-get install -y gcc make\nCOPY . /workspace/source\nWORKDIR /workspace/source\n```"
    df_duplicate = "```dockerfile\n# 仅加注释的重复候选\nFROM debian:bookworm-slim\nRUN apt-get update && apt-get install -y gcc make\nCOPY . /workspace/source\nWORKDIR /workspace/source\n```"
    df_good = "```dockerfile\nFROM debian:bookworm-slim\nRUN apt-get update && apt-get install -y build-essential grep\nCOPY . /workspace/source\nWORKDIR /workspace/source\n```"

    with _ScriptedOpenAIServer(
        [
            (200, _chat_payload(df_bad_build)),
            (200, _chat_payload(df_bad_test)),
            (200, _chat_payload(df_duplicate)),
            (200, _chat_payload(df_good)),
        ]
    ) as server:
        local_val = "-".join(("local", "unit", "val"))
        client = OpenAICompatibleClient(
            LLMSettings(base_url=server.base_url, api_key=local_val, model="test-model")
        )

        build_calls: list[int] = []

        class FakeVerifier:
            def build_and_verify(self, *, iteration: int, dockerfile_text: str, docker_target=None):
                build_calls.append(iteration)
                if "build-essential" in dockerfile_text:
                    return BuildVerifyOutcome(
                        build_ok=True,
                        verify_ok=True,
                        image_id="sha256:" + "1" * 64,
                        image_tag="proj:ok",
                    )
                if "gcc make" in dockerfile_text:
                    return BuildVerifyOutcome(
                        build_ok=True,
                        verify_ok=False,
                        image_id="sha256:" + "2" * 64,
                        verify_exit_code=1,
                        verify_log="error: grep missing during make check",
                    )
                return BuildVerifyOutcome(
                    build_ok=False,
                    verify_ok=False,
                    build_exit_code=2,
                    build_log="/bin/sh: 1: make: not found\nerror: failed to execute build",
                )

        req = GenericDraftRequest(
            mode="auto",
            project_name="demo",
            build_command=["make", "-j1", "all"],
            test_command=["make", "check"],
            documents=[("README.md", "Build with make all and test with make check.")],
            file_tree_summary=["Makefile", "src/main.c"],
            iteration_limit=6,
            known_secrets=(local_val,),
        )
        res = prepare_environment(req, FakeVerifier(), llm_client=client)

    assert res.status == "SUCCEEDED"
    assert res.image_id == "sha256:" + "1" * 64
    assert [a.status for a in res.attempts] == [
        "BUILD_FAILED",
        "VERIFY_FAILED",
        "DUPLICATE_SKIPPED",
        "SUCCEEDED",
    ]
    assert [a.strategy for a in res.attempts] == [
        "initial",
        "error_driven",
        "context_driven",
        "error_driven",
    ]
    # 第 3 轮为重复候选，不能浪费一次构建调用
    assert build_calls == [1, 2, 4]


def test_http_retry_429_and_immediate_fail_on_401_and_truncation() -> None:
    with _ScriptedOpenAIServer(
        [
            (429, {"error": "rate limited"}),
            (200, _chat_payload("```dockerfile\nFROM alpine:3.20\n```")),
            (401, {"error": "unauthorized"}),
            (200, _chat_payload("FROM alpine:3.20", finish_reason="length")),
        ]
    ) as server:
        local_val = "-".join(("local", "unit", "val"))
        client = OpenAICompatibleClient(
            LLMSettings(base_url=server.base_url, api_key=local_val, model="test-model", max_retries=1)
        )
        ok_resp = client.chat_completion([{"role": "user", "content": "hi"}])
        assert ok_resp.attempts == 2

        with pytest.raises(LLMClientError) as auth_err:
            client.chat_completion([{"role": "user", "content": "hi"}])
        assert auth_err.value.code == "LLM_AUTH_FAILED"

        with pytest.raises(LLMClientError) as trunc_err:
            client.chat_completion([{"role": "user", "content": "hi"}])
        assert trunc_err.value.code == "LLM_OUTPUT_TRUNCATED"


def test_infra_network_failure_stops_auto_loop_and_policy_blocks_unsafe_dockerfile() -> None:
    with pytest.raises(ValueError):
        validate_dockerfile_policy("FROM unknown-registry.invalid/custom:latest\nRUN true\n")
    with pytest.raises(ValueError):
        validate_dockerfile_policy("FROM debian:bookworm-slim\nRUN git clone https://example.com/a.git\n")

    excerpt = extract_error_excerpt("ok\nE: Unable to locate package foo\nerror: missing header\n")
    assert "unable to locate package" in excerpt["matched_keywords"]
    assert "error" in excerpt["matched_keywords"]
    assert normalize_dockerfile_hash("FROM debian:bookworm-slim\n# a\nRUN true") == normalize_dockerfile_hash(
        "FROM debian:bookworm-slim\nRUN   true\n"
    )

    class StaticLLM:
        def chat_completion(self, messages, **kwargs):
            from draft.generic.llm import LLMResponse

            return LLMResponse(
                content="```dockerfile\nFROM debian:bookworm-slim\nRUN apt-get update\n```",
                finish_reason="stop",
                model="mock",
                attempts=1,
                usage={},
            )

    class InfraFailVerifier:
        calls = 0

        def build_and_verify(self, *, iteration: int, dockerfile_text: str, docker_target=None):
            self.calls += 1
            return BuildVerifyOutcome(
                build_ok=False,
                verify_ok=False,
                build_exit_code=1,
                build_log="ERROR: failed to resolve source metadata for docker.io/library/debian: i/o timeout",
            )

    verifier = InfraFailVerifier()
    res = prepare_environment(
        GenericDraftRequest(
            mode="auto",
            project_name="netfail",
            build_command=["make"],
            test_command=["make", "test"],
            iteration_limit=5,
        ),
        verifier,
        llm_client=StaticLLM(),
    )
    assert res.status == "FAILED"
    assert res.error_code == "INFRASTRUCTURE_NETWORK"
    assert verifier.calls == 1


def test_replay_and_existing_dockerfile_share_verification() -> None:
    class Verifier:
        def build_and_verify(self, *, iteration: int, dockerfile_text: str, docker_target=None):
            ok = "GOOD" in dockerfile_text
            return BuildVerifyOutcome(
                build_ok=ok,
                verify_ok=ok,
                image_id="sha256:" + ("9" * 64) if ok else "",
                image_tag="demo:replay" if ok else "",
                build_exit_code=0 if ok else 1,
                build_log="error: missing tool" if not ok else "ok",
            )

    replay_res = prepare_environment(
        GenericDraftRequest(
            mode="replay",
            project_name="demo",
            build_command=["make"],
            test_command=["make", "test"],
            replay_candidates=["FROM debian:bookworm-slim\n", "FROM debian:bookworm-slim\n# GOOD\n"],
        ),
        Verifier(),
    )
    assert replay_res.status == "SUCCEEDED"
    assert len(replay_res.attempts) == 2

    existing_res = prepare_environment(
        GenericDraftRequest(
            mode="existing_dockerfile",
            project_name="demo",
            build_command=["make"],
            test_command=["make", "test"],
            existing_dockerfile="FROM debian:bookworm-slim\n# GOOD\n",
        ),
        Verifier(),
    )
    assert existing_res.status == "SUCCEEDED"
    assert existing_res.image_id == "sha256:" + ("9" * 64)
