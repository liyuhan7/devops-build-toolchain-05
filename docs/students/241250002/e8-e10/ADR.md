# 决策记录

## 背景与约束

Group-B 的 E8、E9 MDfixer 路线原先从 `feat/MDfixer-lab` 的 `7e3efbe` 开始。E10 从该分支更新后的 `4f6e4c4` 创建 `student/241250002/e10`，沿用两个 C 翻译单元、项目内头文件和简单显式 Make 规则的教学范围。

## 选择与替代方案

E8 使用当前样例提交生成固定 MD 报告，只有报告 commit 与项目 HEAD 一致时才生成候选。候选只补充 MISSING，不自动删除 RD；旧报告以 `STALE_REPORT` 拒绝。

E9 按声明形式选择修改位置：direct 修改目标依赖行；macro 修改变量定义并保留目标变量引用；mixed 保留已有变量引用并修改目标行。补丁先用 `git apply --check` 检查，再在独立副本应用。

E10 采用仓库现有 `scripts/mdfixer/lab.py` 一键 B 轨道入口，与本地实验包手册的拆分路线验证同一核心门禁。接受条件为补丁可应用、构建与程序输出正确、头文件变化触发重编译、重检无 MISSING；全部通过才写回原 Makefile。错误测试、无效补丁和额外编译失败分别验证拒绝与源字节保持。额外案例只增加个人测试和运行证据，不修改共享验证实现。

## 代价与覆盖范围

实现只支持手册规定的显式规则和有限变量展开。共享变量被多个目标复用时，修改变量定义可能影响其他目标。E10 的独立 sandbox 与字节对照验证了当前教学样例的接受和拒绝行为，不代表通用构建项目的修复保证。

## 验证命令与实际证据

- 构建 `course-e8e10:241250002`，日志为 `work/environment-build-241250002.log`。
- 实验包单测：8 项通过。
- E8 B、E9 B 入口均返回成功。
- E8 候选补丁可应用，过期报告拒绝且源 Makefile 不变。
- E9 direct、macro、mixed 补丁均可应用检查，macro 补丁独立副本应用成功。
- E10 新镜像 `sha256:bf3d408fb85490ff0e355ba23ee7ba463e0fcffb6d8f670f6b7898bd7d8a99309` 构建成功；个人入口测试 12 项、完整 MDFixer 测试 14 项通过。
- `work/e10-B-241250002-20261128/` 的三行门禁通过：错误测试拒绝、正确候选接受、坏 Patch 拒绝。最终 BuildChecker 为 `SUCCEEDED`，无 MISSING；接受后的增量日志显示 `main.o` 重新编译并重新链接。
- 额外编译失败候选的 `patch_applies=True`、`accepted=False`、`rollback=True`；拒绝前后 Makefile 字节一致。
