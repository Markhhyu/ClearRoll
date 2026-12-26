# RAW-03B · PV2 线性调色对比度四臂（A/B/C/D）算子、离树宿主与合成 GPU 证据

[第三版验收](RAW-QUALITY-V3.md) · [RAW-03A](RAW03A.md) · [RAW-02C](RAW02C.md) · [RAW-02B](RAW02B.md)

> **研究记录，`product_eligible: false`，`campaign_kind: "quality_only"`，`timing_claims_allowed: false`。**
> 本文件只记录合成图、脱敏数学与资源证据，不含实拍、私人样片、本地绝对路径或完整哈希。
> 基线为 `bf752a2`；未修改产品代码、默认参数、PV1 路径、历史记录或测试基线。
> 所有动态构建、测试、测量均通过 `experiment_gate.py`，逐批释放设备锁。

## 1. 交付物与冻结状态

- 新增子树：`engine/tests/imaging_next/raw03b/`（算子模型、严格臂名插桩、合成 DNG、GPU 驱动、分析器与 24 个 CPU 测试）。
- 本文档：`docs/imaging-next/RAW03B-OPS.md`。
- 仓库工作树只新增上述文件；未改动产品/默认/PV1/历史。未推送、未创建 PR。
- **返修记录**：独立复验 `3B-F01..F03` 指出此前 Arm C 的亮度缩放实现与正式 `RAW03B.md` 不一致、负对比度纯蓝超 `max(in,1.5)`、以及低端二次段参数非单调；本轮已按裁决改为**逐通道 Arm C、cap=4 切线、低端 `min(4x, p(x/p)^g)`**，B/D 维持正式 `u²(2-u)² = 4u²-4u³+u⁴`，`g = max(0.05, k)`。此前 2.5/二次版及其全部批次（含 `-30/-31`、`-35..-37`、`-38/-42/-45/-47`）与旧提交 `7c80975` 均已作废、不采信；本文件与当前分支新提交只记录返修后的 4.0 版证据。
- **本轮修订（3B-N03 / C04 / C05 / C06）**：合成 summary 删除全部摘要/哈希字段并以新名 `summary-04-nohash.json` 重算原 `-56` 汇总；`raw03b_instrument.py` 移除本机固定盘 `slangc` fallback，仅显式 `--slangc`、`RAW03B_SLANGC` 或 PATH，并以三种方式重核 6 个生成源与冻结绑定字节一致；报告/注释补正 B/D 负向暗部放大、分段数学界与采样最大值的区别（A 同理）、参数非严格单调、D 的 `Y <= 1e-12` 恒等与混合负通道缩放、滑杆越界拒绝行为、负对比度亮通道上限仅针对冻结蓝色反例。算子、生成源、实测构建/绑定未变动，本轮未重跑 GPU。
- 冻结的离树构建（2026-12-25T09:51:30 UTC+8 绑定）：
  - **probe 宿主**：干净 `bf752a2` 源码树 + `raw03b_instrument.py`（R-HEAP bounded+ledger 探针、严格 `RAW03B_OP`、收据与阶段浮点探针）。
  - **control 宿主**：干净 `bf752a2` 源码树 + `raw03b_instrument.py --bounded-only`（仅 R-HEAP bounded 堆限制，不改算子/着色器）。
  - 构建：Release、Ninja、LTO 关、静态运行时、Native RAW 开、Host 开、Desktop 关、Vulkan 必需；导入表仅系统 DLL（无第三方 DLL）。
  - 绑定文件记录 exe、`spk_view_grade_linear.spv`、resources 清单与探针源码哈希；批前/批后校验一致，所有检查为 `true`。精确哈希与临时路径由主控私信获取。
  - 用当前仓库插桩脚本对干净 `bf752a2` 重新生成 6 个探针源文件，与冻结 `src-probe` 逐文件字节一致（`view_process.cpp`、`raw03b_tap.hpp`、`layer2_linear.slang`、`spk_view_grade_linear.comp`、`vulkan_gpu.cpp`、`engine.cpp`）。
- 算子/构建在 09:51:30 绑定后冻结，后续未再改算子或重建。

## 2. 给 C 的最小接口与宿主行为

### 2.1 环境变量

| 变量 | 行为 |
| --- | --- |
| `RAW03B_OP` | 未设置 → Arm A。只接受精确 `A` / `B` / `C` / `D`。`""`、小写 `a`、`E`、`a_invalid`、`auto` 等一律显式报错：`invalid RAW03B_OP arm (expected exact A, B, C or D; empty or other values rejected)`，绝不静默回退 A。 |
| `RAW03A_RECEIPT` | 每个探针进程必须写机读收据；即使未设 `RAW03A_STAGE_DIR` 也写收据（`stage:false` 用例已验证）。 |
| `RAW03A_STAGE_DIR` | 可选。设置时转储 `grade_in.f32`、`grade.f32`、`path.json`；未设置时不写浮点转储，但收据仍完整。 |
| `RAW01D_HEAPS` | R-HEAP 两堆块日志（非本地分配、设备堆高水位、计算计数）。 |
| `RAW01D_STAGES` + `SPEKTRAFILM_MEMORY_ESTIMATE=1` | 阶段池观测日志（`success`、`pool_live_bytes`、`audit_faults`、`pending_bytes`）。 |

