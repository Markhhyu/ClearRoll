# CR-65F-ISNET-80D7 · R1 独立验收预登记（冻结版）

- **任务编号**：`CR-65F-ISNET-80D7`
- **轮次**：`R1`（先于候选实现冻结真值、正例、边界、60 项变异反例与统计复算器）
- **干净基线**：`2b248d4537f64abf42e7024918b11d35bbf31f34`
- **独立验收人及独占目录**：Antigravity，独占 `scripts/inference-study/isnet/oracle/`
- **参考产品源码（只读）**：
  - `engine/host/segmentation_model.hpp`、`engine/host/segmentation_model.cpp`
  - `engine/host/ai/ort_session.hpp`、`engine/host/ai/ort_session.cpp`、`engine/host/ai/ort_compat.hpp`
  - `engine/host/ai/ai_runtime.cpp`
  - `engine/host/subject_mask.hpp`、`engine/host/subject_mask.cpp`
  - `engine/host/subject_prediction_cache.hpp`
  - `engine/third_party/onnxruntime/include/onnxruntime_c_api.h`（`ORT_API_VERSION == 24`）
- **外部隔离输出目录**：仓外临时目录（所有测试与构建输出均写入仓外隔离目录，不写入仓库工作树或原片目录）
- **禁止范围**：不修改产品源码、不写候选实现（`native/`）、不接触私人素材或其他任务、不改全局环境/配置/身份、不上传模型/DLL/日志/秘密、不推送/建 PR；**本研究为单机探索性实验，绝不据此推荐或授权修改产品默认值**。

---

## 1. 两臂定义、锁定引脚与唯一变量

| 项目 | 冻结要求 |
| --- | --- |
| 运行时引脚 | 固定 `onnxruntime.dll` **1.24.4**，**ORT API 24**，锁定 SHA-256 摘要；拒绝错误版本、API 23/25 或未锁定 DLL |
| 模型引脚 | 仓内 Git LFS 真实 `isnet-general-use.onnx`（非 LFS 指针、`bytes > 1024`、锁定 SHA-256、拒绝 BiRefNet 或错模型） |
| 编译与执行 | x64 GCC `-O2 -DNDEBUG`；CPU-only（`VRAM == 0`）；每进程新建独立 CPU 会话（`epRequest='cpu'`、`allowFallback=false`、`provider='CPU'`、`fallbackUsed=false`） |
| 公共会话选项 | `SetInterOpNumThreads(options, 1)`、`SetSessionGraphOptimizationLevel(options, ORT_ENABLE_BASIC)`；两臂均不覆盖 `CLEARROLL_ORT_OPT_LEVEL` 为非 `basic` |
| **Arm A（基线）** | 生产默认策略：无配置覆盖（`configOverride=false`），遵循生产 `OrtSessionWrapper::default_intra_threads()`（继承 `CLEARROLL_ORT_THREADS` -> `SPEKTRALAB_ORT_THREADS` -> `hardware_concurrency()`，0 时回退 4） |
| **Arm B（候选）** | 仅子进程设置 `CLEARROLL_ORT_THREADS=12`（无其他配置覆盖，`effectiveIntraThreads=12`） |
| **补充 24 vs 12** | 若本机 Arm A 实际 `effectiveIntraThreads != 24`，必须另跑独立 `24 vs 12` 对照组（`A24` vs `B`，不得混入主 12 对） |
| 禁缓存与真实 Run | 禁用磁盘预测缓存（`CLEARROLL_RETOUCH_CACHE_DIR`）与内存蒙版缓存（`g_mask_cache`）；`cacheHits === 0`；`actualRunSuccesses === order.length`（12） |

---

## 2. 对 `PLAN.md` 方法、阈值、接口与回退的独立核查意见

对照生产源码与 `docs/imaging-next/VALIDATION.md`、`WORK.md`，核查出以下 8 项关键发现与冻结建议，供主控与 `dsh` 在实现冻结前对齐：

