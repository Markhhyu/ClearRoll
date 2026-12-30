# Windows 桌面画布对照

研究工具，独立于产品构建。前四组仅用合成输入。后续实拍组只使用各节指定的获准离线副本，禁止直接传入用户图库与设置。先看 [三端登记](PLAN.md)、[传帧登记](BRIDGE.md) 和 [测量结果](../../docs/imaging-next/CANVAS-CROSSOVER.md)。测试时会创建 960×640 置顶窗口，保持显示模式。计时到 GPU 完成回执，检查帧仅保存测试程序自己渲染的合成图，不读取桌面。输出目录须空闲且事先不存在，每次从新的目录开始。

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

## A610 · 成像宿主和交互调度

阅读 [预登记](MOTION.md) 和 [实测报告](../../docs/imaging-next/MOTION-HOST.md)。复用 D724 的三个 Release 画布、原子状态库和对照用安装版 4.1.0，另编一次基于产品提交 `40974fa7322e2cfb81c2849a37859375f6cd5892` 的独立研究宿主。研究分支与产品源分支版本不同，补丁只能应用在指定产品基线上。原版使用安装目录的资源，实验 exe 也从相同目录读取资源。用新的输出目录和隔离工作树，避免写入产品或个人设置。

### 独立构建

Windows x64，PowerShell 7、MinGW GCC、CMake、Rust、已准备的原生引擎依赖。Dependencies 指向已有构建的 build/deps，需含 Vulkan-Headers、LibRaw-0.22.3、glslang-16.7.0 等。CodecInstall 指向同工具链已备好的 engine/host/codec-install，脚本将静态导出库及头文件复制到新位置并核对库。遵守设备互斥，每项有动态执行的命令经本机门禁排队，整批测量期间不要并发执行编译或其他测量。此处给出不含本机路径及门禁包装的命令本体。

```powershell
$src = (Resolve-Path scripts/desktop-compare).Path
$lab = '<新的输出根目录>'
$native = '<新的产品基线工作树>'
$product = '<40974fa7 的只读产品树，含已安装的前端依赖>'
$installed = '<安装版根目录>'
$deps = '<引擎依赖目录>'
$codecs = '<现有 MinGW 导出库目录>'
New-Item -ItemType Directory -Path $lab
git worktree add --detach $native 40974fa7322e2cfb81c2849a37859375f6cd5892
git -C $native apply --check "$src/motion-live.patch"
git -C $native apply "$src/motion-live.patch"
Push-Location $native
try {
    & "$src/motion_build.ps1" -Stage A610 -Output "$lab/native" -Dependencies $deps -CodecInstall $codecs
} finally { Pop-Location }
rustc --edition 2021 --crate-type cdylib -O "$src/motion_expand.rs" -o "$lab/expand.dll"
python -B "$src/stream_source.py" "$lab/input"
```

### 执行顺序

沿用上节 D724 JSON 配置，保存为 `$lab/ab.json`，把 source 改为新生成的 input，增加 expand 和 host 两个绝对路径，分别指向 `$lab/expand.dll` 和 `$lab/native/build/engine/host/clearroll-host.exe`。确认各二进制来源和版本。使用带 NumPy、Pillow、psutil 的正常 64 位 Python。至少留 12 GiB 空闲空间给测量。在新的命令环境里分别运行下列检查，勿传入个人照片。

```powershell
$cfg = "$lab/ab.json"
$ref = "$lab/ref/oracle.json"
python -B "$src/motion_probe.py" $cfg "$lab/smoke" smoke
python -B "$src/motion_probe.py" $cfg "$lab/ref" oracle
python -B "$src/motion_pointer.py" "$lab/controls" $product $installed
python -B "$src/motion_noise.py" $cfg "$lab/noise"
$filter = '^spk_host_(navigation|exposure_hold|pv2|view_tier_cache)_workflow$'
ctest --test-dir "$lab/native/build" --output-on-failure --no-tests=error --timeout 120 -R $filter
$env:CLEARROLL_A610_LIVE_EV = '1'
ctest --test-dir "$lab/native/build" --output-on-failure --no-tests=error --timeout 120 -R $filter
Remove-Item Env:CLEARROLL_A610_LIVE_EV
python -B "$src/motion_probe.py" $cfg "$lab/direct" parity $ref
python -B "$src/motion_quality.py" $cfg "$lab/quality" $ref
python -B "$src/motion_run.py" $cfg "$lab/pilot" $ref --pilot
python -B "$src/motion_run.py" $cfg "$lab/formal" $ref
```

