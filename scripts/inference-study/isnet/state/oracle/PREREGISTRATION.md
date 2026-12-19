# CR-65F-CPU-STATE-80D7 · 独立预登记（冻结版）

- **任务编号**：`CR-65F-CPU-STATE-80D7`
- **角色与阶段**：独立验收者 · 预登记与可执行反例真值冻结（先于且独立于实现与实测）
- **基线提交**：`dd348759b581087156f433098416a44417150487`
- **参考线索**：`docs/imaging-next/ISNET-DECAY.md` 及 `#356` 公开回放（`scripts/inference-study/isnet/decay/contrasts.json`）
- **研究定位**：仅研究整机 CPU 状态与衰减条件，**不预设因果机制，不宣称产品收益，不改产品/配置/电源/权限**。
- **独占写范围**：`scripts/inference-study/isnet/state/oracle/`（实测日志与仓外输出仅写仓外隔离目录，仓内历史不含本机路径、相对证据目录名、主机名、原始日志、私有数组或模型）。

---

## 1. 冻结系统信号三分组：`classify(samples)`

### 1.1 接口与输入契约

- **函数签名**：`classify(samples) -> "normal" | "abnormal" | "uncertain"`（纯函数，不得修改调用方 `samples`）。
- **输入格式**：Python `list`，每项为 2 元序列 `[rel_ms, pdh_pct_or_none]`：
  - `rel_ms`：负载窗口内相对起始毫秒（有限非负 `int`/`float`，拒绝 `bool`）。
  - `pdh_pct_or_none`：系统级 PDH `\Processor Information(_Total)\% Processor Performance` 读数（`PDH_FMT_NOCAP100`，可 `> 100`），缺失时为 `None`。
  - 采样间隔约 `500 ms`，**仅包含负载内样本**（不得混入负载前静置或负载后冷却样本）。

### 1.2 冻结参数与判定规则

| 参数 | 冻结值 | 说明 |
| --- | --- | --- |
| `NORMAL_MIN` | `100.0` | 正常下界（含，标称性能 100%） |
| `ABNORMAL_MAX` | `85.0` | 异常上界（含）；`(85.0, 100.0)` 为灰区 |
| `MIN_VALID_SAMPLES` | `5` | 有效非空样本数下限 |
| `MIN_VALID_SPAN_MS` | `2000.0` | 有效首尾跨度下限（ms） |
| `MIN_VALID_RATIO` | `3/4`（`75%`） | 精确判定 `4 * M >= 3 * N` |
| `MAX_CONSECUTIVE_MISSING` | `2` | 连续 `None` 上限（`>= 3` 判 `uncertain`） |
| `MAX_VALID_GAP_MS` | `2000.0` | 相邻有效样本时间间隔上限（ms） |
| `MIN_ABNORMAL_TAIL_SAMPLES` | `4` | 末端持续异常去毛刺样本数下限 |
| `MIN_ABNORMAL_TAIL_SPAN_MS` | `1500.0` | 末端持续异常跨度下限（ms） |
| `MAX_OUTLIER_FRACTION` | `1/5`（`20%`） | 精确判定 `5 * outliers <= count` |

**判定顺序（确定性，无歧义）**：

1. **结构、损坏与非单调门控**：若 `samples` 非列表/空、任一项非 2 元序列、`rel_ms` 非有限非负实数（或为 `bool`）、时间戳非严格递增（`t[i] <= t[i-1]`），或非 `None` 读数为 `bool`/非数值/非有限/`< 0` → 返回 `"uncertain"`。
2. **缺失与短窗口门控**：记总样本数 `N`、有效样本列表 `valid = [(t, float(v)) for t, v in samples if v is not None]`、长度 `M`。若 `M < 5`、`valid[-1][0] - valid[0][0] < 2000.0`、`4 * M < 3 * N`、存在连续 `>= 3` 个 `None`，或相邻有效样本间隔 `> 2000.0 ms` → 返回 `"uncertain"`。
3. **孤点去毛刺（3 点中位数）**：对有效序列 `v[0..M-1]` 计算 `d`：
   - `d[0] = median3(v[0], v[1], v[2])`
   - `d[i] = median3(v[i-1], v[i], v[i+1])`（`1 <= i <= M - 2`）
   - `d[M-1] = median3(v[M-3], v[M-2], v[M-1])`
   该算子仅滤除首/中/尾**单点孤立尖峰或跌落**，保留 `>= 2` 连续点的状态变化与阶跃边界。
