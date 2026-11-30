# E11 个人实验决策

作者和实验操作者为管泽昊（241830149）。以下决策摘自 [PR #67](https://github.com/liyuhan7/devops-build-toolchain-05/pull/67) 的 E11 实验。

- 用 BuildChecker 的对象目标投影建立历史缓存。缓存依据预处理指令、配方、工具链和 CFLAGS，helper 新增包含时保守刷新两个对象。
- 以 C1 的独立全量结果核对目标实际图、声明图和 MD/RD，记录 `MISSING(helper.o, extra.h)` 及旧报告拒绝。
- 阶段封装保留报告类型、提交和产物摘要。UTF-8 字节数和 SHA256 按原始文件字节计算，变更后由消费方拒绝。

实际输入、结果和原始日志索引见 [个人报告](个人报告.md)。
