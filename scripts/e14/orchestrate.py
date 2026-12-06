"""在四个 Compose 角色上编排 E14 端到端任务。"""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener
import uuid

from scripts.e12 import pipeline
from scripts.e14.service import RUN_NAME
from scripts.e14.stages import STAGES, STATE, digest
from scripts.echecker.handoff import SCHEMA, checkout_snapshot, verify_revisions
from services.echecker.echecker.core import run


PORTS = {"buildchecker": 18081, "echecker": 18082, "draft": 18083, "mdfixer": 18084}
SNAPSHOTS = {"base-project", "target-project", "sandbox", "project"}
LOCAL_HTTP = build_opener(ProxyHandler({}))


def call(role, endpoint, timeout, payload=None):
    port = int(os.getenv(f"E14_{role.upper()}_PORT", str(PORTS[role])))
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = Request(f"http://127.0.0.1:{port}{endpoint}", data=data,
                      headers={"Content-Type": "application/json"})
    try:
        with LOCAL_HTTP.open(request, timeout=timeout) as response:
            return json.load(response)
    except HTTPError as error:
        with error:
            return json.load(error)


def evidence_paths(out):
    for folder, dirs, files in os.walk(out):
        dirs[:] = sorted(name for name in dirs if name not in SNAPSHOTS and name != ".git")
        for filename in sorted(files):
            path = Path(folder) / filename
            relative = path.relative_to(out)
            if len(relative.parts) == 1 and filename in {STATE, STATE + ".tmp", "result.tmp", "result.json"}:
                continue
            if path.is_symlink() or not path.is_file():
                continue
            yield relative.as_posix(), path


def execute(request, out, work):
    out = out.resolve()
    if out.parent != work or not RUN_NAME.fullmatch(out.name):
        raise ValueError("--out 必须是 E14_WORK_DIR 下的新一级子目录")
    out.mkdir(exist_ok=False)
    state = {
        "schema_version": SCHEMA, "mode": "e14-compose", "status": "RUNNING", "stages": [],
        "job_id": "job-" + uuid.uuid4().hex, "trace_id": "trace-" + uuid.uuid4().hex,
    }
    pipeline.save(out / "request.json", request)
    try:
        repo, candidate, profile = pipeline.validate_request(request)
        base, target = request["base"], request["target"]
        state.update(profile=profile, base_commit=base, target_commit=target,
                     build_timeout=request.get("build_timeout", 600),
                     toolchain_commit=run(["git", "rev-parse", "HEAD"], pipeline.ROOT).strip(),
                     toolchain_dirty=bool(run(["git", "status", "--porcelain"], pipeline.ROOT).strip()))
        for role in PORTS:
            if call(role, "/health", 5) != {"status": "ok", "role": role}:
                raise ValueError(f"E14 服务未就绪 {role}")
        verify_revisions(repo, base, target)
        checkout_snapshot(repo, out / "base-project", base)
        checkout_snapshot(repo, out / "target-project", target)
        shutil.copyfile(candidate, out / "candidate.Dockerfile")
        pipeline.save(out / STATE, state)
        for stage, role in STAGES.items():
            timeout = 2 * state["build_timeout"] + 120 if stage == "draft" else 720
            reply = call(role, "/v1/run", timeout,
                         {"run": out.name, "job_id": state["job_id"], "stage": stage})
            pipeline.save(out / f"{stage}-response.json", reply)
            expected = (state["job_id"], state["trace_id"], stage, role)
            if tuple(reply.get(key) for key in ("job_id", "trace_id", "stage", "role")) != expected:
                raise ValueError(f"阶段响应身份不匹配 {stage}")
            state = pipeline.load(out / STATE)
            if reply.get("status") != "SUCCEEDED":
                if state["status"] not in ("FAILED", "TIMED_OUT"):
                    raise ValueError(f"阶段失败但缺少终态 {stage}")
                break
            if state["stages"][-1]["name"] != stage:
                raise ValueError(f"共享目录缺少阶段结果 {stage}")
        else:
            state["status"] = "SUCCEEDED"
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        pipeline.failure(state, error)
    # 同一任务的运行快照只留本机，发布清单覆盖阶段、报告、补丁和原始日志。
    state["artifacts"] = [
        {"uri": f"artifact://{state['job_id']}/{name}", "sha256": digest(path), "bytes": path.stat().st_size}
        for name, path in evidence_paths(out)
    ]
    manifest = out / "result.tmp"
    pipeline.save(manifest, state)
    manifest.replace(out / "result.json")
    return state


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--request", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        work = Path(os.environ["E14_WORK_DIR"]).resolve(strict=True)
        result = execute(pipeline.load(args.request), args.out, work)
    except (OSError, ValueError, KeyError) as error:
        parser.exit(1, f"{error}\n")
    print(json.dumps({key: result.get(key) for key in ("job_id", "trace_id", "status", "error")},
                     ensure_ascii=False))
    return 0 if result["status"] == "SUCCEEDED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
