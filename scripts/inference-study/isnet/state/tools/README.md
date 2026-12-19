# CR-65F-CPU-STATE-80D7 工具

本目录仅含开发者侧只读工具，Python 3.12+ 标准库，无第三方依赖；不加载 ORT/ISNet，不产生设备负载，不写配置，不改动 `state/oracle/`。所有采集值均为 Windows 系统计数/系统代理（PDH、CPU Set 拓扑、注册表电源方案），不是硬件直读。

| 文件 | 作用 |
| --- | --- |
| `group.py` | 纯跨平台 `classify(samples)`：冻结三分组 `normal` / `abnormal` / `uncertain` |
| `meter.py` | Windows 只读 `Meter`：单 PDH query 采集各逻辑核、热区、封装功耗代理与电源方案类别 |
| `test_group.py` | 离线缺失、短窗、孤点、恢复、非单调与边界用例 |
| `test_meter.py` | 纯函数/分组/缺失/匿名化用例 + 本机轻量只读实测 |

## 1. `group.py`

```python
from group import classify  # 也可将 state 加入 sys.path 后 from tools.group import classify
state = classify([[500, 180.0], [1000, 195.0], ...])  # normal / abnormal / uncertain
```

- 输入为 Python `list`，仅包含负载窗口内样本（约 500 ms 间隔），每项为 `[rel_ms, pdh_pct_or_none]`；`rel_ms` 为有限非负 `int`/`float`（拒绝 `bool`）且严格递增；`pdh_pct_or_none` 为 `None` 或有限非负 `int`/`float`（拒绝 `bool`、`NaN`、`inf`、负数）。`None` 始终按缺失处理，不当作 `0`。不修改调用方输入。
- 判定顺序：
  1. 非列表/空、行结构错误、时间戳非法/相等/倒退、读数损坏 → `uncertain`。
  2. 有效样本 `M < 5`、有效首尾跨度 `< 2000 ms`、`4*M < 3*N`、连续 `None >= 3`、相邻有效样本间隔 `> 2000 ms` → `uncertain`。
  3. 对有效序列做 3 点中位数去毛刺（首尾各取相邻 3 点），仅滤除单点孤立尖峰/跌落。
  4. `normal`：去毛刺后全部 `>= 100.0`，且原始 `< 100.0` 的点满足 `5*count <= M`。
  5. `abnormal`：去毛刺后末端连续 `<= 85.0` 后缀长 `>= 4` 且跨度 `>= 1500 ms`，此前去毛刺值全部 `> 85.0`，且该后缀内原始 `> 85.0` 点满足 `5*count <= L`。
  6. 其余（灰区 `(85, 100)`、恢复、震荡、不足尾部）→ `uncertain`。

## 2. `meter.py`

```python
from meter import Meter

with Meter() as meter:
    sample = meter.sample()  # JSON 兼容 dict；主控每约 500 ms 调用一次
```

- 构造时打开**一个** PDH query（复用 `decay/diagnostics/observe.py` 的 DLL 绑定、`PDH_FMT_COUNTERVALUE` 与状态常量），并做一次预热采集；每个 `sample()` 执行一次 `PdhCollectQueryData`，再用 `PdhGetFormattedCounterArrayW` 读取 8 个通配计数器。`close()`/退出上下文关闭 query；关闭后 `sample()` 返回全空结构（`error="meter closed"`）。
- 距上次采集不足 `0.05 s`（`MIN_COLLECT_INTERVAL_S`）时跳过本次 PDH 采集，各计数区 `available=false`、值为 `null`、错误为 `sample interval below 0.05 s`，避免构造后立即采样产生伪速率；`powerScheme` 仍可读取。按约 500 ms 循环调用时仅可能影响紧接构造后的首样本。
- 同一 PDH query 的计数器（英文计数名）：
  - `\Processor Information(*)\% Processor Time`
  - `\Processor Information(*)\Actual Frequency`
  - `\Processor Information(*)\Performance Limit Flags`
  - `\Processor Information(*)\% Performance Limit`
  - `\Thermal Zone Information(*)\High Precision Temperature`
  - `\Thermal Zone Information(*)\Throttle Reasons`
  - `\Thermal Zone Information(*)\% Passive Limit`
  - `\Energy Meter(*)\Power`（仅取实例名不区分大小写等于 `RAPL_Package0_PKG` 的一项）
