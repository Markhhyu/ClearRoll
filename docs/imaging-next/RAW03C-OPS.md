# RAW-03C · PV2 线性调色 D2 动态窄区暗部保护：算子、协议与静态收据

[RAW-03B](RAW03B-OPS.md) · [RAW-03A](RAW03A.md) · [第三版验收](RAW-QUALITY-V3.md) · [RAW-02B](RAW02B.md)

> **ACK RAW03C-D。原人 DeepSeek Harness。研究记录，`product_eligible: false`，`campaign_kind: "quality_only"`，`timing_claims_allowed: false`。**
> 本文件只记录合成图、脱敏数学、静态测试与离树构建/绑定，不含实拍、私人样片、本地绝对路径或完整哈希。
> 基线 `a5282a2`；工作树仅新增 `engine/tests/imaging_next/raw03c/` 与本文档；未改产品、默认参数、PV1、历史或旧 RAW03B 证据。
> 所有动态测试/构建/正式合成均通过 `experiment_gate.py` 与双锁；R3 正式 GPU 已按独立协议放行完成，脱敏结果见 §8。

## 1. 交付物与当前冻结状态

- 新增子树 `engine/tests/imaging_next/raw03c/`：`raw03c_ops.py`、`raw03c_tap.hpp`、`raw03c_instrument.py`、`raw03c_synth.py`、`raw03c_run.py`、`raw03c_analyze.py`、4 个测试文件（27 个 CPU 测试）。
- 唯一新候选 **D2**；A/C/D 按 RAW03B 正式定义保留（A 逐通道现行，C 逐通道 cap=4 对数曝光，D 亮度 B 曲线）；原版对照为同构建 bounded-only control 宿主。
- **版本状态**：固定暗带 `[0.06, 0.12]` 版与 253ed23 正向去截断版均不采纳。当前唯一版按 `msg_6832e621ed8c` 与 A R2 条件 3C-P01/3C-P02 修复：保持 `Y<=eps=1e-12` 恒等；`Y>eps` 取 `max(eps,T_orig)`，正向内段比值 `max(eps/Y,(k/3)(Y/j)^2)`，`j` 及以上用稳定 `k*(Y-t)` 防抵消；float32 `j<=1e-12` 防护退化为恒等；负向固定 `g_D=max(0.05,k)`，`k<0` 在宿主与 CPU 显式拒绝；其他数学不变。旧开发构建/绑定/计划（`build-control`/`build-probe`、`binding-control.json`/`binding-probe.json`、`plan-synth-01.json`）**仅作开发暂存并作废、隔离保留**，不用于正式 GPU；旧 RAW03B 目录未动。
- **当前版本（唯一一版，R2 构建与 R3 正式合成已完成）**：静态实现、CPU 测试、离树新构建与绑定、完整合成计划均已冻结；R3 正式合成/分析结果见 §8（§5/§6 中“未跑 GPU/待放行”为 R3 放行前的历史记录，不再代表当前状态）。
- 静态验证：CPU 测试 **27/27 通过**（门禁 test `run_4c3bf7b875aa-raw03c-22`）；带内等价/可行性复核 `run_4c3bf7b875aa-raw03c-20`；INV-04、INV-07、`operator_checks`、Linux 无 `ctypes.WinDLL` 导入模拟通过；D2 动态正向/负向分支、`eps` 平台、3C-P01 `j<=1e-12` 防护、3C-P02 `k<0` 拒绝、混合负值连续性、参数单调、有限精度、冲突反例与可行域均有 CPU 测试覆盖。
- 正式构建/绑定/计划：新隔离目录 `src-control-r2`/`src-probe-r2`、`build-control-r2`/`build-probe-r2`、`binding-control-r2.json`/`binding-probe-r2.json`、`plan-synth-r2.json`（90 项，输出 `out-synth-r2`）；旧开发目录/绑定/计划隔离保留且作废。
- **R3 正式结果（已完成）**：A R3 条件通过后，门禁 test `run_4c3bf7b875aa-raw03c-26`/`-27` 重核 clean `bf752a2` 的 raw03c/raw03b explicit/env/PATH 重插桩 6 探针源字节/哈希一致、C04 无固定盘 fallback、`ba66cc4` clean 与 r2 绑定全 `true`；随后门禁 measure `run_4c3bf7b875aa-raw03c-measure-01` 跑完 r2 合成 90 项（81 ok + 9 expected_error，aborted false，watch_ok 90/90，绑定首尾完全一致，failures 0，warnings 仅 3 条已知 C 色相负证据），分析门禁 test `-28`/`-29`/`-30` 通过（31/31 对照逐字节一致、15/15 grade_in 一致、operator/INV-04/INV-07 全过、D2 无告警）。C 另负责小/中/全三尺寸与回退，未在本批重复。

