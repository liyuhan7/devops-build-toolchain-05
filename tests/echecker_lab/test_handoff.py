"""覆盖 E11 的阶段产物校验与跨提交对照门禁。"""
import hashlib
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts.echecker import handoff, scenarios
from services.echecker.echecker import core


class HandoffTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.output = Path(directory.name) / "result"

    def test_baseline_rejects_stale_commit_and_modified_artifact(self):
        raw = {"status": "SUCCEEDED", "trace_id": "collector"}
        baseline = {"commit": "base", "baseline_trace_id": "collector"}
        core.save(self.output / "baseline-cache.json", baseline)
        for name in handoff.BASELINE_FILES[1:]:
            core.save(self.output / name, raw if name.endswith("findings.json") else [])

        job = {"job_id": "job", "trace_id": "trace", "base_commit": "base", "stages": []}
        handoff.write_stage(self.output, job, "full-check", "base", raw, handoff.BASELINE_FILES)
        self.assertEqual(handoff.read_baseline(self.output, job), baseline)

        with self.assertRaisesRegex(ValueError, "STALE_REPORT"):
            handoff.read_baseline(self.output, dict(job, base_commit="other"))

        core.save(self.output / "baseline-full/actual-graph.json", [{"target": "other.o"}])
        with self.assertRaisesRegex(ValueError, "ARTIFACT_HASH_MISMATCH"):
            handoff.read_baseline(self.output, job)

    def collect(self, project, evidence):
        """替换系统调用采集，保留实际 GCC 扫描与图产物读取。"""
        scanned = core.scan(project)
        for key in ("actual", "declared"):
            core.save(evidence / (key + "-graph.json"), [
                {"target": target, "dependency": dependency}
                for target, dependencies in scanned[key].items() for dependency in dependencies
            ])
        report = {"status": "SUCCEEDED", "trace_id": evidence.name, "findings": scanned["findings"]}
        core.save(evidence / "findings.json", report)
        return report

    @unittest.skipUnless(shutil.which("gcc") and shutil.which("git"), "需要 GCC 与 Git")
    def test_e11_handoff_uses_distinct_source_revisions_and_artifacts(self):
        with patch.object(core, "full_check", side_effect=self.collect) as full_check:
            scenarios.demo("e11", self.output)

        result = json.loads((self.output / "result.json").read_bytes())
        baseline = json.loads((self.output / "full-check.json").read_bytes())
        incremental = json.loads((self.output / "incremental-check.json").read_bytes())
        self.assertEqual(result["status"], "SUCCEEDED")
        self.assertTrue(result["equal"])
        self.assertEqual([call.args[1].name for call in full_check.call_args_list], ["baseline-full", "target-full"])
        self.assertEqual(baseline["commit"], result["base_commit"])
        self.assertEqual(incremental["commit"], result["target_commit"])
        self.assertNotEqual(baseline["commit"], incremental["commit"])
        self.assertEqual(incremental["data"]["added"], [["MISSING", "main.o", "extra.h"]])
        self.assertTrue((self.output / "sample-history.bundle").is_file())
        for message in (baseline, incremental):
            self.assertEqual(message["trace_id"], result["trace_id"])
            self.assertEqual(message["job_id"], result["job_id"])
            for artifact in message["artifacts"]:
                name = artifact["uri"].removeprefix(f"artifact://{result['job_id']}/")
                payload = (self.output / name).read_bytes()
                self.assertEqual(hashlib.sha256(payload).hexdigest(), artifact["sha256"])
                self.assertEqual(len(payload), artifact["bytes"])

    @unittest.skipUnless(shutil.which("gcc") and shutil.which("git"), "需要 GCC 与 Git")
    def test_disagreement_retains_evidence_and_does_not_publish_success(self):
        def omit_a_finding(project, baseline):
            scanned = core.scan(project, baseline)
            scanned["findings"].pop()
            return scanned

        with patch.object(core, "full_check", side_effect=self.collect), \
             patch.object(handoff, "scan", side_effect=omit_a_finding):
            with self.assertRaisesRegex(ValueError, "FINDINGS_MISMATCH"):
                scenarios.demo("e11", self.output)

        result = json.loads((self.output / "result.json").read_bytes())
        self.assertEqual(result["status"], "FAILED")
        self.assertEqual(result["error"]["code"], "FINDINGS_MISMATCH")
        self.assertTrue((self.output / "incremental-report.json").is_file())
        self.assertTrue((self.output / "target-full/findings.json").is_file())
        self.assertFalse((self.output / "incremental-check.json").exists())
        self.assertFalse((self.output / "gate.json").exists())
