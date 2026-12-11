# ClearRoll F2.1 架构方案与实施规格（评审稿 v1.2）

> **状态**：`DRAFT v1.2 / FOR REVIEW`。未批准，不替代现有 F2 路线图；批准前不得据此直接开工。
> **基线**：`origin/main` @ `b1a21f4`（`v3.5.0-33-gb1a21f4`，PR #109 squash）；本地 `de98598` 与 `origin/main` 树完全一致。
> **日期**：2026-12-10。
> **读者**：维护者、架构评审 Agent、实现 Agent、测试 Agent。
> **关联文档**：
> - `docs/superpowers/specs/2026-12-10-clearroll-evolution-roadmap.md`（现有 F2 路线图，本文简称“F2 路线图”）
> - `AGENTS.md`（协作红线与 Traps）
> - `desktop/HOST-PROTOCOL.md`（宿主契约）
> - `desktop/docs/ARCHITECTURE-RULES.md`（前端分层规则）
> - `desktop/docs/PERFORMANCE.md`（性能预算与测量方法）

---

## 0. 如何评审这份文档

### 0.1 评审目标

请回答一个问题：

> **在“维护者不想再推倒重来”的前提下，F2.1 是否比 F2 路线图更能在 3–5 年内避免结构性重写？**

请同时判断：本文档是否把“必须现在做”和“可以以后做”分清楚了；是否存在过度设计、错误归因、或漏掉的更高优先级问题。

### 0.2 评审边界

- 只读评审，不改代码、不提交、不发版。
- 每条结论都要能落到文件/行号或可复跑命令；不要只凭文档措辞判断。
- 本文档的“性能数字”大多来自仓库内已有实测和文档，不是本轮重新构建的基准；见 §0.4 证据等级与 §2.3 测量范围。
- 如果某条 claim 无法复现，请直接标 `unverified`，不要补全。

### 0.3 必读顺序

1. §1 结论摘要（5 分钟）
2. §4 评估发现（20 分钟）
3. §6 目标架构（30 分钟）
4. §7 工作包与 §8 批次（30 分钟）
5. §10 评审问题（最后回答）

### 0.4 证据等级

| 等级 | 含义 | 示例 |
|---|---|---|
| **A** | 本轮实际运行或实际读文件确认 | `gen-schema.mjs --check` exit 0；提交记录 CTest 84/84；文件行数 |
| **B** | 仓库内日志/文档/测试记录，可信但未复跑 | WP-1F 记录的 916 Vitest；102 MP 的 2.3–2.8 s |
| **C** | 代码推断或子代理分析，需真机/基准确认 | “contrast_mask 可能占 10–40 ms”；ROI 的收益 |

本文档中所有关键判断都尽量标 A/B/C；评审时优先攻击 C 级判断。

---

## 1. 结论摘要

### 1.1 五条结论

1. **Phase 1 是成功的。** WP-1A ~ WP-1G 把上一轮最要命的 7 个问题真的修掉了：Vulkan 缓存落盘、帧克隆、GPU 丢失恢复、无标签 TIFF、试片漏消除、软打样入口统一、MCP 版本。今天的 ClearRoll 不是 7374c88 的 ClearRoll。
2. **发动机已经是顶级个人项目水平。** 81 波段光谱链、22 组 parity、84 项 CTest（最新提交记录）、真实宿主 GPU 验证、76 个类型化命令、29 个 E2E、Agent 接管，这些资产比“换一个更流行的栈”值钱得多。
3. **真正的风险不在技术选型，而在三根没钉死的钉子：**
   - `processVersion` 只有 sidecar 字段，没有进入协议和引擎；
   - Schema SSOT 只覆盖 8 / 约 150 个 wire 参数；
   - 色彩链在打印出口、Layer 2、最终 pack 至少三次 clamp，局部调整跑在编码后的目标空间。
4. **F2 路线图的 Phase 2 需要重新排序。** WP-2B 已完成且验证充分，但只带来整帧 P95 −5.51%、T2 −1.74%、T3 +7.51%。真实成本分两条：改胶片时 film 约 134–138 ms；任何 Live 都有 T3 约 120–130 ms；Layer 2 本身只有 0.15 ms。WP-2D 的 RenderGraph 重写性能收益仍≈0；WP-2E 的 1600 px 代理已经存在，只有视口 ROI 是真需求，而它与 halation 的 IIR 无限支撑冲突。按原版继续推 WP-2D/2E/2F，风险仍大于收益。
5. **建议采用 F2.1：保留栈，收缩 Phase 2，先钉契约再谈性能。** 具体是“五平面 + 五契约 + 六批次（0–5）”，不做 Qt/Electron/Rust 引擎重写，不做全量 RenderGraph。WP-2C 的 Slang Spike 已通过，单源策略改为 **Slang 优先、naga 保底**，但范围仍只限显示侧。

### 1.2 一句话方案

> **把“像素主权、契约同步、作品模型”三件事做成可执行的契约，再用实测数据决定性能重构；交互按暗房流程重排，引擎和图结构只做增量。**

### 1.3 与 F2 路线图的关系

| 维度 | F2 路线图 | F2.1 |
|---|---|---|
| 顶层栈 | Tauri + React + Rust + C++/Vulkan | **不变** |
| 光谱引擎 | 保留 81 波段 | **不变** |
| Phase 2 形态 | 6 个大 WP，逐个“换心” | **五契约 + 6 个批次（0–5：契约 / 色彩 / 性能 / UX / 工程 / Phase 3）** |
| Vulkan | 升级 1.2、push constants、LUT 纹理 | **1.2 已实现 + 1.0 fallback；实测整帧 −5.51%；不再扩大投入，转向 T3/缓存** |
| RenderGraph | 声明式图 + 拆 8k 行 | **先描述表 + 缓存 + ROI 注解；节点体不动** |
| 单源 shader | Slang 全量 | **只做显示侧；Slang Spike 已通过，Slang 优先、naga 保底** |
| 运行时 | 5 → 3 | **保留 5；Rust 替 Node 延后为可选** |
| 新增 | — | **processVersion 接线、ICC/DCP、PhotoDocument 信封、默认交付视图** |

### 1.4 本轮增量（v1.1–v1.2，2026-12-10 晚）

评审稿 v1.0 基于 `564dda8` + 未提交 WP-2A。此后仓库新增 3 个内容提交；#109 是第三个提交的 squash merge（树与 `de98598` 一致），本文档据此更新：

| 提交 | 内容 | 验证记录 | 对本文档的影响 |
|---|---|---|---|
| `34563a0` | WP-2A 正式合入：Schema 生成器 + 4 段遥测 | 前端 921、Rust 106、CTest 83/83、上游 22/22；20 个 Live 样本 T1/T2/T3/T4 P95 = 32.40 / 7.05 / 129.87 / 2.40 ms | §2、§4.4、§7 更新；P0-3 仍然只覆盖 8 个参数 |
| `b6593b1` | WP-2B 合入：Vulkan 1.2 + 1.0 fallback、push constants、VkImage LUT、timeline/transfer | CTest 84/84；Vulkan 1.0/1.2 各 22/22；33 MP RGBA16 差 0；Live 整帧 P95 −5.51%，T2 −1.74%，T3 +7.51% | §4.4、§5.2、§6.4、§7 更新；“1.2 低收益”修正为“已完成、收益有限、不要继续加码” |
| `de98598` / `b1a21f4`（#109 squash） | WP-2C Spike：Slang 2026.23.1 → SPIR-V 1.5 + WGSL，Vulkan/WebView2 对照 | CTest 84/84、前端 921；257 像素最大误差 <1e-4；保留 >1 与 alpha；33 MP 四路输出逐字节一致 | §5.2、§6.4、§7 更新；单源策略从“先 naga 后 Slang”改为“Slang 优先、naga 保底” |

**本轮没有改变的三件事**（截至 `b1a21f4`）：

1. `processVersion` 仍只在 sidecar 与 `testBridge` 中出现，协议/引擎无 `process_version`。
2. `schema/params.schema.json` 仍只有 8 个参数；`params.cpp` 约 150 行 schema 表只迁移了 8 行。
3. 色彩顺序未变：打印出口、Layer 2、pack 仍有 clamp；局部调整仍在目标变换之后。

**本轮新增的一个问题（已解释）**：WP-2A 的 T2 P95 是 7.05 ms，WP-2B 的 T2 P95 是 180.27 ms，相差约 25 倍。A2/B2 报告显示 WP-2B 的 `setExposure` 触发了 film 133.99–137.70 ms，而 WP-2A 的轻量样本没有；两者不是同一场景。结论：必须用 WP-2.0 的六类场景固定口径，否则任何“Vulkan 快了 5%”都无法归因。

**判断修正（相对 v1.0）**

| v1.0 判断 | v1.1 修正 |
|---|---|
| WP-2B “Vulkan 1.2 大部分是低收益，建议降级” | 已完成且验证充分；整帧 −5.51%、T2 −1.74%、T3 +7.51%。结论改为“保留双档、封顶、不再加码” |
| “WGSL + naga 起步，Slang 后续可选” | Slang Spike 已通过（257 px、<1e-4、保留 >1/alpha）；改为“Slang 优先、naga 保底” |
| “性能瓶颈不在 GPU” | 更精确：**T3 约 120–130 ms 是共同成本；改胶片时 film 约 134–138 ms；Layer 2 只有 0.15 ms**。WP-2A 的 T2 7.05 ms 是轻量样本，不能代表 film 拖动 |
| CTest 82、前端 916 | 最新提交记录 CTest 84、前端 921；本地 82 日志已过期 |

### 1.5 与 F2 路线图未完成项的对账（结论）

`#109` 是 WP-2C Spike 的 squash merge，树与 `de98598` 完全一致；它不是“新功能”，但把 Spike 正式放进了 `main`。F2 路线图台账仍把 `WP-2C` 标为 `[ ] 待开工`，这是文档滞后——准确状态是 **“Spike 完成，正式实现未开始”**。

| F2 未完成项 | 当前状态 | F2.1 裁决 | 理由 |
|---|---|---|---|
| `WP-2C` 单源 + WebGPU L2 + PV2 + ICC | Spike 完成；4 件事捆在一个 WP | **拆成 4 件**：2C-0 已完成；2C-1 完整 Layer 2 单源；2C-2 WebGPU 实时 L2；2C-3 PV2；2C-4 ICC | 4 个验收门禁互不依赖；一次做会变成 2–3 个月黑盒分支 |
| `WP-2D` RenderGraph + 拆 8k 行 + 绝对颗粒 + FrameSink | 未开工 | **只做图元数据 + FrameSink + 绝对颗粒**；不重写节点体 | 重写性能≈0；ROI/缓存才需要图抽象；节点体一改就丢 parity |
| `WP-2E` 1600 px 代理 + ROI + 节点缓存 | 代理已存在 | **只做 ROI Spike + 节点缓存**；代理不重做 | live 档/测光已是 1600；ROI 受 halation IIR 限制 |
| `WP-2F-1` Rust 替 Node | 未开工 | **延后为可选** | Node 只在 Agents 启用时启动；收益是包体/攻击面，不是性能 |
| `WP-2F-2` 拆上帝文件 + arch + CSS | 未开工 | **保留，拆进 Batch 4** | 真实债；但与画面/手感无直接关系 |
| `WP-2F-3` 解耦 `modern_UI/` + Linux ORT + AI 直传 | 未开工 | **保留，拆成 3 个独立小项** | 资产搬迁/跨平台/AI 三件事互不依赖，不应捆一起 |
| `WP-3A` 右栏 4 标签 + Solo + L/J | 未开工 | **保留，优先做**；4 标签可先做 3 模式 | 纯 UI，不需要等 RenderGraph/单源 |
| `WP-3B` 锁胶片/试条 + variants/snapshots | 未开工 | **保留，依赖 PhotoDocument 信封** | 文档模型是前置；不做信封会二次迁移 |
| `WP-3C` 线性手柄/布尔/范围蒙版 | 未开工 | **保留，依赖 PV2 + 单源** | 范围蒙版必须与导出一致 |
| `WP-3D` HSL/三向色轮/曲线 TAT | 未开工 | **保留，依赖单源** | 与 3C 共用显示侧数学 |
| `WP-3E` 放大机光学加光/减淡 | 未开工 | **保留，Tier B** | 暗房差异化强；但要等打印节点/PV2 稳定 |
| `WP-3F` 图库 EXIF/Loupe/对比/XMP | 未开工 | **保留，拆两半**：EXIF/Loupe/对比先做；XMP 可选 | 与引擎无关，可以并行；XMP 有 Trap 35 风险 |
| `WP-3G` Mitchell/Lanczos + 新格式 | 未开工 | **保留，做子集**：Lanczos3 + 16-bit PNG 先做；AVIF/JXL/EXR 后置 | 格式越多维护面越大；先解决 4× 缩图混叠 |
| `WP-3H` GPU RCD/高光恢复/降噪/修复 | 未开工 | **拆开，Tier C**：先高光恢复+轻降噪；RCD 单独立项 | 工作量最大、风险最高；先用 LibRaw 更好的 demosaic 选项验证收益 |
| `WP-3I` DNG 双光源/DCP + 镜头 Opcode | 未开工 | **拆开，Tier C**：先双光源矩阵 + 镜头 Opcode；DCP HueSatMap/LookTable 后置 | 色彩契约未稳前做 DCP 会返工 |
| `WP-3J` LUT 包 + HDR + 负片反转 | 未开工 | **拆成 3 件**：LUT 包 Tier B；HDR Tier D；负片反转只做 Spike | 三件事风险/价值完全不同；负片反转是另一条工作流 |

**最重要的排序结论**：F2 路线图说“Phase 3 必须等 RenderGraph + 单源 + PhotoDocument + 3 运行时全部完成”，这过度串行。`3A`（UI）、`3F`（图库）、`3G`（导出子集）现在就能做；`3B` 只需先做文档信封；`3C/3D` 只需 PV2 + 单源；`3E` 只需打印节点；`3H/3I/3J` 才真正依赖引擎底座。把 10 个 Phase 3 WP 全部押后，会白白损失 3–6 个月的日常体验收益。

---

## 2. 基线与证据

### 2.1 代码基线