## 2. 最小接口、收据与 PV1

| 项 | 约定 |
| --- | --- |
| `RAW03C_OP` | 未设置→A；仅精确 `A`、`C`、`D`、`D2`；空字符串、小写、未知值显式报错拒绝，不回退 A。 |
| PV1 | 仅 A/未设置；`C`、`D`、`D2` 在 PV1 显式报错（`RAW03C_OP C/D/D2 requires PV2 linear grade`）。 |
| D2 范围 | 仅 PV2；对比度滑杆可行域 `[-83.3333, 100]`（`c in [-5/6, 1]`）；`c != 0` 且低于下界显式报错，不静默回退；`k<0` 明确不可能。A/C/D 保持 `[-100, 100]`。 |
| `RAW03A_RECEIPT` | 每路径/调用写兼容收据：`probe:"raw03c"`、`host_kind:"probe"`、`call`、`arm_requested`、`arm_effective`、`raw03c_op`、`campaign_kind:"quality_only"`、`timing_claims_allowed:false`、`process_version`、`working_linear`、`grade_kernel`、`adjustments`、`print_w/h`、`target_space`、`no_film`、`export_intent`、`rgba16`、`proof_long_edge`。`arm_requested == arm_effective`。 |
| `RAW03A_STAGE_DIR` | 可选；设置时写 `grade_in.f32`、`grade.f32`、`path.json`；未设置时只写收据、无浮点转储。 |
| `RAW01D_HEAPS` / `RAW01D_STAGES` | 沿用 RAW03B R-HEAP bounded+ledger 与阶段审计；control 仅 bounded。 |
| 收据核验 | driver 逐行核 `probe`、`host_kind`、`arm_requested/effective`、`raw03c_op`、`campaign_kind`、`timing_claims_allowed`、`grade_kernel`、`process_version`、`working_linear`、全部调整参数、尺寸；批前/批后重核绑定。 |

## 3. D2 冻结数学（当前唯一版本，含 `eps` 平台修复）

记 `p = 0.18`，`c = s / 100`，`k = 1 + 1.2 c`，`g = max(k, 0.05)`，`eps = 1e-12`；`Y = (0.288, 0.7119, 0.0001)·RGB`。A 亮度响应 `L_A(Y) = p + (Y-p) k`；正对比度截黑点 `t = p (k-1)/k`，`k>1` 时 `t>0`，`c in (0,1]` 时 `t in (0, 0.09818]`。

D 亮度曲线 `T_D(Y) = B_tone(Y; g)`：`x < 0` 恒等；`0 <= x <= p` 时 `x - (g-1)(p-x) u^2 (2-u)^2`，`u = clamp(x/p,0,1)`；`x > p` 时 `p + (x-p)g`。

### 3.1 正向 `k > 1`（`c in (0, 1]`）

- 令 `t = p (k-1)/k`，`j = 1.5 t`；`j` 在 `+4/+15/+50/+100` 为 `0.01237 / 0.04119 / 0.10125 / 0.14727`。`+100` 的 `j=0.14727` 低于中灰 `±0.05 EV` 下沿 `0.17387`，不影响实用带；`±0.5 EV` 波段要求仅到 `c=0.50`，此时 `j=0.10125 < 0.12728`。
- `Y <= eps`：恒等（输出原 RGB，`T=Y`）。
- `Y > eps`：`T(Y) = max(eps, T_orig(Y))`，其中：
  - `eps < Y < j`：`T_orig = (k/3) Y (Y/j)^2`，输出比值 `T/Y = max(eps/Y, (k/3)(Y/j)^2)`；`T_orig'(Y)=k (Y/j)^2`，`T_orig(0)=0`、`T_orig'(0)=0`，在 `Y=j` 处 `T_orig=0.5 p(k-1)`、`T_orig'=k`，与 A 亮度 C1 相接。
  - `Y >= j`：`T_orig = k (Y - t)`（稳定写法，避免 `p+(Y-p)k` 在 `t` 附近抵消）；输出比值 `max(eps, k(Y-t))/Y`。
