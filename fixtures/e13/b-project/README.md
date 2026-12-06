# B 组 E13 C/Make 项目基线

源于课程 `fixtures/echecker` 双 C 文件教学样例。基线版本的 `main.o` 本地头文件依赖完整，程序输出 `1`。B 组目标版本增加 `--version` 输出 `B-CHECK-1`，由新增的 `extra.h` 提供标签；`main.o` 的 Make 声明故意未列出该头文件，供交叉检测和修复。

在 Linux 中运行 `sh test.sh` 验证构建、默认输出和版本行为。修复后将 `config.h` 改为 `#define VALUE 2`，普通 `make app` 应重编 `main.o`，默认输出变为 `2`。
