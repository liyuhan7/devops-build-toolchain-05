# E8-E10 AI 使用记录

工具/模型/日期：OpenAI Codex（模型标识未记录）；E8/E9 为 2026-11-17，E10 为 2026-11-28。

输入上下文与问题：依据仓库 `AGENTS.md`、README、`docs/guides/B组MDFixer实验.md`、课程 E10 B 组操作手册和模板，在服务器 `/root/241250049/devops-build-toolchain-05` 的 `student/241250049/e10` 分支完成 E10。约束包括保留现有工作、只处理本人测试和文档、不提交不推送、SSH 身份仅由该仓库选择；用户已允许构建 Docker 镜像。

模型建议：先从组长更新后的 `origin/feat/MDfixer-lab` 建立个人 E10 分支并确认工作区干净；按新目录布局重建 MDFixer 镜像，运行 B 组 E10；核对三个接受/拒绝场景和 BuildChecker 重检；增加编译失败回滚测试；最后更新报告并检查差异和敏感信息。

采纳/拒绝及理由：采纳。最新分支已将入口迁移到 `scripts/mdfixer/lab.py`、测试迁移到 `tests/mdfixer_lab/`，因此使用仓库最新指南而不是旧实验包路径。一键入口没有自动生成手册要求的全部身份和字节副本，使用真实 baseline、候选和内层 Git 基线补齐，并通过断言确认补丁与计划一致。没有修改公共 MDFixer 实现、BuildChecker 或 CI。

人工修改与贡献边界：参考实现负责 fixture、scan、patch、validate、BuildChecker 重检和 E10 场景编排。个人贡献是在 `tests/mdfixer_lab/test_e10_241250049/test_profile.py` 增加 `StudentE10B.test_build_failure_keeps_original_makefile`，独立输入为非法 C 源码，预期为补丁可应用但构建失败、拒绝候选并保持原 Makefile 字节。文档由 Codex 根据实际命令和 JSON 结果整理，不能替代本人或 Reviewer 的人工审核。

实际验证命令/输入/结果：
- `python3 scripts/mdfixer/lab.py build`：按最新 Dockerfile 构建 `course-e8e10:241250049`。
- `python3 scripts/mdfixer/lab.py e10 --track B --out work/e10-B-241250049-20261128`：退出码 0；测试失败回滚、正常接受、坏 Patch 回滚均通过；最终 BuildChecker 无 MISSING。
- `python3 scripts/mdfixer/lab.py test`：加入 E10 个人测试后 12 项全部通过。
- `python3 -m unittest discover -s tests/mdfixer_lab -v`：容器内完整集合 14 项全部通过。
- E10 运行证据使用镜像 `sha256:42c45c667f7c9974c085dfe7d0b963b9c2b9ecdd2d6faa7c6db06dff5de1afeb`；个人测试移入学号专属目录后重建并验证的镜像为 `sha256:31a8a28ab904818e18d4baa44730a4966c999036f0faffe4a954e51491bbd505`。
- 未执行 Git 提交、推送、PR、Issue 操作或远程 Actions；这些步骤由本人后续完成。
