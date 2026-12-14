"""统一项目配置模型 ProjectSpecV1 校验、规范化与配置摘要计算。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path, PurePosixPath
import re
from typing import Any, Literal
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator
import yaml

from toolchain_platform.errors import ConfigValidationError

SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
SENSITIVE_ENV_PREFIXES = ("DRAFT_LLM_",)
ALLOWED_MAKE_BINARIES = frozenset({"make", "gmake"})


def _normalize_relative_posix_path(raw: str, *, allow_dot: bool = False) -> str:
    """将输入路径规范为源码根内的 POSIX 相对路径，阻断绝对路径与父目录逃逸。"""
    text = raw.strip().replace("\\", "/")
    if not text:
        raise ValueError("路径不能为空")
    if text.startswith("/") or re.match(r"^[A-Za-z]:", text):
        raise ValueError(f"仅允许源码根内相对路径: {raw}")

    parts: list[str] = []
    for part in PurePosixPath(text).parts:
        if part in ("", "."):
            continue
        if part == "..":
            raise ValueError(f"路径禁止越出源码根: {raw}")
        parts.append(part)

    if not parts:
        if allow_dot:
            return "."
        raise ValueError(f"路径必须指向具体文件或子目录: {raw}")
    return "/".join(parts)


def _extract_make_files_from_argv(argv: list[str]) -> list[str]:
    """从 GNU Make 命令参数中提取通过 -f/--file/--makefile 显式声明的 Makefile。"""
    extracted: list[str] = []
    index = 1
    while index < len(argv):
        token = argv[index]
        if token in ("-f", "--file", "--makefile"):
            if index + 1 >= len(argv):
                raise ValueError(f"构建命令参数 {token} 缺少文件名")
            extracted.append(_normalize_relative_posix_path(argv[index + 1]))
            index += 2
            continue
        if token.startswith("-f") and len(token) > 2:
            extracted.append(_normalize_relative_posix_path(token[2:]))
        elif token.startswith("--file="):
            extracted.append(_normalize_relative_posix_path(token.split("=", 1)[1]))
        elif token.startswith("--makefile="):
            extracted.append(_normalize_relative_posix_path(token.split("=", 1)[1]))
        index += 1
    return extracted


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RepositoryConfig(StrictModel):
    kind: Literal["https_git", "local_git"]
    locator: str = Field(min_length=1)

    @model_validator(mode="after")
    def _validate_locator(self) -> "RepositoryConfig":
        locator = self.locator.strip()
        if not locator:
            raise ValueError("repository.locator 不能为空")
        if self.kind == "https_git":
            parsed = urlparse(locator)
            if parsed.scheme != "https" or not parsed.hostname:
                raise ValueError("https_git 仓库必须使用有效 HTTPS URL")
            # 阻断在配置中携带内联账号密码，避免凭证落盘与日志泄露
            if parsed.username or parsed.password or "@" in parsed.netloc:
                raise ValueError("https_git URL 禁止携带内联凭据")
        self.locator = locator
        return self


class SourceCommitPair(StrictModel):
    base_commit: str
    target_commit: str

    @field_validator("base_commit", "target_commit")
    @classmethod
    def _validate_sha40(cls, value: str) -> str:
        if not SHA40_RE.match(value):
            raise ValueError("提交标识必须为 40 位小写十六进制 SHA")
        return value

    @model_validator(mode="after")
    def _validate_distinct_commits(self) -> "SourceCommitPair":
        if self.base_commit == self.target_commit:
            raise ValueError("base_commit 与 target_commit 不能相同")
        return self


class BuildConfig(StrictModel):
    system: Literal["gnu_make"] = "gnu_make"
    workdir: str = "."
    makefiles: list[str] = Field(default_factory=list)
    prepare_command: list[str] | None = None
    clean_command: list[str] | None = None
    command: list[str] = Field(min_length=1)
    test_command: list[str] = Field(min_length=1)
    environment: dict[str, str] = Field(default_factory=dict)
    timeout_seconds: int = Field(default=600, ge=1, le=7200)

    @field_validator("workdir")
    @classmethod
    def _validate_workdir(cls, value: str) -> str:
        return _normalize_relative_posix_path(value, allow_dot=True)

    @field_validator("makefiles")
    @classmethod
    def _validate_makefiles(cls, values: list[str]) -> list[str]:
        normalized = [_normalize_relative_posix_path(item) for item in values]
        if len(set(normalized)) != len(normalized):
            raise ValueError("build.makefiles 不能包含重复项")
        return normalized

    @field_validator("prepare_command", "clean_command")
    @classmethod
    def _validate_optional_argv(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        if not value or any(not item.strip() for item in value):
            raise ValueError("可选命令参数数组若非空则不能包含空白项")
        return value

    @field_validator("command", "test_command")
    @classmethod
    def _validate_required_argv(cls, value: list[str]) -> list[str]:
        if not value or any(not item.strip() for item in value):
            raise ValueError("构建或测试命令参数数组不能为空或包含空白项")
        return value

    @field_validator("environment")
    @classmethod
    def _validate_environment(cls, env: dict[str, str]) -> dict[str, str]:
        for key in env:
            if not key.strip():
                raise ValueError("build.environment 包含空环境变量名")
            if key.upper().startswith(SENSITIVE_ENV_PREFIXES):
                raise ValueError(f"build.environment 禁止传递模型密钥相关变量: {key}")
        return env

    @model_validator(mode="after")
    def _validate_make_consistency(self) -> "BuildConfig":
        binary_name = PurePosixPath(self.command[0].replace("\\", "/")).name
        if binary_name not in ALLOWED_MAKE_BINARIES:
            raise ValueError(f"build.command 首项必须为 make 或 gmake，实际为: {self.command[0]}")

        argv_makefiles = _extract_make_files_from_argv(self.command)
        if self.makefiles and argv_makefiles and self.makefiles != argv_makefiles:
            raise ValueError(
                f"build.makefiles ({self.makefiles}) 与 build.command -f ({argv_makefiles}) 冲突"
            )
        return self


class DraftConfig(StrictModel):
    mode: Literal["auto", "replay", "existing_dockerfile"] = "auto"
    documents: list[str] = Field(default_factory=lambda: ["README.md"])
    dockerfile_path: str | None = None
    docker_context: str = "."
    docker_target: str | None = None
    replay_manifest: str | None = None
    iteration_limit: int = Field(default=6, ge=1, le=20)
    total_timeout_seconds: int = Field(default=1800, ge=30, le=14400)

    @field_validator("documents")
    @classmethod
    def _validate_documents(cls, values: list[str]) -> list[str]:
        if len(values) > 2:
            raise ValueError("draft.documents 最多允许指定 2 份文档")
        normalized = [_normalize_relative_posix_path(item) for item in values]
        if len(set(normalized)) != len(normalized):
            raise ValueError("draft.documents 不能包含重复项")
        return normalized

    @field_validator("docker_context")
    @classmethod
    def _validate_docker_context(cls, value: str) -> str:
        return _normalize_relative_posix_path(value, allow_dot=True)

    @field_validator("dockerfile_path")
    @classmethod
    def _validate_dockerfile_path(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _normalize_relative_posix_path(value)

    @model_validator(mode="after")
    def _validate_mode_fields(self) -> "DraftConfig":
        if self.mode == "existing_dockerfile" and self.dockerfile_path is None:
            self.dockerfile_path = "Dockerfile"
        if self.mode == "replay" and not self.replay_manifest:
            raise ValueError("draft.mode=replay 时必须提供 draft.replay_manifest")
        return self


class AnalysisConfig(StrictModel):
    engine_profile: Literal["generic-gnu-make-1"] = "generic-gnu-make-1"
    fallback_policy: Literal["full", "fail"] = "full"
    refresh_cost_ratio: float = Field(default=0.8, gt=0.0, le=1.0)


class RepairConfig(StrictModel):
    enabled: bool = True
    scope: Literal["current_missing", "introduced_only"] = "current_missing"
    allowed_declaration_paths: list[str] = Field(default_factory=lambda: ["Makefile", "*.mk"])
    maximum_changed_files: int = Field(default=3, ge=1, le=20)

    @field_validator("allowed_declaration_paths")
    @classmethod
    def _validate_allowed_paths(cls, values: list[str]) -> list[str]:
        if not values:
            raise ValueError("repair.allowed_declaration_paths 不能为空")
        normalized = [_normalize_relative_posix_path(item) for item in values]
        if len(set(normalized)) != len(normalized):
            raise ValueError("repair.allowed_declaration_paths 不能包含重复项")
        return normalized


class ValidationConfig(StrictModel):
    shadow_full_check: bool = False


class ProjectSpecV1(StrictModel):
    schema_version: Literal["toolchain-project-1"] = "toolchain-project-1"
    name: str = Field(min_length=1, max_length=128)
    repository: RepositoryConfig
    source: SourceCommitPair
    build: BuildConfig
    draft: DraftConfig = Field(default_factory=DraftConfig)
    analysis: AnalysisConfig = Field(default_factory=AnalysisConfig)
    repair: RepairConfig = Field(default_factory=RepairConfig)
    validation: ValidationConfig = Field(default_factory=ValidationConfig)

    @field_validator("name")
    @classmethod
    def _validate_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("项目名称不能为空")
        return cleaned

    def canonical_configuration(self) -> dict[str, Any]:
        """提取影响构建与依赖分析结果的规范化配置，用于跨阶段与基线复用身份判定。"""
        effective_makefiles = self.build.makefiles or _extract_make_files_from_argv(self.build.command)
        return {
            "build_system": self.build.system,
            "workdir": self.build.workdir,
            "makefiles": effective_makefiles,
            "prepare_command": self.build.prepare_command,
            "clean_command": self.build.clean_command,
            "command": self.build.command,
            "test_command": self.build.test_command,
            "environment": dict(sorted(self.build.environment.items())),
            "timeout_seconds": self.build.timeout_seconds,
            "engine_profile": self.analysis.engine_profile,
        }

    def config_hash(self) -> str:
        encoded = json.dumps(
            self.canonical_configuration(),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    def configuration_id(self) -> str:
        """兼容公共契约的稳定配置标识，同时内部另存完整 config_hash。"""
        return f"cfg-{self.config_hash()[:16]}"


def parse_project_spec(data: dict[str, Any]) -> ProjectSpecV1:
    """将原始字典校验为 ProjectSpecV1，失败时抛出结构化 ConfigValidationError。"""
    try:
        return ProjectSpecV1.model_validate(data)
    except ValidationError as exc:
        raise ConfigValidationError(
            "项目配置校验失败",
            details={"errors": exc.errors(include_url=False)},
        ) from exc


def load_project_spec(path: str | Path) -> ProjectSpecV1:
    """从 YAML 或 JSON 文件读取并校验 ProjectSpecV1。"""
    file_path = Path(path)
    if not file_path.is_file():
        raise ConfigValidationError(f"配置文件不存在: {file_path}")
    try:
        raw_text = file_path.read_text(encoding="utf-8")
        raw_data = yaml.safe_load(raw_text)
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigValidationError(f"配置文件解析失败: {exc}") from exc

    if not isinstance(raw_data, dict):
        raise ConfigValidationError("配置文件顶层必须为映射对象")
    return parse_project_spec(raw_data)
