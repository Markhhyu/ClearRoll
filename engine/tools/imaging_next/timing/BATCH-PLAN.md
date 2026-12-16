# R5-02 · 从试跑估算独立批次数

[复核记录](../../../../docs/imaging-next/R5-02.md) · [统计与性能判据](../../../../docs/imaging-next/VALIDATION.md) · [B4 计时工具](README.md)

[规划器](batch_plan.py)用单一场景的试跑方差估算后续需要的独立批次数。估算针对**各批配对时延差的均值**，目标是把双侧 95% 正态近似区间的半宽控制在 `h` 微秒以内。只用 Python 3 标准库，离线读写标准流。成功时固定输出 `planning_only`，不判定性能。

## 从仓库根目录复跑

下面是合成数据。每批先按 AB 和 BA 两种测量顺序分别算 B 减 A，再对两次差值取平均。顺序改变时，基线始终是 A。

```powershell
$plan = '{"scenario":"export_33MP","unit":"independent_batch","half_width_us":2,"batches":[
  {"id":"r1","ab":{"a_us":100,"b_us":102},"ba":{"a_us":101,"b_us":101}},
  {"id":"r2","ab":{"a_us":100,"b_us":103},"ba":{"a_us":102,"b_us":105}},
  {"id":"r3","ab":{"a_us":99,"b_us":104},"ba":{"a_us":100,"b_us":105}}
]}'
$plan | py -3 -B engine/tools/imaging_next/timing/batch_plan.py
if ($LASTEXITCODE) { throw 'batch_plan failed' }
```

三批差值为 1、3、5 µs，均值为 3 µs，样本方差为 4 µs²。取 `h = 2` µs，向上取整 `1.96² × 4 / 2² = 3.8416` 得到 **4 个全新批次**，试跑的 3 批另计。预期输出如下。

```json
{"status":"planning_only","scenario":"export_33MP","unit":"independent_batch","half_width_us":2,"pilot_batches":3,"mean_diff_us":3.0,"sample_variance_us2":4.0,"z":1.96,"planned_batches":4}
```

## 怎样组织一次试跑

1. 在试跑前固定场景、设备、构建、负载、预热、缓存状态、时延摘要算法、试跑批数 `m` 和目标半宽 `half_width_us`。A/A 可用同一构建估计噪声。不同工作流或设备分开规划。精度目标 `h` 与最小有意义收益 `δ` 分别登记。
2. 每批启用新进程，在同一受控会话内交错测完 AB 与 BA。每臂只填一次预定摘要，连续帧留在批内。两种顺序合计贡献一个观察值。只用完整、独立的批次，凭采集记录核对独立性，重命名帧或复用进程不能增加样本数。
3. 按示例提供一份 UTF-8 JSON，字段必须完全一致。`unit` 固定为 `independent_batch`。`scenario` 和批次 `id` 都须完整匹配 `[A-Za-z0-9_-]{1,64}`，区分大小写，批号不得重复。所有 `*_us` 只接受 1 到 1,000,000,000 之间的 JSON 整数，含端点。
4. 正式测量前固定新批次数和停止条件。不得随结果滚动改样本量。缺测、争用或硬失败按预登记规则记录和处理，不能删除异常批次后继续给出通过结论。

## 估算方法和限制

批次等权。`dᵢ = [(ab.b_us − ab.a_us) + (ba.b_us − ba.a_us)] / 2`，`s² = Σ(dᵢ − d̄)² / (m − 1)`。用 `s / √N` 估计均值标准误，解 `1.96 × s / √N ≤ h` 得 `N = max(2, ceil((49/25)² × s² / h²))`。用有理数精确上取整。输出的均值、方差可有浮点舍入，大批次数须用能保留整数精度的解析器读取。

假设批次独立同分布、试跑噪声能代表正式测量，且均值可用正态近似。至少 3 个试跑批次、计划至少 2 批是工具下限。小样本、长尾和方差估计误差都可能导致预算不足。这里没有做小样本校正或功效分析，不保证区间覆盖率。L2 的相对中位时延、P95、按批配对重采样和保护组仍须单独验证。

## 合成回归与拒收

```powershell
py -3 -B engine/tools/imaging_next/timing/test_batch_plan.py
if ($LASTEXITCODE) { throw 'batch_plan checks failed' }
```

无参数运行。多传参数、非法编码或 JSON、重复键、字段不符、帧列表、重复批号、缺臂、少于 3 批或零方差均整份拒收，退出码 2，标准输出为空，标准错误给出一行原因。把上面示例的三批改为相同差值即可复核零方差拒收。

```powershell
$bad = $plan | ConvertFrom-Json
foreach ($row in $bad.batches) {
    $row.ab.b_us = $row.ab.a_us + 1
    $row.ba.b_us = $row.ba.a_us + 1
}
$bad | ConvertTo-Json -Depth 5 | py -3 -B engine/tools/imaging_next/timing/batch_plan.py
if ($LASTEXITCODE -ne 2) { throw 'expected exit 2' }
```