- 实现：`Y<=eps` 原样返回；`Y>eps` 内段直接算 `max(eps/Y, (k/3)(Y/j)^2)` 乘 RGB，外段用 `max(eps, k*(Y-t))/Y` 乘 RGB；`j<=1e-12` 浮点防护退化为恒等（CPU 测试覆盖 `c=1e-8..1e-4` 时 `j>0` 且有限）。
- **3C-P01**：float32 下 `j<=1e-12` 时正向防护退化为恒等（`j=1.5*p(k-1)/k`，极小正 c 时避免除极小 `j`）；CPU 与着色器均按 `j>1e-12` 判断。
- `T(Y)` 在 `Y=eps` 连续：`T(eps)=eps`，`Y>eps` 时 `max(eps,T_orig)=eps` 直到 `T_orig` 超过 `eps`；极小 `T=eps` 平台结束于 `Y_seam`（`+4/+15/+50/+100` 约 `7.59e-6 / 1.63e-5 / 2.68e-5 / 3.09e-5`），平台期间标量 `T` 非降、输出 `RGB*(eps/Y)`，混合负值在 `eps` 处比值趋于 1、连续。
- 正向不保留旧版 `Y<=0` 才恒等的去截断写法；`eps=1e-12` 固定。真黑 `Y=0` 输出 0；正通道非负；负通道随正比值缩放；色度/色相保持；比值上界 `<= max(1,k)=k <= 2.2`；低 Y 纯蓝 `(0,0,1)` 比值约 `3.4e-7..2.3e-5`（`+4..+100`），无放大。

### 3.2 `eps=1e-12` 恒等、沿零平台接缝与混合负值说明

- **处理**：保持 `Y<=eps` 恒等；`Y>eps` 取 `T=max(eps,T_orig)`，内段比值 `max(eps/Y,(k/3)(Y/j)^2)`，外段稳定 `k(Y-t)` 后同取 `max(eps,T)`。这消除了 253ed23 在 `1e-12` 附近的跌落，且保持混合负值在 `eps` 处连续。
- **沿零接缝反例**：若只用原始立方 `T_orig=(k/3)Y(Y/j)^2` 而不取 `max(eps,T)`，`Y=eps*1.01` 时 `+4/+15/+50/+100` 的 `T_orig` 约为 `2.35e-33 / 2.39e-34 / 5.36e-35 / 3.48e-35`，远小于 `Y=eps` 的恒等值 `1e-12`，产生回落；取 `max(eps,T)` 后该处 `T=eps=1e-12`，标量非降。平台接缝 `Y=eps`（恒等斜率 1 → 平台斜率 0）与 `Y=Y_seam`（平台斜率 0 → 立方斜率 >0）为 C0 诊断；`Y=j` 处仍 C1。
- **混合负值反例与说明**：取混合符号基色 `RGB=(-0.02,0.05,0.50)`（`Y≈0.029885`），缩放到 `Y=0.99eps`（`Y<=eps`）输出原 RGB；缩放到 `Y=1.01eps`（`Y>eps`）比值 `max(eps/Y, 极小立方)=0.9901`，输出与 `Y=0.99eps` 的逐通道最大差约 `1.67e-13`（即连续）；精确 `Y=0` 落在恒等区内。负向分支保留 `Y<=1e-12` 恒等，因 `B_tone'(0)=1`、`T/Y->1`，同样连续单调。
- **说明**：`eps` 平台只影响 `Y in (1e-12, ~1e-5)` 的极微量段；中灰、`±0.05 EV`、`±0.5 EV` 实用带均在其外，带内等价不受影响（§3.4）。

