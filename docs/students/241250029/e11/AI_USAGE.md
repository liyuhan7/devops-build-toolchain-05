# E11 个人 AI 使用记录

- 姓名 / 学号：李宇瀚 / 241250029
- 工具 / 模型 / 日期：GitHub Copilot / DeepSeek-V4.1-Flash (Go) / 2026-11-29
- 关联 Issue / PR / 源码 SHA：Issue #47（`Related to #47`），PR 待创建 / `03bb1a2deca2ca43b239ad9f6d2831a61c79b053`

## 输入上下文与问题

请求是完成 A 组 E11 个人部分。上下文包括 `AGENTS.md`、`docs/guides/A组E10-E11成员实验与提交指南.md`、`docs/guides/A组EChecker实验.md`、`services/echecker/echecker/core.py`、`scripts/echecker/handoff.py`、`scripts/echecker/scenarios.py`、`tests/echecker_lab/test_handoff.py` 和样例目录。需要解决的问题是：跑通 BuildChecker → EChecker 的公共交接，核对 C0 基线与 C1 全量对照，并更换一个目标提交、记录旧报告拒绝。

## 模型建议

1. 先阅读 `handoff.read_baseline` 的校验顺序，确定个人扩展应在哪一层制造失败。
2. 建议把个人目标改为 `helper.c` 函数体变化，因为它产生新的 Git 提交但不改变预处理指令集合，能直接检验缓存键是否只由配置身份决定。
3. 建议旧报告用例使用 `full-check.json` 副本改写 `commit`，并在测试末尾还原后再次消费，避免把文件损坏误判为版本拒绝。
4. 建议复用 `write_stage`、`read_baseline` 与 `BASELINE_FILES`，不另写一套交接契约。

## 采纳、拒绝及理由

采纳：函数体变化目标、副本改写 `commit`、还原后复验、复用公共交接函数。个人脚本与测试均基于这些建议实现并运行通过。

拒绝：模型曾建议直接在公共 `run_e11` 中增加参数以接受任意目标变化，实际未采纳，因为 `run_e11` 对 C1 的 `added`、`refreshed` 有明确断言，改动公共入口会影响他人交付；个人扩展改为在独立脚本中组合 `build_baseline`、`scan` 和 `handoff.write_stage`，只读使用公共函数。

## 本人决策、修改与人工核对

AI 生成的是 `scripts/echecker/student_241250029_e11_ext.py`、`tests/echecker_lab/test_student_241250029_e11.py` 与三份 E11 文档初稿。本人确认了独立预期、执行了构建、测试、E11 公共路线与个人扩展，并逐项核对 `result.json`、阶段报告、产物哈希和 `rejected.json`。公共算法、交接契约和既有测试未改动。Issue/PR 创建、提交推送、Review 与合并均由本人执行。

## 实际验证

| 命令 / 输入版本 | 独立预期 | 实际结果 / 退出码 | 证据路径 |
|---|---|---|---|
| `python3 scripts/echecker/lab.py build --image buildchecker-lab:241250029-e10e11 --out .../build` | 镜像含当前代码，BuildChecker 测试通过 | 退出 0；48 passed；`dirty=true` | `.../241250029-e10e11-20261129-144550/build/` |
| `python3 scripts/echecker/lab.py test --image buildchecker-lab:241250029-e10e11 --out .../tests` | 服务与编排回归，含个人 E11 3 项 | 退出 0；服务 23 项、编排 12 项 | `.../tests/runner/stdout.log` |
| `python3 scripts/echecker/lab.py e11 --image buildchecker-lab:241250029-e10e11 --out .../e11` | C0 基线可追溯，C1 增量与独立全量一致 | 退出 0；`passed=true`、`equal=true` | `.../e11/evidence/result/` |
| `PYTHONPATH=. python3 -m scripts.echecker.student_241250029_e11_ext --out work/echecker/241250029-e11-ext-20261129-144526` | 函数体变化复用两目标，旧报告返回 `STALE_REPORT` | 退出 0；`reused=[main.o, helper.o]`、`rejected.json` 为 `STALE_REPORT` | `.../241250029-e11-ext-20261129-144526/` |
| `git -C .../241250029-e11-ext-20261129-144526/project bundle verify .../sample-history.bundle` | 完整历史可校验 | `The bundle records a complete history.` | `.../sample-history.bundle` |

未调用模型的部分：环境自检、镜像构建、E11 公共与个人运行、bundle 校验均为本地实际执行。AI 生成的报告文字不作为人工 Review 记录。
