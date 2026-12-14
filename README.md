<p align="center">
  <img src="./docs/assets/hero.svg" width="100%" alt="南京大学 DevOps 2026 05 组：四篇构建依赖论文复现与 DevOps 工程协作实践">
</p>

南京大学 2026 DevOps 课程 05 组项目仓库。本仓库围绕 C/C++ GNU Make 项目中隐蔽的**缺失依赖（MISSING）**与**冗余依赖（REDUNDANT）**问题，按课程演进路线（E2–E14）完整复现并串联了四篇论文的核心方法，并在全周期落地契约驱动、双轨 PR 审核、自动化 CI 质量门禁与跨容器交付等 DevOps 工程实践。

> **问题背景**：GNU Make 仅依据 `Makefile` 中的显式声明与文件时间戳决定增量构建更新哪些目标。当源文件实际读取的头文件未被声明（`MISSING`），修改头文件后普通 `make` 会静默沿用旧目标文件；当声明了当前配置未读取的文件（`REDUNDANT`），无关变更会触发多余重编译。一次全量构建成功，并不能证明增量构建正确。

---

## 一、四篇论文是如何拆解与复现的

项目对照四篇原始论文构建“环境构建 → 全量依赖检测 → 增量依赖分析 → 缺失依赖修复与复验”的端到端流水线。每项工具均包含课程阶段实现（服务对应阶段基线与回归门禁）以及 `generic/` 通用引擎子包（面向通用 C/C++ GNU Make 项目）：

<p align="center">
  <img src="./docs/assets/architecture.svg" width="100%" alt="四篇论文复现链路与 DevOps 工程协作全景图">
</p>

### 1. DRAFT（ICSE '26）—— 自动化构建环境生成与验证（B05 主责）

- **复现核心机制**：读取项目文档（至多 2 份预处理摘要）与目录树，提取构建日志末 50 行与 10 类错误关键词，执行 Error-driven 与 Context-driven 交替提示修复及历史候选去重，并在隔离容器内实跑项目 `build_command` 与 `test_command` 验收镜像。
- **实现与运行模式**：
  - 课程服务（[`services/draft/`](services/draft/)）支持离线候选重放（`replay`），保证 CI 构建确定性与可复现；
  - 通用引擎（`services/draft/draft/generic/`）接入标准 OpenAI-compatible Chat Completions 接口（通过本地 `.env` 配置），采用**双镜像分层机制**：`project_image` 仅运行项目构建与测试，按需派生的 `analyzer_image` 叠加层补充 `git`、`strace`、`python3` 并核验安装前后编译器指纹。

### 2. BuildChecker（TSE '25）—— 基于真实文件访问的全量依赖检测（A05 主责）

- **复现核心机制**：通过 `strace -ff` 追踪真实构建子进程，过滤失败打开、目录元数据句柄（`O_DIRECTORY` / `O_PATH`）及项目外系统路径，提取每个目标的实际读取边；再通过 `make -pn` 解析声明依赖图，在目标粒度做集合差：
  - `实际读取 - Make 声明` = **`MISSING`**（缺失依赖）
  - `Make 声明 - 实际读取` = **`REDUNDANT`**（冗余依赖，严格限定为当前目标、配置与运行观察范围）
- **实现与扩展能力**：课程模块（[`services/buildchecker/`](services/buildchecker/)）覆盖 8 类构建/故障门禁与多轮个人回归；通用引擎（`services/buildchecker/buildchecker/generic/`）支持递归 `$(MAKE) -C` 多目录数据库合并、`-MMD/-MF` 辅助 `.d` 文件识别以及 `ar + ranlib` 等单目标多步合法写入。

### 3. EChecker（ISSTA '24）—— 基于基线与增量构建图的变更依赖分析（A05 主责）

