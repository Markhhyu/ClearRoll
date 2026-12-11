# ClearRoll 重构审计与最终方案（交付其他 Agent 的评审底稿）

> **基线**：`arch/single-source-shader-webgpu-l2-and-icc` @ `de98598`（v3.5.0-33），包含 WP-2A（#107）、WP-2B（#108）与 WP-2C Spike。本地 `main` 仍停在 `564dda8`，落后 `origin/main` 两个提交。
> **日期**：2026-12-10
> **用途**：把当前架构、实测证据、未完成路线图的逐项审计、以及建议的 F2.1 方案整理成一份可独立评审的底稿，交给其他 Agent 做二次分析、挑错、补风险与给出最终决策。
> **阅读顺序**：先读 §0（任务书）→ §1（结论）→ §2（基线）→ §5（问题）→ §6（路线图审计）→ §7–§8（方案与顺序）→ §9–§10（风险与验收）。§12 是证据索引，评审时按需查。
> **证据等级**：**A** = 仓库内实测/报告/日志；**B** = 代码静态证据（file:line）；**C** = 推断或待验证。文中会标注。

**目录**：§0 任务书 · §1 结论 · §2 基线 · §3 架构 · §4 强项 · §5 问题 · §6 路线图审计 · §7 F2.1 · §8 路线 · §9 风险 · §10 验收 · §11 核查清单 · §12 附录

---

## §0 给评审 Agent 的任务书（先读这一节）

### 0.1 你的任务

独立评审这份文档与其中的 F2.1 方案，回答一个核心问题：

> **在“不再推倒重来”的约束下，这份重构方案是否最优？如果不是，应该改什么、按什么顺序、用什么证据判断？**

不要写代码，不要改仓库。产出一份**决策备忘录**，至少包含：

1. 对每个 WP 的裁决：保留 / 改写 / 延后 / 删除，并说明理由。
2. 这份文档漏掉的风险（技术、产品、维护、许可、验证）。
3. 你认为更优的排序或替代方案，以及它为什么更好。
4. 每个关键决策的 go/no-go 判据（可测量、不可作弊）。
5. 你认为最值得先做的 3 件事，以及最应该砍掉的 3 件事。

### 0.2 必读材料

| 材料 | 作用 |
|---|---|
| 本文档 | 现状、证据、路线图审计、F2.1 方案 |
| `AGENTS.md` | 项目纪律、Traps、验证规范、发版红线 |
| `docs/superpowers/specs/2026-12-10-clearroll-evolution-roadmap.md` | 原始 F2 路线图（未完成部分） |
| `desktop/HOST-PROTOCOL.md` | 宿主协议（活契约） |
| `ARCHITECTURE.md` §1–§3、§7.7 | 物理模型与管线；其余章节是 macOS 旧实现，不代表桌面端 |
| `docs/VERIFY-CHECKLIST.md` | 验证矩阵、WP-2A/2B/2C 的新门禁 |

### 0.3 不要重复做的事

- **不要重跑** WP-1A ~ WP-2B 的旧验收项；它们的完成记录与报告已在仓库内（§12 有索引）。
- **不要重读** `modern_UI/` 的 Swift 代码；它不是桌面端实现。
- **不要**在没有新证据的情况下提议 Qt/QML、Electron、Rust 引擎重写；§7.4 已给出否决理由，若要推翻，请给出可测量的反证。
- **不要**编造胶片/相纸/色彩数值；涉及物理参数必须给出来源（AGENTS.md §1.1）。
- **不要**把“能跑通/看着像”当作验收；必须用像素、直方图、文件魔数、状态字段或量化报告。

### 0.4 需要你回答的 10 个问题

1. F2.1 的“五平面 + 四契约”是否足以避免下一次重构？缺了哪一平面/契约？
2. “契约 → 色彩 → 手感 → 创作 → 可选”的顺序是否最优？你会怎么调？
3. WP-2D（RenderGraph 重写）和 WP-2E（ROI）到底值不值得做？如果做，最小可行版本是什么？
4. 在传输/队列修好之后，WebGPU 实时 Layer 2 还有必要吗？判据是什么？
5. `PhotoDocument { variants[], snapshots[] }` 的信封设计是否合理？迁移风险在哪？
6. 这份文档的 Top 5 风险是什么？什么证据会证伪它们？
7. 为了 3–5 年可维护性，最应该砍掉的是什么？
8. 哪些验收门禁是“可作弊”的？怎么改成不可作弊？
9. 如果只能做 3 件事，你会选哪 3 件？为什么？
10. 你认为当前路线图最大的“沉没成本陷阱”是什么？

### 0.5 交付格式

```markdown
# 评审结论
## 1. 总裁决（同意/有条件同意/反对）
## 2. 逐 WP 裁决表
## 3. 漏掉的风险（按 P0/P1/P2）
## 4. 更优排序或替代方案
## 5. Go/No-Go 判据
## 6. 最该先做/最该砍掉的各 3 件
## 7. 证据与不确定项
```

### 0.6 可直接复制的派单 Prompt

```text
请只读评审 E:\agent\clearroll\main\docs\superpowers\specs\2026-12-10-clearroll-refactor-audit.md
以及其中引用的 AGENTS.md、2026-12-10-clearroll-evolution-roadmap.md、HOST-PROTOCOL.md。
不要改代码，不要重跑 WP-1A~WP-2B 的旧验收。
你的任务：独立判断 F2.1 是否最优，逐 WP 给出“保留/改写/延后/删除”，
指出漏掉的风险，给出更优排序、Go/No-Go 判据、最该先做/最该砍掉的各 3 件。
所有结论必须带 file:line 或实测证据；不确定的标注“待验证”。
交付格式见文档 §0.5。
```

---

## §1 结论摘要

