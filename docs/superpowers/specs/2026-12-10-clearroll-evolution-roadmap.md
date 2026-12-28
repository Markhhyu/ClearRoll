# ClearRoll 长期架构路线图（F2 增量实施）

**2026-12-28 四方复评**　近期取舍见[第四版产品计划](../../product/ROADMAP-4.md)和[摄影工作流与 MCP 验收](../../product/PHOTO-WORKFLOW-4.md)。下文按版本保留。

**2026-12-28 产品增补**　CLI / MCP 与[整组摄影流程](../../product/PHOTO-WORKFLOW.md)按[产品计划第 3 版](../../product/ROADMAP.md)维护。保留本页架构决策与各工作包原验收范围。

> **文档状态**：主路线图 v3，2026-12-10 复评。沿用 F2 技术栈，按契约、用户价值与可复现实测调整实施依赖。
> **复评基线**：`main` @ `b1a21f4`（WP-2C Step 0，[#109](https://github.com/Markhhyu/ClearRoll/pull/109)）。原 F2 基线为 `7374c88`。
> **设计目标**：保护既有作品与光谱模型，分批交付可验证的暗房功能；进度和回归基准见完成台账。
> **协作入口**：任何新开 Agent（Antigravity / Codex / Claude Code 等）在承接任意工作包（`WP-*`）前，**必须先看 `§1.4` 全局完成台账**（跳过所有已标记 `[x] 已完成` 的章节，严禁重复阅读与重复验证），再通读根目录 `AGENTS.md`、本文件 `§0–§1` 及所认领的 `WP-*` 章节。

---

## §0 终极架构定论与全局工程不变量

### 0.1 全栈架构终审（已拍板锁定：`F2`，明确淘汰其余 5 套流派）

针对桌面专业图像处理领域的全部 6 套真实架构流派，结合「性能、色彩、81 波段胶片物理、易拓展、易维护、易测试、UI 美学、迁移风险、5 年防重写寿命」9 维量化评估后，正式锁定 **`F2`**，任何后续 Agent 不得擅自偏离该顶层路线：

| 流派 | 架构概述 | 综合评判与决策 |
| --- | --- | --- |
| `F1` | 当前基线小修小补（Vulkan 1.0 命令式 + 4 份重复 Layer 2 + 5 运行时） | 短期可用，但 1–2 年内会撞上大图缩放显存/耗时与代码耦合墙 → **升级演进** |
| **`F2`（采用）** | Tauri + React/WebGPU + Rust 壳 + 独立 C++20 Vulkan 1.2/1.0 宿主 | 保留光谱链、前端和测试资产；共享显示数学、图、ROI 和运行时调整各自按证据推进 |
| `F3` | Tauri + React 面板 + Win32 DirectComposition / Wayland 原生 Vulkan 子画布 | 仅比 F2 视口 ROI 省 ~1–2 ms 拷贝，却陷入 Airspace 空域穿透、透明合成、多屏 DPI 与双 OS 合成器泥潭，脱离 DOM 自动化测试 → **否决**（但在 F2 的 `FrameSink` 留接口） |
| `F4` | 换 Electron / CEF 替代 Tauri 2 | 需重写 9,500 行 Rust 壳层且包体 +100 MB、内存 +200 MB，对 Windows 主力（WebView2 本身即 Chromium）负收益 → **否决** |
| `F5` | 全面迁至 Qt 6 Quick/QML + `QRhi` 原生 Vulkan 场景图（对标 Capture One / Resolve） | 理论三端原生天花板，但须扔掉 5.4 万行 React 前端与全部 Playwright 测试重做 4–6 个月，AI 写 QML 迭代效率远低于 React → **否决** |
| `F6` | 纯 Rust 重写引擎（`wgpu`/`ash`）+ Rust 原生 UI（`GPUI` / `Slint` / `egui`） | 推倒 6.9 万行实测光谱引擎易引入隐性色偏，Rust GUI 中文 IME/复杂控件与测试生态尚不成熟 → **否决**（仅用 Rust 吸收 91 MB `node.exe`） |

### 0.2 锁定 5 大底层正交支柱

1. **保留独立宿主与双 Vulkan 档**。保留现有进程隔离、光谱链、Vulkan 1.2 与 1.0 回退。
2. **共享显示数学**。Slang 优先，正式启用前验证 Vulkan 1.0 兼容产物、1.2、WebGPU WGSL 与 WebGL2 宿主帧回退；现有胶片/打印 shader 继续复用。
3. **阶段与输出边界**。先明确现有阶段的输入、缓存与输出；以缩放、显存与像素误差实测决定 ROI 和图结构投入。
4. **作品与色彩契约**。文件版本独立于成像版本，成像版本随变体与冻结配方保存。PV2 在浮点印相边界保留高光，使用线性 ProPhoto 调色和蒙版，最后到各目标输出。显示 ICC 独立验收。
5. **运行时按收益维护**。保留 Node Agent 与隔离 AI worker；包体、资产、Linux ORT 和 AI 传输独立验证。

### 0.3 4 道「3–5 年绝不推倒重来」架构防火墙

1. **渲染阶段与输出边界**：让像素语义可回归，呈现与输出逐步解耦。
2. **单源着色器防火墙**：`Slang`（或 `WGSL+naga`）+ 跨后端像素 parity CI 门禁，杜绝预览/导出分叉。
3. **`PhotoDocument` + `processVersion` + `Schema SSOT` 防火墙**：作品文件格式（`schemaVersion`）、成像算法版本（`processVersion`）、跨端参数定义三者分离，算法再迭代也不坏老照片、不漂移协议。
4. **模块职责**：按实际功能提取宿主、状态、渲染和面板边界，每步独立验证。

### 0.4 全局 8 条不可违背工程不变量（所有 WP 必须遵守）

1. **物理与材料纯洁性（`AGENTS.md` §1.1 & §1.2）**：不捏造无出处物理参数；不篡改 81×5 nm 光谱网格、实测 profile 数组、`kMidgrayProbeColourSpace = "sRGB"`（Trap 21）、`SPK_NODE` 节点屏障语义（Trap 19）与上游 parity 门槛（`FLOAT_TOLERANCE = 3e-5`）。
2. **`processVersion` 旧图保护**：凡改变既有作品像素输出的算法升级（局部蒙版工作空间、RCD 去马赛克、新色域映射等），必须通过 `processVersion` 隔离；旧作品默认保持原像素外观，允许按副本显式升级对比。
3. **零污染存储边界（Trap 35）**：Sidecar 仅写 `%APPDATA%/app.clearroll.desktop/Sidecars/`；除用户显式导出或显式触发 XMP 同步外，应用绝不往原图目录写文件；高版本 Sidecar 只读/保留未知字段。
4. **高频热路径零抖动**：画布与面板 `pointermove` / `wheel` / 连续拖拽热路径禁止每帧 React `setState`、全局 Zustand 写入、未缓存 `getBoundingClientRect()` 或整条 SVG 重建，并附带回归单测。
5. **多表面一致性（Trap 33）**：画布、导航器、直方图、试片台、软打样、导出必须对当前裁切、旋转与前胶片消除一致。
6. **JPEG Q96–100 画质门禁**：`engine/host/output_codecs.cpp` 对 Q96–100 保留旧浮点头编码器源自 `docs/archive/WINDOWS_WIDE_GAMUT.md` 的 PSNR 门禁；未通过同输入 PSNR / 4:4:4 / ICC / EXIF 对照前禁止替换。
7. **Agent 可测试性（`AGENTS.md` §1.3）**：每项核心能力同步更新协议文档（`HOST-PROTOCOL.md` / `protocol.ts`）、`window.__CLEARROLL_TEST__` 自省、稳定 `data-testid` 及量化测试（严禁空跑或只看截图，Trap 26）。
8. **许可与红线**：禁止引入 GPL-3.0-or-later 不兼容依赖；`WP-2F` 完成共用资产搬迁前禁止删除或移动 `modern_UI/`；未经维护者明确要求禁止 commit / push / 改版本号 / 发版。

---

## §1 三阶段施工拓扑与多 Agent 并行协同规范

### 1.1 实施依赖

```mermaid
flowchart TD
  Base["Phase 1、WP-2A、WP-2B、WP-2C Step 0 已合并"]
  Base --> V["WP-2C-1 成像版本与 PV1 回归"]
  Base --> M["WP-2A-1 场景化性能基线"]
  V --> C["WP-2C-2 浮点印相与 PV2 成片"]
  V --> Doc["WP-3B 变体与持久快照"]
  C --> L["WP-2C-3 WebGPU 实时调色"]
  C --> Grade["WP-3C/3D 改变像素的蒙版和调色工具"]
  M --> T["传输分解、缓存验证与全帧缩放数据"]
  T --> ROI["WP-2E 视口 ROI 可行性"]
  ROI --> Graph["按已验证需求扩大 WP-2D"]
```

WP-2C-4 显示 ICC 可独立验证。WP-3A 右栏、WP-3B 试片锁与试条、WP-3F 图库浏览、WP-3G 16-bit PNG 各自推进。WP-3C 的手柄和叠层可复用已有蒙版数学。

### 1.2 热点文件冲突锁表（多 Agent 并行铁律）

同一时刻**严禁两个并发分支修改同一个热点文件**：

| 热点文件 | Phase 1 独占归属 | Phase 2 独占归属（严格串行） | Phase 3 归属 |
| --- | --- | --- | --- |
| `engine/src/gpu/vulkan_gpu.cpp` | `WP-1A` | `WP-2B` → `WP-2D` | `WP-3G` / `WP-3H` 只添新节点与 `.slang/.comp` |
| `engine/src/pipeline/pipeline.cpp` | — | `WP-2D`（拆出为 `nodes/*.cpp`）→ `WP-2E` | 不再集中修改，各自新增独立 `RenderNode` 文件 |
| `engine/host/main.cpp` | `WP-1A`（退出/缓存）；`WP-1E` 只改 `image_io.cpp` | `WP-2A`（计时透传）→ `WP-2F`（拆为 `handlers/*.cpp`） | 拆完后按模块并行新增 handler |
| `desktop/src/shared/sidecar.ts` | `WP-1C` | `WP-2A`（对接 Schema 生成） | `WP-3B`（variants/snapshots） |
| `desktop/src/state/session.ts` | `WP-1F` | `WP-2C`（WebGPU 拖拽状态）→ `WP-2F`（拆为 `SessionRuntime` + 4 模块） | 拆完后按模块并行 |
| `desktop/src/canvas/Canvas.tsx` | `WP-1D` | `WP-2C`（WebGPU Layer 2 + ICC LUT） | `WP-3A`（L/J/菜单）→ `WP-3C`（线性手柄/O 叠层） |
| `desktop/src/panels/RightRail.tsx` | **Phase 1 不改** | **Phase 2 不改** | **`WP-3A` 率先拆为 `panels/rail/*` 4 子目录**，随后 `3B/3C/3D/3E/3I` 零冲突并行 |
| `desktop/src/styles/theme.css` | 仅允许末尾追加独立段 | `WP-2F` 统一 Token 化与组件 CSS 拆分 | 新组件一律独立 CSS Modules，零硬编码色值 |

### 1.3 下一批施工顺序

1. 先做成像版本保护和场景化性能基线，修改同一热点的 PR 按依赖串行。
2. 交付 PV2 宿主成片和输出一致性，再按真实拖拽收益接入 WebGPU。
3. 日常审片、试片、图库浏览与编码器按独立契约交付。持久变体和快照跟随作品版本模型。
4. 图结构、ROI 和运行时按复现的需求逐步投入。

### 1.4 全局完成台账与防重复读取/验证协议（WP Completion Ledger）

**WP-3J 负片实验进度（2026-12-12，[扫描 ICC #251](https://github.com/Markhhyu/ClearRoll/pull/251)）** [扫描参考图](2026-12-12-wp-3j-negative-inversion.md#带-icc-的扫描参考图) 支持嵌入 RGB ICC 的 PNG。Vulkan 1.0/1.2 下合成 PNG8、PNG16 对量化后解析参考的最大偏差为 0.003412、0.002233 码。同卷实片灰轴与肤色待验收。

**WP-3J 扫描参考图（2026-12-13，`fix/wp-3j-negative-scan-color-tags`）** [PNG 颜色标记](2026-12-12-wp-3j-negative-inversion.md#带-icc-的扫描参考图) 按优先级区分 sRGB 与线性 sRGB，拒绝未支持的 HDR 和色域。Vulkan 1.0/1.2 下 ICC 开启 20/20、关闭复跑后 20/20，合成线性 PNG8、PNG16 对量化后解析参考的最大偏差分别为 0.001756、0.001868 码。同卷实片灰轴与肤色仍待验收。

> **所有 Agent 必须严格遵守以下 4 条完成标记与跳过规则：**
> 1. **启动先查台账，跳过已完成项**：新 Agent 接入时先读下表。凡标为 **`[x] 已完成`** 的工作包，**不要重复通读其正文细节、不要重复跑该 WP 专属的旧验收项**（仅当当前新任务直接改动了该 WP 的契约/接口时，才按需回查其输出结论或受影响单测）。
> 2. **深度验证通过后才允许标完成（Trap 26 铁律）**：严禁仅写完代码就提前勾 `[x]`！必须在本 WP 全部红→绿回归测试、对应全量门禁（`check-versions` / `check-hygiene` / `npm run check` / `cargo test --locked` / `ctest` / `parity_upstream.py` 或专项真机实测）**全部真实跑通且零失败**之后，才允许回写完成标记。
> 3. **回写严格限定 2 处（降合并冲突）**：
>    - ① **更新下表对应单行**（严禁触碰其他 WP 的行）：状态改为 `[x] 已完成`，填上分支/PR 或提交短哈希、完成日期，以及 **1 句量化验证摘要**（例：`ctest 69/69 + 真机 shutdown/EOF 均写出 vk-cache`）；
>    - ② **更新该 WP 正文标记**：Phase 1/2 在对应标题末尾追加 ` ✅ 已完成` 并在标题下加 1 行 `> **完成记录**：...`；Phase 3 在对应表格 WP 编号后追加 ` ✅`。
> 4. **避免并行撞车**：多 Agent 并行时，开分支后可先在各自分支仅改自己这一行；合并入 `main` 前如遇台账相邻行冲突，以保留全部 `[x] 已完成` 记录为准合并。

| WP | 阶段 | 状态 | 名称 | PR / Commit | 完成日期 | 深度验证摘要 |
| --- | :---: | :---: | --- | --- | :---: | --- |
| `WP-1A` | P1 | `[x] 已完成` | Vulkan 缓存落盘 + Host 安全网 + Headroom 优化 | `fix/engine-vk-cache-and-sanitizers` | 2026-12-10 | Windows 引擎+宿主 CTest 82/82 全绿；真机隔离 `LOCALAPPDATA` 实测 `shutdown` 与 `EOF` 均退出 0 且写出 327,877 B `vulkan-pipeline-cache-*.bin`；`spk_raw_headroom` 37,098 项 bit-exact 校验通过；`spk_host_cancel_queue` 通过；`cpp-sanitizers.yml` 覆盖 `BUILD_HOST=ON` |
| `WP-1B` | P1 | `[x] 已完成` | `FrameTransport` 去克隆 + WebGPU 纹理复用 + SQLite 复用 | `perf/frame-transport-webgpu-and-sqlite` | 2026-12-10 | `cargo test --locked --lib`（106 passed / 1 ignored，含 3 项新单测）+ `npm run check`（`vitest` 894 passed / 2 skipped，含 WebGPU 复用红→绿单测）+ `check-versions/hygiene` 全绿 |
| `WP-1C` | P1 | `[x] 已完成` | `PhotoDocument` 契约：`processVersion` + 未来版本保护 + 模型哈希 + 剪贴板补全 | `feat/photo-document-versioning-and-clipboard` | 2026-12-10 | `npm run check`（`vitest` 902 passed / 2 skipped，含 9 项新红→绿测试）+ `build:agent` + `editor.spec.ts` 21/21 + `check-versions/hygiene` 全绿 |
| `WP-1D` | P1 | `[x] 已完成` | 画布 GPU 丢失重建 + `ScrubSlider` 节流 + 中性灰审片背景 | `fix/canvas-recovery-hotpath-and-surround` | 2026-12-10 | 红→绿 6 新单测 + `npm run check`（899/899 passed, 2 skipped）+ Playwright E2E 31/31（含真机 Chromium `WEBGL_lose_context` 恢复与 3 主题中性灰锁定） |
| `WP-1E` | P1 | `[x] 已完成` | 直方图分通道角标 + 无标签 16-bit TIFF 显式输入配置 | `feat/histogram-channel-clip-and-tiff-input` | 2026-12-10 | 红→绿分通道去重与 WebGPU/Worker 一致性单测 + `npm run check`（915 passed / 2 skipped）+ `build:agent` + `editor.spec.ts` 22/22 + 真机 `clearroll-host` 实测无 ICC 16-bit TIFF（32768）从 `(187,188,188)` 精确变为 `(127,128,127)` + 宿主 5/5 CTest 全绿 |
| `WP-1F` | P1 | `[x] 已完成` | 统一作品准备边界 + 修试片台漏消除 + 显影画布软打样 | `feat/recipe-prep-boundary-and-live-softproof` | 2026-12-10 | 红→绿 5 新单测 + `npm run check`（916 passed / 2 skipped）+ `build:agent` + Playwright E2E 25/25（含 `soft-proof.spec.ts` 零 Sidecar 变更）+ 真机 Vulkan `host_soft_proof.py`（sRGB 主画布软打样 == `render_proof` == 导出 TIFF8，最大码值差 `0`，5 色域全绿）+ 宿主 CTest 26/26 全绿 |
| `WP-1G` | P1 | `[x] 已完成` | 协议 / MCP 版本 / 文档漂移与零引用依赖清理 | `chore/sync-protocol-mcp-and-deps` | 2026-12-10 | 红→绿 3 项回归单测 + `npm run check`（895 passed, 2 skipped）+ `npm run build:agent` + 实测 `agent.mjs` MCP `serverInfo.version === 3.5.0` + `check-versions` / `check-hygiene` 全绿 |
| `WP-2A` | P2 | `[x] 已完成` | `Schema SSOT` 代码生成骨架 + 4 段 P95 性能仪表盘 | `arch/schema-ssot-and-e2e-telemetry` | 2026-12-10 | Schema 枚举漂移红→绿，前端 921 项、Rust 106 项、CTest 83/83、公开上游对照 22/22；隔离运行 NSIS 包内应用，RTX 4070 Laptop 渲染 7028×4688 ARW，20 个 Live 样本 T1/T2/T3/T4 P95 为 32.40/7.05/129.87/2.40 ms |
| `WP-2B` | P2 | `[x] 已完成` | Vulkan 1.2 硬件加速底座（PushConstants / VkImage LUT / AsyncStaging） | `arch/vulkan12-push-constants-and-image-luts` | 2026-12-10 | Windows CTest 84/84，Vulkan 1.0/1.2 各通过上游 22/22；33 MP 原尺寸 RGBA16 差 0 码值；同机 Live 整帧 P95 下降 5.51%，T2 P95 下降 1.74% |
| `WP-2A-1` | P2 | `[x] 已完成` | 性能场景与缓存命中分组 | `perf/render-scenario-baseline` | 2026-12-10 | RTX 4070 Laptop / Vulkan 1.2 / 33 MP RAW 实机 10/10；后期（缓存命中，19 帧）、胶片（20 帧）、相纸（20 帧）整帧 P95 分别为 217.20、306.20、165.00 ms；100% 平移 16 次画布提交、0 个宿主帧；合成轨迹 2/2 和旧 Mock 性能套件通过 |
| `WP-2C Step 0` | P2 | `[x] 已完成` | Slang 跨端试验 | [#109](https://github.com/Markhhyu/ClearRoll/pull/109) | 2026-12-10 | 257 个 RGBA32F 像素跨端逐值一致；33 MP 旧路径四种输出逐字节一致 |
| `WP-2C-1` | P2 | `[x] 已完成` | 成像版本贯穿配方与宿主；PV1 回归 | `feat/process-version-render-contract` | 2026-12-10 | 拒绝未知或无效版本且不落盘；33 MP PV1 四路逐字节相同；CTest 85/85、前端 924、双 Vulkan 档各 22/22、真实 CLI/MCP 通过 |
| `WP-2C-2` | P2 | `[x] 已完成` | 浮点印相、线性 Layer 2 与蒙版单源 | `feat/pv2-photo-selection` | 2026-12-11 | Vulkan 1.0/1.2 与 WebView2 浮点最大差 `2.38e-6`；33 MP 原尺寸双目标双位深交付一致；3 张真实难片打样/导出一致；真实桌面切换并保存 PV2；CTest 86/86、前端 931 项通过 |
| `WP-2C-3` | P2 | `[x] 已完成` | WebGPU 实时 Layer 2 | `feat/layer2-webgpu-preview` | 2026-12-11 | 45 MP 连续拖动 3 秒，宿主渲染 IPC / 像素回读各 0；P95 6.1–6.3 ms，GPU 完成 43.5–44.4 帧/秒；同尺寸 8 位最大差 1 码；旧帧拒绝和 WebGL2 回退通过 |
| `WP-2C-4` | P2 | `[~] 进行中` | OS 显示 ICC 和合成验证 | [Windows #212](https://github.com/Markhhyu/ClearRoll/pull/212)、[Linux #216](https://github.com/Markhhyu/ClearRoll/pull/216)、[WebGPU #222](https://github.com/Markhhyu/ClearRoll/pull/222)、[WebGL2 #227](https://github.com/Markhhyu/ClearRoll/pull/227)、[跨屏读取 #232](https://github.com/Markhhyu/ClearRoll/pull/232)、[停稳恢复 #240](https://github.com/Markhhyu/ClearRoll/pull/240)、[多屏路径 #245](https://github.com/Markhhyu/ClearRoll/pull/245) | 2026-12-12 | Windows 16 次并发读取的显示器与 ICC 一致，33 MP RAW 固定输出 3 项哈希保持一致。X11 和 Wayland 虚拟会话各 4 个色块相同。待异 ICC 双屏及 Linux 实机合成验收 |
| `WP-2D` | P2 | `[x] 已完成` | 渲染阶段、缓存依赖与输出边界 | `perf/view-tier-cache-boundary` | 2026-12-11 | 33 MP 更改 live 分辨率后全幅印相命中 0/20→20/20；原尺寸放大桌面驻留峰值减少 125.8 MiB；双 Vulkan 上游对照各 22/22，PV1 四路字节相同 |
| `WP-2E` | P2 | `[x] 评估完成` | 全帧缓存缩放基线与 ROI 可行性 | `test/full-view-roi-feasibility` | 2026-12-11 | 原尺寸平移 16 次画布绘制、0 次宿主渲染。ROI 节省 92% 以上，现有几何裁切超出 `1e-4` 像素门槛，保留全帧 |
| `WP-2F-1` | P2 | `[x] 已完成` | Rust CLI/MCP 迁移的包体和兼容性评估 | `docs/native-agent-runtime-gate`、[#154](https://github.com/Markhhyu/ClearRoll/pull/154)、[#155](https://github.com/Markhhyu/ClearRoll/pull/155)、[#158](https://github.com/Markhhyu/ClearRoll/pull/158)、[#159](https://github.com/Markhhyu/ClearRoll/pull/159)、[#160](https://github.com/Markhhyu/ClearRoll/pull/160)、[#161](https://github.com/Markhhyu/ClearRoll/pull/161)、[#162](https://github.com/Markhhyu/ClearRoll/pull/162)、[#163](https://github.com/Markhhyu/ClearRoll/pull/163)、[#164](https://github.com/Markhhyu/ClearRoll/pull/164)、[#166](https://github.com/Markhhyu/ClearRoll/pull/166)、[#167](https://github.com/Markhhyu/ClearRoll/pull/167)、`feat/rust-agent-package` | 2026-12-11 | 14/14 工具完成迁移并通过 Windows 同机 A/B。无 Node NSIS 实机安装、原生 CLI/MCP 和 33 MP RAW 桌面验收通过，包体 65,313,070 → 42,235,886 B（−35.33%） |
| `WP-2F-2` | P2 | `[x] 已完成` | 拆 `main.cpp`/`session.ts`/`packs.rs` + 封堵 `arch-check` + CSS Token 化 | [#180](https://github.com/Markhhyu/ClearRoll/pull/180)–[#186](https://github.com/Markhhyu/ClearRoll/pull/186)、`refactor/host-export-handlers` | 2026-12-11 | Windows CTest 91/91、Rust 117 项、前端 957 项通过，三套主题计算样式一致，33 MP RAW 的 PV1 全幅 TIFF16、PV2 蒙版旋转 TIFF16、双页 Cineon 和 PV2 打样在拆分前后、Windows Vulkan 1.0/1.2 与串行/流水线中逐像素一致。 |
| `WP-2F-3` | P2 | `[x] 已完成` | 共享资产、Linux ORT、`ggml-vulkan` 内存直传和 Shader 热重载 | `feat/dev-cmake-host-discovery`、`feat/linux-onnx-runtime`、`refactor/shared-stock-assets`、`refactor/shared-runtime-licenses`、`refactor/retire-macos-app`、`refactor/retire-qt-editor`、`refactor/keyed-desktop-translations`、`feat/smart-inpaint-memory`、`feat/debug-vulkan-shader-reload` | 2026-12-11 | Windows Debug 宿主查找、Linux ONNX CPU 推理通过。六类共享资产已迁至 `assets/`，旧 macOS 应用、Xcode 工程和专用 CI 已移除。Windows 桌面构建、双语端到端和真实 Vulkan Cineon 导出通过。已移除废弃的 `windows_UI/` Qt 编辑器。内置英中 UI 文案已收口至 JSON。智能移除已通过 Windows Vulkan 内存直传验收。Debug Vulkan 1.2/1.0 热替换、拒绝无效 SPIR-V、恢复原管线及 Release Vulkan 冒烟通过。 |
| `WP-3A` | P3 | `[x] 已完成` | 暗房四页右栏、Solo Mode、`L`/`J` 审片、Radix 右键和拍立得单图设置 | `feat/per-photo-instant-appearance` | 2026-12-11 | 90 项桌面 E2E 通过，33 MP RAW 的两套拍立得配方重开、打样和单张/批量 PNG16 像素验收通过 |
| `WP-3B` | P3 | `[x] 已完成` | 锁胶片比相纸 + 印放试条 + 虚拟副本（Variants）+ 持久化快照 | `feat/persistent-photo-snapshots` | 2026-12-11 | 33 MP RAW 实测相纸与五档试条、两个虚拟副本、快照重开恢复。配方和像素校验值恢复，原片目录零新增 |
| `WP-3C` | P3 | `[x] 已完成` | 线性渐变手柄 + `O` 蒙版叠加 + 布尔蒙版 + 亮度/颜色范围蒙版 + 局部黑白 | `feat/linear-mask-canvas-handles`、`feat/mask-coverage-overlay`、`feat/mask-range-and-monochrome`、`feat/mask-boolean-components`、`feat/mask-clarity` | 2026-12-11 | 线性手柄与 `O` 叠加已验收（Playwright 红色 140 alpha / Alpha 黑白 / 对比视图隐藏 / 照片零改动，真机宿主 `mask_preview` 255/0/0/255）。范围蒙版落到单源着色器：每层 24→32 float，新增 `opacity`、局部黑白、亮度窗口与颜色窗口；Vulkan 显存与 CPU 参考五组夹具最大差 `7.15e-7`（门限 `1e-4`），PV1 仍走 24 float 旧布局且逐像素不变，CTest 91/91。蒙版列表支持眼睛开关与重命名（隐藏层在两条管线都不参与渲染，`mask_preview` 返回全零，两个动作各自一笔撤销；Playwright 覆盖隐藏、`O` 不绘制、撤销与重开保留名称）。布尔蒙版落到单层多形状：每层 32→128 float，尾部 4 个 24 float 的形状记录（并集为软 screen、交集连乘、差集取补），一个蒙版仍只有一个调色。Vulkan 与 CPU 参考在五组基础上新增「径向 + 并/交/差 三组件」夹具，最大差 `1.01e-6`。局部清晰度也已落地：`spk_clarity_grid` 一趟入口跑「盒降采样 → 横向高斯 → 纵向高斯」，在 ≤1024 px 的网格上建出模糊亮度面，sigma 取网格长边的 0.15%，因此预览与导出看到同一邻域；本地核按蒙版权重把 `Y - blur(Y)` 加回并按亮度比重缩放三通道。Vulkan 与 CPU 参考在 `clarity ±` 两组夹具上最大差 `1.07e-6`；WebGPU 实时路径（`linearPreview.ts`）用同一份烘焙 WGSL 跑同样三次派发，拖动时不再退回宿主帧。CTest 91/91、前端 954 通过 / 2 跳过，CI 全绿。六次合入：#144（手柄）、#146（`O` 叠加）、#156（范围/黑白）、#157（眼睛/重命名）、#165（布尔）、#171（清晰度） |
| `WP-3D` | P3 | `[x] 已完成` | 8 通道 HSL 混色器 + 三向同屏色轮 + 参数化曲线 / TAT 吸管 | `feat/hsl-mixer-8-band` | 2026-12-11 | 8 段 HSL 混色器落到单源 PV2 着色器（settings 32→64 float）。全零与改造前内核逐字节相同（49152 B，含与 HEAD 的 A/B）；真中性灰 48 组单滑块推力 48/48 逐位不变；绿段 sat=-100 时橙/蓝块 0/768、橙段 hue=+50 时绿/蓝块 0/768，命中块峰值 9k–51k 码；chroma ≤0.01 硬短路、0.01–0.02 渐入，净权重恒等时原样返回。CTest 93/93（新增 `spk_vulkan_hsl_mixer` 含 1.0 档）、前端 967 通过、Rust 116 通过。第二步把色轮做成三向同屏（阴影/中间调/高光各自一个轮，双击复位一笔撤销，浅/深主题轮盘与描边对比度 ≥3:1 有单测），并落地真实渲染参数「平衡」：颜色平衡四区之后按「调色精修」滑块 -100..100 → settings[56] 平移 `tonePosition` 分区 ±0.35，零值走三元短路。balance=0 与滑块前内核逐字节相同（键缺失/无 balance/显式 0 三种写法）；+100 暗部变化 528 码、亮部 91 码（5.8 倍），-100 反向 860/2443；探针 `balance 0/+100/-100` 在 Vulkan 1.0/1.2 上最差 5.96e-8 且非空转（+100 相对 0 为 26610.8 码）。CTest 95/95（新增 `spk_vulkan_color_balance` 两档）、前端 993 通过、Rust 117 通过。第三步落地参数化曲线但不新增像素路径：四个区域滑块只按确定性公式生成亮度曲线控制点写进既有的 `curves.luma.points`，宿主与着色器一行不改，所以导出与预览天然一致（真实宿主对比：最大差 2 码、均值 0.906 码、216 列 ≤1 码）。全零返回两点恒等曲线（与 `CURVE_IDENTITY` 逐点相同）；625 组组合 159,744 个采样点单调断点 0、端点精确、最大偏移 0.25+舍入；`highlights=+60` 在 0.25/0.5/0.75 得 0.259375/0.5375/0.834375。`curves.parametric` 四叶在 agent 契约里可写。CTest 95/95、前端 1010 通过、Rust 117 通过、Playwright 5/5。第四步是 Layer 2 白平衡吸管：宿主新增 `sample_linear_print`（读缓存的 live 线性印相，45 MP 上冷 124.9 ms / 热 0.6–0.7 ms，单击只回 300 B），前端 `solveLayer2Neutral` 按 `gains=[1+0.18t,1-0.12g,1-0.18t]` 反解 temperature/tint。真机暖光灰卡：写前极差/均值 18.605%、写后 0.177%（8-bit 码 8.486% → 0.082%），卡片外 16391 像素亮度最大差 0.737 码、>1 码 0 个，写入为绝对值（改视口后点同一张卡 after 帧 sha256 相同）。PV1、半格拼片与显影中一律禁用并写明原因。CTest 96/96、前端 1037 通过、Rust 117 通过、Playwright 4/4。补充（2026-12-12，`feat/agent-hsl-mixer`）CLI / MCP 已支持八色 HSL，每通道按 `bands` 顺序写入 8 个 −100 到 100 的数。合成 PNG 的 PV2 单通道改动在 Rust 与 Node 上产生一致的像素变化，保存重开保留其他通道，4 组非法输入均拒绝且未改写配方 |
| `WP-3E` | P3 | `[x] 已完成` | 放大机物理级局部加光/减淡（`OpticalDodgeBurnNode`） | `feat/wp3e-optical-dodge-burn` | 2026-12-12 | 引擎 CTest 98/98（optical 专项 5/5，含 4096 硬边 2/2）、前端 1003 用例、33MP A/B 44/44（掩膜内 ≥2/255 97.50%、掩膜外 P99 1/max 3 码）、PV1/零值/无 map minilab 逐字节；维护者 2026-12-12 目视 A/B 通过 |
| `WP-3F` | P3 | `[x] 开发与自动化验收完成` | 图库 EXIF 索引 + 秒开 Loupe + 对比/参考视图 + 可选 XMP + 按需大库懒加载 | [#147](https://github.com/Markhhyu/ClearRoll/pull/147)–[#153](https://github.com/Markhhyu/ClearRoll/pull/153) | 2026-12-11 | 镜头＋ISO 查询最慢 3.7 ms，33 MP RAW 通过全套原生图库与原片保护；1 万条冷库回归只处理 4 项视区请求，Windows 5 万条缓存首屏 2.05–2.08 s |
| `WP-3G` | P3 | `[x] 已完成` | Mitchell/Lanczos3 缩图 + Mipmap + 16-bit PNG / AVIF / WebP / JXL / EXR | `feat/png16-export`、`feat/wp-3g-resampling`、`feat/wp-3g-canvas-mipmaps`、`feat/wp-3g-webp-export`、`feat/wp-3g-avif-export`、`feat/wp-3g-jxl-export`、`feat/wp-3g-exr-export` | 2026-12-11 | 缩放和画布 Mipmap 已验收，4× 缩小相位差 127→0，五种新格式的魔数、位深、ICC、EXIF 与像素回读通过，Windows CTest 94/94、前端 975 项、真实 Rust CLI/MCP 冒烟和 JPEG Q96–100 回归通过 |
| `WP-3H` | P3 | `[x] 已完成` | GPU RCD 去马赛克 + 高光恢复 + 轻量色度降噪 + 传统修复画笔 | [RCD #198](https://github.com/Markhhyu/ClearRoll/pull/198)、[Inpaint Opposed #199](https://github.com/Markhhyu/ClearRoll/pull/199)、[Guided Laplacian #200](https://github.com/Markhhyu/ClearRoll/pull/200)、[色度降噪 #201](https://github.com/Markhhyu/ClearRoll/pull/201)、[去紫边 #202](https://github.com/Markhhyu/ClearRoll/pull/202)、[仿制 #204](https://github.com/Markhhyu/ClearRoll/pull/204)、`feat/wp-3h-heal-brush` | 2026-12-12 | #198–#202 已合并。仿制、泊松修复和高反差污点预览通过本机验收，Windows CTest 97/97、前端 1,019 项。33 MP RAW 在 Vulkan 1.0、1.2 下关闭画笔后 PV1、PV2 预览及 1024 长边 TIFF16 像素均恢复 |
| `WP-3I` | P3 | `[~] 进行中` | DNG 双光源 / Adobe `.dcp` 输入 + 无反内嵌镜头 Opcode + 手动选镜 | `feat/wp-3i-dcp-calibration` | 2026-12-12 | 开发与自动化验收完成：CTest 101/101（dual/host_dng/wp3i 全绿）、前端 1112、Rust 117、host_hello PASS；默认路径 PV1/PV2 逐字节；暖光双光源 ΔE00 median 0.006082、host G 对参考 1.13e-5、控制 8.14e-5；`.dcp` 24 色 ΔE00 0.306、效应 2.16 码；待维护者补拍 S-1/S-2/S-3 后验收真机 ΔE00 与真实 opcode |
| `WP-3J` | P3 | `[~] 进行中` | 消费 L1 LUT 包 + 真 HDR 评估 + 物理级真底片翻拍反转 Spike | [LUT 读取 #207](https://github.com/Markhhyu/ClearRoll/pull/207)、[PV2 内核 #208](https://github.com/Markhhyu/ClearRoll/pull/208)、[打样与导出 #209](https://github.com/Markhhyu/ClearRoll/pull/209)、`feat/wp-3j-lut-editor` | 2026-12-12 | 已验签 LUT 包按精确版本读取，17/33/65 阶夹具通过，Windows 真机读取 65 阶 823,875 个浮点值和保留的 33 阶旧版，禁用、缺失与本地未签名包均拒绝。PV2 单源内核支持 0–100% 强度，16 组输入输出空间组合与双精度参考最大差 < 2.01e-6，Vulkan 1.0/1.2 与 WebView2 五组 LUT 最大差 < 1.44e-6。33 MP RAW 预览直接传入 65 阶测试表，回到 0% 后差异 0 像素。桌面接口已贯通 PV2 原生预览、打样和导出。33 MP RAW 输出 1024×683，33 阶旧版 37%、65 阶当前版 100% 与旁路各自的预览、打样、TIFF16 像素在 Vulkan 1.0/1.2 间一致，0% 恢复基线。合成样片串行与流水线 TIFF8 像素相同。Windows 调色面板已接通精确选版和强度。33 MP RAW 选择旧版 2.0.0、37% 后重开，打样与 TIFF16 像素分别保持一致。拖至 64% 期间 WebGPU 绘制 13 帧、主机渲染请求增量 0，1587×1058 确认帧最大差 1 个 16 位码值。撤销重做、PV1 往返、清除重开及缺包拒绝替换通过。`fix/native-agent-look-lut` 补齐原生 CLI / MCP 对已存 LUT 的读取。合成图在旁路、旧版 100%、新版 100%、旧版 37% 下得到 4 组不同像素校验值，缺版时拒绝预览、编辑和常规导出。HDR 评估与负片反转 Spike 单独跟踪 |

---

## §2 Phase 1：基础契约立柱与零风险止血（`WP-1A` ~ `WP-1G`）

> **阶段目标**：不改旧作品像素、不动引擎整体拓扑；5–7 个小 PR 快速清除所有实锤 Bug，并立好 `PhotoDocument`/`processVersion`/统一准备边界，为 Phase 2 换心提供坚固安全网。

### `WP-1A` — Vulkan 管线缓存真实落盘 + Host 安全网 + Headroom 去堆分配 ✅ 已完成

> **完成记录**：分支 `fix/engine-vk-cache-and-sanitizers`（2026-12-10）；验证：Windows 引擎 + `clearroll-host` 全量 CTest **82/82** 全绿（含新增 `spk_host_vk_cache_workflow`、`spk_host_cancel_queue` 与 `spk_raw_headroom` 128×96 OpenMP 并行 bit-exact 37,098 项校验）；隔离 `LOCALAPPDATA` 真机实测 `shutdown` 与 stdin EOF 均以退出码 `0` 写出 `vulkan-pipeline-cache-10de-2820-9a0e0000.bin`（327,877 B），非法 JSON 头返回显式 `bad_request`；`check-versions` / `check-hygiene` 全绿。

- **分支**：`fix/engine-vk-cache-and-sanitizers`
- **实锤依据**：
  1. `engine/src/gpu/vulkan_gpu.cpp:265` 仅在 `~VulkanGpu()` 保存 `VkPipelineCache`，而 `engine/host/main.cpp:4097-4165` 退出走 `std::_Exit(0)` 绕过析构函数，真机宿主两次 0 字节写出（独立 smoke 正常写出 16,733 B）。
  2. `.github/workflows/cpp-sanitizers.yml:43-45` 配置 `BUILD_HOST=OFF`，跳过全部宿主 C++ 代码。
  3. `engine/src/io/raw_headroom.cpp:68-113` 单线程且内层像素循环堆分配 `std::vector<float>`。
- **读写范围**：`engine/src/gpu/gpu.hpp`、`engine/src/gpu/vulkan_gpu.cpp`、`engine/src/pipeline/engine.cpp`、`engine/include/spektrafilm/spk_engine.h`、`engine/host/main.cpp`、`engine/src/io/raw_headroom.cpp`、`.github/workflows/cpp-sanitizers.yml`、对应测试。**禁触**：`desktop/`。
- **详细方案**：
  1. 新增幂等 `gpu::Backend::persist_caches()` 与 `bool pipeline_cache_dirty_`；在 `main.cpp` 的 **5s 空闲钩子（L4008）** 与 **正常 `shutdown`/EOF 进入 `quit(0)` 前（未 `device_lost` 时，持 `g_gpu_mutex`）** 显式调用 `spk_engine_persist_caches()`，之后仍保留 `std::_Exit(0)` 防坏驱动卸载崩溃。
  2. 修复 `main.cpp:4123` 遇到非法 JSON 头静默 `continue` 的挂起隐患（返回显式错误帧）；修复 `g.cancelled`（L4081）改为容量 1024 的有界 FIFO 替代到 256 整表 `clear()`。
  3. `raw_headroom.cpp` 改用栈固定数组 `float ratios[25]` + 外层行循环 OpenMP 并行（保证与旧输出 bit-exact）。
  4. `cpp-sanitizers.yml` 开启 `-DSPEKTRALAB_BUILD_HOST=ON` 对宿主 JSON/IPC/TIFF/SHM/local_adjust/retouch_cache 跑 ASan+UBSan，并加 Trap-26 最小执行测试数门禁。
- **验收门禁**：隔离 `LOCALAPPDATA` 实测真机 `clearroll-host` 渲染后分别正常 `shutdown` 和关闭 `stdin`，断言退出码 `0` 且 `vulkan-pipeline-cache-*.bin` 存在且大小 `> 0`；`raw_headroom` bit-exact 回归；`ctest` 通过总数无回退。

---

### `WP-1B` — 消除 `FrameTransport` 整帧克隆 + WebGPU 纹理复用 + SQLite 持久连接 ✅ 已完成

> **完成记录**：2026-12-10（分支 `perf/frame-transport-webgpu-and-sqlite`）— 已实现 `FrameTransport::insert_with_policy` 跳过 `live`/`render_proof` 帧的 `recent_served` 整帧克隆、`CatalogDbPool` 持久化 SQLite 连接复用、以及 `WebGPURenderer` 同尺寸同格式 `GPUTexture`/`BindGroup` 复用；通过 `cargo test --locked --lib`（106 passed / 1 ignored）、`npm run check`（`vitest` 894 passed / 2 skipped）与 `check-versions/hygiene`。

- **分支**：`perf/frame-transport-webgpu-and-sqlite`
- **实锤依据**：`frame_transport.rs:172-181` 对 `>= 256 KiB` 帧无条件 `bytes.clone()` 入 `recent_served` 留存 15s（连永不落盘的 `live` 帧都拷）；`webgpuRenderer.ts:767-783` 每次 `setImage()` 销毁重建 `GPUTexture`；`catalog_db.rs:28-34` 每命令重新开关 SQLite。
- **读写范围**：`desktop/src-tauri/src/frame_transport.rs`、`desktop/src-tauri/src/lib.rs`、`desktop/src-tauri/src/catalog_db.rs`、`desktop/src/host/tauriTransport.ts`、`desktop/src/host/frameReply.ts`、`desktop/src/canvas/webgpuRenderer.ts`、对应测试。**禁触**：`engine/`、`session.ts`、`Canvas.tsx`。
- **详细方案**：
  1. `FrameTransport::insert` 支持 `retain_for_cache: bool`（`tier === 'live'` 默认 `false`）：`false` 时 `take()` 直接移交 `Vec<u8>` 零克隆；`true` 时被 `frame_cache_write_ref` 消费后立即弹出释放而非死等 15s。
  2. `WebGPURenderer` 为主图与原图纹理记录 `{ tex, width, height, format }`，同尺寸同格式直接复用 `GPUTexture` 与 `BindGroup` 调 `writeTexture()`；仅当尺寸/格式变化或 `device.lost` 才销毁重建。
  3. `catalog_db.rs` 通过 Tauri Managed State 持有一个持久化 `Mutex<Option<Connection>>`（一次性设置 WAL/busy_timeout/FK），写操作仍走 `spawn_blocking`，支持测试注入临时路径。
- **验收门禁**：`cargo test --locked` 证明 `retain_for_cache=false` 零克隆、消费即释放、SQLite 50 次查询复用同连接；`webgpuRenderer.test.ts` 证明同尺寸连续 10 次 `setImage` 仅调用 `createTexture` 1 次；`npm run check` 全绿。

---

### `WP-1C` — `PhotoDocument` 契约立柱：Sidecar 未来版本保护 + `processVersion` + 模型哈希 + 剪贴板补全 + 单图拍立得数据 ✅ 已完成

> **完成记录**：2026-12-10（分支 `feat/photo-document-versioning-and-clipboard`）— 已落地 `CURRENT_SCHEMA_VERSION`/`DEFAULT_PROCESS_VERSION`、`processVersion`、高版本 Sidecar 只读保护与显式副本降级、`decode`/`adjustments` 未知嵌套保留、`RetouchOp.model` 模型溯源、`Sidecar.instant` 单图覆盖、12 组剪贴板（9 组默认含 `postGrade`/`scannerAndMask`，3 组 opt-in）及图库同步补全；通过 `npm run check`（`vitest` 902/902）、`build:agent`、`editor.spec.ts` 21/21 与 `check-versions/hygiene`。

- **分支**：`feat/photo-document-versioning-and-clipboard`
- **读写范围**：`desktop/src/shared/sidecar.ts`、`desktop/src/shared/retouch.ts`、`desktop/src/shared/clipboard.ts`、`desktop/src/shared/instantFrame.ts`、对应 `*.test.ts`、以及调用 `CLIPBOARD_GROUPS` 的复制弹窗文本。**禁触**：`engine/`、`session.ts`、`Canvas.tsx`。
- **详细方案**：
  1. **分离 `schemaVersion`（文件格式 = 3）与 `processVersion`（成像算法版本，缺省 = 1）**：新建或显式升级至 `>= 2` 时才写出 `processVersion`，不平白改写老文件。
  2. **未来版本保护**：读入 `raw.schemaVersion > 3` 时标记 `futureSchemaVersion` 为只读（默认拒绝覆写原字节，需显式另存为当前版本副本）；同时将 `preserveUnknownNested()` 扩展至 `decode` 与 `adjustments`（保留具有显式删除语义的可选字段清单，绝不误复活已删字段）。
  3. **`RetouchOp` 模型溯源**：新增可选字段 `model?: { id: string; version?: string; sha256?: string }` 并无损编解码。
  4. **补全 `CLIPBOARD_GROUPS`**：新增 `'postGrade'`（全部全局显影后 `adjustments`，不含局部蒙版）、`'localMasks'`（默认不勾）、`'scannerAndMask'`（`scannerModel`/`scanUnsharp*`/`contrastMask`/`imagingPath`）、`'geometry'`（默认不勾）、`'framing'`（`filmEdge`/`dateBack`/`border`/`packs.border`/`instant`，默认不勾）；同步升级 `clipChanges()`。
  5. **拍立得单图覆盖结构**：`Sidecar` 新增可选 `instant?: { captionEnabled?: boolean; captionText?: string; captionFields?: Partial<InstantCaptionOptions>; development?: number; gloss?: number }`，缺省回退全局设置。
- **验收门禁**：`sidecar.test.ts` 覆盖 v4 只读保护与未知字段无损往返；`clipboard.test.ts` 验证勾选 `postGrade` 完整复制曝光/白平衡/曲线/色轮/暗角；`npm run check` 全绿。

---

### `WP-1D` — 画布 GPU 丢失完整重建 + `ScrubSlider` 节流 + `Canvas.tsx` 重绘治理 + 可锁定中性灰审片背景 ✅ 已完成

> **完成记录**：分支 `fix/canvas-recovery-hotpath-and-surround`（2026-12-10）；验证：红→绿 6 项新增单测 + `npm run check`（typecheck / eslint / arch-check / knip / vitest 899 passed, 2 skipped）+ Playwright E2E 31/31（含 Chromium `WEBGL_lose_context` 丢失恢复像素一致与 `gl.getError() === 0`、锁定中性灰跨 3 主题不变、testBridge 校验）+ `check-versions` / `check-hygiene` 全绿。

- **分支**：`fix/canvas-recovery-hotpath-and-surround`
- **读写范围**：`desktop/src/canvas/Canvas.tsx`、`desktop/src/canvas/glRenderer.ts`、`desktop/src/canvas/renderer.ts`、`desktop/src/controls/controls.tsx`、`desktop/src/shared/theme.ts`、`desktop/src/state/settings.ts`、`desktop/src/styles/theme.css`（仅末尾追加 surround 变量）、`desktop/src/windows/TopBar.tsx`（或设置页选择器）、对应测试。
- **详细方案**：
  1. `CanvasRenderer` 统一接入 `onContextLost` / `onContextRestored`：WebGL2 恢复后重建 Program/VAO/Texture 并清“已上传”标记；WebGPU `device.lost` 触发带退避（上限 3 次）的自动重建；`Canvas.tsx` 收到恢复回调后递增 `rendererGeneration`、重设色域/背景、重绘 `frameImages` 最新帧，妥善处理恢复期间切图或卸载竞态。
  2. `ScrubSlider` 拖动改为 `requestAnimationFrame` 合并提交，`pointerup` 立刻 flush 并取消挂起 rAF。
  3. 修复 `Canvas.tsx:367-372` 无依赖 `useEffect` 与 L420 `layout` 对象每帧重分配导致的冗余重绘。
  4. `settingsStore` 新增 `canvasSurround: 'follow' | 'black' | 'dark-gray' | 'mid-gray' | 'white'`（新用户默认 `'dark-gray'`），切换 `light / paper / dark` 主题时锁定审片周围灰度不变；接入 `testBridge` 与 `data-testid="canvas-surround-select"`。
- **验收门禁**：模拟 `WEBGL_lose_context` 丢失→恢复后像素读回一致且 `gl.getError() === 0`；同帧 30 次 `pointermove` 至多触发 1 次 `onChange`；锁定中性灰后切换三主题画布背景色不变。

---

### `WP-1E` — 直方图分通道 RGB 溢出角标 + 无标签 16-bit TIFF 显式输入配置 ✅ 已完成

> **完成记录**：分支 `feat/histogram-channel-clip-and-tiff-input`（2026-12-10）；验证：红→绿直方图分通道去重与 WebGPU WGSL / Worker 一致性单测（覆盖 `(255,120,80)` / `(255,255,80)` / `(255,255,255)`）+ `desktop: npm run check`（915 passed / 2 skipped）+ `build:agent` + Playwright `editor.spec.ts` 22/22 + 真机 `clearroll-host` 实测无 ICC 16-bit 灰块 TIFF（32768）覆盖为 `srgb` 后软打样精确从 `(187,188,188)` 变为 `(127,128,127)` + 宿主 5/5 CTest + `check-versions/hygiene` 全绿。

- **分支**：`feat/histogram-channel-clip-and-tiff-input`
- **读写范围**：`engine/host/image_io.cpp`、`engine/host/image_io.hpp`、`desktop/src/canvas/histogram-core.ts`、`desktop/src/canvas/HistogramPlot.tsx`、`desktop/src/canvas/HistogramPlot.test.tsx`、`desktop/src/panels/OutputHistogram.tsx`、`desktop/src/canvas/webgpuRenderer.ts`（同步 WGSL 统计）、`desktop/src/shared/protocol.ts`、`desktop/HOST-PROTOCOL.md`。
- **详细方案**：
  1. `HistogramStats` 扩展 `lowChannels / highChannels: { r: boolean; g: boolean; b: boolean; any: number }`（`any` 必须在逐像素计数阶段去重统计，绝不重复累加）；角标按触顶通道组合着色（R/G/B/黄/青/品红/白）+ 辅助文字/形状提示，并在 tooltip 写清触顶通道与预览采样口径。
  2. `image_io.cpp` 打开非 RAW 时返回 `input_profile: { source: 'embedded-icc' | 'assumed-linear-prophoto' | 'assumed-srgb' | 'user-override', profile_name?: string }`，接受可选 `decode.input_color_space_override: 'auto' | 'srgb' | 'display-p3' | 'adobe-rgb' | 'linear-prophoto'`（默认 `'auto'` 保旧图兼容）；前端在输入区显式展示来源并提供单图覆盖下拉框。
- **验收门禁**：覆盖 `(255,120,80)` / `(255,255,80)` / `(255,255,255)` 的 WebGPU 与 Worker 一致性单测；无 ICC 16-bit 灰块 TIFF（32768）覆盖为 `srgb` 后软打样精确从 `(187,188,188)` 变为 `(127,128,127)`。

---

### `WP-1F` — 统一作品准备边界（`RenderRecipePrep`）+ 修试片台漏消除 + 显影画布目标软打样 ✅ 已完成

> **完成记录**：分支 `feat/recipe-prep-boundary-and-live-softproof`（2026-12-10）；验证：红→绿 5 项新单测 + `npm run check`（typecheck / eslint / arch-check 151 files / knip / vitest 916 passed, 2 skipped）+ `npm run build:agent` + Playwright E2E 25/25（含 `soft-proof.spec.ts` 零 Sidecar 变更）+ 真机 Vulkan `host_soft_proof.py`（高饱和色块 + 默认胶片下主画布软打样 == `render_proof` == 导出 TIFF8 最大码值差 `0`，5 目标色域全绿）+ `host_proof.py` + `host_retouch_cache.py` + 宿主 CTest 26/26 + `check-versions/hygiene` 全绿。

- **分支**：`feat/recipe-prep-boundary-and-live-softproof`
- **前置**：`WP-1C`
- **读写范围**：新增 `desktop/src/export/recipePrep.ts` 及单测；修改 `desktop/src/export/exporter.ts`、`desktop/src/panels/FilmTrials.tsx`、`desktop/src/state/session.ts`、`desktop/src/windows/TopBar.tsx`、`desktop/src/app/testBridge.ts`、`desktop/tests/e2e/soft-proof.spec.ts`。
- **详细方案**：
  1. 提取 `RecipeSnapshot` 与 `prepareSessionForRecipe(host, session, snapshot, opts)`，统一解析 `profile_roots`、按操作摘要幂等同步 `retouchSync`、处理 `scenePlacement` 与 `fullDelta`；让 `FilmTrials.tsx` 与 `exporter.ts` 共同复用，彻底根治试片台快速分支漏传消除。
  2. 在 `sessionStore` 新增纯视图态 `softProof: { enabled: boolean; targetColorSpace: TargetSpace }`（**绝不修改 Sidecar**）；开启后显影主视图走 `export_intent: true`（与 `render_proof`/`export_frame` 同源 CAM16-UCS 路径），TopBar 展示明确状态徽章与超色域/裁切比例，暴露 `testBridge.setSoftProof()` 与 `data-testid="soft-proof-toggle"`。
- **验收门禁**：带 1 条消除打开试片台，断言收到 `retouchSync` 且真机对比消除区域一致；高饱和色块 + 默认胶片下，主画布软打样 == `render_proof` == 导出 TIFF8（码值差 `<= 1`），开关软打样 Sidecar 零变更。

---

### `WP-1G` — 协议/MCP 版本/文档漂移与零引用依赖清理 ✅ 已完成

> **完成记录**：分支 `chore/sync-protocol-mcp-and-deps`（2026-12-10）；验证：红→绿 3 项回归单测 + `npm run check`（typecheck / eslint / arch-check / knip / vitest 895 passed, 2 skipped）+ `npm run build:agent` + 实测 `agent.mjs mcp` `initialize` 返回 `serverInfo.version === "3.5.0"` + 移除 13 个零引用 `d3` 依赖包 + `check-versions` / `check-hygiene` 全绿。

- **分支**：`chore/sync-protocol-mcp-and-deps`
- **读写范围**：`desktop/agent/tools.ts`（`serverInfo.version` 改由 `package.json` 注入消灭 `3.4.2`）、`desktop/HOST-PROTOCOL.md`（同步 14 工具）、`desktop/docs/PACKS.md`（同步 6 种包类型）、`AGENTS.md`（同步 Trap 19 默认批处理状态）、`desktop/package.json` & `package-lock.json`（移除零引用的 `d3-selection`/`d3-zoom`）、`desktop/src/windows/shortcuts.ts`（补 `Ctrl+H`/`[`/`]`/`Ctrl+0`）、`desktop/src/windows/Dialogs.tsx`（去 `'1.10.0'`）、`desktop/src/windows/history.ts`（修 `brush` 中文误译与 `retouch` 描述）。
- **验收门禁**：`check-versions.mjs`、`check-hygiene.mjs`、`npm run check`、`npm run build:agent` 全绿；单测断言 `serverInfo.version === package.json.version`。

---

## §3 Phase 2：`F2` 顶配底座分步换心 — 绞杀榕 6 步法（`WP-2A` ~ `WP-2F`）

> **阶段原则**：每完成 1 个 WP 即合入 `main` 并过全套 parity + 桌面测试，绝不开长期黑盒大分支！

---

### `WP-2A` — `Schema SSOT` 代码生成骨架 + 全链路 4 段 P95 性能仪表盘 ✅ 已完成
> **完成记录**：2026-12-10 · `arch/schema-ssot-and-e2e-telemetry` · 最新 NSIS 包解包运行通过 5 项真机检查，Live 20 帧、Full 1 帧、丢弃过期帧 2 张，设备本地 Vulkan 分配峰值 3,708,085,120 B、宿主 RSS 峰值 430,190,592 B。上游一致性用例中，20 组最大绝对差为 `2.39e-5`，另有 2 组预期差异通过。

- **分支**：`arch/schema-ssot-and-e2e-telemetry`
- **前置**：`WP-1B`、`WP-1C`
- **技术方案**：
  1. **参数 Schema 单一真源（`schema/params.schema.json` + `scripts/gen-schema.mjs`）**：
     - 先收口最易漂移的共享枚举（`filmStock/printStock` 元契约、`targetColorSpace`、`outputFormat`、`localMaskKind`、`cameraSsf`、`scannerModel`）、数值上下界、默认值、Layer 1/2 归属与可复制分组。
     - 一键生成：`engine/src/core/params_schema_generated.hpp`、`desktop/src/shared/params.generated.ts`、`desktop/agent/schema.generated.ts` 及 `HOST-PROTOCOL.md` 能力表片段，并在 `scripts/check-hygiene.mjs`（或新守卫 `check-schema.mjs`）校验生成文件与真源零漂移。
  2. **4 段端到端 P95 埋点**：
     - 为每次渲染分配 `traceId`，采集 `T1 schedule_ms`、`T2 engine_ms`（附 `decode/film/print/view/pack/readback` 子段）、`T3 transport_ms`、`T4 present_ms`、过期帧数 `staleDrops`、峰值 VRAM 与 RSS；扩展 `live-verify.mjs --suite perf` 输出 JSON/Markdown 报告，作为 `WP-2B/2C/2D/2E` 换心前后的硬性量化尺子。
- **验收门禁**：改一个枚举校验生成脚本与 CI 漂移守卫变红→重新生成变绿；跑通安装版 33–45 MP 基线并记录初始 4 段 P95。

---

### `WP-2B` — 引擎硬件加速底座：Vulkan 1.2 微架构升级 ✅ 已完成

> **完成记录**：2026-12-10，RTX 4070 Laptop 使用同一桌面包与 7028×4688 Sony ARW，预热后按 A/B/A/B 采集，每侧 42 个 Live 样本。整帧 P95 379.20 → 358.30 ms，T2 P95 180.27 → 177.14 ms，T3 P95 120.23 → 129.26 ms。原尺寸宿主往返平均 741.89 → 734.85 ms，T2 平均 712.87 → 706.26 ms（每侧 2 次）。光学与 Minilab 的原尺寸 RGBA16 在两个 Vulkan 档位和 WP-2A 基线之间逐值一致。两档各通过上游 22/22（按容差比较的用例最大浮点误差 2.39e-5），Windows CTest 84/84。

- **分支**：`arch/vulkan12-push-constants-and-image-luts`
- **前置**：`WP-1A`
- **读写范围**：`engine/src/gpu/gpu.hpp`、`engine/src/gpu/vulkan_gpu.cpp`、`engine/src/pipeline/pipeline.cpp`（仅 LUT 上传与小参绑定点）、对应 `.comp` 着色器与 `engine/CMakeLists.txt`。
- **详细技术方案**：
  1. **动态 Vulkan 1.2 协商**：探测物理设备 `apiVersion >= VK_API_VERSION_1_2` 时启用 1.2（Timeline Semaphores / Scalar Block Layout），老显卡与低版本驱动自动回退 1.0 兼容路径。
  2. **`vkCmdPushConstants` 替代小参 SSBO**：所有 `<= 128 B` 的算子标量参数改走 Push Constants（通过 `glslang` / `Slang` 编译支持），消除 `inline_arena_` 分配与每 dispatch `vkUpdateDescriptorSets` 开销。
  3. **`VkImage` + 硬件 `VkSampler` 加速 LUT**：将 2D `tc_lut`（192×192×4 RGBA32F）与 3D `minilab` 3D LUT 升级为 `VK_IMAGE_TYPE_2D` / `VK_IMAGE_TYPE_3D` + 线性过滤 `VkSampler`，释放带宽并利用 GPU 纹理缓存（保留 `spk_tc_b` 精确 Mitchell-Netravali 系数或核验误差 `< 1e-5`）。
  4. **双缓冲异步 Staging Ring + 独立 Transfer Queue**：上传与回读采用 2 槽 64 MiB 乒乓 Staging 缓冲，GPU 拷下一块时 CPU 并发 `memcpy` 上一块，消除 `vkWaitForFences` 串行气泡。
  5. **细粒度 Buffer 读写依赖屏障**：为 `VulkanGpu` 增加基于 `BufferId` 活跃读写集合的精确 `VkBufferMemoryBarrier` 发射器，允许独立通道与双半径 DIR 并发执行（保留 `SPK_NODE` 边界内存池安全约束，严守 Trap 19 & Trap 36 自适应 TDR 预算）。
- **验收门禁**：`parity_upstream.py` 全部 22 组配置通过 `FLOAT_TOLERANCE = 3e-5`；CTest 全绿；同机 A/B/A/B 交错实测记录整帧渲染耗时下降幅度与 `T2` 改善。

---

### `WP-2A-1` — 场景化性能基线 ✅ 已完成

> **完成记录**（2026-12-10）：真机报告保留每帧轨迹、执行尺寸和格式、印相缓存命中、胶片计时及过期帧计数，并记录会话级 GPU 分配和宿主 RSS 峰值。7028×4688 原尺寸缩放只有 1 个完整样本，实测 947.60 ms。复跑命令见 [验证清单](../../VERIFY-CHECKLIST.md)。

- 分开记录后期曝光、胶片曝光、相纸、缩放/平移和打开/切图；记录样张、尺寸、格式、实际执行档位、是否重跑胶片与印相缓存、丢帧与内存。由逐帧耗时求分位数。
- WP-2A 与 WP-2B 均调用后期 `setExposure`。WP-2B 每轮 21 个 Live 样本混入两个胶片重算帧。印相缓存命中且 `film = 0` 的每侧 38 帧中，整帧 P95 134.00 → 136.30 ms，T2 11.71 → 12.05 ms，T3 119.32 → 120.23 ms。WP-2B 台账继续保留混合样本结果。
- T3 是宿主往返扣除宿主计时后的差额；分解排队、帧交接和 WebView 取帧后再定位瓶颈。T4 当前止于画布首次提交。扩大 SHM 槽以单独的大图回退基线和内存预算为依据。
- **验收**：合成轨迹验证首帧与重算混入 P95 的情形；真实 RAW 所采数据标识场景和缓存状态，并能追溯至各帧。

### `WP-2C Step 0` — Slang 跨端可行性试验 ✅ 已完成

> **完成记录**：2026-12-10，PR #109；Vulkan 1.2 与真实 WebView2 在 257 个 RGBA32F 像素上逐值一致，故意改错 alpha 时门禁报错。33 MP 预览、软打样与导出四类旧输出逐字节一致。

### `WP-2C-1` — 成像版本贯穿配方与宿主 ✅ 已完成

> **完成记录**：旧宿主接受 `process_version: 99`，新宿主在交互和流水线入口均返回 `bad_request`，版本 1 在同一会话里与缺省逐值一致。33 MP RAW 的 sRGB/P3 预览、软打样和 TIFF16 导出保留原像素。Windows CTest 85/85，前端 924 项和真实 CLI/MCP 通过，Vulkan 1.0/1.2 上游各 22/22。

- 缺省与显式 `1` 均走 PV1，宿主 `hello` 声明支持值，未知版本与无效类型明确拒绝。版本随配方传入显影、试片、软打样、导出、批处理与 CLI/MCP。未来变体可各自选择版本；命名快照保存不可变配方或修订。
- **验收**：旧宿主接受未知版本的行为可复现；新宿主拒绝，拒绝后会话仍可用，拒绝的导出无文件落盘；33 MP PV1 四路输出零差异。

### `WP-2C-2` — 浮点印相与 PV2 宿主成片 ✅ 已完成

- **着色器构建验证（2026-12-10）**：Slang 2026.23.1 生成的曝光与权重试验在 Vulkan 1.0、Vulkan 1.2 和 WebView2 硬件 WebGPU 上逐值一致，CPU 参考最大绝对误差 `4.77e-7`。WebGPU 多行工作组覆盖尾部像素。旧输出脚本当时固定使用 Vulkan 1.2，该项的 33 MP RAW 四路字节对照记录为 1.2。
- **线性印相交接验证（2026-12-10）**：Vulkan 1.0 / 1.2 的全帧与条带路径均保留 `[-0.137860, 1.200501]` 浮点范围，与单独配置的未编码参考最大差为 `0`。交接点位于印相 EDR 之后，目标色域映射和编码由下游执行。随后执行的旧请求保持逐值一致。
- **调色与蒙版单源验证（2026-12-10）**：Slang 的线性 ProPhoto 调色在 Vulkan 1.0、1.2 和 WebView2 上通过 7 组 437 像素夹具，覆盖负值、高光、曲线和四类蒙版。两种 Vulkan 与 WebGPU 的最大差分别为全局 `4.77e-7`、局部 `2.38e-6`。强制裁切 WebGPU 通道时，中性控制断言按预期失败。
- **宿主成片验证（2026-12-10）**：正式 Vulkan 资源加载单源线性调色。在 97×71 夹具上，Vulkan 1.0 和 1.2 的 PV2 同目标预览、软打样和交付像素逐值一致。PV1/PV2 互切正确重建印相缓存。修正旧输出脚本后核对两个宿主的实际 Vulkan 版本，在两档分别重跑 33 MP RAW 的四路字节对照，输出长边 640，差异均为 `0`。
- **宿主协议与 RAW 交付验证（2026-12-11）**：常规单图会话可显式打开 PV2，省略版本的后续渲染继承会话版本。Vulkan 1.0 和 1.2 实测同一 7028×4688 RAW 的 sRGB/P3 预览和 TIFF8/TIFF16 逐像素一致；4096×2732（协议允许的最大打样长边）预览、打样与两种位深 TIFF 仍一致。Windows CTest 86/86，PV1 四路字节差均为 `0`。
- **桌面配方与 Agent 验证（2026-12-11）**：PV2 随配方贯穿打开、预览、试片和导出。桌面连接旧宿主时对 PV2 作品保持只读。前端检查 928 项通过，真实 CLI/MCP 能预览和导出 PV2，预览和导出期间原 sidecar 字节相同。
- **切换与真实场景验收（2026-12-11）**：真实 WebView2 桌面切换 PV2 后画面更新，sidecar 保存版本 2，导出 7028×4688 TIFF16。无 ONNX 模型时，PV2 从稳定的 sRGB 源图生成主体色彩蒙版，并由同一 GPU 着色器调色。三张 RAW 覆盖日落逆光、饱和红橙色和自然光肤色，两种 Vulkan 模式的 sRGB/P3 预览、打样、TIFF8/TIFF16 对拍均一致。[逆光样张 · Rafael](https://discuss.pixls.us/t/backlight-portrait-challenge/62836) · [饱和色样张 · Gopal Nayar](https://discuss.pixls.us/t/processing-without-clipping-the-reds/58520) · [肤色样张 · Fenny](https://discuss.pixls.us/t/portrait-at-a-live-statue-fair/61227)
- **前置**：`WP-2C-1`。在印相边界保留未裁切的浮点线性 ProPhoto 数据，再执行全局、局部调色、目标色域和交付编码。曲线、负值、高光、CAM16 和软打样交付位深各有明确域和验证。
- Slang 产物与编译器固定版本，验收 Vulkan 1.0、1.2、WebGPU 和宿主帧回退；沿用现有胶片与打印算法。
- **验收**：旧图零差异；逆光与高饱和、肤色、四类蒙版、同目标和尺寸的预览/打样/导出通过。中间浮点跨端误差门限 `1e-4`，最终像素另按顺序、位深和目标空间对拍。

- **几何回归（2026-12-11）**：旋转及缩放后的 PV2 仍保留符号与超白，后续蒙版调色可使用完整数值。强制 Vulkan 1.0、1.2 的几何回归和 33 MP PV1 四路字节对拍通过；PV2 的 4096 长边带人物蒙版预览、打样、TIFF8/16 一致；CTest 87/87。

### `WP-2C-3` — WebGPU 实时 Layer 2 ✅ 已完成

- **前置**：`WP-2C-2`。在视口内驻留对应印相和蒙版数据，拖拽更新前端 GPU 调色参数，抬笔同步冻结配方。无 WebGPU 时用宿主帧。
- **验收**：45 MP 连续拖动 3 秒，拖动期间宿主渲染 IPC 和像素回读均为 0，分别记录输入到提交 P95、实际帧率、显存。抬笔后同目标同尺寸的输出对拍，过期帧不会覆盖。

- **进展（2026-12-11）**：宿主可返回调色和几何之前的 PV2 线性印相，拖动前通过既有 SHM 通道取一次快照。33 MP RAW 的 1600 和 2560 长边快照在强制 Vulkan 1.0、1.2 上通过尺寸、数据和缓存依赖检查，CTest 87/87，前端 931 项通过。

- **桌面验收（2026-12-11）**：Windows WebView2、RTX 4070 Laptop，Canon EOS R5 CR3 实际解码 8191×5463。默认 sRGB（Vulkan 1.2）和裁切、旋转、线性蒙版下的 Display P3（Vulkan 1.0）均有 3 秒持续曝光拖动记录。松手后同尺寸、同色域对拍，RGBA16 最大差分别为 2、12 码，换算 RGBA8 均为 1 码。视口资源分配约 163、162 MiB，整卡在拖动前后采样为 5098–5246 MiB。
- **交接验证**：延迟交付的过期宿主帧被拒绝一次，最新配方显示正确。禁用 WebGPU 时 WebGL2 继续使用宿主 PV2 帧。离开适用的单图拟合视图、启用软打样或资源不足时走宿主路径。CTest 87/87，前端 931 项通过，双 Vulkan 档上游对照各 22/22，原 33 MP PV1 四路输出逐字节一致。

### `WP-2C-4` — OS 显示器 ICC

- 验证 Windows WCS、Linux 配置与 WebView/系统合成边界，确立单次显示器转换的责任，覆盖跨屏、无 ICC 和配置失效。
- **验收**：已知 ICC 的 LUT 样值与误差可复跑；跨屏刷新显示；目标软打样及导出像素保持一致。

- **色彩边界**：ClearRoll 把画布标记为实际采用的 sRGB 或 Display P3，WebView 和系统负责显示转换。Windows 只读探针通过当前窗口的显示设备查询 WCS，配置内容或显示器变化可触发画布重画。Windows Advanced Color 的显示转换由系统执行。Linux 保留 WebKitGTK 与桌面合成路径，在 X11 配置和 Wayland 合成器支持经实机验证后再确认显示效果。[WebGPU 色彩边界](https://www.w3.org/TR/webgpu/#color-spaces) · [Chromium 的 Windows ICC 读取](https://chromium.googlesource.com/chromium/src/+/refs/heads/main/ui/display/win/color_profile_reader.cc) · [Windows Advanced Color](https://learn.microsoft.com/en-us/windows/win32/wcs/advanced-color-icc-profiles) · [Linux colord](https://www.freedesktop.org/software/colord/faq.html)
- **已验证（2026-12-11）**：Windows WebView2 读到当前显示 ICC；画布从 sRGB 切换到 Display P3 后，固定 Display P3 目标的打样缓冲及 240×160 TIFF16 像素逐字节一致。输出 ICC 内容一致，测试比较时归零 ICC 生成时间字段。已知 sRGB → Display P3 ICC 红样值为 `(0.9174792, 0.2002899, 0.1385214)`，相对解析参考最大差 `0.0001923`，33³ LUT 的三线性插值与直接 ICC 变换最大差 `0.0011750`。观察器测试覆盖跨显示身份、过期回包、损坏与缺失配置。
- **跨屏验收脚本（2026-12-12）**：[运行步骤](../../VERIFY-CHECKLIST.md#wp-2c-4-windows-显示-icc-与输出隔离)。隔离窗口往返 A → B → A，逐段检查画布重绘序号、WCS 配置和固定输出。Windows WebView2 用 33 MP RAW 实测，同屏 sRGB / Display P3 切换前后，打样缓冲、240×160 TIFF16 像素和去除时间差的输出 ICC 一致。单屏定位和无效屏幕拒绝通过，异 ICC 跨屏项为 `SKIP`。
- **Linux 自动检查（2026-12-12）**：[复跑步骤](../../VERIFY-CHECKLIST.md#wp-2c-4-linux-的-webkitgtk-画布验证) · [运行日志](https://github.com/Markhhyu/ClearRoll/actions/runs/48945338966/job/150539755769)。WebKitGTK 分别使用 Xvfb 和无头 Weston，确认 GDK 后端为 X11 与 Wayland。两次页面快照中，CSS 参考、P3 输入的 2D 画布、sRGB 对照与 WebGL2 画布均为 `(190, 117, 72)`。两次 WebGL2 的 P3 请求均回退到 sRGB，2D 上下文未报告色域标签。只计入虚拟会话和 sRGB 回退覆盖，原生 P3 与物理屏幕效果仍待核对。
- **Windows 画布色域（2026-12-12）**：WebGPU 配置 P3 时，若运行时提供 `getConfiguration()`，读取实际标签后再确定着色器输出。隔离 WebView2 打开同一张 33 MP RAW，WebGPU 和强制 WebGL2 均实测到 float16 画布由 sRGB 切至 Display P3，打样、240×160 TIFF16 像素与归一化 ICC 的 SHA-256 均与 #212 基线一致。另在 WebView2 模拟配置被忽略，全部格式忽略 P3 时保留 float16 sRGB，只有浮点格式忽略时改用 BGRA8 P3。两种情况下宿主与画布标签一致。
- **只读与回退验证（2026-12-12）**：WebGL2 拒绝写入色域时，着色器跟随实际缓冲标签。隔离 WebView2 以 33 MP RAW 验证正常 WebGL2 切换，另模拟 WebGL2 只读、缺少属性、静默拒绝及 WebGPU 静默拒绝。四种回退条件下打样、240×160 TIFF16 像素和归一化 ICC 均与基线一致，P3 项记录为 `SKIP`。只让显影画布拒绝切换的反例按预期失败。
- **Windows 跨屏读取（2026-12-12）**：屏幕标识与 WCS 查询使用同一份显示器信息，读取完成后复核设备名、位置、尺寸与缩放。若变化则在新设备上重试一次，持续变化或断开时丢弃过期结果。5 个新增 Rust 用例覆盖模拟换屏、同几何设备替换、断开与连续变化、缺少设备名和稳定读取。单屏 WebView2 实测 16 次并发查询结果一致，33 MP RAW 的显示器标识、ICC 指纹、打样、240×160 TIFF16 像素及归一化输出 ICC 与 #227 一致。
- **连续移动后的恢复（2026-12-12）**：Windows 在两次原生读取后仍找不到稳定屏幕时，画布等待 120 毫秒再查一次。若持续失联则显示缺失状态，新的窗口事件或卸载会取消旧查询。已知屏幕缺少 ICC 或配置损坏时不轮询。观察器测试 9/9。单屏 WebView2 模拟短暂失联后读回真实 WCS，画布记录只更新一次。用同一张 33 MP RAW 对照 `488efe4`，两版显示 ICC 指纹相同，固定打样、240×160 TIFF16 像素和归一化输出 ICC 哈希一致。
- **多屏验收路径（2026-12-12）**：启动屏缺少有效 ICC 时，脚本会在其他屏幕中寻找有效配置不同的一对，完成往返后返回启动屏。回访时再次核对该屏的 ICC，每次移动都比对打样、TIFF16 像素和输出 ICC。脚本测试 14/14，模拟 1 至 5 屏的 3,905 种组合，2,940 种完成有效往返，965 种正确跳过。单屏 Windows 的 33 MP RAW 固定输出与 #240 一致，跨屏项仍为 `SKIP`。
- **剩余实机验收**：本次只检测到一个物理显示器。仍需在使用不同 ICC 的两台显示器之间移动窗口，在 Linux X11 与 Wayland 会话确认对应合成行为。保持台账为进行中。

### `WP-2D` — 渲染阶段、缓存依赖与输出边界 ✅ 已完成

- 在 `WP-2A-1` 定位具体瓶颈后，复用现有阶段表，核对真实缓存输入、失效与输出所有权。保留 `SPK_NODE` 边界与执行顺序；按观察到的需求逐步提取帧交接和调度。
- **验收**：双档上游 parity、33 MP 旧图逐字节一致、相同场景时延及内存对照。

- **缓存与所有权核对**：源和负片随各自的 tier 驻留。只变更实时长边时失效 live 源、负片和印相。拍摄参数使所有负片与印相失效，相纸重印使印相失效。后期调整、输出色域和成片裁切复用已缓存印相。磁盘显示缓存键区分 PV2 数据。桌面只为具备缓存键并符合大小上限的帧保留写盘引用，避开没有消费者的原尺寸放大帧副本。
- **同机 A/B（2026-12-11）**：7028×4688 Sony A7 IV RAW 在 800/960 live 长边间切换后确认全幅视图，Vulkan 1.0 PV1/PV2 的 P95 为 101.68→21.96 ms、106.04→17.85 ms；Vulkan 1.2 为 115.24→17.15 ms、106.43→19.01 ms。每组 20 帧，输出 SHA-256 一致，宿主峰值差在 0.6 MiB 内。
- **桌面交接 A/B**：同一宿主及 RAW，各 5 次 100% 原尺寸放大。传输 P95 856.99→822.85 ms，渲染请求 P95 1059→1041 ms，主进程工作集峰值 1578.2→1452.4 MiB，画布抽样一致。全尺寸传输仍是主要开销。CTest 89/89，桌面 933 项通过，Rust 107 项通过，双 Vulkan 上游对照各 22/22，33 MP PV1 独立基线四路输出逐字节一致。

### `WP-2E` — 全帧缓存缩放与 ROI 可行性 ✅ 评估完成

- 复用已有 1600 px 测光帧与可配置 live 分辨率。先测全帧缓存下的 100% 平移，再试需全局统计或长尾 IIR 光晕的场景；覆盖裁切、旋转与颗粒绝对坐标。
- **继续条件**：四角及中心与全尺寸裁切对拍，精确结果绝对误差 < `1e-4` 且无接缝，实测收益至少 30%。未通过时保留全帧缓存与精确导出路径。
- **实测结论（2026-12-11）**：用现有几何着色器截取缓存全幅印相，在同一 7028×4688 RAW 上比较四角、中心与相邻块的 16 像素重叠。强制 Vulkan 1.0/1.2 分别测 PV1/PV2，覆盖默认、去除防光晕层并提高光晕强度且启用颗粒、同配置下旋转 90°。光晕配置的真实 `film_blurs` 执行计划为 `swept`。1280×853 ROI 的宿主往返 P95 约 9–11 ms，缓存全帧约 155–177 ms；两档速度均过门槛。最差像素差为 PV1 194 码、PV2 6220 码，旋转后重叠最大差 6 码，像素门槛未通过。本次沿用全帧缓存和精确导出。
- **可复跑基线**：`engine/tests/host_view_roi_probe.py` 输出各场景差值和延迟，`live-verify.mjs --suite full-view-transport` 验证同一 RAW 原尺寸放大 5 次；本次请求 P95 1046 ms，平移期间 16 次画布绘制，宿主渲染 0 次。

---

### `WP-2F` — 条件性的运行时、工程维护与跨平台工作

- **实施顺序**：从正在修改的职责边界和架构守卫做起。CLI/MCP 迁移由包体、启动与能力对照决定；资产搬迁、Linux ORT 与 AI 直传各自立项。
  - `WP-2F-1` (`arch/rust-native-agent-cli-mcp`)：将 `desktop/agent/` 的 14 个 CLI/MCP 工具迁入 Rust `clearroll` 二进制（`clearroll --mcp` / `clearroll-cli`），直接复用 `host.rs`、`files.rs`、`packs.rs`、`workspace.rs`（顺手打通 L1 已安装 `profile` 包可见性），从 `package.mjs` 移除 91 MB 独立 `node.exe`，用现有 `desktop/agent/smoke.py` 100% 回归验通！
    - **迁移基线（2026-12-11）**：已打包 Node v24.23.0 为 91,011,912 B。同一解包内容以 NSIS 3.13 Solid LZMA 压缩，含 Node 63,943,830 B，排除 Node 的体积对照 40,132,518 B，差 23,811,312 B。对照只检验压缩成本，发行包仍使用现有 Node。
    - **启动及能力基线**：隔离配置下每项启动 20 次。CLI `status` P95 75.71 ms，已有 Rust `--agent-files` 的状态 RPC P95 11.86 ms，Node MCP 初始化和枚举工具 P95 62.49 ms。已覆盖 14 个工具的真实 CLI/MCP smoke 通过，包含 PV2、真实 33 MP RAW、访问撤销和原图保护。
    - **L1 profile 兼容与选片（2026-12-11）**：与桌面复用 Rust 包注册表，按照片锁定版本发送渲染资源路径。`stocks` 与 schema 枚举已启用的胶片和相纸，选片写入两者对应的版本锁。Windows 真机验证了保留版本的 CLI/MCP 像素校验和一致、同一 MCP 会话切换版本后输出变化、禁用和缺包拒绝且零写入。33 MP RAW 冒烟通过，原片副本 SHA-256 一致。完整 Rust 运行时迁移仍待完成。
    - **替换验收**：包体和启动数据支持继续迁移。移除运行时前需用完整 Rust 实现复跑同一工具、配方、已验签 L1 profile 包、跨进程租约和错误契约，再做真实 NSIS 包及安装验收。
    - **Rust 元数据工具（2026-12-11）**：实验入口 `--agent-native` 已接通 `get_schema`、`list_stocks`、`list_recipes`。Windows 同机 CLI/MCP A/B 对照覆盖启用 L1 包、旧版导出配方、MCP 握手及提示词、跨进程租约拒绝和运行中撤销。已发行的 Node 包装入口照常使用。
    - **Rust 照片信息（2026-12-11）**：`describe_image` 复用桌面的 Rust 宿主管理器与同一份原生 `probe`，支持 CLI 和持久 MCP 会话。Unicode PNG、单孔半格及 7028×4688 RAW 元数据与现有入口逐字段一致，输入 SHA-256 一致，缺图按原契约拒绝。
    - **Rust 编辑读取（2026-12-11）**：`get_edit` 复用原生侧车身份，按现有配方默认值返回编辑字段。Windows A/B 对照覆盖无侧车、旧版顶层裁切、Swift 曲线控制点、解码覆盖与局部蒙版，返回字段一致，侧车字节及源图哈希一致。
    - **Rust 原生预览（2026-12-11）**：`preview_image` 使用原生宿主导出 JPEG。Windows 同机固定颗粒种子对照覆盖旧版裁切与蒙版、PV1 双孔半格、PV2 33 MP RAW 和锁定 L1 profile，JPEG 字节一致。MCP 预览附件一致，临时文件正常清理。
    - **Rust 像素分析（2026-12-11）**：`analyze_image` 直接读取宿主 RGBA 帧。锁定 L1 profile、PV1 半格与 PV2 33 MP RAW 三组场景，CLI/MCP 的采样计数、像素校验和、通道统计和亮度分位数均与 Node 一致。
    - **Rust 非破坏比较（2026-12-11）**：`compare_preview` 按原契约校验输入并保留补丁字段顺序。Windows 同机比较了曝光和裁切，基线、候选像素统计和差值字段均一致；越界、只读字段和畸形曲线的拒绝结果一致，侧车保持逐字节一致。
    - **Rust 编辑保存与重置（2026-12-11）**：`edit_image` 和 `reset_edit` 在引擎验图后通过原子侧车存储写入，并通知桌面刷新。Windows 同机对照验证 CLI JSON、派生胶片参数、侧车与锁定 L1 profile。另验证活动版本同步、保留其余版本与快照、未来 schema 拒绝时零写入。
    - **Rust 冲印与场景置位（2026-12-11）**：`process_image` 通过同机对照验证求解曝光、冲印状态及侧车，`measure_latitude` 验证完整结果且不写侧车，`place_scene` 验证有效拟合保存与拒绝时零写入。包含 33 MP RAW、半格、L1 锁定版本的 13 项兼容套件通过。
    - **Rust 导出（2026-12-11）**：`export_image` 迁入 Rust。Windows 同机对照验证带水印 JPEG、PNG16、TIFF Deflate/预览页、Cineon LZW 的命名、尺寸、同名加后缀/跳过/覆盖及文件内容（生成的 ICC 日期字段归一化）。另验证拒绝覆盖原片、侧车不变、L1 精确版本，14 项兼容和原有烟测通过。
    - **无 Node NSIS 实机验收（2026-12-11）**：保留 Node 与原生 CLI 两包使用同机同引擎构建，真实 NSIS 包体减少 23,077,184 B（35.33%）。同一发布负载用独立注册名进行 Windows 静默安装、核对已安装二进制哈希，确认无 `node.exe` 和 `agent.mjs`。仅保留系统 PATH 验证 `clearroll-cli.cmd` 和两个 `--mcp` 入口，已安装 `smoke.py` 跑齐 14 项工具；33 MP RAW 桌面打开、曝光、TIFF 导出、重启恢复及卸载通过。签名 L1 profile 夹具验证签名、包哈希、安装及精确版本路径。Windows Rust 115 项、前端 952 项和 Clippy 通过。

  - `WP-2F-2` (`refactor/split-godfiles-and-css-tokens`)： ✅ 已完成
    > **完成记录**：原生宿主、桌面会话、L1 内容包、分层门禁与主题变量均已按范围验证。测试通过：Windows CTest 91/91，Rust 117 项，前端 957 项，版本和仓库卫生检查通过。分项 PR 依次提交，当前等待合入 `main`。
    - 拆解 `engine/host/main.cpp`（4,283 行 → `HostContext` + `rpc_router.cpp` + `session/export/retouch/mask_handlers.cpp`，消灭 `m_export_frame` 与 `pipeline_gpu_export` 重复逻辑）；
      - `rpc_transport` 已接管标准输入输出分帧、长度限制及共享内存槽发布。协议 smoke 覆盖畸形请求后的恢复、64 MiB 包头和 512 MiB 负载边界、截断帧退出。请求校验、取消、队列调度与处理器拆分随后推进。
      - `rpc_router.cpp` 集中维护方法表和交互/后台队列选择，`HostContext` 与 AI 配置处理器已拆出。Windows Debug CTest 91/91 通过；真实宿主协议冒烟覆盖取消、半格、共享输出及 33 MP RAW 探查/缩略图/打开，零失败。
      - `mask_handlers.cpp` 接管蒙版预览和主体源缓存，`retouch_handlers.cpp` 接管应用/同步与修复补丁缓存；会话查找和取消生命周期由 `HostContext` 管理。Windows Vulkan Debug CTest 91/91 通过，包括半格、蒙版预览、修复缓存与取消队列。
      - `session_handlers.cpp` 接管探查、缩略图、会话打开/关闭、半格、重解码、快照与相邻预取，交互和批处理复用同一解码入口。Windows Vulkan Debug CTest 91/91，真实 33 MP RAW Unicode 路径探查、缩略图、完整解码及协议冒烟通过。
      - 交互打样/导出和流水线批处理共用导出渲染阶段、编辑缓存挂起及私有会话释放。单图的右半格场景放置在两条入口都被拒绝。33 MP 同机对照在 Vulkan 1.0/1.2 的串行和批处理下，PV1 全幅 TIFF16、PV2 带蒙版和旋转的 TIFF16、无胶片 TIFF16、双页 Cineon 和 PV2 打样像素均相同。CTest 89/89 与真实 CLI/MCP 回归通过。
        - `export_handlers.cpp` 统一承接打样、单图导出与流水线，共用渲染、局部调色和编码接口。`engine/host/main.cpp` 收至约 1,070 行。最终现场用 7028×4688 RAW 验证自两个宿主构建产生的 PV1 全幅 TIFF16、PV2 蒙版旋转 TIFF16、双页 Cineon 和 PV2 打样像素完全一致，涵盖 Vulkan 1.0/1.2 和串行/流水线。队列取消未生成文件。
        - Windows Debug 验证修复了两处测试基线问题。Phase 2 使用正确的 JSON 字符串与胶片资料，Release 也执行断言；导出并发测试用同步信号验证两条编码线程重叠。两项在 Debug 各连续通过 12 次。合入 WP-2F-3 后加上这两处修复，Windows Debug CTest 91/91，Phase 2 的 Release 测试也通过。
    - 拆解 `desktop/src/state/session.ts`（2,918 行 → `sessionRuntime.ts` + `hostLifecycle` / `renderScheduler` / `sidecarPersistence` / `pairController`）与 `desktop/src-tauri/src/packs.rs`（2,572 行 → `pack_validate` / `pack_install` / `pack_registry`）；
      - L1 校验、流式安装事务和已安装登记已分别落到 `packs/pack_validate.rs`、`pack_install.rs` 和 `pack_registry.rs`。Tauri 命令保持原接口，现有签名索引、拒绝、安装取消、精确版本固定与依赖卸载回归均通过。
      - `hostLifecycle.ts` 接管宿主启动状态、连接恢复和运行时配置；`sidecarPersistence.ts` 接管合并保存队列、边车和半格已写快照以及冲突暂停。原生桌面使用真实 33 MP RAW 通过改曝光、写 TIFF16、正常退出并重开校验，前端 934 项通过。
      - `pairController.ts` 承接建组、孔位填充/替换/移除、测光与构图提交，保留现有窗口与保存接口。前端 957 项通过，Playwright 覆盖半格组回读与正常/慢渲染下的拖放与逆转构图，3 项通过。
      - `sessionRuntime.ts` 接管实时/全分辨率渲染、过期帧丢弃与重试、影像缓存和控件松手后的高清调度，既有 `renderScheduler.ts` 继续管理代次与计时器。前端 957 项和快速切图、16 位预览、半格、线性蒙版的 9 项 E2E 通过。
    - 升级 `arch-check.mjs` 封堵 `panels/windows/canvas/export` 直连 `src/host/*` 与 `@tauri-apps/api/*`，正式接线 `desktop/src/app/commands.ts`；
      - 桌面 HostPort 已补齐打开、半格打开/更新和重新解码的成像版本转发。适配器回归逐项核对 PV2 形参，`npm run check` 通过。
      - 四个界面目录已移除对 `host/` 和 `@tauri-apps/` 的直接依赖。静态类型导入、行内类型导入和动态导入的违规探针都被守卫拦截。菜单、故障弹窗和设置的引擎重启复用应用命令。原生桌面通过 33 MP PV2 保存导出及 ICC 切换前后像素比对，真实 CLI/MCP 通过。
    - 重整 `desktop/src/styles/theme.css`（3,386 行 / 280 硬编码色值 / 222 浅色反补丁）为纯语义 Design Tokens，清理硬编码暗色泄漏。
      - 首批完成弹窗及拼贴遮罩、提示、错误提示、快捷键键帽、活动标签和键盘焦点。深色、浅色和暖纸主题下 10 个选择器的计算样式和 6 张截图一致，设置与拼贴端到端 3 项通过。其余组件与浅色覆盖继续迁移。
      - 窗口栏、侧栏、滑块、数字输入、开关、按钮、菜单及标签迁入主题 Token，移除 46 组独立主题覆盖。三套主题的 36 种状态计算样式一致，工具栏与设置的 6 项端到端测试通过。
      - 胶片/相纸选择器、画布、导航预览、直方图、胶片条和曲线图的色值与状态收口到语义 Token，删除最后一组按组件的主题覆盖。三套主题的 36 种状态计算样式与基线一致，前端生产构建及空画布、相纸试样、设置、拼贴的 7 项 E2E 通过。
  - `WP-2F-3` (`chore/decouple-modern-ui-ai-and-devex`)：
    - 已完成共享资产与 macOS 应用退役。顶层 `assets/` 存放胶片目录、封面、Cineon LUT、许可、图标和 keyed i18n JSON。目录与许可生成器已移至 `scripts/`，Swift 字符串抽取器随旧应用一同删除。现有 Windows/Linux 桌面构建继续使用这些资源。
    - 已移除废弃 `windows_UI/` Qt 编辑器和对应构建工具。Windows Vulkan 资源、真实宿主 Cineon 导出、Tauri 前端生产构建和 CI 路径门禁通过。
    - 已将桌面内置英中文案迁入 `assets/i18n/`，移除内联 `tz()`，并保留第三方内容包自带名称。双语键与插值契约、957 个前端测试和 8 个浏览器端到端测试通过。
      - `StockCatalog.json` 与 11 张 `FilmCovers` 已迁至 `assets/FilmStocks/`，文件字节不变。桌面构建复制后的文件逐一校验，CLI/MCP 读取和 33 MP RAW 冒烟通过，生成的 Agent 契约一致。macOS 应用与测试 target 已接线，`Build` 工作流验收实际应用包资源。
      - **共享许可证（2026-12-11）**：5 份授权文本及变更记录原样迁至 `assets/Licenses/`。桌面构建逐份校验，真实宿主暂存校验 CC BY-SA 文本和变更记录，Xcode 应用与测试目标引用同源目录。macOS 实包检查暂受既有 Metal `grain.metal` 的 `rng_normal` 编译错误阻塞。
    - `engine/host/ai/ort_session.cpp` 补上 Linux `dlopen("libonnxruntime.so")`；
      - Linux 可通过系统动态链接器或 `CLEARROLL_ORT_DIR` 指定运行时。ONNX Runtime 1.24.4 的独立浮点模型在 Linux 上以显式目录和系统搜索路径各完成一次真实 CPU 推理，结果逐值相同。Linux CTest、宿主 smoke 和桌面 TIFF/DNG 工作流通过，Windows 实际推理和 CTest 89/89 通过。Linux GPU 执行器仍按运行时实际注册情况选择，本次实测覆盖 CPU。[Linux 验收](https://github.com/Markhhyu/ClearRoll/actions/runs/48617056204/job/149404980615)
    - 已接通 `stable-diffusion.cpp` da1c031 + `ggml-vulkan` 内存推理。Windows RTX 4070 Laptop 上用 SD 1.5 Inpaint Q8 实测连续两次 ROI 推理，蒙版外逐字节不变，临时目录无写入。与旧 CLI 的最大像素差为 1/255。保留旧 CLI 包回退；Linux 可安装相应运行库，真实模型验收在 Windows 执行。
    - 内容包签名索引（`pack_repository.rs`）支持任务描述与本地化文案元信息，新包 ID 零改前端代码即可识别；
    - 已完成 Windows Debug 宿主自动发现和 Shader 热重载。监听 `.slang/.comp/.glsl`，独立编译发布 SPIR-V。真实 Vulkan 1.2 与 1.0 在同一进程中验证替换 `VkPipeline`、坏文件保留上一管线、恢复原管线，Release 冒烟通过。
      - Windows Debug 应用已支持单配置及多配置 CMake 输出；日志确认两次启动均使用 `build/windows/engine/host/clearroll-host.exe` 和同次构建的资源。显式宿主优先，缺少 CMake 资源时仍可使用 staged 目录。Rust 108 项、Debug 33 MP 测试通过。
- **验收门禁**：`agent/smoke.py`、`npm run check`、`cargo test --locked`、`ctest`、Windows NSIS 本地打包实测安装包体积显著下降且静默安装 + `host_hello.py` 全绿；`arch-check --strict` 0 违规。

---

## §4 Phase 3：新底座上全速并行长出全部专业修图、RAW 画质与暗房能力（`WP-3A` ~ `WP-3J`）

> **依赖**：审片交互、试片比较、图库与独立编码器可以提前通过各自验收。变体与快照依赖作品版本模型；改变成片的蒙版/调色依赖 PV2 共用数学；研究项遵循各自像素与性能门槛。

| WP | 分支建议 | 核心能力与新底座接入点 | 量化验收门禁 |
| --- | --- | --- | --- |
| **`WP-3A` ✅ 已完成** | `ui/darkroom-4tabs-solo-and-instant` | 将 `RightRail.tsx` (1,681 行) 拆为 `desktop/src/panels/rail/` **4 个暗房流程标签页**（① 底片准备：RAW/宽容度/镜头/消除；② 胶片与冲印：胶卷/光晕颗粒/放大机相纸/扫描；③ 调色精修：基础/HSL/曲线/色轮；④ 蒙版与画幅：局部蒙版/拍立得单图 UI 绑定）；加 **Solo Mode**、**`L` 键关灯审片**、**`J` 键裁切警示**、用 `@radix-ui/react-context-menu` 替换手写右键菜单 | 既有 E2E 选择器全绿；改单张拍立得配文/光泽不串图；100%/150%/200% 缩放键盘聚焦无丢失 |
| **`WP-3B` ✅ 已完成** | `feat/paper-trials-variants-snapshots` | 试片台新增 **「锁胶片比相纸」** + **「锁材料比印放曝光试条（Test Strip）」** + 同步局部放大；基于 `PhotoDocument` 落地 **虚拟副本（`variants[]`，一图多配方零复制原图）** + **持久化快照（`snapshots[]`）** | 锁胶片换纸仅改 `printStock` 且单步撤销精确恢复；一 RAW 建 2 副本原图目录零写入 |
| **`WP-3C`** ✅ 已完成 | `feat/masks-linear-overlay-and-range` | 新增 `LinearMaskOverlay.tsx` 画布手柄（热路径 0 store 写）；**`O` 键全类型蒙版红罩/Alpha 叠加**；单层蒙版不透明度/开关眼/重命名/布尔交并差；**亮度范围（Luma Range）+ 颜色范围（Color Range）蒙版**直接写入单源着色器（自动 120 FPS WebGPU + 同源导出） | `LinearMaskOverlay` 高频移动 0 store 更新；Vulkan vs WebGPU 范围蒙版 parity `< 1e-4`；补齐局部黑白/清晰度 |
| **`WP-3D`** ✅ 已完成 | `feat/hsl-3way-wheels-and-curve-tat` | **8 通道 HSL 混色器**（Oklch 平滑余弦窗）直接写入单源着色器；`HueWheel` 升级为 **阴影/中间调/高光三向同屏色轮 + 平衡滑块 + 双击复位**；曲线编辑器加 **参数化四区滑块 + 键盘微调/删点 + 画布吸管拖拽（TAT）** | HSL 全零输入 bit-exact；纯橙/绿/蓝测试块通道隔离无串色；三主题下色轮对比度达标 |
| **`WP-3E`** ✅ 已完成 | `feat/wp3e-optical-dodge-burn` | 新增 `OpticalDodgeBurnNode` 插入 `node_print_exposure` 与 `node_print_curves` 之间（对标真实暗房挡光/加光：只改曲线前曝光，趾部/肩部滚落由相纸自身 H&D 曲线产生）；host 复用 WP-3C 形状数学栅格化 float32 EV 网格，内部 `spk::view::set_print_exposure_map`，公共 ABI 不变 | 33MP A/B 44/44（掩膜内 ≥2/255 97.50%、高光裁剪 4,660→0、两款相纸哈希互异）、PV1 与零值逐字节、catalogued minilab 对整帧让位物理链且清空后像素哈希回基线；维护者 2026-12-12 目视 A/B 通过 |
| **`WP-3F` ✅ 已完成** | `feat/library-exif-loupe-compare-xmp` | SQLite v3 索引相机/镜头/焦段/光圈/快门/ISO/文件格式/所用胶卷；图库秒开内嵌预览 **Loupe（`E`）** + **并排对比（`C`）/ 筛选（`N`）/ 定调参考视图（Reference）** + `Shift` 连选 + 树状文件夹 + 按 `WP-2A` 万库实测决定首屏懒加载；提供**用户显式触发的标准 `.xmp` 导入/导出**（严守 Trap 35 不静默写原图目录） | `cargo test` 覆盖 v2→v3 无损迁移；5,000+ 条目镜头+ISO 过滤 `< 50 ms`；默认浏览原图目录零新增文件 |
| **`WP-3G`** | `feat/lanczos-mipmap-and-modern-export` | 升级 `ColorOutputNode`/缩放算子为可分离 **Mitchell-Netravali（预览）/ Lanczos3（导出）** + 前端 Mipmap 链消除颗粒闪烁；新增 **16-bit PNG / WebP / AVIF / JPEG XL / OpenEXR** 导出（严格遵守 GPL-3.0 兼容许可与 Q96–100 JPEG PSNR 门禁） | 4× 缩小颗粒合成图混叠显著下降；所有新格式通过魔数/位深/ICC/EXIF/像素回读自动测试 |
| **`WP-3H` ✅ 已完成** | `feat/gpu-rcd-highlights-denoise-heal` | 往 `RenderGraph` 前段插入：GPU **`RcdDemosaicNode`**（`processVersion >= 2` 默认，保留 Malvar 兼容）、GPU **Inpaint Opposed + Guided Laplacian 高光恢复**、轻量级 **GPU 色度降噪与去紫边**；新增不依赖大 AI 的 **传统源→目标仿制/泊松修复画笔 + 高反差污点可视化** | 高感/过曝/逆光紫边真实难片输出 A/B 对比与量化指标；旧 `processVersion: 1` 像素零变动。泊松修复保留源区域梯度并匹配目标边界色调。Windows 真机 `retouch-heal` 通过取样、配方落盘、污点预览隔离、开关恢复和 7028×4688 TIFF16 导出。33 MP RAW 固定笔划在 1024×683 TIFF16 的补丁外（预留 4 像素缩放边界）变化 0 像素。RTX 4070 Laptop、Vulkan 1.2、PV2，Debug 宿主仅为修补模块开启 `-O3`，预热会话交错四轮、无补丁缓存命中，476×383 补丁的仿制和修复宿主耗时中位数为 38.6 ms 和 95.1 ms |
| **`WP-3I`** | `feat/wp-3i-dcp-calibration` | DNG 双光源 `ColorMatrix1/2`（`M_old`=实际 `camera_to_output`、`M_unnorm`=帧白）+ Adobe `.dcp`（HueSatMap/LookTable，桥接=恒等）+ DNG `OpcodeList1/2/3`（WarpRectilinear/FixVignetteRadial）+ 手动选镜与畸变/暗角/TCA 独立开关；全部 opt-in，缺省路径与 HEAD 逐字节一致；`metadata.color_calibration` 在 dng-dual applied 时暴露 `camera_to_output`/`gain` 只读矩阵 | 开发与自动化验收完成：全量 CTest 101/101、前端 1112、暖光双光源 ΔE00 median 0.006082（host 实测）、控制 G≈I 8.14e-5、`.dcp` 24 色 ΔE00 0.306；真实 S-1/S-2/S-3 色卡与带 opcode 的 DNG 仍 not run，补齐后由维护者验收 |
| **`WP-3J`** | `feat/l1-lut-hdr-and-negative-inversion` | ① 消费已验签 **L1 `.cube` LUT 包**（`Lut3DNode` 插入单源链，带 `0–100%` 强度与明确输入空间）；② 评估并按需支持 **真 HDR / UltraHDR ISO 21496-1 Gain Map**；③ 独立研究 Spike：**物理级真实底片翻拍反转暗房（`NegativeInversionNode`）**，用已有 81 波段负片片基/染料光谱做退橙罩并直连虚拟放大机 | L1 LUT 贯通预览/打样/导出/重开；底片反转 Spike 以同卷专业扫描仪成片做灰轴/肤色对照验收 |

**WP-3A 右栏回归（2026-12-12，`fix/film-format-draft-focus`）** 选择自定义画幅后立即输入边长时，菜单延迟恢复焦点曾导致草稿提前提交。已有控件获得焦点时保留该焦点，正常关菜单仍返回按钮。原用例和即时输入用例各跑 3 次，6/6 通过。Windows WebView2 打开 33 MP RAW，输入 50 后按 Escape 保留 24 mm，Enter 和 Tab 分别提交 36 mm 和 40 mm。

`WP-3A` 已验收审片快捷键。`L` 在正常、调暗和关灯间切换，100%/150%/200% 缩放时保持焦点和画布布局。`J` 在屏幕预览中标记高光和阴影裁切，Chromium WebGL2 实际回读的警示色码符合预期，中灰保持原值。Windows 桌面用 EOS R5 45 MP RAW 实测 PV2 的 WebGPU 连拖、旧帧丢弃及 WebGL2 回退，连拖期间宿主渲染和像素回读均为 0。

右栏已拆为底片准备、胶片与冲印、调色精修、蒙版与画幅四个标签页。Solo Mode 记住启用状态，切回常规模式时恢复已有折叠设置。中英文在 280 px 右栏宽度、100%/115%/130% 界面比例下通过布局检查，方向键切换标签保持键盘焦点。胶片条和半格画布右键菜单改用 Radix，实际键盘验收覆盖星级设置、Escape 关闭以及选中正确半格的裁切。

拍立得配文、配文字段、相纸、显影程度、光泽及卡片显示按照片保存。以同一 Sony A7 IV 7028×4688 RAW 的两份隔离样本验证了两套配方，重开恢复各自设置，两张打样像素不同，每张 2204×1850 ProPhoto PNG16 的单张导出和批量导出 IDAT 解压哈希一致。全套桌面 E2E 90 项通过，前端单测 936 项通过、2 项跳过，原生打样及现有 CLI/MCP 冒烟通过。

`WP-3B` 已验收锁胶片比相纸。Windows 桌面用 Sony A7 IV 7028×4688 RAW 锁定 Portra 400，Portra Endura 和 Kodak 2383 的 800×533 试片像素哈希不同。预览期间编辑配方保持原值，采用后只修改 `printStock`，单步撤销恢复。原始文件哈希和目录内容相同。

印放试条锁定 Portra 400 和 Portra Endura，在同一 33 MP RAW 上验证了 `−1/−0.5/0/+0.5/+1 EV` 五张 800×533 试片，实际像素哈希各异。A/B 同步放大 2 倍并共享归一化观察位置。采用 `+0.5 EV` 只修改 `printBrightnessStops`，单步撤销恢复，原片目录和文件哈希保持一致。

`PhotoDocument` 在原有应用数据侧车内保存 `variants[]` 和 `activeVariantId`。同一 7028×4688 RAW 创建两个副本，原配方、`+0.75 EV` 和 `−0.75 EV` 三个版本重开后切换均恢复各自像素校验值。图库仍只有同一张照片，隔离原片目录零新增且 RAW 哈希一致。保留顶层配方供旧版读取，现有 CLI/MCP 真实宿主冒烟通过。

命名快照保存所属虚拟副本、时间和冻结配方。Windows 实机在快照后修改了曝光和旋转，重启并从原配方恢复快照后回到原副本的 `+0.75 EV` 和 90°，1708×2560 打印预览像素校验值与记录时完全相同。前端单测 938 项通过、2 项跳过，桌面 E2E 94 项和真实 CLI/MCP 冒烟通过。原片目录及 RAW 哈希保持一致。

`WP-3C` 已验收线性渐变手柄。绘制、调整端点与平移时只更新画布局部草稿，松手才提交一笔会话编辑。Chromium 验证拖动期间坐标与撤销记录不变、提交后保存重开恢复。Windows 实机用 PV2 渲染 7028×4688 RAW，局部曝光区域平均亮度由 0.5133 提升至 0.6578，重开后的像素校验值相同。

`O` 蒙版叠加已验收。宿主新增只读的 `mask_preview`：给定会话和单个蒙版返回 1..1024 见方的 UNORM8 覆盖率，权重与调色同源，主体蒙版复用分割缓存与修饰笔画。引擎用例断言径向中心 255 / 角落 0、线性两端饱和、笔刷笔画内外、主体中心与四角、invert 互补、改变分辨率后平台区不变、改 `exposure` 一个字节都不动。RTX 4070 Laptop 真机宿主按协议实测同样四组读数，0 尺寸与双层请求都返回 `bad_request` 且随后同一会话仍能取到逐字节相同的覆盖率。桌面按选中蒙版绘制红色（0.55 alpha）或黑白叠加，`O` 在输入框聚焦时不抢键，前后对比视图下自动隐藏，覆盖率请求去抖 100 ms 且不写 Sidecar、不进撤销栈。Playwright 实测红色 `(255,0,0,140)`、Alpha `(255,255,255,255)`、`(0,0,0,0)` 透明区、`sidecar.adjustments` 与撤销栈前后相同。

范围蒙版与局部黑白已落到同一份 Slang 源。每层从 24 个 float 扩到 32 个：`opacity` 只缩放调色强度，`grayscale` 把像素按蒙版权重推向亮度，`lumaLow`/`lumaHigh`/`lumaFeather` 在 `log2(Y / 0.18)` 映射的 `[-6, +4]` 档区间上开一个窗口，`colorHue`/`colorTolerance`/`colorSaturation` 选一段色相并带饱和度下限。限制读的是该层调色**之前**的像素，所以拖动旁边的滑块不会让选区漂移；默认值（全亮度区间、零色相容差）等于不限制，老 Sidecar 因此在 PV2 上也是逐字节旧行为。PV1 保持 24 float 旧布局与旧数学，宿主 CPU 路径对这三个字段完全不响应，老作品不会因为新控件而变。门禁改由新用例 `spk_local_grade_parity` 承担：同一批 45×31 像素同时喂给显存的 `spk_view_local_linear` 与 CPU 参考实现，五组夹具（不透明度、亮度窗口、颜色窗口、局部黑白、径向叠加全部限制）最大差 `7.15e-7`，远低于 `1e-4`。`spk_host_local_adjust` 另断言 `opacity 0.5` 把 +1 EV 变成 1.414×、100% 黑白三通道完全相等、颜色窗口放过中性灰。CTest 91/91。

蒙版列表也补齐了开关眼与重命名。`enabled: false` 的层在 GPU 打包阶段直接被跳过（连槽位都不占），宿主 CPU 路径同样跳过，`mask_preview` 对它返回全零网格，所以 `O` 不会画出被隐藏的蒙版——三者是同一条规则，不存在“预览还在、导出没了”。`spk_host_local_adjust` 断言隐藏层在两条管线都不改一个像素、可见时按满权重调色且覆盖率为 255。重命名只是 Sidecar 标签，不重渲染；眼睛与重命名各走 `undoBoundary()` 起一笔独立撤销，不会被前 500 ms 的滑块拖拽吃掉。Playwright 实测隐藏后层仍在列表里且 `aria-checked` 翻转、`O` 的 canvas 不绘制、Ctrl+Z 复原、双击改名 Enter 生效且重开后仍在、Escape 放弃编辑。

布尔蒙版按「一层一调色、多个形状」落地，而不是跨层引用：跨层组合会让两个各有调色的蒙版在重叠区被调两次，并集无从定义。现在每层从 32 float 扩到 128，尾部是 4 个 24 float 的形状记录（与 PV1 每层布局同构，所以一套求值器同时服务主形状和组件），操作符放在 wire 形状字的高字节。并集用软 screen（`a + b - a*b`，羽化边缘不出现硬接缝），交集连乘，差集取补；组件按数组顺序作用在「主形状 + invert」之后，整个蒙版仍只有一个调色。`spk_host_local_adjust` 断言同一夹具下并/交/差三个操作符在左、中、右三点的权重，以及组件超过 4 个时是 `bad_request`；`spk_local_grade_parity` 新增「径向主形状 + 并/交/差 三组件」夹具，Vulkan 与 CPU 参考最大差 `1.01e-6`（门限 `1e-4`）。面板只在 PV2 出现「＋并集/＋交集/＋差集」，每个组件可切操作符、改几何与羽化、单独删除，新增与删除各走一笔撤销；`mask_preview` 请求现在带上 `components`，所以 `O` 画的就是合成后的蒙版（之前的 `enabled` 也一样，缺字段会让预览与渲染不一致）。

局部清晰度补上了那一趟空间滤波。它不能留在逐像素核里（读邻域会与其它线程的写入竞争），所以新增单源内核 `spk_clarity_grid`：同一入口跑三次派发——盒降采样到 ≤1024 px 的网格（每格 4×4 分层采样）、横向高斯、纵向高斯，权重 `exp(-0.5 (i/σ)²)` 在核内归一化，σ 取网格长边的 0.15%，所以 σ 与输出尺寸无关，预览和导出看到的是同一邻域。本地核把 `Y - 模糊(Y)` 按「清晰度 × 蒙版权重」加回，并按亮度比重缩放三通道以保住色相；近黑处改成等量相加，避免比值发散。引擎在 `apply_local` 里只在 PV2 且确有层要清晰度时才建这趟面（三次小派发），PV1 仍走 4 绑定的旧内核、完全不响应这个字段。`spk_host_local_adjust` 用一像素棋盘断言：+100% 让相邻格反差由 0.200 升到 0.397、−100% 压到 0.003，蒙版外的像素逐位不变，PV1 路径忽略该字段。`spk_local_grade_parity` 新增 `clarity ±` 两组夹具，Vulkan 与 CPU 参考最大差 `1.07e-6`。WebGPU 实时路径（`linearPreview.ts`）用同一份烘焙 WGSL 跑同样三次派发再调本地核，拖动时不再退回宿主帧。

跨端验收已补上原生那一半并可复跑：`desktop/scripts/layer2-vulkan-check.mjs` 用 `layer2-spike` 夹具（含范围窗口、布尔组件、局部清晰度）逐组比对 Vulkan 1.0 与 1.2，RTX 4070 Laptop 上 16 项全部为 `0`，`combined` 为 `5.96e-8`，超过 `1e-4` 时退出码为 1。WebGPU 那一半仍需要真实 WebView2：本机用 Playwright 启动的系统 Chrome/Edge，`navigator.gpu.requestAdapter()` 返回 `null`（自动化配置拿不到硬件适配器），所以只验证了同一份源烘焙出的 WGSL 与 Vulkan 产物一致（`bake_layer2.py --check`）以及前端路径的接线。

`WP-3F` 已验收原片 EXIF 索引与镜头/ISO 筛选。SQLite v2→v3 保留已有条目的行号、标记与 JSON，写入索引随条目更新。在 6,000 条目中联合筛出 300 项，15 次 SQLite 查询中位数 3.3 ms，最慢 3.7 ms。Windows 原生桌面从 7028×4688 A7 IV RAW 读取 FE 50mm F2.5 G 与 ISO 250，筛选结果正确，原片目录内容和 RAW SHA-256 一致。既有目录可再次导入以补录索引，既有缩略图复用。

`E` Loupe 先显示当前已载入的图库缩略图，再读取内嵌预览。Chromium 验证输入框保留字母 E，方向键换片后画布像素变化，Esc 返回时保留选中照片。Windows 用同一 33 MP A7 IV RAW 读出 1600×1069 预览，自动化从触发到取样 903 ms，原片目录与 SHA-256 一致。

`C` 并排对比、`N` 筛选和固定参考图已验收。Chromium 验证 Shift 选择三个连续条目、从筛选排除候选但保留图库条目，以及 8 张照片按 6 张和 2 张分页。Windows 实机并排读出 1600×1069 RAW 内嵌预览和 640×480 TIFF，两张画布取样不同；换候选时参考 RAW 保持不变，三张筛选及 RAW 原片保护通过。

图库文件夹树已验收。上级节点汇总下级照片，点击后筛选整棵分支，重启还原所选层级。Windows 样本的父、子目录分别匹配 2、1 张，同名前缀的相邻目录保持独立；Rust 111 项覆盖斜线混用和查询边界。

已保存胶卷配方进入图库索引。旧 v3 加索引保留原行，打开图库后台读取已有侧车，保存或同步后更新，关闭胶片模拟会清掉胶卷索引。Windows 同一 33 MP RAW 实测保存 Kodak Gold 200 后筛出 1 张，原片和目录保持一致；Rust 112 项与前端 941 项通过。

图库显式 XMP 导入和导出已验收。Windows 用 33 MP RAW 验证 UTF-8 标题、说明、关键词和 0–5 星往返，已有 XMP 拒绝覆盖，原片目录和 RAW SHA-256 一致。Chromium 实测文件选择和下载，前端 944 项与 Rust 113 项通过。

既有 SQLite 分页与虚拟列表继续负责目录读取和渲染，缓存读取和未缓存缩略图生成统一由视区请求，每次最多 3 个。1 万条无预览标记的回归夹具在旧版启动时触发 10,000 次宿主请求，新版首次视区请求后只读取测试指定的 4 项。Windows 使用同一组有 JPEG 缓存的 SQLite 合成目录和独立 WebView2 配置，每档各运行两次。1 万条新版首屏 1.22–1.24 s，旧版 1.16–1.24 s；5 万条新版 2.05–2.08 s，旧版 2.08–2.19 s。计时包括应用启动，暖缓存数据用于检查既有首屏表现。前端 945 项、图库 Chromium 10 项和真实 33 MP RAW 完整图库套件通过，隔离原片目录和哈希一致。PR 串留待维护者验收。

`WP-3G` 已验收 16 位 PNG 子项。桌面 7028×4688 RAW 在相同 ProPhoto 配方下独立回读 197,683,584 字节 RGB16，与 TIFF16 逐字节一致。两种文件的 ICC 除生成时间字段外相同，PNG 保留 Sony A7 IV EXIF。彩色样本测试覆盖 16 位 RGB/RGBA、流式写入、打样与透明圆角。
`WP-3G` 的缩放已验收。预览用 Mitchell–Netravali，导出和打样文件尺寸用 Lanczos3，现有打样缩略图保留对量化文件像素的双线性插值。33 MP RAW 的全幅旋转预览与基线逐字节一致，Vulkan 1.0/1.2 的四倍缩小预览和打样逐像素相同。WebGPU 同一 WGSL 已在 RTX 4070 Laptop 验证分离通道计算结果，前端 971 项通过。

`WP-3G` 的画布 Mipmap 已验收。WebGL2 与 WebGPU 根据屏幕像素对应的图像覆盖范围选择层级，应用于当前预览、原图对照和 WebGPU 即时预览。Chromium 实测 4× 缩小与滚轮交互，RTX 4070 Laptop 实测 RGBA8/RGBA16 分相位读回，4× 缩小相位差从 127 降为 0 个 8 位码值，1:1 采样一致，奇数尺寸的积分覆盖正确。打样、直方图和导航读回保留基准采样。

`WP-3G` 的 WebP 已验收。桌面导出、打样和 Rust CLI/MCP 支持无损 8 位 WebP。旋转后的 4688×7028 RAW 在 ProPhoto RGB 配方下经独立解码后与 PNG8 的 98,841,792 字节 RGB 完全一致，打样、ICC（除生成时间字段）和 Sony A7 IV EXIF 一致。原生回读也覆盖透明圆角和尺寸上限。Windows CTest 94/94、前端 972 项和 14 工具的 Rust CLI/MCP 冒烟通过。

`WP-3G` 的 AVIF 已验收。全范围 12 位 RGB 使用 4:4:4 恒等矩阵，导出和打样应用相同量化。Windows CTest 94/94、前端 973 项以及真实 Rust CLI/MCP 冒烟通过。33 MP RAW 旋转后独立回读抽查 978,632 个 RGB 通道，显示码值误差为零，ICC（除生成时间字段）与 Sony A7 IV EXIF 保留，缩小打样与文件显示码值一致。该样片无损全幅文件约 115 MB，编码和写入约 45 秒。

`WP-3G` 的 JPEG XL 已验收。ProPhoto RGB 的 4688×7028 RAW 文件独立回读 197,683,584 字节 RGB16，与 TIFF16 逐字节一致，打样一致并保留 Sony A7 IV EXIF。原生测试覆盖五种 ICC、EXIF 盒和透明像素。MinGW GCC 沿用 SSE4.2，解决 AVX2 栈对齐崩溃。Windows CTest 94/94、前端 974 项和真实 Rust CLI/MCP 冒烟通过。

`WP-3G` 的 OpenEXR 已验收。原生导出将调色和目标色域转换后的线性 RGB32F 直接写入 ZIP 压缩的浮点通道，保留色度坐标、线性 ICC 和 EXIF。自动测试对负值和超白浮点像素逐样本核对，覆盖五种目标色域以及桌面打样和旧版写入入口。旋转后的 33 MP RAW 经独立解码，抽查 978,632 个通道与 TIFF16 的最大显示色码偏差为 1，缩小打样最大偏差为 1 个 8 位码值。EXR 导出关闭即时相框和水印。

`WP-3H` 的 GPU RCD 已通过本机验收。全尺寸 Bayer RAW 在处理版本 2 下使用 RCD，版本 1 保留 Malvar，两版的半幅预览沿用 2×2 阶段。合成 Bayer 用例覆盖八种方向、超白值及分条边界。7028×4688 的 Sony A7 IV RAW 在 Vulkan 1.0、1.2 上通过 1400 像素长边解码图和 1024 像素长边 RGBA16 预览的改动前 SHA-256 对照，也通过切换版本、白平衡、打样及 TIFF16 像素比对。Windows 真机通过版本选择、TIFF16 与 PNG16 导出。RTX 4070 Laptop GPU 在同一已预热会话交错重解码四轮，Malvar 与 RCD 的宿主阶段中位数分别为 13.3 ms 和 30.7 ms，采样前 GPU 利用率为 0%。本次实片为一张逆光 RAW，其余难片覆盖随后续子项扩展。

`WP-3H` 的 GPU Inpaint Opposed 使用传感器白点在 RCD 前恢复剪切感光点，临近其他通道给出亮度估计，附近未剪切样本提供色偏修正。合成样张的 5,290 个剪切感光点平均线性误差从 0.19048 降至 0.00058，未剪切的实测通道值保持一致。Sony A7 IV 的 33 MP 逆光 RAW 中，选定裁剪区的 5,963 个亮像素平均洋红偏差从 29.87 降至 8.44 个 8 位码值，以 `max(0, min(R, B) - G)` 计算。Vulkan 1.0 和 1.2 的结果一致，PV1 全分辨率 RGBA8 解码图与 #198 逐字节一致。Windows CTest 97/97，隔离 Windows 真机通过 PV2 切换、TIFF16 和 PNG16 导出。[Inpaint Opposed 参考实现](https://github.com/darktable-org/darktable/blob/master/src/iop/hlreconstruct/opposed.c)

`WP-3H` 的 GPU Guided Laplacian 用最多五层网格将周围有读数的实测亮度和色度向全通道剪切区域传播。合成样张的 592 个全剪切像素平均线性误差从 0.16811 降至 0.05397。以 #199 宿主作基线，在同一台 RTX 4070 Laptop GPU 上用同一 7028×4688 RAW 隔离缓存并交错重解码四轮。Vulkan 1.0 和 1.2 的对照图一致，局部 5,901 个亮像素的平均洋红偏差从 8.49 降至 0.81 个 8 位码值。两种模式的 PV1 全分辨率解码图、sRGB 与 Display P3 预览、软打样和 TIFF16 像素均逐字节一致。Windows CTest 97/97，隔离 Windows 桌面通过 PV2 切换、TIFF16 和 PNG16 导出。[Guided Laplacian 方法参考](https://docs.darktable.org/usermanual/5.8/en/module-reference/processing-modules/highlight-reconstruction/)

`WP-3H` 的 GPU 色度降噪在全尺寸 PV2 Bayer 图的线性 ProPhoto RGB 上使用亮度和色度共同约束的 3×3 双边滤波。合成 Bayer 图的色度均方误差下降 43.9%，线性亮度最大偏差为 1.2e−7。33 MP RAW 使用同一台 RTX 4070 Laptop GPU、同一相机配方和独立缓存，基线与候选各交错重解码四轮。裁剪区内 108,860 对低亮度梯度像素的相邻色度差 RMS 从 2.32 降至 1.78 个 8 位码值。Vulkan 1.0 和 1.2 的对照图一致，两种模式的 PV1 全尺寸源图、预览、软打样及 TIFF16 像素与 #200 逐字节一致。Windows CTest 97/97，真机通过 PV2 切换和 TIFF16、PNG16 导出。

`WP-3H` 的 GPU 去紫边在同一 PV2 色度滤波通道内沿四个方向检查明暗边缘两侧的颜色，仅抑制窄紫色峰值。合成窄紫边的正向洋红残差从 0.12000 降至 0.00000（五位小数），平坦紫色块和普通明暗边缘的测试像素逐字节一致。以 #201 宿主为基线，33 MP RAW 的同机 A/B 各交错重解码四轮。选定逆光裁剪区 5,904 个亮像素的平均洋红偏差从 0.82 降至 0.47 个 8 位码值。Vulkan 1.0 和 1.2 的对照图一致，PV1 全分辨率源图、预览、软打样和 TIFF16 像素均与 #201 逐字节一致。Windows CTest 97/97，真机通过 PV2 切换、TIFF16 和 PNG16 导出。[去紫边方法参考](https://rawpedia.rawtherapee.com/Defringe)

`WP-3H` 的仿制画笔将原图取样点与首个正向笔划对齐，在胶片模拟前复制线性 ProPhoto RGB。连续取样可读取之前的补丁，边界外不复制。Windows CTest 97/97，覆盖负值、超白、边缘裁切、多层取样和缓存。用 7028×4688 Sony A7 IV RAW 与 #202 同机对照，Vulkan 1.0、1.2 下未编辑的 PV1、PV2 全尺寸源图、预览、软打样、1024 长边 TIFF16 像素均一致。应用固定笔划后预览分别改变 3,177 和 3,175 个像素，两种 Vulkan 模式的结果相同。禁用后预览和 TIFF16 像素恢复。Windows 真机 `retouch-clone` 验证取样、配方落盘、完整预览恢复及全尺寸 TIFF16 导出。

---

## §5 多 Agent 标准派单与交接模板（直接复制发送即可）

### 5.1 通用派单 Prompt（适用 Phase 1 / Phase 2 / Phase 3 任意 WP）

```markdown
请先阅读 `AGENTS.md` 与 `docs/superpowers/specs/2026-12-10-clearroll-evolution-roadmap.md` 的 §0、§1（尤其是 §1.4 全局完成台账），再只精读工作包 `<WP-ID>` 章节。

你的任务是独立落地 `<WP-ID>`，严格遵守以下约束：
1. **先查台账，杜绝重复读/重复测**：先检查 §1.4 进度总表——确认 `<WP-ID>` 的前置依赖已 `[x] 已完成` 且 `<WP-ID>` 本身尚未完成；对已标 `[x] 已完成` 的其他 WP，严禁重复通读其正文细节或重复运行其旧专项验证（除非本任务直接改动了其接口契约）。
2. **顶层架构锁定**：遵循已拍板的 `F2` 架构与 5 大正交支柱（见 §0.1–§0.2），严禁偏离既定技术选型。
3. **分支与冲突隔离**：基于最新 `main` 在独立分支（建议 `<branch-name>`）开发；严格遵守 §1.2 热点文件锁表，不得越界修改其他并行 WP 的独占文件。
4. **红→绿测试先行**：凡 Bug 修复、契约扩展或底层重构，先写失败测试/基线比对证明问题，再实现并证明变绿。
5. **Agent-First Testability（AGENTS.md §1.3）**：同步更新 `desktop/HOST-PROTOCOL.md` / `desktop/src/shared/protocol.ts`、`window.__CLEARROLL_TEST__`、`data-testid` 及量化测试；全程使用隔离临时目录，绝不触碰用户真实图库（Trap 35）。
6. **深度验证通过后必须回写完成标记（§1.4 协议）**：全部改动完成后，按修改面跑齐对应门禁（`node scripts/check-versions.mjs`、`node scripts/check-hygiene.mjs`、`desktop`: `npm run check`、`cargo test --locked`、引擎 `ctest`、涉及引擎物理时跑 `parity_upstream.py` 及本 WP 专项验收），汇报真实命令、通过数与跳过数（Trap 26）。**只有当全部深度验证通过、零失败后**，才在 `docs/superpowers/specs/2026-12-10-clearroll-evolution-roadmap.md` 中严格按 §1.4 规范只更新两处：① 把 §1.4 台账对应单行标为 `[x] 已完成` 并填上日期与 1 句量化验证摘要；② 在 `<WP-ID>` 正文标题末尾追加 ` ✅ 已完成` 与完成记录（严禁改动其他 WP 的行）。
7. **严守红线**：未经我明确指示，不要 `git commit`、`git push`、改版本号或发版。
```

### 5.2 Phase 2 底座换心专项检查清单（每合入一步 `WP-2B` ~ `WP-2F` 必核）

- [ ] `parity_upstream.py` 全 22 组配置通过 `FLOAT_TOLERANCE = 3e-5`（关闭随机 glare / 颗粒一致性单独核对 3 阶偏度）；
- [ ] `processVersion: 1` 旧作品测试夹具渲染结果与改造前像素差异为 `0`；
- [ ] 单源着色器（`WP-2C` 起）通过 Vulkan vs Chromium WebGPU 跨后端像素 parity（`max_abs_err < 1e-4`）；
- [ ] `WP-2E` ROI 渲染通过「整图全尺寸裁切 vs ROI 直算」误差 `< 1e-4` 与边界零接缝验收；
- [ ] 与 `WP-2A` 基线对比 4 段 P95 耗时、VRAM 与 RSS，确保真实改善且无内存泄漏或 Windows TDR 回退。
