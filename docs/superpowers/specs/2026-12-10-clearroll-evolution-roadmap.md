# ClearRoll 长期架构终极规划与多 Agent 并行技术规格书（F2 顶配底座先行版）

> **文档状态**：Master Architecture Spec & Multi-Agent Execution Playbook（v2 · 已锁定终极架构 `F2` + 5 大正交支柱）
> **基线提交**：`main` @ `7374c88`（ClearRoll `v3.5.0`，一手代码约 147.7k 行）
> **设计目标**：面向未来 **3–5 年无需推倒重来**，一次建成顶配暗房引擎底座，同时保证每一步改造可独立合入 `main`、全程由 22 组上游 parity + 67 CTest + 893 前端单测 + 28 E2E 护航。
> **协作入口**：任何新开 Agent（Antigravity / Codex / Claude Code 等）在承接任意工作包（`WP-*`）前，**必须先看 `§1.4` 全局完成台账**（跳过所有已标记 `[x] 已完成` 的章节，严禁重复阅读与重复验证），再通读根目录 `AGENTS.md`、本文件 `§0–§1` 及所认领的 `WP-*` 章节。

---

## §0 终极架构定论与全局工程不变量

### 0.1 全栈架构终审（已拍板锁定：`F2`，明确淘汰其余 5 套流派）

针对桌面专业图像处理领域的全部 6 套真实架构流派，结合「性能、色彩、81 波段胶片物理、易拓展、易维护、易测试、UI 美学、迁移风险、5 年防重写寿命」9 维量化评估后，正式锁定 **`F2`**，任何后续 Agent 不得擅自偏离该顶层路线：

| 流派 | 架构概述 | 综合评判与决策 |
| --- | --- | --- |
| `F1` | 当前基线小修小补（Vulkan 1.0 命令式 + 4 份重复 Layer 2 + 5 运行时） | 短期可用，但 1–2 年内会撞上大图缩放显存/耗时与代码耦合墙 → **升级演进** |
| **`F2`（已锁定）** | **Tauri 2 + React 19 / WebGPU + 纯 Rust 壳层 + C++20 Vulkan 1.2/1.3 声明式 `RenderGraph` ROI + 单源着色器（`Slang` / 保底 `WGSL+naga`）+ 3 运行时收敛** | **全局综合最优（9.4/10）**：拿到原生 98% 性能与 100% 色彩精度，彻底避开 OS 窗口合成黑洞，100% 保留 5.4 万行前端与 893 单测 / 28 E2E / `testBridge`，预留 `FrameSink` 逃生口 → **最终拍板方案** |
| `F3` | Tauri + React 面板 + Win32 DirectComposition / Wayland 原生 Vulkan 子画布 | 仅比 F2 视口 ROI 省 ~1–2 ms 拷贝，却陷入 Airspace 空域穿透、透明合成、多屏 DPI 与双 OS 合成器泥潭，脱离 DOM 自动化测试 → **否决**（但在 F2 的 `FrameSink` 留接口） |
| `F4` | 换 Electron / CEF 替代 Tauri 2 | 需重写 9,500 行 Rust 壳层且包体 +100 MB、内存 +200 MB，对 Windows 主力（WebView2 本身即 Chromium）负收益 → **否决** |
| `F5` | 全面迁至 Qt 6 Quick/QML + `QRhi` 原生 Vulkan 场景图（对标 Capture One / Resolve） | 理论三端原生天花板，但须扔掉 5.4 万行 React 前端与全部 Playwright 测试重做 4–6 个月，AI 写 QML 迭代效率远低于 React → **否决** |
| `F6` | 纯 Rust 重写引擎（`wgpu`/`ash`）+ Rust 原生 UI（`GPUI` / `Slint` / `egui`） | 推倒 6.9 万行实测光谱引擎易引入隐性色偏，Rust GUI 中文 IME/复杂控件与测试生态尚不成熟 → **否决**（仅用 Rust 吸收 91 MB `node.exe`） |

### 0.2 锁定 5 大底层正交支柱

1. **支柱 1 · 独立子进程隔离（坚决保留 `clearroll-host`，不做同进程 FFI）**
   - 独立进程是抗 Windows 2s TDR（`VK_ERROR_DEVICE_LOST`）、LibRaw 异常 RAW 崩溃和 DirectML 驱动崩坏的唯一防线，且保持 MinGW C++ 与 MSVC Rust 的 ABI 零耦合；启用视口 ROI 后单帧传输降至 ~8–16 MB（SHM 拷贝 `< 1–2 ms`），进程隔离近乎零性能代价。