1. **引擎与工程底座已经是顶级个人项目水平**：81 波段光谱链、22 组上游 parity、84 项 CTest、921 项前端测试、29 个 E2E spec、进程隔离、SHM 帧传输、Ed25519 内容包、Agent 可接管测试。这些是护城河，不要为了“架构洁癖”丢掉。
2. **WP-2A/2B 已完成，但收益结构说明“引擎加速”不是当前瓶颈**：WP-2B 整帧 P95 379.20 → 358.30 ms（−5.51%），T2 180.27 → 177.14 ms（−1.74%），T3 反而 120.23 → 129.26 ms（+7.51%）。live 成本里 film 137.70 ms、transport 120.23 ms、pack 18.42 ms、view 0.15 ms。**Layer 2 本身极快，胶片重算与帧传输才是日常痛点。**
3. **三个 P0 契约仍未闭合**：`processVersion` 没有接进渲染；Schema SSOT 只覆盖 8/150；色彩链仍有至少 3 次 clamp、两段 CAM16、局部调整在编码空间、无显示 ICC/DCP。它们才是“以后还会重构”的根因。
4. **未完成路线图的方案大多正确，但排序与依赖有三处结构性错误**：把 Phase 3 过度锁在 Phase 2 后面；把 2D/2E 当成高收益；缺少 processVersion、全量 Schema、文档信封三个独立 WP。
5. **建议 F2.1**：保留 Tauri + React + Rust + C++/Vulkan + 81 波段；按“五平面 + 四契约”钉死边界；路线改为“契约 → 色彩 → 手感 → 创作 → 可选”；WP-2D/2E 降级为增量，WP-2F-1 最后做，WP-3A/3B/3F 提前。

---

## §2 基线

### 2.1 代码与分支

| 项 | 值 |
|---|---|
| HEAD | `de98598` `test(render): validate Slang Layer 2 across Vulkan and WebView2` |
| 版本 | `3.5.0`（`desktop/package.json`） |
| 包含 | WP-2A `34563a0`（#107）、WP-2B `b6593b1`（#108）、WP-2C Spike `de98598` |
| 本地 main | `564dda8`，落后 `origin/main` 两个提交 |
| WP-2C 分支 | `arch/single-source-shader-webgpu-l2-and-icc` |
| WP-2B 分支 | `arch/vulkan12-push-constants-and-image-luts` |
| WP-2A 分支 | `arch/schema-ssot-and-e2e-telemetry` |

### 2.2 规模与测试（A/B）

| 项 | 值 | 来源 |
|---|---:|---|
| C++ 源码 | 约 15.0 万行（含头文件） | 本轮统计 |
| TS/TSX | 约 5.3 万行 | 本轮统计 |
| Rust | 约 9,012 行 / 20 文件 | 本轮统计 |
| Tauri 命令 | 76 个 `#[tauri::command]` | 本轮统计 |
| Shader 文件 | 100 个（86 `.comp` + 5 `.glsl` + 8 `.metal` + 1 `.h`），另有内联 WGSL | 本轮统计 |
| CTest | 84/84（WP-2B） | 仓库记录 |
| Vitest | 921（WP-2A） | 仓库记录 |
| Rust 测试 | 106 | 仓库记录 |
| E2E | 29 spec / 69 test | 本轮统计 |
| 安装包 | 64,034,210 B = 61.07 MiB | 实际文件 |
| `node.exe` | 91,011,912 B = 86.8 MiB | 打包脚本/缓存 |
| 未压缩载荷 | 约 196 MiB | 打包报告 |
| 压缩比 | 约 3.2× | 打包报告 |

### 2.3 运行时

| 运行时/进程 | 职责 | 是否常驻 |
|---|---|---|
| WebView2（React 19 / WebGPU） | UI、画布呈现、直方图 | 是 |
| Rust（Tauri 2） | 进程监督、SQLite、sidecar、内容包、帧租约、诊断 | 是 |
| `clearroll-host`（C++20 / Vulkan） | 解码、光谱胶片/相纸/扫描、导出 | 是 |
| `clearroll-inpaint-worker`（SD1.5） | 智能移除 | 按需 |
| Node 24.23 | Agent CLI/MCP | 仅启用 Agents 时 |

> 注：文档里常说“5 运行时”，但 Node 只在用户启用 Agents 时启动，内存常驻收益≈0；它的成本主要是安装包体积与攻击面。

---

## §3 当前真实架构

### 3.1 五平面视图（现状）

```
┌────────────── WebView2：React 19.3 / TS 6.0 / WebGPU ───────────────┐
│ panels · windows · canvas presenter · 76 个 Tauri command          │
│ arch-check 152 文件 / 9 条规则（strict 通过）                        │
└───────────────▲──────────────────────────────┬─────────────────────┘
        帧（rgba8/16，SHM 3×144 MiB）        命令 / 事件（JSON）
┌───────────────┴──────────────────────────────▼─────────────────────┐
│ Rust 壳（Tauri 2 / tokio / rusqlite / ed25519 / zip）               │
│ SQLite 图库 · sidecar · 进程监督 · 内容包 · 帧租约 · 诊断            │
└───────────────▲──────────────────────────────┬─────────────────────┘
        共享内存帧                             JSON-RPC
┌───────────────┴──────────────────────────────▼─────────────────────┐
│ clearroll-host（C++20 / Vulkan 1.0+1.2 / LibRaw / lcms2 / ONNX-DML）│
│ 81 波段胶片 → 显影 → 放大机 → 相纸 → 扫描 → 显示/导出               │
│ 另：clearroll-inpaint-worker（SD1.5，按需）                          │
└──────────────────────────────────────────────────────────────────────┘
可选：Node 24.23 只跑 agent CLI/MCP（86.8 MiB，仅启用 Agents 时启动）
```

### 3.2 一帧路径（关键路径）

1. `open` → `image_io` 用 LibRaw 解码 → 线性 ProPhoto float32 上传 GPU。
2. 前端先 `render_source`（预览），再 `render_view(live)`。
3. `view::render` 把源图降到 live 档（默认 2560，测光 1600）。
4. `negative_for` 跑胶片（81 波段、DIR、颗粒、光晕），`run_print_for` 跑放大机/相纸。
5. `spk_to_rgba16` 把打印码值压成 [0,1] 并量化。
6. `view_process` 做 Layer 2、几何、目标色域、打包；结果直接 `gpu->read` 进 SHM。
7. Rust 认领租约，前端用 `spkframe://` 取回，`writeTexture` 上屏。
8. 导出走同一个 `view::render`，但 `export_intent=true` 走 CAM16 压缩；文件写入在 host 内完成。

### 3.3 关键文件体量（B）

| 文件 | 行数 |
|---|---:|
| `desktop/src/state/session.ts` | 2,820 |
| `desktop/src/panels/RightRail.tsx` | 1,683 |
| `desktop/src/canvas/Canvas.tsx` | 1,106 |
| `engine/host/main.cpp` | 4,164 |
| `engine/src/pipeline/pipeline.cpp` | 4,401 |
| `engine/src/pipeline/engine.cpp` | 3,734 |
| `engine/src/gpu/vulkan_gpu.cpp` | 2,019 |
| `desktop/src-tauri/src/packs.rs` | 2,402 |
| `engine/src/core/params.cpp` | 1,654 |

---

## §4 已确认的强项（不要动）

