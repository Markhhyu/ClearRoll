# ISNet CPU 衰减归因诊断模块

本目录仅包含归因诊断工具，不包含批次编排、间隔构建、输出全量核验或公共回放；这些由调用方负责。所有工具只读环境信息，不修改用户或系统设置，不脱离 Job，不绑定 ORT，不联网，不写仓内缓存。

## 文件

| 文件 | 作用 |
| --- | --- |
| `observe.py` | 可直接替代 `scripts/inference-study/isnet/launch.py` 的启动器；保留原隔离、Job、预算、采样和 `launch.json`，额外输出 `env.json` |
| `cpu_control.py` | 可独立运行的有界、非 ORT、持续 CPU 对照，输出 `cpu_control.json` 与每工作进程结果 |
| `selftest.py` | 隔离仓库外的轻量合成自测（假探针 + 极短 CPU 对照），不编译、不跑真实 ISNet/ORT |
| `README.md` | 本说明 |

## 1. `observe.py`：launch.py 直接替代

调用形式（8 个位置参数与 `launch.py` 完全相同，顺序一致）：

```powershell
python -B scripts/inference-study/isnet/decay/diagnostics/observe.py `
  <exe> <ort> <model> <inputs> <output> <order> <mode> <arm>
```

可选开关（默认关闭，只作用于子进程句柄）：

```powershell
python -B scripts/inference-study/isnet/decay/diagnostics/observe.py --disable-execution-speed `
  <exe> <ort> <model> <inputs> <output> <order> <mode> <arm>
```

`output` 目录必须已存在且 `data` 与隔离子目录尚未创建，与 `launch.py` 一致。

### 1.1 与 launch.py 保持的契约

- 启动器在创建/启动子进程前把自己放入不可继承、`KILL_ON_JOB_CLOSE`（`LimitFlags = 0x2000`）的 Job；若外层已有继承 Job，则按 Windows 8+ 嵌套 Job 规则嵌套，不设置任何 breakaway 标志。子进程自动继承内层 Job，`observe.py` 再以 `IsProcessInJob(child, innerJob)` 核验并写入 `env.json`。
- 环境隔离逐项同 `launch.py`：创建 `data/` 与 `CLEARROLL_TEST_DATA_DIR`、`APPDATA`、`LOCALAPPDATA`、`WEBVIEW2_USER_DATA_FOLDER`、`TEMP`、`TMP` 六个目录并指向 `output` 下；清除 `CLEARROLL_RETOUCH_CACHE_DIR`、`CLEARROLL_ORT_DIR`、`SPEKTRALAB_ORT_DIR`、`CLEARROLL_SEGMENTATION_MODEL`、`SPEKTRALAB_SEGMENTATION_MODEL`、`CLEARROLL_ORT_EP`、`SPEKTRALAB_ORT_EP`；检查 `CLEARROLL_ORT_OPT_LEVEL` 只允许 `None`、空串或 `basic`，否则抛 `RuntimeError("requires production BASIC")`；强制 `CLEARROLL_ORT_EP=cpu`；`arm == "A"` 不写线程变量（保留继承值），`A24` 写 `24`，`B` 写 `12`。无缓存/回退的最终执行仍由 probe 自身核验。
- 采样循环、错误文案与预算同 `launch.py`：约 0.5 秒一次；单进程 `240000 ms`、峰值工作集 `6144 MiB`、`native.log` `2 MiB`；交流电状态为 0 抛 `RuntimeError("AC lost")`；预算超限抛 `RuntimeError("process budget exceeded")`；非零退出抛 `RuntimeError(f"probe exit {returncode}, see native.log")`。子进程 stdout/stderr 写入 `native.log`（独占创建）。
- `launch.json` 字段、顺序和语义不变：