2. **支柱 2 · 唯一着色器真源（优先 `Slang`，保底 `WGSL + Rust naga → SPIR-V`）**
   - 彻底消灭当前 Vulkan GLSL / WebGL2 GLSL / WebGPU WGSL / TS CPU 四份手写漂移。
   - **优先方案**：Khronos / NVIDIA 开源 **`Slang`**（Apache 2.0），一套 `.slang` 模块化源码编译出 Vulkan 1.2 `.spv` + WebGPU `.wgsl`（+ 未来 macOS `.metal`），由 1 天验证 Spike 确认 WebView2 WebGPU 产出合规。
   - **无缝保底**：若 `slangc -> WGSL` 在 WebView2 遇到边缘兼容问题，立刻落位为 **`.wgsl` 真源 + Rust `naga`（Cargo 已有）编译 Vulkan `.spv`**。两种路径对上层构建与 `< 1e-4` 跨后端像素 parity 门禁完全一致。
3. **支柱 3 · 声明式 `RenderGraph` + 1600 px 全局代理 + 视口 ROI + 可插拔 `FrameSink`**
   - 将命令式 `pipeline.cpp` (4.6k) + `engine.cpp` (3.9k) 演进为 `vkdt` 风格声明式节点图：每个 `RenderNode` 显式声明输入/输出、`NodeScope (Pointwise / Halo / GlobalProxy)` 与缓存 Hash。
   - 全局统计（自动曝光、高光峰值、大半径光晕低频基底、RFC-024 反差蒙版基底）统一冻结在 **1600 px 代理图**；100%–400% 缩放时仅算「可见视口 + 累积 Halo」（颗粒按原图绝对物理坐标 `(abs_x, abs_y)` 确定性播种零接缝）。
   - 渲染输出经 `FrameSink` 接口解耦：当前接 WebGPU Sink 与全尺寸 Export Sink，未来随时可无痛挂接原生 Vulkan Swapchain Sink，引擎代码零重写。
4. **支柱 4 · 摄影级色彩管理黄金组合**
   - 保留 81 波段（380–780 nm）光谱物理链 + 场景线性 ProPhoto RGB 工作空间（绝不用 3 通道 OCIO 替换光谱核）。
   - `processVersion >= 2` 将全局后期、HSL、局部蒙版与范围蒙版统一收拢到**线性 ProPhoto RGB（不截断 `>1.0` 高光）**，最后一步再做目标色域变换 + CAM16-UCS 压缩，彻底实现 **预览 == 软打样 == 导出（WYSIWYG）**。
   - 用仓库已链接的 **LittleCMS 2 (`lcms2`)** 读取 Windows WCS / Linux `colord` 当前显示器 ICC Profile，生成 33³ 3D 显示 LUT 挂入 WebGPU 末段，解决浏览器广色域校色偏差。
5. **支柱 5 · 运行时与 AI 栈收敛（5 运行时 → 3 运行时）**
   - **WebView2 (React 19 / TS / WebGPU)**：纯交互、状态视图与实时 Layer 2 展示层（经 `ports/` + `CommandRegistry`，样式纯语义 Token 化）；
   - **Rust (Tauri 2)**：唯一系统控制面（进程监督、SHM、持久 SQLite、Ed25519 内容包、OS ICC 读取，并**原生承载 14 个 CLI/MCP 工具彻底卸载 91 MB `node.exe`**）；
   - **C++20 (`clearroll-host`)**：纯化为高性能光谱 / Vulkan 1.2 `RenderGraph` / 跨平台 AI 计算引擎（补齐 Linux `dlopen("libonnxruntime.so")`，`stable-diffusion.cpp` + `ggml-vulkan` 内存直传淘汰 `%TEMP%` PNG 落盘）。

### 0.3 4 道「3–5 年绝不推倒重来」架构防火墙

1. **`RenderGraph` + `FrameSink` 防火墙**：引擎与呈现壳彻底解耦，换壳/换 Swapchain 不动核心物理与图节点。
2. **单源着色器防火墙**：`Slang`（或 `WGSL+naga`）+ 跨后端像素 parity CI 门禁，杜绝预览/导出分叉。
3. **`PhotoDocument` + `processVersion` + `Schema SSOT` 防火墙**：作品文件格式（`schemaVersion`）、成像算法版本（`processVersion`）、跨端参数定义三者分离，算法再迭代也不坏老照片、不漂移协议。
4. **插件化 `RenderNode` + 3 运行时防火墙**：所有新功能以独立 `RenderNode` / 单源着色器模块 / 独立面板插件形态接入，阻止上帝文件再生。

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

### 1.1 全局依赖 DAG（3 大阶段 · 23 个独立工作包）