| 强项 | 证据 | 为什么是护城河 |
|---|---|---|
| 81 波段光谱胶片/相纸/扫描链 | `engine/src/core/colour.hpp:28`；`engine/resources_product/NOTICE.md`；`parity_upstream.py` 22/22 | 不是 LUT 近似；LR/ACR 没有同源物理链 |
| 上游 parity 与物理测试 | `parity_*.py`、`spk_raw_headroom`、`parity_grain` 三阶矩 | 改算法时能证明没漂移 |
| 进程隔离 | host 子进程 + Job Object / PDEATHSIG | 抗 TDR、LibRaw 崩溃、DirectML 崩溃 |
| 帧传输与调度 | SHM 环、generation 合并、`requestPrint` 循环 | 大图交互的基础 |
| 内容包 | 6 种 pack、Ed25519、SHA-256、版本固定 | 扩展面已经存在，不需要插件 SDK |
| Agent 可接管 | `testBridge`、CLI/MCP、`live-verify` | 开源修图软件里稀缺 |
| 双语文档与审美 | README、截图、主题 | 产品辨识度 |

---

## §5 已确认的问题（按 P0/P1/P2）

### 5.1 P0：色彩主权没有闭合

**证据（B）**

- 打印出口：`engine/src/shaders/vulkan/spk_to_rgba16.comp:21-23` clamp [0,1] + 16-bit 量化。
- Layer 2 出口：`engine/src/shaders/vulkan/spk_view_grade_body.glsl:78` 再 clamp。
- 最终 pack：`engine/src/shaders/vulkan/spk_view_pack.comp:18` 第三次 clamp。
- 局部调整入口：`engine/src/shaders/vulkan/spk_view_local_adjust.comp:52` `clamp(...,0,1)`；亮度用 Rec.2020 系数（`:17-19`），而输入是编码目标空间。
- 顺序：`engine/src/pipeline/view_process.cpp:177` 先 `convert(transform, export_intent)`（含目标色域 + CAM16），`:195-233` 再做局部调整，最后 `:261-274` pack。局部调整在压缩之后。
- 两段 CAM16：打印→ProPhoto 一次（`pipeline.cpp:4191-4198`），输出目标再一次（`view_process.cpp:159-170`）。
- 软打样强制 rgba8：`desktop/src/state/session.ts:617,726`；普通画布可 rgba16。
- 无显示 ICC：Rust 侧无 WCS/colord 读取；WebGPU 末段无 3D LUT。
- 无 DCP：`camera_ssf.cpp` 是估计拟合；无 `ColorMatrix1/2`、`HueSatMap`、`LookTable`。

**影响**

- 预览 ≠ 软打样 ≠ 导出；默认画布不是交付视图。
- 高光在第一次量化时已丢失；之后所有“调肤色”的动作都作用在裁剪后的数据上。
- 旧作品一旦遇到 PV2 会整体变色，而 `processVersion` 还没接线。

**最小修法**

1. PV2：Layer 2 + 局部调整迁到线性 ProPhoto float32、不 clamp、ProPhoto 亮度系数；位于目标变换 + CAM16 之前。
2. 打印边界保留 >1.0；**唯一量化点**放最终 pack。
3. 每个目标空间只做一次 CAM16。
4. 显示 ICC：WCS/colord → 33³ LUT → WebGPU 末段。
5. 默认画布 = 交付视图（或明确“交付/胶片外观”双模式）。

### 5.2 P0：`processVersion` 没有接进渲染

**证据（B）**

- `desktop/src/shared/sidecar.ts:18-21,64,106-109` 有字段、默认值、只读保护。
- 全仓搜索 `process_version` / `processVersion`，协议、`render_view`、`open`、`export_frame`、引擎参数里都没有。
- 只在 `desktop/src/app/testBridge.ts:594` 被读取一次。

**影响**

- WP-2C 的“PV1 老夹具像素差 === 0”没有落点。
- PV2 一落地，旧 sidecar 会被当成新算法渲染，静默变色。

**最小修法**

- `open` / `render_view` / `render_proof` / `export_frame` 增加可选 `process_version`；host 存 session；引擎按版本分流；加 PV1 黄金图（0 差异）。半天到一天。

### 5.3 P0：Schema SSOT 是半成品

**证据（B）**

- `schema/params.schema.json` 只覆盖 8 个参数：`filmStock`、`printStock`、`lensBlurUm`、`densityCurveGamma`、`scannerLensBlur`、`cameraSsfProfile`、`scannerModel`、`scannerAmount`。
- `engine/src/core/params.cpp` 的 `kFields` 约 150 行；`desktop/src/shared/params.ts` 仍有 123 处手写 wire 名。
- `desktop/agent/schema.ts:122` 写 `exposureCompensationEV: [-4,4]`、`:123` `exposureBaselineEV: [-6,6]`；C++ 是 `-8..8`、`-64..64`（`params.cpp:51`）。
- `hostRange` 只进 C++ 生成头，TS 生成物没有。

**影响**

- 半成品 SSOT 比没有更危险：新 Agent 会以为生成物是完整的，改不到真正的 wire 定义。
- Agent/CLI 会拒绝引擎本来接受的值。

**最小修法**

1. 给 schema 每个参数补 `type`。
2. 生成完整的 `kFields` 行数组，按 `parity_schema.py` 已覆盖的行分批迁移。
3. 删掉 `agent/schema.ts` 的手写范围，直接消费生成物。
4. CI 保留 `gen-schema.mjs --check`。

### 5.4 P1：性能瓶颈错位

**证据（A，`build/wp-2b/A2` 与 `B2`，7028×4688 ARW，RTX 4070 Laptop，P95）**

| 指标 | A2（1.0） | B2（1.2） | 变化 |
|---|---:|---:|---:|
| schedule_ms | 9.90 | 9.80 | −1% |
| engine_ms | 180.27 | 177.14 | −1.74% |
| transport_ms | 120.23 | 129.26 | +7.51% |
| present_ms | 3.20 | 2.40 | −25% |
| live_render_ms | 366.1 | 340.4 | −7.0% |
| slider_fit_ms | 153.5 | 155.65 | +1.4% |

**T2 子段（A2/B2）**：film 137.70/133.99 ms、pack 18.42/19.18 ms、readback 5.11/6.82 ms、print 0.32/0.42 ms、view 0.15/0.33 ms。

**另一种场景（A，WP-2A 完成记录）**：在 print 缓存命中、只改 Layer 2 的 20 个 live 样本里，T1/T2/T3/T4 = 32.40/7.05/129.87/2.40 ms。说明 L2 拖动时引擎只要 7 ms，**T3 130 ms 才是主成本**。

