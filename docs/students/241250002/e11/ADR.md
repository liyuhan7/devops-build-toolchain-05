# ADR：E11-B 固定报告与 mixed 声明验证

- 状态：本次个人实验采用；日期：2026-11-30；归属成员：李新昊（241250002）；执行者：组长委托的 Codex。
- 基线：`feat/e11-draft-mdfixer` 的 `5f9bbe9a8ac301993d062edcf24463873388ef625`；Issue 待确认。

## 背景

E11-B 要把 DRAFT 构建环境与 MDFixer 固定 MD 修复串联。仓库已有 direct 和 macro 教学路径，以及固定报告提交版本与 SHA 校验。报告若不对应受测提交，不能用于生成该提交的补丁。`mixed` 声明同时包含目标行文字依赖和 `$(HEADERS)`，需要确认修复后变量引用保留。

## 决策

1. 保持仓库现有 E11 编排与受控样例实现，使用 `prepare` 分别生成 direct、mixed 两套独立双提交输入。固定报告的内外层 commit 均与目标 C1 对齐，输入 SHA-256 随请求记录。
2. DRAFT 首轮暴露 `MISSING_MAKE`，随后用已保存候选构建并在禁网容器内验证程序输出 `1`；DRAFT 成功后才进入 MDFixer。补丁在独立工作副本中应用，依次检查构建、程序输出、头文件变化和重检；只补 MISSING，允许无关 REDUNDANT 保留。
3. 用个人测试验证 mixed 补丁修改 `main.o` 依赖行，同时保留 `HEADERS = unused.h` 与 `$(HEADERS)`。用过期报告独立请求验证 `STALE_REPORT` 在 DRAFT 前终止。
4. 以目标提交 SHA 标识输入版本，以 `patch_sha256` 与 `workspace_digest` 标识未提交修复树。阶段封装共用 `job_id`、`trace_id`；按学号隔离运行目录和证据。

## 结果与适用范围

两种声明风格均完成四阶段流程，修复验证五项检查全通过，BuildChecker 重检 MISSING 为 0；过期报告未进入 DRAFT。教学扫描器只支持当前受控的 C/Make 结构；本轮不以生成样例声称真实项目适配或 E12 四工具联调完成。
