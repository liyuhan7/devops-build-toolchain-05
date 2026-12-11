"""通用只读 Git 仓库管理、祖先校验、无损快照与零污染单元测试。"""

from __future__ import annotations

from pathlib import Path
import subprocess
import tarfile

import pytest

from toolchain_platform.config import parse_project_spec
from toolchain_platform.errors import RepositoryError
from toolchain_platform.repository import GitRepositoryManager


def _git(repo_dir: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo_dir), *args],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return proc.stdout.strip()


def _init_sample_repo(repo_dir: Path) -> dict[str, str]:
    repo_dir.mkdir(parents=True)
    _git(repo_dir, "init")
    _git(repo_dir, "config", "user.name", "Tester")
    _git(repo_dir, "config", "user.email", "tester@example.invalid")

    (repo_dir / "src").mkdir()
    (repo_dir / "src" / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")
    (repo_dir / "dir with space").mkdir()
    (repo_dir / "dir with space" / "note.txt").write_text("hello\n", encoding="utf-8")
    (repo_dir / "Makefile").write_text("all:\n\t@true\n", encoding="utf-8")
    _git(repo_dir, "add", ".")
    _git(repo_dir, "commit", "-m", "chore: c0")
    c0 = _git(repo_dir, "rev-parse", "HEAD")

    # 在 Git 索引中写入符号链接条目与可执行脚本，验证跨平台无损保留
    blob_sha = _git(repo_dir, "hash-object", "-w", "--stdin") if False else ""
    link_proc = subprocess.run(
        ["git", "-C", str(repo_dir), "hash-object", "-w", "--stdin"],
        input="src/main.c",
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    blob_sha = link_proc.stdout.strip()
    _git(repo_dir, "update-index", "--add", "--cacheinfo", f"120000,{blob_sha},link_main.c")
    (repo_dir / "src" / "extra.h").write_text("#define X 1\n", encoding="utf-8")
    (repo_dir / "src" / "main.c").write_text('#include "extra.h"\nint main(void) { return X; }\n', encoding="utf-8")
    _git(repo_dir, "add", "src/extra.h", "src/main.c")
    _git(repo_dir, "commit", "-m", "feat: c1")
    c1 = _git(repo_dir, "rev-parse", "HEAD")

    # 制造一条不以 c1 为祖先的旁路分支提交，用于测试 NON_ANCESTOR_COMMITS
    _git(repo_dir, "checkout", "-b", "side", c0)
    (repo_dir / "side.txt").write_text("side\n", encoding="utf-8")
    _git(repo_dir, "add", "side.txt")
    _git(repo_dir, "commit", "-m", "chore: side branch")
    side = _git(repo_dir, "rev-parse", "HEAD")

    # 切回主分支并留下未跟踪文件，验证管理器绝不触碰原仓库工作区
    _git(repo_dir, "checkout", "-")
    (repo_dir / "untracked_user_file.txt").write_text("keep me\n", encoding="utf-8")
    return {"c0": c0, "c1": c1, "side": side}


def _spec_for(repo_dir: Path, base_commit: str, target_commit: str):
    return parse_project_spec(
        {
            "schema_version": "toolchain-project-1",
            "name": "repo-unit",
            "repository": {"kind": "local_git", "locator": str(repo_dir)},
            "source": {"base_commit": base_commit, "target_commit": target_commit},
            "build": {"command": ["make", "-j1", "all"], "test_command": ["make", "check"]},
            "draft": {"mode": "existing_dockerfile"},
        }
    )


def test_prepare_preserves_input_repo_and_exports_tar_and_manifest(tmp_path: Path) -> None:
    repo_dir = tmp_path / "source-repo"
    commits = _init_sample_repo(repo_dir)
    before_head = _git(repo_dir, "rev-parse", "HEAD")
    before_status = _git(repo_dir, "status", "--short")

    manager = GitRepositoryManager(tmp_path / "cache")
    prepared = manager.prepare(_spec_for(repo_dir, commits["c0"], commits["c1"]))

    assert _git(repo_dir, "rev-parse", "HEAD") == before_head
    assert _git(repo_dir, "status", "--short") == before_status
    assert (repo_dir / "untracked_user_file.txt").read_text(encoding="utf-8") == "keep me\n"

    # 确认清单包含空格路径与 120000 符号链接条目
    c1_entries = {item.path: item for item in prepared.target_manifest.entries}
    assert "dir with space/note.txt" in c1_entries
    assert c1_entries["link_main.c"].mode == "120000"
    assert "src/extra.h" in prepared.diff.added
    assert "src/main.c" in prepared.diff.modified

    # 确认 tar 归档保留符号链接与全部提交内容，且不包含未跟踪文件
    with tarfile.open(prepared.target_archive, "r") as tf:
        members = {m.name: m for m in tf.getmembers()}
        assert "src/extra.h" in members
        assert "dir with space/note.txt" in members
        assert "link_main.c" in members and members["link_main.c"].issym()
        assert "untracked_user_file.txt" not in members


def test_rejects_missing_commit_and_non_ancestor_and_out_of_scope(tmp_path: Path) -> None:
    repo_dir = tmp_path / "source-repo"
    commits = _init_sample_repo(repo_dir)
    manager = GitRepositoryManager(tmp_path / "cache")

    with pytest.raises(RepositoryError) as missing_err:
        manager.prepare(_spec_for(repo_dir, commits["c0"], "f" * 40))
    assert missing_err.value.code == "COMMIT_NOT_FOUND"

    with pytest.raises(RepositoryError) as non_anc_err:
        manager.prepare(_spec_for(repo_dir, commits["side"], commits["c1"]))
    assert non_anc_err.value.code == "NON_ANCESTOR_COMMITS"

    scoped_manager = GitRepositoryManager(
        tmp_path / "cache-scoped",
        allowed_local_roots=[tmp_path / "allowed-only"],
    )
    with pytest.raises(RepositoryError) as scope_err:
        scoped_manager.prepare(_spec_for(repo_dir, commits["c0"], commits["c1"]))
    assert scope_err.value.code == "LOCAL_PATH_OUT_OF_SCOPE"


def test_rejects_git_lfs_repository(tmp_path: Path) -> None:
    repo_dir = tmp_path / "lfs-repo"
    repo_dir.mkdir()
    _git(repo_dir, "init")
    _git(repo_dir, "config", "user.name", "Tester")
    _git(repo_dir, "config", "user.email", "tester@example.invalid")
    (repo_dir / "a.txt").write_text("1\n", encoding="utf-8")
    _git(repo_dir, "add", ".")
    _git(repo_dir, "commit", "-m", "c0")
    c0 = _git(repo_dir, "rev-parse", "HEAD")

    (repo_dir / ".gitattributes").write_text("*.bin filter=lfs diff=lfs merge=lfs -text\n", encoding="utf-8")
    _git(repo_dir, "add", ".gitattributes")
    _git(repo_dir, "commit", "-m", "c1 lfs")
    c1 = _git(repo_dir, "rev-parse", "HEAD")

    manager = GitRepositoryManager(tmp_path / "cache")
    with pytest.raises(RepositoryError) as exc:
        manager.prepare(_spec_for(repo_dir, c0, c1))
    assert exc.value.code == "UNSUPPORTED_REPOSITORY_FEATURE"