| 项目 | 值 | 证据 |
|---|---|---|
| HEAD | `origin/main` `b1a21f4`，`v3.5.0-33-gb1a21f4`；本地 `de98598` 与 origin/main 树一致 | `git log` / `git describe` / `git diff` |
| 分支 | `arch/single-source-shader-webgpu-l2-and-icc`；工作区仅本文档改动 | `git status` |
| 自 v3.5.0 | 33 提交，208 文件，+16,579 / −2,348 | `git diff --stat v3.5.0..HEAD` |
| 本轮新增 | WP-2A `34563a0`、WP-2B `b6593b1`、WP-2C Spike `de98598` / `b1a21f4`（#109 squash）；3 提交 55 文件 +2,890 / −342 | `git diff --stat 564dda8..origin/main` |
| 版本 | 3.5.0，7 处版本文件一致 | `node scripts/check-versions.mjs`（A，exit 0） |
| 安装包 | `ClearRoll-3.5.0-x64-setup.exe`，64,073,235 B = **61.11 MiB**（21:10 构建，早于 2B/2C） | 文件系统（A） |
| 命令 | **76** 个 `#[tauri::command]` | `grep`（A） |
| Shader | **100** 个文件：86 `.comp` + 5 `.glsl` + 8 `.metal` + 1 `.h`，另有内联 WGSL | 文件系统（A） |
| C++ | 约 14.8 万行（`.cpp` 约 7.4 万 + 头文件约 7.4 万；本轮口径不含 build） | `Measure-Object`（A） |
| TS/TSX | 约 4.8 万行（`desktop/src`；含 `agent/scripts/tests` 约 5.3 万） | 同上（A） |
| Rust | 21 文件，约 9,015 行 | 同上（A） |
| CTest | **84/84**（最新提交记录）；本地 `build/windows/ctest.log` 仍是 18:31 的 82/82，已过期 | `34563a0` / `b6593b1` / `de98598` / `b1a21f4` 提交说明（B）；本地日志（A，过期） |
| Vitest | **921 passed**（最新提交记录）；WP-1F 时为 916 | 提交说明（B） |
| Rust | 106 passed（WP-2A 记录） | 提交说明（B） |
| E2E | **29 spec / 69 `test()`** | 文件系统（A） |
| Parity | `FLOAT_TOLERANCE = 3e-5`，22 组配置；Vulkan 1.0/1.2 各 22/22 | `engine/tests/parity_upstream.py`、`host_vulkan_profiles.py`（B） |
| 分层守卫 | `arch-check --strict`：152 文件 / 9 规则 clean | 子代理实跑（A） |
| Schema 生成 | `node scripts/gen-schema.mjs --check` exit 0 | 本轮实跑（A） |

### 2.2 五进程 / 五运行时

| 进程/运行时 | 职责 | 是否常驻 | 备注 |
|---|---|---|---|
| WebView2 | React UI、WebGPU/WebGL2 呈现 | 是 | 系统自带 |
| Rust 壳（Tauri 2） | 进程监督、SQLite、sidecar、内容包、帧租约、诊断 | 是 | `desktop/src-tauri/` |
| `clearroll-host` | Vulkan 计算、LibRaw、ONNX、导出 | 是（打开照片后） | `engine/` |
| `clearroll-inpaint-worker` | SD1.5 智能移除 | 按需 | 隔离进程 |
| Node 24.23 | Agent CLI/MCP | 仅启用 Agents 时 | 86.8 MiB `node.exe` |

> “5 运行时 → 3 运行时”在 F2 路线图里是一个目标；但从产品收益看，Node 只在用户主动启用 Agents 时启动，**内存收益≈0**，收益主要是安装包体积与攻击面。见 §6.7。

### 2.3 本轮做了什么 / 没做什么

**做了：**
- 只读阅读：`engine/src/pipeline/{engine,pipeline,view_process}.cpp`、`engine/src/gpu/vulkan_gpu.cpp`、`engine/src/core/{params,params.cpp,colour,printing,camera_ssf}.cpp`、`engine/host/{main,local_adjust}.cpp`、`desktop/src/{state,shared,canvas,panels,export}`、`desktop/src-tauri/src/*`、`schema/`、`scripts/gen-schema.mjs`。
- 实跑：`node scripts/gen-schema.mjs --check`（exit 0）、`node scripts/check-versions.mjs`（exit 0）。
- 复核：本地 `build/windows/ctest.log`（82/82，18:31，已过期）与提交记录（84/84）、安装包大小、E2E 数量、行数、Tauri 命令数、schema 行数。
- 增量复核：`34563a0`、`b6593b1`、`de98598` / `b1a21f4` 的 diff、提交说明、`docs/VERIFY-CHECKLIST.md` 增量与 F2 路线图台账。
- 性能复核：`build/wp-2b/A2/report.md`、`build/wp-2b/B2/report.md` 的 21 个 Live 样本阶段拆分（film/pack/view/transport）。
- 四个并行子代理分别深读引擎性能、色彩/胶片、桌面/UX、工程健康度，各自给出文件/行号证据。

**没做：**
- 没有重新构建引擎或宿主；没有跑 `ctest`、`parity_*.py`、`npm run check` 全量。因此 84/84、921、双档 22/22 均为提交记录（B），不是本轮复跑。
- 没有在真机 GPU 上复测 102 MP 的打开/拖动/full 档；文中性能数字来自仓库内已有实测与文档，标 B。
- 没有核对 spektrafilm / darktable 当前版本的逐项实现；只按公开文档和本仓库代码对比。
- 没有验证所有“可能”的瓶颈（如 descriptor 重写、inline arena、contrast_mask）在真实工作负载中的占比；这些是 C 级推断，需基准确认。

### 2.4 对上一轮数字的纠错

| 旧说法 | 实际 | 说明 |
|---|---|---|
| 安装包约 37.5 MiB | **61.11 MiB**（64,073,235 B，21:10 构建） | 37.5 MiB 是 v1.x 历史值；该包早于 2B/2C 提交 |
| 42 个 Tauri command | **76** | 旧计数漏了后续模块 |
| 99 个 shader | **100 个文件** | 另有内联 WGSL，不等于“只有 100 份实现” |
| CTest 67 | **84**（最新提交记录）；本地日志 82 已过期 | 文档未回填 |
| 前端 916 | **921**（最新提交记录） | WP-2A/2B/2C Spike 新增测试 |
| E2E 28 / 75 | **29 / 69** | spec 与 test 数不同 |
| MCP 3.4.2 | **3.5.0** | WP-1G 已修 |
| Node 91 MB | **86.8 MiB / 91,011,912 B** | 十进制/二进制口径不同 |

---

## 3. 现状架构

### 3.1 进程与数据流

```
┌────────────── WebView2：React 19.3 / TS 6.0 / WebGPU ───────────────┐
│ panels · windows · canvas · 76 个 Tauri command                    │
│ arch-check 152 文件 / 9 规则（strict 通过）                          │
└───────────────▲──────────────────────────────┬─────────────────────┘
        帧（rgba8/16，SHM 3×144 MiB）        命令 / 事件（JSON）
┌───────────────┴──────────────────────────────▼─────────────────────┐
│ Rust 壳（Tauri 2 / tokio / rusqlite / ed25519 / zip）               │
│ SQLite 图库 · sidecar · 进程监督 · 内容包 · 帧租约 · 诊断            │
└───────────────▲──────────────────────────────┬─────────────────────┘
        共享内存帧                             JSON-RPC
┌───────────────┴──────────────────────────────▼─────────────────────┐
│ clearroll-host（C++20 / Vulkan 1.0+1.2 / LibRaw / lcms2 / ONNX）   │
│ 81 波段胶片 → 显影 → 放大机 → 相纸 → 扫描 → 显示/导出               │
│ 另：clearroll-inpaint-worker（SD1.5，按需）                          │
└──────────────────────────────────────────────────────────────────────┘
可选：Node 24.23 只跑 agent CLI/MCP
```

### 3.2 技术栈

| 层 | 技术 | 版本/说明 |
|---|---|---|
| UI | React、TypeScript、Vite、zustand、i18next、Radix UI | 19.3.1 / 6.0.3 / 8.4.1 / 5.1.0 / 27.2 / context-menu 2.4 等 |
| 测试 | Vitest、Playwright、ESLint、sonarjs、knip | 5.1.2 / 1.65.2 / 10.16 / 4.2 / 6.54 |
| 壳 | Rust 1.92、edition 2024、Tauri 2、tokio、rusqlite、reqwest、ed25519-dalek、zip | rusqlite 0.43 bundled；release `lto=thin, opt-level=s` |
| 引擎 | C++20、Vulkan 1.0 + 1.2 执行档（volk）、glslang、VMA、LibRaw 0.22.3、lcms2 2.20、libheif 1.23.7、OpenEXR 3.5.5、Lensfun XML、OpenMP | 不链 loader；1.2 需 timeline semaphore + scalar block layout；基础 SPIR-V 仍 `vulkan1.0` |
| AI | ONNX Runtime 1.24.4 + DirectML 1.15.4；ISNet / BiRefNet；SD1.5 / Big-LaMa | 模型按需下载，不进安装包 |
| 存储 | SQLite WAL、AppData sidecar、SHM 环、磁盘 LRU | 3×144 MiB（64 位）/ 3×40 MiB（32 位） |
| 构建 | CMake、MinGW GCC 15.2、MSVC CI、Linux 交叉、NSIS、GitHub Actions | 发布物 = MSVC Rust 壳 + MinGW 静态 C++ host |
| 协议 | `HOST-PROTOCOL.md` + `protocol.ts` + `params_schema` | 协议 1，单 worker 顺序处理 |

### 3.3 一帧路径

1. `open` → `image_io` LibRaw 解码 → 线性 ProPhoto float32 上传 GPU（`engine/src/io/raw_decoder.cpp:861-876`）。
2. 前端先 `render_source`，再 `render_view(live)`。
3. `view::render` 把源图降到 live 档（默认 2560，测光 1600）。
4. `negative_for` 跑胶片，`run_print_for` 跑放大机/相纸（`engine/src/pipeline/engine.cpp:2219` 起）。
5. `spk_to_rgba16` 把打印码值压成 [0,1] 并量化（`engine/src/shaders/vulkan/spk_to_rgba16.comp:21-23`）。
6. `view_process` 做 Layer 2、几何、目标色域、打包（`engine/src/pipeline/view_process.cpp:177-233`）。
7. `gpu->read` 直接写进 SHM；Rust 认领租约（`desktop/src-tauri/src/frame_transport.rs`）。
8. 前端 `spkframe://` 取回，`writeTexture` 上屏（`desktop/src/canvas/webgpuRenderer.ts`）。
9. 导出走同一个 `view::render`，但 `export_intent=true` 走 CAM16 压缩；文件写入在 host 内完成。

### 3.4 文档模型

- 文件：`%APPDATA%/app.clearroll.desktop/Sidecars/<name>-<sha256[:16]>.spektra.json`。
- 结构：`Sidecar { schemaVersion, processVersion?, decoder, decode, params, adjustments, geometry, noFilm, heldCrop?, solvedEV?, placementNeedsFit, packs?, border?, instant?, retouch?, state, raw }`。
- 迁移：`schemaVersion > CURRENT_SCHEMA_VERSION` 只读；`cloneAsCurrentSchema()` 显式降级副本；`raw` 保留顶层未知键，`decode/params/adjustments` 保留嵌套未知键。
- 缺口：没有 `variants[]` / `snapshots[]`；历史是内存快照，切帧即清空；`processVersion` 不参与渲染。

### 3.5 协议与命令

- 传输：JSON-RPC + 二进制帧；大帧走 `_frame_id` → `spkframe://`；小帧 framed 回包。
- 命令：76 个类型化命令，但 `store_read/store_write` 是任意 JSON KV，`path_exists/ensure_dir` 接受任意绝对路径（`desktop/src-tauri/src/lib.rs:313-318,344-355`），信任边界宽于“类型化命令”。
- 前端端口：`state/` 已全部走 `HostPort`；但 `panels/windows/export` 仍有 7 处直接 `import { host }`（`ExportPage.tsx:17`、`FilmTrials.tsx:11`、`Dialogs.tsx:10`、`SettingsPages.tsx:3`、`actions.ts:7`、`testBridge.ts:52` 等）。

### 3.6 构建/发布/测试

- 三条构建路径：
  - 本机 MinGW Makefiles + `-DSPEKTRALAB_STATIC_RUNTIME=ON`；
  - CI MSVC Ninja + `-DSPEKTRALAB_BUILD_HOST=OFF`；
  - Linux MinGW-w64-posix 交叉出 `clearroll-host.exe`。
- 发布物 = MSVC Rust 壳 + MinGW 静态 C++ host；进程隔离规避 ABI 耦合。
- CI 9 个 job；**全部作业都没有硬件 Vulkan**；Linux 用 lavapipe；Windows MSVC 按名排除全部 GPU 套件（`.github/workflows/desktop.yml:384-390`）。
- 安装包：`ClearRoll-3.5.0-x64-setup.exe` 61.11 MiB；未签名；无 `tauri-plugin-updater`，只有只读 GitHub Releases 检查。

### 3.7 模块地图（关键目录）

```
engine/src/
  core/        81 波段、色彩、打印、参数、曲线
  gpu/         Vulkan 后端、缓冲池、提交
  pipeline/    film/print/view 主链
  io/          RAW 解码、TIFF 输入
  shaders/     vulkan/*.comp、vulkan/*.glsl、metal/*.metal
engine/host/   JSON-RPC、会话、导出、局部调整、AI
desktop/src/
  state/       zustand store、session、scheduler、history
  shared/      params、sidecar、geometry、clipboard、protocol
  canvas/      Canvas、WebGPU/WebGL2 renderer
  panels/      RightRail/LeftRail/FilmTrials...
  export/      exporter、recipePrep
  adapters/    tauri 适配器
  host/        旧 adapter（仍被 7 处 UI 直接 import）
desktop/src-tauri/
  host.rs、frame_transport.rs、catalog_db.rs、packs.rs、files.rs...
schema/        params.schema.json
scripts/       gen-schema.mjs、arch-check.mjs、check-*.mjs
```

---

## 4. 评估发现

### 4.1 P0-1：色彩主权没有闭合

> **本轮状态（`b1a21f4`）**：未改变。WP-2A/2B/2C Spike 都没有改 `view_process.cpp` 的色彩顺序或 clamp；WP-2C 只验证了编译器与绑定。

**现象**

- 打印出口 `spk_to_rgba16` 把码值 clamp 到 [0,1] 并量化。
- Layer 2 在编码 ProPhoto 上再 clamp 一次（`spk_view_grade_body.glsl:78`）。
- 最终 `spk_view_pack` 第三次 clamp（`spk_view_pack.comp:18`）。
- 局部调整输入还有 `clamp(...,0,1)`（`spk_view_local_adjust.comp:52`）。
- 局部调整在所有路径上都位于目标变换之后（`view_process.cpp:177` 先 `convert`，`:195-233` 再 local）；GPU 跑编码目标空间，CPU 回退跑显示空间或线性目标空间，同一功能四条路径四个色彩空间。
- Rec.2020 亮度系数作用在编码值上；Layer 2 用 Rec.709 luma 作用在编码 ProPhoto 上。
- 两段 CAM16 串联：打印→ProPhoto 一次（`pipeline.cpp:4191-4198`），输出目标再一次（`view_process.cpp`）。
- 软打样强制 `rgba8`（`engine/host/main.cpp:2547`；`desktop/src/state/session.ts:617,726`），普通画布可 `rgba16`；开软打样同时切位深。
- 没有显示 ICC（`desktop/src/canvas/glRenderer.ts:454-471` 只切 `drawingBufferColorSpace`）；没有 DCP；没有打印机 ICC。
- 无标签深 TIFF 被假定为线性 ProPhoto（`engine/host/image_io.cpp:712-713`）。