### 2.2 臂与版本边界

- 只改 `spk_view_grade_linear` 的全局对比度一步；额外标量放在保留槽 `settings[61]`，不新增 GPU 缓冲、不新增 dispatch、不改绑定槽 0..4。
- **PV2**：A/B/C/D 均可用；`contrast` 接受全滑杆 `[-100, +100]`；`contrast == 0` 或 `enabled == false` 时四臂都精确跳过对比度算术。
- **滑杆越界**：`contrast` 在基础 host 的 `view_process.cpp::number()` 中按 `params_schema::contrast` 的 `[-100, 100]` 校验，越界（如 `-101` / `+101`）抛 `view: invalid contrast`；CPU `calibrate()` 同样抛 `ValueError`。插桩未新增范围检查、不 clamp、不回退 A；本轮未重跑 GPU 验证越界，此结论来自 host 与 CPU 源码核对。
- **PV1**：只允许 A 或未设置；`RAW03B_OP=B/C/D` 在 PV1 上显式报错 `RAW03B_OP B/C/D requires PV2 linear grade`。PV1 输出与原版逐像素一致。
- 收据字段（每路径/每次调用）：`probe:"raw03b"`、`host_kind:"probe"`、`call`、`arm_requested`、`arm_effective`、`raw03b_op`、`campaign_kind:"quality_only"`、`timing_claims_allowed:false`、`process_version`、`working_linear`、`grade_kernel`、`adjustments`、`print_w`、`print_h`、`target_space` 等；驱动逐行核验 `arm_requested == arm_effective == expected`、调色参数、版本、核与尺寸。
- 多调用序列：`render_view`（可多次，核对重复预览逐字节一致）、`render_proof`（RGB8/TIFF8 或 RGBA16）、`export_frame`（TIFF16）；驱动核对预览/打样/导出与嵌入 ICC。
- **slangc 发现（C04）**：`raw03b_instrument.py` 仅接受显式 `--slangc`、环境变量 `RAW03B_SLANGC` 或 PATH 上的 `slangc`；无本机固定盘路径 fallback。对干净 `bf752a2` 用 explicit/env/PATH 三种方式重新生成，6 个探针源文件（含 `spk_view_grade_linear.comp`）与冻结 `src-probe` 及 `binding-probe.json` 源码哈希全部字节一致。

### 2.3 胶片保护组参数（合成 `50D+2383`）

`film_stock: kodak_vision3_50d`，`print_stock: kodak_2383`，`grain_seed: 211`，`auto_exposure: false`，`exposure_compensation_ev: 0`，`grain_active: false`，`halation_active: false`，`glare_active: false`，`print_grain_amount: 0`，`scan_film: false`，`film_format_mm: 48`（合成图 2:1，等效短边 24 mm），`grain_sublayers_active: false`，`halation_renormalize: false`，`filter_shift_scale: 40`，`scanner_unsharp_amount: 0`，`preview_long_edge: 2560`，`digital_intermediate: false`。

## 3. 四臂精确数学（冻结 4.0 版）

记号：`p = 0.18`；`s` 为 `contrast` 滑杆百分数，`c = s / 100`；`g_A = 1 + 1.2 c`；B/C/D 的强度 `g = max(g_A, 0.05)`（`c ∈ [-1, 1]`）；`GAIN_CAP = 4`；`u = clamp(x / p, 0, 1)`。

- **A（控制臂，原版）**：逐通道
  `f_A(x) = p + (x - p) * g_A`（`g_A` 不截断；`c < -0.8333` 时原版负斜率反相保留为已知基线缺陷）。
- **B（平滑暗部保护线性对比度）**：逐通道
  - `x < 0`：`f_B(x) = x`（负值恒等）。
  - `0 <= x <= p`：`f_B(x) = x - (g - 1) * (p - x) * (4u^2 - 4u^3 + u^4)`，其中 `4u^2 - 4u^3 + u^4 = u^2 (2 - u)^2`。
  - `x > p`：`f_B(x) = p + (x - p) * g`。
  - `f_B(0) = 0`，`f_B(p) = p`，`f_B'(p) = g`；`0` 处一阶导为 `1`；权重 C1 光滑；暗端最小斜率 `0.04`（`c = +1` 时）。
