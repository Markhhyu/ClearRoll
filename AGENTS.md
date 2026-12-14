# AGENTS.md — ClearRoll AI 协作工作手册

ClearRoll 是 Windows / Linux 桌面胶片暗房应用（胶片与相纸光谱物理模型源自 **spektrafilm**）。前端为 **Tauri 2 + React 19 + Rust**（`desktop/`），渲染在独立子进程 **`clearroll-host`**（C++20 + Vulkan Compute，`engine/`）中执行；RAW 由 LibRaw 解码；主体蒙版通过 ONNX Runtime 运行 BiRefNet Lite 或旧版 ISNet，两个包互斥启用，Windows 优先 DirectML。日常开发在 Windows 上，版本号以 `desktop/package.json` 为准。

**先读文档：**
- **Windows / Linux 真实架构**：`desktop/HOST-PROTOCOL.md`（宿主协议）、`desktop/docs/ARCHITECTURE-RULES.md`（前端分层规则）、`WINDOWS-PORT.md`。
- **物理模型与表面约定**：`ARCHITECTURE.md` 仅参考 **§1–§3（物理模型与管线）** 与 **§7.7（表面一致性）**；该文档其余部分（§0、§7 界面、Swift/Metal）为上游 macOS 旧实现，不代表当前桌面端。
- **按需查阅**：全局文档导航见 `docs/README.md`；发版与打包见 `docs/RELEASE-RUNBOOK.md`；完整验证矩阵与 CI/GPU 核对细则见 `docs/VERIFY-CHECKLIST.md`；维护者本机路径/硬件/代理见本地未入库的 `AGENTS.local.md`（若存在）。

---

## 一、三大不可逾越的核心原则

### 1. Sources first — 模型不能凭直觉编
维护者拍胶片、懂审美，但不是胶片工程师，不能靠肉眼裁决物理参数。**每一条特性曲线、密度、RMS 颗粒度、偶合器量、光晕 PSF 或扫描参数，要么有明确出处，要么不准合入。**

出处优先级：
1. **厂商官方资料**：Kodak / HARMAN / Fujifilm 数据表（参照 `engine/resources_product/NOTICE.md` 的 *Built from* 写法；估算模型必须显式标注 `estimated` 并写清建模依据，如拍立得 / Instax）。
2. **已验证模型与论文**：本文件 Traps、`ARCHITECTURE.md` §8、`WINDOWS-PORT.md` Verification summary。
3. **行业标准**：ISO 6 / ISO 5800（感光度）、ISO 6846（相纸影调范围）、SMPTE / Cineon。
4. **上游参考实现**：`spektrafilm` Python 参考与 `engine/tests/parity_*.py`（已知差异必须命名并写明原因）。
5. **邻近开源实现**：darktable 的 spektrafilm 移植、vkdt 的 `filmsim`、Ansel 的 crystal grain。

### 2. 不要为了修 rendering problem 去污染 material model
胶片和相纸 profile 描述的是**实测物理能力**，不是调色控制面。场景动态范围压缩归胶片前（Scene Placement），输出余量归放相后（EDR），最终观感归 Layer 2。修问题必须改负责该职责的阶段，绝不篡改实测材质数据去掩盖另一阶段的问题。