```json
{"startedAtMs": 0, "outerWallMs": 0.0, "exitCode": 0, "cpuMs": 0.0,
 "samples": [[ms, busyPercent, ownPercent, peakWorkingSetBytes, avgCurrentMhz, acLineStatus]]}
```

  `samples` 每行 6 列；`cpuMs` 为最后一个采样的进程内核+用户时间（100ns 换算），无采样行时为 `null`。第 4 列沿用 `launch.py` 的 `memory[1]` 语义，在 x64 上是 `PROCESS_MEMORY_COUNTERS.PeakWorkingSetSize`（字节），并非瞬时工作集；`observe.py` 用正确填充 `cb` 的结构体读取同一字段，已用同一子进程与 `launch.py` 逐字段对照。
- 错误路径保持：`BASIC` 校验失败时尚未打开 `native.log`、不产生 `launch.json`；`Popen` 失败时不产生 `launch.json`；子进程运行后失败/预算超限仍在 `finally` 写 `launch.json`。

### 1.2 `env.json` 额外采集

同一 `output` 目录在 `launch.json` 之后写入 `env.json`（`schema = "clearroll-isnet-decay-env/1"`）。即使 `BASIC` 校验、`Popen`、预算或 probe 退出失败，只要 `data/` 已创建，仍会写入 `env.json`，其中 `status = "error"`、`error` 为脱敏后的失败原因、`result.launchJsonWritten` 标明是否写了 `launch.json`。

未知标注约定：每个采集块带 `available`（或 `known`）布尔值；不可得时其值为 `false`，附 `error` 或 `reason`，未知字段为 `null`，不用 0 冒充未知。进程快照内部字段失败时放在 `errors: {字段: 原因}`，`complete` 为 `false`。

顶层区块：

| 区块 | 内容 |
| --- | --- |
| `machine` | 平台、架构、Python 版本、Windows 构建号、逻辑/活跃处理器数、处理器组数；查询失败在 `errors` 标注 |
| `launcher` | 运行时长、退出码、`cpuMs`、预算上限与触发标记、ORT 相关环境变量（继承值与子进程生效值，不含路径）、启动器进程快照与 `p0/p1` 令牌引用 |
| `processChain` | 匿名化进程链（见下） |
| `jobs` | `inherited`（建内层 Job **之前**用 `QueryInformationJobObject(NULL, …)` 查询的 Job、限额、账目与独立 class 15 CPU rate 查询）、`inner`（本启动器创建的内层 Job 起止限额/账目/CPU rate）、`childMembership`（子进程是否确认在内层 Job）、`visibilityNote`（外层嵌套 Job 限制经 NULL 句柄不可见） |
| `interventions` | `executionSpeedThrottleDisable` 开关记录（见 1.3） |
| `child` | 子进程起止快照（优先级、亲和性、QoS/节流、内存、时间、周期计数、会话）、`cycles`（`kind="cycleCounterProxy"`，明确非有效频率）、`cycleSamples` 逐步周期/CPU/working-set 序列、`memory` 起止 |
| `power` | 起止 `GetSystemPowerStatus`（交流/电池）、`processorPower` 起止快照（`CallNtPowerInformation(11)` 每逻辑处理器 CurrentMhz/MaxMhz/MhzLimit/MaxIdleState/CurrentIdleState 及汇总）、`temperature`/`packagePower` 可用性（本模块不调用任何未公开的厂商/内核接口，固定标记不可用并给出原因）、`frequencyLimitProxy`（`MhzLimit/MaxMhz` 频率上限代理） |
| `effectiveFrequency` | 只读 PDH 系统级诊断（英文计数 `\Processor Information(_Total)\% Processor Performance` 与 `\Processor Information(_Total)\Processor Frequency`），见下 |
| `backgroundLoad` | 与 `launch.json` 相同的 6 列采样行、busy/own/残差中位数与最大值、#355 同口径 10 样本滑动均值最大值及是否达到 40 个百分点、起止系统时间差、起止进程/线程总数、`acLostObserved` |
| `systemMemory` | `GlobalMemoryStatusEx` 起止（总/可用物理内存、页文件、虚拟内存、负载百分比） |
| `result` | 最终状态、错误、退出码、外层墙钟、`cpuMs`、`launchJsonWritten`、`budgetExceeded`、`acLostDetected` |

#### 进程链匿名化