首个 smoke 也可用省略 host 的配置探测原安装版。本次以原安装版做 smoke 和 oracle。oracle 会强制使用原安装版。Motion 在创建子进程时显式清除或启用实验开关。原生回归还需单独给 CTest 的子进程启用开关。检查目录必须全新，出错保留原目录，不将未完成的 partial.json 用于正式分析。

```powershell
$rows = "$lab/formal/complete.json"
$pilot = "$lab/pilot/complete.json"
python -B "$src/motion_aux.py" "$lab/direct/parity.json" "$lab/quality/quality.json" "$lab/controls/report/motion.json" "$lab/noise/noise.json" "$lab/auxiliary.json"
python -B "$src/motion_stats.py" $rows $pilot "$lab/results"
python -B "$src/test_motion.py" $rows $pilot
python -B "$src/motion_view.py" "$lab/results" "$lab/auxiliary.json" "$lab/quality" "$lab/report.html"
node "$src/motion_check.cjs" "$product/desktop/node_modules" "$lab/report.html"
```

还可运行 D724 的 test_stream.py 和 test_summary.py。报告检查使用离线 Edge。统计脚本拒绝错误版本的读回、提前终止、未排空及顺序错乱等坏回执。仅提交筛选出来的数值表和复现工具，完整原始日志、二进制、设备信息、像素和哈希留在本机。

## K916　松手校正与无预测换片

[筛选条件](EXACT.md) · [实测](../../docs/imaging-next/EXACT-HOST.md)

在独立目录按上节准备 A610 宿主，依然使用 `40974fa7`。先应用 motion-live.patch，
在调用 motion_build.ps1 **之前**再顺序执行以下两条，构建时将 `-Stage A610` 换为 `-Stage K916`。原实验机还核验了反向应用、增量重编和链接。
所有开关只作用于隔离研究宿主。正式编辑器、设置及源文件不变。

```powershell
git -C $native apply --check "$src/exact-cold.patch"
git -C $native apply "$src/exact-cold.patch"
```

构建 D724、A610 的 Windows 依赖和三个窗口后，沿用上节配置字段，新增 mix 指向新库。
另建空实验目录，留出 20 GiB，复用已核对版本的只读依赖。执行原生测试先关闭所有实验开关，
再给同一 CTest 命令设置 CLEARROLL_A610_LIVE_EV、CLEARROLL_K916_LAZY_METER、
CLEARROLL_K916_TRANSIENT 均为 1，完成后另开干净环境。Python 驱动会隔离子进程配置。
按项目设备互斥机制依次运行各项，以下列出命令主体。输入只使用 stream_source.py 新生成的 A/B/C。
每次目标目录或文件应不存在。验收只读取完整回执。

```powershell
rustc --edition 2021 --crate-type cdylib -O "$src/exact_mix.rs" -o "$lab/mix.dll"
rustc --edition 2021 --test -O "$src/exact_mix.rs" -o "$lab/mix-tests.exe"
& "$lab/mix-tests.exe"
python -B "$src/stream_source.py" "$lab/input"
$cfg = "$lab/config.json"
$dr = "$lab/ref/drag.json"
$nr = "$lab/meter/nav.json"
python -B "$src/exact_probe.py" $cfg "$lab/ref"
python -B "$src/exact_meter.py" $cfg "$lab/meter"
python -B "$src/exact_quality.py" $cfg "$lab/stress"
python -B "$src/exact_regress.py" $cfg "$lab/regress2"
python -B "$src/exact_run.py" $cfg "$lab/nav-p1" nav $nr --pilot
python -B "$src/exact_run.py" $cfg "$lab/nav" nav $nr
python -B "$src/exact_run.py" $cfg "$lab/pixels" drag $dr --pilot
python -B "$src/exact_burst.py" $cfg "$lab/repeat" $nr
python -B "$src/exact_run.py" $cfg "$lab/drag" drag $dr
python -B "$src/exact_fallback.py" $cfg "$lab/fallback" $dr
$d = "$lab/drag/complete.json"
$n = "$lab/nav/complete.json"
python -B "$src/exact_stats.py" $d $n "$lab/stats.json"
python -B "$src/test_exact.py" $d $n
python -B "$src/exact_chart.py" $d $n "$lab/timing.html"
python -B "$src/exact_pixels.py" "$lab/pixels" "$lab/nav-p1" "$lab/readback.html"
node "$src/exact_check.cjs" "$product/desktop/node_modules" "$lab/timing.html" "$lab/check.png" "$lab/readback.html"
python -B "$src/exact_evidence.py" $lab "$lab/tables"
```