### 3. Agent 可理解、可接管、可自测（Agent-First Testability）
**后续新增任何核心功能、交互模块或引擎能力，必须同步将其测试能力与语义边界暴露给 Agent**，确保新开上下文的 Agent 仅靠仓库即可理解该功能、接管应用做真机端到端验证并读取量化结果。每项新功能合入前须满足以下 5 条：
1. **契约与状态自省同步**：同步更新 `API-SPEC-callable-render-service.md`、`desktop/HOST-PROTOCOL.md`、`desktop/src/shared/protocol.ts` 及宿主 `params_schema`；关键运行时状态须可通过 `window.__CLEARROLL_TEST__.getState()` / `getFullSidecar()` 序列化读取。
2. **程序化接管接口**：在 `desktop/src/app/testBridge.ts`（`CLEARROLL_TEST_BRIDGE=1`）暴露非模态操作 API，并在关键交互控件上标注稳定的 `data-testid`；涉及图像编辑、审片、参数对比或导出的功能，须同步扩展 `desktop/agent/`（`clearroll-cli` / MCP 工具与 `schema.ts`）。
3. **可量化自动化验证**：补齐可复跑测试——引擎改动补 CTest 与 `engine/tests/*.py`；桌面端改动补 `vitest` / `desktop/tests/e2e/*.spec.ts`，并将关键端到端路径接入 `desktop/scripts/live-verify.mjs` 对应套件或 `scripts/agent-verify.mjs`；断言必须基于像素统计、直方图、文件魔数或明确状态字段，严禁仅靠人工看截图或空跑命令过关（Trap 26）。
4. **隔离与零污染**：全部 Agent 接管与自动化测试必须支持隔离目录或合成样张（`CLEARROLL_TEST_DATA_DIR`、临时 `APPDATA` / `LOCALAPPDATA`、`WEBVIEW2_USER_DATA_FOLDER`），绝不触碰或污染用户真实图库与原图目录（Trap 24 / Trap 35）。
5. **认知文档同步**：同步更新 `AGENTS.md`、`docs/README.md` 或 `docs/VERIFY-CHECKLIST.md` 中的入口说明、速查表或 Traps，不让新能力成为“只存在于代码角落、Agent 无法发现的暗箱”。

---

## 二、仓库结构与关键边界

- **双进程隔离**：`desktop/`（Tauri 2）不直接渲染胶片，而是通过管道驱动 `clearroll-host`（C++20 Vulkan）。运行时**没有 Python**。引擎只返回像素与查找表，JPEG / PNG / TIFF / Cineon 文件写入全部归 `engine/host/`。
- **没有第二条 CPU 胶片渲染器**：胶片管线只有 Vulkan Compute（`engine/src/pipeline/pipeline.cpp`）。CI Linux 无显卡时用 Mesa `lavapipe` 跑同一条 Vulkan 管线。主体分割是独立模块：ONNX Runtime 默认 `auto`（Windows 优先 DirectML，失败退 CPU；桌面端在「设置 → 渲染 → 本地 AI 推理 → 加速后端」选 CPU，未显式配置后端的独立宿主可用 `CLEARROLL_ORT_EP=cpu`，兼容 `SPEKTRALAB_ORT_EP`），日志行为 `subject segmenter: <模型文件名> ready (DirectML|CPU, N intra-op threads)`。
- **共享资产**：`assets/FilmStocks/` 是桌面和 CLI/MCP 的胶片目录与封面单源，由 `scripts/gen-stock-catalog.py` 从引擎 profiles 和入库封面生成。`scripts/bundle-licenses.sh` 更新 `assets/Licenses/`，供桌面和宿主打包。
- **Cineon、图标和翻译**：CMake 从 `assets/DI/` 打包 Cineon LUT；`desktop/scripts/gen-icons.mjs` 从 `assets/icons/` 读取图标图层；双语 keyed 文案维护在 `assets/i18n/`。
- **桌面目标**：Windows 和 Linux。两个平台共用 Vulkan 引擎，原生测试对照公开 Python 参考与已记录的成像基准。
- **资源与宿主查找顺序**：
  - `engine/resources/` 已入库（15 MB 预烘焙数据），编译无需 Python；CMake 自动叠加 `engine/resources_product/profiles`（含黑白胶片与 Ilford Multigrade IV RC，`camera_filter` 见 `API-SPEC-callable-render-service.md` §15）。
  - `desktop/src-tauri/src/host.rs` 按顺序查找宿主：`CLEARROLL_HOST_DIR`（兼容 `SPEKTRALAB_HOST_DIR`）→ 打包内嵌 sidecar（`clearroll-host[.exe]`）→ `build/host-win-x64/`。Windows Debug 桌面还会回退到当前检出的 `build/windows/engine/host/`。