1. **生产 `ort_session.cpp` 静默忽略 ORT Setter 状态（高风险必须堵住）**
   - 生产源码 `engine/host/ai/ort_session.cpp:70-85` 通过 `ignore(...)` 丢弃了 `SetIntraOpNumThreads`、`SetInterOpNumThreads`、`SetSessionGraphOptimizationLevel` 的 `OrtStatus*`。
   - **要求**：`probe.exe` 不得复用 `ignore(...)`，必须逐项检查并记录三个 setter 的真实返回状态（`called`, `ok`, `value`/`level`, `error`）；任一 setter 返回非空 `OrtStatus*` 即硬失败。
2. **明确锁定 `N.mask` 的字节语义（避免与后处理蒙版歧义）**
   - 生产 `subject_mask.cpp:273-388` 中，384×384 先经双线性重采样与 3×3 盒式平滑得到 `smooth[i] >= 0.5f`（平滑阈值蒙版），再经 3×3 形态学开/闭、8 连通分量筛选（保留主连通域及 `>= max(16, llround(0.15 * largest))`）、4 连通填洞、面积上下界与椭圆回退，最后计算 3-4 Chamfer SDF。
   - **冻结契约**：按 `PLAN.md` “`N.mask (u8 smoothed threshold)`”与“`>=0.5 zero flips on prob and real smoothed threshold mask`”，本真值器冻结 `N.mask` 为 **384×384 平滑阈值二值图（`smooth[i] >= 0.5f`，值域 `{0, 1}`）**，同时通过 `N.sdf`（384×384 `f32`）独立校验形态学/连通域/填洞/无椭圆回退/Chamfer SDF 完整后处理链。建议与 `dsh` 确认 `N.mask` 严格输出该阶段字节。
3. **SDF 阈值 `<= 0.002` 的离散几何含义**
   - 在 384×384 网格上，1 个正交像素位移对应的归一化 Chamfer 距离变化为 `1 / 384 ≈ 0.002604 > 0.002`，最小非零 3-4 Chamfer 子步长为 `1 / (3 × 384) ≈ 0.000868`。
   - 因此 `maxAbsSdf <= 0.002` 与 `maskFlips === 0` 高度自洽：任何 1 像素级正交边界偏移都会被直接拒绝。
4. **合成输入（seed 65080）的显著性与 `0.5` 边界翻转敏感度**
   - ISNet 面向显著主体分割，纯噪声或弱对比合成图可能触发 `area < 0.1%` 或空掩码而静默回退到 `ellipse_mask`。
   - **建议**：两张 1024×1024 线性 RGB 合成图应在预检中确认均产生 `0.05 <= fg_fraction <= 0.80`、`ellipseSubstitutions == 0`、两图之间显著区分（`maxAbsProb >= 0.05`、`maskFlips > 0`、`maxAbsSdf >= 0.01`），且边界陡峭以避免大面积 `0.5 ± 1e-5` 平台。**若实跑中仍出现任何 `>= 0.5` 翻转，仍按冻结门槛严格判定为失败，不得静默豁免。**
5. **静默椭圆替代防作弊**
   - `subject_mask.cpp` 发生面积越界或空掩码时仅向 `stderr` 打印警告并静默返回 `ellipse_mask(384, 384)`。
   - **防护**：本真值器除核查 `report.json` 中 `ellipseSubstitutions === 0` 外，还独立用 `N.prob` 重算 `maskFromProbability` 并直接比对 `N.sdf` 与精确参考 `ellipseMaskSdf(384, 384)`，即使候选漏报也能抓出静默椭圆替代（见变异 `M33`）。
6. **组内 `full_call` 最近秩 P95 的数学特性**
   - 每进程 `n = 12` 次调用时，最近秩 95 分位为第 `ceil(0.95 × 12) = 12` 项，即该进程内 **最慢单次完整调用（`max(fullCallMs)`）**，通常命中第 1 次冷调用或长停顿调用。
   - 该定义能强力防冷启动与长尾退化；严禁改用线性插值 P95、剔除第 1 次调用或剔除长停顿样本（见变异 `M23`、`M53`）。
