"""验证 helper.o 的新间接依赖和增量失效。"""
import csv
import os
from pathlib import Path
from statistics import median
import tempfile
import unittest

from scripts.echecker.scenarios import commit, fixture
from services.echecker.echecker.core import TARGETS, run, save, scan


class IndirectHelperDependencyTest(unittest.TestCase):
    def test_added_indirect_header_matches_full_scan_five_times(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(os.environ.get("STUDENT_E10_OUT", temporary))
            project = output / "project"
            fixture(project)
            baseline = scan(project)
            self.assertNotIn("extra.h", baseline["actual"]["helper.o"])
            save(output / "baseline.json", baseline)

            source = project / "helper.c"
            source.write_text('#include "helper_config.h"\n' + source.read_text())
            (project / "helper_config.h").write_text('#include "extra.h"\n')
            commit(project, "C1 add indirect helper include")
            expected = {
                ("MISSING", "main.o", "config.h"),
                ("REDUNDANT", "main.o", "unused.h"),
                ("MISSING", "helper.o", "helper_config.h"),
                ("MISSING", "helper.o", "extra.h"),
            }
            rows = []
            for repeat in range(1, 6):
                incremental = scan(project, baseline)
                full = scan(project)
                save(output / f"r{repeat}-incremental.json", incremental)
                save(output / f"r{repeat}-full.json", full)
                for field in ("commit", "key", "actual", "declared", "findings"):
                    self.assertEqual(incremental[field], full[field], field)
                self.assertEqual(set(incremental["actual"]["helper.o"]),
                                 {"helper.c", "helper_config.h", "extra.h"})
                self.assertEqual(incremental["reused"], [])
                self.assertEqual(incremental["refreshed"], list(TARGETS))
                self.assertEqual({
                    (item["type"], item["target"], item["dependency"])
                    for item in incremental["findings"]
                }, expected)
                rows.append((repeat, True, incremental["elapsed_s"], full["elapsed_s"]))

            with (output / "results.csv").open("w", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(("repeat", "equal", "incremental_s", "full_s"))
                writer.writerows(rows)
            inc, full = [row[2] for row in rows], [row[3] for row in rows]
            save(output / "performance-summary.json", {
                "rows": len(rows),
                "incremental_s": {"median": median(inc), "min": min(inc), "max": max(inc)},
                "full_s": {"median": median(full), "min": min(full), "max": max(full)},
            })
            run(["git", "bundle", "create", str((output / "sample-history.bundle").resolve()), "--all"], project)
