"""241250049 E11-B：内层提交版本不一致时停止修复。"""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts.mdfixer import e11_pipeline, e11_sample


class StudentE11B(unittest.TestCase):
    def test_stale_data_commit_stops_before_draft_and_preserves_source(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sample = e11_sample.prepare(root, style="macro")
            report_path = sample / "fixed-md.json"
            report = json.loads(report_path.read_text(encoding="utf-8"))
            report["data"]["commit"] = "0" * 40
            report_path.write_text(
                json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )

            request = json.loads((sample / "e11-b.json").read_text(encoding="utf-8"))
            request.update(
                repo=str(sample / "repo"),
                candidate=str(sample / "candidate.Dockerfile"),
                fixed_report=str(report_path),
                fixed_report_sha256=hashlib.sha256(report_path.read_bytes()).hexdigest(),
            )
            original = (sample / "repo/Makefile").read_bytes()
            output = root / "work/e11-stale-data-commit"

            with patch.object(e11_pipeline, "auto_build") as build:
                result = e11_pipeline.execute(request, output)

            self.assertEqual(result["status"], "FAILED")
            self.assertEqual(result["error"]["code"], "STALE_REPORT")
            self.assertEqual(result["stages"], [])
            self.assertFalse((output / "draft-build").exists())
            self.assertFalse((output / "candidate.patch").exists())
            self.assertEqual((sample / "repo/Makefile").read_bytes(), original)
            build.assert_not_called()


if __name__ == "__main__":
    unittest.main()
