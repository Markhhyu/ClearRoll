# ClearRoll 验证清单与 CI / 环境对照（Verify Checklist）

按 [AGENTS.md](../AGENTS.md) 第三节选择检查，按该手册第六节记录验证结果和复核方法。

---

## 一、依赖版本与本机 / CI 差异对照

### 1. 已验证通过的依赖目录布局（`<deps>`）
- `Vulkan-Headers`：标签 `vulkan-sdk-1.4.363.0`，commit `6802bb4733b63ed5efd3adb308a6c885ef180ea1`（与 CI 锁定一致）
- `glslang-16.7.0`
- `LibRaw-0.22.3`
- `export-codecs`：`libjpeg-turbo 3.2.1`、`libpng 1.6.59`、`zlib-ng 2.3.3`、`nasm-2.16.03`（构建显式指定此 NASM，不用 `PATH` 上的新版）
- `input-codecs/install`：OpenEXR `3.5.5`、Imath `3.2.3`、libheif `1.23.7`、libde265 `1.1.3`、lcms2 `2.20` 等
- `lens-codecs/install`：lensfun
- `onnxruntime/win-x64`：`engine/setup-onnxruntime.ps1` 拉取的 DirectML 版 ONNX Runtime 1.24.4 + `DirectML.dll` 1.15.4

### 2. 本机 Windows 与 CI 的关键差异（以 `.github/workflows/desktop.yml` 为准）

| 项目 | 典型本地 Windows 开发环境 | GitHub Actions CI |
| --- | --- | --- |
| **CMake** | 可能为 4.x（如 WinLibs 4.4.4） | 使用 runner 预装 CMake（含 4.x，根与子目录已声明 `VERSION ...3.31` 策略范围） |
| **引擎与宿主** | MinGW Makefiles + GCC（带静态 `libgomp.a` 与 `-DSPEKTRALAB_STATIC_RUNTIME=ON`），同时编宿主 | MSVC 作业用 Ninja + MSVC 且 `-DSPEKTRALAB_BUILD_HOST=OFF`；安装包里的 `clearroll-host.exe` 由 Linux MinGW-w64 posix 交叉编译（`engine-windows-cross`） |
| **Rust 工具链** | 可能默认 `stable-x86_64-pc-windows-gnu` | `desktop-windows-msvc` 显式 `--target x86_64-pc-windows-msvc`；`package-windows` 默认 msvc |
| **Node.js** | 建议与仓库根目录的 [.node-version](../.node-version) 一致 | 桌面与仓库检查工作流共用该文件固定的 Node 26 LTS。Node 用于构建与测试，安装包内的 CLI 为 Rust 原生程序。 |
| **Vulkan 头文件** | `vulkan-sdk-1.4.363.0` + `glslang 16.7.0` | 完全一致；不链接 Vulkan 加载器，由 `volk` 运行时加载 `vulkan-1.dll` |
| **Python** | 建议用 `py -3`（避开 WindowsApps 占位 `python`） | `.github/workflows/parity.yml` 固定 **3.13** |

---

## 二、PR 上的 CI 工作流触发规则（防 Trap 26 假绿）

检查 PR 状态时，必须核对**这次改动实际触发了哪些作业**，不要只看总状态是绿的：

