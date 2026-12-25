# RAW-03B · PV2 线性调色对比度四臂（A/B/C/D）算子、离树宿主与合成 GPU 证据

[第三版验收](RAW-QUALITY-V3.md) · [RAW-03A](RAW03A.md) · [RAW-02C](RAW02C.md) · [RAW-02B](RAW02B.md)

> **研究记录，`product_eligible: false`，`campaign_kind: "quality_only"`，`timing_claims_allowed: false`。**
> 本文件只记录合成图、脱敏数学与资源证据，不含实拍、私人样片、本地绝对路径或完整哈希。
> 基线为 `bf752a2`；未修改产品代码、默认参数、PV1 路径、历史记录或测试基线。
> 所有动态构建、测试、测量均通过 `experiment_gate.py`，逐批释放设备锁。

## 1. 交付物与冻结状态

- 新增子树：`engine/tests/imaging_next/raw03b/`（算子模型、严格臂名插桩、合成 DNG、GPU 驱动、分析器与 21 个 CPU 测试）。
- 本文档：`docs/imaging-next/RAW03B-OPS.md`。
- 仓库工作树只新增上述文件；未改动产品/默认/PV1/历史。未推送、未创建 PR。
- 冻结的离树构建：
  - **probe 宿主**：干净 `bf752a2` 源码树 + `raw03b_instrument.py`（含 R-HEAP bounded+ledger 探针、严格 `RAW03B_OP`、收据与阶段浮点探针）。
  - **control 宿主**：干净 `bf752a2` 源码树 + `raw03b_instrument.py --bounded-only`（仅 R-HEAP bounded 堆限制，不改算子/着色器）。
  - 构建：Release、Ninja、LTO 关、静态运行时、Native RAW 开、Host 开、Desktop 关、Vulkan 必需；导入表仅系统 DLL（无第三方 DLL）。
  - 绑定文件记录 exe、`spk_view_grade_linear.spv`、resources 清单与探针源码哈希；批前/批后校验一致，所有检查为 `true`。精确哈希与临时路径由主控私信获取。
  - 用当前仓库插桩脚本对干净 `bf752a2` 重新生成 6 个探针源文件，与冻结 `src-probe` 逐文件字节一致（`view_process.cpp`、`raw03b_tap.hpp`、`layer2_linear.slang`、`spk_view_grade_linear.comp`、`vulkan_gpu.cpp`、`engine.cpp`）。
- 算子/构建在 2026-12-25T09:27:18 绑定后冻结，后续未改算子或重建；低端一阶折点仅保留为诊断，不推广。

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
- **PV1**：只允许 A 或未设置；`RAW03B_OP=B/C/D` 在 PV1 上显式报错 `RAW03B_OP B/C/D requires PV2 linear grade`。PV1 输出与原版逐像素一致。
- 收据字段（每路径/每次调用）：`probe:"raw03b"`、`host_kind:"probe"`、`call`、`arm_requested`、`arm_effective`、`raw03b_op`、`campaign_kind:"quality_only"`、`timing_claims_allowed:false`、`process_version`、`working_linear`、`grade_kernel`、`adjustments`、`print_w`、`print_h`、`target_space` 等；驱动逐行核验 `arm_requested == arm_effective == expected`、调色参数、版本、核与尺寸。
- 多调用序列：`render_view`（可多次，核对重复预览逐字节一致）、`render_proof`（RGB8/TIFF8 或 RGBA16）、`export_frame`（TIFF16）；驱动核对预览/打样/导出与嵌入 ICC。

### 2.3 胶片保护组参数（合成 `50D+2383`）

`film_stock: kodak_vision3_50d`，`print_stock: kodak_2383`，`grain_seed: 211`，`auto_exposure: false`，`exposure_compensation_ev: 0`，`grain_active: false`，`halation_active: false`，`glare_active: false`，`print_grain_amount: 0`，`scan_film: false`，`film_format_mm: 48`（合成图 2:1，等效短边 24 mm），`grain_sublayers_active: false`，`halation_renormalize: false`，`filter_shift_scale: 40`，`scanner_unsharp_amount: 0`，`preview_long_edge: 2560`，`digital_intermediate: false`。

## 3. 四臂精确数学（冻结）

记号：`p = 0.18`；`s` 为 `contrast` 滑杆百分数，`c = s / 100`；`g_A = 1 + 1.2 c`；B/C/D 的强度 `g = max(g_A, 0.05)`（`c ∈ [-1, 1]`）；`GAIN_CAP = 2.5`。

