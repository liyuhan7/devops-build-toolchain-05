"""阶段 1 端到端冒烟入口：支持直接加载 ProjectSpecV1 YAML 或基于内置 fixture 构建临时仓库实跑。"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

REPO_ROOT = Path(__file__).resolve().parents[2]
PLATFORM_SRC = REPO_ROOT / "apps" / "toolchain-platform" / "src"
if str(PLATFORM_SRC) not in sys.path:
    sys.path.insert(0, str(PLATFORM_SRC))

from toolchain_platform.config import ProjectSpecV1, load_project_spec, parse_project_spec  # noqa: E402
from toolchain_platform.execution.pipeline_runner import DockerPipelineExecutor  # noqa: E402
from toolchain_platform.reporting import build_json_report, render_html_report  # noqa: E402
from toolchain_platform.runner import Stage1SmokeRunner  # noqa: E402
from toolchain_platform.storage import PlatformStorage  # noqa: E402


def _create_fixture_repo(repo_dir: Path, *, base_image_override: str | None = None) -> tuple[str, str]:
    """基于 fixtures/platform/multifile_calc 创建独立临时 Git 仓库与 C0/C1 提交。"""
    src_fixture = REPO_ROOT / "fixtures" / "platform" / "multifile_calc"
    shutil.copytree(src_fixture, repo_dir)
    if base_image_override:
        (repo_dir / "Dockerfile").write_text(
            f"FROM {base_image_override}\nWORKDIR /workspace\n",
            encoding="utf-8",
        )

    def git(*cmd: str) -> str:
        proc = subprocess.run(
            ["git", "-C", str(repo_dir), *cmd],
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        return proc.stdout.strip()

    git("init")
    git("config", "user.name", "Toolchain Smoke")
    git("config", "user.email", "smoke@example.invalid")
    git("add", ".")
    git("commit", "-m", "chore: 初始化 C0 基准版本")
    c0 = git("rev-parse", "HEAD")

    # C1：在 format.c 中新增 version.h 引用，但 Makefile 暂未补齐声明
    format_c = repo_dir / "src" / "format.c"
    format_c.write_text(
        '#include "ops.h"\n#include "version.h"\n\nint format_summary(int value) {\n    return value + (CALC_FACTOR - 1);\n}\n',
        encoding="utf-8",
    )
    git("add", "src/format.c")
    git("commit", "-m", "feat: 在 format.c 中引入 version.h 常量")
    c1 = git("rev-parse", "HEAD")
    return c0, c1


def _create_fzy_repo(repo_dir: Path, *, base_image_override: str | None = None) -> tuple[str, str]:
    """复用仓库 fixtures/e3/fzy 与 c0/c1 补丁在临时目录构建只读 fzy 测试仓库。"""
    src_fzy = REPO_ROOT / "fixtures" / "e3" / "fzy"
    c0_patch = REPO_ROOT / "fixtures" / "e3" / "echecker" / "c0.patch"
    c1_patch = REPO_ROOT / "fixtures" / "e3" / "echecker" / "c1.patch"
    shutil.copytree(src_fzy, repo_dir)
    base_img = base_image_override or "debian:bookworm-slim"
    (repo_dir / "Dockerfile").write_text(
        f"FROM {base_img}\nWORKDIR /workspace\n",
        encoding="utf-8",
    )

    def git(*cmd: str) -> str:
        proc = subprocess.run(
            ["git", "-c", "core.autocrlf=false", "-C", str(repo_dir), *cmd],
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        return proc.stdout.strip()

    git("init")
    git("config", "user.name", "Toolchain Smoke")
    git("config", "user.email", "smoke@example.invalid")
    git("apply", "--whitespace=nowarn", str(c0_patch))
    git("add", ".")
    git("commit", "-m", "chore: fzy C0 基准版本")
    c0 = git("rev-parse", "HEAD")

    git("apply", "--whitespace=nowarn", str(c1_patch))
    git("add", ".")
    git("commit", "-m", "feat: fzy C1 引入 e3_c1_marker.h")
    c1 = git("rev-parse", "HEAD")
    return c0, c1


def main() -> int:
    parser = argparse.ArgumentParser(description="运行端到端执行骨架或完整五阶段真容器闭环")
    parser.add_argument("--config", default=None, help="ProjectSpecV1 YAML/JSON 配置文件路径")
    parser.add_argument("--fixture", action="store_true", help="使用内置 multifile_calc 临时仓库运行")
    parser.add_argument("--fzy", action="store_true", help="复用仓库既有 fzy 样本（C0->C1）通过通用配置运行")
    parser.add_argument("--full-pipeline", action="store_true", help="运行完整五阶段（含 C0/C1/增量对照与 6 步修复门禁）")
    parser.add_argument("--base-image", default=None, help="可选：覆盖临时 fixture Dockerfile 的基础镜像（便于离线复用本地镜像）")
    parser.add_argument("--local-repo", default=None, help="可选：用本地已克隆副本路径替代配置中的远端仓库地址（便于断网或规避网络抖动复跑）")
    parser.add_argument("--output-dir", default=None, help="结果 JSON/HTML 输出目录")
    args = parser.parse_args()

    if not args.config and not args.fixture and not args.fzy:
        parser.error("必须指定 --config、--fixture 或 --fzy")

    with tempfile.TemporaryDirectory(prefix="tc-smoke-") as tmp_root:
        tmp_path = Path(tmp_root)
        if args.fzy:
            repo_dir = tmp_path / "fzy-repo"
            c0, c1 = _create_fzy_repo(repo_dir, base_image_override=args.base_image)
            spec = parse_project_spec(
                {
                    "schema_version": "toolchain-project-1",
                    "name": "fzy",
                    "repository": {"kind": "local_git", "locator": str(repo_dir)},
                    "source": {"base_commit": c0, "target_commit": c1},
                    "build": {
                        "system": "gnu_make",
                        "workdir": ".",
                        "clean_command": ["make", "veryclean"],
                        "command": ["make", "-j1", "CC=gcc", "fzy"],
                        "test_command": ["make", "CC=gcc", "check"],
                    },
                    "draft": {
                        "mode": "existing_dockerfile",
                        "dockerfile_path": "Dockerfile",
                    },
                    "validation": {
                        "shadow_full_check": True,
                    },
                }
            )
        elif args.fixture:
            repo_dir = tmp_path / "fixture-repo"
            c0, c1 = _create_fixture_repo(repo_dir, base_image_override=args.base_image)
            spec: ProjectSpecV1 = parse_project_spec(
                {
                    "schema_version": "toolchain-project-1",
                    "name": "multifile-calc",
                    "repository": {"kind": "local_git", "locator": str(repo_dir)},
                    "source": {"base_commit": c0, "target_commit": c1},
                    "build": {
                        "system": "gnu_make",
                        "workdir": ".",
                        "clean_command": ["make", "clean"],
                        "command": ["make", "-j1", "all"],
                        "test_command": ["make", "check"],
                    },
                    "draft": {
                        "mode": "existing_dockerfile",
                        "dockerfile_path": "Dockerfile",
                    },
                    "validation": {
                        "shadow_full_check": True,
                    },
                }
            )
        else:
            spec = load_project_spec(args.config)
            if args.local_repo:
                raw_cfg = spec.model_dump(mode="json")
                raw_cfg["repository"] = {"kind": "local_git", "locator": str(Path(args.local_repo).resolve())}
                spec = parse_project_spec(raw_cfg)

        if args.full_pipeline:
            import threading

            storage = PlatformStorage(tmp_path / "platform-data")
            proj = storage.create_project(spec)
            job, _ = storage.create_pipeline_job(
                project_id=proj["project_id"],
                request_snapshot=spec.model_dump(mode="json"),
            )
            claimed = storage.claim_next_queued_job("cli-full-smoke")
            assert claimed is not None
            executor = DockerPipelineExecutor(installation_id="smoke-e2e")
            outcome = executor.execute(job=claimed, storage=storage, cancel_event=threading.Event())
            final_job = storage.finish_job(job["job_id"], status="SUCCEEDED", outcome=outcome)
            report = build_json_report(final_job)
            if args.output_dir:
                out_dir = Path(args.output_dir)
                out_dir.mkdir(parents=True, exist_ok=True)
                (out_dir / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
                (out_dir / "report.html").write_text(render_html_report(report), encoding="utf-8")
            sys.stdout.buffer.write((json.dumps(report, indent=2, ensure_ascii=False) + "\n").encode("utf-8", errors="replace"))
        else:
            runner = Stage1SmokeRunner(data_dir=tmp_path / "platform-data")
            result = runner.run(spec, output_dir=Path(args.output_dir) if args.output_dir else None)
            sys.stdout.buffer.write((json.dumps(result.to_dict(), indent=2, ensure_ascii=False) + "\n").encode("utf-8", errors="replace"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