- **复现核心机制**：以 BuildChecker 产出的 C0 全量结果为可信基线，结合 C0 → C1 的 Git 真实变更与增量构建（保留 C0 产物 `mtime`）生成增量构建图（IBGraph）。对预处理指令、头文件集合、配方、编译参数与编译器签名未变化的目标直接复用历史依赖边，仅刷新受影响目标，并按五元组 `(category, target, ecosystem, name, scope)` 输出 `introduced / resolved / unchanged` 变化。
- **实测证据与取舍**：
  - **一致性与加速实证**：A05 四名成员各自完成 6 场景 × 5 轮独立对比，公开矩阵 **30/30 全部一致**；在无变更、函数体修改与仅改依赖声明三类可复用场景中，单次依赖扫描中位耗时由全量约 `14.4 ms` 降至 `2.2–2.3 ms`（加速 **6.24×–6.50×**），需要刷新的场景约为 `1×`（详见 [`docs/students/`](docs/students/)）。
  - **显式有界回退**：通用引擎（`services/echecker/echecker/generic/`）在基线不完整或受影响比例超阈值时，显式标明 `analysis_mode=full_fallback` 及原因码（如 `BASELINE_UNAVAILABLE`），并通过 `shadow_full_check` 与 C1 全量结果独立对照。

### 4. MDFixer（ASE '25）—— 确定性缺失依赖修复与沙箱门禁复验（B05 主责）

- **复现核心机制**：解析 `Makefile` 源码跨度声明图，识别 Target、Pure Macro 与 Hybrid 三类显式声明风格；遇到共享宏时自动派生目标专用宏，避免牵连无关目标；仅针对新增缺失依赖生成确定性补丁，保留可能在其他编译宏分支有效的冗余依赖。
- **沙箱验证门禁**：在确定性静态规划之后执行 **6 步隔离容器沙箱门禁**（补丁无冲突应用 → 清理后全新构建 → 项目功能测试 → 空跑 `make` 确认无多余重建 → 触碰修复头文件验证普通 `make` 触发重编 → BuildChecker 全量复检缺失归零），任一步失败自动回滚。遇到隐式模式规则或 `./configure` 动态生成脚本时返回 `REPAIR_REJECTED` 并保持源码不变。

---

## 二、DevOps 课程是如何开展工程协作的

本仓库完整经历了 **E2 契约定义 → E3 真实基线 → E4 容器环境 → E5–E7 单元与 CI 门禁 → E8–E11 增量复现与集成 → E12 跨组联调 API → E13–E14 真实项目交叉与四容器验收** 全过程，核心协作实践可概括为四个环节：

### 1. 契约先行与 A/B 双轨分工（解决多人并行与跨组偏移）

- **方法**：E2 阶段先冻结跨工具公共契约（[`contracts/`](contracts/) 共 30 份 JSON，含 5 套 Draft 2020-12 Schema 与 10 份负例）及三份架构决策记录（[`docs/adr/`](docs/adr/)），以 `trace_id`（整链追踪）、`job_id`（单次执行）和产物 `SHA-256` 哈希解耦生产与消费双方。A05 主责公共契约、BuildChecker、EChecker 与 A 端产出，B05 主责 DRAFT、MDFixer 与 B 端独立消费。
- **证据**：固定真实开源基线 [`jhawthorn/fzy`](fixtures/e3/)（C0/C1/C2 历史快照与预期清单）；A05 四名成员（李宇瀚 `241250029`、孙鲲华 `241250109`、管泽昊 `241830149`、黄骢驰 `241840198`）按模块分工开发并在 `main` 留下 90 次作者提交与 37 个已合并 PR（全仓主线 172 次提交、71 个 PR 中 65 个已核验合并）。

### 2. 分支治理、代码审核与规范化追踪（解决冲突与无痕修改）

- **方法**：全仓遵守 [`AGENTS.md`](AGENTS.md) 协作规范，禁止在 `main` 上直接开发；所有任务按 Issue 拆分为独立主题分支，遵循 Conventional Commits，经 PR 交叉审核及自动门禁通过后合并，同步在 `AI_USAGE.md` 与验收索引中记录真实 SHA 与复现命令。
- **证据**：课程候选预发布 `v0.9-rc` 固定于 `a25cbbbe`；教师隐藏测试三项目（`H1-jsmn`、`H2-inih`、`H3-tiny-aes`，PR #90，63 项产物核验）已合入 `main`（`b58a601`，关联 8 项工作流全部通过）。

### 3. 分层测试、负例校验与 CI 故障拦截（证明门禁真实有效）

