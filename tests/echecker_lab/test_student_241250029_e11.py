"""241250029 E11 个人扩展：仅函数体变化的目标提交与旧报告拒绝。"""
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts.echecker import handoff, scenarios
from services.echecker.echecker import core


class PersonalTargetTests(unittest.TestCase):
    """E11 扩展：提交变化但依赖图未变时应复用，而不是刷新。"""

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.output = Path(directory.name) / "result"
        self.output.mkdir()
        self.project = self.output / "project"
        scenarios.fixture(self.project)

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
    def test_body_only_target_reuses_both_objects(self):
        with patch.object(core, "full_check", side_effect=self.collect):
            baseline = scenarios.build_baseline(self.project, self.output / "baseline-full")
            core.save(self.output / "baseline-cache.json", baseline)

            source = self.project / "helper.c"
            source.write_text(source.read_text(encoding="utf-8").replace(
                "return 0;", "return 0+0;", 1), encoding="utf-8")
            scenarios.commit(self.project, "helper body only")

            result = {"job_id": "job", "trace_id": "trace", "base_commit": baseline["commit"],
                      "stages": []}
            handoff.write_stage(self.output, result, "full-check", baseline["commit"],
                                json.loads((self.output / "baseline-full/findings.json").read_bytes()),
                                handoff.BASELINE_FILES)
            incremental = core.scan(self.project, handoff.read_baseline(self.output, result))
            full = scenarios.build_baseline(self.project, self.output / "target-full")

        # 函数体不属于缓存键的预处理指令集合，缓存键与依赖图都不应变。
        self.assertEqual(incremental["key"], baseline["key"])
        self.assertEqual(incremental["reused"], ["main.o", "helper.o"])
        self.assertEqual(incremental["refreshed"], [])
        self.assertEqual(incremental["added"], [])
        self.assertEqual(incremental["resolved"], [])
        for key in ("actual", "declared", "findings"):
            self.assertEqual(incremental[key], full[key])
            self.assertEqual(incremental[key], baseline[key])

    @unittest.skipUnless(shutil.which("gcc") and shutil.which("git"), "需要 GCC 与 Git")
    def test_stale_report_copy_is_rejected(self):
        with patch.object(core, "full_check", side_effect=self.collect):
            baseline = scenarios.build_baseline(self.project, self.output / "baseline-full")
        core.save(self.output / "baseline-cache.json", baseline)

        result = {"job_id": "job", "trace_id": "trace", "base_commit": baseline["commit"],
                  "stages": []}
        handoff.write_stage(self.output, result, "full-check", baseline["commit"],
                            json.loads((self.output / "baseline-full/findings.json").read_bytes()),
                            handoff.BASELINE_FILES)

        # 用证据副本模拟提交已变化后的旧报告，消费端必须拒绝。
        path = self.output / "full-check.json"
        original = path.read_bytes()
        envelope = json.loads(original)
        envelope["commit"] = "0" * 40
        core.save(path, envelope)
        try:
            with self.assertRaisesRegex(ValueError, "STALE_REPORT"):
                handoff.read_baseline(self.output, result)
        finally:
            path.write_bytes(original)
        # 还原后同一报告仍可被正常消费。
        self.assertEqual(handoff.read_baseline(self.output, result)["commit"], baseline["commit"])

    @unittest.skipUnless(shutil.which("gcc") and shutil.which("git"), "需要 GCC 与 Git")
    def test_modified_baseline_artifact_is_rejected(self):
        with patch.object(core, "full_check", side_effect=self.collect):
            baseline = scenarios.build_baseline(self.project, self.output / "baseline-full")
        core.save(self.output / "baseline-cache.json", baseline)
        result = {"job_id": "job", "trace_id": "trace", "base_commit": baseline["commit"],
                  "stages": []}
        handoff.write_stage(self.output, result, "full-check", baseline["commit"],
                            json.loads((self.output / "baseline-full/findings.json").read_bytes()),
                            handoff.BASELINE_FILES)

        core.save(self.output / "baseline-full/actual-graph.json", [{"target": "other.o"}])
        with self.assertRaisesRegex(ValueError, "ARTIFACT_HASH_MISMATCH"):
            handoff.read_baseline(self.output, result)


if __name__ == "__main__":
    unittest.main()