- **A（控制臂，原版）**：逐通道
  `f_A(x) = p + (x - p) * g_A`（`g_A` 不截断；`c < -0.8333` 时原版负斜率反相保留为已知基线缺陷）。
- **B（平滑暗部保护线性对比度）**：逐通道
  - `x < 0`：`f_B(x) = x`（负值恒等）。
  - `0 <= x <= p`：`f_B(x) = x - (g - 1) * (p - x) * u^2 * (2 - u)^2`，`u = x / p`。
  - `x > p`：`f_B(x) = p + (x - p) * g`。
  - `f_B(0) = 0`，`f_B(p) = p`，`f_B'(p) = g`；`0` 处一阶导为 `1`；`u^2(2-u)^2` 为 C1 权重，暗端最大斜率 `g`，最小斜率 `0.04`（`c = +1` 时）。
- **C（对数曝光域，亮度保色度）**：对线性 ProPhoto 亮度
  `Y = 0.2880 R + 0.7119 G + 0.0001 B`。
  - `Y <= 0`：恒等（`(R,G,B)` 原样返回；负亮度、负通道不取幂、不除零）。
  - `Y > 0`：`f_C(R,G,B) = (R,G,B) * T_C(Y) / Y`，其中标量 `T_C`：
    - `g = 1`：`T_C(Y) = Y`。
    - `g > 1`：`x_cap = p * (GAIN_CAP / g)^(1/(g-1))`；`Y <= x_cap` 时 `T_C(Y) = p * (Y / p)^g`；`Y > x_cap` 时 `T_C(Y) = p * (x_cap / p)^g + GAIN_CAP * (Y - x_cap)`。
    - `g < 1`：`x_cap = p * GAIN_CAP^(1/(g-1))`；`Y <= x_cap` 时 `T_C(Y) = GAIN_CAP * Y`；`Y > x_cap` 时 `T_C(Y) = p * (Y / p)^g`。
  - `T_C(p) = p`；低端真导数：`g > 1` 为 `0`，`g < 1` 为 `2.5`；RGB 比值 `T_C(Y)/Y <= 2.5`；保色度（正比例缩放），负通道保持负号，极低亮度蓝通道被增益上限约束。
  - **诊断**：`g < 1` 在 `x_cap` 处一阶导数从 `2.5` 跳到 `2.5 g`（如 `c = -0.50` 时 `x_cap ≈ 0.039`，`2.5 → 1.0`）；输入与参数仍严格单调，按冻结契约保留为 INV-06③ 审查项，不据此推广。
- **D（分区亮度对比度）**：标量曲线 `T_D(Y) = f_B(Y; g)`（与 B 同形）。
  - `Y <= 0`：恒等。
  - `Y > 0`：`f_D(R,G,B) = (R,G,B) * T_D(Y) / Y`。
  - 低端真导数 `1`，最大导数 `g`，RGB 比值 `<= g <= 2.2`；`Y <= 0` 恒等，避免负 Y 除法爆炸；保色度。
- **s = 0 / enabled = false**：四臂均精确跳过对比度算术；保留极小负值与超白。
- **A 与 B/C/D 的低端区别（真导数 vs RGB 比值）**：
  - A 的低端真导数是 `g_A`（负对比度时可为负），但零点值 `p(1 - g_A)` 非零：`c = +0.50` 时零点 `-0.108`，`c = -0.25` 时零点 `+0.054`；因此 RGB 比值 `f_A(x)/x` 在 `x → 0+` 无界（`c = +1` 时实算到 `2157.8`）。这是压黑/抬黑的根因，不能把“局部斜率正确”当成“暗端安全”。
  - B/D 低端真导数为 `1`，零点精确为 `0`，RGB 比值有界（B/D `<= g`；C `<= 2.5`）。C 的 `g > 1` 低端真导数为 `0`，数值上保持正但会压缩极暗端（见 §7 风险）。
- **全滑杆**：A 使用 `g_A` 全范围；B/C/D 使用 `g = max(g_A, 0.05)`，在 `c < -0.8333` 时不再反相，`s ∈ [-100, +100]` 全范围可用且单调。INV-04 可比性按冻结区间 `c ∈ [-0.50, +1.00]` 验证。

## 4. INV-01..09 验证结果

### 4.1 CPU 数学与属性（`raw03b_ops.py`，21 个 CPU 测试全过）

