# RAW-03C · PV2 线性调色 D2 窄区暗部保护：算子、协议与静态收据

[RAW-03B](RAW03B-OPS.md) · [RAW-03A](RAW03A.md) · [第三版验收](RAW-QUALITY-V3.md) · [RAW-02B](RAW02B.md)

> **ACK RAW03C-D。原人 DeepSeek Harness。研究记录，`product_eligible: false`，`campaign_kind: "quality_only"`，`timing_claims_allowed: false`。**
> 本文件只记录合成图、脱敏数学、静态测试与离树构建/绑定，不含实拍、私人样片、本地绝对路径或完整哈希。
> 基线 `a5282a2`；工作树仅新增 `engine/tests/imaging_next/raw03c/` 与本文档；未改产品、默认参数、PV1、历史、旧 RAW03B 证据或旧构建。
> 所有动态测试/构建均通过 `experiment_gate.py` 与双锁；正式 GPU 在独立协议放行后执行，当前未运行正式 GPU。

## 1. 交付物与冻结状态

- 新增子树 `engine/tests/imaging_next/raw03c/`：`raw03c_ops.py`、`raw03c_tap.hpp`、`raw03c_instrument.py`、`raw03c_synth.py`、`raw03c_run.py`、`raw03c_analyze.py`、4 个测试文件（27 个 CPU 测试）。
- 唯一新候选 **D2**；A/C/D 按 RAW03B 正式定义保留（A 逐通道现行，C 逐通道 cap=4 对数曝光，D 亮度 B 曲线）；原版对照为同构建 bounded-only control 宿主。
- 冻结的离树构建（新隔离目录，未覆盖任何 RAW03B 构建/绑定/输出）：
  - **probe 宿主**：干净 `a5282a2` + `raw03c_instrument.py`（R-HEAP bounded+ledger、严格 `RAW03C_OP`、收据/阶段探针、D2 可行域拒绝、PV1 隔离）。
  - **control 宿主**：干净 `a5282a2` + `raw03c_instrument.py --bounded-only`（仅 R-HEAP bounded，不改算子/着色器）。
  - 构建：Release、Ninja、LTO 关、静态运行时、Native RAW 开、Host 开、Desktop 关、Vulkan 必需；导入表仅系统 DLL（无第三方 DLL）。
  - 绑定记录 exe、`spk_view_grade_linear.spv`、resources 清单（338 文件）与 6 个探针源文件哈希；批前/批后校验，所有检查为 `true`。精确哈希与仓外路径由主控私信获取。
- 静态验证：CPU 测试 **27/27 通过**；INV-04 冻结局部/波段、INV-07 色相/彩度、`operator_checks` 全通过；Linux 无 `ctypes.WinDLL` 导入模拟通过；插桩确定性、无固定 `slangc` fallback、D2 冲突反例与可行域均有 CPU 测试覆盖。
- 正式 GPU 尚未执行：等待独立协议放行；可执行计划与绑定已冻结，放行后只切换 `RAW03C_OP=A/C/D/D2` 运行同一构建，不重建旧目录。

## 2. 最小接口、收据与 PV1

| 项 | 约定 |
| --- | --- |
| `RAW03C_OP` | 未设置→A；仅精确 `A`、`C`、`D`、`D2`；空字符串、小写、未知值显式报错拒绝，不回退 A。 |
| PV1 | 仅 A/未设置；`C`、`D`、`D2` 在 PV1 显式报错（`RAW03C_OP C/D/D2 requires PV2 linear grade`）。 |
| D2 范围 | 仅 PV2；对比度滑杆可行域 `[-83.3333, 100]`（`c in [-5/6, 1]`）；`c != 0` 且低于下界显式报错，不静默回退。A/C/D 保持 `[-100, 100]`。 |
| `RAW03A_RECEIPT` | 每路径/调用写兼容收据：`probe:"raw03c"`、`host_kind:"probe"`、`call`、`arm_requested`、`arm_effective`、`raw03c_op`、`campaign_kind:"quality_only"`、`timing_claims_allowed:false`、`process_version`、`working_linear`、`grade_kernel`、`adjustments`、`print_w/h`、`target_space`、`no_film`、`export_intent`、`rgba16`、`proof_long_edge`。`arm_requested == arm_effective`。 |
| `RAW03A_STAGE_DIR` | 可选；设置时写 `grade_in.f32`、`grade.f32`、`path.json`；未设置时只写收据、无浮点转储。 |
| `RAW01D_HEAPS` / `RAW01D_STAGES` | 沿用 RAW03B R-HEAP bounded+ledger 与阶段审计；control 仅 bounded。 |
| 收据核验 | driver 逐行核 `probe`、`host_kind`、`arm_requested/effective`、`raw03c_op`、`campaign_kind`、`timing_claims_allowed`、`grade_kernel`、`process_version`、`working_linear`、全部调整参数、尺寸；批前/批后重核绑定。 |

