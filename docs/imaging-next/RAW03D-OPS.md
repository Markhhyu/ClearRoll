# RAW-03D · 低照线性追踪、首次归零与最小可分辨输入

仅研究、仅合成与脱敏数据；不改产品、PV1、默认、历史或旧 RAW-03B。禁止 D3 或调参。范围只做：低照连续灰阶、固定色块、近零边界、单通道与 RGB 全零；追踪线性 FP32 经 A/冻结 D2、色域/胶片到 16 位首次归零、负值截断、最小可分辨输入；恢复 +4、纯 +15、50D+2383 与零调色；区分浮点裁剪与量化。合成 GPU 验证结果见 [RAW03D-GPU.md](RAW03D-GPU.md)。

## 1. 交付物

| 文件 | 作用 |
| --- | --- |
| `raw03d_ops.py` | A 基线、冻结 D2、四配方、CCTF/16 位量化、负值/量化归零分类、静态色域近似 |
| `raw03d_probes.py` | 低照灰阶、近零边界、单通道、RGB 全零、固定色块 CPU 探针；分通道/反转/阈值左右与原身份自测 |
| `raw03d_synth.py` | 合成低照 DNG：`lowlight_ramp.dng`、`nearzero_patches.dng` 与 `cases.json` |
| `raw03d_tap.hpp` | 离树插桩头：严格操作臂解析、`RAW03D_FIRST_ONLY`、分块阶段输出、元数据、收据 |
| `raw03d_instrument.py` | 离树插桩生成器：view/engine 阶段钩子、着色器 A/冻结 D2、R-HEAP bounded/ledger |
| `raw03d_analyze.py` | 分块阶段文件流式分析、分通道归零/反转/阈值、脱敏摘要、零臂逐像素比较 |
| `raw03d_run.py` | 离树宿主驱动、绑定校验、同进程多表面序列、阶段文件/收据校验、零臂比较、单次实拍接口 |
| `raw03d_plan.py` | 合成计划规格与分块峰值空间估算（不执行 GPU） |
| `test_raw03d_*.py` | 43 项 CPU 测试，含原身份恒等、FIRST_ONLY 收据、前缀/奇数边界、错误环境注入、首请求全幅、多 strip TIFF 与零臂比较 |

## 2. 实拍最小离树插桩接口

插桩只在**新导出的树副本**上执行，不改仓库产品树：

```powershell
python -B engine/tests/imaging_next/raw03d/raw03d_instrument.py <fresh_tree> --slangc <slangc>
python -B engine/tests/imaging_next/raw03d/raw03d_instrument.py <fresh_tree> --bounded-only
```

- `slangc` 只来自显式 `--slangc`、`RAW03D_SLANGC` 或 PATH；无固定本地盘回退。
- probe 构建应用 A/冻结 D2 插桩、分块阶段输出与 RAW01D R-HEAP bounded+ledger；control 构建仅 `--bounded-only`（无探针、无 ledger）。
- 生成器拒绝仓库工作树、git worktree、重解析点、多硬链接源与已插桩树。

### 2.1 环境变量

| 变量 | 取值与语义 |
| --- | --- |
| `RAW03D_OP` | 未设或精确 `A` 为原版 PV2 线性对比度；精确 `D2` 为冻结 RAW-03C D2。空、`C`、`D`、`D3`、小写、其他一律显式拒绝。PV1 仅允许 A；D2 在 PV1 拒绝。D2 滑杆可行域 `[-83.3333, 100]`；`k<0` 宿主与 CPU 均拒绝；`c=0` 恒等。 |
| `RAW03A_RECEIPT` | 兼容收据 JSONL 路径；每行含 `probe:"raw03d"`、`host_kind:"probe"`、`arm_requested`、`arm_effective`、`raw03d_op`、`campaign_kind:"quality_only"`、`timing_claims_allowed:false`、`working_linear`、`export_intent`、`no_film`、`rgba16`、`linear_output`、`proof_long_edge`、`target_space`、`grade_kernel`、调整项、`print_w/h/c`、`w/h`、`stage_dump`、`stages`、`chunk_rows`、`first_only`、`stage_readback`、`first_preview`。 |
| `RAW03D_DUMP_DIR` | 分块阶段输出目录。设置后要求 PV2 线性；未设时不写阶段文件。实拍输出应指向隔离的离树/临时目录。 |
| `RAW03D_STAGES` | 逗号分隔阶段子集，允许 `linear_in,grade,convert,out16,film_in,film_negative`；默认 `linear_in,grade,convert,out16`。空或未知项显式拒绝。 |
| `RAW03D_CHUNK_ROWS` | 正整数，默认 `256`；按行分块读写，块行数自动不超过图像高度；非法值显式拒绝。 |
| `RAW03D_RUN` | 可选 ASCII 前缀（回退 `RAW03A_RUN`），仅保留字母数字 `_ - .`，用于输出文件名。 |
| `RAW03D_FIRST_ONLY` | 可选 `1`：每个宿主进程只有**首个普通 PV2 preview**（非 proof、非 export、非 32 位线性输出，且必须 `tier=full`、`long_edge=0`、`source` 尺寸等于全幅源，否则显式报错）回读完整阶段；后续 preview/proof/export 保留完整兼容收据，`stage_readback:false`、`first_preview:false`。未设/`0` 时每次调用均可回读；其他值显式拒绝。 |