拖动 pilot 按序核对所有输入，无 60 Hz 节拍，耗时不能参与比较。
正式运行以 60 Hz 投递目标 EV，过期输入合并。序号可以不同而 EV 相同。
K 完成建表再开始手势，冷态未命中走正常渲染。此原型固定在一次会话和不可变输入内，
不覆盖照片被外部替换、撤销、局部图层或预热被新编辑打断。仅输出脱敏的数值记录。

## P527　从第一次输入开始的实拍对照

[筛选判据](INSTANT.md) · [研究结果](../../docs/imaging-next/INSTANT-HOST.md)

本地复现仅使用获准离线处理的实拍副本。输入、窗口、宿主、控制程序与直接日志都留在一台无人共享屏幕的设备上。
不要向代理、仓库或 CI 传输原片、路径、EXIF、指纹、画面或日志。不要把用户图库当作输出目录。
配方与实现固定。各组复用同一版 D724 窗口和 K916 像素库。
在新目录按 K916 步骤构建一次研究宿主，基线依然是产品 `40974fa7`。
先应用 motion-live 和 exact-cold，再于 motion_build.ps1 之前顺序应用下面两份补丁，构建时指定 `-Stage P527`。

```powershell
foreach ($file in 'p527-nav.patch','p527-print.patch') {
    git -C $native apply --check "$src/$file"
    if ($LASTEXITCODE) { throw '研究基线或补丁不符' }
    git -C $native apply "$src/$file"
    if ($LASTEXITCODE) { throw '停止应用' }
}
```

旧脚本在应用 p527-print 后反向检查 motion-live，因两者修改了 pipeline.hpp 的同一段而误拒。现从固定基线用临时 Git 索引重放指定组合，再核对补丁涉及的工作区源码。可在专用产品树根目录单独运行 `& "$src/motion_build.ps1" -Stage P527 -CheckOnly`。缺少 p527-print、错选 K916 或改写受检内容均应失败，原索引不变。此检查不执行编译或验收画质。

计时的二进制到最后必须一致。P527 的 `p527-fence.patch` 仅由 instant_mask.py 在独立目录中使用，
它把保护改动后的单一目标文件写入静态库副本，分别链接两个合成遮罩测试，禁止覆盖计时库。
复用上节全部配置字段。给合成对照单独留一个 `syn.json`，source 指向由 stream_source.py
生成的输入。在实验目录准备 `config.json`，source 指向三张已授权的横幅实拍临时副本目录。
副本分别命名为 A.arw、B.arw 和 C.arw，在其父目录生成仅本机可读的 copies.json 供源校验，
该清单不进入证据或仓库。示例仅对已复制的临时文件计算指纹。

```powershell
$cfg = "$lab/config.json"
$syn = "$lab/syn.json"
$raw = (Get-Content -LiteralPath $cfg -Raw | ConvertFrom-Json).source
$copies = @{}
foreach ($key in 'A','B','C') {
    $copies[$key] = (Get-FileHash -LiteralPath "$raw/$key.arw" -Algorithm SHA256).Hash.ToLowerInvariant()
}
$copies | ConvertTo-Json | Set-Content -LiteralPath (Join-Path (Split-Path $raw) 'copies.json') -Encoding utf8NoBOM
```