- PID 一律替换为按链顺序生成的令牌 `p0`（子进程）、`p1`（启动器）、`p2…`（祖先）；`parentToken` 指向父进程令牌，末项为 `null`；`chainTermination` 说明终止原因（根、表中缺失、截断等）。
- 可执行文件名仅映射为允许类别之一：`python`、`node`、`dsh`、`orca`、`antigravity`、`shell`、`terminal`、`explorer`、`editor`、`browser`、`webview`、`system`、`other`；其他名称归 `other`。
- 不写 PID、父 PID、原始可执行名、路径、命令行、用户名、窗口标题；不写 `env` 路径；`CLEARROLL_*` 仅记录合法短 ORT 开关值，含路径分隔符或过长的值记为 `<redacted>`。
- 每个条目记录类别、相对观察时刻的进程年龄、线程数、会话 ID、优先级类、亲和性掩码、QoS/节流状态、`inAnyJob`（祖先仅能查询是否在任意 Job，限额需 Job 句柄，故标记未知/不可查）；子进程与启动器额外记录是否在内层 Job。

#### 亲和性、优先级与 QoS

- 亲和性来自 `GetProcessAffinityMask`，记录进程/系统掩码与位数；该 API 只覆盖处理器组 0，多处理器组时需注意范围，已在字段 `scope` 标注。
- 优先级来自 `GetPriorityClass`，记录数值、十六进制和名称，未知值 `recognized=false`。自测由假子进程独立调用 `GetPriorityClass` 自读，与外部采样值/十六进制/名称映射（含 `recognized`）相符才通过，不假设 runner 的优先级为 `normal`。
- QoS/节流来自 `GetProcessInformation(ProcessPowerThrottling=4)`：记录 `version`、`controlMask`、`stateMask`、各控制位/状态位解释和 `executionSpeed`（`systemManaged` / `enabled` / `disabled`）。这是读操作，默认不写。

#### 有效频率计数或代理

- **PDH 实际有效频率诊断（只读）**：用系统 `pdh.dll` 的英文计数接口 `PdhAddEnglishCounterW` 打开 `\Processor Information(_Total)\% Processor Performance` 与 `\Processor Information(_Total)\Processor Frequency`，以 `PDH_FMT_DOUBLE | PDH_FMT_NOCAP100` 读取（百分比可超过 100，保留 turbo 值）。启动时建立基线，每次 0.5 秒采样及结束时各收集一次，写入顶层 `effectiveFrequency`：`available`、`kind="systemPdhProcessorPerformance"`、`source`、`counterNames`、`counterAvailability`（含各计数与查询错误）、`start`/`end` 读数（`percentPerformance`、`processorFrequencyMhz`、`effectiveMhz`、PDH 状态十六进制）、`samples.columns=["ms","percentPerformance","processorFrequencyMhz","effectiveMhz","performanceStatus","processorFrequencyStatus"]`、`summary`（有效读数的 count/median/min/max）与 `note`。`effectiveMhz` 仅在两计数均有效时按 `processorFrequencyMhz × percentPerformance / 100` 派生；`% Processor Performance` 是 OS 性能计数器估计（相对标称），不是硬件时钟/温度/功耗测量。PDH 打开/加计数/收集失败或首采样尚未有效时，`available=false`、值为 `null` 并给出 PDH 状态或原因，不以 0 代替；不写任何 PDH/系统设置、不引入新依赖或网络。
- **周期计数代理（不是有效频率）**：`QueryProcessCycleTime` 在子进程启动、每个 0.5 秒采样（同一 `dt>0` 条件）及结束读取；`cycleSamples.columns = ["ms","cycleDelta","cpuDeltaMs","cyclesPerCpuSecond","peakWorkingSetBytes"]`，`child.cycles` 带 `kind="cycleCounterProxy"`、`isEffectiveFrequency=false`，给出总计与 `cyclesPerCpuSecond` / `cyclesPerWallSecond`。`cyclesPerCpuSecond` 只表示该进程周期计数增量除以进程 CPU 时间的机器本地代理，不是 OS 核心频率读数、不是有效频率、也未经本模块标定，不能当作线程数或直接因果量。按分母契约：CPU 时间增量或周期增量不可用、为负或分母为零（Windows 进程记账粒度可能使 `cpuDeltaMs=0.0`）时 `cyclesPerCpuSecond=null`；分母为正且周期增量有效时由实测 `delta` 与 CPU 时间增量复算整数速率，不设“必须为正”或时延门槛。单次采样行同理（分数以 3 位小数的 `cpuDeltaMs` 存储，行速率按该值的舍入区间核对）。计数不可用时 `available=false` 并记录错误。
- **OS 频率快照**：`CallNtPowerInformation(11)` 起止每处理器 `CurrentMhz`、`MaxMhz`、`MhzLimit`、空闲状态及汇总；`MhzLimit/MaxMhz` 仅作功耗/热限频代理，不是温度或功耗读数。
- 温度与封装功耗未采样：用户态无文档化、免特权的通用 Windows CPU 温度/封装功耗接口；字段明确 `available=false`、`value=null` 和原因，不根据 `MhzLimit` 推断温度或功耗。
- 后台负载规则直接复用 #355 的 10 个约半秒样本 `busyPercent - ownPercent` 均值的 40 个百分点筛查（`competingLoadRule.exceeded`）；样本不足 10 个时为 `null` 并标原因。该规则只是干扰筛查，不能排除短时争用；调用方仍按其判据决定是否作废/重开。

