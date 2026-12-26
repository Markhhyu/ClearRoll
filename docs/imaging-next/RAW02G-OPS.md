# RAW-02G 合成定标工具

承接 [RAW-02E](RAW02E.md) 的阶段观测。工具不修改引擎、实测胶片和相纸数据，也不推荐新曲线。本节是合成夹具和 CPU 复算的协议，GPU 和实拍结果由本轮主控分别报告。

## 输入与接口

[fixture.py](../../engine/tests/imaging_next/raw02g/fixture.py) 生成标准 sRGB RGB16 TIFF。主图为 768 × 512，嵌入仓库 sRGB ICC，明确方向 1，无附页、无压缩，固定 24 个 128 × 128 区块。11 个灰块覆盖 .184 的 −8 至 +2 EV，另有黑、白和 11 个固定彩块。每块记录量化前线性 sRGB、16 位码和按标准传递函数解码后的实际值。彩块仅是定值输入，不代表色卡光谱或肤色真值。

另输出三张全帧均匀灰，名义线性值 .046、.184、.736。读取后必须以实际工作域 source 为基线，不能把文件名义灰当成相机定标真值。这些 TIFF 绕过 Bayer 解码，只验证入片与纸面链。均匀灰最大通道变化超过 2e−5 时，工具拒绝用均匀场公式估算测光 EV。该数是适用性筛查，不是产品验收阈值。

输出目录必须不存在，防止覆盖既有证据。

~~~powershell
python -B engine/tests/imaging_next/raw02g/fixture.py --out <new-fixture-directory>
python -B engine/tests/imaging_next/raw02g/response.py --manifest <manifest.json> --fixture chart --trace <RAW02E_OUT> --out <new-report.json>
python -B engine/tests/imaging_next/raw02g/response.py --manifest <manifest.json> --fixture chart --trace <second-RAW02E_OUT> --out <new-second-report.json> --reference <first-report.json>
~~~

按仓库及个人实验互斥规则，在同一批实验入口下运行上述命令。命令本身不获取设备锁、不运行宿主。

## 现有探针格式

[response.py](../../engine/tests/imaging_next/raw02g/response.py) 读取 [RAW-02E](../../engine/tests/imaging_next/raw02e/trace.hpp) 的现有网格文件和每阶段 .wh 元数据。取样点从 (8,8) 开始，步长 16。每个区块剔除 16 像素边缘，chart 每块保留 36 点。维度、字节数、完整阶段文件对、端点、有限数和 EV 文件均校验。

支持的节点包括 source、input、metered、base、exposed、halation、negative、paper、xyz、glare、linear、unsharp、scanner、edr、grade_in、grade、matrix、target。missing 节点不填零，source 和 target 缺失则拒绝。数据必须来自同一冻结程序、配方、方向、全幅首次调用和同批证据，工具自身无法证明这些外部前提。

每块输出三个通道的均值、P05/P50/P95、极值、三通道恰零与负元素数。线性 ProPhoto 和线性 sRGB 才另列正确权重下的亮度分位数。三通道中位数的加权和不能充当亮度中位数。负片密度、纸面密度、XYZ 和感光层曝光不套 RGB 亮度权重。两个报告只对共同的同域节点和同坐标区块计算差异，线性亮度非正时不计算曝光比的对数。

## 源码支持的关系

* [node_auto_exposure](../../engine/src/pipeline/pipeline.cpp) 先把 2 的 EV 次方缩为 float32，再乘胶片入口。工具以实际 ev 文件复算 input → metered 的最大绝对误差。AE 和 baseline 同时关闭时该函数提前返回，原探针不输出 ev。工具保留 ev 缺失，并只报告 input → metered 的恒等误差。
* 均匀场可用实际 source 的工作域亮度 Y 复算 −log₂(Y/.184)。这仅适用于 center_weighted 等测光的均匀输入。普通灰阶图的 P50 不能代替中心高斯加权均值。该工具不会由多块图的 P50 估算自动曝光。
* 拍摄补偿位于感光层曝光之前。exposed 节点已经通过光谱上采样、曝光与 boost 等处理，不能把其与 source 的比值解释成单一曝光补偿。
* 印相倍率作用于 [node_print_exposure](../../engine/src/pipeline/pipeline.cpp) 的有效增益，随后经过纸曲线与扫描。纸面密度变化不能直接作为成片亮度份额。实际 product_defaults、print_exposure_compensation 和 minilab 路径须由主控另行记录。工具的 switches 仅给出原探针能观测的三个开关，不代替完整配方核验。

