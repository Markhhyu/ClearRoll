# Windows 桌面画布对照

研究工具，独立于产品构建。只处理本工具生成的图，不传入用户库、用户设置或照片。先看 [三端登记](PLAN.md)、[传帧登记](BRIDGE.md) 和 [测量结果](../../docs/imaging-next/CANVAS-CROSSOVER.md)。测试时会创建 960×640 置顶窗口，保持显示模式。计时到 GPU 完成回执，检查帧仅保存测试程序自己渲染的合成图，不读取桌面。输出目录须空闲且事先不存在，每次从新的目录开始。

## 环境

工作站需要 Windows、可用的 Vulkan 显卡、WebView2、主屏可见桌面、NVIDIA 驱动及 nvidia-smi、Python 3.12+、NumPy、Pillow 和 psutil。构建需要 CMake、Ninja、Qt 6.8.3 MSVC 2022 x64 与 ShaderTools、Rust 1.100.1 及产品前端依赖。Qt 私有头用于查询实际设备及等待 GPU 空闲。WebView2 必须支持 ICoreWebView2_17 和 ICoreWebView2Environment12。Qt 管线缓存可能使用系统 Known Folder，变更环境变量不能保证清空该专用缓存。前端使用已安装的 React、React DOM 和 esbuild。Qt 的 SDK 目录包含 bin、plugins、qml。

以下在仓库根目录运行。遵守本地实验互斥，编译与桌面测量分开执行。CMD 或 PowerShell 中的路径按本机调整。构建与各自的 Cargo 目标目录均放在临时目录，禁止在产品桌面配置上运行。

```powershell
$src = 'scripts/desktop-compare'
$lab = '<专用绝对目录>'
$qt = '<Qt SDK>'
$installed = '<已安装的 4.1.0 目录>'
$product = '<相应脚本所在的产品工作树>'
cmake -S "$src/qt" -B "$lab/qt-build" -G Ninja -DCMAKE_BUILD_TYPE=Release "-DCMAKE_PREFIX_PATH=$qt"
cmake --build "$lab/qt-build" --parallel 2
cargo build --locked --release --manifest-path "$src/rust/Cargo.toml" --target-dir "$lab/rust"
node "$src/tauri/bundle.cjs" "$product/desktop/node_modules"
cargo build --locked --release --manifest-path "$src/tauri/Cargo.toml" --target-dir "$lab/tauri"
python -B "$src/fixture.py" "$lab/chart" $installed --matrix
```

把如下 JSON 写到本机临时目录的 config.json，所有值用实际绝对路径。只使用自己编译并审核过的本地程序。

```json
{
  "T": "<lab>/tauri/release/crbench-tauri.exe",
  "Q": "<lab>/qt-build/CRBench-qt.exe",
  "R": "<lab>/rust/release/crbench-rust.exe",
  "qt_sdk": "<Qt SDK>",
  "chart": "<lab>/chart"
}
```

## 执行和核查

```powershell
python -B "$src/test_summary.py"
cargo test --locked --release --manifest-path "$src/rust/Cargo.toml" --target-dir "$lab/rust"
python -B "$src/drive.py" "$lab/config.json" "$lab/pilot" --pilot all
python -B "$src/drive.py" "$lab/config.json" "$lab/crossover"
python -B "$src/summarize.py" "$lab/crossover/complete.json" "$lab/summary.json"
python -B "$src/drive.py" "$lab/config.json" "$lab/bridge-pilot" --bridge --pilot all
python -B "$src/drive.py" "$lab/config.json" "$lab/bridge" --bridge
python -B "$src/summarize.py" "$lab/bridge/complete.json" "$lab/bridge.json" --bridge
python -B "$src/samples.py" "$lab/crossover/complete.json" "$lab/bridge/complete.json" "$lab/samples.csv"
python -B "$src/fixture.py" "$lab/reverse" $installed --matrix --reverse
python -B "$src/fixture.py" "$lab/explicit" $installed --matrix --defaults false
python -B "$src/fixture.py" "$lab/product" $installed --matrix --defaults true
python -B "$src/view.py" "$lab/summary.json" "$lab/chart" "$lab/compare.html" "$lab/bridge.json" "$lab/product"
python -B "$src/installed.py" "$lab/ui-film" $product $installed --film-check
python -B "$src/installed.py" "$lab/installed" $product $installed
python -B "$src/raw_probe.py" "$lab/bayer" $installed
python -B "$src/workflow.py" "$lab/workflow"
```

