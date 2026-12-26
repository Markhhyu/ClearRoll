# RAW-03D · 低照线性追踪、首次归零与最小可分辨输入

**ACK RAW03D-D。** 职责：原 DeepSeek Harness，独占原子树 `e431605` 新增的 `engine/tests/imaging_next/raw03d/` 与本文档；本轮编号 **CR-RAW02E-03D-02F-80D7**。仅研究、仅合成与脱敏数据；不改产品、PV1、默认、历史或旧 RAW-03B；不新增人员/会话/工作树/Run，不重置，不推送，不建 PR。Token 监测关闭。禁止 D3 或调参。

本轮只做：低照连续灰阶、固定色块、近零边界、单通道与 RGB 全零；追踪线性 FP32 经 A/冻结 D2、色域/胶片到 16 位首次归零、负值截断、最小可分辨输入。恢复 +4、纯 +15、50D+2383 与零调色。区分浮点裁剪与量化。**本轮先静态与门禁 CPU；未构建、未跑 GPU；GPU 待独立预审。** 预审后沿用同步调度 1M、RAW02B 全准入/QualityWatch/停批，设备再次丢失即硬停。

## 1. 交付物

| 文件 | 作用 |
| --- | --- |
| `raw03d_ops.py` | A 基线、冻结 D2、四配方、CCTF/16 位量化、负值/量化归零分类、静态色域近似 |
| `raw03d_probes.py` | 低照灰阶、近零边界、单通道、RGB 全零、固定色块 CPU 探针与原身份自测 |
| `raw03d_synth.py` | 合成低照 DNG：`lowlight_ramp.dng`、`nearzero_patches.dng` 与 `cases.json` |
| `raw03d_tap.hpp` | 离树插桩头：严格操作臂解析、分块阶段输出、元数据、收据 |
| `raw03d_instrument.py` | 离树插桩生成器：view 阶段、engine 胶片阶段、着色器 A/冻结 D2、R-HEAP bounded/ledger |
| `raw03d_analyze.py` | 分块阶段文件流式分析、归零来源分类、脱敏摘要、CPU 探针摘要 |
| `raw03d_plan.py` | 合成计划规格与分块峰值空间估算（不执行 GPU） |
| `test_raw03d_*.py` | 29 项门禁 CPU 测试，含原身份恒等自测与跨平台导入 |

## 2. C 实拍最小离树插桩接口

插桩只在**新导出的树副本**上执行，不改仓库产品树：

```powershell
python -B engine/tests/imaging_next/raw03d/raw03d_instrument.py <fresh_tree> --slangc <slangc>
python -B engine/tests/imaging_next/raw03d/raw03d_instrument.py <fresh_tree> --bounded-only
```

- `slangc` 只来自显式 `--slangc`、`RAW03D_SLANGC` 或 PATH；无固定本地盘回退。
- probe 构建应用 A/冻结 D2 插桩、分块阶段输出与 RAW01D R-HEAP bounded+ledger；control 构建仅 `--bounded-only`（无探针、无 ledger）。
- 生成器拒绝仓库工作树、git worktree、重解析点、多硬链接源与已插桩树。

### 2.1 环境变量（C 实拍复用）

| 变量 | 取值与语义 |
| --- | --- |
| `RAW03D_OP` | 未设或精确 `A` 为原版 PV2 线性对比度；精确 `D2` 为冻结 RAW-03C D2。空、`C`、`D`、`D3`、小写、其他一律显式拒绝。PV1 仅允许 A；D2 在 PV1 拒绝。D2 滑杆可行域 `[-83.3333, 100]`；`k<0` 宿主与 CPU 均拒绝；`c=0` 恒等。 |
| `RAW03A_RECEIPT` | 兼容 RAW03A 的 JSONL 收据路径；字段含 `probe:"raw03d"`、`host_kind:"probe"`、`arm_requested`、`arm_effective`、`raw03d_op`、`campaign_kind:"quality_only"`、`timing_claims_allowed:false`、`working_linear`、`export_intent`、`no_film`、`rgba16`、`linear_output`、`proof_long_edge`、`target_space`、`grade_kernel`、调整项、`print_w/h/c`、`w/h`、`stage_dump`、`stages`、`chunk_rows`。 |
| `RAW03D_DUMP_DIR` | 分块阶段输出目录。设置后要求 PV2 线性；未设时不写任何阶段文件。C 应指向隔离的离树/临时目录，本仓库不写私图或实拍输出。 |
| `RAW03D_STAGES` | 逗号分隔阶段子集，允许 `linear_in,grade,convert,out16,film_in,film_negative`；默认 `linear_in,grade,convert,out16`。空或未知项显式拒绝。 |
| `RAW03D_CHUNK_ROWS` | 正整数，默认 `256`；按行分块读写，块行数自动不超过图像高度；非法值显式拒绝。 |
| `RAW03D_RUN` | 可选 ASCII 前缀（回退 `RAW03A_RUN`），仅保留字母数字 `_ - .`，用于输出文件名。 |

