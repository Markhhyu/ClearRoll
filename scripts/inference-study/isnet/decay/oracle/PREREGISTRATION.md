# CR-65F-ISNET-DECAY-80D7 · 独立验证预登记（冻结版）

- **任务编号**：`CR-65F-ISNET-DECAY-80D7`
- **角色与阶段**：Antigravity 独立验证者 · 预登记冻结（先于且完全独立于实现者工作，未查看实现者代码或输出）
- **基线提交**：`8cbf229a3f3bc0a3f01221e63bf3aaf819c734d2`
- **研究定位**：仅研究归因，不改动产品代码或默认策略，**禁止预设因果机制或宣称产品收益**
- **独占写范围**：
  - 仓内：`scripts/inference-study/isnet/decay/oracle/`
  - 仓外隔离目录：独立于仓库工作树与原片目录的仓外专用临时/证据目录（所有实测输入、二进制输出、日志与脱敏记录均保存在仓外）
- **复用基线（只读）**：
  - `#355`（`CR-65F-ISNET-80D7`）已合入的 `docs/imaging-next/ISNET-CPU.md`、`docs/imaging-next/WORK.md`、`docs/imaging-next/VALIDATION.md`
  - `scripts/inference-study/isnet/oracle/{pipeline_truth.mjs,run_oracle.mjs,PREREGISTRATION.md}`
  - `scripts/inference-study/isnet/{replay.mjs,inputs.mjs,native/probe.cpp}`

---

## 1. 研究问题与冻结不变量

上轮 `#355` 在同一台 Windows x64 机器、同一套 `probe.cpp`（两份可执行文件仅 PE 时间戳与校验和 4 字节不同）、相同输入与逐比特一致输出下，出现了约 8–9 倍的绝对时延分化与长停顿差异：

- 正式批次预检（`24 / 12 / 24`）：`93.58 s / 60.21 s / 95.14 s`，停顿起于第 `4 / 6 / 4` 次，末次调用 CPU/墙钟比约 `6.34 / 5.82 / 5.76`。
- 独立重建预检（`24 / 12 / 24`）：`10.68 s / 7.43 s / 10.87 s`，三次均未达长停顿门槛，末次调用 CPU/墙钟比约 `22.46 / 11.90 / 22.63`。
- 主控使用正式二进制复验（`24 / 12 / 24`）：`87.86 s / 60.56 s / 94.59 s`，停顿起于第 `4 / 5 / 4` 次。

**本轮目标**：在冻结同一旧探针、同一模型、同一 ORT 运行库、同一输入与同一执行序列的前提下，通过受控交叉与单变量可逆干预，区分该同机差异是随**启动环境**变化、随**持续负载/状态累积**变化、随**观测/间隔条件**变化，还是存在交互或无法复现。

### 1.1 全部冻结引脚（跨轮次与跨环境不得变更）

