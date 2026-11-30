# ADR：E11-B 固定报告内外层版本一致性

- 状态：本次个人实验采用；日期：2026-11-30；操作者：学号 `241250049`。
- 关联：E11-B；Issue 待确认；分支基线 `e854319721fcfffbf3a23e7ebad5147fc29fedb6`。

## 背景

E11-B 使用固定 MD 报告串联 DRAFT 与 MDFixer。报告既有外层 `commit`，也有 `data.commit`；即使文件哈希已随请求更新，任一版本字段与目标提交不一致，都不能把报告用于当前源码。宏声明样例还需要确认补丁修改变量定义，而不是展开并破坏目标规则。

## 决策

1. direct 与 macro 样例均验证 DRAFT 两轮构建、固定报告、MDFixer 补丁、验证和 BuildChecker 全量重检；修复只发生在隔离副本中。
2. macro 样例把缺失的 `config.h`、`extra.h` 加入 `DEPS` 定义，保留 `main.o: $(DEPS)`；只消除 MISSING，允许 `unused.h` 的 REDUNDANT 保留。
3. 失败边界保持外层 `commit` 不变，仅把 `data.commit` 改为旧版本值并重新计算报告 SHA-256。流水线必须返回 `STALE_REPORT`，且在 DRAFT 和候选补丁生成前停止。
4. 四阶段封装共用当次运行的 `job_id`、`trace_id` 和目标提交；以 `patch_sha256`、`workspace_digest` 区分目标提交与补丁后的未提交工作区。

## 后果与范围

该决策证明受控双 C 文件、显式 Make 规则下的组内集成和版本拒绝边界。固定报告不是 EChecker 当轮输出，真实项目适配及四工具实际产物联调仍属于 E12；`e11e12-1` 仅为教学编排封装，不替代仓库公共生产契约。