**结论**

- 改胶片参数：film 137 ms + transport 120 ms，用户明显滞后。
- 改 Layer 2：engine 7 ms + transport 130 ms，传输主导。
- WP-2B 的 1.74% 引擎收益被 T3 的 +7.51% 吃掉，用户手感几乎不变。

**优先级**

1. 拖动期胶片代理：`pointerdown` 时 cap live edge 到 1600（或 1280），抬笔再按 2560/全尺寸重算。按像素数 film 137 ms → 约 55 ms。
2. 宿主队列优先级：`render_view` > `retouch_sync` > thumbnail > prefetch；后台请求可取消；补 `queue_wait_ms`。
3. 缓存粒度：非像素 delta 不丢 `view_print`；print-only 字段进 `is_live`；shoot delta 仍丢 negative。
4. `render_view` 传 `progress_id`，新 generation 取消旧请求；宿主 `check_cancelled()` 至少能清排队。
5. SHM 144 → 512 MiB 或分块，解决 >37 MP 回退 stdout。
6. `warm_up` 启动调用（宿主已实现，桌面端全仓无调用）。

### 5.5 P1：维护性——“账面干净”，实际有两套 adapter 和一群上帝文件

**证据（A/B）**

- `arch-check --strict` clean：152 文件 / 9 规则。
- 但守卫只拦 `src/adapters/`，抓不到 `src/host/`；仍有 7 处 UI 直接 `import { host } from '../host/client'`（`ExportPage`、`FilmTrials`、`Dialogs`、`SettingsPages`、`actions`、`testBridge` 等）。
- 体量见 §3.3。
- `store_read/store_write` 是 webview 可写的任意 JSON KV；`path_exists/ensure_dir` 接受任意绝对路径。
- `theme.css` 88 KB / 172 处硬编码色值，对 156 个变量；`library.css` 另起一套视觉。

**修法**

- `arch-check` 覆盖 `src/host`；`session.ts` 按生命周期拆（`hostLifecycle`/`sidecarPersistence`/`pairController`/`libraryBridge`）；`RightRail.tsx` 拆 `panels/rail/*`；`Canvas.tsx` 抽 `gestures.ts` + `overlays/*`；裁剪改 draft 几何、抬笔提交；CSS 先机械收敛到变量，再 Token 化。

### 5.6 P1：交互与视觉

**证据（B）**

- 右栏只有 Pre-Dev/Post-Dev 两个标签，各 9 段（`RightRail.tsx:141-164`）。
- 直方图“展开但无数据”时 `return null`（`OutputHistogram.tsx:11`）。
- 键盘缺 `Tab`/`F`/`M`/`D/G`；`,`/`.` 被当缩放；`[`/`]` 只在有蒙版时改半径。
- 裁剪拖拽每个 `pointermove` 写全局 store（`Canvas.tsx:756-762` → `geometry.ts:57-62`）；`wheel` 每次 `getBoundingClientRect()`。
- Canvas 订阅约 30 个 selector，含 `s.sidecar.params`。
- `FilmTrials` 一次性快照 store，打开后改参数不刷新，也不受批量导出锁约束。

**最小改法**

- 直方图无数据渲染骨架；补 `Tab/F/M/D/G`；Pre/Post 加 `Alt+1/2` 与“最近改动跳转”；裁剪 draft + 抬笔提交；172 处硬编码先收敛到变量。

### 5.7 P2：工程、合规、文档

**证据（A/B）**

- CI 无硬件 Vulkan；Linux 用 lavapipe；Windows MSVC 排除全部 GPU 套件；MinGW 静态 host 从未在 CI 有 GPU 的机器上跑过。
- CodeQL 只有 `javascript-typescript`；无 `cargo audit` / `npm audit` / dependabot。
- LGPL 静态链接缺对应源码要约（libheif/libde265）。
- SD1.5 权重许可与“禁止 GPL 不兼容依赖”有张力（独立 pack）。
- Windows host 只编到 SSE4.2（GCC PR54412），丢 AVX2。
- 文档数字漂移：CTest 67/82、E2E 28/75 vs 29/69、安装包 37.5 vs 61.07、门禁 7 vs 12；`ARCHITECTURE.md` 仍自述 SwiftUI + Metal 1.3.0。

---

## §6 未完成路线图逐项审计

### 6.1 审计标准

| 维度 | 说明 |
|---|---|
| 用户价值 | 对“拍胶片、做人像、自己用”的日常价值 |
| 风险/成本 | 实现、回归、维护、迁移风险 |
| 前置现实 | 当前代码是否具备前置；文档写的前置是否真实 |
| 可验证性 | 验收是否可测量、不可作弊 |
| 裁决 | 保留 / 改写 / 延后 / 删除 |

### 6.2 总表

| WP | 用户价值 | 风险/成本 | 前置现实 | 裁决 |
|---|---|---|---|---|
| **2C** | PV2/ICC 极高；单源中；WebGPU L2 低 | 极高，四件事捆在一起 | Spike 完成；PV2 未接线 | **拆 C0/C1/C2/C3；C3 暂缓** |
| **2D** | 维护性；无直接用户价值 | 高；8k 行重写；性能≈0 | 2B 完成，但 2D 不依赖它 | **改增量，不重写** |
| **2E** | 100% 缩放/102MP；非日常 | 极高；IIR/颗粒/蒙版 | 绝对颗粒未做；代理已存在 | **延后；先拖动代理 + 节点缓存** |
| **2F-1** | 包体 61→34–39 MiB；攻击面 | 中高；3–5k Rust | 无 | **最后做/可选** |
| **2F-2** | 维护性/开发效率 | 中；拆文件/CSS | 无 | **提前到 Wave 2** |
| **2F-3** | 资产/i18n/AI | 中 | 无 | **机会性** |
| **3A** | 高；右栏 2 标签/9 段 | 低 | 无，现在就能做 | **Wave 2 第一件** |
| **3B** | 极高；锁胶片/相纸、variants | 中；文档模型 | 信封未做 | **Wave 1/2；先信封** |
| **3C** | 高；蒙版/范围 | 中高；PV2 | PV2 未做 | **Wave 2/3；host-first** |
| **3D** | 高；HSL/色轮 | 中；PV2 | PV2 未做 | **Wave 3** |
| **3E** | 高差异化；光学加减光 | 中 | print 阶段插节点 | **Wave 3 优先** |
| **3F** | 中；EXIF/Loupe/对比/XMP | 低中；SQLite v3 | compare split 已有 | **Wave 4** |
| **3G** | 中；Lanczos/mipmap/格式 | 中；依赖/许可 | 无 | **Wave 4；先 PNG16 + Lanczos** |
| **3H** | 高；RCD/高光/降噪/修复 | 高；RAW/算法/PV | PV2 未接线 | **Wave 3；独立 RAW 线** |
| **3I** | 极高（肤色）；DCP/双光源 | 中高；校准数据 | PV2/ICC | **提前到 Wave 2/3** |
| **3J** | LUT 中；HDR/负片反转低 | 中高 | 单源 LUT 插槽 | **LUT 做；其余仅 Spike** |