| 冻结项 | 锁定要求 | 校验字段 |
| --- | --- | --- |
| 旧探针二进制 | 同一份未重编译的 `#355` `probe.exe`，跨全轮次锁定同一 64 位十六进制 SHA-256 | `pins.probeSha256`、`run.probeSha256` |
| 模型权重 | 仓内 Git LFS 真实 `isnet-general-use.onnx`，`178,648,008` 字节，非 LFS 指针，SHA-256 `60920e99c45464f2ba57bee2ad08c919a52bbf852739e96947fbb4358c0d964a` | `pins.modelSha256`、`model.{name,bytes,isLfsPointer,sha256}` |
| ORT 运行库 | `onnxruntime.dll` **1.24.4**，**ORT API 24**，由指定 `ortDir` 加载，SHA-256 `e7eedec6a6f26dc39dc948276a75ef6d2bee3fff944d874ceed0bbd3b97bff40`；配套 `DirectML.dll` SHA-256 `9c9e6d822561c6c41b90e6994b3e8857cf1d66dbfb1e0c4c799c7c89b4e92da1` | `pins.{ortDllSha256,directML}`、`runtime.{ortVersion,ortApiVersion,loadedFromOrtDir,ortDllSha256}` |
| 执行后端与选项 | 仅 CPU（`epRequest='cpu'`、`CLEARROLL_ORT_EP='cpu'`、`allowFallback=false`、`provider='CPU'`、`fallbackUsed=false`、`vramBytes=0`）；`SetInterOpNumThreads=1`；`SetSessionGraphOptimizationLevel=ORT_ENABLE_BASIC`；三个 setter 全部实测返回 `ok=true` | `execution.*`、`setters.*`、`env.CLEARROLL_ORT_EP` |
| 禁缓存 | 禁用磁盘预测缓存与内存蒙版缓存（`diskCacheEnabled=false`、`maskCacheEnabled=false`、`cacheHits=0`） | `diskCacheEnabled`、`maskCacheEnabled`、`cacheHits` |
| 合成输入与序列 | 种子 `65080` 两张 `1024×1024` 线性 RGB 合成图，SHA-256 锁定为 `05ae48e357167a71d24e29c0331c0179fc6abb31f7313d1387f00d1363fcf3c5`（图 0）与 `bc85fb0d1aeabf97a640feaf32bf1417b1c4ab0e40f3b12fae7b9eefce1fcb55`（图 1）；**每次测量固定序列 `010101010101`** | `pins.inputs`、`order==='010101010101'` |
| 进程与会话边界 | 每臂新进程单会话连续执行 12 次完整管线（`freshSessionPerProcess=true`、`actualRunSuccesses=12`、`calls.length=12`、`droppedCalls=0`） | `execution.freshSessionPerProcess`、`actualRunSuccesses`、`calls` |
| 线程口径 | 24 线程臂为 `A`（未覆盖配置且继承生产默认 24）或 `A24`（子进程设 `CLEARROLL_ORT_THREADS=24`）；12 线程臂为 `B`（仅子进程设 `CLEARROLL_ORT_THREADS=12`）。**`processCpuMs / wallMs` 与逐次 `cpuMs / fullCallMs` 仅为 CPU 利用率诊断，绝不能当作实际线程数** | `arm`、`effectiveIntraThreads`、`setters.intraOp.value`、`diagnostics.cpuUtilizationRatio.isThreadCount===false` |

---

## 2. 最多三轮实验设计（先环境交叉，再单变量可逆干预）

全研究**严格不超过 3 轮（`rounds.length <= 3`）**。开始正式轮次前，必须先通过隔离预检（`preflight`）：
- `check`：独立进程运行全部 6 类负例（`missing_model`、`corrupt_or_lfs_model`、`wrong_ort_or_api`、`bad_input_shape`、`nonfinite_input`、`thread_setter_check`）与错误后恢复核验。
- `reference`：独立进程生产等价路径（`predict_subject_probability`，禁用回退）对照。
- 预检恢复图与基准图逐元素一致后，才允许进入第 1 轮。

### 2.1 第 1 轮（R1）：两环境交叉 × 各 `24/12/24`

- **目的**：在同一独占窗口内，将**启动环境差异**与**执行顺序/持续负载累积**正交解耦，同时在每个环境块内检验 `24 -> 12 -> 24` 线程切换与可逆恢复。
- **两环境定义**：`envA` 与 `envB`（必须为两个可区分且脱敏登记的启动环境标识，记录进程创建方式、Job/优先级/亲和性/QoS 摘要与脱敏环境差异，不得泄露本机用户路径或主机名）。
- **固定交叉序列（先 `1→2` 再反序 `2→1`，各 `24/12/24`）**：
  1. 块 1（正序第 1 位）：`envA` 执行 3 个新进程 `24 -> 12 -> 24`（各 12 次 `010101010101`）
  2. 块 2（正序第 2 位）：`envB` 执行 3 个新进程 `24 -> 12 -> 24`
  3. 块 3（反序第 1 位）：`envB` 执行 3 个新进程 `24 -> 12 -> 24`
  4. 块 4（反序第 2 位）：`envA` 执行 3 个新进程 `24 -> 12 -> 24`