```mermaid
flowchart TD
    subgraph P1["Phase 1：基础契约立柱与零风险止血（高度并行）"]
        WP1A["WP-1A\nVulkan缓存落盘 + Host安全网 + Headroom优化"]
        WP1B["WP-1B\nFrameTransport去克隆 + WebGPU纹理复用 + SQLite复用"]
        WP1C["WP-1C\nPhotoDocument契约: processVersion + 未来版本保护 + 模型哈希 + 剪贴板补全"]
        WP1D["WP-1D\n画布丢失重建 + ScrubSlider节流 + 中性灰审片背景"]
        WP1E["WP-1E\n直方图分通道角标 + 无标签TIFF输入说明"]
        WP1F["WP-1F\n统一作品准备边界 + 修试片台丢消除 + 显影画布软打样"]
        WP1G["WP-1G\n协议/MCP版本/文档漂移与死依赖清理"]
    end

    subgraph P2["Phase 2：F2 顶配底座分步换心（绞杀榕 6 步法，每步保 parity 全绿）"]
        WP2A["WP-2A\nSchema SSOT 最小生成器 + 4段P95性能仪表盘"]
        WP2B["WP-2B\nVulkan 1.2 硬件加速底座: PushConstants / VkImage LUT / AsyncStaging"]
        WP2C["WP-2C\n单源着色器(Slang/naga) + WebGPU实时Layer 2 + PV2线性蒙版 + OS ICC 3D LUT"]
        WP2D["WP-2D\n声明式 RenderGraph + pipeline/engine逐节点迁出 + 颗粒绝对坐标化 + FrameSink"]
        WP2E["WP-2E\n1600px全局代理 + 100%视口ROI局部计算 + 节点级自动缓存"]
        WP2F["WP-2F\n3运行时收敛(Rust替91MB Node) + 拆剩余上帝文件 + 解耦modern_UI + CSS Token + AI栈统一"]
    end

    subgraph P3["Phase 3：新底座上全速并行长功能（高并发零返工）"]
        WP3A["WP-3A\n右侧4标签页暗房心智 + Solo Mode + 关灯L + J警示 + 拍立得单图UI"]
        WP3B["WP-3B\n锁胶片比相纸 + 印放试条 + 虚拟副本Variants + 持久化快照"]
        WP3C["WP-3C\n线性渐变手柄 + O蒙版叠加 + 布尔蒙版 + 亮度/颜色范围蒙版"]
        WP3D["WP-3D\n8通道HSL混色器 + 三向同屏色轮 + 参数化曲线/TAT吸管"]
        WP3E["WP-3E\n放大机物理级局部加光/减淡 OpticalDodgeBurnNode"]
        WP3F["WP-3F\n图库EXIF索引 + 秒开Loupe + 对比/参考视图 + 可选XMP + 大库懒加载"]
        WP3G["WP-3G\nMitchell/Lanczos3缩图 + Mipmap + 16-bit PNG/AVIF/JXL/EXR导出"]
        WP3H["WP-3H\nGPU RCD去马赛克 + Guided-Laplacian高光恢复 + 轻量色度降噪 + 传统修复画笔"]
        WP3I["WP-3I\nDNG双光源/DCP输入 + 无反内嵌镜头Opcode + 手动选镜"]
        WP3J["WP-3J\n消费L1 LUT包 + 真HDR评估 + 物理级真底片翻拍反转Spike"]
    end

    WP1C --> WP1F
    WP1A --> WP2B
    WP1B --> WP2A
    WP1C --> WP2A
    WP1D --> WP2C
    WP1F --> WP2C
    WP2A --> WP2C
    WP2B --> WP2D
    WP2D --> WP2E
    WP2C --> WP2F
    WP2E --> WP2F

    WP2F --> WP3A
    WP2C --> WP3C
    WP2C --> WP3D
    WP2E --> WP3E
    WP2E --> WP3G
    WP2E --> WP3H
    WP1E --> WP3I
    WP2E --> WP3I
    WP2F --> WP3B
    WP2F --> WP3F
    WP2E --> WP3J
```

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

### 1.3 各阶段最优并行编排建议

- **Phase 1（最快启动，支持 5 Agent 并发）**：
  - 第 1 批同时跑：**`WP-1A`**、**`WP-1B`**、**`WP-1C`**、**`WP-1D`**、**`WP-1G`**（文件完全无重叠）；
  - `WP-1C` 合入 `main` 后，第 2 批同时跑：**`WP-1E`**、**`WP-1F`**。
- **Phase 2（底座换心期，保持 2 条独立主线并行，严控复杂度）**：
  - 引擎线串行：**`WP-2B`（Vulkan 1.2）→ `WP-2D`（RenderGraph + 拆节点 + 绝对颗粒）→ `WP-2E`（1600px 代理 + 视口 ROI）**；
  - 前端/工具链线并行：**`WP-2A`（Schema SSOT + 4 段埋点）→ `WP-2C`（单源 Slang/naga + WebGPU Layer 2 + OS ICC LUT）**；
  - 两线会师后收口：**`WP-2F`（Rust 替 91 MB Node + 拆剩余上帝文件 + 解耦 `modern_UI/` + CSS Token + AI 栈统一）**。
