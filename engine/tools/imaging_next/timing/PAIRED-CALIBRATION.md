# 配对 P50 批数合成校准（B4-80d7 / #317）

[R5-03 主指标](../../../../docs/imaging-next/R5-03.md) · [统计判定与试行起点](../../../../docs/imaging-next/VALIDATION.md) · [B4 计时工具](README.md)

[校准工具](paired_calibration.py)为 #317 的 `paired_latency.py` 补离线合成批数校准。只用 Python 3.12+ 标准库、合成数据和本地 CPU。目标固定为下降 5%（`delta_bp=500`，即相对变化严格小于 `−5%` 才支持）。工具只输出描述性 JSON：不自动放行、不声称真实样本量充分、不改变 B4/B5/L2 或产品默认行为；低于 8 批直接拒绝，不作推断。

## 复跑

在仓库根目录执行。下面用 8 批、10 次试验的小预算示例，输出文件名带参数，避免覆盖同机其他运行。默认参数为 `8,12,16` 批 × 60 次试验，即 900 次试验区间调用，另有 5 次固定对照（每次固定 10,000 抽），共 905 次 `paired_latency.interval` 调用；实际耗时随主机负载变化。

```powershell
$t = 'engine/tools/imaging_next/timing'
$d = Join-Path $env:TEMP 'clearroll-b4-80d7/dsh'
New-Item -ItemType Directory -Force -Path $d | Out-Null
& py -3 -B "$t/test_paired_calibration.py" -v
if ($LASTEXITCODE) { throw '配对 P50 批数校准测试失败' }
& py -3 -B "$t/paired_calibration.py" --batches 8 --trials 10 > "$d/paired-calibration-b8-t10.json"
if ($LASTEXITCODE) { throw '配对 P50 批数校准运行失败' }
```

同一参数重复运行得到逐字节相同 JSON。**不得**按结果换种子、追加试验或挑样本量；种子与预算都固定为预登记值。

## 参数与拒绝规则

- `--batches`：默认 `8,12,16`；逗号分隔的偶数批数，范围 8–64，最多 4 个候选。重复、奇数、小于 8、大于 64、空项均拒绝。
- `--trials`：默认 `60`；每场景×批数格的试验次数，整数 1–200。运行前先校验 `5 × 候选批数个数 × --trials ≤ 1500`，超出即拒绝，不会先跑一部分。
- 固定种子为 `20261216`，不提供改种子选项；固定采用 `paired_latency.DRAWS`（当前 10,000），不另设抽样次数。目标固定 5%，不改阈值。
- 关闭选项缩写，重复选项直接拒绝（如 `--bat 8`、`--batches 6 --batches 8`、`--trials 9999 --trials 1` 都不运行）。任何非法参数、未知选项或位置参数均在运行前返回 `status="invalid"` 的 JSON（`product_eligible=false`、`automatic_release=false`、`issues` 说明原因，不含 `cells`/`controls`），退出码 2；成功退出码 0，`status="descriptive_only"`。

## 合成分布与总体中位真值

每个完整配对批次只生成一个相对变化，全部用 `fractions.Fraction` 精确表示，无浮点舍入。批次按批号奇偶交替分入 AB、BA 两层（各占一半），等权计算批变化中位数。区间原样调用 [paired_latency.py](paired_latency.py) 的 `interval`：按 AB/BA 分层重采样完整配对批次，10,000 抽，排序取第 250 和 9750 项。未舍入上界严格小于 `−5%` 才计为支持。

| 场景 | 精确分布 | 唯一总体中位真值 | 说明 |
| --- | --- | --- | --- |
| `no_benefit` | `1/4` 批次 `−6%`，`1/2` `0%`，`1/4` `+6%` | `0%` | 有波动，跨越 `−5%` |
| `at_line` | `1/4` `−11%`，`1/2` `−5%`，`1/4` `+1%` | `−5%` | 有波动，跨越 `−5%`，恰好触线 |
| `exceeds_target` | `1/4` `−13%`，`1/2` `−7%`，`1/4` `−1%` | `−7%` | 有波动，跨越 `−5%`，真超目标 |
| `long_tail` | `92/100` `−6%`，`5/100` `+10%`，`2/100` `+30%`，`1/100` `+60%` | `−6%` | 稀疏多级右尾的**有限离散近似**，非真实重尾估计；小样本可能看不到稀有级别 |
| `bimodal` | `49/100` `−9%`，`51/100` `−4%` | `−4%` | 保持不变 |

前三个场景使用以真值为中心、中心原子占 `1/2` 的三点分布，中位真值唯一且精确，分布有实质批间波动并包含 `−5%` 两侧的值。`long_tail` 的右尾权重是固定合成有限近似，不按结果调整。抽样用整数阈值精确实现概率（如 `randrange(100)` 对应 49/51 或 92/5/2/1），确定性场景直接生成同值列表。总体中位定义为累计概率首次达到 `1/2` 的分位点，并在工具内核对。

## 输出字段

