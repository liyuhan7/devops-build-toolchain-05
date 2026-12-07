# E13 教师发放的三个项目

`e13-upstream-student.zip` 原样取自最新版《DevOps_E13_E14_学生材料》的 `实验包/`，SHA256 为 `d9818c5f34d6ff5b6016222dabd7f56daca09ceaa5f525be214e146e3d485435`。这是课程要求保留的受控测试输入；ZIP 内包含各项目的原始上游文件、许可证、课程适配 Git 仓库和候选 Dockerfile，不包含教师判定清单。

| 编号 | 上游 | 固定上游提交 |
| --- | --- | --- |
| H1-jsmn | https://github.com/zserge/jsmn | `25647e692c7906b96ffd2b05ca54c097948e879c` |
| H2-inih | https://github.com/benhoyt/inih | `611ab51f8dd7ec583543815b0de693495045fbf8` |
| H3-tiny-aes | https://github.com/kokke/tiny-AES-c | `23856752fbd139da0b8ca6e471a13d5bcc99a08d` |

运行对象是每项的 `repo/` 课程适配副本，不能把上表上游 SHA 当成课程 C0/C1。`scripts.e13.prepare_upstream` 读取包内 Git 历史，保持项目和原候选不变，另外生成安装 `git strace` 的 `candidate.integration.Dockerfile`。本仓库在项目镜像里运行检测和修复；教师原候选只安装 `build-essential`，可构建程序但不足以执行本仓库的五阶段链路。原始与适配候选的 SHA256 记录在生成的 `dataset.json`。

在 Linux 仓库根目录执行：

```bash
python3 -m scripts.e13.prepare_upstream --out work/e13-upstream/input-01
python3 -m scripts.e12.lab run \
  --request work/e13-upstream/input-01/e13-upstream-student/H1-jsmn/request-e12.json \
  --out work/e13-upstream/H1-jsmn-01
```

H2、H3 分别换用自己的请求和新输出目录。三项补测、填写格式与打包要求见[补测与提交指南](../../docs/guides/E13三项目补测与提交.md)。每项结论依据本组实际运行，不能从教师预跑结果或本说明推定通过。