### 6.3 深评 WP-2C

它其实是四件事：

1. **编译器/绑定 Spike**：已完成，257 像素、1e-4、Vulkan 1.2 vs WebView2 vs CPU，证明可行。
2. **PV2 色彩语义**：把 Layer 2 + 局部蒙版迁到线性 ProPhoto float32、不 clamp、ProPhoto 亮度系数，位于目标变换 + CAM16 之前。**最高价值**，也是 3C/3D/3H/3I 的共同前置。
3. **真正的 Layer 2 单源**：曲线 LUT、色轮、暗角、四种蒙版、CAM16 全部搬进单源 shader，Vulkan 与 WebGPU 像素一致。**先在 host 侧做**（Vulkan + CPU 参考），不要一上来就要求 WebGPU。
4. **WebGPU 实时 L2**：前端驻留 `view_print`，拖拽 0 IPC。**最低优先级**：当前 L2 引擎 0.15 ms，瓶颈是 120 ms 传输；传输修到 20–30 ms 后，7 ms 引擎 + 20 ms 传输已接近 30 FPS，WebGPU L2 边际收益很小。33MP 16-bit print 纹理是 264 MB，必须明确“预览分辨率/分块”才能落地；文档只写“16-bit 编码/线性 ProPhoto 纹理”，under-specified。

**验收门禁问题**：原文 #3 写“`T1+T4` P95 < 16.7 ms、拖动期间宿主 IPC === 0”。T1/T4 现在是 32.4/2.4 ms，这个指标测的不是瓶颈；应改成 **`T1+T2+T3+T4` 的 L2 拖动 P95 < 50 ms**。

**裁决**：C0 已完成；C1 = PV2 + ICC + 唯一量化点；C2 = 真 Layer 2 单源（host-first）；C3 = WebGPU 实时 L2，等传输修好后再决定是否做。

### 6.4 深评 WP-2D / WP-2E

**2D**

- 当前 `pipeline.cpp` 4,401 行、`engine.cpp` 3,734 行，是维护性问题。
- 但 2D 的方案是“搭图 + 11 个虚节点 + 拆 8k 行”，又规定 `roi_mode=false`，**合入时没有用户可见收益，只有重构风险**。
- `pipeline.cpp` 长是因为显式编排几十个 kernel、缓存和 barrier；拆成 11 个节点不会让总复杂度消失，只会分散到 11 个文件。800 行目标是任意的。
- 更稳：先加 `StageDescriptor` 表（name/scope/halo/cache_key/inputs/outputs），不改命令录制；先做 `FrameSink`；先把颗粒改绝对坐标；按 film/print/view/io 四个阶段拆文件；等 2E 证明 ROI 有价值，再抽 `RenderNode`。

**2E**

- 1600 px 代理其实已经存在：live 档与测光都在 1600/2560；文档说的“全局代理”是给测光、halation 低频、contrast mask 基底用的，有价值但不是新概念。
- 视口 ROI 只对 100%–400% 缩放/102MP 有意义。硬问题是 halation/diffusion 的 IIR 无限支撑（sigma 65 µm → 约 17 px×√3），严格 1e-4 的“整图裁切 vs ROI 直算”大概率过不了；DIR、grain、geometry、AI mask、retouch patch 也都要 ROI 化。
- 节点缓存是 2E 里最有价值的部分，而且**可以独立于 ROI 先做**：改颗粒复用前序、改相纸复用底片、改扫描仪复用放相。

**裁决**：先做“拖动期 1600 胶片代理 + 节点缓存 + 绝对颗粒”；ROI 只做 Spike，门槛改成“100% 视口拼接后 ≤1 个 16-bit 码值、无明显接缝”，而不是 1e-4。只有 100% 缩放/102MP 的实测 P95 确实超预算，才进主线。

### 6.5 深评 WP-2F

- **2F-1（Rust MCP）**：安装包 61→34–39 MiB，Node 只在启用 Agents 时启动，常驻内存收益≈0；收益是包体与攻击面，不是性能。工作量 3–5k Rust。**应依赖全量 Schema（0B）**，否则 Rust 工具会再手写一遍 schema。最后做。
- **2F-2（拆上帝文件/CSS/arch-check）**：维护性收益高、风险低；Phase 3 会频繁改 `session.ts`/`RightRail.tsx`/`main.cpp`，应提前到 Wave 2。
- **2F-3（modern_UI/Linux ORT/AI）**：机会性；Linux ORT 若 Linux 是目标则重要；shader 热重载是开发 QoL。

**裁决**：2F-2 提前；2F-1 最后；2F-3 机会性。

### 6.6 深评 Phase 3 重点

**3A 右栏**

当前 2 标签各 9 段。4 标签是合理方案，但会把“胶片—冲印—成片”切成四段。更倾向 **3 模式 + Solo Mode + 顶部 stepper**：底片与冲印 / 成片调色 / 蒙版与画幅。若坚持 4 标签，至少加 stepper 与 `Alt+1..4`。拆 `RightRail.tsx` 本身低风险，应现在做。

**3B 锁胶片/相纸、variants**

这是最该提前的 WP。真正前置是 **PhotoDocument 信封 + processVersion**，不是 2F。建议信封：

```ts
PhotoDocument {
  schemaVersion, processVersion,
  variants: Variant[],   // 现有 Sidecar 映射为 variants[0]
  snapshots: Snapshot[],
  activeVariant: id
}
```

先做“锁胶片比相纸 + 试条”，再做 variants UI；不要等 2F。

**3C/3D 蒙版/HSL**

都需要 PV2 的线性 ProPhoto 工作空间，否则又在编码空间上做局部调整。它们**不需要** WebGPU 实时 L2：host 侧先做，Vulkan 与 CPU 参考一致即可；WebGPU 版本等 C2/C3。

