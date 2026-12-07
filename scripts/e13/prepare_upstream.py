"""恢复教师三个项目，生成本仓库五阶段入口使用的请求与候选。"""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import zipfile

from scripts.buildchecker.runtime import ROOT


CASES = ("H1-jsmn", "H2-inih", "H3-tiny-aes")
ARCHIVE = ROOT / "fixtures/e13-upstream/e13-upstream-student.zip"
ARCHIVE_SHA256 = "d9818c5f34d6ff5b6016222dabd7f56daca09ceaa5f525be214e146e3d485435"


def prepare(output):
    output = output.resolve()
    if hashlib.sha256(ARCHIVE.read_bytes()).hexdigest() != ARCHIVE_SHA256:
        raise ValueError("教师项目包 SHA256 不符")
    output.mkdir(parents=True, exist_ok=False)
    with zipfile.ZipFile(ARCHIVE) as archive:
        archive.extractall(output)
    records = []
    for name in CASES:
        folder = output / "e13-upstream-student" / name
        repo = folder / "repo"
        target, base = subprocess.check_output(
            ["git", "-C", str(repo), "rev-list", "--max-count=2", "HEAD"], text=True,
        ).splitlines()
        original = folder / "candidate.Dockerfile"
        text = original.read_text(encoding="utf-8")
        # 本仓库在项目镜像内执行检测与修复，需要 Git 和 strace。
        candidate = folder / "candidate.integration.Dockerfile"
        candidate.write_text(text.replace("--no-install-recommends build-essential",
                                         "--no-install-recommends build-essential git strace"),
                             encoding="utf-8", newline="")
        request = {"mode": "e12", "project_kind": "sample", "repo": str(repo),
                   "base": base, "target": target, "candidate": str(candidate),
                   "expected_output": "1", "build_timeout": 600}
        request_file = folder / "request-e12.json"
        request_file.write_text(json.dumps(request, indent=2) + "\n", encoding="utf-8")
        records.append({"case": name, "base": base, "target": target,
                        "upstream": (repo / "UPSTREAM.md").read_text(encoding="utf-8"),
                        "request": str(request_file),
                        "original_candidate_sha256": hashlib.sha256(original.read_bytes()).hexdigest(),
                        "integration_candidate_sha256": hashlib.sha256(candidate.read_bytes()).hexdigest(),
                        "adaptation": "候选安装依赖补充 git strace；项目提交和原始候选不变"})
    (output / "dataset.json").write_text(
        json.dumps({"archive_sha256": ARCHIVE_SHA256, "cases": records}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return [Path(record["request"]) for record in records]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    for request in prepare(args.out):
        print(request)


if __name__ == "__main__":
    main()