- **规模**：4 个三元组 = 12 个独立进程 = 144 次完整推理调用；全部按计划间隔串行执行，禁止重叠或隐藏等待。
- **每块必含指标**：除两个环境的 24/12/24 耗时、长停顿位置、后段/前段比值、CPU/墙钟比外，显式记录块内恢复漂移（第 3 次恢复 `24` 相对第 1 次 `24` 的时延变化与逐比特输出一致）。

### 2.2 第 2 轮与第 3 轮（R2 / R3）：单变量重复交叉与可逆干预

后续最多 2 轮（总轮次 `<= 3`），**每轮严格只变动 1 个预登记因素**（`manipulatedVariables.length === 1`），其余控制变量（探针、模型、DLL、线程、输入序列 `010101010101`、基础环境、非操控观测开关、非操控间隔）全部锁定不变。

**允许操控的 4 类单变量因素**（由前一轮结果分支触发，不得预设哪一类必胜）：

| 因素键 | 含义 | 两水平示例 | 强制核验点 |
| --- | --- | --- | --- |
| `launch_env_factor` | 拆分 `envA`/`envB` 中的单一启动属性（如 Job/优先级/QoS/亲和性/特定启动包装差异） | `control`（基准） vs `treatment`（单属性切换） | 除该单一属性外，其余启动元数据与非操控变量全等；撤回后恢复基准 |
| `cold_warm` | 冷态与热态（静置冷启 vs 预热后连续启动） | `cold` vs `warm` | 显式记录预热负载、静置时长与实际时间戳间隔，禁止隐藏静置 |
| `rest_interval` | 进程间显式休息间隔 | `short_gap`（如 `0 s` 连续） vs `long_gap`（如固定 `>= 60 s` 冷却间隔） | 实测进程间时间戳差须严格落在计划间隔容差内，禁止私自加长或缩短 |
| `extra_observer_switch` | 额外观测采样开关（如 0.5 s 周期系统采样循环） | `observer_on` vs `observer_off` | `on` 臂须含完整 0.5 s 采样并通过干扰筛查；`off` 臂须确认 `pollingDisabledConfirmed=true`、`samples=[]` 且保留起止边界 AC/CPU/WS 检查 |

**每轮结构强制要求（重复交叉 + 可逆干预）**：
- 每轮至少包含两组**反序重复交叉**（同时覆盖 `control -> treatment` 与 `treatment -> control`），且包含显式**可逆恢复段**（`control -> treatment -> restore_control`，以及对应反序或二次复现）。
- 任一恢复运行必须证明：
  1. 操控因素确实切回基准水平（无环境变量/状态残留）；
  2. 两张合成图的 `prob`、`mask`、`sdf` 与初始基准运行**逐比特完全一致**；
  3. 记录恢复后的时延与停顿状态是否同步回到基准区间（若未同步回归，登记为持续滞后/热历史反证，不得当作已可逆证实）。

### 2.3 非预设分叉规则（R1 → R2 → R3）

- **若 R1 呈现启动环境主导分化**（正反两序均由同一环境表现出明显慢化/停顿分化）：R2 优先对 `launch_env_factor` 做单属性可逆交叉剥离；R3 视需要以 `extra_observer_switch` 或 `rest_interval` 做反证排除混淆。
- **若 R1 呈现顺序/持续负载主导分化**（分化随先后顺序或块内 `24→12→24` 累积，而非绑定环境名）：R2 优先对 `rest_interval` 或 `cold_warm` 做单变量可逆交叉；R3 对另一项负载变量或 `extra_observer_switch` 做交叉反证。
- **若 R1 呈现混合交互或两环境均无分化**：R2 用 `cold_warm`（持续热负载对照冷启）或 `extra_observer_switch` 排查触发边界；R3 在剩余 1 个变量上做可逆反证；若三轮仍无稳定复现，如实结项为“当前条件下未复现稳定单因归因”，严禁加轮挑结果。