4. **正常判据（`"normal"`）**：`all(x >= 100.0 for x in d)` 且原始非正常点数满足 `5 * count(v < 100.0) <= M` → 返回 `"normal"`。
5. **异常判据（`"abnormal"`）**：取 `d` 满足 `x <= 85.0` 的最长末端后缀 `d[k..M-1]`（长 `L = M - k`）。若同时满足：
   - `L >= 4` 且 `valid[M-1][0] - valid[k][0] >= 1500.0`；
   - 前缀未发生“先异常后恢复再跌落”震荡：`all(x > 85.0 for x in d[:k])`；
   - 末端原始非异常点数满足 `5 * count(v[k:] > 85.0) <= L`；
   → 返回 `"abnormal"`。
6. **其余情形**（灰区、恢复 `low -> high`、`high -> low -> high`、震荡、末端不足 4 点/1500 ms 的跌落、超限孤点等）→ 返回 `"uncertain"`。

### 1.3 七类必测情形与 `#356` 回放线索

- **缺失**：空表、全 `None`、有效率 `< 75%`、连续 `>= 3` 个 `None`、有效间隔 `> 2000 ms`、非法/负/`NaN`/`inf`/`bool` 读数均判 `"uncertain"`；`None` 严禁当作 `0`。
- **短**：1 s（1–2 点）与 2 s（3–4 点、跨度 `<= 1500 ms`）判 `"uncertain"`；`M = 5` 且跨度 `>= 2000 ms`（典型 3 s 负载）方可进入正常/异常判定。
- **假阳性**：单进程正常低睿频（如 `104%–137%`）、睿频回落但仍 `>= 100%`（如 `195% -> 105%`）、末点单次收尾跌落均判 `"normal"`；灰区 `(85, 100)` 判 `"uncertain"`，不误报 `"abnormal"`。
- **孤点**：单点首/中/尾跌落不影响 `"normal"`；单点首/中/尾尖峰不影响 `"abnormal"`；连续 2 点异常、交替尖峰或超 `20%` 孤点均退回 `"uncertain"`。
- **恢复**：持续低态后恢复至 `>= 100%`（`low -> high`、`high -> low -> high` 或末端连续 `>= 2` 正常点）与反复震荡均判 `"uncertain"`，不误判纯正常或持续异常。
- **非单调**：相等时间戳、时间倒退、负时间戳一律判 `"uncertain"`。
- **边界**：`100.0` 正常 vs `99.99` 不确定；`85.0` 异常 vs `85.01` 不确定；末端异常 4 点/1500 ms 异常 vs 3 点/1000 ms 或 4 点/1499 ms 不确定；有效率 `3/4` 与孤点率 `1/5` 精确边界。
- **旧 `#356` 回放线索（仅作线索，非拟合目标）**：旧 3 慢（`~195–199% -> ~68–70%`）与 2 组首次 12 进程 CPU 对照（`~165–180% -> ~70%`）判 `"abnormal"`；旧 6 快（`~177–196%`）、2 组 1 进程对照（`~104–137%`）及 2 组恢复 12 进程对照（`~161–183%`）判 `"normal"`。

---

## 2. 吞吐与推理衰减口径

### 2.1 非 ORT 持续 CPU 负载（1 进程与 12 进程）

- 沿用 `cpu_control` 约 1 s 分桶与排跨界口径：总吞吐 `iter_per_s = sum(delta_iter) * 1000 / sum(delta_wall_ms)`、单位 CPU 吞吐 `iter_per_cpu_s`、CPU 占比 `cpu_frac = sum(delta_cpu_ms) / sum(delta_wall_ms)`。
- **长程窗口（`>= 10 s`，含 `10/30/60 s`）**：前段取结束 `<= 2200 ms` 桶，后段取起点 `>= 4900 ms` 桶；记 `ratio = late_iter_per_s / early_iter_per_s` 与 `cpu_ratio = late_iter_per_cpu_s / early_iter_per_cpu_s`，同时相对同并发干净基线算 `baseline_ratio = overall_iter_per_s / clean_baseline_iter_per_s`（防启动即慢漏检）：
  - `decayed`：`ratio <= 0.70` 或 `cpu_ratio <= 0.70` 或（存在干净基线时）`baseline_ratio <= 0.70`；
  - `normal`：`ratio >= 0.85` 且 `cpu_ratio >= 0.85` 且（若提供基线）`baseline_ratio >= 0.80`；
  - `intermediate`：介于其间。
- **短程窗口（`1/2/3/5 s`）**：无 4.9 s 后段时，优先对照同并发干净基线（`<= 0.70` 为 `decayed`，`>= 0.85` 为 `normal`，其余 `intermediate`）；`5 s` 另报前段（`<= 2200 ms`）与尾段（`>= 3000 ms`）辅助比值。
- **60 s 切片**：将连续 60 s 划分为 12 个无重叠 **5 s 切片**（`[0,5), [5,10), …, [55,60)` s），每片独立运行 `classify(slice_pdh)`（时间归零至片首，典型 ~10 点、`>= 2000 ms`），并同步记录片内吞吐/基线比与 CPU 占比，与独立 `1/2/3/5/10/30/60 s` 负载对照。

