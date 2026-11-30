# ADR：E11-B mixed 声明修复与固定报告版本门禁

- 状态：本次个人实验采用；日期：2026-11-30；归属成员：刘洋，学号 `241250037`。
- 关联：E11-B；Issue 待确认；分支基线 `a3335521fe4a12c2d7dc3ec859eed4234ce8786b`。

## 背景

E11-B 使用固定 MD 报告串联 DRAFT 与 MDFixer。报告同时包含外层 `commit` 和 `data.commit`，请求还保存报告文件的 SHA-256；这些标识必须共同对应当前目标提交。自主任务还要求在 direct 之外验证 macro 或 mixed 声明的补丁位置。

## 候选方案

1. 只运行 direct 样例，复用公共测试；无法覆盖自主扩展。
2. 使用 macro 样例；可以验证变量定义修改，但当前分支已有成员覆盖。
3. 使用 mixed 样例并增加个人集成测试；既保留 `HEADERS` 宏，又验证直接规则上的增量依赖和四阶段身份。

## 决策

1. direct 作为基线成功路径，mixed 作为刘洋的个人扩展；两条路径都执行 DRAFT 两轮构建、固定报告校验、MDFixer 修复、验证和 BuildChecker 全量重检。
2. mixed 补丁保留 `HEADERS = unused.h`，在 `main.o: main.c $(HEADERS)` 后追加 `config.h extra.h`，只消除 MISSING，允许无关的 REDUNDANT 保留。
3. 失败路径同时把固定报告外层和内层 commit 改为旧版本值，并重新计算文件 SHA-256。流水线必须返回 `STALE_REPORT`，且不得启动 DRAFT 或生成补丁。
4. 四阶段封装使用当次运行相同的 `job_id`、`trace_id` 和目标提交；修复与重检使用相同 `patch_sha256`，通过 `workspace_digest` 区分提交快照和修复工作区。

## 兼容性与测试

个人测试覆盖 mixed 完整流程的补丁风格、阶段身份、补丁哈希和输入仓库保护，并覆盖旧版本报告的提前拒绝。最终 MDFixer 测试 31 项全部通过；direct、mixed 和 stale 的自动核验项全部为 true。

该决策仅证明课程受控双 C 文件和显式 Make 规则范围内的 E11-B 集成。`e11e12-1` 是教学编排封装，不替代仓库公共生产契约；真实项目适配和四工具联调留给 E12。