7. **顺序分层 Bootstrap 精确定义与 $n=12$ 探索性边界**
   - 冻结采用无平台差异的 64 位 `SplitMix64`（`seed = 65080`、`10,000` 次抽样），按 `AB`（6 对）与 `BA`（6 对）独立分层有放回抽样完整配对，每抽取 12 对相对百分比 `100 × (B - A) / A` 的中位数；95% 百分位区间采用线性插值分位（R type 7，并同时输出最近秩第 250 / 9750 项供交叉核对）。
   - 按 `VALIDATION.md §1`，6+6 配对属小样本离散探索设计；本复算器同步输出 `start=0` 与 `start=1` 分层中位数诊断序列偏差，并硬编码拒绝任何将 `authorizesDefaultChange` 置为 `true` 的报告（见变异 `M60`）。
8. **Arm A 线程继承与 `A != 24` 补充对照**
   - 若启动环境遗留 `CLEARROLL_ORT_THREADS=12` 或本机逻辑核为 12，主组 A vs B 会退化为 `12 vs 12`。复算器强制核对 `inheritedEnv`、`hardwareConcurrency` 与 `effectiveIntraThreads` 一致性，并在 `A != 24` 时强制要求独立的 `24 vs 12` 补充组（见变异 `M59`）。

---

## 3. 独立真值流水线与 C++ 生产源码零误差交叉验证

`pipeline_truth.mjs` 独立实现生产完整数值链路（仅使用 Node 内置模块，零候选代码复用）：
1. `srgbEncode` + `preprocessToSquareInput`（对齐 `segmentation_model.cpp:75-216`，线性 RGB -> 双线性 -> 分段 sRGB -> `(x - 0.5) * 1.0` NCHW）。
2. `normalizeProbability`（对齐 `segmentation_model.cpp:218-256`，严格检查原始形状 `[1, 1, 1024, 1024]`、全元素有限、`span > 1e-6` 的 minmax 归一化）。
3. `maskFromProbability` + `ellipseMaskSdf` + `chamferDistance`（对齐 `subject_mask.cpp:162-410`，双线性 1024→384、3×3 盒式平滑、`>=0.5f` 阈值蒙版、`<2%` 跳过开运算、3×3 闭运算、8 连通分量 `>= max(16, llround(0.15*largest))`、4 连通边界填洞、面积 `[16 px, 0.1%..95%]` 椭圆回退、3-4 Chamfer 归一化 SDF）。

**独立 C++ 生产一致性实证**（在仓外临时目录编译链接未修改的 `engine/host/subject_mask.cpp`，GCC `-std=c++20 -O2 -DNDEBUG`）：
- `img0`（1024×1024 -> 384×384）：`count=147456 diff_count=0 max_abs=0`
- `img1`（1024×1024 -> 384×384）：`count=147456 diff_count=0 max_abs=0`
- `zero_ellipse`（全零回退椭圆）：`count=147456 diff_count=0 max_abs=0`

---

## 4. 冻结的正确性、统计与预算门槛

### 4.1 逐帧全元素正确性（计时后核验，零抽样）
- **单帧合法性**：`N.prob`（1,048,576 `f32`）全有限、值域 `[0, 1]`、非退化（`span > 1e-6`、同时含 `<0.5` 与 `>=0.5`）；`N.mask`（147,456 `u8`）值域 `{0, 1}`、非退化、与真值 `smoothedThresholdMask` **0 翻转**；`N.sdf`（147,456 `f32`）全有限、同时含正负号、非椭圆替代（与 `ellipseMaskSdf` 差异 `> 1e-4`）、与真值 `maskFromProbability(N.prob).sdf` 最大绝对差 `<= 1e-5`。
- **同臂重复精确性**：同一进程内，图 `0` 全部调用之间及图 `1` 全部调用之间，`prob`、`mask`、`sdf` 须**逐比特完全一致**。
- **跨图敏感性**：同一进程内图 `0` 与图 `1` 须显著不同（`maxAbsProb >= 0.05`、`maskFlips > 0`、`maxAbsSdf >= 0.01`）。
- **跨臂一致（B vs A 及 A vs reference）**：
  - `maxAbsProb <= 1e-5`
  - `prob >= 0.5` 翻转数 `=== 0`
  - 384×384 `N.mask` 平滑阈值翻转数 `=== 0`
  - `maxAbsSdf <= 0.002`

