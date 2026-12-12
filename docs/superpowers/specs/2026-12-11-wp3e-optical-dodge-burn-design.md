# WP-3E 设计：放大机物理级局部加光/减淡（`OpticalDodgeBurnNode`）

> **文档状态**：契约冻结稿（`t1`，2026-12-11）。这是实现前置设计，**不含产品代码改动**。
> **基线**：隔离工作树 `<checkout>`，分支 `feat/wp3e-optical-dodge-burn`，从 `main@cf7e679` 创建。
> **范围**：本文件只新增 `docs/superpowers/specs/2026-12-11-wp3e-optical-dodge-burn-design.md`；不改 `engine/`、`desktop/`、`assets/`，不改 `docs/superpowers/specs/2026-12-10-clearroll-evolution-roadmap.md` 台账。
> **验收边界**：自动化门禁必须全绿；维护者的 33 MP 目视 A/B 留在最后人工确认，本文件**不**把 roadmap 的 `WP-3E` 行标 `[x]`。

---

## §0 冻结契约（engine / host / desktop 三方对照表）

先给三方可并行实现的单页结论；正文逐项给出推导、出处与验收。

| 项 | 冻结值 |
| --- | --- |
| 节点 | `OpticalDodgeBurnNode`（`Pipeline::node_optical_dodge_burn`），kernel `spk_optical_dodge_burn` |
| 插入点 | `node_print_exposure` **之后**、`node_print_curves` **之前**；两条放大机分支各一处（`pipeline.cpp` 3973/3974 与 3986/3987 之间） |
| 输入域 | `c=3`、float32、`L_c = log10(H_c)`；`H_c` 已含放大机光谱积分、镜头模糊、`enlarger.print_exposure` 与 `print_exposure_bw_gain` |
| 输出域 | 同域同形状；`L'_c = L_c + ΔEV(x,y)·log10(2)`，三通道**同一**偏移（中性挡光） |
| 预曲线曝光乘子 | `m(x,y) = 2^(ΔEV(x,y))`；`ΔEV = clamp(Σ_i ev_i·w_i, −4, +4)`（stops） |
| 每层 wire EV | `ev ∈ [−4, +4]`；负=减淡（dodge），正=加光（burn）；缺省 `0` |
| 覆盖率来源 | 复用 WP-3C 的 `local_adjust.cpp` 形状数学（linear/radial/subject/brush/布尔 components）与主体 SDF；`w ∈ [0,1]` |
| 栅格化 | host 在**可见画面**归一化坐标栅格化 float32 EV 网格；长边 = `min(4096, tier 印相长边)`（live 默认 1600、preview 3400、full 源长边）；节点内双线性采样 |
| 坐标 | 画面坐标 = 渲染后画面（crop/rotation/pair layout 之后），与 `mask_coverage` 完全一致 |
| sidecar 字段 | `adjustments.dodgeBurn?: DodgeBurnLayer[]`，缺省 `[]` |
| host wire 字段 | `adjustments.opticalDodgeBurn: DodgeBurnLayer[]`（由 `wireAdjustments` 映射） |
| host↔engine | 内部 `spk::view::set_print_exposure_map(session, tier, ev, gw, gh, error)`；不新增公共 C ABI |
| capability | `hello.view_options += "optical_dodge_burn"` |
| PV1 | 不解析、不注入、不渲染；像素逐字节不变 |
| 零值 | 无 map → 节点不存在；`ev == 0` 的像素在 kernel 内逐位复制输入 |
| 不适用 | minilab 配对、Digital Intermediate、`scan_film`、legacy `render`/`render_source`/`preview_stock_lut`、half-frame PV2 |
| 物理出处 | ISO 6846（纸张 ISO R/speed point 的构造）；`kodak_portra_endura.json` 的 `log_exposure`/`density_curves`；`enlarger.print_exposure` 0.05–20；WP-3C `exposure` ±4 EV |
| 量化验收 | `spk_vulkan_dodge_burn`（+`_1_0`）、`spk_host_optical_dodge_burn`、`npm run check`、33 MP 双机制 A/B 指标、维护者目视 |

---

## §0.1 Errata（2026-12-12，host t4 真机实测）

> 本节是冻结契约的**定向勘误**：只修正下列被点名的行；§1–§13 的其余正文保持不变。本节只记录契约与验收口径，不改产品代码。

### E.1 结构性冲突：minilab 合格表无法表达曲线前局部曝光

> 行号是 2026-12-12 交稿时的工作树快照；引擎仍在被并行编辑，**以引用的符号/函数名为准**。

- **现状**：目录内的 film/paper 对在 `Pipeline::build` 里加载 qualified 3D table（`pipeline.cpp:579-606`），`print_spectral` 默认走 `node_minilab`：表把恢复后的 log-positive 直接映射为相纸 CMY，同时替代放大机光谱积分、`print_exposure` 与相纸曲线（`pipeline.cpp:4062-4069`，t2 实现后行号）。
- **冲突**：加光/减淡是**逐像素、曲线之前**的曝光调制，必须再经过相纸 H&D 曲线才产生趾部/肩部滚落（§1.3、§3.1）。3D 合格表是一个颜色查表，没有逐像素曝光轴，也没有可分离的“曲线前 / 曲线后”关系；把 map 叠在表之后等价于 WP-3C 的后期局部曝光（§1.4），把 map 塞进表的输入则改写了表未合格的定义域。两种都不是 WP-3E 的物理效果，也都无法证明“沿相纸曲线自然滚落”。
- **既有先例**：`contrast_mask_wanted()` 与 `enlarger.lens_blur > 0` 已经在 build 时让 minilab 表让位、退回光学链（`pipeline.cpp:586-594`，注释原文：“Rather than let a catalogued pair silently swallow the mask, the mask wins and the print falls back to the optical path.”）。本勘误采用同一原则；区别是 map 为运行期注入，不能只在 build 时判断，所以让位发生在 `print_spectral` 的分支上。

### E.2 冻结决定：active map 时合格表让位物理放大机链

- `print_spectral` 的 minilab 分支条件为 **`minilab_active_ && !dodge_burn_active_`**；active map 时执行与普通（非 minilab）打印相同的物理链：
  `enlarger_spectral → [enlarger_linear_blur] → print_exposure → optical_dodge_burn → print_curves`（融合路径按 §2.2 在 active map 时禁用）。
- `minilab_active_` 本身不改写（它仍表示“这对 film/paper 有合格表”）；只在本帧的印相分支上让位，因此 `params`、sidecar、协议字段都不变。
- 合格表与 `minilab_enlarger()` 在本帧不参与；使用普通放大机参数（`print_exposure`、filter shifts 等）。既有 `enlarger_blur_sigma()` 在 `minilab_active_` 下返回 0（`pipeline.cpp:1595-1598`），所以退回物理链也不加放大机镜头模糊；这是既有门控，本勘误不改变。颜色负片的 hue refinement 在 `minilab_active_` 下本来就不启用（`pipeline.cpp:746`），退回物理链也不启用；它只是 refinement，不影响核心印相链。
- **绝不静默不生效**：只要该 tier 有 active map（非零网格），本次 print 必须执行 `optical_dodge_burn`；`SPEKTRAFILM_NODE_TIMINGS=1` 必须出现 `printing.expose.optical_dodge_burn`，且像素必须变化（map 全零/无覆盖的固有零区除外）。若 active map 存在而节点未执行，engine 必须返回错误（`SPK_ERR_USER`，例如“dodge/burn map was set but the print took the qualified minilab path”），不得输出一张“看起来正常但没有加光/减淡”的图。t2 已在 `print_prefix` 加了防御不变量（当前 `pipeline.cpp:4722-4726`：minilab + active map 但物理链的曲线/光谱常量不可用 → 失败）；门禁用例仍必须正面断言“非零 map → optical timer 出现 + 像素改变”。
- **零值**：全零 map 仍按 §3.5 视为无贡献（t2 的 engine setter 已把全零当清除；host 仍应自行清空，不依赖该防御）。无 map / 全零时 minilab 表路径逐字节不变（t2 的 HEAD A/B：320×213 minilab `F038EFB4…` 逐字节一致）。

### E.3 进度/节点口径（修正 §2.6；推广 §7.1 第 3 条）

- `node_count_` 仍在 `Pipeline::build` 按 build 时的 `minilab_active_` 统计（minilab 打印阶段按 1 个节点，非 minilab 按 3 个：`pipeline.cpp:890`）；map 是运行期状态，不因它重建 pipeline。
- `run_print` / `run_print_striped` 在 `dodge_burn_active_ && progress_ && progress_->total_nodes > 0` 时修正分母，覆盖**实际执行**的放大机链节点数（t2 的 `active_print_node_delta()`，定义在 `pipeline.cpp:2927-2931`；调用点在 `run_print`/`run_print_striped` 的 progress 修正处，当前约 `4772`、`4794`）：
  - 非 minilab：**+1**（3 → 4：spectral + exposure + dodge + curves；融合已禁用）；
  - **minilab 对：+3**（1 → 4：原本 1 个 `node_minilab` 被替换为 4 个物理链节点）。
- 缓存底片的 print-only 路径（`total_nodes == 0`）保持现状；不引入新的进度回归。
- 验收：`progress.total_nodes` 与本次实际 Timer 数一致；`progress.fired` 在结束时等于 total；`SPEKTRAFILM_NODE_TIMINGS` 不再出现被跳过的 `printing.minilab`，出现 4 个物理链 Timer（+ 既有可选的 mask/blur/grain 节点）。
- §7.1 第 3 条的“+1”按此推广：非 minilab +1、minilab 对 +3。
- CTest 名以 t2 实现为准：`spk_vulkan_optical_dodge_burn`、`spk_vulkan_optical_dodge_burn_1_0`；§7.1 的旧名 `spk_vulkan_dodge_burn` 不再使用。

### E.4 §2.7 的修正（以此为准）

- 原 §2.7 的 minilab 行“结构上不进入放大机分支，本节点不存在”只在**无 active map** 时成立；active map 时按 E.2 让位物理链，节点存在且必须执行。
- §0 的“不适用”行与 §5.5 的“minilab 配对 … 结构上无本节点”同理：无 map 时不适用；active map 时让位物理链。
- DI / `scan_film` / Cineon / legacy render / `no_film` / half-frame 的其余行不变。

### E.5 §7.4 的补充：掩膜外整帧差异指标

- 由于 minilab 对在 active map 时从合格表切到物理链，整幅印相的数值基础改变：**掩膜外**也会出现差异。这不是 bug，但必须被量化并让维护者看到；禁止把它当作“局部效果”隐藏。
- 对同一 33 MP minilab 对配方，导出/读取：
  - **(a) 基线**：无 `dodgeBurn`（合格表路径）；
  - **(b) 测试**：同一层、同一几何，`ev` 非零（物理链路径）；
  - **(b0) 对照**：`dodgeBurn` 层存在但 `ev = 0`（或 host 已清空 map）；(b0) 必须与 (a) 逐字节相同，证明只有 active map 才切链。
- 掩膜定义以该 tier 的 EV 网格为准：`ev != 0` 为掩膜内，`ev == 0` 为掩膜外（节点就是在这个网格上采样，与渲染一致）；同时附上几何 `mask_preview` 的覆盖率作参考。
- 对 `|Δ| = |b − a|` 逐像素（16-bit codes）在掩膜内/外分别报告：像素数、`mean|Δ|`、P50、P95、P99、max，以及 `|Δ| > 1 / 2 / 4 / 8 / 16 / 32` codes 的比例（并给出 /257 的 8-bit 等价值）。
- 临时回归预算（**`estimated`**，不是物理值）：掩膜外 P99 ≤ 4/255（8-bit 等价）、max ≤ 24/255；超出时报告必须附差异热图/分区表，并由维护者明确签字后才能把该 minilab 对纳入验收。预算可随真实 33 MP 数据收紧或放宽。
- 报告还要给出 (a)/(b) 的整图哈希与 (b0)==(a) 的断言，避免“掩膜外变化”被误当成局部效果或缓存问题。

### E.6 发现来源、补充实测与文件指纹