- **方法**：在 [`.github/workflows/`](.github/workflows/) 维护 9 条受版本控制的工作流，覆盖契约 Schema/语义/负例、E3 C0 基线、BuildChecker/EChecker/DRAFT/MDFixer 各服务门禁、E12 联调与 E13/E14 验收，并配备全仓密钥泄露扫描（[`scripts/secret_scan.py`](scripts/secret_scan.py)）。
- **证据**：
  - **主动故障拦截闭环（PR #45）**：依次经过基线通过（Run `42956160605`）→ 故意注入缺陷被 `e7-a-quality-gate` 精准红灯拦截（Run `42958312380`）→ 同 PR 撤销修复并恢复绿灯（Run `42961697891`）。
  - **安全与回归基线**：全仓 1229 个受控文件密钥扫描保持 **0 命中**；契约负例与平台/四引擎自动化回归全部通过。

### 4. 可重复构建与跨容器交付（解决环境漂移与交接复现）

- **方法**：使用固定基础镜像、锁定依赖哈希（`requirements-contracts.lock`）、E12 幂等异步 HTTP API（同键异输入返回 `409 IDEMPOTENCY_CONFLICT`）与 E14 四容器编排实现跨机交接；所有交接制品均校验内容长度与 `SHA-256`。
- **证据**：E12 Actions 运行 `46550327512` 产出的 37 份原始 fzy 制品逐字节核验哈希全部通过；E14 完成四角色部署、固定样例、A/B 真实项目与超时恢复验收（见 [`docs/reports/E13-E14/验收索引.md`](docs/reports/E13-E14/验收索引.md)）。

---

## 三、真实项目验证与统一平台化整合

除按实验阶段拆分的服务与校验入口外，仓库在 [`apps/toolchain-platform/`](apps/toolchain-platform/) 与 [`web/`](web/) 提供统一控制平面与四页可视化工作台，基于 `ProjectSpecV1` 配置模型、只读 Git 镜像与 Docker 命名卷串联四项通用引擎，并通过三层真容器端到端验收：

| 验收层级 | 项目对象 | 验证方法 | 实测结论 |
|---|---|---|---|
| 受控回归与样例 | `multifile_calc` + 自动化套件 | `acceptance.py --levels 1,2` 与 `smoke.py --fixture --full-pipeline` | 平台 17 + DRAFT 31 + 通用引擎 8 + E13/E14 5 项回归全通过；多文件样例增量复用 2 目标、6/6 修复门禁通过 |
| 课程开源基线 | [`jhawthorn/fzy`](fixtures/e3/) | `smoke.py --fzy --full-pipeline` | 8 目标增量分析与独立全量一致，检出 `src/options.o` 新增缺失依赖，6/6 门禁 `ACCEPTED`（含上游 32 项测试通过），剩余缺失 0 |
| 未预适配官方开源项目 | [`madler/zlib`](docs/reports/level3_zlib_acceptance.md) | `smoke.py --config fixtures/platform/level3_zlib.yaml --full-pipeline` | 仅提供配置文件覆盖 19 目标，自动派生分析镜像并检出 2 条 `MISSING`（`inftrees.o` 漏声明 `inffixed.h`、`inflate.h`）与 2 条 `REDUNDANT`，`shadow_full_check` 一致；面对 `./configure` 动态生成规则返回 `REPAIR_REJECTED` |

可视化工作台提供**项目管理、任务执行（五阶段交互流水线与分步日志）、检测报告（增量复用条与 `strace` 实际读取 vs Make 声明左右差集对照）及修复详情（六步验证门禁卡片与补丁 Diff）**。

---

## 四、快速复现指南

### 1. 课程契约与基线校验（Python 3.12）

```bash
python -m pip install --require-hashes -r requirements-contracts.lock

python scripts/validate.py                  # 校验 30 份 JSON 契约、Schema 与本地 $ref
python -m unittest discover -s tests -v     # 运行契约语义与基线回归测试
python scripts/e3/check_baselines.py        # 校验 E3 C0/C1/C2 基线与文档链接
python scripts/secret_scan.py               # 全仓密钥泄露扫描
```

### 2. 一键启动统一平台与三层真容器验收（需本机 Docker Engine）

```bash
# 一键构建并启动控制平面与四页工作台（访问 http://127.0.0.1:8000）
cp .env.example .env          # 在线大模型可选；离线或已有 Dockerfile 模式可留空
docker compose up --build -d

# 自动化回归与三层真容器五阶段复现
python scripts/platform/acceptance.py --levels 1,2
python scripts/platform/smoke.py --fzy --full-pipeline
python scripts/platform/smoke.py --config fixtures/platform/level3_zlib.yaml --full-pipeline
```

