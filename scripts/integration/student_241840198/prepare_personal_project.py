"""从已验证的 E10 个人样例历史生成 E12–E14 的同源测试项目。"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess


def git(directory, *args):
    return subprocess.check_output(["git", *args], cwd=directory, text=True).strip()


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("bundle", type=Path)
args = parser.parse_args()
bundle = args.bundle.resolve()
root = Path.cwd()
sample = root / "data/integration-sample"
output = root / "data/personal-a"
output.mkdir()
project = output / "repo"
git(output, "clone", str(bundle), str(project))
original_base = git(project, "rev-parse", "HEAD^")
original_target = git(project, "rev-parse", "HEAD")
git(project, "config", "user.name", "241840198 Lab Fixture")
git(project, "config", "user.email", "fixture@localhost")
git(project, "checkout", "--detach", original_base)
broken = (sample / "repo/Dockerfile.broken").read_text()
(project / "Dockerfile.broken").write_text(broken)
git(project, "add", "Dockerfile.broken")
git(project, "commit", "-m", "Add the course DRAFT build profile")
base = git(project, "rev-parse", "HEAD")
git(project, "cherry-pick", original_target)
broken = broken.replace("COPY main.c helper.c", "COPY main.c helper.c helper_config.h")
(project / "Dockerfile.broken").write_text(broken)
git(project, "add", "Dockerfile.broken")
git(project, "commit", "-m", "Include the personal indirect header in the build context")
target = git(project, "rev-parse", "HEAD")
git(project, "branch", "lab-input", target)
git(project, "bundle", "create", str(output / "sample-history.bundle"), "lab-input")
candidate = (sample / "candidate-mirror.Dockerfile").read_text()
candidate = candidate.replace("COPY main.c helper.c", "COPY main.c helper.c helper_config.h")
(output / "candidate.Dockerfile").write_text(candidate)
request = {
    "repo": "/course/data/personal-a/repo", "base": base, "target": target,
    "candidate": "/course/data/personal-a/candidate.Dockerfile", "expected_output": "1",
    "build_timeout": 150,
}
save(output / "e11-a.json", dict(request, mode="e11-a"))
save(output / "e12.json", dict(request, mode="e12"))
save(output / "dataset.json", {
    "source": "A05 241840198 E10 personal indirect-header fixture",
    "original_bundle_sha256": sha256(bundle.read_bytes()).hexdigest(),
    "original_base": original_base, "original_target": original_target,
    "base": base, "target": target,
    "expected_missing_at_target": [
        ["main.o", "config.h"], ["helper.o", "helper_config.h"], ["helper.o", "extra.h"],
    ],
    "expected_output": "1", "authorized_partner_reproduction": None,
})
