# AI使用记录

工具/模型/日期：Codex（GPT-6）/ 2026-11-17（E8/E9）、2026-11-28（E10）。

输入上下文与问题：代李新昊在 `/root/241250002/devops-build-toolchain-05` 完成 E8/E9；本轮按组长指示，从更新后的 `feat/MDfixer-lab` 创建 `student/241250002/e10` 并完成本地实验包规定的 Group-B E10。提交前核对 GitHub 身份，待组长确认后推送。

模型建议：E8/E9 按 Group-B 手册保存固定 MD、候选 Patch、三种声明风格计划和失败证据，并增加 macro 风格独立测试。E10 使用仓库整合后的 B 轨道入口，保存三次门禁与 BuildChecker 重检；增加编译失败候选的独立测试和源字节对照证据。

采纳/拒绝及理由：采纳课程手册的 E10 验收条件。原 `student/241250002/e8-e10` 保留 E8/E9 来源记录；本轮按明确指定的 `student/241250002/e10` 执行。Git 凭据对应的 GitHub 账号经 API 核对为 `xilufeisaigao`，姓名李新昊，邮箱 `241250002@smail.nju.edu.cn`；组长确认后用于提交推送。仓库已将实验包入口整合到 `scripts/mdfixer/`，故采用等价的一键运行入口。

人工修改：组长提供服务器目录、基线分支、个人分支名和成员学号；个人测试、E10 证据和文档由 Codex 在工作区准备。尚无李新昊本人审核或修改记录。

实际验证命令/输入/结果：E8/E9 原记录为镜像构建成功、9 项实验包单测通过、两阶段入口成功。E10 重建 `course-e8e10:241250002`，运行 `python3 scripts/mdfixer/lab.py test` 得 12 项通过，完整 `tests/mdfixer_lab` 得 14 项通过；`python3 scripts/mdfixer/lab.py e10 --track B --out work/e10-B-241250002-20261128` 成功。三种门禁结果符合预期，BuildChecker 无 MISSING；额外编译失败案例被拒绝且源 Makefile 字节未变。

参考实现和个人贡献边界：基础验证实现来自组长导入的课程实验包，本仓库路径为 `services/mdfixer/`、`scripts/mdfixer/`。个人贡献为既有 macro 风格测试、本轮新增的编译失败拒绝测试和本目录的报告、ADR、AI 使用记录。GitHub Actions 结果以实际运行记录为准；本轮未创建 PR。
