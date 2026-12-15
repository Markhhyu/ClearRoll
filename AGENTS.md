# AGENTS.md — ClearRoll 协作手册

ClearRoll 是 Windows / Linux 桌面胶片暗房，日常在 Windows 上开发。版本号以 `desktop/package.json` 为准。

**接手任务时**，先看工作树与文件归属（§5），再按改动范围选择验证（§3）和确认方式（§7）。只读咨询不改代码。提交、合并、打包、发布分别按维护者已给出的授权执行。

- 从 [文档导航](docs/README.md) 找入口。桌面端以 [宿主协议](desktop/HOST-PROTOCOL.md)、[前端分层](desktop/docs/ARCHITECTURE-RULES.md) 和 [Windows 移植说明](WINDOWS-PORT.md) 为准。
- [架构说明](ARCHITECTURE.md) 的 §1–§3、§7.7 分别用于成像原理和各显示区域的一致性。§8 可追溯历史实验，引用结论前对照当前 Vulkan 实现。旧 Swift / Metal 界面说明不适用于当前桌面端。
- 构建与测试查 [验证清单](docs/VERIFY-CHECKLIST.md)，打包与发布查 [发布手册](docs/RELEASE-RUNBOOK.md)。机器路径、硬件和代理只写本地未入库的 `AGENTS.local.md`（如有）。

## 一、核心原则

### 1. 成像参数要有来源

特性曲线、密度、RMS 颗粒度、偶合器、光晕 PSF、滤色片和扫描参数都要能追溯。优先查厂商数据表，再查论文、已验证模型、行业标准（ISO 6、5800、6846、SMPTE、Cineon）、spektrafilm 参考实现和相关开源项目。按 [数据来源](engine/resources_product/NOTICE.md) 的格式记录依据和方法。估算模型标注 `estimated`。与上游的已知差异必须有名称、原因和回归验证。

### 2. 按成像阶段修复问题

场景动态范围压缩在胶片前处理，输出余量在放相后处理，最终观感由 Layer 2 调整。禁止修改实测胶片或相纸数据来掩盖其他阶段的问题。

### 3. 核心能力要能由 Agent 操作并验证

先确认现有接口能否执行操作、读回状态并验证结果。覆盖不足时补齐对应层，已有路径足够时复用并补回归测试。

| 改动 | 必须同步的内容 |
| --- | --- |
| 宿主通信、参数或能力声明 | 按影响同步 §2 的协议、类型、`params_schema`、握手与两端测试。 |
| 图像编辑、审片、参数对比、导出等核心操作 | 保证自动化能执行并读回关键状态。涉及桌面交互时检查测试桥，涉及可脚本化业务时同步 `desktop/agent/` 的 CLI、MCP、`schema.ts` 和测试。 |
| 仅布局、文案、焦点或控件交互 | 用现有界面测试、可访问名称或稳定的 `data-testid` 覆盖。没有新增业务语义时，无需扩展宿主协议或 CLI/MCP。 |

- 桌面测试桥在 `desktop/src/app/testBridge.ts`，通过 `CLEARROLL_TEST_BRIDGE=1` 启用。需要时补非模态操作，使用 `window.__CLEARROLL_TEST__.getState()` 或 `getFullSidecar()` 读取状态。
- 用像素、直方图、文件内容或明确状态断言。关键流程接入 `desktop/scripts/live-verify.mjs` 或 `scripts/agent-verify.mjs`，同步有关文档入口。核心操作缺少可复跑的验证路径时不合入。
- 使用隔离的 `CLEARROLL_TEST_DATA_DIR`、临时 `APPDATA` / `LOCALAPPDATA` 和 `WEBVIEW2_USER_DATA_FOLDER`。优先用合成样张，实拍验证仅使用获准的样片，原片只读，涉及写入的测试使用隔离副本。不得污染真实图库、上传或提交私人样片。

## 二、仓库结构与关键边界

