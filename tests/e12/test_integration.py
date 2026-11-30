"""E12 复用边界、跨组交接和 HTTP 契约的回归。"""

import hashlib
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from threading import Thread
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from scripts.e12 import check_api, fzy, lab, pipeline, server
from services.echecker.echecker import core


IMAGE = "sha256:" + "a" * 64


class ReportTests(unittest.TestCase):
    def test_rejects_invalid_envelopes_even_with_matching_hash(self):
        with TemporaryDirectory() as directory:
            source = Path(directory)
            result = {"job_id": "job-a", "trace_id": "trace-a", "stages": []}
            commit = "a" * 40
            for field, value, code in (
                ("schema_version", "other", "SCHEMA_MISMATCH"),
                ("kind", "full-check", "ARTIFACT_TYPE_MISMATCH"),
                ("commit", "b" * 40, "STALE_REPORT"),
                ("status", "FAILED", "UPSTREAM_FAILED"),
                ("trace_id", "trace-b", "TRACE_MISMATCH"),
            ):
                with self.subTest(field=field):
                    path = source / "incremental-check.json"
                    report = {"schema_version": pipeline.SCHEMA, "kind": "incremental-check",
                              "job_id": "job-a", "trace_id": "trace-a", "commit": commit,
                              "status": "SUCCEEDED", "data": {}}
                    report[field] = value
                    pipeline.save(path, report)
                    result["stages"] = [{"name": "incremental-check",
                                         "artifact": pipeline.artifact(path.name, path.read_bytes(), "job-a")}]
                    with self.assertRaisesRegex(pipeline.HandoffError, code):
                        pipeline.read_stage(source, result, "incremental-check", commit)


