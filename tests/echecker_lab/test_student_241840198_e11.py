"""验证只改 Make 声明时的真实交接及旧报告拒绝。"""
import json
import os
from pathlib import Path
import tempfile
import unittest

from scripts.echecker.handoff import BASELINE_FILES, SCHEMA, HandoffError, read_baseline, write_stage
from scripts.echecker.scenarios import commit, fixture
from services.echecker.echecker.core import TARGETS, build_baseline, run, save, scan


class DeclarationHandoffTest(unittest.TestCase):
    def test_declaration_only_reuses_graph_and_rejects_stale_baseline(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(os.environ.get("STUDENT_E11_OUT", temporary))
            project = output / "project"
            fixture(project)
            base = run(["git", "rev-parse", "HEAD"], project).strip()
            baseline = build_baseline(project, output / "baseline-full")
            save(output / "baseline-cache.json", baseline)

            makefile = project / "Makefile"
            old = makefile.read_text()
            new = old.replace("main.c unused.h", "main.c config.h", 1)
            self.assertNotEqual(old, new)
            makefile.write_text(new)
            target = commit(project, "C1 correct main.o prerequisite declarations")
            self.assertNotEqual(base, target)
            save(output / "request.json", {"mode": "e11-a", "base": base, "target": target})
            result = {
                "schema_version": SCHEMA,
                "job_id": "job-241840198-" + target[:12],
                "trace_id": "trace-241840198-" + target[:12],
                "base_commit": base,
                "target_commit": target,
                "stages": [],
            }
            raw = json.loads((output / "baseline-full/findings.json").read_bytes())
            write_stage(output, result, "full-check", base, raw, BASELINE_FILES)
            incremental = scan(project, read_baseline(output, result))
            reference = build_baseline(project, output / "target-full")
            save(output / "incremental-report.json", incremental)
            self.assertEqual(incremental["commit"], target)
            for field in ("commit", "key", "actual", "declared", "findings"):
                self.assertEqual(incremental[field], reference[field], field)
            self.assertEqual(incremental["actual"], baseline["actual"])
            self.assertEqual(incremental["reused"], list(TARGETS))
            self.assertEqual(incremental["refreshed"], [])
            self.assertEqual(incremental["findings"], [])
            self.assertEqual(incremental["added"], [])
            self.assertEqual(sorted(incremental["resolved"]), [
                ["MISSING", "main.o", "config.h"],
                ["REDUNDANT", "main.o", "unused.h"],
            ])
            write_stage(output, result, "incremental-check", target, incremental, (
                "incremental-report.json", "target-full/actual-graph.json",
                "target-full/declared-graph.json", "target-full/findings.json",
            ))
            with self.assertRaises(HandoffError) as context:
                read_baseline(output, dict(result, base_commit=target))
            self.assertEqual(context.exception.code, "STALE_REPORT")
            save(output / "stale-report.json", {
                "accepted": False, "error": context.exception.code,
                "requested_base": target, "reported_base": base,
            })
            save(output / "result.json", dict(result, equal=True, status="SUCCEEDED"))
            run(["git", "bundle", "create", str((output / "sample-history.bundle").resolve()), "--all"], project)