### 2.2 阶段语义与分块输出

| 阶段 | 语义 | 输出 |
| --- | --- | --- |
| `linear_in` | Layer 2 前线性 FP32；无胶片为工作线性输入，胶片为印片后线性 | 3ch FP32 little-endian row-major |
| `grade` | A/冻结 D2 后线性 FP32 | 3ch FP32 |
| `convert` | 目标色域矩阵/色域压缩后、16 位 CCTF/量化前线性 FP32 | 3ch FP32 |
| `out16` | 打包 16 位输出；仅 16 位输出写入；8 位 proof/32 位线性输出跳过且不报错 | 打包 `uint16`（通道数由宿主输出决定） |
| `film_in` | 胶片前源线性 FP32（胶片路径） | 3ch FP32 |
| `film_negative` | 胶片负片后 FP32（胶片路径） | 3ch FP32 |

- 每阶段写 `<prefix>_<stage>.f32`（或 `out16` 的 `.u16`）及同名 `.json` 元数据；元数据含 `stage,width,height,channels,dtype,chunk_rows,chunks,bytes`，`convert/out16` 另含 `target_cctf_mode`，`out16` 含 `bits`。元数据不写路径、哈希或摘要；驱动按元数据自身路径核验数据文件，支持 `RAW03D_RUN` 前缀。
- 按行分块读写，逐块写同一文件；不分配整幅 CPU 平面。`gpu->read` 的偏移与字节数按 4 字节对齐；`out16` 奇数宽 RGB16 在块行数小于高度时自动取偶，块行数不超过图像高度并处理末尾填充字。
- **proof 8 位不阻断正常串**：`out16` 在非 16 位输出时跳过而非报错；`RAW03D_FIRST_ONLY=1` 时 proof/preview/export 只写兼容收据，不写阶段文件；像素路径不受影响。
- 同进程序列 `preview -> proof -> preview -> export -> export` 已由驱动支持并校验：PV2 重复 preview 必须逐字节相同、export RGB16 必须等于首个 preview RGB16、proof RGB8 必须等于 export 的 8 位量化；PV1 的 preview 与 export 为不同编码路径（不要求两者相等），PV1 A 隔离以 control 与 probe A 的对应输出逐像素精确比较。

### 2.3 驱动与实拍复用

- 绑定：`raw03d_run.py --bind-out <json> --exe <exe> --resources <resources> [--source-tree <probe_tree>]`；绑定 schema `raw03d-binding-v1`，核 exe、`spk_view_grade_linear.spv`、资源清单与探针源文件。
- 单次实拍：`--exe --resources --binding --out --label --dng [--op A|D2] [--adjustments <json>] [--sequence preview,proof,preview,export,export] [--first-only] [--stages <csv>] [--chunk-rows N] [--film] [--open-params <json>] [--process-version 2]`。
- 首请求与表面：首个 `render_view` 强制 `tier=full`、`long_edge=0`，响应尺寸必须等于打开的全幅尺寸；preview/export 按全幅、proof 按 `proof_long_edge` 独立核验表面尺寸，收据 `print_w/h` 按全幅打印尺寸核验而非按缩放后的 proof 表面。
- 批量：`--plan <json>` 逐项执行并校验绑定前后一致、收据兼容、阶段分块元数据/大小、逐像素一致性、零臂比较与阶段分析；失败即停批。驱动固定 `SPEKTRAFILM_VULKAN_SYNC_DISPATCH=1` 与 `SPEKTRAFILM_VULKAN_BATCH_BUDGET_PX=1000000`，并核对宿主 stderr 含 `vulkan dispatch: sync`；`RAW03D_STAGES`/`RAW03D_CHUNK_ROWS` 即使阶段回读关闭也会注入，供拒绝用例真实送达宿主。
- 阶段分析：`trace_run()` 按 64 行 NumPy 向量化分块，并在宿主关闭与 `watch.finish()` 之后运行，不占用宿主看门狗时间；分析输出写入独立 `stage_analysis.json`。CPU 基准：64×64 约 0.078 s、768×512（6 阶段）约 0.302 s。
- 独立零臂：plan 的 `zero_pairs` 对 control 与 probe A（以及 D2）的 zero 配方按输出文件逐像素/逐通道精确比较；`exact_pairs` 可比较阶段回读开/关的像素一致性。任一通道差 1 即失败。