---

## 3. 沿用 `#355` 的长停顿定义、正确性全量核验与保护项

### 3.1 `#355` 长停顿定义与衰变状态诊断

- **长停顿门槛（原样沿用 `#355`）**：单个 12 次进程内，取第 2、3 次 ORT `runMs` 的中位数 `ownMedianCalls23 = (runMs[2] + runMs[3]) / 2`。任意第 `i` 次（`1..12`）满足：
  $$\text{runMs}_i \ge 2.0 \times \text{ownMedianCalls23} \quad\text{且}\quad \text{runMs}_i \ge 1500\text{ ms}$$
  即登记为长停顿（记录位置、是否第 4 次、耗时、倍率、累计耗时及负载样本）。**严禁剔除慢样本（`droppedCalls === 0`）**。
- **热态预慢防漏检诊断（补充而不替代 `#355` 定义）**：若进程从第 2、3 次起就已经处于高时延慢态（例如热启导致 `calls 2–3` 已达 ~8000 ms），倍率 `>= 2×` 可能不触发。因此复算器同时输出客观分段指标：
  - `earlyRunMedianMs = median(runMs[2], runMs[3])`、`call4RunMs`、`lateRunMedianMs = median(runMs[5..12])`、`lateToEarlyRunRatio`
  - 进程级表观区间分类（仅用于对照描述，不预设原因）：
    - `decayed`：`#355 stallCount >= 1` **或** `lateRunMedianMs >= 3000 ms`
    - `non_decayed`：`stallCount === 0` **且** `lateRunMedianMs < 1500 ms`
    - `intermediate`：介于两者之间

### 3.2 全量逐帧输出核验与保护项（零抽样，任一失败立即停批）

复用 `#355` 已与未修改 C++ 生产源码零误差对齐的 `pipeline_truth.mjs` 与 `run_oracle.mjs`：
- **单帧全元素校验**（每次进程全部 12 帧）：
  - `N.prob`（`1024×1024 f32`）：全有限、`[0, 1]`、非退化（`span > 1e-6`，同时含 `< 0.5` 与 `>= 0.5`）。
  - `N.mask`（`384×384 u8`）：值域 `{0, 1}`、非退化、与独立真值 `smoothedThresholdMask` **0 翻转**；两图前景占比均在 `[0.05, 0.80]`。
  - `N.sdf`（`384×384 f32`）：全有限、正负兼备、非椭圆回退（与 `ellipseMaskSdf` 最大绝对差 `> 1e-4`）、与独立真值 `maskFromProbability(N.prob).sdf` 最大绝对差 `<= 1e-5`。
- **同进程重复精确性**：同进程内图 0 全部调用之间、图 1 全部调用之间，`prob`、`mask`、`sdf` 须**逐比特完全一致**。
- **跨图敏感性**：图 0 与图 1 须显著区分（`maxAbsProb >= 0.05`、`maskFlips > 0`、`maxAbsSdf >= 0.01`）。
- **跨臂/跨环境/跨轮一致性**：任意两臂或与基准之间均须满足：
  - `maxAbsProb <= 1e-5`
  - `prob >= 0.5` 翻转数 `=== 0`
  - `384×384` 平滑阈值掩码 `N.mask` 翻转数 `=== 0`
  - `maxAbsSdf <= 0.002`
- **恢复一致性**：`24 -> 12 -> 24` 的第 3 次恢复 `24` 与第 1 次 `24`、以及 R2/R3 恢复段与对应初始基准段，两图输出均须**逐比特完全一致**；`check` 模式错误后恢复输出须通过全元素校验并与干净基准一致。
- **资源与尾延迟保护项**：
  - 每进程完整调用最近秩 P95（12 次即 `max(fullCallMs)`）须与原始数组精确一致。
  - 单进程墙钟 `outerWallMs <= 240,000 ms`（240 s）。
  - 单进程峰值工作集 `peakWorkingSetBytes <= 6 GiB`（`6,442,450,944` 字节）。
  - 单进程日志 `logBytes <= 2 MiB`（`2,097,152` 字节）。
  - 单批次墙钟 `batchElapsedMs <= 3,600,000 ms`（3600 s）、磁盘占用 `diskUsedBytes <= 16 GiB`。
  - 每次运行 `processCpuMs > 0`、`sum(calls.cpuMs) <= processCpuMs + 1.0 ms`。

