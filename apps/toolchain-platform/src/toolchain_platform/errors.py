"""平台统一结构化错误定义，与公共 error.schema.json 保持字段对齐。"""

from __future__ import annotations

from typing import Any


class PlatformError(Exception):
    """平台可结构化序列化的业务与执行异常。"""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        retryable: bool = False,
        phase: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable
        self.phase = phase
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "code": self.code,
            "message": self.message,
            "retryable": self.retryable,
        }
        if self.phase:
            payload["phase"] = self.phase
        if self.details:
            payload["details"] = self.details
        return payload


class ConfigValidationError(PlatformError):
    """项目配置校验失败。"""

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(
            "INVALID_PROJECT_CONFIG",
            message,
            retryable=False,
            phase="config",
            details=details,
        )


class RepositoryError(PlatformError):
    """Git 仓库镜像、提交校验或快照导出失败。"""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        retryable: bool = False,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            code,
            message,
            retryable=retryable,
            phase="repository",
            details=details,
        )


class ExecutionError(PlatformError):
    """Docker 执行平面、命名卷或容器运行失败。"""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        retryable: bool = False,
        phase: str = "execution",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            code,
            message,
            retryable=retryable,
            phase=phase,
            details=details,
        )
