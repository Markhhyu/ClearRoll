# 研发任务台账与并行派单

<a id="independent"></a>

## 第五版 · 独立研发任务

**2027-01-01 排期基线**　研究 [a864f755](https://github.com/Markhhyu/ClearRoll/commit/a864f755ab9038881510ada701652697e33df2da) · 产品 [c8ac409c](https://github.com/Markhhyu/ClearRoll/commit/c8ac409c341adca0d48830ca9da2eec94ebc4f16) · [研究决策](REVISION-5.md#intake) · [产品接收范围](https://github.com/Markhhyu/ClearRoll/blob/main/docs/ledger/RESEARCH.md#independent)

**接手先看本表。** 研究集成人维护派单，执行人和独立复核人在[任务卡](#task-card)登记各自的可追溯标识。R-46、R-47、R-48 合成批均已结束。下一项先评议 R-49 的身份对照，暂无产品提名。原任务号、反例、累计投入和[逐路线签收](#route-signoff)继续有效。新编号用于区分要回答的问题，不重置预算。

| 优先级与课题 | 当前状态及责任角色 | 第一份能改变决定的证据 |
| --- | --- | --- |
| P0 · [R-46 换印片](#r46) | [首轮已验证，关批](R46-PRINT.md#review)。印相 CR46-cfd1，独立复核 R46-RV1 | 暗灰和中暖色两序均由材料主导。停止由中灰外推全图，无产品候选 |
| P0 · [R-47 逆光 RAW](#r47) | [第二轮数字链已验证，关批](R47-DETAIL.md#review)。执行 CR47-cfd1，独立复核 R47-RV1。实拍恢复受阻 | [等亮度补测](R47-DETAIL.md#matched)八格全降，六处单通道变号。极暗块有一例到打包才完全合并 |
| P1 · [R-48 颗粒和光晕](#r48) | [第三轮合成机制已验证，关批](R48-TEXTURE.md#review)。CR48-cfd1 执行，R48-RV1 独立复核 | 同直方图置乱 63/63 可分，同频谱随机相位 0/36 可分。斜边的远近归因失败。保留 50D 标定，缺独立片卷 |
| P1 · [R-49 机身和校色](#r49) | C1 未过。相机研究，独立复核误配与旁路 | 分开定位机身匹配与提示传递。只有 C1 和 S1 满足条件才比较校色 |

**首轮投入估计。** 四题共享新增 4–8 小时研发与独立复核，含失败、准备和收尾。其中独占设备预计 1–2 小时。上限分别为 8 小时和 2 小时，实际取获准额度、原限制和本轮上限中更严者。首轮只选一个主问题。动手前写明原题累计投入、本次新增依据、样本数、轮次与剩余额度。数值未知须标明，不能据此推断有余额。未核许可、设备、资源余量或关键参考时，仅准备不依赖它们的部分。此表不授权读取素材、上机、改产品或另开旧批次。

<a id="r46"></a>

### R-46 · 换印片后，肤色、高光和暗部为何变化

**首轮任务卡。** [冻结对照与预算](R46-PRINT.md#freeze)。基于研究 `dbe537b2`，产品对照 `5d95b383`，仅改研究探针和记录。印相 CR46-cfd1 负责实现与采集，R46-RV1 独立核光谱、分派、错例与判读。只对合成平场提问，未启动任何实拍或扩批。

**验收与停止。** [首批采样缺失](R46-PRINT.md#stop)，拒收后只修订 CPU 统计窗口并增加内存保护。复测 14 个冷进程和独立复算通过。[九个非中灰块](R46-PRINT.md#result)有五块支持滤色主导，两块材料主导，两块不足。最强反例为中暖色，材料领先 1510 / 1176 个 RGB16 码。无改配方提名。本轮新增研发和独占按 45 分钟、5 分钟保守扣减，旧 A/B 另计，见[用量明细](R46-PRINT.md#review)。无独立参考或默认路径新准入不重开。研究 [#596](https://github.com/Markhhyu/ClearRoll/pull/596) 和[产品索引 #597](https://github.com/Markhhyu/ClearRoll/pull/597) 已分别合入，两线未改默认值。

**以下保留开题时的判据。** [旧中灰实验](R05-PRINT-AB.md#path)在该探针上固定 2383 滤色换材料，最大变化 0.001281 挡，再恢复 2393 滤色为 0.255990 挡。只到印片感光曝光量，不能解释最终 RGB。**待推翻的假设是滤色影响在非中灰区域仍然占主导。** 这会影响先研究滤色校准还是材料响应。保留[原始反例和用量](R05-PRINT-AB.md#review)，不重跑中灰或首笔扩展批。

1. 从[现有探针](../../scripts/v5-quality/README.md#print-ab)、[实际分派核对](R05-PRINT-PATH.md)和 [printing.cpp](../../engine/src/core/printing.cpp) 入手。拟先用一份可追溯的合成阶梯与肤色、亮部和暗部色块，在同一构建冻结 50D 负片、处理版本、光源、曝光、扫描和输出。先按 [B5 印相条目](#route-signoff)单独核准这组输入。按[单变量设计](R05-PRINT.md#最小可推翻对照)统一走光学印相，关闭色相修正与随机项，读回最终生效的滤色，确认负片输入相同。实际默认查表和色相路径另列。
2. 2383、2393 各配两套中性滤色。按两个顺序分别只换材料、只换滤色，核印相 CMY、扫描与最终同域 RGB。预先固定各区域有符号差、幅度比较方法、重复误差与最小有意义差值。逐区比较两种顺序并列出交互项。只有两种顺序中滤色效应都超过材料效应且超过预设差距才能在该区支持假设。反转即报告反例，不给整图分摊固定比例。
3. 复核人检查冷算重复、恢复起点、故意错绑滤色及材料标签。若没检出错绑、观测改变输出或无法核实分派，停止归因。只有两张默认图就只报组合差。输出逐区对照与首个分歧节点，证据足够才提出单项候选。合成色块不能代签真人肤色、偏好或物理还原。

<a id="r47"></a>

### R-47 · 提亮逆光人脸时，哪些细节仍然存在

**任务卡。** 基于研究 `f8c337cd`，产品背景 `42f85c38`。CR47-cfd1 执行合成 Bayer 分段对照，R47-RV1 独立核输入、实际分派、纹理相位和输出。见[预登记和预算](R47-DETAIL.md#freeze)。只改研究探针与记录。

**验收与停止。** [14 个冷进程、独立复算](R47-DETAIL.md#result)表明，暗暖纹理在调色前仍可分辨。无胶片和固定印相各有 7、1 个区域的调制下降超过 257 码。停止由近黑减少推断细节恢复，不据此替换 RAW 重建。新增研发和设备保守扣减 45 分钟和 5 分钟，含上轮分别累计 90 分钟和 10 分钟。已随 [#598](https://github.com/Markhhyu/ClearRoll/pull/598) 合入。第三轮[等亮度补测](R47-DETAIL.md#matched)最大下降 5478.9 码。只在有整幅保护候选或获准配准短曝时重开。

**原判据。** [逆光样本](R05-PORTRAITS.md#native-check)阴影 +20 后近黑减少，局部起伏未增。先用已知输入的阶梯叠加细线与低反差纹理，对照无胶片、固定印相和输出，逐段检查通道剪切、局部梯度与纹理方向。若输出前仍可分辨，优先研究压缩或印相。若场景线性阶段已丢失，转查解码与重建。保护肤色、亮部过渡和暗发，新增反转、假细节或退化即退回。只减少黑白端计数不算恢复。

[短曝光参考](RAW03F.md)须有独立包围、配准和有效区域。缺证时只交数字链定位。不得复筛同快门对、重启已否决的 [RAW02L](RAW02L.md) 或借用 [R-10 全幅旧预算](STAGE1-INPUT.md)。[RAW 原判据](RAW-QUALITY-V3.md)继续生效。

<a id="r48"></a>

### R-48 · 50D 的纹理和亮边是否符合材料依据

**任务卡。** [预登记和成本](R48-TEXTURE.md#freeze)，基线 `959ff317`。CR48-cfd1 负责合成和采集，R48-RV1 独立核查三层实际种子、光学开关和负结果。仅研究。未修改产品材料、配方或默认。

**验收与停止。** [三档平场、斜边与亮盘](R48-TEXTURE.md#result)首次 17/17。可识别简单置乱，无法排除保留复互谱的随机相位。线性输出蓝通道偏度相差 0.769 仍可有相同功率谱。眩光在斜边近远两处都更强。停止用这两项判据验真。待独立片卷、扫描传播或能区分同谱反例的新依据。含 R-47 补测保守扣减 45 分钟研发、5 分钟独占，三轮累计 135 和 15 分钟。[复核](R48-TEXTURE.md#review)限定通过。产品接收待下次跨线同步。下一项由研究集成人先评议 R-49。

按[材料来源和独立分组](data/README.md)及[光学方法](VALIDATION.md)区分片卷、工艺、扫描和印相。先核 D1/D2 所需来源与测量单位。选一个有独立参照的参数族，锁定曝光与输出。平场分曝光、多种子比较方差、通道相关和功率谱。点光或逆光边缘分离光晕与相纸眩光，比较径向扩散和 MTF。反例是均值接近但纹理频段、色偏或边缘细节恶化。保留现有 50D 对照。缺对应参考只做模拟和可辨性评估，不拟合实测参数。没有独立片卷不进 D3，[Portra 固定种子](R05-BATCH-PROOF.md)不签 50D。

<a id="r49"></a>

### R-49 · A7 IV 校色差异来自识别、传递还是模型

[历史误识别](CAMERA-C1.md)与[重解码丢提示](CAMERA-RAW-R4.md)可独立发生。先在许可范围内比较现有匹配与严格别名候选，固定同一线性输入，区分首次打开、升档、换句柄和导出。核机型提示、实际矩阵、像素和关闭旁路。核准别名全中，应拒项误命中为零。全部回退、只读元数据或关闭后成片漂移均失败。缺新候选或新判别依据不重复旧批。

C1、S1 满足前置后，才在 C2 固定重建路径，逐个分离机身响应、白平衡和 DCP，比较不同光源下肤色、非肤色、灰轴与最坏误差。独立实拍 C3 仍等 C2、A3 和独立组。不能从一次命中推断色准，不能把识别修正直接当成新光谱候选。

**每轮回填本表对应行。** 链接任务卡、实际提交和复核结果，列出本轮决定、最大反例、剩余阻断和下一责任人。无新判别证据时按[候补与停止规则](#next-two)处理。以下是原始交接记录，保留当时的待验项，不作为当前派单。

<a id="r05-offline"></a>

## 第五版 · R-05 历次对照与产品交接

**R-05 → P-44 · [精细打样与颗粒](R05-STYLE-PROOF.md#proof-order)。** 单张交付与同会话打样逐码一致。跨会话另见[后台批量和界面种子](R05-BATCH-PROOF.md#ui-grain-seed)。

**2026-12-31 · 历史对账。** [产品 3abfa34a](https://github.com/Markhhyu/ClearRoll/tree/3abfa34a195af0234ff8aebcb842cb90118894ab) 与[研究 6fcb0218](https://github.com/Markhhyu/ClearRoll/tree/6fcb0218b60bbeb69ea80f2e222343d41794dc40)。按[研究顺序](REVISION-5.md#intake)分项交接。原报告的 R-05 编号和停批记录保留。上次调整规划未新增实测。其后[第一轮人像试印](R05-PORTRAITS.md)采用产品 39b76c79，分别记录半尺寸 RAW 和实拍衍生 TIFF 桌面结果。

| 承接 | 已核范围 | 待验与停止条件 |
| --- | --- | --- |
| R-05 → P-44、P-17、P-24 | [三张人像](R05-PORTRAITS.md)九份半尺寸打样与文件在显示精度下相同。室内 2393 的差异随输出意图切换复现。用户确认主动删除 A、B 原片目录，两份原件无法终检。C 原件复核通过，三份隔离副本均与初读一致。[同帧归因](R05-CROSS.md#p44)、[非零放相](R05-STYLE-PROOF.md)和[片边与 EDR](R05-STYLE-EDGE.md)仍保留。[全尺寸复查](R05-PORTRAITS.md#native-check)已从三张 RAW 核七份 TIFF16，编辑器软打样缓冲与文件降位相同，画布最大差 1 码。[普通预览](R05-PORTRAITS.md#ordinary-display)在 100% 的七个共同区域与成片降位相同，室内适屏均差下降 45%–48%。[松手至细节](R05-PORTRAITS.md#pan-release)另验两张实拍各两轮，候选平移中位约 93 毫秒。[试印到采用](R05-PORTRAITS.md#raw-adoption)复核六个原尺寸局部、两次单张采用、6400 K 保留与 TIFF16 登记。冷建表改为最多四路，六格中位仍多 42.5 毫秒，在本机预设范围内。[立即放大](R05-PORTRAITS.md#zoom-memory)原版 206 MiB 停批，候选四轮均完成。稳定顺序中位 1519.5 → 1514.5 毫秒，另列快速组无原版完整耗时。[同尺寸对照](R05-PORTRAITS.md#thumbnail-order)显示改变派生核足以使均差从 4.06 到 1.38 码，六个原尺寸同区仍为零差 | 同格停测。逆光 2393 阴影 +20 提亮脸颊和暗部，不能推断恢复纹理。先核逆光面部、室内环境色是否影响真人选择。缺独立参考不改默认值或扩大跟随字段 |
| P-26 至 P-28 → P-29 | [三张候选](R05-STYLE-BATCH.md#scope)使用一张实拍、两张合成图。产品已修复[正常关窗漏存](R05-STYLE-EXIT.md#product)，核对[单张强停](R05-STYLE-EXIT.md#product-interruption)和[多入口手调保护](R05-STYLE-EXIT.md#product-conflict) | [冲突时的交付版本](R05-STYLE-EXIT.md#product-export-conflict)、[捕获后外改](R05-STYLE-EXIT.md#product-export-queue)和[回执前后中断](R05-STYLE-EXIT.md#product-export-interruption)已核单张。[三张中断](R05-STYLE-EXIT.md#product-batch-interruption)已核逐张提示和补导，[逐张强停和续写](R05-STYLE-EXIT.md#edit-chain)已核三张，另验切图中的保存、部分登记后的跨进程接管、整组接管、撤销与历史留存。回执不明不续写。成片、恢复与授权缺一，批量套用保持只读预览 |
| 真实桌面修图 | [P-22 原型 #520](https://github.com/Markhhyu/ClearRoll/pull/520)在原截点仍在途，后已合入产品主线，[原型提交](https://github.com/Markhhyu/ClearRoll/commit/73b3285a9128e0c734a032a55c93530bd189664a)只核合成样片 | 由产品在真实桌面比较选片、试印、单张采用与纠错，回填[产品台账](https://github.com/Markhhyu/ClearRoll/blob/main/docs/ledger/PRODUCT.md#v5-progress)。原型操作不抵实拍或人评 |
| P-12、P-13、Q-08 → R-05 | [三张成片部分登记](R05-STYLE-EXIT.md#product-registration-swap)分开验证外部换件、内容相同的不同文件和登记中断 | 产品候选只显示本批核对结果。另验恢复原件后，旧草稿与可用成片的对应关系。禁止凭旧路径自动补写 |
| 调度与传帧 | [注册后复核 #536](R05-RAW-REGISTER.md#results)的独立色卡读回有效，计时组拒收。[#537](https://github.com/Markhhyu/ClearRoll/pull/537)已合入研究线，[暂缓待发高清任务](https://github.com/Markhhyu/ClearRoll/blob/6fcb0218b60bbeb69ea80f2e222343d41794dc40/docs/imaging-next/R05-DRAG-HOLD.md#decision)及[切图验证 #540](R05-SWITCH-FULL.md#results)使用色卡。[实拍 RAW 返回](R05-RAW-RETURN.md#results)已在一张照片上核对等待、续拖和两图冷开，未移植 | 不重复相同色卡延时。更早续拖、一次手势一步撤销及跨样本稳定性未签收，按[调度重评条件](REVISION-5.md#desktop)处理，不阻塞独立试印 |

**2027-01-01 · P-13、Q-08。** [桌面合成项目](R05-STYLE-EXIT.md#post-restore)对照了同一条路径分别对应两份当前回执的情形。不能用历史标记替代当前可用性。下一项先查编辑中换版的保存与拒绝路径，未放开自动补登或重试。

**2027-01-01 · P-13、Q-08。** [跨入口成片换版](R05-STYLE-EXIT.md#post-conflict)已核对实际输出、当前窗口、写入时序及项目历史。未保存文案的保护止于当前窗口。下一项用原生 `post-save` 区分同渠道冲突和另一渠道独立更新。

**2027-01-01 · P-13、Q-08。** [两入口并发编辑渠道草稿](R05-STYLE-EXIT.md#post-channel)分开核验本地选择、CLI 回执、持久化和重开。后续回到 P-28 的逐张连续编辑，检查换片过程中强停时其余照片的最后确认版本，继续保持组写限制。

**R-05 → P-44 · [颗粒与相纸眩光](R05-PORTRAITS.md#grain-glare)。** 合成 DNG 四格对照和显式种子诊断已核。保留默认，下一项分开核精细打样和实际交付的颗粒取样。

### 已有分项实测与原反例

**2027-01-01 · [快速切图的保存归属](R05-STYLE-EXIT.md#switch-save)。** 七组主线、两组候选，另有三组画面对照。已核迟到回执、同图追加、失败重试与回切。主线同图绿点仍会误报，下一项核对撤销后切图。

**2027-01-01 · P-44 回填 R-05。** [三图批量复算](R05-BATCH-PROOF.md)，产品 [#590](https://github.com/Markhhyu/ClearRoll/pull/590)。沿用产品同版 Windows 实测，24 次前台打样、29 个批量宿主、111 份 PNG，含混排补组。已复核请求归属、文件与颗粒取样来源，未在研究引擎另跑或合并产品代码。另在合入后的产品 `5ab221a2` 补[界面固定颗粒](R05-BATCH-PROOF.md#ui-grain-seed)和[封面恢复与另一渠道交错保存](R05-STYLE-EXIT.md#post-restore-channel)。两项共用一次构建，分别按照片修订和项目修订复算。

**2027-01-01 · [撤销拒写后另一入口提交](R05-STYLE-EXIT.md#close-conflict)。** 关窗保护已核到写入次数、提示、画面和重开文件。保存标记另跟 #558，未验整组接管。

**2026-12-30 · [持锁编辑、退出与重开](R05-STYLE-EXIT.md)。** [#523](https://github.com/Markhhyu/ClearRoll/pull/523) 已合入研究线 `ed1bd578`，固定产品 `4f6d289d`。本轮未改产品或迁移旧作。

**2027-01-01 · [保存拒绝与退出](R05-STYLE-EXIT.md#close-undo)。** 主线按真实写入结果决定关窗。产品候选修复重试成功后仍不能设置定调片的问题。失败状态的旧绿点另跟 #558。

**2026-12-31 · 产品回填。** [#524](https://github.com/Markhhyu/ClearRoll/pull/524) 已合入研究线 `5e0360f3`。[产品 #525](https://github.com/Markhhyu/ClearRoll/pull/525) 由 P-26、P-28 承接。[正常关窗](R05-STYLE-EXIT.md#product)已复现并验证修复。产品和回填均已合入。

**2026-12-31 · [撤销后快速再拖](R05-UNDO-REFRESH.md)。** [产品 #525](https://github.com/Markhhyu/ClearRoll/pull/525) 合入 `3abfa34a`，[研究 #526](https://github.com/Markhhyu/ClearRoll/pull/526) 合入 `8e75d6c1`，[研究 #527](https://github.com/Markhhyu/ClearRoll/pull/527) 合入 `61898966`，[研究 #528](https://github.com/Markhhyu/ClearRoll/pull/528) 合入 `1e06a4f2`，[研究 #529](https://github.com/Markhhyu/ClearRoll/pull/529) 合入 `7d80dd63`，[研究 #530](https://github.com/Markhhyu/ClearRoll/pull/530) 合入 `12ca13e6`，[研究 #531](https://github.com/Markhhyu/ClearRoll/pull/531) 合入 `0b6d1e69`，[研究 #532](https://github.com/Markhhyu/ClearRoll/pull/532) 合入 `f0370492`。[真实桌面复验 #533](https://github.com/Markhhyu/ClearRoll/pull/533) 合入 `b1823e81`。[实拍等待归因 #534](https://github.com/Markhhyu/ClearRoll/pull/534) 合入 `f1afa215`。[Release 与调试连接对照 #535](https://github.com/Markhhyu/ClearRoll/pull/535) 合入 `e0140765`。[注册后逐点复核 #536](https://github.com/Markhhyu/ClearRoll/pull/536) 合入 `20cda2d8`。[首拖与高清暂缓 #537](R05-DRAG-HOLD.md)合入 `6fcb0218`。[切图对照 #540](R05-SWITCH-FULL.md)合入 `5a95ec65`。[实拍返回对照](R05-RAW-RETURN.md)沿用相同产品代码。产品只保护正常退出。研究用本地独立桌面挂接 SQLite 草稿，未移植到产品。

**2027-01-01 · [保存中撤销再换片](R05-STYLE-EXIT.md#undo-save)。** 产品实测对照正式替换、回执和画布。未替换的撤销在强停后不能当成已写成。下一项核对正常关窗遇到真实拒写。

| 任务 | 实测与反例 | 状态和下一步 |
|---|---|---|
| [实拍 RAW 原图高清恢复](R05-RAW-RETURN.md#results) | 切换失败、快速切回后重等 400 ms，高清分别在 557.5、532.6 ms 呈现。沿用截止时间为 133.1、168.1 ms。约 450 ms 后续拖，原有 3、4 次普通更新，候选各 25 次线性绘制。八例排空冷开双图正确 | [取舍](R05-RAW-RETURN.md#decision)。原策略两次拆成两步撤销，候选各一步，输入总时长增加。未签更早续拖、未确认即强停或跨样本稳定性，暂不移植 |
| [切图等待与高清归属](R05-SWITCH-FULL.md#results) | 原方案在取消确认前启动 A 的高清，快速点回 A 仍可能打开 B。先记最新选择后保住 A。正常切换只发 B，读稿失败只恢复 A 一次 | [边界与取舍](R05-SWITCH-FULL.md#decision)。末笔验证限保存排空后强停冷开。原图高清恢复更晚，实拍见上行，未签永久失联，暂不移植 |
| [首拖与高清暂缓](R05-DRAG-HOLD.md#results) | 按住时释放捕获，9 点就提交，433.1 ms 后才收到松手。色卡读回原版 0/25、候选 14/25，松手后都发布高清，确认后强停能恢复末笔 | [证据边界](R05-DRAG-HOLD.md#decision)。独立计时 0、15、14、0，按每拖 25 点计。注册前等待仍在，切图等取消确认可能重排旧图，未移植 |
| [注册后逐点复核](R05-RAW-REGISTER.md#results) | 原版重放 9 份历史实拍顺序，重现 3 次零更新。独立色卡读回分别画出 21、0、6 个位置。高清渲染先挡住输入，底图替换后旧视口被注销。手势冲突另有受控反例 | 首拖不完整，六例计时未通过。[后续对照](R05-DRAG-HOLD.md)单列。保留失效和末笔保护，新增实拍受显存限制，未移植 |
| [Release 与调试连接](R05-RAW-RELEASE.md#results) | 同一前端和宿主。Release 自动化完整传输两次 0/25，复用两次 25/25，均找回末笔。窗口消息组两次独立断连观察仍等 214.5、214.8 ms，各丢 3、2 点 | [中断组与验收边界](R05-RAW-RELEASE.md#decision)。显存不足，断连反转和独立像素组未完成。零绘制和丢点均未通过。未移植 |
| [实拍反拖的首帧与输入](R05-RAW-GAP.md#results) | 原传输空档 235.4、226.5 ms，等 WebView 收图占 83%～85%。新旧图像逐字节相等才省去重传，两次均为 0.4 ms 开始编码，最长输入间隔从 98～112 ms 降至约 33 ms。六例冷启末笔一致 | 只签单机、单图、研究构建。见[复核与重启条件](R05-RAW-GAP.md#decision)。[Release 另核](R05-RAW-RELEASE.md)，不直接引入缓存 |
| [撤销再拖与中途两倍缩放](R05-UNDO-DESKTOP.md#results) | 真机色卡线性绘制 11→25/25。实拍无读回 ABBA 为 0、21、20、0/25，候选仍等 232.5～240.1 ms。色卡旧路径缩放后仅第 6 代和同值预览，候选色卡、实拍均以第 7 代恢复 | 仅签同图、回执与排空后强停。实拍原路径在缩放前无绘制，未成对。保留补交，不全局去等待。[等待归因已补](R05-RAW-GAP.md)，不移植 |
| [撤销后快速再拖](R05-UNDO-REFRESH.md#results) | 软件渲染同一序列，原等待 17/25，提前准备 25/25。中途失效并扣住临时回执，原型旧路径仅有第 20 个临时值，候选冷开为第 25 个最终值 | 只签合成诊断。原生写入、真实会话状态分验。当轮独显未准入，整机补验见上行 |
| [持久化确认](R05-DRAFT-DECISION.md#results) | 原生 3 × 5，提交前只能见上次状态，提交后回执未到也能恢复。桌面持锁再拖可找回第二次松手。撤销后 250 ms 快接，登记开、关均收齐 75 个输入，中段线性绘制各 12/25、13/25 | 保留即时响应、后台逐次提交、核准回执再提示。只验合成单图，未签收连续画面或提交前强停。预览失效见上行，另核[失联对账](R05-DRAFT-DECISION.md#decision)，暂不移植 |
| [拖动临时快照](R05-DRAFT-PREVIEW.md#results) | 松手即强停，A 一次仅起点、一次最终编辑，B 两次均救回等值的临时预览。按住段准入中止，单例可落后一笔。9 个保护用例中，取消发送前中断会再现已放弃的值 | 已验证单手势上新决定落盘后的撤销、取消与切图。[确认和作废时机](R05-DRAFT-PREVIEW.md#decision)见上行，失败重试另验。暂不移植产品 |
| [滑块与松手恢复](R05-DRAFT-SLIDER.md#results) | 单图 PV2 真滑块 16 组。快拖强停适应窗口 4/4 仅找回起点，放大 8/8 落后 1–2 笔。慢拖 2/4 找回末笔。两倍快拖 16 个计时手势中 14 个无新照片帧 | 控件响应与照片刷新分验。临时快照见上行，另查放大时过时帧。未验实拍、物理显示和正式恢复 |
| [末笔登记](R05-DRAFT-LATENCY.md#results) | 合成桌面 16 组。正常写入，逐笔与合并待发的末笔可见上界中位数分别为 103、22 ms。写前加 35 ms 为 747、57 ms。立即强停两路都可能丢末笔 | 单图同一编辑流优先验证只合并未发项。调参同步调用 P95 均 ≤0.8 ms。保留在途回执和冲突边界，真实拖动见上行，恢复交互另验，暂不移植 |
| [强停与草稿](R05-STYLE-EXIT.md#crash) | 主线强停只剩 +0.25。研究原型立即强停只找回 +0.625，最后一笔事务提交前为 +0.875，提交后为 +1。合成桌面 10 组、11 次强停。两次 RAW 未准入，不推算概率 | 旧写入与恢复写入未确认都保留待核。已修正换图后仍返回旧草稿正文的问题。登记延迟和积压见上行，另验真实恢复交互 |
| [实际桌面](R05-STYLE-EXIT.md#desktop) | 合成与公开 RAW 副本各 4 组。正常重开为 +1、旋转 180°。旧写前强停只剩 +0.25。保存结束回调输入 +1.125 后直接关闭只剩 +1 | 临时复查首次拦住，再次关窗保存 +1.125。产品额外刷新至多一轮，RAW 和色卡单次关窗均保留 +1.125。失败重试、冲突与新裁剪另有回归。未签普通拖动命中率 |
| [单库分段](R05-STYLE-EXIT.md#storage) | 两套各 11 组，含 10 次受控强停。整段持写锁会挡草稿。保留文件租约、缩短写事务后，写前和写后未确认均找回 +1。只登记到 +0.875 时，未登记的 +1 仍丢失 | 回执核验到消费之间曾被同值抢写，修正后被锁拒绝。已写未确认只读待核。独立回读 22 库、66 份旁车。未接入图形桌面 |
| [投入和交接](R05-STYLE-EXIT.md#decision) | 失败预跑、准入停止和重跑分开保留。测量互斥共 221.45 秒，桌面进程树排空。独立复核代码和脱敏摘要 | 实际草稿登记与重开、长库成本、七张范围待产品验收。P-27 另核留存。P-29 继续只读。仅产品接入或新反例重启 |

**2026-12-30 · [保存队列和未决草稿](R05-STYLE-QUEUE.md)。** [#522](https://github.com/Markhhyu/ClearRoll/pull/522) 已合入研究线 `8a763c00`。固定产品 `4f6d289d`，只验受控单图候选。合成及公开 RAW 副本各 19 组队列、14 组冷重开。未改产品。

| 任务 | 当前证据 | 限制与接手 |
|---|---|---|
| [回包归属](R05-STYLE-QUEUE.md#queue) | 原队列遇旧错误会误报，旧成功迟到会重发已提交的手调。候选核本次回执、请求、库头及文件身份，能认出自己的后续提交。同值外改、不同操作、未确认发布不会清空队列 | 成功后另读最新令牌曾误签他人提交，改为保留本次原生回执。被另一写者接续时，队列仍标待存但可能已无磁盘草稿，不能承诺重开自动找回 |
| [重开](R05-STYLE-QUEUE.md#restart) | 预览零写。明确确认后，待补旁车和更新草稿分两步完成。写成却缺确认只读待核。旧选择及重复确认不能重写 | 补写曾提前释放租约，修正后另一进程 8 次抢写均被挡。缺历史、父请求错绑、原图替换均不自动恢复 |
| [复验与交接](R05-STYLE-QUEUE.md#evidence) | 回读 64 份在用库、2 份分离库与 198 份旁车。10 项待发布中 6 项同值。实拍文件测量互斥累计 47.11 秒，已释放 | 已接续[持锁与退出验证](R05-STYLE-EXIT.md)。P-27 另算留存成本。未签 UI、断电及七张组写，P-29 只读 |

**2026-12-30 · [编辑器、后台自动保存和批量套用争写](R05-STYLE-WRITERS.md)。** 研究 `ff08b4be`、产品 `4f6d289d`。SQLite 候选通过受控存储验证，队列接入仍有缺口。使用固定产品的保存队列、编辑编码和原生 Rust 文件函数，状态与响应时点由研究适配器控制。

| 核对项 | 判据与实测 | 下一步 |
| --- | --- | --- |
| [三个独立进程](R05-STYLE-WRITERS.md#race) | 整份写回会抹去已确认操作。只核保存代次在六个顺序中仅两次留下最新手调。先登记手调，六种顺序和四次同时放行均只提交最新 B，C 可独立套用 | 首次旧连接锁忙停批，统一等待后完整重跑。拒绝只靠保存代次决定新旧 |
| [保存与重开](R05-STYLE-WRITERS.md#queue) | 复现旧版本待发布时新草稿登记失败。限定同一编辑器及正确上笔后，确认到达可继续保存，确认缺失则保留草稿。联合组重开 B、C 各一代，旧自动保存被映射为冲突，队列仍标待保存 | [队列后续验证](R05-STYLE-QUEUE.md#decision)已核受控归属和重开。[持锁退出](R05-STYLE-EXIT.md)已测，产品另验提示和修复 |
| [旁车与范围](R05-STYLE-WRITERS.md#files) | 最终合成、RAW 副本各 10 组。复查 20 库及 60 份旁车。B 的 8 项待核中有 4 项内容相等。独立复核脚本与脱敏结果，实拍文件测量锁合计 18.09 秒，已释放 | 显存未稳定达到 5400 MiB，未启动图形桌面。P-27 另核历史和草稿留存。未签真实 UI、交付或七张范围，P-29 继续只读 |

**2026-12-30 · [三张风格套用及中断恢复](R05-STYLE-BATCH.md)，[#521](https://github.com/Markhhyu/ClearRoll/pull/521) 已合入 `ff08b4be`。** 研究 `1245a536`、产品 `4f6d289d`。A 为合成来源，B 是有曝光和白平衡手调的公开 RAW，C 是有局部蒙版的合成图。比较只读、旁车加操作记录和 SQLite 修订库加旁车。研究驱动调用原生桌面读写，未增加产品功能。

| 核对项 | 实测与反例 | 交接 |
| --- | --- | --- |
| [逐张保护](R05-STYLE-BATCH.md#matrix) | B、C 均只变印片与绝对放相亮度。B 手改再调回后拒绝旧批撤销，另改来源并明确确认才再套用一次。预览后改曝光仍保留 | P-26 需验证真实编辑器接管和跨进程写入。未核长期逐字段跟随 |
| [中断与撤销](R05-STYLE-BATCH.md#recovery) | 主批 22 组，独立补验 6 组，共 15 次中断、62 次重复请求零新增写入、31 次变参拒绝。独立核 105 份三张快照和 84 份最终旁车。补批直接从持久副本撤销，4 次主动丢弃保存结果后核到落盘 | 尚未派发与已派发未确认分开。独立日志无法认领缺确认的写入。SQLite 可证库内代次，不能推断旁车一致。P-28 保留人工核对 |
| [投入与退出](R05-STYLE-BATCH.md#decision) | 预跑一次采集错误，启动前停止。含建样、两次预跑和两批实验，设备约 232 秒 / 30 分钟，锁已释放。独立复核脚本及脱敏统计，受控单写者范围通过 | P-27 另核留存、空间不足和清理。三张候选判别结束，未验真实整组打样与交付、七张范围或断电。P-29 保持只读 |

**2026-12-30 · [片边和联动调整的单张验证](R05-STYLE-EDGE.md)，[#519](https://github.com/Markhhyu/ClearRoll/pull/519) 已合入 `1245a536`。** 研究 `121ac432`、产品 `4f6d289d`。一份合成色卡提供风格，同一张公开 A7 IV RAW 依次构造两个目标状态。沿用产品比较和只读投影，测试桥仅应用到隔离目标。主批 12 次交付，独立三次，原始材料限本机。

| 验收项 | 结果与适用范围 | 交接 |
| --- | --- | --- |
| [原有调整](R05-STYLE-EDGE.md#setup) | 50D 135 和 Portra 400 120 方幅分别同负片换印片，+1.25 → +0.75 挡。保留取景、暂存裁剪、片边、滤色、预闪、曝光、白平衡及 EDR 生效状态。关闭片边当次恢复原裁剪 | P-17、P-24 先核有效值。对真实记录换负片的四项冲突分别返回文字、格式、EDR 开或关的原因，拒绝项未应用 |
| [同修订打样与文件](R05-STYLE-EDGE.md#files) | PV1、sRGB、长边 1024，13 次 TIFF 在 8 位精度下零差，2 次 JPEG 的差异由 Q95 复现。关闭 EDR 改变 516,541 个 TIFF16 像素，恢复零差 | P-44 沿用精细打样和 JPEG 提示。未验证原尺寸、其他版本或偏好 |
| [反例与退出](R05-STYLE-EDGE.md#review) | 首次因重开文件标识变化停下，未导出。新批核路径、输入身份、内容摘要和进程内修订。50D 片号 12 → 28 未观察到响应。查 Cine 文字按奇偶排列，独立 12 → 13 → 12 观察到 14,139 个原码变化像素并复原 | 原响应预判保留失败。三次设备窗口约 302 秒 / 30 分钟，锁已释放。独立复核脚本与脱敏结果通过。本条件结束，P-29 继续只读 |

**2026-12-30 · [非零起点的单张风格复用与交付](R05-STYLE-PROOF.md)，[#518](https://github.com/Markhhyu/ClearRoll/pull/518) 已合入 `121ac432`。** 研究 `27fdada2`、产品 `4f6d289d`，接续下方 B。合成色卡提供已保存风格，公开 A7 IV RAW 目标先保存 50D + 2383、+1.25 挡，再经产品投影、测试桥单张应用为 50D + 2393、+0.75 挡。负片两项、成片曝光和自定白平衡均保留。只动新副本。

| 核对项 | 实测及失败证据 | 交接 |
| --- | --- | --- |
| [同修订打样与交付](R05-STYLE-PROOF.md#files) | 7 次 TIFF 在画布 8 位精度下零差。小图 JPEG 压缩前与 TIFF8 相同，Q95 复现解码差异 | P-44 保留精细打样和压缩提示。只验 PV1、sRGB、512 × 342 与半幅 3514 × 2344 的相应输出 |
| [绝对值和保留项](R05-STYLE-PROOF.md#controls) | 漏传、误加、未换片分别改变小图 TIFF16 的 175,091、175,104、175,090 个像素，各自打样仍与文件一致。恢复再冷开原码零差 | P-17、P-24 分别核计划套用的值与实际文件。未验组写、整套初始组合的总差或真实偏好 |
| [投入和复核](R05-STYLE-PROOF.md#evidence) | 两次因来源就绪条件、跨进程标识停下，均未导出。空目录整轮重做 8 次导出。三次测量合计约 215 秒 / 30 分钟，已释放 | 主控重读原始证据。独立复核脚本与脱敏统计后，补核跨位深、请求和重开，复验通过。本条件收尾 |

**2026-12-30 · [换印片与跨照片复用](R05-PRINT-AB.md)，[#517](https://github.com/Markhhyu/ClearRoll/pull/517) 已合入 `27fdada2`。** 研究 `72e90897`、产品 `4f6d289d`。A、B 在独立工作树并行，先定反例，完成后独立复核。本轮未启动宿主、GPU 或实拍，原跨批设备投入不变。

| 本轮任务 | 结果与范围 | 交接 |
| --- | --- | --- |
| [A · 50D 换印片](R05-PRINT-PATH.md) | 中灰光学常量复算，固定 2383 滤色换 2393 最大变化 0.001281 挡，恢复滤色 0.255990 挡。合成记录器分出查表、两种光学与色相分派 | [A-01 和滤色响应错配](R05-PRINT-AB.md#review)保留原误收及返修证据。未取得真机上传、同负片成片或视觉偏好 |
| [B · 只读复用](R05-PRINT-STYLE.md) | 同版 PV1、PV2 按绝对值传放相亮度。独立双向 80 个有效、44 个拒绝均符合预期。材料和有效状态另核 | P-17 维持单张采用、三张只读。P-24 逐张比较，P-29 等真实印相与保存恢复证据 |
| [C · 首笔立项评估](R05-PRINT-AB.md#c) | 暂不启动。已知合成单例的换底和越界已分开，原扩展仍作废 | 新增可复现的首笔困扰或明确印相取舍后，研究负责人先核活动零图、真实采样、资源、输入与新预算 |

**2026-12-30 · [第四批](https://github.com/Markhhyu/ClearRoll/pull/514) 已合入 [e2a61a0b](https://github.com/Markhhyu/ClearRoll/commit/e2a61a0b89c263b010ff91959d13fb1e6df90050)，产品反馈见 [#515](https://github.com/Markhhyu/ClearRoll/pull/515)。** [P-44 实测](https://github.com/Markhhyu/ClearRoll/blob/9b08ccfeacb08ef3ad5bd138c557d1dd93aae4d1/docs/product/P44-PROOF.md)在 `f0da6213` 以同一修订完成四次实机导出。两张 TIFF16 降至 8 位后与画布零差，TIFF8 直接比较零差。JPEG 画布对应压缩前像素，Q95 重编码复现文件差异。见[覆盖范围和反例](R05-CROSS.md#p44)。独立复核限脚本与脱敏汇总。产品首试等候版本切换超时未导出，空目录重做全部四项。产品测量约 72 + 28 秒，与研究累计约 718 秒分列，均已释放。

**2026-12-30 · [第四批实拍交叉完成](R05-CROSS.md#quiet)。** [#513](https://github.com/Markhhyu/ClearRoll/pull/513) 已合入研究线 [106e3748](https://github.com/Markhhyu/ClearRoll/commit/106e37484643ce6ff1282b8ae7f7677f8008a064)。产品 `1340567b`，[采集与回放 629147d8](https://github.com/Markhhyu/ClearRoll/commit/629147d87ef25daa25c87c71ebff58fb5a02bf02)。同一张获准的 A7 IV 实拍、PV1 半幅 50D + 2383。两窗含首五点共 141 点，整卡极差 39 MiB。12 个冷进程全部通过独立准入与排空，24 次请求通过。六组按原版方向依次为 V/F、V/F、V/V、F/F、F/V、V/F。压缩前线性帧相同，差异随输出端 CAM16-UCS 色域压缩互换，撤回恢复。按[回放入口](../../scripts/v5-quality/README.md#cross)复验和独立核对通过。独占 164.28 秒，已释放，累计约 718 秒。单格归因结束，未签收六格、全幅或当前产品。

**接手任务。** 保留现有打样确认和默认设置。非零放相和片边两组的单张交付已核。产品 P-24、P-44 接手单张结果时回链。P-26 至 P-28 承接[三张对账](R05-STYLE-BATCH.md#decision)、[三进程实测](R05-STYLE-WRITERS.md#decision)、[队列恢复](R05-STYLE-QUEUE.md#decision)和[持锁关窗](R05-STYLE-EXIT.md#decision)，正常关窗已有[产品复验](https://github.com/Markhhyu/ClearRoll/blob/9b328b4e0a41bbb4a57385d60c15dc0a57fc426c/docs/product/PHOTO-WORKFLOW-5.md#window-close)，[强停与草稿](R05-STYLE-EXIT.md#crash)已有桌面原型，已测[末笔等待](R05-DRAFT-LATENCY.md)，已核[真实滑块](R05-DRAFT-SLIDER.md)，[临时预览](R05-DRAFT-PREVIEW.md)已检出作废未落盘的风险，[完成提示](R05-DRAFT-DECISION.md)已核受控时序，[预览中断后的末笔](R05-UNDO-DESKTOP.md)已验真实两倍缩放，[实拍开头停顿](R05-RAW-GAP.md)已定位到大图重复传输，[Release](R05-RAW-RELEASE.md)断连仍有停顿，[注册后漏更](R05-RAW-REGISTER.md)已区分普通渲染占用、换帧和手势归属，[首拖与调度](R05-DRAG-HOLD.md)已复现失捕提前结束，[切图等待](R05-SWITCH-FULL.md#results)单列受控证据，[返回原图](R05-RAW-RETURN.md#decision)已测实拍失败和切回后的等待及再拖，待核实拍逐点归因、失效保护、失败重试、留存和七张边界，另作产品恢复验收并回链。独立产品 PR 未改导出确认。研究线不重复已解释的输出格。若同目标残差无法由量化、重采样或编码解释，或输出实现改变，再按[重启条件](R05-CROSS.md#何时重启)评估。下列失败和专项记录按各自发生时间保留。

**2026-12-30 · [相对回落超线告警专项完成](R05-WARNING.md)。** [#512](https://github.com/Markhhyu/ClearRoll/pull/512) 已合入研究线 [58baebb5](https://github.com/Markhhyu/ClearRoll/commit/58baebb5c5b18a007c3b474b006f181e7ffa1d38)。按[冻结版本](https://github.com/Markhhyu/ClearRoll/commit/9726ccc5a17d741d564583eaef511bc8fb583c25)执行一次 A1、B、A2 合成图真机对照。A1 按时通过后加入 160 MiB，30 秒观察窗 68 点及 B 独立五点均在旧线之上。B 入场仍余 330 MiB，三组均通过原回收，18 份输出与同端基准逐码相同。释放后持有者恢复，整卡入场峰仍比 A1 高 30 MiB。[复验入口](../../scripts/v5-quality/README.md#warning)含异常驻留、混合来源与连续增长反例。不能放行来源未明的超时，未验排空失败后的续跑。独占 130.33 秒，累计约 554 秒，已释放。正式停批规则与三次拒收均保留。

**2026-12-30 · [整卡余量与宿主回收分项判读完成](R05-VRAM.md#split)。** [#511](https://github.com/Markhhyu/ClearRoll/pull/511) 已合入研究线 [e7846ea7](https://github.com/Markhhyu/ClearRoll/commit/e7846ea7b2d3672581e13412afefcaf97ee67cb5)。按[离线入口](../../scripts/v5-quality/README.md#split)复核三批交叉及已知分配、空白和实拍对照。第二、三批窗内读数对应的假设余量分别为 384–411、303–362 MiB，均未实际进入下一端。空白已退出且仍有 414 MiB 算术余量时，已知分配者还在。合成对照中，相对回落达标也可伴随新入场预算短缺或累计增长。独立复核支持分项记录。三批原拒收不变，无新开图或 GPU 测量，累计约 424 秒。未改在线准入，未证明超线后继续开图安全。

**2026-12-30 · [第三批已接入进程监测，原版预览回收超时](R05-CROSS.md#tracked)。** [#510](https://github.com/Markhhyu/ClearRoll/pull/510) 已合入研究线 `0a1f0b28`。在产品 `1340567b` 的独立副本上按[冻结代码](https://github.com/Markhhyu/ClearRoll/commit/24ed69f66194804149207192575a42594ef5d700)从头执行。两段空载通过，1/12 个冷进程、2/24 次请求。预览首算与缓存复读逐码相同。宿主正常退出后未再看到对应计数，限时内 9 点均超出 2486 MiB，最少超 28 MiB。5.102867 秒才记录到 2409 MiB。末段有 1/45 条连续匿名记录与适配器两次降幅一致，无法认定具体应用。独立复核同意拒收。独占 74.64 秒，已释放，累计约 424 秒。未启动文件端或观察版。未验变换归因、撤回、PV2 或完整六格。[只读回放](../../scripts/v5-quality/README.md#cross)复现三次不同的拒收，显存专项仍通过。

**2026-12-30 · [显存回收专项完成](R05-VRAM.md#results)。** [#509](https://github.com/Markhhyu/ClearRoll/pull/509) 已合入研究线 [a7a08b0d](https://github.com/Markhhyu/ClearRoll/commit/a7a08b0da381519db65ec69a6582be222db1a1e7)。按[冻结方案](https://github.com/Markhhyu/ClearRoll/commit/c0f0e443f7d0d1a600105c56f1c5736e9a53f99c)复用产品 `1340567b`。已知分配 256 MiB，持有进程、适配器和整卡三列均实测增加 256 MiB，释放缓冲后各自恢复。对照中空白进程已退出，持有者仍在，34 个跨退出观测点均超线。分配者退出后整组正常回落。另按空白、实拍、实拍、空白顺序完成四组，16 个新点最多比入场峰高 1 MiB，最迟 1.582 秒核毕。两次原版预览共四帧与 #509 基准逐字节一致。独立复核及[本机只读回放](../../scripts/v5-quality/README.md#vram)通过。设备独占 126.90 秒，累计约 349 秒，已释放。保留 5 秒与 128 MiB 整卡保护。上批超线归属仍未知，未执行新的输出交叉。

**2026-12-30 · [第二批实拍在预览退出后停批](R05-CROSS.md#quality-run)。** [#508](https://github.com/Markhhyu/ClearRoll/pull/508) 已合入研究线 `dd511225`。主控从[冻结版本 71209b0b](https://github.com/Markhhyu/ClearRoll/commit/71209b0b46e7af0278f0f5925bf30eba7863707a)执行，产品 `1340567b`。单点 CPU 仅记录，两段空载各有 2 点达到原门槛，其他保护通过。原版预览 2 次读回逐字节相等。入场峰 2331 MiB，退出后 8 个新点最低 2465 MiB，未在 5 秒内取得连续两点不超过 2459 MiB 的证据。独立复核同意拒收。1/12 个冷进程，2/24 次请求，73.73 秒后已释放测量锁，累计约 222 秒。未启动文件端或观察版。没有实测输出归因、撤回、PV2 或完整六格。[只读回放](../../scripts/v5-quality/README.md#cross)保留两批不同的拒收原因，54 项离线测试通过。

**2026-12-30 · [CPU 短峰对照](R05-CPU.md)完成。** [#507](https://github.com/Markhhyu/ClearRoll/pull/507) 已合入 `ba0f75f8`。主控在[冻结提交 90c50f29](https://github.com/Markhhyu/ClearRoll/commit/90c50f29f2787ad16bd768f9e6142d2075c30711)完成一次独立的合成 DNG 画质实验，未用实拍。两段空载 134 点有 1 点达到旧 CPU 门槛。入场和首次预览请求各两次干预均命中，六个冷宿主共 36 份输出按同端比较零差，12 份 ICC 一致。占锁 120.67 秒并回收，含旧批累计约 148 秒。独立复核 CPU-01、CPU-02 已关闭，[离线回放](../../scripts/v5-quality/README.md#cpu)两项对照均有效。最长采样间隔 0.99023 秒。保留 1 秒监测硬线。未验证持续负载、性能或相机画质。

**2026-12-30 · 交叉实验停批。** [#506](https://github.com/Markhhyu/ClearRoll/pull/506) 已合入研究线 `1a16afda`。在产品 `1340567b` 的独立副本上，研究主控完成原版及 [观察版](https://github.com/Markhhyu/ClearRoll/commit/b75f9d8e6b3deb58811834caa5740700b2d2f03a) 构建，冻结[采集器](https://github.com/Markhhyu/ClearRoll/commit/71e47428b37175d5d70eec07076dcb2b7f224d7b)。独立复核 C-01 至 C-03 已关闭。首段空载第 6 点 CPU 50.00%，上限要求低于 40%，未进入第二段。占锁 3.23 秒并释放，0/12 个冷宿主、0/24 次请求。独立复核停批有效。[本轮证据与重启条件](R05-CROSS.md)及[只读回放](../../scripts/v5-quality/README.md#cross)保留，未签收 50D + 2383 归因、撤回、PV2 或完整六格。

### 先前的离线工作

**2026-12-30** 产品 [1340567b](https://github.com/Markhhyu/ClearRoll/tree/1340567bb2bf1bd35ad4178f71be42344105ffc3)，研究 [5d2a3da0](https://github.com/Markhhyu/ClearRoll/tree/5d2a3da0a048a48d1ad7d9df69cc3ad7588008b8)。#503、[#504](https://github.com/Markhhyu/ClearRoll/pull/504) 和 [#505](https://github.com/Markhhyu/ClearRoll/pull/505) 已各自合入。研究复用 #503 的三格汇总，未重测队列、批量范围或桌面打样。下方两个旧截点保留原判据和失败证据。

| 责任与状态 | 新增依据 | 仍不能决定什么 |
| --- | --- | --- |
| [A · 输出精度](R05-OUTPUT.md) | 穷举 65,536 码。按相同规则降位后，PV1 普通预览对文件仍至少有 184,690 / 2,173,309 / 2,268,678 像素相差 2 码以上，依次为无胶片、50D + 2383、50D + 2393 | 下界来自汇总推算。没有变换前的整帧值，不能确定首差或评价屏幕观感 |
| [B · 换印片和首笔](R05-PRINT.md) | 两线六份资源一致。50D 配 2383 有专用表，2393 无此配对。中性滤色和色相处理也可能变化。首笔要把整图换底与同底局部作用分开 | #503 没有实际分派记录。不能凭表项、缓存或印片名确认路径、排材料优劣或决定更换模型 |
| [C · 独立复核通过](R05-REVIEW.md#review) | A `5d635098`，B `70647646` 退回 B-01，原作者 `ed718ee0` 区分原始样本与拟合显影曲线后通过复验。[离线复验](../../scripts/v5-quality/README.md)与[下一轮分端冷开设计](R05-REVIEW.md#next) | 新增设备投入为零。PV2 原批未开图，半幅、原生全幅与印相扩批继续暂停，均未签收 |

**下一责任人。** 研究负责人保留第四批结论、三批拒收与四项专项证据。产品按 [P-44](https://github.com/Markhhyu/ClearRoll/blob/9b08ccfeacb08ef3ad5bd138c557d1dd93aae4d1/docs/ledger/PRODUCT.md#p44) 管理后续原尺寸、其他配方、物理参考与偏好验收。当前复验只覆盖稳定后的导出页画布和对应文件。P-11 另核更新期间的确认与排队保护。产品 [#515](https://github.com/Markhhyu/ClearRoll/pull/515) 已合入 `4f6d289d`，研究回填 [#516](https://github.com/Markhhyu/ClearRoll/pull/516) 已合入 `72e90897`。

<a id="product-feedback"></a>

## 第五版 · 产品反馈和历史准入记录

**当前派单见[独立任务](#independent)。** [R-05 历次对账](#r05-offline)供追溯。产品在[接收条目](https://github.com/Markhhyu/ClearRoll/blob/main/docs/ledger/RESEARCH.md#independent)记录采用决定。若新证据改变研究结论，回填原题的对照、实测范围与重启条件。如果同尺寸、同意图下出现新差异，按解码、胶片与印相、显示和导出定位首个稳定分歧。

**当前作品与历史记录。** 按[第五版范围](REVISION-5.md#scope)暂缓旧作品兼容。本次调整替代原 B1、A 线和 G2 对旧作回放、历史版本隔离的要求。原 A 线缺获准旧作副本的记录保留，未补测也未签收。新任务先登记当前构建、隔离输入、适用版本和独立复核人。既有工具或冻结批次若仍要求旧作证据，保留原结果，不伪填通过或据此放行。

**产品增量。** [be9c7f3f](https://github.com/Markhhyu/ClearRoll/tree/be9c7f3f61e81fdb416e0f3682f41ec1413297ec) 已含 #495 至 #498。试印状态、曝光撤销、快速导出和首次点击各有[分项记录](https://github.com/Markhhyu/ClearRoll/blob/main/docs/ledger/DELIVERY.md#v5)。这些修复不能证明混合输入稳定、整组恢复或画质已验收。

### 分批记录与产品反馈

**2026-12-30 第一轮补记。** 产品 `be9c7f3f` 对照研究 `dbbffab7`。[R-05 半幅实拍](R05-HALF.md)两次入场超线，独立回放均拒绝。累计三格，PV1 软打样与对应 TIFF16 量化一致，普通预览与交付需另核输出变换。冻结原始反例，不采用中途拼批。下一次按[准入与回放](../../scripts/v5-quality/README.md)执行，先证明设备时段和判别条件有变化。下列交接保留原截点。

**2026-12-30 08:18 UTC+8**　[产品 f61935cd](https://github.com/Markhhyu/ClearRoll/tree/f61935cdc31f29ecd624aa44f25d4b7a1991b729) 已合入 #483–494。[六项研究对照与产品证据](REVISION-5.md#handoff)记录对应改动与保留反例。研究未新增批次、设备投入或候选签收。

- **手调与印相。** [#494](https://github.com/Markhhyu/ClearRoll/pull/494) 在 Windows 调试桌面用一张公开 A7 IV 实拍和两张合成输入，分别核 PV1、PV2 下单张采用 A、隐藏 B、只比 C 和重开。C 的曝光基准、旧补偿、成片曝光和色温均保留。从六格到单张采用再退出的两版完整流程只在全合成输入上跑通。未开放新整组写入。
- **宿主稳定性。** [#485](https://github.com/Markhhyu/ClearRoll/pull/485) 的 Windows MinGW 附加 DNG 序列在进入导出对照前退出。[#493](https://github.com/Markhhyu/ClearRoll/pull/493) 已弃用的前台方案曾在打开第二张时退出。[#494](https://github.com/Markhhyu/ClearRoll/pull/494) 补查 #493 基线时，PV2 混合输入有一次后台中断，发生在进入同步预览前。三次观察分开登记，未证明同因。[#495](https://github.com/Markhhyu/ClearRoll/pull/495) 此时仍在评审，提示与失效处理不能证明宿主已稳定。后续按[产品风险记录](https://github.com/Markhhyu/ClearRoll/blob/main/docs/ledger/QUALITY.md#host-exits)核对适用路径，不另派同题研究。
- **独立研究。** 先按[同帧画质](REVISION-5.md#quality)核对授权、设备预算和参考变换。余量不足或缺可靠对照时保留阻断。若分歧能由预期输出变换解释则结束，否则只定位首个可重复差异。此项仍待准入。
- **规划同步提醒试行。** [提交前和 CI](../VERIFY-CHECKLIST.md#plan-sync)核对研究改动是否更新本表或[看板](BOARD.md)。历史回放中 [#480](https://github.com/Markhhyu/ClearRoll/pull/480) 仅有专项记录，触发提醒。[#447](https://github.com/Markhhyu/ClearRoll/pull/447) 同步了两处，不提醒。对照[产品 Q-10](https://github.com/Markhhyu/ClearRoll/blob/main/docs/ledger/QUALITY.md)，按实际 PR 复盘漏报和额外成本。只提醒，不改变实验准入与签收。

接手时查[是否需要研究](REVISION-5.md#intake)。沿用原编号，核对在途工作和实际授权。原记录补产品决定、失败对照、构建与复核入口、累计投入、结论范围及重启条件。下文保留历史派单、[候选前置](#v1-conditions)和[逐路线签收](#route-signoff)。

**第四版第一轮 · 2026-12-28 · CR-R4-387-I1**　[登记与原件索引](M-FILL-R4.md) · [静态清单](RAW01-R4.md) · [研究 PR #438](https://github.com/Markhhyu/ClearRoll/pull/438)。M `86eddf40`，R `f5794a09`。分支 `Markhhyu/cr-r4-fill-948f` 从 R 独立检出，采集版本 `e0c4f82a`。只改研究验证与记录。独立 Codex 先冻结 I1，Codex 主控准备临时入口并统一执行与交付。原复核人提供独立只读核验程序，核准入场，复核同一作业原件。

投入两个角色，不计人工人日。一次 [Linux 作业](https://github.com/Markhhyu/ClearRoll/actions/runs/52322946650/job/161822315249) 共 135 秒，含双构建和四进程的步骤 78 秒，未单计设备耗时。无本机设备占用，无恢复批。697 项源文件单差、282 项运行资源相同，冲突 1 / 0 / 0 / 0，其余诊断和数值符合预设。保留旧首批失败。限定合成复现成立，结束本轮，零产品移植。仅在有新环境、受影响实现变化或获准的兼容性验证能改变判断时重新立项。真实工作流、硬件与动态撤回待验。

**2026-12-28 四方复评**　按[第四版计划](REVISION-4.md)选择一项能改变决定的问题。下列任务编号、验收和回退要求保留，列入计划不等于已派发或放行。

**2026-12-28 交接**　涉及 MCP 的工作先核对[实验边界与回迁条件](MCP-BOUNDARY.md)。仅登记获准的单项，不分叉产品工具或接管写入路径。

**第四版第二轮 · 2026-12-29 · CR-R4-R2-948F**　[判据和复核](../../scripts/composition-study/README.md) · [构图结果](M-COMPOSITION-R4.md) · [研究 PR #447](https://github.com/Markhhyu/ClearRoll/pull/447)。从 R `f5794a09` 独立建 `Markhhyu/cr-r4-r2-948f`，M 固定 `c03f20d3`。Codex 主控负责实现和交付，另一名 Codex 独立预登记 R2-391-v1、实现独立复算、审查 BLOCK1 重启及复验原件。两个角色，未计人工人日。无本机设备占用。

[首批 447 秒](https://github.com/Markhhyu/ClearRoll/actions/runs/52470080348/job/162319576758) 撤回构建未通过，零帧。确认差异仅限含编译时钟的对象后固定时钟，[新批 552 秒](https://github.com/Markhhyu/ClearRoll/actions/runs/52471640727/job/162324735888) 独立完成，四宿主约 13.37 秒，88 帧、4 次排队取消、15 个独立反例。只交缓存键单项正确性评议，网格留证。结束同条件验证。仅有相关实现变更或能区分运行中取消、桌面覆盖等缺口的新条件时另行登记，产品移植未获授权。

**#396 研究续项 · WHITE-KEY。** 父提交 `d04b1391`，只读参照 M `824f5f5e`。[四组整表试验](../../engine/tools/imaging_next/white_key/README.md)预检修正后重编，一批 120 个进程、448 步，独立复核各项一致。[宿主对照](WHITE-KEY.md)固定 `c1d013e5`，两版各 106 项 CTest 通过。软件 Vulkan 实际采集 20 个进程、32 次打开，独立复核 472 对请求响应与 96 份输出，只在两方向的跨图切换与显式交叉预热处复现。原 Windows 实设备未重开，产品和已封存记录不改。

**CR396-STAGE3 · WHITE-OPEN。** 基于 #416 的 `f453c84b`，固定主线 `824f5f5e`。[工具](../../engine/tools/imaging_next/white_open/README.md)与[研究记录](WHITE-OPEN.md)分开登记两项证据。实宿主入场第 5 读与独立空载恢复第 21 读均超 CPU 限制，未启动宿主或重开设备批。另行预登记的 CPU 预热干预八例十六步，八次建表、两次正确复用、六次错误复用。独立复核原表、有效感光、对象身份、计数与汇总一致。没有使用新样片，未更改既有停批、发布或签收决定。

**查找本轮交付。** 见[第三版主计划中的 13 项合入记录](REVISION-3.md#research-20261227)。从对应报告核对原始快照与判据，再按下文逐路线签收。合并状态不改变各项实验的裁决。

**CR396-STAGE1 · 输入侧第一轮已完成限定复验。** `run_013bfb2473a2` 的[证据与裁决](STAGE1-INPUT.md)仅适用于公开数字及合成反例。独立复核 Codex 先冻结 R1–R4。主控 Codex 派发、集成并补记最终状态。dsh 为唯一研究作者。

- `19467f20` 是作者分支 `Markhhyu/cr396-stage1-r` 的开发和源码核对基线。首版 `ca8a0759` 拒收。第一次返修 `e9f86b90` 通过原 108、28 项，追加的 36 项中有 26 项不符，Q-R01/02/03/04/09 再次拒收。第二次返修 `15b0365f` 通过复验。三笔原提交均保留。
- [#406](https://github.com/Markhhyu/ClearRoll/pull/406) 的交付分支 `research/cr396-stage1-qualification` 从已含 #396 的 `research/imaging-next` 快照 `5fe41826` 起步，三笔对应 `de568d9e`、`700bdabd`、`27831301`。同一验收者在 `15b0365f` 和 `27831301` 各复跑三组，分别通过 108/108、28/28、36/36，关闭 Q-R01 至 Q-R10。此后只补记本项看板、台账和证据文档。
- 零提名，无 V1 资格。R1 未获准实拍或独立组，外部等待。R2 仅验证合成机制。R3 原版不准入，R-HEAP 仅作历史复算。R4 仅核限定首笔，扩展停批维持。未改变默认、原规划、原始停批或其他路线的签收。

**CR396-STAGE2 · #404 WHITE-CACHE 主线可达性（末批返修）。** 原研究项第二轮后备，仅做一个判别项。dsh 为唯一研究作者，在分支 `research/cr396-stage2-white-route` 上基于 `9fb59147` 实现，固定主线参考只读 `824f5f5e`，既有提交保留。工具与测试见 [white_route README](../../engine/tools/imaging_next/white_route/README.md)，证据与边界见 [WHITE-ROUTE.md](WHITE-ROUTE.md)。独立验收判据由验收者掌握，主控统一集成；仅用合成与公开脱敏材料，输出与依赖只在仓外自有根，系统 npm 缓存只读且按公开 lockfile 依赖 integrity 直接定位 `content-v2`、不遍历 npm 索引或带入本机请求头；仅研究记录，交付与发布另行评审；所有动态批次经统一门禁整批同步执行并保留回执、停批与隔离。末批按审读意见修正拒绝原因、单版停用表述、双端 `supported_path_fully_established: false`、滤镜依赖措辞、D99 与别名推演层级（`BB<temp>` 仅源码推演、独立批未实测），并补强前端固定相纸、显式 A/B reload 版本、根先于参数/打开、同会话前后与请求一致、变异拒绝；前端入口只保留全新空输出根 `verify` 且拒绝旧批/非空/仓内/链接父目录、不删除覆盖，负控哨兵与选择性缓存复制自测覆盖；未证同进程缓存驻留、真实桌面、宿主、GPU、冷热、预览与导出，未获主控安排前不运行设备批，不安装用户环境，不改默认、产品、锁或 CI。

**RAW-02J · 止于范围预检。** DeepSeek Harness 提交[顶点依赖、邻格与联合约束工具](RAW02J-OPS.md)。Antigravity 先冻结保护判据，再独立核验结构下界和两点冲突。Codex [复算覆盖与光谱上界](RAW02J.md)并集成。仅用公开合成证据，否决限于本次提议范围，不推断其他局部集合无解。

**RAW-02I · 止于合成验收。** DeepSeek Harness 独立提交[单候选与回退工具](RAW02I-OPS.md)。Antigravity 先冻结判据，再独立复算代表点与完整合成组。Codex 集成并复核[暗端剖面、相邻格与保护组](RAW02I.md)。G3 未通过，不进入 GPU 或实拍。产品默认保持不变。

**RAW-02H · 续办。** Codex 核实[运行时 LUT 与合成灰阶](RAW02H.md)，独占设备采集与集成。DeepSeek Harness 在原子工作树实现[离线回放](RAW02H-OPS.md)。Antigravity 先冻结口径与反例，再独立核对绑定、复算与超界归因。限定公开资源和合成输入，未开启产品修复或实拍实验。

**RAW-02E / RAW-03D / RAW-02F · 续办。** Codex 独占实拍，负责[默认影调分段与归零交叉检查](RAW02E.md)、[可比性规则落地](RAW02F.md)和集成。DeepSeek Harness 在原独立树实现[低照度合成探针](RAW03D-OPS.md)并修复多条带 TIFF 复算。Antigravity 在原会话独立冻结判据、检验合成正反例并复核脱敏统计。双锁串行，异常整批丢弃，设备丢失硬停。所有样本已见，无产品、桌面目视或跨设备签收。

**RAW-03C / RAW-02D · 续办。** 原三方分工不变。Codex 核对五方 Default、联合查重、锁定唯一新组并核验[原生输出和脱敏统计](RAW03C.md)。DeepSeek Harness 实现[唯一新候选 D2 和合成反例](RAW03C-OPS.md)。Antigravity 独立冻结判据、审查放行、合成复验与脱敏复算。禁止以已见留出复充新样本，禁止由成片推断基础解码排名。

**RAW-03B / RAW-02D · 研究线 bf752a2。** Codex 独占[人工导出接收](RAW02D.md)、实拍、原生图册和集成。DeepSeek Harness 独立实现[四臂离树对照](RAW03B-OPS.md)。Antigravity 只读冻结正反例、复验返修、按[登记方案](RAW03B.md)审核放行与脱敏统计。只共享合成数据和无来源标识的数值。研究工具不接入产品，PV1 与历史编辑保留。

**RAW-02C / RAW-03A · 研究线 71e3088。** Codex 独占桌面、实拍、[同坐标对照](RAW02C.md)及集成。DeepSeek Harness 独占[离树探针与合成归因](RAW03A.md)，Antigravity 独立冻结准入条件、正反例及复核。每批持有统一门禁和项目双锁，画质批保留 RAW-02B 资源保护。只共享合成输入与脱敏汇总。

**RAW-02B · 研究线 ed440e4。** [画质记录](RAW02B.md)与[桌面修复](RAW02-FLOW.md)分开验收。Codex 独占实拍，DeepSeek Harness 实现吸管及原图版本隔离，Antigravity 冻结反例、独测合成并复算脱敏汇总。仅画质批允许 CPU 抖动，性能准入保持。外部三项未取得可核实输出，禁止把两版差异解释为五方结论。B5 及产品默认保持原状态。

**RAW-02 · 集成复核。** 929ba96 合入 66abf85。独立复验覆盖工作区 9 项、桌面 218 项、Python 33 项和专项流程 33 项，另有 8 项预期失败。主控用独立目录复跑真 IPC 78 项，其中一项记录当前写者重交旧内容仍会被接受。外改后恢复只验证保留草稿、重读并显式合入。仅研究交付，当前不可全面替代。保存命令增加可选返回值后，归因探针的文件绑定按预期拒绝旧版本。复核差异仅在 `sidecar_save`，更新 `lib.rs` 绑定后 `test_probe_sources` 通过，渲染计时和阈值未变。

**RAW-02 · 研究线 ef9a98e，对照 main 824f5f5。** Codex 负责[原生对照工具](../../engine/tests/imaging_next/raw02/DESIGN.md)、实拍准入与集成，DeepSeek Harness 在独立子树负责[侧车回归与工作流探针](../../engine/tests/imaging_next/raw02_flow/DESIGN.md)，Antigravity 独立制定反例及复验。静态并行，构建与测试按跨 Run 锁和设备双锁串行。7ac4750 关闭 C-F01 至 C-F04，复验含 13 项工具测试、2 项离线 TIFF 与 4 项独立反例。只接受研究工具及[四组早期合成诊断](RAW02.json)，未通过实拍准入。

**B1/B4 · 缩略图准入。** 从 #371 合入点 `70081c2` 开独立研究树。Codex 负责[测试覆盖、离线实拍、复验与交付](../../engine/tests/imaging_next/baseline/THUMB.md)，Antigravity 负责预登记、合成反例、只读审查、原人复验与匿名复算。12 月 21 日独占设备，显存上限 85%。首次正式批完成 9 进程后 B0 停批，视口尺寸往返复现后固定两臂容器，整套重跑。09:32–11:36 正式批 96 进程，已释放。仅支持继续评审长尾改善，不移植产品。

**B1/B4 · 完整宿主帧。** 从 #370 合入点 `84c235a` 开独立研究树。Codex 独占 [Rust 组帧覆盖、实拍与交付](../../engine/tests/imaging_next/baseline/PIPE.md)，Antigravity 独立预登记、合成反例、审查、原人复验与匿名复算。单机互斥，显存上限 85%。12 月 20 日 22:35 至 21 日 00:44 完成 96 个正式进程，无停批，已释放设备。B 未达收益与简单场景门槛，仅回研究线。

[总规划](README.md) · [模块契约](DESIGN.md) · [评审方法](VALIDATION.md)

**第二版 · 2026-12-16**　[首轮记录](ROUND-01.md)列出 B0–B4 的完成范围、原始失败和待补证据。[第二轮记录](ROUND-02.md)补充 B2 与 B4 的分工、独立复核和计时反例。B5 仅完成部分交叉复核，尚未批准候选进入产品。以下为工作分配表和启动顺序，后续任务按前置关系解锁。任务编号只在本目录生效。遇到实际改变成像模型、协议高风险改动或扩大数据处理范围的方案，开工前按[项目规则](../../AGENTS.md)核对授权、影响和验证方式。规划本身不授权实施这些变更。路径为拟分配范围，部分新目录尚未建立。同一批可并行设计和评审，硬件测量串行排队。

**派单前先看[并行研发看板](BOARD.md)。** 本台账管工作包定义与前置条件，看板管各轮执行。集成人在领单、返回、排障、独立复核和交付时更新看板。[第三轮结果](ROUND-03.md)记录首批样本不足、退回修补及复测。并行助手只交回结果，不同时编辑台账。外部任务分开回收，失败先查错误和存活状态，保留成功项，禁止无记录地重复派单或改由集成人包办。

**技术栈第六阶段 · GPU6-80d7。** [诊断协议与复核](GPU-TIMING.md)单独登记在研究线，基线为 [#336](https://github.com/Markhhyu/ClearRoll/pull/336)。DeepSeek 在独立子树实现外部 Vulkan 覆盖和解析。Antigravity 从基线独立设计反例并复验。Codex 负责阶段接线、工作量与计时核对、CI、实拍保管和统一交付。执行者只使用源码、合成数据和脱敏汇总。本轮不改变任何成像路线的签收条件。

**6.5B · CR-65B-80D7。** 基线 `015fa46`，分支 `research/raw-reopen-65b-80d7`，仅回到 `research/imaging-next`。主控串行构建与实测，独立只读复核。按[停批记录](RAW-REOPEN.md)保留原失败，关闭本次实拍窗口。后续验证先评议可隔离的正常使用场景和新的停止条件。7A 暂停，B4/B5 状态不变。

**6.5C · CR-65C-80D7。** 基线 `d03b3b2`，分支 `research/raw-decode-65c-80d7`，仅回到 `research/imaging-next`。Codex 负责 [LibRaw 数据流、统计和集成](RAW-DECODE.md)，DeepSeek 负责隔离的 RawSpeed 原生对照。Antigravity 独立设计反例、交叉审查和复验。只允许主控用匿名副本串行做新进程单图验证。原 6.5B 停批不变。

**6.5E · CR-65E-80D7。** `research/frames-65e-80d7` 从 `18ea65d` 起步，仅向 `research/imaging-next` 交付。[帧研究](FRAMES.md)限独立工具、研究 CI 和台账。开发者只写 `scripts/frame-study/candidate*.rs`，集成人独占其余工具与真机，评审者隔离运行。合成数据验证槽忙、切换及过期。实拍限每进程一图一次，遇异常即停，保留 [6.5B 停批](RAW-REOPEN.md)。

**6.5F · 合成图库。** 基线 `b24fa43c`，独立分支 `research/catalog-query-65f-80d7` 仅回研究线。按[预登记](CATALOG-NATIVE.md)分工，开发者独占 `catalog_native/src/probe.rs` 和子模块，评审者独立生成预期、变异及冻结版复核，集成人负责命令接线、隔离、串行 release 实测、统计和研究 CI。禁止接入日常图库或更改正式 schema，7A 仍暂停。

**6.5F · 合成图库路径响应。** 从 `16e78fc` 启动 `research/catalog-paths-65f-80d7`，只回研究线。按[路径实验](CATALOG-PATHS.md)在原生探针内分工。开发者独占 `src/paths.rs`，独立验收者负责 `path_oracle.mjs` 和冻结版本复验，集成人独占公共层、调用方回归、研究 CI 与串行计时。仅测合成库，两臂保留原查询与单列 flag 索引。7A 暂停。

**6.5F · 现有路径索引。** 从 `8a3ceb3` 启动 `research/catalog-scan-65f-80d7`，只回研究线。按[预登记](CATALOG-SCAN.md)对照原计划与按路径扫描。开发者负责 `catalog_native/build.rs`、`src/scan.rs` 及模块自测，独立验收者负责 `scan_oracle.mjs` 和集成复验，集成人负责公共层、回归、CI、正式采样和复算。仅使用新建合成库，保留完整响应，计时与访问量诊断分开构建和串行执行。7A 暂停。

**6.5F · 完整图库的桌面 A/B。** `research/catalog-browse-ab-65f-80d7` 从 `2d0fa95` 开始，只回研究线。按[预登记](CATALOG-BROWSE.md)分工，DeepSeek 负责 `catalog_browse/overlay/`、自测与返修，Antigravity 负责 `oracle/` 下独立真值、反例、冻结版复验和统计复算，Codex 负责公共集成、隔离构建、独占桌面、配对实测、复验、文档和 CI。只使用合成图库，不迁移数据，不改产品默认。完整加载的证明不覆盖筛选语义等价。

**B1/B2 · 桌面主体与光学笔画。** 从 #352 合入的 `eca58e3` 起步。Codex 负责[实机采集、检查器和停批报告](../../engine/tests/imaging_next/baseline/SUBJECT-DESKTOP.md)及研究线交付。Antigravity 只读预登记、构造反例和复算匿名统计。主体修整远场失败与双层叠加分批记录，产品修复、B5 和 7A 不在本轮范围。

**B1/B2 · 主体光学修整局部性。** 从 #354 合入的 `c18a489` 复现，整合 #357 后由 Codex 修复宿主、增加回归、离线实拍并交付研究 PR。Antigravity 独立冻结判据、运行合成探针、审查并复算匿名记录。[修复与复跑](../../engine/tests/imaging_next/baseline/SUBJECT-LOCALITY.md)保留原门槛，分别核对修整、撤销和独立两层对照。历史样本无逐文件身份证据。未变更模型、产品主线或路线准入条件。

**B1/B2 · GPU 局部调色的主体修整。** 从 #358 合入的 `65f7d68` 单独验证 Layer 2。Codex 负责[Vulkan 探针、Tauri 实拍与停批证据](../../engine/tests/imaging_next/baseline/SUBJECT-GPU.md)。Antigravity 独立预登记、运行宿主对象反例、审查并复算匿名统计。首幅修整远场失败，独立诊断与双层对照分开记录。未授权修产品或改变准入条件。

**B1/B2 · GPU 主体修整局部性复验。** 从 #360 合入点 `aeb904c` 复现，Codex 负责宿主、打包、共享着色器、自动化、离线实拍和研究 PR。Antigravity 独立预登记、合成反例实测、审查及匿名复算。[指定配方复验](../../engine/tests/imaging_next/baseline/SUBJECT-GPU.md#pv2-修复与复验)保留原采样与停批阈值，仅研究线 PV2，不改变 B5 和 7A。

**B1/B4 · 主体重叠笔画延迟。** 从 #361 合入点 `dc404c2` 出发。Codex 独占[采集器、离线实拍与研究交付](../../engine/tests/imaging_next/baseline/OVERLAP.md)，Antigravity 独立预登记、合成反例、只读审查和复算匿名数值。分开测量未插桩宿主的画布提交和独立原生宿主的 Vulkan 时间戳。不改产品，不签收 B5 或 7A。

**B1/B4 · 复杂主体笔画传输。** 从 #369 合入点 `3ff9354` 开独立树。Codex 负责[隔离覆盖、实拍、匿名证据、复验与交付](../../engine/tests/imaging_next/baseline/WIRE.md)，Antigravity 独立预登记、合成对抗、冻结审查与匿名复算。12 月 20 日显存上限 85%，单机独占，正式批 19:00–19:41，已释放。只在 WebView 至 Rust 段复用，实验结束停用。未通过稳定收益与简单蒙版保护线，B5、7A 不变。

**B1/B4 · 复杂主体蒙版延迟归因。** 从 #364 合入点 `3921f3b` 出发。Codex 独写[诊断工具、实拍分析和研究交付](../../engine/tests/imaging_next/baseline/ATTRIBUTION.md)，Antigravity 独立预登记、合成反例、只读审查和匿名复算。12 月 20 日单机独占，显存占用上限 85%。两次竞争启动停批，两轮正式占用约 14:35–15:16、15:30–16:11，均已释放。每轮 16 对，原生详测与固定槽回退均超过扰动门槛，停止采样。只保留测试工具和脱敏证据，不改变产品或 B5、7A。

**B1/B2 · 实拍构图回归。** 从 #351 合入研究线的 `12d61a9` 起步。Codex 独占[离线工具、实拍、脱敏报告](../../engine/tests/imaging_next/baseline/RAW-COMPOSITION.md)与交付，Antigravity 独立预登记、只读审查和复算脱敏数值。每个进程只打开一个获准副本一次，异常按预登记停批。仅交付到 `research/imaging-next`，不改变产品或 B5、7A 的前置条件。

**6.5F · CR-65F-ISNET-80D7。** 从 [#353](https://github.com/Markhhyu/ClearRoll/pull/353) 合入点 `2b248d4` 建立三个隔离工作树。仅在 `research/isnet-cpu-65f-80d7` 集成并面向研究线提 PR。[ISNet CPU 实验](ISNET-CPU.md)使用本机锁定权重和合成输入。在 `scripts/inference-study/isnet/` 中，DeepSeek 独写 `native/` 并自测，Antigravity 独写 `oracle/` 并预登记、独立实跑和复算，Codex 独写其余采集、回放、文档和 CI。重编译和实测逐人交还设备。保留自动选择、DirectML 和既有 CPU 策略。

**6.5F · CR-65F-ISNET-DECAY-80D7。** 从 `8cbf229` 隔离开发，`research/isnet-decay-65f-80d7` 只回研究线。见[三轮归因记录](ISNET-DECAY.md)。在 `scripts/inference-study/isnet/decay/` 下，DeepSeek 负责 `diagnostics/`、自测和返修，Antigravity 负责 `oracle/`、预登记、独立实跑及复验。Codex 负责其余入口、调度、复算和研究 CI。两环境串行移交 CPU，同一份旧二进制只读，输出各自隔离。无产品改动。

**6.5F · CR-65F-CPU-STATE-80D7。** [整机状态归因](CPU-STATE.md)从 `dd34875` 建立隔离树，`research/cpu-state-65f-80d7` 只回研究线。DeepSeek 负责 `scripts/inference-study/isnet/state/tools/` 的增量采集、分组与自测。Antigravity 在同级 `oracle/` 独立预登记、交叉实跑并复算。Codex 负责公共入口、串行调度、实测复验、研究 CI 和文档。只读复用原 CPU 探针和两幅合成输入，按进程交还设备，异常停止。保留产品默认。

**6.5F · CR-65F-DML-80D7。** 从 `9d6ba8c` 建立 `research/dml-65f-80d7`，只回研究线。见[预登记](ISNET-DML.md)。在 `scripts/inference-study/isnet/dml/` 下，DeepSeek 独写 `native/` 及自测，Antigravity 独写 `oracle/`、预登记并复核冻结版本。Codex 负责其余采集、实拍、复验、研究 CI 和交付。两位工作者只接触合成输入和脱敏汇总，硬件串行，受控合成竞争另列。

主控合入原作者对 CPU 建会话、融合节点、回退和脱敏的返修。正式对照覆盖 188 次常驻 Run，另核对单次宿主、运行中错误和竞争。首次 16 帧竞争序列未覆盖实际推理，单列 128 帧诊断。研究结论与[复核方法](ISNET-DML.md#复核)保留状态、尾延迟及显存限制，不移植产品。

**6.5F · CR-65F-VRAM-80D7。** 从 #366 合入点 `5f9e67d` 建立 `research/dml-vram-65f-80d7`。研究[会话驻留及显存回收](ISNET-VRAM.md)，区分进程专用显存、采样峰值与设备保护线。保留原生 RAW 停批记录，另列实拍内嵌预览及短循环。CI 只回放脱敏记录和反例，产品不变。

**6.5F · CR-65F-VRAM2-80D7。** 沿用 #367 的 `8a6d0c1`，目标研究线 `5f9e67d`。按[新批计划](../../scripts/inference-study/isnet/vram/PLAN2.md)分别验证原生单开、全幅导出、同宿主无元数据预览换片。Codex 负责研究脚本、隔离采集、脱敏回放和交付，Antigravity 独立设计并执行合成验收。仅更新本 PR 的研究目录、离线推理 CI 与[报告](ISNET-VRAM2.md)，保留旧快照。

**6.5F · CR-65F-FULL-80D7。** 从 #367 合入点 `ed9d5f2` 建立 `research/dml-fullexport-65f-80d7`，只回研究线。按[全幅计划](../../scripts/inference-study/isnet/vram/PLAN3.md)独立登记 full-01。Codex 独占采集、研究工具、[报告](ISNET-FULL.md)和交付，Antigravity 独立冻结反例并在同一会话复验。CI 只增加离线回放，禁止把模拟或准入观察计入实拍。

同一分支在 `5311194` 继续[单臂预算普查](ISNET-A-BUDGET.md)。主控只读核对显存并验证合成文件，独立预登记受配额阻塞。封存 full-01，未降门槛，未启动 A 或配对。

原验收者恢复后独立补充[分级条件](../../scripts/inference-study/isnet/vram/PLAN-STAGED.md)。沿用同一分支，主控独占 GPU 和采集，仅传递脱敏计数。见[分级结果](ISNET-STAGED.md)。

在 `55c1d18` 整合 #370 后另登记 [png-a-02](../../scripts/inference-study/isnet/vram/PLAN-TARGET.md)。Codex 负责设备与集成，DeepSeek Harness 只读追踪分配，原 Antigravity 独立审查安全线、反例及估算。见[高分辨率分配分析](ISNET-ALLOCATION.md)。

在 `c2c7d7a` 整合 #371 后冻结 [phase12 / phase24 / png-a-03](../../scripts/inference-study/isnet/vram/PLAN-PHASE.md)。原主控负责独占串行测量与交付，原 DeepSeek Harness 追踪两轮 DIR 与队列复用，原 Antigravity 负责事先判据及脱敏复算。见[阶段测量与否决条件](ISNET-PHASE.md)。

在 `e539109` 登记 [DIR-06](../../scripts/inference-study/isnet/vram/PLAN-DIR06.md)。Codex 负责节点观测、独立研究构建、设备和集成，原 DeepSeek Harness 负责单变量源码变换与合成测试，原 Antigravity 负责独立判据、准入复核与验收。见[计量停止与候选边界](ISNET-DIR06.md)。

在 8f410ba 登记 [DIR-07](../../scripts/inference-study/isnet/vram/PLAN-DIR07.md)。Codex 负责计量和集成，原 DeepSeek Harness 负责高分辨率 IIR 模型与合成测试，原 Antigravity 负责独立冻结、预算和复验。见[采样周期与 IIR 预算](ISNET-DIR07.md)。

**6.5B · CR-65-RAW-REOPEN-80D7。** 从 `3b86105` 起步，基线快进至 `3921f3b`。Antigravity 完成首阶段验收预登记，DeepSeek 完成只读评估。后续由 Codex 直接接手[默认宿主功能回归](RAW-REOPEN.md#默认宿主功能回归)，扩充合成用例并独占本地实拍。未进行第二阶段独立复审。限研究 PR，不更改产品行为。

**6.5F · CR-65F-AI-FALLBACK-80D7。** 从 #362 合入点 `ec1158d` 建立三个独立工作树。Antigravity 先冻结[合成反例](../../scripts/inference-study/isnet/fallback/oracle/PREREGISTRATION.md)再独立复验，DeepSeek 负责主体结果、缓存事务及故障测试和返修。Codex 负责协议、桌面、跨端测试、独占离线实拍、CI 和研究 PR。保留模型、推理顺序和默认释放，不进入 C 或 7A。

**6.5F · CR-65F-DML-AB-80D7。** 从 #359 合入点 `d109058` 建立 `research/dml-ab-65f-80d7`，仅向研究线交付[宿主会话 A/B](ISNET-LIFECYCLE.md)。在 `scripts/inference-study/isnet/lifecycle/` 下，Antigravity 独写 `oracle/`，先预登记，冻结后独立实跑合成、审查及复算。DeepSeek 独写 `native/` 中的宿主诊断副本生成器、驱动和自测，负责返修。Codex 独占公共入口、设备排期、实拍、合成与脱敏统计集成、复验、研究 CI 和交付。每次只允许一人重编译或使用设备。保留产品默认，C 和 7A 暂停。

CR-65F-DML-AB 结果见[实拍与合成结果](ISNET-LIFECYCLE.md#实拍与合成结果)。基于 #358 之后的宿主，已整合 #360。受控实拍只在主控本地运行。保留停止记录、原版与诊断的不同证据边界，CI 仅回放脱敏摘要及反例。

## 1. 工作分配表

负责人是角色。启动时由集成人为每个任务登记一位实际负责人和另一位独立复核人。同一人可以在不同任务轮换角色，不得签收自己的实现。前置中的 B5 均指[与本阶段相关的签收记录](#route-signoff)，不得从单一路线推定其他路线获准。表中的“完成”只表示该工作包交付证据，产品决策另走 V1–V3。

| ID | 前置 | 负责人 | 任务与独占范围 | 完成证据或停止条件 |
| --- | --- | --- | --- | --- |
| B0 | 无 | 集成 | 锁定基线，登记二进制、资源、环境、输出和用例清单。统一研究清单格式 | 两份隔离工作树可识别产物身份。混入旧宿主或遗漏用例时能拒绝 |
| B1 | B0 | 验证 | 旧模式逐阶段对照，负责 `engine/tests/imaging_next/baseline/` | 实跑默认和参考路径，核对固定输入、灰探针、当前基线配方与构图冷热对照，汇出首差节点和负例 |
| B2 | 无 | 复核 | 从历史失败与现有测试编写复现矩阵，另登记各路线已知输入、预期值和人为错配样例，负责 `engine/tests/imaging_next/controls/` | 四条历史失败分别标出判据、控制组、受阻路线和待补证据。实跑须使用 B0 身份 |
| B3 | 无 | 数据 | 材料来源、许可、留出集与实拍计划，负责 `docs/imaging-next/data/` 的非私有说明 | 给出分组、防重合、未见样本管理及补拍清单。缺样片或授权时记录被阻断的结论 |
| B4 | B0 | 性能 | 采集 A/A 工作流与峰值基线，负责 `engine/tools/imaging_next/timing/` | 集成人负责跨端测点，性能负责人只在独占目录分析。关联指令、设参、预览和正确全帧提交。区分坐标、整表与印相缓存，按最终统计目标校准噪声、资源和批数 |
| B5 | B1 B2 B3 B4 | 集成 | 对照清单审计及独立重放，冻结首版验证包 | 复核者能故意触发失败。逐路径标出可继续和被阻断的研究。无许可数据不得晋级 |
| A1 | B5 | 模型接口 | 封装当前 Hanatos，负责 `engine/src/core/imaging_next/legacy/` | 原接口与适配结果等价。列齐灰探针、数字中间片、第四层和色相补偿消费者 |
| A2 | A1 | 集成 | 接入身份、能力检测和缓存失效，独占设置、管线和缓存公共入口 | 用测试替身证明切换有效。缺资源、版本未知、能力缺失均可解释，A→B→A 无串用 |
| A3 | A2 | 复核 | 兼容与恢复压力测试，负责 `engine/tests/imaging_next/compat/` | 融合与分离、整幅与分条、冷热重开及当前副本的切换与撤回通过。出现混合模型即阻断接入 |
| S1 | B5 | 独立参考 | 编写光谱双精度直接积分与注入对照，负责 `engine/tests/imaging_next/reference/` | 对已知反射谱和旧链验证单位、白点、积分、曝光和下游注入。基准偏移先修测量链 |
| S2 | S1 | 模型研究 | 编写离线候选及消融，负责 `engine/tools/imaging_next/spectral/` | 逐个拆分先验、光源、约束，保留失败分组和计算成本。禁止读取封存集 |
| S3 | S2 | 独立复核 | 仅用未参与调参的验证集筛选，负责 `engine/tests/imaging_next/holdout/` 的非私有评估逻辑 | 主指标和每个保护组均过线才提名一个候选。全部失败则停止 S4 |
| S4 | S3 A3 | GPU | 候选曝光表或内核，负责 `engine/src/core/imaging_next/spectral/` 和分配的新着色器 | 对独立参考量化近似误差和显存，核验 Vulkan 1.2 与 1.0 实际执行及回退。若曝光次序或融合不等价，禁用捷径并重测 |
| C1 | B5 | 输入 | 机身识别、别名、未知型号和关闭旁路，负责 `engine/tests/imaging_next/camera/` | 目标机身及核准别名必须正确命中，近似名称不误配。验证有效矩阵与降级，关闭时像素和 RAW 配置状态不变 |
| C2 | C1 S1 | 相机研究 | A7M4 实测与估算光谱、多光源、白平衡与 DCP 消融，负责 `engine/tools/imaging_next/camera/` | 逐组报告 EV 和尾部损失，方向不一致时仅保留实验。不可全局替换配置 |
| C3 | C2 A3 | 实拍复核 | 在获准副本上验证真实 RAW，负责隔离的拍摄与盲评记录 | 先在独立验证组测相机单项。组合需额外通过 S4，并用另一未见组跑齐四臂。无实拍只留模拟结论 |
| P1 | B5 | 印相验证 | 固定旧查表切换和空间传播，负责 `engine/tests/imaging_next/print/` | 三臂分离切换与笔画。复现 0、+0.05、±1 EV 与撤销，区分底色、中心、过渡带和远场 |
| P2 | P1 | 印相研究 | 显式固定光学原型，负责 `engine/tools/imaging_next/optical/` | 先记录切换底色差，再验证笔划局部性、撤回和已激活等价 |
| P3 | P1 | 备选研究 | 保留查表底色的相纸域方案，负责 `engine/tools/imaging_next/paper/` | 检查 0 EV、密度边界与连续性。允许淘汰，与 P2 分开裁决 |
| G1 | B5 | 色彩验证 | 近黑极值、邻域扫描与整图异常定位，负责 `engine/tests/imaging_next/gamut/` | 复现历史两点，分别评估矩阵、压缩与编码。无法归因时暂停改算法 |
| G2 | G1 | 色彩研究 | 局部稳定化参考实现，负责 `engine/tools/imaging_next/gamut/` | 报告最坏点改善、异常面积、色相及正常区域变化，另测 sRGB、P3 和输出位深 |
| L1 | B5 | 缓存研究 | 坐标复用与无缓存对照，负责 `engine/tools/imaging_next/coordinates/` | 同白点共享与异白点反例、并发淘汰、有界容量、表字节一致。先量真实命中率 |
| L2 | L1 A3 | 性能复核 | 接入后整机换片、全分辨率和批量导出，负责 `engine/tests/imaging_next/perf/` | 复核预登记区间、P95、峰值、取消和恢复。仅微基准改善则暂不提议产品化 |
| D1 | B5 | 材料 | 分片种建显影、推拉、层间耦合与扫描参考，负责 `engine/tools/imaging_next/development/` | 每组提供原始出处、工艺和独立对照。缺测明确标记，保留实测数组 |
| D2 | B5 | 光学 | 光晕、扩散、颗粒和 MTF，负责 `engine/tools/imaging_next/optics/` | 多曝光、多种子、多个片卷的统计和空间检验。无证据不改 50D 标定 |
| D3 | D1 D2 | 实物复核 | 同场景胶片、扫描与数字成片分阶段对照，负责独立片卷验证 | 对外给出适用片种、残差与测量不确定性。分不开扫描影响时不作物理还原结论 |
| V1 | B5 + 对应候选 | 集成 | 每个获提名候选在单独集成分支接回真实宿主，集中处理共享文件 | 附下表要求的候选证据，关闭、开启、再关闭的像素和操作链可复现 |
| V2 | V1 | 独立验收 | 新构建、真实设备、最新产品基线、组合与回退演练。涉及模型选型时一次解封最终测试集 | 完整检查符合预登记，已知失败未扩大，保留复核者的独立意见 |
| V3 | V2 | 集成 | 出具一项成果的决策记录与最小移植清单，列出需要确认的产品变化 | 给出保留研究、淘汰或建议产品评审。未经授权不改变产品、不合并或发布 |

### 需要宿主才能完成的前置试验

C3、L2 等任务要测真实工作流。两者限时试接均须先过 A1→A2→A3 及本行其他前置。未过时只允许在各自已签范围做 C1/C2 或 L1 的离线对照，不提前使用 C3 未见组，也不作 L2 整机裁决。前置满足后，集成人可按已获准的方案在单独工作树做**限时试接**。每次只接一个候选，记录父提交、试接补丁、宿主和资源摘要，使用实验入口，禁止更改默认路径。测完交还公共文件与设备。这个步骤不依赖 V1，也不把补丁并入研究基线。V1 才是正式候选集成，须先核对补丁身份，再对集成后的版本重新验证。

<a id="v1-conditions"></a>

### 候选进入 V1 的额外条件

V1–V3 每次绑定一个候选编号与提交，不能共用上一项的签收。先检查表中前置，再检查候选所属行。没有满足条件的候选时 V1 不启动。涉及 GPU 资源的候选还须在 V1 注入资源不足、设备丢失，验证失败显式可见且不提交错误帧。设备恢复后显式切回旧模型、旧表，复核 A→B→A 的输出与缓存隔离。无法安全恢复时停止并保留原作，禁止静默混用。纯验证工具和无行为改变的内部整理可单独评审，无需等待其他模型成功。

| 候选范围 | 还需通过 | 特殊约束 |
| --- | --- | --- |
| 光谱重建 | S4 | 附直接积分、独立验证集结果和 GPU 对照。实拍和审美结论须在 V2 单独验证 |
| 相机单项 | C3 | 叠加新光谱重建时还需 S4 及四组消融 |
| 固定光学 | P2 | 接入时验证全部适用片种并单独核对切换底色差 |
| 保留原底色 | P3 | 独立于 P2 判定，接入后验证适用片种的底色和密度范围 |
| 输出稳定性 | G2 | 核对共享着色器影响的 PV1 融合、PV2 视图与软打样，保留压缩前后、预览和导出。记录实际生效的处理版本和预期像素变化，验证关闭候选能恢复基线 |
| 坐标缓存 | L2 | 必须有完整工作流收益，不能混入算法调整 |
| 显影、颗粒或光晕物理标定 | D3 | 一次一个材料与参数族。缺实片保留研究状态 |

<a id="route-signoff"></a>

## 2. B5 怎样逐路线签收

**按路线及证据截点判断。** 原表“当前均未签收”早于[看板](BOARD.md)后续的 C、P、S、G 限定探索，不能据此否定已有签收，也不能扩展到新输入或候选。B5 逐项核对 B1、B2、B3、B4，填“已验证”“阻断”或“不适用并说明理由”，附证据和边界。复现旧失败不能将旧判据标为通过。缺证据的依赖项不许写成不适用。每项签收只允许记录中指定的实验。B5 不依赖下游候选的结果。B1/B2 在路线排到前准备旧路径记录和可复用的输入、预期、故意错误对照，先验证对照能识别错误，再按批准范围测试候选。

| 待审范围 | 最低证据与能放行的工作 | 仍受阻的结论 |
| --- | --- | --- |
| A 旧链 | B0 身份、B1 双路径与当前构建新建的获准隔离副本重开对照、B2 相关材料和版本负例、B3 用途、B4 对应资源基线齐备后评议 A1 | 基线、实际模型身份或回退证据不全时禁止接线。A2 还需写出具体的能力或隔离需求，A3 独立验收 |
| P 印相 | B1/B2 同构图冷热、实际路径和错误网格负例可重放后，可签 P1 定位底色与笔画。逐一注明受材料和滤色头影响的组合 | 构图不一致先定位。依赖未解失败的印相结论及相应候选不得晋级。未获盲评数据不得宣称用户偏好 |
| P 印相 · R-46 四格 | [R46-RV1 限定通过](R46-PRINT.md#review)。B1 光学四格实际绑定、同负片和撤回，B2 错绑、查表、观测及重复，B3 合成色卡和锁定材料，B4 独占与逐次排空。无计时结论 | 独立于原 P1，首批拒收保留。只签本构建与本色卡的合成机制对照，不放行真人、实物、候选接入或默认值变更 |
| RAW · R-47 分段定位 | [R47-RV1 限定通过](R47-DETAIL.md#review)。B1 同输入和逐段分派，B2 已知剪切、压暗、假细线、重复和回返，B3 自制信号，B4 逐进程监控和排空 | 限已签的合成路径。无独立短曝不得签实拍恢复，旧全幅停批继续有效 |
| S 参考 | B1 有可比的旧链阶段值，B2 明确受阻节点，B3 有合法探索输入。可签 S1 的独立积分与注入对照 | 缺独立验证组不做 S3。下游受阻时只报告可分离的曝光量。无 S3 提名或无 A3 均不得做 S4 |
| C 机型 | B1 留存关闭时的像素和配置，B2 备好目标、别名、近似名和未知机型及预期映射，B3 允许相应输入。可签 C1 实测识别、拒绝与旁路 | 只复现误配不算通过 C1，不放行 C2。无获准 RAW 和有效校准记录不作 C3 结论，组合另等 S4 |
| G 输出 | B1 留存旧输出及路径，B2 提供近黑输入、邻域和错误路径对照。可签 G1 分离矩阵、压缩和编码。仅有近似值时限于条件性诊断 | 缺原始数据不得宣布复现历史异常。未归因不做 G2 |
| L 缓存 | B1 旧表像素对照、B2 已知白点序列和伪造错误命中记录、B3 合规事件和 B4 换片计时及频度齐备后，才评议 L1。新缓存实际命中由 L1 验证 | 缺正式批次设计、峰值或恢复证据，不作整机收益结论。L2 仍等 L1、A3 |
| D · R-48 数字机制 | [R48-RV1 限定通过](R48-TEXTURE.md#review)。B1 固定合成、两域读回，B2 种子、真分派、回返和反例，B3 自制图与材料摘要，B4 逐进程监控与排空 | 仅限本次 50D + 2393。未签实物 D1/D2 或 D3，不改标定 |
| D 材料 | B1 固定对照、B2 相关身份可信、B3 有可核来源与工艺，分别评议 D1 或 D2 | 缺独立片卷不做 D3 实物结论，扫描对照不能代替实际印相 |
| V 单项 | 按候选逐一复核上述相关范围、[对应前置](#v1-conditions)、最新身份与独立回退方案 | 任何必要证据欠缺均不晋级。一次提名不授权其他候选或改变默认值 |

每次由集成人和独立复核者在[看板](BOARD.md)追加一条记录。原始回执保留，输入、版本、目标或预设判据变化时重新审查。没有触及用户数据或性能声明的合成诊断，可对真实数据、设备噪声等具体不适用项说明理由，仍须验证合成输入身份与执行路径。此例外不适用于 A1、V1 或性能声明。

```text
范围与提交 / 拟开放的任务、阶段和样本范围 / 明确禁止的结论
B1、B2、B3、B4 分项状态及依据 / 失败编号和受限节点 / 复跑与负例
决定（限定继续、暂缓或停止） / 解锁所需证据 / 负责人 / 独立复核人 / 日期
```

<a id="next-two"></a>

### 第五版候补与停止规则

1. 开轮先看[独立任务](#independent)、实际在途和上一项余量。按表从上到下选一项有新判别依据且满足依赖的主问题，保留一个独立复核角色。缺少实拍只暂停相应实拍主张。能用合规合成数据区分机制时，先交明确范围的数字结果。
2. 首选不能继续，写明缺哪份输入、依赖、方法或资源，谁能补、什么新证据值得重开和已用预算。按序评估后续题，不能借候补重启停批。全部受阻时交阻断清单并暂停，不拿产品回归、文档同步或旧跑分填满设备时段。
3. 交付时由独立复核者检查是否改变判断。若本轮只有回填，立刻恢复主问题或重选。每两周由集成人核对本轮及累计投入、保护项、失败、产品采用情况和下轮取舍。两轮同一阻断、预算耗尽、连续两个双周评审无新判别证据，任一成立即暂停该题。重开必须说明新依据及额度。
4. [跨线回填](REVISION-5.md#intake)附原条目、两端提交、适用边界及未验项。设备紧急抢占登记恢复责任和余量。产品发布或复验时间不作为独立课题的开工条件。

**上轮顺序与证据。** 原两轮先排构图与计时，后排印相与光谱。构图问题已转产品回归，三张人像的试印结果见 [R-05](#r05-offline)。下表保留当轮交付和依赖。

| 相对轮次 | 实现一 | 实现二 | 独立复核 | 本轮出口 |
| --- | --- | --- | --- | --- |
| 首项 | [R-05 单格归因及 P-44 复验](#r05-offline)完成。[换片与复用](R05-PRINT-AB.md)已延伸至[一张非零目标](R05-STYLE-PROOF.md)及[两种片边](R05-STYLE-EDGE.md)的保存重开、打样和交付。其他条件先核 R-10、参考变换和实际分派 | [三张套用和恢复](R05-STYLE-BATCH.md)已完成候选判别，[并发写入](R05-STYLE-WRITERS.md)及[队列重开](R05-STYLE-QUEUE.md)已核受控候选，[持锁关窗](R05-STYLE-EXIT.md)已复现漏存，产品关窗修复已复验，[强停与草稿](R05-STYLE-EXIT.md#crash)、[连续调整](R05-DRAFT-LATENCY.md)、[滑块强停](R05-DRAFT-SLIDER.md)、[临时快照](R05-DRAFT-PREVIEW.md)、[决定确认](R05-DRAFT-DECISION.md)、[合成复现](R05-UNDO-REFRESH.md)、[独立桌面复验](R05-UNDO-DESKTOP.md)、[实拍等待归因](R05-RAW-GAP.md)、[Release 复核](R05-RAW-RELEASE.md)、[注册后复核](R05-RAW-REGISTER.md)及[暂缓候选](R05-DRAG-HOLD.md)限研究原型，产品接入和留存另核。研究不另建写入服务 | 独立复核身份、尺度、质量档、故意错帧、重复误差和变换撤回 | 已收到 P-44 反馈。P-29 暂不增加写入。已解释或未见稳定差异即收尾，不可比时记录重启条件 |
| 有需要再选一项 | 按分歧选择最小对照，显示或导出错误交产品。涉及新模型先逐路线评议 B5 | 仅准备适用的参考与反例。真实等待改变选型才核调度或传帧 | 复核负例、失败条件、整机代价和撤回 | 交保留、单项修复、候选或暂停决定。缺独立证据不晋级，不递补已停方案 |

若重开 B4，测点占用独立设备时段。集成人在隔离研究环境为同一换片操作贯通编号，记录指令、入队、出队、设参、复制、桥接起止和画布提交。若需改协议，先按项目规则核准。缺测点时只报告可直接测量的范围，不能把总时长扣掉引擎时间后的余量拆算成各段，也不签收完整计时。

按实际需求由 B3 核来源和用途。涉及 A 线时，B1 在当前构建创建副本，核保存、重开、打样及 TIFF16 导出。涉及 L 线时，B4 核真实换片序列与频度。缺证只暂停相应路线。

**A 线的排期与验收分开。** C2 或 L1 提出具体接入需求即可安排 A 线，无需等 S3 有提名，也不等 C3、L2 先交结果。仍按 B5 旧链签收、A1 等价封装、A2 以测试替身验证能力和失效、A3 独立复核的顺序执行，不预建第二个生产模型。当前副本的模型身份、失效或撤回不成立时暂停 A 线和依赖它的正式试接。

S1 不依赖 A1 接线，缺少独立注入条件时只交付可验证部分。S2 无需等 A3，S4 同时等 S3、A3。P2 与 P3 均保留资格，先做能区分用户取舍的最小验证，不预先并行投入两套完整方案。只做能改变下一项决定的工具，已有记录能回答时直接复用。容量减半先推迟通用接线、缓存实现、GPU 移植和物理参数拟合，不省独立回放。连续两个评审周期无新增判别证据则暂停，写明重开条件。

## 3. 文件和机器如何隔离

1. 集成人发单前记录当前主线、研究基线、分支、工作树、关联 PR、文件占用、输出目录和上轮未交接项。每个写任务从批准的同一基线创建独立分支和工作树，例如 `experiment/imaging-s1-01`。两个任务不得共享可写工作区。产品同名改动优先，研究任务改用离线工具或暂停接线。
2. **公共入口由集成人独写**。包括 `engine/CMakeLists.txt`、参数注册、`pipeline.cpp/.hpp`、`engine.cpp`、`hanatos.cpp`、`setup_cache.cpp`、共享着色器及绑定、`vulkan_gpu.cpp`、宿主、协议、Sidecar、会话及本台账。其他人交付独立文件、输入输出说明和拟接线位置。公共文件一次接入一项，更新依赖后复跑。范围外改动先停下协调。
3. **各自独占输出**。按任务和提交分开构建目录、着色器、测试缓存、日志、导出、`CLEARROLL_TEST_DATA_DIR`、`APPDATA`、`LOCALAPPDATA`、`WEBVIEW2_USER_DATA_FOLDER` 和 Storage。用独立进程环境，不修改系统环境。运行前核对实际宿主和资源路径，禁止借用安装版缓存或向原片目录写入。
4. **GPU 与重负载排队**。首轮每机最多两项轻量实现和一项只读复核。重编译、大 RAW 测试、真实性能计时、GPU 盲评一次只运行一项。登记设备、持有人、起止时间、预计显存和释放条件。先保障在途工作和危及作品安全的复验，随后恢复[独立课题](#independent)的预定时段。不能结束其他会话的进程。超时先查负载，按原时限重试。
5. **短分支交付**。交接时核对实际差异、依赖、测试及输出归属。独立复核后按依赖顺序接入研究线，每步保留可撤回提交。定期检查主线漂移，先在一次性集成工作树试合并并重测，再决定更新研究基线。任务交付时保护未跟踪素材、实验结果和共享链接，按仓库规则清理仅属于本任务且已安全合入的闲置对象。
6. **产品单独决策**。不整条合并研究分支。获准后从最新产品主线抽取单一功能和相应测试，通过目标 PR 验证。核对实际执行的 CI job、提交和评审结果。研究分支无自动 CI 或文档构建跳过时单列。版本、安装包、标签和发布另行授权。

## 4. DeepSeek Harness 与其他并行助手

先用本机 `dsh --version` 和 `dsh --profile headless --help` 核对可用命令。命令存在不代表路由可用。用独立空目录和无敏感信息的短问题验证只读派单。工具可连接外部模型，仅提交授权范围内的最小文字。禁传凭据、私人样片、EXIF、家庭路径、未授权源码和未发布实验数据。

```powershell
dsh --profile headless --permission-mode read-only --approval-policy never "不要调用工具或读写文件。给出两个能发现图像缓存误命中的测试条件，说明各自的失败表现。"
```

| 适合交付的工作 | 提供的最少信息 | 收件人必须做的事 |
| --- | --- | --- |
| B2 测试反例审查 | 去标识的测试意图与声明的通过条件 | 在真实脚本确认走到目标分支，验证负对照能失败 |
| B3、S3 实验设计复核 | 分组定义、指标和拟定停止规则，不给盲集内容 | 核对相关样本、选择偏差、统计把握及信息泄露 |
| A3、L1 缓存审查 | 抽象状态序列和依赖字段 | 构造最小错误复用反例并独立实测 |
| V2 交叉评审 | 去敏后的对照摘要和未运行项 | 查原始记录、复跑关键判据，签收人独立作结论 |

派单记录工具版本、任务号、基线、提示摘要、权限、返回状态和复核结论。只读模式不可用、没有路由凭据、超时或返回内容不可验证时，记录未完成，转给独立本地复核者。禁止自动扩权、读取其他配置的密钥、改用未知服务或把模型回答当作实测。后续若明确委派写代码，仍分配独立工作树、最小写入范围和独立审查。禁止代理自行推送、接入共享入口、放宽断言、修改受保护材料或签收自己的结果。

<a id="task-card"></a>

## 5. 可复制的任务卡

```text
任务号及原题 / 独立研发或跨线回填 / 轮次 / 负责人 / 独立复核人 / 当前状态
计划改变的决定 / 可推翻假设的反例 / 新增证据相对旧实验的价值
历轮及并行累计投入 / 本轮获准工时与设备上限 / 实际用量与剩余 / 抢占原因及恢复责任人
主线 SHA / 研究 SHA / 前置证据 / 任务分支 / 工作树 / 允许修改的文件
目标用户操作或科学假设 / 对照 / 唯一主要变量 / 不做的事
输入编号与来源 / 分组及盲集保管人 / 样本量理由 / 环境及资源摘要
主指标 / 最小有意义收益 / 每个保护组的容差及依据 / 硬失败
统计单元 / 运行顺序及次数 / 停止规则 / 负对照 / 回退检查
独占资源与时段 / 输出目录 / 实际命令 / 超时与取消规则
交付 SHA / 差异范围 / 指标与区间 / 最坏反例 / 原始证据索引
通过 / 失败 / 跳过 / 未运行及原因 / 复核步骤与预期
独立复跑环境及结果 / 保留、提名、淘汰或暂停 / 产品交接或不涉及 / 后续任务与重启条件
```

状态流转为待办、已认领、实验中、待独立复核、已验证或退回。缺资源时注明阻塞依赖，失败时允许以负结果结项。更换提交、输入、预设阈值或方法必须生成新轮次，旧轮次保留。台账写“已验证”必须附证据索引，不能代替产品批准、合入或发布。
