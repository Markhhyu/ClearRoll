# 材料切换与进程缓存的独立回放

[结论与测量值](../../../../../docs/imaging-next/WHITE-CACHE.md) · [整表登记](PLAN.md) · [色相登记](HUE.md) · [宿主登记](HOST.md)

本目录是研究输入生成器、独立的 CPU 探针、协议约束与离线检查器。**检查器成功退出只表示记录可判断，旧实现的错误看 `business` 和 `issues`。** 三个入口独立记结果。全部使用合成条件，不能将产物放入应用、原片目录、已安装包或常规配置。不要向这些脚本传入用户素材或未校验的外部记录。

## 快速复核

从仓库根用研究工具链的 Python 与 NumPy 运行下列命令。只执行合成的正反例，不启动宿主、驱动、桌面程序或编译器。工具链隔离、构建和资源限制见[验证协议](../../../../../docs/imaging-next/VALIDATION.md)。

```powershell
python -B -m unittest discover -s engine/tests/imaging_next/controls/material_cache
```

复核已采集的记录时，把本目录作为脚本或模块搜索起点。在本目录外新建私有结果目录，第二套读取器只用 Python 标准库。每个 JSON 目标应为新的文件。下面的相对名称仅表示已整理的输入目录和新输出。

```text
python -B -S cache_read_a.py TABLES TABLE-REPORT.json
python -B -S hue_read_a.py HUES TABLES HUE-REPORT.json
python -B -S frame_read_a.py FRAMES FRAME-REPORT.json
```

另一套读取器的接口如下。把三份输出逐项与上述检查器对齐，不能只看退出状态。

```python
from pathlib import Path
import cache_check, hue_check, frame_check

table = cache_check.check(Path("TABLES"))
hue = hue_check.check(Path("HUES"), Path("TABLES"))
frames = frame_check.summary(Path("FRAMES"))
```

- 整表按 `(sequence,index)` 对齐。首步 `current` 对应 `cold`，其余正确复用或重建按实际命中数核；`shared` 表示两份表相同且命中，`stale_hit` 必须另列。核冷表和每步的位差计数、首差、峰位置和统计。
- 色相与帧按同名键对齐。首次与峰值下标从零开始，峰值并列取最早，完全相同的两个下标均为 null。变化计数包含位型差异。均值和 P95 纳入零差，分位数在相邻排序值之间线性插值。所有数字须有限。汇总的绝对容差按各登记执行，逐位比较不使用容差。
- 第二套读取器独立解释数值记录，不能证明原始冷表正确、设备身份、实际命中位置或捕获程序无误。运行身份、完整协议和文件收据由采集方另核。私有机器守护、原始记录、可执行体和材料副本不入库，单靠此目录无法还原已采集的物理运行。

## 重新构造 CPU 实验