### 4.2 配对序列、主指标、保护项、长停顿与预算
- **预检**：独立进程 `check`（必测 6 类错例 + 错后恢复校验）、`reference`（生产等价）、`A -> B -> A` 重建回退、2 组 `A/A` 校准配对。
- **正式配对**：严格 12 对完整 `A/B`，顺序固定为 `[(AB,0), (BA,1), (BA,0), (AB,1)] × 3`；`start=0` 对应 `010101010101`，`start=1` 对应 `101010101010`。
- **主指标**：每进程 `primaryMs = sessionOpenMs + sum(fullCallMs[1..12])`（`outerWallMs` 独立上报且须满足 `outerWallMs >= primaryMs - 1.0`）。10,000 次顺序分层 Bootstrap（seed `65080`）上界严格 `< -5.0%` **且** `median(AB) < 0`、`median(BA) < 0`。
- **保护项**：组内完整调用最近秩 P95 与进程峰值工作集（`peakWorkingSetBytes`）的同口径 95% Bootstrap 上界均须 `<= 0.0%`；且零正确性失败、零恢复失败、零超时、零硬失败、零椭圆替代。
- **长停顿**：同一进程内任意调用满足 `runMs >= 2 × median(runMs[2], runMs[3])` 且 `runMs >= 1500 ms` 即登记位置（含第 4 次）、累计耗时与负载；**严禁剔除慢样本**。
- **硬预算与整批作废**：单进程超时 `240 s`、整批超时 `3600 s`、单进程工作集 `6 GiB`、磁盘 `16 GiB`；出现外部重负载竞争或交流供电中断即整批作废，释放后按相同设计重跑一次，严禁挑对。

---

## 5. 自证测试矩阵（71 项：4 组真值边界 + 6 项正例/边界 + 60 项变异 + 1 项确定性）

`oracle.test.mjs` 实跑覆盖全部 16 类必查错误家族并证明 100% 判别力：

| 家族 | 编号 | 覆盖内容 |
| --- | --- | --- |
| 1. 错模型 | `M01`–`M03` | 错 SHA-256、Git LFS 指针冒充权重、BiRefNet 错模型 |
| 2. API / ORT | `M04`–`M06` | ORT 非 `1.24.4`、API 非 `24`、未锁定 DLL 摘要 |
| 3. 假 CPU | `M07`–`M10` | `DirectML` 冒充、GPU 回退 CPU、`allowFallback=true`、非零 VRAM |
| 4. 线程设置失败 | `M11`–`M15` | `SetIntraOpNumThreads` 失败、`inter != 1`、非 `ORT_ENABLE_BASIC`、Arm B 非 12 线程、Arm A 配置覆盖 |
| 5. 假 Run 与缓存 | `M16`–`M18` | `actualRunSuccesses < 12`、缓存命中/开启、跨图复用陈旧缓存输出 |
| 6. 假计时 | `M19`–`M23` | `runMs <= 0`、`primaryMs` 与分项和不符、`outerWallMs < primaryMs`、`fullCallMs < 分段和`、丢弃停顿样本 |
| 7. 形状 | `M24`–`M25` | 原始张量非 `[1,1,1024,1024]`、二进制文件截断/错尺寸 |
| 8. 非有限 | `M26`–`M28` | `prob` 含 `NaN`、`sdf` 含 `Infinity`、`prob` 越出 `[0,1]` |
| 9. 常量 | `M29`–`M31` | 全 0 概率、全 0.5 常量概率、单符号 SDF |
| 10. 替代 | `M32`–`M33` | 上报椭圆替代、以及 `report.json` 谎报 0 的静默椭圆替代 |
| 11. 阈值 | `M34`–`M36` | `maxAbsProb > 1e-5`、`maxAbs <= 1e-5` 却跨 `0.5` 单像素翻转、384×384 平滑阈值蒙版单像素翻转 |
| 12. SDF | `M37`–`M38` | 跨臂 `maxAbsSdf = 1/384 > 0.002`、单帧 `N.sdf` 与独立真值不符 |
| 13. 重复与敏感性 | `M39`–`M40` | 同臂重复图 `0` 出现 `1e-6` 漂移、图 `0` 与图 `1` 输出无区分度 |
| 14. 恢复 | `M41`–`M44` | `check` 缺少负例、错输入未被拒绝、错后恢复失败或输出陈旧、`A -> B -> A` 回退漂移 |
| 15. 配对与序列 | `M45`–`M51` | 破坏 `[(AB,0),(BA,1),(BA,0),(AB,1)]×3`、错误 `start`、缺对、`A/A` 混入 `A/B`、缺预检/A-A、交流断电/竞争负载作废、超时与 6 GiB/16 GiB 越界 |
| 16. 复算与统计判定 | `M52`–`M60` | 篡改主指标汇总、用插值替代最近秩 P95、篡改种子/CI、主上界越过 `-5%`、单顺序中位非负、P95 保护退化、峰值工作集保护退化、`A!=24` 缺 24 vs 12 补充、违规推荐改默认值 |

