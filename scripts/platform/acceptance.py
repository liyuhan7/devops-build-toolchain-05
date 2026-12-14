"""三层验收统一入口：串联 Level 1 回归、Level 2 统一配置核验与平台 API/安全扫描检查。"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys
from typing import Any
from urllib import request as urlrequest

REPO_ROOT = Path(__file__).resolve().parents[2]
PLATFORM_SRC = REPO_ROOT / "apps" / "toolchain-platform" / "src"
if str(PLATFORM_SRC) not in sys.path:
    sys.path.insert(0, str(PLATFORM_SRC))

from toolchain_platform.config import parse_project_spec  # noqa: E402


LEVEL2_MANIFESTS: list[dict[str, Any]] = [
    {
        "schema_version": "toolchain-project-1",
        "name": "fzy",
        "repository": {"kind": "local_git", "locator": "/imports/fzy"},
        "source": {
            "base_commit": "21080c41d3c9f6e9a54a83b1234567890abcdef1",
            "target_commit": "92080c41d3c9f6e9a54a83b1234567890abcdef2",
        },
        "build": {
            "system": "gnu_make",
            "workdir": ".",
            "clean_command": ["make", "clean"],
            "command": ["make", "-j1", "fzy"],
            "test_command": ["make", "check"],
        },
        "draft": {"mode": "existing_dockerfile", "dockerfile_path": "Dockerfile"},
        "validation": {"shadow_full_check": True},
    },
    {
        "schema_version": "toolchain-project-1",
        "name": "jsmn",
        "repository": {"kind": "local_git", "locator": "/imports/jsmn"},
        "source": {
            "base_commit": "66a6dafcc20cea76bf017923d3db725d78407845",
            "target_commit": "948a1d30cd758d32d45a50f788e5a95fb1d89c69",
        },
        "build": {
            "system": "gnu_make",
            "workdir": ".",
            "clean_command": ["make", "clean"],
            "command": ["make", "-j1", "all"],
            "test_command": ["make", "test"],
        },
        "draft": {"mode": "existing_dockerfile", "dockerfile_path": "Dockerfile"},
        "validation": {"shadow_full_check": True},
    },
    {
        "schema_version": "toolchain-project-1",
        "name": "inih",
        "repository": {"kind": "local_git", "locator": "/imports/inih"},
        "source": {
            "base_commit": "aafc740a2cac05a74541abede93b7d59ed23b87f",
            "target_commit": "3aadb81763c79651e4dfa99b725ba921ee2b8a39",
        },
        "build": {
            "system": "gnu_make",
            "workdir": ".",
            "clean_command": ["make", "clean"],
            "command": ["make", "-j1", "all"],
            "test_command": ["make", "test"],
        },
        "draft": {"mode": "existing_dockerfile", "dockerfile_path": "Dockerfile"},
        "validation": {"shadow_full_check": True},
    },
    {
        "schema_version": "toolchain-project-1",
        "name": "tiny-aes",
        "repository": {"kind": "local_git", "locator": "/imports/tiny-aes"},
        "source": {
            "base_commit": "dc8099306d7023b8d7337328d718149973e7b179",
            "target_commit": "5640bb69a01e64559207e9f74d15a9ae71a4d0f3",
        },
        "build": {
            "system": "gnu_make",
            "workdir": ".",
            "clean_command": ["make", "clean"],
            "command": ["make", "-j1", "all"],
            "test_command": ["make", "test"],
        },
        "draft": {"mode": "existing_dockerfile", "dockerfile_path": "Dockerfile"},
        "validation": {"shadow_full_check": True},
    },
]


def _run_cmd(argv: list[str]) -> dict[str, Any]:
    proc = subprocess.run(argv, cwd=REPO_ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
    return {
        "command": " ".join(argv),
        "exit_code": proc.returncode,
        "ok": proc.returncode == 0,
        "tail": (proc.stdout + "\n" + proc.stderr).strip()[-1000:],
    }


def run_level1() -> list[dict[str, Any]]:
    commands = [
        [sys.executable, "-m", "pytest", "-c", "apps/toolchain-platform/pyproject.toml", "apps/toolchain-platform/tests", "-q"],
        [sys.executable, "-m", "pytest", "-c", "services/draft/pytest.ini", "services/draft/tests", "-q"],
        [sys.executable, "scripts/platform/verify_engine.py"],
        [sys.executable, "-m", "unittest", "discover", "-s", "tests/e13_e14", "-q"],
        [sys.executable, "scripts/secret_scan.py"],
    ]
    return [_run_cmd(cmd) for cmd in commands]


def run_level2_config_check() -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for raw in LEVEL2_MANIFESTS:
        spec = parse_project_spec(raw)
        results.append(
            {
                "project": spec.name,
                "configuration_id": spec.configuration_id(),
                "shadow_full_check": spec.validation.shadow_full_check,
                "ok": True,
            }
        )
    return results


def run_api_health(base_url: str) -> dict[str, Any]:
    url = base_url.rstrip("/") + "/v1/health"
    try:
        with urlrequest.urlopen(url, timeout=5) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        return {"ok": payload.get("status") == "ok", "url": url, "response": payload}
    except Exception as exc:
        return {"ok": False, "url": url, "error": str(exc)}


def main() -> int:
    parser = argparse.ArgumentParser(description="执行平台三层验收检查")
    parser.add_argument("--levels", default="1,2", help="验收层级，例如 1,2")
    parser.add_argument("--base-url", default=None, help="可选：已启动平台服务地址，如 http://127.0.0.1:8000")
    parser.add_argument("--export", default=None, help="可选：导出验收汇总 JSON 路径")
    args = parser.parse_args()

    selected = {item.strip() for item in args.levels.split(",") if item.strip()}
    report: dict[str, Any] = {}
    all_ok = True

    if "1" in selected:
        l1 = run_level1()
        report["level1_regression"] = l1
        all_ok = all_ok and all(item["ok"] for item in l1)

    if "2" in selected:
        l2 = run_level2_config_check()
        report["level2_unified_specs"] = l2
        all_ok = all_ok and all(item["ok"] for item in l2)

    if args.base_url:
        api_res = run_api_health(args.base_url)
        report["api_health"] = api_res
        all_ok = all_ok and bool(api_res["ok"])

    report["overall_ok"] = all_ok
    text = json.dumps(report, indent=2, ensure_ascii=False)
    if args.export:
        out_path = Path(args.export)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text + "\n", encoding="utf-8")
    sys.stdout.buffer.write((text + "\n").encode("utf-8", errors="replace"))
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