- `desktop/` 是 Tauri 2、React 19 与 Rust 桌面端。它通过管道调用 `engine/host/` 的 `clearroll-host`，由宿主处理 LibRaw 解码与图像文件输出。智能消除使用独立的 `clearroll-inpaint-worker`。应用运行不依赖 Python。
- 胶片渲染只走 C++20 和 Vulkan Compute（`engine/src/pipeline/pipeline.cpp`）。Linux CI 的 lavapipe 运行同一条管线。主体分割独立使用 ONNX Runtime，**BiRefNet Lite 与旧版 ISNet 可共存，但同时只能启用一个**。Windows 自动模式优先 DirectML，失败可回退 CPU。桌面端在「设置 → 渲染 → 本地 AI 推理 → 加速后端」选择。未显式配置后端的独立宿主可用 `CLEARROLL_ORT_EP=cpu`（兼容 `SPEKTRALAB_ORT_EP`），从 `subject segmenter` 日志核对实际模型和后端。
- [宿主查找](desktop/src-tauri/src/host.rs)依次检查显式模拟模式 `CLEARROLL_MOCK_HOST=1`、指定目录 `CLEARROLL_HOST_DIR`（两者兼容旧 `SPEKTRALAB_` 前缀）、随包宿主、检出目录。指定目录无效会报错。逐层查找检出目录时，Windows 调试版先查 `build/windows/engine/host/`，再查本平台 `build/host-<os>-x64/`。
- CMake 将 `engine/resources/` 的预烘焙数据与 `engine/resources_product/profiles/` 合用。调试着色器可用 `engine/tools/watch_vulkan_shaders.py` 和 `CLEARROLL_SHADER_RELOAD_DIR`，写入独立构建目录。
- **共享资产**：`assets/FilmStocks/` 是桌面和 CLI/MCP 的胶片目录与封面单源，由 `scripts/gen-stock-catalog.py` 从引擎 profiles 和入库封面生成。`scripts/bundle-licenses.sh` 更新 `assets/Licenses/`，供桌面和宿主打包。
- **Cineon、图标和翻译**：CMake 从 `assets/DI/` 打包 Cineon LUT；`desktop/scripts/gen-icons.mjs` 从 `assets/icons/` 读取图标图层；双语 keyed 文案维护在 `assets/i18n/`。
- 通信字段变更在同一提交同步 [API 说明](API-SPEC-callable-render-service.md)、[宿主协议](desktop/HOST-PROTOCOL.md) 与 [TypeScript 类型](desktop/src/shared/protocol.ts)。用实际响应核对 `hello`、`capabilities` 与参数结构。

## 三、构建与验证

### 1. 按改动选择检查

下列命令从仓库根目录运行。跨模块改动取各行并集。直推或提 PR 前都要运行仓库基础检查及受影响的检查，发版另按发布手册完整验收。

```powershell
node scripts/check-versions.mjs
node scripts/check-hygiene.mjs
node --test scripts/guardrails.test.mjs
```

| 范围 | 验证要求 |
| --- | --- |
| 文档、说明和截图 | 核实事实、示例、链接与渲染。脚本帮助文字还要检查语法和实际输出。 |
| 前端与交互 | `npm --prefix desktop run check` 包含类型、ESLint、严格架构、Knip 文件检查和 Vitest。按影响补跑 Playwright 或真机套件。 |
| CLI / MCP | `npm --prefix desktop run build:agent`，验证受影响的命令、参数与读回结果，涉及宿主时跑相应真实宿主测试。 |
| Rust、桌面壳 | 执行下列 Clippy 和 Rust 测试。进程、协议、迁移、缓存变更补对应集成验证。 |
| 引擎、宿主、着色器 | 依[验证清单](docs/VERIFY-CHECKLIST.md)构建受影响目标并跑 CTest。成像变化补物理及参考图对照，显示与解码变化遵守 Trap 23、33。 |