**影响**

- 所谓“预览 == 软打样 == 导出”只在测试的窄条件下成立；默认画布不是交付视图。
- 高光在第一次拖滑块前就被裁掉，后面的“调肤色”都作用在已裁剪数据上。
- 广色域屏上肤色判断不可信；换显示器/换目标色域会“看起来变了”。

**不修的后果**

- 修正色彩时旧作品整体变色；只能靠 `processVersion` 分流，而它还没接进渲染。
- 用户会不断遇到“导出和预览不一样”，最终逼出一次大重构。

**最小修复**

1. PV2：Layer 2 + 局部调整迁到线性 ProPhoto float32、无上限、ProPhoto 亮度系数；GPU/CPU 一套数学。
2. 打印边界保留 >1.0；唯一量化点放最终 pack。
3. 每个目标空间只做一次 CAM16。
4. 显示 ICC 33³ LUT 放最后。
5. 默认画布 = 交付视图（或明确的“交付/胶片外观”双模式）。

**验收**

- PV1 黄金图 0 差异；PV2 下同一 adjustments 跨 sRGB/P3/ProPhoto 只差色域；GPU/CPU ≤1 码值；ICC 测试 LUT 精确响应。

---

### 4.2 P0-2：`processVersion` 是“纸面防火墙”

> **本轮状态（`b1a21f4`）**：未改变。`process_version` 仍不在 `HOST-PROTOCOL.md`、`protocol.ts`、`render_view`、`export_frame` 或引擎参数中。

**现象**

- `sidecar.ts:21,64,106-109` 定义了字段、默认值 1、`sidecarProcessVersion()`。
- `encodeSidecar` 只在 `>=2` 或原文件有该字段时写出（`sidecar.ts:245-249`）。
- 全仓搜索 `process_version` / `processVersion`：协议、`render_view`、`open`、`export_frame`、引擎参数里都没有；唯一消费者是 `testBridge.ts:594`。
- WP-1C 的高版本 sidecar 保护是文件格式层；成像算法层没有分流。

**影响**

- WP-2C 的“PV1 老夹具像素差 === 0”验收门禁没有落点。
- 一旦 PV2 改局部调整语义，旧 sidecar 会静默变色。
- 这是“以后不用重构”承诺的最大单点风险。

**最小修复**

- 给 `open` / `render_view` / `render_proof` / `export_frame` 增加可选 `process_version`；host 存到 session；引擎按版本分流；未知高版本返回 `bad_request`；PV1 默认走现有路径。
- 加 PV1 黄金图（固定输入 + 固定参数 + 固定 seed，关闭随机效应）与 CI 断言 0 差异。

**验收**

- PV1 夹具 0 差异；`process_version: 99` 返回明确错误；协议文档同步；PV1/PV2 各有测试。

---

### 4.3 P0-3：Schema SSOT 是半成品

> **本轮状态（`b1a21f4`）**：生成器已合入并有 CI 守卫，但覆盖仍是 **8 个参数**；`params.cpp` 约 150 行 schema 表只迁移了 8 行。WP-2A 的完成记录说的是“骨架”，不是“全量”。

**现象**

- 生成器 `schema/params.schema.json` + `scripts/gen-schema.mjs` 产出 C++/TS/agent/文档四份；`--check` 已进 CI（A，exit 0）。
- 但 `parameters` 只有 8 个：`filmStock`、`printStock`、`lensBlurUm`、`densityCurveGamma`、`scannerLensBlur`、`cameraSsfProfile`、`scannerModel`、`scannerAmount`。
- `engine/src/core/params.cpp:48-1254` 约 150 行 schema 表，只有 8 行来自生成头。
- `desktop/src/shared/params.ts` 仍有 123 处手写 wire 名。
- 同一参数范围不一致：C++ `exposure_compensation_ev` 是 `-8..8`，agent schema 写成 `-4..4`。
- `hostRange` 只进 C++ 生成头，TS 生成物丢掉（`gen-schema.mjs:57-60`）。

**影响**

- 半成品 SSOT 比没有 SSOT 更危险：新 Agent 会以为它完整。
- 同一参数在 C++/TS/agent/文档四处各说各话，正是上一轮“契约同步”问题。

**最小修复**

1. 给 schema 每个参数补 `type`。
2. 生成器产出完整 `kFields` 行数组；按 `parity_schema.py` 已覆盖的行分批迁移。
3. 删掉 `agent/schema.ts` 手写范围，直接消费生成物；TS 生成物补 `hostRange`。

**验收**

- `gen-schema --check` 绿；`parity_schema.py` 绿；grep 不再出现已迁移参数的手写 wire 名/范围；agent schema 与 C++ 范围一致。

---

### 4.4 P1-1：性能瓶颈在 T3 与缓存，不在 GPU

**102 MP 历史实测（WP-2A 之前，B 级）**

| 场景 | 耗时 |
|---|---|
| 打开 + 首帧 | 2.3–2.8 s |
| 冷启首帧 | 833 ms |
| 热首帧 | 57 ms |
| live 档（1600） | 37–61 ms |
| full 档（102 MP） | 628–757 ms |
| 峰值私有内存 / 显存 | 6.26 GiB / 7.9 GiB |

**WP-2A 的 4 段 P95（33 MP，RTX 4070 Laptop，20 个 Live 样本，B 级）**

| 段 | P95 |
|---|---:|
| T1 schedule（请求排程到调用宿主） | 32.40 ms |
| T2 engine（宿主执行） | **7.05 ms** |
| T3 transport（往返扣除 T2，含排队与像素传输） | **129.87 ms** |
| T4 present（收到结果到画布首次提交） | 2.40 ms |

这组数字只代表“轻量样本”：T2 约 7 ms，T3 约 130 ms。**不能把它当成所有 Live 的成本**——WP-2B 的 perf 套件用 `setExposure` 改的是胶片曝光，会触发整段胶片重算，T2 变成 180 ms 左右。

**WP-2B A2/B2 报告里的真实成本拆分（33 MP，21 个 Live 样本，B 级）**

| 阶段 | 1.0（A2） | 1.2（B2） | 说明 |
|---|---:|---:|---|
| film | 137.70 ms | 133.99 ms | 胶片曝光变化时的主要成本 |
| print | 0.32 ms | 0.42 ms | 打印缓存命中 |
| view（Layer 2） | 0.15 ms | 0.33 ms | **Layer 2 本身几乎免费** |
| pack | 18.42 ms | 19.18 ms | 打包/编码 |
| readback | 5.11 ms | 6.82 ms | 回读 |
| transport（T3） | 120.23 ms | 129.26 ms | 帧租约/取帧/上传/排队 |
| schedule（T1） | 9.90 ms | 9.80 ms | 请求排程 |

**结论要分场景**：

- **只改 Layer 2**（曝光/对比/曲线等）：view 0.15 ms，T3 约 120–130 ms；瓶颈是传输/排队。
- **改胶片/胶片曝光**：film 约 134–138 ms + pack 约 19 ms + T3 约 120–130 ms；瓶颈是“胶片重算 + 传输”。
- **改相纸/扫描**：print 缓存通常命中；若未命中，另算。

所以“性能瓶颈不在 GPU”要改成更准确的版本：**Layer 2 不是瓶颈；胶片重算与 T3 传输是两条主要成本，取决于用户改的是哪一层。**

**WP-2B 的 A/B（33 MP ARW，42 个 Live 样本/侧，B 级）**

| 指标 | 1.0 基线 | 1.2 | 变化 |
|---|---:|---:|---:|
| Live 整帧 P95 | 379.20 ms | 358.30 ms | **−5.51%** |
| T2 P95 | 180.27 ms | 177.14 ms | **−1.74%** |
| T3 P95 | 120.23 ms | 129.26 ms | **+7.51%（变差）** |
| 原尺寸宿主往返平均 | 741.89 ms | 734.85 ms | −0.95% |

> **口径冲突（必须先解决）**：WP-2A 的 T2 P95 是 7.05 ms，WP-2B 的 T2 P95 是 180.27 ms，相差约 25 倍。A2/B2 报告已经给出解释：WP-2B 的 `setExposure` 触发 film 133.99–137.70 ms；WP-2A 的轻量样本没有触发胶片重算。两者不是同一场景，不能直接比较。在拿 T1–T4 做决策前，必须固定“只改 Layer 2 / 改胶片曝光 / 改相纸 / 换 LUT / 缩放平移 / 打开切图”六类场景，并记录缓存命中状态。

**结构性问题**

- 102 MP 的 RGBA8 回读 466 MB，超过 144 MiB SHM 槽，回退 stdout 管道；这是 full 档和 100% 缩放的主要成本。
- 142 个 wire 字段只有 8 个 `is_live`（`engine/src/core/params.cpp:34-42`）；任何 delta 都丢 `view_print`（`engine.cpp:3058-3060`）；shoot delta 丢各 tier negative（`:3044-3053`）。
- 全尺寸下每节点一次 `submit + fence`：WP-2B 改了提交方式（timeline/transfer），但 `kBatchMaxPixelWork=96M`（`vulkan_gpu.cpp:2041`）的批预算仍在，102 MP 时 halation 等多 dispatch 节点仍可能频繁 `finish_batch`（`:967-968`）。
- `contrast_mask` 在路中间 GPU→CPU→GPU（`contrast_mask.cpp:256-264`，默认关）。
- 每次 dispatch 重写 descriptor，1 MiB inline arena。
- WP-2B 引入生成式 push shader 变体（PUSH / COMPACT / MINIMAL），每个 kernel 最多 3 份 SPIR-V；`VulkanPushBindings.cmake` 是手写元数据，漏写只会退回 SSBO 而不报错，需要 diff 守卫并测量安装包/构建时间。
- `warm_up` 宿主已实现，桌面端全仓没有调用（A，grep 无调用点）。
- Windows host 只编到 SSE4.2（`engine/CMakeLists.txt:34-38`，GCC PR54412），丢掉 AVX2，LibRaw 解码吃亏。

**对 F2 WP 的裁决**

| WP | 裁决 | 依据 |
|---|---|---|
| WP-2B Vulkan 1.2 | **已完成，封顶** | 1.2 + 1.0 fallback 已实现并通过双档 parity；实测整帧 −5.51%、T2 −1.74%、T3 +7.51%。技术上是成功的，但收益有限，**不要继续在 1.2 上加码** |
| WP-2D RenderGraph | **收缩** | 重写性能≈0；价值在节点缓存/ROI 前置；先描述表，不拆节点体 |
| WP-2E 代理 + ROI | **改门禁** | 代理已存在；只有视口 ROI 是真需求；halation IIR 无限支撑，严格 1e-4 大概率过不了；先改颗粒绝对坐标 |
| WP-2F 运行时 | **延后** | Node 只在 Agents 启用时启动；收益是包体 61→34–39 MiB 与攻击面，不是性能 |

**最小修复（按 ROI）**

1. **先统一性能口径**：固定六类场景、缓存状态、样本数、A/B/A/B；把 T1–T4 与阶段和定义写死。没有这个，后面所有优化都无法验收。
2. **T3 专项**：帧租约/队列、`spkframe://` fetch、前端 `writeTexture` 排队、SHM 分块/零拷贝。T3 从 130 ms 降到 60–80 ms，比再把 T2 降 1.7% 更有体感。
3. **film 拖动**：确认 live 档分辨率/采样；137 ms/帧下用 rAF 合并 + 降采样预览，不要为拖动引入第二套近似胶片链（Trap 18：胶片无 CPU 路径）。
4. 缓存粒度：非像素 delta 不丢 `view_print`；print-only 字段进 `is_live`。
5. SHM 144→512 MiB 或分块/零拷贝（与 T3 专项合并也可）。
6. `contrast_mask` 系数网格搬 GPU。
7. ROI Spike（只做 spike，不承诺）：先绝对颗粒坐标，再 IIR halo。

---

### 4.5 P1-2：可维护性——“账面干净”，实际有两套 adapter 和一群上帝文件

**现象**

- `arch-check --strict` clean（152 文件 / 9 规则），但守卫只拦 `src/adapters/`，抓不到 `src/host/`（`scripts/arch-check.mjs:112-127`）。
- 7 处 UI 文件直接 `import { host }`；W2/W3 账面“清零”不真实。
- 体量：`session.ts` 2,820 行；`RightRail.tsx` 1,683；`Canvas.tsx` 1,106；`main.cpp` 4,171；`pipeline.cpp` 4,403；`engine.cpp` 3,736；`vulkan_gpu.cpp` **2,589**（WP-2B 增加约 570）；`packs.rs` 2,402；`params.cpp` 1,654。
- `store_read/store_write` 任意 JSON KV，`path_exists/ensure_dir` 任意绝对路径（`lib.rs:313-318,344-355`）。
- `theme.css` 88 KB、172 处硬编码色值 / 156 个变量；图库另起 `library.css`，两套视觉系统。

**影响**

- 新功能会继续长进上帝文件；协议/状态/执行顺序/失败恢复仍然混在一起。
- 两套 adapter 让“分层已清零”成为假象；新 UI 可以无限加直连。

**最小修复**

- `arch-check` 增加 `src/host` 规则；先冻结“新增直连”，再逐步搬家。
- 按生命周期拆 `session.ts` / `main.cpp` / `packs.rs`；按 gesture/overlay 拆 `Canvas.tsx`；按 section 拆 `RightRail.tsx`。
- CSS 先机械收敛硬编码到 token，再统一 `library.css` 命名。
- 把 `store_*` / `path_*` 改成类型化命令，或至少加白名单。

---

### 4.6 P1-3：交互与视觉

**顺手**

- 右栏只有 Pre-Dev / Post-Dev 两个标签，各 9 段（`RightRail.tsx:141-164`）；没有 `Alt+1/2` 快捷切页。
- 直方图“展开但无数据”时整块 `return null`（`OutputHistogram.tsx:11`），切帧顶动面板。
- 键盘缺 LR 基本键：没有 `Tab` 隐藏面板、`F`、`M`、`D/G`；`,`/`.` 当缩放；`[`/`]` 只在有蒙版时改半径（`keys.ts:80-161`）。
- 裁剪拖拽每个 `pointermove` 写全局 store（`Canvas.tsx:756-762` → `state/geometry.ts:57-62`）；`wheel` 每次 `getBoundingClientRect()`（`:799`）；Canvas 订阅约 30 个 selector，含 `s.sidecar.params`（`:125-178`）。
- `FilmTrials` 一次性快照 store（`FilmTrials.tsx:32`），打开后改参数不刷新，也不受批量导出锁约束。

**好看**

- `theme.css` 88 KB / 172 硬编码 / 156 变量；图库 `library.css` 是另一套视觉。
- 右栏各段 inline `width/height`，没有统一间距/字号阶梯。