- **Phase 3（新底座红利全面爆发，支持 4–6 Agent 同时并发）**：
  - 先合 **`WP-3A`**（把 `RightRail.tsx` 拆出 4 个独立标签页插槽），随后引擎节点（`WP-3E`/`3G`/`3H`/`3I`/`3J`）、单源调色/蒙版（`WP-3C`/`3D`）、图库/试片（`WP-3B`/`3F`）全面零冲突并行推进！

### 1.4 全局完成台账与防重复读取/验证协议（WP Completion Ledger）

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
| `WP-2C` | P2 | `[ ] 待开工` | 单源着色器（Slang/naga）+ WebGPU 实时 Layer 2 + PV2 线性蒙版 + OS ICC 3D LUT | — | — | — |
| `WP-2D` | P2 | `[ ] 待开工` | 声明式 `RenderGraph` + 拆 `pipeline/engine` + 颗粒绝对坐标化 + `FrameSink` | — | — | — |
| `WP-2E` | P2 | `[ ] 待开工` | 1600 px 全局代理 + 100% 视口 ROI 局部渲染 + 节点级自动缓存 | — | — | — |
| `WP-2F-1` | P2 | `[ ] 待开工` | Rust 原生承载 CLI/MCP，彻底移除 91 MB `node.exe`（3 运行时收敛） | — | — | — |
| `WP-2F-2` | P2 | `[ ] 待开工` | 拆 `main.cpp`/`session.ts`/`packs.rs` + 封堵 `arch-check` + CSS Token 化 | — | — | — |
| `WP-2F-3` | P2 | `[ ] 待开工` | 解耦 `modern_UI/` + Linux ORT + `ggml-vulkan` 内存直传 + Shader 热重载 | — | — | — |
| `WP-3A` | P3 | `[ ] 待开工` | 右侧 4 标签页暗房心智 + Solo Mode + 关灯 `L` + 裁切 `J` + 拍立得单图 UI | — | — | — |
| `WP-3B` | P3 | `[ ] 待开工` | 锁胶片比相纸 + 印放试条 + 虚拟副本（Variants）+ 持久化快照 | — | — | — |
| `WP-3C` | P3 | `[ ] 待开工` | 线性渐变手柄 + `O` 蒙版叠加 + 布尔蒙版 + 亮度/颜色范围蒙版 | — | — | — |
| `WP-3D` | P3 | `[ ] 待开工` | 8 通道 HSL 混色器 + 三向同屏色轮 + 参数化曲线 / TAT 吸管 | — | — | — |
| `WP-3E` | P3 | `[ ] 待开工` | 放大机物理级局部加光/减淡（`OpticalDodgeBurnNode`） | — | — | — |
| `WP-3F` | P3 | `[ ] 待开工` | 图库 EXIF 索引 + 秒开 Loupe + 对比/参考视图 + 可选 XMP + 按需大库懒加载 | — | — | — |
| `WP-3G` | P3 | `[ ] 待开工` | Mitchell/Lanczos3 缩图 + Mipmap + 16-bit PNG / AVIF / WebP / JXL / EXR | — | — | — |
| `WP-3H` | P3 | `[ ] 待开工` | GPU RCD 去马赛克 + Guided-Laplacian 高光恢复 + 轻量色度降噪 + 传统修复画笔 | — | — | — |
| `WP-3I` | P3 | `[ ] 待开工` | DNG 双光源 / Adobe `.dcp` 输入 + 无反内嵌镜头 Opcode + 手动选镜 | — | — | — |
| `WP-3J` | P3 | `[ ] 待开工` | 消费 L1 LUT 包 + 真 HDR 评估 + 物理级真底片翻拍反转 Spike | — | — | — |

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

### `WP-2C` — 单源着色器（`Slang` / 保底 `WGSL+naga`）+ WebGPU 实时 Layer 2 + `processVersion: 2` + OS ICC 3D LUT