```powershell
Push-Location desktop/src-tauri
try {
    cargo clippy --locked --all-targets -- -D clippy::correctness -D clippy::suspicious -D clippy::perf
    if ($LASTEXITCODE) { throw 'Clippy 失败' }
    cargo test --locked
    if ($LASTEXITCODE) { throw 'Rust 测试失败' }
} finally { Pop-Location }
```

### 2. Windows 本机环境

MinGW 构建在当前 PowerShell 会话内调用 `engine/build-windows.ps1`，数组参数不要跨 `pwsh -File` 传递。CI 的 MSVC 作业关闭宿主构建，Windows 安装包宿主由 Linux MinGW 交叉编译。Python 工具使用 `py -3` 或已确认的虚拟环境解释器，避开 WindowsApps 占位程序。

### 3. 核实测试范围

- 引擎用 `ctest --test-dir build/windows -N` 查看本次配置的用例。浏览器用 `npm --prefix desktop run test:e2e -- --list` 查看当前用例。列出用例不代表执行通过。
- `node scripts/agent-verify.mjs --help` 查看编排入口。物理脚本清单由 `PHYSICS_SCRIPTS` 和所选模式决定。核对 `verify-report.json` 中的通过、失败和跳过项。缺少真实宿主或应用时，即使使用 `--mode full` 也可能跳过。
- 在直推到 `main` 的提交或 PR 最新提交上核对实际作业。按触发条件检查 Desktop、仓库规范、CodeQL、引擎对照和 ASan / UBSan 等结果。不得用旧提交、模拟宿主、零用例或跳过的作业证明功能已验证。

### 4. 五层验证入口

1. 引擎物理层用 CTest、`engine/tests/*.py` 和 `engine/tools/film_ab_review.py`。
2. 宿主协议层用 `.github/scripts/host_hello.py`、`desktop/src/export/realhost.test.ts` 和 `desktop/agent/smoke.py`。
3. 桌面层用 §3.1 的静态检查、单测及 `desktop/tests/e2e/`。
4. 真机层用 `node desktop/scripts/live-verify.mjs --help` 选择套件。`--suite all` 以 `ALL_SUITES` 为准，另有单独运行的专项。模拟网页只验证界面与状态。
5. 统一编排与用户级操作见 [Agent 验证脚本](scripts/agent-verify.mjs)和 [CLI / MCP 指南](desktop/AGENTS-CLI.md)。

### 5. 真机证据

涉及交互手感、显示、渲染或 AI 画质时，按 §7 用真实桌面程序验收。记录实际宿主、样张条件、关键参数和结果。模拟数据只能证明相应逻辑，不能代替真实渲染或设备实测。

## 四、踩过的坑（Traps）

> 保留历史编号和代码引用。条目中的机型、参数和实测值对应当时的条件，复测时记录当前环境。

