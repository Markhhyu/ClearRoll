# R-05 · 50D 换印片时如何确认印相路径

**这轮补齐了观测位置，仍未测到换片的成片差。** 已在隔离的产品源码副本装入探针，能区分查表、融合光学和分离光学，追到色相节点与缓存来源。CPU 记录器跑过实际分支及参数绑定代码。设备分派、图像内容与视觉效果仍待独立验证。

2026-12-30。研究基线 [72e90897](https://github.com/Markhhyu/ClearRoll/tree/72e90897279d037336d9bf7467a78c40e38802fe)，产品锁定 [4f6d289d](https://github.com/Markhhyu/ClearRoll/tree/4f6d289ddb7475e8c2ad298069ee879ba3e2f8db)。对照[原分组](R05-PRINT.md#最小可推翻对照)和[重新开批条件](R05-REVIEW.md#印相研究何时接续)。与原产品 `1340567b` 比，本次插桩涉及的五份源码、`params.cpp`、`view_process.cpp`、三份材料、中性表、目录与 2383 查找表内容相同。原 PV1 [输出交叉对照](R05-CROSS.md)和半幅六格的范围不变。

## 怎样区分路径

[生成器](../../scripts/v5-quality/print_path.py)沿用 [cross_probe](../../scripts/v5-quality/cross_probe.py) 的定位及隔离检查，单独生成 PV2 探针。限定 50D、full、sRGB、16 位、无图层和光学笔画，排除反差蒙版、放大机模糊、印片颗粒、密度曲线形变及黑白校正。只允许 TH-KG3、custom 滤色头、零偏移、零预闪和印相曝光 1。一个冷进程只跑同一条件的两次请求。

| 条件 | 局部处理 | 需要看到的分派 |
| --- | --- | --- |
| A · 2383 | 保留原表 | 查表，扫描。核上传的 65³ 表和实绑槽 9 |
| F · 2383 | 保留表和原初始化，仅在印相分支跳表 | 融合曝光显影，扫描 |
| S · 2383 | 沿用 F，仅在该分支停用融合 | 放大机光谱、曝光、印片曲线、扫描 |
| D · 2393 | 仅在本次常量刷新把滤色包替为 2383，跳过色相节点 | 融合曝光显影，扫描 |
| E · 2393 | 采用自己的滤色包，跳过色相节点 | 同 D |
| H · 2393 | 保留原生色相路径 | 同 E 后实际执行负片色相修正。无法初始化或漏执行就停 |

1. **滤色和光源。** [最终参数加载](https://github.com/Markhhyu/ClearRoll/blob/4f6d289ddb7475e8c2ad298069ee879ba3e2f8db/engine/src/core/params.cpp#L1149-L1166)后，在[每次刷新](https://github.com/Markhhyu/ClearRoll/blob/4f6d289ddb7475e8c2ad298069ee879ba3e2f8db/engine/src/pipeline/pipeline.cpp#L2705-L2732)把目标常量对象与[合成后的 C/M/Y](https://github.com/Markhhyu/ClearRoll/blob/4f6d289ddb7475e8c2ad298069ee879ba3e2f8db/engine/src/core/printing.cpp#L108-L121)配对。先核 `native_cc`，再记录实际送入滤色头的 `cc`。D 只改本次局部数组。记录滤后光谱 `light`（81 个 FP64）和光谱乘感光度 `ixs`（按上传口转换的 243 个 FP32）的 FNV-1a64 小端字节指纹。后者可随材料改变。光学核另核实际绑定的 `print_ixs_` 和曲线。记录的 `gain/offset/exposure` 是本次光学常量。A 静置时[查表修正保持单位增益和零偏置](https://github.com/Markhhyu/ClearRoll/blob/4f6d289ddb7475e8c2ad298069ee879ba3e2f8db/engine/src/pipeline/pipeline.cpp#L4204-L4208)，不能据同次刷新推断用了光学曝光。
2. **实际分派。** [构建时](https://github.com/Markhhyu/ClearRoll/blob/4f6d289ddb7475e8c2ad298069ee879ba3e2f8db/engine/src/pipeline/pipeline.cpp#L697-L737)的 `hue_ready` 只说明可用。在[印相到扫描后色相](https://github.com/Markhhyu/ClearRoll/blob/4f6d289ddb7475e8c2ad298069ee879ba3e2f8db/engine/src/pipeline/pipeline.cpp#L4016-L4088)之间，逐一从 [vkCmdDispatch 之后](https://github.com/Markhhyu/ClearRoll/blob/4f6d289ddb7475e8c2ad298069ee879ba3e2f8db/engine/src/gpu/vulkan_gpu.cpp#L1062-L1202)记录内核及最终着色器变体。核前一输出到后一输入的缓冲、扫描光谱、负片原输入和色相表绑定。只有真正录入色相命令才记 `hue=1`。表指纹 `18961f7e6acb3522` 来自展开后 FP32 数据。指纹仅供交叉检查，仍须独立核材料、设备和实际载入文件。
3. **来源。** 在[负片缓存](https://github.com/Markhhyu/ClearRoll/blob/4f6d289ddb7475e8c2ad298069ee879ba3e2f8db/engine/src/pipeline/engine.cpp#L1718-L1774)和[印相缓存](https://github.com/Markhhyu/ClearRoll/blob/4f6d289ddb7475e8c2ad298069ee879ba3e2f8db/engine/src/pipeline/engine.cpp#L2455-L2547)分别取证。新负片写回和恢复档位都撤销旧来源。保留现有屏障和 flush，仅在最终处理成功且回执写入后记下来源。首请求拒收热缓存。第二次命中只能继承同会话、同档位、同缓冲的首次记录，`cached=1, origin=1`，此时内核和 `negative_cached` 描述首次计算。重新印相则 `cached=0, origin=2`，重新刷新常量并核分派。若复用负片还要核上次负片来源和缓冲。

## 离线结果和复验

A 本轮上限 120 分钟含复验，首版约 11 分钟，零用户图片、零宿主、零 GPU。只生成隔离副本、CPU 合成记录和临时可执行文件。实际安装并反校五份源码与一个新增头文件。故意改变最后一份 `printing.cpp`，写入前拒绝且副本逐字节未变。`engine.cpp`、`pipeline.cpp`、`printing.cpp` 通过 C++20 语法检查。Vulkan 只用产品 `gpu.hpp` 验证回调签名，未构建含生成布局及 SDK 的完整后端。

在研究树根目录，用已有产品 Git 对象、Python 3.11+ 和支持 C++20 的 g++。预备一个本地绝对路径的无 Git 独立源码副本 `$copy`，从指定产品提交完整导出，保留 Git 原始 LF。须包含 `engine/src/pipeline/view_process.cpp`，共用隔离检查会核对它是否为独立文件，探针不修改它。指定同一私有实验区内尚不存在的 `$replay`。各命令按本地实验门禁串行执行。

~~~powershell
python -B scripts/v5-quality/print_path.py $copy
python -B scripts/v5-quality/print_path.py --verify $copy
python -B scripts/v5-quality/test_print_path.py -v
python -B scripts/v5-quality/test_print_path.py --cpu $replay
~~~

在副本的 `engine` 目录复验三份翻译单元。写入异常时弃用副本，不在同一目录续补。

~~~powershell
g++ -std=c++20 -fsyntax-only -DSPK_VULKAN_BACKEND -Iinclude -Isrc -Isrc/pipeline -Isrc/core -Isrc/gpu src/pipeline/engine.cpp src/pipeline/pipeline.cpp src/core/printing.cpp
~~~

[测试](../../scripts/v5-quality/test_print_path.py)的四项源码检查通过。`--cpu` 从插桩后源码提取印相分支、九个真实节点或辅助函数、参数槽顺序、色头计算片段和节点屏障。用合成缓冲及记录器代替设备，默认光谱、增益、表指纹和色相可用性是测试输入，不提供设备、像素或真实材料结果。

- 8 对通过。六种条件各一次首算和命中，另测非图像表绑定与复用负片重新印相。E、H 同为色相已就绪，仅 H 观察到一次色相命令。
- 25 个错配拒绝。包括同名错表、错误绑定、错着色器、扫描断链、色相不可用或漏分派、未刷新、非有限数、全局开关、冒充新算、跨会话、换负片及地址复用。第二次失败只保留第一条，整对不可验收。
- 如将来获准安装后运行，`R05_PATH_ARM` 只取上表单字母，`R05_PATH_RECEIPT` 指向独占、未创建的本地 JSONL。每个条件新进程、清空继承开关。`SPK_V2_REFERENCE_OPTICAL` 即使为 `0`、全局禁融合、全局色相覆盖都拒收。记录格式中三通道数组为各 FP64 的十六进制位模式，`kernels`、`variants` 为逗号分隔的实际顺序。

### A-01 · 错绑了另一个有效缓冲怎么办

独立复核在[首版](https://github.com/Markhhyu/ClearRoll/commit/a32637f4fd58eff7ed6a8e08a1f72feed6b43759)找出七处漏检。保留内核名、参数数量及其他输入，只把一个缓冲换成另一个非空缓冲。S 的曲线逆步长槽 2、曝光槽 1，F 的曲线逆步长槽 6、曝光参数槽 4，D 的染料密度槽 1，E 的扫描片基槽 2，H 的色相参数槽 3 均复现了错误放行，每次都留下两条完整回执。

返修在节点分配或上传成功后、分派前从管线持有的资源、当前局部参数和输出句柄建立各槽预期。放大机与扫描共用光谱核，按当前步骤分别核绑定。Vulkan 回调对照实际 `gpu::Arg`，逐槽核缓冲身份、内联参数地址和长度。缺失分派或存在未消费的预期也拒收。临时曝光和色相参数只在本次同步调用期间核对，地址不写入回执。此处不能证明参数内容、上传后的字节或设备最终读到的值。

同样七处返修后均在第一条回执前失败。另对六路所有分派穷举 102 个缓冲槽和 18 个内联槽的非空错绑，120 次均拒收，包含这七处。原有 8 对正例与 25 个反例结果保持，包含第二次失败时保留的首条记录在内，共 14 份 JSONL 逐字节未变。重新安装和反校、四项源码检查、三份翻译单元及 GPU 回调签名语法检查通过。返修约 3 分钟，计入原预算，[原复核者复验通过](R05-PRINT-AB.md#review)。独立另测两代各 168 项错误与 19 对有效回放。

## 独立复核和真机限制

独立复核者已在另一份副本复验源码锁、局部干预、错误绑定和失败后回执，见[本轮复核](R05-PRINT-AB.md#review)。后续上机时另核批次、构建、资源、帧和出口一致，独立比较光源、负片逐字节、印相 CMY、扫描及最终码值。缓冲身份不能证明两臂的像素相同。A 与 F 最多解释整段印相算法，F 与 D 要先固定有效滤色和光源，D 与 E 只恢复滤色，E 与 H 才检查色相。A 与 H、F 与 E 均保留联动解释。缺任一证据就停在未决阶段。

本轮不触发 [P-29 跟随规则](REVISION-5.md#quality)或默认值变更，不评估真实图像、物理还原或笔画。若跨臂对照仍能改变产品决定，再按原计划另核输入、设备准入、独立冷算、切回恢复和预算。
