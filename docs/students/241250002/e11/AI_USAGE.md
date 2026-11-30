# E11-B 个人实验 AI 使用记录

- 记录归属：李新昊（241250002）；实际执行：组长委托 Codex；日期：2026-11-30；分支：`student/241250002/e11`。
- 工具：Codex。组长指定 E11 任务、服务器仓库及基线，确认使用李新昊对应的 GitHub 账号 `xilufeisaigao` 提交推送；Agent 阅读本机 E11–E12 手册、仓库指令和既有成员布局，在李新昊的服务器工作区执行实验并整理记录。
- AI 参与：安排 direct 与 mixed 两套独立运行、构造外层 commit 过期的固定报告请求、编写个人 mixed 测试、核对版本与产物哈希、归档文本证据、起草报告与 ADR。DRAFT 候选来自课程样例生成器的手工回放，本轮没有调用模型生成候选。
- 实际验证：专用镜像构建退出 0；direct/mixed 流程均退出 0 且 `SUCCEEDED`；过期报告退出 1，返回 `STALE_REPORT` 且无 DRAFT 阶段；个人测试加入后 MDFixer 测试 28 项通过；服务器个人仓库 `evidence/e11/241250002/verification.json` 中核验项均为 true。
- 人工决策与复核：任务范围和分支由组长指定。个人测试、报告、ADR 和证据由 Agent 写入，尚未有李新昊本人审阅或 PR 记录；GitHub Actions 结果以实际运行记录为准。