@unittest.skipUnless(shutil.which("git") and shutil.which("gcc"), "需要 Git 与 GCC")
class PipelineTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.request = pipeline.load(lab.prepare(self.root / "sample"))

    def collect(self, project, evidence):
        scanned = core.scan(project)
        for name in ("actual", "declared"):
            core.save(evidence / (name + "-graph.json"), [
                {"target": target, "dependency": dependency}
                for target, paths in scanned[name].items() for dependency in paths
            ])
        raw = {"status": "SUCCEEDED", "trace_id": evidence.name, "findings": scanned["findings"]}
        core.save(evidence / "findings.json", raw)
        return raw

    def draft(self, project, candidate, output, expected, timeout):
        self.assertEqual(core.run(["git", "rev-parse", "HEAD"], project).strip(), self.request["target"])
        report = {"status": "SUCCEEDED", "attempts": [{"image_id": IMAGE}]}
        core.save(output / "result.json", report)
        return report

    def docker(self, command, logs, timeout):
        self.assertIn(IMAGE, command)
        core.save(logs / "command.json", command)
        return pipeline.worker(command[-3], logs.parent)

    def validate(self, project, patchfile, output, recheck, **profile):
        core.run(["git", "apply", str(patchfile)], project)
        verdict = {"accepted": True}
        core.save(output / "validation.json", verdict)
        return verdict

    def test_produce_then_consume_transfers_original_report_and_rejects_tampering(self):
        a = self.root / "a"
        b = self.root / "b"
        with patch.object(pipeline, "auto_build", side_effect=self.draft) as draft, \
             patch.object(pipeline, "run_logged", side_effect=self.docker) as docker, \
             patch.object(core, "full_check", side_effect=self.collect), \
             patch.object(pipeline, "full_check", side_effect=self.collect), \
             patch.object(pipeline, "validate", side_effect=self.validate):
            upstream = pipeline.execute(self.request, a, "produce")
            downstream = pipeline.execute(self.request, b, "consume", a)
            original = (a / "incremental-check.json").read_bytes()
            (a / "incremental-check.json").write_bytes(original + b"\n")
            rejected = pipeline.execute(self.request, self.root / "bad", "consume", a)
            stale = json.loads(original)
            stale["data"]["findings"].append({"type": "MISSING", "target": "main.o", "dependency": "unused.h"})
            report_path = a / "incremental-check.json"
            pipeline.save(report_path, stale)
            upstream["stages"][-1]["artifact"] = pipeline.artifact(
                report_path.name, report_path.read_bytes(), upstream["job_id"],
            )
            pipeline.save(a / "result.json", upstream)
            rejected_findings = pipeline.execute(self.request, self.root / "wrong-findings", "consume", a)

        self.assertEqual(upstream["status"], "SUCCEEDED")
        self.assertEqual(downstream["status"], "SUCCEEDED")
        self.assertEqual([stage["name"] for stage in upstream["stages"]],
                         ["draft", "full-check", "incremental-check"])
        self.assertEqual([stage["name"] for stage in downstream["stages"]], ["repair", "recheck"])
        self.assertEqual((b / "repair-input.json").read_bytes(), original)
        self.assertEqual(downstream["input_report"],
                         pipeline.artifact("incremental-check.json", original, upstream["job_id"]))
        self.assertEqual(pipeline.load(b / "recheck.json")["data"]["findings"],
                         [{"type": "REDUNDANT", "target": "main.o", "dependency": "unused.h"}])
        self.assertEqual(rejected["error"]["code"], "ARTIFACT_HASH_MISMATCH")
        self.assertEqual(rejected_findings["error"]["code"], "FINDINGS_MISMATCH")
        self.assertFalse((self.root / "wrong-findings/candidate.patch").exists())
        draft.assert_called_once()
        self.assertEqual(docker.call_count, 3)

    def test_full_api_run_keeps_one_task_and_launches_both_stages_with_draft_image(self):
        out = self.root / "client"
        jobs = server.Jobs(self.root / "jobs", self.root / "sample")
        self.addCleanup(jobs.pool.shutdown)
        http = server.create_server(0, jobs)
        self.addCleanup(http.server_close)
        thread = Thread(target=http.serve_forever)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(http.shutdown)
        with patch.object(pipeline, "auto_build", side_effect=self.draft), \
             patch.object(pipeline, "run_logged", side_effect=self.docker), \
             patch.object(core, "full_check", side_effect=self.collect), \
             patch.object(pipeline, "full_check", side_effect=self.collect), \
             patch.object(pipeline, "validate", side_effect=self.validate):
            check_api.verify(f"http://127.0.0.1:{http.server_port}", self.request, out, timeout=45)

        result = pipeline.load(out / "result.json")
        self.assertEqual(result["status"], "SUCCEEDED")
        stages = ["draft", "full-check", "incremental-check", "repair", "recheck"]
        self.assertEqual([stage["name"] for stage in result["stages"]], stages)
        for stage in stages:
            envelope = pipeline.load(out / (stage + ".json"))
            commit = self.request["base" if stage == "full-check" else "target"]
            self.assertEqual((envelope["commit"], envelope["job_id"], envelope["trace_id"]),
                             (commit, result["job_id"], result["trace_id"]))
        for phase in ("detect", "repair"):
            self.assertIn(IMAGE, pipeline.load(out / f"docker-{phase}/command.json"))

    def test_fzy_prepare_uses_original_c0_and_c1_and_preserves_draft_instructions(self):
        request = pipeline.load(lab.prepare_fzy(self.root / "fzy"))
        repo = Path(request["repo"])
        versions = pipeline.load(lab.ROOT / "fixtures/e3/echecker/commits.json")["versions"]
        self.assertEqual(request["base"], versions["C0"]["commit_sha"])
        self.assertEqual(request["target"], versions["C1"]["commit_sha"])
        self.assertEqual(core.run(["git", "rev-parse", "HEAD"], repo).strip(), request["target"])
        profile = pipeline.profile_for(request)
        target = pipeline.project_at(repo, profile)
        self.assertTrue((target / fzy.MARKER).is_file())
        context = lab.ROOT / "fixtures/e12/fzy"
        from services.draft.draft.autobuild import prepare_candidate
        prepared = prepare_candidate((context / "Dockerfile.broken").read_text(encoding="utf-8"),
                                     Path(request["candidate"]).read_text(encoding="utf-8"))
        self.assertIn("RUN make CC=gcc\n", prepared)
        self.assertIn("./fzy -e apple", prepared)


class ApiTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        inputs = self.root / "inputs"
        inputs.mkdir()
        repo = inputs / "repo"
        repo.mkdir()
        candidate = inputs / "Dockerfile"
        candidate.touch()
        self.request = {"mode": "e12", "base": "a" * 40, "target": "b" * 40,
                        "repo": str(repo), "candidate": str(candidate)}
        self.payload = b"test patch\n"
        self.jobs = server.Jobs(self.root / "jobs", inputs)
        self.http = server.create_server(0, self.jobs)
        self.thread = Thread(target=self.http.serve_forever)
        self.thread.start()
        self.addCleanup(self.stop)

    def stop(self):
        self.http.shutdown()
        self.thread.join()
        self.http.server_close()
        self.jobs.pool.shutdown()

    def execute(self, request, output, job_id, inputs):
        output.mkdir()
        (output / "candidate.patch").write_bytes(self.payload)
        result = {"status": "SUCCEEDED", "trace_id": "trace-e12", "artifacts": [
            pipeline.artifact("candidate.patch", self.payload, job_id),
        ]}
        pipeline.save(output / "result.json", result)
        return result

    def call(self, path, data=None):
        if data is not None:
            data = json.dumps(data).encode()
        with urlopen(Request(f"http://127.0.0.1:{self.http.server_port}{path}", data), timeout=5) as response:
            return response.status, response.headers, response.read()

    def test_submit_repeat_conflict_and_download(self):
        body = {"idempotency_key": "shared", "input": self.request}
        with patch.object(server, "execute", side_effect=self.execute) as execute:
            status, _, data = self.call("/v1/jobs", body)
            self.assertEqual(status, 202)
            job_id = json.loads(data)["job_id"]
            self.assertEqual(json.loads(self.call("/v1/jobs", body)[2])["job_id"], job_id)
            with self.assertRaises(HTTPError) as context:
                self.call("/v1/jobs", dict(body, input=dict(self.request, target=self.request["base"])))
            with context.exception as error:
                self.assertEqual(error.code, 409)
                self.assertEqual(json.load(error)["error"], "IDEMPOTENCY_CONFLICT")
            path = f"/v1/jobs/{job_id}"
            for _ in range(100):
                state = json.loads(self.call(path)[2])
                if state["status"] == "SUCCEEDED":
                    break
                time.sleep(0.02)
            self.assertEqual(state["status"], "SUCCEEDED")
            execute.assert_called_once()
        result = json.loads(self.call(path + "/artifacts")[2])
        _, headers, contents = self.call(path + "/files/candidate.patch")
        digest = hashlib.sha256(contents).hexdigest()
        self.assertEqual(contents, self.payload)
        self.assertEqual(digest, headers["X-Content-SHA256"])
        self.assertEqual(digest, result["artifacts"][0]["sha256"])
        with self.assertRaises(HTTPError) as context:
            self.call(path + "/files/%2e%2e/state.json")
        self.assertEqual(context.exception.code, 404)
        context.exception.close()

    def test_rejects_input_outside_configured_directory(self):
        external = self.root / "outside"
        external.mkdir()
        with self.assertRaises(HTTPError) as context:
            self.call("/v1/jobs", {"idempotency_key": "outside", "input": dict(self.request, repo=str(external))})
        with context.exception as error:
            self.assertEqual(error.code, 400)
            self.assertEqual(json.load(error)["error"], "INPUT_OUTSIDE_ROOT")

    def test_restart_retains_terminal_tasks_and_marks_interrupted_tasks(self):
        task_ids = ("job-" + "a" * 32, "job-" + "b" * 32)
        for job_id, status in zip(task_ids, ("SUCCEEDED", "RUNNING")):
            self.jobs.persist({"job_id": job_id, "status": status, "idempotency_key": job_id})
        restored = server.Jobs(self.jobs.root, self.jobs.inputs)
        self.addCleanup(restored.pool.shutdown)
        self.assertEqual(restored.get(task_ids[0])["status"], "SUCCEEDED")
        self.assertEqual(restored.get(task_ids[1])["status"], "FAILED")
        self.assertEqual(restored.get(task_ids[1])["error"]["code"], "SERVER_RESTARTED")


if __name__ == "__main__":
    unittest.main()
