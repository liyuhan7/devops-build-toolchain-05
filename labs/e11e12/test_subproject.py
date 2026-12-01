"""真实组仓库的子项目必须保持原始提交身份和目录边界。"""
import tempfile
import unittest
from pathlib import Path
import pipeline
from lab import fixture, run, commit


class SubprojectTests(unittest.TestCase):
    def test_nested_project_keeps_original_repository_commit(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            repo = root / 'repo'
            fixture(repo)
            nested = repo / 'fixtures' / 'demo'
            nested.mkdir(parents=True)
            for name in ('main.c', 'helper.c', 'config.h', 'extra.h', 'unused.h', 'Makefile'):
                (repo / name).rename(nested / name)
            sha = commit(repo, 'nested team project')
            dest = root / 'snapshot'
            actual = pipeline.snapshot(repo, sha, dest, root / 'logs', 'fixtures/demo')
            self.assertEqual(actual, sha)
            self.assertEqual(run(['git', 'rev-parse', 'HEAD'], dest / 'fixtures/demo').strip(), sha)
            self.assertTrue((dest / 'fixtures/demo/Makefile').is_file())

    def test_subproject_cannot_escape_snapshot(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            repo = root / 'repo'
            fixture(repo)
            sha = run(['git', 'rev-parse', 'HEAD'], repo).strip()
            with self.assertRaises(pipeline.Failure) as error:
                pipeline.snapshot(repo, sha, root / 'snapshot', root / 'logs', '../repo')
            self.assertEqual(error.exception.code, 'INVALID_REQUEST')