### 3.3 负向 `k <= 1`（`c in [-5/6, 0]`）

- 保留原固定暗带方案（未改数学）：`Y <= 1e-12` 恒等；`Y <= 0.06` 用 `T_D(Y)=B_tone(Y;g)`；`0.06 < Y < 0.12` 用 Fritsch-Carlson 钳制单调三次 Hermite 从 `(0.06, B_tone(0.06;g))` 到 `(0.12, L_A(0.12))`，端点斜率 `(max(B_tone'(0.06;g),0), max(k,0))`；`Y >= 0.12` 用 `L_A(Y)`；`Y > 1e-12` 输出 `RGB*T/Y`。
- 负向可行域 `c in [-5/6, 0]`；`c=-5/6`（`k=0`）仍单调；`k<0`（`c<-5/6`）明确不可能，显式拒绝；负向低端 `T'(0)=1`。
- **3C-P02**：负向暗部固定 `g_D=max(0.05,k)`；`k<0`（`c<-5/6`）在宿主 `view_process.cpp` 与 CPU `operator_d2` 均显式拒绝（错误含 `k<0 impossible` 与 `outside feasible range`），不回退 A。
- `c=0`（`k=1`）精确恒等；host 对比度为 0 跳过算术；数学上 D 曲线与 A 亮度均退化为恒等。

### 3.4 可行域、带内等价与不变量

- **可行域**：D2 `c in [-5/6, 1]`（滑杆 `[-83.3333, 100]`）；`c=0` 恒等；`c < -5/6`（`k<0`）显式拒绝；A/C/D 全滑杆 `[-100, 100]`。
- **连续/单调**：正向 `T=max(eps,T_orig)` 在 `Y=eps` 连续、`Y>eps` 非降（平台后递增），`Y=j` 处 C1；负向旧固定带连续单调。输入单调（可行域）与参数单调（固定 `Y<p` 随 c 非增，`Y>p` 随 c 非减）均通过 CPU 测试；`Y=eps` 与 `Y=Y_seam` 为 C0 平台接缝诊断。
- **带内等价**：中灰 `Y=0.18` 精确固定；正向 `±0.05 EV` 局部/对数斜率在全部 `c in (0,1]` 与 A 一致（`j_max=0.14727 < 0.17387`）；`±0.5 EV` 波段在 `c in [-0.30, 0.50]` 与 A 一致（`j<=0.10125 < 0.12728`）；`c=+100` 波段对数斜率偏差约 `5.07%`，但该点不在 RAW03B INV-04 波段冻结要求内，`±0.05 EV` 局部/对数偏差仍 `<0.1%`；负向波段/局部与 A 一致。INV-04 冻结局部点（-50..100）与波段点（-30..50）全通过，反作弊检查通过；`run_4c3bf7b875aa-raw03c-20` 复核带内等价与可行性通过。
- **真黑/负值/增益**：可行域内 `Y=0` 真黑 0；正输入非负；`Y<=eps` 恒等（含混合符号）；`Y>eps` 正比值缩放全部通道（含负通道）。正向 RGB 比值上界 `<= k <= 2.2`；负向旧界 `<= 2.9`；总体 `<= 2.9 < GAIN_CAP = 4`。负向保守解析导数界在 `c=-0.75` 为 `4.033`（略高于 4，采样最大导数 `<4`）；正向导数 `<=k<=2.2`（`Y<=eps` 恒等段导数 1）。负对比度亮通道纯蓝 `<= max(in,1.5)`（测试覆盖）。
- **色彩/通道**：`Y>eps` 时 D2 以正比值整体缩放 RGB，保持色度/色相；暗区外（正向 `Y>=j`、负向 `Y>=0.12`）匹配 A 亮度响应，中性灰与 A 逐值一致；彩色像素不等于 A 逐通道结果（见 §4）。

## 4. 冲突、反例与可行区（只此一版）

