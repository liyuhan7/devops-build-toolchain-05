# E11 个人 AI 使用记录

- 姓名 / 学号：孙鲲华 / 241250109
- 工具 / 模型 / 日期：Codex / 2026-11-29
- 关联 Issue / PR / 源码 SHA：Issue #47；PR 待创建；`416dfba388f73ce9f04e9018277a846818089132`

## 输入上下文与问题

阅读 `docs/guides/A组E10-E11成员实验与提交指南.md`、`scripts/echecker/handoff.py`、`services/echecker/echecker/core.py` 与课程 `DevOps_E11_E12` A 组手册，确定 E10/E11 的公共路线、个人扩展方向与文档要求。

## 模型建议

- 按指南顺序执行 `doctor → build → test → e10 → e11`，每次使用新的 `LAB_RUN`。
- E10 个人场景选择「删除 config.h 包含」，覆盖公共矩阵未涉及的 MD 消解路径；每个场景做五次增量/全量对照。
- E11 个人扩展选择「只改声明」的目标提交，验证实际图复用与发现消解，并补旧报告拒绝用例。

## 采纳、拒绝及理由

采纳：执行顺序、场景选择与断言设计。拒绝：不修改公共检测算法与交接契约，不把 AI 生成内容当作人工审核，不代替组长合并 PR。

## 本人决策、修改与人工核对

本人决定在 `feat/EChecker-lab` 的 `416dfba` 上建立 `student/241250109/e11`，新增本人测试与 E10 扩展脚本；在服务器核对 `result.json` 的 `job_id`/`trace_id`、阶段报告提交与产物哈希、`final-buildchecker` 的最终发现后确认。

## 实际验证

| 命令 / 输入版本 | 独立预期 | 实际结果 / 退出码 | 证据路径 |
|---|---|---|---|
| `lab.py e10`（公共） | 30 行全部 equal，gate 通过 | 退出 0，`rows=30`、`passed=true` | `work/echecker/241250109-e10e11-20261129-212711/e10/` |
| `lab.py e11`（公共） | SUCCEEDED、equal=true | 退出 0，`passed=true` | 同上 `/e11/evidence/result/` |
| `student_241250109_e10_ext.py` | 五次 equal，MD 消解、两目标刷新 | 退出 0，`rows=5`、`passed=true` | `work/echecker/241250109-ext-20261129-212815/personal/e10-personal/` |
| `test_student_241250109_e11.py` | 声明修复复用、旧报告拒绝 | `Ran 2 tests ... OK` | `work/echecker/241250109-ext-20261129-212815/run.log` |
