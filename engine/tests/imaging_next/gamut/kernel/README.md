# G1 离树核内观测

使用前先审[预注册](PLAN.md)。下列是研究门禁内的子命令。源码工具只处理冻结的合成记录，不修改产品或旧输入。设备由集成人独占调度和看护。离线自测无需设备。

```text
python -B -W error::RuntimeWarning -m unittest discover -s engine/tests/imaging_next/gamut/kernel -p test_g1_kernel.py -v
python -B g1_kernel.py preflight <baseC>
python -B g1_kernel.py prepare <new_shadow>
cmake -DG1_DIR=<shadow> -DGLSLANG=<glslangValidator> -P variants.cmake
```

自测从仓库根目录运行，其余命令使用本目录或绝对路径。`baseC` 是原 G/B 冷批 A 下的 C 子目录。只读取六份独立摘要已锁定的数值文件。影子源码目录须在树外且尚不存在。CMake 接受绝对路径，调用原布局生成器和同一编译器，将单核四种变体写在影子目录的 `spv`。不在产品资源上覆盖。

## 集成与批次

同一个 `g1_kernel.cpp` 用 C++20、`SPK_VULKAN_BACKEND=1`、`engine/src` 和原生成头与原版 `spektralab_engine` 链接。核对库无 `CLEARROLL_DEV_SHADER_RELOAD`。清除 `CLEARROLL_SHADER_RELOAD_DIR`，管线缓存 `SPEKTRAFILM_VULKAN_PIPELINE_CACHE=off`。两份独立资源目录均保留引擎启动校验着色器。A 用原 SPV，B 只替换该核的四种同名 SPV，锁定编译与资源摘要。集成人在 B 前独立登记同机变体预期。按现有布局，Vulkan 1.0 走 base，1.2 依次取设备上限可用的 push、compact、minimal。不能用 B 的结果代替独立判断。

```text
g1_kernel A <vulkan_A> <baseC> <new_A>
python -B g1_kernel.py check <baseC> <A>
g1_kernel B <vulkan_B> <baseC> <new_B>
python -B g1_kernel.py verify <baseC> <A> <B> --variant <expected>
```

每一臂均新进程，取得完整退出与健康回执。任何缺失、异常、未排空或错位均停止。只查 B 的标记可用 `inspect <baseC> <B>`，该命令不会验证两臂。A 变体由原始资源与环境推定。程序内 `trace.json` 的前三个身份字段供本机核对，外层须另核同设备、二进制、编译器、排空与监测。

## 记录格式

- 按小端 FP32 读取 `output.f32`，前 40,970 × 3 项为原始 RGB。尾部是 40,970 × 72 项及 256 × 72 项保护区。槽位顺序见 `g1_kernel.py` 的 `NAMES`。A 全部尾部、两臂保护区按 uint32 保持 0x7fc1a5a5。B 的每条记录按行优先，点号与变体均写成可精确表示的浮点整数。七参数中，两个输入缓冲事后向 GPU 读回，四组内联常量从实际分派参数取证，不声称回读了 push 常量寄存器。
- B 的 X/Y/Z 保持原公式乘 100 后的尺度，Xn/Yn/Zn 为已除 100 的逆响应。hrad 为弧度。Jp_before 和 d_before 分别在原变量覆盖前写入。branch 为 0、4、5，依次代表无逆色度、正弦和余弦支路。p45 只取本支路实际算得的 p4 或 p5。支路 0 的 p1 和 p45 均为缺省占位 0。
- `report, fields = verify(baseC, A, B, variant)` 接收三个目录路径和独立预定的变体名。报告给出五条登记边及另列 A→B 中心对各字段的左值、右值、右减左，字段数组保留所有点以便复核其他边。数字编码的分支、格号、索引和变体的差只表示标签变化。色相角差取有符号最短弧，无彩端点的色相差为 null。逆分母 `inverse_den_hypothesis` 始终是按实际支路操作数旁算，支路 0 记 NaN，并在 JSON 中记 null。读回中间量不替代因果验证。