**最小修复**

- 直方图骨架；补 `Tab/F/M/D/G`；Pre/Post 加 `Alt+1/2` 与“最近改动跳转”；裁剪 draft + 抬笔提交；CSS 先收敛硬编码。

---

### 4.7 P2：工程、合规、文档

| 风险 | 证据 | 级别 |
|---|---|---|
| CI 无硬件 Vulkan；MSVC 排除 GPU 套件；MinGW 静态 host 未在 GPU 机器上跑过 | `.github/workflows/desktop.yml:384-390` | P1 |
| CodeQL 只有 JS/TS；无 `cargo audit` / `npm audit` / dependabot | `.github/workflows/codeql.yml:31` | P1 |
| LGPL-3.0（libheif/libde265）静态链接只有 license 文本，无源码要约 | `license/third-party/README.txt` | P0 合规 |
| SD1.5 权重 `LicenseRef-ClearRoll-SmartInpaint-Weights` 与“禁止 GPL 不兼容依赖”有张力 | `packs/index.json:24` | P0 合规 |
| Windows host 仅 SSE4.2，丢 AVX2 | `engine/CMakeLists.txt:34-38` | P2 |
| 文档数字漂移：CTest 67/84、E2E 28/75 vs 29/69、安装包 37.5 vs 61.11、门禁 7 vs 12 | `docs/README.md:51`、`VERIFY-CHECKLIST.md` | P2 |
| `ARCHITECTURE.md` 仍自述 SwiftUI + Metal 1.3.0 | `ARCHITECTURE.md:1-4` | P2 |
| 无 `rust-toolchain.toml`；CI `stable` vs MSRV 1.92 | `.github/workflows/desktop.yml:416` | P2 |
| `tauri build` 未 `--locked`；无 `SOURCE_DATE_EPOCH` | `desktop/scripts/package.mjs` | P2 |

---

### 4.8 优先级矩阵

| 编号 | 问题 | 影响 | 紧急度 | 建议批次 |
|---|---|---|---|---|
| P0-1 | 色彩主权 | 画面正确性、未来兼容 | 最高 | Batch 1 |
| P0-2 | processVersion | 旧图保护、重写风险 | 最高 | Batch 0 |
| P0-3 | Schema SSOT | 协议漂移、Agent 误改 | 高 | Batch 0 |
| P0-C | 合规（LGPL 源码要约 / SD 许可提示） | 发布阻塞、法律风险 | 最高（发布前） | Batch 0 |
| P1-1 | 性能/缓存/传输 | 日常手感 | 高 | Batch 2 |
| P1-2 | 上帝文件/双 adapter | 维护成本 | 中高 | Batch 4 |
| P1-3 | 交互/视觉 | 顺手/好看 | 中高 | Batch 3 |
| P2 | CI/文档/审计 | 发布与协作 | 中 | Batch 0/4 |

---

## 5. 对标与取舍

### 5.1 横向对比

| 项目 | 强项 | ClearRoll 现状 | 该抄什么 | 不该抄什么 |
|---|---|---|---|---|
| **Lightroom / ACR** | Process Version 6、DCP、目录/变体/历史、AI 蒙版、软打样、打印 | `processVersion` 未接线；无 DCP；无 variants/持久历史；软打样刚统一 | Process Version 纪律；DCP；虚拟副本；历史快照 | 订阅/云/遥测/强制更新 |
| **Capture One** | 色彩编辑器、图层/蒙版、tethered | 蒙版基础能力有；无 tethered；色彩编辑器弱 | 图层/蒙版交互、色彩编辑器 | 会话/tethered 复杂度 |
| **darktable** | scene-referred 管线、模块顺序、蒙版/栅格蒙版、快照、Lua、OpenCL；已有第一方 spektrafilm 模块 | 81 波段原生 GPU 更强；UI 只分 2 页 | 场景线性顺序；模块 ROI；spektrafilm 的 film/print/grain/halation/scanner 分组；快照 | 800+ 参数复杂度；OpenCL+CPU 双实现 |
| **RawTherapee / ART** | DCP/ICC 输入、去马赛克；ART 把 spektrafilm 当外部 LUT 用 Python 跑 | 原生集成、无外部 Python 依赖是优势 | DCP/ICC 输入、去马赛克质量 | 外部进程/LUT 依赖 |
| **vkdt** | Vulkan + 声明式 node graph、ROI、GPU 纹理直显 | WP-2D/2E 正想走这条路 | 节点输入/输出/ROI 显式声明；FrameSink | 一次性重写；为图而图 |
| **spektrafilm** | 物理参考实现、材料数据、OFX/参考指南 | C++/Vulkan 移植 + 产品扩展 | 继续 parity；材料版本写进作品 | 把参考近似值当绝对真值 |

### 5.2 选型再评估（直接回答“有没有更优方案”）

| 层 | 当前 | 更优方案？ | 结论 |
|---|---|---|---|
| UI | Tauri 2 + React 19 | Qt/QML 理论原生，但要扔 5.3 万行前端 + 测试，4–6 个月 | **保留** |
| 壳 | Rust + Tauri | 没有明显更优；Electron 更重 | **保留** |
| 引擎 | C++20 + Vulkan | Rust/wgpu 重写会引入隐性色偏，丢掉 22 组 parity | **保留** |
| Vulkan 执行档 | 1.2 + 1.0 fallback | 已实现；整帧 −5.51%、T2 −1.74%、T3 +7.51%，收益有限 | **保留双档，封顶，不再加码** |
| Shader | Vulkan GLSL + WGSL + GLSL + Metal | Slang Spike 已通过（257 px、<1e-4、保留 >1/alpha）；全量迁移仍不现实 | **显示侧 Slang 优先，naga 保底** |
| 图结构 | 命令式线性链 | vkdt 式 DAG 长期更好，但一次性重写风险高 | **增量：描述表 + 缓存 + ROI** |
| 色彩 | 场景线性 ProPhoto + 光谱 | 方向对；缺执行纪律 | **保留并钉死契约** |
| 文档 | sidecar | 需要信封（variants/snapshots） | **加信封，不改存储位置** |
| 扩展 | 内容包 | 不需要完整插件 SDK | **保留 pack + 命令层** |
| Agent | Node CLI/MCP | Rust 可替，但收益是包体/攻击面 | **延后为可选** |
| DB | SQLite | 单机够用 | **保留** |

### 5.3 护城河

1. 原生 GPU 的 81 波段光谱胶片 + 相纸 + 扫描链，不是 LUT 近似。
2. 试片台（film trials）这种“同片比胶片/比相纸”的暗房工作流。
3. 内容包 + Ed25519 + 版本固定。
4. Agent 可接管：`testBridge`、CLI/MCP、`live-verify`。
5. 双语、个人化、有明确审美的 UI。

---

## 6. 目标架构：F2.1

### 6.1 五平面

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

**原则**

- 每个平面只通过明确定义的契约与相邻平面交互。
- 换实现不换契约：换 GPU API、换 UI 框架、换呈现方式，都不动上层。
- 新功能以“新节点 / 新命令 / 新 pack”接入，不再往上帝文件里堆。

### 6.2 五份契约

#### C1 文档契约（PhotoDocument）

- `schemaVersion`：文件形状版本。
- `processVersion`：像素语义版本；旧图默认 1；升级只在副本上做。
- `variants[]`：一图多配方；每个 variant 含 `params/adjustments/geometry/decode/retouch/packs/instant`。
- `snapshots[]`：命名快照，指向 variant + 时间 + 标签。
- 未知字段无损保留；未来版本只读；显式降级副本。
- 存储仍在 AppData；不写原图目录。

**草案类型（仅表达形状，不锁定字段名）：**

```ts
interface PhotoDocument {
  schemaVersion: number;
  processVersion: number;
  variants: Variant[];      // 现有 sidecar 映射为 variants[0]
  snapshots?: Snapshot[];
  // 兼容旧字段：顶层 params/adjustments/... 在读取时折叠进 variants[0]
}
interface Variant {
  id: string;
  name?: string;
  params: FilmParams;
  adjustments: Adjustments;
  geometry: Geometry;
  decode: DecodeSettings;
  retouch?: RetouchOp[];
  packs?: PackRefs;
  instant?: InstantOverrides;
}
```

#### C2 配方面契约（RenderRecipe）

- 所有表面（试片、打样、导出、批量、AI 移除）都走 `prepareSessionForRecipe`。
- 冻结快照；解析 packs/models/profiles 版本；缺依赖显式报错。
- retouch 按操作摘要幂等同步；不重复、不漏传。
- 返回 `PreparedRecipe { profileRoots, params, decode, retouch, retouchDigest, scenePlacement, sourceGeometry }`。

#### C3 色彩契约（ColorContract）

唯一工作空间：**线性 ProPhoto D50 float32、无上限**。

顺序：

```
decode → scene-linear ProPhoto float32
  → film (negative)
  → print (enlarger/paper/scanner)
  → linear ProPhoto float32, unbounded   ← 打印边界保留 >1.0
  → Layer 2 + local masks (linear ProPhoto, ProPhoto luma, no clamp)
  → target color space transform + CAM16 once
  → target CCTF encode
  → display transform + OS ICC 3D LUT
  → single quantization at pack
```

硬规则：

1. 唯一量化点 = 最终 pack；中间不得 8/16-bit 量化。
2. 每个目标空间只做一次 CAM16。
3. 局部调整不得在目标变换之后。
4. 亮度系数用当前工作空间（ProPhoto/目标空间）的 Y 行，不得用 Rec.709/Rec.2020 代替。
5. PV1 旧路径保留；PV2 新路径只在 `processVersion >= 2` 启用。
6. 显示器 ICC 只作用于最终显示，不写回作品。

#### C4 渲染契约（RenderGraph）

先做“描述表”，不重写节点体：

```cpp
struct NodeDesc {
  const char* name;
  NodeScope scope;        // Pointwise | Halo | GlobalProxy
  int halo_px;            // scope=Halo 时有效
  uint64_t cache_key;     // 参数 + 输入哈希
  // execute 仍调用现有函数
};
```

- `FrameSink`：`ShmFrameSink` / `ExportFrameSink`；未来 `SwapchainSink`。
- 颗粒 RNG 用原图绝对坐标 `(abs_x, abs_y)` + 帧 seed；ROI 前必须先改。
- ROI 只在 `zoom > fit` 时启用；IIR 模糊用重叠 + 羽化，不用严格 1e-4 门禁。
- 保留 `SPK_NODE` 边界 flush 与 `Blur::mixture` 的顺序（Trap 19）。
- 执行档必须可观测：`hello` 返回 `vulkan_api_version`；每次性能报告带该字段；1.0/1.2 两档都要过 parity，禁止静默回退。

#### C5 控制契约（Command / Schema）

- `schema/params.schema.json` 是唯一 wire 真源；生成 C++/TS/agent/文档。
- 命令是纯数据 + `CommandContext`（只暴露 ports）；不暴露 store/React。
- 内容包是唯一扩展面：profile / lut / preset / border / watermark-template / model。
- 暂不做完整插件 SDK；等命令层稳定。

### 6.3 目标模块树

```
engine/src/
  core/        光谱、色彩、打印、参数（不变）
  gpu/         Vulkan 后端（提交流水化、缓冲池）
  graph/       NodeDesc、ROI、GraphCache、FrameSink（新增）
  pipeline/    film/print/view 主链（逐步瘦身）
  shaders/
    shared/    L2/mask/output 单源（WGSL）
    vulkan/    film/print 内核（GLSL，保留）
engine/host/   拆为 handlers/ + session/ + export/（Batch 4）
desktop/src/
  ui/          React 视图
  app/         commands（纯数据）
  domain/      params/sidecar/geometry/catalog（纯 TS）
  ports/       HostPort/CatalogPort/FilesPort/SettingsPort/SchedulerPort
  adapters/    tauri/mock
  canvas/      presenter + gestures + overlays
  panels/      rail sections
schema/        唯一 wire 真源
```

### 6.4 Shader 单源策略

- **不**把 86 个 Vulkan 内核迁 WGSL；胶片/打印链继续 GLSL。
- 只对“显示侧共享数学”做单源：Layer 2、局部蒙版、输出变换、ICC LUT 采样。
- **首选 Slang**（`de98598` 已验证 2026.23.1 → SPIR-V 1.5 + WGSL，Vulkan/WebView2 257 像素 <1e-4，保留 >1 与 alpha）；**WGSL + naga 作为保底**，防止 `slangc` 在某台机器/某个 WebView2 上失败。
- `slangc` 必须固定版本并校验；当前是 opt-in 构建（`SPEKTRALAB_LAYER2_SPIKE_COMPILER`），正式集成前要决定“随包/CI 预编译/本地安装”三选一，并写进 `VERIFY-CHECKLIST`。
- Spike 只覆盖“全局曝光 + 单层 mask”的 structured buffer 绑定，不等于完整 Layer 2；正式迁移必须覆盖基础调色、曲线 LUT、色轮、暗角、4 类蒙版与软打样目标。
- 建立 Vulkan vs Chromium WebGPU 跨后端像素 parity（`max_abs_err < 1e-4`）。
- 删除 WebGL2 的第三份 Layer 2；WebGL2 回退直接显示宿主帧。

### 6.5 运行时边界

- 保留 5 个进程/运行时；不把 C++ 引擎并进 Rust。
- Node 只在 Agents 启用时启动；Rust 替 Node 作为可选 Batch 4。
- 进程隔离是抗 TDR / LibRaw 崩溃 / DirectML 崩坏的防线，不牺牲。

### 6.6 扩展模型

- 内容包：6 种 kind，Ed25519 + SHA-256，版本固定，缺包可诊断。
- 命令层：纯数据 + ports，是未来 L2 脚本 / L3 面板的 API 基础。
- 不做：完整插件运行时、第三方二进制加载、云同步。

### 6.7 非目标

- 不换 Qt/Electron/Rust 引擎。
- 不做全量 RenderGraph 重写。
- 不做全量 Slang。
- 不强制 Vulkan 1.2。
- 不做完整插件 SDK。
- 不做账号/云/遥测/自动更新。
- 不为“3 运行时”而 3 运行时。

### 6.8 F2 未完成项的对账与 Phase 3 排序

#### 6.8.1 逐项映射