- **INV-03 等中灰支点**：`s ∈ [-100, +100]` 全滑杆，A/B/C/D 在 `(0.18,0.18,0.18)` 的 `max_ch` 误差与灰轴偏差均为 `0`。
- **INV-04 等中调反差**（冻结必测点 `s ∈ {-50,-25,-10,4,15,25,50,100}`；`dx = 1e-3`，`h = 0.05`；带点 18 个覆盖 `[-30,+50]`，步长 5 加必测点）：

| 臂 | 局部斜率最大相对偏差 | ±0.05EV 对数斜率最大相对偏差 | ±0.5EV 带最大相对偏差（位置） | 防作弊 `s_arm >= 0.98 k_A` |
| --- | --- | --- | --- | --- |
| B | 4.63e-5 | 0.00176 | 0.04865（`s=-30`） | 全部通过 |
| C | 4.94e-6 | 4.0e-15 | 0.02781（`s=+50`） | 全部通过 |
| D | 4.63e-5 | 0.00176 | 0.04865（`s=-30`） | 全部通过 |

  阈值分别为 2% / 2% / 5%；B/D 带偏差最大 4.865% < 5%，C 2.781% < 5%。B/C/D 的校准强度 `g = max(1 + 1.2c, 0.05)` 按中灰斜率匹配 A；`s = 0` 精确恒等。
- **INV-05 负零黑位**：`f(0, c) == 0` 全滑杆；B/C/D 对 `x > 0` 保持非负，`x >= 1e-4`、`c ∈ [-0.75,0.50]` 严格正；负噪声 `-2.91e-11`、`(-0.05,0.02,0.30)`、`(-0.02,-0.02,-0.02)` 有限、连续、不放大、不跳正；C/D 在 `Y <= 0` 恒等。
- **INV-06 单调性**：输入单调（`x ∈ [0,4]`，含暗端加密与 `-14..+4 EV` 对数网格）与参数单调（固定 `x` 随 `c` 方向）在 `c ∈ [-1,1]` 全滑杆通过；B/D 最小暗端斜率 `0.04`（`c=+1`）；C 低端一阶折点为诊断项（见 §3）。
- **INV-07 CPU 色偏审计**（4 个声明肤色色度 × 8 档 `Y ∈ [0.01,0.40]`，`c ∈ [-0.30,+0.50]` 及全滑杆）：

| 臂 | 最大 `|Δh|` | 相对 A 最大劣化 | 最大彩度比 |
| --- | --- | --- | --- |
| B | 6.779° | 2.845°（< 3°） | 1.528 |
| C | 0.0° | 0.0° | 1.357 |
| D | 0.0° | 0.0° | 1.100 |

- **INV-08 增益有界**：`[-0.5,16]^3` 全定义域零 NaN/Inf；低 Y 蓝、负 Y 色域外、超白点测试通过；最大 RGB 增益 B/D `2.092`（`c=+1`）、C `2.5`、A `2157.8`（无界）；C/D 在 `Y <= 0` 恒等避免负 Y 除法。A 的已知负零点/无界比值作为基线对照记录。

### 4.2 合成 GPU 正式批次（`run_4c3bf7b875aa-raw03b-38`）