#### Job LimitFlags 与独立 CPU rate 查询

- `LimitFlags` 名称严格按本机 g++ `winnt.h` 映射（不再把 CPU 控制位误标为 CPU cap）：`0x8000 JOB_MEMORY_LOW`、`0x10000 JOB_READ_BYTES`、`0x20000 JOB_WRITE_BYTES`、`0x40000 CPU_RATE_CONTROL`（头文件别名 `RATE_CONTROL`）、`0x80000 IO_RATE_CONTROL`、`0x100000 NET_RATE_CONTROL`。已知位外不丢弃：`unknownLimitFlags`/`unknownLimitFlagsHex` 保存原始未知位，`limitFlagNames` 追加 `UNKNOWN_0x…`。
- **禁止从 `LimitFlags` 推断 CPU cap**：`limits.note` 明确说明 `LimitFlags` 只列类别；CPU 配额/硬上限/权重只能由独立信息类 `JobObjectCpuRateControlInformation (15)` 查询，结果放在 `limits` 同级的 `cpuRateControl`，`limits` 内不出现任何 cap/rate 数值字段。
- `cpuRateControl` 字段：`available`、`queriedWith`、`controlFlags/controlFlagsHex/controlFlagNames`（`ENABLE`、`WEIGHT_BASED`、`HARD_CAP`、`NOTIFY`、`MIN_MAX_RATE`，头文件 `VALID_FLAGS=0x1f`）、`unknownControlFlags`/`unknownControlFlagsHex`、`enabled`、`weightBased`、`hardCap`、`notify`、`minMaxRate`、`mode`（`disabled`/`rate`/`weight`/`min_max_rate`）、`rawUnionValue`、`cpuRateRaw`、`cpuRatePercent`（`CpuRate/100`，5000=50%）、`weight`（Windows 文档 1..9）、`minRatePercent`/`maxRatePercent`（整数百分比 0..100）、`units`、`error`、`note`。查询被拒绝/不支持时 `available=false` 并记录 WinError，未知控制位保留在 `unknownControlFlagsHex` 与 `UNKNOWN_0x…` 名称中。
- 继承 Job 通过 `QueryInformationJobObject(NULL, …)` 读取调用进程关联的 Job（嵌套时最内层）；`jobs.visibilityNote` 与 `inherited.scopeNote` 明确外层嵌套 Job 的限额和 CPU rate 限制经 NULL 句柄不可见，不推断也不假装可查。本模块只查询 class 15，从不调用 `SetInformationJobObject(15)`；合成反例由自测用独立的未分配 Job 设置 50% 硬上限/权重 5/min-max 20..80% 验证，且 `LimitFlags` 保持 0、`limits` 不出现 cap 字段。

### 1.3 可逆的 ExecutionSpeed 节流开关