- **发现来源**：host `t4` 真机实测（2026-12-12）：map 已上传、`print_cached=false`、像素 0 变化、`node_times` 中无 optical 节点——说明印相走了 minilab 合格表并静默吞掉了 map。本节把该冲突与取舍写入冻结契约；engine 侧 t2 已实现 E.2/E.3 的分支、进度与防御不变量。
- **t4 补充实测**（2026-12-12，RTX 4070，默认 Portra 400 + Portra Endura，PV2 live 96×64，host 已含 t9 回退）：
  - no-map：`node_times` 出现 `printing.minilab`；active map：`printing.expose.optical_dodge_burn` 出现且 `printing.minilab` 消失；清空 map 后回到 minilab，且像素字节等于 no-map 基线。→ 直接验证 E.2 的“绝不静默不生效”与 §3.5 的零值恒等。
  - 回退链正确性：`ev = 1e-6` 强制物理链 vs `SPK_V2_REFERENCE_OPTICAL=1` 无 map 物理链，mean 0.074 code、p99 = max = 1；差值只来自融合让位/负片 hue refinement 的 LSB。
  - 非 minilab 对照（Ektar 100 + Portra Endura）：掩膜外跨 EV 逐字节相同；相对无 map 仅 ≤1 code（融合让位），掩膜内 1035 px 改变——机制本身的局部性成立。
  - 掩膜外整帧差异（默认对，换链；16-bit code，三通道 `max|Δ|`，相对 no-map）：全图 mean 2792.76 / p50 2044 / p99 8572 / max 8963；掩膜内 mean 6644.2 / max 43812；掩膜外样本（x<10 的 640 px）mean 3171.6 / p50 2298 / p90 7689 / p99 8887 / max 8963，640/640 都动。这不是 dodge 的 EV 效应，而是“合格 3D 表 → 物理放大机链”的既有差异；**默认 minilab 对不设数值通过阈值**，见 §7.4 第 6 条。
  - 以上为 96×64 live 的 spot check，不是 33 MP full 验收值；33 MP 的分布由 A/B 报告另测。
- **Errata 前设计文件 SHA-256**（t1 冻结版，t2 交接确认未变）：`C4C830FBAF4377A8D6DE4C7F6FBB211BBF47E72222F6FC18DA5DD6A243C45FD4`
- **复算约定**：删除本节最后一条 SHA-256 记录行（含行尾 `\n`）后，对剩余 UTF-8/LF 字节求 SHA-256；这样记录值不会因记录行自身而自指。
- Errata 后设计文件 SHA-256（删除本行后计算，UTF-8/LF）：`FFF862AC9E59FDDB3C0A349833E2D7233DA7D1A211D87131389CF15A2752B83C`

---

## §1 物理模型与定义

### 1.1 真实暗房的加光（burn）与减淡（dodge）

- **加光**：完成基础曝光后，用遮挡板遮住其余画面，只让选定区域继续接受放大机光。该区域的总曝光增加。
- **减淡**：在基础曝光进行中，用遮挡物遮住选定区域一段时间。该区域的总曝光减少。
- 两者的共同点是：改变的只是**相纸在显影前接收到的光量 H**。相纸随后按自己的 H&D 特性曲线显影，所以高光会沿**肩部**自然压缩、暗部会沿**趾部**自然失去分离；颜色也会因为三条乳剂曲线不同而在两端自然交叉（crossover）。这正是“物理级”与“后期局部曝光”的分水岭。

### 1.2 ΔEV 的约定：净曝光变化，不是增量

本设计把 `ev` 定义为该像素**总曝光相对基础曝光的净变化**，单位为 stop（EV）：

```
m = H' / H = 2^ΔEV        (无量纲曝光倍数)
ΔEV = log2(H'/H)          (stops)
```

因此 `+1 EV` 表示该区域总曝光 ×2（真实暗房“加光 1 档”的常用说法），`−1 EV` 表示 ×0.5。它不是“额外补的那一段曝光”——否则 base+extra 的合成会随基础曝光变化，无法用一个参数冻结。这是定义层面的约定，不是拟合[^ev-def]。

[^ev-def]: 定义 `ΔEV = log2(H'/H)` 直接来自 log2 曝光的定义；相纸密度 `D = f(log10 H)` 由 `engine/src/core/curves.cpp` 的 `print_curves_morph` 与 profile 的 `log_exposure`/`density_curves` 给出。没有引入任何未标注的经验常数。

### 1.3 预曲线曝光（pre-curve exposure）的引擎表示

定义：进入相纸 H&D 曲线之前、已经过放大机光谱积分、镜头模糊、全局印相曝光增益与黑白校正的**每像素**曝光 `H_c(x,y)`。

在现有引擎中的表示链（`engine/src/pipeline/pipeline.cpp`）：

1. `node_enlarger_spectral`（2824–2828）→ `spk_spectral_epilogue`；`log_out = !blur_enlarger` 时输出 `log10`（`spk_spectral_epilogue.comp:37-42`）。
2. `node_print_exposure`（2860–2872）：输入 `log10(H)`，在**线性域**乘 `print_exposure_gain_[c]`（`refresh_print_constants` 2760 行：`params_.enlarger.print_exposure * bw_gain`），再回到 `log10`（`spk_print_exposure.comp:15-22`）。
3. `node_print_curves`（2874–2878）：把 `log10(H)` 通过相纸曲线映射为密度 `D`（`spk_curves.comp:38-45`，表来自 `baked_.print_curve_x/inv/y`）。

所以“预曲线曝光”在节点处的值就是 **`node_print_exposure` 的输出 `L = log10(H)`**；本节点只在这个 `L` 上加一个逐像素的 log10 偏移。

### 1.4 为什么必须发生在曲线之前

| 方案 | 作用阶段 | 高光行为 | 暗部行为 | 颜色 |
| --- | --- | --- | --- | --- |
| 后期局部曝光（WP-3C `localAdjustments[].exposure`） | 相纸显影、扫描、Layer 2 **之后**的已渲染像素 | 直接向裁剪推，肩部不会自然压缩 | 直接提亮/压暗，趾部不参与 | 三通道同乘，不经过相纸曲线的趾/肩，没有物理的 crossover；越过端点时表现为裁剪 |
| **本节点（光学加光/减淡）** | 相纸 H&D 曲线**之前**的曝光 | 沿已测/已拟合的相纸肩部滚落 | 沿趾部失去分离 | 三通道同偏移进曲线，两端自然 crossover |

WP-3C 的 host 实现明确是“在已渲染像素上”的局部调色（`engine/host/local_adjust.hpp:1-11`：“Local adjustments are a host-side pass on the rendered pixels”），因此它不可能是本节点要的物理效果。roadmap 的验收（`2026-12-10-clearroll-evolution-roadmap.md:423`）要求同一逆光人像的“后期局部曝光 vs 放大机光学加光减淡”对比，上面两行的差异就是该对比要展示的东西。

### 1.5 与 Trap 30 的一致性

`AGENTS.md` Trap 30：`exposure_compensation_ev` 移动的是底片在胶片曲线上的位置，不是相纸亮度；调成品亮度用 `enlarger.print_exposure`。本节点两者都不改：它只改某一区域的**相纸曝光**，底片、全局印相时间、相纸 stock 都不动。`enlarger.print_exposure` 仍是全局印刷亮度控制；本节点是局部曝光控制。

### 1.6 与 WP-3C 局部调色的职责边界

| 维度 | WP-3C `localAdjustments` | WP-3E `dodgeBurn` |
| --- | --- | --- |
| 像素域 | Layer 2 之后的已渲染像素（编码域/线性域） | 相纸曲线之前的 `log10(H)` |
| 作用 | 局部调色（曝光/反差/饱和/色温/清晰度/黑白…） | 仅局部相纸曝光（EV） |
| 蒙版 | linear/radial/subject/brush + components + luma/color 范围 | **同一套形状与 components**；**不含** luma/color 范围（见 §4.1） |
| 颜色 | 可任意调色 | 中性挡光，只通过相纸曲线产生颜色变化 |
| PV1 | 旧 24-float 布局，新字段忽略 | 完全不生效（§6） |
| 失败语义 | 局部调色失败可退 CPU | 注入/栅格化失败**中止渲染**，绝不静默丢弃 |

---

## §2 节点插入点与数据通路

### 2.1 现有的两条放大机分支

`Pipeline::print_spectral`（`pipeline.cpp:3939-4005`）在 `minilab_active_`、`di_active_`、`params_.io.scan_film` 之外，按 `mask_on_` 分成两条：

```cpp
// pipeline.cpp:3966-3993（节选）
} else if (!params_.io.scan_film) {
    const bool blur_enlarger = enlarger_blur_sigma() > 0.0;
    if (mask_on_) {
        SPK_NODE(advance_if_ok(node_contrast_mask_epilogue(cur, next, error), cur, next));
        if (blur_enlarger) {
            SPK_NODE(advance_if_ok(node_enlarger_linear_blur(cur, true, next, error), cur, next));
        }
        SPK_NODE(advance_if_ok(node_print_exposure(cur, next, error), cur, next));   // 3973
        SPK_NODE(advance_if_ok(node_print_curves(cur, next, error), cur, next));     // 3974
    } else {
#if defined(SPK_VULKAN_BACKEND)
        if (pointwise_fusion_enabled() && !blur_enlarger) {
            SPK_NODE(advance_if_ok(node_print_expose_develop(cur, next, error), cur, next)); // 3978，融合 spectral+exposure+curves
        } else
#endif
        {
            SPK_NODE(advance_if_ok(node_enlarger_spectral(cur, next, error, !blur_enlarger), cur, next)); // 3982
            if (blur_enlarger) {
                SPK_NODE(advance_if_ok(node_enlarger_linear_blur(cur, false, next, error), cur, next));   // 3984
            }
            SPK_NODE(advance_if_ok(node_print_exposure(cur, next, error), cur, next));   // 3986
            SPK_NODE(advance_if_ok(node_print_curves(cur, next, error), cur, next));     // 3987
        }
    }
    ...
}
```

### 2.2 冻结插入位置

**两条分支都在 `node_print_exposure` 与 `node_print_curves` 之间插入本节点**：

```cpp
SPK_NODE(advance_if_ok(node_print_exposure(cur, next, error), cur, next));
if (dodge_burn_active_) {
    SPK_NODE(advance_if_ok(node_optical_dodge_burn(cur, next, error), cur, next));
}
SPK_NODE(advance_if_ok(node_print_curves(cur, next, error), cur, next));
```

- mask 分支：`pipeline.cpp:3973` 与 `3974` 之间。
- 非 mask 分支：`pipeline.cpp:3986` 与 `3987` 之间。
- 融合路径：`pipeline.cpp:3977` 的条件改为
  `pointwise_fusion_enabled() && !blur_enlarger && !dodge_burn_active()`。
  即本节点一旦激活，就放弃 `node_print_expose_develop` 的一次派发融合，走未融合的三步链再加本节点。**这是刻意的**：只保留一份数学实现，避免融合 kernel 与独立 kernel 出现第二套掩膜采样。

### 2.3 为什么放在 `print_exposure` 之后，而不是之前

roadmap 的措辞是“插入 `RenderGraph` 相纸曝光前”（`2026-12-10-clearroll-evolution-roadmap.md:423`）。本设计把它精确化为：**在“相纸曝光乘法”之后、“H&D 曲线”之前**。理由：

1. `node_print_exposure` 的输出就是 `log10(H)`，语义单一；本节点只是加一个 log10 偏移，输入/输出域不需要再解释。
2. 放在 `print_exposure` 之前在实数域与之后等价（乘法可交换），但 `print_exposure` 内部有 `max(raw,0)+1e-10` 的钳位（`spk_print_exposure.comp:20`）。放在之后，`w=0` 时 `print_exposure` 的输出**逐位不变**，零值恒等是结构性成立的，而不是靠数值巧合。
3. 物理作用对象是“相纸收到的曝光”，而不是“放大机光谱积分的结果”；`print_exposure` 的乘法本身就是印相曝光的一部分，所以本节点紧贴曲线之前最贴近真实暗房的“曝光结束、显影开始”那一刻。
4. “相纸曝光前”的另一种读法（在 `print_exposure` 之前）会要求把乘子写进线性域，迫使本节点与 `print_exposure` 共享钳位语义；不采用。

### 2.4 输入/输出域的精确定义

