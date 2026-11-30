# 241840198 个人实验复现

本目录保存 E12–E14 联调和验收脚本。运行结果、课程包 SHA256、测试输入提交和归档校验值见 [个人报告](../../../docs/students/241840198/e10-e14/个人报告.md) 和 [验收摘要](../../../docs/students/241840198/e10-e14/验收摘要.json)。

## E10 与 E11-A

在课程仓库根目录使用 Linux、Docker 与仓库现有 EChecker 入口。每次复跑都应使用新的输出目录。

```bash
python3 scripts/echecker/lab.py build --image buildchecker-lab:241840198-review --out work/echecker/review/build
python3 scripts/echecker/lab.py test --image buildchecker-lab:241840198-review --out work/echecker/review/tests
python3 scripts/echecker/lab.py e10 --image buildchecker-lab:241840198-review --out work/echecker/review/e10
python3 scripts/echecker/lab.py e11 --image buildchecker-lab:241840198-review --out work/echecker/review/e11
```

两个个人用例随 `test` 运行。E10 核对辅助模块的两条间接头文件依赖及五轮增量、全量对照。E11-A 核对只变更声明时复用两张对象图，并验证过期报告拒绝。

## E12–E14

在独立目录导入报告固定的 E11–E12、E13–E14 课程包。E11–E12 提供 `run_e11e12.py`、`labs/e8e10/` 与 `labs/e11e12/`。E13–E14 的编排文件放在 `labs/e13e14/`。构建镜像和准备固定样例按这两份课程包的公用准备手册执行。

将以下个人文件用于复跑：

| 文件 | 用法 |
| --- | --- |
| `fixed-report-sha256.patch` | 对固定版本课程包执行 `git apply --check` 和 `git apply`。B 轨在消费带有 `fixed_report_sha256` 的请求时先检查原始字节。 |
| `candidate-mirror.Dockerfile` | 复制到 `data/integration-sample/candidate-mirror.Dockerfile`。构建仍使用课程指定的基础镜像，包安装使用清华镜像源。 |
| `prepare_personal_project.py` | 从课程包根目录运行，参数是归档中的 `course/work/echecker/241840198-personal/e10-verified/sample-history.bundle`。生成 `data/personal-a/` 和运行请求。 |
| `run_e13_cases.py` | 先以 `data/personal-a/e11-a.json` 运行 `run_e11e12.py run`，结果放入 `work/e13-personal-a-report`，再在该课程包目录执行 C1–C7。 |
| `verify_integration.py` | `verify <结果目录>` 核对成功任务的阶段、Git 提交、报告和补丁摘要。启动课程 API 后，`api <端口> <请求文件> <新输出目录>` 核对 C8 与下载返回的 SHA256。 |

E14 用课程 Compose 启动四个服务，把 `data/personal-a/e12.json` 交给课程的 `labs/e13e14/orchestrate.py`。结果目录可继续交给 `verify_integration.py verify` 检查。个人提交用到的实际请求、构建证据、Git bundle、服务日志和失败记录在课程服务器的证据归档中。