| F2 WP | F2.1 落点 | 裁决 | 说明 |
|---|---|---|---|
| `WP-2C` Step 0 | 已完成（`de98598` / `b1a21f4`） | **保留为 Spike 证据** | 257 px、<1e-4、保留 >1/alpha；只证明编译器/绑定，不证明完整 Layer 2 |
| `WP-2C` Step 2 | 新 **WP-1.5**：完整 Layer 2 + 蒙版单源数学 | **拆出，优先** | 与 PV2 一起做，避免“单源一套、PV2 另一套” |
| `WP-2C` Step 3 | 新 **WP-1.6**：WebGPU 实时 Layer 2 | **后置** | 需要 WP-1.5 完整数学；120 FPS 不是当前瓶颈 |
| `WP-2C` PV2 | **WP-1.1** | **保留，P0** | 色彩主权的核心；必须在 1.5 之前/同时 |
| `WP-2C` ICC | **WP-1.3** | **保留，P0** | 与 PV2 独立，可并行 |
| `WP-2D` RenderGraph | 新 **WP-2.7**：图元数据 + FrameSink；**不拆节点体** | **收缩** | 绝对颗粒 → WP-2.5；节点重写性能≈0 |
| `WP-2E` 代理 | 已存在（live/测光 1600） | **不重做** | 文档不要再把它当新功能 |
| `WP-2E` ROI + 节点缓存 | **WP-2.5 + WP-2.2** | **保留，Spike 先行** | halation IIR 与颗粒绝对坐标是前置 |
| `WP-2F-1` Rust 替 Node | **WP-4.5** | **可选，延后** | 包体/攻击面收益，不是性能 |
| `WP-2F-2` 拆文件/arch/CSS | **WP-4.1 + WP-4.2** | **保留** | 真实维护债 |
| `WP-2F-3` modern_UI/Linux ORT/AI | **WP-4.3 + 新 WP-4.6** | **拆开** | 资产搬迁、跨平台、AI 三件事互不依赖 |
| `WP-3A` 右栏 4 标签 | **WP-3.2** | **保留，优先** | 纯 UI；3 模式可先落地 |
| `WP-3B` 锁胶片/试条/变体 | **WP-3.1 + WP-3.4** | **保留** | 先做 PhotoDocument 信封 |
| `WP-3C` 蒙版 | **WP-3.3** | **保留** | 依赖 PV2 + WP-1.5 |
| `WP-3D` HSL/色轮/曲线 | **WP-3.3** | **保留** | 与 3C 共用显示侧数学 |
| `WP-3E` 光学加光/减淡 | 新 **WP-3.6** | **保留，Tier B** | 暗房差异化；依赖打印节点/PV2 |
| `WP-3F` 图库/EXIF/Loupe/XMP | 新 **WP-3.7** | **保留，拆两半** | EXIF/Loupe/对比先做；XMP 可选 |
| `WP-3G` 缩图/格式 | 新 **WP-3.8** | **保留，做子集** | Lanczos3 + 16-bit PNG 先做 |
| `WP-3H` RCD/高光/降噪/修复 | 新 **WP-3.9** | **拆开，Tier C** | 工作量大；先高光恢复+轻降噪 |
| `WP-3I` DCP/镜头 Opcode | 新 **WP-3.10** | **拆开，Tier C** | 先双光源矩阵+Opcode；DCP 后置 |
| `WP-3J` LUT/HDR/负片反转 | 新 **WP-3.11** | **拆三件** | LUT Tier B；HDR Tier D；负片反转只 Spike |

#### 6.8.2 价值梯队

| 梯队 | 内容 | 依赖 | 建议时机 |
|---|---|---|---|
| **A（日常体验，先做）** | `3.2` 右栏 IA/Solo/L；`3.1+3.4` 变体/试片；`3.3` 蒙版/HSL/色轮 | 3.2 独立；3.1 只依赖文档信封；3.3 依赖 PV2 + 1.5 | Batch 3，可与 Batch 1 部分并行 |
| **B（工作流/画质）** | `3.7` 图库/Loupe/对比；`3.8` Lanczos3 + 16-bit PNG；`3.6` 光学加光/减淡；`3.11` LUT 包 | 3.7/3.8 独立；3.6 依赖打印节点；3.11 依赖 pack + 色彩契约 | Batch 3 后半 / Batch 5 |
| **C（RAW/色彩深度）** | `3.9` 高光恢复/轻降噪；`3.10` 双光源/镜头 Opcode；`3.9` RCD | 依赖 RenderGraph/GPU 底座 | Batch 5，等 Batch 1–2 稳定 |
| **D（投机）** | HDR/UltraHDR；物理负片反转 | 需要新输入/新工作流 | 只做 Spike，不排期 |

#### 6.8.3 为什么不按 F2 的“全部底座完成再开 Phase 3”

F2 路线图把 Phase 3 写成“RenderGraph + 单源 + PhotoDocument + 3 运行时全部完成后才能并行”。这条假设过强：

- `3A`（UI）、`3F`（图库）、`3G`（导出子集）与引擎底座无关，现在就能做。
- `3B` 只需要 PhotoDocument 信封，不需要 RenderGraph。
- `3C/3D` 只需要 PV2 + 完整 Layer 2 单源（WP-1.1/1.5），不需要 2D/2E。
- `3E` 只需要打印阶段可插入节点；可以先在现有管线里做独立 pass。
- `3H/3I` 才真正依赖图/GPU 底座；`3J` 的 LUT 只需要 pack + 明确输入空间。

因此 F2.1 的顺序是：**契约/色彩（Batch 0–1）→ 日常体验（Batch 3 的 Tier A）→ 性能/图底座（Batch 2）→ 画质/RAW（Batch 5 Tier C）**。不是“先换心再长功能”，而是“先钉契约，边用边长”。

---

## 7. 工作包

> 约定：每个 WP 都是可独立合入的小 PR；默认不改旧作品像素；默认先写红→绿测试。预计工时为“单人 + Agent”粗估，不是承诺。

### 7.0 总表

**已完成基线（F2 路线图的工作包，不在本文档重复派单）**

| WP | 内容 | 验证 | 对 F2.1 的影响 |
|---|---|---|---|
| WP-2A | Schema 生成器 + 4 段遥测 | 921 前端 / 106 Rust / CTest 83/83 / 22 parity；T1–T4 P95 见 §4.4 | 遥测可用；但 Schema 仍只覆盖 8 个参数，P0-3 保留 |
| WP-2B | Vulkan 1.2 + 1.0 fallback + push/image LUT | CTest 84/84；双档 22/22；33 MP 0 码值；整帧 −5.51% | 性能红利已兑现但有限；新增双路径维护面 |
| WP-2C Spike | Slang → SPIR-V/WGSL 编译器与绑定验证 | CTest 84/84；257 px <1e-4；保留 >1/alpha；33 MP 四路一致 | 单源策略改为 Slang 优先；正式迁移仍未开始 |

**待开工工作包**

| WP | 名称 | 批次 | 优先级 | 前置 | 预计 | 风险 |
|---|---|---|---|---|---|---|
| WP-0.1 | processVersion 端到端 | 0 | P0 | — | 1–2 天 | 低 |
| WP-0.2 | Schema SSOT 补全 | 0 | P0 | — | 3–5 天 | 中 |
| WP-0.3 | 遥测边界 + warm_up | 0 | P1 | — | 1–2 天 | 低 |
| WP-0.4 | 合规与数字校准 | 0 | P0/P2 | — | 1 天 | 低 |
| WP-1.1 | PV2 色彩空间 | 1 | P0 | 0.1 | 1–2 周 | 高 |
| WP-1.2 | 打印 headroom + 单次量化 | 1 | P0 | 1.1 | 1 周 | 高 |
| WP-1.3 | 显示 ICC + 默认交付视图 | 1 | P0 | 1.1 | 1 周 | 中 |
| WP-1.4 | 色彩黄金图 + CI | 1 | P0 | 0.1 | 3–5 天 | 中 |
| WP-1.5 | 完整 Layer 2 + 蒙版单源数学（Slang） | 1 | P0 | 1.1 | 2–3 周 | 高 |
| WP-1.6 | WebGPU 实时 Layer 2（拖拽 0 IPC） | 1 | P2 | 1.5 | 2 周 | 高 |
| WP-2.0 | 性能口径矩阵（场景/缓存/样本） | 2 | P0 | — | 1–2 天 | 低 |
| WP-2.1 | T3 传输/排队 + 残余提交流水化 | 2 | P1 | 2.0 | 1–2 周 | 中高 |
| WP-2.2 | 缓存粒度 | 2 | P1 | — | 3–5 天 | 中 |
| WP-2.3 | SHM / 零拷贝 | 2 | P1 | 2.1 | 1 周 | 中 |
| WP-2.4 | contrast_mask GPU | 2 | P1 | — | 3–5 天 | 中 |
| WP-2.5 | ROI Spike（go/no-go） | 2 | P2 | 2.2 + 颗粒绝对坐标 | 1–2 周 | 高 |
| WP-2.6 | Vulkan 1.2/1.0 双路径回归 | 2 | P1 | — | 2–3 天 | 中 |
| WP-2.7 | 图元数据 + FrameSink（不拆节点体） | 2 | P1 | 2.0 | 1 周 | 中 |
| WP-3.1 | PhotoDocument 信封 | 3 | P1 | 0.1 | 1 周 | 中高 |
| WP-3.2 | 右栏 IA + 快捷键 | 3 | P1 | — | 1 周 | 低中 |
| WP-3.3 | 蒙版/HSL/曲线 | 3 | P1 | 1.1 | 2–3 周 | 中高 |
| WP-3.4 | 试片锁 + 试条 + 批锁 | 3 | P1 | 3.1 | 1 周 | 中 |
| WP-3.5 | 裁剪手势 + 热路径 | 3 | P1 | — | 3–5 天 | 低 |
| WP-3.6 | 放大机光学加光/减淡 | 5 | P1 | 1.1 | 1 周 | 中 |
| WP-3.7 | 图库 EXIF / Loupe / 对比（XMP 可选） | 5 | P1 | — | 2 周 | 中 |
| WP-3.8 | Lanczos3 + 16-bit PNG（其他格式后置） | 5 | P1 | — | 1 周 | 中 |
| WP-3.9 | 高光恢复/轻降噪/RCD（拆分） | 5 | P2 | 2.7 | 3–4 周 | 高 |
| WP-3.10 | DNG 双光源 + 镜头 Opcode（DCP 后置） | 5 | P2 | 1.3 | 2–3 周 | 中高 |
| WP-3.11 | L1 LUT 包（HDR/负片反转另列） | 5 | P2 | 1.5 | 1–2 周 | 中高 |
| WP-4.1 | 拆上帝文件 | 4 | P2 | — | 2–3 周 | 中 |
| WP-4.2 | arch 守卫 + CSS Token | 4 | P2 | — | 1–2 周 | 低 |
| WP-4.3 | 文档拆分/归档 | 4 | P2 | — | 3–5 天 | 低 |
| WP-4.4 | GPU CI + 审计 | 4 | P1 | — | 3–5 天 | 中 |
| WP-4.5 | 可选 Rust MCP | 4 | P3 | 3.x 稳定 | 2–3 周 | 中 |
| WP-4.6 | 解耦 `modern_UI/` + Linux ORT + AI 直传 | 4 | P2 | — | 1–2 周 | 中 |

---

### WP-0.1 — processVersion 端到端

**目标**：让 `processVersion` 从“sidecar 字段”变成“渲染分流开关”，旧图零变色。

**不做什么**：不在这个 WP 里实现 PV2 的新算法；只做管道与分流。

**读写范围**：
- `desktop/HOST-PROTOCOL.md`
- `desktop/src/shared/protocol.ts`
- `desktop/src/host/client.ts`
- `desktop/src/export/recipePrep.ts`、`exporter.ts`
- `desktop/src/state/session.ts`
- `engine/host/main.cpp`
- `engine/src/pipeline/engine.cpp`
- `engine/src/core/params.hpp/.cpp`
- `schema/params.schema.json`（新增 `processVersion` 能力）
- 对应测试

**方案**：

1. 协议：`open` / `render_view` / `render_proof` / `export_frame` 增加可选 `process_version`（整数，默认 1）。
2. Host：session 保存 `process_version`；`> kMaxProcessVersion` 返回 `bad_request`；`spk::view::render` 接收并选择路径。
3. 引擎：`Params` 增加 `process_version = 1`；所有会改变像素的分支先只留 `if (v >= 2)` 的占位，PV1 走现有路径。
4. 前端：`prepareSessionForRecipe` 从 sidecar 读取 `sidecarProcessVersion`，随请求发送；导出/试片/打样同路径。
5. 测试：PV1 黄金图（固定 RAW/TIFF + 固定参数 + 关闭随机效应）在改动前后 0 差异；`process_version: 99` 报错；PV1/PV2 各一条协议往返。

**验收**：
- `python engine/tests/parity_upstream.py` 22 组 3e-5 绿。
- `python engine/tests/host_smoke.py`、`host_soft_proof.py` 绿。
- `cd desktop && npm run check` 绿；新增测试覆盖 PV1 默认、PV2 传递、未知版本拒绝。
- 文档同步：`HOST-PROTOCOL.md` 与 `protocol.ts` 同一提交。

**回滚**：字段可选，默认 1；不改旧 sidecar 写出。

---

### WP-0.2 — Schema SSOT 补全

**目标**：把 8 个已迁移参数扩到 `kFields` 全量（约 150 行），并覆盖 TS/agent 的 wire 字段，消灭同一参数多源。

**不做什么**：不改 wire 语义；不重命名参数；不动物理数值。

**读写范围**：
- `schema/params.schema.json`
- `scripts/gen-schema.mjs`
- `engine/src/core/params_schema_generated.hpp`（生成物）
- `engine/src/core/params.cpp`
- `desktop/src/shared/params.generated.ts`（生成物）
- `desktop/src/shared/params.ts`
- `desktop/agent/schema.ts`、`schema.generated.ts`
- `desktop/HOST-PROTOCOL.md`（生成段）

**方案**：

1. 给 schema 每个参数补 `type`（`string|number|boolean|enum`）、`layer`、`range`、`hostRange`、`default`、`catalog`。
2. 生成器新增：完整 `kFields` 行数组、TS wire→字段映射、agent ranges。
3. 按 `parity_schema.py` 已覆盖的字段分批迁移；每批一个 PR；每批删掉对应的手写行。
4. `agent/schema.ts` 改为消费生成物；删掉手写 `[-4,4]`。
5. CI 保留 `gen-schema --check`；新增“生成物不得出现手工范围”的 grep 守卫。

**验收**：
- `node scripts/gen-schema.mjs --check` exit 0。
- `python engine/tests/parity_schema.py` 绿。
- `grep` 不再出现已迁移字段的手写 wire 名/默认值/范围。
- `npm run check` 绿；agent schema 与 C++ 范围一致。

**风险**：一次性大 diff；按 layer/批次拆，先迁移被 parity 覆盖的字段。

---

### WP-0.3 — 遥测边界 + warm_up

**目标**：让 4 段 P95 可加、可信；启动预热。

**现象**：`view_process.cpp:262` 的 `view_ms` 是总时长，`pack` 又单独计时；`engine.cpp` 又把 `codes.view_ms` 加到 `view`，stage 之和会大于 total。`warm_up` 宿主已实现但桌面端未调用。