- **Trap 1（默认非确定性）**：`glare` 每次运行使用无种子随机场，两次相同配置渲染可差达 `0.042`。做逐像素对比或回归验证时，必须开启 `debug.deactivate_stochastic_effects = true`（或同时关掉 `glare` 和 `grain`）。怀疑引入 bug 前先跑两遍确认可复现。
- **Trap 2（实测 profile 含 NaN）**：如 Portra 400 的 `channel_density` / `base_density` 在 UV/IR 波段含 NaN（表示无实测数据），不可随意报错丢弃或改值，必须在构建光谱常量阶段将其透射率置零（见 `engine/src/core/spectral.cpp`、`json.cpp`）。
- **Trap 6（`float16` 不是免费的）**：IEEE 754 `fp16` 最小次正规数约 `5.96e-8`，会导致 `log10(max(raw, 0) + 1e-10)` 的 `1e-10` 下溢成 `0` 进而产生 `-inf`；实测光谱核用 fp16 存储相对误差达 `2.7e-3`。胶片主链保持 `float32`，不要为了省显存直接降精度。
- **Trap 8（颗粒分布必须检偏度）**：近似噪声模型哪怕 RMS（二阶矩）误差在 0.14% 内，若把偏度（skewness，三阶矩 `1/sqrt(mu)`）压扁成 0，暗部与高光颗粒质感会完全失真。验证颗粒等价性必须同时检查三阶矩。
- **Trap 9（分块边缘）**：独立的逐像素颗粒采样不需要邻域。`grain_blur`、微结构等空间滤波的分块边缘要覆盖实际核的有效半径。历史约 `4 px` 只适用于对应配置，改变尺度或核后要对照整图验证接缝。
- **Trap 11（色彩 bug 静默且易被同质测试漏掉）**：色彩链路出错通常不崩溃、甚至能出“看起来像照片”的错图。不要只喂线性输入测参考图，必须测**表示不变性**（同一场景的不同编码/位深输入应渲染一致）。
- **Trap 12（入口即场景线性契约）**：`preprocess` 之后整条管线假定输入为**场景线性 ProPhoto RGB**（见 `desktop/HOST-PROTOCOL.md`、`engine/host/image_io.hpp`）。绝不可把传递函数解码推迟到 `upsample` 内部；外部修图软件带影调曲线导出的 TIFF 不可逆，不要尝试做适配层。
- **Trap 13（光谱上采样紫色盲区）**：`RGB → 光谱 → XYZ → RGB` 往返在紫色/蓝紫波段有结构性误差（均值约 3.07 dE，向蓝偏移约 6°），源于三通道重建双峰光谱的欠定性，非代码缺陷，勿强行修改曲线去“修”紫色。
- **Trap 15（纯重构也可能破坏 wire 契约）**：代码搬移可能悄悄漏掉 `hello` / `capabilities` 字段。凡改动 `engine/host` 返回结构，必须 diff 实际输出并同步检查 `desktop/src/shared/protocol.ts` 与双方测试。
- **Trap 16（无效守卫反模式）**：警惕“只在绕过或关闭该功能的配置下才通过的测试”（例如在关闭颗粒的 LUT 模式下测试颗粒开关）。每次看绿灯都要反问：测试输入是否真正触发了被测分支？
- **Trap 17（开发机不是干净基准）**：GPU 负载波动会让同一份代码耗时相差甚远。测性能必须**同一次会话内交错测量（A/B/A/B）**，注明显卡型号与后台负载；速度与正确性分开汇报。常用计时开关：`SPEKTRAFILM_NODE_TIMINGS=1`、`SPEKTRAFILM_DECODE_TIMINGS`、`SPEKTRAFILM_TRANSFER_TIMINGS`、`SPEKTRAFILM_RAW_LEGACY_PACK=1`。
- **Trap 18（渲染慢不是退回 CPU 胶片引擎）**：胶片无 CPU 路径。若渲染异常慢，优先核对：① `hello` 的 `backend.api == "vulkan"` 且 `render_core == "native-vulkan"`；② 中间显存缓冲是否正常复用（`gpu::BufferRef` + 节点边界 flush，反复渲染池子是否持续增长）；③ `core/setup_cache.hpp` 缓存是否命中；④ RAW 是否走了融合装箱且未重复上传。
- **Trap 19（释放 ≠ 空闲，禁止删节点边界 `flush`）**：缓冲引用计数归零不代表已录制的 GPU 指令已读完它；立刻复用会导致无报错静默画错。**严禁**为了提速删除 `pipeline.cpp` 中 `SPK_NODE` 宏及 `blur.cpp` 中 `Blur::mixture` 的 `gpu_->flush()`。当前 `vulkan_gpu.cpp` 默认走带自适应线程预算的批处理提交（`sync_dispatch_ = false`，详见 Trap 36），仅当显式设置 `SPEKTRAFILM_VULKAN_SYNC_DISPATCH=1|true` 诊断开关时退回单 dispatch 提交。
- **Trap 20（Shader 矩阵转置约定不同）**：`spk_tc_b`、`spk_cam16ucs_compress` 要求行主序 `M`；`spk_matmul3`、`spk_cctf_encode_matrix` 要求转置 `M^T`。务必使用 `pipeline.cpp` 中的 `row_major()` 与 `transposed()`，写反会造成类似调色偏差的静默色偏。
- **Trap 21（放相灰平衡刻意使用 sRGB）**：`core/printing.hpp::kMidgrayProbeColourSpace` 刻意沿用 `"sRGB"` 评估中灰，而非 `io.input_color_space`。擅自“修复”会使 93% 以上像素偏移 2 个码值并打破上游 parity。
- **Trap 22（两个 wire 参数与直觉不符）**：① `camera.lens_blur_um` 在上游 Python 引擎中恒被裁剪（C++ 生效，属于已知并锁定的 parity 差异）；② `dir_couplers_amount` 超过约 `1.736`（Portra 400）会导致逆曲线非单调，前端滑块上限需受此约束（见 `desktop/src/shared/params.ts`）。
- **Trap 23（`ctest` / parity 全绿 ≠ 画面正确）**：底层单元测试不走真实 RAW 解码、方向翻转与桌面窗口绘制（曾出现整图上下颠倒而 27/27 parity 全绿）。涉及显示与解码的改动必须过 `desktop/src/shared/surfaces.test.ts` 并在真机应用里看图确认。
- **Trap 24（测试必须隔离持久化设置）**：依赖应用设置的测试不得读写本机共享存储，必须注入临时 `Storage`（见 `desktop/src/state/settings.ts`），防止用例之间串味或受开发者本机状态污染。
- **Trap 26（核对实际执行）**：常规纯 Markdown PR 的 Desktop 工作流通常只运行 `Select jobs`，仓库规范与 CodeQL 仍可执行。缺样张、CTest 零用例或启用模拟宿主也可能正常退出。核对实际执行范围和通过、失败、跳过数。
- **Trap 27（画布内绘制的 UI 颜色须匹配纹理色彩空间）**：任何直接画进画布纹理的纯色（背景留边、蒙版叠加色等）必须先编码到该纹理当前色彩空间（sRGB / Display P3 等），不要照搬旧 macOS ProPhoto/ROMM 硬编码数值。
- **Trap 28（客户端与测试不得硬编码引擎输出色域）**：必须读取 `open` 返回的 `output_color_space` / `params.io`，禁止假设固定为 sRGB 或 ProPhoto（见 `desktop/HOST-PROTOCOL.md`）。
- **Trap 30（`exposure_compensation_ev` 移底片不移相纸亮度）**：放大机自动按曝光补偿重定印相时间，因此 `exposure_compensation_ev` 改变的是场景落在特性曲线上的位置（反差、趾部/肩部），而非成品亮度；调整成品亮度用 `enlarger.print_exposure`。做对照实验时不要拿 Exp. Comp. 当增益。
- **Trap 31（彩色宽容度远窄于影调宽容度）**：Portra 400 + Endura 影调宽容度约 5.66 档，但彩色有效范围仅约 4.2–4.4 档；低于约 `-3.5 EV` 乳剂已未记录色彩，强拉暗部只会得到发灰的亮部。
- **Trap 32（单键快捷键不得抢占聚焦输入框）**：`←/→`、`C/V/H` 等无修饰单键快捷键**禁止**注册为原生菜单 accelerator，必须经 `desktop/src/windows/keys.ts` 的 `isTypingKey` 在输入框聚焦时放行（见 `keys.test.ts` 与 `desktop/tests/e2e/editor.spec.ts`）。
- **Trap 33（单元测试全绿 ≠ 所有界面表面一致）**：规则——**每一个展示照片的表面（画布、导航器、直方图、导出、胶片条裁切框）都必须与画布当前裁切和旋转一致**。新增展示表面或读数必须在 `desktop/src/shared/surfaces.test.ts` 中加裁切 + 90° 旋转对照用例。
- **Trap 34（批量导出期间锁定当前帧切换）**：任何会替用户切换或修改当前打开帧的新入口，必须检查 store 中的 `batchExporting` 锁（见 `desktop/src/state/session.ts`、`filmActions.ts`、`geometry.ts`、`history.ts`、`clipboard.ts`）；但批次内部 `select` 本身不能被锁。
- **Trap 35（编辑记录与原片隔离）**：`desktop/src-tauri/src/files.rs` 将编辑记录保存在 `%APPDATA%\app.clearroll.desktop\Sidecars\<name>-<sha256[:16]>.spektra.json`，用文件指纹辅助重命名后的匹配。`legacy_migration.rs` 负责旧应用目录迁移，首次读取时兼容原图旁的旧 `.spektra.json`。自动保存、缓存和测试不得写入原片目录。用户主动发起的重命名、照片导出或 XMP 导出按各自的路径及冲突规则处理。
- **Trap 36（GPU 提交预算与设备丢失）**：保留 `vulkan_gpu.cpp::adapt_batch_budget` 按实测提交耗时调整预算，以及 `dispatch()` 对长任务的切分。慢卡（设备本地堆小于 6 GiB 或非独显）从 8 M 线程起步。2026-12 的 Quadro K620 全尺寸测试中，固定 96 M 会触发设备丢失。不要把该机结果当成所有驱动的固定超时阈值。发生 `VK_ERROR_DEVICE_LOST` 后，宿主退出并由桌面端监督重启。