**输入 `in`**：

- `Image`：`w × h`（条带运行时为 `w × band_rows`），`c = 3`，`float32`，紧密打包。
- 每像素每通道 `L_c = log10(H_c)`，`H_c` 为相纸线性曝光，单位为任意相对单位（曲线域），已经包含：
  - 放大机光谱积分（`spk_spectral_epilogue`，含 `print_constants_.gain/offset`）；
  - 放大机镜头模糊（`node_enlarger_linear_blur`，若启用）；
  - 全局印相曝光 `enlarger.print_exposure`（`params.cpp:85`，范围 0.05–20）与黑白校正 `print_exposure_bw_gain`（`pipeline.cpp:2757-2760`）；
  - 对比度掩膜 epilogue（若 `mask_on_`，`node_contrast_mask_epilogue`）。
- 钳位：`print_exposure` 输出是 `log10(max(H,0)+1e-10)`（`spk_print_exposure.comp:18-21`），所以 `L_c` 是有限值，且 `H > 0`。

**输出 `out`**：

- 同 `w/h/c/float32` 布局，同域。
- `L'_c(x,y) = L_c(x,y) + ΔEV(x,y)·log10(2)`，`ΔEV` 对三通道相同（中性挡光）。
- 不改变任何通道的相对顺序以外的东西；颜色变化完全由后续 `node_print_curves` 的三条相纸曲线产生。

### 2.5 节点/内核契约

新增（`engine/src/pipeline/pipeline.hpp` / `pipeline.cpp`）：

```cpp
// Pipeline
bool dodge_burn_active() const { return dodge_burn_active_; }
bool node_optical_dodge_burn(const Image& in, Image& out, std::string& error);

// Called once per print by the view layer, after the print plane size is known.
// `map` is the session-owned EV grid (see §4.3/§5.3); the Pipeline only borrows it.
void set_print_exposure_map(const gpu::BufferRef& map, uint32_t gw, uint32_t gh,
                            uint32_t turns, uint32_t flips, const float geometry[7],
                            uint32_t print_w, uint32_t print_h);
void clear_print_exposure_map();
```

新增 shader：`engine/src/shaders/vulkan/spk_optical_dodge_burn.comp`，`local_size_x = 256`，4 个 storage buffer 绑定：

| binding | 内容 |
| --- | --- |
| 0 | `in`（3×float32/像素） |
| 1 | EV 网格（1×float32/格） |
| 2 | inline uniform：`float u[16]` + `uint meta[4]` |
| 3 | `out`（3×float32/像素） |

`u[16] = {gw, gh, print_w, print_h, band_row0, plane_h, cx, cy, cw, ch, cos, sin, aspect, identity, 0, 0}`；`meta = {pixels, turns, flips, 0}`。kernel 名注册进 `engine/src/gpu/vulkan_gpu.cpp` 的 `kKernels`：`{"spk_optical_dodge_burn", 4, kWorkgroup}`（`vulkan_gpu.cpp:121+`；WP-3E 只做“新增节点 + 新 `.comp`”，符合 roadmap §1.2 的 Phase 3 归属约定）。

`Timer` 名：`printing.expose.optical_dodge_burn`（与 `printing.expose.print_exposure` 同级，`SPEKTRAFILM_NODE_TIMINGS=1` 可见）。

### 2.6 条带、节点计数与进度

- **条带**：`spk_global_index()` 折叠约定（`spk_print_exposure.comp:9-13`）。带宽为整幅宽；像素的全局行 = `band_row0_ + y`；平面高 = `strip_plane_h_ ? strip_plane_h_ : in.h`。`band_row0_`/`strip_plane_h_` 在 `run_stages_striped` 每个 band 前设置（`pipeline.cpp:4427-4429`），整帧路径为 0（`4470-4471`）。本节点点态（pointwise），可安全随 `print_spectral` 一起被条带切分。
- **节点计数**：`node_count_` 在 `Pipeline::build` 时静态统计（`pipeline.cpp:861-904`；打印阶段非 minilab 按 3 个节点计、minilab 按 1 个节点计：`pipeline.cpp:890`）；map 是运行期按 tier 注入的，不能在 build 时知道。因此：
  - `Pipeline::build` 的 `node_count_` 不因 map 改变（否则未激活的进度会少报 1）；
  - `run_film*` 已把 `progress_->total_nodes = node_count_` 写好（`pipeline.cpp:4458`、`4673`，t2 实现后行号）；`run_print` / `run_print_striped` 只在 `dodge_burn_active_` **且** `progress_->total_nodes > 0`（本次 render 跑过 film）时按 `active_print_node_delta()` 修正分母，覆盖**实际执行**的放大机链节点数：**非 minilab +1（3→4）**、**minilab 对 +3（1→4）**。缓存底片的 print-only 路径保持现状（`total_nodes == 0`，进度按既有 0 处理），不引入新的进度回归。详见 §0.1 E.3。
  - 本节点的 `Timer` 在 kernel 派发后 `progress_->fired += 1`（与 `node_print_exposure` 同模式，`timer.hpp:39`）。
- **融合路径**：激活时禁用融合（§2.2），所以进度与拓扑在激活/未激活之间是两套可解释的状态。

### 2.7 明确不适用的路径（必须是显式行为）

| 路径 | 行为 | 依据 |
| --- | --- | --- |
| `minilab_active_`（目录 film/paper 对的合格表） | **无 active map**：不进入放大机分支，本节点不存在；**有 active map**：合格表让位物理放大机链（§0.1 E.2），本节点存在且必须执行；若 map 非零而节点未执行，视为契约破坏（engine 返回 `SPK_ERR_USER`，门禁必须变红） | `pipeline.cpp:579-606`（表选择）、`4062`（t2 实现后的 `if (minilab_active_ && !dodge_burn_active_)`）、`586-594`（contrast mask 的既有先例：“the mask wins and the print falls back to the optical path”） |
| `di_active_`（Digital Intermediate） | 无相纸印相，本节点不存在 | `pipeline.cpp:3946-3951` |
| Cineon / `format:"di"` 导出（预印相 DI） | 不走相纸曲线，本节点不存在；有 active map 时 host 拒绝该导出（`bad_request`：“optical dodge/burn is a print-side effect; a DI has no paper curve”） | `spk_export_di`（`spk_engine.h:324-336`）、`view_process.cpp` 的 `cineon` 分支 |
| `params_.io.scan_film`（直接扫描底片） | 无印相，本节点不存在 | `pipeline.cpp:3966` |
| legacy `spk_render` / `spk_reprint` | 没有 view geometry，无法把可见画面坐标映射到印相平面。若该 tier 有 active map，返回 `SPK_ERR_USER`（“dodge/burn requires the view render path”）；绝不静默忽略 | §5.3、Trap 26 的精神 |
| `spk_preview_stock_lut` | 走 LUT 近似，不经过印相曲线+本节点；有 active map 时拒绝（或 host 不调用） | `spk_engine.h:295-308` |
| `no_film` 视图 | 无印相，不注入；桌面在 no_film 时隐藏/禁用本段 | `spk::view::render` 的 `no_film && working_linear` 分支 |
| half-frame pair（PV2） | PV2 本身拒绝 pair（`engine.cpp:2242-2245`、`view_process` 的 `working_linear` 检查）；本段 UI 显示“半格配对不可用” | 既有 PV2 限制 |

---

## §3 数学

### 3.1 曝光乘子

```
单层：m(x,y) = 2^(ev·w(x,y))                   // 无量纲，线性曝光倍数
多层：m(x,y) = 2^(Σ_i ev_i·w_i(x,y))           // stops 相加
ΔEV(x,y)     = clamp( Σ_i ev_i·w_i(x,y), -4, +4 )
L'_c         = log10( H_c · m ) = L_c + ΔEV · log10(2)
```

- `log10(2) = 0.30102999566398119521…`；kernel 内用 `float 0.3010299956639812f`。
- `w_i ∈ [0,1]` 是第 i 层的掩膜覆盖率（§3.3）。
- 三通道同偏移：挡光板/手对可见光按**近似中性**建模（`estimated`：这是暗房操作的工程近似；真实工具的颜色/反光会带来轻微偏色，本设计不建模这一层）。颜色变化只能来自相纸三条 H&D 曲线在趾部/肩部的差异。这是“物理级”颜色语义，不允许在节点内做 per-channel 增益（那会变成另一套调色）。
- 节点实现：
  ```
  if (ev == 0.0f) { copy in -> out; continue; }
  offset = ev * 0.3010299956639812f;
  out_c = in_c + offset;   // c = 0,1,2
  ```
- 不用 `x + 0.0f` 来实现零值恒等：IEEE 754 里 `-0.0f + 0.0f = +0.0f`，会改符号位；显式 `ev == 0` 分支保证**逐位**复制（§3.5）。

### 3.2 多层合成

- **求和**：`Σ_i ev_i·w_i`。物理上多次曝光/多次挡光在同一像素上相乘，取 log2 后就是 stops 相加。
- **顺序**：host 按数组顺序在 `double` 中累加，再 `clamp`，再转 `float32`。顺序固定是为了跨平台/跨线程确定性；因为只是求和，交换顺序不会改变数学结果。
- **上限**：总 `ΔEV` 钳到 ±4 EV（不是每层各 ±4 后再放宽）。理由见 §3.4。
- **不引入 `opacity`**：羽化覆盖率已经给出连续的部分强度；再加一个“强度”乘子等于第二个非物理曝光控制。若 UI 需要半强度，把 `ev` 减半即可。`opacity` 字段即使出现在 sidecar 中也不读（前向兼容）。
- **`enabled: false`**：贡献 0；`mask_preview` 对该层返回全零（既有行为，`local_adjust.cpp:766-770`）。

### 3.3 覆盖率 `w` 的语义与羽化

覆盖率沿用 WP-3C 的同一套数学（host：`engine/host/local_adjust.cpp`；桌面镜像：`desktop/src/shared/localAdjust.ts`；GPU 单源：`spk_view_local_linear.comp` / `layer2_linear.slang`）。本节点**不新增**形状求值器。

| kind | 公式 | 参考 |
| --- | --- | --- |
| `linear` | `t = ((x−x0)·dx + (y−y0)·dy)/len²`；`fe = clamp(feather, 0.02, 1)`；`w = smooth01((t−(1−fe)/2)/fe)`；`len² < 1e-9` 退化为 `x ≥ x0` 的硬分割 | `local_adjust.cpp:57-67` |
| `radial` | `aspect = w/h`；`rx = max(radius, 1e-3)`；`eff_ry = radiusY > 0 ? radiusY : rx/aspect`；`ry = max(eff_ry/aspect, 1e-5)`；旋转后 `d = hypot(lx/rx, ly/ry)`；`w = smooth01((1−d)/max(feather·0.5, 1e-3))` | `local_adjust.cpp:69-85` |
| `subject` | `edge = max(feather, 1e-3)·0.25`；`sdf` 为短边比例的有符号距离；`w = smooth01(0.5 + sdf/(2·edge))`；`invert → 1−w`；可选 refinement strokes 在 `w` 之上顺序作用 | `local_adjust.cpp:87-98`、`266-288` |
| `brush` | 每个 stroke 取 `max` 的 `smooth01((radius−dist)/max(feather·radius, 1e-4))`；`erase` 用 `w *= 1−covered`；最后 `invert` | `local_adjust.cpp:100-173` |
| `components` | 顺序折叠：并集 `a+b−a·b`（软 screen）、交集 `a·b`、差集 `a·(1−b)`；在主形状的 `invert` 之后、按数组顺序 | `local_adjust.cpp:318-345` |

羽化语义：**`feather` 是形状自身单位的过渡带宽度，`w` 是“该像素承受的曝光变化比例”**。`w = 0.5` 表示该像素恰好只承受 `ev/2` 档（线性曝光乘 `2^(ev/2)`），不是“把 `2^ev` 和 1 做线性插值”。这与真实暗房里遮挡物边缘部分遮挡曝光时间的物理一致。

硬边：`feather → 0` 时按上表的 floors 钳位（linear 0.02、radial 1e-3、subject 1e-3·0.25、brush 1e-4），保证不出现超出网格采样能力的阶跃；网格双线性采样把最陡的边限制在约一个网格单元内（`estimated`：full tier 4096 长边、33 MP 7028 宽时约 1.7 印相像素，来自 7028/4096 的算术）。