- **分支**：`arch/single-source-shader-webgpu-l2-and-icc`
- **前置**：`WP-1D`、`WP-1F`、`WP-2A`
- **详细技术方案**：
  1. **Step 0 · 1 天架构 Spike（先验后建）**：
     - 编写最小化 `engine/src/shaders/shared/layer2.slang`，实测 `slangc` 同时产出 Vulkan 1.2 `.spv`（加载进 `clearroll-host`）与 WebGPU `.wgsl`（加载进真实 Windows WebView2 WebGPU 管线），跑 1 组像素比对确认无语法/对齐问题。
     - **保底机制**：若 `slangc -> wgsl` 在 WebView2 出现任何编译/驱动兼容问题，立刻切换为 **`engine/src/shaders/shared/layer2.wgsl` + Rust `naga` CLI 编译输出 Vulkan `.spv`**，不耽误工期。
  2. **统一 Layer 2 + 局部蒙版单源数学与 `processVersion: 2`**：
     - 将基础调色（曝光/对比度/高光阴影/黑白场/白平衡/饱和度/暗角/曲线 LUT/色轮）与局部蒙版（线性/径向/画笔贴图/主体 SDF 贴图）全部迁入单源着色器，并预留 `HSL` / `RangeMask` / `Lut3D` 插槽供 Phase 3 直接填充。
     - **`processVersion: 2` 色彩根治**：局部蒙版在**统一线性 ProPhoto RGB（不截断 `>1.0` 高光，使用 ProPhoto 精确亮度系数）**执行，位于全局 Layer 2 之后、目标色域变换 + CAM16-UCS 压缩之前；历史 `processVersion: 1` 作品仍走兼容旧路径零变色。
  3. **前端 WebGPU 0 ms / 120 FPS 实时拖拽状态机**：
     - 宿主机在 Layer 1 完成后，将 `view_print`（16-bit 编码/线性 ProPhoto 纹理）及当前静态蒙版贴图（AI 主体 SDF + 画笔栅格，仅在蒙版笔画变动时增量传）上传给前端 WebGPU 驻留。
     - **拖拽期间**：前端直接更新 Uniform Buffer 跑同源 WGSL（含目标软打样 CAM16-UCS 变换与 OS ICC 3D LUT），**0 次 IPC、0 次像素回读**；**抬笔 / 导出**：参数同步宿主，全尺寸导出跑同一源码编译的 `.spv`。
     - WebGL2 回退路径简化为直接显示宿主处理帧（不再维护第 3 份重复 Layer 2 着色器）。
  4. **OS 显示器 ICC 校色直通（LittleCMS 2）**：
     - Rust 壳层按窗口所在显示器查询 Windows WCS（`WcsGetDefaultColorProfile`）或 Linux `colord` 激活 ICC，交由 LittleCMS 2（可放 Rust 绑定或宿主 RPC `build_display_lut`）生成 33³ RGB16F 3D LUT 传给前端 WebGPU 末段采样；支持窗口跨屏移动自动刷新与一键关闭开关（`settings.osMonitorIcc`）。
- **验收门禁**：
  1. 自动化 **Vulkan vs Chromium WebGPU 跨后端像素 Parity 测试**：覆盖全局调色 + 4 类蒙版 + sRGB/P3 软打样，断言 `max_abs_err < 1e-4`；
  2. `processVersion: 1` 老夹具像素差 `=== 0`；
  3. 安装版 45 MP 连续拖动滑块 3 秒：`T1+T4` P95 `< 16.7 ms`、`staleDrops == 0`、拖动期间宿主 IPC `=== 0`；
  4. 替换已知测试 ICC 文件，验证 WebGPU 输出按 3D LUT 精确响应且跨屏切换自动重算。

---

### `WP-2D` — 引擎核心：声明式 `RenderGraph` + 拆解 `pipeline.cpp`/`engine.cpp` + 颗粒绝对坐标化 + `FrameSink`

- **分支**：`arch/declarative-render-graph-and-abs-grain`
- **前置**：`WP-2B`
- **核心 C++20 接口契约（新增 `engine/src/graph/` 目录）**：
  ```cpp
  namespace spk::graph {

  struct RoiRect {
    int32_t x = 0, y = 0, w = 0, h = 0; // 原图或当前 tier 像素坐标
    float scale = 1.0f;                 // 相对全尺寸比例
  };

  enum class NodeScope {
    Pointwise,    // 逐像素：roi_in == roi_out
    Halo,         // 空间局部：roi_in == expand(roi_out, halo_px)
    GlobalProxy,  // 需全局统计/长尾低频场：消费 1600px Proxy 输出
  };

  struct NodeContext {
    gpu::Backend& gpu;
    const SetupCache& setup;
    const ProxyBundle& proxy;  // 1600px 全局测光/高光峰值/低频光晕基底
    RoiRect full_bounds;
    RoiRect active_roi;
    bool roi_mode = false;     // WP-2D 默认 false（全图），WP-2E 启用 true
  };

  class RenderNode {
   public:
    virtual ~RenderNode() = default;
    virtual const char* name() const noexcept = 0;
    virtual NodeScope scope() const noexcept = 0;
    virtual int32_t halo_px(const NodeParams& p) const noexcept { return 0; }
    virtual uint64_t cache_key(const NodeParams& p, uint64_t input_hash) const = 0;
    virtual RoiRect compute_roi_in(RoiRect roi_out, const NodeParams& p) const;
    virtual bool execute(const NodeContext& ctx, const NodeInputs& in, NodeOutputs& out, std::string* err) = 0;
  };

  class FrameSink {
   public:
    virtual ~FrameSink() = default;
    virtual bool present(const gpu::BufferRef& packed, const FrameDesc& desc, std::string* err) = 0;
  };

  } // namespace spk::graph
  ```