**已归档的历史编号（仅留号保引用，不再生效）：**
- `3 / 4 / 5 / 10`：旧 Python / Numba / MLX / skimage 历史；`14`：旧 macOS bundle 资源回退（见第二节宿主查找顺序）；`25`：Swift `@Observable didSet` 递归；`29`：macOS `kCGImageDestinationEmbedThumbnail`。
- `7`：旧 `colour-science` 隐式 float64 历史；**保留 1 点注意**：`engine/src/core/colour.hpp` 引用了它——不要把同色域 CCTF 中的近似单位 CAT02 矩阵优化掉（会偏移 `3.8e-4`）。

## 五、协作约定与硬红线

### 多会话与 Git

1. 开工先核对 `git status -sb`、`git worktree list`、主线提交、相关 PR 和文件归属。并行改动使用独立分支及工作树，隔离构建、测试、缓存和输出。涉及同一文件时先核对差异和职责，避免覆盖其他会话的工作。
2. 不切换、重置、暂存或清理其他会话的工作区。只暂存本任务文件，提交前检查暂存差异。更新本地主线时先确认工作区干净且可快进，有本地独有提交或冲突时保留现场。
3. 只使用仓库已配置的 `git config user.name` 和 `git config user.email`。禁止修改身份、用命令行参数或环境变量覆盖、填入占位身份。因身份缺失无法提交时，停止提交并告知维护者。
4. 维护者交办的文档、文案、小改动和小范围修复按 §7 检查后直接推送到 `main`，不提 PR。单次任务另有交付要求时以该要求为准。单纯查询、评审或讨论不产生提交。

