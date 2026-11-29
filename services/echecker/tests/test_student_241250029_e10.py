"""241250029 E10 个人扩展：间接头文件包含的依赖增长与撤销对称性。"""
from pathlib import Path
import shutil
import tempfile
import unittest

from scripts.echecker.scenarios import commit, fixture
from services.echecker.echecker import core


@unittest.skipUnless(shutil.which("gcc") and shutil.which("git"), "需要 GCC 与 Git")
class IndirectIncludeTests(unittest.TestCase):
    """E10 扩展：头文件链上的依赖只影响实际读取它的对象目标。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.project = Path(self.tmp.name) / "sample"
        fixture(self.project)

    def test_config_including_extra_adds_indirect_edge_only(self):
        baseline = core.scan(self.project)
        header = self.project / "config.h"
        header.write_text('#include "extra.h"\n' + header.read_text(encoding="utf-8"),
                          encoding="utf-8")
        commit(self.project, "config includes extra")

        result = core.scan(self.project, baseline)

        # config.h 内部包含 extra.h 后，main.o 的实际边沿头文件链增长；
        # helper.o 不包含 config.h，实际边保持不变。
        self.assertEqual(result["actual"]["main.o"], ["config.h", "extra.h", "main.c"])
        self.assertEqual(result["actual"]["helper.o"], ["helper.c"])
        # 声明图不因头文件链变化而改变。
        self.assertEqual(result["declared"], baseline["declared"])
        self.assertEqual(result["added"], [["MISSING", "main.o", "extra.h"]])
        self.assertEqual(result["resolved"], [])
        self.assertEqual(result["findings"], [
            {"type": "MISSING", "target": "main.o", "dependency": "config.h"},
            {"type": "MISSING", "target": "main.o", "dependency": "extra.h"},
            {"type": "REDUNDANT", "target": "main.o", "dependency": "unused.h"},
        ])
        # 头文件指令变化使缓存键失效，两个目标保守刷新。
        self.assertEqual(result["reused"], [])
        self.assertEqual(set(result["refreshed"]), {"main.o", "helper.o"})

        full = core.scan(self.project)
        for key in ("actual", "declared", "findings"):
            self.assertEqual(result[key], full[key])

    def test_removing_indirect_include_restores_baseline(self):
        baseline = core.scan(self.project)
        header = self.project / "config.h"
        original = header.read_text(encoding="utf-8")
        header.write_text('#include "extra.h"\n' + original, encoding="utf-8")
        commit(self.project, "config includes extra")
        added = core.scan(self.project, baseline)

        header.write_text(original, encoding="utf-8")
        commit(self.project, "config drops extra")
        removed = core.scan(self.project, added)

        self.assertEqual(removed["actual"], baseline["actual"])
        self.assertEqual(removed["added"], [])
        self.assertEqual(removed["resolved"], [["MISSING", "main.o", "extra.h"]])
        self.assertEqual(removed["findings"], baseline["findings"])
        # 撤销后同一变化的历史图不再可复用，仍须重新预处理。
        self.assertEqual(removed["reused"], [])
        self.assertEqual(set(removed["refreshed"]), {"main.o", "helper.o"})

    def test_repeated_scans_of_same_commit_are_stable(self):
        baseline = core.scan(self.project)
        header = self.project / "config.h"
        header.write_text('#include "extra.h"\n' + header.read_text(encoding="utf-8"),
                          encoding="utf-8")
        commit(self.project, "config includes extra")
        full = core.scan(self.project)

        for _ in range(5):
            incremental = core.scan(self.project, baseline)
            self.assertEqual(incremental["actual"], full["actual"])
            self.assertEqual(incremental["declared"], full["declared"])
            self.assertEqual(incremental["findings"], full["findings"])
            self.assertEqual(incremental["added"], [["MISSING", "main.o", "extra.h"]])


if __name__ == "__main__":
    unittest.main()