## 最小验证安排

固定完整近中性基准，关闭自动曝光、颗粒、光晕、眩光和锐化。R0 与拍摄 ±0.5 EV、印相倍率 2 的 ±0.5 次方、无胶片对照逐项配对，不叠加变量。三张均匀灰的自动曝光控制单列。保留 source、阶段、控制宿主和开关回读一致性，不将事后挑选的局部区域当独立证据。实际 GPU 配方和放行由主控及独立验收人冻结。

已有实拍和商业 Default 可以说明具体成片差距，不能标定物理曝光或闭源算法。后续如要判定真实相机亮度准确性，需要有已知灰阶、曝光与照明条件的独立拍摄和可比中性输出。

## 有效配置回读

历史宿主没有显式传 product_defaults，不能仅凭 UI 风格名称推断实际印相补偿。这也不能直接证明桌面入口使用何种模式。新批需要同时保留请求和实际管线配置，显式 product-default 模式与历史无 flag 模式分列。

[effective.py](../../engine/tests/imaging_next/raw02g/effective.py) 的 apply(root) 只接受已装 RAW-02E 的离树源码，拒绝 Git 工作树、链接、硬链接和重复插桩。仅在与原开关相同的 full(cur) 位置写一次 effective_config，不改变处理算子。该补丁是新的二进制绑定，主控必须重建并复核开关读回对出口的影响。

~~~powershell
python -B engine/tests/imaging_next/raw02g/effective.py <off-tree-source>
~~~

固定文件包含 13 个小端 FP64 值，schema 为 1。字段依次为 schema、camera.auto_exposure、camera.exposure_compensation_ev、camera.exposure_baseline_ev、enlarger.print_exposure_compensation、enlarger.normalize_print_exposure、enlarger.print_exposure、minilab_active、dodge_burn_active、minilab_executed、digital_intermediate_active、io.scan_film、meter_center_weighted。最后一项只表示是否为该方法，其他测光方法的名称仍需请求收据核对。product_defaults 是构建参数的请求标志，不能把实际 Params 中不存在的字段伪造为读回。

read_effective(path) 校验长度、schema、布尔值、有限值、正印相倍率及 minilab 执行一致性。response 自动纳入此字典。无胶片旁路不经过该管线时文件可缺，报告列 null，不能填入默认值。对胶片臂，主控将缺读回视作该项未通过。

## CPU 验证

初版 17 项单测通过，无跳过。覆盖标准 sRGB 与量化、灰阶一挡关系、实际 TIFF 主图与 ICC、覆盖拒绝、区块边界、均匀场与非均匀反例、缺失测光、维度和字节数、NaN/Inf、孤立元数据、密度域隔离、分位数不交换性、同域比较和非正亮度。其中五项覆盖真实 RAW-02E 文本锚点、配置字段、重复与原子前置验证、Git/硬链接拒绝及实际配置 schema。

本工具作者尚未运行 GPU、全幅 RAW 或商业 TIFF。CPU 通过不构成上述验收。


## 脱敏汇总

[aggregate.py](../../engine/tests/imaging_next/raw02g/aggregate.py) 只接收主控脱敏 summary.json，不读取原图、文件来源或私有日志。输入固定为四种合成夹具及 S01、S09、S07，按每个模式的 metrics、effective、width、height 汇总。合成 patch_response 复用上述阶段响应结构，顶层 stages 是逐节点记录列表。

~~~powershell
python -B engine/tests/imaging_next/raw02g/aggregate.py --inputs <summary.json> <another-summary.json> --out <new-csv-directory> --stages source paper target
~~~

输出 modes.csv、stages.csv、patches.csv 和 summary.json。未指定 stages 时保留全部已知节点。只有同域线性 RGB 的节点允许 median_y，密度与 XYZ 的该列保持空。有效配置缺失或部分字段未知时保持空，不补零。存在的 false 单独写成 0。拒绝 JSON 重复键、重复样本、重复阶段、跨模式错配、非有限数、像素计数和范围错误。只导出固定字段，输入中其他路径、标签或日志不会带入 CSV。

S01、S09、S07 仅为已见的三个探索场景。汇总不把多个配方、阶段或裁块增加为独立帧数，不建立新留出验证，也不对商业软件排名。

汇总工具另增 6 项单测，本轮专项共 23 项，作者与独立验收者各自通过。完整 GPU 和主控本机实拍验证见 [RAW-02G 报告](RAW02G.md)，两者与 CPU 单测分开。