- **Debug Shader 热重载**：`engine/tools/watch_vulkan_shaders.py` 监听 GLSL、Slang，发布到独立构建目录。调试宿主通过 `CLEARROLL_SHADER_RELOAD_DIR` 启用。复跑入口见 `docs/VERIFY-CHECKLIST.md`。
- **协议同步**：`API-SPEC-callable-render-service.md` 与 `desktop/HOST-PROTOCOL.md` 是活契约，改动 wire 字段必须在同一提交同步更新文档与 `desktop/src/shared/protocol.ts`。

---

## 三、常用构建与最小验证门禁

> 完整本机/CI 差异、依赖清单、Parity 门槛、安装包与 DirectML 验证步骤见 `docs/VERIFY-CHECKLIST.md` 与 `docs/RELEASE-RUNBOOK.md`；本机 `<deps>` 与路径见 `AGENTS.local.md`。

```powershell
# 1. Windows 引擎 + 宿主（必须在当前 pwsh 中调用，勿用 pwsh -File 传数组）
$d = '<deps>'
$extra = @("-DSPEKTRALAB_CODECS_DIR=$d/export-codecs", "-DSPEKTRALAB_NASM=$d/export-codecs/nasm-2.16.03/nasm.exe")
& .\engine\build-windows.ps1 -HostBuild -Jobs 8 `
  -VulkanIncludeDirectory "$d\Vulkan-Headers\include" `
  -GlslangExecutable "$d\glslang-16.7.0\bin\glslang.exe" `
  -LibRawSourceDirectory "$d\LibRaw-0.22.3" `
  -InputCodecPrefix "$d\input-codecs\install" `
  -LensPrefix "$d\lens-codecs\install" `
  -ExtraConfigureArguments $extra

# 2. 引擎 CTest（核对通过总数，不能只看退出码；基线约 93 项，会随新用例增长）
ctest --test-dir build\windows --output-on-failure

# 3. 桌面端静态检查 + 前端单测 + Rust 测试
cd desktop
npm run check          # typecheck + eslint + arch(--strict) + vitest
npm run build:agent    # 构建并验证 Agent CLI / MCP 打包产物
cd src-tauri
cargo test --locked

# 4. Agent 一键编排验证 / 分套件端到端走查 / 胶片 A/B 审片包
node scripts/agent-verify.mjs --mode fast --out <out-dir> --mock-web
node desktop/scripts/live-verify.mjs --mock-web --suite smoke,film,geometry,masks,perf --out <out-dir>
python engine/tools/film_ab_review.py --library <spektrafilm_engine.dll> --resources <resources> --out <out-dir>

# 5. 真机启动调试（禁止用 CLEARROLL_MOCK_HOST=1 / SPEKTRALAB_MOCK_HOST=1 宣称胶片渲染正常）
$env:CLEARROLL_HOST_DIR = '<含 clearroll-host.exe 与 engine 子目录的目录>'
cd desktop && npm run dev
```

**Windows 常见环境坑（速记）：**
- 使用 `py -3` 启动 Python，**不要用** `PATH` 上的 WindowsApps 占位 `python`。
- 不要为了“与 CI 一致”改掉本机已验证的 MinGW 构建命令（CI 的 MSVC 作业用 CMake 4.x 且 `-DSPEKTRALAB_BUILD_HOST=OFF`，安装包宿主由 Linux MinGW 交叉编出）。

### Agent 接管与 5 层测试面速查表