**方案**：
1. 明确 `engine_ms = film + print + view + pack + readback`；`view` 只表示“调色/几何/输出变换”段，不含 pack。
2. `present_ms` 只在真正上屏后记录；`stale` 不计入 P95。
3. `live-verify --suite perf` 输出 JSON/Markdown，含 P50/P95、staleDrops、峰值 VRAM/RSS。
4. 桌面端 host ready 后调用 `warm_up`（当前 film/paper 对）；失败不影响打开。

**验收**：
- 单测断言 stage 之和 ≤ total + 1 ms。
- `node desktop/scripts/live-verify.mjs --mock-web --suite perf` 产出报告。
- 冷启首帧有可复测的下降（以当前 833 ms 为基线）。

---

### WP-0.4 — 合规与数字校准

**目标**：P0 合规缺口 + 文档数字回填。

**方案**：
1. `license/third-party/SOURCE-OFFER.md`：libheif/libde265/lcms2/Lensfun 的源码地址、版本、构建步骤、获取方式。
2. README/安装页补“安装信息”一句。
3. SD1.5 pack UI 加 OpenRAIL 限制提示；`packs/index.json` 明确“独立分发、非组合作品”。
4. 回填：CTest 84、E2E 29/69、安装包 61.11 MiB、node 86.8 MiB、门禁 12、MCP 3.5.0。
5. `docs/README.md` 门禁数 7→12；`PACKS.md` 5→6 种。

**验收**：文件存在；`check-hygiene` 绿；`grep` 不再出现旧数字。

---

### WP-1.1 — PV2 色彩空间

**目标**：Layer 2 + 局部调整在线性 ProPhoto float32、无上限执行。

**不做什么**：不在这个 WP 做显示 ICC（WP-1.3）；不做 DCP（后续）。

**读写范围**：
- `engine/src/shaders/vulkan/spk_view_grade_body.glsl`
- `engine/src/shaders/vulkan/spk_view_local_adjust.comp`
- `engine/src/pipeline/view_process.cpp`
- `engine/src/pipeline/engine.cpp`
- `engine/host/local_adjust.cpp`
- `engine/src/core/params.*`
- 对应测试

**方案**：
1. 打印结果保留线性 ProPhoto float32（或从编码 ProPhoto 无损解码回线性），不在打印出口 clamp。
2. Layer 2 与 local 统一在线性 ProPhoto；亮度用 ProPhoto Y 行（0.288/0.7119/0.00009）。
3. 去掉 `clamp(...,0,1)`；允许 >1.0 与负值。
4. GPU/CPU 只保留一套数学；CPU 仅测试参考。
5. `processVersion >= 2` 启用；PV1 走旧路径。

**验收**：
- PV1 0 差异。
- PV2 下 sRGB/P3/ProPhoto 三目标只差色域，不差影调。
- GPU/CPU ≤1 码值。
- 真人肤色 A/B 由维护者目视确认（按 AGENTS.md §7）。
- `parity_upstream.py` 3e-5 绿。

**风险**：高。先做 1 MP 夹具，再做全尺寸；每步保留 PV1 回退。

---

### WP-1.2 — 打印 headroom + 单次量化

**目标**：高光在最终 pack 前不丢；每个目标空间只压一次。

**方案**：
1. `spk_to_rgba16` 改为 float/fp16 打印通道；不再在打印出口 clamp。
2. 删除 Layer 2 出口与 pack 前的额外 clamp；只保留最终 pack 的量化。
3. 去掉两段 CAM16 串联；打印→ProPhoto 的压缩与输出目标的压缩合并为一次。
4. `proof_stats.clipped_fraction` 与实际 TIFF 直方图对齐。

**验收**：
- 逆光高光样张：提高 `enlarger.print_exposure` 后，16-bit TIFF 的截断像素数不随曝光线性增长。
- `proof_stats` 与 TIFF 直方图一致。
- 22 组 parity 绿。

---

### WP-1.3 — 显示 ICC + 默认交付视图

**目标**：广色域屏上肤色可信；默认画布是交付视图。

**方案**：
1. Rust 读取 Windows WCS / Linux colord 当前显示器 ICC；生成 33³ RGB16F LUT。
2. WebGPU 末段采样 LUT；跨屏移动自动刷新；可关闭。
3. 默认画布走“交付视图”（目标色域 + CAM16）；保留“胶片外观”切换。
4. 软打样不再强制 rgba8；有 rgba16 就用 rgba16。
5. 无标签输入：UI 显式展示解释来源；默认策略写进设置。

**验收**：
- 已知测试 ICC 替换后，输出按 LUT 精确响应；跨屏重算。
- 开/关软打样不改位深（或明确显示位深）。
- 真机肤色 A/B。

---

### WP-1.4 — 色彩黄金图 + CI

**目标**：把“色彩契约”变成可回归的测试资产。

**方案**：
1. 固定 RAW + 固定 TIFF（带/不带 ICC）+ 固定参数 + 固定 seed。
2. 覆盖：中灰、高饱和红/蓝、肤色、逆光高光、暗部。
3. 每个 processVersion 一份期望图；PV1 0 差异；PV2 允许的差异写清楚。
4. CI 在 Linux lavapipe 跑；Windows 真机另跑。

**验收**：新增测试在旧代码上红、新代码绿；报告含最大误差与码值差。

---

### WP-1.5 — 完整 Layer 2 + 蒙版单源数学（Slang）

**目标**：把现有 `spk_view_grade` / `spk_view_local_adjust` 的完整数学写成一份 Slang，编译出 Vulkan SPIR-V 与 WebGPU WGSL；这是 WP-2C Step 2 的正式实现。

**不做什么**：不迁 86 个胶片/打印内核；不做 WebGPU 实时拖拽（WP-1.6）；不改 PV1 路径。

**读写范围**：`engine/src/shaders/shared/*.slang`、`engine/src/pipeline/view_process.cpp`、`engine/host/local_adjust.cpp`、`desktop/src/canvas/{webgpuRenderer,glRenderer}.ts`、对应测试。

**方案**：
1. 以现有 host 数学为唯一参考，拆成 `grade.slang` / `masks.slang` / `output.slang` 模块。
2. 覆盖基础调色、曲线 LUT、色轮、暗角、4 类蒙版（线性/径向/主体/画笔）。
3. 同一份源码生成 SPIR-V 与 WGSL；CPU 只保留测试参考。
4. 用 `processVersion >= 2` 开关；PV1 走旧 GLSL/CPU 路径。
5. 先 1 MP 夹具，再 33 MP 真机；每步与旧 host 逐像素对照。

**验收**：
- 全局调色 + 4 类蒙版 + sRGB/P3 软打样，Vulkan vs WebGPU `max_abs_err < 1e-4`。
- PV1 夹具 0 差异；33 MP 四路输出一致。
- 现有 `host_layer2_legacy.py` 基线对拍通过。

**风险**：高。Spike 只覆盖“曝光 + 单层 mask”；完整数学的工作量是 Spike 的 10 倍以上。

---

### WP-1.6 — WebGPU 实时 Layer 2（拖拽 0 IPC）

**目标**：拖拽期间前端 WebGPU 直接跑 WP-1.5 的 WGSL，0 次 IPC、0 次像素回读；抬笔/导出同步宿主。

**前置**：WP-1.5。

**方案**：
1. 宿主在 Layer 1 完成后上传 `view_print`（16-bit/线性 ProPhoto）与当前蒙版贴图；只在蒙版变化时增量传。
2. 拖拽只更新 uniform buffer；抬笔把参数同步宿主，全尺寸导出跑同一份 Slang 的 SPIR-V。
3. WebGL2 回退直接显示宿主帧，不再维护第三份 GLSL Layer 2。
4. 明确显存预算：全尺寸 `view_print` + 蒙版可能超过 8 GB 卡；先只支持 fit/live 尺寸。

**验收**：
- 45 MP 连续拖动 3 秒：拖动期间宿主 IPC = 0、`staleDrops = 0`；T1+T4 P95 目标 <16.7 ms（按 WP-2.0 口径复测）。
- 抬笔后全尺寸导出与拖拽预览在同一参数下码值差 ≤1。
- WebGL2 回退不崩、不做第二套数学。

**风险**：高。显存、蒙版上传、目标软打样/ICC 都要在 WebGPU 里闭环；不建议在 WP-1.5 前开工。

---

### WP-2.0 — 性能口径矩阵

**目标**：让 T1–T4 在不同提交、不同人、不同机器上可比较；解决 WP-2A T2 7.05 ms 与 WP-2B T2 180.27 ms 的 25 倍口径冲突。

**方案**：
1. 固定六类场景：A 只改 Layer 2 曝光；B 改胶片；C 改相纸；D 换 LUT/ICC；E 缩放/平移；F 打开/切图。
2. 每类固定：RAW 样张、33 MP 与 102 MP 两档、桌面包、宿主、Vulkan API（1.0/1.2）、缓存冷/热、样本数、A/B/A/B 顺序。
3. 报告字段：T1–T4、film/print/view/pack/readback、缓存命中、staleDrops、峰值 VRAM/RSS、`vulkan_api_version`。
4. 同一场景两次独立运行，P95 差异 >5% 视为不可比，必须查后台负载/驱动（Trap 17）。

**验收**：同一场景两次运行 P95 差异 ≤5%；WP-2A/2B 的 T2 差异有明确解释；报告写入 `docs/` 或 `live-verify` 输出。

---

### WP-2.1 — T3 传输/排队 + 残余提交流水化

**前置**：WP-2.0。WP-2B 已完成 timeline/staging，本 WP **不重复**做 1.2 协商或 push constants。

**目标**：把 T3 P95 从约 130 ms 降到 60–80 ms；只处理剩余提交气泡。

**方案**：
1. 拆分 T3：帧租约等待、`spkframe://` fetch、JS ArrayBuffer 拷贝、`writeTexture` 排队、宿主输出队列。
2. 能用零拷贝/租约直供的地方去掉中间 `Vec`/`ArrayBuffer` 拷贝；不能去掉的地方记录占比。
3. 把 `kBatchMaxPixelWork` 的固定像素预算改成“按帧字节/实测提交耗时”切批；保留 `SPK_NODE` 边界语义。
4. 记录每次 submit 的耗时、批大小、队列深度。

**验收**：
- `spk_batch_boundary_parity` 逐字节一致。
- T3 P95 下降 ≥30%；整帧 P95 下降 ≥20%；staleDrops 不增加。
- 1.0/1.2 双档都通过。

---

### WP-2.2 — 缓存粒度

**目标**：改非像素参数不丢打印缓存。

**方案**：
1. 扩展 `is_live`：print-only 字段（如放大机滤镜、相纸表面）不重建胶片。
2. 非像素 delta（如 UI 视图、导出设置）不丢 `view_print`。
3. 单测断言 `striped` delta 不失效缓存；`shoot` delta 仍丢 negative。

**验收**：滑块序列的 reprint 次数下降；像素一致。

---

### WP-2.3 — SHM / 零拷贝

**目标**：>37 MP 缩放不回退 stdout。

**方案**：
1. 144→512 MiB 槽，或分块传输 + 前端拼接。
2. Rust 租约零拷贝直供 `spkframe://`；避免中间 `Vec`。
3. 记录 SHM 命中率与回退次数。

**验收**：102 MP 100% 缩放无 stdout 回退；T3 P95 下降；无内存泄漏。

---

### WP-2.4 — contrast_mask GPU

**目标**：去掉路中间 GPU→CPU→GPU。

**方案**：系数网格搬 Vulkan；保留现有算法与边缘处理；默认关的路径不变。

**验收**：节点计时下降；parity 绿；开关前后像素一致。

---

### WP-2.5 — ROI Spike（go/no-go）

**目标**：判断视口 ROI 是否值得进主线。

**前置**：颗粒绝对坐标（`grain_layers.comp` 用 `(abs_x, abs_y)`）；IIR halo 方案。

**方案**：
1. 选 5 个 100% 视口（四角 + 中心），对比“整图渲染后裁切”与“ROI 直算”。
2. 记录误差、接缝、峰值 VRAM、P95。
3. 若误差无法达到可接受阈值，或收益 < 30%，**停止**，只保留代理 + 缓存。

**验收**：报告 + 明确 go/no-go；go 才进 WP-3。

---

### WP-2.6 — Vulkan 1.2 / 1.0 双路径回归

**目标**：WP-2B 引入第二条执行路径后，防止“只测 1.2、1.0 静默坏掉”或“1.2 实际没启用”。

**方案**：
1. `host_vulkan_profiles.py` 在 1.0 与 1.2 两档各跑一次，含光学链、Minilab、多块传输。
2. `SPEKTRAFILM_VULKAN_API=1.2` 时必须失败而不是静默回退；`=1.0` 时必须走 legacy。
3. 性能报告必须带 `capabilities.backend.vulkan_api_version`；没有该字段的样本直接判无效。
4. 生成式 push shader 的布局表加 diff 守卫：新增/修改 shader 必须同时更新 `VulkanPushBindings.cmake`，否则 CMake 配置失败。

**验收**：两档 22/22、CTest 全绿；报告版本字段正确；无静默 fallback。

---

### WP-2.7 — 图元数据 + FrameSink（不拆节点体）

**目标**：从 `WP-2D` 里只取“可声明、可缓存、可换出口”的部分；不做 8k 行节点重写。

**不做什么**：不把 `pipeline.cpp`/`engine.cpp` 拆成 `<800` 行；不引入虚节点树；不改现有执行顺序。

**方案**：
1. 新增 `engine/src/graph/`：`NodeDesc { name, scope, halo_px, cache_key, execute }`，`execute` 直接调用现有函数。
2. 先给最昂贵的阶段加描述：raw/lens/retouch/film/halation/DIR/grain/print/scan/L2/output。
3. 抽出 `FrameSink`：`ShmFrameSink` 与 `ExportFrameSink`；保持现有 SHM/导出行为不变。
4. 节点计时与缓存键先只读上报，不改变调度；`roi_mode=false`。
5. 颗粒绝对坐标另见 WP-2.5（ROI 前置）。

**验收**：
- 22 组 parity 3e-5；33 MP 输出逐字节一致；性能不回归（±2%）。
- 节点计时与现有 `SPEKTRAFILM_NODE_TIMINGS` 对齐；FrameSink 切换不改变像素。
- `pipeline.cpp`/`engine.cpp` 行数不强制下降；WP-2D 的“<800 行”目标明确推迟。

**风险**：中。图元数据如果侵入执行顺序，会重演“重写导致 parity 全错”；必须保持 `execute` 是薄包装。

---

### WP-3.1 — PhotoDocument 信封

**目标**：一图多配方，不复制原图。

**方案**：
1. 定义 `PhotoDocument { schemaVersion, processVersion, variants[], snapshots[] }`。
2. 现有 sidecar 读取时折叠为 `variants[0]`；写出时保留旧字段兼容。
3. 迁移 `schemaVersion`；未知字段保留。
4. UI 只做“创建/切换/重命名 variant”最小集；快照先只读。

**验收**：旧 sidecar 打开不变；一 RAW 两 variant 零复制；往返测试；删 variant 不删原图。

