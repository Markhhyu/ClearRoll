# CPU 主体光学修整复核

[固定版本、预判、停止条件](PLAN.md) · [新增保护组入口](subject_control.cpp)

## 复用测试目标

主控在两个空的隔离归档中，以 M 的编译开关、生成头、运行库和 C++20 建立 `spk_host_optical_dodge_burn`。R 的生产源码只替换 [PLAN](PLAN.md) 中锁定的一个文件。保留 M 的 `engine/src/pipeline/view.hpp` 等所有头。核对 Git blob、实际编译命令和链接对象。

复用 `engine/host/CMakeLists.txt` 中该目标的 local_adjust、subject_mask、segmentation_model、optical_dodge_burn、core/json 五个对象及 `spk_host_ai` 依赖。头搜索路径沿用 engine/host、engine/include、engine/src、engine/src/core、engine/third_party/onnxruntime/include 和该目标实际的生成头路径。逐项重链时替换测试入口对象，一个程序只带一个 main。不需要运行 clearroll-host、模型或 Vulkan。

| 入口 | 调用 | 判据 |
| --- | --- | --- |
| M 原测试 | `ctest --test-dir <build> -R "^spk_host_optical_dodge_burn$" --output-on-failure` | 实际执行一个测试，原六组均成功 |
| 原最小探针 | `subject_refinement` | 两行原始输出，M 仅大档右半幅失败退出 2，R 两档通过退出 0 |
| b850d5ee 增强测试 | `host_optical_enhanced` | M 仅空笔失败退出 1，R 七组通过退出 0 |
| 本目录保护组 | `subject_control <new_output_dir>` | 两组均退出 0，逐文件对照 |

后三个名字为链接产物示例。主控先跑 M，再跑 R，默认和单线程分别执行。保留 stdout、stderr、退出码和同项产物，逐项核对预期。不能用批处理忽略 M 的其他非零退出。驱动只接受一个新目录，父目录须已存在，使用隔离的本地 ASCII 路径。成功仅向 stdout 打印一行 `PASS subject_control width=256 height=128 states=4 rejected=4`。失败向 stderr 说明原因并返回 1。

## 网格复算

每次产生以下四个文件名前缀。每个前缀分别加 `.ev.f32` 和 `.mask.u8`。均无表头和行填充，按 y 行 x 列从零开始，宽 256、高 128。EV 是小端 IEEE FP32，行长 1024 字节，总计 131072 字节。蒙版是末层 U8，行长 256 字节，总计 32768 字节。共 8 个文件、655360 字节。相同文件在 M 与 R、不同线程下必须逐字节相等。不要只比摘要或变化点数。

| 前缀 | EV | 末层预览权重 |
| --- | --- | --- |
| plain | −S | S |
| refined | −max(S, A) × (1 − B) | max(S, A) × (1 − B) |
| undo | −S | S |
| separate | −S + 1.5 × FP32(A) | A |

复算以像素中心 X = x + 0.5、Y = y + 0.5 表示。令 f(t) 将 t 截到 [0,1] 后求 t²(3 − 2t)。S = f(0.5 + (X − 128)/16)。A 和 B 分别取左端坐标 p = 48 和 176。把 X 截到 [p,p+32] 得最近横坐标 q，距离 d = √((X − q)² + (Y − 64)²)，笔权重为 f((16 − d)/8)。两个笔段和主体过渡带互不相交。预览乘 255 后就近取整，半码向上。旧版修整在预览前先将权重写为 FP32，这批保护组仍需逐码相同。驱动对近场 EV 作绝对误差小于 1e−6 的解析检查，未触及点按原 EV 的 FP32 位比较，零值取正零。

同一真实数组经解析后，独立生成空缓存目标，与当前计划对照。覆盖 4 次成功更新、4 次已有网格命中、1 次准备后放弃、1 次缺蒙版失败、一次清除和一次重复移除。遗留 `localAdjustments` 主体层只检查解析、蒙版及不激活光学层。四个预设反例为末格远场单个浮点步长、左笔心错误方向、末格预览最低位、用原 EV 代替编辑后网格。均由同一逐点判别器拒绝。该驱动模拟已提交网格的保存，不触及真实设备、桌面历史或导出。