- **C（逐通道对数曝光域，cap=4 切线 + 低端 `min(4x, p(x/p)^g)`）**：逐通道（**不再按亮度 Y 缩放**，与正式 `RAW03B.md` 及独立复验 `doc_C` 1:1 一致）：
  - `x <= 0`：`f_C(x) = x`（负通道恒等，不取幂、不除 Y）。
  - `x > 0`：
    - `g = 1`：`f_C(x) = x`。
    - `g > 1`：`x_cap = p * (GAIN_CAP / g)^(1/(g-1))`；`x <= x_cap` 时 `f_C(x) = p * (x / p)^g`；`x > x_cap` 时 `f_C(x) = p * (x_cap / p)^g + GAIN_CAP * (x - x_cap)`（切线斜率 4，C1 连续）。
    - `g < 1`：`x_cap = p * GAIN_CAP^(1/(g-1))`；`x <= x_cap` 时 `f_C(x) = GAIN_CAP * x`；`x > x_cap` 时 `f_C(x) = p * (x / p)^g`（等价 `min(4x, p(x/p)^g)`）。
  - `f_C(p) = p`；低端真导数：`g > 1` 为 `0`，`g < 1` 为 `4`；正通道导数与 RGB 比值的数学界为 `[0, 4]`（采样最大见 §4.1）；负对比度亮通道上限仅在冻结蓝色反例 `(0,0,1)` 与测试样本上核验（`c=-0.25/-0.50/-1.00` 输出 `0.598/0.357/0.196 <= max(in,1.5)=1.5`，`c=+1.00` 输出 `3.354`，`f/x <= 4`），不声称对任意颜色/通道全域成立。
  - **诊断**：`g < 1` 在 `x_cap` 处一阶导数从 `4` 跳到 `4g`（如 `c = -0.50` 时 `x_cap ≈ 0.01786`，`4 → 1.6`）；输入与参数单调均为**非严格**（non-decreasing / non-increasing），按冻结契约保留为 INV-06③ 审查项。
- **D（分区亮度对比度）**：标量曲线 `T_D(Y) = f_B(Y; g)`（与 B 同形）。
- `Y <= 1e-12`：恒等（包括混合正负通道但 `Y` 落在该阈值的像素）。
- `Y > 1e-12`：`f_D(R,G,B) = (R,G,B) * T_D(Y) / Y`，`Y = 0.2880 R + 0.7119 G + 0.0001 B`；该缩放作用于**所有通道**，混合负通道像素中负通道也随 `Y` 一起缩放（不是逐通道负值恒等）。
- 低端真导数 `1`；但 B/D 的导数与 RGB 比值**并非都 `<= g`**：负对比度 `g < 1` 时暗部会放大（见 §3.1）；`Y <= 1e-12` 恒等避免负 Y 除法爆炸；保色度（纯蓝在 `c ∈ [-1,1]` 输出约 `[0.997, 1.002]`）。
- **s = 0 / enabled = false**：四臂均精确跳过对比度算术；保留极小负值与超白。
- **A 与 B/C/D 的低端区别（真导数 vs RGB 比值）**：
  - A 的低端真导数是 `g_A`（负对比度时可为负），但零点值 `p(1 - g_A)` 非零：`c = +0.50` 时零点 `-0.108`，`c = -0.25` 时零点 `+0.054`；RGB 比值 `f_A(x)/x` 在 `x → 0+` 无界（`c = +1` 时实算到 `2157.8`）。这是压黑/抬黑的根因，不能把“局部斜率正确”当成“暗端安全”。
- B/D 低端真导数为 `1`，零点精确为 `0`，但 RGB 比值与导数分段有界而非统一 `<= g`（见 §3.1）；C 正通道 `<= 4`。C 的 `g > 1` 低端真导数为 `0`，数值上保持正但会压缩极暗端（见 §7 风险）。
- **全滑杆**：A 使用 `g_A` 全范围；B/C/D 使用 `g = max(g_A, 0.05)`，在 `c < -0.8333` 时不再反相，`s ∈ [-100, +100]` 全范围可用且单调（非严格）；越界由 host schema 拒绝（见 §2.2）。INV-04 可比性按冻结区间 `c ∈ [-0.50, +1.00]` 验证。

### 3.1 B/D/A/C 分段数学界与采样最大（C05）

记 `w(u) = u²(2-u)² = 4u²-4u³+u⁴`，`u = x/p`（B）或 `Y/p`（D 的 `Y > 1e-12`）。B/D 标量导数：
`T'(x) = 1 + (g-1) A(u)`，`A(u) = w(u) - (1-u)w'(u) = u(2-u)(-5u²+10u-4)`，在 `[0,1]` 上 `A_min = -0.8`（`u = 1-√(3/5)`）、`A_max = 1`（`u = 1`）。低端比值因子 `R(u) = (1-u)w/u = u(1-u)(2-u)²`，最大 `R_max = 0.6196843494267593`（`-4u³+15u²-16u+4=0` 在 `[0,1]` 的根 `u ≈ 0.359612`）。