### 3.4 限幅与物理依据

**每层 `ev ∈ [−4, +4]`；像素总和 `ΔEV ∈ [−4, +4]`。** 依据（按 `AGENTS.md` §1.1 的出处优先级）：

1. **放大机自身的曝光控制范围**：`enlarger.print_exposure` 的 wire 范围是 `0.05 – 20`（`engine/src/core/params.cpp:85`），即 `log2(20/0.05) = 8.64` 档、单侧约 **±4.32 档**；桌面 UI 的映射 `printExposure(stops) = clamp(2^(−stops), 0.05, 20)`（`desktop/src/shared/params.ts:724-725`）。整台放大机的全局曝光也只能在 ±4.32 档内调，局部加光/减淡超过这个范围已经超出“印相曝光”这台仪器的量程。
2. **仓库既有的局部曝光约定**：`localAdjustments[].exposure` 的 wire 范围是 `[−4, +4]` EV（`engine/host/local_adjust.cpp:684`；`desktop/src/shared/localAdjust.ts:111-119`）。同一 UI 语言的局部曝光滑块就是 ±4 档。
3. **相纸可用影调范围**（`estimated`，见下）：用 ISO 6846 的构造（`D_min + 0.04` → `0.90·D_N`，以及 speed point `D_min + 0.60`）在仓库已随包发布的 Kodak Portra Endura 曲线上量得每通道 **ISO(R) = 97.2 / 123.5 / 117.4**，即 **3.23 / 4.10 / 3.90 档**（蓝/绿/红；由 `engine/resources/profiles/kodak_portra_endura.json` 的 `data.log_exposure`（−3…4，256 点）与 `data.density_curves` 直接计算）。一个 ±4 EV 的局部偏移已经足以把中灰推到相纸可用范围的两端，更大的值只会进入裁剪/平坦区。**把 B&W 相纸的 ISO 6846 构造施加到彩色负纸上是 `estimated`**，不是厂商对 Endura 的 ISO(R) 声明。

**为什么不用 Ilford 曲线算这个数**：`engine/resources_product/profiles/ilford_multigrade_iv_rc.json` 的 `metadata.version` 是 `feasibility-1`，自身声明是“FITTED to the sheet curves”；其存储的净密度幅度（`D_N ≈ 0.8686`，绿通道）与 metadata 里的 `dmax_over_base: 2.22` 并不一致，用这条曲线按 ISO 6846 算出的 ISO(R)（约 1.0–1.9 档）是**该可行性拟合的性质**，不是 HARMAN 数据表的 ISO R。因此本设计只把 Ilford 用于 A/B 的观感与相对曲线形状，不用它给限幅提供数值。数据表出处：HARMAN technology Ltd, “MULTIGRADE RC PAPERS Technical Information”, June 2019（该 profile 的 `metadata.datasource`；`engine/resources_product/NOTICE.md` 同一行）。

**数值稳定性**：`ev` 是有限 float；host 在双精度里求和并 clamp；kernel 对非有限输入直接失败（`SPK_ERR_USER`），不产生 NaN 像素。`Trap 6`（float16 下溢）与本节点无关：全链路 float32。

### 3.5 零值/缺省逐位恒等

| 情形 | 行为 | 证明方式 |
| --- | --- | --- |
| 无 `dodgeBurn` 字段 / `[]` | host 不注入；`dodge_burn_active_ == false`；调用点跳过本节点；**拓扑与改造前相同** | 改造前后同一 PV1/PV2 夹具的 RGBA16/TIFF16 字节哈希相等 |
| 所有层 `enabled:false` 或 `ev == 0` | 同上（host 判定为“无贡献”后清空 map） | 同上；另加 host 单测：setter 从未被调用 |
| 注入了 map，但某像素 `ev == 0` | kernel 走 `ev == 0` 分支，逐位复制三个通道 | kernel 单测：随机 log-exposure 缓冲区 + 全零/稀疏零 map，`memcmp(in, out)` 通过 |
| 像素落在可见画面外 | 采样返回 0 → 同上逐位复制 | kernel 单测：`u/v < 0` 或 `> 1` 的边缘像素 |
| `w == 0` 的像素 | host 网格该格为 0 → 同上 | host + kernel 联合单测 |
| PV1 | 不解析/不注入；像素逐字节等于改造前 | `spk_host_optical_dodge_burn` 的 PV1 用例 + 33 MP PV1 夹具哈希 |
| `ev != 0` 但 `w` 极小 | 只加一个很小的偏移；不是恒等（物理上确实有曝光变化） | 不适用恒等断言；由 A/B 指标覆盖 |

### 3.6 数值顺序与后端

- host：`double` 累加 → `clamp` → `float32` 网格；节点：`float32` 加法。
- 不依赖 FMA/融合；同一 `.comp` 在 Vulkan 1.0 与 1.2 上都要通过（`SPEKTRAFILM_VULKAN_API=1.0` 的 `_1_0` 变体，见 §7.1）。
- `spk_optical_dodge_burn` 是点态、确定性 kernel：不读 RNG，不受 `debug.deactivate_stochastic_effects` 影响。

---

## §4 掩膜覆盖率与“印相分辨率”栅格化

### 4.1 覆盖率来源（单一数学，不新增求值器）

- **形状数学**：`engine/host/local_adjust.cpp` 的 `linear_weight` / `radial_weight` / `subject_weight` / brush 路径 / `shape_weight` / `prepared_mask_weight`（行号见 §3.3 表）。dodge/burn 的 host 解析器 `parse_dodge_burn_layers()` 与 `parse_local_layers()`（`local_adjust.cpp:637-764`）并列，复用同一套 `number_field` / `bool_field` 钳位与 `LocalLayer`/`LocalComponent` 结构。
- **主体遮罩**：`engine/host/subject_mask.cpp` 的 `build_subject_mask` + SDF 网格；缓存键 `subject_mask_cache_key`（`engine/host/mask_handlers.cpp:101-104`）；来源视图 `ensure_subject_source`（`mask_handlers.cpp:110-197`）在 ≤1024 px 的显示编码视图上跑 ONNX/回退色度 matte。overscan 时 gate 被嵌入画布（`mask_handlers.cpp:140-179`），所以 SDF 在画布坐标里对齐。
- **桌面镜像**：`desktop/src/shared/localAdjust.ts` 的 `maskWeight`/`shapeWeight`（405-476）继续用于面板读数与单测；host 是权威。
- **范围限制不适用于本节点**（重要的架构约束）：`lumaLow/lumaHigh/lumaFeather`、`colorHue/colorTolerance/colorSaturation`、`grayscale`、`clarity`、`opacity` 在 `dodgeBurn` 层中**不读**（即使 sidecar 里有也忽略，保持前向兼容）。原因：这些限制需要读“该层调色之前/之后的像素亮度/色相”，而在印相曝光阶段像素是 `log10(H)`，画面尚未显影、扫描、Layer 2，根本不存在可定义的 `Y` 或 hue。把它们硬搬进来等于用未来的信息决定现在的曝光，违反因果性，也会让 `O` 叠加与渲染不一致。桌面 UI 因此**不提供**这些控件。
- **层数**：最多 16 层（与 `localAdjustments` 相同，`local_adjust.cpp:649-652`），超过即 `bad_request`。
- **未知 kind/op**：桌面宽容丢弃（与 `decodeLocalAdjustments` 一致，`localAdjust.ts:258-320`）；host 侧对 `kind`/`op` 非法值返回 `bad_request`（`local_adjust.cpp:661-670`、`729-739` 的既有行为）。

### 4.2 坐标空间

- **与 WP-3C 完全一致**：归一化在**渲染后画面**（crop、rotation、pair layout 之后）上，`engine/host/local_adjust.hpp:10-11` 与 `desktop/src/shared/localAdjust.ts:6-7` 都明确写了这一点；`HOST-PROTOCOL.md:509-513` 是活契约。
- 印相平面在 **view geometry 之前**，可见画面在 **view geometry 之后**。两者之间是 `spk::view::prepare_geometry` 的 crop/rotation/flip 重采样（`engine/src/pipeline/view_process.cpp:75-103`）。本节点必须做“可见画面 → 印相平面”的逆映射，才能让用户在裁剪后的画面上画的蒙版贴住画面内容（“mask follows the picture, not the sensor”）。
- **overscan / date back**：`desktop/src/shared/filmEdge.ts:37-45` 把用户 crop 放进 `source_geometry`（印相前），view geometry 为 identity。此时印相平面 = 含片边/齿孔的 canvas，可见画面 = 同一 canvas → **映射为恒等**；主体 matte 已嵌入 canvas，不需要在节点里再做 gate 数学。
- **half-frame pair**：PV2 已拒绝；本节点不涉及。

### 4.3 host 栅格化路径（逐像素 → 网格）

1. **解析**：host 在 `adjustments.opticalDodgeBurn` 上调用 `parse_dodge_burn_layers()`，得到与 `LocalLayer` 同构的数组（`exposure_ev` 复用、无 grade 字段）。PV1 不解析（§6）。
2. **是否激活**：`any(enabled && ev != 0)`。不激活 → 清空该 tier 的 map（若之前有），直接走原渲染路径。
3. **主体 matte**：若存在 `kind == "subject"` 的层，先走与局部调色相同的 `ensure_subject_source` + `build_subject_mask`（同一缓存键、同一 `subject_source_revision`）。matte 失败 → `engine_error`（“subject mask is unavailable”），**中止渲染**，不回退到全零（静默丢弃局部加光是比失败更糟的 bug）。
4. **网格尺寸**（可见画面坐标，单通道 float32）：
   - 复用 `approx_view_dimensions`（`mask_handlers.cpp:199-232`）的尺寸规则；长边取 **`min(4096, tier 印相长边)`**：
     - `live`：`io.preview_long_edge`（默认 1600，见 `engine.cpp:119-127`、`166-177`）；
     - `preview`：3400；
     - `full`：源长边，再与 4096 取小（导出路径的既有 4096 兜底，`export_handlers.cpp:524-527`）。
   - 网格只按**印相像素密度**采样，不跟请求显示尺寸放大：`request.long_edge` 更大时无额外信息，更小时由节点归一化采样，均不影响形状。
   - 高宽比来自同一 helper（含 overscan canvas 的宽高比）；网格不要求与印相平面像素一一对应，因为节点内是归一化双线性采样。
   - 若 overscan 布局尚未知（首次 film render 前 `spk_overscan_geometry` 返回 `valid:false`），`approx_view_dimensions` 退化为源尺寸比例；因为采样是归一化的，掩膜形状仍正确，只影响采样密度。第一次 film render 之后布局已知，下一次网格按 canvas 比例重建。
   - 为什么不是全分辨率：33 MP（7028×4688）的 float32 EV 平面是 **131.8 MB** 的 host→GPU 一次性传输 + 同尺寸 GPU 分配；4096 长边网格约 **44.8 MB**。WP-3C 的 GPU 局部调色已经采用“≤4096 近似网格 + GPU 双线性采样”的同一策略（`prepare_gpu_local_layers` 的 `approx_w/approx_h`）。这是与现有架构一致的取舍，不是新发明的近似。
5. **逐格求值**：对每个格中心 `(u,v) = ((x+0.5)/gw, (y+0.5)/gh)`，按 §3.3 的公式计算各层 `w_i`，`ev = clamp(Σ ev_i·w_i)`（double），写入 `float32` 网格。线性/径向/brush 与 components 全部复用 `prepared_mask_weight`；subject 用 `subject_weight`（SDF 双线性）。
6. **注入**：`spk::view::set_print_exposure_map(session, tier, grid, gw, gh)`（§5.3）。
7. **顺序**：host 在 `render_view`/`render_linear_print`/`render_export_view` 里按 `apply_snapshot(...)` → 解析/主体源 → 栅格化 → `set_print_exposure_map` → `spk::view::render` 的顺序执行；map 必须晚于 `apply_snapshot`（会话参数已就位），早于 render（本次印相就要采样它）。
8. **缓存**：网格缓存键 = `layers JSON + subject_source_revision + gw + gh`。仅当键变化才重算/重传；相同网格的 setter 是 no-op（不 invalidate 印相缓存）。