---

## 4. 隐藏等待检测、资源干扰筛查与立即停批策略

### 4.1 四层隐藏等待检测（防止未声明暂停或冷却伪装）

| 层级 | 检测公式 | 冻结上限 / 判据 |
| --- | --- | --- |
| L1 · 调用内隐藏等待 | `fullCallMs - (preprocessMs + runMs + postprocessMs)`；且 `\|postprocessMs - (normalizeMs + maskMs)\| <= 0.05 ms` | 须 `>= -1e-3 ms` 且 `<= 250 ms` |
| L2 · 进程内调用间隐藏等待 | 首调用 `calls[0].elapsedMs - (sessionOpenMs + calls[0].fullCallMs)`；后续 `calls[i].elapsedMs - (calls[i-1].elapsedMs + calls[i].fullCallMs)`；累计 `calls[11].elapsedMs - primaryMs` | 单段须 `>= -0.5 ms` 且 `<= 250 ms`；累计 `<= 1000 ms` |
| L3 · 外层包装隐藏等待 | `outerWallMs - primaryMs` | 须 `>= -1.0 ms` 且 `<= 15,000 ms`（`#355` 实测约 1.0–1.9 s） |
| L4 · 进程间隐瞒冷却 / 重叠 / 缩水 | `actualGapMs = next.startedAtMs - (prev.startedAtMs + prev.timing.outerWallMs)` 对照 `plannedInterRunGapMs` | 禁止重叠（`actualGapMs >= -50 ms`）；禁止隐藏等待（`actualGapMs <= plannedInterRunGapMs + 15,000 ms`）；有计划休息间隔时禁止缩水（`actualGapMs >= plannedInterRunGapMs - 500 ms`） |

### 4.2 立即停批条件（Stop-Batch Policy）

1. **硬失败立即停批（`STOP_HARD_FAIL`）**：一旦出现以下任一项，立即终止当前批次，保留失败现场，禁止继续后续运行或挑对补跑：
   - 全量输出核验失败（含任一帧截断、非有限、越界、椭圆替代、翻转 mask、跨臂超阈、重复漂移）；
   - 失败恢复不一致（`check` 错例未拒或恢复失配、`24/12/24` 恢复失败、R2/R3 干预回退失败）；
   - 引脚/身份违规（换探针二进制、换库、错 ORT/API、错模型/LFS、非 CPU/发生回退、缓存启用或命中、线程/图优化 setter 失败或错线程）；
   - 错顺序（非 `010101010101`、非 `24/12/24`、R1 未反序、时间戳乱序/重叠）；
   - 超预算（`>240s`、`>6GiB`、`>2MiB` 日志、`>3600s` 批次、`>16GiB` 磁盘、`>3` 轮、超时/非零退出）；
   - 任一层隐藏等待或删帧/丢弃样本；
   - 交流供电中断（任一样本 `ac === 0` 或起止边界失电）。
2. **外部资源干扰停批与重开上限（`STOP_INTERFERENCE_INVALIDATE`）**：
   - 在 `extraObserverEnabled=true` 的运行中，沿用 `#355` 规则：每 ~0.5 s 采一次系统/进程 CPU 与电源状态，若任意连续 10 个采样窗口的剩余系统忙碌率均值 `mean(busy - own) >= 40` 个百分点，或登记外部重负载作业：
     - **立即停批**，将受污染批次整体标记为 `INVALID_INTERFERENCE_DIAGNOSTIC` 留存诊断，**严禁从中挑出“干净”运行拼装结果**；
     - 待外部负载释放后，按完全相同预登记设计**最多重开一次（`rerunCount <= 1`）**；若重开仍遇干扰，停止并记为 `BLOCKED_INTERFERENCE`。
   - 注明 `#355` 同等边界：该 10 采样 / 40 pp 筛查不能排除亚秒级突发抢占或窗口前的热历史，因此仍须依靠交叉反序与复现来判断归因。

