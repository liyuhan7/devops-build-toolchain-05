# EChecker 个人实验决策记录

- 姓名 / 学号：管泽昊 / 241830149；服务器最终实验日期 2026-11-18。
- 任务：Related to [Issue #47](https://github.com/liyuhan7/devops-build-toolchain-05/issues/47)。原 [PR #52](https://github.com/liyuhan7/devops-build-toolchain-05/pull/52) 已合并，本次 [PR #57](https://github.com/liyuhan7/devops-build-toolchain-05/pull/57) 修正其服务器执行材料。
- 运行版本：原始 `484dccd01c5a8d5cb4d63ab6187d80278a941900`，个人 `5568b2d33382a6ada903efd5b8daadeab468d028`；均为服务器干净工作区。
- 证据：`/root/241830149/build-toolchain/work/echecker/server-e8-e9-241830149-20261117`。

## 背景与约束

E8/E9 应在课程服务器个人克隆中执行。此前 Codex 误以 WSL 结果作为交付基础，虽然记录了环境差异，仍不满足指南的服务器要求。本次重新在 ecs-devops-05a 完成两轮标准构建、真实基线、提交变化、个人扩展和回归，原 WSL 材料仅保留为历史。

## 决策与替代方案

固定官方 Python 基础镜像 digest，不改全局镜像配置。服务器官方 Registry 请求超时后，将官方 manifest/config 与已有四个公共层逐一按摘要核对并恢复完整镜像；恢复后 ID、RootFS 与官方原件全等，没有使用任意镜像重打标签。默认软件包源经用户允许，最终使用标准 Dockerfile 的 APT/PyPI 默认值和哈希锁文件。官方软件源超时与缓存环境试跑单独保留，最终两轮的镜像、源码、日志不混写。

保留全局缓存键和保守刷新策略。指令及文件集合、配方、CFLAGS 或编译器改变时刷新两个对象；只改声明则复用实际图并重算发现。逐目标影响闭包优化超出个人实验边界，不为缓存命中率牺牲配置身份。

个人用例选择条件 include 和宏开关，补足已有 -O0→-O1 用例不改变实际边集的缺口。先写固定边集和发现预期，再对照同提交全量结果；正常用例覆盖宏启用与撤销，内存变异只证明错误复用能被检出，不把两个子场景失败当成独立变异证明。

## 代价与验证

全局配置变化使未受影响的 helper.o 也刷新，接受该保守代价；不依据单次 elapsed_s 声称性能收益。支持范围仍为两个翻译单元、根目录头文件、简单显式规则和三种 CFLAGS。

服务器标准两轮：BuildChecker 各 48 项，EChecker 14/16 项，编排各 5 项通过；个人轮次 103 项仓库回归、两项个人测试、真实条件编译扩展、契约和材料检查通过。五份历史 bundle 独立恢复，镜像内测试文件哈希 `93e8d59d6132f5af2d2111129eea5e39ecc8bff3bd8e33597f1b1f579a0f751e` 与提交一致。详情及失败边界见 [个人报告](个人报告.md)，人工审核状态不由 AI 检查代替。

## E10 include 移除验证

缓存沿用预处理指令、配方、工具链与 CFLAGS 的签名。移除 `extra.h` 引用触发保守刷新，独立预期仅消除该头文件的 MD，并保留 `config.h` 的 MD 和 `unused.h` 的 RD。公共六场景计时使用五次实测的中位数，范围为受控项目扫描。 [PR #67](https://github.com/liyuhan7/devops-build-toolchain-05/pull/67) · [个人报告](个人报告.md)