- **详细技术方案**：
  1. 搭建 `RenderGraph` 执行引擎（拓扑排序 + 显存引用计数回收 + 节点级计时收集 + `FrameSink` 出口：实现 `ShmFrameSink`、`BufferFrameSink` 与导出 `ExportFrameSink`，为未来原生 Vulkan Swapchain 留出洁净抽象）。
  2. **逐节点迁出 `pipeline.cpp` (4,647 行) 与 `engine.cpp` (3,935 行)** 至 `engine/src/graph/nodes/`：
     - `RawDecodeNode`、`LensCorrectionNode`、`RetouchBlendNode`、`FilmExposeNode`、`HalationNode`、`DirCouplersNode`、`GrainNode`、`EnlargerPrintNode`、`ScannerNode`、`Layer2GradeNode`、`ColorOutputNode`。
  3. **颗粒绝对坐标确定性化**：将 3 子层颗粒（`spk_grain_layers`）与 Boolean-Disc 颗粒（`spk_grain_boolean_disc.comp`）的 RNG 哈希输入统一改为**原图绝对物理坐标 `(roi.x + local_x, roi.y + local_y)` + 帧级 seed**，保证任意视口裁切下颗粒纹样与全图完全重合！
  4. 本 WP 暂以 `roi_mode = false`（全图模式）合入，确保架构拆分与 ROI 算法解耦验证。
- **验收门禁**：`parity_upstream.py` 全 22 组通过 `3e-5`；颗粒 3 阶偏度（skewness）parity 全绿；验证同一物理区域用不同 `roi.x / roi.y` 偏移跑 `GrainNode` 产出 bit-exact 一致颗粒；`pipeline.cpp` 与 `engine.cpp` 均降至 `< 800` 行瘦调度层。

---

### `WP-2E` — 1600 px 全局代理 + 100% 缩放视口 ROI 局部渲染 + 节点级自动缓存

- **分支**：`arch/viewport-roi-proxy-and-node-cache`
- **前置**：`WP-2D`
- **详细技术方案**：
  1. **1600 px 全局代理通路（`ProxyBundle`）**：打开照片或变更前胶片/胶片曝光参数时，在 1600 px 代理图上计算并冻结：① 7 种测光模式 `auto_exposure` 标量；② `film_boost` 全局 `device_max`；③ `node_halation` / `node_diffusion_filter` 的超宽低频分量场；④ RFC-024 反差蒙版基底（同时把 `contrast_mask.cpp` 的导向/高斯基底迁上 Vulkan Compute 消除 CPU 同步点）。
  2. **视口 ROI 反向推导与执行**：
     - 在 `spk::view::Request` 与 `HOST-PROTOCOL.md` 增加可选 `viewport_roi?: { x: number; y: number; width: number; height: number; output_width: number; output_height: number }`。
     - 当用户在画布缩放 `> Fit`（如 100%–400% 查看颗粒或修边）时，前端仅请求当前可见视口坐标；`RenderGraph` 从终点 `ColorOutputNode` 反向调用 `compute_roi_in()` 累加各节点 `halo_px`（满足 Trap 9 对模糊/DIR/锐化留足边界 halo），只分配并计算视口尺寸显存缓冲，最终裁掉 halo 精确输出屏幕视口（约 8–16 MB，SHM 传输 `< 1–2 ms`！）。
  3. **细粒度节点级 Hash 缓存（`GraphCache`）**：按 `(node_name, cache_key_hash, roi_key)` 在可控 VRAM 预算内 LRU 缓存关键节点产物（`source`、`negative`、`view_print` 及高频变动前驱），改颗粒直接复用前序全部节点、改相纸直接复用底片、改扫描仪直接复用放相结果。
- **验收门禁**：
  1. **ROI 精度铁门禁**：关闭随机 glare、锁定颗粒坐标种子，对 45 MP 图像取 5 个随机 100% 视口（含四角与中心），对比「整图全尺寸渲染后裁切」vs「ROI 直算」，断言 `max_abs_err < 1e-4`、相邻两块视口拼合边界零接缝；
  2. 对比 `WP-2A` 基线，45 MP / 102 MP 放大 100% 平移与调胶片参数的 `T2+T3` 耗时与峰值 VRAM 显著下降，8 GB 显存机无 OOM / 无 TDR。

---

### `WP-2F` — 3 运行时极致收敛 + 工程全面去债（Rust 替 91 MB Node / 拆剩余上帝文件 / 解耦 `modern_UI/` / CSS Token / AI 统一）

