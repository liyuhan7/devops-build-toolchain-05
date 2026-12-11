# Level 3 通用性验收报告：`madler/zlib`

- **验收目标**：验证平台在**不修改工具链核心算法代码**、**不篡改上游源码**的前提下，仅通过统一项目配置 `ProjectSpecV1` 对未专门适配的真实开源 C/GNU Make 项目执行端到端五阶段分析。
- **验收时间**：2026-12-11
- **上游仓库**：`https://github.com/madler/zlib.git`（zlib License）
- **固定提交对**：
  - `C0 (base_commit)`：`5be708b7cc8799c8b401e0864b66e5456fecc3ff`（`Report compiled-in Adler-32 and CRC-32 acceleration in flags.`）
  - `C1 (target_commit)`：`358aaf67b33c3f87cbf03e6bd988507f896e05f6`（`Avoid conversion warnings in the braided CRC-32 code.`，仅修改 `crc32.c`）
- **配置文件**：[level3_zlib.yaml](../../fixtures/platform/level3_zlib.yaml) / [level3_zlib.Dockerfile](../../fixtures/platform/level3_zlib.Dockerfile)
- **复现命令**：
  ```bash
  python scripts/platform/smoke.py --config fixtures/platform/level3_zlib.yaml --full-pipeline
  # 若本地已有克隆副本以规避网络波动，可附加 --local-repo <zlib本地路径>
  ```

## 实测五阶段结果（Trace `trace-19ecae534009418c` / Job `job-da44a70720684378`）

| 阶段 | 状态 | 实测结果摘要 |
|---|---|---|
| 1. `repository_prepare` | `SUCCEEDED` | 只读同步并校验 C0→C1 祖先关系，精准识别唯一变更文件 `crc32.c`，发布 `SOURCE_MANIFEST` |
| 2. `draft` + Analyzer Overlay | `SUCCEEDED` | 构建仅含 `build-essential` 的 `project_image`（`sha256:be3750ed...`），在原始镜像内实跑 `./configure --static && make -j1 static && make teststatic` 通过；`AnalyzerOverlayBuilder` 检测到缺少 `git/strace/python3`，自动派生隔离的 `analyzer_image`（`sha256:483c01b2...`）并核验工具链指纹 |
| 3. `buildchecker_c0` | `SUCCEEDED` | 覆盖 19 个真实构建目标（`adler32.o`…`zutil.o`、`example`、`minigzip`），在官方上游代码中直接检出 **2 条真实 MISSING 与 2 条真实 REDUNDANT** |
| 4. `echecker_c1` | `SUCCEEDED` | 因基线存在归档过程未完全归属条目（`baseline.complete=false`），显式触发有界回退 `analysis_mode=full_fallback`（`fallback_reason=BASELINE_UNAVAILABLE`），独立 `shadow_full_check` 对照 **`shadow_consistent=true`**；5 元组 delta 判定 C0→C1 无新增缺陷（`introduced=0`, `resolved=0`, `unchanged=4`） |
| 5. `mdfixer_repair` | `SUCCEEDED` | 针对上游 `Makefile` 由 `./configure` 从 `Makefile.in` 生成且原提交中 `Makefile` 为占位脚本的事实，确定性修复引擎诚实拒绝猜测修改，返回 `REPAIR_REJECTED (AMBIGUOUS_DECLARATION)`，源码零污染 |
| 资源清理 | `all_cleaned=true` | 任务专属命名卷 `smoke-e2e_job-da44a70720684378_workspace` 已核验销毁，零残留容器 |

## 在官方上游 `zlib` 中实际检出的 4 条真实依赖缺陷

| 类别 | 目标文件 | 依赖文件 | 变更分类 (C0→C1) | 源码核实说明 |
|---|---|---|---|---|
| `MISSING` | `inftrees.o` | `inffixed.h` | `unchanged` | `Makefile.in` 的 `inftrees.o` 显式依赖行漏写了实际 `#include` 的 `inffixed.h` |
| `MISSING` | `inftrees.o` | `inflate.h` | `unchanged` | `Makefile.in` 的 `inftrees.o` 显式依赖行漏写了实际 `#include` 的 `inflate.h` |
| `REDUNDANT` | `infback.o` | `inffixed.h` | `unchanged` | 声明了未实际读取的头文件 |
| `REDUNDANT` | `inflate.o` | `inffixed.h` | `unchanged` | 声明了未实际读取的头文件 |

## 实测中暴露并顺带根治的 2 项平台底层问题

1. **大构建日志管道死锁**（`apps/toolchain-platform/src/toolchain_platform/execution/docker.py`）：`run_container`/`build_image` 原使用 `subprocess.PIPE` 配合 `poll()` 轮询，在 `AnalyzerOverlay` 安装 `apt` 产生大日志时撑爆管道缓冲区；已改为 `tempfile.TemporaryFile` 落盘承接输出彻底根治。
2. **BuildKit 本地 `FROM` 引用规范**（`apps/toolchain-platform/src/toolchain_platform/execution/analyzer_image.py`）：BuildKit 不接受本地 `sha256:<id>` 作为 `FROM` 引用；已改为使用同一镜像的本地 `project_image_tag` 派生，缓存键仍严格绑定不可变 `project_image_id`。
