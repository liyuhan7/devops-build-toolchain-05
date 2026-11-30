"""以客户端身份验收 E12 API，保存原始响应及下载校验。"""

import argparse
import hashlib
import json
from pathlib import Path
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import uuid

from scripts.e12.pipeline import load, save


def verify(url, request, output, timeout):
    output.mkdir(parents=True, exist_ok=False)
    body = {"idempotency_key": "e12-" + uuid.uuid4().hex, "input": request}
    save(output / "request.json", body)

    def call(path, data=None):
        if data is not None:
            data = json.dumps(data).encode()
        query = Request(url.rstrip("/") + path, data, {"Content-Type": "application/json"})
        with urlopen(query, timeout=30) as response:
            return response.status, dict(response.headers), response.read()

    _, _, health = call("/health")
    save(output / "health.json", json.loads(health))
    status, _, submitted = call("/v1/jobs", body)
    first = json.loads(submitted)
    save(output / "submit.json", first)
    if status != 202:
        raise ValueError("提交未返回 HTTP 202")
    job = first["job_id"]
    _, _, repeat = call("/v1/jobs", body)
    same = json.loads(repeat)
    save(output / "repeat.json", same)
    if same["job_id"] != job:
        raise ValueError("同键同输入生成了不同任务")
    different = dict(body, input=dict(request, target=request["base"]))
    try:
        call("/v1/jobs", different)
    except HTTPError as error:
        with error:
            conflict = json.load(error)
        save(output / "conflict.json", {"http_status": error.code, "response": conflict})
        if error.code != 409 or conflict.get("error") != "IDEMPOTENCY_CONFLICT":
            raise
    else:
        raise ValueError("同键更换 target 未返回 HTTP 409")

    path = f"/v1/jobs/{job}"
    deadline = time.monotonic() + timeout
    observations = []
    while time.monotonic() < deadline:
        _, _, status = call(path)
        state = json.loads(status)
        if not observations or observations[-1] != state:
            observations.append(state)
            save(output / "poll.json", observations)
        if state["status"] in ("SUCCEEDED", "FAILED", "TIMED_OUT"):
            break
        time.sleep(2)
    else:
        raise TimeoutError(f"E12 API 任务等待超时 {job}")

    _, _, manifest = call(path + "/artifacts")
    (output / "result.json").write_bytes(manifest)
    result = json.loads(manifest)
    if state["status"] != "SUCCEEDED" or result["status"] != "SUCCEEDED":
        raise ValueError(f"E12 API 任务 {job} 未通过 {result.get('error')}")
    if state["trace_id"] != result["trace_id"] or result["job_id"] != job:
        raise ValueError("任务与结果的标识不一致")
    stages = ("draft", "full-check", "incremental-check", "repair", "recheck")
    if [stage["name"] for stage in result["stages"]] != list(stages):
        raise ValueError("E12 阶段不完整")
    files = {entry["uri"]: entry["sha256"] for entry in result["artifacts"]}
    headers = {}
    for name in (*[stage + ".json" for stage in stages], "candidate.patch",
                 "docker-detect/command.json", "docker-repair/command.json"):
        _, response_headers, data = call(path + "/files/" + name)
        headers[name] = response_headers
        digest = hashlib.sha256(data).hexdigest()
        header_digest = next((value for key, value in response_headers.items()
                              if key.lower() == "x-content-sha256"), None)
        if digest != files[f"artifact://{job}/{name}"] or digest != header_digest:
            raise ValueError(f"下载哈希不一致 {name}")
        file = output / name
        file.parent.mkdir(exist_ok=True)
        file.write_bytes(data)
    save(output / "download-headers.json", headers)

    for stage in stages:
        envelope = load(output / (stage + ".json"))
        commit = request["base" if stage == "full-check" else "target"]
        if (envelope["commit"], envelope["job_id"], envelope["trace_id"]) != (commit, job, state["trace_id"]):
            raise ValueError(f"阶段提交或任务标识不一致 {stage}")
    image = load(output / "draft.json")["data"]["attempts"][-1]["image_id"]
    for phase in ("detect", "repair"):
        if image not in load(output / f"docker-{phase}/command.json"):
            raise ValueError(f"阶段没有实际使用 DRAFT 镜像 {phase}")
    repair = load(output / "repair.json")["data"]
    recheck = load(output / "recheck.json")["data"]
    if repair["input_report"]["sha256"] != files[f"artifact://{job}/incremental-check.json"]:
        raise ValueError("MDFixer 输入不是本次增量报告")
    if not recheck["validation"]["accepted"] or any(item["type"] == "MISSING" for item in recheck["findings"]):
        raise ValueError("复验未接受补丁或仍有缺失依赖")
    patch_sha = files[f"artifact://{job}/candidate.patch"]
    if repair["patch_sha256"] != patch_sha or recheck["patch_sha256"] != patch_sha:
        raise ValueError("补丁与复验的来源不一致")
    if request.get("project_kind") == "fzy":
        incremental = load(output / "incremental-check.json")["data"]
        if incremental["added"] != [["MISSING", "src/options.o", "src/e3_c1_marker.h"]]:
            raise ValueError("fzy 的新增依赖与 E3 判据不一致")
        if not recheck["validation"]["checks"]["header_change"]:
            raise ValueError("fzy 普通 make 未验证头文件变更")
    print(job, state["trace_id"], image, "SHA256_OK")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8080")
    parser.add_argument("--request", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--timeout", type=int, default=1800)
    args = parser.parse_args()
    verify(args.url, load(args.request), args.out, args.timeout)


if __name__ == "__main__":
    main()