| 层级 | 核心入口 / 工具 | 作用与接管方式 |
| --- | --- | --- |
| 1. 引擎物理层 | `ctest` + `engine/tests/*.py`（13 个脚本）+ `engine/tools/film_ab_review.py` | 验证 Vulkan/CPU 算子、颗粒高阶矩、DIR 偶合器、二向色性滤色片、黑白反差与 A/B 审片图表 |
| 2. 宿主协议层 | `.github/scripts/host_hello.py` + `desktop/src/export/realhost.test.ts` + `desktop/agent/smoke.py` | 校验 `clearroll-host` Vulkan 握手、`params_schema`、真实 TIFF/DNG 导出及独立进程边界 |
| 3. 桌面静态 / 单测 / E2E | `desktop`: `npm run check`、`npm run build:agent`、`desktop/src-tauri`: `cargo test --locked`、`npm run test:e2e` | TS 类型、ESLint、六边形架构守卫、Vitest、Rust 迁移/诊断/宿主单测、28 个 Playwright spec（75 用例） |
| 4. 真机桌面端接管 | `CLEARROLL_TEST_BRIDGE=1`（`window.__CLEARROLL_TEST__` `v3`）+ `desktop/scripts/live-verify.mjs` | 通过 WebView2 CDP 驱动真实 `.exe` + Vulkan GPU，覆盖全 10 套测试（`smoke,film,geometry,masks,batch,library,presets,creative,system,perf`） |
| 5. 统一编排 & 用户级 Agent | `scripts/agent-verify.mjs --mode fast\|full` + `clearroll-cli` / MCP（`desktop/agent/`） | 一键串起全仓库 **12 道门禁**（含守卫、物理、真机宿主导出、`smoke.py`、隔离旧目录迁移、75 项 Playwright E2E 与真机全套走查） |

---

## 四、踩过的坑（Traps）

> 编号与代码注释严格绑定，**严禁重排编号**。已淘汰的旧 macOS / Python 编号统一收拢在表尾。

- **Trap 1（默认非确定性）**：`glare` 每次运行使用无种子随机场，两次相同配置渲染可差达 `0.042`。做逐像素对比或回归验证时，必须开启 `debug.deactivate_stochastic_effects = true`（或同时关掉 `glare` 和 `grain`）。怀疑引入 bug 前先跑两遍确认可复现。
- **Trap 2（实测 profile 含 NaN）**：如 Portra 400 的 `channel_density` / `base_density` 在 UV/IR 波段含 NaN（表示无实测数据），不可随意报错丢弃或改值，必须在构建光谱常量阶段将其透射率置零（见 `engine/src/core/spectral.cpp`、`json.cpp`）。
- **Trap 6（`float16` 不是免费的）**：IEEE 754 `fp16` 最小次正规数约 `5.96e-8`，会导致 `log10(max(raw, 0) + 1e-10)` 的 `1e-10` 下溢成 `0` 进而产生 `-inf`；实测光谱核用 fp16 存储相对误差达 `2.7e-3`。胶片主链保持 `float32`，不要为了省显存直接降精度。
- **Trap 8（颗粒分布必须检偏度）**：近似噪声模型哪怕 RMS（二阶矩）误差在 0.14% 内，若把偏度（skewness，三阶矩 `1/sqrt(mu)`）压扁成 0，暗部与高光颗粒质感会完全失真。验证颗粒等价性必须同时检查三阶矩。
- **Trap 9（颗粒独立，模糊需 halo）**：逐像素颗粒采样独立无接缝；但 `grain_blur`、微结构等空间模糊若未来分块（tiling），必须留约 `4 px` halo。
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
- **Trap 26（跳过测试也会报 `0 failures`）**：只改 Markdown 的 PR 会跳过所有构建/测试作业；`ctest` 注册 0 个测试也返回 0；缺样张或用 `SPEKTRALAB_MOCK_HOST=1` 同样不报红。判断检查有效必须看**实际跑了哪些作业、通过数和跳过数**。
- **Trap 27（画布内绘制的 UI 颜色须匹配纹理色彩空间）**：任何直接画进画布纹理的纯色（背景留边、蒙版叠加色等）必须先编码到该纹理当前色彩空间（sRGB / Display P3 等），不要照搬旧 macOS ProPhoto/ROMM 硬编码数值。
- **Trap 28（客户端与测试不得硬编码引擎输出色域）**：必须读取 `open` 返回的 `output_color_space` / `params.io`，禁止假设固定为 sRGB 或 ProPhoto（见 `desktop/HOST-PROTOCOL.md`）。
- **Trap 30（`exposure_compensation_ev` 移底片不移相纸亮度）**：放大机自动按曝光补偿重定印相时间，因此 `exposure_compensation_ev` 改变的是场景落在特性曲线上的位置（反差、趾部/肩部），而非成品亮度；调整成品亮度用 `enlarger.print_exposure`。做对照实验时不要拿 Exp. Comp. 当增益。
- **Trap 31（彩色宽容度远窄于影调宽容度）**：Portra 400 + Endura 影调宽容度约 5.66 档，但彩色有效范围仅约 4.2–4.4 档；低于约 `-3.5 EV` 乳剂已未记录色彩，强拉暗部只会得到发灰的亮部。
- **Trap 32（单键快捷键不得抢占聚焦输入框）**：`←/→`、`C/V/H` 等无修饰单键快捷键**禁止**注册为原生菜单 accelerator，必须经 `desktop/src/windows/keys.ts` 的 `isTypingKey` 在输入框聚焦时放行（见 `keys.test.ts` 与 `desktop/tests/e2e/editor.spec.ts`）。
- **Trap 33（单元测试全绿 ≠ 所有界面表面一致）**：规则——**每一个展示照片的表面（画布、导航器、直方图、导出、胶片条裁切框）都必须与画布当前裁切和旋转一致**。新增展示表面或读数必须在 `desktop/src/shared/surfaces.test.ts` 中加裁切 + 90° 旋转对照用例。
- **Trap 34（批量导出期间锁定当前帧切换）**：任何会替用户切换或修改当前打开帧的新入口，必须检查 store 中的 `batchExporting` 锁（见 `desktop/src/state/session.ts`、`filmActions.ts`、`geometry.ts`、`history.ts`、`clipboard.ts`）；但批次内部 `select` 本身不能被锁。
- **Trap 35（Sidecar 存在 AppData，绝不写进原图目录）**：编辑记录由 `desktop/src-tauri/src/files.rs` 存在 `%APPDATA%\app.clearroll.desktop\Sidecars\<name>-<sha256[:16]>.spektra.json`（含文件指纹防重命名丢失；首次启动由 `legacy_migration.rs` 自动从旧 `app.spektralab.desktop` 迁移），仅在首次读取时迁移原图旁旧 `.spektra.json`。应用除用户导出外绝不往照片目录写文件。
- **Trap 36（一次 `vkQueueSubmit` 就是 TDR 的计时单位）**：Windows 默认 2 s 内没完成的提交会复位 GPU，此后进程内的 Vulkan 设备永久丢失（`VK_ERROR_DEVICE_LOST`），宿主只能退出、由桌面端监督重启。批量上限必须按**实测提交耗时**自适应（`vulkan_gpu.cpp::adapt_batch_budget`），慢卡（< 6 GiB 设备本地堆或非独显）从 8 M 线程起步；不要改回固定 96 M，也不要删掉 `dispatch()` 里的预算切分——2026-12 的 Quadro K620 全尺寸渲染必丢设备就是它。