### 2.2 固定 12 线程旧 ISNet 探针（新进程单会话 12 次）

- **冻结引脚（沿用 `#355`/`#356`）**：同一旧 `probe.exe`（SHA-256 `7abdaa118ae3e3acf444d9d0661a840bb744076294a7a27e0872099bbb8979b6`）、`onnxruntime.dll` 1.24.4 API 24、`DirectML.dll`、`isnet-general-use.onnx`（178,648,008 B）、种子 `65080` 两张 `1024²` 合成图、固定序 `010101010101`、仅 CPU、禁回退/禁缓存、`inter_op=1`、`ORT_ENABLE_BASIC`、`CLEARROLL_ORT_THREADS=12`、全部 12 帧输出全元素核验（`prob`/`mask`/`sdf` 零翻转、非椭圆、匹配基准指纹）。
- **推理衰减判据（沿用 `#356`）**：第 2、3 次 `runMs` 中位数为 `m23`，满足 `runMs >= 2.0 * m23` 且 `runMs >= 1500.0 ms` 记为长停顿；另取后段 `lateRunMedianMs = median(runMs[5..12])`：
  - `decayed`：`stallCount >= 1` 或 `lateRunMedianMs >= 3000.0 ms`；
  - `non_decayed`：`stallCount == 0` 且 `lateRunMedianMs < 1500.0 ms`；
  - `intermediate`：介于其间。严禁把 `processCpuMs / wallMs` 当作线程数。

---

## 3. 拟实验设计、归因与重复反转

### 3.1 拟实验矩阵（两环境 × 顺逆序）

1. **双环境交叉**：主控（`lead`）与独立（`antigravity`）两个启动环境各执行 **1 组正序 + 1 组逆序**；跨环境严格串行，仅在 CPU 释放并完成交接后启动下一组。
2. **独立时长与并发扫描**：`1` 与 `12` 进程分别独立运行 `1 / 2 / 3 / 5 / 10 / 30 / 60 s`（正序升时长 `1 -> 60 s` 与 `1w -> 12w`，逆序降时长 `60 -> 1 s` 与 `12w -> 1w`），每次新进程并保持登记静置间隔。
3. **60 s 连续切片**：在 60 s 独立运行上做 12 × 5 s 切片，对照累积连续时长与分段独立时长。
4. **夹测旧探针**：在预定夹点插入固定 12 线程旧 ISNet 探针（新进程单会话 12 次），核对推理态与相邻 CPU 控制/PDH 态是否一致。
5. **各组前后同并发恢复锚点**：每组 1 进程与 12 进程扫描前后各设 1 次同并发标准锚点（如 10 s 或 15 s），检验是否回到组前基线或存在持续滞后。
6. **轻量开关配对**：在同一工况下按平衡正反序（`on/off` 与 `off/on`）配对轻量观测开与关，测量观测开销并排除观测器诱导切换。

### 3.2 因素归因与重复反转判据（非预设）

- **持续时长主导（`DURATION_DRIVEN`）**：同并发下，正逆两序均呈短时（`<= 3 s`）正常而长时（`>= 5–10 s` 至 `60 s`）一致进入 `abnormal`/衰减，且 60 s 切片呈现一致起始窗口。
- **并发主导（`CONCURRENCY_DRIVEN`）**：同组配对时长（`>= 5 s`）下，正逆并发序均呈 `12w` 进入 `abnormal`/衰减而 `1w` 保持 `normal`/非衰减。
- **调用次序主导（`ORDER_DRIVEN`）**：异常位置随顺逆序**翻转**（绑定在靠前/靠后槽位而非固定时长/并发/环境）。
- **启动环境主导（`ENV_DRIVEN`）**：配对工况下，正逆两序均固定由同一环境呈 `abnormal` 或相对慢 `>= 20%`，另一环境保持 `normal`。
- **整机状态主导（`MACHINE_STATE_DRIVEN`）**：同时间窗内跨环境/跨负载（含启动即慢或整组全快）呈同向聚团，不随单因素反转。
- **重复反转门槛（核心）**：
  - 仅 1 次单向切换或 0 次切换 → **`NO_REVERSAL_OBSERVED`**（不得宣称可复现触发条件）；
  - 仅 1 次往返（如 `N -> A -> N`）→ **`SINGLE_REVERSAL_UNCONFIRMED`**；
  - **可复现双向反转（`REPRODUCIBLE_REVERSAL`）**：在同一受控条件切换下，经由无 `uncertain` 断点至少完成 **2 次完整往返**（`>= 2` 次 `normal -> abnormal` 且 `>= 2` 次 `abnormal -> normal`，合计 `>= 4` 次清晰翻转），且 PDH 分类与吞吐/ISNet 衰减一致。
  - 若 PDH 分类与吞吐/ISNet 衰减反向，必须标记 **`SIGNAL_WORKLOAD_DISCORDANCE`**，禁止只报单边结果。