1. 使用登记的研究线和一致的优化构建。输入是构建的完整资源目录，含配置、常量、滤色表及冲印目录。在隔离目录内读 `profiles/kodak_vision3_50d.json` 的原始字节，调用 `cache_fixture.write_new(new_dir, raw)`。六个子目录只包含测试用配置及 A/B 两个刻意遮盖内置名的控制；禁止注册这些目录。用 `profile_extract.extract` 读取仓库的[配置检查实现](../../../../../desktop/src-tauri/src/packs/pack_validate.rs)，只在私有目录编译返回的临时 Rust 入口（2024 版，原锁定 serde_json）。参数顺序为包内相对文件名和临时文件，检查其输出的具体内容。名称负例指向 A 但声明 `files/cache_other.json`，另外两个负例按 `files/cache_trial.json` 检查。
2. 将 [cache_probe.cpp](cache_probe.cpp) 与 [hue_probe.cpp](hue_probe.cpp) 各自独立编译。同一 C++20 工具链、优化与浮点设置，包含 `engine/src/core`、`engine/src`、`engine/include` 及构建生成目录，链接原生 `spektralab_core`。研究机采用 GNU C++20，O3，NDEBUG，SSE4.2，静态链接。先核构建资源、归档成员及链接图。不得更改原生库、原配置或产品开关。试验进程不继承会改变渲染路径的调试开关。
3. 用外层监督器逐个运行，以下每个序列单独创建空工作目录和新进程，两个目录参数用已核绝对路径。任一非预期退出、输出、超时、输入字节漂移或不合规读回即停。先运行整表，依 `cache_check.sequences()` 顺序，参数为资源、测试配置根、两位开关和序列。工作目录为 `TABLES/<开关>-<序列>`，逐步写出同序号的 JSON 标识和小端二进制。各行 223179 个双精度数，布局见 [WIDTHS](cache_check.py)，顺序为感光、窗口权重、矩阵、目标表、命中或重建表、色块及三种 CMY。每个进程结束调用 `Result.add`，最后 `report`。
4. 色相参数为资源、测试配置根、序列，顺序见 `hue_check.SERIES`。在 `HUES/<序列>` 写每步 178150 个小端双精度数，布局见 [hue_check.py](hue_check.py)。用 `Checker(anchors(Path("TABLES")))` 的 `add` 逐进程校验，最后 `finish`。前一项表和矩阵作绝对锚点，所有新进程控制与同进程恢复逐位比较。

## 重新构造宿主实验

- 严格执行 [HOST.md](HOST.md) 的顺序、健康监测和停批条件。在隔离目录用 `cache_fixture.make` 生成六个干净的子目录，各只写出对应片名的一份 JSON，不带内置名控制。脚本 [cache_marker.intervention](cache_marker.py) 仅返回临时 W 源字节。用登记版本的干净 LF 源，禁止覆写工作树文件。重做一份无改动重链接和一份 W，核所有归档成员及链接目标，W 与 R 共用原资源。不得将干预版作为产品替换。
- 每个进程用新会话、空目录、独立设置和文件输出，禁用跨进程 Vulkan 管线缓存。先 `hello` 核能力、设备、Vulkan 后端、版本及资源；再用 [frame_wire.py](frame_wire.py) 的 `make_png()` 和 `PARAMS` 打开合成图，PV2，显式指定 `decode.input_color_space_override=linear-prophoto`。检查 `get_params`、初始输入和全分辨率。每步发送 `set_params`，两项片名来自 `step_delta`，`profile_roots` 只列当步目录，保持同一会话。每步在 `set_params`、`get_params` 之后且三项渲染之前，用 `hello` 核累计计数。不得把该计数直接当整表命中数。
- 每步按 `params_for` 依次请求线性、查看、导出，世代从 1 连增。检查缓存标志依次为 false、false、true。完整查看和 TIFF 后各核一次 `progress`，须完成、无内存危急、进度标识非空。自动测光关闭且两项曝光值为数值零时用 `check_idle_exposure` 查回执。每步末尾再次核完整参数。独立 A 另做空根同名负例和参数复查。最后关闭会话，核完整输入输出流、返回码、驱动和资源排空。发包前后复核配置、宿主和着色器身份。
- 抓取线性出口原始 RGB，完整查看须先验证不透明 alpha 后去掉该通道；TIFF 经[基线解包](../../baseline/composition.py)核尺寸及 ICC 结构，另由调用方核其返回的 ICC 摘要与对应构建资源 `io/sRGB.icc` 相同，再使用 RGB。结果目录 `FRAMES/<R、M 或 W>/<序列>`，每步 `0.linear`、`0.view`、`0.tiff` 等，均为**去头的原始 RGB 分量**，行主序、128×96，依次小端 FP32、u16、u16。最后一类不是 TIFF 容器。每个进程完成后用 `Frames.read` 核查才可进入下一个。线性与输出码值分别计算，不作相互转换。除了两套读取器的 45 组统计，另核两个结果。相同序列、序号和出口的 M 与 R 数据逐字节对照（66 对）。同组同序列同序号的完整查看与 TIFF 的解包数据逐字节对照（66 对）。两者用于本批描述，不代替各自的冷图判据。