---

## 6. R2 冻结版复验与复算命令

> **R1a 复核指引对齐说明**：R1 原始预登记提交 `a8952c519f81bd9bc93f4c5c370abb75c37e5830`（原 `PREREGISTRATION.md` SHA-256 `1546102935c3c6fd78e5d8d59376c1d732f5a1dedc934eb50e4670c655d0bc81`）的所有判据、阈值、配对序列与统计方法均冻结不变；R1a 仅泛化仓外临时目录称谓，并对齐集成批次实际目录布局与 `run_oracle.mjs` CLI 强制参数。

实际批次仓外目录布局：`<batch-root>/pins.json`（含 `ortDllSha256`、`modelSha256`）、`<batch-root>/<run-id>/launch.json`、`<batch-root>/<run-id>/data/{joined.json,report.json,N.prob,N.mask,N.sdf}`（如 `A1-A/data`、`A1-B/data`）、`<batch-root>/batch.json`。`run_oracle.mjs` 默认严格读取 `<data-dir>/joined.json`（不向 `report.json` 静默回退；可用 `--report-file` 显式指定文件名），且强制校验 `--pins` 与显式 `--arm` / `--arm-a` / `--arm-b`（绝不以报告自称的 `arm` 代替）。

```powershell
# 1. 运行本冻结真值器、60 项变异与 CLI 正反例自证
node --test scripts/inference-study/isnet/oracle/oracle.test.mjs

# 2. 独立核验单次运行数据目录（默认读 joined.json + 全元素二进制 + 强制引脚与臂别）
node scripts/inference-study/isnet/oracle/run_oracle.mjs `
  --run-dir <batch-root>/A1-A/data `
  --pins <batch-root>/pins.json `
  --arm A --mode measure

# 3. 独立核验单对 A/B（或补充 24 vs 12 加 --arm-a A24）跨臂一致性（prob <=1e-5, 0 flips, SDF <=0.002）
node scripts/inference-study/isnet/oracle/run_oracle.mjs `
  --compare-a <batch-root>/A1-A/data `
  --compare-b <batch-root>/A1-B/data `
  --pins <batch-root>/pins.json `
  --arm-a A --arm-b B --mode measure

# 4. 独立复算整批统计、配对序列、保护项、长停顿与最终裁决
node scripts/inference-study/isnet/oracle/stats_oracle.mjs `
  --input <batch-root>/batch.json `
  --report <out-dir>/oracle-verdict.json
```