> 网络波动时可在 `zlib` 命令后附加 `--local-repo <zlib本地路径>` 复用本地克隆；详细接口、双镜像设计与排障说明见 [平台架构与运维指南](docs/guides/平台架构与运维指南.md)。

---

## 五、适用范围与限制

- **构建系统与并发边界**：适用范围覆盖 Linux 平台串行 GNU Make（`-j1`）项目，支持递归 `$(MAKE) -C` 与 `-MMD/-MF` 辅助 `.d` 文件；不覆盖 CMake、Ninja、Autotools 模板层改写及高并发 `-jN` 归属。
- **确定性修复边界**：MDFixer 仅修改可唯一定位的显式 `Makefile` 规则；对隐式模式规则、后缀规则或由 `./configure` 动态生成的构建脚本返回 `REPAIR_REJECTED` 并保持工作区不变。
- **在线模型运行前提**：DRAFT 在线模型 `auto` 模式已通过标准接口实现与本地模拟服务验证，端到端验收默认采用 `existing_dockerfile` 或 `replay` 模式；启用公网在线迭代需在 `.env` 中配置可用接口密钥。

---

## 六、仓库结构与课程文档导航

| 目录 / 文件 | 用途与内容 |
|---|---|
| [`contracts/`](contracts/) | E2 跨工具公共 JSON Schema、正例与 [`negative/`](contracts/negative/) 负例 |
| [`services/draft/`](services/draft/) | DRAFT（ICSE '26）教学复现与 `generic/` 通用迭代引擎 |
| [`services/buildchecker/`](services/buildchecker/) | BuildChecker（TSE '25）教学复现与 `generic/` 全量检测引擎 |
| [`services/echecker/`](services/echecker/) | EChecker（ISSTA '24）教学复现与 `generic/` 增量分析引擎 |
| [`services/mdfixer/`](services/mdfixer/) | MDFixer（ASE '25）教学复现与 `generic/` 确定性修复及六步门禁引擎 |
| [`apps/toolchain-platform/`](apps/toolchain-platform/) · [`web/`](web/) | 统一控制平面（FastAPI + SQLite + Docker 命名卷）与四页过程可视化工作台 |
| [`fixtures/`](fixtures/) · [`evidence/`](evidence/) | E3 固定基线（`fzy` C0/C1/C2）、平台样例（`multifile_calc` / `level3_zlib`）与历史证据 |
| [`scripts/`](scripts/) · [`.github/workflows/`](.github/workflows/) | E2–E14 实验与校验脚本、三层验收脚本、密钥扫描及 9 条 CI 工作流 |
| [`docs/adr/`](docs/adr/) · [`docs/interfaces/`](docs/interfaces/) | E2/E3 架构决策记录（ADR-0001~0003）与四工具接口规范 |

<details>
<summary>展开查看 E2–E14 课程阶段指南与验收报告索引</summary>

- **协作规范与决策**：[`AGENTS.md`](AGENTS.md) · [`AI_USAGE.md`](AI_USAGE.md) · [E2 GitHub 协作手册](docs/guides/devops-build-toolchain-05_E2_GitHub协作手册.md) · [ADR-0001](docs/adr/0001-e2-interface-decisions.md) · [ADR-0002](docs/adr/0002-e3-baseline-decisions.md) · [ADR-0003](docs/adr/0003-contract-validation.md)
- **四论文实验指南**：[A 组论文复现实验](docs/guides/A组论文复现实验.md) · [A 组 EChecker 实验](docs/guides/A组EChecker实验.md) · [B 组 DRAFT 复现实验](docs/guides/B组DRAFT论文复现实验.md) · [B 组 MDFixer 实验](docs/guides/B组MDFixer实验.md)
- **集成与验收记录**：[E12 组间联调](docs/guides/E12组间联调.md) · [E10–E12 验收索引](docs/reports/E10-E12/验收索引.md) · [E13–E14 验收索引](docs/reports/E13-E14/验收索引.md) · [教师隐藏测试三项目验收](docs/reports/E13-E14/教师三项目补测.md) · [Level 3 `madler/zlib` 验收报告](docs/reports/level3_zlib_acceptance.md) · [平台架构与运维指南](docs/guides/平台架构与运维指南.md)

</details>
