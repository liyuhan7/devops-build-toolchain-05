"""E11-B 集成输入、证据和样例边界。"""
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from scripts.mdfixer import e11_pipeline
from scripts.mdfixer import e11_sample


class E11ContractTests(unittest.TestCase):
    def test_rejects_stale_fixed_report_before_build(self):
        report = {
            "schema_version": "e11e12-1", "kind": "fixed-md",
            "status": "SUCCEEDED", "commit": "a" * 40,
            "data": {"commit": "a" * 40, "findings": []},
        }
        with self.assertRaisesRegex(e11_pipeline.Failure, "STALE_REPORT"):
            e11_pipeline.check_fixed_report(report, "b" * 40)

    def test_rejects_changed_artifact_content(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "report.json"
            path.write_text('{"before":true}', encoding="utf-8")
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            path.write_text('{"after":true}', encoding="utf-8")
            with self.assertRaisesRegex(e11_pipeline.Failure, "ARTIFACT_HASH_MISMATCH"):
                e11_pipeline.read_artifact(path, digest)

    def test_existing_evidence_is_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / "e11-b"
            out.mkdir()
            (out / "keep.txt").write_text("keep", encoding="utf-8")
            with self.assertRaisesRegex(e11_pipeline.Failure, "OUTPUT_EXISTS"):
                e11_pipeline.execute({}, out)
            self.assertEqual((out / "keep.txt").read_text(encoding="utf-8"), "keep")

    def test_invalid_request_types_leave_a_failure_report(self):
        requests = [[], {"mode": "e11-b", "repo": None},
                    {"mode": "e11-b", "repo": "data/repo", "base": "a" * 40,
                     "target": "b" * 40, "candidate": "data/candidate",
                     "fixed_report": "data/report", "fixed_report_sha256": 123},
                    {"mode": "e11-b", "repo": "data/repo", "base": "a" * 40,
                     "target": "b" * 40, "candidate": "data/candidate",
                     "fixed_report": "data/report", "fixed_report_sha256": "0" * 64,
                     "build_timeout": "600"}]
        with tempfile.TemporaryDirectory() as directory:
            for index, request in enumerate(requests):
                with self.subTest(index=index):
                    out = Path(directory) / str(index)
                    result = e11_pipeline.execute(request, out)
                    self.assertEqual(result["error"]["code"], "INVALID_REQUEST")
                    self.assertTrue((out / "result.json").is_file())

    def test_fixed_report_requires_missing_finding(self):
        report = {
            "schema_version": "e11e12-1", "kind": "fixed-md",
            "status": "SUCCEEDED", "commit": "a" * 40,
            "data": {"commit": "a" * 40, "findings": [{"type": "REDUNDANT", "target": "main.o", "dependency": "unused.h"}]},
        }
        with self.assertRaisesRegex(e11_pipeline.Failure, "NO_MISSING_DEPENDENCY"):
            e11_pipeline.check_fixed_report(report, "a" * 40)

    @unittest.skipUnless(shutil.which("gcc") and shutil.which("git"), "需要 gcc 和 Git")
    def test_prepare_creates_versioned_fixed_input(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            e11_sample.prepare(root)
            sample = root / "data/integration-sample"
            request = json.loads((sample / "e11-b.json").read_text(encoding="utf-8"))
            report_path = sample / "fixed-md.json"
            report = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(request["target"], report["commit"])
            self.assertEqual(request["fixed_report_sha256"], hashlib.sha256(report_path.read_bytes()).hexdigest())
            self.assertTrue(any(f["type"] == "MISSING" for f in report["data"]["findings"]))
            self.assertIn("m.daocloud.io/docker.io/library/python:3.13-slim@sha256:",
                          (sample / "candidate.Dockerfile").read_text(encoding="utf-8"))
            with self.assertRaises(FileExistsError):
                e11_sample.prepare(root)

    @unittest.skipUnless(all(shutil.which(name) for name in ("gcc", "git", "make", "strace")),
                         "需要完整 Linux 工具链")
    def test_fixed_report_repair_chain_removes_missing_findings(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            e11_sample.prepare(root)
            sample = root / "data/integration-sample"
            request = json.loads((sample / "e11-b.json").read_text(encoding="utf-8"))
            for key, name in (("repo", "repo"), ("candidate", "candidate.Dockerfile"),
                              ("fixed_report", "fixed-md.json")):
                request[key] = str(sample / name)
            original = (sample / "repo/Makefile").read_bytes()

            def completed_draft(_project, _candidate, output, _expected, timeout):
                output.mkdir()
                report = {"status": "SUCCEEDED", "attempts": [{"iteration": 1}, {"iteration": 2}]}
                (output / "result.json").write_text(json.dumps(report), encoding="utf-8")
                return report

            with patch.object(e11_pipeline, "auto_build", side_effect=completed_draft):
                result = e11_pipeline.execute(request, root / "work/e11-b")
            self.assertEqual(result["status"], "SUCCEEDED", result.get("error"))
            self.assertEqual([s["name"] for s in result["stages"]],
                             ["draft", "fixed-md", "repair", "recheck"])
            self.assertEqual((sample / "repo/Makefile").read_bytes(), original)
            final = json.loads((root / "work/e11-b/final-full/findings.json").read_text(encoding="utf-8"))
            self.assertFalse(any(f["type"] == "MISSING" for f in final["findings"]))
            recheck = json.loads((root / "work/e11-b/recheck.json").read_text(encoding="utf-8"))
            repair = json.loads((root / "work/e11-b/repair.json").read_text(encoding="utf-8"))
            self.assertEqual(recheck["data"]["patch_sha256"],
                             hashlib.sha256((root / "work/e11-b/candidate.patch").read_bytes()).hexdigest())
            self.assertEqual(repair["data"]["patch_sha256"], recheck["data"]["patch_sha256"])
            self.assertEqual(len(recheck["data"]["workspace_digest"]), 64)

    @unittest.skipUnless(shutil.which("gcc") and shutil.which("git"), "需要 gcc 和 Git")
    def test_same_commit_but_false_fixed_finding_is_rejected_before_build(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            e11_sample.prepare(root)
            sample = root / "data/integration-sample"
            request = json.loads((sample / "e11-b.json").read_text(encoding="utf-8"))
            for key, name in (("repo", "repo"), ("candidate", "candidate.Dockerfile"),
                              ("fixed_report", "fixed-md.json")):
                request[key] = str(sample / name)
            report_path = sample / "fixed-md.json"
            report = json.loads(report_path.read_text(encoding="utf-8"))
            report["data"]["findings"].append(
                {"type": "MISSING", "target": "main.o", "dependency": "unused.h"})
            report_path.write_text(json.dumps(report), encoding="utf-8")
            request["fixed_report_sha256"] = hashlib.sha256(report_path.read_bytes()).hexdigest()
            with patch.object(e11_pipeline, "auto_build") as build:
                result = e11_pipeline.execute(request, root / "work/e11-b")
            self.assertEqual(result["error"]["code"], "FINDINGS_MISMATCH")
            build.assert_not_called()

    @unittest.skipUnless(shutil.which("gcc") and shutil.which("git"), "需要 gcc 和 Git")
    def test_macro_variant_uses_macro_patch_location(self):
        with tempfile.TemporaryDirectory() as directory:
            sample = e11_sample.prepare(Path(directory), style="macro")
            self.assertEqual(sample.name, "integration-macro")
            report = json.loads((sample / "fixed-md.json").read_text(encoding="utf-8"))
            from mdfixer.teaching import patch as make_patch
            diff, edits = make_patch(sample / "repo", report["data"])
            self.assertTrue(diff)
            self.assertTrue(all(edit["style"] == "macro" for edit in edits))


if __name__ == "__main__":
    unittest.main()