### 2.2 阶段语义与分块输出

| 阶段 | 语义 | 输出 |
| --- | --- | --- |
| `linear_in` | Layer 2 前线性 FP32；无胶片为工作线性输入，胶片为印片后线性 | 3ch FP32 little-endian row-major |
| `grade` | A/冻结 D2 后线性 FP32 | 3ch FP32 |
| `convert` | 目标色域矩阵/色域压缩后、16 位 CCTF/量化前线性 FP32 | 3ch FP32 |
| `out16` | 打包 16 位输出；要求 16 位输出（8 位打样/32 位线性输出显式报错） | 打包 `uint16`（通道数由宿主输出决定） |
| `film_in` | 胶片前源线性 FP32（胶片路径） | 3ch FP32 |
| `film_negative` | 胶片负片后 FP32（胶片路径） | 3ch FP32 |

- 每阶段写 `<prefix>_<stage>.f32`（或 `out16` 的 `.u16`）及同名 `.json` 元数据；元数据含 `stage,width,height,channels,dtype,chunk_rows,chunks,bytes`，`convert/out16` 另含 `target_cctf_mode`，`out16` 含 `bits`。元数据不写路径、哈希或摘要。
- 读取按行分块（`RAW03D_CHUNK_ROWS`），逐块写同一文件；**不分配整幅 CPU 平面**。`gpu->read` 的偏移与字节数按 4 字节对齐处理；`out16` 奇数宽 RGB16 自动取偶块行数并处理末尾填充字。
- C 实拍复用：将插桩后的宿主指向隔离输出目录，设置上述环境变量即可分块取得线性 FP32、色域前/后与 16 位阶段；阶段尺寸与宿主实际 tier/输出一致，元数据记录真实 `width/height/channels`。

## 3. 合成计划与门禁边界

- fixtures：`lowlight_ramp.dng`（3:2，16×16 灰块，raw 0..32 密集 + 对数步进至 2048）；`nearzero_patches.dng`（中性、单通道 R/G/B、RGB 全零、近零组合与固定低照色块）。均为 RGGB、单位色矩阵、黑 0、白 65535 的合成 16 位 DNG。
- recipes：`zero`（无胶片零调色）；`restore4`（无胶片，曝光 +0.18、对比度 +4、亮度 +13、高光 −45、阴影 +1）；`pure15`（无胶片，对比度 +15）；`film50d2383`（Vision3 50D + 2383，种子 211，自动曝光/颗粒/光晕/眩光/扫描锐化关，零调色）。
- arms/hosts：control 原版（仅 R-HEAP bounded，无探针）+ probe A + probe D2；每 fixture/recipe 共 3 项；另含 PV1 A 隔离与 12 项显式错误/拒绝用例（空/`C`/`D`/`D3`/小写、PV1 D2、D2 `k<0`、非法/空阶段、零块行、非 PV2 转储、8 位 out16 等）。计划共 37 项，见 `raw03d_plan.py`。
- **本轮未执行构建或 GPU。** 预审后 GPU 批次沿用同步调度 1M、RAW02B 全准入、QualityWatch/停批与设备丢失硬停；所有动态批次独立取跨 Run 锁与项目双锁，经 `experiment_gate.py --wait 1800` 发起。仅合成/脱敏，不接触私图、真实路径、哈希、原日志或商业软件。

## 4. 预计峰值空间（分块输出）

全幅示例 `7028 × 4688 = 32,947,264` 像素：

| 项目 | 每阶段/项 | 说明 |
| --- | ---: | --- |
| FP32 3ch 阶段 | 395,367,168 B ≈ 377.1 MiB | `linear_in`/`grade`/`convert`/`film_in`/`film_negative` 各自 |
| `out16` RGB16 | 197,683,584 B ≈ 188.5 MiB | 3 通道 |
| `out16` RGBA16 | 263,578,112 B ≈ 251.4 MiB | 4 通道 |
| 默认无胶片 4 阶段 | 1,383,785,088 B ≈ 1.29 GiB（RGB16） | 3 个 FP32 + out16；RGBA16 ≈ 1.35 GiB |
| 胶片 6 阶段 | 2,174,519,424 B ≈ 2.03 GiB（RGB16） | `film_in,film_negative,linear_in,grade,convert,out16`；RGBA16 ≈ 2.09 GiB |
| 分块宿主 RAM（`chunk_rows=256`） | 21,590,016 B ≈ 20.6 MiB（FP32 块） | out16 RGBA16 ≈ 13.7 MiB、RGB16 ≈ 10.3 MiB；`chunk_rows=128` 减半 |
| 额外持久 GPU 平面 | 0 | 只读既有缓冲；不改变既有显存峰值/准入 |