3C 的数据模型要一次定好：蒙版栈、布尔（交/并/差）、不透明度、羽化、反相、Luma/Color Range。现在 `localAdjust` 只有 4 种 kind 和一个 weight，加布尔/范围会改序列化，最好和 variants 信封一起升 schema v4。

3D 的 Oklch 8 通道是好选择；三向色轮要注意阴影/中间调/高光的权重函数，别做成三个独立 gain。

**3E 光学加减光**

ClearRoll 最该有的差异化功能。不需要 RenderGraph，只需在 print exposure 前插一个带蒙版的曝光节点。风险中等，价值很高，排在 3C/3D 之前或并行。

**3H/3I RAW 质量线**

3H（RCD、高光恢复、降噪、修复）和 3I（DCP 双光源、内嵌镜头）真正前置是 **PV2 + processVersion**，不是 2E/ROI。RCD 在管线最前，和 ROI 无关。3I 的 DCP 对肤色准确度关键，你拍 A7 IV，可以拍 ColorChecker 做日光/暖光基线；应紧跟 PV2/ICC，而不是排在 3J 前。

**3F/3G/3J**

- 3F：EXIF 索引、Loupe、Reference、XMP；compare split 已有；低风险，Wave 4。
- 3G：Lanczos/Mipmap 对缩小颗粒闪烁可见；16-bit PNG 容易；AVIF/JXL/EXR 有依赖/许可问题；先 PNG16 + Lanczos。
- 3J：L1 LUT 值得做；HDR 是 speculative；负片翻拍反转是研究 Spike。

### 6.7 依赖图的错误

文档 §1.1 的 DAG 有几处**假依赖**：

| 文档依赖 | 真实依赖 | 影响 |
|---|---|---|
| `WP2F --> WP3A` | `RightRail.tsx` 拆分 | 3A 被无谓延后 |
| `WP2F --> WP3B` | 文档信封 + processVersion | 3B 被无谓延后 |
| `WP2F --> WP3F` | SQLite v3 迁移 | 3F 被无谓延后 |
| `WP2E --> WP3G` | 缩放/输出代码 | 3G 被无谓延后 |
| `WP2E --> WP3H` | PV2 + 解码前段 | 3H 被无谓延后 |
| `WP2E --> WP3I` | PV2/ICC + 校准数据 | 3I 被无谓延后 |
| `WP2C --> WP3C/3D` | 只需 C1（PV2），不需 C3 | 蒙版/HSL 被 WebGPU 绑架 |

**结论**：Phase 3 被 Phase 2 过度锁死；应把依赖改成“契约级”而不是“WP 级”。

### 6.8 缺失的 WP

| 新 WP | 内容 | 为什么必须独立 |
|---|---|---|
| **0A processVersion** | 端到端接线 + PV1 黄金图 | 没有它，PV2/3C/3D/3H/3I 都会改旧图 |
| **0B 全量 Schema** | 补 type、生成完整 kFields、删手写范围 | 半成品 SSOT 比没有更危险 |
| **0C 色彩契约** | 线性 ProPhoto、唯一量化点、一次 CAM16、ICC 最后、默认交付视图 | 3C/3D/3H/3I 的共同前提 |
| **0D 文档信封** | `PhotoDocument { variants[], snapshots[] }` | 3B 的前置；避免两次迁移 |
| **0E 手感** | 拖动代理、队列优先级、缓存粒度、取消、SHM、warm_up | 遥测已证明 137 + 120 ms 是日常痛点 |
| **0F 工程真相** | 文档数字、GPU CI、LGPL 要约、C++/Rust 扫描 | 合规是 P0；数字失真误导规划 |

---

## §7 建议的最终架构 F2.1

### 7.1 五平面

```
控制面   Tauri commands / CLI / MCP / content packs
   │
文档面   PhotoDocument { schemaVersion, processVersion, variants[], snapshots[] }
   │
配方面   RenderRecipe（冻结快照 + 依赖：packs / models / profiles）
   │
渲染面   RenderGraph { nodes, ROI, cache, sinks }  →  C++ host
   │
呈现面   FrameTransport → WebGPU → display ICC
```

### 7.2 四契约

| 契约 | 内容 | 为什么是“不重构”的关键 |
|---|---|---|
| **C1 文档契约** | `schemaVersion` 管文件形状，`processVersion` 管像素语义；旧图默认 PV1；升级只在副本；未知字段无损；`variants[]`/`snapshots[]` 进信封 | 算法再迭代也不坏老照片；一图多配方不用复制原图 |
| **C2 配方面契约** | 所有表面走 `prepareSessionForRecipe`；冻结输入；解析 packs/models 版本；缺依赖显式报错 | 不再出现“试片漏消除”；导出可重建 |
| **C3 色彩契约** | 线性 ProPhoto D50 float32、无上限；L2 + 局部调整在这里；唯一量化点 = 最终 pack；每个目标空间一次 CAM16；显示 ICC 最后 | 预览 == 软打样 == 导出；肤色可信 |
| **C4 渲染契约** | 节点声明 scope/halo/cache_key；颗粒绝对坐标；FrameSink 解耦呈现 | ROI/缓存/换壳不动节点体 |
| **C5 控制契约** | `schema/params.schema.json` 是唯一 wire 真源；命令是纯数据；内容包是唯一扩展面 | 协议不漂移；新功能不再长上帝文件 |

### 7.3 与 F2 的差异

| F2 项 | F2.1 调整 | 理由 |
|---|---|---|
| WP-2B Vulkan 1.2 | 已完成，冻结 | 5.5% 总收益；基础设施保留，不再加码 |
| WP-2C | 拆 C0/C1/C2/C3；C3 暂缓 | PV2/ICC 才是 P0；WebGPU L2 依赖传输修复 |
| WP-2D | 降级为“StageDescriptor + FrameSink + 绝对颗粒 + 分阶段拆文件” | 不重写，80% 收益/20% 风险 |
| WP-2E | 先拖动代理 + 节点缓存；ROI 只 Spike | IIR/1e-4 不现实；代理已存在 |
| WP-2F | 2F-2 提前；2F-1 最后；2F-3 机会性 | 维护性优先于包体 |
| Phase 3 | 3A/3B/3F 提前；3C/3D/3H/3I 只依赖 PV2 | 解除假依赖 |
| 新增 | 0A–0F | 三个 P0 契约 + 手感 + 工程真相 |

### 7.4 明确不做