**已归档的历史编号（仅留号保引用，不再生效）：**
- `3 / 4 / 5 / 10`：旧 Python / Numba / MLX / skimage 历史；`14`：旧 macOS bundle 资源回退（见第二节宿主查找顺序）；`25`：Swift `@Observable didSet` 递归；`29`：macOS `kCGImageDestinationEmbedThumbnail`。
- `7`：旧 `colour-science` 隐式 float64 历史；**保留 1 点注意**：`engine/src/core/colour.hpp` 引用了它——不要把同色域 CCTF 中的近似单位 CAT02 矩阵优化掉（会偏移 `3.8e-4`）。

---

## 五、开发约定与硬红线（Do not）

### 约定
- 注释写明 **why** 和**实测数据**；前端为 React + TypeScript，跨线程状态放 Rust（`desktop/src-tauri/`），引擎为 C++20 且 ABI 边界 `noexcept`。
- 新增回归测试先证明在旧代码上变红，再证明修复后变绿；提交信息里记录实际跑过的最小验证门禁。
- 涉及界面变化时若与 `screenshots/` 不符需在提交中说明；替换主 README 截图（`Screenshot_English.webp` / `Screenshot_ZH_HANS.webp`）前先征询维护者，且绝不重采样 1:1 颗粒样图。

