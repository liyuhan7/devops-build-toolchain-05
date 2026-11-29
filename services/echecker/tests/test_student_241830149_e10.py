"""管泽昊：移除 include 后旧依赖必须消失，不能沿用历史边。"""
from pathlib import Path
import tempfile
import unittest

from scripts.echecker.scenarios import fixture, commit
from services.echecker.echecker.core import scan


class RemovedIncludeTests(unittest.TestCase):
    def test_removed_include_resolves_only_extra_missing(self):
        with tempfile.TemporaryDirectory() as folder:
            project = Path(folder) / 'project'
            fixture(project)
            source = project / 'main.c'
            original = source.read_text()
            source.write_text('#include "extra.h"\n' + original)
            commit(project, 'include extra header')
            baseline = scan(project)
            source.write_text(original)
            commit(project, 'remove extra header')
            incremental = scan(project, baseline)
            self.assertEqual(incremental['resolved'], [['MISSING', 'main.o', 'extra.h']])
            self.assertEqual(incremental['added'], [])
            self.assertEqual(incremental['refreshed'], ['main.o', 'helper.o'])
            self.assertEqual(incremental['actual'], {'main.o': ['config.h', 'main.c'], 'helper.o': ['helper.c']})
            self.assertEqual(incremental['findings'], [
                {'type': 'MISSING', 'target': 'main.o', 'dependency': 'config.h'},
                {'type': 'REDUNDANT', 'target': 'main.o', 'dependency': 'unused.h'}])
            full = scan(project)
            for field in ('actual', 'declared', 'findings'):
                self.assertEqual(incremental[field], full[field])
