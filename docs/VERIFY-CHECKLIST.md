# ClearRoll 验证清单与 CI / 环境对照（Verify Checklist）

每次改动按涉及范围勾选对应验证项，并按 `AGENTS.md` 中的三段式（**做了什么 / 没做什么 / 维护者怎么自己核对**）汇报结果。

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
| **引擎与宿主** | MinGW Makefiles + GCC（带静态 `libgomp.a` 与 `-DSPEKTRALAB_STATIC_RUNTIME=ON`），同时编宿主 | MSVC 作业用 Ninja + MSVC 且 `-DSPEKTRALAB_BUILD_HOST=OFF`；安装包里的 `spektralab-host.exe` 由 Linux MinGW-w64 posix 交叉编译（`engine-windows-cross`） |
| **Rust 工具链** | 可能默认 `stable-x86_64-pc-windows-gnu` | `desktop-windows-msvc` 显式 `--target x86_64-pc-windows-msvc`；`package-windows` 默认 msvc |
| **Node.js** | 常见 24.x | CI 全作业统一为 **24.23.0** LTS（含打包内置运行时、`desktop-checks` 与 `hygiene`） |
| **Vulkan 头文件** | `vulkan-sdk-1.4.363.0` + `glslang 16.7.0` | 完全一致；不链接 Vulkan 加载器，由 `volk` 运行时加载 `vulkan-1.dll` |
| **Python** | 建议用 `py -3`（避开 WindowsApps 占位 `python`） | `.github/workflows/parity.yml` 固定 **3.13** |

---

## 二、PR 上的 CI 工作流触发规则（防 Trap 26 假绿）

检查 PR 状态时，必须核对**这次改动实际触发了哪些作业**，不要只看总状态是绿的：

1. **Desktop (Linux, Windows)**（`.github/workflows/desktop.yml`）：目标分支为 `main` 或 `Windows_Linux` 时必跑 `Select jobs`。
   - **仅改 `.md` 文档**：`frontend` 和 `safety_net` 均为 `false`，仅跑 `Select jobs`（1 通过、8 跳过），**未测试应用**。
   - **改动 `engine/**`、`CMakeLists.txt`、`license/**`、`desktop/src-tauri/**`、`desktop/scripts/**`、`desktop/package.json` 或 lockfile**：`safety_net = true`，会跑 Linux/lavapipe 引擎、Windows MinGW 交叉构建、Windows MSVC CTest（注册测试少于 30 会失败）、Linux/Windows 安装包。
   - **改动 `desktop/**`（不含 `desktop/docs/**` 与纯 markdown）**：`frontend = true`，跑 `Frontend checks` 和 `Rust library tests (Windows x64, MSVC)`；只改 UI 不动上述 safety 路径时不会打安装包。
2. **Windows build**：仅改动 `engine/**`、`CMakeLists.txt` 或该工作流时跑（MSYS2 MinGW 干净编译，`-SkipTests`，无 Vulkan 设备）。
3. **Build**（`.github/workflows/build.yml`）：旧 macOS 构建，不作为 Windows 改动判定依据。
4. **Engine parity (public Python reference)**：在目标分支为 `main`（以及遗留的 `Windows_Linux`）且改动 `engine/**` 的 PR 上跑（Linux lavapipe，`--size 256`），另有每日 UTC 03:17 的 schedule 整图回归。

---

## 三、分模块验证步骤

### 1. 改动引擎或渲染（`engine/`）
1. **本机编译与 CTest**：用 `AGENTS.md` 中的 `engine/build-windows.ps1` 编译并在 `build\windows` 跑 `ctest`，**汇报具体通过数**（如 `67/67`）。
2. **Parity（胶片成像未偏移）**：
   - **公开可跑**（无需私有上游 fork）：`engine/tests/parity_upstream.py`、`engine/tests/parity_product_stocks.py`、`engine/tests/calibration_sweep.py`（以及仅需 dylib 的 `engine/tests/bw_checks.py`）。
   - **需私有上游 Python 参考（`PYTHONPATH=<fork>/src`）**：`parity_render.py`、`parity_schema.py`、`parity_session.py`、`parity_grain.py`、`parity_lut.py`、`parity_setup.py`、`parity_exposure.py`。
   - **需 Mac**：`parity_metal_vulkan.py`。本机没跑的项必须如实写进“没做什么”，不可把公开几项说成“全部 parity”。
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
1. **静态检查与单元测试**：
   ```powershell
   cd desktop
   npm run check
   npm run build:agent
   cd src-tauri
   cargo test --locked
   ```
