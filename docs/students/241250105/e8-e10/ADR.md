# 决策记录

## 背景与约束

本次执行 Group-B 的 E8/E9 MDfixer 路线。主仓库当前 `main` 尚未包含课程 E8-E10 实验入口，因此在个人分支导入课程提供的实验包，以便按手册运行。实验输入限定为两个 C 翻译单元、项目内头文件及简单显式 Make 规则。

## 选择与替代方案

E8 使用样例当前提交生成固定 MD 报告，并要求报告 commit 与项目 HEAD 一致后才生成候选。候选只补充 MISSING，不自动删除 RD。旧报告以 `STALE_REPORT` 拒绝。

E9 按声明形式选择修改位置：direct 修改目标依赖行；macro 修改变量定义并保留目标引用；mixed 保留变量引用并在目标行添加缺失依赖。补丁先在独立副本验证。

## 代价与覆盖范围

当前实现仅处理手册约定的显式 Make 规则和有限变量展开。共享变量被多个目标复用时，修改变量定义可能影响其他目标；复杂隐式规则及目标间声明图分析不在本次范围。E9 补丁应用检查不替代 E10 的构建、程序测试和动态重检。

## 验证命令与实际证据

- 镜像：`python3 run_lab.py build`，结果保存在 `work/environment-build-241250105.log`。
- 单测：`docker run ... python3 -m unittest discover -s labs/e8e10 -p test_profile.py -v`，8 项通过。
- E8：`python3 run_lab.py e8 --track B --out work/e8-B-241250105-680951d6c21cec48d9648579e8180e8a0de41194`，入口通过；补充证据 `work/e8-B-241250105-680951d6c21cec48d9648579e8180e8a0de41194/verification.json`。
- E9：`python3 run_lab.py e9 --track B --out work/e9-B-241250105-680951d6c21cec48d9648579e8180e8a0de41194`，入口通过；三份 Patch 检查及 macro 副本应用记录于该 OUT 的 `verification.json`。

## E10 个人质量门禁与回滚（2026-11-28）

E10 在 `student/241250105/e10` 上沿用课程限定的显式 Make 样例和 MDFixer 隔离验证。先用错误程序预期拒绝同一可应用候选，再以正确预期接受，最后以无效 Patch 验证已接受版本不会被破坏。只在所有检查通过后写回 Makefile；动态 BuildChecker 重检以无 MISSING 为通过条件，REDUNDANT 不属于本次修复目标。

个人扩展选择编译失败候选：补丁只把 `main.o` 的编译输入改为不存在的 `missing.c`。它可通过 `git apply --check`，但 `make app` 必须失败；验证应拒绝并保持源 Makefile 的字节内容。这与无效 Patch 拒绝测试覆盖不同的失败阶段。测试实现在 `tests/mdfixer_lab/test_e10_241250105.py`，持续证据位于 `work/e10-B-241250105-20261128-1110/student-reject-build/`。

主流程命令为 `python3 scripts/mdfixer/lab.py e10 --track B --out work/e10-B-241250105-20261128-1110`。`results.csv` 三项通过，`verification.json` 八项核对通过；最终 `recheck-buildchecker/findings.json` 无 MISSING。原始日志、候选 Patch、计划、输入报告和字节副本均保存在同一 OUT。当前结论限于课程的双 C 文件和显式 Make 规则，不代表完整论文规模的修复能力。
