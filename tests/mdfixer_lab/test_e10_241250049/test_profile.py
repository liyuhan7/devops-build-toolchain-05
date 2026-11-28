import tempfile
import unittest
from pathlib import Path

from scripts.mdfixer.scenarios import fixture, patch, scan, validate


class StudentE10B(unittest.TestCase):
    def test_build_failure_keeps_original_makefile(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / "sample"
            fixture(project)
            diff, plan = patch(project, scan(project))
            candidate = root / "candidate.patch"
            candidate.write_text(diff)
            before = (project / "Makefile").read_bytes()
            (project / "main.c").write_text("this is invalid C;\n")

            result = validate(project, candidate, root / "validation")

            self.assertEqual(
                plan,
                [{"target": "main.o", "dependency": "config.h", "style": "direct"}],
            )
            self.assertTrue(result["checks"]["patch_applies"])
            self.assertFalse(result["checks"].get("build", False))
            self.assertIn("COMMAND_FAILED", result["error"])
            self.assertFalse(result["accepted"])
            self.assertTrue(result["rollback"])
            self.assertTrue(result["source_unchanged"])
            self.assertEqual((project / "Makefile").read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
