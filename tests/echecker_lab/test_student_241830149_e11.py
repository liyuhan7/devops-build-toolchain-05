"""管泽昊的 E11 helper 依赖与 UTF-8 产物交接验证，来源 PR #67。"""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from scripts.echecker import handoff, scenarios
from services.echecker.echecker import core


class Student241830149HandoffTests(unittest.TestCase):
    def test_helper_include_refreshes_and_introduces_exact_missing_edge(self):
        with TemporaryDirectory() as directory:
            output = Path(directory)
            project = output / "project"
            scenarios.fixture(project)
            baseline = core.build_baseline(project, output / "baseline-full")
            core.save(output / "baseline-cache.json", baseline)
            base = baseline["commit"]

            (project / "helper.c").write_text('#include "extra.h"\nint helper(void){return EXTRA;}\n', encoding="utf-8")
            target = scenarios.commit(project, "C1 add helper dependency")
            self.assertNotEqual(base, target)
            job = {"job_id": "job-helper", "trace_id": "trace-helper", "base_commit": base, "stages": []}
            raw = json.loads((output / "baseline-full/findings.json").read_bytes())
            handoff.write_stage(output, job, "full-check", base, raw, handoff.BASELINE_FILES)

            incremental = core.scan(project, handoff.read_baseline(output, job))
            full = core.build_baseline(project, output / "target-full")
            self.assertEqual(incremental["commit"], target)
            self.assertEqual(incremental["refreshed"], ["main.o", "helper.o"])
            self.assertEqual(incremental["reused"], [])
            self.assertEqual(incremental["actual"]["helper.o"], ["extra.h", "helper.c"])
            self.assertEqual(incremental["added"], [["MISSING", "helper.o", "extra.h"]])
            self.assertEqual(incremental["resolved"], [])
            for key in ("commit", "actual", "declared", "findings"):
                self.assertEqual(incremental[key], full[key], key)

    def test_utf8_baseline_reference_uses_bytes_and_rejects_modified_content(self):
        with TemporaryDirectory() as directory:
            output = Path(directory)
            cache_path = output / "baseline-cache.json"
            baseline = {"commit": "base", "baseline_trace_id": "collector", "student": "管泽昊"}
            raw = {"status": "SUCCEEDED", "trace_id": "collector"}
            core.save(cache_path, baseline)
            for name in handoff.BASELINE_FILES[1:]:
                core.save(output / name, raw if name.endswith("findings.json") else [])
            job = {"job_id": "job-student", "trace_id": "trace-student", "base_commit": "base", "stages": []}
            handoff.write_stage(output, job, "full-check", "base", raw, handoff.BASELINE_FILES)

            envelope = json.loads((output / "full-check.json").read_bytes())
            reference = next(item for item in envelope["artifacts"] if item["uri"].endswith("/baseline-cache.json"))
            contents = cache_path.read_bytes()
            self.assertEqual(reference["bytes"], len(contents))
            self.assertEqual(reference["sha256"], hashlib.sha256(contents).hexdigest())
            self.assertEqual(handoff.read_baseline(output, job), baseline)
            core.save(cache_path, dict(baseline, student="changed"))
            with self.assertRaisesRegex(handoff.HandoffError, "ARTIFACT_HASH_MISMATCH"):
                handoff.read_baseline(output, job)