---

## 4. 恢复、开销与停批策略

### 4.1 同并发恢复判据

- 组前锚点为 `"normal"` 时：
  - `recovered`：组后同并发恢复跑为 `"normal"`，且吞吐 `>= 85%` 组前锚点（ISNet：`non_decayed`、`primaryMs <= 1.20 × baseline` 且 12 帧逐比特一致、无环境变量泄漏）；
  - `not_recovered_hysteresis`：正确性通过，但组后仍为 `"abnormal"` 或吞吐 `<= 70%` 组前锚点（记为滞后/状态残留，禁止宣称恢复）；
  - `uncertain_recovery`：任一端为 `"uncertain"` 或吞吐比落在 `(0.70, 0.85)`。
- 若组前锚点本身为 `"abnormal"`，标为 `baseline_already_abnormal`，仅客观记录组后是否转正，不得冒充基线恢复。

### 4.2 轻量开关开销判据

- 在平衡配对的 `observer_on` vs `observer_off` 上计算相对开销 `overhead_pct`（延迟 `(on - off) / off * 100`，吞吐 `(off - on) / off * 100`）与绝对额外墙钟 `delta_wall_ms`：
  - `acceptable`：未引发衰减区间切换，且（`duration >= 5 s` 时 `abs(overhead_pct) <= 5.0%`，或 `duration < 5 s` 时 `abs(delta_wall_ms) <= 500.0 ms`）；
  - `OVERHEAD_EXCEEDED`：未切换区间但超出上述阈值（相对 `> 5.0%` 且绝对 `> 500.0 ms`）；
  - `OBSERVER_ARTIFACT_SUSPECTED`：开关在正反配对中一致诱发 `non_decayed <-> decayed` 切换。

### 4.3 停批策略（沿用 `#355`/`#356` 守护、超时、AC 与后台规则）

1. **硬失败立即停批（`STOP_HARD_FAIL`）**：任一出现即刻终止批次、保留现场、禁止挑对补跑：
   - 进程守护失败：未确认位于不可继承 `KILL_ON_JOB_CLOSE` 内层 Job（严禁 breakaway）或存在孤儿残留；
   - 超时与预算：单进程墙钟 `> 240,000 ms`（CPU 对照硬上限 `seconds + max(5, min(30, 0.1 * seconds))` 且 `seconds <= 240`）、峰值工作集 `> 6 GiB`、单日志 `> 2 MiB`、单批 `> 3,600,000 ms`、仓外磁盘 `> 16 GiB`、非零退出/被强杀；
   - 交流供电中断：任一采样 `ac == 0` 或边界 `startAc == 0` / `endAc == 0`；
   - 引脚/正确性/时序违规：ISNet 引脚或全量 12 帧输出失配、进程时间戳重叠（`actual_gap_ms < -50 ms`）、超容差隐藏等待（`> planned + 15,000 ms` 或计划静置缩水 `> 500 ms`）；
   - 越权改动：写入仓库工作树/原片目录或改动系统/产品配置。
2. **后台资源干扰停批（`STOP_INTERFERENCE_INVALIDATE`）**：
   - 连续 **10 个**约 0.5 s 样本的剩余系统忙碌率均值 `mean(busy - own) >= 40.0 pp`，或登记外部重负载作业 → 立即停批，整批标为 `INVALID_INTERFERENCE_DIAGNOSTIC`（严禁挑干净运行拼装）；
   - 待干扰清除后按同一设计最多整批重开 **1 次**（`rerun_count <= 1`）；再遇干扰则标 **`BLOCKED_INTERFERENCE`** 停止。

---

## 5. 可执行反例真值与接入开发者函数

本目录提供纯 Python 标准库实现：
- `state_oracle.py`：冻结 `classify(samples)` 参考实现及衰减、切片、反转、恢复、开销、停批、归因复算器。
- `test_state_oracle.py`：`unittest` 离线正反例真值矩阵（覆盖全部 7 类系统信号反例、`#356` 回放线索及各项预定判据）。

```powershell
# 1. 自检冻结契约摘要（不写 __pycache__）
python -B scripts/inference-study/isnet/state/oracle/state_oracle.py --self-check

# 2. 运行完整离线反例真值套件（默认验证参考实现）
python -B -m unittest discover -s scripts/inference-study/isnet/state/oracle -p "test_*.py" -v

# 3. 后续接入开发者 classify(samples) 函数复验（支持 path/to/mod.py:func 或 pkg.mod:func）
$env:CR65F_CLASSIFIER_SPEC = "path/to/dev_classifier.py:classify"
python -B -m unittest scripts/inference-study/isnet/state/oracle/test_state_oracle.py -v
Remove-Item Env:CR65F_CLASSIFIER_SPEC
```
