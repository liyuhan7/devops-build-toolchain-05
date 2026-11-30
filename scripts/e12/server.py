"""课程 E12 共享编排 API，使用实验目录保存任务状态和产物。"""

from concurrent.futures import ThreadPoolExecutor
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
import threading
from urllib.parse import unquote, urlsplit
import uuid

from scripts.e12.pipeline import SCHEMA, execute, load, save, validate_request


class Jobs:
    def __init__(self, root, inputs):
        self.root = root.resolve()
        self.inputs = inputs.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.jobs = {}
        self.keys = {}
        self.lock = threading.Lock()
        self.pool = ThreadPoolExecutor(max_workers=1)
        for path in sorted(self.root.glob("job-*/state.json")):
            state = load(path)
            job_id = state["job_id"]
            if state["status"] in ("QUEUED", "RUNNING"):
                result = self.root / job_id / "evidence/result.json"
                if result.is_file():
                    self.finalize(state, load(result))
                else:
                    self.finalize(state, {"status": "FAILED", "error": {"code": "SERVER_RESTARTED"}})
            self.jobs[job_id] = state
            self.keys[state["idempotency_key"]] = job_id

    def persist(self, state):
        path = self.root / state["job_id"] / "state.json"
        temporary = path.with_suffix(".tmp")
        save(temporary, state)
        temporary.replace(path)

    def finalize(self, state, result):
        state.update({key: result[key] for key in ("status", "trace_id", "error") if key in result})
        self.persist(state)

    def submit(self, key, request):
        if not isinstance(key, str) or not key.strip() or len(key) > 128:
            raise ValueError("INVALID_IDEMPOTENCY_KEY")
        if not isinstance(request, dict):
            raise ValueError("INVALID_REQUEST")
        digest = hashlib.sha256(json.dumps(request, sort_keys=True).encode()).hexdigest()
        with self.lock:
            if key in self.keys:
                state = self.jobs[self.keys[key]]
                if digest != state["request_hash"]:
                    raise ValueError("IDEMPOTENCY_CONFLICT")
                return state.copy()
            validate_request(request, self.inputs)
            job_id = "job-" + uuid.uuid4().hex
            state = {"schema_version": SCHEMA, "job_id": job_id, "status": "QUEUED",
                     "idempotency_key": key, "request_hash": digest}
            self.persist(state)
            self.jobs[job_id] = state
            self.keys[key] = job_id
            self.pool.submit(self.run, job_id, request)
            return state.copy()

    def run(self, job_id, request):
        with self.lock:
            state = self.jobs[job_id]
            state["status"] = "RUNNING"
            self.persist(state)
        try:
            result = execute(request, self.root / job_id / "evidence", job_id=job_id, inputs=self.inputs)
        except Exception as error:
            result = {"status": "FAILED", "error": {"code": "WORKER_FAILED", "message": str(error)}}
        with self.lock:
            self.finalize(state, result)

    def get(self, job_id):
        with self.lock:
            return self.jobs.get(job_id, {}).copy()


def create_server(port, jobs):
    class Handler(BaseHTTPRequestHandler):
        def send(self, status, payload, mime, digest=None):
            self.send_response(status)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(payload)))
            if digest is not None:
                self.send_header("X-Content-SHA256", digest)
            self.end_headers()
            self.wfile.write(payload)

        def reply(self, status, data):
            self.send(status, json.dumps(data, ensure_ascii=False).encode(), "application/json; charset=utf-8")

        def do_POST(self):
            if urlsplit(self.path).path != "/v1/jobs":
                return self.reply(404, {"error": "NOT_FOUND"})
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 65536:
                    raise ValueError("INVALID_REQUEST_SIZE")
                body = json.loads(self.rfile.read(size))
                state = jobs.submit(body["idempotency_key"], body["input"])
            except (ValueError, TypeError, KeyError) as error:
                code = str(error)
                return self.reply(409 if code == "IDEMPOTENCY_CONFLICT" else 400, {"error": code})
            self.reply(202, state)

        def do_GET(self):
            path = urlsplit(self.path).path
            if path == "/health":
                return self.reply(200, {"status": "ok", "schema_version": SCHEMA})
            match = re.fullmatch(r"/v1/jobs/(job-[0-9a-f]{32})(?:/(.*))?", path)
            state = jobs.get(match[1]) if match else {}
            if not state:
                return self.reply(404, {"error": "NOT_FOUND"})
            job_id, resource = match.groups()
            if resource is None:
                return self.reply(200, state)
            if resource != "artifacts" and not resource.startswith("files/"):
                return self.reply(404, {"error": "NOT_FOUND"})
            out = jobs.root / job_id / "evidence"
            manifest = out / "result.json"
            if not manifest.is_file():
                if state["status"] in ("FAILED", "TIMED_OUT"):
                    return self.reply(404, {"error": "NOT_FOUND"})
                return self.reply(409, {"error": "RESULT_NOT_READY"})
            result = load(manifest)
            if resource == "artifacts":
                return self.reply(200, result)
            name = unquote(resource.removeprefix("files/"))
            uri = f"artifact://{job_id}/{name}"
            reference = next((item for item in result["artifacts"] if item["uri"] == uri), None)
            file = (out / name).resolve()
            if reference is None or not file.is_relative_to(out.resolve()) or not file.is_file():
                return self.reply(404, {"error": "NOT_FOUND"})
            contents = file.read_bytes()
            digest = hashlib.sha256(contents).hexdigest()
            if digest != reference["sha256"]:
                return self.reply(409, {"error": "ARTIFACT_HASH_MISMATCH"})
            self.send(200, contents, "application/octet-stream", digest)

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def serve(port, inputs, out):
    jobs = Jobs(out, inputs)
    try:
        with create_server(port, jobs) as server:
            print(f"E12 API http://127.0.0.1:{server.server_port}", flush=True)
            server.serve_forever()
    finally:
        jobs.pool.shutdown()