使用 64 位 Python、NumPy、Pillow、psutil、PowerShell 7 和同一套 MinGW。每个目录必须全新，
按设备互斥机制串行执行，出现失败先停下检查，保留失败记录，不拼批。
开关全关、全开分别运行上节 4 个原生 CTest。全开仅设 CLEARROLL_A610_LIVE_EV、
CLEARROLL_K916_LAZY_METER、CLEARROLL_P527_PRINT、CLEARROLL_P527_BATCH、
CLEARROLL_P527_TIER 均为 1。随后重新启用干净环境。另跑产品版 surfaces 单测。
以下为门禁内的命令主体，`$resources` 指向安装版 host/engine，`$product` 为对应产品源码树。

```powershell
$marks = "$lab/oracle/marks.json"
python -B "$src/instant_guard.py" $syn "$lab/guard"
python -B "$src/instant_edges.py" $syn "$lab/edges"
python -B "$src/instant_mask.py" $native "$lab/native/build" $resources "$lab/mask"
python -B "$src/instant_probe.py" $cfg "$lab/oracle"
python -B "$src/instant_run.py" $cfg "$lab/navPilot" $marks nav-pilot
python -B "$src/instant_run.py" $cfg "$lab/nav" $marks nav
python -B "$src/instant_run.py" $cfg "$lab/pixels" $marks drag-pilot
python -B "$src/instant_run.py" $cfg "$lab/drag" $marks drag
python -B "$src/instant_return.py" $cfg "$lab/back" $marks
python -B "$src/instant_density.py" $cfg "$lab/density" $marks
python -B "$src/instant_extrema.py" $cfg "$lab/extrema" "$lab/oracle"
python -B "$src/instant_decode.py" $cfg "$lab/unpack"
$d = "$lab/drag/complete.json"
$n = "$lab/nav/complete.json"
python -B "$src/instant_stats.py" $d $n "$lab/stats.json"
python -B "$src/instant_evidence.py" $lab "$lab/tables"
python -B "$src/instant_chart.py" $d $n "$lab/instant.html"
node "$src/instant_check.cjs" "$product/desktop/node_modules" "$lab/instant.html" "$lab/check.png"
```

pilot 全量读回，不用于计时。正式结果只接受两份完整批次，instant_evidence.py 同时核验四批程序、
设备及记录。额外诊断用独立进程。禁止将私有输出目录整个同步或打包。
本轮只将通过白名单筛选的匿名数值表纳入研究树。结束时比对原片清单，清除本轮实拍临时副本、
像素回读、TIFF、标识清单及隔离应用缓存。

## J641　精确冲印与并行传感器解码

[事前判据](LINEAR.md) · [实测与边界](../../docs/imaging-next/LINEAR-HOST.md)

仅在 Windows 本机隔离环境和已核实可完整解包的实拍副本上验证。只读源目录。
使用 P527 的三套窗口、安装版参考、配置格式和设备互斥要求。下列命令是每次持有设备时执行的命令主体，
按顺序运行，每步检查退出码，异常时停止并保留失败记录。不要把本地工作目录、清单、照片、缓存、
原始记录或任何读回图传出。特别是 Bayer 缓存具有完整影像信息。

### 构建

从独立产品工作树 `40974fa7` 开始。按 P527 做到应用 p527-print 后，再依次应用下列补丁。
保留同一份宿主和固定 CPU / Vulkan 资源，完成整个批次后才可以替换二进制。

```powershell
foreach ($file in 'p527-fence.patch','j641-native.patch') {
    git -C $native apply --ignore-space-change --check "$src/$file"
    if ($LASTEXITCODE) { throw '补丁或基线不符' }
    git -C $native apply --ignore-space-change "$src/$file"
    if ($LASTEXITCODE) { throw '停止应用' }
}
```

这里的空白兼容用于基线 CMakeLists.txt 混合换行。先在专用产品树根目录运行
`& "$src/motion_build.ps1" -Stage J641 -CheckOnly`，应通过。漏掉 j641-native、缺失新增的
`spk_j641_spectral.glsl` 或误选 P527 时应失败。按 A610 的命令构建，将 `-Stage A610` 换为 `-Stage J641`，输出到
`$lab/native`。LibRaw 固定为 0.22.3，MinGW C++20，使用安装版原有 Vulkan 资源的独立副本，
另放入 12 个新 SPIR-V。安装版目录不变。实拍配置仍指向独立安装版，研究端由 host 位置定位资源。

