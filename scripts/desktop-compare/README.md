# Windows 桌面画布对照

研究工具，独立于产品构建。只处理本工具生成的图，不传入用户库、用户设置或照片。先看 [实验登记](PLAN.md)。测试时会创建 960×640 置顶窗口，保持显示模式。计时到 GPU 完成回执，检查帧仅保存测试程序自己渲染的合成图，不读取桌面。输出目录须空闲且事先不存在，每次从新的目录开始。

## 环境

工作站需要 Windows、可用的 Vulkan 显卡、WebView2、主屏可见桌面、NVIDIA 驱动及 nvidia-smi、Python 3.12+、NumPy、Pillow 和 psutil。构建需要 CMake、Ninja、Qt 6.8.3 MSVC 2022 x64 与 ShaderTools、Rust 1.100.1 及产品前端依赖。Qt 私有头用于查询实际设备。前端使用已安装的 React、React DOM 和 esbuild。Qt 的 SDK 目录包含 bin、plugins、qml。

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
python -B "$src/view.py" "$lab/summary.json" "$lab/chart" "$lab/compare.html"
python -B "$src/installed.py" "$lab/installed" $product $installed
python -B "$src/raw_probe.py" "$lab/bayer" $installed
python -B "$src/workflow.py" "$lab/workflow"
```

单独的安装版测试调用产品 live-verify 的 perf 套件，记录应用提交、20 次曝光编辑和进程资源，不与画布数据合并。核对实际二进制版本，脚本仓库提交号只指向脚本。测试桥仅限本机临时配置。完整登记需核对程序退出、设备、报告状态和实际样本数。

Bayer 测试使用 24 个均匀色阶，通道增益 1.28、1、0.8。长曝光各通道先限幅，最终调整 −2 EV，短曝光输入为四分之一。比较同解码模式下每个色阶中心的 sRGB16 通道中位数。1–15 格输入未饱和，16–19 格仅红通道饱和，20–24 格红绿饱和。仅观察特定合成条件下匹配程度，不能推断真实相机恢复、降噪或喜好。

工作流为独立最小数据模型。在新目录中实际建库、落盘、退出并重开。利用同卷硬链接保留模拟完成文件的身份。测试没有接入产品存储，不覆盖断电、外部进程恶意篡改、云盘、网络盘或跨卷语义。手改归属由夹具给定，未从旧照片推断。只在正常 Python 模式运行，禁用优化选项。
