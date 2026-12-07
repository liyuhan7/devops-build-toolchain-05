"""教师输入恢复和项目镜像适配的边界回归。"""

from pathlib import Path
import json
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

from scripts.e12.pipeline import validate_request
from scripts.e13.prepare_upstream import CASES, prepare
from services.draft.draft.autobuild import prepare_candidate


@unittest.skipUnless(shutil.which("git"), "需要 Git 读取教师项目历史")
class UpstreamPreparationTests(unittest.TestCase):
    def test_projects_keep_original_inputs_and_add_only_worker_tools(self):
        with TemporaryDirectory() as directory:
            output = Path(directory) / "input"
            requests = prepare(output)
            self.assertEqual(len(requests), 3)
            dataset = json.loads((output / "dataset.json").read_text(encoding="utf-8"))
            self.assertEqual([item["case"] for item in dataset["cases"]], list(CASES))
            for request_file in requests:
                with self.subTest(case=request_file.parent.name):
                    request = json.loads(request_file.read_text(encoding="utf-8"))
                    repo, candidate, profile = validate_request(request)
                    original = candidate.with_name("candidate.Dockerfile").read_text(encoding="utf-8")
                    adapted = candidate.read_text(encoding="utf-8")
                    self.assertEqual(adapted.replace("build-essential git strace", "build-essential"), original)
                    self.assertIn("build-essential git strace", adapted)
                    prepare_candidate((repo / "Dockerfile.broken").read_text(encoding="utf-8"), adapted)
                    self.assertEqual(profile["project_kind"], "sample")
                    self.assertEqual(request["expected_output"], "1")
                    self.assertEqual(subprocess.check_output(
                        ["git", "-C", str(repo), "status", "--porcelain"], text=True), "")
                    self.assertEqual(subprocess.check_output(
                        ["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip(), request["target"])
                    subprocess.run(["git", "-C", str(repo), "merge-base", "--is-ancestor",
                                    request["base"], request["target"]], check=True)

    def test_existing_output_is_preserved(self):
        with TemporaryDirectory() as directory:
            output = Path(directory)
            marker = output / "previous-result.txt"
            marker.write_text("保留", encoding="utf-8")
            with self.assertRaises(FileExistsError):
                prepare(output)
            self.assertEqual(marker.read_text(encoding="utf-8"), "保留")
