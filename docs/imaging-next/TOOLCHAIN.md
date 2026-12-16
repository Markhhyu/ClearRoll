# 下一代成像研究的技术栈现代化

2026-12-16 · [研究计划](README.md) · [执行看板](BOARD.md) · [逐路线签收](WORK.md#route-signoff)

## 目标与边界

以 [7c93b26](https://github.com/Markhhyu/ClearRoll/commit/7c93b26a2ba3a29715628aa6022a7441174cecae) 为升级前的研究对照。保留 [B0 构建与 CTest 回执](../../engine/tools/imaging_next/README.md)、[B1 同机逐位重放](../../engine/tests/imaging_next/baseline/README.md)、B2 四项历史失败、B3 数据限制、B4 计时边界及 B5 逐路线签收。原始构建、历史回执、基准数组和原判据均不重写。技术栈试验与成像候选分开评审。

每个阶段从当时的研究线另开分支。记录直接父提交、依赖锁、工具版本、输入和有效路径。一次改变一个因素，以原环境和候选环境复跑同一批用例。出现缺测或无法解释的差异就停在该范围，保留问题样本，切回原环境复核。产品移植、架构变更、推理方案及发布仍遵循[项目规则](../../AGENTS.md)。

## 路线

| 阶段 | 研究问题 | 验证和停止条件 |
| --- | --- | --- |
| 1 · 独立研发环境 | Python 3.15 研究环境、3.13 对照和 3.14 兼容环境能否从同一份 uv 锁文件重建，执行同一批研究测试？ | 运行下述离线套件、环境记录及 B0/B1 历史复核。漏测、错版、跳过和摘要漂移均需调查。保留 Python 3.13 的公开参考工作流 |
| 2 · 基础依赖 | 复核 Rust 最低版本声明与锁定插件的要求，分别验证 Tauri 补丁、Vulkan Headers 与常规依赖 | Windows、Linux 编译和原生测试，核对窗口、命令、旧库读写和驱动兼容。数据库依赖单独验迁移和恢复。禁止用头文件版本推定设备能力 |
| 3 · 编译与诊断 | 对比 TypeScript 6 与 7、C++20 与 C++23、GCC 与 Clang。评估 CPU/GPU 追踪与构建预设 | 旧编译器 API、架构检查和 ESLint 能继续运行。固定优化选项，验证像素、编译耗时及测点开销。不能用插桩运行推断未插桩性能 |
| 4 · GPU | 保留 Vulkan 1.0/1.2，对比 1.3/1.4 的同步、时间戳、内存及调度能力。混合精度单独立项 | 独显与共享显存分别核对实际功能、驱动、逐阶段差异、设备丢失和回退。保留 float32 主链与节点同步，未实测不提高最低设备要求 |
| 5 · 推理 | 分开验证 Windows ML、原生 DirectML/CPU 回退、WebGPU/WASM 与新版人像库 | 核实离线加载、模型和执行器，验证单人、多人、小主体、逆光、峰值内存、时延与失败恢复。需要授权的实拍和模型包另行核准 |

阶段 1 已合入研究线，阶段 2 正在验证。阶段 3 至 5 的版本将在启动时重新核对。下一代成像的 29 个工作包继续按原编号管理。

## 阶段 1 复跑

[工具目录](../../engine/tools/imaging_next/toolchain/)只供研究使用。Windows AMD64、Linux x86_64 默认使用[标准 CPython 3.15.3](../../engine/tools/imaging_next/toolchain/.python-version)，另测 3.13.14 和 3.14.11。未验证自由线程构建。NumPy、SciPy、Numba 和测试工具的版本及包摘要见 [uv.lock](../../engine/tools/imaging_next/toolchain/uv.lock)。这里不安装公开上游整图参考包，不切换系统 Python，不向桌面程序添加 Python 依赖。

[整图参考工作流](../../.github/workflows/parity.yml)保留 Python 3.13。2026-12-16 用 uv 按该工作流的版本范围逐项解析，在上述两种平台上，`lensfunpy~=1.18.0`、`pyfftw~=0.15.0` 和 `scikit-image~=0.26` 均缺少匹配 CPython 3.15 的稳定版 wheel。复核时对各包分别运行 `uv pip install --dry-run --no-build --no-deps --prerelease disallow --python-version 3.15.3 --python-platform x86_64-manylinux_2_39 "lensfunpy~=1.18.0"`，Windows 使用 `x86_64-pc-windows-msvc`。即使后续具备安装条件，切换前仍须使用同一份上游参考和原判据复核整图结果。

从仓库根目录执行。使用独立终端，准备好三个 Python 解释器和 uv 0.13.16。需要安装 uv 时可在一次性引导环境运行 `python -m pip install --only-binary=:all: --require-hashes -r engine/tools/imaging_next/toolchain/uv-requirements.txt`。下例把环境、下载缓存和回执隔离到新的临时目录。首次同步需要访问 PyPI，之后的检查启用离线模式。

```powershell
$t = 'engine/tools/imaging_next/toolchain'
$out = Join-Path ([IO.Path]::GetTempPath()) ("imaging-" + [guid]::NewGuid())
New-Item -ItemType Directory -Path $out -ErrorAction Stop | Out-Null
$env:UV_CACHE_DIR = "$out/uv"
$env:UV_PYTHON_DOWNLOADS = 'never'
$env:RUFF_CACHE_DIR = "$out/ruff"
foreach ($v in '3.15.3', '3.13.14', '3.14.11') {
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
