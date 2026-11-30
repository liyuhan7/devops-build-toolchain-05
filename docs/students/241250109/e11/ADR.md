# ADR：集成接口决策

编号 / 日期 / 作者：ADR-241250109-E11 / 2026-11-29 / 孙鲲华 241250109

问题：EChecker 消费 BuildChecker 在 C0 采集的历史图时，如何保证缓存可信，并在目标提交变化后正确判断复用或刷新。

候选方案：

1. 直接复用上次报告，不校验提交与产物；
2. 每次目标提交都重新全量采集，不使用缓存；
3. 校验报告与产物后复用缓存，目标提交只做增量扫描，再用全量对照验证。

采用方案与原因：方案 3。`read_baseline` 在消费前校验 `schema_version`、`kind`、`commit` 与 `base_commit`、`status`、`job_id`、`trace_id`，并按清单重算 `full-check.json`、`baseline-cache.json` 等产物的 SHA256；不匹配时抛出 `STALE_REPORT`、`TRACE_MISMATCH`、`ARTIFACT_HASH_MISMATCH` 等错误而不是降级复用。目标提交的增量结果与独立全量采集逐字段对照（`equal=true` 才通过）。这样既避免全量重复采集，又不会把过期或篡改的缓存当作有效输入。

输入输出字段：请求 `{mode, repo, base, target}`；阶段报告 `{schema_version, job_id, trace_id, kind, commit, status, data, artifacts[{uri, sha256, bytes}]}`；结果 `{status, equal, job_id, trace_id, base_commit, target_commit}`。缓存键为各 `.c/.h` 预处理指令、Makefile 配方、CFLAGS 与 GCC 版本。

兼容性与测试：公共 E11 样例（C0→C1 新增 include）通过；个人扩展覆盖「只改声明」的目标提交（实际图复用、MD 消解、RD 保留）与旧报告拒绝（`STALE_REPORT`），均通过。未改变公共算法与契约，只新增本人测试。
