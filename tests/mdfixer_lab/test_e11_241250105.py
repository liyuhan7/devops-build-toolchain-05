"""陆泓的 E11-B 旧提交报告拒绝测试。"""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from scripts.mdfixer import e11_pipeline, e11_sample


class StudentE11B(unittest.TestCase):
    def test_stale_macro_report_stops_before_draft_and_preserves_source(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sample = e11_sample.prepare(root, style="macro")
            report_path = sample / "fixed-md.json"
            report = json.loads(report_path.read_text(encoding="utf-8"))
            report["commit"] = "0" * 40
            report_path.write_text(json.dumps(report), encoding="utf-8")
            request = json.loads((sample / "e11-b.json").read_text(encoding="utf-8"))
            request.update(
                repo=str(sample / "repo"),
                candidate=str(sample / "candidate.Dockerfile"),
                fixed_report=str(report_path),
                fixed_report_sha256=hashlib.sha256(report_path.read_bytes()).hexdigest(),
            )
            original = (sample / "repo/Makefile").read_bytes()
            output = root / "work/e11-stale"
            with patch.object(e11_pipeline, "auto_build") as build:
                result = e11_pipeline.execute(request, output)
            self.assertEqual(result["status"], "FAILED")
            self.assertEqual(result["error"]["code"], "STALE_REPORT")
            self.assertEqual(result["stages"], [])
            self.assertFalse((output / "candidate.patch").exists())
            self.assertEqual((sample / "repo/Makefile").read_bytes(), original)
            self.assertEqual(json.loads((output / "result.json").read_text())["error"]["code"], "STALE_REPORT")
            build.assert_not_called()


if __name__ == "__main__":
    unittest.main()
