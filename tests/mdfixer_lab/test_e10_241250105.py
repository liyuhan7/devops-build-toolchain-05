import difflib
import tempfile
import unittest
from pathlib import Path

from scripts.mdfixer.scenarios import fixture, scan, save, validate


def run_build_failure_case(root):
    if root.exists() and any(root.iterdir()):
        raise ValueError("Use a fresh evidence directory")
    root.mkdir(parents=True, exist_ok=True)
    project = root / "project"
    fixture(project)
    save(root / "fixed-md-report.json", scan(project))

    original = (project / "Makefile").read_text()
    changed = original.replace(
        "\tgcc $(CFLAGS) -c main.c -o main.o\n",
        "\tgcc $(CFLAGS) -c missing.c -o main.o\n",
        1,
    )
    if changed == original:
        raise ValueError("Expected compile recipe was not found")
    diff = "".join(difflib.unified_diff(
        original.splitlines(True), changed.splitlines(True),
        fromfile="a/Makefile", tofile="b/Makefile",
    ))
    candidate = root / "compile-failure.patch"
    candidate.write_text(diff)
    (root / "source-before.Makefile").write_bytes((project / "Makefile").read_bytes())
    result = validate(project, candidate, root / "validation")
    (root / "source-after.Makefile").write_bytes((project / "Makefile").read_bytes())
    return result


class StudentE10B(unittest.TestCase):
    def test_compile_failure_rejects_patch_and_preserves_source(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            result = run_build_failure_case(root)

            self.assertFalse(result["accepted"])
            self.assertTrue(result["checks"]["patch_applies"])
            self.assertNotIn("build", result["checks"])
            self.assertIn("missing.c", result["error"])
            self.assertTrue(result["rollback"])
            self.assertTrue(result["source_unchanged"])
            self.assertEqual(
                (root / "source-before.Makefile").read_bytes(),
                (root / "source-after.Makefile").read_bytes(),
            )
            self.assertTrue((root / "validation" / "validation.json").is_file())


if __name__ == "__main__":
    unittest.main()