- **分支**：可按 3 个独立子 PR 依次合入，避免单 PR 过大：
  - `WP-2F-1` (`arch/rust-native-agent-cli-mcp`)：将 `desktop/agent/` 的 14 个 CLI/MCP 工具迁入 Rust `clearroll` 二进制（`clearroll --mcp` / `clearroll-cli`），直接复用 `host.rs`、`files.rs`、`packs.rs`、`workspace.rs`（顺手打通 L1 已安装 `profile` 包可见性），从 `package.mjs` 移除 91 MB 独立 `node.exe`，用现有 `desktop/agent/smoke.py` 100% 回归验通！
  - `WP-2F-2` (`refactor/split-godfiles-and-css-tokens`)：
    - 拆解 `engine/host/main.cpp`（4,283 行 → `HostContext` + `rpc_router.cpp` + `session/export/retouch/mask_handlers.cpp`，消灭 `m_export_frame` 与 `pipeline_gpu_export` 重复逻辑）；
    - 拆解 `desktop/src/state/session.ts`（2,918 行 → `SessionRuntime` 类 + `hostLifecycle` / `renderScheduler` / `sidecarPersistence` / `pairController`）与 `desktop/src-tauri/src/packs.rs`（2,572 行 → `pack_validate` / `pack_install` / `pack_registry`）；
    - 升级 `arch-check.mjs` 封堵 `panels/windows/canvas/export` 直连 `src/host/*` 与 `@tauri-apps/api/*`，正式接线 `desktop/src/app/commands.ts`；
    - 重整 `desktop/src/styles/theme.css`（3,386 行 / 280 硬编码色值 / 222 浅色反补丁）为纯语义 Design Tokens，清理硬编码暗色泄漏。
  - `WP-2F-3` (`chore/decouple-modern-ui-ai-and-devex`)：
    - 将 6 个脚本依赖的共享资产（`StockCatalog.json`、`FilmCovers/`、`Resources/DI/`、`Licenses/`、图标 SVG、i18n JSON）迁至顶层 `assets/`，i18n 彻底收口为纯 JSON 单源（淘汰 Swift 正则抽取与散落 `tz()` 混写），正式解除 `modern_UI/` 硬耦合与清理废弃 `windows_UI/`；
    - `engine/host/ai/ort_session.cpp` 补上 Linux `dlopen("libonnxruntime.so")`；
    - `inpaint_worker_main.cpp` 改为内存直接调用 `stable-diffusion.cpp` + `ggml-vulkan`（消除 `%TEMP%` 临时 PNG 落盘，Windows & Linux 通用 GPU 加速）；
    - 内容包签名索引（`pack_repository.rs`）支持任务描述与本地化文案元信息，新包 ID 零改前端代码即可识别；
    - `host.rs` Dev 模式自动发现 `build/windows/engine/host/` + Debug 模式 Shader 热重载（监听 `.slang/.comp` 自动重编重建 `VkPipeline`）。
- **验收门禁**：`agent/smoke.py`、`npm run check`、`cargo test --locked`、`ctest`、Windows NSIS 本地打包实测安装包体积显著下降且静默安装 + `host_hello.py` 全绿；`arch-check --strict` 0 违规。

---

## §4 Phase 3：新底座上全速并行长出全部专业修图、RAW 画质与暗房能力（`WP-3A` ~ `WP-3J`）

> **阶段红利**：底座已彻底完成 `RenderGraph` + 单源着色器 + `PhotoDocument` + 3 运行时收敛。**先合 `WP-3A` 拆好右侧 4 标签页插槽后，其余 9 个工作包可在多 Agent 间高度并行、零返工！**