### 推送后的本地清理

直推 `main` 成功或 PR 合并后，必须在本次交付内完成以下收尾，无需维护者再次提醒。仅推送开发分支、PR 尚未合并时，保留分支和工作树。

1. 运行 `git fetch origin --prune` 清除失效的远端跟踪引用，核实交付内容已进入 `origin/main`。本地 `main` 干净且可快进时同步到最新主线。
2. 核对 `git branch -vv`、`git worktree list` 和分支最新指向，用 `git merge-base --is-ancestor <分支> origin/main` 确认本任务临时分支已完整合入。检查未跟踪及忽略文件，保护样片、实验结果、安装包和共享依赖链接。保留主线、研究与存档分支、其他会话的工作区，以及仍在使用、未合入、归属不明或指向有变化的对象。
3. 在保留的工作树中用 `git worktree remove` 移除本任务已闲置且干净的临时工作树，再用 `git branch -d` 删除对应本地分支。没有关联工作树时直接清理分支。禁止强删，远端分支需另获授权才能删除。清理后复查分支与工作树，若本任务有遗留，说明保留原因。

### 工程与数据保护

- 注释说明原因和实测条件。前端使用 React 与 TypeScript，跨线程状态由 Rust 管理。C++20 的 ABI 边界保持 `noexcept`。修复回归先在旧代码复现，再验证修复，提交信息记录实际检查。
- 界面变化与 `screenshots/` 不符时在提交中说明。替换 `Screenshot_English.webp` 或 `Screenshot_ZH_HANS.webp` 前先征询维护者。禁止重采样 1:1 颗粒样图。
- 执行 §1 的来源与可测试性要求。保护 81 × 5 nm 光谱网格、实测数组、对数曝光轴、中灰探针和节点边界 `flush`（Trap 19、21）。`engine/tests/parity_upstream.py` 的浮点误差与离群比例上限分别为 `3e-5`、`1e-5`，不得改为 float32 epsilon。
- 依赖须兼容 GPL-3.0-or-later。胶片、相纸配置和冲印 LUT 保留 CC BY-SA 4.0 独立署名，见[来源与致谢](docs/CREDITS.md)。
- 高频指针、滚轮和拖动路径避免逐事件触发 React 更新、全局状态写入、同步布局测量或全量 SVG 重建。用 Canvas 或 DOM 变换做局部预览。结束时才提交的交互须验证移动期间零全局写入。确需实时联动的交互须节流，并测试更新频率和最终值。
- 变更 AI 模型或后处理且可能改变画质时，使用远景小主体、多人、复杂背景、逆光、高像素 RAW 等真实难片，提供对照供维护者目视确认。纯缓存或调度优化也要用固定输入、参数和种子验证像素、复用、耗时、取消和超时。发现画质变化时按画质改动验收。
- 子进程必须有超时、父进程异常退出回收（如 Windows Job Object）和统一 stderr 日志。磁盘缓存和日志有容量上限或轮转策略。
- 修改 `main.cpp`、`session.ts`、`RightRail.tsx`、`Canvas.tsx` 等大型文件时，按职责抽出本次涉及的模块。避免无关重构或机械按行拆分。