- Qt/QML、Electron、Rust 引擎重写。
- 一次性重写 `pipeline.cpp`/`engine.cpp` 成 RenderGraph。
- 为了“Vulkan 1.2”而 1.2；LUT 纹理化破坏 Mitchell-Netravali parity。
- 全部 shader 迁 Slang；只迁显示侧那一小片，先用 WGSL + naga。
- 色彩契约之前做 120 FPS WebGPU L2。
- 颗粒绝对坐标之前做 ROI。
- 没有 processVersion 分流就改局部调整语义。
- 现在做完整插件 SDK；内容包 + 命令层已够。
- 账号/云/遥测/自动更新。
- 为了包体先做 Rust MCP。

---

## §8 修订后的路线图

### 8.1 四波

| 波次 | 内容 | 预计 | 关键验收 |
|---|---|---|---|
| **Wave 0 契约** | 0A processVersion + 黄金图；0B 全量 Schema（分三批）；0C 色彩契约 ADR；0E 遥测补 queue_wait/frame_path；0F 文档数字/LGPL/GPU CI；warm_up | 1–2 周 | PV1 0 差异；`gen-schema --check` + 无手写范围；遥测可加；冷启首帧下降 |
| **Wave 1 色彩与文档** | C1 PV2 + ICC + 唯一量化点 + 默认交付视图；0D PhotoDocument 信封 + variants/snapshots 迁移；3I DCP 双光源 Spike；C2 真 Layer 2 单源（host-first） | 3–4 周 | 跨目标只差色域；GPU/CPU ≤1 码值；PV1 0 差异；variants 往返；ICC 测试 LUT |
| **Wave 2 手感与工作流** | 0E 拖动代理/队列/缓存/取消/SHM；3A 右栏 3 模式/4 标签 + Solo + stepper；3B 锁胶片比相纸 + 试条 + variants UI；2F-2 拆 session/main/packs + arch-check + CSS Token | 3–4 周 | film 拖动 P95 <80 ms；L2 拖动总 P95 <50 ms；高频拖动 0 store 更新；试片与主会话配方一致 |
| **Wave 3 创作与画质** | 3C 蒙版（host-first）+ 3D HSL/色轮（host-first）；3E 光学加减光；3H RCD/高光/降噪/修复；3I DCP 落地；C2 的 WebGPU 同源（若 parity 稳） | 4–6 周 | 蒙版/HSL parity；光学加减光 A/B；RCD/高光/降噪真实难片；DCP 色卡 ΔE00 |
| **Wave 4 扩展与收尾** | 3F 图库 EXIF/Loupe/Reference/XMP；3G PNG16 + Lanczos/Mipmap，AVIF/JXL/EXR 后置；3J L1 LUT；HDR/负片反转仅 Spike；2F-1 Rust MCP；2F-3 modern_UI/Linux ORT；2D/2E 只在数据证明时 | 可选 | 安装包 ≤40 MiB（若做 2F-1）；格式魔数/位深/ICC；LUT 贯通 |

### 8.2 关键路径

```
0A processVersion ─┬─> C1 PV2/ICC ─┬─> 3C/3D/3H/3I
                   │               └─> C2 单源 ─> C3 WebGPU L2（可选）
0B 全量 Schema ────┴─> 2F-1 Rust MCP（最后）
0D 文档信封 ──────────> 3B variants/试条
0E 手感 ──────────────> C3 决策（若传输已够快，C3 可砍）
2D/2E ────────────────> 仅当 100% 缩放/102MP 数据证明 ROI 值得
```

### 8.3 并行度

- Wave 0：0A、0B、0C、0E、0F 可并行；0A/0B 改协议/生成物，需错开热点文件。
- Wave 1：C1 与 3I Spike 可并行；0D 与 C1 可并行（不同文件）；C2 依赖 C1 的数学。
- Wave 2：0E 与 3A/3B 可并行（不同层）；2F-2 与 3A 有 `RightRail` 冲突，需串行。
- Wave 3：3C/3D/3E/3H/3I 可并行，但都改 `view_process`/`pipeline`，需按热点文件锁表串行合入。
- Wave 4：3F/3G/3J/2F 可并行。

---

## §9 风险登记册

| # | 风险 | 概率 | 影响 | 缓解 | 早期信号 |
|---|---|---|---|---|---|
| R1 | PV2 改动旧图颜色 | 高 | 高 | 0A 先接线；PV1 黄金图；升级只在副本 | PV1 夹具出现非 0 差异 |
| R2 | Schema 半成品继续漂移 | 高 | 中 | 0B 全量；CI `--check`；删手写范围 | agent 拒绝引擎接受的值 |
| R3 | 2D 重写引入静默错图/性能回退 | 中高 | 高 | 降级为增量；保留 `SPK_NODE`；parity 22/22 | parity 某组失败或 P95 回退 |
| R4 | 2E ROI 接缝/IIR 误差 | 高 | 中 | 先绝对颗粒；只 Spike；门槛按码值 | 5 视口拼合出现接缝 |
| R5 | WebGPU L2 跨设备/精度问题 | 中高 | 中 | 先 host-first；C3 后置；1e-4 parity | WebView2 与 Vulkan 差异 >1e-4 |
| R6 | 传输/队列优化无效 | 中 | 高 | 先补 queue_wait/frame_path 再改 | T3 仍 >100 ms |
| R7 | variants 迁移丢字段 | 中 | 高 | 信封 + 未知字段保留 + 往返测试 | 旧 sidecar 打开丢字段 |
| R8 | 3H/3I 算法引入色偏 | 中 | 高 | PV 分流；色卡 ΔE00；真实难片 | 灰轴/肤色漂移 |
| R9 | 许可/合规问题 | 中 | 高 | LGPL 源码要约；SD1.5 提示 | 发布审查发现缺要约 |
| R10 | 文档/版本数字继续失真 | 高 | 低中 | 0F 一次性校准；CI 校验 | 文档与实跑数字不一致 |

### 9.1 最值得先做的证伪测试

1. **PV1 黄金图**：在改任何色彩语义前，固定 5 张真实作品（含局部蒙版/裁切/颗粒），记录 PV1 输出；PV2 后断言 0 差异。
2. **T3 拆解**：给 `render_view` 加 `queue_wait_ms` 与 `frame_path_ms`，确认 130 ms 里各占多少；如果 queue_wait 占大头，优先队列/取消。
3. **拖动代理**：同一张 33 MP ARW，film 参数拖动，1600 vs 2560 的 P95 与目视差异；如果 1600 的肤色/颗粒不可接受，改用 1920。
4. **ROI 接缝**：5 个 100% 视口，整图裁切 vs ROI 直算，记录最大码值差与接缝；如果 >1 码值，先不做 ROI。
5. **WebGPU L2 必要性**：传输修到 <30 ms 后，测 L2 拖动总 P95；如果已 <50 ms，C3 可以砍。