- 默认 `--disable-execution-speed` 未传入：只读取子进程 QoS 写入 `env.json`，**不调用** `SetProcessInformation`；`applied=false`、`refused=false`、`reason="not_requested"`、`applyCall=null`、`restore=null`。
- 传入后，仅对 `Popen` 子进程句柄操作（不碰启动器、祖先或系统）：
  1. 先确认子进程在启动器内层 `KILL_ON_JOB_CLOSE` Job 中（`childMembership.inInnerJob === true`），并读取保存子进程原始 `version/controlMask/stateMask`；
  2. 若前置状态读不到或 Job 成员未确认，则拒绝并记录 `refused=true` 与具体 `reason`，不写入；
  3. 调用 `SetProcessInformation(child, ProcessPowerThrottling, {Version:1, ControlMask:1, StateMask:0})` 显式关闭 `PROCESS_POWER_THROTTLING_EXECUTION_SPEED`；若 OS 拒绝，记录 `applyCall.ok=false`、错误码与 `reason`；
  4. 成功则读回验证；读回不符时 `verified=false` 并记录 `verificationWarning`；
  5. 在 `finally` 用保存的原始状态恢复，再读回比较 `matchesBefore`；`reversible` 仅在恢复调用成功且读回与原始状态一致时为 `true`。恢复失败会如实记录，不静默通过。
- **生效时点与退出差异**（记录在 `intervention.semantics` 与 `restore`）：
  - 开关在 `Popen` 之后才对该子进程句柄调用 `SetProcessInformation`，spawn 之前不受影响；`semantics.appliesAfterPopen=true`、`preSpawnNotAffected=true`，`appliedAtMs` 为相对启动计时的生效时刻，`childAliveAtApply` 记录调用时子进程是否仍存活，不能把整个进程生命周期都当作已关闭节流。
  - 该状态是每进程设置，**子进程退出时由 OS 清除**；`semantics.clearedOnProcessExit=true`。
  - 若 `finally` 时子进程已自然退出：`restore.restoreMode="post_exit"`、`childAliveAtRestore=false`；先读 `stateBeforeRestore` 观察退出后已清除的状态（通常 `controlMask=0,stateMask=0`，`exitClearedStateObserved=true`），仍调用一次恢复并读回 `stateAfter`/`matchesBefore`。
  - 若子进程仍存活（预算/异常路径在 kill 前）：`restore.restoreMode="live"`、`childAliveAtRestore=true`；`stateBeforeRestore` 仍为关闭节流状态（`controlMask=1,stateMask=0`），恢复调用真实把活体进程写回原始状态并读回验证。
  - 两种路径都不写用户配置或系统策略。

## 2. `cpu_control.py`：有界非 ORT 持续 CPU 对照

```powershell
python -B scripts/inference-study/isnet/decay/diagnostics/cpu_control.py `
  --out <fresh-dir> --seconds <0.1..240> --workers <1..logical-cpus>