---

### WP-3.2 — 右栏 IA + 快捷键

**目标**：按暗房流程组织参数，减少“两个世界”的割裂。

**方案**：
1. 3 模式（底片/冲印、成片调色、蒙版/画幅）或 4 标签；Solo Mode；`Alt+1/2/3`。
2. 直方图无数据时骨架，不 `return null`。
3. 补 `Tab/F/M/D/G`；`,`/`.` 改为上一张/下一张或保留并写清。
4. “最近改动跳转”。

**验收**：E2E 覆盖新键位；切换不丢焦点；100/150/200% 缩放键盘可用。

---

### WP-3.3 — 蒙版/HSL/曲线

**目标**：人像最常用的选择性调整。

**方案**：
1. 线性渐变手柄；`O` 蒙版叠加；布尔交并差；亮度/颜色范围蒙版。
2. 8 通道 HSL；三向色轮；参数化曲线 + TAT 吸管。
3. 全部写入单源显示 shader（与 WP-1.1 共用数学）。
4. 高频拖动 0 store 更新。

**验收**：Vulkan vs WebGPU parity < 1e-4；蒙版边缘无 banding；E2E。

---

### WP-3.4 — 试片锁 + 试条 + 批锁

**目标**：把试片台变成真正的“暗房比较台”。

**方案**：
1. 锁胶片比相纸；锁材料比印放曝光试条；同步局部放大。
2. 试片快照在参数变化时刷新；受批量导出锁约束。
3. 命名版本/快照接入 WP-3.1。

**验收**：单步撤销精确恢复；不串图；批量导出期间不切帧。

---

### WP-3.5 — 裁剪手势 + 热路径

**目标**：裁剪拖动不写全局 store。

**方案**：draft 几何 + `pointerup` 提交；`wheel` 缓存 `getBoundingClientRect()`；Canvas 选择器瘦身。

**验收**：高频移动 0 store 更新；60 fps；E2E。

---

### WP-3.6 — 放大机光学加光/减淡

**目标**：把 `WP-3E` 做成真正的“暗房加光/减淡”，不是后期局部曝光。

**方案**：
1. 在相纸曝光前插入 `OpticalDodgeBurnNode`，复用现有局部蒙版形状。
2. 对相纸曝光量做空间调制，让高光沿 H&D 肩部滚落，而不是在成片上乘增益。
3. 与现有“局部曝光”做 A/B；同一逆光人像、换两款相纸、撤销/重开。

**验收**：维护者目视 A/B 通过；换纸反应不同；单步撤销精确；PV1 0 差异。

---

### WP-3.7 — 图库 EXIF / Loupe / 对比（XMP 可选）

**目标**：把 `WP-3F` 拆成“浏览/比较”与“XMP”两半，先做前者。

**方案**：
1. SQLite v3 索引相机/镜头/焦段/光圈/快门/ISO/格式/胶卷；v2→v3 无损迁移。
2. 内嵌预览 Loupe（`E`）、并排对比（`C`）、筛选（`N`）、参考视图；`Shift` 连选。
3. 首屏按需懒加载；默认不写原图目录。
4. XMP 只做用户显式导入/导出，后置。

**验收**：5,000+ 条目镜头+ISO 过滤 <50 ms；默认浏览零新增文件；迁移测试。

---

### WP-3.8 — Lanczos3 + 16-bit PNG（其他格式后置）

**目标**：先解决 4× 缩图混叠与 16-bit 导出，不一次上 5 种格式。

**方案**：
1. 预览用 Mitchell-Netravali；导出用 Lanczos3；前端 Mipmap 链消除颗粒闪烁。
2. 先加 16-bit PNG；WebP/AVIF/JXL/EXR 按实际需求后置。
3. 所有新格式过魔数/位深/ICC/EXIF/像素回读。

**验收**：4× 缩小颗粒合成图混叠显著下降；16-bit PNG 往返一致；Q96–100 JPEG 门禁不破。

---

### WP-3.9 — 高光恢复 / 轻降噪 / RCD（拆分）

**目标**：把 `WP-3H` 拆开，先做对人像最可见的两项。

**方案**：
1. 先做 GPU 高光恢复（Guided-Laplacian 或等价）+ 轻量色度降噪/去紫边。
2. 先用 LibRaw 现有 demosaic 选项（DCB/VNG）验证“更好的去马赛克”收益，再决定是否写 GPU RCD。
3. 传统修复画笔另立小项，不和大 AI 混在一起。

**验收**：真实高感/过曝/逆光紫边难片 A/B；PV1 0 差异；节点计时可归因。

---

### WP-3.10 — DNG 双光源 + 镜头 Opcode（DCP 后置）

**目标**：先解决“同一相机日光/暖光偏色”和“无反镜头不认识”，不一次做完整 DCP。

**方案**：
1. 读取 DNG `ColorMatrix1/2` 双光源，做插值白平衡。
2. 解析 RAW 内嵌畸变/暗角 Opcode；镜头面板加独立开关。
3. 实拍 A7 IV 日光/暖光色卡，记录 ΔE00 中位数/P95；DCP HueSatMap/LookTable 后置。

**验收**：色卡 ΔE00 收敛；原 `unsupported` 镜头自动/手动生效；PV1 0 差异。

---

### WP-3.11 — L1 LUT 包（HDR/负片反转另列）

**目标**：把 `WP-3J` 拆成“可交付的 LUT 包”与两个研究项。

**方案**：
1. 消费已验签 `.cube` 包；明确输入/输出空间与插入点（印放后、L2 前或后必须写死）。
2. 强度 0–100%；预览/软打样/导出/重开同源。
3. HDR/UltraHDR 只做评估；物理负片反转只做 Spike，不排期。

**验收**：同一 LUT 在四个表面一致；输入空间错误时拒绝；包缺失可诊断。

---

### WP-4.1 — 拆上帝文件

**目标**：按生命周期拆，不按行切。

**方案**：
1. `session.ts` → `hostLifecycle` / `sidecarPersistence` / `pairController` / `libraryBridge`。
2. `main.cpp` → `HostContext` + `rpc_router` + `handlers/*`。
3. `packs.rs` → `pack_validate` / `pack_install` / `pack_registry`。
4. 每步行为不变；测试保护。

**验收**：行数下降但 API 不变；全量测试绿。

---

### WP-4.2 — arch 守卫 + CSS Token

**目标**：让“分层 clean”是真的。

**方案**：
1. `arch-check` 增加 `src/host` 规则；冻结新增直连。
2. 7 处 UI 直连改走 ports。
3. 172 处硬编码色值收敛到 156 个 token；`library.css` 命名对齐。
4. 统一间距/字号阶梯。

**验收**：`arch-check --strict` 0 违规；视觉回归；新代码不能新增直连。

---

### WP-4.3 — 文档拆分/归档

**目标**：新 Agent 不再被 macOS 文档误导。

**方案**：
1. `ARCHITECTURE.md` 拆 `PHYSICS.md`（§1–3）+ `DESKTOP.md`（§7.7 + 桌面架构）。
2. 归档 §0/§5/§6/§7/§9 的 macOS 内容。
3. 废弃 `build.yml`；`CONTRACT-frontend-backend.md` 并入 `HOST-PROTOCOL.md`。
4. `docs/README.md` 更新入口。

**验收**：链接无死链；`AGENTS.md` 指向新文档；新 Agent 只读 3 份文档能理解架构。

---

### WP-4.4 — GPU CI + 审计

**目标**：让“发布物”真的在 GPU 上跑过。

**方案**：
1. Windows runner 安装 Vulkan loader + Mesa ICD；把 `spk_vulkan_*` 放回。
2. 新增 MinGW 静态 host smoke（`build-windows.ps1 -HostBuild` + `host_hello.py`）。
3. `cargo audit` + `npm audit --omit=dev`（存量 allowlist）；dependabot。
4. CodeQL 增加 `cpp` 与 `rust`。
5. `rust-toolchain.toml` 钉 1.92；`tauri build --locked`；`SOURCE_DATE_EPOCH`。

**验收**：GPU job 真跑；审计无新增高危；构建可复现性提升。

---

### WP-4.5 — 可选 Rust MCP

**目标**：如果安装包体积是产品目标，移除 Node。

**方案**：Rust 实现 14 个 CLI/MCP 工具；复用 `host.rs/files.rs/packs.rs/workspace.rs`；`agent/smoke.py` 全绿；`package.mjs` 移除 node.exe。

**验收**：安装包 ≤40 MiB；MCP `serverInfo.version` 正确；smoke 全绿。

**不做的条件**：如果色彩/UX 仍在推进，或安装包体积不是用户痛点，**延后**。

---

### WP-4.6 — 解耦 `modern_UI/` + Linux ORT + AI 直传

**目标**：把 `WP-2F-3` 拆成三件互不依赖的清理，避免一个 PR 动资产、跨平台和 AI。

**方案**：
1. 把 6 个脚本依赖的共享资产迁到顶层 `assets/`；i18n 收口为 JSON；解除 `modern_UI/` 硬耦合，清理 `windows_UI/`。
2. `engine/host/ai/ort_session.cpp` 补 Linux `dlopen("libonnxruntime.so")`。
3. `inpaint_worker_main.cpp` 改内存直调 `stable-diffusion.cpp` + `ggml-vulkan`，去掉 `%TEMP%` PNG。

**验收**：不依赖 `modern_UI/` 能构建；Linux ORT 可加载；AI 不再落临时 PNG；全量测试绿。

---

## 8. 依赖 DAG 与批次

### 8.1 DAG

```mermaid
flowchart TD
  WP01[WP-0.1 processVersion]
  WP02[WP-0.2 Schema SSOT]
  WP03[WP-0.3 遥测+warm_up]
  WP04[WP-0.4 合规/数字]
  WP11[WP-1.1 PV2 色彩空间]
  WP12[WP-1.2 headroom/单次量化]
  WP13[WP-1.3 ICC/交付视图]
  WP14[WP-1.4 黄金图]
  WP15[WP-1.5 完整 L2 单源]
  WP16[WP-1.6 WebGPU 实时 L2]
  WP20[WP-2.0 性能口径]
  WP21[WP-2.1 T3 传输/排队]
  WP22[WP-2.2 缓存粒度]
  WP23[WP-2.3 SHM]
  WP24[WP-2.4 contrast_mask]
  WP25[WP-2.5 ROI Spike]
  WP26[WP-2.6 Vulkan 双路径]
  WP27[WP-2.7 图元数据/FrameSink]
  WP31[WP-3.1 文档信封]
  WP32[WP-3.2 右栏 IA]
  WP33[WP-3.3 蒙版/HSL]
  WP34[WP-3.4 试片]
  WP35[WP-3.5 裁剪手势]
  WP36[WP-3.6 光学加光]
  WP37[WP-3.7 图库]
  WP38[WP-3.8 缩图/格式]
  WP39[WP-3.9 高光/降噪/RCD]
  WP310[WP-3.10 DCP/镜头]
  WP311[WP-3.11 LUT]
  WP41[WP-4.1 拆文件]
  WP42[WP-4.2 守卫/CSS]
  WP43[WP-4.3 文档]
  WP44[WP-4.4 CI/审计]
  WP45[WP-4.5 Rust MCP]
  WP46[WP-4.6 modern_UI/ORT/AI]

  WP01 --> WP11
  WP01 --> WP14
  WP11 --> WP12
  WP11 --> WP13
  WP11 --> WP15
  WP15 --> WP16
  WP15 --> WP33
  WP15 --> WP311
  WP11 --> WP36
  WP13 --> WP310
  WP01 --> WP31
  WP31 --> WP34
  WP20 --> WP21
  WP20 --> WP22
  WP20 --> WP27
  WP22 --> WP25
  WP21 --> WP23
  WP27 --> WP39
```

### 8.2 批次

| 批次 | 内容 | 预计 | 风险 | 退出条件 |
|---|---|---|---|---|
| **0** | 0.1 / 0.2 / 0.3 / 0.4 | 5–7 天 | 低 | PV1 0 差异；schema `--check`；数字回填 |
| **1** | 1.1 / 1.2 / 1.3 / 1.4 / 1.5 | 3–4 周 | 高 | 色彩契约测试绿；真机肤色 A/B；L2 单源 parity |
| **2** | 2.0 / 2.1 / 2.2 / 2.3 / 2.4 / 2.5 / 2.6 / 2.7 | 2–3 周 | 中高 | 口径可比；T3 P95 −30%；双档绿；ROI go/no-go |
| **3** | 3.1 / 3.2 / 3.3 / 3.4 / 3.5 | 3–4 周 | 中 | 交互 E2E；文档信封往返 |
| **4** | 4.1 / 4.2 / 4.3 / 4.4 / 4.5 / 4.6 | 持续 | 中 | arch 0 违规；GPU CI；可选包体 |
| **5** | 3.6 / 3.7 / 3.8 / 3.9 / 3.10 / 3.11 | 4–6 周 | 中高 | Tier A 稳定后；每项独立验收 |

> **并行建议**：`3.2`（右栏 IA）、`3.7`（图库）、`3.8`（缩图/导出）不依赖 Batch 1/2，可以在 Batch 0 之后与色彩/性能并行；`3.1` 只依赖文档信封；`3.3/3.6/3.11` 等 Batch 1 完成后启动；`3.9/3.10` 等 Batch 2 稳定后再做。

### 8.3 停止条件（Stop conditions）

- 如果 WP-1.1 在 1 MP 夹具上无法保持 PV1 0 差异 → 停止，先修测试/分流，不推进全尺寸。
- 如果 WP-1.5 的完整 Layer 2 无法在 1 MP 夹具上达到 Vulkan/WebGPU <1e-4 → 停止，不启动 WP-1.6。
- 如果 WP-2.5 的 ROI 误差无法达到可接受阈值，或收益 <30% → 停止，保留代理 + 缓存。
- 如果 WP-3.1 的迁移导致旧 sidecar 任意丢失 → 停止，回滚，先做往返测试。
- 如果 WP-4.5 的安装包收益 <15 MiB 或工作量 >3 周 → 停止，保留 Node。
- 如果 WP-3.9 用 LibRaw 现有 demosaic 选项已达到目标 → 停止，不写 GPU RCD。
- 如果 WP-3.11 的 LUT 输入/输出空间无法写死 → 停止，不接用户 LUT。

---

## 9. 验收与度量

### 9.1 总验收表