| 臂/量 | `g > 1` 数学界 | `g < 1` 数学界 | `g = 1` |
| --- | --- | --- | --- |
| B/D 导数（B 对 `x`，D 对 `Y`） | `[1.8 - 0.8g, g]` | `[g, 1.8 - 0.8g]` | `[1, 1]` |
| B/D 比值（B `x>0` 的 `f/x`；D `Y>1e-12` 的 `T/Y`） | `[1 - R_max(g-1), g]` | `[g, 1 + R_max(1-g)]` | `[1, 1]` |
| C 正通道导数/比值 | `[0, 4]` | `[0, 4]` | `[1, 1]` |
| A 导数 / 比值 | `[g_A, g_A]` / 绝对值无界 | 同左（`g_A` 在 `c < -0.8333` 为负） | `[1,1]` / `1` |

- **B/D 负向暗部会放大**：`g < 1` 时 `[0,p]` 内 `f(x) > x`，导数和比值可超过 `g`；例如 `c = -100`（`g = 0.05`）导数学界 `[0.05, 1.76]`、比值界 `[0.05, 1.5887]`，均远大于 `g = 0.05`。`g > 1` 时导数可低于 `g`（`c = +100` 时低至 `0.04`），比值可低于 1（低至 `0.2564`），但比值上确界为 `g = 2.2`（`x → ∞`）。
- **D 的负通道**：`Y <= 1e-12` 时整体恒等；`Y > 1e-12` 时负通道与正通道同乘 `T_D(Y)/Y`，`g < 1` 暗部比值大于 1 时负通道幅度也被放大；不可将 D 描述为“负通道恒等”。
- **采样最大 vs 数学界**：`scalar_properties()` 同时输出网格采样最大 `sampled_max_true_derivative` / `sampled_max_rgb_ratio`（网格 `x ∈ [-0.5, 2]`，步长 `1e-4`）和数学界 `math_derivative_bounds` / `math_ratio_bounds`。例：B/D `c = +100` 采样比值最大 `2.092`，数学上确界为 `g = 2.2`；A `c = +100` 采样比值最大 `2157.8`（受最小正采样点 `x = 1e-4` 限制），数学上无界（`x → 0+` 时 `|g_A + p(1-g_A)/x| → ∞`）；A `c = -100` 采样比值 `2159.8`、导数恒为 `-0.2`；C `c = +100` 采样比值 `3.677`，数学上确界 `4`；C `c = -100` 采样比值 `4.0`。

## 4. INV-01..09 验证结果

### 4.1 CPU 数学与属性（`raw03b_ops.py`，24 个 CPU 测试全过、零警告）

- **INV-03 等中灰支点**：`s ∈ [-100, +100]` 全滑杆，A/B/C/D 在 `(0.18,0.18,0.18)` 的 `max_ch` 误差与灰轴偏差均为 `0`。
- **INV-04 等中调反差**（冻结必测点 `s ∈ {-50,-25,-10,4,15,25,50,100}`；`dx = 1e-3`，`h = 0.05`；带点 18 个覆盖 `[-30,+50]`，步长 5 加必测点）：

| 臂 | 局部斜率最大相对偏差 | ±0.05EV 对数斜率最大相对偏差 | ±0.5EV 带最大相对偏差（位置） | 防作弊 `s_arm >= 0.98 k_A` |
| --- | --- | --- | --- | --- |
| B | 4.63e-5 | 0.00176 | 0.04865（`s=-30`） | 全部通过 |
| C | 4.94e-6 | 4.0e-15 | 0.02781（`s=+50`） | 全部通过 |
| D | 4.63e-5 | 0.00176 | 0.04865（`s=-30`） | 全部通过 |

  阈值分别为 2% / 2% / 5%；B/D 带偏差最大 4.865% < 5%，C 2.781% < 5%。B/C/D 的校准强度 `g = max(1 + 1.2c, 0.05)` 按中灰斜率匹配 A；`s = 0` 精确恒等。