## 3. D2 冻结数学

记 `p = 0.18`，`c = s / 100`，`k = 1 + 1.2 c`，`g = max(k, 0.05)`；`Y = (0.288, 0.7119, 0.0001)·RGB`。A 亮度响应为 `L_A(Y) = p + (Y - p) k`。A 在 `k > 1` 时逐通道截黑点 `x_z = p (k-1)/k`，其亮度零点同为 `Y_z = p (k-1)/k`；`c in (0, 1]` 时 `Y_z in (0, 0.09818]`。

D 亮度曲线 `T_D(Y) = B_tone(Y; g)`，其中 `B_tone(x;g)` 为：`x < 0` 恒等；`0 <= x <= p` 时 `x - (g-1)(p-x) u^2 (2-u)^2`，`u = clamp(x/p, 0, 1)`；`x > p` 时 `p + (x-p)g`。

**D2 固定暗带**：`Y_LO = 0.06`，`Y_HI = 0.12`。`Y_HI < p/sqrt(2) = 0.12728`，且覆盖全部正对比度 A 截黑点（最大 `0.09818 < 0.12`）；`±0.05 EV` 与 `±0.5 EV` 中灰带、中灰点均严格在暗带之外。`Y <= 1e-12` 恒等；`Y > 1e-12` 输出 `RGB * T_D2(Y) / Y`：

| 区间 | `T_D2(Y)` |
| --- | --- |
| `Y <= Y_LO` | `T_D(Y) = B_tone(Y; g)`（D 亮度曲线保护暗部） |
| `Y >= Y_HI` | `L_A(Y) = p + (Y - p) k`（A 亮度响应） |
| `Y_LO < Y < Y_HI` | 单调三次 Hermite：端点 `v0 = B_tone(Y_LO; g)`、`v1 = L_A(Y_HI)`；端点斜率 `m0 = max(B_tone'(Y_LO;g), 0)`、`m1 = max(k, 0)`；`sec = (v1-v0)/(Y_HI-Y_LO)`；`alpha=m0/sec`、`beta=m1/sec`；若 `alpha^2+beta^2 > 9`，两斜率同乘 `3/sqrt(alpha^2+beta^2)`（Fritsch-Carlson），保证连续单调。 |

`c = 0` 时 D2 为精确恒等（`g=1`、`B_tone=Y`、`L_A=Y`，Hermite 退化为线性恒等；host 在对比度为 0 时跳过对比度算术）。

### 3.1 边界、通道、负值与不变量

- **色彩/通道**：`Y > 1e-12` 时 D2 以正比值 `T_D2(Y)/Y` 整体缩放 RGB，保持色度/色相（与 D 同）；负通道随整体缩放保持负值；`Y <= 1e-12` 时 RGB 恒等。暗带外（`Y >= 0.12`）D2 匹配 A 的**亮度响应**，中性灰与 A 逐值一致；彩色像素不等于 A 的逐通道结果（这是色相保持与逐通道 A 的冲突，见 §4）。
- **负值**：`Y <= 1e-12` 恒等（含负 Y、混合符号低 Y）；`Y > 1e-12` 时正比值缩放全部通道，不改变负通道符号；`B_tone(Y)/Y -> 1` 当 `Y -> 0+`，故在 `Y=0` 两侧连续；低 Y 纯蓝 `(0,0,1)` 比值约 `0.997..1.002`，无除小 Y 放大；负对比度亮通道纯蓝在可行域内不超过 `max(in, 1.5)`（测试覆盖）。
- **连续/单调**：可行域 `c in [-5/6, 1]` 内标量 `T_D2` 连续、输入单调不减（Hermite 斜率钳制）；参数单调非严格：固定 `Y < p` 随 c 非增，`Y > p` 随 c 非减（CPU 测试覆盖）。`c < -5/6` 时 A 亮度斜率 `k < 0`，D2 在暗带外随输入递减，因此显式拒绝。
- **零恒等与真黑**：`c=0` 逐位恒等；可行域内 `T_D2(0)=0`，真黑 `0` 恒为 `0`，正输入非负，有限。
- **增益上限**：D2 的 RGB 比值数学界为 `max(k, v0/Y_LO, v1/Y_LO, 1 + R max(0,1-g)) <= 3.0 < GAIN_CAP = 4`（`R = 0.619684...`）；采样最大导数 `< 4`（CPU 报告）；C 保持 cap=4；D/D2 分段比值界见 `raw03c_ops.piecewise_bounds`。
- **等中灰及反差**：中灰 `Y=0.18` 固定；`±0.05 EV` 局部/对数斜率、`±0.5 EV` 波段与 A 完全一致（`Y_HI=0.12 < 0.12728`）；INV-04 冻结局部点（-50..100）与波段点（-30..50）`rel_local/rel_log=0`、`rel_band=0`，反作弊检查通过。
- **可行域**：D2 `c in [-5/6, 1]`（滑杆 `[-83.3333, 100]`）；`c=0` 恒等；`c < -5/6` 显式拒绝。A/C/D 全滑杆 `[-100, 100]`。

