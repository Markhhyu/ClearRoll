# G/B · 合成输出工程对照

执行条件、扫描坐标和停止项见[冻结计划](PLAN.md)。Python 工具不启动宿主或设备进程，原生 CLI 由外部看护程序单独运行。生产源码及 shader 均不写入。未恢复历史输入位和空间，不能把本批当作历史异常复现。

## 复跑入口

从仓库根目录使用锁定的研究 Python 和 NumPy，在互斥门禁中运行。下列 `$src` 为 `engine/tests/imaging_next/controls/gamut`，各生成目录和两次进程的结果目录均须仓外、全新、独占。另存标准输出和进程回执，不能写进这些目录。

```powershell
& $py -B -W error::RuntimeWarning -m unittest discover -s $src -p test_gamut.py -v
& $py -B "$src/gamut.py" fixture $inputs
& $py -B "$src/gamut.py" shadow $include
```

`shadow` 只读取原 [view_process.cpp](../../../../src/pipeline/view_process.cpp)。文件字节、符号锚点或分派数变化即拒绝。产物 `gamut_view.inc` 与 [gamut_driver.cpp](gamut_driver.cpp) 构成一个 C++20 编译单元。使用同次构建的 `gpu_vulkan_view.cpp` 编译参数和链接库，保留 `SPK_VULKAN_BACKEND=1`，包含 `engine/src/core`、`engine/src/pipeline`、`engine/src`、`engine/include`、构建生成的头文件目录及本次影子文件目录。不替换原版目标文件。

以下命令描述外层看护顺序。由集成人核程序、资源和设备归属，逐个进程核退出、错误、排空与时限。首个失败即停。两个原生进程使用同一完整资源目录和同一份 `input.f32`。全程禁用任何自选产品开关或隐藏预热。实际设备运行需事先独立复核。

```powershell
& $driver $resources "$inputs/input.f32" $cold1
& $py -B "$src/gamut.py" check $inputs $cold1
& $driver $resources "$inputs/input.f32" $cold2
& $py -B "$src/gamut.py" verify $inputs $cold1 $cold2
```

## 原始记录与边界

独立复算的输入 SHA-256 为 `fb62d8e298603d54e677af6ea7cb839145264894bd86c0d59d406dbfe8b88044`。共 491,640 字节，40,970 个登记位置包含 40,962 种 FP32 RGB，40,960 个行内相邻对无坍缩。阈值及其相邻的两个 FP32 值会量化到同一码 2651，离线解析自测另核量化前的分段选择。

- X 是未改符号的 `view::render`。打开时内部输出 ProPhoto RGB、CCTF 编码开，输入线性 ProPhoto RGB、CCTF 解码关。视图目标 sRGB、`export_intent=false`、PV2 无胶片、无几何或局部处理。X 保留真实打开回复、视图参数、原版最终像素和释放回执。其变换与表由同引擎随后另查，X 内部的绑定和分派未直接观测。
- 打开前后的引擎能力逐项相同，仅排除会随打开变化的 `backend.session_cache`。三臂均要求 `engine_lost` 为 0，`memory.json` 无残留会话、待清缓冲或压力事件。M 和 C 另核实际分派设备的相同状态。相同打包输入逐分量必须给相同码值，至少一个对应分量同时具备压缩前后差异与实际码值变化。五个相同中心也逐一比较。
- M 和 C 各自独立取变换，重新建立 Vulkan 上下文，使用相同输入和同一套着色器。观测版只在原分派成功后记录核名、线程数与实际元数据，复制内联参数并持有缓冲至原 `process` 正常同步返回。逐节点核前后相同指针及输出不复用，再读回每个输入和输出。缓冲生命周期延长，不能作计时或内存对照。
- 每组 `transform.json`、`table.f32` 分别保存原 API JSON 和逐位 FP32 表。根目录 `anchor.f32` 由另建的原版颜色与 CAM16 设置计算，依次是 9、9、9、22、46080 个小端 FP32，分别为输入到目标矩阵、目标 RGB 到 XYZ、逆向矩阵、常量和 Cmax。它可检出缓存、传输与绑定之间的不一致，同源算法仍可能存在共同误差。
- `X/M/C` 的 `pixels.u16` 为紧密 RGBA16。M/C 另存 `trace.json`、`*_input.f32`、调色和矩阵的 FP32 输出、调色参数、转置矩阵、`pack.u16`。C 还需两份 CAM16 绑定矩阵、常量、实际绑定表和压缩结果。所有通道按行优先，小端。每格位置按冻结编号判定，互换值完全相同的中心不能靠内容辨认。各端均需与上一段同字节对齐。
- `check` 核单个冷批，`verify` 重核两批并比较固定记录。内存观测和会话编号不作固定字节。不同目录本身不证明进程独立，外层须核实际 PID 和设备。两批与 X/C 同步偏移且仍在编码旁算误差内、或组件同时被换成同一错误实现，均可能漏检。无录入的历史输入、跨设备证据或 G1 归因。合成中间层单测完全使用构造数据，不能代替原生结果。