```

- 主入口：`--out` 路径及其父目录必须合法、`--out` 必须不存在（含符号链接/悬空链接，`lexists` 检查）；`--seconds` 必须有限且在 `[0.1, 240]`；`--workers` 在 `[1, min(256, 逻辑处理器数)]`。参数校验失败直接退出，不创建输出目录。父进程在 spawn 前还检查每个 `worker-N.log/json` 均不存在且索引在界内，日志用独占创建。
- 直接 `--worker` 子入口同样严格校验：`--index` 必须在 `[0, min(256, 逻辑处理器数)-1]`、`--seconds` 有限且在 `[0.1, 240]`、`--result` 必须是非空文件名路径、父目录已存在且目标不存在（`lexists` 检查，拒绝既存哨兵/目录/链接），并以 `open("x")` 独占创建结果文件后才创建 Job/执行 CPU 工作；校验失败在开销前退出码 2，不改写已存在文件。错误信息不输出绝对路径。
- 启动器创建自己的不可继承、`KILL_ON_JOB_CLOSE` Job 并加入（嵌套于任何继承 Job，不设 breakaway），启动 `--workers` 个纯 Python 工作进程（xorshift64 紧循环，无 sleep/wait/系统调用）；每个工作进程也为自己创建嵌套 `KILL_ON_JOB_CLOSE` Job，启动器再核验每个工作进程位于启动器内层 Job。
- 每个工作进程在自己的 `--seconds` 截止时间自行停止；启动器另设硬墙钟上限 `seconds + grace`（`grace = max(5, min(30, 0.1×seconds))` 秒），超限由启动器终止；同时执行 6 GiB 工作集、2 MiB 日志、交流电丢失（`AC lost`）上限。全部进程随启动器 Job 关闭回收。
- 输出目录包含 `cpu_control.json`（`schema="clearroll-isnet-decay-cpu-control/1"`）、`worker-N.json`、`worker-N.log`。报告包含：
  - `params`（含 `bucketIntervalMs=1000`）/`bounds`/`lifecycle`；起止 `jobs`（建内层 Job 前的继承 Job 与限额/账目/class 15 CPU rate、内层 Job 起止限额/账目/CPU rate、`visibilityNote`）；
  - `workers[]`：索引令牌 `w0…`、退出码、启动/结束相对毫秒、是否在内层 Job、是否被启动器终止、自测结果（`elapsedMs`、`iterations`、进程 user/kernel/CPU 时间、`iterationsPerSecond`、`iterationsPerCpuSecond`、`cyclesDelta`、`cyclesPerCpuSecond`、`maxLoopCheckGapMs` 及发生时刻、是否在自己 Job 中）；
  - 每个 worker 的 **约 1 秒分桶**：`bucketIntervalMs=1000`、`bucketColumns=["bucket","targetMs","elapsedMs","processCpuMs","iterations","deltaElapsedMs","deltaCpuMs","deltaIterations","iterationsPerCpuSecond","partial"]`、`bucketCount`、`buckets`。每行在时钟越过 `targetMs = bucket×1000` 后按**实际**累计时间、进程 CPU 时间（user+kernel）、累计完成迭代数记录；发生调度停顿时可跳过某些 bucket 索引但实际值保留；末尾额外写一行最终部分桶（`partial=true`，`elapsedMs < targetMs`）给出结束累计值。行数有界（`seconds≤240` 时约 ≤241 行，硬上限 1024），累计/增量/吞吐可直接复算前后速度是否出现约 3 秒衰减。桶速率同样按分母验证：`deltaCpuMs≤0` 时为 `null`，为正时由 `deltaIterations` 与 `deltaCpuMs` 复算。
  - `cycleProxy`（周期计数代理汇总，`kind="cycleCounterProxy"`、`isEffectiveFrequency=false`，明确不是有效频率）与 `effectiveFrequency`（只读 PDH 系统级 `% Processor Performance` 诊断，字段语义同 1.2）；
  - `power`（AC/电池、处理器频率快照/`MhzLimit` 代理、温度/功耗不可用标注）、`systemMemory` 起止、`backgroundLoad`（与 `observe.py` 相同的 6 列采样 `[ms, busyPercent, ownPercent, sumPeakWorkingSetBytes, avgCurrentMhz, acLineStatus]` 及 #355 残差筛查；`ownPercent` 仅累计工作进程 CPU，不含启动器采样开销，已在字段说明）、`result`。
- 非 ORT：仅使用 Python 标准库，不加载 ONNX Runtime/ISNet；不使用 GPU、网络或用户数据。它只提供持续负载对照，不能据此声称目标收益或因果。
- 该对照是纯 Python 整数紧循环，单工作进程的每核计算吞吐与 ORT/ISNet 算子不同；它用于在相同启动环境/Job 下提供有界、可控的持续 CPU 负载，不能替代 ISNet 计算语义或作吞吐等价换算。

## 3. 轻量自测

```powershell
python -B scripts/inference-study/isnet/decay/diagnostics/selftest.py --work <fresh-external-dir>
```

`--work` 必须是仓库外且不存在的目录（脚本拒绝仓库内路径与已存在目录）。自测在自身进程中建立带 `ActiveProcessLimit=16` 标记的 `KILL_ON_JOB_CLOSE` Job，验证 `observe.py` 与 `cpu_control.py` 在嵌套 Job 下能于建内层 Job 前读到继承 Job 限额。所有日志、假探针、输出都在 `--work` 下，不写仓库、不编译、不加载真实权重/DLL；假探针只 sleep 1.1 秒或立即退出；CPU 对照只跑 1.15 s×1（用于验证 1 秒分桶跨越）与 0.1 s×min(2, 逻辑CPU) 的极短合成负载。运行结束写 `--work/selftest-summary.json`。

覆盖：

- T01 静态契约：仅标准库导入、无禁止依赖、无 breakaway 标志、开关与输出名存在、class 15 查询与 PDH 英文计数存在、两个工具的高位 LimitFlags 映射与未知位保留（含 0x80000=IO_RATE_CONTROL）；
- T02 默认 `observe.py`：环境隔离/清除、`launch.json` 六列行与字段、`env.json` 各区块、建内层 Job 前继承 Job 限额标记、子进程 Job 成员、匿名化（无路径/用户名/可执行名/原始 PID 字段）、优先级由假子进程独立 `GetPriorityClass` 自读并与外部采样 value/hex/name/recognized 映射一致（不假设 `normal`）、周期代理按分母/实测快照/周期增量验证（零分母必须 `null`，正分母按实测复算；不要求速率为正或特定时延）、单次采样行速率契约、PDH `effectiveFrequency` 结构/可用性/未知标注（不设正数或时延门槛，CI 无计数时要求明确 `available=false`+原因）、独立 class 15 CPU rate（继承/内层 Job 均查询且为 disabled）、AC/内存/后台负载（无电池时仍校验 AC 原始值或明确不可用原因）、频率代理不可用时校验错误标注、温度/功耗未知标注、默认不写 QoS 且子进程自读 QoS 不变；
- T03 臂映射与边界：`A24=24`、`B=12`、`A` 保留继承线程与 `basic`、清除变量与替身目录、快速退出子进程、7 参数拒绝；
- T04 非法 `CLEARROLL_ORT_OPT_LEVEL` 在启动前拒绝且不写 `launch.json`（`effectiveFrequency` 明确标未知+原因）；probe 非零退出写 `launch.json`/`env.json` 并记录；
- T05 缩短预算测试（仅在隔离 helper 中把模块级 `BUDGET_MS` 设为 1200 ms，不改生产默认）且传入 `--disable-execution-speed`：超限抛 `process budget exceeded`、写 `launch.json`/`env.json`、子进程确实被终止且未完成，并验证**活体恢复**路径（`restoreMode=live`、`stateBeforeRestore` 仍为 `controlMask=1,stateMask=0`、恢复后匹配原始状态），或如实记录 OS 拒绝；
- T06 与 `launch.py` 直接对照：`launch.json` 字段顺序/类型/六列采样行、环境变量结果、快速退出边界；
- T07 开关：本机实际关闭-读回-恢复可逆闭环与子进程自读 `controlMask=1,stateMask=0`；自然退出路径验证 `restoreMode=post_exit`、退出后状态已清除（`stateBeforeRestore=0/0`、`exitClearedStateObserved=true`）、`matchesBefore=true`；并验证默认不写、Job 成员未确认拒绝、前置状态不可读拒绝、OS 拒绝写入、无效句柄写入失败均被记录；
- T08 `cpu_control.py`：1.15 s 单工作进程完成、约 1 秒分桶（不依赖 runner 性能的累计/增量/分母契约校验，含完整桶与可能的部分桶）、短时多工作进程完成（工作数取 `min(2, 逻辑CPU)`，适配不同 CPU 数）、Job 成员与自包含、有界时长/参数与父目录校验、已存在目录拒绝、报告区块（`cycleProxy` 按分母/实测复算、PDH `effectiveFrequency` 不设正数或时延门槛、class 15 CPU rate）；直接 `--worker` 负例（超 240 s、NaN、越界索引、既存哨兵不改写、目录目标、缺失父目录）全部在工作前拒绝且未创建/改写目标（不设耗时阈值）；
- T09 合成反例：独立未分配 Job 上 fresh=disabled，class 15 分别设置 50% 硬上限、权重 5、min-max 20..80% 后两个工具均正确读回，`LimitFlags` 保持 0 且 `limits` 无 cap 推断字段；无效句柄查询标记 `available=false`+错误；
- T10 确定性正反变异：不依赖运行时延/性能，纯构造零分母与正分母夹具，验证合法零分母（`cyclesPerCpuSecond=null`）与合法正分母（按实测 `delta`/原始 CPU 时间增量复算）通过；变异零分母填速率、正分母置空/偏移/翻倍、`cpuDeltaMs` 与原始快照不符、`delta` 与起止不符、负分母/负增量、采样行与 CPU 对照汇总/分桶的同类错误均被拒绝；优先级部分验证 `normal`/非 `normal`（`below_normal`、`high`）及未知值正例通过，假子进程自读失败、内外数值/十六进制不一致、名称或 `recognized` 与映射不符、缺失值等负例均被拒绝；
- T11 仓库干净（诊断目录无多余文件/`__pycache__`、README 不含本地任务分配或证据根路径）与自测进程 QoS 不变。

## 4. 限制与复核要点

- 本模块未在自测中运行真实 ISNet/ORT 探针，也没有编译；所有自测均为合成假探针与极短 CPU 对照。真实 12 次调用批次、间隔构建、全量输出核验、停批/复算和公共回放由外层批次按授权时段执行。
- `QueryProcessCycleTime` 的周期计数在不同微架构/Windows 版本上可能对应 invariant TSC 或核心周期；仅作同一机器内相对变化的代理，不能当作实际频率、有效频率或线程数；真实有效频率诊断独立放在 PDH `effectiveFrequency`。
- PDH 英文计数依赖 Windows `Processor Information` 计数集与 `pdh.dll`；缺失/被策略限制/尚未两次收集时明确 `available=false` 与 PDH 状态，不当作 0。`% Processor Performance` 是 OS 估计值（NOCAP100 可 >100%）而非硬件测量；每次 0.5 秒采样仅增加一次 PDH 收集，开销低，但仍是观测而非干预。
- `GetProcessAffinityMask` 仅覆盖处理器组 0；`GetProcessInformation` 在旧系统可能不可用，会以 `available=false` 标注。
- 继承 Job 通过 `QueryInformationJobObject(NULL, …)` 读取调用进程关联的 Job（嵌套时即最内层继承 Job）；Windows 不提供无需 Job 句柄枚举全部外层嵌套 Job 的接口，外层限额需由持有外层 Job 句柄的调用方另行核对。
- 祖先进程以 `PROCESS_QUERY_LIMITED_INFORMATION` 只读打开；受保护进程可能读取失败，仍保留匿名条目并标注 `errors`/`complete=false`。
- 进程链令牌是每次运行内的顺序别名，不能跨运行比较同一 PID；不记录原始进程名/路径是为了脱敏，若需区分启动环境只使用类别与结构。
- `observe.py` 在 spawn 后先做一轮只读快照/成员核验/可选开关，再进入与 `launch.py` 相同的采样循环；这段初始化会带来约数毫秒到十几毫秒的外层墙钟开销，首次采样相对 spawn 的时刻也相应略晚，`lifecycle` 与 `appliedAtMs` 可核对。`launch.json` 的口径未改。
- `env.json` 写入失败会让启动器以非零退出（与 `launch.json` 写入失败同属写盘失败），此时 `launch.json` 已先落盘。
- 温度/封装功耗未采样，只标不可用与原因；`MhzLimit` 只是 OS 报告的频率上限代理；不能用本模块结果预设启动环境或持续负载的因果或收益。
- `cpu_control.py` 的 `--worker` 结果文件在开工前独占创建；若工作进程被硬超时杀死，文件可能存在但为空/不完整，父报告会记录 `resultError`/`killedByLauncher` 并以非零结束，不会把不完整结果当作成功。
- 本模块不接触私人照片，不上传路径/模型/原始日志，不写仓内缓存。
