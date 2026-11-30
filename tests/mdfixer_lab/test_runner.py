import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class RunnerLayoutTests(unittest.TestCase):
    def test_build_uses_mdfixer_image_from_repository_root(self):
        from scripts.mdfixer import lab

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch.object(lab, "ROOT", root), \
                 patch.object(lab.subprocess, "check_output", return_value="241250105\n"), \
                 patch.object(lab.subprocess, "call", return_value=0) as call:
                self.assertEqual(lab.main(["build"]), 0)

            command = call.call_args.args[0]
            self.assertEqual(command[:3], ["docker", "build", "--progress=plain"])
            self.assertEqual(command[command.index("-f") + 1], str(root / "services/mdfixer/Dockerfile"))
            self.assertEqual(command[-1], str(root))

    def test_experiment_runs_mdfixer_scenarios(self):
        from scripts.mdfixer import lab

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch.object(lab, "ROOT", root), \
                 patch.object(lab.subprocess, "check_output", return_value="241250105\n"), \
                 patch.object(lab.subprocess, "call", return_value=0) as call, \
                 patch.object(lab.os, "getuid", return_value=1000, create=True), \
                 patch.object(lab.os, "getgid", return_value=1000, create=True):
                self.assertEqual(lab.main(["e10", "--out", "work/e10-layout"]), 0)

            command = call.call_args.args[0]
            self.assertIn("scripts/mdfixer/scenarios.py", command)
            self.assertEqual(command[-4:], ["--track", "B", "--out", "/repo/work/e10-layout"])


if __name__ == "__main__":
    unittest.main()
