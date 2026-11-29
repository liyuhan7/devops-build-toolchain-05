"""孙鲲华 241250109 E11 个人扩展：仅声明修复的目标提交与旧报告拒绝。"""
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts.echecker import handoff, scenarios
from services.echecker.echecker import core


@unittest.skipUnless(shutil.which("gcc") and shutil.which("git"), "需要 GCC 与 Git")
class DeclarationTargetTests(unittest.TestCase):
    """E11 扩展：只改声明时复用实际图，MD 被解决而 RD 保留。"""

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

    def build_baseline(self):
        with patch.object(core, "full_check", side_effect=self.collect):
            baseline = scenarios.build_baseline(self.project, self.output / "baseline-full")
        core.save(self.output / "baseline-cache.json", baseline)
        result = {"job_id": "job", "trace_id": "trace", "base_commit": baseline["commit"], "stages": []}
        handoff.write_stage(self.output, result, "full-check", baseline["commit"],
                            json.loads((self.output / "baseline-full/findings.json").read_bytes()),
                            handoff.BASELINE_FILES)
        return baseline, result

    def test_declaration_repair_reuses_actual_graph(self):
        baseline, result = self.build_baseline()
        makefile = self.project / "Makefile"
        makefile.write_text(makefile.read_text(encoding="utf-8").replace(
            "main.o: main.c unused.h", "main.o: main.c config.h unused.h"), encoding="utf-8")
        scenarios.commit(self.project, "declaration repair")
        incremental = core.scan(self.project, handoff.read_baseline(self.output, result))
        full = scenarios.build_baseline(self.project, self.output / "target-full")
        # 声明图变化不属于缓存键，实际图复用；只有 config.h 的 MD 被解决。
        self.assertEqual(incremental["reused"], ["main.o", "helper.o"])
        self.assertEqual(incremental["refreshed"], [])
        self.assertEqual(incremental["actual"], baseline["actual"])
        self.assertEqual(incremental["resolved"], [["MISSING", "main.o", "config.h"]])
        self.assertEqual(incremental["findings"],
                         [{"type": "REDUNDANT", "target": "main.o", "dependency": "unused.h"}])
        for key in ("actual", "declared", "findings"):
            self.assertEqual(incremental[key], full[key])

    def test_stale_report_copy_is_rejected(self):
        baseline, result = self.build_baseline()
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


if __name__ == "__main__":
    unittest.main()