首轮测量原型固定在提交 `947a2e36`，传帧复测用新增共享分支的同一可执行文件各跑 A、B。复现原始三端代码时从对应提交独立构建，使用现版统计器重算。当前版本保留所有模式。三端实验在试次目录以 `fence.flag` 选择完成回执，不运行历史可见性探针。配置变动、计数错误或任何超时均需保留失败目录，不能拼接。屏幕刷新率来自 Windows 主屏报告，测试环境限单 NVIDIA 独显传感器、Qt 和 Rust 的 Vulkan 离散设备、非回退 NVIDIA WebGPU。

`--film-check` 在专用输出目录中复制并扩展产品验证驱动，使用产品工作树已有 Playwright 依赖。核对驱动来源及插入点，参考版本为 `40974fa7`。开图、调参和样本统计均来自隔离的已安装桌面。每个材料组合按 −1、0、+1、0 顺序读回完整 sidecar 和 print 采样。比较四个宿主矩阵时按材料和 EV 对齐每幅完整输出的摘要。选择开图策略的 product_defaults 不属于可回读参数，单独用输出验证。

单独的安装版测试调用产品 live-verify 的 perf 套件，记录应用提交、20 次曝光编辑和进程资源，不与画布数据合并。核对实际二进制版本，脚本仓库提交号只指向脚本。测试桥仅限本机临时配置。完整登记需核对程序退出、设备、报告状态和实际样本数。

Bayer 测试使用 24 个均匀色阶，通道增益 1.28、1、0.8。长曝光各通道先限幅，最终调整 −2 EV，短曝光输入为四分之一。比较同解码模式下每个色阶中心的 sRGB16 通道中位数。1–15 格输入未饱和，16–19 格仅红通道饱和，20–24 格红绿饱和。仅观察特定合成条件下匹配程度，不能推断真实相机恢复、降噪或喜好。

工作流为独立最小数据模型。在新目录中实际建库、落盘、退出并重开。利用同卷硬链接保留模拟完成文件的身份。测试没有接入产品存储，不覆盖断电、外部进程恶意篡改、云盘、网络盘或跨卷语义。手改归属由夹具给定，未从旧照片推断。只在正常 Python 模式运行，禁用优化选项。

## D724 · 接入真实成像宿主

先读[测量登记](STREAM.md)及[实测评估](../../docs/imaging-next/HOST-CANVAS.md)。此模式使用本次 PR 的三个新构建，不能复用只支持固定图的上一版二进制。使用前述构建步骤、同一 Python 环境及已安装的 Windows 4.1.0 原生宿主。保留试次私有目录，读写的输入全部由脚本生成。预留至少 8 GiB。使用正常的 64 位 Python，禁用优化模式。

在前述配置中另补 `source`、`install`、`atomic` 三个绝对路径，分别对应下面的 input 目录、安装目录和本地编译的 stream_atomic.dll。只加载本次构建的本地库。使用 UTF-8 JSON，避免重用已存在的输出路径。控制器在宿主和画布间只派发编号，宿主直接写三个槽。只有完成且有完整末次传感器的报告才可用于统计。

```powershell
rustc --edition 2021 --crate-type cdylib -O "$src/stream_atomic.rs" -o "$lab/stream_atomic.dll"
python -B "$src/stream_source.py" "$lab/input"
python -B "$src/stream_host.py" "$lab/config.json" "$lab/preflight"
python -B "$src/stream_reference.py" "$lab/config.json" "$lab/ref"
python -B "$src/stream_run.py" "$lab/config.json" "$lab/trial" --pilot all
python -B "$src/stream_run.py" "$lab/config.json" "$lab/measured"
python -B "$src/stream_stats.py" "$lab/measured/complete.json" "$lab/ref/reference.json" "$lab/result"
python -B "$src/test_stream.py" "$lab/measured/complete.json" "$lab/ref/reference.json"
python -B "$src/stream_view.py" "$lab/measured" "$lab/ref/reference.json" "$lab/stream.html"
python -B "$src/stream_burst.py" "$lab/config.json" "$lab/burst"
python -B "$src/installed.py" "$lab/pointer" $product $installed --pointer-check
```

最后一个命令沿用产品工作树 `40974fa7` 的验证驱动，在输出目录单独加入真实滑块操作。只使用其独立生成的 A 图。测试桥需要该版本的真实界面、选择器和完整 sidecar。若核对时发现控件未收到指针、值未提交或渲染超时，保留失败报告，不合并到原型结果中。

`runs.csv` 每行一个进程。时间均为 ms，冷暖状态见评估。post 和 film 表示两种曝光。B、C、A 的 live 与 full 为顺序换片，rapid 是快速选择的最后一次输入至回执。`drag.csv` 每行一次实际投递，arrival、dispatched、end 是相对该次轨迹起点的时间。未产生渲染的输入保留空列。最终留在本地的 JSON 含设备信息、摘要和运行日志，不提交。
