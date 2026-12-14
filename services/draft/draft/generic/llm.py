"""OpenAI-compatible Chat Completions 客户端、.env 安全加载与全链路脱敏。"""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import time
from typing import Any
from urllib import error as urlerror
from urllib import request as urlrequest
from urllib.parse import urlparse

LOCAL_HTTP_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
AUTH_HEADER_RE = re.compile(r"(?i)(authorization\s*[:=]\s*bearer\s+)([^\s\"',;]+)")
BEARER_RE = re.compile(r"(?i)(bearer\s+)([A-Za-z0-9._\-]{8,})")


class LLMClientError(RuntimeError):
    """模型调用或配置错误，携带结构化错误码与是否可重试标志。"""

    def __init__(self, code: str, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


@dataclass(frozen=True)
class LLMSettings:
    base_url: str
    api_key: str
    model: str
    timeout_seconds: int = 60
    max_retries: int = 2

    def endpoint_url(self) -> str:
        root = self.base_url.rstrip("/")
        if root.endswith("/chat/completions"):
            return root
        return f"{root}/chat/completions"

    def safe_summary(self) -> dict[str, Any]:
        return {
            "base_url": self.base_url,
            "model": self.model,
            "api_key_configured": bool(self.api_key),
            "timeout_seconds": self.timeout_seconds,
        }


@dataclass(frozen=True)
class LLMResponse:
    content: str
    finish_reason: str
    model: str
    attempts: int
    usage: dict[str, int]


def redact_secrets(text: str, known_secrets: list[str] | tuple[str, ...] = ()) -> str:
    """在任何日志或产物落盘前脱敏授权头与已知密钥值。"""
    cleaned = text
    for secret in known_secrets:
        if secret and len(secret) >= 4:
            cleaned = cleaned.replace(secret, "[REDACTED]")
    cleaned = AUTH_HEADER_RE.sub(r"\1[REDACTED]", cleaned)
    cleaned = BEARER_RE.sub(r"\1[REDACTED]", cleaned)
    return cleaned


def parse_dotenv_allowlist(dotenv_path: Path, allowlist: frozenset[str]) -> dict[str, str]:
    """仅解析白名单内的 .env 键值对，不向全局进程环境盲目注入未知变量。"""
    if not dotenv_path.is_file():
        return {}
    result: dict[str, str] = {}
    for raw_line in dotenv_path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key not in allowlist:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        result[key] = value
    return result


def load_llm_settings(dotenv_path: Path | None = None) -> LLMSettings:
    """加载 OpenAI-compatible 模型配置：操作系统环境变量优先于 .env 文件，并兼容旧 LLM_* 变量。"""
    allowed = frozenset(
        {
            "DRAFT_LLM_BASE_URL",
            "DRAFT_LLM_API_KEY",
            "DRAFT_LLM_MODEL",
            "DRAFT_LLM_TIMEOUT",
            "LLM_BASE_URL",
            "LLM_API_KEY",
            "LLM_MODEL",
        }
    )
    file_values = parse_dotenv_allowlist(dotenv_path, allowed) if dotenv_path else {}

    def pick(primary: str, fallback: str | None = None) -> str:
        for name in (primary, fallback):
            if not name:
                continue
            env_val = os.environ.get(name, "").strip()
            if env_val:
                return env_val
            file_val = file_values.get(name, "").strip()
            if file_val:
                return file_val
        return ""

    base_url = pick("DRAFT_LLM_BASE_URL", "LLM_BASE_URL")
    api_key = pick("DRAFT_LLM_API_KEY", "LLM_API_KEY")
    model = pick("DRAFT_LLM_MODEL", "LLM_MODEL")
    timeout_raw = pick("DRAFT_LLM_TIMEOUT") or "60"

    if not base_url or not api_key or not model:
        raise LLMClientError(
            "LLM_CONFIG_MISSING",
            "在线 auto 模式缺少 DRAFT_LLM_BASE_URL / DRAFT_LLM_API_KEY / DRAFT_LLM_MODEL 配置",
            retryable=False,
        )

    parsed = urlparse(base_url)
    if parsed.scheme == "http":
        if (parsed.hostname or "").lower() not in LOCAL_HTTP_HOSTS:
            raise LLMClientError(
                "LLM_INSECURE_ENDPOINT",
                f"远端模型端点必须使用 HTTPS，仅本机地址允许 HTTP: {base_url}",
                retryable=False,
            )
    elif parsed.scheme != "https" or not parsed.hostname:
        raise LLMClientError("LLM_INVALID_BASE_URL", f"无效的 DRAFT_LLM_BASE_URL: {base_url}")

    try:
        timeout_seconds = max(5, int(timeout_raw))
    except ValueError as exc:
        raise LLMClientError("LLM_INVALID_TIMEOUT", f"无效的 DRAFT_LLM_TIMEOUT: {timeout_raw}") from exc

    return LLMSettings(
        base_url=base_url,
        api_key=api_key,
        model=model,
        timeout_seconds=timeout_seconds,
    )


class OpenAICompatibleClient:
    """标准 OpenAI-compatible Chat Completions HTTP 客户端，带重试与脱敏异常。"""

    def __init__(self, settings: LLMSettings) -> None:
        self.settings = settings

    def chat_completion(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.2,
        max_output_length: int = 2048,
    ) -> LLMResponse:
        payload = json.dumps(
            {
                "model": self.settings.model,
                "messages": messages,
                "temperature": temperature,
                "max_tokens": max_output_length,
            },
            ensure_ascii=False,
        ).encode("utf-8")

        url = self.settings.endpoint_url()
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.settings.api_key}",
        }

        last_error: LLMClientError | None = None
        for attempt in range(1, self.settings.max_retries + 2):
            req = urlrequest.Request(url, data=payload, headers=headers, method="POST")
            try:
                with urlrequest.urlopen(req, timeout=self.settings.timeout_seconds) as resp:
                    raw_body = resp.read().decode("utf-8", errors="replace")
                return self._parse_response(raw_body, attempt)
            except urlerror.HTTPError as exc:
                status = exc.code
                body_preview = redact_secrets(
                    exc.read().decode("utf-8", errors="replace")[:300],
                    (self.settings.api_key,),
                )
                if status in (401, 403):
                    raise LLMClientError(
                        "LLM_AUTH_FAILED",
                        f"模型 API 鉴权失败 (HTTP {status}): {body_preview}",
                        retryable=False,
                    ) from exc
                if status == 429 or 500 <= status < 600:
                    retry_after = exc.headers.get("Retry-After") if exc.headers else None
                    delay = min(5.0, float(retry_after)) if (retry_after and retry_after.isdigit()) else min(4.0, 0.5 * attempt)
                    last_error = LLMClientError(
                        "LLM_RATE_LIMITED" if status == 429 else "LLM_UPSTREAM_ERROR",
                        f"模型服务返回 HTTP {status}: {body_preview}",
                        retryable=True,
                    )
                    if attempt <= self.settings.max_retries:
                        time.sleep(delay)
                        continue
                    raise last_error from exc
                raise LLMClientError(
                    "LLM_BAD_REQUEST",
                    f"模型请求参数错误 (HTTP {status}): {body_preview}",
                    retryable=False,
                ) from exc
            except (urlerror.URLError, TimeoutError, OSError) as exc:
                safe_msg = redact_secrets(str(exc), (self.settings.api_key,))
                last_error = LLMClientError(
                    "LLM_NETWORK_ERROR",
                    f"调用模型端点网络失败或超时: {safe_msg}",
                    retryable=True,
                )
                if attempt <= self.settings.max_retries:
                    time.sleep(min(3.0, 0.5 * attempt))
                    continue
                raise last_error from exc

        assert last_error is not None
        raise last_error

    def _parse_response(self, raw_body: str, attempt: int) -> LLMResponse:
        try:
            data = json.loads(raw_body)
        except json.JSONDecodeError as exc:
            raise LLMClientError("LLM_INVALID_JSON", "模型返回非法的 JSON 响应") from exc

        choices = data.get("choices") or []
        if not choices:
            raise LLMClientError("LLM_EMPTY_RESPONSE", "模型响应缺少 choices 字段")
        first = choices[0]
        message = first.get("message") or {}
        content = str(message.get("content") or "").strip()
        finish_reason = str(first.get("finish_reason") or "stop")
        if finish_reason == "length":
            raise LLMClientError(
                "LLM_OUTPUT_TRUNCATED",
                "模型输出因达到长度上限被截断，拒绝执行不完整 Dockerfile",
                retryable=False,
            )
        if not content:
            raise LLMClientError("LLM_EMPTY_RESPONSE", "模型返回空内容")

        usage_raw = data.get("usage") or {}
        usage = {
            "prompt": int(usage_raw.get("prompt_tokens") or 0),
            "completion": int(usage_raw.get("completion_tokens") or 0),
            "total": int(usage_raw.get("total_tokens") or 0),
        }
        return LLMResponse(
            content=content,
            finish_reason=finish_reason,
            model=str(data.get("model") or self.settings.model),
            attempts=attempt,
            usage=usage,
        )
