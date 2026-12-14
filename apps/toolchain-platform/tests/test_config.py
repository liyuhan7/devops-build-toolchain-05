"""ProjectSpecV1 配置校验、路径边界与标准库隔离单元测试。"""

from __future__ import annotations

from pathlib import Path
import platform as stdlib_platform

import pytest

from toolchain_platform.config import load_project_spec, parse_project_spec
from toolchain_platform.errors import ConfigValidationError

BASE_SHA = "a" * 40
TARGET_SHA = "b" * 40


def _valid_payload() -> dict:
    return {
        "schema_version": "toolchain-project-1",
        "name": "demo-c-project",
        "repository": {
            "kind": "https_git",
            "locator": "https://github.com/example/demo.git",
        },
        "source": {
            "base_commit": BASE_SHA,
            "target_commit": TARGET_SHA,
        },
        "build": {
            "system": "gnu_make",
            "workdir": "sub/dir",
            "clean_command": ["make", "clean"],
            "command": ["make", "-j1", "all"],
            "test_command": ["make", "check"],
            "environment": {"CFLAGS": "-O2"},
            "timeout_seconds": 300,
        },
        "draft": {
            "mode": "auto",
            "documents": ["README.md"],
        },
    }


def test_stdlib_platform_is_not_shadowed() -> None:
    repo_root = Path(__file__).resolve().parents[3]
    stdlib_file = Path(stdlib_platform.__file__ or "").resolve()
    assert repo_root not in stdlib_file.parents
    assert stdlib_platform.system()


def test_valid_spec_and_deterministic_config_id(tmp_path: Path) -> None:
    spec = parse_project_spec(_valid_payload())
    assert spec.build.workdir == "sub/dir"
    assert spec.configuration_id().startswith("cfg-")
    assert len(spec.config_hash()) == 64

    # 仅改变环境变量字典顺序不影响规范化配置摘要
    other_payload = _valid_payload()
    other_payload["build"]["environment"] = {"B": "2", "A": "1"}
    spec_a = parse_project_spec(other_payload)
    other_payload["build"]["environment"] = {"A": "1", "B": "2"}
    spec_b = parse_project_spec(other_payload)
    assert spec_a.config_hash() == spec_b.config_hash()

    yaml_file = tmp_path / "project.yaml"
    yaml_file.write_text(
        """
schema_version: toolchain-project-1
name: yaml-demo
repository:
  kind: local_git
  locator: /imports/demo
source:
  base_commit: aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
  target_commit: bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb
build:
  command: [make, -j1, all]
  test_command: [make, test]
draft:
  mode: existing_dockerfile
""".strip(),
        encoding="utf-8",
    )
    loaded = load_project_spec(yaml_file)
    assert loaded.draft.dockerfile_path == "Dockerfile"
    assert loaded.build.clean_command is None


def test_rejects_extra_fields_and_invalid_commits() -> None:
    payload = _valid_payload()
    payload["unexpected_key"] = True
    with pytest.raises(ConfigValidationError):
        parse_project_spec(payload)

    same_commit = _valid_payload()
    same_commit["source"]["target_commit"] = BASE_SHA
    with pytest.raises(ConfigValidationError):
        parse_project_spec(same_commit)

    short_sha = _valid_payload()
    short_sha["source"]["base_commit"] = "abc123"
    with pytest.raises(ConfigValidationError):
        parse_project_spec(short_sha)


def test_rejects_inline_credentials_and_llm_env_leak() -> None:
    with_creds = _valid_payload()
    with_creds["repository"]["locator"] = "https://user:token@github.com/example/demo.git"
    with pytest.raises(ConfigValidationError):
        parse_project_spec(with_creds)

    with_secret_env = _valid_payload()
    with_secret_env["build"]["environment"]["DRAFT_LLM_API_KEY"] = "dummy-value"
    with pytest.raises(ConfigValidationError):
        parse_project_spec(with_secret_env)


def test_rejects_path_escape_and_makefile_conflict() -> None:
    escaped = _valid_payload()
    escaped["build"]["workdir"] = "../outside"
    with pytest.raises(ConfigValidationError):
        parse_project_spec(escaped)

    non_make = _valid_payload()
    non_make["build"]["command"] = ["cmake", "--build", "."]
    with pytest.raises(ConfigValidationError):
        parse_project_spec(non_make)

    conflict_mk = _valid_payload()
    conflict_mk["build"]["makefiles"] = ["Makefile.a"]
    conflict_mk["build"]["command"] = ["make", "-f", "Makefile.b", "all"]
    with pytest.raises(ConfigValidationError):
        parse_project_spec(conflict_mk)

    too_many_docs = _valid_payload()
    too_many_docs["draft"]["documents"] = ["README.md", "INSTALL.md", "BUILD.md"]
    with pytest.raises(ConfigValidationError):
        parse_project_spec(too_many_docs)