- 逻辑核按 `GetSystemCpuSetInformation` 返回的 `EfficiencyClass` 分组（构造时读取一次；键为十进制字符串如 `"0"`、`"1"`，拓扑不可用时归入 `"unknown"` 且 `efficiencyClass=null`）。`EfficiencyClass` 是 Windows API 原始值，本工具不将其解释为 P 核/E 核。
- 未包含计时、AC、总 PDH、背景负载、安全/入口字段（由主控负责）。不输出主机名、路径、ACPI 热区名、PDH 实例名（能源目标除外）、原始注册表值或电源方案 GUID。

### 2.1 `sample()` 顶层结构

```json
{
  "schema": "clearroll-isnet-cpu-state-meter/1",
  "processor": {
    "available": true,
    "efficiencyClassSource": "GetSystemCpuSetInformation",
    "classes": {
      "0": {
        "efficiencyClass": 0,
        "logicalProcessorCount": 1,
        "summary": {
          "percentProcessorTime": {"mean": 12.5, "min": 12.5, "max": 12.5},
          "actualFrequencyMhz": {"mean": 3200.0, "min": 3200.0, "max": 3200.0},
          "percentPerformanceLimit": {"mean": 100.0, "min": 100.0, "max": 100.0}
        },
        "cores": [
          {
            "logicalProcessor": 0,
            "percentProcessorTime": 12.5,
            "actualFrequencyMhz": 3200.0,
            "performanceLimitFlags": 0,
            "percentPerformanceLimit": 100.0
          }
        ]
      }
    },
    "errors": {
      "efficiencyClass": null,
      "percentProcessorTime": null,
      "actualFrequencyMhz": null,
      "performanceLimitFlags": null,
      "percentPerformanceLimit": null
    }
  },
  "thermal": {
    "available": true,
    "zones": [
      {
        "zone": "z0",
        "highPrecisionTemperatureRaw": 3432.0,
        "temperatureCelsius": 70.05,
        "throttleReasons": 0,
        "percentPassiveLimit": 100.0
      }
    ],
    "errors": {
      "zones": null,
      "highPrecisionTemperatureRaw": null,
      "throttleReasons": null,
      "percentPassiveLimit": null
    }
  },
  "energy": {
    "available": true,
    "powerMilliwatts": 23509.39,
    "error": null
  },
  "powerScheme": {
    "available": true,
    "category": "balanced",
    "changed": false,
    "changesSinceStart": 0,
    "error": null
  }
}
```

示例数值为格式示意，非某次实测。

### 2.2 字段说明

