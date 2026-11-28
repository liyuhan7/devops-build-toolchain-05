# 决策记录

背景与约束：此前完成 MDfixer B 组 E8/E9，输入是样例提交对应的固定报告，覆盖报告身份检查、声明风格识别、候选 Patch 生成和副本应用。本次从更新后的 `feat/MDfixer-lab` 创建 `student/241250037/e10`，执行 E10 的候选验证、接受、失败回滚和动态重检。教学解析器只覆盖简单显式规则和变量赋值。

选择与替代方案：保留 `work/` 中的原始样例项目，把 Patch 作为候选产物。E8 先核对报告 commit 与项目 HEAD，再只对 MISSING 生成 direct 补丁；旧报告必须以 `STALE_REPORT` 拒绝。E9 根据目标依赖声明选择修改位置：direct 改目标依赖行，macro 改 `DEPS` 定义，mixed 保留 `$(HEADERS)` 并改目标行。E10 对同一候选先在隔离副本检查补丁、构建、测试、头文件变化和无 MISSING，全部通过后仅写回 Makefile。错误测试、坏 Patch 和额外编译失败案例均拒绝并核对源 Makefile 字节保持。

A：不适用，本次未执行 A 组历史缓存路线。

B：共享变量若被其他目标引用，修改变量定义可能扩大影响范围；当前实现未对跨目标引用作完整影响分析。E8/E9 证明本样例中的候选位置和应用行为；E10 在教学样例中验证接受门槛及三类失败保护，不证明复杂 Make 语法或所有共享变量情形安全。错误测试虽通过构建仍必须拒绝；坏 Patch 在应用检查阶段拒绝；编译失败在构建阶段拒绝。三者均要求源 Makefile 字节保持。

代价与覆盖范围：隔离验证需要额外构建与重检，但使拒绝案例不会改动源 Makefile。E10 正常候选五项检查全部通过，头文件变化后重编译 `main.o`，真实 BuildChecker 重检无 MISSING；已有 REDUNDANT `unused.h` 仍保留，符合本次只修 MISSING 的范围。变量展开仅适用于教学子集；隐式规则、复杂表达式及跨目标副作用需要额外建模。

验证命令与实际证据：

- `python3 run_lab.py e8 --track B --out work/e8-B-manual.20261118-154335`，随后验证固定报告 commit、精确 MD/RD、direct 计划、Patch `--check`、旧报告拒绝和原文件不变。证据：`work/e8-B-manual.20261118-154335/verification.json`、`expected-failure.json`、`steps/manual-verification.log`。
- `python3 run_lab.py e9 --track B --out work/e9-B-manual.20261118-154344`，随后验证三种风格计划与 Patch `--check`，并在 `apply-demo` 副本应用 macro Patch。证据：`work/e9-B-manual.20261118-154344/verification.json`、`apply-demo/`。
- `docker run ... python3 -m unittest discover -s labs/e8e10 -p 'test_*.py'`：11 项通过，退出码 0；日志位于两个 OUT 的 `steps/tests.log`。
- `git diff --check`：通过。

E10 验证命令与实际证据：

- 源分支更新至 `4f6e4c401d7b4c346a30ce22eb89e4be7071d5fc`，从该提交新建 `student/241250037/e10`；个人镜像 ID 为 `sha256:2e5dfb0f90cc1ec73850543843bd2f62acced66c5ce24a59fe5c4124e9ed7803`。
- 按 E10 B 手册分步调用 `scripts.mdfixer.scenarios` 的 `fixture`、`scan`、`patch`、`validate`、`buildchecker`。OUT=`work/e10-B-241250037-20261128-164436`；`results.csv` 三行均为 True，`gate.json` 为 `passed=true`、`rows=3`。
- `reject-test/validation.json`：补丁、构建、头文件变化和无 MISSING 均为 True，故意错误的功能测试为 False，`accepted=false`、`rollback=true`、`source_unchanged=true`。
- `accept/validation.json`：五项检查全 True，`accepted=true`；`accept/incremental.log` 显示 `main.o` 重编译和 `app` 链接。`recheck-buildchecker/findings.json` 为 `SUCCEEDED`、无 MISSING，仅余 `unused.h` 的 REDUNDANT。
- `reject-patch/validation.json`：无效 Patch 在 `git apply --check` 被拒绝；`reject-build/validation/validation.json`：可应用补丁因无效 C 源码构建失败；两者均 `accepted=false`、`rollback=true`、`source_unchanged=true`。
- `tests/mdfixer_lab/test_e10_241250037.py` 保存编译失败保持源字节测试；迁移后定向运行 1 项通过，按 `test_*.py` 发现规则运行完整测试集 14 项通过，日志为 `work/e10-B-241250037-20261128-164436/unit-tests-after-move.log`。
