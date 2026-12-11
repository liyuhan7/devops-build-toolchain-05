# A 组 E13 交叉测试记录汇总

配对：A05 / B05。提供与 A 端执行分别为孙鲲华、管泽昊；李宇瀚整理本汇总。原执行记录日期为 2026-12-05 至 2026-12-06，整理日期为 2026-12-07。
E13 实跑工具链：687a4f7d387c7e1b9ff26bf253715d581c15c1f1；三项目补测：a25cbbbef715f47420af26e0d137d376aba029d1。总任务 #79，本次补测 [PR #90](https://github.com/liyuhan7/devops-build-toolchain-05/pull/90)。

## 交换清单

| 项目 | A 提供 | B 提供（仅作配对输入） |
| --- | --- | --- |
| 仓库 URL | https://github.com/liyuhan7/devops-build-toolchain-05 | 同一课程仓库中的 B 项目副本 |
| base 完整 SHA | 0769e815259ab2cae12a21be43256c05906215e0 | ce922d4bc4e899ec331777243625332f40cd0bb1 |
| target 完整 SHA | 563f9c5b797aff1174f726f029e67cd352400a24 | 791ee8bcb4876cc5f11e95798740f2e43af476c1 |
| 运行镜像 ID | sha256:ef3d45394532e3906f981f6782663acfce408bd623609d59bf409f617bf12452 | sha256:76a0e5b6117b699608c58d692bbe33e3fe1084ad6d8f523541a06dfb1dbdf94c |
| 来源与适配 | fzy；fixtures/e3/echecker/project，新增标记头文件依赖 | 课程双 C 源；fixtures/e13/b-project，新增 extra.h 依赖 |

## 已填测试矩阵

以下覆盖两个项目；测试方区分 A 端执行与 B 端协作结果引用。B 端不作为本包成员个人交付。

| 用例 | 测试方 | 输入/注入 | 预期 | 实际状态/错误码 | 证据目录 | Issue/PR | 结论 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| C1 正常链路 | 管泽昊产出；B 端独立消费 | A/B 两个项目当次请求 | 报告可追、修复后无 MISSING | 两次 produce 成功；B 独立 consume 成功、accepted=true | 管泽昊个人记录、A 云机 evidence；B 端引用见下方 | #79；#84；协作 #83 | A 端技术完成；跨端结果有来源 |
| C2 旧报告 | 管泽昊提供；B 端拒绝 | 不同合法 target 的报告 | 拒绝旧报告 | 两项目 STALE_REPORT，无修复产物 | A 端受控旧报告；B 端协作记录 | #79；#84；#83 | 拒绝符合预期，B 侧结果为引用 |
| C3 哈希变化 | 管泽昊提供原件；B 端注入 | 副本改字节、保留旧 SHA | 拒绝篡改 | 两项目 ARTIFACT_HASH_MISMATCH | A 原报告及哈希；B 端协作记录 | #79；#84；#83 | 拒绝符合预期，B 侧结果为引用 |
| C4 超时 | 管泽昊 | 两项目 build_timeout=1 | 超时失败、收尾后正常任务成功 | 两项目 TIMED_OUT，恢复 SUCCEEDED，无相关残留 | A 云机 c4-c7-supplement-20261206-070706 | #79；#84 | A 端已完成 |
| C5 错误补丁回滚 | B 端执行；A 端提供原报告 | 不可接受补丁 | 拒绝且不改原仓库 | accepted=false、rollback=true、source_unchanged=true | B 端协作记录，原输入版本见 A 端记录 | #79；协作 #83 | 外部协作结果，不冒充 A 端执行 |
| C6 假 Key | 孙鲲华前置；管泽昊运行扫描 | 隔离假值及清理复扫 | 命中 1、清理 0 | A 端源码/历史/实际镜像与运行日志扫描通过 | 输入包、A 端扫描日志；补测镜像与运行扫描另附 | #79；#84；补测 #90 | A 端材料齐 |
| C7 失败隔离 | 管泽昊 | 错误 base 后执行正常请求 | 失败不污染新任务 | 失败 FAILED、无阶段产物；新任务 SUCCEEDED，Job/Trace 不同 | A 云机同轮 c7-bad-base、c7-normal 及 paired-case-audit | #79；#84 | A 端已完成 |
| C8 幂等冲突 | A 提供服务；B 实际客户端 | 同键同输入、同键异输入、下载 | 复用 Job、409、下载 SHA 一致 | 两项目客户端退出 0，HTTP 409，五阶段成功 | A 云机 c8-cross-machine-supplement；B 客户端记录为协作引用 | #79；#84；协作 #83 | 跨机技术有记录，成员签收以原记录为准 |
| H1-jsmn | 李宇瀚委托 Codex | 教师课程适配副本 | 五阶段、补丁接受与证据一致 | SUCCEEDED / 0，accepted=true，剩余 MISSING=0 | 李宇瀚目录补测报告及 A 云机 H1-jsmn-integrated | #79；补测 #90 | 技术通过 |
| H2-inih | 李宇瀚委托 Codex | 教师课程适配副本 | 同上，RD 如实保留 | SUCCEEDED / 0，无剩余 MISSING，保留一条 REDUNDANT | 李宇瀚目录补测报告及 A 云机 H2-inih-integrated | #79；补测 #90 | 技术通过 |
| H3-tiny-aes | 李宇瀚委托 Codex | 教师课程适配副本 | 五阶段、补丁接受与证据一致 | SUCCEEDED / 0，accepted=true，剩余 MISSING=0 | 李宇瀚目录补测报告及 A 云机 H3-tiny-aes-integrated | #79；补测 #90 | 技术通过 |

## 证据与判定

A 云机原始证据归档内部路径相对于原 /root，详见根 README。每个用例的 Job/Trace、请求和 SHA 详见管泽昊原记录和机器索引；H1–H3 详见李宇瀚的补测报告与机器索引。原报告不改字节。
B 端协作结果引用固定候选内的[独立消费记录](https://github.com/liyuhan7/devops-build-toolchain-05/blob/a25cbbbef715f47420af26e0d137d376aba029d1/docs/students/241250049/e13-e14/交叉测试记录.md)，不在本 A 组包中复制 B 成员个人材料。

门禁结论：待最终审核。补测代码提交 `c64e34f10a5388c02763e344b83ab84e6fbd6d6c` 的 7 项远端检查均通过，其中 [E13 E14 Foundation](https://github.com/liyuhan7/devops-build-toolchain-05/actions/runs/47751581785) 通过；人工 Review 和课程最终门禁待完成；不因本汇总填完即宣布门禁通过。
本次发现的项目镜像缺 Git/strace、扫描误报已在补测提交中适配或修正，首跑失败、修正与回归证据保留；关联 #79，修复见 [PR #90](https://github.com/liyuhan7/devops-build-toolchain-05/pull/90)，不另编独立 Issue。
