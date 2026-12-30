# 同一张 RAW 在升档和导出后还认得出机型吗？

## F01 同帧实测 · 2026-12-29

**结论取决于全幅图是怎么来的。** 同一份合成 DNG 直接全幅打开和从半幅原地升档都选中 A7 IV。半幅先重算一次再升到全幅时，宿主更换了引擎句柄，照片元数据仍是 `Sony ILCE-7M4`，宿主回读的选项仍为 `auto`，新句柄没有机型提示，自动选择返回空。该路径的完整渲染与关闭相机响应逐位相同。默认设置为关闭，本轮没有修改产品。

| 自动选择路径 | 宿主内部记录 | 最终配置与响应乘法次数 | 与直接全幅的差异 |
| --- | --- | --- | --- |
| A0 直接全幅，另一次冷开复读 | 新句柄收到 `Sony ILCE-7M4` | `sony_a7m4`，1 次 | 复读 0 像素 |
| A1 半幅 → 全幅 | 句柄 1 原地升档，提示不变 | `sony_a7m4`，1 次 | 0 像素 |
| A2 半幅 → 同设置半幅重算 → 全幅 | 宿主会话不变。源修订 0 → 1 → 2。重算仍有提示，句柄 1 换为 2 时提示键缺失，内部提示为空 | 空，0 次 | 12,288 / 12,288 像素，最大单通道差 30 / 65,535 |

差异按同位置 RGB 至少一个通道不同计，透明度不变。输出是 128 × 96、ProPhoto RGB 的完整 RGBA16 渲染。30 是 16 位码值差，未做感知或目视评价。全幅线性输入、映射节点**输入**、解码显示帧、白平衡及相机转换参数均一致。基础矩阵相同，实际上传的 FP32 矩阵分成两组。A0、A1 自动与显式 A7 IV 一致，A2 自动与关闭一致。关闭和显式两组各自跨三条路径均一致。原版与观测版的十对输出及解码显示帧均逐位相同。内部选择与矩阵只在观测版中直接读到。