| 区块 | 键 | 含义 |
| --- | --- | --- |
| 顶层 | `schema` | 固定 `clearroll-isnet-cpu-state-meter/1` |
| `processor` | `available` | 本次 `PdhCollectQueryData` 成功且至少一个处理器计数数组成功读取 |
| | `efficiencyClassSource` | 拓扑读取成功时为 `"GetSystemCpuSetInformation"`，否则 `null` |
| | `classes` | 对象，键为 `EfficiencyClass` 十进制字符串或 `"unknown"`；无拓扑且无实例时为空对象 |
| | `classes.<k>.efficiencyClass` | 原始整数类别，未知为 `null` |
| | `classes.<k>.logicalProcessorCount` | 该组逻辑核数 |
| | `classes.<k>.cores[]` | `logicalProcessor` 为按 `(group,逻辑索引)` 排序后的 0 起始序号；其余四项为各逻辑核读数（四舍五入 3 位小数；`performanceLimitFlags` 为整数位掩码） |
| | `classes.<k>.summary` | 对非空读数求 `mean`/`min`/`max`；全为空时三项均为 `null`；不对 `performanceLimitFlags` 汇总 |
| | `errors` | 每个指标为 `null` 或错误字符串；`efficiencyClass` 记录拓扑读取错误。单项计数失败或单项实例无效时该值 `null`，不影响其他字段 |
| `thermal` | `available` | 收集成功且至少一个热区计数数组成功读取 |
| | `zones[]` | 每次采样按当前通配实例动态枚举；`zone` 为 `z0`,`z1`,…（首次见到时按原始名排序分配，保持稳定），从不输出原始 ACPI 名 |
| | `zones[].highPrecisionTemperatureRaw` | PDH `High Precision Temperature` 原始值（单位 0.1 K） |
| | `zones[].temperatureCelsius` | 由原始值换算 `raw/10 - 273.15`，保留 2 位小数；原始缺失则 `null` |
| | `zones[].throttleReasons` | `Throttle Reasons` 原始整数位掩码（不解释位含义）；缺失 `null` |
| | `zones[].percentPassiveLimit` | `% Passive Limit` 百分数；缺失 `null` |
| | `errors` | 键 `zones` 及三个指标；某指标数组读取失败时对应值为 `null` 并在 `errors` 记录错误。全部热区计数失败时沿用已见过的 `zone` 标签输出空值，`errors.zones` 给出原因 |
| `energy` | `available` | 收集成功且目标实例有有效读数 |
| | `powerMilliwatts` | `RAPL_Package0_PKG` 的 PDH `Power` 读数，单位毫瓦（四舍五入 3 位小数）；缺失或实例无效为 `null` |
| | `error` | 正常为 `null`；缺失实例/值无效/采集失败时为原因字符串 |
| `powerScheme` | `available` | 成功读取并识别活动电源方案 |
| | `category` | `"balanced"`、`"high_performance"`、`"power_saver"`、`"ultimate_performance"`、`"custom"`（其它合法 GUID）或 `null` |
| | `changed` | 相对上一次成功读取的活动方案是否变化；首次读取或读取失败为 `null`（首次成功为 `false`） |
| | `changesSinceStart` | 本 `Meter` 生命周期内观察到的变化次数（整数） |
| | `error` | 正常为 `null`；读取/识别失败为原因字符串（不含 GUID 或路径） |

- `available=false` 时相应区块的数值字段为 `null`，错误字段非空；动态缺失/无效值一律为 `null`，从不用 `0` 冒充。PDH 单实例 `CStatus` 非有效/新数据时该实例值为 `null`（例如被停泊逻辑核的 `% Processor Time` 可能间歇为 `null`）。
- `powerScheme` 仅输出类别与变化：内部读取注册表当前方案 GUID 仅用于查表和比较，不写入输出。
- 非 Windows 或无法加载 `observe.py` 绑定时构造不抛异常，`sample()` 返回同结构空值并在 `error`/`errors` 中标注原因。

## 3. 自测

```powershell
python -B -m unittest discover -s scripts/inference-study/isnet/state/tools -p "test_*.py" -v
```

- 离线用例覆盖 `classify` 的七类情形与精确边界，以及 `Meter` 的分组、缺失/无效值、热区动态枚举与匿名化、电源方案类别/变化和读取失败；首样本短间隔跳过与采集失败降级使用独立模拟时钟/假 PDH 确定性验证，并验证 `observe` 绑定或 PDH query 不可用时的真实构造安全降级。
- 实测仅做一次低开销只读 `Meter` 采样（无负载），按每个区块的 `available` 分别验证读回值或 `null`/错误缺失语义，不要求温区、RAPL、频率或电源方案等可选计数器一定可用；同时核对 JSON 可序列化、结构键、无路径/GUID 泄漏与关闭后行为，不做负载或硬件探针。
- 冻结预登记真值套件可通过环境变量 `CR65F_CLASSIFIER_SPEC=<group.py路径>:classify` 载入 `group.py` 复验。