建议每个全幅胶片 run 预留 ≥2.5 GiB 可用磁盘加最终输出空间；默认无胶片 run 预留 ≥1.8 GiB。估算公式与逐阶段字节见 `raw03d_plan.py`。

## 5. 静态 CPU 结果与边界

### 5.1 冻结数学

- A：`p + (x − p) · (1 + 1.2·c/100)`，`p=0.18`。
- D2：与 RAW-03C 冻结版一致；正支 `k>1` 用 `t=p(k−1)/k`、`j=1.5t`、内段 `(k/3)Y(Y/j)^2`、外段稳定 `k(Y−t)`、`eps=1e-12` 恒等/平台；负支 `k≤1` 保留固定带 `0.06..0.12` 与 `g=max(k,0.05)`；`j≤1e-12` 守卫恒等；`k<0` 拒绝；`c=0` 精确恒等。
- 16 位量化镜像 `spk_view_pack.comp`：`value=encode(x)`，`code=floor(clamp(value,0,1)·65535+0.5)`；负 `x` 编码为负并被裁剪到 0；正 `x` 编码低于 `0.5/65535` 时为量化归零。

### 5.2 最小可分辨输入（解析）

| 目标 CCTF 模式 | 最小正线性输入（编码后 ≥0.5/65535） |
| --- | ---: |
| 0 sRGB | 5.905194e-7 |
| 1 gamma 1.8 | 4.768444e-7 |
| 2 gamma 256/563 | 5.565328e-12 |
| 3 Rec.709 | 1.695447e-6 |

### 5.3 CPU 探针与原身份自测

门禁 `run_4c3bf7b875aa-raw03d-07` 的 29 项 CPU 测试全部通过；`identity_selftest.ok=true`：零调色 A/D2 精确恒等、RGB 全零与单通道零保持、负值只在输出量化处截断。探针摘要（脱敏、无路径/哈希）要点：

| recipe:arm | grade 负值元素 | 零来源计数（负裁剪/量化/真零/非零） | 最小正线性输入（非零 out16） |
| --- | ---: | --- | ---: |
| zero:A / zero:D2 | 36 | 线性负 36、色域负 56、量化 42、真零 33、非零 157 | 5.905194e-7 |
| restore4:A | 248 | 线性负 36、grade 负 212、色域负 2、非零 74 | 0.01（A 暗端裁剪） |
| restore4:D2 | 9 | 线性负 9、色域负 9、非零 306 | 1e-12（阴影/平台抬升） |
| pure15:A | 270 | 线性负 36、grade 负 232、色域负 2、非零 54 | 0.02（灰阶 0.05） |
| pure15:D2 | 36 | 线性负 36、量化 121、真零 33、色域负 56、非零 78 | 0.002 |

注意：CPU 探针的 `restore4` 全局亮度/高光/阴影步骤是静态结构近似；`restore4:D2` 中 D2 `eps` 平台与阴影抬升可使极小正输入（乃至零输入经阴影抬升）产生非零 16 位码，因此“最小可分辨输入”必须区分配方：零调色等于解析量化门限；有阴影/对比度抬升时由实际阶段值决定。**不得把 CPU 近似当作 GPU 实拍结论。**

### 5.4 负值裁剪 vs 量化归零

分析器对每个通道样本分类：`linear_in<0`、`grade<0`、`convert<0`、`film_in<0`、`film_negative<0` 为相应阶段负值裁剪；若前序均为零或零输入为 `true_zero`；若线性阶段为正但 16 位码为 0（编码低于量化门限）为 `quantization_zero`；其余为 `nonzero`。分块阶段文件流式读取，输出不含路径/哈希/摘要键。

### 5.5 色域与胶片限制

- CPU 色域使用线性 ProPhoto→sRGB 近似矩阵（行归一保持中性/灰阶精确，不含 CAM16 色域压缩）；仅用于静态探针与测试。真实色域/胶片到 16 位首次归零以插桩宿主的 `convert`、`film_in`、`film_negative`、`linear_in`、`grade`、`out16` 阶段文件为准。
- `film50d2383` 在 CPU 侧不伪造胶片数值；`raw03d_analyze.py` 可直接读取分块阶段文件并按上述规则分类。胶片精确追踪与 GPU 构建/运行均待独立预审后进行。

## 6. 验证与待办

- 已执行：门禁 CPU 测试 29/29 通过；CPU 探针摘要与原身份自测通过；静态插桩生成器测试（含拒绝仓库工作树、硬链接、已插桩树，无固定 slangc 回退，分块/阶段钩子/收据字段/着色器冻结 D2 校验）。
- 未执行：离树构建、GPU 合成批次、真实色域/胶片阶段追踪、C 实拍运行。原因：GPU 待独立预审。
- 下一步：独立预审通过后按 `raw03d_plan.py` 计划在门禁下构建并执行 GPU 合成批次；核对收据、阶段元数据、分块文件与原版/零调色恒等；再由 C 按第 2 节接口进行实拍分块追踪。未推送。
