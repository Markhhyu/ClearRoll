# 第五版画质研究与离线判读

[研究规划](../../docs/imaging-next/REVISION-5.md#quality) · [原生全幅限制](../../docs/imaging-next/STAGE1-INPUT.md#31-预算严格余量与归属) · [配方基准](../../engine/tests/imaging_next/raw01d_probe/recipe.py)

<a id="r13-g9"></a>

## R-13 G9 · 贯穿复核、色量响应、亮度与双帧运动

[结论](../../docs/imaging-next/R13-RESPONSE.md) · [登记](r13-response/G9.md) · [旧读回](r13-response/controls.json) · [断线](r13-response/breaks.json) · [静态与运动开发图](r13-response/guard.json) · [新图读回](r13-response/evidence.json) · [新几何补采](r13-response/reserved.json)

从研究树根目录运行。沿用 [G2](#r13-g2) 隔离、单线程和双锁。下列每个 Python 命令分别持 test 锁，输出用批目录外未占用的新路径。`$curve` 是新输出文件的路径前缀，四次分别指定 0、1、2、3。前六类检查只依赖仓库。表格核验开发准入和运动分层加权，所有实验结论仍需对原始批核验。

```powershell
$s = 'scripts/v5-quality/r13-response'
python -B -m unittest discover -s $s -v
python -B "$s/response_table.py"
python -B "$s/response_controls.py" $breaks --part stops
python -B "$s/response_controls.py" "$curve$index.json" --part $index
python -B "$s/motion.py" $guard
python -B "$s/motion.py" $reserved --reserved
python -B "$s/response_table.py" --witnesses $previousG8
python -B "$s/response_regression.py" $previousG2 $previousG3 $previousG5 $previousG6 $previousG7 $previousG8 $controls
python -B "$s/response_run.py" report $rv10 --second $rv10w --output $proof
```

旧图路径沿用 [G8](#r13-g8)，`$previousG8` 含 rv9-batch 和 rv9w-batch。见证检查输出第 13 格的六点与第 60 格的配对噪声、偏差。对比 breaks、curve0 至 curve3、guard、reserved、controls、evidence 九份 JSON 字节。静态同码、一档码差和其余分别见 static 的 same、one、distinct，运动同分层见 by_band。若某类为空则无该键。acted 和 worse 数端点，added、missed、reversed、vs_still 数对，worst 是每对最坏端的均值。仅在已登记的干净冻结提交持 measure 锁逐批用 `response_run.py rv10 $rv10 --capture $build` 和对应的 rv10w 采集。已开封的图只作复算和开发复验，原回执不得替换。

<a id="r13-g8"></a>

## R-13 G8 · 单排色量、平台误拒和互补相位

[判断与反例](../../docs/imaging-next/R13-WEAK.md) · [登记](r13-weak/G8.md) · [开发图](r13-weak/controls.json) · [单侧四态](r13-weak/side.json) · [微色对照](r13-weak/tint.json) · [留出](r13-weak/evidence.json) · [中心开发对照](r13-weak/paired.json) · [中心新几何](r13-weak/reserved.json)

从研究树根目录运行。使用 [G2](#r13-g2) 的隔离、单线程和双锁，每条命令分别持 test 锁，输出均为批目录外的新文件。前五个命令仅需仓库材料。回归与留出整图复算需要 [G7](#r13-g7) 全部旧读回和新图原始目录。`$previousG7` 含 rv8-batch 与 rv8w-batch。RV6X 的失败物理批不参与，中心反例只用几何重新合成。

```powershell
$s = 'scripts/v5-quality/r13-weak'
python -B -m unittest discover -s $s -v
python -B "$s/side_controls.py" $side
python -B "$s/side_controls.py" $tint --tinted
python -B "$s/extra_study.py" $paired
python -B "$s/extra_study.py" $reserved --reserved
python -B "$s/weak_regression.py" $previousG2 $previousG3 $previousG5 $previousG6 $previousG7 $controls
python -B "$s/weak_run.py" report $rv9 --second $rv9w --output $proof
python -B "$s/weak_table.py" "$s/controls.json" "$s/side.json" --evidence "$s/evidence.json"
```

最后一个命令可直接用提交的 JSON 复核旧图准入和汇总留出。其余依次比对 side、tint、paired、reserved、controls 和 evidence 的 JSON 字节。M/W/R/T 顺序为原版、单排保护、模板救援和合用。四相位汇总对同一分层按 n 加权，逐项越线计数和配对新增数分列。双帧以每对中较差的一端计 worst。人工错位即使没有改像素，只要作出判断也计 acted。逐批捕获只限已登记的干净冻结提交，须按 [G2](#r13-g2) 持 measure 锁运行 `weak_run.py rv9 $rv9 --capture $build` 及对应的 rv9w，保留失败回执。已开封图只可复算或作回归。

<a id="r13-g7"></a>

## R-13 G7 · 主线色量、同码保守恢复与限亮细节

[结论](../../docs/imaging-next/R13-SIGNAL.md) · [预登记](r13-signal/G7.md) · [回归和同码对照](r13-signal/controls.json) · [两张留出图](r13-signal/evidence.json)

沿用 [G2](#r13-g2) 独立构建、设备准入、单线程与双锁环境。仓库根目录运行，每条命令分别持 test 锁，所有输出为批目录之外的新文件。未持有原读回仍可运行 CTest、以下 unittest 与已提交 JSON 的 table.py。全量复算需要 [G6](#r13-g6) 的旧目录，`$previousG6` 含 rv7-batch、rv7w-batch。RV6X 失败读回不参与。

```powershell
$s = 'scripts/v5-quality/r13-signal'
python -B -m unittest discover -s scripts/v5-quality/r13-review -v
python -B -m unittest discover -s scripts/v5-quality/r13-stable -v
python -B -m unittest discover -s $s -v
python -B "$s/regress.py" $previousG2 $previousG3 $previousG5 $previousG6 $controls
python -B "$s/signal_study.py" report $rv8 --second $rv8w --output $proof
python -B "$s/table.py" "$s/controls.json"
python -B "$s/table.py" "$s/evidence.json"
python -B scripts/v5-quality/r13-review/rv8_focus.py $rv8 $rv8w
```

`$rv8` 和 `$rv8w` 各须有完整计划、原帧、监控、complete.json、signal.json 和外部门禁退出 0 的回执。核对复算两份 JSON 与提交的原字节。charts.exact 依次为 M、H、D 对 C。analytic 的四列依次为灰阶、统一保护、C、H。paired.main 以 0 表示缺色变半色，1 表示半色变完整。paired.center 分 same、one、distinct 三层。每层先在单对取峰值再跨对平均，added 和 missed 按观察计数。四相位下 strata 的颜色误差三列依次是均值、相对 C 改善和退化的格数。green 和 other 按切向行计。主候选 H 仍须逐项审查 original、extra、misses、errors、wrong、spill 与亮度约束。

最后一条命令重放两批并定位剩余失败组。逐项比较 C→M、M→H 和 H→D，计算各自 D 区误差的改善和退化次数。仅事后代入真值亮度或真色差，并核对固定亮度下界。这些信息不进入估计器。

本轮已封存且已用过两张配方。以下是原采集入口，复现实验设计时用独立新目录，每图一个 measure 批，不能用新采集替换旧证据。

```powershell
python -B "$s/signal_study.py" rv8 $newCross --capture $build
python -B "$s/signal_study.py" rv8w $newWing --capture $build
```

<a id="r13-g6"></a>

## R-13 G6 · 稳定拟合、交叉色差与协同恢复

[结论](../../docs/imaging-next/R13-STABLE.md) · [登记与两张配方摘要](r13-stable/G6.md) · [回归](r13-stable/regression.json) · [留出](r13-stable/evidence.json)

按 [G2](#r13-g2) 准备独立构建、双锁和单线程环境。在仓库根目录执行。下列各命令分别按 test 运行，输出选批目录外的新路径。没有旧读回时，仍可跑两套 unittest 和 CTest。沿用 [G5](#r13-g5) 的旧批路径，`$previousG5` 内含 rv6-batch 和 wings-batch。回归不读失败的 RV6X 批。

```powershell
$s = 'scripts/v5-quality/r13-stable'
python -B -m unittest discover -s scripts/v5-quality/r13-review -v
python -B -m unittest discover -s $s -v
python -B "$s/regression.py" $previousG2 $previousG3 $previousG5 $regression
python -B "$s/study.py" report $rv7 --second $rv7w --output $proof
python -B scripts/v5-quality/r13-review/rv7_focus.py $rv7 $rv7w
```

`$rv7`、`$rv7w` 为本次完整读回，均要有 complete.json、stable.json 和外层退出 0 的采集回执。核对两份 JSON 与提交内容。charts.exact 顺序为 B/S/C/T/J 对 X。旧 wings.cases.signed 依次为真值和 X/B/S/C/T/J。fit 记录求解次数和轨迹统计，arms 逐方法给出相位结果。四相位每类格数相同，可直接平均 groups 中相同指标的均值。按相位累加 original、extra 的 count，分别看相对 X 新增的 added 和消除的 removed。errors 记录判色不符的格号，wrong 按半峰像素计，spill 查单侧误接，三者不能互代。

最后一条命令是事后定位。先复核两张原图，再对三组未通过的 D 输出逐格 RGB MAE 和均值。perfect_Y 为保留色差、用真值亮度代入，perfect_chroma 反过来。Y_floor 是固定亮度容差内的误差下界，P_error 和 RB_error 分别是共同紫量和红蓝差的 MAE。这些真值运算不参与重建。

原物理采集命令如下。仅用于复现实验设计，按 measure 分批独占，每图一个新目录。重采属于新实验，不能填补缺失回执或重复签收本次留出。

```powershell
python -B "$s/study.py" rv7 $newPlain --capture $build
python -B "$s/study.py" rv7w $newWings --capture $build
```

<a id="r13-g5"></a>

## R-13 G5 · 断色、交叉细线与亮度

[结论](../../docs/imaging-next/R13-JOINT.md) · [预登记](r13/G5.md) · [旧图回归](r13/joint-regression.json) · [新旧四图](r13/joint-evidence.json)

沿用[第一阶段](#r13)的专用目录、构建与 CTest 以及 [G2 物理卡条件](#r13-g2)和双锁环境。仓库根目录执行，输出与新批目录均须不存在。每个命令各持相应实验锁。无物理读回时可从源码运行 test 模式下的 CTest，含零亮度色差、单翼假交叉、同码异目标与采样不确定性。同噪配对还须单独运行下方 r13-review 的 unittest。

完整复验先按 [G4](#r13-g4) 验证旧批及回执。`$previousG2`、`$previousG3` 沿用原目录，`$previousG4` 包含 rv5-batch 和 rv5s-batch。在 test 锁下对照旧图，三列分别为 U、X、J 相对 G4。五批各相位 exact 应全为 72，达不到就必须重新判断相应旧保护。解析的四列依次为消色输入、G3 去空间权重、G4、X。

```powershell
$s = 'scripts/v5-quality/r13'
python -B "$s/joint_regression.py" $previousG2 $previousG3 $regression
```

**本次交付的复验路径。** RV6 完成，RV6X 在结束时发生[输入清单漂移](../../docs/imaging-next/R13-JOINT.md#cross)，没有完成回执。保留只读的 `$plain`、`$crossing` 两个原批目录、该次失败的 `$gateLog` 和独立 `$wings` 对照目录。下列 test 命令的诊断入口限定两份原计划和失败日志，不向原批写入。独立[单翼对照](r13-review/WINGS.md)从头重放后再查拟合轨迹。每个输出都要新建在原始批之外。

```powershell
$r = 'scripts/v5-quality/r13-review'
python -B -m unittest discover -s $r -v
python -B "$r/failed_capture.py" $previousG4 $plain $crossing $gateLog $result
python -B "$r/table.py" $result
python -B "$r/wings.py" $wings $wingResult
python -B "$r/fit_trace.py" $wings $fitResult
```

[单翼读回](r13-review/wings.json)每组顺序为干净、正扰动、负扰动，losses 内为 F 和受测版本。核对驱动摘要和外层实验门禁的最终退出码。[轨迹](r13-review/wing-fit.json)每步依次为中心、宽度、幅值和两翼合并残差 RMS。追踪只观察这版函数的返回，不能用来替代正式判读。缺少原帧仍可运行上述三项测试与提交的汇总表。

**原采集方法，仅供复现设计。** 不重抽、补写回执或替换失败批。原版引擎运行于物理显卡，候选在 CPU 上离线计算。每图由门禁直接启动一个 measure 批，串行执行。开始至退出不得向 r13 目录增删任何 Python 文件，不修改实验代码。已有完整批回放时在 test 锁下省略 --capture 和构建目录。

```powershell
python -B "$s/joint_study.py" rv6 $plain --capture $build
python -B "$s/joint_study.py" rv6x $crossing --capture $build
python -B "$r/wings.py" $wings $wingResult --capture $build
```

只有两个 RV6 批都完整才使用下方标准 test 汇总。本次保留的 RV6X 必须被此入口拒绝。程序核对两份采集计划的构建输入摘要、设备、源提交、原始读回与监控，并重新计算四张图的判读。仅在同一数值环境和相同原始批上比较字节。

```powershell
python -B "$s/joint_report.py" $previousG4 $plain $crossing $result
```

- `rv5`、`rv5s` 用于回归，`rv6`、`rv6x` 为本轮留出。每种 CFA 的 hashes 和 groups 下 mae 列为 F、G3、G4、U、X、J。mae 行为 D、L、R、A、W。每类 24 格的均值供阅读，判定仍按符号分三组。原始批 report.json 中每个 arm 复用旧评分器，其 rows 内第三列 G4 代表该 arm。
- checks 下 original 和 extra 各自与 F 比较。count 为越线项数，removed、shared、added 按格号、区域和指标对照 G4。misses 仅列未过的分组收益。dy 为相对 O 的亮度峰值漂移，outside 为 W 外，native 为重建后对马赛克原站输入的最大偏离。
- groups 下 detections 统计被拟合成蓝线、无交叉、红线的格数。arms 内 old、added 分别是原指标和补充指标的全部越线数。vs_g4 是 D 的 MAE 改善和退化数。excess 是超额紫色超过容差的次数、比 F 更高的次数和最大值。green、other 分别记录纯绿排及其他排的总排数、共同紫量超额排数与逐排绝对误差均值之和。sign 为半峰处方向错误数、计入像素数。

<a id="r13-g4"></a>

## R-13 G4 · 断口和邻近颜色

[结果](../../docs/imaging-next/R13-GAP.md) · [冻结条件](r13/G4.md) · [解析与回归](r13/gap-regression.json) · [两批读回判读](r13/gap-evidence.json)

按[第一阶段](#r13)准备专属目录、依赖、构建与 CTest，并沿用 [G2](#r13-g2) 的物理显卡画质条件、实验互斥和环境隔离。每个命令均在相应锁内运行。以下 test 命令可仅从源码复验解析中断和两个版本的差异。所有输出文件与新采集目录必须尚不存在。完整回归需要保留的 G2 和 G3 原始批，重采回执不得冒充原批。

```powershell
$s = 'scripts/v5-quality/r13'
python -B "$s/gap_regression.py" $analytic
python -B "$s/gap_regression.py" $fullRegression --legacy $previousG2 $previousG3
```

$previousG2 包含 gpu1、edges1、confirm1，$previousG3 包含 rv4-batch、rv4s-batch。预期完全断开且半径为零时，D 的 peak_over_gray 为 [0,32,20,0]，依次为解析灰底、G3 去空间权重、G3、受测版本。解析 mean 与 worst 列同序。worse_mae 与 worse_peak 是受测版本相对前三者的单项退化数。解析 analytic 为限距版，wide 为整窗版。

下列两个 measure 批次分别由门禁直接启动，不同时运行。每次只采一图五路，固定输入与方法。已有批次在 test 锁内重放时省略 --capture 和构建目录。

```powershell
python -B "$s/gap_study.py" rv5 $primary --capture $build
python -B "$s/gap_study.py" rv5s $stress --capture $build
```

汇总命令在 test 锁内完整回放两批，核对两份采集计划的构建输入摘要、设备与级别一致，并检查原始站点和监控记录。复验应在同一数值环境进行。跨机不得假定逐位相同。

```powershell
python -B "$s/gap_report.py" $primary $stress $result
```

原始报告中的 switch_pass 要求逐项保护和各组收益均过。汇总的 means 以“场景/噪声号”分组，顺序 F、G3、受测版本。D 断口、L/R 左右紧邻、A 段外（含 L/R）、W 总带。vs_f 和 vs_g3 的 violations 是“格号/区域/指标”，largest 依次记录增量、格号、区域和三种数值。origin 比较两代相对 F 的越线集合。active 仅表示该格有触发信号。每次采集的帧和噪声属于同一批，判读禁止拼接。

仅复核下面两组事后分析时，先运行上述汇总。对位置信号的解释使用已知的理想模板，不能用来给候选输入标签。下列命令只接受回执匹配的原始留出批。

```powershell
python -B "$s/gap_diagnose.py" $primary $diagnosis
```

[定位记录](r13/gap-diagnosis.json) 的 rows 是按实际切向坐标索引的各排。observed 为用已知模板投影原站后的估计比例，sigma 为假设独立正态噪声、忽略量化时的比例标准差，peak 依次为 F、G3、G4 的正紫量峰值。

<a id="r13-g3"></a>

## R-13 G3 · 从局部证据估计真色

[验证约定](r13/G3.md) · [研究结论](../../docs/imaging-next/R13-LOCAL.md) · [逐组结果](r13/local-evidence.json)

沿用[第一阶段](#r13)的依赖、构建与 CTest，[G2](#r13-g2) 的独显画质条件和数据隔离。下列是各自门禁内的命令。先在 test 锁下跑 CTest，检查 control_contracts 和 r13_contracts 实际执行数。两个物理采集分别由 measure 直接启动，目标目录必须不存在。输出只写工作树外。请保持 NumPy 单线程。

```powershell
$s = 'scripts/v5-quality/r13'
python -B "$s/local_study.py" rv4 $primary --capture $build
python -B "$s/local_study.py" rv4s $stress --capture $build
```

也可只给批次目录，在 test 锁内重新生成样本、读回 O/D/F/O、复核报告。rv4 和 rv4s 分别对应[原方向](r13/rv4.json)和[附加方向](r13/rv4s.json)，互换须被拒绝。逐格看各批 report.json，每相位的 rows 为局部法，uniform.rows 是取消空间权重的对照。switch_pass 含辨识、主收益和保护。直送 RGB 只校验原路径。

```powershell
python -B "$s/local_study.py" rv4 $primary
python -B "$s/local_study.py" rv4s $stress
```

下列完整汇总仅用于有原始证据的本地复验。$previous 下须有 G2 的 gpu1、edges1、confirm1 三个原批次并与已入库回执相符，$result 是不存在的文件。省略 --panels 只验旧反例。新采集随机数、时间、构建身份和资源监控回执会变化，不能用重采数据替换原收据。

```powershell
python -B "$s/local_report.py" $previous $result --panels $primary $stress
```

摘要的 mean_mae 依次为 F 和候选。classification 的 groups 沿用 G2 格式。directions 按期望法向列预测计数，问号表示放弃方向。sensitivity 中 single 和 walk 均按原开关、局部法排列，每项为最大绝差、列、行、超过 3e−6 的像素数、步骤索引（从 0 开始，正向在前）。failures 每行包含格号、类别、基线与候选误差、该格最大通道改变量。

另有[色线中断诊断](r13/INTERRUPT.md)，单独在 test 锁中运行 `python -B "$s/interrupted.py" $freshGap`。输出 mean 按 F、去空间权重、局部法排列，每项为段内 MAE、段外 MAE、段内峰值的均值。peak_regressions 按去空间权重、局部法记录相对 F 的段内峰值退化数。原环境预期半径 0、剩余色量 0 时为 [32, 20]，半径 1 和 2 的对应位置为 [32, 0]。保留这些失败作为回归。

<a id="r13-g2"></a>

## R-13 G2 · 物理卡画质与真色证据

[研究结果](../../docs/imaging-next/R13-GPU.md) · [登记及硬保护](r13/G2.md) · [前两批](r13/g2-evidence.json) · [新确认批](r13/confirmation.json)

沿用[第一阶段](#r13)的 CMake、CTest、依赖与隔离方法。物理路线需同机 nvidia-smi 可见单卡、vulkaninfo 可核对同名独显，运行环境为 Windows x64。每批单独申请 measure，由安装的实验门禁直接启动。每个输出目录须不存在，不能补帧。软件对照 `$soft` 使用先前保留的合成批或按下节另采，独显三批不依赖它。下列命令为门禁内的实际命令。

```powershell
$s = 'scripts/v5-quality/r13'
python -B "$s/physical.py" $build $gpu
python -B "$s/edges.py" $edgeBatch --capture $build
python -B "$s/confirm.py" $confirmBatch --capture $build
```

以下在 test 锁内离线执行。仅核单一批次可分别用 replay.py、edges.py 或 confirm.py 加批次目录，不加 `--capture`。前两批汇总还对照软件读回。两个摘要文件参数指向仓库外的新路径。

```powershell
python -B "$s/g2_report.py" $gpu $soft $edgeBatch $newG2
python -B "$s/confirmation_report.py" $confirmBatch $newConfirmation
```

原环境预期旧例 4/4、4/4，主图只 BGGR 的整格方案通过，新确认批四相位均有保护失败。两份摘要的 groups 列顺序分别是 [正确、未决、相反] 与 [V、C、未决]，原始判据不同。choices 按格号从 0 开始，问号为未决。独立复核用的 8 格和 72 格配方以原字节保存在 rv2.json、rv3.json，现仅可作回归。物理卡命令复验后续质量批，不重开原严格空载批。

<a id="r13"></a>

## R-13 第一期 · 真色与细纹

[预先判据](r13/PLAN.md) · [结果与独立复核](../../docs/imaging-next/R13-RAW.md) · [旧图](../../engine/tests/imaging_next/controls/chroma/PLAN.md)

从研究线仓库根执行，需 Python 3.11+ 和 NumPy。以下为各门禁内的实际命令。分别在本机实验锁的 build、test、measure、test 下运行，隔离临时目录、应用存储和日志，限制 BLAS/OMP 单线程。采集必须由已安装的 experiment_gate.py 作为 measure 直接启动，读取本机标准活动记录。本批使用 Windows x64、交流供电、MinGW C++20、Ninja 及已固定的引擎依赖。软件路线需要 vulkaninfo 和支持 Vulkan 1.2 的受信任 CPU 驱动，$icd 指向该驱动已安装的 JSON 清单。路径参数由执行人指向只读依赖、新建构建目录和不存在的采集目录。不要把输出写入仓库。

```powershell
$s = 'scripts/v5-quality/r13'
cmake -S $s -B $build -G Ninja -DCMAKE_BUILD_TYPE=Release "-DSPEKTRALAB_DEPS_DIR=$deps" "-DSPEKTRALAB_VULKAN_HEADERS=$headers" "-DSPEKTRALAB_GLSLANG=$glslang" -DCMAKE_EXPORT_COMPILE_COMMANDS=ON
cmake --build $build --target r13_control r13_atlas --parallel 3
ctest --test-dir $build -V --output-on-failure
python -B "$s/software.py" $build $batch $icd
python -B "$s/replay.py" $batch
python -B "$s/diagnose.py" $batch $newSummary
```

两项 CTest 分别跑原图和新图的 CPU 契约，不能代替实际 Vulkan 采集。批内出现异常立即封存，不能接续。复算须使用原 Python/NumPy 数值环境，对新生成的图表、每臂的输入、模式、复位、复算结果、候选帧、报告和回执逐项验证。最后一步重复复算并将事后诊断写到新的 JSON 文件 `$newSummary`。本批预期旧图计数 [4, 4]、H/T 均 false，四路各有三个周期 4 色纹小图与灰纹采样完全相同。[摘要](r13/evidence.json)按原采集提交列出，重新采集的源码身份、令牌和文件摘要会不同。完整报告只在本地。物理卡入口 `capture.py` 另需单 NVIDIA 设备和 nvidia-smi，本次未获空载准入，原批次不得重开。

<a id="r49-store"></a>

## R-49 第六轮 · 新配方与结果归属

[判据、样本和证据边界](../../docs/imaging-next/R49-STORE.md#freeze) · [磁盘与提交摘要](r49-store/evidence.json) · [同号重开及 50D](r49-store/binding.json) · [排队顺序](r49-store/order.json)

从仓库根目录执行。需要 Python 3.11+、离线 Cargo 依赖、支持 C++20 的 g++、Node 22+ 和桌面已安装的 esbuild。`$m` 可指向另一份已安装的 desktop/node_modules，只读。各输出目录必须未使用。实验机按本机互斥规则逐条包裹下列命令，构建后采集一次，再做两个独立对照。超时、任何断言失败或未打印对应 completed 即停，保留现场，不接续拼批。

```powershell
$s = 'scripts/v5-quality/r49-store'
$m = 'desktop/node_modules'
python -B "$s/prepare.py" ../r49-build
node "$s/study.mjs" ../r49-build ../r49-run $m exercise
node "$s/study.mjs" ../r49-build ../r49-order $m order
node "$s/study.mjs" ../r49-build ../r49-bind $m binding
```

[构建](r49-store/prepare.py)复用仓库工作区研究的 Rust 适配器，只从本次检出取源，检查锁文件依赖子集。[入口](r49-store/study.mjs)固定上一轮证据摘要，按顺序生成 evidence.json、order.json、binding.json，与本目录同名文件逐项比较。工作区 RPC、令牌、占位文件和逐目标字节只留在独立实验目录，禁止提交。没有照片输入参数。原生测试只对新目录的合成文件执行替换。

<a id="r48-structure"></a>

## R-48 · 同谱颗粒与成像传递

[研究结果](../../docs/imaging-next/R48-STRUCTURE.md#result) · [冻结条件](../../docs/imaging-next/R48-STRUCTURE.md#freeze) · [追加资格失败](../../docs/imaging-next/R48-STRUCTURE.md#challenge)。仓库根目录，Python 3.11 以上与 NumPy。以下在 test 锁内离线运行，不连接 GPU 或选择照片。

~~~powershell
python -B scripts/v5-quality/r48/structure_controls.py
python -B scripts/v5-quality/r48/structure_trial.py replay scripts/v5-quality/r48/structure.json
python -B scripts/v5-quality/r48/structure_pair.py replay scripts/v5-quality/r48/structure_pair.json
~~~

预期首项 8 个保护用例通过，主试验打印 12 个留出窗口，每格依次为原生、四个同谱变体中最高分、联合置乱和错位。原二阶 0/192，S 退回、Q 仅限配对。条带对照两幅均达 Q 线但亮度相关未过，末项 `eligible` 和 `counterexample` 都为 false。回放只能根据已归档的数值复算判定，不能从摘要重建原始像素。

**持有封存合成原件且复验获准时**，在同一双锁的 test 模式下执行下面两条。原批目录 `$original` 只读，必须含第 0–6 个原生平场目录及固定摘要。输出使用独立的 `$lab`，两个文件均须不存在。与 [R-46 研究双锁](#r46-path) 相同，存储、运行环境与临时缓存仅指向实验目录。原版本使用 NumPy 2.5.5。此次不重新调度旧硬件批。

~~~powershell
python -B scripts/v5-quality/r48/structure_trial.py collect "$original" "$lab/structure.json"
python -B scripts/v5-quality/r48/structure_pair.py collect "$original" "$lab/structure_pair.json"
~~~

[摘要](r48/structure.json)按种子、曝光索引和中心列排列。0、1、2 对应三个灰阶。每个分数记录的 `affine_ratio`、`quadratic_ratio` 是误差平方和除以同一去均值输出平方和。`spectral_error_fraction` 取全部频率与通道对中 |差| / (10⁻¹⁰ + 10⁻¹⁰ × |原值|) 的最大值，上限 1。`legacy_delta` 按 R、G、B、线性亮度分行，列为低频、横邻、纵邻。原判据和本批保护分开复核。

<a id="r48"></a>

## R-48 · 50D 纹理和亮边

[预登记与结果](../../docs/imaging-next/R48-TEXTURE.md#freeze) · [探针](r48/probe.cpp) · [采集](r48/capture.py) · [空间统计](r48/analysis.py) · [相位反例](r48/phase.py)。沿用 [R-46](#r46) 的环境和锁内命令约定。以下三条各在 test 锁内离线运行。核四组反例、三档两域逐通道判读、四格边缘及亮盘、36 个同谱反例。回放只重算摘要可支持的判断。

~~~powershell
python -B scripts/v5-quality/r48/controls.py
python -B scripts/v5-quality/r48/analysis.py scripts/v5-quality/r48/evidence.json
python -B scripts/v5-quality/r48/phase.py scripts/v5-quality/r48/phase.json
~~~

重新准入后才用新目录上机。配置和编译使用 build，整批 capture 使用 measure 双锁，其他用 test。采集失败立即停止，保留原件。汇总命令各写一个新文件，已有结果不得覆盖。恢复现场时按上面的文件模式回放。

~~~powershell
cmake -G Ninja -S scripts/v5-quality/r48 -B "$lab/build" -DCMAKE_BUILD_TYPE=Release "-DSPEKTRALAB_VULKAN_HEADERS=$headers" "-DSPEKTRALAB_GLSLANG=$glslang"
cmake --build "$lab/build" --target r48 -j 5
python -B scripts/v5-quality/r48/controls.py
python -B scripts/v5-quality/r48/capture.py "$lab/build" "$lab/run" "$gateRecord"
python -B scripts/v5-quality/r48/analysis.py "$lab/run"
python -B scripts/v5-quality/r48/phase.py "$lab/run"
~~~

`flat` 分 negative、linear 及种子，依次是暗、中、亮。每通道三项依次为低频占比、横向和纵向邻接，输出第四项通道为 Y。E 为斜边，D 为亮盘，H0/H1 分别固定眩光关/开，V0/V1 分别固定背反射关/开。E 暗侧距离分界为 0、4、16、64、128、512、1024 px，D 环半径分界为 0、5、9、21、48、96 px。像素保留于本地合成原件。

[R-47 等亮度补测](../../docs/imaging-next/R47-DETAIL.md#matched)仅在持有原批合成平面时用 test 锁执行 `python -B scripts/v5-quality/r47/matched.py "$r47/run" "$lab/matched.json"`。只认原批八个平面哈希，不混入重建或其他图像。核对[逐格参照](r47/matched.json)中的最大原编码误差、亮度差、相位反转和线性颜色比。

<a id="r47-bracket"></a>

## R-47 · 曝光倍率、有效面积与空间覆盖

[四倍曝光](../../docs/imaging-next/R47-BRACKET.md#source) · [8/3 倍曝光与长帧上界](../../docs/imaging-next/R47-SIGNAL.md#result) · [计数与反向对照](r47/bracket.py)。在下节相同环境和锁内执行。

~~~powershell
python -B scripts/v5-quality/r47/check_bracket.py -v
python -B scripts/v5-quality/r47/check_long_limit.py -v
~~~

第一条预期 9 项通过。沿用 4 倍默认，并以 8/3 倍检查错档、第二绿面和高光支持门槛。保持同位纹理，仅把 17 个拟合窗口的两帧一起压暗，应因只剩 7 个拟合匹配而被拒。已知位移的正控应同时支持亮暗区，错倍率在固定几何下无稳定窗。九个内点在两象限会停在拟合，分散到三象限后独立检查仍需至少八点。此命令只用合成信号，不访问网络或读取照片，不能重建公开场景的像素结果。

第二条验证[长帧必要条件](../../docs/imaging-next/R47-SUPPORT.md#result)，预期 8 项通过。两组都需至少 8 个同时满足面积和整窗细节的窗口，各覆盖至少 3 个象限。即使 [ceiling](r47/long_limit.py) 返回 `possible=True`，合成全黑短帧也应在原始判读中失去全部匹配。此工具只接受归一四平面数组，不打开图像。

<a id="r47-pair"></a>

## R-47 · 短曝参照的合成保护检查

[匿名结论与停止边界](../../docs/imaging-next/R47-PAIR.md#result) · [四平面判读](r47/reference.py)。从研究仓库根目录用 Python 3.11+ 与 NumPy，在测试锁内运行。

~~~powershell
python -B scripts/v5-quality/r47/check_reference.py -v
python -B scripts/v5-quality/r47/review_reference.py
~~~

第一条应通过 7 个用例。第二条是独立复核人提供的合成对照，改为导入同目录实现，预期 28 项通过及 `R47P-RV1 OK`。已知平移的完整图应达 provisional，留出绿面另移则拒绝。搜索边界的合成反例说明匹配失败不能否定真实对应。两条都不读取照片。实拍的私有来源与监控仅限本地，不能由这些测试重建或签收。

<a id="r47-guard"></a>

## R-47G · 参照失效与极暗纹理

[登记](../../docs/imaging-next/R47-GUARD.md#freeze) · [判决](../../docs/imaging-next/R47-GUARD.md#result) · [约束核算](../../docs/imaging-next/R47-GUARD.md#bounds) · [统计](r47/guard_screen.json) · [界限](r47/guard_bounds.json)

只需 Python 3.11+ 和 NumPy。在研究树根目录、test 双锁内顺序运行。核对前置的空闲和授权条件。用隔离目录中不存在的文件作输出。无需采集、旧读回、图像路径或网络。

~~~powershell
$dir = 'scripts/v5-quality/r47'
python -B "$dir/guard_controls.py"
python -B "$dir/guard_trial.py" verify "$dir/guard_screen.json"
$out = Join-Path $lab 'bounds-replay.json'
python -B "$dir/guard_bounds.py" "$dir/guard_screen.json" $out
if ((Get-FileHash $out).Hash -ne (Get-FileHash "$dir/guard_bounds.json").Hash) { throw 'bounds drift' }
~~~

新增 9 项对照。verify 按原构造器重算 5 组小数组和整幅 8 个输出，逐项核对原判决。预期五点坡和交叉方向失败，两种模式都报弱对和交界失败。弱对按有向邻接计，交界按像素计。初版诊断只看准入对，最终诊断另列 excluded，核未准入 56 对的纹理贡献。只复现本轮解析结论。任一异常或结果不符即停，保留记录。

<a id="r47-edge"></a>

## R-47E · 边缘色度保护

[采前登记](../../docs/imaging-next/R47-EDGE.md#freeze) · [旧例淘汰](../../docs/imaging-next/R47-EDGE.md#result) · [同侧参照](r47/edge_color.py) · [判读](r47/edge_trial.py) · [事后定位](r47/edge_diagnostic.py)。在研究树根目录、test 双锁内使用 Python 3.11+ 和 NumPy 离线执行。

~~~powershell
$dir = 'scripts/v5-quality/r47'
python -B "$dir/edge_controls.py"
python -B "$dir/edge_diagnostic_controls.py"
python -B "$dir/edge_trial.py" "$dir/edge_screen.json"
python -B "$dir/edge_diagnostic.py" "$dir/edge_diagnostic.json"
~~~

新增 8+3 项用例。旧例回放先复查 [#616 摘要](#r47-base)，再检查 N 的 halo:0、P 的 phase:6 和 line-sign。smooth_base、smooth_detail 是三角平滑中间结果，base、detail 是同侧传递后关、开 F。transport 记录强边、有效参照、实际传递、跨越其他强边和亮度误差。halo 是相对自身远区的新增偏离，fixed_halo 改用旧算法同列远区。诊断回放核三项分解、量化和参照距离。回放只校验已有数字和决策。

**本批已停止。** 下列只供持有原始合成证据且获准复核时使用。test 锁内读取 #616 已有 14 个冷进程的原始目录，结果须写入新的独立目录，不接受外部图像。没有本轮采集命令。

~~~powershell
python -B "$dir/edge_trial.py" "$prior/run" "$lab/screen.json"
python -B "$dir/edge_diagnostic.py" "$prior/run" "$lab/screen.json" "$lab/diagnostic.json"
~~~

<a id="r47-base"></a>

## R-47B · 基础亮度与纹理分离

[采前条件](../../docs/imaging-next/R47-BASE.md#freeze) · [结果](../../docs/imaging-next/R47-BASE.md#result) · [新图](r47/base_chart.py) · [原型](r47/separate.py) · [测量与判决](r47/base_trial.py)。从研究树根目录用 Python 3.11+、NumPy，在 test 锁内离线执行。旧图的生成器和结果不变。

~~~powershell
$dir = 'scripts/v5-quality/r47'
python -B "$dir/base_controls.py"
python -B "$dir/base_bound_controls.py"
python -B "$dir/base_trial.py" replay "$dir/separation.json"
python -B "$dir/base_bounds.py" "$dir/separation_bounds.json"
python -B "$dir/base_line.py" "$dir/separation_line.json"
~~~

预期 9+4 个新用例通过。主摘要沿用[上轮字段](#r47-shadow)，另有基底 base、完整 detail、同时过两种对照的 both、上下两侧最坏超出码数 halo、最坏位置及有符号值 witness、分块对照 tiles。N、P 的 both 各 6、5 格，两路均退回，P 另有 phase:6。追加回放检查表项、码值见证及细线交互项，不能代替从真实读回复算。

**本次已停。** 只有新准入和预算才按[原探针](#r47)构建，用 [R-46P 双锁](#r46-path)的 measure 入口同步调用第一行。其余三行只在 test 锁、获准原件可读时执行，输出名均须未使用。保持 221 个原始及监控文件完整，不提供外部图像路径入口。

~~~powershell
python -B "$dir/base_trial.py" measure "$lab/build" "$lab/run" "$gateRecord"
python -B "$dir/base_trial.py" collect "$lab/run" "$lab/summary.json"
python -B "$dir/base_bounds.py" "$lab/run" "$lab/summary.json" "$lab/bounds.json"
python -B "$dir/base_line.py" "$lab/run" "$lab/summary.json" "$lab/line.json"
~~~

<a id="r47-shadow"></a>

## R-47S · 整幅阴影保护

[采前登记](../../docs/imaging-next/R47-SHADOW.md#freeze) · [整图信号](r47/shadow_chart.py) · [两种比例映射与保护](r47/shadow.py) · [实测与代数上界](../../docs/imaging-next/R47-SHADOW.md#result)。在仓库根目录、test 锁内用 Python 3.11+ 和 NumPy。原实验使用 Python 3.15.3、NumPy 2.5.5。无需任何照片。

~~~powershell
python -B scripts/v5-quality/r47/shadow_controls.py
python -B scripts/v5-quality/r47/shadow_trial.py replay scripts/v5-quality/r47/shadow.json
~~~

第一条覆盖轴向、噪声配对、错位剪切、撤回与拒绝用例。第二条核输入、14 帧摘要和原生分派，复算四组判据及固定混合上界。两路各有 A、B，均只在 1、2 格等亮越线，3–6 格均值失配且中灰与斜坡越线。P 另触发噪声保护。[摘要](r47/shadow.json)的 `paths` 中 N 为无胶片，P 为固定印相。各格按 0–14 排列，`phase`、`cross` 仅列九个纹理区，`noise` 依次为 7−0、8−3，各向量均按 RGB、Y′ 排列。色比和上界按 1–6 排列。原生 `packed` 哈希含 alpha，CPU 候选只含小端 RGB16。回放摘要不能独立重建图像、证明采集或替代实拍。

以下仅说明原始入口。只有新批及预算获准才重建或重新采集。按[原探针](#r47)的 build 命令生成 r47，test 锁内运行原 controls 和以下首行。measure 行沿用[研究双锁](#r46-path)、同一 `CLEARROLL_STUDY_RUN`、父进程记录及原设备门槛。新建实验根内的 run 和 summary.json 在写入前须不存在。只使用生成器，不接受指定图像。最后一行在 test 锁内从完整原件复算，包括关闭、回返和直通域检查。

~~~powershell
python -B scripts/v5-quality/r47/shadow_controls.py "$lab/build"
python -B scripts/v5-quality/r47/shadow_trial.py measure "$lab/build" "$lab/run" "$gateRecord"
python -B scripts/v5-quality/r47/shadow_trial.py collect "$lab/run" "$lab/summary.json"
~~~

<a id="r47"></a>

## R-47 · 阴影调整与原有纹理

[范围和结论](../../docs/imaging-next/R47-DETAIL.md) · [图案](r47/pattern.py) · [原生入口](r47/probe.cpp) · [采集](r47/capture.py) · [判读](r47/analysis.py)。仓库根目录，Python 3.11 以上和 NumPy。以下两条可直接在测试锁内离线复核。控制用例使用自造数据。第二条逐格给出 N 无胶片、P 固定印相的原方向调制、均值变化和保护结果。输出 15 行，不将不同区域加权成总分。

~~~powershell
python -B scripts/v5-quality/r47/controls.py
python -B scripts/v5-quality/r47/analysis.py scripts/v5-quality/r47/evidence.json
~~~

有新准入时再上机。沿用下节 [R-46](#r46) 的 Windows 环境和锁内命令约定。全新专用目录，构建两条用 build，先验用 test，整批采集由 measure 双锁入口直接执行，采集成功后末项在 test 锁下汇总。不能用前批记录补齐缺格。图像输入固定为本次生成的 Bayer 数组，不提供外部图像文件选择入口。

~~~powershell
cmake -G Ninja -S scripts/v5-quality/r47 -B "$lab/build" -DCMAKE_BUILD_TYPE=Release "-DSPEKTRALAB_VULKAN_HEADERS=$headers" "-DSPEKTRALAB_GLSLANG=$glslang"
cmake --build "$lab/build" --target r47 -j 5
python -B scripts/v5-quality/r47/controls.py "$lab/build"
python -B scripts/v5-quality/r47/capture.py "$lab/build" "$lab/run" "$gateRecord"
python -B scripts/v5-quality/r47/analysis.py "$lab/run"
~~~

保留逐进程原件和监控。汇总会核对原件和帧摘要，在新目录中首次生成 `evidence.json`。只读回放传文件名，不传目录。归档的 `ideal` 与 `sensor` 分别是未裁信号和已存储信号，`stats` 为各臂分段测量。Bayer 与亮部处理按 R、G、G、B 四相位分列，其余按三个实际通道。各区域 `c` 是有符号主向差，`cross` 为正交差，`dx/dy` 是相邻绝对差均值，`flat` 为区域内逐位常量，`low/high` 是各通道 ≤0 和 ≥1 的计数（最终上限 65535）。密度、XYZ 和线性中间值达到 1 不代表剪切。新增端点按坐标比较。回放还会列出调色底图以后首次平场及各通道相对 0 档的首次调制反转。回放可重算最终判据，不能单凭摘要重建整图或复验真实设备。

<a id="r46-path"></a>

## R-46 · 50D 默认印相与统一光学

[问题、反例与结果](../../docs/imaging-next/R46-PATH.md#freeze) · [两处条件](r46/switches.py) · [设备观察](r46/path_watch.hpp) · [采集与复算](r46/paths.py)。从仓库根目录在 test 锁内用 Python 3.11+ 标准库离线执行。

~~~powershell
python -B scripts/v5-quality/r46/check_paths.py -v
python -B scripts/v5-quality/r46/paths.py replay scripts/v5-quality/r46/path_capture.json
~~~

第一条应通过十项检查。第二条从十行、四组的读回值逐通道重算。第 5 行（从 0 起）蓝通道 P = −495，第 9 行蓝通道 P = −91 且 masked 为真。应有三行共四个 reject、七个 masked、零个 clip。每次计算都验证冻结的光学先验、查表上传源、分派顺序、共有平面和回返。离线回放不能复核原始显存或签收真实照片。

**当前批次已经停止。** 下列为重建方法，重新准入后才在专用空目录执行。使用[下节](#r46)所列工具。原生目标 r46 用未修改的引擎，route 目标在构建目录编译带两处条件的 pipeline.cpp。生成器固定源码摘要，基线变化须先人工评议。不得将带路径开关的构建当成首轮采集器。各阶段均需串行独占，记录每次启动、退出、锁时和失败。前两条属 build，第三、四条属 test，最后一条仅能从 measure 启动器直接调用。

~~~powershell
$dir = 'scripts/v5-quality/r46'
cmake -S $dir -B "$lab/build" -G Ninja -DR46_PATHS=ON -DCMAKE_BUILD_TYPE=Release "-DSPEKTRALAB_VULKAN_HEADERS=$headers" "-DSPEKTRALAB_GLSLANG=$glslang"
cmake --build "$lab/build" --target route -j 4
python -B "$dir/study.py" refs "$lab/build" "$lab/refs"
python -B "$dir/controls.py" "$lab/refs/ref.json" -v
python -B "$dir/paths.py" measure "$lab/build" "$lab/run" "$lab/refs" "$gateRecord"
~~~

本批 Windows 启动器在每项开始前按序非阻塞取得 `Local\ClearRollImagingStudy` 和 `Local\ClearRollR46Print` 两个互斥体，任一不可用即停，退出和排空后逆序释放。输出和缓存定向到独立实验根。measure 启动器将唯一任务标识写入子进程环境 `CLEARROLL_STUDY_RUN`，并在新文件 `$gateRecord` 写 ASCII JSON，字段 `run` 为同一标识，`pid` 为持锁启动器的进程号，`kind` 为 `measure`。使用真实解释器，不经过改变父进程的跳板。采集器检查活动记录与两把锁，再按原门槛逐次准入。全批成功才在新目录生成 `capture.json`。不得复用旧目录、替换失败格或仅凭离线回放放行。

<a id="r46"></a>

## R-46 · 光学印相的材料与滤色

[假设、停止条件和结果](../../docs/imaging-next/R46-PRINT.md) · [冷进程](r46/probe.cpp) · [采集与判读](r46/study.py) · [准入反例](r46/controls.py)。在研究树根目录运行，Python 3.11 以上。离线复算不需要真机。首项用人为构造的像素验证拒绝条件，次项只读取已收录的合成数字，输出十行，按输入顺序逐块列出差值和判定。离线复算不能重新签收设备。

~~~powershell
python -B scripts/v5-quality/r46/controls.py scripts/v5-quality/r46/capture.json -v
python -B scripts/v5-quality/r46/study.py replay scripts/v5-quality/r46/capture.json
~~~

获准新一轮才采集。Windows 单张 NVIDIA 显卡，CMake 3.25+、Ninja、MinGW-w64、Vulkan 头文件和 glslang。下列为各锁内的同步子命令。预先指定专用空目录 `$lab`、工具路径 `$headers`、`$glslang` 和独占记录 `$gateRecord`。构建用 build 锁，CPU 参考和拒绝用例用 test 锁，最后一条必须由持有两把设备锁的 measure 入口直接调用，传入其活动记录。不要在终端裸跑真机或嵌套加锁。每项检查零退出再继续。记录应包含当前启动器 PID、与子进程环境一致的任务标识和 measure 模式，见 [owns_gate](../../engine/tests/imaging_next/raw01_monitor/resource_watch.py)。

~~~powershell
cmake -G Ninja -S scripts/v5-quality/r46 -B "$lab/build" -DCMAKE_BUILD_TYPE=Release "-DSPEKTRALAB_VULKAN_HEADERS=$headers" "-DSPEKTRALAB_GLSLANG=$glslang"
cmake --build "$lab/build" --target r46 -j 4
python -B scripts/v5-quality/r46/study.py refs "$lab/build" "$lab/refs"
python -B scripts/v5-quality/r46/controls.py "$lab/refs/ref.json" -v
python -B scripts/v5-quality/r46/study.py measure "$lab/build" "$lab/run" "$lab/refs" "$gateRecord"
~~~

保留独占回执和每个子目录的监控记录、参数、分段像素和绑定。单元内逐像素比对后只收录每行首像素。全批通过才写 `run/capture.json`。其中 `refs` 为 CPU 先验，`frames` 按 FDEXF、FXEDF、FDXE 排列，最后四次不插探针。读回的光谱、曲线、扫描缓冲与预期按 FP32 字节摘要核对，相同才允许计分。输出的 `delta` 与 `first` 前五项依次是 D−F、E−D、X−F、E−X、E−F，差值另附第六项交互。未超线的异号也保留两个原始差距。RGB16 取自 GPU 的 RGBA16 封装，逐像素核对不透明通道后省略 alpha。

<a id="warning"></a>

## 已知后台占用、异常驻留和累计增长

[结论与判据](../../docs/imaging-next/R05-WARNING.md) · [采集](warning_run.py) · [离线核对](warning_review.py) · [模拟反例](test_warning.py)。在研究根目录、测试锁内执行，使用 Python 3.11 以上、NumPy 和 tifffile。第一项无设备依赖。第二项需本机同批的 `baseline.json`、`measure.log`、`resources/io/sRGB.icc` 及完整 `batch/`，只读合成图和记录。

~~~powershell
python -B -m unittest discover -s scripts/v5-quality -p 'test_warning.py'
python -B scripts/v5-quality/warning_review.py $lab
~~~

- 历史准备沿用[合成实验的运行目录](#cpu)，用同一产品提交独立构建并核对资源。先由 [fixture](cpu_trial.py) 生成 `synthetic.dng`，备齐本次构建的 `runtime.json`，再在测试锁内运行 `python -B scripts/v5-quality/warning_run.py --lab $lab --prepare` 冻结清单。与 CPU 专项的准备入口不同，此处只冻结已有合成输入。
- 已结束的单次测量仅由共享测量锁直接启动 `python -B scripts/v5-quality/warning_run.py --lab $lab --active $active`，外层锁的获取、释放两条 JSON 回执存为 `measure.log`，子进程进度另存。必须用全新目录，独立的 CUDA 上下文只由守护进程持有。采集程序复用原冷开、五点入场和排空，不读取实拍，不支持补组或解除保护。
- 回放需同时核验采集版本与运行清单。退出成功表示三组完整、进程和受控分配可核对、像素一致。另看 `contrast.hit` 是否同时覆盖前 5 秒和 B 入场五点，`above/samples` 判断整个 30 秒窗，`card_restored` 只指 A2 入场峰是否回到 A1 峰加 128 MiB 内。缺组或保护失败时不得当作有效成功对照。[原三批与持有者回放](#split)独立保留。

<a id="split"></a>

## 整卡余量与宿主回收分项复算

[判读边界与结果](../../docs/imaging-next/R05-VRAM.md#split)。仅研究离线诊断。[合成反例](test_recovery_study.py)使用临时目录和模拟读数。第二条由持有原始证据的研究主控在本机运行，沿用 Python 3.11 以上、NumPy、tifffile。四个参数按顺序指向首批、第二批、第三批交叉以及显存专项的本地实验根目录，每个目录下包含 `batch/` 和相应的锁回执。

~~~powershell
python -B -m unittest discover -s scripts/v5-quality -p 'test_recovery_study.py'
python -B scripts/v5-quality/recovery_study.py --x1 $first --x2 $second --x3 $third --control $vram
~~~

- [复算脚本](recovery_study.py)先验证版本、设备、源样本身份和各批原回放结论。首批 `gate.log` 同时记录守护进度与锁事件，其余批次使用 `measure.log`。原回放会读取本地首端 RGB 和对照像素，不开启宿主或 RAW，不写回批次。仅输出汇总，原始记录留本机。
- 成功退出 0 仅表示四份记录复核和汇总完成。三批交叉仍须拒收，`history` 三个 `next_entry` 均为空。第二、三批 `fresh` 应为 8、9，`hypothetical_slack_range` 分别为 384–411、303–362 MiB。`relative_slack_range` 为回落上限减整卡值，负数表示超线。第三批 `tail_instances` 包含迟到点，`job_scans` 排除入场扫描，余量只取窗内新点。
- `controls.C_while_held` 单列空白退出至缓冲释放之间的完整采样。只有通过原批全程复核、确有后一组五点的 C、A1、B1、B2 才给出 `next_entry`。缺证或原结果不符退出 2。该工具不接入在线采集，不能签发下一批许可。

<a id="vram"></a>

## 显存回收与进程归属

[实验范围与判据](../../docs/imaging-next/R05-VRAM.md)。在研究树根目录运行，使用 Python 3.11 以上、NumPy 和 tifffile。回放不启动设备或图像宿主，不打开相机原片。第二条命令需要完整本地记录和该批的预览像素。

~~~powershell
python -B -m unittest discover -s scripts/v5-quality -p 'test_vram.py'
python -B scripts/v5-quality/vram_review.py $lab
~~~

- [校验和工作进程](vram_trial.py)按 C、A、B、B、A 串行运行。C 是 CUDA 已知分配和一名空白子进程。A 为单独空白进程。B 复用原版预览入口并在关闭前补足存活时间。只在测量锁内由[主控](vram_run.py)启动，禁止直接运行工作进程或把这一批当成输出交叉的一部分。
- [进程计数](vram_meter.py)复用现有 Windows PDH 读取器。单卡监测先按设备 UUID 对上 Windows LUID 和物理节点。在同一点的两侧核对 PID、创建时刻及存活状态。只有采样前后均存活才算在世，实例缺失保持空值。背景进程使用组内临时序号，不能据此认定具体应用或合计显存。
- [只读回放](vram_review.py)要求批次清单、两段空载记录、各组的进程身份、监测序列、目标回执、退出与排空检查、两组预览像素、完成记录及独占锁回执。退出 2 表示拒收。退出 0 仅表示核对通过，仍须分别看 `matched` 的时长匹配和 `shadow_reject` 的旁路超线是否成立。C 的三组数值依次是分配者专用、适配器专用和整卡 MiB。进程曲线不加总、不抵扣。
- 复建限另获预算的批次。用核对过的 #509 原版生成独立 `$lab`，包括 `bin/clearroll-host.exe`、`engine/tests/host_smoke.py`、`resources/` 与 `CMakeCache.txt`。Windows x64 的共享测量锁直接启动 `python -B scripts/v5-quality/vram_run.py --lab $lab --active $active --source $source --prior $prior`。后两项是只读的获准副本与 #509 原批目录。把外层标准错误完整保存到 `$lab/measure.log`，标准输出另存。本地保留 `$lab/batch`，不写入旧批或上传任何原始记录。

<a id="cpu"></a>

## CPU 短峰与画质专用准入

[本轮结果、冻结条件与适用范围](../../docs/imaging-next/R05-CPU.md)。只做 CPU 干预，不选取变换探针、不重开相机样片。下方的分端交叉采用同一画质准入，不注入负载。使用 Python 3.11 以上、NumPy 和 tifffile，以下命令在研究树根目录执行。项目动态命令按原约定经共用排他锁及项目双锁串行执行。

~~~powershell
python -B -m unittest discover -s scripts/v5-quality -p 'test_cpu.py'
python -B scripts/v5-quality/cpu_review.py $lab
~~~

[复核脚本](cpu_review.py)需要同一个本地实验目录下的 `baseline.json`、`measure.log`、`resources/io/sRGB.icc` 和完整 `batch/`。它只读原记录、三端像素及 ICC。退出 0 要求 `entry_contrast` 和 `request_contrast` 都成立。退出 2 表示证据缺失、保护条件或同端等价验证失败，退出 3 表示像素核完但至少一项负载对照没有命中或控制被污染。脚本不会掩盖原守护先于干预越线的情况。独立核对实际构建身份、私有 Job、测量锁释放与设备所有权。

### 复现约定

本批已结束，无须重采。未来获准做不同负载研究时，先冻结新输入、判据、设备和时间上限。历史实验按以下约定准备。

1. 在工作树外的全新目录放置原版 `bin/clearroll-host.exe`、同产品提交的 `driver/host_smoke.py`、`CMakeCache.txt` 和完整 `resources/`。沿用 [#507 构建](../../docs/imaging-next/R05-CROSS.md#冻结与复核)。本批 `runtime.json` 从该次构建清单选取上述三份文件及全部资源的 SHA-256，键为前述相对路径，资源统一用 `assets/` 代替 `resources/`。只保留本机，不在命令或仓库内传入相机素材。
2. 在测试锁内运行 `python -B scripts/v5-quality/cpu_run.py $lab --prepare`。从 [WP3I](../../engine/tests/wp3i_fixtures.py) 生成一张合成 DNG，并冻结采集、监测、输入和构建清单。 [守护脚本](cpu_run.py)只允许 Windows 测量锁直接启动 `python -B scripts/v5-quality/cpu_run.py $lab --active $active`，要求批次目录尚不存在。把测量锁外层的标准输出原样保存为本地 `measure.log`，不能在失败后拼接或覆盖。
3. [每个宿主](cpu_trial.py)使用独立的设置和缓存，按预览、打样、导出做两轮。脉冲按[计数和干预脚本](cpu_pulse.py)同步释放，B 只在入场，C 只在首次预览请求。以各线程真实工作区间、CPU 时间、连续计数及原监控读数核对时窗。计数器缺失不得填零。质量专用入口不允许提取性能结论。

<a id="cross"></a>

## 50D + 2383 分端冷开

本项对应[预先冻结的顺序](../../docs/imaging-next/R05-REVIEW.md#next)和[四次独立的交叉记录](../../docs/imaging-next/R05-CROSS.md)。以下命令在研究树根目录运行，需 Python 3.11 以上、NumPy 和 tifffile。第一条只用合成夹具。第二条只读一批本地回执，若采到像素，会访问该批私有的 RGB 和线性参考文件。两条都不读取相机原片或启动产品宿主。

~~~powershell
python -B -m unittest discover -s scripts/v5-quality -p 'test_cross*.py'
python -B scripts/v5-quality/cross_review.py $batchDirectory
~~~

- #507 的原目录没有 `admission`，应退出 2，提示 `rejected idle_1_sample_6_cpu_load_breach`。冻结的采集提交原报 `rejected idle_sequence`。原六格、历史交叉和任何计时任务均不套用新规则。
- 第二批清单使用 `admission=quality_only_cpu_observed_v1`。两段空载和各端连续五点仍要求 CPU 数值有效，0 至 100% 均记录。GPU 仍须低于 40%。每点标记 `quality_only` 且禁止计时结论。持续负载或竞争另核可比性。所有旧保护继续生效，退出后在两次回落和末点之间增加一次显存复核，检查私有 Job 只余守护。启动前还须有超过 8 GiB 可用磁盘。
- 第二批在首个预览进程排空时被拒。冻结版退出 2，提示 `rejected ValueError`。补充只读诊断后仍应退出 2，提示 `rejected process_1_drain_timeout idle_peak_mib=2331 limit_mib=2459 fresh=8 min_excess_mib=6 last_s=4.572866 stop_s=5.065735`。排除两条退出码确认后才数新点。终止标记不含遥测值。回放在保护失败处即停止，不能替代首端的单独核对。
- [第三批](../../docs/imaging-next/R05-CROSS.md#tracked)使用 `admission=quality_only_process_vram_v2`。在第二批保护上增加[进程采样](vram_meter.py)与[回放核对](vram_trace.py)。清单记录同卡 LUID。每端以 `worker.json`、`target.json`、`scans.json` 绑定进程身份与退出扫描，监测行同时核对清单、端点和当时已知的进程。至少两个连续正读数须完整落在宿主在世时段内。原版和观察版均不补时、不额外分配测试缓冲。
- 第三批冻结版退出 2，报 `rejected ValueError`。补充诊断后同一原目录仍退出 2，应见 `rejected process_1_drain_late limit_mib=2486 in_time=9 min_excess_mib=28 late_mib=2409 late_s=5.102867 host_peak_mib=496.738 tail_instances=0 adapter_drops_mib=58.515625,105.019531 matching_slots=1/45`。须保留原始锁回执、首端像素和清单，不需要原图。此诊断仅用于拒收。要求末点开始读取时已超时，之前所有新点均超线，锁以 2 释放且没有接续采集。
- `matching_slots` 事后统计本端所有采样均有有效读数的匿名列。仅在末三点的两次适配器变化均为下降时，逐列比较未舍入差值。分子为两次均精确匹配的列数。不能据此识别具体应用或扣减整卡余量。

- [第四批](../../docs/imaging-next/R05-CROSS.md#quiet)使用 `admission=quality_only_startup_span_v3`。保留第三批全部保护。两段首次空载合并，按整卡最大值减最小值检查一次，再计入首端已采五点复查。恰好 128 MiB 可继续，超过即拒绝。在两窗后超线应无首端目录，在首五点后超线应无工作进程和像素。回放退出 2，分别提示 `idle_span` 或 `entry_span`。末尾的 `startup_span` 标记不算采样。旧三批按原策略回放，不补记新准入。
- 已完成的第四批需在批次目录同级保留 `preflight.json` 和 `measure.log`。完整回放退出 0，六行的 `changed` 依次为 7824335、7824335、0、0、7824335、7824335。回放还会逐代核对各端与指定原版方向的一致性，只看非零数或绝对差不足以确认反转。
- 测量锁的标准错误单独原样写到批次目录同级的 `measure.log`，标准输出另存。完整批回放用清单中的启动时间、进程和任务名核对取得及释放，要求退出 0 且总占锁不超过 1800 秒。失败批另核测量锁和退出原因。不得改写旧回执、拼批或把未采集计为零差。另核输入许可、构建、资源和现场占用。

### 重建与证据归属

重新使用前先确认[重启条件](../../docs/imaging-next/R05-CROSS.md#何时重启)。下列是一次获准批次的复现约定，不会自动启动下一批。

1. 在工作树外用 `git archive 1340567bb2bf1bd35ad4178f71be42344105ffc3` 提取 `engine`、`CMakeLists.txt`、`desktop/package.json` 和 `assets/DI`。在独立目录准备编解码器、镜头库、LibRaw、Vulkan 头文件和 glslang。核对 libheif 的静态库引用也在副本内。按[冻结选项](../../docs/imaging-next/R05-CROSS.md#冻结与复核)用 Ninja 构建 `clearroll-host` 目标，另存原版。保存生成的 `CMakeCache.txt` 和 `build/engine/resources`。
2. 仅对该一次性源码副本运行 `python -B scripts/v5-quality/cross_probe.py $isolatedProductRoot`。工具拒绝 Git 工作树、链接和不符的源文件。复用相同构建配置和资源，增量构建宿主，另存观察版。用 [instrument](cross_probe.py) 从产品归档重算生成文件，确认与编译输入逐字节一致。核对实际表、着色器、ICC、驱动和宿主。构建与设备测量分别排他，二者错开。
3. 测量前在批次目录同级独立冻结 `preflight.json`。其中 `files` 为 [identity](cross_run.py) 对已核对的输入、两个宿主、脚本、资源和配置生成的完整映射，`device` 和正整数 `luid` 为事前确认的设备身份。第四批沿用第三批的同卡记录。采集和回放都逐项核对，不能从事后结果倒填。[守护入口](cross_run.py)仅接受 Windows 测量锁的直接子进程。参数 `--active` 为锁记录，`--product` 为上述副本，`--source` 为获准的 ARW 副本，`--plain` 和 `--probe` 为两版宿主，`--resources` 和 `--cache` 为共用资源目录与配置文件，`--out` 为新的、独立的本地批次目录。均用绝对路径。必须先核在途任务、设备与材料归属。一次独占只运行一批，超线、身份变化或缺证即停。原目录封存。
4. [单端采集](cross_cell.py)按批次、步骤、端点、进程和代次绑定两次输出。原版两端为方向基准。后五组在 Vulkan 分派点留存实际变体，命中缓存时还须追溯本进程的首算。每次核实同一线性帧及预期方向的全部 RGB16 通道。去除覆盖仅发生在新进程。关闭进程或释放测量锁均不能算作已验证像素撤回。
5. [本地回放](cross_review.py)重读两段空载、逐端监控、宿主时窗、请求与探针回执，复算像素和各组差异。与旧六格只共用底层采样和像素检查。禁止重排请求套用合成判读器。输入、衍生像素、设备标识、原始记录和私有摘要均留在本机，Git、CI 和评审仅使用合成用例及脱敏统计。

## 只做离线研究

在研究树根目录执行。以下命令沿用 Python 3.11 及以上环境，只依赖标准库与仓库文件，无需安装产品或提供样片。

~~~powershell
python -B scripts/v5-quality/output_study.py
python -B scripts/v5-quality/print_study.py
python -B -m unittest discover -s scripts/v5-quality -p 'test_*_study.py' -v
~~~

[A](../../docs/imaging-next/R05-OUTPUT.md) 穷举整数降位，用两个虚构像素检验交叉对照。[B](../../docs/imaging-next/R05-PRINT.md) 读取固定版本的材料目录，用合成状态检查换片和首笔的比较条件。两者都不接收现场采集数据。实拍要另核帧归属、实际分派、误差与撤回，见 [C](../../docs/imaging-next/R05-REVIEW.md)。

<a id="style-draft"></a>

### 持锁时强停并冷启动恢复

[结果、手改保护和停止条件](../../docs/imaging-next/R05-STYLE-EXIT.md#crash)。这一轮会真实终止独立的桌面测试进程。只在 Windows x64 本机独占窗口中运行，先确认没有其他 ClearRoll 实例或并行构建。使用仓库外全新目录和获准样片副本。以下每一步构建及每次实测都通过本机设备互斥门禁执行。不要在日用程序、真实图库或原片目录运行。

1. 准备 Windows Python 3.12+、Node 26（含 `node:sqlite`）、对应 npm 锁文件、Rust 及 Tauri 构建环境、单块 NVIDIA 显卡和 NVML。产品固定为 [#525 合入提交](https://github.com/Markhhyu/ClearRoll/commit/3abfa34a195af0234ff8aebcb842cb90118894ab)。将同版真实 Vulkan 宿主和配套引擎资源放入 `$Lab/host`。构建和测试缓存、临时目录均放在本次独立目录。
2. 分别在两个空目录导出该提交的 `desktop assets scripts engine/resources_product license` 为 `product.tar`，按 UTF-8 解到同级 `product/`。在研究仓库运行下面的挂载命令。脚本核对固定文件内容，拒绝直接修改检出树。[候选](crash_draft/probe.rs)只对带测试标记的单照片副本生效。控制组只加持锁暂停和关窗计数。
3. 在两份提取目录的 `product/desktop` 各执行 `npm ci`、`npm run build:web`，再设置各自 `CARGO_TARGET_DIR` 为对应目录的 `rust`，运行 `cargo build --locked --manifest-path src-tauri/Cargo.toml --bin clearroll --features tauri/custom-protocol`。复制控制组的 `rust/debug/clearroll.exe` 和 `WebView2Loader.dll` 到候选目录 `$Lab/control`。候选保留原位，不打安装包。
4. 用新建的测试作品生成完整旁车，去掉路径、来源及运行时修订等私有信息。将两份旁车对象分别存为 `A.raw` 和 `B.raw`，写到本机 `$Seed`，A 为合成色卡的 50D、2393、放相 +0.75，B 为授权 A7 IV 副本的 50D、2383、放相 +1.25。基线为整幅零旋转，手动固定片边种子，须已有日期与片边的整幅联动构图。用 [控制器](crash_draft/controller.cjs)的整对象判据预检。没有许可或匹配的输入时保留缺项。
5. [单次启动器](crash_draft/run.py)逐次新建子目录、复制样片和测试配方，绑定专属 Windows 作业后才准许控制器启动应用。使用测试桥的本机动态端口，设置独立数据目录、WebView2 与用户缓存。每次限 160 秒，准入前连续 24 点每点间隔 250 毫秒。只结束这一组新建的应用，失败停批，原记录保留。关窗测试、合成强停和实拍强停分别报告。

~~~powershell
$Study = "scripts/v5-quality/crash_draft"
python -B "$Study/mount.py" "$Control/product" --control
python -B "$Study/mount.py" "$Lab/product"
~~~

分别完成两个构建，再从研究仓库逐项复验。

~~~powershell
python -B "$Study/run.py" $Lab before $Seed $Chart
python -B "$Study/run.py" $Lab after $Seed $Chart
~~~

`$Chart` 只能是隔离合成 PNG。其余时点用 `control`、`instant`、`ack`、`published`、`restore`、`rival`、`newer`、`source` 替换 `before`。`source` 会用等字节副本替换实验中的合成图，只许合成组。实拍另用获准 ARW 副本，不改变原始文件。核对 `steps.jsonl`、入场和退出计数、SQLite 完整性、草稿代次及整份旁车。日志、路径、原文件、数据库和派生文件都留本机。

<a id="draft-stream"></a>

### 连续调整和末笔落盘

沿用[持锁强停](#style-draft)的候选构建、专属目录与设备互斥，每轮使用同一构建的完整进程组。只测新建单张、单编辑流，旧保存仍持锁。先看[判据和实测](../../docs/imaging-next/R05-DRAFT-LATENCY.md)，再查[输入与队列](crash_draft/stream.cjs)、[回放](crash_draft/analyze.py)和[故障对照](crash_draft/stream.test.cjs)。以下每次桌面启动均须分别经本机共享门禁，在外部保存一次独立、按时间排列的完整门禁日志，包括启动器标准输出。

~~~powershell
node --test "$Study/stream.test.cjs"
python -B "$Study/run.py" $Lab each_normal_0 $Seed $Chart
python -B "$Study/run.py" $Lab merge_normal_0 $Seed $Chart
~~~

首段按上面顺序各执行一次，再逆序各执行一次，得到 ABBA。固定模式由三部分组成，`each` 逐笔，`merge` 仅替换未发送的一份。`normal` 无等待，`slow` 在原生登记前加 35 ms。末尾 `0` 或 `100` 是收到最后一次调参回复后到调用强停的计划等待毫秒数。四次为一段，时间和输入一致，遇失败停段，保留记录，禁止用零散结果补齐。连续使用相同素材的反序段，实拍另列。每组先核对 24 点 CPU、GPU 均低于 40%，显存和退出检查沿用上节。

~~~powershell
python -B "$Study/analyze.py" $Log1 $Log2 $Log3 $Log4
~~~

`$Log1` 等为与各自试验子目录同级的外部门禁日志。每段记录四个不同的目录。可在后面再传同素材同速度、另一种强停计划的四份完整日志。输出以毫秒计，三项分布按中位数、最近秩 P95、最大值排列。间隔计数按总数、至少 33 ms、至少 50 ms 排列。读回区间和实际强停区间分开报告。数据库忙时单独记录，无读数不得当作未写入。所有过程文件和输入只留本机。

<a id="draft-slider"></a>

### 曝光滑块拖动与松手强停

接续[末笔落盘](#draft-stream)，沿用固定版本候选桌面和宿主。一次构建覆盖全部手势，仓库外每次新建目录，先检查设备和共享互斥。使用同一合成色卡副本和种子，新建 PV2 作品。保持旧自动保存暂停，右栏进入 Grade。启动器会操纵这一份 WebView 的真实输出曝光滑块，不要操作试验窗口。原始材料、时序和数据库只留本机。

~~~powershell
python -B "$Study/run.py" $Lab slide_fit_ab $Seed $Chart
python -B "$Study/run.py" $Lab slide_zoom_ba $Seed $Chart
~~~

每次命令分别通过共享设备门禁运行，在 `$Lab` 下保存一次独立的完整门禁日志。A 临时关闭捕获，B 仅合并未发快照。一组内依后缀顺序测两次拖动，各自从 +0.6875 开始，松手后观察更新。第三次独立开启合并，松手后立即强停。全程用同一台真实桌面，均通过测试桥准备初态，测量段只用鼠标事件。准入、失败停段和进程排空同上节。

- 首段依次为 `slide_fit_ab`、`slide_zoom_ba`、`slide_zoom_ab`、`slide_fit_ba`。次段为 `slide_zoom_ab`、`slide_fit_ba`、`slide_fit_ab`、`slide_zoom_ba`。计划输入间隔 16 ms，以实际事件为准。
- 较慢对照为 `slide_paced_ab`、`slide_paced_ba`、`slide_paced_ba`、`slide_paced_ab`，仍放大两倍，计划间隔 80 ms。四次一段，按取得独占锁的顺序提供日志。
- 放大快速反序复验另成一段，依次使用 `slide_zoom_ab`、`slide_zoom_ba`、`slide_zoom_ba`、`slide_zoom_ab`。用这一段的四份日志单独回放。

~~~powershell
python -B "$Study/slide_report.py" $Log1 $Log2 $Log3 $Log4 $Log5 $Log6 $Log7 $Log8
python -B "$Study/slide_report.py" $Slow1 $Slow2 $Slow3 $Slow4
~~~

[手势控制器](crash_draft/slide.cjs)记录真实按下、移动、松手及编辑代次。[回放](crash_draft/slide_report.py)独立重算指针位置对应的曝光，检查帧事件、登记、旧旁车和恢复。分布按样本量、中位数、最近秩 P95、最大值、≥33 和 ≥50 ms 次数输出。首个宿主呈现限定为松手后共同的 700 ms 窗口。[实测和限制](../../docs/imaging-next/R05-DRAFT-SLIDER.md)包含对照范围与结论。

<a id="undo-refresh"></a>

### 撤销后快速再拖，核画布与最后一次松手

接续[确认时机](#draft-decision)，沿用其中的完整固定产品归档、隔离环境、构建、独立宿主和原生测试程序。只在全新实验目录中把挂载命令换成 `python -B "$Study/refresh_mount.py" "$Lab/product"`，不要重复挂载。控制脚本从研究工作树运行。只用合成色卡和对应种子。每次构建、测试和测量都走设备门禁。保留输入副本、完整日志、轨迹和数据库在本机，禁止把实验库用于用户照片。

**无独显诊断。** 需要本机 Edge 支持 SwiftShader。使用隔离的无头浏览器，页面请求由内存夹具提供，校验软件适配器。先构建上节的 `storage.exe`。在干净的进程环境中分别执行两次，每次把首行目录名拼到 `$Lab` 下，传给回放器。第二次只跑故意延迟临时回执的两例。

~~~powershell
$env:W14_DELAY_PREVIEW = '0'
node "$Study/software.cjs" $Lab $Seed $Chart
python -B "$Study/refresh_report.py" $SoftwareDirectory
$env:W14_DELAY_PREVIEW = '1'
node "$Study/software.cjs" $Lab $Seed $Chart
python -B "$Study/refresh_report.py" $DelayedDirectory
~~~

第一组按原等待、提前准备、提前准备后失效、原等待后失效运行。正常组每次 25 个输入，核对每个成功提交的中心区域读回与同值重绘。失效组只查输入、绘制记录和冷启。第二组第 20 个临时值已写，回执扣至松手后。预期原等待组只提供第 20 个临时值，提前准备并保护末笔的组提供第 7 代最终编辑。重开前核旁车不变，明确恢复后再次冷开。

**状态测试。** 在挂载副本的 `desktop` 目录完成 `npm run check`，再把本目录下的 `crash_draft/refresh_state.test.ts` 和 `crash_draft/refresh.cjs` 复制进该副本的 `src/state/`，执行 `npm run test -- src/state/refresh_state.test.ts`。这两份测试文件只供 Vitest 使用。主机和保存均为替身，验会话逻辑、撤销重做、零绘制松手以及换流保护。

<a id="undo-desktop"></a>

**完整桌面复验。** 准入、强停和清场沿用上节。逐项执行 `python -B "$Study/run.py" $Lab refresh_eager_pixels $Seed $Chart`，将模式换成下列名字。用 `python -B "$Study/refresh_report.py" $Log` 回放单例，计时段需一次传齐四份门禁日志。

- `refresh_base_pixels`、`refresh_eager_pixels` 核正常拖动中心区域、末帧和冷启。读回组不签性能。
- `refresh_base_zoom`、`refresh_eager_zoom` 在第二拖第 20 个输入后实际切到两倍。失效前须有绘制，失效后仍有输入。原方案应能复现漏登记，候选应只提交一次。另以 `refresh_base_cancel`、`refresh_eager_cancel` 检查取消后再拖。
- 关闭读回，按 `refresh_base_time`、`refresh_eager_time`、`refresh_eager_time`、`refresh_base_time` 计时。任一失败立即停段。记录从撤销到再拖的实际间隔、首个线性提交、最长间隔、遗漏位置、末笔回执和排空。没有完整段不得拼接。

[实测范围、反例与继续条件](../../docs/imaging-next/R05-UNDO-REFRESH.md)。旧实验的控制文件按当时提交回放。

[桌面补验](../../docs/imaging-next/R05-UNDO-DESKTOP.md)以 `5ab58fd1` 回放首批色卡。此后的 RAW 像素组只把排空后的参考等待改为 4000 ms，色卡仍为 1350 ms。传入获准的 ARW 副本替代色卡，计时和缩放组都不等参考。缩放须在第 20 个位置后切换，至松手保持两倍，最后 5 个位置失去线性更新。若第 20 点仍未绘制，停在反例条件不足，不能签收该项。

普通像素回放遇到整段没有线性更新仍应失败。仅此情况另跑 `python -B "$Study/refresh_report.py" --no-linear $Log`，须标明 `failure`，仍核首尾参考、25 个遗漏、普通末帧与冷启。命令成功表示该负例已复现。计时结果中 `screen.inputs`、`screen.knob`、`screen.lag` 依次为第二拖输入间隔、控件属性更新和成功线性绘制相对输入的耗时。各数组依次为数量、中位数、P95、最大值、至少 33 和 50 ms 的次数。空数组表示无样本。

<a id="raw-gap"></a>

### 实拍 RAW 撤销后首帧与输入间隔

[研究记录](../../docs/imaging-next/R05-RAW-GAP.md)沿用上节设备门禁和隔离。用固定产品 `3abfa34a` 的全新副本，将挂载入口改为 `python -B "$Study/gap_mount.py" "$Lab/product"`，它已调用前两层挂载。重新构建前端和带嵌入资源的桌面，勿混用上一轮程序。仅用本地已获准的公开 ARW 副本，按上节配置宿主和各环境变量。不得在产品工作树运行挂载。

以下每条桌面命令须**分别**通过设备互斥门禁执行并保留完整日志。每次自动创建独立试验目录，任一失败即停止该段。首组按 A、B、B、A 执行，随后另跑两例像素组。

~~~powershell
python -B "$Study/run.py" $Lab refresh_eager_time $Seed $Raw --gap full
python -B "$Study/run.py" $Lab refresh_eager_time $Seed $Raw --gap reuse
python -B "$Study/run.py" $Lab refresh_eager_time $Seed $Raw --gap reuse
python -B "$Study/run.py" $Lab refresh_eager_time $Seed $Raw --gap full
python -B "$Study/run.py" $Lab refresh_eager_pixels $Seed $Raw --gap full
python -B "$Study/run.py" $Lab refresh_eager_pixels $Seed $Raw --gap reuse
~~~

用 `python -B "$Study/gap_report.py" $A1 $B1 $B2 $A2` 回放完整计时段，另以同一命令传像素组的两份门禁日志。保留 `full` 全段和 `inside` 实际反拖内的分段，均为毫秒。原生计时嵌套在页面等待中，不重复累加。无绘制时不能用注册时间替代首帧。像素组另外核两进程参考画面逐字节相同。用 `python -B "$Study/gap_guard.py"` 以 rustc 独立核对编号不符、内容变化、缺少前件等合成反例。旧版控制文件须按原提交回放。

<a id="raw-release"></a>

### Release、图像交付和调试连接

[研究记录](../../docs/imaging-next/R05-RAW-RELEASE.md)沿用[实拍分段实验](#raw-gap)的产品版本、原生宿主、挂载、设备互斥和 24 点准入。隔离桌面只挂载一次。固定同一份宿主、前端和锁文件，确认没有覆盖 Cargo profile 的环境变量。在副本的 `product/desktop` 执行以下构建。需要本地离线依赖和独立输出目录，无需生成安装包。

~~~powershell
$env:CARGO_TARGET_DIR = "$Lab/rust"
$env:CARGO_INCREMENTAL = "0"
npm ci --offline --no-audit --no-fund
npm run build:web
cargo build --locked --offline --jobs 5 --manifest-path src-tauri/Cargo.toml --bin clearroll --features tauri/custom-protocol
cargo build --locked --offline --release --jobs 5 --manifest-path src-tauri/Cargo.toml --bin clearroll --features tauri/custom-protocol
~~~

每例另开门禁并保存日志。用以下单例模板按表中顺序替换选项。两组窗口消息只发往本次启动的前台测试程序及其唯一匹配视口，不改焦点和系统指针。关闭其他测试程序，运行中不碰鼠标键盘。任何门禁或执行失败即停批。只能用完整新组重测，不能补尾或挑两次凑成反转。

~~~powershell
python -B "$Study/run.py" $Lab refresh_eager_time $Seed $Raw --gap full --profile release
python -B "$Study/run.py" $Lab refresh_eager_time $Seed $Raw --gap full --profile release --window detached
python -B "$Study/run.py" $Lab refresh_eager_pixels $Seed $Raw --gap reuse --profile release
~~~

| 回放组 | 按顺序传入的独立门禁日志 |
|---|---|
| `timing` | 调试完整、Release 完整、Release 复用、Release 复用、Release 完整、调试完整。调试用 `--profile debug`，复用用 `--gap reuse` |
| `window` | Release 计时。A 完整且保留连接、B 完整且断开、C 复用且断开，顺序 A B C C B A。保留连接用 `--window attached` |
| `interrupted` | 仅对停批前 A B 做诊断。不得当成完整组 |
| `single` | 独立断连组停在第 1 例时，只核该例 B，不能签反转 |
| `detached` | 独立 Release 窗口组 B C C B，四次均断开 |
| `pixels` | Release 独立像素组，完整、复用各一次，无窗口参数 |

约两分钟复核使用本次研究提交、原门禁日志、各自独立目录和构建程序。示例为 `python -B "$Study/release_report.py" timing $D1 $R1 $H1 $H2 $R2 $D2`。其他组替换组名和全部日志。先人工核对完整门禁清单，确保没有跳过停批或复用上组样本。脚本核三次进程的文件摘要、阶段顺序、宿主、完整接收或丢点、松手保护和重开。窗口组记录断开覆盖范围和物理像素舍入，`complete=false` 表示丢点，`lost` 是没收到的投递序号，`undrawn` 是收到但没画出的序号。无首帧时 `first` 为空，`fallback` 只能证明补交。即使回放正常结束，丢点或零绘制仍是失败证据。原始图像、像素、标识和摘要均留本地。

<a id="raw-register"></a>

### 注册后的逐点拒绝原因

[研究记录](../../docs/imaging-next/R05-RAW-REGISTER.md)固定产品 `3abfa34a`，沿用[上节](#raw-release)隔离目录和门禁。旧日志按采集时的研究提交核对。所有脚本开启断言，实拍路径和像素只留本地。

1. 准备两份独立的产品副本。在其中一份先执行 `python -B "$Study/gap_mount.py" "$Lab/product"`，再执行 `python -B "$Study/register_mount.py" "$Lab/product"`，按上节编译正式前端和 Release 程序。另一份保留原版。两份都用各自的 `desktop/node_modules`，不改产品工作树。
2. [事件偏移](crash_draft/register_times.json)仅含时间、实收位置顺序和开头漏更数。重建时把 `register_times.py` 放到 #535 的 `crash_draft` 脚本副本中，传入该轮六次计时、停批前两例、重开首例共九个独立门禁日志，顺序同[原报告](../../docs/imaging-next/R05-RAW-RELEASE.md)。脚本核原程序摘要、输入和恢复后输出 JSON。只做机制复验可直接使用已核对的偏移。
3. 将 `register_cases.ts` 复制到两份副本各自的 `desktop/src/state/w18.test.ts`，环境变量 `W18_TIMES` 指向 JSON 绝对路径，`W18_TAPS` 分别为 `no` 和 `yes`。各在 `desktop` 执行 `node node_modules/vitest/vitest.mjs run src/state/w18.test.ts --reporter=verbose`。各 21 项，包含 9 次历史顺序回放和 3 次仅取消排队中高清任务的反例。结束后移除本次复制的测试文件再跑桌面检查。模拟宿主和时钟不能替代真机测量。
4. 真实窗口使用固定的 1200 × 800 合成色卡及配套种子，独立目录、原生 Vulkan、预览长边 1080。先核对桌面连续空闲 20 秒，每例单独经设备锁运行。每次核两拖各 25 点、共 52 次指针事件和三个编辑的输入时间。保留上轮 24 点及退出门禁，色卡与实拍分别要求最低 4096、5400 MiB。失败即停，不能拼接。下列为单例和回放命令，变量表示完整日志。

~~~powershell
python -B "$Study/run.py" $Lab refresh_eager_time $Seed $Chart --profile release --gap full --race early
python -B "$Study/register_report.py" timing $A1 $B1 $C1 $C2 $B2 $A2
python -B "$Study/register_report.py" pixels $PA $PB $PC
~~~

计时按 A B C C B A 执行。A 用 `early`，B 用 `late`，C 用 `retry`。读回另用 `refresh_eager_pixels`，按 A B C 执行。三组都交付完整帧。只对色卡设置最早交付时间，不改内容或放宽显示条件。另测实拍时，移除 `--race` 和它的参数，替换为已获准的 RAW 副本，使用 `register_report.py raw` 回放一例原时序。禁止把人为延迟当作性能数据。

回放对照 `active`、原回调 `ready`、全图任务起止、打印帧替换、表项注销、逐点首个拒绝分支、真实编码与末笔。按事件先后区分重叠的阻断条件。零绘制是失败，不能以松手回执代替。用 `node --test "$Study/register.test.cjs"` 核新旧注册记录器行为。

<a id="drag-hold"></a>

### 首拖终止与高清任务暂缓

[研究记录](../../docs/imaging-next/R05-DRAG-HOLD.md)固定产品 `3abfa34a`。先读[注册后逐点复核](#raw-register)。所有动态命令都在统一设备锁内执行。下列为锁内子命令。每个组用独立日志，保留设备锁的首尾回执，断言必须开启。禁止用不完整组拼出反转。

1. 在 #536 的脚本副本旁放 `drag_history.py`，以原实验目录为参数重放该轮三例异常。首次诊断用该轮已验证的 Release 程序及对应 WebView2Loader，单独复制到新实验目录的 `rust/release`，将同一程序另存为 `baseline.exe` 供核对。原生宿主、种子和色卡同上一节。依次用 `loss` 和 `watch` 在独立进程运行。失捕只允许在隔离色卡窗口注入。

~~~powershell
python -B "$Study/run.py" $Lab refresh_eager_time $Seed $Chart --gap full --profile release --race late --drag loss
python -B "$Study/run.py" $Lab refresh_eager_time $Seed $Chart --gap full --profile release --race late --drag watch
python -B "$Study/drag_report.py" $LossLog $WatchLog
~~~

2. 在新副本完成上节两次挂载后再执行 `python -B "$Study/hold_mount.py" "$Lab/product"`，编译正式前端和 Release 程序。原始程序另存，核对本轮程序及加载库。候选与对照必须使用同一程序。运行受控测试时将 `register_cases.ts` 与 `hold_cases.ts` 按顺序拼到隔离副本 `desktop/src/state/w19.test.ts`，将 `drag_cases.tsx` 复制到 `desktop/src/controls/w19.test.tsx`。同上节设置 `W18_TIMES` 为本轮脚本旁的匿名时间文件，`W18_TAPS=yes`。在 desktop 运行 `node node_modules/vitest/vitest.mjs run src/state/w19.test.ts src/controls/w19.test.tsx`。之后移除这两份临时测试文件。

3. 每组持有一个完整的测量锁。先确认没有其他重负载，桌面连续空闲至少 20 秒，沿用原先 24 点准入和退出排空。色卡 A 为原调度，B 为按下暂缓。读回顺序 AB，独立计时 ABBA。每例启动前核对空闲时长，结束后立即核对两个 25 点手势、控件响应、终止事件和松手时间。任何门槛失败即停组。

~~~powershell
python -B "$Study/hold_group.py" pixels $Lab $Seed $Chart
python -B "$Study/hold_group.py" timing $Lab $Seed $Chart
python -B "$Study/hold_report.py" pixels $PixelsLog
python -B "$Study/hold_report.py" timing $TimingLog
~~~

4. 约两分钟复核用最后两条命令及对应本地日志。先核清每组的开始、结束和所有失败记录。逐项检查 `held`、`counts`、`screen` 和 `post`。后者从末次松手计算普通帧替换、高清排队、高清发布、高清任务结束的毫秒数。另有新授权且实拍准入满足时，输入换为获准 RAW 副本，组名改为 `raw`，不注入色卡延迟。未命中待发任务不签反转。原片、原始像素、标识与路径均留本地。

<a id="switch-full"></a>

### 切图等待期间的高清任务

[研究记录](../../docs/imaging-next/R05-SWITCH-FULL.md)沿用[上一节](#drag-hold)的产品、种子、合成色卡、独立宿主和新实验目录。只测操作正确性。动态命令均在共享设备门禁内执行。

1. 在干净产品副本依次执行 `gap_mount.py`、`register_mount.py`、`hold_mount.py`、`switch_mount.py`，每次唯一参数为 `"$Lab/product"`。同前构建 Release。两臂共用该程序、WebView2 加载库、1080 长边和提前注册。不要把实验脚本挂进产品树。
2. 沿用上节两个环境变量。把 `register_cases.ts`、`hold_cases.ts`、`switch_cases.ts` 按序拼成临时 `desktop/src/state/w20.test.ts`。在同目录另复制 `session-crop.test.ts` 为 `w20save.test.ts`，在副本末尾追加 `switch_save.ts`。在 desktop 运行 `node node_modules/vitest/vitest.mjs run src/state/w20.test.ts src/state/w20save.test.ts`，核对用例数后移除这两个临时测试文件。假时钟与模拟宿主只验保护分支。
3. 真实桌面每个场景各用一个完整测量锁，保存独立门禁日志。先确认没有其他高负载，桌面空闲满 20 秒，各例沿用 24 点准入和排空。下例为锁内子命令。将 `next` 分别换成 `fail`、`back`、`readback`，分别覆盖提交选择前读稿失败、取消等待时点回原图、读稿等待时点回原图。每组从头成对运行，任一失败停组，禁止拼接。

~~~powershell
python -B "$Study/switch_group.py" next $Lab $Seed $Chart
~~~

4. 退出测量锁后用对应日志在测试锁内复核，例如 `python -B "$Study/switch_report.py" next $NextLog`。先看 `early` 和 `outcome`，再验 `published`。对照应能看到 A 提前启动，候选只允许最后保留的照片发布一次。两者都须通过旧预览迟到、保存排空、强停与冷开验证。保留本机测量记录、程序和数据库，勿上传样片、路径或原始日志。

<a id="raw-return"></a>

### 实拍 RAW 留在原图后的高清等待

从[切图等待](#switch-full)进入，先看[实拍记录与取舍](../../docs/imaging-next/R05-RAW-RETURN.md)。固定同一产品副本、原生宿主、种子与获准的本机实拍副本。所有动态命令都在统一设备门禁中执行。不要把本机照片、数据库、工作目录、散列或原始日志复制到仓库。

1. 先用上一节挂载的 Release 在独立实验目录确认是否值得继续。下列子命令中 `$Raw` 是已核来源的本地副本。将 `fence-fail` 换成 `fence-back` 验证取消确认前切回。把 `watch` 换成 `edit` 验证再拖。

~~~powershell
python -B "$Study/run.py" $Lab temp_switch $Seed $Raw --profile release --switch fence-fail --raw-return watch
~~~

2. 只有观察到实际清晰度档位等待或再次输入受阻时，才在 W20 隔离挂载后执行 `python -B "$Study/return_mount.py" "$Lab/product"`，重建正式前端与 Release 并核对同一二进制。按上节受控测试方法，在三份调度夹具后再拼入 `return_cases.ts`，用同一模块运行。每例检查首次按下暂缓、实际临时落盘、过期拒绝、正式旁车与两图冷开。首拖起点固定在普通渲染结束后约 220 ms，不等线性预览就绪。
3. 每组单独持测量锁，从头执行一对，桌面空闲至少 20 秒，执行原 RAW 24 点准入和退出排空。下例为锁内子命令。另在测试锁中用原始整组门禁日志重放。将两处场景同步改为 `fail`、`back` 或 `readback`，动作改为 `watch` 或 `edit`。不补齐中断组。

~~~powershell
python -B "$Study/return_pair.py" fail watch $Lab $Seed $Raw
python -B "$Study/return_report.py" fail watch $GateLog
~~~

4. 约两分钟复核先看每组 `initial`、`start_ms`、`full_ms` 和 `drain_ms`。再拖组的 `full_ms` 指最终调整的高清，另外核 `first_ms`、`longest_ms`、`linear`、`ordinary`、`historyPass` 与 `upToFull_ms`。重放成功仅表示记录完整，`historyPass=false` 是撤销保护失败，另核没有更新或输入长尾的样本。不得用冷开成功覆盖这些失败。

<a id="draft-decision"></a>

### 松手、撤销和取消的确认时机

从[临时草稿](#draft-preview)进入。使用相同的隔离环境、固定产品、独立工作区和设备门禁。所有操作只在合成 PNG 的新副本上进行，勿把实验库用于用户作品。三层分别验收。桌面和无照片控件共用 [decision.cjs](crash_draft/decision.cjs) 的状态处理，三层最终都调用 [probe.rs](crash_draft/probe.rs) 的同一原生写入函数。

**准备。** 使用完整的 `3abfa34a195af0234ff8aebcb842cb90118894ab` 归档。若只提取桌面，还需提取同一提交的 `engine/resources/profiles/kodak_gold_200.json`、`engine/resources/io/sRGB.icc`、`packs/index.json`、`packs/index.json.sig` 供原生测试编译。按[挂载步骤](#draft-slider)重新挂载、构建桌面并准备独立宿主。构建测试可执行文件时在归档的 `desktop` 目录执行，`CARGO_TARGET_DIR` 为本轮 `$Lab/rust`。将测试可执行文件和原有桌面程序分开。

~~~powershell
cargo test --offline --locked --manifest-path src-tauri/Cargo.toml --lib --features tauri/custom-protocol --no-run --message-format=json > "$Lab/lib-built.jsonl"
$bin = Get-Content "$Lab/lib-built.jsonl" | ConvertFrom-Json | Where-Object { $_.target.name -eq 'clearroll_lib' -and $_.executable }
Copy-Item -LiteralPath $bin.executable -Destination "$Lab/storage.exe"
~~~

回到研究树。确认 `$Lab/rust/debug` 含匹配的 WebView2Loader.dll。每个命令独立经过门禁，记录输出，检查退出码。不要在完整桌面测量时并行跑其他工具。

~~~powershell
python -B "$Study/storage.py" $Lab $Seed $Chart
node "$Study/isolated.cjs" $Lab $Seed $Chart
python -B "$Study/decision_report.py" $RailDirectory
python -B "$Study/run.py" $Lab decision_up_locked $Seed $Chart
python -B "$Study/decision_report.py" $DesktopLog
~~~

1. 原生进程独立跑 3 × 5。一份新目录一次，正常输出 15 条结果。进程中断前后核对已提交内容，冷开两次检查候选、明确恢复、重复恢复和完整文档。没有自动保存竞争和用户输入。
2. 无照片组需要本机 Edge、归档桌面的依赖和合成输入。以隔离的无头浏览器加载挂载后的真实滑块组件，状态和撤销由最小适配器提供，禁用 GPU 和网络页面请求。13 条都完成后传入输出的 `rail-*` 目录。子进程串行执行写入，独立校验其响应，不能代签宿主画面。
3. Windows 桌面每次仅跑一项 `decision_<操作>_<时点>`。操作 `up/undo/cancel`，时点 `send/commit/reply/ack/fail` 依次为未发、提交前、已提交未回执、确认后、注入回滚。`next` 在旧回执被扣住时继续第二拖，`decision_up_locked` 在写事务内扣住第一笔。`decision_run_live` 和 `decision_run_plain` 在同一挂载中分别开启和关闭决定登记，复验松手、撤销、取消、再拖。回放参数是带门禁首尾的完整日志，可一次传多个独立用例。输出数组按样本数、中位数、最近秩 P95、最大值、≥33 和 ≥50 ms 次数列示。
4. 快速复核先看 `decision_up_locked`。第二次松手应先于解除写锁，冷开应找到第二次终点。另核每次拖动的输入数、控件值和线性绘制数，三者分开判读。若只核回执顺序，选 `decision_cancel_next`，旧作废不得清掉下一手势的临时预览。

[报告](../../docs/imaging-next/R05-DRAFT-DECISION.md)列出实测子集、未验项和版本边界。首版桌面归档用 `98e397cf` 的回放器，修订版用本版，不能混用。

<a id="draft-preview"></a>

### 拖动中的临时快照

复用[单图挂载与强停](#draft-slider)的全新隔离副本，重新运行本版 `mount.py` 并编译。固定产品 `3abfa34a`，不打开旧实验库。先前实验的历史回放需检出其原研究提交，回放器会逐字节比对挂载控制脚本。锁定 30 分钟总预算，准入、强停与作业排空同上。每条命令单独经过共享设备门禁，保留完整门禁日志，每个比较段任一失败都停段，不能拼接。

~~~powershell
python -B "$Study/run.py" $Lab base_move $Seed $Chart
python -B "$Study/run.py" $Lab temp_move $Seed $Chart
  # 依下列顺序分别完成四次后传入该段四个日志，另段单算
python -B "$Study/preview_report.py" $Log1 $Log2 $Log3 $Log4
  # 每个保护用例单独执行并回放
python -B "$Study/run.py" $Lab temp_undo $Seed $Chart
python -B "$Study/preview_report.py" $UndoLog
~~~

- 两路均打开合并待发队列，适应窗口。第一段依次为 `base_move temp_move temp_move base_move`，按住时读一次观测轨迹后强停。第二段为 `temp_up base_up base_up temp_up`，松手命令返回直接强停。判别按[手势](crash_draft/gesture.cjs)、[SQLite 事务](crash_draft/probe.rs)和[离线复核](crash_draft/preview_report.py)三处互证。区分起点、临时预览、已登记的松手值，单看曝光相等不算最终确认。
- 独立用例为 `temp_full`、`temp_undo`、`temp_escape`、`temp_cancel`、`temp_same`、`temp_lost`、`temp_switch`、`temp_gap`、`temp_rival`，各取一个日志。仅用合成 PNG 做切图。前七项在新决定后放行一笔被扣住的旧预览。最后两项分别在取消尚未发出及外部原子替换旁车时检查恢复。指针取消为脚本注入，失去捕获由控件释放指针引发。
- 每个目录只测一次拖动。每次预览与父草稿绑定，撤销和取消历史不得混入连续预览。重开时只读观察，明确选择后才恢复，再次打开核对。外部替换及切图组必须拒绝旧选择。[实测、停段与边界](../../docs/imaging-next/R05-DRAFT-PREVIEW.md)。 停段后仅查单次轨迹可用 `python -B "$Study/preview_report.py" --diagnostic $Log`，该模式不接受为完整对照。

<a id="style-exit"></a>

### 持锁时编辑与退出

沿用[争写验证环境](#style-writers)的原生构建依赖，在独立本机测试窗口、研究根目录运行。传入仓库外已有的空临时目录 `$Scratch`，程序只用新生成的合成图。无需启动用户应用。

~~~powershell
python -B scripts/v5-quality/writer_native.py $Scratch --exit
~~~

- [调度和重开](exit_native.mjs)为每组启动独立进程，仅在预定屏障强停自己的 5 个实验子进程，并等待文件客户端退出。预期末行 `TOTAL 11 cases including 5 forced exits`。失败停批，换新目录整批重跑。
- [编辑与关窗](exit_live.mjs)提取固定产品关窗回调，使用测试事件和上轮候选队列。核对两次关闭请求、写锁、草稿可见性、文件和重开。首次重开应为 3 个 clean、3 个 publish、4 个 review、1 个 restore。splitBefore 单独确认补写、再确认新草稿，到第 2 代。late 首次误放行，guard 首次阻止、再次保存到第 3 代。逐组预期见[结果表](../../docs/imaging-next/R05-STYLE-EXIT.md#storage)。
- 以上命令不启动图形桌面。桌面层另按[固定版本复核步骤](../../docs/imaging-next/R05-STYLE-EXIT.md#replay)使用隔离构建、测试桥、真实宿主和工作区租约。实际文件、私有路径与原始日志留在本机。

<a id="style-queue"></a>

### 保存回执和草稿重开

见[结果与返修](../../docs/imaging-next/R05-STYLE-QUEUE.md#evidence)。沿用下方[原生验证环境](#style-writers)及仓库外新建的空目录 `$Scratch`，在研究根目录运行。只生成隔离合成副本，不传图库或照片。

~~~powershell
python -B scripts/v5-quality/writer_native.py $Scratch --recovery
~~~

- [入口](recovery_native.mjs)按阶段启动新进程。预期末行 `TOTAL live 19 restart 14`，非零退出即停批。两条原队列负对照都应保留冲突。候选的 `own`、`reply`、`late`、`normal`、`single` 应成功并各能再保存一次。其余必须保护队列或丢弃失效回包。见[队列断言](recovery_live.mjs)与[临时补丁](recovery_patch.mjs)。
- [重开断言](recovery_restart.mjs)核 14 个目录。13 份库有预览和终检输出，另 1 份分离库必须始终缺失且不允许重建。混合组分两步到第 2 代，4 次确认写入均要求竞争进程收到忙。仅[原始回执和完整请求](recovery_record.mjs)可用于核验，不能用同值代签。未做产品打包或真实 UI 验收。

<a id="style-writers"></a>

### 编辑器、自动保存与组写竞争

见[结果和范围](../../docs/imaging-next/R05-STYLE-WRITERS.md)。在研究根目录、互斥测试环境下分别运行。传入仓库外已建、本机可信、可写的绝对目录 `$Scratch`，每次建立新子目录。需本地 Git 对象 `4f6d289d`、原生 TypeScript 和 `node:sqlite`。实测 Windows、Node 26.15.0。第三条还需 Python 3.11+、Pillow、Rust 2024、Clippy 和本地缓存的锁定依赖。

~~~powershell
node scripts/v5-quality/test_writers.mjs $Scratch
node scripts/v5-quality/test_writer_queue.mjs $Scratch
python -B scripts/v5-quality/writer_native.py $Scratch
~~~

- [三进程](writer_race.mjs)使用独立 SQLite 连接。第一条跑 30 组和 8 项控制。六种确定顺序下整份写回、只核代次和登记手调分别保住最新值 2、2、6 次。同时放行的前两项胜者不固定，登记手调必须 4/4，且不同目标可以写入。
- 第二条用[原版保存队列与受控会话](writer_queue.mjs)，模拟文件传输，跑 5 个时点。第三条通过[隔离构建](writer_native.py)复用[现有提取逻辑](../workspace-study/replay.py)，锁文件只允许原版依赖的子集。用[原生文件进程](writer_native.rs)替换文件传输，再跑 5 个时点及[5 组旁车竞争](writer_native.mjs)。只生成新合成图，不能传入用户图库。构建、工作区和回执留在独立目录中。原生文件进程由测试脚本管理，不单独运行。
- 按[队列结果](../../docs/imaging-next/R05-STYLE-WRITERS.md#queue)检查 `before / during / missing / after / race`。B 应分别提交 0、2、1、2、1 代。联合组只有编辑器提交 B，批量操作另提交 C，旧保存映射成冲突。正常和租约组应发布，其余三组待核。以上命令不启动 GUI，不接收实拍。实拍另用同一批次的三份隔离复制和原始配方在本机验证，文件位置、原图、私有记录和原始断言日志不入库。

<a id="style-batch"></a>

### 三张风格套用和中断恢复

[真实桌面实验与结果](../../docs/imaging-next/R05-STYLE-BATCH.md#matrix)固定产品 `4f6d289d`。在研究仓库根目录、测试锁内复验。已核 Node 26.15.0，需本地可读该提交、内置 TypeScript 和 `node:sqlite`。不联网、不打开原图、不启动桌面。

~~~powershell
node scripts/v5-quality/test_batch.mjs $Scratch
python -B scripts/v5-quality/batch_audit.py $Study
~~~

- 第一条只用合成文档。`$Scratch` 为仓库外已建的本地绝对目录。每次建立新目录，提取固定源码并写入独立候选历史。使用[真实候选存储](batch_store.mjs)、[提交判断](batch_journal.mjs)和[场景](batch_trial.mjs)。传输用内存对象，中断用异常。预计 22 组、46 阶段、11 次预期异常及两套拒绝检查。不能当作桌面中断验收。
- 第二条仅由主控对原始可信本机证据运行。`$Study` 为原位置的绝对目录，含初值 `seed.json`、主批 `batch1` 和独立补批 `extra1`。每组含阶段开始和正常结束快照、结果、中断点或竞争记录、应用数据内三份旁车和相应候选历史。用独立预期逐字段核对，SQLite 只读。预期主批 81 份快照、66 份最终旁车、11 次中断，补批 24、18、4。保留原位置以核编辑路径，不能拼接。原始记录、文件标识、断言日志和桌面采集驱动仅本地留存。
- 再采需新隔离目录和设备预算。按[时点和顺序](../../docs/imaging-next/R05-STYLE-BATCH.md#recovery)核查。主批旧驱动撤销前用初值比对持久副本，现行入口直接取通过校验的副本，补批已独立验过。两个候选均限受控单写者，不向真实图库或历史目录传入这些适配器。

<a id="style-edge"></a>

### 片边和扩展动态范围

[这一轮的试验条件](../../docs/imaging-next/R05-STYLE-EDGE.md#setup)沿用[单张复用](#style-proof)的固定产品提交、离线工具环境及参数约定。在研究根目录、测试锁内运行。第一条只用合成数据。其余只由持有完整批次的主控在本地运行，不打开原图或启动桌面。

~~~powershell
python -B scripts/v5-quality/test_edge_files.py -v
node scripts/v5-quality/test_edge_saved.mjs $Run $Scratch
python -B scripts/v5-quality/edge_files.py $Run $Icc
node scripts/v5-quality/test_edge_saved.mjs $ParityRun $Scratch --parity
python -B scripts/v5-quality/edge_files.py $ParityRun $Icc --parity
~~~

- `$Run` 包含一批的 `report.json`、各编号的独立单文件目录，以及每个编号的 `.rgba`、`.second`、`.after` 三份 sRGB 画布读回。`$Scratch` 是已建的仓库外本地绝对目录，`$Icc` 指向同批宿主资源 `io/sRGB.icc`。脚本面向可信的本地证据，原始记录和断言日志不外传。只交脱敏统计。
- [配方核对](test_edge_saved.mjs)逐项复算产品比较结果、取景和渲染请求，核两次单张应用、四次拒绝、两次裁剪恢复、冷开及每次导出前后状态。[文件核对](edge_files.py)检查 12 次导出、相同设置的三次读回、位深、ICC、JPEG 重编码和各自的原码对照。预计结果见[成片表](../../docs/imaging-next/R05-STYLE-EDGE.md#files)。复用 [#518 的解码与量化](style_files.py)。主批 N16 必须保留 `NOT OBSERVED`，成功重放表示复现了原反例。`$ParityRun` 指向独立的 12 → 13 → 12 三次交付目录，使用相同结构和独立保存的输入，`--parity` 核片号、外圈响应及恢复。两个目录不能互换。本次按带片边的实际尺寸核对，不能按 RAW 的长宽比推断短边。
- 另获预算重采时从隔离新副本按报告顺序重新开始，任何门槛或身份校验失败均保留该批并停下，不拼接。仓库只提供离线检查，原采集驱动、三帧读回及原生记录仅本机留存。

<a id="style-proof"></a>

### 单张复用后的打样与成片

[采集条件、判据与失败记录](../../docs/imaging-next/R05-STYLE-PROOF.md#run)。从研究根目录在测试锁内执行。实测 Python 3.15、NumPy 2.5.5、tifffile 2026.12.12、Pillow 13.0.0 和 libjpeg-turbo 3.2.0。第一条只用合成数据，覆盖 65,536 个降位输入、带符号差、错配回执与 JPEG 标记。后两条仅供持有同批私有证据的主控离线复验，无需应用或 GPU。

~~~powershell
python -B scripts/v5-quality/test_style_files.py -v
node scripts/v5-quality/test_style_saved.mjs $Run $Scratch
python -B scripts/v5-quality/style_files.py $Run $Icc
~~~

- `$Run` 为完整批独立目录，含本地 `report.json`、每项的 `编号.rgba` 和对应编号的单文件子目录。仅处理可信本地记录。不要将文件、输入身份、编辑快照或原日志发给 CI 和复核者。`$Scratch` 是仓库外另建的本地绝对目录，沿用[离线投影](#print-ab)的 Node 和 Git 对象要求，在其中建立独立源码副本。`$Icc` 指向本次宿主资源 `io/sRGB.icc`。
- [配方检查](test_style_saved.mjs)调用[产品投影核对](style_proof.mjs)，绑定本次采集次序的 45 个状态，另验最终请求字段、导出前后与保存重开。预期 5 个正确结果、3 个反例、5 项篡改拒绝。此脚本只回放本批。原始身份与其余两次画布读回的一致性由现场断言负责。
- [文件重读](style_files.py)输出各自打样与文件差异，以及四个对照与首个 TIFF16 的差异。预期 `lossless_8`、七个 TIFF 自身差异、恢复后原码差异均为 0，三个错配对照均非零。JPEG 需 Q95 重编码匹配而 Q94 不匹配。精确数值见[结果表](../../docs/imaging-next/R05-STYLE-PROOF.md#files)。
- 另获预算的真机复现按报告从隔离副本重新采集。来源为 1200 × 800 PNG，左上角零起点整数坐标，RGB 依次取 `x*245//1200+5`、`y*245//800+5`、`((x//60+2*y//40)%23)*10+10`。保存两张的初始编辑，读回再投影。用测试桥逐张应用，先核重开，再按 T16、T8、J95、H16、U16、W16、K16、R16 顺序在导出页逐个完成，每项单独空目录。原采集驱动与原生回执只在本地留存，仓库脚本不会重新采集数据。

<a id="print-ab"></a>

### 换印片与跨照片复用

从研究树根目录运行[本轮离线对照](../../docs/imaging-next/R05-PRINT-AB.md)。需要本地有产品 `4f6d289ddb7475e8c2ad298069ee879ba3e2f8db` 的 Git 对象和研究树的材料原件，`engine/src/core` 必须与固定树一致且无额外文件。实测 Python 3.15、g++ 16.2（C++20）、Node 26.15（原生 TypeScript 与 `registerHooks`）。按本机互斥规则执行，`$Lab` 为仓库外新建的本地独占目录绝对路径。以下环境变量仅用于本轮独立 PowerShell 进程。

~~~powershell
$env:TEMP = $env:TMP = $env:TMPDIR = $Lab
python -B scripts/v5-quality/test_print_path.py -v
python -B scripts/v5-quality/print_pairs.py
node scripts/v5-quality/test_print_style.mjs $Lab
~~~

- [A](../../docs/imaging-next/R05-PRINT-PATH.md) 的 4 项源码检查后，`print_pairs.py` 编译 CPU 核心，做两次冷算、首尾复原和 9 项拒绝。随后在临时目录用实测印相常量跑合成记录器，预期 8 对有效、25 项控制反例和 120 项错绑被拒绝，另核六对回执及 72 项篡改。只算光学中灰用 `python -B scripts/v5-quality/print_head.py`。两个入口都自动清理各自的编译目录。探针只装入独立的源码副本。
- [B](../../docs/imaging-next/R05-PRINT-STYLE.md) 将固定的产品函数提取到 `$Lab` 内新的 `print-style-*` 子目录。核两版各 5 个有效投影、13 个拒绝、9 个普通复制对照。该子目录仅作复验，随本任务清理。
- 失败时保留报错，修复后在新目录整轮复验。以上入口均不读照片、不启动宿主或 GPU、不修改产品。独立复核和真机重启条件见[结论](../../docs/imaging-next/R05-PRINT-AB.md#review)。

如需复验 A 的探针安装，另用以下命令生成源码副本。其中 `view_process.cpp` 供原隔离检查使用，不打补丁。仅含模拟值的回放、三个翻译单元的语法检查见 [A 的复验步骤](../../docs/imaging-next/R05-PRINT-PATH.md#离线结果和复验)。

~~~powershell
$copy = Join-Path $Lab 'print-src'
$tar = Join-Path $Lab 'print-src.tar'
if ((Test-Path -LiteralPath $tar) -or (Test-Path -LiteralPath $copy)) { throw 'Use a fresh directory' }
New-Item -ItemType Directory -Path $copy | Out-Null
git archive --format=tar --output="$tar" 4f6d289ddb7475e8c2ad298069ee879ba3e2f8db engine/src engine/include
if ($LASTEXITCODE) { throw 'git archive' }
tar -xf $tar -C $copy
if ($LASTEXITCODE) { throw 'extract' }
python -B scripts/v5-quality/print_path.py $copy
if ($LASTEXITCODE) { throw 'install' }
python -B scripts/v5-quality/print_path.py --verify $copy
if ($LASTEXITCODE) { throw 'verify' }
~~~

以上命令不编译完整宿主。`print-src` 和 `print-src.tar` 为可再生成的副本，交集成人随本任务清理。

### 历史探针能否找到本次源码位置

本地须已有研究和产品两个提交的 Git 对象。以下 PowerShell 命令仅在内存里检查 [RAW01C](../../engine/tests/imaging_next/raw01c_probe/instrument.py) 和 [RAW01D](../../engine/tests/imaging_next/raw01d_probe/film_probe.py) 的文本替换条件。先用原文，再故意改变变换调用点。两种探针在两个截点应各输出一次 `matched, drift rejected`。只支持复用定位方法，未编译或执行生成代码。

~~~powershell
@'
import subprocess, sys
sys.path[:0] = ["engine/tests/imaging_next/raw01c_probe", "engine/tests/imaging_next/raw01d_probe"]
import instrument, film_probe
for rev in ("5d2a3da0", "1340567b"):
    def source(name):
        return subprocess.check_output(["git","show",rev+":engine/src/"+name]).decode().replace("\r\n","\n")
    e, v, g = map(source, ("pipeline/engine.cpp", "pipeline/view_process.cpp", "shaders/vulkan/spk_cam16ucs_body.glsl"))
    for tag, fn, extra in (("C", instrument.instrument, ()), ("D", film_probe.instrument, (g,))):
        a, b = fn(e, v, *extra)
        assert a.count("RAW01"+tag+"_ARM") == b.count("RAW01"+tag+"_RECEIPT") == 1
        try:
            fn(e, v.replace("convert(transform,req.export_intent||working_linear,working_linear)", "unknown"), *extra)
        except ValueError:
            print(rev, tag, "matched, drift rejected")
        else:
            raise AssertionError("drift missed")
'@ | python -B -
~~~

## 半幅采集范围

**原两批均已停止，以下保留复核入口。** 半幅采集只测离线产品宿主的 RAW 会话。一次只开一个进程、一张获准的 Sony A7 IV 横图隔离副本、一版处理和一种配方。选择这一机型是为了覆盖常用高像素 Bayer 路径，沿用同一公开实拍有利于复核原反例。半幅为 3514 × 2344，处理档位 full 表示保留该会话的全部像素。它无法检验 7028 × 4688 原生解码、Malvar 与 RCD、桌面升档、屏幕显示、色准或胶片观感，不能解除原生全幅停批。

## 运行前

需要 Python 3.11 及以上、NumPy 和 tifffile。在研究树根目录执行下列纯合成用例，不调用宿主、访问照片或取得设备使用权。

~~~powershell
python -B scripts/v5-quality/test_cell.py -v
python -B scripts/v5-quality/test_replay.py -v
~~~

实拍由负责集成的人先核对授权、设备占用、同一来源与版本、宿主构建和实际资源目录。用本机已安装的实验互斥脚本直接启动 [Windows 资源守护](guarded.py)。每格先核独占锁、并发进程、供电、温度、负载、空载显存、物理与可提交内存、严格正余量。增量上限 3100 MiB，复用[宿主监控](../../engine/tests/imaging_next/raw01_monitor/README.md)并检查退出回收，旧 R-HEAP 增量不得用作本批预算。单格子进程上限 119 秒，其内部宿主上限 88 秒。子进程通过 `RAW01_STAGE` 更新阶段，采样峰值只能作下界。

下例中 `$Gate` 和 `$Active` 分别是互斥脚本和活动记录，`$Batch` 是新的批号。所有路径均为本地绝对路径，输入只读。产品树提供 `engine/tests/host_smoke.py`，宿主须与登记的产品提交对应，资源目录提供 `io/sRGB.icc`。输出目录事先不存在，父目录已创建，位于源文件所在目录、产品和研究树、宿主与资源目录之外。

~~~powershell
python -B $Gate --run $Batch --kind measure --wait 1200 -- python -B scripts/v5-quality/guarded.py --active $Active --product $product --host $hostExe --resources $engineResources --source $approvedCopy --out $freshBatch
~~~

- 守护给 [单格脚本](cell.py) 的 `--pv` 传 1、2，给 `--style` 传 none、2383、2393。每格新进程，串行运行。不得只凭两次进程的相同机型与尺寸就认定是同一张照片。外层在本地核对隔离副本和宿主身份。
- 开图请求 compatible16、as_shot、half_size=true、无镜头修正，核对机型、方向、非预取和实际尺寸。宿主日志须对应本会话的 GPU Bayer 开图，具体核名没有直接观测。固定 Vision3 50D、种子 211、手动曝光零，关闭机身响应、颗粒、光晕和眩光。无胶片仍保留休眠配方，在三路分别请求 no_film 并要求均未使用印相缓存。
- 同一会话先后请求两次，每轮用独立代次串行取得普通预览 RGBA16、软打样 RGBA8 和无压缩 TIFF16。均为相同 sRGB 目标、无裁剪、无缩放；打样在 16 位文件量化后转换成 8 位显示。核对文件回执、摘要和内置 ICC，单格结束再核输入未变。完成两轮请求再判本格端点差异，异常不进入下一格。入场前统一静置 3 秒，守护进程另核各格前后输入副本、宿主、ICC、采集和配方脚本与首份的一致性。重复比较覆盖新请求的像素，允许命中印相缓存，不代表两次独立冷算。
- TIFF 含源元数据。正常返回前删除临时文件，子进程被强行终止时外层需检查本格残留。单格结果位于 `pv版本-配方/data/result.json`。只摘录允许的汇总，原片、衍生图、原始日志和摘要不入库。

## 判读和停止

first 和 second 各自比较本轮输出。changed 是 RGB 任一分量非零差异的像素数；over 是任一通道绝对差达到 514 码（16 位）或 2 码（8 位）的像素数；peak 和 l1 是对应位深的最大绝对码差与通道绝对差总和。mae8 以 8 位等效码表示。软打样先把 TIFF16 按 (u16 + 128) // 257 量化，运算使用至少 32 位整数。两个阈值是诊断统计，不能作为放行误差。

- complete 只表示采集完整。还须检查子进程退出码、守护记录、repeat_equal 三项、两次 proof8_vs_file 和 PV2 的 view16_vs_file。重复不等、软打样与量化文件不等、PV2 普通预览与文件不等都停批。保留失败实测，禁止从中断处接续拼接。
- PV1 普通预览与文件使用不同变换，差异单列。软打样相等只能说明对齐目标后的该出口结果，不能独立证明普通预览的差异全部源于某一变换。两个处理版本也不互作画质参考。
- 出现输入、路径、资源或回执异常立即停止，输出脱敏错误。若缺少可靠的阶段数据，只记录可比端点和未知区间。没有新的决策依据不扩大采集。

## 停批后只读复核

[回放](replay.py)只依赖 Python 标准库，每次仅传入一个未改动的本地批次目录。不要合并两个目录，不要补写失败记录。回放只读每格的 `samples.jsonl` 和 `data/result.json`，不启动引擎，不读取原片、TIFF 或进程输出。合成用例独立构造完整记录和负例。

~~~powershell
python -B scripts/v5-quality/replay.py $batchDirectory
~~~

- 退出 2 表示拒收整批。输出首个失败格、此前局部自洽的格数和固定原因。`monitor_stop` 指监控记录已有失败标志，具体越线项以本地该格末点为准。准入中止时允许只有不足五点的失败记录，缺少该格输出、后续各格都属预期，不按零差计算。
- 首次三格已采、第四格准入即停时应见 `rejected pv2-none preceding_cells 3 monitor_stop`。新批首格即停时应见 `rejected pv1-none preceding_cells 0 monitor_stop`。前置格数不代表通过总数。第二批的守护增加每格准入前固定三秒等待、本地源与宿主等六项内容身份比对，原阈值不变。
- 退出 0 只表示六格数值回执齐全且自洽。检查采样顺序、间隔、准入和运行阈值、退出码、清空末点、两次输出统计及严格零差项。外层仍须另核构建、来源、同批身份、互斥释放及守护退出。原格式没有跨格批号或签名，回放能拒绝乱序和时间重叠，不能单凭采样证明同批来源，也不能复现逐像素计算。