- **INV-05 负零黑位**：`f(0, c) == 0` 全滑杆；B/C/D 对 `x > 0` 保持非负，`x >= 1e-4`、`c ∈ [-0.75,0.50]` 严格正；负噪声 `-2.91e-11`、`(-0.05,0.02,0.30)`、`(-0.02,-0.02,-0.02)` 有限、连续、不放大、不跳正；C 为逐通道，`x <= 0` 恒等；D 仅在 `Y <= 1e-12` 恒等（不是逐通道负值恒等），混合负通道且 `Y > 1e-12` 时所有通道同乘 `T_D(Y)/Y`。
- **INV-06 单调性**：输入单调（`x ∈ [0,4]`，含暗端加密与 `-14..+4 EV` 对数网格）与参数单调（固定 `x` 随 `c` 方向）在 `c ∈ [-1,1]` 全滑杆通过；两者均为**非严格单调**（non-decreasing / non-increasing），测试使用 `>= -1e-12` / `<= 1e-12` 容差；B/D 最小暗端斜率 `0.04`（`c=+1`）；C 低端一阶折点为诊断项（见 §3）；`g≈1` 无 `exp` 溢出告警。
- **INV-07 CPU 色偏审计**（4 个声明肤色色度 × 8 档 `Y ∈ [0.01,0.40]`，`c ∈ [-0.30,+0.50]` 及全滑杆）：

| 臂 | 最大绝对色相偏移 Δh（°） | 相对 A 最大劣化 | 最大彩度比 |
| --- | --- | --- | --- |
| B | 6.779° | 2.845°（< 3°） | 1.528 |
| C | 1.862° | 0.215° | 1.827 |
| D | 1.65e-5° | 0.0° | 1.100 |

- **INV-08 增益有界**：`[-0.5,16]^3` 全定义域零 NaN/Inf；低 Y 蓝、负 Y 色域外、超白点测试通过；采样最大 RGB 增益 B/D `2.092`（`c=+1`，网格 `x<=2`；数学上确界 `g=2.2`）、C `4.0`（负对比度低端；`c=+0.50` 采样 `3.378`，`c=+1.00` 采样 `3.677`，数学上确界 `4`）、A 采样 `2157.8`（`c=+1`；数学上无界，见 §3.1）；纯蓝 `(0,0,1)` 冻结反例在负对比度 `c=-0.25/-0.50/-1.00` 输出 `0.598/0.357/0.196`，均 `<= max(in,1.5)=1.5`；该亮通道上限只对冻结蓝色反例与测试样本核验，不声称对任意颜色/通道全域成立；正对比度 `c=+1.00` 输出 `3.354`（`f/x <= 4`，无 NaN/Inf）；D 在 `Y <= 1e-12` 恒等，`Y > 1e-12` 混合负通道随 `Y` 缩放。
- **A 的已知缺陷**：A 在正对比度产生负零点/无界 RGB 比值并在合成图造成大量诱导全零；负对比度抬黑、`c < -0.8333` 反相。A 仅作为基线对照。

### 4.2 合成 GPU 正式批次（`run_4c3bf7b875aa-raw03b-56`，重算摘要 `-62`）

- 87 个进程（control + probe A/B/C/D；patches/ramp；no_film 与 50D+2383；多预览+proof+export；PV1；非法臂名；无 STAGE_DIR；默认臂），全部 `ok` 或 `expected_error`，未中止。
- **RAW02B 完整准入**：measure 直接子进程；`owns_gate` 校验；`guard.attach_private_job()` + `with_memory(QualityWatch)`；首批无宿主空载 10 秒、69 个采样点（admit 5 点 + 0.1 秒 tick）；每进程独立 `watch.jsonl`，`admit(2560)` → `follow(89s)` → `drain(empty)` → `finish(empty)`；`empty` 核宿主退出、原生进程快照无 `clearroll-host.exe`、私有 Job 活动数 = 1；5 秒双点 + 末点。87/87 watch 完整、无越界标记；最小 drain 点数 4；最高温度 54.84 °C；最高显存 2632 MiB；最低可用物理内存 39054 MiB、可提交 39327 MiB。
- **R-HEAP**：probe 64 个正常进程 `memory_report` 全部 `audit_faults == 0`、`pending_bytes == 0`；两堆峰值：非本地 16 MiB、设备堆最大 32 MiB（PV1 16 MiB），远低于 1536 / 7168 MiB；64/64 阶段日志 `end success == true`、`audit_faults == 0`；胶片阶段观测到临时 `pending_bytes` 峰值 2,753,240 B（约 2.63 MiB，最终 `memory_report` 归零，非泄漏）。
- **GPU 模型一致性**：61 个探针臂运行与 Python 算子模型逐像素比较，最大绝对误差 `7.15e-7`，最大平均绝对误差 `1.01e-7`，全部通过 `2e-4` 容差。
- **INV-01 控制臂逐像素等价**：31 组 baseline 比较（A/default 与零/禁用/胶片 c0 臂，覆盖 no_film、胶片组、PV1、无 STAGE_DIR、默认臂）全部 `view_exact=true`、`proof_peak=0`、`export L1=0`、`export peak=0`、`icc_equal=true`（嵌入 ICC 588 字节一致）；重复预览逐字节一致。胶片 `50D+2383` c0 四臂相对 control 全表面零差；+15 的 A 相对 control 全表面零差；四臂各自预览/打样/导出逐像素一致。PV1 zero/pos15 预览/导出/ICC 与 control 零差。
- **INV-02 零对比度/禁用恒等**：`contrast=0`（含 `(+0.18, 0, +13, -45, +1)` 与 `enabled=false, contrast=+50`）四臂与 control 逐像素一致；`grade_in` 在 15 组跨臂比较中全部逐位一致；零配方/斜坡保留 `-9.12e-12` 极小负值，未抹除。
- **INV-05/06 GPU 证据（patches/ramp）**：
  - patches 四臂在 at01、pos15、c50、c100、neg25、neg50 下：A 的 `grade_out` 负像素大量增加（at01 10415、pos15 14917、c50 16527、c100 18035），最终诱导全零（at01 6591、pos15 11935、c50 12989、c100 14121）；B/C/D `grade_out` 负像素恒为 962（与 zero 配方相同的输入负值），最终全零 B/D 为 668（真黑底数）、C 为 677（pos15）/1378（c50）/2615（c100，低端压暗，见 §7）。
  - 具体块：`at01` 下 `dark_0` A 的 `grade_out=-0.01098`、最终 64/64 全零；B/C/D `dark_0=+0.0025`、最终 0 全零；`dark_5` A=-0.00405、B/D=+0.00988、C=+0.00881；`wedge_0` A/B/D 均为 0.23079、C 0.23087（中灰支点一致）。
  - 胶片 `+15`：A `dark_0` 的 `grade_out=-0.0321`、最终全零 12207；B/D `dark_0=+0.00025`、C=+0.00008，B/C/D 最终全零 0；四臂 `clip=0`。
  - 斜坡（ramp）zero/pos15/neg25/c50/c100：所有臂 `final_monotonic_non_decreasing=true`；探针 `grade` 序列单调（A 在 neg25/c50/c100 出现负低端值，B/C/D 低端保持非负或极小正）。