### 检查、集中打包与发布

- **日常修复**按改动范围运行检查。普通 PR 和分支推送不生成安装包。未经维护者明确要求，不在本地或 CI 逐项打包。
- **测试包**在一批修复合入后，按获准的提交、平台和构建位置集中生成。优先复用已验证的同一提交产物。手动工作流选择 `package_target`，保持 `publish_windows=false`。测试包授权不包括打标签或发布。
- **正式版与预发布**均需维护者明确授权。此前不得改版本号、写正式发布条目、推送版本标签、创建或发布 Release、触发 `publish_windows`。推送 `v*` 标签会构建两端安装包，预发布开关另有发布行为。
- 获准后按[发布手册](docs/RELEASE-RUNBOOK.md)和 [RELEASES.md](RELEASES.md) 逐项执行。用版本脚本同步 **6 个文件、7 处版本值**，运行版本与卫生检查、桌面和 Rust 测试。引擎变更要重编宿主及着色器并跑 CTest。
- 发布说明以 `RELEASES.md` 为准，按 **语言 → 变更类型 → 功能大类 → 具体条目** 排版，参考 4.0.1。中文在前、英文在后，分别使用 `### 中文` 和 `### English`。每种语言先用一小段概括本版最重要的变化，不重复放语言导航。
- 变更类型按 `#### 新增功能`、`#### 体验优化`、`#### 问题修复`、`#### 其他变更` 排列，跳过没有条目的类型。四级标题顶格。中英文功能大类都用五级标题，在 `##### ` 后加一个 `&emsp;`，让标题右移一格，如 `##### &emsp;选片和修图`、`##### &emsp;Photo selection and editing`。功能大类随本版内容调整。实验项放在「其他变更」下，明确哪些能力仍处于实验阶段。
- 每条写清用户能做什么、操作入口或修复后的表现。合并同一件事的相近改动，条末列出所有对应 PR 链接。直接推送的改动用短 SHA 链接到对应提交。中英文保持相同的分类、条目顺序和链接，各自覆盖上版以来的全部合入 PR 和直推改动。
- 按[发布手册](docs/RELEASE-RUNBOOK.md)用 Python 将 `scripts/release_notes.py` 的输出直接写为 UTF-8 字节文件。发布前核对两种语言的摘要、标题层级、换行和 PR 覆盖，发布后回读 GitHub 正文，确认末尾条目完整。
- 正式版标签为 `vX.Y.Z`，标题为 `ClearRoll X.Y.Z`。先核对草稿、安装包、SHA-256、宿主及消除工作进程。按获准的附件清单逐项验收，模型另查 ZIP、校验文件、来源、许可和签名索引。发布后用 `gh release view` 回读状态、正文、全部附件，并验证更新与下载。