---

## 5. 交叉反证与非预设归因判据

所有归因裁决仅输出客观分类，**不预设任一因果假设、不宣称性能收益、不授权产品改动**：

1. **R1 两环境交叉（`E1→E2` 与 `E2→E1`，各 `24/12/24`）**：
   - 分别计算 `24 线程`（首 24 与恢复 24）与 `12 线程` 的配对相对差：
     - **环境效应**：同顺序块内 `E2` 相对 `E1` 的百分比差在正反两序上是否**同向且幅度 `>= 20%`**，或两环境稳定落入不同表观区间（`decayed` vs `non_decayed`）；
     - **顺序/持续负载效应**：同一环境在后段暴露相对前段暴露的变化、以及块内 `恢复 24` 相对 `首 24` 的漂移是否主导分化或令环境差在反序时翻转符号。
   - 输出 4 种客观分类之一：`ENV_LOCKED_SIGNAL`、`ORDER_OR_LOAD_DOMINATED`、`MIXED_INTERACTION`、`NO_REPRODUCIBLE_SEPARATION`。
2. **R2 / R3 单变量可逆交叉反证**：
   - **支持该单因素必要/充分贡献**：在正反两序（`control->treatment` 与 `treatment->control`）均呈同向且幅度 `>= 20%`（或跨区间切换），**且** `treatment -> restore_control` 同步恢复基准区间与逐比特输出一致。
   - **反证 1（因素无效）**：在正反两序均未改变区间且幅度 `< 20%` → 排除该因素作为主驱动（`FACTOR_FALSIFIED_NULL`）。
   - **反证 2（顺序混淆）**：效应随执行次序翻转而非绑定因素水平 → 记为顺序/持续负载混淆（`COUNTER_EVIDENCE_ORDER_CONFOUNDED`）。
   - **反证 3（不可逆滞后）**：输出逐比特恢复但时延/停顿未随撤回回到基准 → 记为持久状态/热滞后反证（`COUNTER_EVIDENCE_HYSTERESIS_NOT_REVERSIBLE`），不得宣称无状态单因素因果。
   - **反证 4（观测器伪影排查）**：`extra_observer_switch` 为 `OFF` 与 `ON` 出现同区间且差异 `< 20%` 时排除观测干扰；若 `OFF` 消除停顿而 `ON` 触发停顿，则登记为观测器干扰信号。

---

## 6. 回退与隔离契约

- 所有运行、合成输入、二进制输出与日志均写入仓外隔离目录，禁止写入仓库工作树或原片目录。
- 每次子进程隔离 `CLEARROLL_TEST_DATA_DIR`、`APPDATA`、`LOCALAPPDATA`、`WEBVIEW2_USER_DATA_FOLDER`、`TEMP`、`TMP`，退出后无孤儿进程残留。
- 严禁修改产品代码、产品配置、Windows 电源计划、注册表或全局环境变量。
- 撤回干预只需终止受控子进程并切回基准子进程环境，用 `24` 线程基准运行验证两图输出逐比特一致且无环境变量泄漏。

---

## 7. 可执行自证正反例矩阵与后续复验命令

`decay_oracle.test.mjs` 在仓外隔离临时目录中离线覆盖 **8 组正例 + 54 项变异反例**，全部 10 大必查类别均可 100% 稳定区分：