## 3. 合成计划

- fixtures：`lowlight_ramp.dng`（3:2，16×16 灰块，raw 0..32 密集 + 对数步进至 2048）；`nearzero_patches.dng`（中性、单通道 R/G/B、RGB 全零、近零组合与固定低照色块）。均为 RGGB、单位色矩阵、黑 0、白 65535 的合成 16 位 DNG。
- recipes：`zero`（无胶片零调色）；`restore4`（无胶片，曝光 +0.18、对比度 +4、亮度 +13、高光 −45、阴影 +1）；`pure15`（无胶片，对比度 +15）；`film50d2383`（Vision3 50D + 2383，种子 211，自动曝光/颗粒/光晕/眩光/扫描锐化关，零调色）。
- 正式计划共 **41 项**：2 fixtures × 4 recipes × 3 hosts/arms（control 原版、probe A、probe D2）共 24 项，均用 `preview,proof,preview,export,export` 序列；probe 主组 `RAW03D_FIRST_ONLY=1`，control 不回读；另含 `FIRST_ONLY=0` 多表面项、阶段关闭兼容收据项、默认操作臂项、PV1 A 隔离 2 项、12 项显式拒绝项（空/`C`/`D`/`D3`/小写、PV1 D2、D2 `k<0`、非法/空阶段、零块行、PV1 转储、非法 `RAW03D_FIRST_ONLY`）。
- `zero_pairs` 4 对（两 fixture 的 zero 配方，control vs probe A 与 control vs probe D2）；`exact_pairs` 2 对（阶段回读 vs 阶段关闭、PV1 A 隔离 control vs probe A）。
- **最小码覆盖声明**：合成 16 位 Bayer DNG 的最小正原始码为 `1/65535 ≈ 1.526e-5`，高于零调色 sRGB 量化门限 `5.905194e-7`（约 `25.8×`）；零调色低于 `1.5e-5` 的直探由 CPU 线性 FP32 探针覆盖。`raw 0..32` 密集加对数步进至 `2048` 覆盖合成批中观测到的 A `restore4` / A `pure15` 负值优先命中与 `pure15` D2 量化归零区域；`restore4` D2 的 out16 全零像素与最终零样本均为 0，不存在归零跃迁，但这不表示其中间阶段没有负值或符号反转。早期覆盖估算中的 raw 42 等 raw 阈值仅作粗略估算、与“全零 0”不同义，现有脱敏统计不支持将其作为零跃迁推断，已删除；不改变 DNG 格式。
- 离树 control/probe 已构建且绑定校验通过；合成 GPU 验证结果见 [RAW03D-GPU.md](RAW03D-GPU.md)，仅合成/脱敏，不接触私图、真实路径、哈希或原日志。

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

43 项 CPU 测试全部通过；`identity_selftest.ok=true`：零调色 A/D2 精确恒等、RGB 全零与单通道零保持、负值只在输出量化处截断。探针摘要（脱敏、无路径/哈希）要点：

| recipe:arm | grade 负值元素 | 零来源计数（线性负/色域负/量化/真零/非零） | 最小正线性输入（非零 out16） |
| --- | ---: | --- | ---: |
| zero:A / zero:D2 | 36 | 36 / 56 / 45 / 33 / 160 | 5.905194e-7 |
| restore4:A | 254 | 36 / 2 / 0 / 0 / 74（grade 负 218） | 0.01（A 暗端裁剪） |
| restore4:D2 | 9 | 9 / 9 / 0 / 0 / 312 | 1e-12（阴影/平台抬升） |
| pure15:A | 276 | 36 / 2 / 0 / 0 / 54（grade 负 238） | 0.02（灰阶 0.05） |
| pure15:D2 | 36 | 36 / 56 / 127 / 33 / 78 | 0.002 |

