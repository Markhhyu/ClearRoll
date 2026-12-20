# 下一代成像研究的技术栈现代化

2026-12-17 · [研究计划](README.md) · [执行看板](BOARD.md) · [逐路线签收](WORK.md#route-signoff)

## 目标与边界

以 [7c93b26](https://github.com/Markhhyu/ClearRoll/commit/7c93b26a2ba3a29715628aa6022a7441174cecae) 为升级前的研究对照。保留 [B0 构建与 CTest 回执](../../engine/tools/imaging_next/README.md)、[B1 同机逐位重放](../../engine/tests/imaging_next/baseline/README.md)、B2 四项历史失败、B3 数据限制、B4 计时边界及 B5 逐路线签收。原始构建、历史回执、基准数组和原判据均不重写。技术栈试验与成像候选分开评审。

每个阶段从当时的研究线另开分支。记录直接父提交、依赖锁、工具版本、输入和有效路径。一次改变一个因素，以原环境和候选环境复跑同一批用例。出现缺测或无法解释的差异就停在该范围，保留问题样本，切回原环境复核。产品移植、架构变更、推理方案及发布仍遵循[项目规则](../../AGENTS.md)。

## 当前研究环境

2026-12-17 在研究基线 `e83529e` 上核对 npm、PyPI、crates.io 和上游稳定标签。新技术从 `research/imaging-next` 派生并回到该分支。以下五阶段保留当时的对照与结论，复跑命令指向更新后的环境。

| 范围 | 本轮采用及对照 |
| --- | --- |
| Python | 默认 3.15.3，uv 0.13.17，3.13 对照更新至 3.13.18。3.14.11 和科学计算锁不变。三套环境分别复核了同一份历史 B0 的 108 项回执。公开整图参考仍用 3.13。 |
| 桌面 | Node 26.15.0、npm 12.2.3、Rust 1.100.1、Tauri 2.13.1 和 Rust 直接依赖已在核对到的稳定版本。保留 Rust 1.94 兼容检查。更新 @types/node 26.6.12、Knip 6.56.2 和四个 Radix 菜单、对话框与提示组件。 |
| 原生类型检查 | 使用同一桌面锁中的 TS 7.0.2 和 6.0.3。Windows 上三个项目的输入各为 167、400、51 个文件，两版一致。六次交错检查的中位数分别为 1.631 和 11.742 秒，同机另有编译任务，仅供诊断。 |
| Vulkan | 两条研究工作流共用 [Vulkan-Headers v1.4.371](../../scripts/imaging-next/headers.sh)，核对提交和树。仅独立 GPU 探针直接采用 C++23 的 `std::move_only_function`，避免复制持有原生句柄的清理操作。探针每次提交结果时报告编译头版本，读回时拒绝旧版，包括能力不足的跳过记录。 |
| 人像 | 研究桌面使用 ORT Web 1.31.1 的 WASM 和 MediaPipe 0.10.35 的 CPU 路径，模型与阈值不变。[构建产物校验](../../scripts/inference-study/desktop-assets.test.mjs)核对独立锁与桌面锁的完整性字段及四个实际加载文件。旧版仍可用独立锁重放。 |

## 路线

| 阶段 | 研究问题 | 验证和停止条件 |
| --- | --- | --- |
| 1 · 独立研发环境 | Python 3.15 研究环境、3.13 对照和 3.14 兼容环境能否从同一份 uv 锁文件重建，执行同一批研究测试？ | 运行下述离线套件、环境记录及 B0/B1 历史复核。漏测、错版、跳过和摘要漂移均需调查。保留 Python 3.13 的公开参考工作流 |
| 2 · 基础依赖 | 复核 Rust 最低版本声明与锁定插件的要求，分别验证 Tauri 补丁、Vulkan Headers 与常规依赖 | Windows、Linux 编译和原生测试，核对窗口、命令、旧库读写和驱动兼容。数据库依赖单独验迁移和恢复。禁止用头文件版本推定设备能力 |
| 3 · 编译与诊断 | 对比 TypeScript 6 与 7、C++20 与 C++23、GCC 与 Clang。评估 CPU/GPU 追踪与构建预设 | 旧编译器 API、架构检查和 ESLint 能继续运行。固定优化选项，验证像素、编译耗时及测点开销。不能用插桩运行推断未插桩性能 |
| 4 · GPU | 保留 Vulkan 1.0/1.2，对比 1.3/1.4 的同步、时间戳、内存及调度能力。混合精度单独立项 | 独显与共享显存分别核对实际功能、驱动、逐阶段差异、设备丢失和回退。保留 float32 主链与节点同步，未实测不提高最低设备要求 |
| 5 · 推理 | 分开验证 Windows ML、原生 DirectML/CPU 回退、WebGPU/WASM 与新版人像库 | 核实离线加载、模型和执行器，验证单人、多人、小主体、逆光、峰值内存、时延与失败恢复。需要授权的实拍和模型包另行核准 |

阶段 1 至 5 均已合入研究线，见[采用建议、证据边界和复测顺序](BOARD.md#技术栈采用决策)。下一代成像的 29 个工作包继续按原编号管理。

## 阶段 1 复跑

[工具目录](../../engine/tools/imaging_next/toolchain/)只供研究使用。Windows AMD64、Linux x86_64 默认使用[标准 CPython 3.15.3](../../engine/tools/imaging_next/toolchain/.python-version)，另测 3.13.18 和 3.14.11。未验证自由线程构建。NumPy、SciPy、Numba 和测试工具的版本及包摘要见 [uv.lock](../../engine/tools/imaging_next/toolchain/uv.lock)。这里不安装公开上游整图参考包，不切换系统 Python，不向桌面程序添加 Python 依赖。

[整图参考工作流](../../.github/workflows/parity.yml)保留 Python 3.13。2026-12-16 用 uv 按该工作流的版本范围逐项解析，在上述两种平台上，`lensfunpy~=1.18.0`、`pyfftw~=0.15.0` 和 `scikit-image~=0.26` 均缺少匹配 CPython 3.15 的稳定版 wheel。复核时对各包分别运行 `uv pip install --dry-run --no-build --no-deps --prerelease disallow --python-version 3.15.3 --python-platform x86_64-manylinux_2_39 "lensfunpy~=1.18.0"`，Windows 使用 `x86_64-pc-windows-msvc`。即使后续具备安装条件，切换前仍须使用同一份上游参考和原判据复核整图结果。

从仓库根目录执行。使用独立终端，准备好三个 Python 解释器和 uv 0.13.17。需要安装 uv 时可在一次性引导环境运行 `python -m pip install --only-binary=:all: --require-hashes -r engine/tools/imaging_next/toolchain/uv-requirements.txt`。下例把环境、下载缓存和回执隔离到新的临时目录。首次同步需要访问 PyPI，之后的检查启用离线模式。

```powershell
$t = 'engine/tools/imaging_next/toolchain'
$out = Join-Path ([IO.Path]::GetTempPath()) ("imaging-" + [guid]::NewGuid())
New-Item -ItemType Directory -Path $out -ErrorAction Stop | Out-Null
$env:UV_CACHE_DIR = "$out/uv"
$env:UV_PYTHON_DOWNLOADS = 'never'
$env:RUFF_CACHE_DIR = "$out/ruff"
foreach ($v in '3.15.3', '3.13.18', '3.14.11') {
    $env:UV_PROJECT_ENVIRONMENT = "$out/$v"
    uv sync --locked --no-build --project $t --python $v
    if ($LASTEXITCODE) { throw "sync $v" }
    $opts = @('run','--offline','--locked','--no-build','--project',$t,'--python',$v)
    uv @opts ruff check $t
    if ($LASTEXITCODE) { throw "lint $v" }
    uv @opts ruff format --check $t
    if ($LASTEXITCODE) { throw "format $v" }
    uv @opts python -B "$t/verify.py" > "$out/tests-$v.json"
    if ($LASTEXITCODE) { throw "tests $v" }
    (Get-Content "$out/tests-$v.json" -Raw | ConvertFrom-Json).tests
}
```

本机解释器未注册时，可将两条 uv 命令的 `--python` 参数同时换为对应解释器绝对路径。各版本不要共用同一个 `UV_PROJECT_ENVIRONMENT`，避免同步时替换其他工作所需的包。Linux 与 Windows 的自动复跑命令见[研究检查](../../.github/workflows/imaging-next.yml)，触发范围仅为面向研究分支且涉及指定文件的 PR。现有产品构建、参考对照和发布工作流保持原样。

## 读回与负例

- [统一入口](../../engine/tools/imaging_next/toolchain/verify.py)在两个研究目录收集 `test_*.py`。对照[固定的 161 个方法名](../../engine/tools/imaging_next/toolchain/baseline-7c93b26.txt)，允许增加测试。原有 unittest 子测试不重复计数。要求 `tests.complete=true`、`baseline_passed=161`、`passed=collected`，且漏测、失败、跳过、未完成列表均空。退出 1 时查标准错误及 JSON，包含收集阶段跳过或仅收集的情形。环境或回执检查失败时保留错误并停止，禁止把没有 JSON 当作通过。
- 收据记录检出提交、清单和锁文件摘要、解释器、平台与实际包版本。提交号仅标识 HEAD，另用 Git 记录本地未提交差异。锁文件和原用例清单不会随验证自动更新。Ruff 仅检查新工具目录。
- 可在上述 `verify.py` 后追加 `--b0 MANIFEST CTEST_DIR`，传入已有 B0 v2 清单和受控回执目录。沿用原检查器核对用例清单、JUnit、日志和回执绑定，另记 `historical_b0`。未提供时为 `null`。该字段只关联历史证据，不验证当前二进制或重跑 CTest。故意混用两套历史清单与回执应被拒绝。
- 保留 [B5 跨设备预检](../../engine/tools/imaging_next/README.md#b5--同一构建的跨设备诊断)的同一套输入，分别在原环境和三套锁定环境运行。比较标准输出、原目录摘要和退出状态。不得用单机复算替代独立设备取样。

## 阶段 2 桌面基础依赖

起点为 [#321 的合并提交 014f14c](https://github.com/Markhhyu/ClearRoll/commit/014f14c155d1ab2224f3827a17a4128d342ef03e)。独立分支 `research/toolchain-foundation` 只向研究线交付。桌面程序版本保持 4.0.1，生产引擎、素材、配方、数据库格式及发布工作流不变。

| 范围 | 原环境 | 本轮研究选择与依据 |
| --- | --- | --- |
| Rust | 清单声明 1.92 | [清单](../../desktop/src-tauri/Cargo.toml)改为 1.94。原锁文件的 dialog 2.9.0、fs 2.8.0 在 Windows MSVC 与 Linux 均要求 1.94。分别用 1.94.0 和稳定版 1.100.1 编译验证，不改开发者全局工具链 |
| Tauri | 2.13.0，tauri-build 2.8.0 | 升到 [2.13.1](https://github.com/tauri-apps/tauri/releases/tag/tauri-v2.13.1) 和 2.8.1。上游要求 tauri-runtime-wry 2.14.0。按[官方兼容要求](https://v2.tauri.app/develop/updating-dependencies/)保留已锁定的 JS API 2.13.0 和 CLI 2.13.1 |
| 窗口 | Rust 插件 2.5.0，JS 插件 2.5.1 | Rust 端同步到 2.5.1。保留原权限。测试桥会关闭窗口状态插件，窗口复跑必须用独立桌面会话并关闭测试桥 |
| 运行时和序列化 | Tokio 1.54.1、Chrono 0.4.45、Serde 1.0.229、serde_json 1.0.154 | 分别锁到 1.54.2、0.4.46、1.0.230 和 1.0.157。保留 JSON 顺序和浮点回读特性，复核旧配方、存档及 CLI/MCP 输出 |
| 数据库 | rusqlite 0.43.0、libsqlite3-sys 0.40.0 | 单独升级到 0.44.0 和 0.41.0，内置 SQLite 从 3.54.1 到 3.55.0。Windows 和 Linux 的实际依赖图只替换这两个包。锁内另有未启用的 sqlite-wasm-rs 0.6.3 → 0.7.0 |

[锁文件](../../desktop/src-tauri/Cargo.lock)更新采用指定包的 `cargo update -p`。以 `cargo metadata --locked --format-version 1 --filter-platform` 分别传入 `x86_64-pc-windows-msvc` 与 `x86_64-unknown-linux-gnu` 核对依赖。Cargo.lock 的 SHA-256 从 `0bbb2e70589b6a62206924773d1df0f1633d6af9501f54094c7c93498e4c9540` 变为 `291ef556bfcf57508f5319824898a0a152cfdbd914f5af281a2ece79fde1dfed`（`21a15b9`），再随数据库升级变为 `1b9ed888255229d6bd4ca1535edf854c4835a02805339344ade25a39f3a76ad3`。npm 锁文件未改。

[RustSec RUSTSEC-2026-0543](https://rustsec.org/advisories/RUSTSEC-2026-0543.html) 将 Chrono 标为停止维护，补丁升级后仍有此风险。替换为 time 或 jiff 前需对照本地日期跨日、带时区和无时区的导出命名、RFC 3339 创建时间与旧库时间戳。

### 核对方法与停止条件

1. 在互相隔离的检出目录按[验证清单](../VERIFY-CHECKLIST.md)生成 Web 资源，运行 Clippy 和 `cargo test --locked`。[研究 CI](../../.github/workflows/imaging-foundation.yml)对两个系统分别使用最低版本和研究稳定版本。核对实际编译器、测试数量及每个忽略项。Linux 稳定版在私有 Xvfb 会话运行[窗口检查](../../.github/scripts/research-window-state.py)，改变窗口大小，正常退出，核实持久化文件和重启尺寸。该检查只验证 X11 窗口路径，不覆盖多屏热拔插。
2. 使用同一份已验证的 B0 宿主、引擎和资源副本。依次测原锁、Tauri 及窗口插件、追加基础库补丁、再升级数据库四种环境。按[原生对照入口](../../.github/scripts/ci-native-parity.sh)生成合成 Bayer DNG，向 [native-parity.py](../../desktop/agent/native-parity.py) 传入本轮开发程序、Node 参考、宿主、资源和 DNG。核对 35 个工具、JPEG 字节、像素统计、旧配方、边车文件和源文件保护。显式指定 `CLEARROLL_HOST_DIR` 运行 `npm --prefix desktop run check`，确认 TIFF 和 DNG 两项导出没有跳过。
3. 复跑阶段 1 的 179 项测试及历史 B0/B1 复核。原清单的 161 项必须全过。锁文件漂移、命令或渲染结果出现未解释差异、原有测试消失或窗口状态未恢复均阻止采纳。先退回上一组清单与锁文件复跑，禁止用更新旧证据消除差异。

### 图库升级与恢复

生成 Web 资源后，在仓库根目录用 Python 3.15.3 执行 `python -B .github/scripts/catalog-compat.py`。首次运行需下载旧版依赖。使用独立的绝对路径作为 `CARGO_TARGET_DIR` 或留空让脚本创建临时目录。[对照脚本](../../.github/scripts/catalog-compat.py)在两份临时源码中编入[测试模块](../../.github/scripts/catalog_probe.rs)，只在旧版副本回退上述三个锁定包。只操作脚本生成的图库，无需传入个人文件。两个系统的 Rust 1.100.1 任务都执行此项。

- 检查实际加载的 SQLite 版本。对合成的 v1、v2 和由旧版生成的 v3 各保留一份关闭后的原库。检查迁移、索引查询、新版写回、旧版重开并反向保存，以及从备份恢复。对照完整文档、未知字段、中文路径及原库摘要。
- 每种格式分别中断旧版和新版写入进程。已提交修改和未提交的大事务均写入 WAL 后，进程直接退出。换另一版打开，再用原版复查。已提交修改必须保留，未提交的修改和临时表必须消失，完整性和外键检查必须通过。
- 预期三组 `outcome` 均为 `passed`，每组都有双向 WAL 字节数。任一检查失败即停止升级并保留原锁。本机六次中断恢复通过。覆盖范围限合成库、离线副本和进程中断，真实图库、在线备份及硬件断电仍需另验。

### Vulkan 头文件单项试编译

保留生产锁定 `vulkan-sdk-1.4.363.0`。独立取 [1.4.370.0](https://github.com/KhronosGroup/Vulkan-Headers/commit/ca4ece43971296ea761ab4d80425b2bdc142db71)，核实 Git 树 `6641a90e15db8d21633e584c53d1136c4eefb6e2`。Windows MinGW GCC 16.2.0 使用同一份 B0 生成的 `vulkan_push_layout.inc` 和 Release 编译选项，仅替换头文件目录，分别编译 `volk.c` 与 `vulkan_gpu.cpp`。两版的对应对象文件 SHA-256 完全一致。这次没有链接或运行新版驱动，切换前仍需两平台完整构建、CTest 和独显、共享显存设备的 1.0/1.2 实测。

## 阶段 3 编译与诊断

研究分支 `research/toolchain-compiler` 从 [#322 的合并提交 c83693a](https://github.com/Markhhyu/ClearRoll/commit/c83693a4f153d059e9a525d6edb1b82d6403ee7a) 开始。[研究工作流](../../.github/workflows/imaging-compiler.yml)只由面向研究线的相关 PR 触发。未更改桌面依赖、生产 CMake、引擎、配方、基准或发布方式。

### TypeScript

[桌面锁](../../desktop/package-lock.json)用别名 `typescript-native` 安装 7.0.2。`npm run typecheck` 明确调用原生程序，不依赖同名的 `tsc` 命令解析顺序。[TypeScript 7 接口说明](https://devblogs.microsoft.com/typescript/announcing-typescript-7-0/)指出它没有提供原编译器 API。保留 `typescript` 6.0.3 供[架构检查](../../desktop/scripts/arch-check.mjs)、ESLint 与 Knip 使用。[对照脚本](../../scripts/imaging-next/typescript.mjs)检查实际版本、三个项目的输入和计时。

在隔离工作树根目录使用 `.node-version` 指定的 Node，按[验证清单](../VERIFY-CHECKLIST.md)设置测试数据目录和宿主副本。

```sh
npm --prefix desktop ci --no-audit --no-fund
npm --prefix desktop run check
node scripts/imaging-next/typescript.mjs
```

先用 `--listFiles --extendedDiagnostics` 预热，核实进入类型检查并逐项目比对非 node_modules 文件清单。Windows 上 Node、Web 和 Agent 各为 167、400、51 项，项目间有重叠。再按 6/7、7/6、6/7 顺序各运行三轮，每轮包含三个新进程和三个项目。一次本地记录中位数为 27.812 秒和 1.329 秒。只衡量这套项目的命令行耗时，不能据此推断 Vite 构建、编辑器或应用性能。任一项目失败、清单变化或旧 API 工具失效均停止替换。

### 原生编译与像素

用阶段 1 的 Python 3.15.3 环境和全新工作树外目录，串行独占设备。需要 x86-64、CMake、Ninja、GCC、Clang、Vulkan 加载器及支持 1.0/1.2 的设备。Linux 复跑命令见研究工作流，使用同一台运行器上的 Mesa lavapipe 软件实现。Windows MinGW 单独跑 GCC，两版语言标准仍须齐全。以下沿用 [B0 约定](../../engine/tools/imaging_next/README.md)的 `$py` 和 `$deps`，`$out` 必须不存在。

```powershell
& $py -B scripts/imaging-next/test_native.py -v
if ($LASTEXITCODE) { throw 'controls' }
$headersRoot = Join-Path ([IO.Path]::GetTempPath()) ("vk-headers-" + [guid]::NewGuid())
$bash = Join-Path (Split-Path (Split-Path (Get-Command git.exe).Source)) 'bin/bash.exe'
& $bash scripts/imaging-next/headers.sh $headersRoot
if ($LASTEXITCODE) { throw 'header pin' }
& $py -B scripts/imaging-next/native.py --gcc-only --jobs 6 --out $out --headers "$headersRoot/include" --glslang "$deps/glslang-16.7.0/bin/glslang.exe"
if ($LASTEXITCODE) { throw 'study incomplete or pixel drift' }
Get-Content "$out/study.json" -Raw | ConvertFrom-Json
```

- [独立 CMake 入口](../../scripts/imaging-next/CMakeLists.txt)引用现有引擎，在目标层设置 GNU C++20 或 C++23。生产子目录固定为 C++20，仅传全局缓存参数不能证明切换成功。[研究脚本](../../scripts/imaging-next/native.py)核对实际编译选项和关键对象。统一 Release、`-O3`、SSE4.2、关闭浮点收缩和 LTO，使用同一套头文件与着色器工具。检查九项指定 CTest 的名称、状态及 JUnit。缺项、重复、跳过或失败均拒绝。
- 对每个构建与每档 API 独立运行 [B1](../../engine/tests/imaging_next/baseline/README.md) 的采集和同构建复跑。使用[已有审计器](../../engine/tools/imaging_next/cross_device.py)验证证据、实际设备、资源、参数、节点及默认查表和光学两种路径。每档 44 个数组。先在各编译器内部比较标准，再固定标准比较编译器。任一位变化在 `study.json` 中记为 `different` 并退出 2，未完成不能算通过。不得重写基准消除差异。
- Windows GCC 16.2.0 两个构建各通过 9 项。两档 API 的 88 个数组在两个构建间及分别与本机历史 B1 对照时逐位一致。两次 Ninja 构建分别耗时 65.41 秒、53.52 秒，均为六路并行且不含配置时间。各只有一次，顺序与缓存未对消，不能判定哪种标准编译更快。这九项不代替 B0 完整 CTest、真实相机、跨设备或 B5 签收。

### 诊断开关

- 在独立对象上用 [GCC 的 `-ftime-report`](https://gcc.gnu.org/onlinedocs/gcc/Developer-Options.html) 记录编译阶段，用 [Clang 的 `-ftime-trace`](https://clang.llvm.org/docs/ClangCommandLineReference.html) 生成时间线。只编译同一个 `cam16.cpp`，输出不链接到成像库。前者可查阶段汇总，后者可在时间线中定位耗时事件。
- [运行时对照](../../scripts/imaging-next/timings.py)使用 GCC C++20、Vulkan 1.2、64×48 的 50D + 2383 默认路径。开关 `SPEKTRAFILM_NODE_TIMINGS` 按关/开、开/关、关/开交错，每个进程预热一帧，再用三个新会话计时。每帧核对像素摘要及实际节点。记录进程内中位数，再取各组三个进程的中位数。时间包含 CPU 调用、GPU 执行与回读。
- Windows 实测关闭时 0 个节点，开启时 9 个，所有帧逐位一致。两组分别为 4.475 和 3.169 毫秒，关闭组单帧范围 2.040 至 27.863 毫秒。差值小于本轮波动，无法可靠量化额外成本。节点计时会序列化执行，只用于定位问题。测吞吐时关闭该开关，保留节点边界同步，另按 B4 复测目标负载。

## 阶段 4 GPU

从 [#323](https://github.com/Markhhyu/ClearRoll/pull/323) 合入后的 `34a5d31` 分出 `research/toolchain-vulkan`。本轮保留 Vulkan 1.0/1.2、float32 和原节点同步。建议继续研究可缓存读回与双槽复用，暂不提高设备门槛，禁止直接将对数输入的下限计算改为半精度。

### 试验设计

- [基线入口](../../scripts/vulkan-study/baseline.py)复用阶段 3 的 GCC C++20 构建和 9 项 CTest，另跑设备丢失注入测试。按 B1 采集 Vulkan 1.2、1.0 的基准及独立复跑，覆盖 50D + 2383 的默认查表和光学路径。重新核对库、资源、探针摘要及采集回执。探针只取 1.2 的两条路径各 13 个浮点数组（场景和 12 个中间阶段），共 239,616 个标量，另加 8 个边界对照值。统计时排除对照值。
- [独立探针](../../scripts/vulkan-study/study.cpp)只用一个计算队列。三档共用相同的 Vulkan 1.2 目标着色器。1.2 执行传统屏障、提交和时间戳，1.3 改用 [Synchronization 2](https://docs.vulkan.org/guide/latest/extensions/VK_KHR_synchronization2.html) 的三个入口，1.4 另用核心 [vkMapMemory2](https://docs.vulkan.org/refpages/latest/refpages/source/vkMapMemory2.html) 和对应的解映射。映射在计时区间外。每次提交两次派发，分别完成写入和读回，在计算之间及主机读取之前插入屏障。等时间线信号量达到槽位标记后检查序号与完整输出，再复用该槽。
- 每槽使用一块主机可见且一致的输入输出缓冲及一块设备本地临时缓冲。对照首个匹配类型与优先使用主机缓存，若选到同一类型则不能判断缓存效应。存在 [VK_EXT_memory_budget](https://docs.vulkan.org/refpages/latest/refpages/source/VK_EXT_memory_budget.html) 时，用分配前快照按堆扣除使用量和本轮预留量。缓冲总分配另限 32 MiB。预算不足、超时、读回漂移或设备丢失均停止。预算会变动，快照不能保证后续分配成功。
- [混合精度试验](../../scripts/vulkan-study/roundtrip.comp)分别检查 16 位存储与 [shaderFloat16](https://docs.vulkan.org/refpages/latest/refpages/source/VkPhysicalDeviceVulkan12Features.html)。对照全程 FP32、仅临时缓冲为 FP16、再将 `max(x, 0) + 1e-10` 改为 FP16 运算三种情况。逐数组记录位变化、最大绝对误差、非零转零及取对数前非正值数。此处不执行对数或整条胶片管线。
- 可选核心推送描述符实验仅用于 Vulkan 1.4 与 FP32，默认关闭。传 `--push` 时查询 [VkPhysicalDeviceVulkan14Features](https://docs.vulkan.org/refpages/latest/refpages/source/VkPhysicalDeviceVulkan14Features.html) 的 `pushDescriptor` 与 [VkPhysicalDeviceVulkan14Properties](https://docs.vulkan.org/refpages/latest/refpages/source/VkPhysicalDeviceVulkan14Properties.html) 的 `maxPushDescriptors`，只选择性启用该特性，以 [VkDescriptorSetLayoutCreateInfo](https://docs.vulkan.org/refpages/latest/refpages/source/VkDescriptorSetLayoutCreateInfo.html) 核心 `VK_DESCRIPTOR_SET_LAYOUT_CREATE_PUSH_DESCRIPTOR_BIT` 建布局并直接调用核心入口 [vkCmdPushDescriptorSet](https://docs.vulkan.org/refpages/latest/refpages/source/vkCmdPushDescriptorSet.html)；不启用、不调用 `VK_KHR_push_descriptor` 别名。入口缺失、运行错误和非法组合非零退出，仅特性或上限不足记录 `push_feature`/`push_limit`。`--require-push` 仅强制推送路径及对应 1.4 FP32 对照，不强制其他可选混合精度等分支；推送路径内所有能力跳过均失败。
- 成功与跳过回执均记录请求标识（`api`/`mode`/`depth`/`prefer_cached`/`map2`）和 `header_version`、`loader`。`loader` 跳过没有设备字段。`device_api` 跳过只有设备名、类型、驱动和报告 API（`supported`），没有 `vendor`、`device_id`、`device_uuid`、`driver_uuid` 与特性字段。通过设备 API 检查后的跳过和成功行再记录上述四项 ID 与特性字段；所有行的稳定身份核对同时包括设备名、驱动、类型、`supported` 与 `loader`。成功行另记 `binding`、池/集/绑定/推送计数与主机内存类型。跳过行按探针检查顺序、前置能力、请求标识和对照一致性校验，禁止携带测量字段并拒绝负 API 版本。采集器严格区分整数与布尔/浮点，核对 1.4 六对整批设备/驱动/加载器/推送上限一致、按 `prefer_cached` 分组的主机内存一致和回读文件精确字节数，并将完整输出位对位摘要与绑定/计数写入 `push_comparison`；`verify_push` 独立复核计划、绑定、计数和摘要。离线 [控制测试](../../scripts/vulkan-study/test_measure.py)覆盖正例及错标签、类型、整批混机、上限漂移、尾部字节、跳过与强制失败等反例。
- 该实验只作单机合成接口与位对位诊断，不承诺提速、不改变产品默认或签收 B5。

### Windows 独显结果

Windows x64，Python 3.15.3、GCC 16.2.0、原锁定头文件 1.4.363.0、glslang 16.7.0。加载器 1.4.341，设备报告 1.4.351。10 项引擎 CTest 均运行并通过，本机历史 B1 对照 88 个数组逐位一致。探针 9 种组合共 42 个进程、420 次提交，无跳过。三档 FP32 读回与输入逐位一致。

每进程预热 2 次并排空，再测 8 次。缓存优先按单槽、双槽、双槽、单槽执行，在 FP32 组前后各加一次首选可用类型的单槽对照。表中为一次完整复跑的中位数，单位为微秒。批次摊到每次提交的时间包含主机拷贝、提交、等待、读回与校验。GPU 列取单槽缓存组的设备时间戳，设备不支持时记为空。

| FP32 | 首个匹配单槽 | 缓存优先单槽 | 缓存优先双槽 | GPU 单槽 |
| --- | ---: | ---: | ---: | ---: |
| 1.2 | 21903 | 619 | 355 | 244 |
| 1.3 | 21777 | 587 | 338 | 247 |
| 1.4 | 22067 | 739 | 555 | 362 |

- 首个匹配类型无主机缓存，优先缓存后读回开销明显下降，支持引擎已有的读回选择。双槽将 FP32 缓冲分配从 3,834,016 增至 7,668,032 字节。本负载可用额外内存换取较短的批次耗时。样本小且各 API 顺序固定，不能给版本排名或推算整图性能。
- FP16 临时缓冲减半，含输入输出的单槽分配降至 3,354,768 字节，约省 12.5%。两种半精度路径均改变 235,251 个标量，最大绝对误差 0.0107384。实测数组非零转零数为 0。仅压缩存储时对数输入均为正，继续改用半精度运算后 `1e-10` 下溢，3,538 个输入非正。该数统计阶段值，不能换算为成片坏点数。
- 真实共享显存设备、第二种驱动、内存压力、真实设备丢失与恢复、整幅 RAW 及 B4/B5 仍待验证。Windows 本次未启用验证层。注入测试只覆盖丢失标志，Linux 软件驱动用于接口及同步检查。1.3/1.4 尚无整条成像链验收。

### 核心推送描述符结果（2026-12-17）

研究分支基于 `a385411f`。2026-12-17 Windows x64 独显，Vulkan-Headers 1.4.371、C++23 GCC 16.2、Python 3.15.3；加载器 1.4.341，设备 1.4.351，`pushDescriptor=1`，`maxPushDescriptors=32`。复用既有 B1：26 组 239,616 个标量另附 8 个控制值，未重跑引擎。Windows 未启用校验层。

| 路径 | 进程 | 提交 | 跳过 | 六对槽位 | 每进程提交/派发 |
| --- | ---: | ---: | ---: | --- | --- |
| 默认旧 9 组 | 42 | 420 | 0 | - | 10 / 20 |
| `--push`（10 组） | 48 | 480 | 0 | 4 单槽、2 双槽 | 10 / 20 |
| `--require-push`（10 组） | 48 | 480 | 0 | 4 单槽、2 双槽 | 10 / 20 |

每种开启形式六对，每对两端各 10 次提交、20 次派发。每份完整 FP32 输出 1,916,992 字节，SHA-256 为 `50ec22adfb5308ec2a011e4306d0226d51556a051ff6215658682d6eff85f21a`，与原 1.2/1.3/1.4 三档一致。

每个进程传统路径池 1、描述符集 1/2、绑定 10、推送 0。推送路径池 0、集 0、绑定 0，核心 `vkCmdPushDescriptorSet` 10 次。两端缓冲分配不变：单槽 3,834,016 字节，双槽 7,668,032 字节。

机器证据入口为同次 `report.json` 的 `variants`、`push_comparison` 与 `input_sha256`。采集器核对六对整批设备/驱动/加载器/推送上限一致，并按缓存偏好分组核对主机内存类型。单机合成诊断不承诺提速，不代替未测硬件与 B5 签收。共享显存、第二驱动、内存压力、设备丢失恢复与整图仍未验证。

### 复跑与停止条件

从仓库根目录使用阶段 1 的锁定环境、阶段 3 的 GCC、Ninja 和已核对的引擎依赖。将 `$deps` 指向已有依赖目录。先确认 GPU 空闲并独占测量，输出放在新的外部目录。以下示例要求三档 FP32 均可用。

```powershell
$ErrorActionPreference = 'Stop'
$src = 'scripts/vulkan-study'
$t = 'engine/tools/imaging_next/toolchain'
$w = Join-Path ([IO.Path]::GetTempPath()) ("vulkan-" + [guid]::NewGuid())
$deps = (Resolve-Path 'build/deps').Path
$bash = Join-Path (Split-Path (Split-Path (Get-Command git.exe).Source)) 'bin/bash.exe'
& $bash scripts/imaging-next/headers.sh "$w/headers"
if ($LASTEXITCODE) { throw 'header pin' }
$headers = "$w/headers/include"
$glslang = "$deps/glslang-16.7.0/bin/glslang.exe"
$env:UV_PROJECT_ENVIRONMENT = "$w/py315"
uv sync --locked --no-build --project $t --python 3.15.3
if ($LASTEXITCODE) { throw 'uv' }
$py = "$w/py315/Scripts/python.exe"
& $py -B "$src/test_measure.py" -v
if ($LASTEXITCODE) { throw 'controls' }
cmake -S $src -B "$w/build" -G Ninja -DCMAKE_BUILD_TYPE=Release "-DSTUDY_HEADERS=$headers" "-DSTUDY_GLSLANG=$glslang"
if ($LASTEXITCODE) { throw 'configure' }
cmake --build "$w/build" --parallel 4
if ($LASTEXITCODE) { throw 'build' }
ctest --test-dir "$w/build" --no-tests=error --timeout 30 --output-on-failure
if ($LASTEXITCODE) { throw 'ctest' }
& $py -B "$src/baseline.py" --out "$w/b1" --headers $headers --glslang $glslang
if ($LASTEXITCODE) { throw 'baseline' }
& $py -B "$src/measure.py" --build "$w/build" --baseline "$w/b1" --out "$w/study" --require 1.2/float32 1.3/float32 1.4/float32
if ($LASTEXITCODE) { throw 'study' }
Get-Content "$w/study/report.json" -Raw | ConvertFrom-Json | Select-Object status, completed, skipped
```

[采集器](../../scripts/vulkan-study/measure.py)默认要求 1.2 和 1.3 的 FP32，1.2 对照始终必需。多卡机器用 `--device` 选与 B1 一致的设备序号，名称相同的设备须另行隔离。缺少可选能力时保留跳过原因。只有退出码为零、`status=measured` 且所需路径在 `completed` 中才算完成采集。按 `variants` 复核设备、计时、分配和逐数组误差。采集成功仍须单独判断数值是否可接受。Linux 命令和报告归档见[研究 CI](../../.github/workflows/imaging-vulkan.yml)。

默认矩阵和旧命令保持不变。需要采集 1.4 核心推送描述符实验时，在原 `measure.py` 命令末尾追加 `--push`。要求推送路径必须成功时改用 `--require-push`：它把 `1.4/float32` 与 `1.4-push/float32` 加入必需项，并让探针把推送路径的能力跳过视为非零失败；不强制其他可选混合精度等分支。两种用法都要求新的外部输出目录。单独调用探针时在原有八个位置参数后追加同名标记，只接受 `MINOR 4`、`MODE 0`。

验收要求退出码为零、`status=measured`。启用时 `push_comparison.status=compared`、`all_identical=true`，并核对 `variants` 的请求/设备/内存/绑定与计数、整批六对设备/驱动/加载器/推送上限一致、按缓存偏好分组的主机内存一致和每份回读的精确字节数。非零退出、`incomplete`、非法或伪造跳过、成对跳过或任一差异均不得记作通过。机器可读入口为 `report.json` 的 `variants`、`push_comparison` 和 `input_sha256`；实测数据见上节结果。

### Vulkan 1.4 实拍 RAW 换片（2026-12-17）

基于 `765e717`，用[外部覆盖](../../scripts/vulkan-study/raw_overlay.py)构建同一个 C++20 原生宿主，三臂保持原 FP32、着色器、同步和提交策略。[采集器](../../scripts/vulkan-study/raw_study.py)在 8 组上各跑 AB、BA，并追加 1.2 传统集对照。实拍主计时从换到 250D 后的 `render_view` 请求到收到完整的长边 1200 RGBA16 画面。两臂各 800 次换片派发和 288 次提交。推送臂无池、集分配或绑定，视图和全幅 TIFF16 像素逐位一致。

独立评审发现首批的计数日志可能介入大图处理，改在请求外采集后整批复测。复验按图等权的返回耗时变化 −1.51 ms（−0.38%，整组重采样区间 −3.54% 至 +6.07%）。恢复后的全幅导出 −11.37%，AB 与 BA 分别 +5.36% 和 −23.55%。单机未证实收益，继续保留传统描述符集。完整[方法、分段与复跑](VULKAN-RAW.md)单列首批诊断、顺序效应、资源峰值和未测项，不作为 B4 或 B5 签收。

## 阶段 5 推理

从 [#324](https://github.com/Markhhyu/ClearRoll/pull/324) 合入后的 `2ff7127` 分出 `research/toolchain-inference`。初次评估建议保留原生 DirectML 优先和 CPU 回退，桌面人像继续用原 WASM 与 MediaPipe 版本。Windows ML 可进入后续兼容性试验。人像库 0.10.35 可作为下一轮对照，1.4.0 未通过离线检查。

### 原生运行库与回退

- [独立程序](../../scripts/inference-study/native.cpp)直接编译已有 [OrtSessionWrapper](../../engine/host/ai/ort_session.cpp)。每个进程只加载一组 DLL，核对文件摘要、加载路径、运行库版本和每次推理后的提供方。比较仓库锁定的 ORT 1.24.4 + DirectML 1.15.4 和 [Windows ML 2.6.93](https://www.nuget.org/packages/Microsoft.Windows.AI.MachineLearning/2.6.93) 随附的 ORT 1.30.1 + DirectML。沿用现有 ORT API 24，保留[顺序执行和禁用内存模式](https://onnxruntime.ai/docs/execution-providers/DirectML-ExecutionProvider.html)。
- 单独调用 [Windows ML 自包含运行库](https://learn.microsoft.com/en-us/windows/ai/new-windows-ml/distributing-your-app)的执行器目录，仅枚举，不注册或下载执行器。此机列出 OpenVINO、TensorRT RTX、WebGPU，均为 `NotPresent`。随包 CPU 和 DirectML 会话正常，目录列表不能证明实际运行路径。尚未验证自动选择、NPU、额外执行器安装与更新，也未做分发许可审查。新运行库仅用于外部试验。
- [原生入口](../../scripts/inference-study/native.mjs)使用原仓库 LFS 中的 ISNet，输入为 1024 × 1024 的三通道合成张量，包含渐变、纹理和两个不同尺寸的圆。每次有效会话执行两遍。逐项比对原始输出、同后端摘要和相对 CPU 的误差，按 0.5 统计跨阈值的位置。此阈值仅用于检查实验灵敏度，不改生产判据。
- Windows x64、GCC 16.2、四个 CPU 线程。本轮 16 个进程对照（另有一次目录查询），包括两次严格拒绝和 14 个有效会话。CPU 与 DirectML 各按原版、新版、原版、新版交错启动，自动模式两次均使用 DirectML。同后端在两套运行库上逐位一致，DirectML 相对 CPU 的最大绝对差为 0.0000036061。1,048,576 个位置中有 280,684 个前景点，跨阈值 0 个。只验证会话级提供方，未逐算子追踪。
- 设备序号 65535 在严格模式下被拒绝，允许回退时由 CPU 完成。另在已打开的 DirectML 会话中把第一次输入的通道数设为 2，用现有宿主逻辑重建 CPU 会话。错误输入在重试中仍失败，恢复 3 通道后两次推理均与 CPU 对照一致。这覆盖了失败后的恢复，未诱发真实驱动故障。
- 一轮测量中，正常 CPU 会话第二次推理为 860–880 毫秒，进程峰值工作集约 1,114 MiB。DirectML 分别为 30–36 毫秒和 470–476 MiB。错误输入后重建 CPU 的工作集峰值约 1,372 MiB。记录的是进程工作集，未计独立显存峰值。初始化和首次执行另列，不能据此判断 Windows ML 比原版更快。

### WebGPU、WASM 与人像库

[独立研究锁](../../scripts/inference-study/package-lock.json)包含两版 ORT Web、三版 MediaPipe 和 Playwright Core。用 [Web 入口](../../scripts/inference-study/web.mjs)启动独立 Chromium 159，每组新建离线上下文，只响应内存白名单里的本地文件，禁用 Service Worker，拦截其他请求。使用仓库[固定摘要](../../desktop/scripts/build-portrait-pack.py)的两份本地权重，输入是 640 × 640 的合成纹理。共 18 个上下文，每个推理两遍。

| 路径 | 实测与决策 |
| --- | --- |
| YuNet + WASM | 保持单线程、未缩放的平面 BGR。按 3 个步长核对全部 12 个输出的名称、类型、形状、有限值与摘要。ORT Web 1.31.1 相对 1.22.0 134,400 个标量中有 270 个变化，最大绝对差 0.000000059605。模拟隐藏 WebGPU 时，探针在新上下文选 WASM，两版各自与直接 WASM 逐位一致。此选择逻辑仅在研究工具中。 |
| YuNet + [WebGPU](https://onnxruntime.ai/docs/tutorials/web/ep-webgpu.html) | 核对实际请求设备的适配器、逐次计算派发与 12 个 `gpu-buffer` 的读回。两版第二次均有 72 次派发。相对各自 WASM 的最大绝对差分别为 0.0000028611 和 0.0000033379。单轮交错复跑第二次推理含读回约 36–47 毫秒，WASM 为 26–27 毫秒。两组都包含研究插桩，样本有限。旧版用 JSEP，新版用 Asyncify，现有[桌面资源脚本](../../desktop/scripts/portrait-assets.mjs)只复制 WASM 路径所需的 ORT 文件。 |
| [Face Landmarker](https://ai.google.dev/edge/mediapipe/solutions/vision/face_landmarker/web_js) | 沿用 CPU、IMAGE、最多三人、0.6/0.65 阈值。三个版本在无脸输入上均为零人脸。0.10.32 与 0.10.35 在观察期未见外连。1.4.0 在两次独立会话中各尝试一次向 `odml.pa.googleapis.com/v1/log` 发送 POST，均在离线环境被阻断。未保存请求体。在所测版本的公开接口中未找到关闭选项，另见[上游问题 #6407](https://github.com/google-ai-edge/mediapipe/issues/6407)。暂不接入。 |

### 复跑与验收缺口

Node 版本见 [仓库锁定值](../../.node-version)，另需 MinGW GCC、PowerShell 7 和可用硬件 WebGPU 的 Chromium。预先在仓库外备好官方 Windows ML 2.6.93 NuGet 文件、[原始 DLL](../../engine/setup-onnxruntime.ps1) 目录及已核准的原版人像权重目录，分别通过以下环境变量指定。安装依赖与执行模型分开，脚本不下载模型，不操作用户图库。先确认设备空闲。

```powershell
$ErrorActionPreference = 'Stop'
$s = 'scripts/inference-study'
$w = Join-Path ([IO.Path]::GetTempPath()) ("inference-" + [guid]::NewGuid())
New-Item -ItemType Directory -Path "$w/web","$w/weights" | Out-Null
Copy-Item -LiteralPath "$s/package.json","$s/package-lock.json" -Destination "$w/web"
$env:npm_config_cache = "$w/npm"
npm ci --prefix "$w/web" --ignore-scripts --no-audit --no-fund
if ($LASTEXITCODE) { throw 'npm ci' }
$env:STUDY_MODULES = "$w/web/node_modules"
npm --prefix desktop ci --no-audit --no-fund
if ($LASTEXITCODE) { throw 'desktop ci' }
npm --prefix desktop run build:web
if ($LASTEXITCODE) { throw 'desktop build' }
node --test "$s/study.test.mjs" "$s/desktop-assets.test.mjs"
if ($LASTEXITCODE) { throw 'study checks' }
& "$s/prepare.ps1" -StudyDir $w -WinMLPackage $env:STUDY_WINML -Runtime $env:STUDY_ORT
node "$s/native.mjs" $w "$w/native"
if ($LASTEXITCODE) { throw 'native' }
Copy-Item -LiteralPath "$env:STUDY_WEIGHTS/yunet.onnx","$env:STUDY_WEIGHTS/face_landmarker.task" -Destination "$w/weights"
node "$s/web.mjs" $w "$w/browser" $env:STUDY_CHROMIUM
$webExit = $LASTEXITCODE
if ($webExit -notin 0,2) { throw 'incomplete browser study' }
Get-Content "$w/browser/report.json" -Raw | ConvertFrom-Json | Select-Object status,offline
if ($webExit -eq 2) { Write-Warning 'Offline gate rejected. Inspect rows[].blocked.' }
```

- Windows CI 使用 [UCRT64](https://www.msys2.org/docs/environments/)，在 `inference-cpu` 中保留报告及第一组 CPU 合成输出 `0.f32`（含两次重复），保留期 7 天。解压后运行 `node scripts/inference-study/compare.mjs <本机原生结果目录> <归档解压目录>`。先核对模型、合成输入、锁、运行库与两次输出摘要，再统计位变化、最大绝对误差和 0.5 处的翻转数。退出 0 表示逐位一致，2 表示存在实测差异，1 表示证据不完整或不匹配。跨机差异不能直接归因于运行库升级。
- [研究 CI](../../.github/workflows/imaging-inference.yml)检查依赖文件、WASM 校验、拒绝用例和 Windows 的 `--cpu-only` 对照。无 GPU 的 CPU 模式只跑四个进程，不能推定 DirectML 或目录可用。完整复跑检查两份 `report.json` 的检出提交、输入身份、`status=measured` 和逐行证据。退出 1 或未完成均需调查。Web 退出 2 表示采集完整但离线门禁拒绝。观察期包括关闭检测器后的 300 毫秒，未观察到请求不保证长期无外连。
- 沿用阶段 4 的原构建复跑 9 项 CTest 及 1 项丢失注入。两档 API、两种冲印路径的历史 B1 对照共 88 个数组逐位一致。B0 只复核历史回执。无真实人像或整幅 RAW 授权样本，本轮不评判画质。还须在实际 WebView2 和目标硬件核对单人、多人、小主体、逆光、误检漏检、脸部区域、长时内存、设备丢失及离线恢复。B5 与跨设备签收仍开放。

## 阶段 6 · 原生 GPU 时间线

在 [#336](https://github.com/Markhhyu/ClearRoll/pull/336) 的宿主分段之外，用独立构建记录 Vulkan 查询与 CPU 提交、等待，另用干净宿主计量诊断开销。详见[设备能力、实测与重建步骤](GPU-TIMING.md)。[研究 CI](../../.github/workflows/imaging-vulkan.yml)保留原探针和两档 B1 检查，另执行 RAW 离线反例和合成 Vulkan 任务。实拍只在获准的本地外部目录执行。