1. **Desktop (Linux, Windows)**（`.github/workflows/desktop.yml`）：目标分支为 `main` 或 `Windows_Linux` 时必跑 `Select jobs`。
   - **仅改 `.md` 文档**：`frontend` 和 `safety_net` 均为 `false`，仅跑 `Select jobs`，**未测试应用**。生成测试清单也不等于执行用例。
   - **日常 PR 和分支推送**均跳过 Windows、Linux 安装包和仅供打包的宿主归档。即使无法读取变更列表，也只扩大测试范围。
   - **引擎和原生检查**由 `.github/scripts/ci-changed-paths.sh` 的 `safety_net` 控制。涉及引擎、Tauri、导出等路径时，继续跑 Linux/lavapipe 引擎、Windows MinGW 交叉构建和 MSVC CTest。没有 Linux 安装包时，Linux 引擎作业用调试程序跑 CLI/MCP 对照。
   - **前端检查**由 `frontend` 控制。改动桌面代码时，跑 `Frontend checks` 和 `Rust library tests (Windows x64, MSVC)`。
   - **集中实测**时按[打包操作手册](RELEASE-RUNBOOK.md#集中打测试包)手动选择平台。检查对应的 `Package` 作业和产物。推送 `v*` 标签仍自动构建两端安装包。
2. **Repo Hygiene & Guardrails 和 CodeQL** 在以 main 为目标的普通 PR 上独立执行，包括文档 PR。
3. **Windows build**：仅改动 `engine/**`、`CMakeLists.txt` 或该工作流时跑（MSYS2 MinGW 干净编译，`-SkipTests`，无 Vulkan 设备）。
4. **C++ Sanitizers (ASan + UBSan)** 在目标为 main 且改动 `engine/**`、根 CMake 文件或该工作流的 PR 上执行。
5. **Engine parity (public Python reference)**：在目标分支为 `main`（以及遗留的 `Windows_Linux`）且改动 `engine/**` 的 PR 上跑（Linux lavapipe，`--size 256`），另有每日 UTC 03:17 的 schedule 整图回归。
6. **Planning reminders** 在目标为 `main` 或 `research/**` 的 PR 及两条主线推送时运行。查看 [工作流](../.github/workflows/plan-sync.yml) 摘要和警告。提醒不阻断提交或合并，不改变原有检查。

<a id="plan-sync"></a>

### 提交前核对规划和台账

在仓库根目录运行。首次启用只需安装一次，同一克隆的工作树共用该钩子。未引入检查脚本的分支会跳过。安装器不更改 Git 配置，不覆盖现有 `pre-commit` 或自定义钩子目录。已有钩子时可单独运行第二条命令。停用前先确认本地钩子仍是安装器写入的原文，仅移除这一份。

```powershell
node scripts/check-plan-sync.mjs --install-hook
node scripts/check-plan-sync.mjs
node --test scripts/check-plan-sync.test.mjs
```

- **本地**只查暂存区，包括删除和改名。未暂存的修改不能抵消提醒。要核对同一分支的多笔提交，刷新目标后用 `node scripts/check-plan-sync.mjs --base origin/main`。研究线改用 `origin/research/imaging-next`，串联 PR 用实际目标。范围从共同祖先到当前暂存区。
- **CI** 用 PR 目标提交与 GitHub 预合并结果对照。修改 PR 正文也会重查。主线推送比较推送前后的完整范围。只读运行，不发评论。看到“未完成检查”时手动核对基线和文件清单，不能按零提醒签收。
- **产品**核对桌面、引擎、胶片资源和验收工具与 `PRODUCT.md`、`QUALITY.md`、`RESEARCH.md` 或 `LEGACY.md`。单改交付统计、专项文档或摄影用例仍可能提醒。**研究**核对研究工具、实验和报告与 `WORK.md` 或 `BOARD.md`。部分宿主、协议和架构入口会提示复核总规划，决定没变就无需改动。
- **范围**只检查指定记录新增行中的相对路径和显式声明的产品台账编号。外链、锚点、结论是否正确、另一条线是否已交付仍由集成人核实。纯测试、翻译和一般文档通常不触发台账提醒。研究实验和报告须按任务性质判断。

PR 正文可独立写一行，例如 `规划同步：台账 P-07，摄影验收`、`规划同步：总规划` 或 `规划同步：无影响，内部改名且行为和验收不变`。无影响说明只免除路径推断，不能消除断链提醒。跨线工作可用 `规划同步：跨线待同步，等待产品复验，产品集成人回填结果`，附另一端链接。跨线提醒保留给集成人复核。无须另填表或为消除提示而改文档。

试行两周或累计 30 个有效 PR 后，在原台账复盘有用提醒、误报、漏报、额外提交和等待。重复运行按 PR 去重。历史回放只验证触发规则，升级为必需检查须另行决定。

---

## 三、分模块验证步骤

### 宿主与资源定位

Windows 上运行 Python 工具时使用 `py -3` 或已确认的虚拟环境解释器，避开 WindowsApps 占位程序。

- [宿主查找](../desktop/src-tauri/src/host.rs)依次检查显式模拟模式 `CLEARROLL_MOCK_HOST=1`、指定目录 `CLEARROLL_HOST_DIR`（两者兼容旧 `SPEKTRALAB_` 前缀）、随包宿主、检出目录。指定目录无效会报错。逐层查找检出目录时，Windows 调试版先查 `build/windows/engine/host/`，再查本平台 `build/host-<os>-x64/`。
- CMake 将 `engine/resources/` 的预烘焙数据与 `engine/resources_product/profiles/` 合用。调试着色器可用 `engine/tools/watch_vulkan_shaders.py` 和 `CLEARROLL_SHADER_RELOAD_DIR`，写入独立构建目录。
- **共享资产**：`assets/FilmStocks/` 是桌面和 CLI/MCP 的胶片目录与封面单源，由 `scripts/gen-stock-catalog.py` 从引擎 profiles 和入库封面生成。`scripts/bundle-licenses.sh` 更新 `assets/Licenses/`，供桌面和宿主打包。
- **Cineon、图标和翻译**：CMake 从 `assets/DI/` 打包 Cineon LUT；`desktop/scripts/gen-icons.mjs` 从 `assets/icons/` 读取图标图层；双语 keyed 文案维护在 `assets/i18n/`。
- 主体分割可在「设置 → 渲染 → 本地 AI 推理 → 加速后端」选择后端。未显式配置的独立宿主可用 `CLEARROLL_ORT_EP=cpu`（兼容 `SPEKTRALAB_ORT_EP`），检查 `subject segmenter` 日志。
- 桌面测试桥用 `CLEARROLL_TEST_BRIDGE=1` 启用。需要时补非模态操作，用 `window.__CLEARROLL_TEST__.getState()` 或 `getFullSidecar()` 读回状态。断言应覆盖像素、直方图、文件内容或明确状态。
- 宿主协议测试入口为 `.github/scripts/host_hello.py`、`desktop/src/export/realhost.test.ts` 和 `desktop/agent/smoke.py`。关键流程接入 `desktop/scripts/live-verify.mjs` 或 `scripts/agent-verify.mjs`。使用 `ctest --test-dir build/windows -N` 核实用例清单，成像对照可用 `engine/tools/film_ab_review.py`。

<a id="edit-regressions"></a>

### 按改动核对原生编辑回归

从仓库根目录运行。先按下节在当前工作树的独立构建目录重建宿主，启用测试和 Python。构建目录可在工作树外。复核已合入的改动时，基线应选合入前的提交。检查当前分支时先刷新 `origin/main`。

```powershell
node scripts/agent-verify.mjs --mode edit --base origin/main --build-dir build/windows
```

[选择规则](../scripts/verify-edits.mjs)从共同祖先起核对提交、暂存、未暂存和未跟踪文件，改名保留旧路径。纯文档只跑仓库检查，省略 `--build-dir` 即可。核对报告的 `edit_plan` 和文件清单，按实际影响重复传入 `--require rejected_edit`、`--require print_geometry` 或 `--require overscan_grid` 追加检查。未命中规则不代表其他验证已完成。

| 触发示例 | 原生合成回归 | 最低证据 |
| --- | --- | --- |
| 仅修改 [拒绝编辑用例](../engine/tests/host_rejected_edit.py) | `rejected_edit` | 下一笔合法编辑、切档、帧快照 |
| 修改笔迹处理或片门几何 | [print_geometry](../engine/tests/host_print_geometry.py) 和 [overscan_grid](../engine/tests/host_overscan_grid.py) | 翻转及移动分别核实时预览和 TIFF16。另核线性印相、预览、导出、网格回收及切档 |
| 修改共享引擎、会话提交或检查工具 | 以上三组 | 由当次原生 Vulkan 宿主完成全部子项 |

按终端给出的路径查 `verify-report.json` 与 `verify-report.md`。必验项须注册在本工作树的构建中，且实际运行并返回[原生回执](../engine/tests/host_edit_evidence.py)。缺项时退出非零。检查 CTest 命令、实际宿主和资源目录、宿主文件摘要与子项清单。若显式提供 `--host-dir`，应指向该构建的 `engine/host`。此入口不自动改用其他宿主，也不接受网页模拟代替原生检查。

本检查不重建宿主，目录匹配不能证明二进制已随源码更新。保留构建记录，由集成人将报告与实际提交对照。仍须按改动补完整 CTest、实拍、桌面和导出验收。用 `node --test scripts/verify-edits.test.mjs` 单独复查选择与判定逻辑。该命令使用模拟回执。

### 1. 改动引擎或渲染（`engine/`）
1. **本机编译与 CTest**。从仓库根目录启动 PowerShell，替换依赖根目录。当前会话直接调用脚本，避免跨 `pwsh -File` 传数组。并行测试使用当前工作树的独立构建目录。

   ```powershell
   $d = '<本机依赖根目录>'
   $extra = @("-DSPEKTRALAB_CODECS_DIR=$d/export-codecs", "-DSPEKTRALAB_NASM=$d/export-codecs/nasm-2.16.03/nasm.exe")
   & .\engine\build-windows.ps1 -HostBuild -Jobs 8 `
     -VulkanIncludeDirectory "$d\Vulkan-Headers\include" `
     -GlslangExecutable "$d\glslang-16.7.0\bin\glslang.exe" `
     -LibRawSourceDirectory "$d\LibRaw-0.22.3" `
     -InputCodecPrefix "$d\input-codecs\install" `
     -LensPrefix "$d\lens-codecs\install" `
     -ExtraConfigureArguments $extra
   ```

   脚本默认在 `build/windows` 构建并执行 CTest。检查 `build/windows/ctest.log`，汇报实际通过、失败和跳过数。需要单独复跑时使用 `ctest --test-dir build/windows --output-on-failure --no-tests=error`。零用例不能通过验收。
2. **Parity（胶片成像未偏移）**：
   - **公开可跑**（无需私有上游 fork）：`engine/tests/parity_upstream.py`、`engine/tests/parity_product_stocks.py`、`engine/tests/calibration_sweep.py`（以及仅需引擎动态库 的 `engine/tests/bw_checks.py`）。
   - **需私有上游 Python 参考（`PYTHONPATH=<fork>/src`）**：`parity_render.py`、`parity_schema.py`、`parity_session.py`、`parity_grain.py`、`parity_lut.py`、`parity_setup.py`、`parity_exposure.py`。
   - **覆盖范围**：本机没跑的项必须如实写进“没做什么”，不可把公开几项说成“全部 parity”。
   - **硬门槛**（`parity_upstream.py`，关颗粒和光晕；本机建议 `--size 512`，CI 用 `--size 256`）：最大绝对差 `<= 3e-5`（`FLOAT_TOLERANCE`），超过 1 个 16-bit 码值的像素占比 `<= 1e-5`（`COUNT_OUTLIER_FRACTION`）。汇报中写出实测最大值与占比。
3. **默认实验固定参数**：默认对比片种 `kodak_portra_400` + `kodak_portra_endura`，工作精度 `float32`，颗粒采样 `exact`。
4. **性能测量（Trap 17）**：同一机器、同一会话内**改前改后交替跑**，注明 GPU 型号和后台占用。使用环境变量：
   - 节点耗时：`SPEKTRAFILM_NODE_TIMINGS=1`
   - RAW 解码：`SPEKTRAFILM_DECODE_TIMINGS=1`（对照旧装箱加 `SPEKTRAFILM_RAW_LEGACY_PACK=1`）
   - Vulkan 传输：`SPEKTRAFILM_TRANSFER_TIMINGS=1`
   - Vulkan 批量：`SPEKTRAFILM_VULKAN_BATCH_TRACE=1`（批量变更时打印 `{"vulkan_batch":"budget",...}`）

5. **批量边界与设备丢失（Windows TDR）**：Vulkan 后端的批大小按实测提交耗时自适应——现代独显（≥ 6 GiB 设备本地堆）保持原有 96 M 线程批量，其余从 8 M 起步并自动上下调；设备丢失后宿主以退出码 3 退出，由桌面端监督重启（3 次/120 s），前端重新打开当前帧。已注册 CTest：
   - `spk_device_lost_api`：`spk_device_lost()` 在注入丢失前后翻转，丢失设备上仍能安全销毁引擎。
   - `spk_batch_boundary_parity`：同一帧在默认 / 固定 250 k / 1 ms 目标三种批量下输出逐字节一致，并断言批量确实被拆小、小图能增长回 96 M、1 ms 目标下探到 1 M。
   - 手工诊断：`SPEKTRAFILM_VULKAN_BATCH_BUDGET_PX`（固定批量，测试/A-B 用）、`SPEKTRAFILM_VULKAN_BATCH_START_PX`（非固定起始值）、`SPEKTRAFILM_VULKAN_SUBMIT_BUDGET_MS`（目标提交耗时，默认 1000 ms）。

### 2. 改动界面或桌面壳（`desktop/`）
各段命令均从仓库根目录执行。

1. **静态检查与单元测试**。按改动范围选择前端、Agent 或 Rust 命令。浏览器测试清单随代码变化，`--list` 仅收集用例。

   ```powershell
   npm --prefix desktop run check
   npm --prefix desktop run build:agent
   npm --prefix desktop run test:e2e -- --list
   npm --prefix desktop run test:e2e
   ```

   修改 Rust 或桌面壳时执行以下检查。

   ```powershell
   Push-Location desktop/src-tauri
   try {
       cargo clippy --locked --all-targets -- -D clippy::correctness -D clippy::suspicious -D clippy::perf
       if ($LASTEXITCODE) { throw 'Clippy 失败' }
       cargo test --locked
       if ($LASTEXITCODE) { throw 'Rust 测试失败' }
   } finally { Pop-Location }
   ```

2. **自动化走查与统一验证**。以下示例按需设置变量。每次运行用独立的输出目录。

   ```powershell
   $outDir = Join-Path $env:TEMP ('clearroll-verify-' + [guid]::NewGuid())
   $buildDir = Join-Path $PWD 'build/windows'
   $hostDir = '<含 clearroll-host.exe 与 engine 子目录的隔离宿主目录>'
   $appExe = '<启用测试桥的 ClearRoll.exe 完整路径>'
   $engineDll = '<spektrafilm_engine.dll 完整路径>'
   $resources = '<引擎资源目录>'
   ```

   - 前端交互与参数套件（Mock Web 仅验证 UI / 状态流，不可替代真机渲染）：
     ```powershell
     node desktop/scripts/live-verify.mjs --mock-web --suite smoke,film,geometry,masks,library,presets,creative,system,perf --out $outDir
     py -3 engine/tools/desktop_acceptance_audit.py "$outDir\acceptance-measurements.json" "$outDir\acceptance-audit.json"
     ```
   - 统一编排和 1:1 胶片 A/B 审片。快速模式选择部分物理脚本。完整模式请求全部检查，缺依赖仍可能跳过。以 `verify-report.json` 的逐项结果为准。原生 `--suite all` 运行 `ALL_SUITES` 列出的套件，其他专项另选。
     ```powershell
     node scripts/agent-verify.mjs --mode full --build-dir $buildDir --host-dir $hostDir --live-exe $appExe --out $outDir
     py -3 engine/tools/film_ab_review.py --library $engineDll --resources $resources --out $outDir
     ```
   - WP-3C 局部清晰度验证见 `desktop/agent/smoke.py` 的 `check_local_grade`。PV2 仅改蒙版清晰度时，对比图的像素校验值应变化，CLI 保存后 MCP 重读数值一致，重新分析应与对比图一致。预览、分析和导出统一发送 `localAdjustments`。
   - `adjustments.local` 和 `adjustments.dodgeBurn` 都支持最多 4 个并集、交集或差集子形状。用 `agent/schema.test.ts` 和 Rust 的 `both_layer_types_accept_composite_masks_and_reject_malformed_shapes` 检查精细画笔、主体修补、局部亮度和颜色范围，以及错误笔画、嵌套组件和串用两类调色字段的拒绝行为。
   - Headless Agent CLI / MCP 现已与 `FilmParams`（含 `noFilm`、`border`、`adjustments.local` 等）同步，并提供只读 `analyze` / `analyze_image` 与非破坏 `compare` / `compare_preview` 工具用于前后对比。
3. **真机端到端走查（不可只用 `CLEARROLL_MOCK_HOST=1` / `SPEKTRALAB_MOCK_HOST=1`）**：
   ```powershell
   $env:CLEARROLL_HOST_DIR = $hostDir
   npm --prefix desktop run dev
   ```
   窗口标题应为 `ClearRoll`。在隔离环境用授权样片的副本走通以下流程，记录验证结果。需要提供截图时应保护样片隐私。**图库导入 RAW（出现缩略图）→ 进编辑改片种/曝光（画面随滑块实时变化）→ 导出得到文件 → 回到图库仍能正常选中该照片**（真机也可配合 `live-verify.mjs --suite all --audit-commit` 收集真实主机渲染的 `acceptance-measurements.json`）。

#### 浏览旧作不迁移编辑记录

用独立资料库、获准 RAW 的副本和合成照片准备以下样本。只在临时目录操作。约两分钟可复查一次。

1. 第一张为正常打开的 RAW。第二、三张分别带有 `b.png.spektra.json` 和 `c.spektra.json`。第四张先保存编辑记录，再关闭编辑器并在同一磁盘改名。第五张有当前格式的记录，第六张未编辑。给中间四张设不同的调直角度。记录这些文件的位置、字节和修改时间。
2. 一次打开六张，停在第一张，等精细预览出现。核对缩略图和 `savedGeometry`。导出第二到第四张的 TIFF16，再预览拼图。旧记录仍在原处，不新增对应的新记录，第一张的编辑和撤销保持不变。图库索引、锁和缩略图缓存单独检查。
3. 重新打开第二张编辑，旧记录此时才迁移，原调整保留。另取一份旧作副本，在预览后用相同内容的新文件替换记录。再次确认原预览应拒绝，不能先迁移再报错。首次粘贴和同步也须核对最初选中的图，即使当时还没有记录。

[桌面读取入口](../desktop/src/platform/tauri.ts)把普通查询与编辑快照分开。[原生反例](../desktop/src-tauri/src/workspace/preview.rs)覆盖改名与两种旧记录的优先级、同内容替换、确认前后出现其他记录、应用和撤销。运行 `cargo test --locked --manifest-path desktop/src-tauri/Cargo.toml --lib workspace::` 和 `npm --prefix desktop run test -- src/platform/tauri.test.ts src/state/syncPreview.test.ts src/state/clipboard.test.ts src/state/library-blocks.test.ts`。

人像调整确认时，若旧记录尚未迁移，先写临时文件，再重新核对来源、记录和版本。仅当目标不存在时，用同目录硬链接建立正式文件。文件系统不支持时应报告失败并保留原记录，可在编辑器中正常打开后重新预览。回退时一并撤回桌面读取入口和对应原生命令，用副本复验。已存在的作品格式不变。

#### 照片被同名文件替换后的保存和撤销

使用独立资料库和获准样片的临时副本。只在测试目录中将副本移至备用位置，再用另一份副本占用原路径。分别核对编辑器、应用数据内的编辑记录和原图字节。

- 打开没有编辑记录的 RAW，用 `live_grade` 预览 `{"exposure":35}`。同路径换图后用原凭据执行 `live_apply`。应拒绝，曝光不变，不新增草稿或编辑记录。手动调整时若保存发生冲突，用户输入应留在编辑器。
- 在全新测试目录正常应用一次，确认退出重开后仍有原调整。另起一轮应用后先换图再用 `live_undo`，检查原记录逐字节不变。
- 预览两张自动人像，确认前替换第一张，应只应用第二张。撤销前再替换第二张，原编辑记录必须保留。
- 两张均无记录时，为其中一张保留 Agent 人像预览。在同一桌面用手动面板应用两张再撤销，确认记录数依次为 0、2、0。用原预览确认应跳过，重新预览后可应用和撤销。
- 首次应用人像调整后，在测试照片旁新增一份旧格式记录。撤销应跳过冲突项，同时保留当前记录与后来出现的文件。桌面这次撤销到此结束。仅原生测试再移开新增文件，用原凭据复验拒绝时未消耗写入版本。

原生编辑快照由 `sidecar_load` 的 `snapshot: true` 模式返回，包含 `raw` 和 `token`。新照片的 `raw` 仍为空，首次编辑也需核对原图版本。常规只读调用保留原返回格式。新建再撤销的空记录计数只在当前工作区实例内有效，跨进程复核另见 `workspace::receipts::competing_process_replaces_identical_contents`，该测试从已有记录开始。

#### 图库 EXIF 索引

- Rust `catalog_db::tests::migrates_v2_without_rewriting_catalog_entries` 对照迁移前后的行号、星级和原始 JSON。运行 `cargo test --locked --lib filters_six_thousand_entries_by_indexed_lens_and_iso -- --nocapture`，核对查询计划、命中张数及耗时。
- `npx playwright test library-import.spec.ts library-large-catalog.spec.ts` 覆盖导入、图库重开、镜头＋ISO 联合筛选和虚拟滚动。既有记录可重新导入所在文件夹补录 EXIF，已缓存的预览继续复用。
- 在隔离目录准备真实 RAW 副本，再运行 `node desktop/scripts/live-verify.mjs --suite library --exe <clearroll.exe> --photo <RAW 副本>`。报告的 `indexedSource` 记录宿主读取的元数据，筛选断言验证选中镜头和 ISO 均匹配。
- 在图库选中一张照片，使用元数据栏的「导入 XMP」或「导出 XMP」。支持 UTF-8 文件中的标题、说明、关键词和 0–5 星。导出使用选择的新 `.xmp` 路径，若文件已存在则保留该文件。原生 `library` 套件用隔离路径验证往返与拒绝覆盖。[Dublin Core](https://developer.adobe.com/xmp/docs/xmp-namespaces/dc/) · [XMP Basic](https://developer.adobe.com/xmp/docs/xmp-namespaces/xmp/)

#### 参数契约与渲染基线

- 修改 `schema/params.schema.json` 后运行 `node scripts/gen-schema.mjs`。用
  `node scripts/gen-schema.mjs --check` 检查宿主、桌面端、CLI 和协议文档产物。
- 使用新构建的 Windows 包和 33–45 MP RAW 录制基线。

  ```powershell
  node desktop/scripts/live-verify.mjs --suite perf --exe <clearroll.exe> --photo <RAW> --out <out-dir>
  ```

  `report.json` 和 `report.md` 按 live/full 分别记录 P95 与样本数。T1 从渲染请求排程到调用宿主，T2 是宿主执行时间，T3 是调用往返扣除 T2 的时间，含宿主排队与像素传输，T4 从客户端收到结果到画布首次提交绘制。RAW 解码单独统计。`staleDrops` 统计收到后因过期而丢弃的帧。显存和 RSS 报告本次宿主进程的峰值。Mock Web 只能验证 T1、T4 和报告链路。

#### Vulkan 1.2 与 1.0 对照

- 用 `engine/tests/host_vulkan_profiles.py --host <new-host> --resources <engine> --raw <RAW>` 验证光学链、Minilab、两种 Vulkan 执行路径和多块传输。提供 `--baseline-host` 和 `--baseline-resources` 可同时对照原宿主，使用 `--long-edge 0` 检查原尺寸。像素比较使用 RGBA16。
- 同一台机器沿用同一个桌面包和同一张 RAW。以 `CLEARROLL_HOST_DIR` 切换两份已完成构建的宿主目录，先分别预热，再用 `live-verify.mjs --suite perf` 按 A/B/A/B 交错运行。每个变体使用自己的 Vulkan 管线缓存。用 `SPEKTRAFILM_VULKAN_API=1.2` 要求候选宿主实际启用 1.2。

### 连续切换 20 张 RAW

在 Windows 上准备只含 20 张获准 RAW 副本的目录。使用包含本次前端改动的真实桌面程序，按需用 `CLEARROLL_HOST_DIR` 指向匹配的宿主。运行以下命令。

```powershell
node desktop/scripts/live-verify.mjs --suite raw-navigation --exe $appExe --raw-dir $copies --out build/raw-navigation
python engine/tests/host_navigation.py --host $hostExe --resources $resources --photo $approvedBayerCopy
```

第二阶段用 `getNavigationTrace()` 对照 `prefetchMs`、`bayerReused` 和实际绘制尺寸。测试桥的 `viewportDetail()` 单独读取局部图的坐标和中央统计，`sampleFrameStats()` 仍读取整图预览。套件用 `panTo()` 跨过预读边界再回到中心，要求回访统计相同。整图传输专项用 `enableViewportForTest(false)` 关闭局部读取。宿主脚本省略 `--photo` 时生成旋转且宽高为奇数的 DNG，检查排队取消、预取重定向、Bayer 升级和两种位深的逐字节对照。实拍用支持 GPU Bayer 的独立副本复测。

套件按文件名排序并复制到隔离目录，用序号命名。第一张通过打开卷进入，之后按 19 次右键，每次按 `.` 并等待 1:1。再用连续重复按键返回首张并向前扫到末张，在首张和第 10 张右、左折返。核对第 1、10、20 张回访时的中央区域统计。查看 `report.json` 第一项的 `detail`，对照 `host`、`stops`、`sweep`、`slowestPreview`、`slowestPrint`、`slowestDetail`、`prefetch` 和错误数。每条记录的 `index` 从 0 开始，最慢帧的 `frame` 从 1 开始。仅在本机保存报告，外发前去掉路径等机器信息。

测试桥的 `clickFrame(path)` 和 `selectRelative(±1)` 复用浏览手势，`zoomTo(1)` 请求 100%。`getNavigationTrace()` 返回最近 128 次请求、溢出数，以及待提交目标、当前编辑器和最近绘制的代次。用 `drawMs` 观察首张预览，用 `engineDrawMs` 观察引擎首图，用 `detailDrawMs` 观察完整解码且纹理与 1:1 视图匹配的首次绘制提交。三者都从选图请求起算。单独计算按点号后的等待时用 `detailDrawMs - zoomMs`。被跳过的目标保留记录，缺失的阶段不计作零。驻留、关闭和排队有重叠，不能相加。

独立复核时，先冷开再同卷热切，检查首张与中间张快速反向、点回原片、切换中放大、移除最后一张。用逐帧录屏核对旧帧回闪和物理呈现，另采集进程与显存峰值。针对同一台机器和样张交错运行基线与候选，再判断速度变化。纹理上限导致的缩小、半分辨图、仅有徽章或缓存命中均不能算原生判焦通过。

### WP-2A-1 场景化性能基线

运行 `node desktop/scripts/live-verify.mjs --suite perf-scenes --exe $appExe --photo $raw --out build/render-scenes`。复用同一安装包与 RAW，按需通过 `CLEARROLL_HOST_DIR` 指定已构建的候选宿主。

`report.json` 的 `perfMetrics.render_scenarios` 保留各阶段原始轨迹，按操作、层级、像素尺寸、格式和印相缓存命中分组。检查报告里的实际 Vulkan 档。整帧 P50/P95 来自逐帧求和，只计四段齐全且已提交给画布的样本。平移出现 0 个宿主帧时，以画布绘制计数确认动作生效。报告的缓存字段专指印相缓存。

用 `node --test desktop/scripts/render-timing.test.mjs` 验证首帧隔离、命中分组和分位数计算。

### WP-2C 单源着色器试验

在已有 Windows 引擎构建目录中启用试验。固定版本的 `slangc` 从同一份 `layer2.slang` 生成 Vulkan 1.2 的 SPIR-V 1.5、Vulkan 1.0 的 GLSL 中间产物、以及 WGSL。Vulkan 1.0 的 GLSL 由引擎已有的 `glslang` 编译为 SPIR-V 1.0。产物位于宿主构建目录下的 `layer2-spike`，与打包资源隔离。[Slang 2026.23.1](https://github.com/shader-slang/slang/releases/tag/v2026.23.1)

```powershell
$slangc = 'C:\Tools\Slang\bin\slangc.exe'
$appExe = 'C:\ClearRoll\clearroll.exe'
cmake -S . -B build/windows -DBUILD_TESTING=ON "-DSPEKTRALAB_LAYER2_SPIKE_COMPILER=$slangc"
cmake --build build/windows --target clearroll-host
node desktop/scripts/live-verify.mjs --suite layer2-spike --exe $appExe --layer2-spike-host build/windows/engine/host/clearroll-host.exe --layer2-spike-dir build/windows/engine/host/layer2-spike
```

报告分别比较 Vulkan 1.0 和 1.2 与安装包内 WebView2 硬件 WebGPU、CPU 参考输出，并比较 WebGPU 与 CPU。各组最大绝对误差须小于 `1e-4`，同时保留线性负值、高光和 alpha。试验覆盖全局曝光、局部蒙版权重，并在 WebGPU 以多行工作组提交验证线性索引。

同一命令还验证线性 ProPhoto 全局调色和 4 类局部蒙版。7 组 23×19 浮点夹具覆盖中性控制、降低一档曝光、线性、径向、主体和笔刷蒙版及叠加调整。每种 Vulkan 路径分别与 WebGPU 比较全局和局部结果。单独的边界检查核对线性原值、曝光倍率，以及各蒙版权重为 0 和 1 时的输出。

迁移 Layer 2 时，保留一份改造前的宿主及配套资源。用 `engine/tests/host_layer2_legacy.py --baseline-host <旧宿主> --baseline-resources <旧资源> --host <候选宿主> --resources <候选资源> --photo <RAW> --vulkan-api 1.0` 对比旧版显影请求，再以 `--vulkan-api 1.2` 重跑。脚本检查两个宿主报告的 Vulkan 版本。sRGB 和 Display P3 预览、软打样、16-bit TIFF 的像素差都须为 0。

正式宿主通过 `glslang` 编译仓库内生成的线性调色和蒙版 GLSL。修改 `layer2_linear.slang` 后运行 `python engine/tools/bake_layer2.py --slangc <slangc 路径>` 重新生成文件，同一命令加 `--check` 检查产物。

批量导出进度用 `desktop/tests/e2e/export-progress.spec.ts` 验证。Windows 实机选多张 RAW 副本，给其中一张加入智能消除，从编辑页快速导出。确认每完成一张就更新计数，消除期间能看到文件名、阶段与用时，停止后只统计已处理的照片。`engine/tests/host_retouch_cache.py` 检查私有导出请求的消除、渲染、编码与完成事件顺序。

智能消除首次导出（约两分钟）。打开大 RAW 副本，首屏出现后立即画一笔并点应用，确认等待全尺寸解码，日志中 `source` 为原片像素尺寸，首次计算显示 `cache=0 lookup=no_match store=written`。切到另一张，待保存后重启，选这两张按原尺寸批量导出一次。检查消除边缘、未选区和日志，原笔画应有 `cache=1 lookup=canonical`（旧版可为 `exact`）且无新采样。保持原片、RAW 解码、模型和笔画一致，确保缓存未被淘汰。另可改动笔画后重新应用，确认会重新计算。若历史缓存只有低分辨率预览，首次全尺寸导出应记录 `lookup=smaller` 并重算。完整结果可向下采样为预览（`scaled`）。`read_failed` 表示有匹配的缓存头但未能复用内容，`unavailable` 表示缓存不可用。

用 `node desktop/scripts/live-verify.mjs --suite presets --exe <应用程序> --photo <隔离目录中的 RAW 副本>` 验证精选胶片风格。套用精选时先清除全局手调，切回普通胶片时检查扫描、冲印、柔光和全局曝光归零。普通胶片互切保留手调。`session-film-stage.test.ts` 另检查裁剪、蒙版、局部加减光、消除和 RAW 解码设置，覆盖撤销及重新打开。旧照片没有 `curatedLookId` 时按普通胶片处理，避免从相似参数误判。

PV2 的桌面入口位于「胶片」的更多菜单。用 `node desktop/scripts/live-verify.mjs --suite pv2 --exe <应用程序> --photo <RAW>` 检查切换后的原生画面、落盘的 `processVersion: 2` 和 TIFF16 文件。用 `python engine/tests/host_pv2.py --host <宿主> --resources <资源目录> --photo <RAW> --vulkan-api 1.0 --long-edge 4096` 校验相同目标和尺寸的预览、打样与导出，再切到 Vulkan 1.2 重跑。`--long-edge 0` 检查原尺寸交付，`--subject-mask` 加测主体蒙版。
- 2D LUT 通过纹理取样保留原 Mitchell–Netravali 权重。3D Minilab 会按设备采样精度和 LUT 相邻值的变化量评估线性过滤，精度不足时仍从纹理取值并用原三线性权重计算。

Layer 2 的白平衡吸管读的是「调色前」的线性印相。用 `python engine/tests/host_linear_sample.py --host <宿主> --resources <资源目录> --photo <RAW>` 校验 `sample_linear_print`：取样值必须等于整帧 `render_linear_print` 同一窗口的均值（画布与吸管同源）、缓存命中不漂移、改 `print_exposure` 后必须重新显影、越界坐标 / 非法 `radius` / 未知会话为可读 `bad_request`、PV1 会话为 `unsupported`。加 `--timing-edge 8192` 另测 45 MP 帧上单击的冷热耗时。引擎侧同一断言在 `ctest -R spk_vulkan_view` 中复跑。

桌面端入口是「调色精修 › 白平衡 › 吸取中性灰」（`data-testid=layer2-neutral-pick`）：点按钮后画布进入取色模式，点一下画布即写入色温/色调（`temperature`/`tint`）并只记一笔撤销，结果同时出现在状态栏和按钮下方的说明里（越界截断时说明会讲清 ±100）。PV1、宿主缺 `sample_linear_print`、半格拼片或显影中时按钮禁用并在 tooltip 给出原因；反解拒绝（过暗 / 无红蓝平衡 / 过饱和）只提示、绝不写 adjustments。桌面侧验证：`desktop/src/panels/RightRail.layer2Neutral.test.tsx`（按钮门控、93/23 写入与撤销、截断提示、拒绝路径）与 `desktop/tests/e2e/layer2-neutral.spec.ts`（PV2 取色写入、PV1 禁用、中文文案不丢键）；反解数学与模型对齐在 `desktop/src/shared/neutralPicker.test.ts`。

### WP-2C-4 Windows 显示 ICC 与输出隔离

在 Windows 扩展桌面上，用本分支构建的应用和真实 RAW 运行以下检查。两块屏幕需要已绑定内容不同的有效 ICC。脚本只移动隔离测试窗口，不写系统配置。

```powershell
cargo test --locked --manifest-path desktop/src-tauri/Cargo.toml --lib display_profile::windows
node --test desktop/scripts/display-profile.test.mjs
node desktop/scripts/live-verify.mjs --suite display-profile --exe $appExe --photo $raw --out build/display-profile
```

- 单屏也可运行。第一步在导出页保持打开时切换预览色域，`detail.proofCanvas.spaces` 应依次为 `display-p3`、`srgb`、`display-p3`，固定目标的打样、TIFF 像素与 ICC（忽略生成时间）必须保持一致。若当前运行时不支持 P3，查看 `skipReason`。只有一台显示器时，第二步跨屏验证会跳过。
- Windows 开启高级颜色（含 HDR）时，传统 ICC 查询可能返回通用 sRGB。不要据此替换显示器配置或额外套一层 ICC 转换。参见[微软的高级颜色与 ICC 说明](https://learn.microsoft.com/windows/win32/wcs/advanced-color-icc-profiles)。
- 第一步的 `detail.canvases` 应分别读到 `srgb` 和 `display-p3`，同时核对 `detail.display` 的宿主标签。WebGPU 读取 `getConfiguration().colorSpace`，WebGL2 读取 `drawingBufferColorSpace`。运行时无法读回时，脚本不会将其记为 P3 通过。画布标签不代表物理屏幕已覆盖 P3。
- WebGPU 的 `detail.canvases` 同时记录上下文回读的 `format`、`toneMapping`，并核对同一时刻的渲染器精度与 `hdrMode`。只有 `rgba16float` 和 `extended` 同时生效才可记为扩展模式。仅有浮点画布或 Windows HDR 已开启均不足以确认。无法读回扩展模式时，渲染器会回退至标准模式，优先保留浮点精度与已验证的色域。完全缺少配置读取接口的旧运行时不能完成本项真机核验。
- 单屏快速复测可在 `desktop` 下运行 `npm test -- src/canvas/webgpuRenderer.test.ts` 和 `node --test scripts/display-profile.test.mjs`。真机用开启测试桥的当前版本打开 RAW，在预览色域中切换 sRGB → Display P3 → sRGB，检查上述两项与 `getTelemetry()` 一致。若平台忽略扩展模式，预期 `hdrMode` 为 `standard`。数值大于参考白的色域转换分量与真实场景高光不同，普通 `render_view` 的 RGBA16 帧仍是归一化预览。增益图成品显示另见 [WebView2 窗口验证](superpowers/specs/2026-12-12-wp-3j-hdr-display.md)。
- 如果请求 P3 后仍为 sRGB，脚本将在独立的 1×1 画布上核实支持情况。独立画布支持 P3 而显影画布未切换时，检查失败。两者都只支持 sRGB 时，仍须比对两次固定输出，一致后第一步才会标为 `SKIP` 并保留哈希，跨屏检查继续执行。缺少色域属性的旧版 WebGL2 会额外标记 `legacy: true`。
- 固定打样和导出目标后，打样缓冲、TIFF16 尺寸、像素及嵌入 ICC 应一致。比较 ICC 时仅归零生成时间。
- Windows 的 Rust 测试模拟在 ICC 读取过程中移动、断开或更换相同几何尺寸的设备。设备变化时只再读一次，仍未稳定时应丢弃这次结果。模拟测试不能代替实机双屏。
- 查看 `report.json` 的第二步。每次移动都应有新的画布重绘序号，显示器和配置指纹应与 Windows WCS 读数相符。到达另一屏和返回原屏时分别比对固定输出，回到原屏后再核对原始 ICC。
- 若启动屏 A 的配置缺失或损坏，另两块屏 B 和 C 有不同的有效 ICC，检查 `detail.route` 是否记录 A → B → C → B → A。回到 B 时应与首次在 B 读到的指纹一致，回到 A 时也应恢复原状态。
- 单屏或所有屏幕中找不到一对内容不同的有效 ICC 时，跨屏项记录为 `SKIP`，不能据此判定双屏通过。只有两步均为 `PASS` 才满足这项 Windows 自动检查。另需实机确认系统合成后的显示效果。

### WP-3J② 实验性 PV2 HDR 编辑预览

默认关闭。仅在需要评估时为前端构建设置 `VITE_CLEARROLL_HDR_PREVIEW=1`。该值在构建时写入，退出实验需用未设置该变量或设为 `0` 的环境重建。应用不改变 Windows 的 HDR 开关。

- 在支持 HDR 的屏幕上打开 PV2 照片并适应窗口。只有实际回读为扩展模式的 WebGPU 浮点画布，且缓存的目标色域与画布匹配，才使用扩展预览。首帧和重新准备期间可能短暂显示 SDR。对比、打样、裁剪、非适应窗口缩放和不兼容的显示器走原路径。导航图、直方图、导出及普通宿主帧仍按原有方式生成。
- 沿用线性调色、几何、局部处理、CAM16 色度压缩与当前显示矩阵，实验中跳过 SDR 明度压缩。与[线性印相实验](superpowers/specs/2026-12-12-wp-3j-hdr-linear.md)相同，目标线性 RGB 限在 0 至 4。采用扩展 sRGB 传递函数后除以 2 存入原 RGBA16 整数纹理，仅在绘制该纹理时还原倍率。此举交换了部分量化精度和高光范围，4 倍上限只用于实验。未做逐屏亮度映射，色度压缩可能使高光变淡。
- Windows x64 两分钟复核。在已准备好原生宿主、资源和依赖的 `desktop` 目录中，用以下命令构建验证版。使用有明亮中性区域的 RAW 样张。脚本复制原片并使用隔离的应用和 WebView2 配置。

```powershell
$env:VITE_CLEARROLL_HDR_PREVIEW = '1'
npm run build:web
cargo build --locked --manifest-path src-tauri/Cargo.toml --bin clearroll --features tauri/custom-protocol
node scripts/live-verify.mjs --suite linear-view-hdr --exe $exe --photo $photo
```

`$exe` 指向刚构建的 `clearroll.exe`，可用 `CLEARROLL_HOST_DIR` 指定包含宿主程序与 `engine` 资源子目录的暂存目录。脚本拖动曝光三秒至约 +2 EV，确认拖动期间没有宿主渲染请求和 GPU 像素读回，松手并等候新帧后再测量。检查 `report.json` 中 `viewport.extended`、`peakLinear`、`aboveWhite` 以及 `allAboveWhite`。后两者按任一通道和全部通道超过参考白的 1.01 倍计数。暗片可能没有这类高光。

测试桥可通过 `linearViewportState().linearPreview?.extended` 查看准备状态，`await window.__CLEARROLL_TEST__.measureLinearHighlights()` 只对仍有效的静止 HDR 预览执行一次读回。读数来自预览纹理，不能代替窗口合成结果或面板亮度。切回普通构建后使用 45 MP RAW 复跑 `--suite linear-view` 核对 SDR 宿主像素一致性、过期帧和 WebGL2 回退。

### WP-3J② 在同一张照片上切换 HDR 和 SDR

实验构建中，打开显影工具栏的预览色域菜单，勾选或取消「HDR 高光预览（实验）」。初次使用实验版时默认勾选，后续保留本机选择。普通构建隐藏该选项并沿用原预览流程。切换不会改动 Windows 的 HDR 设置、照片配方、预览色域或导出目标。

菜单勾选表示偏好。只有实际提交扩展预览时，工具栏才显示 `HDR · sRGB` 或 `HDR · Display P3`。关闭开关、进入打样、查看原图或等待线性预览时，工具栏显示原来的色域标签。此时重新打开色域菜单，勾选项下方会提示当前原因。先退出软打样、原图对比、裁剪或修复等互斥视图，再检查是否处于 PV2 和适合窗口模式。屏幕未报告 HDR 输出和 WebGPU 画布无法使用扩展模式时，菜单会分别提示检查系统显示设置或画布输出。

两分钟真机核对。在 HDR 测试版中打开一张有中性高光的 RAW，将曝光拖至约 +2 EV。关掉再打开菜单里的 HDR 选项，检查标记消失、恢复，曝光和色域选择保持不变。进入软打样，确认菜单提示「请关闭软打样」。退出后放大到 100%，确认提示变为「请切换到适合窗口」。回到适合窗口后应恢复 HDR 标记，期间偏好始终保持勾选。关闭 HDR 后重新打开应用，菜单应保留上次选择。

`linear-view-hdr` 在本轮切换后再次用菜单关闭 HDR，等待保存和 SDR 纹理准备完成，正常退出并重启独立的桌面进程。查看报告第二步的 `before` 和 `after`。前者应为已请求且生效，后者两项均为 false。应保留 PV2、曝光值、菜单选中的色域和实际显示色域。若首个 HDR 帧超时，检查错误中的屏幕动态范围、渲染器模式、画质层级和菜单提示。实测使用测试目录里的照片副本，不切换系统 HDR 设置。


- `node scripts/live-verify.mjs --suite linear-view-hdr --exe $exe --photo $photo` 会依次点击 `preview-gamut`、`preview-hdr` 和 `soft-proof-toggle`，对比切换前后的预览峰值及完整编辑配方。随后切换到 100% 再回到适合窗口。检查报告中 `toggle` 下的 `restoredPeak`、`proofStatus`、`restoredStatus`、`zoomStatus` 和 `recipeUnchanged`。
- 通过测试桥读取 `getState().settings.hdrPreview` 查看本机选择，读取 `getState().hdrPreviewActive` 查看当前实际显示状态。普通构建也可保留偏好，实际显示状态始终为假。
- 在 `desktop` 中分别以 `VITE_CLEARROLL_HDR_PREVIEW=0` 和 `1` 启动独立的 Playwright 开发服务器，复跑 `tests/e2e/preview-controls.spec.ts` 与 `tests/e2e/toolbar-feedback.spec.ts`。模拟宿主仅验证控件、偏好与布局，实际高光需在真机测量。

### WP-3J② 按需测量 HDR 高光

在实验版打开 PV2 照片并选择「适合窗口」。等工具栏显示 HDR，打开预览色域菜单，点击「测量高光」。结果仅描述当前预览纹理，不能据此推算原始传感器裁切、面板亮度或导出文件的动态范围。

- 「峰值 / 参考白」取预览中最高的 RGB 通道值，按扩展 sRGB 传递函数解码后显示相对于参考白的倍数。
- 「超白像素占比」按任一 RGB 通道超过 1.01 倍参考白的像素计数，每个像素只计一次。1% 容差与测试桥一致。超过参考白仍可能保留层次，按 `J` 仅在触及预览上限时标红。
- 关闭菜单再打开，结果应清空。进入软打样、放大到 100% 或关闭 HDR 后不提供测量。恢复 HDR 后需要重新点击。测量不写入照片配方。
- WebGPU 仅读取预览纹理第 0 级，在 GPU 上统计最大码值、任一通道超白数、全部通道超白数和像素总数。每次测量只回读 16 字节。切换预览期间返回的过期结果应被丢弃。

复跑 `tests/e2e/darkroom-review.spec.ts`，核对 35×17 色块在黑场、阈值两侧、右下角和全亮情况下与 CPU 逐像素参考一致。用上节的 `linear-view-hdr` 真机验证，检查第一步的 `toggle.meter`、`peakLinear`、`aboveWhite`、`pixels` 及拖动期间的读回次数。

### WP-3J② HDR 预览裁切警示

1. 在 `desktop` 下运行 `npx playwright test tests/e2e/darkroom-review.spec.ts`。其中 WebGPU 用例向画布传入固定的 16 位纹理，直接检查警示颜色，无需 HDR 显示器。
2. 按上节启用实验 HDR 预览，打开 PV2 照片，确认菜单显示 HDR。提高曝光并按 `J`，超过参考白但仍有层次的高光应保留。再次按 `J` 应关闭警示。
3. 只要有一个通道达到 HDR 预览上限（4 倍参考白，对应半幅编码的 59794），就显示红色。59793 不触发高光警示。通道为零时显示蓝色，同一像素同时触及两端时显示品红色。
4. 切回 SDR，普通预览仍按 65535 判断高光裁切。此规则只针对画布上的预览纹理，直方图和导出沿用各自的处理流程。

### WP-2C-4 Linux 的 WebKitGTK 画布验证

在 Ubuntu 24.04 安装桌面 CI 的 `TAURI_APT` 依赖以及 `xvfb xauth weston dbus-daemon python3-gi-cairo gir1.2-webkit2-4.1`。在 `desktop` 下执行 `npm ci`，再运行以下命令。

```bash
dbus-run-session -- bash scripts/display-webkit/check.sh
```

脚本在 Xvfb 和无头 Weston 中分别启动 WebKitGTK，核实实际 GDK 后端为 `GdkX11Display` 和 `GdkWaylandDisplay`。用应用的 `paintOutput` 画出 Display P3 (180, 120, 80) 与等色 sRGB 样本，和 CSS 参考块并排显示。在虚拟默认色域中，页面快照各块中心的 RGB 都应落在 (190, 117, 72) 每通道 ±2 以内。

支持 WebGL2 时还要检查 `GLRenderer` 从 sRGB 切到请求 P3 再切回 sRGB 时的实际色域和缓冲读数，并比较最后一帧的可见色块。查看日志中的 `renderer`、`tag` 与 `pixels`。当 WebGL2 不可用时，该路径单列 `[SKIP]`，2D 快照仍必须通过。P3 请求回退 sRGB 不能记为原生 P3 通过。

以上检查覆盖 WebKitGTK 页面快照。物理屏幕还需要核对实际 ICC 配置、桌面合成器输出和显示效果。真机的屏幕截图可能已做显示转换，应对照同页 CSS 参考块，不能直接套用虚拟屏幕的固定码值。

**Linux 当前桌面实测**。在所测显示器的原生桌面终端进入 `desktop`，按会话执行 `bash scripts/display-webkit/check.sh --session wayland` 或 `bash scripts/display-webkit/check.sh --session x11`。此模式保留当前会话和硬件加速配置，核对实际 GDK 后端，打印 `webkit-snapshot` 结果。窗口保留至关闭或 90 秒，期间不会自动截屏。

1. 核对系统显示设置中该输出的 ICC，记录合成器、配置文件版本和缩放比例。每个显示器单独运行。观察顶行从左到右的 CSS、P3 输入、sRGB 和可选 WebGL2 色块是否一致。没有 WebGL2 时只取前三列。查看 `renderer` 的实际色域记录，P3 回退单列。
2. 用桌面截图工具截取两行色块，按窗口标题中的列数保留对应黑白定位块，裁掉标题栏、空白且不缩放，保存 PNG。在本机运行 `/usr/bin/python3 -B scripts/display-webkit/swatches.py "$crop"`。用文件中的编码值比较各块与同图 CSS 参考，中心 5×5 中位数的最大通道差应不超过 2。黑白定位或参考色不对时先检查裁剪。
3. 对照 `webkit-snapshot` 和 `supplied-crop` 两组 `max_delta_vs_css`。截图所在的色彩转换阶段依赖桌面环境，相对一致不能证明物理屏幕色准。不要把虚拟会话、自制色块或截图单独计为真机验收。


### WP-3H Bayer RAW 去马赛克

运行 `ctest --test-dir build/windows -R "bayer_(demosaic|rcd)" --output-on-failure`。
合成 Bayer 用例核对已采样通道、超白值、分条接缝与八种方向。宿主用例覆盖同一会话切换
处理版本、TIFF16 导出和独立软打样，并验证切回版本 1 时源图与预览逐字节一致。

在改动前的宿主上用 `engine/tests/host_bayer_rcd.py --host <旧宿主> --resources <旧资源> --photo <RAW> --record-baseline <路径>` 记录
像素摘要。候选宿主用 `--compare-baseline <路径>` 替换最后一个参数。
分别设置 `SPEKTRAFILM_VULKAN_API=1.0` 和 `SPEKTRAFILM_VULKAN_API=1.2` 运行。
自定义白平衡的用例需要 LibRaw 支持该相机的转换矩阵。桌面验收沿用上面的 `--suite pv2`，
打开同一张 RAW，切换处理版本后检查画布并导出 16 位 PNG。

同一 Bayer 用例还验证 Inpaint Opposed 高光恢复。它对已知线性信号人为剪切两个绿色槽位，
测量恢复前后剪切通道的误差，并校验未剪切的采样值和 PV1 输出。实片对照使用同一 RAW
和白平衡，分别打开恢复前后宿主的 PV2 解码图，再用 PV1 全分辨率解码图的 SHA-256
检查兼容性。Guided Laplacian 用例以未剪切的合成原图为真值，验证全通道剪切区域内
的线性误差和色偏，并覆盖 RCD 分条边界和整帧缺少引导样本的情况。实片比较先预热两个
宿主，再在同一设备上按基线、候选顺序交错重解码四轮。全分辨率 PV1 解码图与 PV1 预览、
打样、TIFF16 像素分别核对。

色度降噪用例在双色 Bayer 图注入确定性色噪，针对未加噪声的原图测量色度均方误差，
并核对线性亮度、传感器边界和旋转后的分条。真实 RAW 的无胶片 RGBA8 解码图使用相同的
裁剪区，按基线的相邻亮度差选取像素对，比较两版的相邻色度差 RMS。

去紫边用例在明暗边缘加入窄紫边，并同时保留平坦的紫色块和中性明暗边缘。验证
紫边残差下降、线性亮度一致、紫色块和中性边缘逐像素一致。真实 RAW 以已通过验收的
色度降噪宿主为基线，比较同一逆光裁剪区的亮像素正向洋红偏差。


### WP-3C 蒙版叠加（`O`）

`mask_preview` 是只读视图调用：给定会话与单个蒙版，返回 `width * height` 字节的 UNORM8 覆盖率，不含任何调色。引擎侧用例 `spk_host_local_adjust` 校验覆盖率与调色权重同源（径向中心 255 / 角落 0、线性两端饱和、笔刷笔画内外、主体蒙版中心和四角、invert 为互补、换分辨率后平台区一致），并断言改变 `exposure` 不改变一个字节。

```powershell
ctest --test-dir build/windows -R spk_host_local_adjust --output-on-failure
cd desktop && npx playwright test tests/e2e/mask-coverage.spec.ts
```

Playwright 用例在 mock host 上按 `O` 断言红色叠加中心为 `(255,0,0,140)`、角落透明，切 Alpha 后为黑白，聚焦输入框时不抢键，切到对比视图时隐藏，并比对前后 `sidecar.adjustments` 与撤销栈证明没有改动照片。

### WP-3C 范围蒙版与局部黑白

`opacity`、`grayscale`、亮度窗口与颜色窗口写在 `layer2_linear.slang` 里，只有 PV2 使用；PV1 保持每层 24 float 的旧布局与旧数学，因此老作品逐像素不变。两套环境变量可以复跑：

```powershell
ctest --test-dir build/windows -R "spk_local_grade_parity|spk_host_local_adjust" --output-on-failure
```

`spk_local_grade_parity` 把同一批像素同时喂给显存的 `spk_view_local_linear` 与 CPU 参考实现 `spkhost::apply_local_layers(..., linear = true)`，覆盖不透明度、亮度窗口、颜色窗口、局部黑白和「径向 + 全部限制」五组夹具，门禁是 `max|gpu-cpu| < 1e-4`（实测最差 7.15e-7）。`spk_host_local_adjust` 另外断言：亮度窗口只改动它选中的亮部、颜色窗口放过中性灰、`opacity 0.5` 让 +1 EV 变成 1.414×、100% 黑白三通道完全相等，以及 PV1 路径对这些字段全部无反应。

同一份 Slang 源经 `bake_layer2.py` 生成 Vulkan GLSL 与 WebGPU WGSL；改完必须重跑：

```powershell
python engine/tools/bake_layer2.py --slangc <slangc 路径> --check
node desktop/scripts/live-verify.mjs --suite layer2-spike ...
```

`layer2-spike` 套件会在真实 WebView2 上比对 Vulkan 与 WebGPU 的浮点输出，沿用同一个 `1e-4` 门限。夹具覆盖 WP-3C 的亮度/颜色窗口、布尔组件与局部清晰度。

只有原生那一半也能单独跑（自动化浏览器拿不到硬件 WebGPU 适配器时尤其有用）：

```powershell
node desktop/scripts/layer2-vulkan-check.mjs --host build/windows-spike/engine/host/clearroll-host.exe `
  --shaders build/windows-spike/engine/host/layer2-spike
```

它逐组打印 Vulkan 1.0 与 1.2 的最大差；RTX 4070 Laptop 上 16 项全部 `0`，`combined`（带范围/组件/清晰度）为 `5.96e-8`，超过 `1e-4` 时退出码为 1。WebGPU 那一半仍需真实 WebView2：Playwright 启动的系统 Chrome/Edge 在本机 `navigator.gpu.requestAdapter()` 返回 `null`，无法替代。

### WP-3C 布尔蒙版与局部清晰度

布尔组件与清晰度都只存在于 PV2 的 128 float 层布局里；PV1 保持 24 float 旧布局、旧内核与旧像素。

```powershell
ctest --test-dir build/windows -R "spk_local_grade_parity|spk_host_local_adjust" --output-on-failure
python engine/tools/bake_layer2.py --slangc <slangc 路径> --check
```

`spk_local_grade_parity` 的八组夹具覆盖不透明度、亮度/颜色窗口、局部黑白、布尔组件（并/交/差）、清晰度 ±，全部 `< 1e-4`（实测最差 `1.07e-6`）。`spk_host_local_adjust` 另外断言：并/交/差在左中右三点的权重、组件上限 4 个、清晰度 +100% 把一像素棋盘的反差从 0.200 抬到 0.397、−100% 压到 0.003、蒙版外逐位不变。改了 `layer2_linear.slang` 必须重烘焙；`spk_clarity_grid`、`spk_view_local_linear` 与 `spk_view_grade_linear` 都来自同一份源。

### WP-3D 8 段 HSL 混色器

HSL 混色器是 PV2 Layer 2 的调色步骤，接在色彩平衡之后、曲线之前。settings 从 32 float 扩到 64：`32 + band*3 + {hue, sat, lum}`，波段顺序 red/orange/yellow/green/cyan/blue/purple/magenta，值域 -100..100 除以 100；`56..63` 保留。线协议是 `adjustments.hsl = { hue[8], sat[8], lum[8] }`。

```powershell
ctest --test-dir build/windows -R "spk_vulkan_hsl_mixer|spk_host_local_adjust" --output-on-failure
node desktop/scripts/layer2-vulkan-check.mjs --host build\wp3d-spike\engine\host\clearroll-host.exe `
  --shaders build\wp3d-spike\engine\host\layer2-spike
cd desktop && npx playwright test tests/e2e/hsl-mixer.spec.ts
```

### WP-3D Layer 2 白平衡吸管（TAT）

点画布取「调色前」的线性印相像素，按 Layer 2 的 WB 模型反解 temperature/tint。宿主走 `sample_linear_print`（读缓存的 live 线性印相，冷路径按需显影一次）。

```powershell
py -3 engine/tests/host_linear_sample.py --host build\windows\engine\host\clearroll-host.exe --resources build\windows\engine\resources
cd desktop && npx vitest run src/shared/neutralPicker.test.ts
cd desktop && npx playwright test tests/e2e/layer2-neutral.spec.ts
```

判据：暖光灰卡印相 `[0.228979, 0.213214, 0.207080]` 反解得 temperature −28 / tint −17，写入后再渲染，该面极差/均值从 **18.605% 降到 0.177%**（8-bit 码 8.486% → 0.082%）；卡片外 16391 像素亮度最大差 **0.737 码**、>1 码 **0 个**；写入是绝对值（先拨 −40/−12 再点同一张卡，after 帧 sha256 相同）；精确中性样本解出 0/0；46 MP 帧上冷启动 124.9 ms、热 0.6–0.7 ms。
### WP-3D 参数化曲线（四区滑块）

原生 CLI / MCP 也在读取配方和合并补丁后执行同一计算。用 `desktop/agent/native-parity.py` 对比 TypeScript 与 Rust 生成的全部 256 个亮度点，并检查只改滑块时的预览与保存重开。全零记录保留手动曲线。

四个区域滑块（高光/亮部/暗部/阴影，-100..100）不新增像素路径：它们只按确定性公式生成亮度曲线控制点，写进既有的 `curves.luma.points`，宿主与着色器因此无需改动，导出与预览天然一致。`curves.parametric` 是客户端记录，宿主只读 points；非零 parametric 在 decode 与 agent patch 时重算 points，全零视为手动曲线、绝不重算，手拖 luma 点会清掉 parametric。

```powershell
cd desktop && npx vitest run src/shared/parametric.test.ts src/panels/rail/grade/ParametricCurveSection.test.tsx
cd desktop && npx playwright test tests/e2e/parametric-curve.spec.ts
```

判据：全零返回两点恒等曲线（与 `CURVE_IDENTITY` 逐点相同）；625 组滑块组合、159,744 个采样点单调断点 0、端点精确、`max|y−x| = 0.25 + 舍入`；`highlights=+60` 在 x=0.25/0.5/0.75 得 0.259375/0.5375/0.834375；真实宿主用同一份 points 导出时，与前端曲线表预测的最大差 2 码、均值 0.906 码（216 列 ≤1 码），identity 两次导出逐字节相同。
### WP-3D 平衡滑块（三向色轮）

平衡滑块是渲染参数：`settings[56] = colorBalance.balance / 100`（`-1..1`），把 `tonePosition` 的灰区划分整体平移 `balance * 0.35`，`balance == 0` 时走三元短路，与滑块引入前逐位一致。

```powershell
ctest --test-dir build/windows -R "spk_vulkan_color_balance" --output-on-failure
node desktop/scripts/layer2-vulkan-check.mjs --host <spike host> --shaders <layer2-spike>
```

判据：`balance = 0` 与滑块前内核**逐字节相同**（键缺失、无 balance、显式 0 三种写法均同）；`+100` 时暗部变化 528 码 / 亮部 91 码（5.8 倍），`-100` 反向 860 / 2443；探针夹具 `balance 0/+100/-100` 在 Vulkan 1.0 与 1.2 上差 `< 1e-4` 且非空转（+100 vs 0 = 26610.8 码）。
判据：全零混色器必须与关闭状态**逐字节相同**（GPU A/B 49152 B 两次均等，且与改造前内核一致）；真中性灰在 8 段 × hue/sat/lum × ±100 共 48 组推力下逐位不变；绿段 sat=-100 时橙块与蓝块 0/768，橙段 hue=+50 时绿块与蓝块 0/768；命中块按数千码变化。混色器对 chroma ≤ 0.01 的像素直接短路、0.01–0.02 渐入——片基与配方把最暗几级真的染到 0.0109–0.0204 时，它们算彩色，会响应 yellow/green/cyan，这是设计而不是泄漏。
### WP-3E 光学加光/减淡（`OpticalDodgeBurnNode`）

`adjustments.opticalDodgeBurn` 是**印相曝光前**的局部曝光：host 把 `dEV = clamp(Σ ev_i·w_i, −4, +4)` 按 tier 栅格化成 float32 EV 网格（长边上限 4096；full 33 MP 时 4096×2732 = 44,761,088 B），引擎在 `spk_print_exposure` 与 `spk_curves` 之间双线性采样，因此滚落来自相纸自己的 H&D 曲线。零值（无字段 / `[]` / 全 `enabled:false` / `ev == 0` / 全部 `w == 0`）必须逐位恒等；PV1 不解析、不注入；catalogued minilab 对在 active map 时会**整帧**从合格表切到物理放大机链（§0.1 E.2 的已知代价，不是局部效果）。

```powershell
# 引擎/宿主门禁：Vulkan 1.2、Vulkan 1.0（同一 SPIR-V）与 host 解析/栅格化
ctest --test-dir build/windows -R "optical_dodge_burn" --output-on-failure

# 4096 长边硬边压力（33 MP 平面 + 4096×2732 网格；feather=0 的 linear/radial、
# 37° 斜边、与 live 1600 / preview 3400 网格对比）。t11 起两条 CTest 已注册：
ctest --test-dir build/windows -R "optical_dodge_burn_edgestress" --output-on-failure

# 桌面端：面板控件、侧车往返、零值不写侧车、O 叠加、剪贴板 opt-in 组
cd desktop && npm run check
npx playwright test tests/e2e/dodge-burn.spec.ts
```

判据：
- 零值：全零网格、稀疏零、画面外像素与 `memcmp` 相等；active map 时 `printing.expose.optical_dodge_burn` 计时器必须出现，catalogued 对的 `printing.minilab` 必须消失；清空后回到合格表且与 no-map **像素哈希**相同。
- 硬边：全分辨率 4096 长边网格上，5-95% 过渡带 ≤ 一个网格单元 + 1 印相像素（7028/4096 = 1.716 px）；37°/圆边的 50% 等值线相对解析边界的偏差 ≤ 一个网格单元；覆盖不越出 `[0,1]`（无振铃），且 GPU 与 CPU 双线性参考 < 1e-4 EV（平滑网格实测 9.5e-8；二值硬边因 float32 网格坐标 1 ulp 约 5e-4 EV）。
- 33 MP A/B：`node build/wp3e/t5-verify/tools/ab-dodge-burn.mjs` 在隔离目录里驱动真实 `clearroll-host`（`grain_active=false`、`glare_active=false`，Trap 1），做非 minilab 对（Ektar 100 + Portra Endura）的「后期局部曝光 vs 光学加光」、Endura vs Ilford、默认 minilab 对的换链代价、印相曝光扫描与硬边端到端；输出 `build/wp3e/t5-verify/out/t5/` 的 TIFF16 与 `panels/` 的对比图，`report.md`/`report.json` 记录全部数与未决风险。**整文件 TIFF 哈希不稳定**（内嵌 ICC profile 头带生成时间戳），像素级恒等断言一律用解码后的像素哈希。
- 侧车：`encodeSidecar` 丢弃空 `dodgeBurn`（旧侧车与「删完最后一层」回到改造前文件形状）；wire 只在存在 enabled 且 `ev ≠ 0` 的层时写 `opticalDodgeBurn`。
- 未在本清单自动化：维护者目视 A/B（§7.4）与打包后的 `desktop/scripts/live-verify.mjs` 真机套件；后者需已安装的 `ClearRoll.exe`，本工作树未构建，改用 mock host 的 Playwright spec 覆盖接线。

实测（2026-12-12，本工作树，RTX 4070 Laptop / Vulkan 1.2）：CTest 96/96（WP-3E 子集 3/3）；硬边压力轴向 ESF 2.01 px（一个单元 1.716 px）、37° 斜边 50% 等值线 0.895 px、圆边 1.008 px、无振铃；`npm run check` 151 文件 / 1003 用例（2 realhost 跳过）；Playwright 2 passed；`cargo test --locked` 117 passed / 1 ignored；check-versions / check-hygiene / guardrails 全绿；33 MP A/B 门 44/44（非 minilab 对掩膜外 P99 0 / max 3 codes；默认 minilab 对掩膜外 mean 721.8 / P99 2,503 / max 5,203 codes 的换链代价；`optical(p)==base(4p)` 25 组最大 0 codes；相纸双图哈希互异）。完整数字与未决项见 `build/wp3e/t5-verify/report.md`。

### WP-3I DNG 双光源 / Adobe `.dcp` / 镜头 Opcode / 手动选镜

**S-1 / S-2 实拍测色**。按设计 §8.3 拍摄日光和暖光色卡，保留 ARW 和带双光源标定的 DNG。每张图单独准备 UTF-8 JSON，四个字段如下。

| 字段 | 内容 |
| --- | --- |
| `light` | S-1 用 `"daylight"`，S-2 用 `"warm"` |
| `reference` | 色卡批次、D50 参考值的出处或测量记录 |
| `centers` | 依次给出 24 块中心的 `[x,y]`，按无胶片全尺寸导出图确定，左上为 [0,0]，向右向下为正，整数像素 |
| `lab_d50` | 与坐标顺序相同的 24 组 `[L,a,b]`，取自该实物色卡的参考值 |

在仓库根目录执行。将示例中的文件名换成私有样张与采样记录的实际位置，输出保存在版本库外。

```powershell
py -3 -B engine/tests/wp3i_chart.py --host build/windows/engine/host/clearroll-host.exe --resources build/windows/engine/resources --dng $photo --plan $plan
```

脚本复制样张，隔离缓存，将两组去马赛克都固定在 CPU 路径，分别用 `decoder` 和 `dng-dual` 导出 PV2 无胶片 ProPhoto TIFF16。这样可避免把去马赛克算法的差异计入矩阵校色效果。根据宿主实际返回的矩阵检查是否生效，在原尺寸每块中心的 9×9 范围逐像素线性化后平均，转至 D50 Lab，输出逐块 ΔE00、中位数、P95 与降幅。保留所有曝光的结果，复查 `clipped_channels` 非零的色块。不要拿输出裁切统计代替拍摄时对原始感光数据的曝光检查。

退出码 0 表示两项指标均下降，3 表示至少一项没有下降。20% 降幅和日光 2/4、暖光 2.5/5 的绝对目标是设计 §9.2 的估计值，仍须结合真实拍摄条件判断。合成夹具只用于代码回归。

`host_bayer_rcd.py` 在 Vulkan 默认路径比较未加载、加载中性 DCP 和移除 DCP 的 PV1、PV2 源像素，并逐条带核对 PV2 原尺寸 TIFF16 导出。中性表不应改变去马赛克路径。有效表仍需进入 CPU 浮点处理。可用 `--photo` 传入支持的 Bayer RAW 复测白平衡。

**契约**：`docs/superpowers/specs/2026-12-12-wp3i-dcp-calibration-design.md`（§3–§6、§15 Errata；round 3 含 §4.8 桥接冻结与 Errata-3）。所有像素改变能力都是 sidecar 显式 opt-in；缺省路径必须与 HEAD 逐字节一致（PV1 与 PV2）。

**S-3 暗角对照**。使用有 NumPy、tifffile 的 Python 环境，读取 RAW 还需 rawpy。在仓库根目录运行以下命令。输入文件只读，临时 DNG、宿主缓存和无胶片 ProPhoto TIFF16 均隔离。

```powershell
$probe = @('-B', 'engine/tests/wp3i_vignette.py', '--host', 'build/windows/engine/host/clearroll-host.exe', '--resources', 'build/windows/engine/resources')
python -B engine/tests/test_wp3i_vignette.py
python @probe
python @probe --rggb $rawPhoto
python @probe --flat-dng $nativeUniformField
```

- 不加输入使用合成平场。`--rggb` 则读取实拍 RGGB 有效区，减黑、按白电平归一化后重封到测试 DNG。两者都使用既有测试矩阵和 `wp3i_fixtures.py` 的暗角多项式，先在感光数据上注入逆增益，再写入单个 FixVignetteRadial。比较开启和关闭时相对于未注入副本的线性 RGB 均方根误差。此过程不反推镜头实际暗角。
- `--flat-dng` 直接使用用户提供的均匀照明 DNG。要求 IFD0 的 OpcodeList3 仅含 ID 3，其他列表为空，采样区无裁切。没有无暗角参考帧时，各通道除以各自中央约 20% × 20% 区域的均值，再计算偏离 1 的均方根误差。勿用于普通风景照。
- 三种入口均每 8 像素取一个 RGB 样本，输出参数头十六进制、样本数和校正前后 RMSE。退出码 3 表示误差未下降。工具写入的多项式只验证解码链，真实镜头、几何直线及机内关闭校正的对照需另外记录。
- 2026-12-13 在 Windows Vulkan 上，受控平场的 12,288 个 RGB 样本误差从 0.019520 降至 0.000020。7028×4688 实拍 RGGB 重封样本的 514,508 个 RGB 读数误差从 0.013175 降至 0.003403。外部平场文件入口使用自制测试图复核，未计入相机原生平场验收。

**自动门禁（本机实测 2026-12-12）**

```powershell
Set-Location (git rev-parse --show-toplevel)

# 1. 合成夹具 + 独立数学/宿主 suite（t5）
py -3 engine/tests/wp3i_fixtures.py --out build/wp3i/t5-verify/fixtures
py -3 engine/tests/wp3i_verify.py `
  --host build/windows/engine/host/clearroll-host.exe `
  --resources build/windows/engine/resources `
  --head-host build/wp3i/head-build/engine/host/clearroll-host.exe `
  --head-resources build/wp3i/head-build/engine/resources `
  --fixtures build/wp3i/t5-verify/fixtures --out build/wp3i/t5-verify
#   期望：93/93 host checks + 4 组 A/B；C++ suite 另见 build/wp3i/t5-verify/

# 2. C++ 独立重算（WP3I 数学 + .dcp + opcode + pair 转发；编译命令见完成报告）
.\build\wp3i\t5-verify\wp3i_math_verify.exe build\wp3i\t5-verify\fixtures
#   期望：OK: 4178/4178 independent checks

# 3. 全量门禁
ctest --test-dir build\windows --output-on-failure     # 期望 100% tests passed out of 101
ctest --test-dir build\windows -R wp3i                  # 期望 3/3（fixtures + math + host，t16 已注册）
cd desktop; npm run check                              # 期望 vitest 1112+ passed / 2 skipped
cd src-tauri; cargo test --locked
cd ..\..; node scripts/check-versions.mjs; node scripts/check-hygiene.mjs
```

> t16 已注册 `spk_wp3i_host_verify`（`wp3i_verify.py` 无 `--head-*` 档，CTest 内 52 checks）；HEAD A/B 那半仍只能用 `build/wp3i/head-build` 的隔离 host 手动跑（88 checks）。t20 已修 R-3：`export_tiff16` 先删目标并传 `overwrite:true`，最终检查逐 side 断言 `export_ok && tiff_fresh`；旧“只比 tiff_equal”会让陈旧文件混过门禁（Trap 26）。

> **t24 / R-11（已闭合）**：`wp3i_verify.py` 的 `g_host` 已改为镜像 host 的 `M_old=camera_to_output` + `M_unnorm=帧白点`；t25 在 `metadata.color_calibration` 里公开全精度 `camera_to_output`/`gain`/`matrices_from`（仅 dng-dual 成功时出现）。t24 实测：控制 `same_matrix_d65` gain 与单位阵差 **8.14e-05**；暖光 `dual_warm` `max|G_host−G_ref|=1.13e-05`、ΔE00 median **0.00608**、`max|M_old−重建|=7.8e-08`——报告必须把“t19 参考（模拟）”与“host 实测（metadata）”分行写，不能拿前者冒充后者。 真实 S-1/S-2/S-3 仍 not run。

**E2E（`dev:mock` 内嵌 mock host；镜头组）**

```powershell
cd desktop
$env:PW_BASE_URL = 'http://127.0.0.1:5199'
$env:PW_DEV_SERVER = 'npx vite --host 127.0.0.1 --port 5199 --strictPort'
npx playwright test tests/e2e/lens-wp3i.spec.ts --reporter=list
# 期望 2 passed：内嵌配置切图隔离、重开和清除；默认 sidecar 无 WP-3I 键；三子开关/手选/内嵌 opcode 均回写 sidecar 与
# metadata.lens_correction / lens_opcodes；非 DNG 报 present:false + reason。
```

> 注意：`playwright.config.ts` 的 `reuseExistingServer: true` 会复用 5173 上任意 Vite 服务（本机曾复用到另一个 worktree 的服务，导致页面是旧代码）。跑 WP-3I E2E 必须像上面那样指定独立端口，或先确认 5173 属于本工作树。

**真机 live-verify（需打包应用 + 真相机 RAW/DNG；本轮 not run）**

```powershell
# 维护者：用打包后的 clearroll.exe + 一张 DNG（带 ColorMatrix1/2；有 opcode 更好）
node desktop/scripts/live-verify.mjs --exe <clearroll.exe> --photo <sample.dng> `
  --suite lens --out <out-dir>
# 本轮仓库无打包应用，未运行；`--mock-web` 会被 lens suite 明确拒绝（无 Lensfun DB）。
```

**未做 / 维护者补拍**：仓库内没有 A7 IV 日光/暖光色卡实拍，ΔE00 只给了合成代理（`build/wp3i/t5-verify/host_verify.json` 的 `delta_e00`，标 `proxy`）；真实收敛验收需按设计 §8.3 补 **S-1 日光色卡、S-2 暖光色卡、S-3 带 OpcodeList3 的 DNG**。

**内嵌配置原生回归**。在仓库根目录运行以下命令，`$exe` 指向该工作树构建的 Windows 桌面程序。

```powershell
py -3 engine/tests/wp3i_fixtures.py --out build/wp3i/fixtures
node desktop/scripts/live-verify.mjs --suite embedded-profile --exe $exe --photo build/wp3i/fixtures/embedded.dng
```

脚本在隔离副本上点击内嵌配置，核对 `getState().cameraProfileReport` 中的来源、可用性、请求与应用状态，再读取磁盘配方。重载 WebView 后重新打开并清除配置。检查报告中解码源 RGBA8 的 SHA-256，要求 `before != applied`、`applied == reopened`、`cleared == before`。这张合成 DNG 只验证界面与解码链路，S-1 至 S-3 仍需实拍。

### 3. 改动安装包（打包脚本、依赖 DLL、NSIS 配置）
按 `docs/RELEASE-RUNBOOK.md` 第四节完整执行：`npm run package:windows` → `/S` 静默安装 → `objdump -p` 查宿主 DLL 导入表（无 MinGW 运行库）→ `host_hello.py` 探针 → 双击启动 → `/S` 静默卸载。

### WP-2F-3 智能移除的 Vulkan 内存传输

使用已安装的 da1c031 Vulkan 模型包。Windows 运行库为 `stable-diffusion.dll`，Linux 为 `libstable-diffusion.so`，均从模型所在目录加载同包的 GGML 后端。当前兼容版本通过内存传递 RGB、蒙版和输出。旧 CLI 包和显式设置 `CLEARROLL_SD_CLI` 的配置沿用旧流程。

在 Windows 运行 `py -3 engine/tests/smart_inpaint_memory.py --worker <clearroll-inpaint-worker.exe> --model <model.gguf> --compare-cli <sd-cli.exe>`。测试使用合成区域、隔离临时目录和固定种子，检查同一工作进程的重复请求、未选区域逐字节、临时文件以及 CLI 对照。

大面积消除复测时去掉 `--compare-cli <sd-cli.exe>`，加上 `--large`，在同一进程连续两次跑 1024×1024、20 步。Windows 选中 NVIDIA Vulkan 设备且未指定 GGML 显存偏好时，首次初始化应看到 `smart Vulkan requested device-local buffers`。使用默认 SD 1.5 Q8 消除包（`stable-diffusion-v1-5-inpainting-Q8_0.gguf`）且没有独立 VAE 或 LoRA 时，GeForce RTX 在此尺寸应同时记录 `smart Vulkan convolution=direct`。记录显存峰值及两次的 `elapsed_ms`、`inference_ms`，分开看首步前、采样和采样结束后的耗时。显卡繁忙时不要用单次耗时作硬性门禁。

连续消除回归在 Windows GeForce RTX 上用两到三张不同的大 RAW 副本。每张画一块新选区，使用上述默认包，批量按原尺寸导出。核对每张均有 `convolution=direct`、`step=20/20` 和 `smart worker released after large inpaint`。比较前后各张的采样耗时及含进程开销的 `retouch` 行 `total_ms`，用相同笔画与种子逐张比对修改前后的 TIFF 像素。再导出应命中缓存且无新进程握手。较小输入和旧 CLI 保留进程复用。上面的 Python 测试直接向同一进程发两次请求，检查 `release_worker` 提示和完整输出。桌面端由宿主收齐像素后回收进程。

两分钟实机核对用一张大 RAW 副本。在编辑页画一块新的大面积智能消除，按原尺寸导出。检查笔画边缘与未选区、采样进度和日志中的 `step=20/20`。再次导出应命中缓存。再画一笔，采样中点停止，确认后续导出能正常开始。保留默认的 180 秒超时保护，超时前的采样检查点可用于定位卡顿阶段。

### WP-2F-3 Debug Vulkan Shader 热重载

1. 先完成 CMake Debug 宿主构建。运行 `py -3 engine/tools/watch_vulkan_shaders.py --build-dir <Debug 构建目录> --slangc <slangc>`。使用仓库固定版本的 Slang。仅修改 `.comp` 和 `.glsl` 时可沿用现有生成文件。
2. 把监听器输出的路径设为 `CLEARROLL_SHADER_RELOAD_DIR`，再启动 Debug 宿主。下一次使用相关着色器时，宿主提交现有命令缓冲区后替换 Vulkan 管线。改动描述符、工作组大小或推常量布局后需重建宿主。源码编译失败时继续使用最近一次通过的着色器。
3. 构建 `spk_vulkan_smoke` 后运行 `py -3 engine/tests/shader_reload_checks.py --build-dir <Debug 构建目录>`。可分别设 `SPEKTRAFILM_VULKAN_API=1.2` 和 `1.0` 复测，覆盖同进程像素变化、无效 SPIR-V 和恢复原管线。

### 4. 改动 GPU、ONNX Runtime 或主体分割模型

在隔离的 Windows 用户目录中打开「设置 → 内容包 → 查看可用内容包」。核对 BiRefNet Lite 排在 ISNet 前，标记为「推荐」。分别测试从签名索引安装和从本地 ZIP 安装。先安装 ISNet，再安装 BiRefNet Lite，确认只有新模型启用。点击 ISNet 的「启用此版本」后，BiRefNet Lite 应自动停用。重启后核对选择未变，添加主体蒙版并确认日志显示 ISNet。切回 BiRefNet Lite 复测。主动停用当前模型后，两者均应停用。旧版若两者均已启用，升级应只保留可用的 BiRefNet Lite。测试时使用未缓存的输入。

1. **应用内 DirectML 与 CPU 回退双路径实测**（主体模型在首次使用主体图层时懒加载）：
   - 在「设置 → 渲染 → 本地 AI 推理 → 加速后端」选择「自动选择（推荐）」，在支持 DirectML 的 Windows 上添加一次主体蒙版，检查应用日志（Windows 默认 `%LOCALAPPDATA%\app.clearroll.desktop\logs\clearroll-*.log`，自定义目录以设置中显示的实际目录为准），确认出现：
     ```text
     subject segmenter: birefnet-lite-fp16.onnx ready (DirectML, <N> intra-op threads)
     ```
   - 在同一处选择「CPU」，重新添加主体蒙版，确认日志含 `birefnet-lite-fp16.onnx ready (CPU,`。桌面端会把设置传给宿主，只设 `CLEARROLL_ORT_EP` 可能仍使用 DirectML。测完恢复原设置。
2. **旧版 ISNet 独立探针**。此工具需要单独准备 `<资源目录>\segmentation\isnet-general-use.onnx`。它只验证旧版 ISNet，BiRefNet Lite 以应用内测试为准。：
   ```powershell
   build\windows\engine\host\spk_segment_bench.exe `
     --synthetic `
     --resources "<资源目录>" `
     --runtime <deps>\onnxruntime\win-x64
   ```
   - **通过标准**：退出码为 `0`，输出包含 `dml provider=DirectML` 且**不包含** `dml_fallback=1`（退出码 `2` 表示 DirectML 静默失败）。