| 维度 | 指标 | 方法 |
|---|---|---|
| 色彩 | PV1 0 差异；PV2 跨目标只差色域；GPU/CPU ≤1 码值 | 黄金图 + `host_soft_proof.py` + 真机 |
| 性能 | 4 段口径可比；T3 P95 从约 130 ms 降到 60–80 ms；L2 拖动 T1+T4 <16.7 ms；film 拖动 P95 ≤100 ms；整帧 P95 −20%；102 MP full 以 628–757 ms 为基线目标 −20%；100% 缩放无 stdout 回退 | `live-verify --suite perf` + A/B/A/B |
| 文档 | sidecar 往返；PV1/PV2 分流；variants 零复制；缺包可诊断 | 单测 + 隔离目录恢复 |
| 交互 | 拖动 0 store 更新；裁剪抬笔提交；新键位 E2E | Vitest + Playwright |
| 单源 | 完整 Layer 2 + 4 类蒙版 Vulkan/WebGPU <1e-4；PV1 0 差异 | WP-1.4 黄金图 + WP-1.5 对拍 |
| 创作 | 线性手柄/布尔/范围蒙版；HSL 零输入 bit-exact；变体/试片单步撤销 | E2E + 像素对照 |
| 图库/导出 | 5,000 条过滤 <50 ms；16-bit PNG 往返；原图目录零新增 | `cargo test` + 文件检查 |
| 工程 | `gen-schema --check`、`arch-check --strict`、CTest 84、Vitest 921、29 E2E 全绿 | `npm run check` + `ctest` |
| 合规 | LGPL 源码要约；SD 许可提示；C++/Rust 扫描 | 文件检查 + CI |

### 9.2 色彩验收协议

1. 固定输入：1 MP 合成灰阶 + 高饱和红/蓝 + 肤色块 + 逆光高光。
2. 固定参数：无胶片 / 默认胶片 / 相纸 A/B。
3. 关闭随机：`debug.deactivate_stochastic_effects = true`。
4. 输出：PV1 与 PV2 各一份 16-bit TIFF + 8-bit PNG。
5. 比较：逐通道码值、最大绝对误差、CIEDE2000；PV1 必须 0；PV2 记录允许差异。
6. 真机：同一显示器 ICC 下 A/B；换 ICC 再跑一次。

### 9.3 性能验收协议

- 同一次会话 A/B/A/B 交错；记录 GPU 型号、驱动、后台负载（Trap 17）。
- 记录：T1 schedule、T2 engine（film/print/view/pack/readback）、T3 transport、T4 present、staleDrops、峰值 VRAM/RSS。
- 固定 WP-2.0 的六类场景（只改 Layer 2 / 改胶片 / 改相纸 / 换 LUT/ICC / 缩放平移 / 打开切图）与缓存冷热；报告必须带 `vulkan_api_version`。
- 至少 3 轮，报 P50/P95；不以单次最好值验收。
- 102 MP 与 45 MP 各一组；8 GB 显存档单独一组。

### 9.4 文档验收协议

- 旧 sidecar（v1/v2/v3）逐份打开、保存、重开，字段无损。
- 未来版本 sidecar 只读；显式副本降级；原始字节不变。
- 一 RAW 两 variants：原图目录零新增文件；切换/删除不丢原图。
- 缺 pack/model：保留配方，提示依赖，可恢复。

### 9.5 必跑命令

```powershell
node scripts/gen-schema.mjs --check
node scripts/check-versions.mjs
node scripts/check-hygiene.mjs
cd desktop; npm run check
cd desktop/src-tauri; cargo test --locked --lib
ctest --test-dir build/windows --output-on-failure
python engine/tests/parity_upstream.py
python engine/tests/host_soft_proof.py
python engine/tests/host_vk_cache.py
python engine/tests/host_vulkan_profiles.py --host <host> --resources <engine> --raw <RAW>
python engine/tests/host_layer2_legacy.py --baseline-host <old-host> --baseline-resources <old-engine> --host <new-host> --resources <new-engine> --photo <RAW>
node desktop/scripts/live-verify.mjs --mock-web --suite smoke,film,masks,perf
node desktop/scripts/live-verify.mjs --suite layer2-spike --exe <app.exe> --layer2-spike-host <host.exe> --layer2-spike-dir <build/layer2-spike>
```

> 注：`parity_upstream.py` 需要上游 Python 参考环境；CI 的跑法与本地不同，按 `docs/VERIFY-CHECKLIST.md`。

---

## 10. 多 Agent 评审指引

### 10.1 角色分工

| 角色 | 重点 | 必须回答 |
|---|---|---|
| 架构评审 | 五平面/五契约是否自洽；F2.1 是否真的减少未来重写；Phase 3 排序 | §10.2 Q1/Q2/Q8/Q11 |
| 色彩评审 | PV2 顺序、clamp、CAM16、ICC、PV1 分流 | Q3/Q4 |
| 性能评审 | 瓶颈归因、WP-2.x 的 ROI、ROI Spike 的 go/no-go | Q5/Q6 |
| UX 评审 | 右栏 IA、快捷键、试片、视觉系统 | Q7 |
| 工程评审 | Schema、CI、合规、包体、文档 | Q9/Q10/Q11 |

### 10.2 必答问题

> 本轮增量请额外判断：WP-2B 的 5.51% 是否值得长期保留 1.0/1.2 双路径；WP-2C Spike 的 257 像素是否足以支撑正式迁移；WP-2A 与 WP-2B 的 T2 口径冲突应如何裁决；§1.5/§6.8 的 Phase 3 排序是否成立。

1. **F2.1 是否比 F2 更能避免 3–5 年后的重写？** 如果不是，指出哪一条契约不够硬。
2. **五平面是否过度分层？** 对单人项目，是否可以把文档面/配方面合并？
3. **PV2 的边界是否正确？** 把 Layer 2 + local 放线性 ProPhoto 是否足够，还是必须连打印链也 float 化？
4. **一次 CAM16 是否可行？** 打印→ProPhoto 与输出目标两次压缩合并，会不会破坏现有色彩外观/parity？
5. **WP-2.0/2.1/2.2/2.3/2.4/2.7 的收益排序是否正确？** T3 约 130 ms 是否是首要目标？有没有更便宜、收益更大的性能项被漏掉？
6. **ROI Spike 是否值得做？** 在 halation IIR 无限支撑下，什么证据应该让我们放弃？
7. **右栏 3 模式 vs 4 标签，哪个更符合“暗房流程”？** 是否应该保留 LR 式单栏 + Solo？
8. **PhotoDocument 信封是否现在就该做？** 还是等 variants 需求明确后再加？
9. **Schema SSOT 全量迁移的最大风险是什么？** 如何分批最安全？
10. **哪些 P1/P2 可以直接不做？** 用“日常使用影响/维护成本/未来重写风险”三维排序。
11. **F2 路线图的 Phase 3 是否应该继续“等底座全部完成”？** 如果 3A/3F/3G 可以现在并行，为什么还要等 WP-2D/2E/2F？哪些 Phase 3 项必须等、哪些是伪依赖？

### 10.3 评审输出格式

```markdown
## Verdict
- 总体：approve / approve-with-changes / reject
- 一句话理由：

## Findings
| id | severity | section | problem | required fix |
|---|---|---|---|---|
| F1 | blocker/high/medium/low | §x | ... | ... |

## Answers
1. ...
2. ...

## Unverified claims
- ...

## Suggested order changes
- ...
```

### 10.4 如何证伪本文档

- 对每条 P0/P1，先找反例：代码里是否已有未读到的实现？测试是否已覆盖？日志是否已证明？
- 对每个性能数字，先确认它是不是同一硬件、同一提交、同一设置；不是就标 `unverified`。
- 对每个“最小修复”，估算它是否真的比“什么都不做”更便宜；如果更贵，建议降级。

---

## 11. 附录

### A. 证据索引

| 结论 | 证据 | 等级 |
|---|---|---|
| 打印出口 clamp | `engine/src/shaders/vulkan/spk_to_rgba16.comp:21-23` | A |
| L2 clamp | `engine/src/shaders/vulkan/spk_view_grade_body.glsl:78` | A |
| pack clamp | `engine/src/shaders/vulkan/spk_view_pack.comp:18` | A |
| local clamp | `engine/src/shaders/vulkan/spk_view_local_adjust.comp:52` | A |
| local 在目标变换后 | `engine/src/pipeline/view_process.cpp:177,195-233` | A |
| 两段 CAM16 | `engine/src/pipeline/pipeline.cpp:4191-4198`；`view_process.cpp` | B |
| 软打样 rgba8 | `engine/host/main.cpp:2547`；`desktop/src/state/session.ts:617,726` | A |
| processVersion 未消费 | `desktop/src/shared/sidecar.ts:21,64,106-109`；全仓 grep 无 `process_version` | A |
| Schema 8/150 | `schema/params.schema.json`；`engine/src/core/params.cpp:48-1254` | A |
| 范围不一致 | C++ `-8..8` vs agent `-4..4` | A/B |
| 8 个 is_live | `engine/src/core/params.cpp:34-42` | A |
| 缓存失效 | `engine/src/pipeline/engine.cpp:3044-3060` | A |
| SHM 144 MiB | `desktop/src-tauri/src/shm_ring.rs:13-16` | A |
| 96M 批预算 | `engine/src/gpu/vulkan_gpu.cpp:2041` | A |
| Vulkan 1.2 + 1.0 fallback | `engine/src/gpu/vulkan_gpu.cpp:369-404,490-533,1426-1456`；`HOST-PROTOCOL.md` 的 `vulkan_api_version` | A |
| WP-2A T1–T4 P95 | 32.40 / 7.05 / 129.87 / 2.40 ms | B |
| WP-2B A/B | Live P95 379.20→358.30；T2 180.27→177.14；T3 120.23→129.26 | B |
| WP-2B 成本拆分 | `build/wp-2b/A2/report.md`、`B2/report.md`：film 137.70/133.99、pack 18.42/19.18、view 0.15/0.33、transport 120.23/129.26 | A |
| Slang Spike | `engine/src/shaders/shared/layer2.slang`、`desktop/scripts/layer2-spike.mjs`；257 px <1e-4 | B |
| 生成式 push 布局 | `engine/cmake/VulkanPushBindings.cmake`；`vulkan_push_layout.inc` | A |
| F2 台账仍标 WP-2C 待开工 | `docs/superpowers/specs/2026-12-10-clearroll-evolution-roadmap.md` §1.4 | A |
| Phase 3 被写成“底座完成后再开” | 同上 §4 开头 | A |
| warm_up 未调用 | 全仓 grep 无调用点 | A |
| arch 守卫缺口 | `scripts/arch-check.mjs:112-127` | A |
| 7 处 UI 直连 | `ExportPage.tsx:17`、`FilmTrials.tsx:11` 等 | A |
| 上帝文件行数 | `session.ts` 2,820 等 | A |
| CI 无 GPU | `.github/workflows/desktop.yml:384-390` | A |
| CodeQL 仅 JS/TS | `.github/workflows/codeql.yml:31` | A |
| LGPL 静态 | `license/third-party/README.txt` | B |
| SSE4.2 | `engine/CMakeLists.txt:34-38` | A |
| 安装包 61.11 MiB（21:10，早于 2B/2C） | 文件系统 | A |
| CTest 84/84（最新提交）；本地日志 82 已过期 | 提交说明；`build/windows/ctest.log` | B/A |
| E2E 29/69 | 文件系统 | A |

### B. 版本清单

- React 19.3.1 / TypeScript 6.0.3 / Vite 8.4.1 / Vitest 5.1.2 / Playwright 1.65.2
- zustand 5.1.0 / i18next 27.2.10 / Radix UI 2.x
- Rust 1.92（edition 2024）/ Tauri 2 / tokio 1 / rusqlite 0.43 / reqwest 0.13 / zip 9 / ed25519-dalek 3.0
- C++20 / Vulkan 1.0 + 1.2 执行档（1.2 需 timeline semaphore + scalar block layout）/ glslang 16.7 / VMA / volk
- Slang 2026.23.1（仅 Layer 2 Spike；`slangc` 生成 SPIR-V 1.5 + WGSL，未进正式构建）
- LibRaw 0.22.3 / lcms2 2.20 / libheif 1.23.7 / libde265 1.1.3 / OpenEXR 3.5.5 / Imath 3.2.3
- ONNX Runtime 1.24.4 / DirectML 1.15.4
- Node 24.23.0（仅 agent）

### C. 术语

- **PV**：processVersion，成像算法版本。
- **SSOT**：single source of truth。
- **SHM**：共享内存帧传输。
- **ROI**：region of interest，视口局部渲染。
- **IIR**：无限脉冲响应；halation/blur 的支撑不是有限核。
- **WYSIWYG**：预览、软打样、导出一致。

### D. 与 F2 路线图的差异

| F2 | F2.1 |
|---|---|
| Phase 2 六个大 WP | 批次 0–5，先契约后性能；Phase 3 可并行项提前 |
| WP-2B Vulkan 1.2 | 已实现 1.2 + 1.0 fallback；封顶，不再加码 |
| WP-2C 四合一 | 拆成 2C-0（已完成）/2C-1 单源/2C-2 WebGPU L2/2C-3 PV2/2C-4 ICC |
| WP-2D 重写 RenderGraph | 只做图元数据 + FrameSink；节点体不重写 |
| WP-2E 代理 + ROI | 代理已存在；ROI 先 spike，go/no-go |
| WP-2F 5→3 运行时 | 保留 5；Rust MCP 可选 |
| Phase 3 全部后置 | Tier A（3A/3B/3C/3D）提前；Tier B/C 按依赖排；HDR/负片反转只 Spike |
| — | 新增 processVersion、ICC、PhotoDocument 信封、默认交付视图 |

### E. 变更记录

| 日期 | 变更 | 作者 |
|---|---|---|
| 2026-12-10 | 初稿，基于 564dda8 + WP-2A 工作区 | 架构评估（待评审） |
| 2026-12-10 | v1.1：基于 de98598 增量评审 WP-2A/2B/2C-Spike；修正 Vulkan/Slang 结论；新增 WP-2.0/2.6 与性能口径冲突 | 架构评估（待评审） |
| 2026-12-10 | v1.2：基于 origin/main b1a21f4（#109）；新增 §1.5/§6.8 与 F2 未完成项对账；拆出 WP-1.5/1.6/2.7/3.6–3.11/4.6；新增 Batch 5 | 架构评估（待评审） |

---

## 12. 批准条件

本文档只有在以下条件全部满足后才可转为 `APPROVED`：

1. 至少 2 个独立 Agent 按 §10.3 给出 `approve` 或 `approve-with-changes`，且无 `blocker`。
2. 维护者确认 §6.2 的五契约与 §8.2 的批次顺序。
3. §10.2 的 11 个问题都有明确回答；未回答的标 `deferred` 并写原因。
4. `WP-0.1` 与 `WP-0.2` 的红→绿测试方案已写出（不需要实现）。
5. WP-2A/2B/2C-Spike 的验证记录已复核；§4.4 的 T2 口径冲突已有解释或已被 WP-2.0 解决。
6. §1.5/§6.8 的 F2 未完成项对账与 Phase 3 排序已被维护者确认；特别是 `3A/3F/3G` 是否提前并行、`3B` 是否先做文档信封。
7. 本文档不替代 F2 路线图；批准后由维护者决定是否在 F2 路线图 §1.4 台账中新增 F2.1 条目。
