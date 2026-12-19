# B4 · 分开复核整表淘汰、坐标和呈现

只做合成配对换片复核时，直接运行 [P50 主指标](../../../../docs/imaging-next/R5-03.md)和 [P95 与最差顺序层](../../../../docs/imaging-next/B4-PAIRED-TAIL.md)。两者共用同一份计划和记录，无需以下宿主与构建步骤。

先完成 [B0 身份检查](../README.md)，从仓库根目录在一次性 PowerShell 进程运行。沿用已核准的 `$py`、`$b`、`$lock` 和构建外的 `$out`。三个实验串行，同机有其他任务时让出设备。输出只写入本地，保留所有批次，包括反例和中断。

## P50 批数合成校准

[校准工具](paired_calibration.py)、[回归测试](test_paired_calibration.py)和[说明](PAIRED-CALIBRATION.md)为 #317 补充离线合成批数校准。只使用固定种子、精确分数合成变化和标准的 `paired_latency.interval`，描述闭区间覆盖、按真值的错误支持或检出、退化次数及分母；不做自动放行或真实样本量声明。

## 宿主换片

```powershell
$t = 'engine/tools/imaging_next/timing'
$r = Join-Path $out 'round2'
New-Item -ItemType Directory -Path $r -ErrorAction Stop | Out-Null
foreach ($test in 'test_replay', 'test_churn', 'test_audit_frames') {
    & $py -B "$t/$test.py" -v
    if ($LASTEXITCODE) { throw $test }
}
foreach ($i in 1..3) {
    & $py -B "$t/churn.py" --build $b --manifest $lock --out "$r/host$i" --pairs 12 --api 1.2
    if ($LASTEXITCODE) { throw "换片第 $i 批失败" }
}
```

[宿主脚本](churn.py)复用 [A/A 启动和构建校验](replay.py)，每个宿主上限 300 秒。检查 `host1` 到 `host3` 下的 `report.json`，每批应有 130 次切换。只分析最后一步 B→A，路线和片种见报告。先按配对做差。预热、其余片种、重复取帧不混入目标时间。未命中次数偏离、缓存帧不同、配方或视图错误时停止。不要用两片反复切换的 A/A 代替淘汰测试。

## CPU 建表

沿用 B0 MinGW Release，关闭 LTO。下例用独立临时程序链接同一静态核心库。保存编译命令、产物摘要和本地构建清单。前后核对资源，避免使用另一工作树的库。

```powershell
$gate = 'engine/tools/imaging_next/freeze.py'
& $py -B $gate --build $b --check $lock
if ($LASTEXITCODE) { throw 'B0 身份不符' }
$eng = Join-Path $b 'engine'
g++.exe -O3 -DNDEBUG -std=gnu++20 '-msse4.2' -Iengine/include -Iengine/src -Iengine/src/core "$t/geometry.cpp" "$eng/libspektralab_core.a" -o "$r/geometry.exe"
if ($LASTEXITCODE) { throw '编译失败' }
Get-FileHash "$r/geometry.exe"
foreach ($i in 1..3) {
    & $py -B -c "import sys,subprocess; sys.exit(subprocess.run(sys.argv[1:],timeout=90).returncode)" "$r/geometry.exe" "$eng/resources" > "$r/map-$i.json"
    if ($LASTEXITCODE) { throw "建表第 $i 批失败" }
}
& $py -B $gate --build $b --check $lock
if ($LASTEXITCODE) { throw 'B0 身份变化' }
```

[探针](geometry.cpp)退出 0 表示七种输入、同白点共享、异白点与改阈值反例、原有缓存轨迹和每次整表复核通过。退出 2 表示验证失败。耗时没有自动放行线。以下脚本按轮次复核数量和顺序，再读出中位数、加速次数与最差差值。与原版比较用 O−P，隔离新采样器本身的影响用 F−P。

```powershell
$stats = @"
from collections import Counter
import json, statistics, sys
with open(sys.argv[1], encoding="utf-8-sig") as f:
    data = json.load(f)
rows = data["samples"]
assert data["checked_tables"] == 7 and data["coordinate_bytes"] == 589824
assert len(rows) == len({(x["stock"], x["run"]) for x in rows}) == 120
assert Counter(Counter((x["stock"], x["order"]) for x in rows).values()) == {4: 30}
for key in ("original_ms", "fresh_ms", "precomputed_ms"):
    print(key, statistics.median(x[key] for x in rows))
for key in ("original_ms", "fresh_ms"):
    delta = [x[key] - x["precomputed_ms"] for x in rows]
    print(key, statistics.median(delta), sum(d > 0 for d in delta), min(delta))
"@
foreach ($i in 1..3) {
    & $py -B -c $stats "$r/map-$i.json"
    if ($LASTEXITCODE) { throw '计时数据不完整' }
}
```

## 桌面报告

仅用已经获准的完整六场景 `perf-scenes` 本地报告。将 `$report` 指向单份报告。不要上传该文件。

```powershell
& $py -B "$t/audit_frames.py" $report
if ($LASTEXITCODE) { throw '帧数据不一致或场景不全' }
```

[复核器](audit_frames.py)核对场景顺序、画布提交、编辑次数、最低实时帧数、打开计数、重复编号、过时丢弃、分组与最近秩分位数。输出不含 trace ID 或输入路径。每个分组的键依次是档位、宽、高、像素格式和印相缓存状态。若客户端余量被截零，`clipped` 标记数量，该组不输出余量占优的比较次数。只复核已记录的数据，不恢复快照之间的历史。

[本轮结果及限制](../../../../docs/imaging-next/ROUND-02.md)另列两种缓存的区别和显卡环境。

### 请求到画布提交的计时边界

在仓库根目录运行以下命令。`$py` 指向 Python 3.11 或更高版本，`$report` 指向已授权的完整六场景报告。离线复核只用标准库，无需启动宿主或占用 GPU。

```powershell
$t = 'engine/tools/imaging_next/timing'
& $py -B "$t/test_trace_bounds.py" -v
if ($LASTEXITCODE) { throw '计时边界测试失败' }
& $py -B "$t/trace_bounds.py" $report
if ($LASTEXITCODE) { throw '帧或计时边界不一致' }
```

[计时复核器](trace_bounds.py)先执行原有帧审计。每个已呈现帧还须包含非负整数 `requestMs`。缺失、非法或无法容纳客户端时长的读数会使整份报告被拒绝。成功时向标准输出写入聚合 JSON，不输出路径、trace ID 或单帧记录。原 `total` 仍按桌面四段之和计算，每组新增以下字段。

| 字段 | 含义 |
| --- | --- |
| `outer_gap_ms` | 外层请求中未计入客户端 `ms` 的时长。客户端内部的等待不在此项 |
| `to_submit_ms` | 同帧调度、外层请求、收到图像到画布提交三段合计 |
| `positive_gap` | 计入毫秒取整后，仍能判定外层额外耗时大于零的帧数 |

两个时长字段各有 `lower` 和 `upper`，分别列出 `p50_ms`、`p95_ms` 和 `max_ms`。下界包含端点，上界不含。不要再加上 `engine_ms` 或 `transport_ms`。区间算法、首轮报告复算结果和无法分摊的环节见[第五轮记录](../../../../docs/imaging-next/ROUND-05.md)。
