"""准备样例、执行五阶段联调、单独交接 A 报告或启动共享 API。"""

import argparse
import json
from pathlib import Path
import shutil
import subprocess

from scripts.e12.pipeline import execute, load, worker
from scripts.echecker.handoff import verify_revisions
from services.echecker.echecker.core import run, save
from scripts.buildchecker.runtime import ROOT


DEFAULT_INPUTS = ROOT / "work/e12/input"


def prepare(output):
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    project = output / "repo"
    shutil.copytree(ROOT / "fixtures/echecker", project)
    for name in ("Dockerfile.broken", "candidate.Dockerfile"):
        destination = project if name == "Dockerfile.broken" else output
        shutil.copyfile(ROOT / "fixtures/e12" / name, destination / name)
    for command in (
        ["init", "-b", "main"],
        ["config", "core.autocrlf", "false"],
        ["config", "user.name", "TeachingFixture"],
        ["config", "user.email", "fixture@localhost"],
        ["add", "--", "Dockerfile.broken", "Makefile", "README.md",
         "main.c", "helper.c", "config.h", "extra.h", "unused.h"],
        ["commit", "-m", "C0 integration baseline"],
    ):
        run(["git", *command], project)
    base = run(["git", "rev-parse", "HEAD"], project).strip()
    source = project / "main.c"
    source.write_text('#include "extra.h"\n' + source.read_text(encoding="utf-8"),
                      encoding="utf-8", newline="")
    run(["git", "add", "--", "main.c"], project)
    run(["git", "commit", "-m", "C1 include extra.h"], project)
    target = run(["git", "rev-parse", "HEAD"], project).strip()
    request = {"mode": "e12", "repo": str(project), "base": base, "target": target,
               "candidate": str(output / "candidate.Dockerfile"),
               "expected_output": "1", "build_timeout": 600}
    save(output / "e12.json", request)
    save(output / "dataset.json", {"source": "course-generated", "base_commit": base,
                                  "target_commit": target, "expected_output": "1"})
    return output / "e12.json"


def prepare_fzy(output):
    versions = load(ROOT / "fixtures/e3/echecker/commits.json")
    base, target = (versions["versions"][name]["commit_sha"] for name in ("C0", "C1"))
    verify_revisions(ROOT, base, target)
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    repo = output / "repo"
    # 传输打包的 Git 对象，避免从团队仓库逐个复制松散对象。
    run(["git", "clone", "--no-local", "--single-branch", "--no-checkout", str(ROOT), repo.name], output)
    run(["git", "checkout", "--detach", target], repo)
    candidate = output / "candidate.Dockerfile"
    shutil.copyfile(ROOT / "fixtures/e12/fzy/candidate.Dockerfile", candidate)
    request = {"mode": "e12", "project_kind": "fzy", "repo": str(repo),
               "base": base, "target": target, "candidate": str(candidate),
               "project_subdir": versions["versions"]["C1"]["project_path"],
               "expected_output": "apple", "build_timeout": 600}
    save(output / "e12.json", request)
    save(output / "dataset.json", {
        "source": "fzy", "upstream_repository": "https://github.com/jhawthorn/fzy",
        "upstream_commit": versions["upstream_commit"], "base_commit": base, "target_commit": target,
        "project_subdir": request["project_subdir"],
        "scope": "src/options.o", "defect": "src/e3_c1_marker.h",
    })
    return output / "e12.json"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    prepare_cmd = sub.add_parser("prepare")
    prepare_cmd.add_argument("--project", choices=("sample", "fzy"), default="sample")
    prepare_cmd.add_argument("--out", type=Path)
    for action in ("run", "produce", "consume"):
        command = sub.add_parser(action)
        command.add_argument("--request", type=Path, required=True)
        command.add_argument("--out", type=Path, required=True)
        if action == "consume":
            command.add_argument("--handoff", type=Path, required=True)
    server = sub.add_parser("serve")
    server.add_argument("--port", type=int, default=8080)
    server.add_argument("--inputs", type=Path, default=DEFAULT_INPUTS)
    server.add_argument("--out", type=Path, default=ROOT / "work/e12/api-jobs")
    worker_cmd = sub.add_parser("worker")
    worker_cmd.add_argument("phase", choices=("detect", "repair"))
    worker_cmd.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.action == "prepare":
            output = args.out or DEFAULT_INPUTS / args.project
            print(prepare_fzy(output) if args.project == "fzy" else prepare(output))
        elif args.action == "serve":
            from scripts.e12.server import serve
            serve(args.port, args.inputs, args.out)
        elif args.action == "worker":
            return worker(args.phase, args.out)
        else:
            result = execute(load(args.request), args.out, args.action, getattr(args, "handoff", None))
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0 if result["status"] == "SUCCEEDED" else 1
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, f"{error}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