2. **自动化分套件端到端走查与 Agent 一键验证（`testBridge` v3 / `desktop/agent`）**：
   - 前端交互与参数套件（Mock Web 仅验证 UI / 状态流，不可替代真机渲染）：
     ```powershell
     node desktop/scripts/live-verify.mjs --mock-web --suite smoke,film,geometry,masks,library,presets,creative,system,perf --out <out-dir>
     python engine/tools/desktop_acceptance_audit.py <out-dir>\acceptance-measurements.json <out-dir>\acceptance-audit.json
     ```
   - 统一 12 门禁验收入口与 1:1 胶片 A/B 对比审片包（`--mode full` 串起守卫、CTest、物理检查、桌面端检查、Agent 打包、Rust 测试、`realhost` 导出、`smoke.py`、旧目录迁移、Playwright 75 项 E2E、Mock CDP 与真机全套）：
     ```powershell
     node scripts/agent-verify.mjs --mode full --build-dir <engine-build-dir> --host-dir <host-dir> --live-exe <clearroll.exe> --out <out-dir>
     python engine/tools/film_ab_review.py --library <spektrafilm_engine.dll> --resources <resources> --out <out-dir>
     ```
   - Headless Agent CLI / MCP 现已与 `FilmParams`（含 `noFilm`、`border`、`adjustments.local` 等）同步，并提供只读 `analyze` / `analyze_image` 与非破坏 `compare` / `compare_preview` 工具用于前后对比。
3. **真机端到端走查（不可只用 `CLEARROLL_MOCK_HOST=1` / `SPEKTRALAB_MOCK_HOST=1`）**：
   ```powershell
   $env:CLEARROLL_HOST_DIR = '<含 clearroll-host.exe 与 engine 子目录的目录>'
   cd desktop
   npm run dev
   ```
   窗口标题应为 `ClearRoll`。完整走通并截图放进汇报：**图库导入 RAW（出现缩略图）→ 进编辑改片种/曝光（画面随滑块实时变化）→ 导出得到文件 → 回到图库仍能正常选中该照片**（真机也可配合 `live-verify.mjs --suite all --audit-commit` 收集真实主机渲染的 `acceptance-measurements.json`）。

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

PV2 的桌面入口位于「胶片」的更多菜单。用 `node desktop/scripts/live-verify.mjs --suite pv2 --exe <应用程序> --photo <RAW>` 检查切换后的原生画面、落盘的 `processVersion: 2` 和 TIFF16 文件。用 `python engine/tests/host_pv2.py --host <宿主> --resources <资源目录> --photo <RAW> --vulkan-api 1.0 --long-edge 4096` 校验相同目标和尺寸的预览、打样与导出，再切到 Vulkan 1.2 重跑。`--long-edge 0` 检查原尺寸交付，`--subject-mask` 加测主体蒙版。
- 2D LUT 通过纹理取样保留原 Mitchell–Netravali 权重。3D Minilab 会按设备采样精度和 LUT 相邻值的变化量评估线性过滤，精度不足时仍从纹理取值并用原三线性权重计算。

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

### WP-3D 参数化曲线（四区滑块）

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
### WP-3I DNG 双光源 / Adobe `.dcp` / 镜头 Opcode / 手动选镜

**契约**：`docs/superpowers/specs/2026-12-12-wp3i-dcp-calibration-design.md`（§3–§6、§15 Errata；round 3 含 §4.8 桥接冻结与 Errata-3）。所有像素改变能力都是 sidecar 显式 opt-in；缺省路径必须与 HEAD 逐字节一致（PV1 与 PV2）。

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
# 期望 1 passed：默认 sidecar 无 WP-3I 键；三子开关/手选/内嵌 opcode 均回写 sidecar 与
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