| WP | 分支建议 | 核心能力与新底座接入点 | 量化验收门禁 |
| --- | --- | --- | --- |
| **`WP-3A`** | `ui/darkroom-4tabs-solo-and-instant` | 将 `RightRail.tsx` (1,681 行) 拆为 `desktop/src/panels/rail/` **4 个暗房流程标签页**（① 底片准备：RAW/宽容度/镜头/消除；② 胶片与冲印：胶卷/光晕颗粒/放大机相纸/扫描；③ 调色精修：基础/HSL/曲线/色轮；④ 蒙版与画幅：局部蒙版/拍立得单图 UI 绑定）；加 **Solo Mode**、**`L` 键关灯审片**、**`J` 键裁切警示**、用 `@radix-ui/react-context-menu` 替换手写右键菜单 | 既有 E2E 选择器全绿；改单张拍立得配文/光泽不串图；100%/150%/200% 缩放键盘聚焦无丢失 |
| **`WP-3B`** | `feat/paper-trials-variants-snapshots` | 试片台新增 **「锁胶片比相纸」** + **「锁材料比印放曝光试条（Test Strip）」** + 同步局部放大；基于 `PhotoDocument` 落地 **虚拟副本（`variants[]`，一图多配方零复制原图）** + **持久化快照（`snapshots[]`）** | 锁胶片换纸仅改 `printStock` 且单步撤销精确恢复；一 RAW 建 2 副本原图目录零写入 |
| **`WP-3C`** | `feat/masks-linear-overlay-and-range` | 新增 `LinearMaskOverlay.tsx` 画布手柄（热路径 0 store 写）；**`O` 键全类型蒙版红罩/Alpha 叠加**；单层蒙版不透明度/开关眼/重命名/布尔交并差；**亮度范围（Luma Range）+ 颜色范围（Color Range）蒙版**直接写入单源着色器（自动 120 FPS WebGPU + 同源导出） | `LinearMaskOverlay` 高频移动 0 store 更新；Vulkan vs WebGPU 范围蒙版 parity `< 1e-4`；补齐局部黑白/清晰度 |
| **`WP-3D`** | `feat/hsl-3way-wheels-and-curve-tat` | **8 通道 HSL 混色器**（Oklch 平滑余弦窗）直接写入单源着色器；`HueWheel` 升级为 **阴影/中间调/高光三向同屏色轮 + 平衡滑块 + 双击复位**；曲线编辑器加 **参数化四区滑块 + 键盘微调/删点 + 画布吸管拖拽（TAT）** | HSL 全零输入 bit-exact；纯橙/绿/蓝测试块通道隔离无串色；三主题下色轮对比度达标 |
| **`WP-3E`** | `feat/optical-dodge-burn-node` | 新增 `OpticalDodgeBurnNode` 插入 `RenderGraph` 相纸曝光前（对标真实暗房挡光/加光，沿相纸 H&D 曲线趾部/肩部自然滚落） | 同一逆光人像输出「后期局部曝光 vs 放大机光学加光减淡」+ 换两款相纸 A/B 对比图，维护者目视验收 |
| **`WP-3F`** | `feat/library-exif-loupe-compare-xmp` | SQLite v3 索引相机/镜头/焦段/光圈/快门/ISO/文件格式/所用胶卷；图库秒开内嵌预览 **Loupe（`E`）** + **并排对比（`C`）/ 筛选（`N`）/ 定调参考视图（Reference）** + `Shift` 连选 + 树状文件夹 + 按 `WP-2A` 万库实测决定首屏懒加载；提供**用户显式触发的标准 `.xmp` 导入/导出**（严守 Trap 35 不静默写原图目录） | `cargo test` 覆盖 v2→v3 无损迁移；5,000+ 条目镜头+ISO 过滤 `< 50 ms`；默认浏览原图目录零新增文件 |
| **`WP-3G`** | `feat/lanczos-mipmap-and-modern-export` | 升级 `ColorOutputNode`/缩放算子为可分离 **Mitchell-Netravali（预览）/ Lanczos3（导出）** + 前端 Mipmap 链消除颗粒闪烁；新增 **16-bit PNG / WebP / AVIF / JPEG XL / OpenEXR** 导出（严格遵守 GPL-3.0 兼容许可与 Q96–100 JPEG PSNR 门禁） | 4× 缩小颗粒合成图混叠显著下降；所有新格式通过魔数/位深/ICC/EXIF/像素回读自动测试 |
| **`WP-3H`** | `feat/gpu-rcd-highlights-denoise-heal` | 往 `RenderGraph` 前段插入：GPU **`RcdDemosaicNode`**（`processVersion >= 2` 默认，保留 Malvar 兼容）、GPU **Inpaint Opposed + Guided Laplacian 高光恢复**、轻量级 **GPU 色度降噪与去紫边**；新增不依赖大 AI 的 **传统源→目标仿制/泊松修复画笔 + 高反差污点可视化** | 高感/过曝/逆光紫边真实难片输出 A/B 对比与量化指标；旧 `processVersion: 1` 像素零变动 |
| **`WP-3I`** | `feat/dcp-calibration-and-embedded-lens` | 先测实拍相机（如 A7 IV）日光/暖光色卡 $\Delta E_{00}$ 基线；落地 **DNG 双光源 `ColorMatrix1/2` + Adobe `.dcp`（`HueSatMap`/`LookTable`）**；解析无反 RAW 内嵌畸变/暗角 Opcode；镜头面板升级为畸变/暗角/TCA 独立开关微调 + 手动选镜 | 日光/暖光色卡中位数与 P95 $\Delta E_{00}$ 收敛；原报 `unsupported` 的无反镜头自动或手动生效 |
| **`WP-3J`** | `feat/l1-lut-hdr-and-negative-inversion` | ① 消费已验签 **L1 `.cube` LUT 包**（`Lut3DNode` 插入单源链，带 `0–100%` 强度与明确输入空间）；② 评估并按需支持 **真 HDR / UltraHDR ISO 21496-1 Gain Map**；③ 独立研究 Spike：**物理级真实底片翻拍反转暗房（`NegativeInversionNode`）**，用已有 81 波段负片片基/染料光谱做退橙罩并直连虚拟放大机 | L1 LUT 贯通预览/打样/导出/重开；底片反转 Spike 以同卷专业扫描仪成片做灰轴/肤色对照验收 |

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
