# AI 使用记录

工具/模型/日期：Codex coding agent（会话未显示可靠的具体模型 ID）/ E8/E9：2026-11-18；E10：2026-11-28。

输入上下文与问题：此前用户要求阅读本机 E8/E9 实验手册，在服务器个人仓库完成实验，并明确不提交、不推送；提供了服务器登录信息。E10 本轮要求切换并更新 `feat/MDfixer-lab`，从其新建 `student/241250037/e10` 并完成实验。阅读 E10 B 手册、服务器仓库 `AGENTS.md`、当前 MDFixer 实现和已有文档；用户未要求本轮提交或推送。

模型建议：E8/E9 构建个人镜像、运行阶段入口并核对报告与 Patch。E10 更新源分支、重建个人镜像，按手册分步创建固定报告与候选，在独立验证目录运行错误测试拒绝、正常接受、坏 Patch 拒绝，再运行真实 BuildChecker 重检；补充一个编译失败保持源字节的个人测试，并把实际结果写入个人文档。

采纳/拒绝及理由：E8/E9 采纳 B 组路线和当时的官方 `run_lab.py` 入口。E10 源分支已将入口迁移至 `scripts/mdfixer/lab.py`、`scripts/mdfixer/scenarios.py`，因此按当前代码执行等价的手册分步流程；服务器仍无手册所用 `classroom_helpers.sh` 解压目录，改用个人 Docker 镜像和保存到 OUT 的断言日志。服务器直接拉取 GitHub 超时，本轮通过本机克隆、Git bundle 传输及服务器导入，将 `feat/MDfixer-lab` 快进至远端提交 `4f6e4c4`。实验验证阶段未提交或推送；随后用户明确授权提交和推送个人 E10 分支。未创建 PR 或运行 Actions。

人工修改：E8/E9 两项测试及当时的三份文档由 Codex 编写；E10 的 `StudentE10B.test_build_failure_keeps_original_makefile` 和本次文档更新也由 Codex 编写。没有记录到学生本人对本轮代码或文档进行手工改写；提交前应由学生审阅并按本人实际理解修订。

实际验证命令/输入/结果：E8/E9 原路线与结果保存在 `work/e8-B-manual.20261118-154335`、`work/e9-B-manual.20261118-154344`，当时 11 项测试通过。E10 构建 `course-e8e10:241250037` 成功，镜像 ID=`sha256:2e5dfb0f90cc1ec73850543843bd2f62acced66c5ce24a59fe5c4124e9ed7803`；使用 `scripts.mdfixer.scenarios` 分步执行 E10 B，OUT=`work/e10-B-241250037-20261128-164436`。`reject-test` 因测试预期错误拒绝，`accept` 五项检查全通过并接受，`reject-patch` 因无效 Patch 拒绝；`gate.json` 为 3/3 通过。额外 `reject-build` 在补丁可应用但 C 编译失败时拒绝，源 Makefile 字节保持。真实 BuildChecker 重检 `SUCCEEDED`、无 MISSING；测试迁移后定向 1 项与完整 14 项均通过，完整日志在 OUT 的 `unit-tests-after-move.log`。

参考实现和自己的贡献边界：原 E8/E9 的 `labs/e8e10/lab.py` 与原有测试、当前 `scripts/mdfixer/` 和 `services/mdfixer/` 均来自仓库教学实现。本轮未改核心实现，E10 编译失败测试按用户要求放在 `tests/mdfixer_lab/test_e10_241250037.py`，并补写三份个人文档；这些 AI 生成内容均如实标明，未标记为学生本人手写成果。
