"""通用 DRAFT 三模式统一闭环：auto / replay / existing_dockerfile 共用构建与实测验证。"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import hashlib
import time
from typing import Any, Literal, Protocol

from draft.generic.llm import LLMClientError, LLMResponse, redact_secrets
from draft.generic.prompts import (
    build_initial_messages,
    build_repair_messages,
    extract_dockerfile_from_llm,
    extract_error_excerpt,
    is_infrastructure_network_failure,
    normalize_dockerfile_hash,
    validate_dockerfile_policy,
)

DraftMode = Literal["auto", "replay", "existing_dockerfile"]


class ChatModelProtocol(Protocol):
    def chat_completion(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.2,
        max_output_length: int = 2048,
    ) -> LLMResponse: ...


@dataclass(frozen=True)
class BuildVerifyOutcome:
    build_ok: bool
    verify_ok: bool
    image_id: str = ""
    image_tag: str = ""
    build_exit_code: int = 0
    verify_exit_code: int = 0
    build_log: str = ""
    verify_log: str = ""


class BuildVerifierProtocol(Protocol):
    """抽象镜像构建与容器实测接口，实现构建器与算法循环解耦。"""

    def build_and_verify(
        self,
        *,
        iteration: int,
        dockerfile_text: str,
        docker_target: str | None = None,
    ) -> BuildVerifyOutcome: ...


@dataclass
class AttemptRecord:
    iteration: int
    strategy: str
    dockerfile_sha256: str
    normalized_hash: str
    status: Literal["SUCCEEDED", "BUILD_FAILED", "VERIFY_FAILED", "DUPLICATE_SKIPPED", "GENERATION_FAILED"]
    build_exit_code: int | None = None
    verify_exit_code: int | None = None
    image_id: str = ""
    error_summary: str = ""
    matched_keywords: list[str] = field(default_factory=list)
    llm_model: str = ""
    llm_usage: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class EnvironmentResult:
    status: Literal["SUCCEEDED", "FAILED"]
    mode: DraftMode
    image_id: str = ""
    image_tag: str = ""
    dockerfile_text: str = ""
    dockerfile_sha256: str = ""
    error_code: str | None = None
    error_message: str | None = None
    attempts: list[AttemptRecord] = field(default_factory=list)
    elapsed_ms: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "mode": self.mode,
            "image_id": self.image_id,
            "image_tag": self.image_tag,
            "dockerfile_sha256": self.dockerfile_sha256,
            "error_code": self.error_code,
            "error_message": self.error_message,
            "attempts": [item.to_dict() for item in self.attempts],
            "elapsed_ms": self.elapsed_ms,
        }


@dataclass(frozen=True)
class GenericDraftRequest:
    mode: DraftMode
    project_name: str
    build_command: list[str]
    test_command: list[str]
    workdir: str = "."
    documents: list[tuple[str, str]] = field(default_factory=list)
    file_tree_summary: list[str] = field(default_factory=list)
    existing_dockerfile: str | None = None
    replay_candidates: list[str] = field(default_factory=list)
    docker_target: str | None = None
    iteration_limit: int = 6
    total_timeout_seconds: int = 1800
    known_secrets: tuple[str, ...] = ()


def prepare_environment(
    request: GenericDraftRequest,
    verifier: BuildVerifierProtocol,
    *,
    llm_client: ChatModelProtocol | None = None,
) -> EnvironmentResult:
    """执行统一 DRAFT 环境准备：支持 auto / replay / existing_dockerfile 并共享实测验证。"""
    started = time.monotonic()
    attempts: list[AttemptRecord] = []

    if request.mode == "existing_dockerfile":
        if not request.existing_dockerfile or not request.existing_dockerfile.strip():
            return _fail(request.mode, "DOCKERFILE_NOT_FOUND", "existing_dockerfile 模式未提供 Dockerfile 内容", attempts, started)
        return _run_single_candidate(
            request=request,
            verifier=verifier,
            dockerfile_text=request.existing_dockerfile,
            strategy="existing_dockerfile",
            iteration=1,
            attempts=attempts,
            started=started,
        )

    if request.mode == "replay":
        if not request.replay_candidates:
            return _fail(request.mode, "REPLAY_CANDIDATES_EMPTY", "replay 模式未提供候选 Dockerfile 列表", attempts, started)
        for idx, candidate in enumerate(request.replay_candidates[: request.iteration_limit], start=1):
            if time.monotonic() - started >= request.total_timeout_seconds:
                return _fail(request.mode, "BUILD_TIMEOUT", "DRAFT replay 超过总时间预算", attempts, started)
            res = _run_single_candidate(
                request=request,
                verifier=verifier,
                dockerfile_text=candidate,
                strategy="replay",
                iteration=idx,
                attempts=attempts,
                started=started,
            )
            if res.status == "SUCCEEDED":
                return res
        return _fail(
            request.mode,
            "REPLAY_EXHAUSTED",
            f"replay 模式所有 {len(attempts)} 份候选均未通过构建与测试验证",
            attempts,
            started,
        )

    # mode == "auto"
    if llm_client is None:
        return _fail(request.mode, "LLM_CONFIG_MISSING", "auto 模式缺少可用的 OpenAI-compatible 客户端", attempts, started)

    seen_hashes: set[str] = set()
    history_summaries: list[str] = []
    last_dockerfile = ""
    last_excerpt: dict[str, object] = {"tail_text": "", "keyword_lines": "", "matched_keywords": []}
    next_strategy = "initial"

    for iteration in range(1, request.iteration_limit + 1):
        if time.monotonic() - started >= request.total_timeout_seconds:
            return _fail(request.mode, "BUILD_TIMEOUT", "DRAFT 自主迭代超过总时间预算", attempts, started)

        if next_strategy == "initial":
            messages = build_initial_messages(
                project_name=request.project_name,
                documents=request.documents,
                file_tree_summary=request.file_tree_summary,
                build_command=request.build_command,
                test_command=request.test_command,
                workdir=request.workdir,
            )
        else:
            messages = build_repair_messages(
                strategy=next_strategy,
                previous_dockerfile=last_dockerfile,
                error_excerpt=last_excerpt,
                documents=request.documents,
                file_tree_summary=request.file_tree_summary,
                build_command=request.build_command,
                test_command=request.test_command,
                history_summaries=history_summaries,
            )

        try:
            llm_resp = llm_client.chat_completion(messages)
            candidate_text = extract_dockerfile_from_llm(llm_resp.content)
            validate_dockerfile_policy(candidate_text)
        except LLMClientError as exc:
            safe_err = redact_secrets(exc.message, request.known_secrets)
            attempts.append(
                AttemptRecord(
                    iteration=iteration,
                    strategy=next_strategy,
                    dockerfile_sha256="",
                    normalized_hash="",
                    status="GENERATION_FAILED",
                    error_summary=f"{exc.code}: {safe_err}",
                )
            )
            # 鉴权失败/参数错误等不可重试错误直接中止
            if exc.code in ("LLM_AUTH_FAILED", "LLM_BAD_REQUEST", "LLM_CONFIG_MISSING"):
                return _fail(request.mode, exc.code, safe_err, attempts, started)
            history_summaries.append(f"轮次{iteration}({next_strategy}): 模型生成失败({exc.code})")
            next_strategy = "context_driven" if next_strategy != "context_driven" else "error_driven"
            continue
        except ValueError as exc:
            safe_err = redact_secrets(str(exc), request.known_secrets)
            attempts.append(
                AttemptRecord(
                    iteration=iteration,
                    strategy=next_strategy,
                    dockerfile_sha256="",
                    normalized_hash="",
                    status="GENERATION_FAILED",
                    error_summary=safe_err,
                )
            )
            history_summaries.append(f"轮次{iteration}({next_strategy}): Dockerfile 策略校验未通过({safe_err})")
            next_strategy = "context_driven" if next_strategy != "context_driven" else "error_driven"
            continue

        norm_hash = normalize_dockerfile_hash(candidate_text)
        raw_sha = hashlib.sha256(candidate_text.encode("utf-8")).hexdigest()

        # 规则 1 历史去重：重复候选消耗轮次但不再触发无意义构建，同时切换修复策略
        if norm_hash in seen_hashes:
            attempts.append(
                AttemptRecord(
                    iteration=iteration,
                    strategy=next_strategy,
                    dockerfile_sha256=raw_sha,
                    normalized_hash=norm_hash,
                    status="DUPLICATE_SKIPPED",
                    error_summary="与历史候选规范化内容完全重复，跳过重复构建并切换提示策略",
                    llm_model=llm_resp.model,
                    llm_usage=llm_resp.usage,
                )
            )
            history_summaries.append(f"轮次{iteration}({next_strategy}): 生成了重复候选，已跳过")
            next_strategy = "context_driven" if next_strategy == "error_driven" else "error_driven"
            continue

        seen_hashes.add(norm_hash)
        last_dockerfile = candidate_text
        outcome = verifier.build_and_verify(
            iteration=iteration,
            dockerfile_text=candidate_text,
            docker_target=request.docker_target,
        )
        safe_build_log = redact_secrets(outcome.build_log, request.known_secrets)
        safe_verify_log = redact_secrets(outcome.verify_log, request.known_secrets)

        if outcome.build_ok and outcome.verify_ok:
            attempts.append(
                AttemptRecord(
                    iteration=iteration,
                    strategy=next_strategy,
                    dockerfile_sha256=raw_sha,
                    normalized_hash=norm_hash,
                    status="SUCCEEDED",
                    build_exit_code=outcome.build_exit_code,
                    verify_exit_code=outcome.verify_exit_code,
                    image_id=outcome.image_id,
                    llm_model=llm_resp.model,
                    llm_usage=llm_resp.usage,
                )
            )
            return EnvironmentResult(
                status="SUCCEEDED",
                mode=request.mode,
                image_id=outcome.image_id,
                image_tag=outcome.image_tag,
                dockerfile_text=candidate_text,
                dockerfile_sha256=raw_sha,
                attempts=attempts,
                elapsed_ms=round((time.monotonic() - started) * 1000),
            )

        if not outcome.build_ok and is_infrastructure_network_failure(safe_build_log):
            attempts.append(
                AttemptRecord(
                    iteration=iteration,
                    strategy=next_strategy,
                    dockerfile_sha256=raw_sha,
                    normalized_hash=norm_hash,
                    status="BUILD_FAILED",
                    build_exit_code=outcome.build_exit_code,
                    error_summary="基础设施网络或镜像拉取失败，终止 LLM 迭代",
                    llm_model=llm_resp.model,
                    llm_usage=llm_resp.usage,
                )
            )
            return _fail(
                request.mode,
                "INFRASTRUCTURE_NETWORK",
                "构建因网络或上游源不可达失败，未继续消耗模型迭代次数",
                attempts,
                started,
            )

        combined_log = safe_build_log if not outcome.build_ok else f"[VERIFY FAILED]\n{safe_verify_log}"
        last_excerpt = extract_error_excerpt(combined_log)
        failure_status: Literal["BUILD_FAILED", "VERIFY_FAILED"] = "BUILD_FAILED" if not outcome.build_ok else "VERIFY_FAILED"
        attempts.append(
            AttemptRecord(
                iteration=iteration,
                strategy=next_strategy,
                dockerfile_sha256=raw_sha,
                normalized_hash=norm_hash,
                status=failure_status,
                build_exit_code=outcome.build_exit_code,
                verify_exit_code=outcome.verify_exit_code if outcome.build_ok else None,
                image_id=outcome.image_id if outcome.build_ok else "",
                error_summary=str(last_excerpt["keyword_lines"] or last_excerpt["tail_text"])[-400:],
                matched_keywords=list(last_excerpt["matched_keywords"]),  # type: ignore[arg-type]
                llm_model=llm_resp.model,
                llm_usage=llm_resp.usage,
            )
        )
        history_summaries.append(
            f"轮次{iteration}({next_strategy}): {failure_status}, 关键词={last_excerpt['matched_keywords']}"
        )
        # 严格遵循论文交替策略：首次失败先走 error_driven，随后在 error_driven 与 context_driven 间交替
        if next_strategy == "initial":
            next_strategy = "error_driven"
        elif next_strategy == "error_driven":
            next_strategy = "context_driven"
        else:
            next_strategy = "error_driven"

    return _fail(
        request.mode,
        "ITERATION_LIMIT_EXCEEDED",
        f"在最大迭代次数 ({request.iteration_limit}) 内未生成通过构建与测试的环境镜像",
        attempts,
        started,
    )


def _run_single_candidate(
    *,
    request: GenericDraftRequest,
    verifier: BuildVerifierProtocol,
    dockerfile_text: str,
    strategy: str,
    iteration: int,
    attempts: list[AttemptRecord],
    started: float,
) -> EnvironmentResult:
    raw_sha = hashlib.sha256(dockerfile_text.encode("utf-8")).hexdigest()
    norm_hash = normalize_dockerfile_hash(dockerfile_text)
    outcome = verifier.build_and_verify(
        iteration=iteration,
        dockerfile_text=dockerfile_text,
        docker_target=request.docker_target,
    )
    if outcome.build_ok and outcome.verify_ok:
        attempts.append(
            AttemptRecord(
                iteration=iteration,
                strategy=strategy,
                dockerfile_sha256=raw_sha,
                normalized_hash=norm_hash,
                status="SUCCEEDED",
                build_exit_code=outcome.build_exit_code,
                verify_exit_code=outcome.verify_exit_code,
                image_id=outcome.image_id,
            )
        )
        return EnvironmentResult(
            status="SUCCEEDED",
            mode=request.mode,
            image_id=outcome.image_id,
            image_tag=outcome.image_tag,
            dockerfile_text=dockerfile_text,
            dockerfile_sha256=raw_sha,
            attempts=attempts,
            elapsed_ms=round((time.monotonic() - started) * 1000),
        )

    failure_status: Literal["BUILD_FAILED", "VERIFY_FAILED"] = "BUILD_FAILED" if not outcome.build_ok else "VERIFY_FAILED"
    log_text = outcome.build_log if not outcome.build_ok else outcome.verify_log
    excerpt = extract_error_excerpt(redact_secrets(log_text, request.known_secrets))
    attempts.append(
        AttemptRecord(
            iteration=iteration,
            strategy=strategy,
            dockerfile_sha256=raw_sha,
            normalized_hash=norm_hash,
            status=failure_status,
            build_exit_code=outcome.build_exit_code,
            verify_exit_code=outcome.verify_exit_code if outcome.build_ok else None,
            image_id=outcome.image_id if outcome.build_ok else "",
            error_summary=str(excerpt["tail_text"])[-400:],
            matched_keywords=list(excerpt["matched_keywords"]),  # type: ignore[arg-type]
        )
    )
    code = "IMAGE_BUILD_FAILED" if not outcome.build_ok else "PROJECT_TEST_FAILED"
    return _fail(request.mode, code, f"{strategy} 模式第 {iteration} 轮失败 ({failure_status})", attempts, started)


def _fail(
    mode: DraftMode,
    code: str,
    message: str,
    attempts: list[AttemptRecord],
    started: float,
) -> EnvironmentResult:
    return EnvironmentResult(
        status="FAILED",
        mode=mode,
        error_code=code,
        error_message=message,
        attempts=attempts,
        elapsed_ms=round((time.monotonic() - started) * 1000),
    )