### Do not（硬红线）
- **未经维护者明确说「发布」，绝不发布**（不跑 `gh release create`，不手动触发 `publish_windows`；修 bug、合 PR 或本地打测试安装包都不是发布，也不得随意改动 6 处版本号）。一旦获准发版，必须逐条遵守下方「发版硬规程」及 `docs/RELEASE-RUNBOOK.md`。
- **未经要求，不主动 commit 或 push。**
- **不提交无出处的物理数值**（曲线、密度、RMS、偶合器、PSF、滤色片），估算值必须明标 `estimated`。
- **不删除 `SPK_NODE` 与 `Blur::mixture` 的 per-node `flush`**（Trap 19）。
- **不“修复” `kMidgrayProbeColourSpace`**（Trap 21）；不改动 81 × 5 nm 光谱网格、实测 profile 数组和对数曝光轴。
- **不把整图 parity 门槛收紧到 float32 epsilon**（`parity_upstream.py` 门槛为 `FLOAT_TOLERANCE = 3e-5`、`COUNT_OUTLIER_FRACTION = 1e-5`）。
- **不引入与 GPL-3.0-or-later 不兼容的依赖**；`engine/resources/profiles/` 遵守 CC BY-SA 4.0 独立署名。
- **不合入“Agent 无法理解或无法自动化接管测试”的新核心功能**：新增模块、参数或宿主能力必须按本手册 `§1.3` 同步暴露状态自省、接管接口与可量化测试。
- **不把高频交互原型直接合入主干**：画布或面板的 `pointermove` / `wheel` / 连续拖拽热路径，**禁止**每帧触发 React `setState`、全局 Zustand 写入、未缓存的 `getBoundingClientRect()` 或整张 SVG `<path>` 重建；必须使用 2D Canvas / DOM `transform` + 抬笔或节流提交，并附带「高频移动期间零 store 更新」回归单测。
- **不凭单测或单张近景图验收 AI 视觉能力**：涉及分割、消除、自动调色等 AI 模型或后处理改动，必须用一组真实难片（远景小主体、多人、杂乱背景、逆光、高像素 RAW）输出可视化对比图给维护者目视确认，严禁只靠合成图或单测过关。
- **不引入无超时、无回收的子进程或无上限落盘**：新增/修改子进程必须绑定调用超时与父进程异常退出自动回收（如 Windows Job Object）并将 stderr 接入统一日志通道；本地日志与缓存必须具备轮转或容量上限。
- **不继续向“上帝文件”无节制堆砌职责（童子军原则）**：改到 `main.cpp`、`session.ts`、`RightRail.tsx`、`Canvas.tsx` 等历史巨型文件时，顺手把新增或改造的子模块抽成职责清晰的小文件，并用标准工具（`eslint` + `sonarjs`、`knip`、`cargo clippy`、C++ ASan/UBSan、CodeQL）持续清理重复逻辑与死代码，而非机械按行数切分。

### 发版硬规程（每次发版必须逐条遵守）
1. **发版授权**：未经维护者明确要求发版，绝不发版、不改 6 处版本号、不写 `RELEASES.md` 新版本节、不打标签、不跑 `gh release create`、不触发 `publish_windows`；修 bug、合 PR 或本地打测试安装包均不算发版。
2. **版本同步与前序门禁**：用 `node scripts/bump-version.mjs <X.Y.Z>` 同步 6 处版本文件，并通过 `node scripts/check-versions.mjs`、`node scripts/check-hygiene.mjs`、`desktop` 目录 `npm run check`、`desktop/src-tauri` 目录 `cargo test --lib`（涉及 `engine/` 改动时须同步重编宿主/着色器并通过 `ctest`）。
3. **发版说明格式与 PR 强关联**：
   - `RELEASES.md` 与 GitHub Release 正文必须包含 `### 中文` 与 `### English` 双语分节，使用标准多行 Markdown 列表，写用户能看懂的变化。
   - **中英文每一条说明末尾都必须关联对应 PR 链接**，统一格式为 `([#N](https://github.com/Markhhyu/ClearRoll/pull/N))`（多 PR 用英文逗号分隔，如 `([#64](...), [#65](...))`）；发版前先核对上一版本提交到 `HEAD` 的提交记录，确认所有合入 PR 均已对应关联，严禁发布未关联 PR 的发版说明。