## 六、交付汇报

篇幅跟着风险走。说明完成结果、实际验证和剩余风险，区分本地修改、已合并、已打包和已发布。

- 咨询、文档和小修复用简短结论，附必要的文件、PR 或测试结果。无需强套三个标题，也不用列出与改动无关的测试。
- 涉及画质、性能、数据安全、发版或验收未完成时，列出实际操作与数字、未验证项及原因、具体复核步骤和预期现象。能自行完成的验证先完成。
- 自动生成的详细验证报告保留三段结构。不得把跳过、仅收集用例或模拟结果写成真机通过。

## 七、需求确认与交付流程

1. **先界定范围。** 需求明确、风险可控的常规功能、缺陷修复、文案和文档可按已有授权直接做。复杂需求先简述目标、边界和验收方式，不限篇幅。
2. **遇到新风险先确认。** 引入新的 AI 推理或后处理方案、改变成像模型、调整高频交互架构、改变子进程生命周期，或扩大联网、数据写入与删除范围时，先说明影响、保护措施和验证方式，获确认后实施。维护者已明确批准相同范围和方案时直接继续。只有范围扩大、风险变化或出现新的关键取舍才重新确认。
3. **选择交付方式。** 纯文档、文案、局部界面调整和范围明确、风险低的小改动与修复默认直推 `main`，不提 PR。较大功能、跨模块重构和涉及第 2 条风险的改动走 PR。按影响范围判断，不按行数硬切。每个 PR 聚焦一个可独立验收的目标，500–800 行作为拆分提醒。仅在多项改动互相依赖、需要共同验收时用集成分支，先定共享契约，再合入实现并跑组合验证。
4. **提交前验证。** 按 §3 运行相关检查。交互、画质、AI 分割或消除变化需提供约两分钟的真机复核步骤，用隔离的真实大 RAW 在应用内验证。画质变化还须满足 §5 的对照要求。缺少必需的环境或确认时说明阻塞，继续能独立完成的工作。
5. **直接推送。** 先刷新 `origin/main`，确认待推送的提交只包含本任务改动。并行开发仍在独立工作树完成，可从该工作树用 `git push origin HEAD:main` 快进主线。若远端已前进，先在本任务工作树整合最新主线、复查差异并重跑受影响检查。禁止强推。若仓库保护规则要求 PR，按规则提 PR。
6. **通过 PR 合并。** 确认目标分支、PR 最新提交、实际执行的 CI 作业和评审要求。失败、仍在运行或缺少必要检查时不合并。提交变化后重新核对。已获准测试通过后提 PR 并合并时，无需逐步重复确认。
7. **交付后核对。** 直推和 PR 合并后都要核实远端主线、查看实际触发的 CI 结果，并按 §5「推送后的本地清理」同步主线、清理本地临时分支及工作树。打包与发布单独处理。