| 必查类别 | 覆盖编号 | 验证要点 |
| --- | --- | --- |
| 基线正常 12 次与多轮正例 | `P01`–`P08` | 24/12 正常 12 次（非衰变与衰变态）、`24/12/24` 可逆恢复、R1 三种归因情景、R2/R3 四类单变量交叉与回退、CLI 仓外实跑 |
| 删一帧 | `D01`–`D03` | 仅 11 次调用记录、磁盘缺第 12 帧输出、`droppedCalls=1`/`actualRunSuccesses=11` |
| 换库 / 换探针 / 换模型 | `D04`–`D09` | 错 `ortDllSha256`、错 ORT 版本、错 API 版本、`loadedFromOrtDir=false`、换 `probeSha256`、换模型/LFS/DirectML/输入摘要 |
| 换线程与选项 | `D10`–`D14` | A(24) 跑 12 线程、B(12) 跑 24 线程、线程 setter 失败、错 `interOp`/图优化级别、`24/12/24` 错线程序列 |
| 错顺序 | `D15`–`D19` | 非 `010101010101`（如 `101010101010` 或 `000000111111`）、R1 未反序（`E1→E2/E1→E2`）、R1 两环境同名、进程时间戳乱序或重叠 |
| 错阈值 | `D20`–`D24` | 跨臂 `maxAbsProb > 1e-5`、`<=1e-5` 却跨 `0.5` 翻转、跨臂 `maxAbsSdf > 0.002`、前景占比越出 `[5%, 80%]`、篡改 `#355` 停顿门槛/计数 |
| 翻转 mask | `D25`–`D27` | `384×384 N.mask` 单像素翻转（对真值及跨臂）、整图反转 `1 - mask`、静默椭圆回退 |
| 伪恢复 | `D28`–`D32` | `check` 伪恢复（未拒错/缺输出/漂移）、`24/12/24` 恢复 24 输出漂移、恢复 24 泄漏 `CLEARROLL_ORT_THREADS=12`、R2/R3 干预未真撤回、R2/R3 恢复漂移或改系统设置 |
| 超预算 | `D33`–`D38` | 单进程 `>240s`、工作集 `>6GiB`、日志 `>2MiB`、批次 `>3600s`、磁盘 `>16GiB`、超过 3 轮（`rounds=4`） |
| 隐藏等待 | `D39`–`D43` | L1 调用内隐藏耗时、L2 进程内第 3→4 次隐藏暂停、L3 外层包装隐藏等待、L4 进程间未声明冷却（45 s）、L4 计划休息间隔被缩水 |
| 资源干扰与停批 | `D44`–`D48` | 连续 10 采样 `mean(busy-own) >= 40 pp` 触发 `STOP_INTERFERENCE_INVALIDATE`、AC 断电、重开超 1 次、失败后未停批/挑对、`observer_off` 夹带采样或缺起止边界电源校验 |
| 单变量、非预设与隐私 | `D49`–`D54` | 单轮同时改 2 个变量、暗改非操控控制项、缺反序交叉、将 CPU/墙钟比当线程数、预设因果/宣称收益/授权改默认、泄露本机路径或主机名 |

### 后续分段实跑与独立复算命令

```powershell
# 1. 离线运行独立验证器与 62 项正反例自证（仓外临时目录自动隔离）
node --test scripts/inference-study/isnet/decay/oracle/decay_oracle.test.mjs

# 2. 打印冻结引脚与阈值契约摘要
node scripts/inference-study/isnet/decay/oracle/decay_oracle.mjs --self-check

# 3. 独立核验单次 12 次测量目录（全元素二进制 + 隐藏等待 + 干扰筛查 + 引脚）
node scripts/inference-study/isnet/decay/oracle/decay_oracle.mjs `
  --run-dir <batch-root>/<run-id>/data `
  --pins <batch-root>/pins.json `
  --arm A --extra-observer on

# 4. 独立复算整份研究批次（含 R1 交叉、R2/R3 单变量可逆干预与反证裁决）
node scripts/inference-study/isnet/decay/oracle/decay_oracle.mjs `
  --study <batch-root>/study.json `
  --pins <batch-root>/pins.json `
  --out <out-dir>/decay-oracle-verdict.json
```
