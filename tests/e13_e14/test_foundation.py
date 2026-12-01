import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from contextlib import redirect_stdout, redirect_stderr

from scripts.e13 import scan_runtime_logs
from scripts.e14 import orchestrate, service, verify
from scripts.e14.stages import STAGES, STATE
from scripts.echecker.handoff import write_stage
from services.echecker.echecker.core import save


class RuntimeScanTests(unittest.TestCase):
    def test_masks_hits_and_distinguishes_incomplete_scan(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "runtime.log"
            value = "sk-" + "a" * 24
            path.write_text(value, encoding="utf-8")
            output = io.StringIO()
            with redirect_stdout(output), redirect_stderr(io.StringIO()):
                self.assertEqual(scan_runtime_logs.main([str(path)]), 1)
                path.write_text("build complete", encoding="utf-8")
                self.assertEqual(scan_runtime_logs.main([str(path)]), 0)
                self.assertEqual(scan_runtime_logs.main([str(path), str(path.parent / "missing")]), 2)
            self.assertIn("FOUND", output.getvalue())
            self.assertNotIn(value, output.getvalue())


def stage_result(stage, out, state):
    commit = state["base_commit"] if stage == "full-check" else state["target_commit"]
    data = {}
    files = ()
    if stage == "repair":
        source = state["stages"][-1]["artifact"]
        (out / "repair-input.json").write_bytes((out / "incremental-check.json").read_bytes())
        (out / "candidate.patch").write_text("patch evidence", encoding="utf-8")
        data = {"input_report": source, "patch_sha256": verify.digest(out / "candidate.patch")}
        files = ("repair-input.json", "candidate.patch")
    if stage == "recheck":
        data = {"validation": {"accepted": True}, "findings": [], "patch_sha256": verify.digest(out / "candidate.patch")}
    write_stage(out, state, stage, commit, data, files)


class OrchestrationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.candidate = self.root / "input.Dockerfile"
        self.candidate.write_text("candidate", encoding="utf-8")
        self.request = {"base": "a" * 40, "target": "b" * 40}

    def fake_http(self, role, endpoint, timeout, payload=None):
        if endpoint == "/health":
            return {"status": "ok", "role": role}
        data = json.dumps(payload).encode("utf-8")
        handler = object.__new__(service.new_handler(role))
        handler.path = endpoint
        handler.headers = {"Content-Length": str(len(data))}
        handler.rfile = io.BytesIO(data)

        def capture(status, response):
            handler.response = response

        handler.reply = capture
        handler.do_POST()
        return handler.response

    def run_with_fake_roles(self, stage_executor, name):
        out = self.root / name
        with (
            patch.object(service, "WORK", self.root),
            patch.object(service, "run_stage", side_effect=stage_executor),
            patch.object(orchestrate, "call", side_effect=self.fake_http),
            patch.object(orchestrate, "run", return_value="a" * 40),
            patch.object(orchestrate, "verify_revisions"),
            patch.object(orchestrate, "checkout_snapshot"),
            patch.object(orchestrate.pipeline, "validate_request",
                         return_value=(self.root, self.candidate, {"project_kind": "fzy"})),
            redirect_stdout(io.StringIO()),
        ):
            return orchestrate.execute(self.request, out, self.root)

    def test_five_stages_preserve_identity_and_verify_export(self):
        result = self.run_with_fake_roles(stage_result, "normal")
        self.assertEqual(result["status"], "SUCCEEDED")
        self.assertEqual([x["name"] for x in result["stages"]], list(STAGES))
        source = self.root / "normal"
        validated = verify.verify(source)
        exported = self.root / "evidence"
        verify.export(source, exported, validated)
        self.assertEqual(verify.verify(exported)["job_id"], result["job_id"])
        (exported / "repair-input.json").write_text("tampered", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "哈希或长度"):
            verify.verify(exported)

    def test_timeout_stops_stages_and_keeps_the_next_task_independent(self):
        def timeout(*args):
            raise TimeoutError("DRAFT timed out")

        failed = self.run_with_fake_roles(timeout, "timeout")
        self.assertEqual(failed["status"], "TIMED_OUT")
        self.assertEqual(failed["stages"], [])
        self.assertEqual(verify.verify(self.root / "timeout", False)["status"], "TIMED_OUT")
        recovered = self.run_with_fake_roles(stage_result, "recovered")
        self.assertEqual(recovered["status"], "SUCCEEDED")
        self.assertNotEqual(recovered["job_id"], failed["job_id"])
        self.assertNotEqual(recovered["trace_id"], failed["trace_id"])