- 分通道/阈值：**跨通道观测到的正非零最小值**（`min_positive_linear_in_nonzero_out16` / `min_positive_convert_nonzero_out16`）是探针或阶段样本在所有通道/像素中的最小正值，可因 D2 `eps` 平台、阴影/亮度抬升或色域混合远低于解析门限（如 `restore4:D2` 可低至 1e-12）；它不等于单调中性阶跃的阈值界。**单调中性阶跃的阈值界**是 sRGB 16 位量化解析门限 `5.905194e-7`，由 CPU 近零/阈值左右样本（含 0.99、1−1e-6、1、1+1e-6、1.01 倍门限及灰阶）验证：零调色 CPU 近零探针观测到 `max_positive_zero=5.905188e-7`、`min_positive_nonzero=5.905194e-7`。`pure15:D2` 因按亮度缩放，单通道高值但亮度极低（如纯蓝通道 0.18）可被压到量化零，故按线性通道值统计的零侧上界可达 0.18，而最小非零正输入为 0.002；这些均是跨通道观测值，不是单调中性阶跃界。分通道、全零、单通道、首次归零阶段与跨阶段符号反转均由探针和分析器输出。
- 注意：CPU 探针的 `restore4` 全局亮度/高光/阴影步骤是静态结构近似；`restore4:D2` 中 D2 `eps` 平台与阴影抬升可使极小正输入（乃至零输入经阴影抬升）产生非零 16 位码，因此“最小可分辨输入”必须区分配方：零调色单调中性阶跃等于解析量化门限；有阴影/对比度抬升或跨通道混合时由实际阶段值决定。不得把 CPU 近似当作 GPU 实拍结论。

### 5.4 负值裁剪 vs 量化归零与反转

分析器对**最终 out16 为零**的通道样本按固定优先级给出标签：`linear_in<0` → `negative_clip_linear_in`，否则 `grade<0` → `negative_clip_grade`，否则 `convert<0` → `negative_clip_convert`，否则 `film_in<0` → `negative_clip_film_in`，否则 `film_negative<0` → `negative_clip_film_negative`，否则若 `linear_in`/`grade`/`convert` 任一为零或零输入为 `true_zero`，否则为 `quantization_zero`；最终码非零为 `nonzero`。这些 `negative_clip_*` 标签只表示“该最终零样本按优先级最早命中负值”，**不证明该节点实际发生了裁剪，也不证明该负值是最终归零的原因**；早期负值可能在后续阶段被抬升/转换恢复为正。特别地，`film_negative` 是胶片负片的密度（CMY 密度）而非显示线性裁剪信号，其早期负值不表示裁剪且可能恢复；`negative_clip_convert` 也可能来自色域矩阵负值而非最终裁剪。分析器另按管线顺序记录每通道首次归零阶段、相邻线性阶段非零符号反转及阈值左右观测值；分块流式读取，输出不含路径/哈希/摘要键。

### 5.5 色域与胶片限制

- CPU 色域使用线性 ProPhoto→sRGB 近似矩阵（行归一保持中性/灰阶精确，不含 CAM16 色域压缩）；仅用于静态探针与测试。真实色域/胶片到 16 位首次归零以插桩宿主的 `convert`、`film_in`、`film_negative`、`linear_in`、`grade`、`out16` 阶段文件为准。
- `film50d2383` 在 CPU 侧不伪造胶片数值；`raw03d_analyze.py` 可直接读取分块阶段文件并按上述规则分类。合成 GPU 胶片阶段追踪结果见 [RAW03D-GPU.md](RAW03D-GPU.md)；全幅与实拍追踪仍待独立放行后进行。

## 6. 验证与待办

- 已执行：43 项 CPU 测试通过；CPU 探针摘要与原身份自测通过；静态插桩生成器测试（拒绝仓库工作树、硬链接、已插桩树，无固定 slangc 回退，FIRST_ONLY 钩子/全幅守卫/收据字段/冻结 D2 校验）；离树 control/probe 构建与绑定校验通过；正式合成计划与合成 DNG 已生成；GPU 合成验证经历三次整批弃用（宿主创建期 stale 采样、PV1 预览/导出误校验、多 strip 16 位 TIFF 解析失败）后最终 41 项全部通过（29 `ok` + 12 `expected_error`），零臂/表面比较 6 对逐像素零差，详见 [RAW03D-GPU.md](RAW03D-GPU.md)。
- 未执行：全幅合成、实拍运行；实拍 GPU 复用须独立放行。
- 下一步：实拍侧按第 2 节接口进行分块追踪；本轮未推送。