- **INV-07 GPU 色偏审计（纯对比度配方，排除含其他调色/胶片的 at01 与 film）**：

| 臂 | 合成彩色块最大绝对 Δh（°）（全部） | 保护子集（`Y∈[0.01,0.40]`，`c∈[-0.30,0.50]`）最大绝对 Δh（°） | 相对 A 最大劣化（保护子集） |
| --- | --- | --- | --- |
| B | 13.42°（c=+0.50） | **13.42°**（c=+0.50；pos15 13.34°） | 1.39°（c50 1.12°、pos15 0.42°） |
| C | 24.52°（c=+0.50） | **14.18°**（pos15；c50 12.98°、neg25 13.62°） | **4.87°**（neg25；c50 3.65°、pos15 1.38°） |
| D | 0.21° | 0.06° | 0.05° |

  D 保持色度，合成彩色块色相偏移 < 0.21°；**B 与逐通道 C 在合成高饱和彩色块上均超过 INV-07 保护线**（B 最大 13.42°、相对 A 劣化 1.39°；C 最大 14.18°、相对 A 劣化 4.87°），按冻结条款“保护线越界：阻断推荐，保留诊断”，B/C 均保留为保护线诊断、不据此宣称推荐；CPU 声明肤色集上 B/C/D 均通过（B 6.78°/2.85°，C 1.86°/0.22°，D 0°/0°），独立复验 `doc_C` 也报 0 失败；本合成高饱和块暴露了逐通道方法在保护线边缘的行为，需独立复核/实拍核验。
- **INV-08 GPU 高光**：c100 时 A 最终 clip 225、C clip 2、B/D clip 0；`grade_out > 1` 像素数 A/B/D/C 分别 4495/4495/3343/7934（C 在 c100 纯蓝块输出 3.35365，`f/x <= 4`）；胶片 +15 四臂 clip 0；无溢出/NaN。
- **INV-09 回执/绑定/资源**：64 个正常探针进程收据全部逐行通过（`arm_requested == arm_effective`、`campaign_kind=quality_only`、`timing_claims_allowed=false`、核、参数、版本、尺寸）；`stage:false` 用例收据完整且无浮点转储；6 个预期错误用例（5 个非法臂名 + PV1 B）均按预期错误退出，未生成成功收据；绑定批前/批后一致；R-HEAP 与 QualityWatch 全过。
- **反例结果**：`RAW03B_OP=""`、`"a"`、`"E"`、`"a_invalid"`、`"auto"` 全部被拒（错误信息 `invalid RAW03B_OP arm ...`）；PV1 上 B 被拒（`RAW03B_OP B/C/D requires PV2 linear grade`）；未出现静默回退 A。

## 5. 合成批次覆盖矩阵