---

## §10 验收口径

| 维度 | 门禁 |
|---|---|
| 色彩 | PV1 0 差异；PV2 跨 sRGB/P3/ProPhoto 只差色域；GPU/CPU ≤1 码值；ICC LUT 精确响应 |
| 性能 | film 拖动 P95 <80 ms；L2 拖动总 P95 <50 ms；transport P95 <30 ms；full 33MP <500 ms；无 TDR/OOM |
| 文档 | variants/snapshots 往返；缺 pack/model 可诊断；schema v4 迁移无损 |
| 交互 | 拖动期间 0 store 更新；裁剪抬笔提交；新键位 E2E |
| 工程 | CTest 84、Vitest、E2E 29/69；GPU CI；LGPL 要约；C++/Rust 扫描 |
| 旧图 | PV1 黄金图；PV2 升级只在副本；算法变更必须 bump processVersion |

**反作弊规则**

- 性能数字必须 A/B/A/B 交错、同机同包、注明样本数与 GPU；不接受单次最好值。
- 色彩必须用像素/直方图/ICC 文件验证；不接受“看着一样”。
- 测试必须证明“旧代码上变红、新代码变绿”；不接受空跑/跳过（Trap 26）。
- 文档数字必须与实跑一致；不一致就是 bug。

---

## §11 给评审 Agent 的具体核查清单

### 11.1 代码路径（按优先级）

1. `desktop/src/shared/sidecar.ts`、`desktop/src/shared/protocol.ts`、`desktop/src/export/recipePrep.ts`：文档/配方面。
2. `engine/src/pipeline/view_process.cpp`、`spk_view_local_adjust.comp`、`spk_view_grade_body.glsl`、`spk_to_rgba16.comp`：色彩链。
3. `engine/src/pipeline/engine.cpp`、`pipeline.cpp`：缓存、阶段、导出分叉。
4. `engine/src/gpu/vulkan_gpu.cpp`：1.0/1.2、barrier、staging、LUT。
5. `desktop/src/state/session.ts`、`desktop/src/canvas/Canvas.tsx`、`desktop/src/panels/RightRail.tsx`：状态与交互。
6. `desktop/agent/schema.ts`、`schema/params.schema.json`、`scripts/gen-schema.mjs`：SSOT。
7. `docs/superpowers/specs/2026-12-10-clearroll-evolution-roadmap.md`：原始计划。

### 11.2 可选命令

```powershell
# 只读检查
node scripts/gen-schema.mjs --check
node scripts/check-versions.mjs
cd desktop; node scripts/arch-check.mjs --strict

# 若要复跑性能（需要安装版 + RAW）
node desktop/scripts/live-verify.mjs --suite perf --exe <clearroll.exe> --photo <RAW> --out <out-dir>
```

### 11.3 什么会改变我的判断

- 如果 PV2 能在不改旧图的前提下落地，且 ICC 可用，我会把 C1 排在所有事情之前。
- 如果 T3 拆解证明 queue_wait 只占 10 ms、frame_path 占 110 ms，我会把优先级从“队列”改成“帧传输/零拷贝”。
- 如果 1600 拖动代理的目视差异不可接受，我会改成 1920 或“film 参数用 1600、相纸/L2 用 2560”。
- 如果 2E 的 ROI 在 5 视口测试中 ≤1 码值且无缝，我会把 2E 提前到 Wave 3。
- 如果 WebGPU L2 在 45MP 下能稳定 60 FPS 且 parity <1e-4，我会重新评估 C3 的价值。

---

## §12 附录

### 12.1 证据索引

| 主题 | 路径 |
|---|---|
| 路线图 | `docs/superpowers/specs/2026-12-10-clearroll-evolution-roadmap.md` |
| 宿主协议 | `desktop/HOST-PROTOCOL.md` |
| 前端分层规则 | `desktop/docs/ARCHITECTURE-RULES.md` |
| 物理/管线 | `ARCHITECTURE.md` §1–§3、§7.7 |
| 色彩链 | `engine/src/pipeline/view_process.cpp`、`engine/src/shaders/vulkan/spk_view_*.comp`、`spk_to_rgba16.comp` |
| 文档模型 | `desktop/src/shared/sidecar.ts`、`desktop/src/shared/protocol.ts` |
| 配方面 | `desktop/src/export/recipePrep.ts`、`exporter.ts` |
| Schema | `schema/params.schema.json`、`scripts/gen-schema.mjs`、`engine/src/core/params.cpp` |
| 性能报告 | `build/wp-2b/A2/report.md`、`build/wp-2b/B2/report.md`、`build/wp-2b/*/acceptance-measurements.json` |
| WP-2C Spike | `engine/src/shaders/shared/layer2.slang`、`engine/tests/layer2_spike.cpp`、`desktop/scripts/layer2-spike.mjs` |
| 验证矩阵 | `docs/VERIFY-CHECKLIST.md` |
| 发版 | `docs/RELEASE-RUNBOOK.md` |
| 物理来源 | `engine/resources_product/NOTICE.md` |

### 12.2 术语

| 术语 | 含义 |
|---|---|
| PV1/PV2 | `processVersion` 1/2：同一参数在不同成像算法版本下的像素语义 |
| SSOT | Single Source of Truth，参数契约单一真源 |
| ROI | Region of Interest，只渲染视口区域 |
| IIR | 无限冲激响应滤波；halation/diffusion 的支撑是无限/很长 |
| WYSIWYG | 预览 == 软打样 == 导出 |
| DCP | Adobe DNG Camera Profile，相机输入标定 |
| CAM16-UCS | 色貌模型压缩，用于目标色域映射 |

### 12.3 待决策问题（给维护者）

1. 默认画布是“交付视图”还是“胶片外观”？是否双模式？
2. variants 的粒度：一图多配方，还是“副本 + 配方”？是否需要命名版本？
3. 3A 是 3 模式还是 4 标签？
4. 3I DCP 是否值得拍 ColorChecker 做正式标定？
5. 2F-1 Rust MCP 是否值得 3–5k 行换 20–25 MiB 安装包？
6. 3J HDR 是否在近期产品目标内？

---

## §13 一句话

**ClearRoll 的发动机已经够好；现在最该做的不是再换一次心，而是把“旧作品不变色、预览等于交付、一图多配方、拖动跟手”这四件事钉死。** 这份文档的目的，是让评审 Agent 用证据挑战这个判断，而不是重复一遍路线图。
