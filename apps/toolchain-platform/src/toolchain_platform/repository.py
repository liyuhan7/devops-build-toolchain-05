"""通用只读 Git 仓库镜像管理、提交历史校验与跨平台无损快照导出。"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import subprocess
from typing import Any

from toolchain_platform.config import ProjectSpecV1, RepositoryConfig
from toolchain_platform.errors import RepositoryError

GIT_TIMEOUT_SECONDS = 300


@dataclass(frozen=True)
class SourceManifestEntry:
    path: str
    mode: str
    object_type: str
    blob_sha: str
    size: int | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "mode": self.mode,
            "object_type": self.object_type,
            "blob_sha": self.blob_sha,
            "size": self.size,
        }


@dataclass(frozen=True)
class SourceManifest:
    commit: str
    entries: tuple[SourceManifestEntry, ...]
    manifest_sha256: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "commit": self.commit,
            "file_count": len(self.entries),
            "manifest_sha256": self.manifest_sha256,
            "entries": [item.to_dict() for item in self.entries],
        }


@dataclass(frozen=True)
class CommitDiffSummary:
    base_commit: str
    target_commit: str
    added: tuple[str, ...]
    modified: tuple[str, ...]
    deleted: tuple[str, ...]
    renamed: tuple[tuple[str, str], ...]
    changed_paths: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "base_commit": self.base_commit,
            "target_commit": self.target_commit,
            "added": list(self.added),
            "modified": list(self.modified),
            "deleted": list(self.deleted),
            "renamed": [{"from": old, "to": new} for old, new in self.renamed],
            "changed_paths": list(self.changed_paths),
        }


@dataclass(frozen=True)
class PreparedRepository:
    repo_identity: str
    mirror_dir: Path
    base_manifest: SourceManifest
    target_manifest: SourceManifest
    diff: CommitDiffSummary
    base_archive: Path
    target_archive: Path


class GitRepositoryManager:
    """在平台私有裸镜像中完成只读 Git 操作，确保绝不改动输入仓库。"""

    def __init__(
        self,
        cache_root: str | Path,
        *,
        allowed_local_roots: list[Path] | None = None,
        git_executable: str = "git",
    ) -> None:
        self.cache_root = Path(cache_root).resolve()
        self.mirrors_dir = self.cache_root / "mirrors"
        self.snapshots_dir = self.cache_root / "snapshots"
        self.empty_hooks_dir = self.cache_root / "_empty_hooks"
        self.allowed_local_roots = (
            [root.resolve() for root in allowed_local_roots] if allowed_local_roots else None
        )
        self.git_executable = git_executable

    def _base_env(self) -> dict[str, str]:
        env = os.environ.copy()
        env["GIT_TERMINAL_PROMPT"] = "0"
        env["GIT_ASKPASS"] = "echo"
        # 移除宿主机可能干扰的 Git 仓库变量，防止误操作外部工作树
        for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR"):
            env.pop(key, None)
        return env

    def _run_git(
        self,
        args: list[str],
        *,
        cwd: Path | None = None,
        allow_file_protocol: bool = False,
        binary_output: bool = False,
        check: bool = True,
    ) -> subprocess.CompletedProcess[Any]:
        self.empty_hooks_dir.mkdir(parents=True, exist_ok=True)
        cmd = [
            self.git_executable,
            "-c",
            "core.autocrlf=false",
            "-c",
            "core.longpaths=true",
            "-c",
            f"core.hooksPath={self.empty_hooks_dir}",
            "-c",
            "protocol.ext.allow=never",
            "-c",
            f"protocol.file.allow={'always' if allow_file_protocol else 'never'}",
            *args,
        ]
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(cwd) if cwd else None,
                env=self._base_env(),
                capture_output=True,
                timeout=GIT_TIMEOUT_SECONDS,
                text=not binary_output,
                encoding=None if binary_output else "utf-8",
                errors=None if binary_output else "replace",
            )
        except FileNotFoundError as exc:
            raise RepositoryError("GIT_UNAVAILABLE", f"找不到 Git 可执行文件: {self.git_executable}") from exc
        except subprocess.TimeoutExpired as exc:
            raise RepositoryError("GIT_TIMEOUT", f"Git 命令执行超时: {' '.join(args)}", retryable=True) from exc

        if check and proc.returncode != 0:
            stderr = proc.stderr.decode("utf-8", errors="replace") if binary_output else (proc.stderr or "")
            raise RepositoryError(
                "GIT_COMMAND_FAILED",
                f"Git 命令执行失败 (exit={proc.returncode}): {stderr.strip()}",
                retryable=False,
                details={"args": args, "exit_code": proc.returncode},
            )
        return proc

    def resolve_source_locator(self, repo: RepositoryConfig) -> tuple[str, str]:
        """校验仓库位置并生成稳定的 repo_identity。"""
        if repo.kind == "https_git":
            canonical = repo.locator.rstrip("/")
            return canonical, canonical

        local_path = Path(repo.locator).expanduser().resolve()
        if not local_path.exists():
            raise RepositoryError("LOCAL_REPOSITORY_NOT_FOUND", f"本地仓库路径不存在: {local_path}")
        if self.allowed_local_roots is not None:
            if not any(
                local_path == root or root in local_path.parents for root in self.allowed_local_roots
            ):
                raise RepositoryError(
                    "LOCAL_PATH_OUT_OF_SCOPE",
                    f"本地仓库路径不在允许的输入根目录下: {local_path}",
                    details={"allowed_roots": [str(r) for r in self.allowed_local_roots]},
                )
        # 确认目标确实为有效 Git 仓库（标准工作树或裸仓库）
        probe = self._run_git(
            ["-C", str(local_path), "rev-parse", "--git-dir"],
            allow_file_protocol=True,
            check=False,
        )
        if probe.returncode != 0:
            raise RepositoryError("INVALID_GIT_REPOSITORY", f"目录不是有效的 Git 仓库: {local_path}")
        return str(local_path), f"local:{local_path.as_posix()}"

    def sync_mirror(self, repo: RepositoryConfig) -> tuple[str, Path]:
        """在私有镜像目录中同步只读裸镜像。"""
        source_locator, repo_identity = self.resolve_source_locator(repo)
        mirror_key = hashlib.sha256(repo_identity.encode("utf-8")).hexdigest()[:24]
        mirror_dir = self.mirrors_dir / f"{mirror_key}.git"
        self.mirrors_dir.mkdir(parents=True, exist_ok=True)
        allow_file = repo.kind == "local_git"

        if not mirror_dir.exists():
            self._run_git(
                ["clone", "--mirror", "--no-hardlinks", source_locator, str(mirror_dir)],
                allow_file_protocol=allow_file,
            )
        else:
            self._run_git(
                ["--git-dir", str(mirror_dir), "remote", "set-url", "origin", source_locator],
                allow_file_protocol=allow_file,
            )
            self._run_git(
                ["--git-dir", str(mirror_dir), "fetch", "--prune", "origin"],
                allow_file_protocol=allow_file,
            )
        return repo_identity, mirror_dir

    def _ensure_commit_exists(self, mirror_dir: Path, commit: str, *, allow_file: bool) -> None:
        probe = self._run_git(
            ["--git-dir", str(mirror_dir), "cat-file", "-t", commit],
            allow_file_protocol=allow_file,
            check=False,
        )
        if probe.returncode == 0 and probe.stdout.strip() == "commit":
            return
        # 远端某些非默认分支引用上的提交尝试按 SHA 精确补拉一次
        self._run_git(
            ["--git-dir", str(mirror_dir), "fetch", "--no-tags", "origin", commit],
            allow_file_protocol=allow_file,
            check=False,
        )
        retry = self._run_git(
            ["--git-dir", str(mirror_dir), "cat-file", "-t", commit],
            allow_file_protocol=allow_file,
            check=False,
        )
        if retry.returncode != 0 or retry.stdout.strip() != "commit":
            raise RepositoryError(
                "COMMIT_NOT_FOUND",
                f"仓库中不存在指定的提交对象: {commit}",
                details={"commit": commit},
            )

    def _verify_ancestor(self, mirror_dir: Path, base_commit: str, target_commit: str) -> None:
        proc = self._run_git(
            ["--git-dir", str(mirror_dir), "merge-base", "--is-ancestor", base_commit, target_commit],
            check=False,
        )
        if proc.returncode == 0:
            return
        raise RepositoryError(
            "NON_ANCESTOR_COMMITS",
            f"base_commit ({base_commit}) 不是 target_commit ({target_commit}) 的祖先提交",
            details={"base_commit": base_commit, "target_commit": target_commit},
        )

    def build_source_manifest(self, mirror_dir: Path, commit: str) -> SourceManifest:
        """基于 Git 对象树构建跨平台一致的 Linux 源码清单，并检测不支持的子模块或 LFS。"""
        proc = self._run_git(
            ["--git-dir", str(mirror_dir), "ls-tree", "-r", "-l", "-z", commit],
            binary_output=True,
        )
        raw_records = [item for item in proc.stdout.split(b"\x00") if item]
        entries: list[SourceManifestEntry] = []
        submodules: list[str] = []

        for record in raw_records:
            meta_bytes, _, path_bytes = record.partition(b"\t")
            meta_parts = meta_bytes.decode("ascii").split()
            mode, obj_type, blob_sha, size_field = meta_parts[0], meta_parts[1], meta_parts[2], meta_parts[3]
            path_text = path_bytes.decode("utf-8", errors="surrogateescape")
            if mode == "160000" or obj_type == "commit":
                submodules.append(path_text)
                continue
            size = None if size_field == "-" else int(size_field)
            entries.append(
                SourceManifestEntry(
                    path=path_text,
                    mode=mode,
                    object_type=obj_type,
                    blob_sha=blob_sha,
                    size=size,
                )
            )

        if submodules:
            raise RepositoryError(
                "UNSUPPORTED_REPOSITORY_FEATURE",
                f"提交 {commit} 包含 Git 子模块，当前不支持子模块分析: {submodules}",
                details={"feature": "git_submodule", "paths": submodules},
            )

        entries.sort(key=lambda item: item.path)
        if any(item.path == ".gitattributes" for item in entries):
            attrs = self.read_blob_text(mirror_dir, commit, ".gitattributes")
            if "filter=lfs" in attrs:
                raise RepositoryError(
                    "UNSUPPORTED_REPOSITORY_FEATURE",
                    f"提交 {commit} 使用了 Git LFS，当前不支持 LFS 对象分析",
                    details={"feature": "git_lfs"},
                )

        canonical = json.dumps(
            {"commit": commit, "entries": [item.to_dict() for item in entries]},
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode("utf-8")
        manifest_sha = hashlib.sha256(canonical).hexdigest()
        return SourceManifest(commit=commit, entries=tuple(entries), manifest_sha256=manifest_sha)

    def read_blob_text(self, mirror_dir: Path, commit: str, relative_path: str) -> str:
        """从裸镜像按 POSIX 相对路径直接读取指定提交的文件文本。"""
        proc = self._run_git(
            ["--git-dir", str(mirror_dir), "show", f"{commit}:{relative_path}"],
            binary_output=True,
        )
        return proc.stdout.decode("utf-8", errors="replace")

    def compute_diff(self, mirror_dir: Path, base_commit: str, target_commit: str) -> CommitDiffSummary:
        """计算 base_commit -> target_commit 的结构化变更清单。"""
        proc = self._run_git(
            [
                "--git-dir",
                str(mirror_dir),
                "diff",
                "--name-status",
                "-M",
                "-z",
                base_commit,
                target_commit,
            ],
            binary_output=True,
        )
        tokens = [item.decode("utf-8", errors="surrogateescape") for item in proc.stdout.split(b"\x00") if item]
        added: list[str] = []
        modified: list[str] = []
        deleted: list[str] = []
        renamed: list[tuple[str, str]] = []
        changed: set[str] = set()

        index = 0
        while index < len(tokens):
            status = tokens[index]
            if status.startswith(("R", "C")):
                old_path = tokens[index + 1]
                new_path = tokens[index + 2]
                renamed.append((old_path, new_path))
                changed.add(old_path)
                changed.add(new_path)
                index += 3
                continue
            path = tokens[index + 1]
            if status.startswith("A"):
                added.append(path)
            elif status.startswith("D"):
                deleted.append(path)
            else:
                modified.append(path)
            changed.add(path)
            index += 2

        return CommitDiffSummary(
            base_commit=base_commit,
            target_commit=target_commit,
            added=tuple(sorted(added)),
            modified=tuple(sorted(modified)),
            deleted=tuple(sorted(deleted)),
            renamed=tuple(sorted(renamed)),
            changed_paths=tuple(sorted(changed)),
        )

    def export_archive(self, mirror_dir: Path, commit: str, output_tar: Path) -> Path:
        """使用 git archive 导出保留 POSIX 权限、大小写与符号链接的确定性 tar 归档。"""
        output_tar.parent.mkdir(parents=True, exist_ok=True)
        temp_tar = output_tar.with_suffix(output_tar.suffix + ".tmp")
        self._run_git(
            ["--git-dir", str(mirror_dir), "archive", "--format=tar", f"--output={temp_tar}", commit],
        )
        os.replace(temp_tar, output_tar)
        return output_tar

    def prepare(self, spec: ProjectSpecV1, snapshot_dir: Path | None = None) -> PreparedRepository:
        """完成同步镜像、双提交与祖先校验、清单计算以及 tar 快照导出。"""
        repo_identity, mirror_dir = self.sync_mirror(spec.repository)
        allow_file = spec.repository.kind == "local_git"
        base_commit = spec.source.base_commit
        target_commit = spec.source.target_commit

        self._ensure_commit_exists(mirror_dir, base_commit, allow_file=allow_file)
        self._ensure_commit_exists(mirror_dir, target_commit, allow_file=allow_file)
        self._verify_ancestor(mirror_dir, base_commit, target_commit)

        base_manifest = self.build_source_manifest(mirror_dir, base_commit)
        target_manifest = self.build_source_manifest(mirror_dir, target_commit)
        diff = self.compute_diff(mirror_dir, base_commit, target_commit)

        target_root = snapshot_dir or (self.snapshots_dir / hashlib.sha256(repo_identity.encode("utf-8")).hexdigest()[:16])
        base_archive = self.export_archive(mirror_dir, base_commit, target_root / f"{base_commit}.tar")
        target_archive = self.export_archive(mirror_dir, target_commit, target_root / f"{target_commit}.tar")

        return PreparedRepository(
            repo_identity=repo_identity,
            mirror_dir=mirror_dir,
            base_manifest=base_manifest,
            target_manifest=target_manifest,
            diff=diff,
            base_archive=base_archive,
            target_archive=target_archive,
        )
