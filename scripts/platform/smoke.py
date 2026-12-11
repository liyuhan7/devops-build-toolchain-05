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
from toolchain_platform.runner import Stage1SmokeRunner  # noqa: E402


def _create_fixture_repo(repo_dir: Path) -> tuple[str, str]:
    """基于 fixtures/platform/multifile_calc 创建独立临时 Git 仓库与 C0/C1 提交。"""
    src_fixture = REPO_ROOT / "fixtures" / "platform" / "multifile_calc"
    shutil.copytree(src_fixture, repo_dir)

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


def main() -> int:
    parser = argparse.ArgumentParser(description="运行阶段 1 最小端到端执行骨架")
    parser.add_argument("--config", default=None, help="ProjectSpecV1 YAML/JSON 配置文件路径")
    parser.add_argument("--fixture", action="store_true", help="使用内置 multifile_calc 临时仓库运行")
    parser.add_argument("--output-dir", default=None, help="结果 JSON 输出目录")
    args = parser.parse_args()

    if not args.config and not args.fixture:
        parser.error("必须指定 --config 或 --fixture")

    with tempfile.TemporaryDirectory(prefix="tc-smoke-") as tmp_root:
        tmp_path = Path(tmp_root)
        if args.fixture:
            repo_dir = tmp_path / "fixture-repo"
            c0, c1 = _create_fixture_repo(repo_dir)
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
                }
            )
        else:
            spec = load_project_spec(args.config)

        runner = Stage1SmokeRunner(data_dir=tmp_path / "platform-data")
        result = runner.run(spec, output_dir=Path(args.output_dir) if args.output_dir else None)
        print(json.dumps(result.to_dict(), indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