```powershell
$cfg = "$lab/config.json"
$syn = "$lab/syn.json"
$install = (Get-Content $cfg -Raw | ConvertFrom-Json).install
New-Item -ItemType Directory -Path "$lab/resources/host" | Out-Null
Copy-Item -LiteralPath "$install/host/engine" -Destination "$lab/resources/host" -Recurse
$variants = Get-ChildItem "$lab/native/build/engine/resources/vulkan" -Filter '*.spv' |
    Where-Object { $_.Name -match 'j641|upsample_ev' }
if ($variants.Count -ne 12) { throw '核对新着色器' }
$variants | Copy-Item -Destination "$lab/resources/host/engine/vulkan"
$synthetic = Get-Content $syn -Raw | ConvertFrom-Json
$synthetic.install = "$lab/resources"
$synthetic | ConvertTo-Json | Set-Content -Encoding utf8NoBOM $syn
```

### 采集与复核

实拍配置使用 P527 的 copies.json，host 为 `$lab/native/build/engine/host/clearroll-host.exe`。
合成配置共享同一 host，source 为用 stream_source.py 在独立目录生成的三张 DNG。
先校验正式路径和画质，不能把未使用新路径的回退当作成功。probe 只在本机写摘要和比较数据。
`linear_sensor.py` 使用本轮 CMake 产生的 MinGW 链接响应文件，临时损坏另建的副本，退出后核实副本已移除。
`linear_reject.py` 记录合成异常路径的行为，退出码只确认运行完成，需检查 rollback 等字段。

```powershell
python -B "$src/instant_probe.py" $cfg "$lab/oracle"
python -B "$src/linear_host.py" $cfg "$lab/precheck" NFSWCPEGX
python -B "$src/linear_probe.py" $cfg "$lab/inspect" raw
python -B "$src/linear_run.py" $cfg "$lab/navPilot" nav-pilot
python -B "$src/linear_run.py" $cfg "$lab/nav" nav
python -B "$src/linear_probe.py" $cfg "$lab/exact" edit
python -B "$src/linear_run.py" $cfg "$lab/dragPilot" drag-pilot
python -B "$src/linear_run.py" $cfg "$lab/drag" drag
python -B "$src/linear_depth.py" $cfg "$lab/depth"
python -B "$src/linear_sensor.py" $cfg "$lab/sensor" $native
python -B "$src/linear_guard.py" $syn "$lab/guard"
python -B "$src/linear_reject.py" $syn "$lab/reject"
python -B "$src/linear_rollback.py" $syn $native "$lab/rollback"
$protected = Get-Content $syn -Raw | ConvertFrom-Json
$protected.host = (Resolve-Path "$lab/rollback/protected.exe").Path
$protected | ConvertTo-Json | Set-Content -Encoding utf8NoBOM "$lab/protected.json"
python -B "$src/linear_guard.py" "$lab/protected.json" "$lab/protected-check"
python -B "$src/linear_evidence.py" $lab "$lab/tables"
python -B "$src/linear_chart.py" "$lab/tables" "$lab/linear.html"
node "$src/linear_check.cjs" "$product/desktop/node_modules" "$lab/linear.html" "$lab/check.png"
```

在全关和 P527 全开加 `CLEARROLL_J641_EV=1`、`CLEARROLL_J641_GPU=1`、
`CLEARROLL_J641_RAW=active` 两组分别运行上述四项宿主 CTest。另查 surfaces、版本、守护测试和仓库卫生。
正式计时关闭逐像素原子计数与逐内核标记。C 的缓存路径由脚本显式传入，必须预先存在且独占。
每次复验使用新目录。结束时核对源文件内容、字节数和修改时间，清理临时实拍、Bayer 数据、
原片及画面指纹、TIFF、窗口缓存和读回。公开 CSV 只有通过白名单的指标及固定协议标签。
图表可从仓库内的四张数值表离线重建，无需任何照片或原始日志。
