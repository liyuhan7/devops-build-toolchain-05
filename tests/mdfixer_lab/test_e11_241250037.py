"""刘洋 E11-B：mixed 声明集成与旧版本报告拒绝。"""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts.mdfixer import e11_pipeline, e11_sample


class StudentE11B(unittest.TestCase):
    def test_mixed_pipeline_keeps_style_and_shared_stage_identity(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sample = e11_sample.prepare(root, style="mixed")
            request = json.loads((sample / "e11-b.json").read_text(encoding="utf-8"))
            request.update(
                repo=str(sample / "repo"),
                candidate=str(sample / "candidate.Dockerfile"),
                fixed_report=str(sample / "fixed-md.json"),
            )
            original = (sample / "repo/Makefile").read_bytes()
            output = root / "work/e11-mixed"

            def completed_draft(_project, _candidate, draft_output, _expected, timeout):
                self.assertGreater(timeout, 0)
                draft_output.mkdir()
                result = {
                    "status": "SUCCEEDED",
                    "attempts": [{"iteration": 1}, {"iteration": 2}],
                }
                (draft_output / "result.json").write_text(
                    json.dumps(result), encoding="utf-8"
                )
                return result

            with patch.object(e11_pipeline, "auto_build", side_effect=completed_draft):
                result = e11_pipeline.execute(request, output)

            self.assertEqual(result["status"], "SUCCEEDED", result.get("error"))
            self.assertEqual(
                [stage["name"] for stage in result["stages"]],
                ["draft", "fixed-md", "repair", "recheck"],
            )
            plan = json.loads((output / "repair-plan.json").read_text(encoding="utf-8"))
            self.assertEqual(
                {(edit["dependency"], edit["style"]) for edit in plan},
                {("config.h", "mixed"), ("extra.h", "mixed")},
            )
            patched = (output / "target-project/Makefile").read_text(encoding="utf-8")
            self.assertIn("HEADERS = unused.h", patched)
            self.assertIn("main.o: main.c $(HEADERS) config.h extra.h", patched)
            self.assertEqual((sample / "repo/Makefile").read_bytes(), original)

            envelopes = [
                json.loads((output / f"{name}.json").read_text(encoding="utf-8"))
                for name in ("draft", "fixed-md", "repair", "recheck")
            ]
            self.assertEqual({item["job_id"] for item in envelopes}, {result["job_id"]})
            self.assertEqual({item["trace_id"] for item in envelopes}, {result["trace_id"]})
            self.assertEqual({item["commit"] for item in envelopes}, {result["target_commit"]})
            self.assertEqual(
                envelopes[2]["data"]["patch_sha256"],
                envelopes[3]["data"]["patch_sha256"],
            )

    def test_stale_mixed_report_stops_before_draft_and_preserves_source(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sample = e11_sample.prepare(root, style="mixed")
            report_path = sample / "fixed-md.json"
            report = json.loads(report_path.read_text(encoding="utf-8"))
            report["commit"] = "0" * 40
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
            output = root / "work/e11-stale"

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
