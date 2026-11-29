# EChecker E11 个人实验决策记录

- 姓名 / 学号：李宇瀚 / 241250029
- 日期 / 关联 Issue / PR：2026-11-29 / Issue #47（`Related to #47`），PR 待创建
- 对应源码 SHA / 证据路径：`03bb1a2deca2ca43b239ad9f6d2831a61c79b053` / `work/echecker/241250029-e10e11-20261129-144550/e11/evidence/result/` 与 `work/echecker/241250029-e11-ext-20261129-144526/`

## 背景与约束

E11-A 要求消费 BuildChecker 在 C0 实采的图作为缓存，再以 C1 为目标做增量扫描，并用 C1 的独立全量结果对照。公共样例的 C1 新增 `#include "extra.h"`，因此缓存键失效、两个目标刷新。这条路径证明“变化时刷新”，但不能证明“提交变化而依赖图未变时仍可复用”，也不能证明消费端会拒绝过期或篡改的基线。

## 选择与替代方案

个人扩展把目标提交改为只修改 `helper.c` 函数体（`return 0;` → `return 0+0;`）。选择理由是它产生一个新的 Git 提交，但预处理指令集合、Makefile 配方、CFLAGS 和编译器版本都不变，因此缓存键与 C0 相同，应当复用两个目标。替代方案是修改一条依赖声明，但那样只会改变声明图和发现，实际图仍可复用，区分度不如函数体变化与 C1 的直接 include 对比明显。

旧报告用例使用 `full-check.json` 的副本改写 `commit`，而不是改动原始证据文件。这样既保留可复查的原始报告，又能验证 `read_baseline` 的版本校验；另外用改写 `baseline-full/actual-graph.json` 的副本验证产物哈希校验。选择在测试中还原副本后再消费一次，排除“文件损坏导致任何读取都失败”的误判。

## 代价与覆盖范围

函数体变化不改变依赖图，因此该用例只覆盖复用路径，不能测出刷新逻辑的问题；刷新路径由公共 C1 覆盖。旧报告用例依赖手工改写副本，属于测试构造，不模拟真实流水线中报告与产物不同步的全部情形。覆盖范围仍限于两个翻译单元、根目录头文件和显式 Make 规则；超出范围的声明会以 `UNSUPPORTED_DECLARATION` 失败。

## 验证与实际证据

独立预期先写入 `expectations.json`：复用两个目标、`refreshed` 为空、`added`/`resolved` 为空、图与发现和 C0 相同。实际 `incremental-report.json` 与预期一致，`target-full/` 的 `actual`、`declared`、`findings` 与增量逐项相等，`result.json` 为 `status=SUCCEEDED`、`equal=true`。旧报告副本返回 `STALE_REPORT`，篡改产物返回 `ARTIFACT_HASH_MISMATCH`。

公共路线命令为 `python3 scripts/echecker/lab.py e11 --image buildchecker-lab:241250029-e10e11 --out work/echecker/241250029-e10e11-20261129-144550/e11`，退出 0；`base=0d2f3504`、`target=8a337279`，两份阶段报告共享 `job_id` 与 `trace_id`，阶段产物 SHA256 与清单一致，`baseline-full/` 与 `target-full/` 各有 10 个非空 trace。