| 组 | 图 | 配方 | 宿主/臂 | 表面 | 结果 |
| --- | --- | --- | --- | --- | --- |
| patches no_film | 256×128 合成块（暗阶/高光/颜色/夹限/灰楔） | zero、at01、pos15、neg25、neg50、c50、c100、disabled | control + A/B/C/D | view×2 + proof RGB8 + export TIFF16 + ICC | 全部 ok；零/禁用四臂与 control 逐像素一致；A/control 零差 |
| ramp no_film | 256×32 灰阶斜坡 | zero、pos15、neg25、c50、c100 | control + A/B/C/D | view | 全部 ok；单调；B/C/D 低端安全 |
| film 50D+2383 | patches | film_c0、film_pos15（短边 24mm 等效、seed 211、关闭自动曝光/颗粒/光晕/眩光/锐化） | control + A/B/C/D | view×2 + proof + export + ICC | 全部 ok；c0 零差；+15 B/C/D 消除诱导全零，clip 0；多表面一致 |
| PV1 | patches | zero、pos15 | control + A | view + export + ICC | 全部 ok；与 control 逐像素一致；B 被拒 |
| 非法臂名 | patches | zero | probe | view（预期错误） | 5 个全部拒绝 |
| 无 STAGE_DIR / 默认臂 | patches | zero | probe A / 未设置 | view | 收据完整；默认臂生效为 A 且与 control 一致 |

## 6. 复验命令与门禁记录

所有命令在仓库根目录执行；`<gate>` 为 `experiment_gate.py` 路径，`<temp-D>` 为仓外临时工作目录（路径私信主控）。实际门禁批次：

1. 插桩（test）：`run_4c3bf7b875aa-raw03b-53`（新 4.0 版 probe 源码）；`run_4c3bf7b875aa-raw03b-55`（干净树重新插桩并与冻结新源逐字节比对，6 文件一致）。
2. 构建（build）：`run_4c3bf7b875aa-raw03b-54`（probe 重建、control 增量确认、导入检查、绑定生成；绑定时间 09:51:30 UTC+8）。
3. 合成图生成与 CPU 测试（test）：`run_4c3bf7b875aa-raw03b-29`（合成图）；`run_4c3bf7b875aa-raw03b-60`（本轮 C04/C05/C06/3B-N03 修订后 24/24 通过、零警告；`-59` 为首次运行，因新增 digest 测试误放 export_frame 调用已修正并重跑）；`run_4c3bf7b875aa-raw03b-64`（最终 24/24 + 6 个 Markdown 表格块 0 错误 + `summary-04-nohash.json` 无 digest 键/64 位值；`-63` 首次表格检查发现两处表头未转义竖线已修正）。
4. **正式合成 GPU（measure）**：`run_4c3bf7b875aa-raw03b-56`（87 进程，约 3 分 55 秒，exit 0）。
   `python -B <gate> --run run_4c3bf7b875aa-raw03b-56 --kind measure --wait 1200 -- python -B engine/tests/imaging_next/raw03b/raw03b_run.py --plan <temp-D>/plan-synth-04.json`
5. **分析（test）**：`run_4c3bf7b875aa-raw03b-57`（旧 `summary-04.json`，含摘要字段，已由 `-62` 取代）；`run_4c3bf7b875aa-raw03b-62` 用新名 `summary-04-nohash.json` 重算同一 `-56` 输出，`checks.ok=true`，`failures=[]`，`warnings` 仅 B/C 的 GPU INV-07 保护线诊断；新摘要无任何 digest/hash 键、无 64 位十六进制值。
6. **C04 生成源重核（test）**：`run_4c3bf7b875aa-raw03b-61` 用显式 `--slangc`、`RAW03B_SLANGC`、PATH 三种发现方式分别对干净 `bf752a2` 重新插桩，6 个生成源文件与冻结 `src-probe` 及 `binding-probe.json` 源码哈希全部一致；`raw03b_instrument.py` 无本机固定盘路径。
7. 早期版本作废范围：`run_4c3bf7b875aa-raw03b-30/-31`（2.5 版无完整 QualityWatch）、`-35/-36/-37` 冒烟、`-38/-42/-45/-47`（2.5/二次版正式批）全部作废、不采信；`out-synth-01`、`out-synth-03`、`out-smoke-*` 不进入报告。正式 GPU 证据仍为 `-56`；本轮未重跑 GPU、未改算子/生成源/实测构建与绑定，仅重算 `-62` 摘要。
8. 锁释放：每个门禁事件均记录 `acquired` 与 `released`；本轮 `-59/-60/-61/-62` 均串行等待并正常释放；本任务未保留活动门禁锁。
9. 保留的仓外产物：`src-baseline`、`src-control`、`src-probe`、`src-verify`、`src-verify-c04-*`、`build-control`、`build-probe`、`binding-control.json`、`binding-probe.json`、`synth-01/`、`out-synth-04/`、`summary-04-nohash.json`、`plan-synth-04.json`（供主控复核；不含实拍/私人样片；旧 `summary-04.json` 已被取代）。