**未做 / 维护者补拍**：仓库内没有 A7 IV 日光/暖光色卡实拍，ΔE00 只给了合成代理（`build/wp3i/t5-verify/host_verify.json` 的 `delta_e00`，标 `proxy`）；真实收敛验收需按设计 §8.3 补 **S-1 日光色卡、S-2 暖光色卡、S-3 带 OpcodeList3 的 DNG**；`camera_profile.source='embedded'` 的 UI 端到端待 t14。

### 3. 改动安装包（打包脚本、依赖 DLL、NSIS 配置）
按 `docs/RELEASE-RUNBOOK.md` 第四节完整执行：`npm run package:windows` → `/S` 静默安装 → `objdump -p` 查宿主 DLL 导入表（无 MinGW 运行库）→ `host_hello.py` 探针 → 双击启动 → `/S` 静默卸载。

### WP-2F-3 智能移除的 Vulkan 内存传输

使用已安装的 da1c031 Vulkan 模型包。Windows 运行库为 `stable-diffusion.dll`，Linux 为 `libstable-diffusion.so`，均从模型所在目录加载同包的 GGML 后端。当前兼容版本通过内存传递 RGB、蒙版和输出。旧 CLI 包和显式设置 `CLEARROLL_SD_CLI` 的配置沿用旧流程。

在 Windows 运行 `py -3 engine/tests/smart_inpaint_memory.py --worker <clearroll-inpaint-worker.exe> --model <model.gguf> --compare-cli <sd-cli.exe>`。测试使用合成区域、隔离临时目录和固定种子，检查同一工作进程的重复请求、未选区域逐字节、临时文件以及 CLI 对照。

### WP-2F-3 Debug Vulkan Shader 热重载

1. 先完成 CMake Debug 宿主构建。运行 `py -3 engine/tools/watch_vulkan_shaders.py --build-dir <Debug 构建目录> --slangc <slangc>`。使用仓库固定版本的 Slang。仅修改 `.comp` 和 `.glsl` 时可沿用现有生成文件。
2. 把监听器输出的路径设为 `CLEARROLL_SHADER_RELOAD_DIR`，再启动 Debug 宿主。下一次使用相关着色器时，宿主提交现有命令缓冲区后替换 Vulkan 管线。改动描述符、工作组大小或推常量布局后需重建宿主。源码编译失败时继续使用最近一次通过的着色器。
3. 构建 `spk_vulkan_smoke` 后运行 `py -3 engine/tests/shader_reload_checks.py --build-dir <Debug 构建目录>`。可分别设 `SPEKTRAFILM_VULKAN_API=1.2` 和 `1.0` 复测，覆盖同进程像素变化、无效 SPIR-V 和恢复原管线。

### 4. 改动 GPU、ONNX Runtime 或主体分割模型
1. **应用内 DirectML 与 CPU 回退双路径实测**（主体模型在首次使用主体图层时懒加载）：
   - 默认（`SPEKTRALAB_ORT_EP=auto`）添加一次主体蒙版，检查应用日志（默认 `%APPDATA%\app.spektralab.desktop\logs\spektralab-*.log`），确认出现：
     ```text
     subject segmenter: isnet-general-use ready (DirectML, <N> intra-op threads)
     ```
   - 再设置 `$env:SPEKTRALAB_ORT_EP = 'cpu'` 添加一次主体蒙版，确认日志打印 `CPU`（不要只测 `auto` 成功就当回退路径没问题）。
2. **运行独立基准与防静默回退探针**（模型若为 Git LFS 指针先 `git lfs pull`）：
   ```powershell
   build\windows\engine\host\spk_segment_bench.exe `
     --synthetic `
     --resources engine\resources_product `
     --runtime <deps>\onnxruntime\win-x64
   ```
   - **通过标准**：退出码为 `0`，输出包含 `dml provider=DirectML` 且**不包含** `dml_fallback=1`（退出码 `2` 表示 DirectML 静默失败）。