顶层含 `format="paired-p50-batch-calibration-v1"`、`status`、`descriptive_only`、`product_eligible=false`、`automatic_release=false`、固定 `target`、`method`、`interval_function`、`draws_per_trial`、`seed`、`seed_scheme`、`candidate_batches`、`trials_per_cell`、`scenario_count`、`cell_count`、`minimum_batches=8`、`trial_budget`、`interval_calls`（分别列试验区间调用数、对照调用数和总数）、`dropped_count=0`、`degenerate_included_in_denominators=true`、`cells`、`controls`。不输出路径、时间戳或环境信息，也不设 `inference_allowed` 之类判定标记。

**种子说明：** JSON 只记录主种子和派生规则，不逐个列出派生种子。派生规则为 `sha256('clearroll-b4-80d7|<seed>|<role>|<scenario>|<batches>|<trial>')` 前 4 字节大端整数；各格试验用 `role=data/interval`、`trial=1..trials_per_cell`，固定对照用 `role=control`、`trial=0`。

每个 `cells` 条目按场景×批数给出该场景分布、`population_median_pct_exact`、`truth_meets_target`、`finite_approximation`，并列出：

- `closed_interval_coverage`：闭区间 `[下界, 上界]` 包含总体中位真值的次数、分母和比例；**包含端点，也包含退化区间**。
- `outcomes_by_truth`：按真值分类的 `supported`/`unsupported` 计数与分母。真值严格小于 `−5%` 时标签为 `detection`/`missed_detection`，否则为 `erroneous_support`/`correct_non_support`。
- `degenerate_intervals`：上下界相等的退化次数、分母和比例。
- `trials`、`denominator`、`dropped=0`、`degenerate_included_in_denominators=true`：所有试验都进入覆盖、支持分类和退化统计的分母，**不丢退化、不丢长尾**。

`controls` 是独立于主模拟的 5 个固定对照（不计入 `trial_budget`，但计入 `interval_calls`）：

1. `constant_all_zero_8_batches`：8 批全 `0%`，区间退化为 `[0, 0]`，不支持且闭区间覆盖真值。
2. `constant_all_minus5_8_batches`：8 批全 `−5%`，区间退化为 `[-5, -5]`，上界不严格小于 `−5%`，不支持；覆盖真值，退化仍保留在分母。
3. `constant_all_minus7_8_batches`：8 批全 `−7%`，区间退化为 `[-7, -7]`，严格过线，标签 `detection`。
4. `bimodal_8_batches_ab_all_minus9_ba_all_minus4`：固定双峰对照，AB 层全 `−9%`、BA 层全 `−4%`，每次重抽中位数恒为 `−6.5%`，区间退化为 `[-13/2, -13/2]`，虽双峰总体中位真值为 `−4%` 仍被错误支持。
5. `bimodal_8_batches_ab_all_minus9_ba_mixed`：一般“某层全快 9%”示例，AB 层全 `−9%`、BA 层混合 `−9%/−4%`，重抽中位数至多 `−6.5%`，故上界至多 `−6.5%` 并误判支持，但区间 `[-9, -13/2]` **并不退化**。

注意区别：固定双峰对照给出退化的 `−6.5%` 区间；一般情形下，双峰分布中只要 8 批里有一层全为 `−9%`，重抽中位数上界至多 `−6.5%`，未必退化。

## 小预算实跑示例

固定种子 `20261216`、`--batches 8 --trials 10`（50 次试验区间 + 5 次固定对照 = 55 次区间调用）的一次输出摘要。它只描述该有限合成运行，不是真实覆盖率保证，也不能据此断言正式采集需要或足够多少批。

| 场景 | 真值 | 闭区间覆盖 | 退化 | 支持计数（按真值分类） |
| --- | --- | --- | --- | --- |
| `no_benefit` | `0%` | 10/10 | 1/10 | 0/10 支持（`correct_non_support` 10/10） |
| `at_line` | `−5%` | 10/10 | 1/10 | 0/10 支持（`correct_non_support` 10/10） |
| `exceeds_target` | `−7%` | 10/10 | 2/10 | 3/10 检出（`detection`；其余 `missed_detection`） |
| `long_tail` | `−6%` | 10/10 | 9/10 | 9/10 检出（`detection`；其余 `missed_detection`） |
| `bimodal` | `−4%` | 6/10 | 1/10 | 4/10 错误支持（`erroneous_support`；其余 `correct_non_support`） |

退化次数下降但未被丢弃；例如 `long_tail` 的 9/10 退化来自大量批次落在 `−6%`。这仍只是小样本描述，不用于挑选种子或批数。

## 范围与未测风险

- 只校准单一相对中位时延主指标、固定 5% 目标、等权中位数和完整配对 AB/BA 均衡分层。未模拟顺序效应、冷热混合、批间/帧内相关、漂移、缺测、超时、错帧或设备丢失。
- 合成分布为五个预定总体，`long_tail` 是有限离散右尾近似；区间是 10,000 抽的近似百分位区间，小样本或重复值多时会退化。固定种子下的小预算计数不是对其他种子、真实时延或用户等待的覆盖保证。
- 不提供自动放行、种子挑选、滚动加批或真实样本量充分性证明；不覆盖 P95、最差顺序层、资源峰值、保护组、多场景联合推断或产品晋级。
