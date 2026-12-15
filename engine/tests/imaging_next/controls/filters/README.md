# R4-02 / R4-04 · 滤色头响应对照实验

本实验复现 [B2 滤色头检查](../README.md)，分开比较默认查表和参考光学路径。重点是区分零点已有的底色差，以及调节后各滤色头相对自身零点的变化。实测六对结果见[第四轮记录](../../../../../docs/imaging-next/ROUND-04.md)。

## 复跑

使用 Python 3.10+。离线单测和复算仅需标准库，真实渲染另需 NumPy、与解释器架构匹配的测试库及同一构建的完整资源。先按 [B0 验证约定](../../../../../docs/imaging-next/VALIDATION.md)核对构建和资源，独占硬件时段。以下 PowerShell 命令从仓库根目录执行，`$engineDll` 和 `$mergedResources` 分别指向核准的测试动态库和合并资源目录。

```powershell
$src = 'engine/tests/imaging_next/controls/filters'
$py = 'python'
& $py -B -X utf8 -m unittest discover -s $src -v

$out = Join-Path $env:TEMP ("r4-filter-heads-" + [guid]::NewGuid().ToString('N'))
& $py -B -X utf8 "$src/run_filter_heads.py" --library $engineDll --resources $mergedResources --output $out --timeout 180
Write-Output "run_exit=$LASTEXITCODE report=$out\report.json"

& $py -B -X utf8 "$src/run_filter_heads.py" --verify-output $out
Write-Output "verify_exit=$LASTEXITCODE"
```

每次运行使用新的独立输出目录，放在源码、资源树及其相邻的 `resources_product/` 之外。不要把帧和本机日志提交到仓库。`run_filter_heads.py` 检查输入、顺序启动两个 `filter_heads_worker.py` 子进程并生成 `report.json`。每个子进程有独立的临时及缓存目录。两条路径各保留 `combined.log`、`evidence.json` 和按 `frames_order` 排列的 `frames.u16`，每帧 64×64×3 个小端无符号 16 位数。

## 固定输入与路径

沿用 [phase1_realism_checks.py](../../../phase1_realism_checks.py) 的 `BASE_COLOR`。50D + 2383，线性 ProPhoto RGB 色块 `[0.35, 0.18, 0.08]`，输出 Display P3，开启输出编码。关闭颗粒、光晕、眩光和自动曝光。四个滤色头为 `custom`、`durst_digital_light`、`edmund_optics` 和 `thorlabs`。

两边先清除继承的 `SPK_*` 变量，开启 `SPEKTRAFILM_NODE_TIMINGS=1`。参考光学子进程另设 `SPK_V2_REFERENCE_OPTICAL=1`。逐帧从 `session.progress()["node_times"]` 核实实际印相节点。默认路径须命中 `printing.minilab`，参考路径须命中 `printing.develop.print_curves`，不能混用。缺失、矛盾或无效的节点证据不能通过。

| 每条路径的条件 | M 偏移 | Y 偏移 | 用途 |
| --- | ---: | ---: | --- |
| `zero` | 0 | 0 | 每个头各自的零点 |
| `my_plus_0p4` | +0.4 | +0.4 | 历史原判据 |
| `m_plus_0p05`、`m_minus_0p05` | ±0.05 | 0 | 单轴诊断 |
| `y_plus_0p05`、`y_minus_0p05` | 0 | ±0.05 | 单轴诊断 |

## 怎样读报告

`filter_heads_core.py` 按像素、按通道计算有符号差，最后取绝对值、最大值或均值。看 `base_tint_differences` 了解零点差异。看 `signed_response_from_zero` 了解各头相对自身零点的变化。对每对滤色头，`pairwise_differences` 同时给出原始帧差 `raw_pairs` 和两头的响应差 `response_pairs`。原始帧差等于底色差加响应差，这个等式适用于有符号差，取最大绝对值后不再适用。

**原判据**要求默认路径 M/Y 同调 +0.4 后六对的 RGB16 最大绝对差各自大于 5。独立控制要求默认零点六对完全相同、默认同调至少一对变化、参考光学同调六对均大于 5。单轴微调只作诊断。报告在 `verdict` 下分别列出原判据、控制、路径证据和整体结论。

| 实验退出码 | 含义 |
| ---: | --- |
| 0 | 路径完整，原判据与全部控制均通过 |
| 1 | 有效实验中原判据或控制未通过 |
| 2 | 参数、输入、执行或证据有误，无法完整判定 |
| 124 | 至少一个子进程超时 |

`--verify-output` 独立读回两条路径的证据与帧，核对固定实验条件、退出状态、节点、帧摘要、逐像素统计和最终判定。它验证报告内部一致性，不会重跑引擎或验证外部文件来源。合格的复算返回 0，缺失或不一致返回 2。实验失败的完整报告也能复算成功。

本轮锁定构建的 48 帧独立复跑一致，默认六对最大差依次为 4、20、3、23、1、22。预期实验返回 1，复算返回 0。该结果只适用于本轮输入和设备，不能代替真实滤色片测量或实拍评审。