### 4.4 节点内采样（印相平面 → 可见画面）

`spk_view_geometry.comp:9-22` 的正向映射（可见画面 dest 归一化 `s` → 印相平面归一化 `uv`）：

```
p = s
if flips & 1: p.x = 1 − p.x
if flips & 2: p.y = 1 − p.y
turns == 1: p = (p.y, 1 − p.x)
turns == 2: p = (1 − p.x, 1 − p.y)
turns == 3: p = (1 − p.y, p.x)
px = (p.x − 0.5)·cw
py = (p.y − 0.5)·ch·aspect
uv = (cx + px·cos − py·sin, cy + (px·sin + py·cos)/aspect)
```

节点需要它的逆（印相平面 `uv` → 可见画面 `s`）：

```
qx = uv.x − cx
qy = (uv.y − cy)·aspect
px =  qx·cos + qy·sin
py = −qx·sin + qy·cos
p.x = px/cw + 0.5
p.y = py/(ch·aspect) + 0.5
inverse turns → p：
  turns == 1: p = (1 − p.y, p.x)   // 正向 p_after = (p.y, 1 − p.x)
  turns == 2: p = (1 − p.x, 1 − p.y)
  turns == 3: p = (p.y, 1 − p.x)   // 正向 p_after = (1 − p.y, p.x)
inverse flips → s:
  if flips & 1: p.x = 1 − p.x
  if flips & 2: p.y = 1 − p.y
```

- `aspect = print_h / print_w`（来自 `prepare_geometry` 的 `float(height)/width`，`view_process.cpp:92`）。
- 恒等情况（无 crop/rotation/flip）：`s = uv`，不执行上述步骤。
- 采样：`s` 在 `[0,1]²` 外 → `ev = 0`；在内则按 `spk_view_local_linear.comp` 的 `sampleMask` 约定
  `coord = clamp(s·vec2(gw,gh) − 0.5, 0, vec2(gw−1,gh−1))`，双线性。
- **测试要求**：对一组网格点做 `print → s → print` 往返，与 `spk_view_geometry` 的正向映射对拍，最大误差 `< 1e-4` 像素（`estimated` 初始门槛；实现时按 float32 实测调整并在报告里写明）。

### 4.5 `O` 叠加与 `mask_preview` 的一致性

- 桌面在画 `O` 叠加时，把选中的 `DodgeBurnLayer` 转成一个 grade 字段中性的 `LocalAdjustment`（形状字段同名），以 `adjustments.localAdjustments: [layer]` 调用既有的 `mask_preview`（`mask_handlers.cpp:243-269`）。`mask_coverage` 只读形状与 `enabled`（`local_adjust.cpp:766-792`），grade 字段不影响结果，所以**不需要新增 host 方法**。
- 因此 `O` 叠加、局部调色与印相加光/减淡共享同一套形状数学；三处显示的蒙版在形状上一致，只在量化精度上不同（`mask_preview` 是 ≤1024 px UNORM8，节点网格是 float32）。

### 4.6 分辨率/内存数字（算术，不是物理估算）

| tier | 网格长边规则 | 典型尺寸（3:2） | EV 平面 float32 |
| --- | --- | --- | --- |
| live | `min(4096, io.preview_long_edge)`，默认 1600 | 1600×1067 | ≈ 6.8 MB |
| preview | `min(4096, 3400)` | 3400×2266 | ≈ 30.8 MB |
| full | `min(4096, 源长边)` | 4096×2732 | ≈ 44.8 MB |

host 逐格求值成本是 `estimated`：live 约 1.7 M 格、full 上限约 11.2 M 格，单线程每层约 10–30 ms / 50–200 ms 量级；实现门禁必须实测并在完成记录里写真实数值（禁止把估算写成实测）。

---

## §5 Wire 与协议

### 5.1 Sidecar 字段（`desktop/src/shared/sidecar.ts` / `adjustments.ts`）

`Adjustments` 新增：

```ts
export interface DodgeBurnLayer {
  /** UI 标签与撤销/选择用；不参与像素。 */
  id: string;
  /** 与 LocalMaskKind 同集合：linear | radial | subject | brush。 */
  kind: LocalMaskKind;
  /** 缺省 true；false 时贡献 0，O 叠加为空。 */
  enabled?: boolean;
  /** 用户重命名；host 忽略。 */
  name?: string;
  /** 与 LocalAdjustment 同名同义。 */
  invert?: boolean;
  x0: number; y0: number; x1: number; y1: number;
  cx: number; cy: number; radius: number;
  radiusY?: number;
  angle?: number;
  /** 与 LocalAdjustment.feather 同名同义。 */
  feather: number;
  /** brush 笔画或 subject 的追加/擦除细化，schema 同 BrushStroke。 */
  strokes?: BrushStroke[];
  /** 最多 4 个布尔组件，schema 同 LocalMaskComponent。 */
  components?: LocalMaskComponent[];
  /** 相纸净曝光变化，stops；负=减淡，正=加光；−4..+4；缺省 0。 */
  ev: number;
}
```

- `Adjustments.dodgeBurn?: DodgeBurnLayer[]`，缺省 `[]`；`ADJUSTMENTS_DEFAULT.dodgeBurn = []`。
- `isNeutral()`（`adjustments.ts:149-170`）追加 `(a.dodgeBurn?.length ?? 0) === 0`，否则一个只有加光/减淡的配方会被判成 neutral 而跳过渲染/标记。
- **sidecar 版本不升**：字段是附加的、可缺省的；旧版读取时由 `preserveUnknownNested`（`sidecar.ts:322-353`）保留未知字段，不丢数据。
- **宽容解码**：新增 `decodeDodgeBurn(raw)`，规则同 `decodeLocalAdjustments`（`localAdjust.ts:258-320`）：非法 kind 丢弃该层、几何 `clamp` 到与 `LocalAdjustment` 相同的范围、`ev` clamp 到 ±4、最多 16 层、未知字段保留。
- **剪贴板**：`schema/params.schema.json` 的 `clipboard` 增加可选组
  `"printDodgeBurn": { "default": false, "paths": ["adjustments.dodgeBurn"] }`（与 `localMasks` 同为 opt-in，`schema/params.schema.json` 的既有风格；`scripts/gen-schema.mjs:31-37` 会生成 `CLIPBOARD_GROUPS`/`DEFAULT_CLIPBOARD_GROUPS`）。改 schema 后必须跑 `node scripts/gen-schema.mjs` 并提交 `engine/src/core/params_schema_generated.hpp`、`desktop/src/shared/params.generated.ts`、`desktop/agent/schema.generated.ts`（`gen-schema.mjs:85-103` 的漂移检查）。
- **i18n**：新增 keyed 文案进 `assets/i18n/en.json` 与 `assets/i18n/zh-Hans.json`（仓库双语 SSOT，见 `AGENTS.md` §2）。
- **不写入** `adjustments.local`：两种层形状相同但语义/阶段不同，绝不混用同一个数组。

### 5.2 Host wire（`desktop/src/host/*` → `engine/host/*`）

- `wireAdjustments`（`adjustments.ts:172-183`）把 sidecar 的 `dodgeBurn` 映射为 host 的 `adjustments.opticalDodgeBurn`；所有跨 host 的载荷都必须过这一个函数（该函数注释明确说“发送错误的 key 会被 host 静默忽略”）。
- 接受该字段的 host 方法：`render_view`、`render_linear_print`（以及 `prepare_linear_view` 的同一 `adjustments` 请求对象）、`export_frame`、`render_proof`。它们都最终走 `spk::view::render`（§4.3 第 7 步），所以只有一条印相注入路径。
- 不接受的路径：`render`（legacy）、`render_source`、`preview_stock_lut`。有 active map 时 host 返回 `bad_request` / `engine_error`，桌面不会在存在加光/减淡层的文档上调用它们。
- 试片台（print-stock preview）在有加光/减淡层时改走 `render_view`（完整印相）或禁用 LUT 预览；**绝不**显示一张未加光/减淡的近似图（否则维护者看到的试片与实际导出不一致）。
- **capability**：`hello.view_options += "optical_dodge_burn"`（`engine/host/main.cpp:257-258` 的 `view_options` 数组）。桌面在 `hello` 未声明时隐藏本段并给出“host 不支持”的禁用态；旧 host 只读、保留 sidecar 字段（与 `no_film`/`export_intent` 的 `view_options` 协商同策略，`HOST-PROTOCOL.md:327-345`）。

### 5.3 host↔engine 注入（内部 `spk::view` API，不新增公共 C ABI）

在 `engine/src/pipeline/view.hpp`（内部 C++ 边界，非 `spk_engine.h`）新增，形态与 `set_retouch_patches`（`engine.cpp:3916-3963`）一致：

```cpp
// One float32 EV grid per tier, in the visible frame's normalised coordinates.
// `ev == nullptr || gw == 0` clears the tier's map. The engine keeps a persistent
// GPU copy; the next print of that tier samples it between print_exposure and
// print_curves. Returns false with a message on any invalid input.
bool set_print_exposure_map(spk_session* session, const char* tier,
                            const float* ev, uint32_t gw, uint32_t gh,
                            std::string& error);
```

- 校验（全部在 GPU 操作之前）：
  - `session`/`tier` 合法（`live|preview|full`）；
  - `gw, gh ∈ 1..8192`；`gw*gh` 不溢出；`ev != nullptr` 时长度必须恰好 `gw*gh`；
  - 所有值有限（`std::isfinite`）；host 侧已 clamp 到 ±4，engine 侧仍拒绝非有限值（防御式，不静默）。
  - 失败返回 `SPK_ERR_USER`，错误串进 host 的 `bad_request`/`engine_error`；**不改变**原有 map。
- 存储：`spk_session` 每 tier 一个 `{gpu::BufferRef ev; uint32_t gw, gh;}`（`engine.cpp:315-335` 的 `TierState` 增补）；`spk_close`/session 释放时随之释放。
- **缓存失效**：setter 若与现有网格字节相同 → no-op；否则替换 buffer 并 `session->tiers[tier].view_print = Image{}`（`engine.cpp:327-328`），保留 `negative`/`has_negative`，所以底片不重跑、颗粒不重掷（Trap 1）。
- **per-run 挂接**：`spk::view::render`（`engine.cpp:2223+`）在 `run_print_for` 之前，用当前 `request.geometry` 与**印相平面尺寸**（`negative.w/h`；印相链保尺寸，与随后 `process()` 里的 `print.w/h` 相同）调 `spk::view::prepare_geometry`（`view_process.hpp`，`m_prepare_linear_view` 已在用）得到 7 个几何参数 + `turns/flips`，再调用 `Pipeline::set_print_exposure_map(...)`；`Pipeline` 每次只借用 session 的 buffer，不拥有它。这样参数变更导致 `Pipeline` 重建时，下一次 print 会自动重新挂接。
- **legacy 路径拒绝**：`spk_render`/`spk_reprint`（`spk_engine.h:261-263`）没有 view geometry，遇到 active map 返回 `SPK_ERR_USER`；这是有意的“宁失败不静默”。
- **`spk_preview_stock_lut`**：有 active map 的 tier 返回 `SPK_ERR_USER`（或 host 不调用）；LUT 近似无法表示曲线前调制。
- 公共 C ABI（`engine/include/spektrafilm/spk_engine.h`）**不变**；`API-SPEC-callable-render-service.md` 不需要新章节。`desktop/src/shared/protocol.ts` 的 `view_options?: string[]` 与 `methods?: string[]` 已是开放字符串数组，**无需改类型**；但 `desktop/HOST-PROTOCOL.md` 必须记录 `adjustments.opticalDodgeBurn`、字段表与 `optical_dodge_burn` capability（AGENTS §1.3 第 1 条）。

### 5.4 桌面端 UI 契约（蒙版页）