- 87 个进程（control + probe A/B/C/D；patches/ramp；no_film 与 50D+2383；多预览+proof+export；PV1；非法臂名；无 STAGE_DIR；默认臂），全部 `ok` 或 `expected_error`，未中止。
- **RAW02B 完整准入**：measure 直接子进程；`owns_gate` 校验；`guard.attach_private_job()` + `with_memory(QualityWatch)`；首批无宿主空载 10 秒、68 个采样点（admit 5 点 + 0.1 秒 tick）；每进程独立 `watch.jsonl`，`admit(2560)` → `follow(89s)` → `drain(empty)` → `finish(empty)`；`empty` 核宿主退出、原生进程快照无 `clearroll-host.exe`、私有 Job 活动数 = 1；5 秒双点 + 末点。87/87 watch 完整、无越界标记；最小 drain 点数 4；最高温度 55.21 °C；最高显存 2626 MiB；最低可用物理内存 39228 MiB、可提交 39442 MiB。
- **R-HEAP**：probe 64 个正常进程 `memory_report` 全部 `audit_faults == 0`、`pending_bytes == 0`；两堆峰值：非本地 16 MiB、设备堆最大 32 MiB（PV1 16 MiB），远低于 1536 / 7168 MiB；64/64 阶段日志 `end success == true`、`audit_faults == 0`；胶片阶段观测到临时 `pending_bytes` 峰值 2,753,240 B（约 2.63 MiB，最终 `memory_report` 归零，非泄漏）。
- **GPU 模型一致性**：61 个探针臂运行与 Python 算子模型逐像素比较，最大绝对误差 `7.15e-7`，最大平均绝对误差 `1.03e-7`，全部通过 `2e-4` 容差。
- **INV-01 控制臂逐像素等价**：31 组 baseline 比较（A/default 与零/禁用/胶片 c0 臂，覆盖 no_film、胶片组、PV1、无 STAGE_DIR、默认臂）全部 `view_exact=true`、`proof_peak=0`、`export L1=0`、`export peak=0`、`icc_equal=true`（嵌入 ICC 588 字节一致）；重复预览逐字节一致。胶片 `50D+2383` c0 四臂相对 control 全表面零差；+15 的 A 相对 control 全表面零差；四臂各自预览/打样/导出逐像素一致。PV1 zero/pos15 预览/导出/ICC 与 control 零差。
- **INV-02 零对比度/禁用恒等**：`contrast=0`（含 `(+0.18, 0, +13, -45, +1)` 与 `enabled=false, contrast=+50`）四臂与 control 逐像素一致；`grade_in` 在 15 组跨臂比较中全部逐位一致；零配方/斜坡保留 `-9.12e-12` 极小负值，未抹除。
- **INV-05/06 GPU 证据（patches/ramp）**：
  - patches 四臂在 at01、pos15、c50、c100、neg25、neg50 下：A 的 `grade_out` 负像素大量增加（at01 10415、pos15 14917、c50 16527、c100 18035），最终诱导全零（at01 6591、pos15 11935、c50 12989、c100 14121）；B/C/D `grade_out` 负像素恒为 962（与 zero 配方相同的输入负值），最终全零仅 668（真黑底数）；C 在 c50/c100 最终全零 1396/2655（低端压暗，见 §7）。
  - 具体块：`at01` 下 `dark_0` A 的 `grade_out=-0.01098`、最终 64/64 全零；B/C/D `dark_0=+0.0025`、最终 0 全零；`dark_5` A=-0.00405、B/D=+0.00988、C=+0.00881；`wedge_0` A/B/D 均为 0.23079、C 0.23087（中灰支点一致）。
  - 胶片 `+15`：A `dark_0` 的 `grade_out=-0.0321`、最终全零 12207；B/D `dark_0=+0.00025`、C=+0.00008，B/C/D 最终全零 0；四臂 `clip=0`。
  - 斜坡（ramp）zero/pos15/neg25/c50/c100：所有臂 `final_monotonic_non_decreasing=true`；探针 `grade` 序列单调（A 在 neg25/c50/c100 出现负低端值，B/C/D 低端保持非负或极小正）。
- **INV-07 GPU 色偏审计（纯对比度配方，排除含其他调色/胶片的 at01 与 film）**：

| 臂 | 合成彩色块最大 `|Δh|`（全部） | 保护子集（`Y∈[0.01,0.40]`，`c∈[-0.30,0.50]`）最大 `|Δh|` | 相对 A 最大劣化 |
| --- | --- | --- | --- |
| B | 13.42°（c=+0.50） | **13.42°**（c=+0.50；pos15 13.34°） | 1.39° |
| C | 0.232° | 0.208° | 0.05° |
| D | 0.209° | 0.059° | 0.05° |

  C/D 保持色度，合成彩色块色相偏移 < 0.24°；**B 在合成高饱和彩色块上超过 INV-07 保护线 12°**（最大 13.42°，相对 A 劣化 1.39° < 3°），按冻结条款“保护线越界：阻断推荐，保留诊断”，B 不进入推荐，仅保留诊断；CPU 声明肤色集上 B 最大 6.78°、劣化 2.845° < 3°，但高饱和块暴露了逐通道方法的边界。
- **INV-08 GPU 高光**：c100 时 A 最终 clip 225，B/C/D clip 0；`grade_out > 1` 像素数 A/B/D/C 分别 4495/4495/3343/4032（C 最大 2.22695 对应 `x=1` 附近受上限约束），无溢出/NaN；胶片 +15 四臂 clip 0。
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