## 7. 风险、边界与未验证项

- **仅合成小图**：本任务未跑 `512×384` 以上中图/全幅/实拍；S01–S12 实拍、全幅与独立验证集由主控/C 负责，本报告不作实拍/全幅结论。
- **B/C 的 INV-07 保护线越界诊断**：合成高饱和彩色块上 B 最大 `|Δh| = 13.42°`（相对 A 劣化 1.39°）；逐通道 C 最大 `14.18°`、相对 A 劣化 `4.87°`（neg25；c50 3.65°、pos15 1.38°），均超过 12° 或 3° 保护线；按冻结条款二者均保留为诊断、不据此宣称推荐。CPU 声明肤色集上 B/C/D 均通过，独立复验 `doc_C` 亦报 0 失败；本合成高饱和块与标准 24 色/肤色集不完全相同，需独立复核/实拍确认。D 保护线通过（< 0.21°）。
- **C 低端行为**：`g > 1` 时低端真导数为 0，`g < 1` 时在 `x_cap` 有一阶斜率折点（`4 → 4g`）；连续/单调通过，但极暗端数值压缩使最终 16 位全零像素从 B/D 的 668 增至 677（pos15）/1378（c50）/2615（c100）；C 在 c100 还出现 2 个最终 clip 像素、`grade_out > 1` 像素 7934，高于 B/D。属于诊断与审查项，非硬阻断；实拍需重点核暗阶可分辨性与高光触顶。
- **C 高饱和色相**：逐通道 C 在纯蓝 `(0,0,1)` 上 c=+1 输出 3.354（增益上限内），在合成高饱和块上色相偏移较大（见上）；这是正式逐通道公式的已知边界，不应再改回亮度缩放（此前 3B-F02 已因负对比度纯蓝放大到 2.72–2.80 超 `max(in,1.5)` 被拒）。
- **A 的已知缺陷**：A 在正对比度产生负零点/无界 RGB 比值并在合成图造成大量诱导全零（at01 6591、pos15 11935、c50 12989、c100 14121）；负对比度抬黑、`c < -0.8333` 反相。A 仅作为基线对照。
- **D 色度保持**：D 在纯对比度配方下色相偏移 < 0.21°；`at01` 等含曝光/亮度/高光/暗部的配方中 `grade_out` 包含后续调色，未作为算子色偏结论（已排除出 GPU 色偏审计）。
- **B/D 负向暗部与分段界**：负对比度 `g < 1` 时 B/D 暗部放大，导数最大 `1.8 - 0.8g`、比值最大 `1 + R_max(1-g)`（`c=-100` 分别为 `1.76`、`1.5887`），均大于 `g`；正对比度导数最小 `1.8 - 0.8g`（`c=+100` 为 `0.04`）、比值最小 `1 - R_max(g-1)`（`0.2564`）、上确界 `g=2.2`。A 导数恒为 `g_A`、比值数学上无界（采样最大值受网格限制）；区分见 §3.1。
- **D 混合负通道**：`Y <= 1e-12` 恒等；`Y > 1e-12` 时负通道随 `Y` 一同缩放（`g < 1` 暗部比值 >1 会放大负通道幅度），不是逐通道负值恒等；实拍含负通道的极暗色域外像素需按此理解。
- **滑杆越界**：`contrast` 超出 `[-100, 100]` 时由基础 host 以 `view: invalid contrast` 拒绝，CPU `calibrate()` 抛 `ValueError`，无 clamp/回退；本轮仅核对源码，未重跑 GPU 验证越界。
- **摘要字段（3B-N03）**：`summary-04-nohash.json` 已递归删除全部 digest/hash 字段并由测试断言无 digest 键/64 位哈希值；旧 `summary-04.json` 不再作为交付摘要。
- **资源准入**：本任务为合成小图，R-HEAP/QualityWatch 峰值很小（显存 2632 MiB、堆 32 MiB）；不能替代全幅实拍的资源准入。胶片阶段临时 `pending_bytes` 峰值 2.63 MiB，最终归零；如主控要求阶段级 pending 也为零，需另核该阶段池回收语义。
- **未改产品/默认/PV1/历史**：本任务仅研究子树与文档；未推送、未建 PR、未集成产品。

## 8. 报告定位

本文件是实现者（RAW03B-D）的合成报告，不是独立复核或实拍签核；集成版的独立合成与脱敏复算另见 `RAW03B.md`。实现者未独立签核实拍像素；所有精确路径/哈希/绑定文件在仓外保留，可由主控或独立复核者离线重跑。
