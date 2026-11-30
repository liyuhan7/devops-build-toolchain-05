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
    def test_e11_scans_committed_target_even_when_source_workspace_is_dirty(self):
        project = self.output / "project"
        self.output.mkdir()
        scenarios.fixture(project)
        base = core.run(["git", "rev-parse", "HEAD"], project).strip()
        source = project / "main.c"
        original = source.read_text(encoding="utf-8")
        source.write_text('#include "extra.h"\n' + original, encoding="utf-8")
        target = scenarios.commit(project, "include extra.h")
        source.write_text(original, encoding="utf-8")
        head = scenarios.commit(project, "remove extra.h")
        dirty = '#include "uncommitted.h"\n' + original
        source.write_text(dirty, encoding="utf-8")
        (project / "uncommitted.h").write_text("#define UNCOMMITTED 1\n", encoding="utf-8")

        with patch.object(core, "full_check", side_effect=self.collect):
            handoff.run_e11(project, self.output, base, target)

        result = json.loads((self.output / "result.json").read_bytes())
        report = json.loads((self.output / "incremental-report.json").read_bytes())
        self.assertEqual(result["status"], "SUCCEEDED")
        self.assertEqual(report["commit"], target)
        self.assertEqual(report["actual"]["main.o"], ["config.h", "extra.h", "main.c"])
        self.assertEqual(core.run(["git", "rev-parse", "HEAD"], project).strip(), head)
        self.assertEqual(source.read_text(encoding="utf-8"), dirty)
        self.assertTrue((project / "uncommitted.h").is_file())

    @unittest.skipUnless(shutil.which("gcc") and shutil.which("git"), "需要 GCC 与 Git")
    def test_e11_rejects_equal_and_non_ancestor_commits_before_collection(self):
        for name in ("same", "reverse"):
            output = self.output / name
            project = output / "project"
            output.mkdir(parents=True)
            scenarios.fixture(project)
            old = core.run(["git", "rev-parse", "HEAD"], project).strip()
            source = project / "main.c"
            text = source.read_text(encoding="utf-8").replace("VALUE+helper()", "VALUE+helper()+0")
            source.write_text(text, encoding="utf-8")
            new = scenarios.commit(project, "body change")
            source.write_text('#include "extra.h"\n' + text, encoding="utf-8")
            with self.subTest(name=name), patch.object(core, "full_check", side_effect=self.collect) as full_check:
                with self.assertRaisesRegex(handoff.HandoffError, "INVALID_COMMIT_RELATION"):
                    handoff.run_e11(project, output, new, new if name == "same" else old)
                full_check.assert_not_called()
                result = json.loads((output / "result.json").read_bytes())
                self.assertEqual(result["status"], "FAILED")
                self.assertEqual(result["error"]["code"], "INVALID_COMMIT_RELATION")
                self.assertFalse((output / "incremental-check.json").exists())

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