1. 插桩（test）：`run_4c3bf7b875aa-raw03b-27`（probe 源码）；`run_4c3bf7b875aa-raw03b-44`（干净树重新插桩并与冻结源逐字节比对）。
2. 构建（build）：`run_4c3bf7b875aa-raw03b-28`（control + probe 重建、导入检查、绑定生成）。
3. 合成图生成与 CPU 测试（test）：`run_4c3bf7b875aa-raw03b-29`。
4. 准入冒烟（measure）：`run_4c3bf7b875aa-raw03b-35`（失败，发现 QualityWatch drain 的 helper 进程干扰，作废）、`-36`（失败，作废）、`-37`（2 进程通过，作废为冒烟，不采信）。
5. **正式合成 GPU（measure）**：`run_4c3bf7b875aa-raw03b-38`（87 进程，约 3 分 53 秒，exit 0）。
   `python -B <gate> --run run_4c3bf7b875aa-raw03b-38 --kind measure --wait 1200 -- python -B engine/tests/imaging_next/raw03b/raw03b_run.py --plan <temp-D>/plan-synth-03.json`
6. **分析（test）**：`run_4c3bf7b875aa-raw03b-42`（启用 GPU 模型比对）；`run_4c3bf7b875aa-raw03b-45`（18 个密集带点重算）；`run_4c3bf7b875aa-raw03b-47`（加入胶片 c0 四臂 baseline 比较，31 组），`checks.ok=true`，`failures=[]`，`warnings` 仅 B 的 GPU INV-07 保护线诊断。
7. CPU 测试（test）：`run_4c3bf7b875aa-raw03b-43`、`run_4c3bf7b875aa-raw03b-46`（21/21 通过）。
8. **作废范围**：`run_4c3bf7b875aa-raw03b-30`（87 个合成 GPU 进程）与 `-31` 分析、`-35/-36/-37` 冒烟均未使用完整 QualityWatch 准入，全部作废、不采信；`out-synth-01`、`out-smoke-*` 不进入报告。正式证据只来自 `-38` 与 `-42/-45/-47`。
9. 锁释放：每个门禁事件均记录 `acquired` 与 `released`；正式批次 exit 0 后已释放；本任务未保留活动门禁锁。
10. 保留的仓外产物：`src-baseline`、`src-control`、`src-probe`、`src-verify`、`build-control`、`build-probe`、`binding-control.json`、`binding-probe.json`、`synth-01/`、`out-synth-03/`、`summary-03.json`、`plan-synth-03.json`（供主控复核；不含实拍/私人样片）。

## 7. 风险、边界与未验证项

- **仅合成小图**：本任务未跑 `512×384` 以上中图/全幅/实拍；S01–S12 实拍、全幅与独立验证集由主控/C 负责，本报告不作实拍/全幅结论。
- **B 的 INV-07 保护线越界**：合成高饱和彩色块上 B 最大 `|Δh| = 13.42°`（保护子集），超过 12° 保护线；相对 A 劣化 1.39° < 3°。按冻结条款 B 仅保留诊断、不推荐；若需 B 进入推荐，应重新审查/调整权重或限定其适用范围，且不得根据本轮结果调参后复用同一验证集。
- **C 低端行为**：`g > 1` 时低端真导数为 0，`g < 1` 时在 `x_cap` 有一阶斜率折点（`2.5 → 2.5g`）；连续/单调通过，但极暗端数值压缩使最终 16 位全零像素从 B/D 的 668 增至 1396（c50）/2655（c100）；C 的 `grade_out > 1` 像素也较多（c50 3566、c100 4032）。属于诊断与审查项，非硬阻断；实拍需重点核暗阶可分辨性与高光触顶。
- **A 的已知缺陷**：A 在正对比度产生负零点/无界 RGB 比值并在合成图造成大量诱导全零（at01 6591、pos15 11935、c50 12989、c100 14121）；负对比度抬黑、`c < -0.8333` 反相。A 仅作为基线对照。
- **C/D 色度保持**：纯对比度配方下 C/D 色相偏移 < 0.24°；`at01` 等含曝光/亮度/高光/暗部的配方中 `grade_out` 包含后续调色，未作为算子色偏结论（已排除出 GPU 色偏审计）。
- **资源准入**：本任务为合成小图，R-HEAP/QualityWatch 峰值很小（显存 2626 MiB、堆 32 MiB）；不能替代全幅实拍的资源准入。胶片阶段临时 `pending_bytes` 峰值 2.63 MiB，最终归零；如主控要求阶段级 pending 也为零，需另核该阶段池回收语义。
- **未做独立复核**：本报告由实现方生成，尚无独立验证者复算；所有精确路径/哈希/绑定文件在仓外保留，可由主控或独立复核者离线重跑。
- **未改产品/默认/PV1/历史**：本任务仅研究子树与文档；未推送、未建 PR、未集成产品。