- 位置：`desktop/src/panels/rail/masks/MasksAndFrameTab.tsx` 中的 `LocalAdjustmentsSection`（63 行起）之后，新增 `OpticalDodgeBurnSection`。理由：画布手柄、`O` 叠加、主体 matte 与笔刷交互都在蒙版页；把同一套交互复制到“胶片与冲印”页会分叉交互代码。
- 可见性：`renderProcessVersion(...) >= 2`（复用 `linearPipeline`，`MasksAndFrameTab.tsx:81`）**且** `hello.view_options` 含 `optical_dodge_burn` **且** 非 half-frame pair。
- 控件：
  - 列表：与局部蒙版同构的层列表（眼睛、重命名、删除、选择）；新增按钮 4 个（直线/径向/主体/背景/笔刷按既有规则），`data-testid` 建议 `dodge-burn-add-linear|radial|brush|subject|background`、列表 `dodge-burn-list`、EV 滑块 `dodge-burn-ev`、开关 `dodge-burn-enabled-*`、删除 `dodge-burn-remove-*`、重命名 `dodge-burn-name-*`。
  - EV 滑块：`ScrubSlider`，`range={[-4, 4]}`，`snap={0.05}`，`format={signed(0)}`，`onChange` 更新草稿、`onCommit` 提交（沿用 `local-exposure` 的 `onChange`/`onCommit` 模式，`MasksAndFrameTab.tsx:398-406`）。
  - 不显示：`opacity`/`grayscale`/luma/color 范围/`clarity`（§4.1）；不显示 `contrast/saturation/...`。
  - 手柄与 `O` 叠加：复用现有 `editShapeMask`/`editBrushMask`/`selectLocalMask`（`session.ts:265`、`MasksAndFrameTab.tsx:147-165`）——拖拽时只更新画布局部草稿，松手提交一笔撤销（WP-3C 既有热路径规则，`AGENTS.md` §5 “高频热路径零抖动”）。
- 撤销：新增/删除/眼睛/重命名/EV 提交各走一笔独立撤销（`setAdjustments` + `undoBoundary`，`session.ts:1970`；与 WP-3C 的 `local` 操作同模式）。
- 渲染触发：`setAdjustments((a) => ({...a, dodgeBurn: ...}))` 会调度一次渲染；因为这是**印相**变化，不是 Layer 2 局部调色，host 必须重跑该 tier 的印相（不是零成本 WebGPU 局部调整）。因此：
  - EV 滑块用 `onCommit` 提交（拖拽期间不逐帧重打印）；
  - 手柄拖动沿用“草稿 + 松手提交”；
  - 预览期间的 generation/过期帧丢弃仍由既有 `renderScheduler`/`sessionRuntime` 处理，不需要新机制。
  - 性能目标（`estimated`）：一次 live tier 重打印由 `render_linear_print` 承担；33 MP full 只在导出时发生。实现完成后在真机记录 live 重打印耗时与 full 导出增量。
- `window.__CLEARROLL_TEST__`：`getState()` 增加 `dodgeBurn` 层数与 `ev` 的只读序列化；`getFullSidecar()` 已覆盖 sidecar 字段。`desktop/src/app/testBridge.ts` 增加 `dodgeBurnLayers()`（或复用 `getState()`），供 Playwright 断言。
- `desktop/agent/`：CLI/MCP 的参数 schema 由 `schema/params.schema.json` 生成；若新增剪贴板组，`schema.generated.ts` 同步。工具面是否需要一条 `dodge-burn` 命令由实现任务决定（最小要求：侧车可读、`getState` 可读）。

### 5.5 错误与退化处理（冻结表）

| 条件 | 归属 | 行为 |
| --- | --- | --- |
| `dodgeBurn` 缺失/`[]` | host | 不注入；原路径；逐位恒等 |
| PV1 | host | 不解析、不注入；像素不变 |
| 未知 `kind`/`op`（sidecar） | desktop | 该层丢弃（宽容解码，与 `decodeLocalAdjustments` 一致） |
| 非法 `kind`/`op`（直接发给 host 的 wire） | host | `bad_request` |
| 层数 > 16 | host | `bad_request` |
| `ev` 非数字/非有限 | desktop/host | 桌面 clamp；host `bad_request`（不静默清零） |
| `ev` 超 ±4 | desktop/host | clamp（与既有滑块一致） |
| 网格 dims 0 / > 8192 / 长度不符 | host/engine | `bad_request`；不改变既有 map |
| 网格含 NaN/inf | engine | `SPK_ERR_USER`；不改变既有 map |
| subject matte 构建失败 | host | `engine_error`（“subject mask is unavailable”）；中止渲染，不退全零 |
| 有 active map 的 legacy `render`/`render_source`/`preview_stock_lut` | host | `bad_request`/`SPK_ERR_USER` |
| Cineon / DI 导出 | host | `bad_request`（印相侧效果没有相纸曲线可走） |
| half-frame pair | desktop | 本段禁用并显示既有“半格配对不可用”文案 |
| minilab 配对 / DI / `scan_film` | engine/desktop | 结构上无本节点；桌面在对应模式下禁用本段 |
| `no_film` | desktop/host | 不注入；本段禁用 |
| 旧 host 无 capability | desktop | 隐藏本段；sidecar 字段保留；不假装生效 |

---

## §6 PV1 / PV2 与作品保护

### 6.1 PV1 不得改变像素

- 请求 `process_version: 1` → host `request_process_version` 返回 `Encoded`（`host_context.cpp:47-57`）；host 的 PV1 路径**不解析** `opticalDodgeBurn`、**不调用** `set_print_exposure_map`；桌面在 `renderProcessVersion < 2` 时隐藏本段。
- 结果：PV1 的渲染像素与改造前逐字节相同。PV1 的 `localAdjustments` 旧字段行为也不变（WP-3C 的锁定）。
- 门禁：
  - `spk_host_optical_dodge_burn`：构造 PV1 会话 + 带 `dodgeBurn` 的请求，断言 setter 调用计数为 0、输出与基线哈希相同；
  - 33 MP PV1 夹具（现有 `process-version` / `wp-3c` 类夹具）在改造前后哈希相等。

### 6.2 PV2 缺省与旧作品

- 旧 PV2 sidecar 没有 `dodgeBurn` → 解码为 `[]` → 不注入 → 与改造前逐位相同（引擎/宿主既有 PV2 基线）。
- 新 sidecar 写入 `dodgeBurn` 后，PV1 打开：字段保留、像素为 PV1 基线；切到 PV2：应用；再切回 PV1：仍为 PV1 基线。与 WP-3C “老作品不会因为新控件而变”同一策略。
- 不需要提升 `schemaVersion`（附加可选字段）；也不需要 `processVersion` 升级：dodge/burn 本身就是 PV2-only 的附加能力，不改变 PV2 既有字段的数学。

### 6.3 缓存与确定性

- 本节点无 RNG、无空间滤波，确定性。
- 仅改 `dodgeBurn` → 只失效该 tier 的印相缓存，不失效底片；颗粒不重掷（Trap 1 的对照要求）。
- 改相纸 → `Pipeline` 重建、`refresh_print_constants` 重算；map 由 session 持有并在下一次 print 重新挂接；同一 EV 网格用于新相纸（网格与相纸无关）。
- 改 crop/rotation → 只改变引擎侧逆仿射（每次 render 重算）与网格宽高比；EV 值不变，但网格缓存键含 `gw/gh`，所以会重算。

---

## §7 验收与门禁

> `AGENTS.md` §6 要求每次交付写清“做了什么/没做什么/维护者怎么核对”，并给出真实数字。以下每条都给出判据；实现完成后必须在完成记录里填真实通过数与实测值。Trap 26：只看退出码不算通过，必须核对实际执行的测试数。

### 7.1 引擎

1. **新 kernel 单测** `engine/tests/gpu_vulkan_dodge_burn.cpp`，注册进 `engine/CMakeLists.txt:469` 的 `foreach(probe ...)`（新增 `dodge_burn`），并在 `engine/CMakeLists.txt:482-486` 旁新增 `spk_vulkan_dodge_burn_1_0`（`SPEKTRAFILM_VULKAN_API=1.0`）。→ **+2 个 CTest**。
   - 数值：45×31（或 8×8）合成 log-exposure 平面 + EV map `{0, +0.5, −1, +4, −4}`，断言 `out == in + ev·log10(2)`，最大绝对误差 `< 1e-5`（float32；`estimated` 初始门槛，实测后可收紧/记录）。
   - 零值：全零 map、稀疏零、画面外像素 `memcmp(in, out) == 0`。
   - 边界：map 含 NaN/inf、dims 不匹配 → 明确失败（不是静默跳过）。
   - 仿射：`print → view → print` 往返与 `spk_view_geometry` 正向对拍，最大误差 `< 1e-4` 像素。
2. **印相级单测**（可并入上面或新增）：一段 32 级中性 ramp，对整幅 +2 EV 加光，断言输出密度等于 `print_curve(logE + 2·log10 2)`（CPU 参考用 `baked_.print_curve_*` 同样的表），最大密度误差 `< 1e-4`；同时断言肩部局部斜率下降（不是线性提亮）。这直接证明“沿 H&D 曲线自然滚落”。
3. **进度/节点数**：激活时 `SPEKTRAFILM_NODE_TIMINGS=1` 出现 `printing.expose.optical_dodge_burn`；`progress` 的总节点数 +1；未激活时不出现。
4. **CTest 总数**：基线 **93/93**（本工作树实测，见 §8.1）。实现后预期 **96/96**（+2 engine +1 host）；以实际为准并写进完成记录。

### 7.2 宿主

新增 `engine/tests/host_optical_dodge_burn.cpp`，注册于 `engine/host/CMakeLists.txt`（与 `spk_host_local_adjust` 同一模式，216-230 行附近）。→ **+1 个 CTest**。

断言：

- 解析：合法层；未知 kind 丢弃/`bad_request` 的约定；`ev` clamp；>16 层 `bad_request`；缺字段 = 空。
- **PV1 不调用 setter**（计数器/伪 session），PV1 导出哈希等于基线。
- 网格确定性：同一层集 + 同一 matte revision，单线程与 N 线程（或两次运行）网格字节相同；尺寸符合 §4.3 规则。
- subject 失败 → `engine_error`，不是全零。
- setter 校验：tier 名、0 维、>8192、长度不符、非有限 → `bad_request`；失败不改变既有 map。
- 缓存：相同网格 → 不 invalidate（`print_cached` 保持）；变化 → 重打印且 `print_cached == false`。
- `spk_host_local_adjust` 既有用例不变（WP-3C 无回归）。

### 7.3 桌面

- Vitest：
  - sidecar round-trip：`dodgeBurn` 编解码、缺省 `[]`、未知嵌套保留、旧 sidecar 无字段；
  - `wireAdjustments` 输出 `opticalDodgeBurn`（参照 `desktop/src/host/view.test.ts` 的映射断言）；
  - `isNeutral` 含 `dodgeBurn`；
  - clamp（`ev`、几何、层数）；
  - PV1 隐藏本段；capability 缺失隐藏；
  - `mask_preview` 请求参数构造（形状字段）；
  - 四个新增/删除/眼睛/重命名各一笔撤销；
  - `data-testid` 存在性。
- Playwright（`desktop/tests/e2e/dodge-burn.spec.ts`，可用 mock host 做 UI 接线，真机 A/B 在 §7.4）：
  - 新建径向加光层 → `window.__CLEARROLL_TEST__.getState()` 可见；
  - `O` 叠加只请求一层且 canvas 有绘制；
  - 删除 → `Ctrl+Z` 恢复；
  - 切 PV1 → 本段隐藏且 `sidecar.adjustments` 不变（与 WP-3C 的 PV2 测试同策略）。
- 门禁命令：`npm run check`（typecheck + eslint + arch `--strict` + knip + vitest）；若改 schema，`node scripts/gen-schema.mjs` 后再跑一次并提交生成文件；若改 agent 契约，`npm run build:agent`。Rust 预计不改；若改，`cd desktop/src-tauri && cargo test --locked`。
- 仓库卫生：`node scripts/check-versions.mjs`、`node scripts/check-hygiene.mjs`、`node --test scripts/guardrails.test.mjs`（本工作树已实测全绿，见 §8.4）。

### 7.4 33 MP A/B 量化证据

**样张**：维护者的一张真实逆光人像 RAW（33 MP 级；仓库既有 A7 IV 7028×4688 夹具）。全程隔离：`CLEARROLL_TEST_DATA_DIR`、临时 `APPDATA`/`LOCALAPPDATA`/`WEBVIEW2_USER_DATA_FOLDER`，不触碰真实图库（Trap 24/35）。

