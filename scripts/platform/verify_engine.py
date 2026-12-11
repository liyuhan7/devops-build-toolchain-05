"""阶段 3 通用引擎矩阵验证入口：一次性串联 BuildChecker、EChecker 与 MDFixer 通用单测。"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def main() -> int:
    commands = [
        [sys.executable, "-m", "pytest", "-c", "services/buildchecker/pytest.ini", "services/buildchecker/tests/test_generic_engine.py", "-v"],
        [sys.executable, "-m", "pytest", "-c", "services/echecker/pytest.ini", "services/echecker/tests/test_generic_engine.py", "-v"],
        [sys.executable, "-m", "unittest", "tests/mdfixer_lab/test_generic_mdfixer.py", "-v"],
    ]
    for cmd in commands:
        print(f"==> 运行: {' '.join(cmd)}")
        proc = subprocess.run(cmd, cwd=REPO_ROOT)
        if proc.returncode != 0:
            return proc.returncode
    print("阶段 3 通用引擎矩阵验证全部通过。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