**证据范围。** [预先登记](../../scripts/camera-redecode/README.md)后，在 [Linux 软件 Vulkan 作业](https://github.com/Markhhyu/ClearRoll/actions/runs/52483512942/job/162363716746)中用产品 [073a7ad7](https://github.com/Markhhyu/ClearRoll/tree/073a7ad7195c9939ae7f5f52f26ca4d997377149) 与四个文件增加观测点的副本，串行完成 20 个冷进程。两个构建各过两项宿主 CTest，共用 338 份相同资源。仅一个既有合成场景，固定 PV2、50D 与 2383。没有使用相机实拍或硬件 GPU。A2 是宿主协议对照，桌面是否会发出这一序列、导出是否有相同表现和实际照片观感均未验证。

[逐组记录](CAMERA-RAW-R4.json) · [采集提交](https://github.com/Markhhyu/ClearRoll/commit/6cd330c604047b94123ce07feadbc80a04c7751f) · [原始合成工件](https://github.com/Markhhyu/ClearRoll/actions/runs/52483512942/artifacts/18128807715)（30 天，ZIP SHA-256 为 `384f5919e476329442c787b665155ba8257b3fa4c9d08bb197cf169bb32b6a17`）。

**决定。** 结束相同条件采集。建议另行评议完整重解码时从本次解码结果重新构造机型提示，并核对重建、切换照片和无元数据输入。保持默认关闭。仅这一例支持提示丢失，未验证修复，未改变整套 C1 未通过、C2 暂停的决定。下文保留最初的静态分析和判据。

## 原静态分析与判据

**静态结论　2026-12-29**　当前源码有两种不同的风险。机型信息完整时，自动选择可能把近似型号当成 A7 IV。即使型号正确，**完整重解码换句柄**和**后台流水线按路径导出**也可能让引擎拿到空提示。两处都能保留照片元数据和 `auto` 字样。仅看界面、配方或导出文件里的机型，无法分辨这两种情况。

本轮只审 [产品 M 05eefb82](https://github.com/Markhhyu/ClearRoll/tree/05eefb824f9434b69534556ddb327e7a4730f79e) 的普通单张 RAW 路径，依据 [研究 R 80f4948a](https://github.com/Markhhyu/ClearRoll/tree/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next)、[第四版计划](REVISION-4.md)和[上一份路径清单](RAW01-R4.md)。没有解码、渲染、写出、打开照片或运行旧批次。下文所有新结果均为源码推演。**默认响应关闭，未证实发生了色差、默认画质损失或用户可见的预览与导出偏差。**

## 1. 先区分四件事

| 问题 | 冻结源码能说明什么 | 不能据此下的结论 |
| --- | --- | --- |
| 请求什么 | [桌面相机响应菜单](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/desktop/src/panels/rail/negative/NegativeTab.tsx#L213-L221)允许选择 `auto` 和具体配置。[定义](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/desktop/src/shared/params.generated.ts#L47-L52)与[引擎默认](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/engine/src/core/params_schema_generated.hpp#L32-L35)均为 `off`。[配方读入](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/desktop/src/shared/sidecar.ts#L396)使用[缺省值](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/desktop/src/shared/params.ts#L760-L762)，[未知配置归 off](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/desktop/src/shared/params.ts#L828-L830)。[原生非法值](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/engine/src/core/params.cpp#L740-L745)在校验阶段拒绝 | 不能把自动选择当默认行为。旧作缺字段、显式关闭、显式自动和未经桌面处理的非法请求须分开 |
| 引擎收到什么 | [RAW 探测](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/engine/host/image_io.cpp#L963-L970)从 [LibRaw 的 make 和 model](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/engine/host/image_io.cpp#L727-L746)取值，去掉末尾 ASCII 空格。普通打开在任一非空时[拼入一个空格](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/engine/host/session_handlers.cpp#L1268-L1283)。[引擎单独取走提示](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/engine/src/pipeline/engine.cpp#L1187-L1225)，[存进新会话和参数](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/engine/src/pipeline/engine.cpp#L1241-L1246) | 文件标签、探测值、送入引擎的 `camera_model_hint` 和宿主返回的 `metadata` 是四个观察点。双空时宿主不补字段，也不清除调用者自行带入的值 |
| 实际选谁 | [管线](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/engine/src/pipeline/pipeline.cpp#L282-L304)仅在 `auto` 时调用 `match_camera_ssf_from_exif("", hint)`。[匹配器](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/engine/src/core/camera_ssf.cpp#L194-L215)再拼一个空格、转 ASCII 小写，先搜 A7R II 子串，再搜 `sony`、`ilce-`、`a7` 或 `fx3` 任一子串。具体配置绕开匹配 | 命中只能表明选择了软件配置。错误品牌也能命中，缺少提示却可能掩盖错选 |
| 是否影响画面 | 选出非空配置且为彩色片时才右乘响应矩阵。感光度表过短、拟合失败、近奇异或行和异常等会[保留单位阵](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/engine/src/core/camera_ssf.cpp#L225-L231)并[返回成功](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/engine/src/core/camera_ssf.cpp#L287-L309)。[普通及融合分派](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/engine/src/pipeline/pipeline.cpp#L1339-L1376)消费合成后的 FP32 矩阵 | 黑白片可先匹配再跳过乘法。`no_film` [绕过底片](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/engine/src/pipeline/engine.cpp#L2462-L2481)，与启用胶片且响应 `off` 分列。行归一保持中性轴，仅灰阶相同不足以排除色彩变化 |

**为什么 `auto` 还在，机型却可能丢失？** [普通参数表](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/engine/src/core/params.cpp#L293-L300)列有 `camera_ssf_profile`，而[机型提示是独立字段](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/engine/src/core/params.hpp#L521-L523)。[spk_get_params](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/engine/src/pipeline/engine.cpp#L3391-L3397)只返回 [read_params 枚举的表项](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/engine/src/core/params.cpp#L804-L815)。因此读回再开能带回 `auto`，却不能靠这份参数恢复提示。新句柄没有提示时字符串为空。反过来，[同句柄换片种](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/engine/src/pipeline/engine.cpp#L3289-L3312)会从该句柄重新带入提示，已经为空也只会带回空值。

## 2. 哪些路径保留提示

下表假定原图探测后得到 `Sony ILCE-7M4`，普通桌面发出的 [预览参数](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/desktop/src/state/displayRecipe.ts#L19-L21)和[导出参数](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/desktop/src/export/recipePrep.ts#L128-L134)使用 [fullDelta](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/desktop/src/shared/params.ts#L1179-L1183)，发送[响应选项](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/desktop/src/shared/params.ts#L1045)，不另传机型提示。表中“沿用”指保留该句柄原有状态，可能本来就是空。所有分支均以成功执行为前提。

| 路径 | 源码分流和必要观察 | 预计的提示 |
| --- | --- | --- |
| 普通打开、半幅失败后普通重试、预取命中 | [桌面先请求半幅及重试](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/desktop/src/state/session.ts#L2614-L2641)。[宿主预取命中](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/engine/host/session_handlers.cpp#L1221-L1239)可直接全幅，随后与冷开共用同一注入点。[桌面核全幅回执](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/desktop/src/state/session.ts#L2671-L2676)，仍需升档才在[首帧提交后调度](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/desktop/src/state/sessionRuntime.ts#L295-L315) | 按这一次探测值注入。预取命中且已全幅不能计作升档 |
| 原句柄半幅升全幅 | [升档条件和成功回执](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/engine/host/session_handlers.cpp#L1421-L1465)要求导航开、同版本、同源修订和相同解码条件等。[promote_bayer](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/engine/src/pipeline/engine.cpp#L4023-L4053)替换源图并清缓存 | 沿用。成功明确返回 `bayer_reused=true` |
| 原句柄同尺寸重算 | [驻留 Bayer 且尺寸等条件满足](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/engine/host/session_handlers.cpp#L1469-L1475)时[重新平衡](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/engine/host/session_handlers.cpp#L1511-L1518)，[增加源修订](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/engine/host/session_handlers.cpp#L1550-L1556)并[返回](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/engine/host/session_handlers.cpp#L1582-L1585)。[版本切换](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/engine/host/session_handlers.cpp#L1671-L1677)也可能进入重解码 | 沿用。此分支未设置 `bayer_reused`，缺少该字段不能反推新建句柄 |
| 完整重解码 | [重新解码并用读回参数开新句柄](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/engine/host/session_handlers.cpp#L1588-L1605)，没有经过普通打开的提示拼接。宿主保留会话编号并[更新元数据](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/engine/host/session_handlers.cpp#L1624-L1638) | **新句柄的机型提示为空**。相同会话编号、正确 EXIF、相同 `auto` 可同时成立 |
| 交互导出 | [现有会话可直接复用](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/engine/host/export_handlers.cpp#L615-L644)。原始模式、色温、色调、镜头总开关、输入色域覆盖之一不同，或已有 Bayer 的处理版本不同，可转私有打开。普通来源无会话且走交互时也[经 m_open](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/engine/host/export_handlers.cpp#L651-L668) | 复用时沿用，私有打开重新注入。不能把全部无会话导出归到流水线 |
| 后台导出流水线 | [指定导出通道时省去会话](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/desktop/src/export/exporter.ts#L467-L475)。[后台宿主可启用流水线](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/desktop/src-tauri/src/host.rs#L545-L550)。[方法](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/engine/host/rpc_router.cpp#L71-L79)和[路由](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/engine/host/rpc_router.cpp#L116-L126)还要求有流水线、无会话、无 `pair` 字段和普通非空来源路径。`render_proof` 不走这两个导出通道 | **新句柄的机型提示为空**。[流水线直接把请求参数传入引擎](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/engine/host/export_handlers.cpp#L1009-L1046)，随后才把探测元数据记入宿主。该预测限没有手填提示的请求 |

[共同打开函数](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/engine/host/session_handlers.cpp#L1119-L1154)向 Bayer 和普通图像分支传递原参数。[导出应用快照](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/engine/host/export_handlers.cpp#L494-L502)也没有从 EXIF 补提示。[快照差量](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/engine/host/session_handlers.cpp#L1753-L1768)会把未知键再送参数校验，因此不把手填私有提示当作正常导出或修复对照。

## 3. 反例的输入和预期

沿用 [C1 提示原字节与两张答案表](../../engine/tests/imaging_next/camera/c1_cases.py#L7-L34)。以下 H 是提示编号，F 是[合成文件编号](../../engine/tests/imaging_next/controls/camera_probe/FILES.md#L9-L16)。原六份文件来自同一个 128 × 96 RGGB 场景。[历史关闭路径](CAMERA-FILES.md)观察到的对应关系为 F01→H02、F02→H08、F03→H04、F04→H09、F05→H10、F06→H11。新版本要重新核对解码器实际交付的字节。F07 原先打不开，不能充当双空提示。新增 X 仅为字符串及调用顺序设计，不增加文件或机型覆盖。

| 输入 | 现有逻辑预测，假定提示完整且自动选择 | 目标与能排除的错误 |
| --- | --- | --- |
| H01、02、05–07 | `sony_a7m4` | 同左。核准别名仅限原合成表，H07 含重复的 Sony。防止用全拒掩盖错选 |
| H03、04 | `sony_a7r2` | 同左。防止所有 Sony 都返回 A7 IV，也检查优先顺序 |
| H08–17、19–20 | `sony_a7m4` | 全部应返回空。含 FX3、`ILCE-7M40`、H12 仅品牌加一个尾空格、错误厂商和尾随字符。F02 等若因提示先丢失而返回空，不算正确拒绝 |
| H18、宿主双空、缺字段 | 都可落到空提示 | 记录“空字符串”和“键不存在”的区别，均不得沿用上一张的配置。文件打不开单列为未进入选择 |
| H21 | 与 H02 相同的提示 | 预期选 A7 IV，黑白片不得乘响应矩阵。不新增独立身份 |
| X1 `Sony ILCE-7RM2X`、X2 `Other A7R II` | 先命中 `sony_a7r2` | 新设计均应拒。即使只收紧 A7 IV 分支，这两项仍能检出更早的子串误认 |
| X3 同一合成提示序列 H02 → H18 → H04 → H02 | 依次为 A7 IV、空、A7R II、A7 IV | 分次打开，固定配方和进程。每步对照相应冷开，换片后不能残留旧机型或复用旧帧 |

[旧 C1](CAMERA-C1.md)在旧研究库直接调用函数，13 条应拒项中有 12 条错配。原函数单测外层收尾失败，GPU 批次未进入自动段。此次比对 `bf752a2a` 与 M 的 `camera_ssf.cpp` 和头文件无差异。表中的“现有逻辑预测”用于识别旧行为，目标列用于验收，两列不得互换。没有重新统计错误率。

## 4. 能把不同原因分开的对照

**先看正例 F01。** 固定一份合成输入的同一文件版本，普通单图、有效区和方向不变。处理版本 PV2、`compatible16`、原片白平衡、无镜头修正、无 DCP、无修整、无局部层、固定内置 50D 与 2383、手动 0 EV、固定种子及全部随机项。同一构建、后端、资源和调度。首选对照均以有效全幅为终点，每次从干净会话开始。以下是待评议的设计，未运行。

| 编号 | 最小动作和对照 | 必须看到什么，怎样推翻假设 |
| --- | --- | --- |
| A0 冷开 | 全幅冷开两次，每次 `auto`。另用同图 `off` 和显式 `sony_a7m4` 分别冷开 | 首先确认提示 H02、自动和显式均选 A7 IV，关闭不选。自动与显式有效矩阵应一致。两次冷开不稳，或显式与关闭不能在有效矩阵和非中性色块上分开时，不得判定画面影响 |
| A1 升档 | 无预取，先请求 `half_size=true`，再以同一设置请求全幅。与 A0 的全幅终点比 | 仅收实际半幅 Bayer、原句柄升档成功者。提示仍为 H02。若已直接全幅、半幅重试或另开句柄，均不能归入 A1 |
| A2 重建 | 和 A1 相同，仅在升档前额外发一次同配置、同半幅的 `redecode`。先核实同句柄重算，再请求全幅 | 重算后应仍有 H02。[源修订已增长](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/engine/host/session_handlers.cpp#L1550-L1556)，[可升档标志也被清除](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/engine/src/pipeline/engine.cpp#L4078-L4089)，升全幅又不满足同尺寸分支。预测换句柄时 H02 → 空，`auto` 仍在。若确实重建且新句柄仍收到 H02，推翻该路径的丢失假设 |
| A3 延后开启 | 先用 `off` 各走一次 A1 和 A2。到全幅后只将响应改为 `auto`，随后改为显式 A7 IV，再关回 `off` | [更改响应会重建管线](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/engine/src/pipeline/engine.cpp#L3263-L3273)并[使旧负片失效](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/engine/src/pipeline/engine.cpp#L3341-L3370)。检查关闭时的源与配置、开启后的实际选择和回退结果。若仅 A2 开启自动后选不到配置，且显式能选回 A7 IV、回退与原关闭一致，则支持“提示丢失被关闭掩盖” |
| A4 预取 | 同一半幅请求，分别走已证实的预取命中和冷开未命中。两组最终都与 A0 比 | 命中直接全幅时也应注入 H02。先核 `prefetch_hit`、`full_resolution`、源尺寸和帧代次。若只是少了一次升档，不能归为提示修复 |
| E1 导出 | 固定全幅 `export_frame` 请求，无 `session`、无 `pair`，同一 `source_path`。普通宿主与启用 `--pipeline` 的宿主分别导出同规格 TIFF16，隔离输出位置。每侧分别用 `auto`、`off`、显式 A7 IV | 先证实两侧分别进入普通私有打开和流水线。预测前者 H02、后者空。若两侧的自动选择都收到 H02，则反驳流水线缺提示。关闭或显式也有差异时，提示不能单独解释结果 |
| E2 会话导出 | 同一有效全幅、同一会话和匹配的解码参数，分别接在 A1、A2 后。另让会话白平衡与请求不同，转私有打开，对照**请求白平衡**的独立冷开 | 复用者继承各自提示，私有重开者重新获取 H02。若只改 `half_size`，现有会话比较未检查该键，必须另核源尺寸，不能把半幅输出差异算成机型差异 |

A2 是**宿主协议反例**。[桌面去重](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/desktop/src/state/session.ts#L1381-L1408)可能跳过相同设置，[常规解码请求](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/desktop/src/shared/whiteBalance.ts#L123-L163)也不主动带半幅标志。不能声称普通用户会走这一序列。直接检验桌面可达性还需另行观察真实请求、重试与取消。E1 的实际通道要由路由和[流水线完成记录](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/engine/host/export_handlers.cpp#L1072-L1077)核实，单看 `source_path` 或 [timings_ms.source](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/engine/host/export_handlers.cpp#L449) 不足以区分两种私有打开。

### 单独防止把解码差异当作机型误认

- **处理版本与尺度。** 与同版本、同尺寸的冷开结果比较。[GPU Bayer 分派](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/engine/src/pipeline/engine.cpp#L1088-L1112)在 PV2 全幅且源宽高均至少 9 时才选 RCD。设计 8×9、9×8、9×9 和 9×9 半幅四个分派边界，预期仅第三项在 PV2 走 RCD，PV1 均走常规核。仅为分派条件反例，不预设这些尺寸可被文件解码器接受。另将 PV1 → PV2 → PV1 的末帧与 PV1 冷开比较，不能直接要求两个版本逐像素相同。
- **解码配置与相机响应。** [CPU 前置条件](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/engine/host/image_io.hpp#L153-L158)与[白点下的配置判定](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/engine/host/session_handlers.cpp#L578-L600)决定能否尝试 GPU Bayer。不改变像素的配置仍可能走 GPU，但请求过配置会限制升档和重算。后续如获准，按解码配置关／有效、响应关／显式各交叉一次，记录实际应用次数、白点与矩阵。双光源、镜头操作码和自然回退另列。不能由两个开关都开推断发生重复校正。
- **旧作与失败。** 保留缺字段、`off`、`auto`、显式 A7 IV、未知字符串五种配方原文。分别核读入值、发送值、重开值和原文有无变化。另用非法原生配置验证拒绝后原会话不被改写。未识别处理版本按[旧作保护规则](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/desktop/src/shared/sidecar.ts#L274-L292)单列，不用一次成功回退覆盖其他失败。

## 5. 记录和停止条件

1. **先核路径。** 每次记录合成输入编号、版本与帧代次、文件版本、会话内源修订号、宿主会话和引擎句柄代次、命中及重试、请求和实际半幅状态、解码后端、核、白平衡和实际输出通道。固定有效区、CFA、黑白电平、方向、通道尺度与高光恢复。X3 依序换片，A2 预期源修订号递增。出现计划外换片、取消、旧帧覆盖或文件版本与预期不符时立即停止该组。
2. **再核身份。** 分别记录探测字段、提示字段是否存在及原字节、引擎保存值、响应选项、选择结果、黑白旁路、降级原因及乘法次数。正例须全部命中，拒绝集误命中须为零。丢了提示、全拒、全返回单位阵、拿上一代输出冒充本次结果，都应被单独识别。[普通回执](https://github.com/Markhhyu/ClearRoll/blob/05eefb824f9434b69534556ddb327e7a4730f79e/engine/host/session_handlers.cpp#L1168-L1196)不足以提供全部内部值。缺观察点记未验证，不从成片反推。
3. **最后看影响。** 先确认全幅线性解码结果一致，核对基础矩阵、响应矩阵和实际上传的九个 FP32 值。中性灰之外另设三个非共线的彩色探针，例如线性 ProPhoto 的 `(0.6,0.2,0.1)` 及两次循环移位，独立于文件组。完整预览对完整预览，TIFF16 对相同色域、位深、尺寸、重采样和裁区的 TIFF16 解码像素。先核同版重复和无探针对照，记录首差阶段、变化像素数和最大绝对差。若解码源已不同，暂停把偏差归因于机型响应。只在自动分歧、关闭和显式对照稳定、回切可重现时才提出单项复验。没有同条件像素证据，不下画质结论。

**本轮到此结束。** 本轮只读冻结源码和既有合成记录，完成反例设计。两位复核者分别核对机型选择与 RAW 路径。没有新增样片、设备批次或产品改动。最先值得判断的是 A0–A2 的提示是否分叉，不能据此自动开跑 E1 或扩大样本。若要进入动态验证，须另行确认输入、可观察性、独立判据和资源预算，按 [B1–B4 与逐路线要求](WORK.md#route-signoff)重新审查。保留历史失败及原停止条件。C1 未通过，C2 继续暂停，无产品提名。
