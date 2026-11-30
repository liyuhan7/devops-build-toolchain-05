"""李新昊 E11-B：mixed 声明的固定报告修复。"""
import json
from pathlib import Path
import tempfile
import unittest

from scripts.mdfixer.e11_sample import prepare
from scripts.mdfixer.scenarios import run, scan
from mdfixer.teaching import patch


class StudentE11B(unittest.TestCase):
    def test_mixed_patch_preserves_macro_and_resolves_both_missing_headers(self):
        with tempfile.TemporaryDirectory() as directory:
            sample = prepare(Path(directory), style="mixed")
            project = sample / "repo"
            report = json.loads((sample / "fixed-md.json").read_text(encoding="utf-8"))
            before = (project / "Makefile").read_bytes()
            missing = {f["dependency"] for f in report["data"]["findings"]
                       if f["type"] == "MISSING"}
            self.assertEqual(missing, {"config.h", "extra.h"})

            diff, edits = patch(project, report["data"])
            self.assertEqual({(edit["dependency"], edit["style"]) for edit in edits},
                             {("config.h", "mixed"), ("extra.h", "mixed")})
            self.assertEqual((project / "Makefile").read_bytes(), before)
            candidate = Path(directory) / "candidate.patch"
            candidate.write_text(diff, encoding="utf-8")
            run(["git", "apply", "--check", str(candidate)], project)
            run(["git", "apply", str(candidate)], project)

            makefile = (project / "Makefile").read_text(encoding="utf-8")
            self.assertIn("HEADERS = unused.h", makefile)
            self.assertIn("main.o: main.c $(HEADERS) config.h extra.h", makefile)
            self.assertFalse(any(f["type"] == "MISSING" for f in scan(project)["findings"]))