## 4. 冲突、反例与可行区（不多轮调参）

| 冲突/问题 | 明确反例 | 冻结选择/可行区 |
| --- | --- | --- |
| 暗带外逐通道 A vs 色相保持 | `RGB=(0.40,0.10,0.05)`、`c=+0.50`：`Y≈0.186 > 0.12`；D2 为 `RGB * L_A(Y)/Y`，保持色度，不等于 A 逐通道 | 采用亮度响应匹配 A、色度保持；中性灰精确等于 A；要求逐通道 A 则与色相保持冲突 |
| 负对比度暗带外保持 A vs 真黑 | `c=-0.25` 中性 `0`：A 输出 `+0.054`，D2 输出 `0` | D2 全可行域暗带使用 D 曲线保护真黑；若严格要求 `c<0` 暗带外等于 A，则与真黑零冲突 |
| 随 c 移动的窄带 vs 参数单调 | 若暗带随 `Y_z` 移动（如 `[Y_z/4, 5Y_z/4]`），固定 `Y=0.01` 在 `c=0.039 -> 0.237` 时输出随 c 上升，破坏参数单调 | 冻结固定暗带 `[0, 0.12]` 与固定过渡 `[0.06, 0.12]`；D 与 A 对固定 Y 的 c 单调性组合后保持参数单调 |
| 可行域外单调 | `c=-1`（`k=-0.2`），`Y=0.2 -> 0.5`：`L_A=0.176 -> 0.116` 递减 | D2 显式拒绝 `c < -5/6`；可行域 `[-5/6, 1]` |
| 平滑 C1 vs 连续单调 | `c=+1.00` 时 `alpha^2+beta^2>9`，Fritsch-Carlson 钳制使 `Y_LO`/`Y_HI` 端点导数跳变（内部 C1、边界 C0） | 采用连续单调优先；`smoothness_clamp_at_100` 记录为诊断，不宣称 C1；要求 C1 与窄带/单调/D>A 同时成立时冲突 |
| 混合符号负通道 | `(-0.02, 0.05, 0.50)` 的 `Y > 1e-12`，负通道随整体正比值缩放；`(-0.02, 0.008, 0.50)` 的 `Y < 0` 恒等 | 明确按 `Y <= 1e-12` 恒等、`Y > 1e-12` 整体缩放；不承诺混合符号逐通道恒等 |
| 导数解析上界 | 保守解析界 `max(m0,m1,3*sec)` 在 `c=-0.75` 达 `4.033`，略高于 4；采样最大导数 `< 4` | RGB 比值上界 `<= 3.0 < 4`；增益上限以 RGB 比值/采样为准，解析导数界保守记录，不据此宣称 C1 或导数 cap=4 |

## 5. 静态实现与验证收据