**配方**（只改机制、不改其它）：

- `R-A`：`localAdjustments` 径向 `exposure: +2`（后期局部曝光，WP-3C）。
- `R-B`：`dodgeBurn` 径向 `ev: +2`，几何/羽化与 R-A 完全相同（光学加光）。**默认 minilab 对（Portra 400 + Portra Endura）会整帧从合格表切到物理链；要隔离机制，R-A/R-B 必须固定在同一物理链（`SPK_V2_REFERENCE_OPTICAL=1`）或改用非 minilab 对**（§7.4 第 6 条、§0.1 E.6）。
- 同一 Portra 400 + Portra Endura；再把 R-B 换成 Ilford Multigrade IV RC 一次（两相纸 A/B）。

**导出**：full tier TIFF16（ProPhoto，既有导出路径）+ 一组 `render_linear_print` live 印相用于快速 diff。

**指标**（由实现任务写成可复跑的脚本；优先 numpy-free 或明确声明需要 venv with numpy）：

1. 掩膜内 `|A−B| ≥ 2/255` 的像素比例（目标 `> 1%`，`estimated` 验收目标，不是物理值）；
2. 掩膜内高光裁剪像素数（`≥ 0.98` 线性）：B ≤ A（B 把高光压回相纸肩部）；
3. 掩膜内局部对比（高通 std）：B 的高光端低于 A（肩部压缩）；
4. 32 级 ramp 的 `D vs logE` 与相纸曲线平移对拍（§7.1 第 2 条），这是最硬的物理证据；
5. 两相纸的 B 导出哈希不同（Endura vs Ilford），且各自与 R-A 不同。
6. **掩膜外整帧差异（minilab 对切换物理链）**：`minilab_active_` 的 film/paper 对在 active map 时从合格表切到物理放大机链（§0.1 E.2），整幅印相的数值基础随之改变，**掩膜外**也会出现差异。这不是局部效果，必须量化并写进 A/B 报告：
   - 基线 **(a)**：同一 33 MP minilab 对配方，不带任何 `dodgeBurn`（合格表路径）；
   - 测试 **(b)**：同一层、同一几何，`ev` 非零（物理链路径）；
   - 对照 **(b0)**：`dodgeBurn` 层存在但 `ev = 0`（或 host 已清空 map）；(b0) 必须与 (a) 逐字节相同，证明只有 active map 才切链。
   - 掩膜定义以该 tier 的 EV 网格为准：`ev != 0` 为掩膜内，`ev == 0` 为掩膜外（节点就是在这个网格上采样，与渲染一致）；同时附上几何 `mask_preview` 的覆盖率作参考。
   - 对 `|Δ| = |b − a|` 逐像素（16-bit codes）在掩膜内/外**分别**报告：像素数、`mean|Δ|`、P50、P95、P99、max，以及 `|Δ| > 1 / 2 / 4 / 8 / 16 / 32` codes 的比例（并给出 /257 的 8-bit 等价值）。
   - **默认 minilab 对（换链）不设数值通过阈值**：换链是已知代价；必须报告分布 + 差异图 + 维护者签字。t4 已在 96×64 live 实测该代价（§0.1 E.6：全图 p99 8572、掩膜外样本 p99 8887、max 8963，16-bit code）。
   - **隔离机制 A/B**（R-A/R-B 固定在同一物理链 `SPK_V2_REFERENCE_OPTICAL=1`，或改用非 minilab 对）：临时预算（**`estimated`**，不是物理值）掩膜外 P99 ≤ 4/255（8-bit 等价）、max ≤ 24/255；t4 的非 minilab 对照掩膜外逐字节相同、相对无 map 仅 ≤1 code，说明机制本身局部；超出预算时报告必须附差异热图/分区表并请维护者签字。
   - 报告还要给出 (a)/(b) 的整图哈希与 (b0)==(a) 的断言，避免“掩膜外变化”被误当成局部效果或缓存问题。

所有阈值都是**验收目标**，不是实测值；完成记录里必须写实测数字。`engine/tools/film_ab_review.py` 依赖 numpy（本机 `py -3` 未安装，见 §8.3），实现任务必须写明所用 Python 环境或提供无 numpy 的替代脚本。

**维护者目视**：

- 提供 R-A / R-B 全图与 100% 局部裁切、两相纸对比；预期：B 的高光里有肩部细节（不是简单变亮）、减淡区的暗部有趾部分离；两相纸的滚落不同。
- minilab 对：同时看**掩膜外整帧**；默认对的合格表→物理链换链是已知代价（§0.1 E.6 的 96×64 实测分布），不是 dodge 的 EV 效应；若掩膜外差异明显，先看 A/B 报告的 `|Δ|` 分布与差异图，再决定是否接受（默认对不设数值阈值；隔离 A/B 的预算见第 6 条，`estimated`）。
- 维护者确认前，roadmap 台账 `WP-3E` 行保持 `[ ] 待开工`（`2026-12-10-clearroll-evolution-roadmap.md:131`），本文件不改台账。

### 7.5 维护者核对命令

```powershell
# 1) 打开导出的 A/B：R-A 为后期局部曝光，R-B 为光学加光；两张都是 TIFF16。
#    对比 100% 高光区：R-B 应保留肩部层次，R-A 更接近线性变亮/裁剪。
# 2) 换 Ilford Multigrade IV RC 重导 R-B，确认与 Endura 的滚落/反差不同。
# 3) PV1：把同一 sidecar 的 processVersion 切回 1，重导，确认与未加该功能的基线逐字节相同。
```

---

## §8 构建与验证命令（本工作树已实测）

> 工作树：`<checkout>`。依赖复用 `..\main\build\deps`，不复制、不修改 `main`。以下命令均在本工作树实测通过；`main` 工作树（WP-3D）未被触碰。
>
> 注意（`AGENTS.md` §3）：第 1 条脚本必须在**当前** `pwsh` 会话里直接调用，不要用 `pwsh -File` 传数组参数。

### 8.1 引擎 + 宿主构建（configure + 编译 + CTest）

```powershell
Set-Location (git rev-parse --show-toplevel)
$d = '..\main\build\deps'
$extra = @("-DSPEKTRALAB_CODECS_DIR=$d/export-codecs", "-DSPEKTRALAB_NASM=$d/export-codecs/nasm-2.16.03/nasm.exe")
& .\engine\build-windows.ps1 -HostBuild -Jobs 8 `
  -VulkanIncludeDirectory "$d\Vulkan-Headers\include" `
  -GlslangExecutable "$d\glslang-16.7.0\bin\glslang.exe" `
  -LibRawSourceDirectory "$d\LibRaw-0.22.3" `
  -InputCodecPrefix "$d\input-codecs\install" `
  -LensPrefix "$d\lens-codecs\install" `
  -ExtraConfigureArguments $extra
```

**实测**（2026-12-11，本工作树）：退出码 `0`；`build/windows/toolchain.json` 的 `status = passed`、`ctest_passed = true`；产物 `build/windows/engine/spektrafilm_engine.dll`（3,523,415 B）与 `build/windows/engine/host/clearroll-host.exe`（21,268,891 B）。

**这一步证明**：隔离工作树能在只读复用 `main/build/deps` 的前提下完成 MinGW + Vulkan 配置、GLSL→SPIR-V、引擎 DLL、CTest 测试目标与 `clearroll-host.exe` 的完整构建；WP-3E 之后新增的 `.comp`/节点/测试会走同一条命令。脚本末尾会自动跑 CTest；要单独复跑用下一条。

### 8.2 引擎 CTest（单独复跑）

```powershell
Set-Location (git rev-parse --show-toplevel)
ctest --test-dir build\windows --output-on-failure
```

**实测**：`100% tests passed out of 93`；`Total Test time (real) = 234.18 sec`。基线 93/93。

**这一步证明**：现有引擎/宿主门禁全绿（Trap 26：必须核对通过总数，而不是只看退出码）。WP-3E 实现后预期 96/96（+`spk_vulkan_dodge_burn`、+`spk_vulkan_dodge_burn_1_0`、+`spk_host_optical_dodge_burn`），完成记录写实际值。

### 8.3 桌面端

```powershell
Set-Location (Join-Path (git rev-parse --show-toplevel) 'desktop')
npm ci --prefer-offline --no-audit --no-fund
npm run check          # typecheck + eslint + arch(--strict) + knip + vitest
```

**实测**：
- `npm ci --prefer-offline --no-audit --no-fund`：`added 296 packages in 57s`，退出码 `0`。npm 11 给出 `esbuild@0.28.2` 的 install-script 提示，但 `npm run check` 仍通过（esbuild 的平台二进制来自可选依赖）。
- `npm run check`：退出码 `0`；`tsc` 三套配置通过；`eslint --max-warnings 0` 通过；`arch-check: clean (176 files, 9 rules)`；`knip` 通过；`vitest` **148 个文件通过 / 1 跳过，969 项通过 / 2 跳过**（12.47 s）。

**这一步证明**：隔离工作树的桌面依赖可安装、类型/风格/架构/死代码/单测门禁全绿；WP-3E 的 sidecar/protocol/panel 改动能用同一条命令验证。

### 8.4 仓库卫生（改 schema / 生成文件时必跑）

```powershell
Set-Location (git rev-parse --show-toplevel)
node scripts/check-versions.mjs      # Version check OK: all 7 locations match 3.5.0
node scripts/check-hygiene.mjs       # Hygiene check OK: scanned 1354 tracked files, 0 issues
node --test scripts/guardrails.test.mjs   # 4 pass / 0 fail
```

**实测**：三条命令均退出码 `0`（数字见上）。**这一步证明**：本工作树没有版本号/卫生/守卫回归；新增文件不会破坏仓库门禁。

### 8.5 未在本轮跑的命令（诚实记录）

- `desktop/src-tauri` 的 `cargo test --locked` / `cargo clippy`：WP-3E 设计上不改 Rust；实现任务若需要才跑。
- `desktop/scripts/live-verify.mjs` / Playwright 真机套件：本机缺少 33 MP 样张与真机桌面会话时不能宣称通过；由实现任务在维护者机器上跑。
- `engine/tools/film_ab_review.py`：本机 `py -3` 无 numpy，**未跑**；实现任务必须写明 Python 环境（venv with numpy）或提供无 numpy 的 A/B 指标脚本。
- `parity_upstream.py`：本节点改变的是 PV2 的新行为，不改 PV1 上游路径；若实现触碰到既有上游共享 kernel/常量，必须补跑（当前设计不触碰）。

---

## §9 物理数值与出处（逐条）

> `AGENTS.md` §1.1：每条曲线/密度/PSF/滤色片要么有出处，要么不准合入；估算必须显式标 `estimated`。下表把本设计用到的每个数值单独列出。