| 冲突/问题 | 明确反例 | 冻结选择/可行区 |
| --- | --- | --- |
| 固定 `[0.06,0.12]` 暗带 | `+4` 截黑 `t=0.00824`：旧固定带在 `Y<=0.06` 等于 D，`D2(t)=D(t)=0.00818`；`+15` `t=0.02746`：旧 `D2(t)=D(t)=0.02528` | 固定带不准入；正向改动态窄区 `t,j=1.5t`，`+4` 新 `D2(t)=0.00128`、`+15` 新 `D2(t)=0.00480`；负向保留原固定带 |
| 暗区外逐通道 A vs 色相保持 | `RGB=(0.40,0.10,0.05)`、`c=+0.50`：`Y≈0.186 > j=0.10125`；D2 为 `RGB*L_A(Y)/Y`，保持色度，不等于 A 逐通道 | 采用亮度响应匹配 A、色度保持；中性灰精确等于 A；要求逐通道 A 则与色相保持冲突 |
| 负对比度暗区外保持 A vs 真黑 | `c=-0.25` 中性 `0`：A 输出 `+0.054`，D2 负向分支输出 `0` | 负向保留固定带保护真黑；若严格要求 `c<0` 暗区外等于 A，则与真黑零冲突 |
| `Y<=eps` 恒等 vs 沿零单调/混合负值 | 原始立方在 `Y=eps*1.01` 约 `1e-33`，远低于 `Y=eps` 恒等 `1e-12`，产生回落；253ed23 去截断后混合符号零点不连续 | 固定 `eps=1e-12`：`Y<=eps` 恒等；`Y>eps` 取 `max(eps,T)`；内段比值 `max(eps/Y,(k/3)(Y/j)^2)`；外段稳定 `k(Y-t)`；混合负值在 `eps` 处连续（差约 `1.7e-13`）；平台接缝 C0 诊断 |
| 沿零平台接缝 | `Y=eps`：恒等斜率 1 → 平台斜率 0；`Y=Y_seam≈7.59e-6..3.09e-5`：平台斜率 0 → 立方斜率 >0 | 作为 C0 诊断如实记录；标量非降、无回落；`Y=j` 处 C1；平台仅极微量段，带内等价不变 |
| 可行域外单调 | `c=-1`（`k=-0.2`），`Y=0.2 -> 0.5`：`L_A=0.176 -> 0.116` 递减 | `k<0` 明确不可能；D2 显式拒绝 `c < -5/6`；可行域 `[-5/6, 1]` |
| 平滑性 | 正向 `Y=j` C1；`Y=eps`/`Y_seam` 为 C0 平台接缝；负向保留旧 Hermite 钳制诊断 | 连续单调优先；`Y=j` C1，`eps` 平台接缝 C0 诊断 |
| 导数解析上界 | 负向保守解析界在 `c=-0.75` 为 `4.033`，略高于 4；采样最大导数 `<4`；正向导数 `<=k<=2.2` | RGB 比值上界 `<=2.9 < 4`；增益上限以 RGB 比值/采样为准，解析导数界保守记录 |

## 5. 静态实现与验证收据

> **历史范围说明**：本节记录 R3 正式放行前的静态实现与验证收据；本节中“未跑 GPU”“`out-synth-r2` 未创建”“待 A 终版放行”等均为 R3 放行前的历史状态，R3 正式合成后已执行并见 §8，不与正式证据矛盾。

