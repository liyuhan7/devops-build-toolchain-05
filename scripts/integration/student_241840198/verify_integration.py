"""保存 E12 API 证据，并校验 E11/E12/E14 落盘产物。"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4


def digest(data):
    return sha256(data).hexdigest()


def save(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def read(path):
    return json.loads(path.read_bytes())


def verify(directory):
    result = read(directory / "result.json")
    assert result["status"] == "SUCCEEDED", result.get("error")
    expected = ("draft", "full-check", "incremental-check", "repair", "recheck")
    fixed_md = ("draft", "fixed-md", "repair", "recheck")
    stages = tuple(item["name"] for item in result["stages"])
    assert stages in (expected, fixed_md, ("full-check", "incremental-check")), stages
    compose = result["schema_version"] == "e14-compose-1"
    prefix = f'artifact://{result["job_id"]}/'
    artifacts = list(result.get("artifacts", []))
    for entry in result["stages"]:
        stage = read(directory / (entry["name"] + ".json"))
        assert stage["status"] == "SUCCEEDED"
        assert all(stage[key] == result[key] for key in ("job_id", "trace_id"))
        revision = "base_commit" if entry["name"] == "full-check" else "target_commit"
        assert stage["commit"] == result[revision]
        artifacts.extend(stage.get("artifacts", []))
        if "artifact" in entry:
            artifacts.append(entry["artifact"])
    checked = set()
    for item in artifacts:
        name = item["uri"]
        if not compose:
            assert name.startswith(prefix)
            name = name[len(prefix):]
        path = (directory / name).resolve()
        assert path.is_relative_to(directory.resolve())
        data = path.read_bytes()
        assert digest(data) == item["sha256"], name
        if "bytes" in item:
            assert len(data) == item["bytes"], name
        checked.add(name)
    if stages in (expected, fixed_md):
        repair = read(directory / "repair.json")["data"]
        recheck = read(directory / "recheck.json")["data"]
        if compose:
            incremental = read(directory / "incremental-check.json")["data"]
            source = directory / "incremental/incremental-check.json"
            envelope = read(source)
            assert incremental["sha256"] == digest(source.read_bytes())
            assert envelope["commit"] == result["target_commit"]
            assert all(envelope[key] == result[key] for key in ("job_id", "trace_id"))
            assert repair["sha256"] == digest((directory / "repair-work/candidate.patch").read_bytes())
            assert repair["validation"]["accepted"] is True
            assert recheck["remaining_missing"] == 0
            findings = recheck["result"]["result"]["findings"]
        else:
            input_name = "fixed-md.json" if stages == fixed_md else "incremental-check.json"
            assert repair["input_report"]["sha256"] == digest((directory / input_name).read_bytes())
            assert recheck["validation"]["accepted"] is True
            findings = recheck["findings"]
        assert not any(item["type"] == "MISSING" for item in findings)
    print(directory, result["job_id"], result["trace_id"], f"{len(checked)} artifacts verified")


def api(port, request, output):
    output.mkdir(parents=True, exist_ok=False)

    def exchange(name, path, payload=None, expect=200):
        data = None if payload is None else json.dumps(payload).encode()
        query = Request(f"http://127.0.0.1:{port}{path}", data=data,
                        headers={"Content-Type": "application/json"})
        try:
            response = urlopen(query, timeout=8)
        except HTTPError as error:
            response = error
        with response:
            body = response.read()
            headers = dict(response.headers)
            save(output / f"{name}-http.json", {"status": response.code, "headers": headers})
            if response.headers.get_content_type() == "application/json":
                save(output / f"{name}.json", json.loads(body))
            else:
                (output / name).write_bytes(body)
            assert response.code == expect, (path, response.code)
            return body, headers

    exchange("health", "/health")
    payload = {"idempotency_key": "241840198-" + uuid4().hex, "input": request}
    save(output / "request.json", payload)
    first = json.loads(exchange("submit", "/v1/jobs", payload, 202)[0])
    retry = json.loads(exchange("retry", "/v1/jobs", payload, 202)[0])
    assert first["job_id"] == retry["job_id"]
    changed = dict(payload, input=dict(request, target=request["base"]))
    assert json.loads(exchange("conflict", "/v1/jobs", changed, 409)[0])["error"] == "IDEMPOTENCY_CONFLICT"
    path = "/v1/jobs/" + first["job_id"]
    for attempt in range(100):
        state = json.loads(exchange(f"poll-{attempt:02}", path)[0])
        if state["status"] in {"SUCCEEDED", "FAILED", "TIMED_OUT"}:
            break
        time.sleep(2)
    assert state["status"] == "SUCCEEDED", state
    manifest = json.loads(exchange("manifest", path + "/artifacts")[0])
    assert manifest["job_id"] == first["job_id"]
    assert manifest["trace_id"] == state["trace_id"]
    data, headers = exchange("candidate.patch", path + "/files/candidate.patch")
    entry = next(item for item in manifest["artifacts"] if item["uri"].endswith("/candidate.patch"))
    assert digest(data) == headers["X-Content-SHA256"] == entry["sha256"]
    print(first["job_id"], state["trace_id"], "duplicate returned same job; changed input rejected; download hash verified")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("verify")
    check.add_argument("directories", type=Path, nargs="+")
    client = commands.add_parser("api")
    client.add_argument("port", type=int)
    client.add_argument("request", type=Path)
    client.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.command == "verify":
        for directory in args.directories:
            verify(directory)
    else:
        api(args.port, read(args.request), args.output)
