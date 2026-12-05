"""每个 E14 容器只接收本角色的阶段请求。"""

import argparse
import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import re
import subprocess
import time

from scripts.e12 import pipeline
from scripts.e14.stages import STAGES, STATE, run_stage


WORK = Path("/e14")
RUN_NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,95}")


def new_handler(role):
    class Handler(BaseHTTPRequestHandler):
        def reply(self, status, data):
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path == "/health":
                self.reply(200, {"status": "ok", "role": role})
            else:
                self.reply(404, {"error": "NOT_FOUND"})

        def do_POST(self):
            if self.path != "/v1/run":
                self.reply(404, {"error": "NOT_FOUND"})
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 4096:
                    raise ValueError("无效的请求大小")
                request = json.loads(self.rfile.read(size))
                name, stage = request["run"], request["stage"]
                if not RUN_NAME.fullmatch(name) or STAGES.get(stage) != role:
                    raise ValueError("任务目录或阶段角色无效")
                out = (WORK / name).resolve(strict=True)
                if out.parent != WORK or out.name != name:
                    raise ValueError("任务目录必须位于共享目录下")
                state_file = out / STATE
                state = pipeline.load(state_file)
                if state["status"] != "RUNNING" or request["job_id"] != state["job_id"]:
                    raise ValueError("任务标识或状态无效")
                completed = [item["name"] for item in state["stages"]]
                expected = list(STAGES)
                if completed != expected[:len(completed)] or len(completed) == len(expected):
                    raise ValueError("阶段记录无效")
                if stage != expected[len(completed)]:
                    raise ValueError("阶段顺序无效")
            except (KeyError, OSError, TypeError, ValueError) as error:
                self.reply(400, {"error": str(error)})
                return

            started = time.monotonic()
            status = "SUCCEEDED"
            try:
                run_stage(stage, out, state)
            except (OSError, TypeError, KeyError, ValueError, subprocess.SubprocessError) as error:
                pipeline.failure(state, error)
                status = state["status"]
            updated = out / (STATE + ".tmp")
            pipeline.save(updated, state)
            updated.replace(state_file)
            record = {
                "job_id": state["job_id"], "trace_id": state["trace_id"], "stage": stage,
                "role": role, "status": status, "elapsed_ms": round((time.monotonic() - started) * 1000),
            }
            if status != "SUCCEEDED":
                record["error_code"] = state["error"]["code"]
            print(json.dumps(record, ensure_ascii=False), flush=True)
            self.reply(200 if status == "SUCCEEDED" else 422, record)

    return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("role", choices=sorted(set(STAGES.values())))
    args = parser.parse_args()
    HTTPServer(("0.0.0.0", 8080), new_handler(args.role)).serve_forever()


if __name__ == "__main__":
    main()