4. **防丢换行提取正文**：提取 `RELEASES.md` 发布正文时，**严禁**在 PowerShell 中用 `Out-File -NoNewline` 或 `$()` 捕获 `scripts/release_notes.py` 输出（会吞掉换行导致正文挤成一段）；必须用 Python 直接写出原始 UTF-8 字节文件（`Path.write_bytes(subprocess.check_output([sys.executable, 'scripts/release_notes.py', '<version>']))`），并在 `gh release create` / `gh release edit` 前读取该文件核对换行、标题与 PR 链接。
5. **安装包核验与发布要素**：标签固定为 `v<X.Y.Z>`，GitHub Release 标题固定为 `ClearRoll <X.Y.Z>`（不带 `v`）；上传 `ClearRoll-<X.Y.Z>-x64-setup.exe` 与同名 `.sha256` 前须核验两者 SHA-256 逐字节一致，并确认宿主与 `clearroll-inpaint-worker.exe` 等运行资源已正确打包。
6. **发布后必须线上复核**：执行 `gh release create` 后，必须立刻运行 `gh release view v<X.Y.Z> --json tagName,name,isDraft,isPrerelease,url,body,assets`，逐项核对标题、标签、两个附件、`body` 多行排版及每条中英文说明的 PR 链接均完整无误后，才算发版完成。

---

## 六、验证汇报规范（每次交付必填三段）

维护者不靠读代码或猜界面判断软件是否正常。**禁止把“应该没问题”写成“已验证”**，每次交付必须包含以下三块（各模块具体验证步骤见 `docs/VERIFY-CHECKLIST.md`）：
1. **做了什么**：实际执行的命令或操作，以及输出中的真实数字（通过几项、最大误差、交错耗时）。
2. **没做什么**：受限于缺少设备、缺少样张或 CI 未触发而未跑的项。
3. **维护者怎么自己核对**：针对每一条“没做的”，给出具体点哪里或跑哪条命令、正确的表现长什么样。

---

## 七、需求开发与工程质量管控流程

任何新功能、画布高频交互、AI 模型/后处理或子进程改动，**禁止直接闷头写几千行原型一把梭**，必须按以下流程推进：
1. **先给半页中文方案再动手**：说明目标、**不做什么**、涉及目录、高风险边界（性能热路径、超时/崩溃回收、物理数值出处）与验收方式，获维护者确认后再写码。
2. **严格小 PR 切分**：一个 PR 只解决一件事，单 PR 净改动原则上控制在 `500–800` 行以内；大需求拆成「契约/数据层 → 引擎/逻辑+测试 → UI 交互+真机体验」独立小 PR 按序合入。
3. **先过业界标准自动化门禁**：提 PR 前须通过本地可复现的标准工具链：
   - 仓库卫生与版本：`node scripts/check-versions.mjs`、`node scripts/check-hygiene.mjs`、`node --test scripts/guardrails.test.mjs`；
   - 前端（`desktop/`）：`npm run check`（`tsc` + `eslint` 含 `sonarjs` + `arch-check --strict` + `knip` 死文件检测 + `vitest`）；
   - Rust（`desktop/src-tauri/`）：`cargo clippy --locked --all-targets -- -D clippy::correctness -D clippy::suspicious -D clippy::perf` + `cargo test --locked`；
   - C++ 引擎（`engine/`）：`ctest`（Linux CI 另运行 ASan + UBSan 内存/未定义行为门禁，GitHub 原生运行 CodeQL）。
4. **自动化全绿 ≠ 真机可用**：凡涉及交互手感、渲染画质、AI 分割/消除的改动，必须明确列出 2 分钟真机烟雾步骤（打开真实大 RAW 实操），在真机核对体验后再合并。
5. **跨模块大需求走集成分支**：若必须并行多个子 PR，先落地共用契约（如 `API-SPEC-*`），子分支按序合到集成分支跑完 `docs/VERIFY-CHECKLIST.md` 全套验证后再进 `main`。