- 插桩：`raw03c_instrument.py` 生成 `view_process.cpp`（`raw03c_tap.hpp`、严格臂名、PV1/D2 范围拒绝、收据/阶段）、`layer2_linear.slang`（`raw03c_C`、`raw03c_D`、`eps` 平台动态正向/负向原段 `raw03c_D2`、`settings[61]` 选臂）、`spk_view_grade_linear.comp`（等价 GLSL 与 source SHA 更新）、R-HEAP bounded+ledger。`slangc` 仅显式 `--slangc`、`RAW03C_SLANGC` 或 PATH；无本机固定盘 fallback。
- CPU 测试（门禁 test `run_4c3bf7b875aa-raw03c-22`，27/27 通过）：A/C/D/D2 校准、零恒等、真黑/负值、输入/参数单调、INV-04、INV-07、C cap=4、D/D2 色度保持、D2 正向动态窄区/负向原段、`eps` 恒等与 `max(eps,T)` 平台、3C-P01 `j<=1e-12` 防护、3C-P02 `k<0` 宿主/CPU 拒绝、`j` 处 C1、固定带反例、`1e-12` 冲突与混合负值连续性、小 `c` 有限精度、D2 拒绝范围、D2 增益/负值安全、分段数学界、合成 DNG、插桩确定性/硬链接/工作树拒绝、无 `slangc` fallback、分析器无摘要/哈希输出、Linux 无 `WinDLL` 导入。
- 带内等价/可行性复核（门禁 test `run_4c3bf7b875aa-raw03c-20`）：密集输入单调非降、参数单调、局部/对数/波段与 A 等价、平台接缝数值、混合负值在 `eps` 连续；`+100` 波段偏差 5.07% 仅作诊断（不在 INV-04 波段要求内）。
- **旧开发构建/绑定作废且隔离保留**：`run_4c3bf7b875aa-raw03c-build-01` 的旧 `src-control`/`src-probe`、`build-control`/`build-probe`、`binding-control.json`/`binding-probe.json`、`plan-synth-01.json` 基于旧固定带版本，只作开发暂存，不用于正式 GPU、不写入正式证据；旧 RAW03B 目录未动。
- **R2 新构建/绑定/计划**：门禁 test `run_4c3bf7b875aa-raw03c-23` 从干净 `a5282a2` 重新生成 `src-control-r2`/`src-probe-r2`；门禁 build `run_4c3bf7b875aa-raw03c-build-02` 构建 `build-control-r2`/`build-probe-r2` 并生成 `binding-control-r2.json`/`binding-probe-r2.json`，绑定 `exe`/`shader`/`resources_manifest`/`resources_files` 全部为 `true`，338 资源文件，探针 6 源文件哈希记录在绑定中；门禁 test `run_4c3bf7b875aa-raw03c-24` 生成 `plan-synth-r2.json`（90 项，输出 `out-synth-r2`）。精确哈希与仓外路径由主控私信获取。
- 最终静态复核（门禁 test `run_4c3bf7b875aa-raw03c-25`，R3 放行前历史记录）：27/27 通过；报告 2 个表格块 0 错误、无本地路径/完整哈希；R2 绑定批前/批后全 `true`；旧开发绑定未被覆盖且与旧 RAW03B 绑定隔离；`plan-synth-r2.json` 90 项且当时 `out-synth-r2` 未创建（当时未跑 GPU；R3 正式合成后已创建并完成，见 §8）。
- 保留的仓外产物（不含实拍/私人样片）：`src-baseline`、作废的旧 `src-control`/`src-probe`/`build-control`/`build-probe`/旧绑定/旧计划、以及新的 `src-control-r2`/`src-probe-r2`/`build-control-r2`/`build-probe-r2`/`binding-control-r2.json`/`binding-probe-r2.json`/`plan-synth-r2.json`。

## 6. 正式 GPU 可执行协议（R3 放行前历史协议；R3 已按此执行，结果见 §8）

历史放行流程（R3 放行前记录）：R2 静态公式已按 A 条件冻结；A 已批准 R2 构建，新隔离目录 control/probe、绑定与完整合成计划已生成；当时正式终版尚待 A 复核放行后才执行 measure/GPU；旧开发绑定和旧计划作废且隔离保留，不覆盖旧 RAW03B 目录，不改产品/PV1。R3 放行后已按本协议完成 measure `run_4c3bf7b875aa-raw03c-measure-01`，当前正式证据见 §8。