| # | 数值/主张 | 值 | 出处 | 状态 |
| --- | --- | --- | --- | --- |
| 1 | ΔEV 定义 | `ΔEV = log2(H'/H)` | log2 曝光定义 | 定义 |
| 2 | log10 换算因子 | `log10(2) = 0.3010299956639812` | 数学常数 | 定义 |
| 3 | 相纸曲线 log 曝光轴 | `−3.0 … +4.0`，256 点，步长 `0.027450980392156765`（log10） | `engine/resources/profiles/kodak_portra_endura.json` 的 `data.log_exposure` | 随包数据（spektrafilm profile，CC BY-SA 4.0） |
| 4 | 相纸 H&D 曲线 | `density_curves`（256×3）与 CDF 拟合 | 同上 `data.density_curves` / `density_curves_model` | 随包数据 |
| 5 | ISO 6846 的构建 | 低端 `D_min + 0.04`、speed point `D_min + 0.60`、高端 `0.90·D_N`（`D_N = D_max − D_min`）；`ISO(R) = 100·(log10 H_S − log10 H_T)` | ISO 6846:1992 的公开定义（Dektronics 的 paper-profile 文档与 Photrio 讨论对标准的复述）；仓库自身已有“ISO 6846-style boundaries”：`engine/src/core/latitude_fit.hpp:54-57`（高光 90 %、阴影 0.04 密度），`latitude_fit.cpp:72-100`；`API-SPEC-callable-render-service.md:708-712` 的 `spk_scene_latitude` | 标准定义 |
| 6 | Portra Endura 每通道 ISO(R) | 117.4 / 123.5 / 97.2（3.899 / 4.103 / 3.230 档，红/绿/蓝） | 用 #5 的构造在 #3/#4 的随包曲线上直接计算（本文件作者计算，可复跑：读 JSON 的 `log_exposure` 与 `density_curves`，线性插值求 `D_min+0.04`、`0.90·D_N` 的 logE） | **estimated**：把 B&W 相纸标准施加到彩色负纸 |
| 7 | 全局印相曝光范围 | `enlarger.print_exposure ∈ [0.05, 20]` = −4.32…+4.32 档 | `engine/src/core/params.cpp:85`；`desktop/src/shared/params.ts:724-725` | 仓库既有 wire/UI 契约 |
| 8 | 局部曝光范围 | `localAdjustments[].exposure ∈ [−4, +4]` EV | `engine/host/local_adjust.cpp:684`；`desktop/src/shared/localAdjust.ts:111-119` | 仓库既有契约 |
| 9 | Ilford Multigrade IV RC 数据 | `metadata.version = feasibility-1`；`datasource` = HARMAN “MULTIGRADE RC PAPERS Technical Information”, June 2019；拟合曲线、`dmax_over_base: 2.22`、`log_exposure_origin` 说明 | `engine/resources_product/profiles/ilford_multigrade_iv_rc.json` 的 `metadata`；`engine/resources_product/NOTICE.md` 的 `ilford_multigrade_iv_rc.json` 行 | **可行性拟合**；不用于限幅数值 |
| 10 | 本节点不引入任何新的物理常数 | — | — | — |
| 11 | 网格长边/内存（≈6.8/30.8/44.8 MB） | 由 §4.3 规则与 3:2 尺寸算术得出 | 算术 | 算术（不是物理值） |
| 12 | host 栅格化耗时量级 | 10–30 ms / 50–200 ms 单线程（live / 4096 上限） | 本文件估算 | **estimated**，实现门禁必须实测并写真实值 |
| 13 | 硬边最陡 ≈1.7 印相像素 | `7028/4096` | 算术 | 算术 |

**没有出处、因此不写进本设计的项**：任何“Endura 的实际 ISO(R) 声明值”、任何“Ilford 的实际 Dmax/ISO(R) 数值”（profile 是拟合）、任何“人眼可辨”的阈值、任何未标注的颗粒/PSF/滤色片数值。

---

## §10 并行拆分与写入面（给三个实现任务）

> 依赖顺序：本契约（`t1`）→ engine 节点/注入 + host 栅格化/协议 可并行 → desktop UI/协议 → 集成与 33 MP A/B。共享 task 的写入面应保持不重叠；`engine/src/pipeline/pipeline.cpp` 在本分支由 WP-3E 独占（本工作树从 `main` 隔离，且不触碰 `main` 工作树）。

### 10.1 engine

- `engine/src/pipeline/pipeline.hpp` / `pipeline.cpp`：§2.5 的节点、setter、两条分支、融合条件、`node_count_`/进度、`Timer`。
- `engine/src/shaders/vulkan/spk_optical_dodge_burn.comp`（新）+ `engine/src/gpu/vulkan_gpu.cpp` 的 `kKernels` 一行（只加新 kernel；不动既有 kernel/flush，Trap 19）。
- `engine/src/pipeline/engine.cpp`：`TierState` 的 map 字段、`spk::view::set_print_exposure_map`、`spk::view::render` 的 per-run 挂接与 affine、legacy `spk_render` 拒绝、`spk_close` 释放；对应 `view.hpp` 声明。
- `engine/src/pipeline/view_process.cpp`：如需要，把 `prepare_geometry` 的步骤参数暴露成可复用的小 helper（不改重采样语义）。
- `engine/tests/gpu_vulkan_dodge_burn.cpp`（新）、`engine/CMakeLists.txt`（probe + `_1_0`）。
- 解析器/栅格化归 host 任务（§10.2），engine 任务只保证 `Pipeline` 侧的 map 挂接接口。
- 需要同步的文档（实现 PR 内）：`desktop/HOST-PROTOCOL.md` 记录 `adjustments.opticalDodgeBurn` 与 `optical_dodge_burn` capability；`protocol.ts` 的 `view_options?: string[]` 已是开放字符串数组，无需改类型；`API-SPEC-callable-render-service.md` 不需要（无公共 ABI 变化）。

### 10.2 host

- `engine/host/local_adjust.hpp/.cpp` 或新文件：解析、覆盖率复用、EV 网格栅格化、缓存键。
- `engine/host/main.cpp`（`m_render_view`、`m_render_linear_print`、`m_prepare_linear_view` 的 `prepare_view_local` 路径）、`engine/host/export_handlers.cpp`（`render_export_view`）：在 `spk::view::render` 前调用 setter；读 `adjustments.opticalDodgeBurn`。
- `engine/host/CMakeLists.txt` + `engine/tests/host_optical_dodge_burn.cpp`（新）。
- subject source 复用：`ensure_subject_source`/`subject_mask_cache_key`（`mask_handlers.cpp`）——若需要跨文件调用，抽到 `host/optical_dodge_burn.*` 或 `host_context`，避免复制缓存逻辑。

### 10.3 desktop

- `desktop/src/shared/adjustments.ts`（`Adjustments.dodgeBurn`、`wireAdjustments`、`isNeutral`）、`desktop/src/shared/localAdjust.ts`（`DodgeBurnLayer`、`createDodgeBurnLayer`、`clampDodgeBurnLayer`、`decodeDodgeBurn`；复用 `maskWeight`/`shapeWeight`）。
- `desktop/src/panels/rail/masks/OpticalDodgeBurnSection.tsx`（新）+ `MasksAndFrameTab.tsx`（挂载）。
- `desktop/src/state/*`：选择/草稿/提交动作（复用 `setAdjustments`/`undoBoundary`；若需要新动作，放进 `session.ts` 或拆出的 `sessionRuntime`/`masks` 模块，不堆大文件）。
- `desktop/src/shared/protocol.ts`（`view_options?: string[]` 已能表达 capability，预期只加一条能力检查；若类型有变再改）、`desktop/src/app/testBridge.ts`（只读状态）。
- `assets/i18n/en.json`、`assets/i18n/zh-Hans.json`；`schema/params.schema.json`（剪贴板组）+ `node scripts/gen-schema.mjs` 的生成物。
- 测试：`desktop/src/shared/localAdjust.test.ts` 扩展、`desktop/src/host/view.test.ts` 映射、`desktop/tests/e2e/dodge-burn.spec.ts`（新）。

### 10.4 不建议的拆分

- 不要在 engine 与 host 各写一套形状/羽化数学；只能复用 `local_adjust.cpp`（host）与 `spk_view_local_linear.comp`/`layer2_linear.slang`（GPU 单源）。
- 不要把 dodge/burn 塞进 `localAdjustments`（阶段不同、PV1 语义不同、失败语义不同）。
- 不要为了“看起来更亮”在节点内做 per-channel 增益或 gamma；那会破坏“沿 H&D 曲线滚落”的唯一卖点。

---

## §11 未决项（明确不做/留待后续）

1. `spk_preview_stock_lut` 支持 map：不做；有本节点时走完整印相。
2. full tier 全分辨率 EV 网格（7028×4688）：不做；4096 上限 + 双线性，理由见 §4.3。
3. 拖拽期间实时预览加光/减淡：不做；沿用“草稿 + 提交”，避免每帧重打印。
4. `opacity`/`strength` 第二控制：不做；EV 是唯一强度。
5. luma/color 范围限制：不做且不应做（§4.1 因果性）。
6. 半格配对支持：不做（PV2 既有拒绝）。
7. 把 `dodgeBurn` 合并进 `localMasks` 剪贴板组：不做；新增 opt-in 组。
8. Rust/引擎公共 ABI 改动：不做（内部 `spk::view` 足够）。

---

## §12 参考

**仓库内**

- `AGENTS.md` §1.1（Sources first）、§1.3（Agent-First）、§5（Do not）、§6（验证汇报）、§7（流程）、Trap 1/19/26/30。
- `docs/superpowers/specs/2026-12-10-clearroll-evolution-roadmap.md:131`（WP-3E 台账行）、`:423`（WP-3E 验收）、`:79-86`（热点文件锁表）。
- `engine/src/pipeline/pipeline.cpp:933-947`（`spectral`）、`1442-1463`（`node_print_expose_develop`）、`2734-2762`（`refresh_print_constants`）、`2824-2878`（放大机/曝光/曲线节点）、`3939-4005`（`print_spectral` 两条分支）、`4269-4275`（print stages）、`4416-4471`（条带 offset）、`4574-4667`（`print_prefix`/`run_print`）。
- `engine/src/shaders/vulkan/spk_print_exposure.comp`、`spk_print_expose_develop.comp`、`spk_spectral_epilogue.comp`、`spk_curves.comp`、`spk_view_geometry.comp`、`spk_view_local_linear.comp`。
- `engine/src/pipeline/view.hpp:33-113`（`LocalLayer`/`Request`）、`engine/src/pipeline/view_process.cpp:75-103`（`prepare_geometry`）、`171-448`（`process`）、`engine/src/pipeline/engine.cpp:119-177`（tiers）、`1548-1569`（`run_film_for`/`run_print_for`）、`2223-2352`（`spk::view::render` 与 print cache）、`3916-3963`（`set_retouch_patches`）。
- `engine/host/local_adjust.hpp:1-138`、`local_adjust.cpp:57-98/100-173/294-345/637-792/897-974`、`mask_handlers.cpp:101-104/110-232/243-269`、`main.cpp:257-258/316-390/465-550`、`export_handlers.cpp:461-562`。
- `engine/src/core/printing.cpp:258-282`（`print_exposure_bw_gain`）、`engine/src/core/profile.cpp:231-240`（净密度归一化）、`engine/src/core/latitude_fit.hpp:46-57`、`latitude_fit.cpp:72-100`。
- `engine/resources/profiles/kodak_portra_endura.json`、`engine/resources_product/profiles/ilford_multigrade_iv_rc.json`、`engine/resources_product/NOTICE.md`。
- `desktop/src/shared/adjustments.ts:100-183`、`localAdjust.ts:1-476`、`sidecar.ts:271/322-353`、`desktop/src/host/client.ts:187-230`、`desktop/src/panels/rail/masks/MasksAndFrameTab.tsx:63-430`、`desktop/src/state/session.ts:265/1970`、`desktop/HOST-PROTOCOL.md:454-573`。
- `schema/params.schema.json`（`localMaskKind`、`clipboard`）、`scripts/gen-schema.mjs`。

**外部（仅用于 ISO 6846 的定义复述，不作为仓库数据）**

- ISO 6846:1992, *Photography — Black-and-white continuous-tone papers — Determination of ISO speed and ISO range for printing*（[ISO 目录](https://www.iso.org/standard/13355.html)）。
- Dektronics Timer 文档对 ISO 6846:1992(E) 纸张曲线参数的复述（`D_min`、`log10 H_T = D_min + 0.04`、`log10 H_m = D_min + 0.60`、`log10 H_S = 0.90·D_N`、`ISO(R) = 100·(log10 H_S − log10 H_T)`）：<https://docs.dektronics.com/timer/_sources/paper-profiles.rst>。
- Photrio 讨论帖（对 ISO 6846 ISO(P)/ISO(R) 的同样解读）：<https://www.photrio.com/forum/threads/paper-speed-contrast-spec-relationships.178499/>。

---

## §13 交付物清单（本设计之后）

1. 本文件（`docs/superpowers/specs/2026-12-11-wp3e-optical-dodge-burn-design.md`）。
2. engine 实现：节点 + shader + kernel 注册 + view 注入 + 测试（§10.1）。
3. host 实现：解析/栅格化/注入 + 测试（§10.2）。
4. desktop 实现：sidecar/wire/UI/测试/协议文档（§10.3）。
5. 33 MP A/B 证据包（R-A/R-B、两相纸、指标 JSON、ramp 对拍）与完成记录；维护者目视通过后才更新 roadmap 台账（本文件不更新）。
