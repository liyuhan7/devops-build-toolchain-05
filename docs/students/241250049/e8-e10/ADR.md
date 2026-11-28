# E8-E10 决策记录

背景与约束：B 组使用固定 MD 报告和受限 Make 样例生成候选补丁。E8 验证报告身份与候选边界，E9 比较 direct、macro、mixed 声明形式，E10 必须把生成与接受分离，并证明失败不会污染原项目。证据保存在仓库忽略的 `work/`，Git 只提交个人测试和文档。

选择与替代方案：沿用 `scripts/mdfixer/scenarios.py` 和 `services/mdfixer/mdfixer/teaching.py` 的隔离验证策略，不在 E10 直接对原项目试错。正常候选、故意错误测试和无效 Patch 分别创建独立 validation 目录；只有所有检查通过时才把 sandbox 的 Makefile 写回原样例。没有修改共享实现或 CI，仅增加个人回归测试。

B 组共享变量处理：纯 macro 形式把新增依赖写入变量定义并保留目标引用；mixed 形式保留 `$(HEADERS)` 并修改目标行。当前验证不能证明任意共享变量的跨目标影响均安全，生产扩展前需要分析变量使用点、目标集合和作用域。

失败怎样保证原目录不变：`validate` 先复制输入到 sandbox，在副本内执行 apply-check、应用、构建、程序测试、头文件变化增量构建和重检。失败时不写回；`source_unchanged` 比较原 Makefile 字节，`rollback` 要求失败且字节未变。E10 实际验证了测试失败和 Patch 格式失败两种回滚；个人测试补充编译失败场景。正常候选全部检查通过后才写回修复后的 Makefile，后续坏 Patch 拒绝仍保持该已接受版本。

代价与覆盖范围：隔离副本增加磁盘和执行时间，但保留可追溯日志并阻止半完成修改进入源目录。验证覆盖显式规则样例的补丁、构建、功能、增量行为和动态重检；不覆盖复杂 Make 语义、并行写回、生产 Job/Artifact 接口或远程服务交互。

验证命令与实际证据：
- `python3 scripts/mdfixer/lab.py e10 --track B --out work/e10-B-241250049-20261128`：三种判定通过，`gate.json` 为 `passed=true`。
- `python3 scripts/mdfixer/lab.py test`：12 项 profile 测试通过，日志 `work/e10-unit-tests-personal-dir-20261128.log`。
- `docker run --rm --network none course-e8e10:241250049 python3 -m unittest discover -s tests/mdfixer_lab -v`：14 项全部通过，日志 `work/e10-full-tests-personal-dir-20261128.log`。
- 动态重检：`work/e10-B-241250049-20261128/recheck-buildchecker/findings.json` 无 MISSING，仅有 `unused.h` REDUNDANT。