- 宿主：control（`op=orig`）与 probe（`op=A/C/D/D2`）同构建、同资源；每批前后重核绑定与资源清单。
- 矩阵：`patches` 与 `ramp` 合成图；配方 `zero`、`at01`（曝光 +0.18、对比度 +4、亮度 +13、高光 −45、阴影 +1）、`pos15`、`neg25`、`neg50`、`c50`、`c100`、`disabled`；每配方四臂 A/C/D/D2 与 control 原版对照；`patches` 走 `view/view/proof/export` 多表面，`ramp` 走 `view`；胶片保护组 `film_c0`/`film_pos15`（Vision3 50D + 2383，种子 211，颗粒/光晕/眩光/扫描锐化关）；PV1 `zero`/`pos15` 只测 control 与 A 并逐值对照，PV1 拒绝 C/D/D2；非法臂名（空、小写、未知）拒绝；D2 越界 `-100` 拒绝；无 `RAW03A_STAGE_DIR` 与默认 A 收据检查；D2 零强度四臂/原版恒等检查。
- 收据：每行核 `probe:"raw03c"`、`arm_requested/effective`、`raw03c_op`、`campaign_kind`、`timing_claims_allowed:false`、`grade_kernel`、版本、参数、尺寸；阶段浮点探针与收据 `path.json` 一致；R-HEAP 审计 faults/pending=0。
- 产物：新隔离输出目录、脱敏 summary（无摘要/哈希字段）、完整 CSV/报告；不覆盖旧 RAW03B 证据；不触碰实拍/私人图像/原始日志；不推送。

## 7. 待办与预审请求

- 已完成：ACK/最小接口、动态正向/负向 D2 数学、`eps` 恒等平台与混合负值连续修复、3C-P01/3C-P02、沿零接缝反例、静态实现、27 项 CPU 测试、带内等价/可行性复核、R2 新隔离 control/probe 构建、新绑定、90 项完整合成计划与 R3 正式合成/分析（见 §8）；报告已更新并独立提交，未推送。
- 待办：A 最终验收/复核；C 另负责小/中/全三尺寸与回退（不在本批重复）。无本批阻塞。

## 8. R3 正式合成 GPU 结果（脱敏汇总）

门禁 measure `run_4c3bf7b875aa-raw03c-measure-01` 使用冻结 r2 绑定（`binding-probe-r2.json`/`binding-control-r2.json`，338 资源）与 `plan-synth-r2.json` 运行；仅合成 `patches`/`ramp`，未触碰实拍/私人图像/原始日志；C 另负责小/中/全三尺寸与回退。

| 项 | 结果 |
| --- | --- |
| 运行数/状态 | 90 项：81 `ok` + 9 `expected_error`（PV1 拒绝 C/D/D2 3 项、非法/空/小写臂名 5 项、D2 `k<0` 越界 1 项）；`aborted: false` |
| 绑定首尾 | `bindings == bindings_after` 为 `true`；`binding_ok: true`；`exe`/`shader`/`resources_manifest`/`resources_files` 全部 `true`；338 资源文件 |
| QualityWatch/准入 | 90/90 `watch_ok`，无 flags；`max_batch_idle_points=69`，最小 idle 5；最大温度 59.24 °C，最大显存 2684 MiB，最小物理余量 43349 MiB，最小提交余量 40273 MiB |
| 分析检查 | 门禁 test `-28`：`ok: true`，`failures: []`，`warnings` 3 条（均为 C 已知色相负证据：c50/neg25/pos15 保护线 abs=12.98/13.62/14.18°、deg=3.65/4.87/1.38°）；`operator_checks`、INV-04、INV-07 全过 |
| 原版对照/PV1 | 31/31 `baseline_comparisons` 全部 `exact_bytes: true`（含 A 对 control、zero/disabled/film_c0 各臂及 PV1 A/control；view/proof/export 多表面）；PV1 仅 A/default，C/D/D2 显式拒绝；15/15 `grade_input_identity` 全一致 |
| D2 色相 | D2 全部 5 条色相审计 `ok: true`、无保护线告警；全图最大绝对色相偏移 0.14°（c100；全图 c50/neg25/pos15 分别为 0.0859/0.0550/0.0750°）；保护线 c50/neg25/pos15 分别为 0.0587/0.0550/0.0587°，全图与保护线口径不混用；相对 A 最大退化 0.05°；D 全图最大 0.21°；C 3 条保护线告警保留为已知负证据 |
| 摘要/隐私 | 脱敏 summary 无摘要/哈希键、无 64 位十六进制摘要；报告无本地路径；未读取私人数据或原始日志；未推送 |