- 插桩：`raw03c_instrument.py` 生成 `view_process.cpp`（`raw03c_tap.hpp`、严格臂名、PV1/D2 范围拒绝、收据/阶段）、`layer2_linear.slang`（`raw03c_C`、`raw03c_D`、`raw03c_D2`、`settings[61]` 选臂）、`spk_view_grade_linear.comp`（等价 GLSL 与 source SHA 更新）、R-HEAP bounded+ledger。`slangc` 仅显式 `--slangc`、`RAW03C_SLANGC` 或 PATH；无本机固定盘 fallback；本次探针源用显式 `slangc` 重新生成并冻结。
- CPU 测试（门禁 test 批次 `run_4c3bf7b875aa-raw03c-14`，27/27 通过）：A/C/D/D2 校准、零恒等、真黑/负值、输入/参数单调、INV-04、INV-07、C cap=4、D/D2 色度保持、D2 固定带/Hermite/拒绝范围、D2 冲突反例、D2 增益/负值安全、分段数学界、合成 DNG、插桩确定性与硬链接/工作树拒绝、无 `slangc` fallback、分析器无摘要/哈希输出、Linux 无 `WinDLL` 导入。
- 源码准备门禁批次 `run_4c3bf7b875aa-raw03c-13`（干净 `a5282a2` 导出、control bounded-only、probe 显式 `slangc` 生成）与计划冻结批次 `run_4c3bf7b875aa-raw03c-15`（90 个合成 GPU 计划项）。
- 构建门禁批次 `run_4c3bf7b875aa-raw03c-build-01`：control 与 probe 均成功；绑定 `binding-control.json`/`binding-probe.json` 由 `raw03c_run.py --bind-out` 生成并逐项校验 `exe`、`shader`、`resources_manifest`、`resources_files` 为 `true`。
- 保留的仓外新产物（供主控复核，不含实拍/私人样片；旧 RAW03B 目录未动）：`src-baseline`、`src-control`、`src-probe`、`build-control`、`build-probe`、`binding-control.json`、`binding-probe.json`、`synth-01/`、计划文件（待正式 GPU 放行）。

## 6. 正式 GPU 可执行协议（待独立放行）

放行后在同一离树 probe 宿主上仅切换 `RAW03C_OP`，按以下完整合成矩阵串行执行；每进程独立、完整 QualityWatch 准入/排空、空载/显存/温度/资源全部门禁，失败或越线整批弃用并重跑，不拼接。所有命令走 `experiment_gate.py --kind measure --wait 1800`。

- 宿主：control（`op=orig`）与 probe（`op=A/C/D/D2`）同构建、同资源；每批前后重核绑定与资源清单。
- 矩阵：`patches` 与 `ramp` 合成图；配方 `zero`、`at01`（曝光 +0.18、对比度 +4、亮度 +13、高光 −45、阴影 +1）、`pos15`、`neg25`、`neg50`、`c50`、`c100`、`disabled`；每配方四臂 A/C/D/D2 与 control 原版对照；`patches` 走 `view/view/proof/export` 多表面，`ramp` 走 `view`；胶片保护组 `film_c0`/`film_pos15`（Vision3 50D + 2383，种子 211，颗粒/光晕/眩光/扫描锐化关）；PV1 `zero`/`pos15` 只测 control 与 A 并逐值对照，PV1 拒绝 C/D/D2；非法臂名（空、小写、未知）拒绝；D2 越界 `-100` 拒绝；无 `RAW03A_STAGE_DIR` 与默认 A 收据检查；D2 零强度四臂/原版恒等检查。
- 收据：每行核 `probe:"raw03c"`、`arm_requested/effective`、`raw03c_op`、`campaign_kind`、`timing_claims_allowed:false`、`grade_kernel`、版本、参数、尺寸；阶段浮点探针与收据 `path.json` 一致；R-HEAP 审计 faults/pending=0。
- 产物：新隔离输出目录、脱敏 summary（无摘要/哈希字段）、完整 CSV/报告；不覆盖旧 RAW03B 证据；不触碰实拍/私人图像/原始日志；不推送。

## 7. 待办与放行请求

- 已完成：ACK/最小接口、D2 数学与冲突/可行区、静态实现、27 项 CPU 测试、离树同构建 control/probe、绑定冻结、协议文档。
- 待独立协议放行：正式 GPU 合成矩阵（A/C/D/D2 同构建、原版对照、PV1 隔离、资源绑定、完整合成）；放行前不执行 measure/GPU，不重建旧构建，不修改产品/PV1。
- 放行后按本文件 §6 执行，全部通过后再写最终脱敏汇总并独立提交；未通过或冲突未决则保留负结果。





