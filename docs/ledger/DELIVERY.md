# 分支、PR 和验收对账

[回到台账](README.md) · [当前开放 PR](https://github.com/Markhhyu/ClearRoll/pulls) · [已合入记录](https://github.com/Markhhyu/ClearRoll/pulls?q=is%3Apr+is%3Amerged) · [分支](https://github.com/Markhhyu/ClearRoll/branches/all) · [实际作业](https://github.com/Markhhyu/ClearRoll/actions)

<a id="v5"></a>

## 本轮对账与下一项验收

**2027-01-02 · 五线排期对账。** 产品以 [#619](https://github.com/Markhhyu/ClearRoll/pull/619) 的 `fa35d5b3` 为基线，研究以 [#620](https://github.com/Markhhyu/ClearRoll/pull/620) 的 `d09afa74` 为基线。两端均只更新规划与接手信息。新结论和复评入口见[研究交接](RESEARCH.md#independent)，本次未重跑实验。

| 主线 | 产品接手人和下一项 | 尚不能宣称 |
| --- | --- | --- |
| RAW 成像 | 成像负责人 P-44 核 R-13 与 R-47 在提亮前后的首次损失，P-43 核镜头路径 | 合成反例在实拍中的频率与恢复收益 |
| 胶片科学 | 印相负责人 P-17、P-24、P-44 接 50D 多阶段对照 | 真实片卷标定或真人偏好 |
| 实时暗房 | 引擎和桌面负责人 P-48～P-50 先评完整解包范围与精确帧等待 | 全格式可用、整体提速或已移植 |
| 专业摄影工作流 | 桌面负责人 P-22 继续真实精修与试印，色彩负责人 P-51、P-52 补设备和实物 | 跨屏验收、翻拍准确或整组采用 |
| 工程基础设施 | 工程负责人 P-38、P-42 核撤回与同步，P-26～P-28 核恢复，Q-12 核诊断 | 已解除组写限制或已切换工具 |

### 上一轮四项投入快照

**2027-01-01 · 从 [#538](https://github.com/Markhhyu/ClearRoll/pull/538) 和 [#539](https://github.com/Markhhyu/ClearRoll/pull/539) 调整排期后复盘。** 产品自 `39b76c79` 至 [c8ac409c](https://github.com/Markhhyu/ClearRoll/commit/c8ac409c341adca0d48830ca9da2eec94ebc4f16) 已合入 [#592](https://github.com/Markhhyu/ClearRoll/pull/592)，研究自 `c1bc1bc4` 至 [a864f755](https://github.com/Markhhyu/ClearRoll/commit/a864f755ab9038881510ada701652697e33df2da) 已合入 [#593](https://github.com/Markhhyu/ClearRoll/pull/593)。三张 RAW 已能只读比较、单张采用、保存重开并核对交付。能否少走步骤又选对印相，仍缺摄影师实测。两线独立，分项实测不代表这两个合并版本的整体验收或发布。

| 工作方向 | 实际工作量 | 已有证据与下一项决定 |
| --- | --- | --- |
| 成像画质与胶片物理 | 未知 | [六个原尺寸区域](../product/PORTRAIT-TRIALS.md#raw-adoption)与 TIFF16 降位相同。[独立研究](RESEARCH.md#independent)查材料与滤色能否解释印相差异。产品回填不重复计作研究成果 |
| 真实桌面修图 | 未知 | [P-22](PRODUCT.md#p22) 仍是合成原型。桌面负责人接入图库往返与单张调整，保留原入口。按[三张 AB/BA](../product/PHOTO-WORKFLOW-5.md#trials)核误选、纠错、手调和总时长后再选入口 |
| 编辑安全与恢复 | 未知 | [单图恢复与导出中断](../product/PHOTO-WORKFLOW-5.md#recovery)已有分项证据。P-26 至 P-28 仍需核对首次组写时的手改归属、历史留存与整组接管。P-29 保持只读 |
| 性能与底层技术 | 未知 | [平移松手](../product/PORTRAIT-TRIALS.md#pan-release)两图等待缩短。[六格放大](../product/PORTRAIT-TRIALS.md#zoom-memory)降低显存压力，未证实整体提速。先看三张任务中实际等待 |

**偏差与处置。** 按产品主线第一父提交核对 [#554](https://github.com/Markhhyu/ClearRoll/pull/554) 之后的 19 次合并。按主题分，15 次聚焦保存、恢复、导出或发布草稿，3 次验证打样与颗粒，1 次兼有两类。缺两线完整工时记录，无法据此倒算比例。设备占用另计，例如 [#592 两项共用构建](../product/P44-BATCH-PROOF.md#ui-grain-seed)约 545 秒。下一项转回桌面首段，暂停无新反例的外围扩测。

每轮排下一项前，产品集成人按[投入和纠偏规则](../product/ROADMAP-5.md#sequence)更新[五线对账](#v5)，保留历史快照，注明两线起止提交、实际投入依据、设备占用、偏差原因及恢复责任人。记录不全时向对应负责人核对，未取得则保留未知。缺真人评审时桌面负责人先交可操作版本及技术复验，保留未验项。独立研究受阻由研究集成人在[研究台账](https://github.com/Markhhyu/ClearRoll/blob/research/imaging-next/docs/imaging-next/WORK.md#independent)处理。历轮依据保留在原任务与本表版本历史。

### 第五版分项证据

以下保留各次实测的原始基线和候选范围。

**2027-01-01 · [精细打样顺序](../product/P44-PROOF.md#proof-order)。** 产品基线 `8808372d`，Windows 实测同一会话的单张 PNG。只更新验收记录，未改成像或发布。

**2026-12-31 16:04 UTC+8 · 上次截点。** 产品 [3abfa34a](https://github.com/Markhhyu/ClearRoll/commit/3abfa34a195af0234ff8aebcb842cb90118894ab) 与研究 [6fcb0218](https://github.com/Markhhyu/ClearRoll/commit/6fcb0218b60bbeb69ea80f2e222343d41794dc40)。从 [#475](https://github.com/Markhhyu/ClearRoll/pull/475)、[#476](https://github.com/Markhhyu/ClearRoll/pull/476) 合入后分别沿第一父提交计 26、41 次合并，含既有分支与文档。进度按下面的验收范围判断。[正式版 4.1.0](https://github.com/Markhhyu/ClearRoll/releases/tag/v4.1.0) 不含这些改动。

**试印增量。** 规划分别随 [#538](https://github.com/Markhhyu/ClearRoll/pull/538) 与 [#539](https://github.com/Markhhyu/ClearRoll/pull/539) 合入各自主线。[第一轮人像](../product/PORTRAIT-TRIALS.md)基于产品 39b76c79，证据与原规划分开记录。

**后续核对。** 产品 [#546](https://github.com/Markhhyu/ClearRoll/pull/546) 与 [#520](https://github.com/Markhhyu/ClearRoll/pull/520) 已合入 main。研究 [#547](https://github.com/Markhhyu/ClearRoll/pull/547) 与 [#545](https://github.com/Markhhyu/ClearRoll/pull/545) 已合入研究主线。P-22 原型的比选、撤销与重做在分文件和单文件两种加载方式下复核通过，仍待接入桌面。P-44 后续的[手动平移验证](../product/PORTRAIT-TRIALS.md#pan-release)与原型分开。

**2027-01-01 · [P-44 后台批量](../product/P44-BATCH-PROOF.md)。** 产品 [8808372d](https://github.com/Markhhyu/ClearRoll/commit/8808372d8971188beb9e94f583352688d41fdd55)，研究 [3b771a00](https://github.com/Markhhyu/ClearRoll/commit/3b771a00e898f4426edeb8bde7dce0b8e353198a)。与 [#588](https://github.com/Markhhyu/ClearRoll/pull/588)、[#589](https://github.com/Markhhyu/ClearRoll/pull/589) 分开提交，不依赖在途候选。29 批 87 件均有真实后台宿主和文件回执，仅回填实测与边界，未改变产品或研究主线范围。

**2027-01-01 · 合入后补验。** 产品 [#590](https://github.com/Markhhyu/ClearRoll/pull/590)、研究 [#591](https://github.com/Markhhyu/ClearRoll/pull/591) 已各归主线。本轮在 [5ab221a2](https://github.com/Markhhyu/ClearRoll/commit/5ab221a21b9cf94f7aa8688510024ade1ed277c5) 补[界面种子与三批交付](../product/P44-BATCH-PROOF.md#ui-grain-seed)和[封面恢复与跨渠道保存](../product/PHOTO-WORKFLOW-5.md#post-restore-channel)。独立复算拒绝 12 与 9 项反例。研究记录另基于 `49bcce21`。两线只补证据，不打包。

**2027-01-01 · [打开路线与颗粒](../product/PORTRAIT-TRIALS.md#grain-glare)。** 在同一产品基线对照四种开关组合，另用隔离作品核对固定种子。仅补证据，保留原配方与默认值，未发布。

**试印与成片。** [#548](https://github.com/Markhhyu/ClearRoll/pull/548) 已合入 main，[#549](https://github.com/Markhhyu/ClearRoll/pull/549) 已合入 research/imaging-next，分别承接手动平移和研究记录。[P-44 试印采用](../product/PORTRAIT-TRIALS.md#raw-adoption)从这两次合并后的版本继续，产品修复和研究回填分别交付。没有发布，研究主线保持独立。

**2027-01-01 · [拒写后关窗](../product/PHOTO-WORKFLOW-5.md#close-undo)。** 接续 [#580](https://github.com/Markhhyu/ClearRoll/pull/580) 与 [#581](https://github.com/Markhhyu/ClearRoll/pull/581)。候选直接基于产品 `8808372d`，重试成功后可再次设为定调片。[#558](https://github.com/Markhhyu/ClearRoll/pull/558) 仅分离对照保存提示，未带入该候选。未发布。

**2027-01-01 · 成片换件与部分登记。** [三张换件对照](../product/PHOTO-WORKFLOW-5.md#registration-swap)从产品 `8808372d` 独立验证。研究汇总从 `3b771a00` 单独交付。产品 [#568](https://github.com/Markhhyu/ClearRoll/pull/568) 和研究 [#569](https://github.com/Markhhyu/ClearRoll/pull/569) 已各归主线，未发布。仅以 [#566](https://github.com/Markhhyu/ClearRoll/pull/566) 的 `3448b19e` 另做两次重开对照，未带入其改动。该对照的跨进程提示不属于本次独立候选。

**六格快速放大。** [#550](https://github.com/Markhhyu/ClearRoll/pull/550) 已合入 main，[#551](https://github.com/Markhhyu/ClearRoll/pull/551) 已合入 research/imaging-next。本轮在[首次看原尺寸之前](../product/PORTRAIT-TRIALS.md#zoom-memory)归还前台闲置缓冲，单独记录[导出取消](../product/PORTRAIT-TRIALS.md#private-cancel)反例。产品实现与研究汇总分别交付，尚未发布。

**2027-01-01 · [冲突关窗实测](../product/PHOTO-WORKFLOW-5.md#close-conflict)。** 仅补产品证据。本轮未出现旧稿覆盖。修正旧保存标记的 [#558](https://github.com/Markhhyu/ClearRoll/pull/558) 与成功重试后清错的 [#582](https://github.com/Markhhyu/ClearRoll/pull/582) 已分别合入，未用组合版重跑本次对照。

**2027-01-01 · 缩览诊断和中断恢复。** [#552](https://github.com/Markhhyu/ClearRoll/pull/552) 的 `c713c5e2` 已合入 [main 的 242a1405](https://github.com/Markhhyu/ClearRoll/commit/242a14059efa49cceb5b971808fd248258b2b97a)，[#553](https://github.com/Markhhyu/ClearRoll/pull/553) 的 `6552d719` 已合入 [research/imaging-next 的 1f143f3b](https://github.com/Markhhyu/ClearRoll/commit/1f143f3be921d958e9c035cddf7f9eb2be2ff44a)。两项合并前工作流均通过，合并树与各自头提交相同。研究主线未并入产品。本轮[同尺寸复核](../product/PORTRAIT-TRIALS.md#thumbnail-order)不改配方，另修复[后台失效后还能核对旧试印](../FILM-TRIAL-MATRIX.md#worker-loss)。Windows 桌面 PV2 受控退出与重开通过。真人误选和自然中断另计，未发版。

**2027-01-01 · [撤销和切图](../product/PHOTO-WORKFLOW-5.md#undo-save)。** 接续产品 [#578](https://github.com/Markhhyu/ClearRoll/pull/578) 与研究 [#579](https://github.com/Markhhyu/ClearRoll/pull/579)，直接核验产品主线 `8808372d`。本轮只提交实测与台账，未引入在审改动。另验真实拒写后能否安全关窗。

**2027-01-01 · 连续编辑中断。** [#556](https://github.com/Markhhyu/ClearRoll/pull/556) 已合入 [main 的 8808372d](https://github.com/Markhhyu/ClearRoll/commit/8808372d8971188beb9e94f583352688d41fdd55)，[#557](https://github.com/Markhhyu/ClearRoll/pull/557) 已合入 [research/imaging-next 的 4a6fb2b8](https://github.com/Markhhyu/ClearRoll/commit/4a6fb2b873d55fbbdfe25a74afd8cc2b400e858b)。在该产品主线上复验[连续编辑重开与续写](../product/PHOTO-WORKFLOW-5.md#edit-chain)，未复现邻片被改或 B 回退到错误版本。仅更新验证记录，无候选代码依赖，未放行整组写入或发布。

**2027-01-01 · 单图争写。** [#556](https://github.com/Markhhyu/ClearRoll/pull/556) 的 `d7ef9330` 已合入 [main 的 8808372d](https://github.com/Markhhyu/ClearRoll/commit/8808372d8971188beb9e94f583352688d41fdd55)，[#557](https://github.com/Markhhyu/ClearRoll/pull/557) 的 `9cc1c3be` 已合入 [research/imaging-next 的 4a6fb2b8](https://github.com/Markhhyu/ClearRoll/commit/4a6fb2b873d55fbbdfe25a74afd8cc2b400e858b)。合并前两项已触发的工作流均成功，合入文件树与各自头提交一致。本轮[单图多入口](../product/PHOTO-WORKFLOW-5.md#multi-editor)修复保存提示和误停，研究仅回填汇总，未合并研究主线，未发布。

**2027-01-01 · 试印和成片的归属。** 本轮基于 [#558](https://github.com/Markhhyu/ClearRoll/pull/558) 的 `9d21a0ba`，修复经 [#560](https://github.com/Markhhyu/ClearRoll/pull/560) 合入 main。[#559](https://github.com/Markhhyu/ClearRoll/pull/559) 的 `75a4c78f` 已合入 [research/imaging-next 的 ce5b5321](https://github.com/Markhhyu/ClearRoll/commit/ce5b53211047596a0cca8b9911366078568f46d2)，合入树与头提交相同。两项 PR 的已触发工作流均成功。本轮产品修复[试印采用和窗口稿提示](../product/PHOTO-WORKFLOW-5.md#export-conflict)，研究只记录验证结论。未合并研究主线，未发布。

**2027-01-01 · [任务捕获和重试](../product/PHOTO-WORKFLOW-5.md#export-queue)。** 本次产品候选接在 [#560](https://github.com/Markhhyu/ClearRoll/pull/560) 的 `aeeaf8e8`，共同依赖 [#558](https://github.com/Markhhyu/ClearRoll/pull/558)。三者均已进入 main，[#562](https://github.com/Markhhyu/ClearRoll/pull/562) 合入提交为 `f76181de`。原串联目标不在常规产品 CI 的触发范围。[研究 #561](https://github.com/Markhhyu/ClearRoll/pull/561) 的 `31d31bea` 已合入 [研究线 c80fb630](https://github.com/Markhhyu/ClearRoll/commit/c80fb630af36427179d23e9976b8a68d2d11bc63)，文件树相同，PR 和合入后的规划检查通过。未发布。

**2027-01-01 · 切图与保存。** [产品实测](../product/PHOTO-WORKFLOW-5.md#switch-save)基于 main 的 `8808372d`，接续[连续编辑记录 #576](https://github.com/Markhhyu/ClearRoll/pull/576)与[研究回填 #577](https://github.com/Markhhyu/ClearRoll/pull/577)。另在 [#558](https://github.com/Markhhyu/ClearRoll/pull/558) 的 `9d21a0ba` 独立复验同图误报。本轮只交付验证记录，未移入在审代码，未发布。

**2027-01-01 · 单张编辑恢复。** [#554](https://github.com/Markhhyu/ClearRoll/pull/554) 的 `0ffad3c5` 已合入 [main 的 cce11f9b](https://github.com/Markhhyu/ClearRoll/commit/cce11f9b210dd4ce52a529682b2dac6157c54db8)，[#555](https://github.com/Markhhyu/ClearRoll/pull/555) 的 `d35379e2` 已合入 [research/imaging-next 的 e788e49b](https://github.com/Markhhyu/ClearRoll/commit/e788e49bbcb8a34bd9f9ab96b9e9b3e183cb7a80)。两项合并前已触发工作流均成功，各自合入树与头提交相同。本轮[编辑器强停](../product/PHOTO-WORKFLOW-5.md#edit-interruption)另验未写、写入中断和回执丢失，修复同名临时文件阻断续写。未合并研究主线，未发版。

**2027-01-01 · P-13 草稿恢复。** [同名换件与复位](../product/PHOTO-WORKFLOW-5.md#post-restore)首轮基于 `8808372d`，随后在 `f76181de` 上整合换版保护与渠道并发检查。经 [#570](https://github.com/Markhhyu/ClearRoll/pull/570) 合入 `5ab221a2`。合后四项工作流通过，6 个作业成功、6 个跳过。研究记录 [#571](https://github.com/Markhhyu/ClearRoll/pull/571) 已进入研究线。未打包。

**2027-01-01 · 单张导出中断。** [研究 #563](https://github.com/Markhhyu/ClearRoll/pull/563) 已合入 [研究线 3b771a00](https://github.com/Markhhyu/ClearRoll/commit/3b771a00e898f4426edeb8bde7dce0b8e353198a)。[P-12、P-13、Q-08 独立候选](../product/PHOTO-WORKFLOW-5.md#export-interruption)从产品 `8808372d` 出发，不含 #558、#560 或 #562。实测限隔离合成库与 Windows 桌面。产品 [#564](https://github.com/Markhhyu/ClearRoll/pull/564) 已合入。未发布，未授权扩大组写。

**2027-01-01 · 多张导出中断。** [P-12、P-13、Q-08 三张候选](../product/PHOTO-WORKFLOW-5.md#batch-interruption)依赖 [产品 #564](https://github.com/Markhhyu/ClearRoll/pull/564) 的 `2c586162`，同步父分支至 `ef4e2c56`。[研究 #565](https://github.com/Markhhyu/ClearRoll/pull/565) 的 `12155bcb` 已随[研究线 f0fe539c](https://github.com/Markhhyu/ClearRoll/commit/f0fe539ca15ddc1d801e8fc45790ddc66156f778)合入。产品 [#566](https://github.com/Markhhyu/ClearRoll/pull/566) 已合入，原实测未引入 #558、#560 或 #562。未发布。

**2027-01-01 · P-13 发布草稿。** [跨入口换版](../product/PHOTO-WORKFLOW-5.md#post-conflict)从 `8808372d` 独立验证，经 [#572](https://github.com/Markhhyu/ClearRoll/pull/572) 合入 `cb6a87af`。保留核对新版本、明确选择与另行保存三个步骤。未打包。

**2027-01-01 · P-13 渠道并发。** [渠道实测](../product/PHOTO-WORKFLOW-5.md#post-channel)接在 [#572](https://github.com/Markhhyu/ClearRoll/pull/572) 的 `2dbe3252`，复用现有数据库读取及成片复核。经 [#574](https://github.com/Markhhyu/ClearRoll/pull/574) 合入 `ec960abe`。未打包。

| 工作 | 已进入哪条线 | 下一步 |
| --- | --- | --- |
| 成片与试印 | 研究 [#514](https://github.com/Markhhyu/ClearRoll/pull/514) 定位输出差异，产品 [#515](https://github.com/Markhhyu/ClearRoll/pull/515) 核精细打样，研究 [#516](https://github.com/Markhhyu/ClearRoll/pull/516) 回填。[#517](https://github.com/Markhhyu/ClearRoll/pull/517) 至 [#519](https://github.com/Markhhyu/ClearRoll/pull/519) 单列换印片、片边和保留项 | [三种光线的人像](../product/PHOTO-WORKFLOW-5.md#trials)已有半尺寸成像与实拍衍生 TIFF 桌面验证。[原生 RAW](../product/PORTRAIT-TRIALS.md#raw-adoption)另核六格、单张采用、手改保留与 TIFF16 登记。真人判断和两种操作顺序的用时仍待验。[#520](https://github.com/Markhhyu/ClearRoll/pull/520) 已合入，合成原型不计桌面交付 |
| 编辑与交付 | 产品 [#504](https://github.com/Markhhyu/ClearRoll/pull/504)、[#505](https://github.com/Markhhyu/ClearRoll/pull/505) 保护队列来源和人像范围。[#463](https://github.com/Markhhyu/ClearRoll/pull/463)、[#464](https://github.com/Markhhyu/ClearRoll/pull/464)、[#466](https://github.com/Markhhyu/ClearRoll/pull/466)、[#467](https://github.com/Markhhyu/ClearRoll/pull/467) 的导出回执、释放锁和撤销保护均已合入 | [组合回归](QUALITY.md)仍查丢回执、迟到、写后读回与登记。未按安装包签收 |
| 恢复与等待 | 研究 [#521](https://github.com/Markhhyu/ClearRoll/pull/521) 至 [#524](https://github.com/Markhhyu/ClearRoll/pull/524) 已比较三张候选、争写、队列与退出。产品 [#525](https://github.com/Markhhyu/ClearRoll/pull/525) 正常关窗保住最后一笔，研究 [#526](https://github.com/Markhhyu/ClearRoll/pull/526) 回填。[#527](https://github.com/Markhhyu/ClearRoll/pull/527) 至 [#537](https://github.com/Markhhyu/ClearRoll/pull/537) 是研究证据 | [强停恢复与反拖漏更](RESEARCH.md#storage)各自验收。慢切图未过，未移植。P-29 只读 |

另有 [#457](https://github.com/Markhhyu/ClearRoll/pull/457) 同名材料撤回复验受阻，[#314](https://github.com/Markhhyu/ClearRoll/pull/314) 保持研究线隔离。接手时再查页首实时列表。投入与偏差见[本轮对账](#v5)。

## 第五版交付与缺口

**P-22 · 修图体验专项。** 第五版从第一阶段开始[重构界面](../product/ROADMAP-5.md#workspace)。[#520](https://github.com/Markhhyu/ClearRoll/pull/520) 提供[八项评审依据](../product/UX-5.md)和[连续精修工作台与旧版对照](../photo-preview/README.md#p22)。左侧胶片、右侧参数固定。新版用合成样片复验 48 组显示组合，05 定调、同步 02 和 07、跳过回看、三张确认和交付清单排除 06。前一轮 02 与 08 的流程单列。另验 8 组大字号比选和同步大图。复核错片、跨片撤销、手改保护、同号版本、确认后待复核及最后一张撤销，独立复查网格同步和专注换片焦点。本轮追加保留胜出片、联动时保留两图偏移、只看勾选和连续精修保持原组顺序。修复无效曝光值误确认和双击复位误入连续精修，均经独立复测。仅内存模拟。旧版三种布局的 144 组结果单列。尚缺产品接入、跨平台桌面、真实摄影师的[操作与视觉对照](../product/PHOTO-WORKFLOW-5.md#workspace)。此项不改变成像与组写的前置条件。下文保留各次对账的原截点。

**本次排期核对。** 产品 [be9c7f3f](https://github.com/Markhhyu/ClearRoll/tree/be9c7f3f61e81fdb416e0f3682f41ec1413297ec) 已含 [#495](https://github.com/Markhhyu/ClearRoll/pull/495) 试印状态、[#496](https://github.com/Markhhyu/ClearRoll/pull/496) 拖动撤销、[#497](https://github.com/Markhhyu/ClearRoll/pull/497) 快速导出、[#498](https://github.com/Markhhyu/ClearRoll/pull/498) 首次点击和 [#499](https://github.com/Markhhyu/ClearRoll/pull/499) 规划提醒。研究 [dbbffab7](https://github.com/Markhhyu/ClearRoll/tree/dbbffab77f03d2a9c2371f632c6015c742af8af5) 已含 [#500](https://github.com/Markhhyu/ClearRoll/pull/500) 规划提醒。下列统计保留原截点，合入范围不等于完整验收或发布。

下列记录按原截点保留。原定先查 R-05 → P-44 和 P-26 至 P-28 的进展见上表。历史审批状态、开放数量和版本不能直接用于当前排期。

**统计截点为 2026-12-30 08:20 UTC+8。** 产品 [f61935cd](https://github.com/Markhhyu/ClearRoll/commit/f61935cdc31f29ecd624aa44f25d4b7a1991b729)，研究 [0c0335da](https://github.com/Markhhyu/ClearRoll/commit/0c0335dae53ee8bfd4ffd7e8006c7a96bc0931d9)。第五版规划分别在 [#475](https://github.com/Markhhyu/ClearRoll/pull/475) 和 [#476](https://github.com/Markhhyu/ClearRoll/pull/476) 合入。产品随后合入下列 12 项。自正式版 [4.1.0](https://github.com/Markhhyu/ClearRoll/releases/tag/v4.1.0) 起至截点，产品一父历史共有 38 次合入和一次直推 `ed3e14bc`。标签包不包含这些变化。

### 产品合入和验收范围

检查列是截点时各 PR 头提交的成功 / 跳过作业数，均无失败或待定项。检查通过不代表跳过的任务、安装包或实拍已验收。下表摘自原 PR 的记录，未为本次对账重跑。复验入口见[摄影任务](../product/PHOTO-WORKFLOW-5.md)、[编辑检查](../VERIFY-CHECKLIST.md#edit-regressions)和[宿主异常](QUALITY.md#host-exits)。

**合入后的主线检查。** 08:31 UTC+8 复核 [main 推送触发的工作流](https://github.com/Markhhyu/ClearRoll/actions?query=branch%3Amain+event%3Apush)。#483 至 #493 共 48 次工作流运行均成功。#494 的[仓库检查](https://github.com/Markhhyu/ClearRoll/actions/runs/52643896472)、[CodeQL](https://github.com/Markhhyu/ClearRoll/actions/runs/52643896607) 及[桌面检查](https://github.com/Markhhyu/ClearRoll/actions/runs/52643896431)均成功。

| PR | 头提交 → 合入提交 | 检查 | 范围与余项 |
| --- | --- | --- | --- |
| [#483](https://github.com/Markhhyu/ClearRoll/pull/483) | `82a9efd9` → [160513e5](https://github.com/Markhhyu/ClearRoll/commit/160513e5a5a3989d22a463b73e0272c4779ce1a2) | [12 / 3](https://github.com/Markhhyu/ClearRoll/pull/483/checks) | 拒绝后继续编辑与帧快照。自动和手动曝光、撤销、重开与 TIFF 分开核对 |
| [#484](https://github.com/Markhhyu/ClearRoll/pull/484) | `3dace22d` → [64d6315e](https://github.com/Markhhyu/ClearRoll/commit/64d6315e7a58cc7ad962d1d003632b92a1075746) | [10 / 5](https://github.com/Markhhyu/ClearRoll/pull/484/checks) | 翻转及平移，实时与 TIFF16 四项热冷差异归零，实体屏幕单列 |
| [#485](https://github.com/Markhhyu/ClearRoll/pull/485) | `0d58100a` → [06f2027a](https://github.com/Markhhyu/ClearRoll/commit/06f2027a831800abe343cd078b214a96133f9a0d) | [12 / 3](https://github.com/Markhhyu/ClearRoll/pull/485/checks) | 文件内容与发布、草稿归属。未登记的跨进程恢复仍需核对 |
| [#486](https://github.com/Markhhyu/ClearRoll/pull/486) | `c500fd73` → [37ee0754](https://github.com/Markhhyu/ClearRoll/commit/37ee075495a8d34348b7b8ac610ecce2fb59a216) | [10 / 5](https://github.com/Markhhyu/ClearRoll/pull/486/checks) | 超扫首帧、网格回收与切档。原图首导差异 598,895 像素，候选归零 |
| [#487](https://github.com/Markhhyu/ClearRoll/pull/487) | `3d3e9cb0` → [b2569364](https://github.com/Markhhyu/ClearRoll/commit/b25693640fa74b39fbd1b73c17d6d16a86a5c75c) | [9 / 3](https://github.com/Markhhyu/ClearRoll/pull/487/checks) | 撤销和旧作取景，调直归零保留裁框。未签收其他设备和安装包 |
| [#488](https://github.com/Markhhyu/ClearRoll/pull/488) | `fd122bfc` → [f2d8704f](https://github.com/Markhhyu/ClearRoll/commit/f2d8704f9104be626279af7dc7a57c360b57f62f) | [10 / 5](https://github.com/Markhhyu/ClearRoll/pull/488/checks) | 按改动选择三组原生合成回归。缺项拦截，不证明实拍或全部桌面行为 |
| [#489](https://github.com/Markhhyu/ClearRoll/pull/489) | `ebfcdbc7` → [91deb72e](https://github.com/Markhhyu/ClearRoll/commit/91deb72e64dff6f43682c4e1e710420e3c4b02ca) | [6 / 6](https://github.com/Markhhyu/ClearRoll/pull/489/checks) | 裁剪草稿在确认前隔离，取消不写，正常换片与中断分开核对 |
| [#490](https://github.com/Markhhyu/ClearRoll/pull/490) | `37786a3e` → [ac1a1de5](https://github.com/Markhhyu/ClearRoll/commit/ac1a1de5fc1a74f4635c26312e78ad616efd848c) | [9 / 3](https://github.com/Markhhyu/ClearRoll/pull/490/checks) | 预览旧作不迁移记录。硬链接不可用及外部并发替换另计 |
| [#491](https://github.com/Markhhyu/ClearRoll/pull/491) | `a7df44d7` → [68f00ab3](https://github.com/Markhhyu/ClearRoll/commit/68f00ab314ef344f46990dc42e139edc515214d9) | [9 / 3](https://github.com/Markhhyu/ClearRoll/pull/491/checks) | 单张试片须两侧画布均已显示，绘制失败时禁止采用 |
| [#492](https://github.com/Markhhyu/ClearRoll/pull/492) | `7525fdfb` → [b6cd8fda](https://github.com/Markhhyu/ClearRoll/commit/b6cd8fda009b3517beac7f84b8032ca834e494ba) | [6 / 6](https://github.com/Markhhyu/ClearRoll/pull/492/checks) | 固定定调片绑定当次自动保存，后改再改回须重新定调 |
| [#493](https://github.com/Markhhyu/ClearRoll/pull/493) | `42291e11` → [10a3cbe0](https://github.com/Markhhyu/ClearRoll/commit/10a3cbe024734c134ee2fb5101a00e69c1a1f863) | [9 / 3](https://github.com/Markhhyu/ClearRoll/pull/493/checks) | 三张两列只读试印。实机脚本为一张公开实拍和两张合成图，未验真人偏好 |
| [#494](https://github.com/Markhhyu/ClearRoll/pull/494) | `1190da42` → [f61935cd](https://github.com/Markhhyu/ClearRoll/commit/f61935cdc31f29ecd624aa44f25d4b7a1991b729) | [9 / 3](https://github.com/Markhhyu/ClearRoll/pull/494/checks) | 单张采用后只比较印相和保留项。六格起步的完整两版流程仅全合成跑通 |

### 当时的研究和在途工作

- 从原统计到第五版，产品原开放项 [#441](https://github.com/Markhhyu/ClearRoll/pull/441)、[#462](https://github.com/Markhhyu/ClearRoll/pull/462)、[#465](https://github.com/Markhhyu/ClearRoll/pull/465) 已合入，另有 [#468](https://github.com/Markhhyu/ClearRoll/pull/468)、[#469](https://github.com/Markhhyu/ClearRoll/pull/469)、[#478](https://github.com/Markhhyu/ClearRoll/pull/478)、[#482](https://github.com/Markhhyu/ClearRoll/pull/482)。研究在 [#479](https://github.com/Markhhyu/ClearRoll/pull/479)、[#480](https://github.com/Markhhyu/ClearRoll/pull/480)、[#481](https://github.com/Markhhyu/ClearRoll/pull/481) 后合入第五版。[#480](https://github.com/Markhhyu/ClearRoll/pull/480) 的六项结论已按[产品交付](PRODUCT.md#v5-progress)反馈到[研究任务记录](https://github.com/Markhhyu/ClearRoll/blob/research/imaging-next/docs/imaging-next/WORK.md#product-feedback)。研究 PR 未返回作业时不能填作 CI 通过。
- 产品 [#495](https://github.com/Markhhyu/ClearRoll/pull/495) 在截点后已由 `ea6632d0` 合入 [d554523c](https://github.com/Markhhyu/ClearRoll/commit/d554523cd9300a7050546476ec6e742e9b7babf9)，合入前[六项通过，六项跳过](https://github.com/Markhhyu/ClearRoll/pull/495/checks)。后台占用已有桌面对照，启动失败和中断仅受控复验，见[质量台账](QUALITY.md#host-exits)。[#463](https://github.com/Markhhyu/ClearRoll/pull/463)、[#464](https://github.com/Markhhyu/ClearRoll/pull/464)、[#466](https://github.com/Markhhyu/ClearRoll/pull/466)、[#467](https://github.com/Markhhyu/ClearRoll/pull/467) 在原截点为草稿，现已合入产品线。缺字节回执、锁释放和整批跳过后的撤销各需独立核对。
- [#314](https://github.com/Markhhyu/ClearRoll/pull/314) 目标为 main，内容归研究，禁止整线合入。[#470](https://github.com/Markhhyu/ClearRoll/pull/470)、[#471](https://github.com/Markhhyu/ClearRoll/pull/471)、[#472](https://github.com/Markhhyu/ClearRoll/pull/472)、[#473](https://github.com/Markhhyu/ClearRoll/pull/473)、[#474](https://github.com/Markhhyu/ClearRoll/pull/474)、[#477](https://github.com/Markhhyu/ClearRoll/pull/477) 当时是串联研究 PR，现均已进入研究线。当时仅 [#470](https://github.com/Markhhyu/ClearRoll/pull/470) 直接指向研究主线，其余逐个以前一项为目标。研究合入不代表产品回迁或获准续测。
- 原截点指向研究主线的草稿为 [#374](https://github.com/Markhhyu/ClearRoll/pull/374)、[#416](https://github.com/Markhhyu/ClearRoll/pull/416)、[#418](https://github.com/Markhhyu/ClearRoll/pull/418)、[#421](https://github.com/Markhhyu/ClearRoll/pull/421)、[#425](https://github.com/Markhhyu/ClearRoll/pull/425)、[#457](https://github.com/Markhhyu/ClearRoll/pull/457)、[#459](https://github.com/Markhhyu/ClearRoll/pull/459)。原失败、暂停条件和缺证原因看[研究台账](RESEARCH.md)。

| GitHub 目标分支 | 已合入 | 关闭未合 | 开放草稿 | 开放非草稿 |
| --- | ---: | ---: | ---: | ---: |
| main | 370 | 13 | 4 | 2 |
| research/imaging-next | 90 | 0 | 7 | 1 |
| 串联研究的中间分支 | 0 | 0 | 0 | 5 |
| 合计 492 个 PR | 460 | 13 | 11 | 8 |

截点远端有 21 个分支。开工时按页首实时链接核对，认领和预算不从分支名推断。后续只更新变化的结论，统计保留原时间窗。

## 第四版历史快照

以下原文仅用于追溯当时证据，开放状态和分支数量以各自截点为限。

**2026-12-29 16:47:52 UTC+8**　产品 [0aa751fc](https://github.com/Markhhyu/ClearRoll/commit/0aa751fca2204a0946e768cb3a487e7b38789bfb)，研究 [80f4948a](https://github.com/Markhhyu/ClearRoll/commit/80f4948a133890659f41d3896f5d0146ffb386e0)。按 GitHub 目标分支计数。[#314](https://github.com/Markhhyu/ClearRoll/pull/314) 的目标是 main，内容归研究，不能整线回迁。本次台账 PR 在截点后创建。旧状态保留在对应提交，复核时点开链接确认最新头提交。

| 目标 | 已合入 | 关闭未合 | 草稿 | 非草稿开放 |
| --- | ---: | ---: | ---: | ---: |
| main | 350 | 13 | 4 | 3 |
| research/imaging-next | 86 | 0 | 7 | 0 |
| 合计 | 436 | 13 | 11 | 3 |

全历史 463 个 PR，按头提交读取当前可见的检查汇总。成功 399，失败汇总 18，等待或执行 5，无记录 41。同一提交可能有多套工作流。下表分别列成功、跳过、等待及其他结果的作业数量，其他包含取消、失败等。无记录不等于零失败，检查成功也不等于独立验收。冲突只记录 GitHub 返回的判定，待算表示未知。「可合并」仅反映 Git 自动合并的结果。

- 已合入中 40 个头提交未返回 CI 汇总。历史失败汇总中已合入 8 个，#4、#44 可见取消，#60、#79、#136 至 #139 可见前端失败。按头提交回溯，不推断当时带错放行或现版仍失败。旧 PR 的合入提交与后续修复要分查。
- 关闭未合的 13 项包括验收专用 #426 和 12 项早期依赖更新（#14、#16 至 #19、#21、#24 至 #28、#33）。重开前先核现有锁文件。现存 3 个 Issue 中，[Issue 2](https://github.com/Markhhyu/ClearRoll/issues/2) 为社区公告，[Issue 3](https://github.com/Markhhyu/ClearRoll/issues/3)、[Issue 188](https://github.com/Markhhyu/ClearRoll/issues/188) 已关闭，见 P-47。没有仓库里程碑，发布记录 44 条。
- 远端列表与本地跟踪引用分开。仅登记服务端仍列出的引用，工作树、未跟踪内容、旧跟踪引用与本地归属清单留在本机。盘点没有变更分支保护、合并或删除任何分支。

### 历史 · 产品待审与草稿

| PR 与范围 | 关联项 | PR 头 → 合入提交或状态 | CI 成 / 跳 / 待 / 其他 | 验收记录与待核边界 |
| --- | --- | --- | --- | --- |
| [#441](https://github.com/Markhhyu/ClearRoll/pull/441) 比较缺图与 CLI 输出 | P-02 P-03 P-04 | [7c9e2e1d](https://github.com/Markhhyu/ClearRoll/commit/7c9e2e1db26fdfb177feb921fd968b650095be3f) → 开放 · 待算 | [9/3/0/0](https://github.com/Markhhyu/ClearRoll/pull/441/checks) | 4.1.0 上 Node、Rust 合成 PNG 与真实宿主复现，重开 +0.4 EV → 0。独立复核、客户端收到、并发接管待核。 |
| [#462](https://github.com/Markhhyu/ClearRoll/pull/462) 桌面回信失败 | P-03 Q-07 | [e837d061](https://github.com/Markhhyu/ClearRoll/commit/e837d061e1bb3a6d66021e14cd28595bf2f8fc62) → 草稿 · 待算 | [6/6/0/0](https://github.com/Markhhyu/ClearRoll/pull/462/checks) | 模拟调用。补真实通讯、拒绝旧确认与成功重试，不能由响应构造推定已送达。 |
| [#463](https://github.com/Markhhyu/ClearRoll/pull/463) 缺字节数的导出回执 | P-12 Q-08 | [42141bfc](https://github.com/Markhhyu/ClearRoll/commit/42141bfcca7d80a8331cc80b96776c6409c2817f) → 草稿 · 待算 | [6/1/3/0](https://github.com/Markhhyu/ClearRoll/pull/463/checks) | 271 项定向通过，2 项真实宿主未运行。补实际大小、响应缺项和未知状态。 |
| [#464](https://github.com/Markhhyu/ClearRoll/pull/464) 人像释放回执 | P-21 Q-02 | [d3b87170](https://github.com/Markhhyu/ClearRoll/commit/d3b871706863bbd707c486ea529de40bc1d36cd5) → 草稿 · 待算 | [5/4/1/0](https://github.com/Markhhyu/ClearRoll/pull/464/checks) | 释放工作区时保留已确认行。16 项定向与 23 项合成联合验证。与逐行写后读取失败分开核验。 |
| [#465](https://github.com/Markhhyu/ClearRoll/pull/465) 成片路径逐项核对 | P-13 Q-08 | [99dcb96d](https://github.com/Markhhyu/ClearRoll/commit/99dcb96d7bf4385f48057256c4b54f6334eb863c) → 开放 · 待算 | [5/4/1/0](https://github.com/Markhhyu/ClearRoll/pull/465/checks) | 29 项定向，jsdom 与模拟平台。补实机同名跨目录、文件移动和切换原片。路径存在不保证内容一致。 |
| [#466](https://github.com/Markhhyu/ClearRoll/pull/466) 全跳过时保留有效撤销 | P-21 Q-07 | [e2ab8718](https://github.com/Markhhyu/ClearRoll/commit/e2ab87184425aab69cc5d4cf336d519cc50e5d6d) → 草稿 · 待算 | [6/1/3/0](https://github.com/Markhhyu/ClearRoll/pull/466/checks) | 合成 35 项定向和 44 项联合通过。零张成功、部分成功和回执未知分别验，旧撤销不被空操作覆盖。 |

### 历史 · 4.1.0 后的产品主线

[4.1.0 标签](https://github.com/Markhhyu/ClearRoll/releases/tag/v4.1.0) 为 `f31ebe02`。到快照的一父历史有 18 项合入。以下均在该标签之后，不能用旧安装包为这些变化验收。记录按 PR 编号排列，PR 正文中的旧草稿状态不覆盖 GitHub 实际状态。

| PR 与范围 | 关联项 | PR 头 → 合入提交或状态 | CI 成 / 跳 / 待 / 其他 | 验收记录与待核边界 |
| --- | --- | --- | --- | --- |
| [#461](https://github.com/Markhhyu/ClearRoll/pull/461) 比较图生成失败 | P-03 Q-07 | [9a7eb9ec](https://github.com/Markhhyu/ClearRoll/commit/9a7eb9ec8982b81aa30d155429f0e93ba56822fb) → [4f28d5e4](https://github.com/Markhhyu/ClearRoll/commit/4f28d5e461070892ed5984791c8e751a9a189645) | [6/6/0/0](https://github.com/Markhhyu/ClearRoll/pull/461/checks) | 模拟渲染与解码，响应构造失败不得激活新计划。与文件比较、回信失败分别验。 |
| [#460](https://github.com/Markhhyu/ClearRoll/pull/460) 换图、打分和撤销 | P-14 Q-07 | [1bbe5408](https://github.com/Markhhyu/ClearRoll/commit/1bbe54086680dd1be3a4b4348b1343c2f98d26d2) → [0aa751fc](https://github.com/Markhhyu/ClearRoll/commit/0aa751fca2204a0946e768cb3a487e7b38789bfb) | [9/3/0/0](https://github.com/Markhhyu/ClearRoll/pull/460/checks) | 真实 Windows 同一公开 RAW 的副本验证并重开，撤销保留手改。与 [#456](https://github.com/Markhhyu/ClearRoll/pull/456) 组合复验，未覆盖慢存储和独立大库。 |
| [#458](https://github.com/Markhhyu/ClearRoll/pull/458) 标签大小写与批量撤标 | P-46 | [21ffac2f](https://github.com/Markhhyu/ClearRoll/commit/21ffac2f8a5ee6546f7c46245128307e8f91defc) → [7f554a8f](https://github.com/Markhhyu/ClearRoll/commit/7f554a8f90e1513084f43ec2f3997d754f025591) | [9/3/0/0](https://github.com/Markhhyu/ClearRoll/pull/458/checks) | 云端额外两条页面测试未进入页面，浏览器启动失败。CI 作业与额外尝试分列，补真实图库复核。 |
| [#456](https://github.com/Markhhyu/ClearRoll/pull/456) 重复标记与撤销 | P-14 Q-07 | [037b50bf](https://github.com/Markhhyu/ClearRoll/commit/037b50bf5c00e1eb3270785145cfd865d488f51e) → [7149d1fa](https://github.com/Markhhyu/ClearRoll/commit/7149d1fabe5b3903c8685afdccfcefa35d27ce9d) | [9/3/0/0](https://github.com/Markhhyu/ClearRoll/pull/456/checks) | 模拟目录。与 [#460](https://github.com/Markhhyu/ClearRoll/pull/460) 早期试合 14 项通过。最终组合另核零写入、旧令牌与手改。 |
| [#455](https://github.com/Markhhyu/ClearRoll/pull/455) 截断图像统计 | P-05 | [723c1423](https://github.com/Markhhyu/ClearRoll/commit/723c1423324da23c7ee549998334f6fbf3b86918) → [b17fb7dd](https://github.com/Markhhyu/ClearRoll/commit/b17fb7dd1fd368bf6a0a5a41f0a2a67e50ad15ad) | [9/3/0/0](https://github.com/Markhhyu/ClearRoll/pull/455/checks) | 38 项定向。模拟无效缓冲，补宿主对照，不作实拍画质结论。 |
| [#454](https://github.com/Markhhyu/ClearRoll/pull/454) 审片路径别名 | P-19 | [6a13d367](https://github.com/Markhhyu/ClearRoll/commit/6a13d36784afb569d54a79bc9f796a55382a24c2) → [62ef7174](https://github.com/Markhhyu/ClearRoll/commit/62ef71749bb4a5c14695e1ec816fe7342e19d502) | [9/3/0/0](https://github.com/Markhhyu/ClearRoll/pull/454/checks) | 合成覆盖导航与计数。补真实图库筛选、跳转、回到当前版本，未增加持久化。 |
| [#453](https://github.com/Markhhyu/ClearRoll/pull/453) 同名替换后的旧记录 | P-13 Q-08 | [0c9669bb](https://github.com/Markhhyu/ClearRoll/commit/0c9669bb82287af554b33c9aae83b5def428a503) → [af74e93d](https://github.com/Markhhyu/ClearRoll/commit/af74e93d3f453565ee05bae02a3161218c322cb5) | [9/3/0/0](https://github.com/Markhhyu/ClearRoll/pull/453/checks) | 25 项模拟与状态测试。实际导出、项目重开及旧草稿失效待联验。 |
| [#452](https://github.com/Markhhyu/ClearRoll/pull/452) 读图期间撤权 | P-06 | [f3aa45ca](https://github.com/Markhhyu/ClearRoll/commit/f3aa45cadccecbbc0a335331259ba7f1383931d8) → [05eefb82](https://github.com/Markhhyu/ClearRoll/commit/05eefb824f9434b69534556ddb327e7a4730f79e) | [6/6/0/0](https://github.com/Markhhyu/ClearRoll/pull/452/checks) | 真实桌面读回与重启有记录，保留手改。Linux 图形和安装版另核。 |
| [#451](https://github.com/Markhhyu/ClearRoll/pull/451) 同步色彩与暗角 | P-25 | [b607c21a](https://github.com/Markhhyu/ClearRoll/commit/b607c21a30204c8426f2038fbf422f7d5499877b) → [cff58429](https://github.com/Markhhyu/ClearRoll/commit/cff5842966afb3712447e1bcab617d18135cf7ab) | [9/3/0/0](https://github.com/Markhhyu/ClearRoll/pull/451/checks) | 65 项定向。补界面逐条核对、排除后选片不变项和来源过期。 |
| [#450](https://github.com/Markhhyu/ClearRoll/pull/450) 参考调色零修改 | P-20 | [0a7ffece](https://github.com/Markhhyu/ClearRoll/commit/0a7ffece9d67298df9951a477448f6a45bc91f85) → [67077107](https://github.com/Markhhyu/ClearRoll/commit/67077107269006cb6508aaa246f51dfdf1f32716) | [9/3/0/0](https://github.com/Markhhyu/ClearRoll/pull/450/checks) | 合成与组合回归。补真实桌面零强度、关闭状态和有效调整对照。 |
| [#449](https://github.com/Markhhyu/ClearRoll/pull/449) 同路径替换与人像撤销 | P-06 P-21 | [c8d5cf28](https://github.com/Markhhyu/ClearRoll/commit/c8d5cf281eda40bccc577bb61db2d45e4565cdc2) → [6191f0f8](https://github.com/Markhhyu/ClearRoll/commit/6191f0f8cade27f8b9619076ec0e53bf7a48d025) | [9/3/0/0](https://github.com/Markhhyu/ClearRoll/pull/449/checks) | 真实桌面有记录。最后校验后的外部替换、跨进程创建再删除仍有边界。 |
| [#448](https://github.com/Markhhyu/ClearRoll/pull/448) 换纸提示 | P-16 | [818d3cf5](https://github.com/Markhhyu/ClearRoll/commit/818d3cf56bcd937225d5dce0e5820ed6a8a45710) → [8a641a8b](https://github.com/Markhhyu/ClearRoll/commit/8a641a8bea8cf98292fbf4193d7e17d38867ba31) | [6/6/0/0](https://github.com/Markhhyu/ClearRoll/pull/448/checks) | 模拟目录及预览。补真机视觉、保留旧相纸与不兼容退回。 |
| [#446](https://github.com/Markhhyu/ClearRoll/pull/446) 保存与安装交接 | P-45 | [f0312408](https://github.com/Markhhyu/ClearRoll/commit/f0312408c030c2e4118b4da139857980b20eff8c) → [3504cb48](https://github.com/Markhhyu/ClearRoll/commit/3504cb4805f99c357eac17e2974ef9e1ea97240b) | [6/6/0/0](https://github.com/Markhhyu/ClearRoll/pull/446/checks) | 模拟平台错误。需隔离验证旧版保存失败、安装器启动失败和用户取消三条路径。 |
| [#445](https://github.com/Markhhyu/ClearRoll/pull/445) 撤权和人像中断 | P-06 P-21 | [273f26bb](https://github.com/Markhhyu/ClearRoll/commit/273f26bbc088b0d99be40f5b129b0fa6f6696207) → [1160ca63](https://github.com/Markhhyu/ClearRoll/commit/1160ca63f76a57a27dca80e0655645bcd35813da) | [9/3/0/0](https://github.com/Markhhyu/ClearRoll/pull/445/checks) | 桌面及人像写入有记录。配套版本复核，Linux 图形与混用版本未涵盖。另看 [#452](https://github.com/Markhhyu/ClearRoll/pull/452) 的读图窗口。 |
| [#444](https://github.com/Markhhyu/ClearRoll/pull/444) PNG、Deflate TIFF 打开 | P-01 | [9b2f0167](https://github.com/Markhhyu/ClearRoll/commit/9b2f01677905567968ed9ccde881585250700681) → [c03f20d3](https://github.com/Markhhyu/ClearRoll/commit/c03f20d31079bd78f83a27a2c83254439b3860a7) | [10/5/0/0](https://github.com/Markhhyu/ClearRoll/pull/444/checks) | 原 PNG、内嵌色彩与宿主回归有证据。复核安装版和其他解码路径，不扩大格式结论。 |
| [#443](https://github.com/Markhhyu/ClearRoll/pull/443) 同步预览与恢复设计 | P-25 P-27 P-28 | [ea12dba5](https://github.com/Markhhyu/ClearRoll/commit/ea12dba5ad66016eedf7d10c090900a0a123cf00) → [a5982913](https://github.com/Markhhyu/ClearRoll/commit/a5982913c40be658a006324c4b4c3f08788edbfb) | [9/3/0/0](https://github.com/Markhhyu/ClearRoll/pull/443/checks) | 合成目录及 jsdom。真实中断、跨进程重开及持久历史均不能据此签收。 |
| [#442](https://github.com/Markhhyu/ClearRoll/pull/442) 巡片草稿保护 | P-07 P-08 | [6e0ae651](https://github.com/Markhhyu/ClearRoll/commit/6e0ae6517330fbaa5193be9087b4c697ceb05611) → [7d73d324](https://github.com/Markhhyu/ClearRoll/commit/7d73d324fc2473bd3903db1af49ce6a789615328) | [9/3/0/0](https://github.com/Markhhyu/ClearRoll/pull/442/checks) | 桌面竞争及重开有记录。曾观察 PNG 崩溃，随后由 [#444](https://github.com/Markhhyu/ClearRoll/pull/444) 专项处理。后续撤权与换片路径另列。 |
| [#440](https://github.com/Markhhyu/ClearRoll/pull/440) 导出同名、登记和回执 | P-12 Q-08 | [5d7b9620](https://github.com/Markhhyu/ClearRoll/commit/5d7b9620b641f50d0578b1a54d0fe2aa6addb0e1) → [073a7ad7](https://github.com/Markhhyu/ClearRoll/commit/073a7ad7195c9939ae7f5f52f26ca4d997377149) | [9/3/0/0](https://github.com/Markhhyu/ClearRoll/pull/440/checks) | 有模拟、定向回归。补真实文件碰撞、停止、重开与登记失败对账。窗口内结果不代表跨重启恢复。 |

### 历史 · 研究线的全部开放项及第四版关键结果

| PR 与范围 | 关联项 | PR 头 → 合入提交或状态 | CI 成 / 跳 / 待 / 其他 | 验收记录与待核边界 |
| --- | --- | --- | --- | --- |
| [#459](https://github.com/Markhhyu/ClearRoll/pull/459) 机型提示与升档 | R-05 R-06 | [6cd330c6](https://github.com/Markhhyu/ClearRoll/commit/6cd330c604047b94123ce07feadbc80a04c7751f) → 草稿 · 可合并 | [0/0/1/0](https://github.com/Markhhyu/ClearRoll/pull/459/checks) | 静态设计之后已登记 F01 合成升档对照，见 [Linux 作业](https://github.com/Markhhyu/ClearRoll/actions/runs/52483512942/job/162363716746)。不能转为整套 C1 通过。 |
| [#457](https://github.com/Markhhyu/ClearRoll/pull/457) 桌面安装换版 | R-04 | [46d9d3d3](https://github.com/Markhhyu/ClearRoll/commit/46d9d3d33f4d6bd33e4780e2497d6e17921cfc93) → 草稿 · 可合并 | [1/0/0/1](https://github.com/Markhhyu/ClearRoll/pull/457/checks) | [46d9d3d3 采集失败](https://github.com/Markhhyu/ClearRoll/actions/runs/52481339145/job/162356718494)，桌面步骤报 pool route None 后提前终止。先核归档，未证成片。 |
| [#447](https://github.com/Markhhyu/ClearRoll/pull/447) 构图和网格 | R-02 R-03 | [a90ee92b](https://github.com/Markhhyu/ClearRoll/commit/a90ee92b13dac3501dfd4001de8bda7fe9a2a177) → [80f4948a](https://github.com/Markhhyu/ClearRoll/commit/80f4948a133890659f41d3896f5d0146ffb386e0) | [1/0/0/0](https://github.com/Markhhyu/ClearRoll/pull/447/checks) | 限定合成宿主，不证明上屏或运行中取消。两条变量分开。 |
| [#425](https://github.com/Markhhyu/ClearRoll/pull/425) 有效区和黑位 | R-12 | [a3f94c50](https://github.com/Markhhyu/ClearRoll/commit/a3f94c5079da751daf2471f69f3913d6f22d7c19) → 草稿 · 可合并 | [10/0/0/0](https://github.com/Markhhyu/ClearRoll/pull/425/checks) | 合成 24/80 到 0/80。等主流机身证据，禁止直接切换产品默认值。 |
| [#421](https://github.com/Markhhyu/ClearRoll/pull/421) 跨图预览及导出 | R-04 | [b2984e19](https://github.com/Markhhyu/ClearRoll/commit/b2984e19a9766ceb06504c14d029beec958efc5b) → 草稿 · 冲突 | [11/1/0/0](https://github.com/Markhhyu/ClearRoll/pull/421/checks) | 合成对照保留。真实安装可达性由 [#457](https://github.com/Markhhyu/ClearRoll/pull/457) 承接，独立核对固定引用与冷开输出。 |
| [#418](https://github.com/Markhhyu/ClearRoll/pull/418) 预热旧版反例 | R-04 | [d04b1391](https://github.com/Markhhyu/ClearRoll/commit/d04b1391e39588f85cdba7e63745b1f98c0d4f63) → 草稿 · 冲突 | [9/0/0/0](https://github.com/Markhhyu/ClearRoll/pull/418/checks) | 只预热旧版即影响建表的条件，保留 Ubuntu RAW 回放警告。沿用当前轮次，避免重复采样。 |
| [#416](https://github.com/Markhhyu/ClearRoll/pull/416) 安装根与派发，合成 | R-04 | [f453c84b](https://github.com/Markhhyu/ClearRoll/commit/f453c84b31515705a1dd05c5acdbc3f54737b0b2) → 草稿 · 可合并 | [9/0/0/0](https://github.com/Markhhyu/ClearRoll/pull/416/checks) | 核白点材料同名跨版路径，未跑真实桌面。与后续两阶段一并留证。 |
| [#374](https://github.com/Markhhyu/ClearRoll/pull/374) 长稳失败，已回退 | R-43 | [1bb0446b](https://github.com/Markhhyu/ClearRoll/commit/1bb0446bf7ec19455c3adca652b2306b7b0d5207) → 草稿 · 冲突 | [20/0/0/0](https://github.com/Markhhyu/ClearRoll/pull/374/checks) | 保留失败与同步回退。合成复测不能关闭高负载实拍长稳缺口，旧分支不直接集成。 |
| [#314](https://github.com/Markhhyu/ClearRoll/pull/314) 研究汇总 · 保留分线 | R-17 R-18 R-33 | [80f4948a](https://github.com/Markhhyu/ClearRoll/commit/80f4948a133890659f41d3896f5d0146ffb386e0) → 开放 · 待算 | [无记录](https://github.com/Markhhyu/ClearRoll/pull/314/checks) | 基准和历史失败记录。禁止把整条研究线当作产品候选，按单项另评。 |
| [#438](https://github.com/Markhhyu/ClearRoll/pull/438) Vulkan 清零同步 | R-01 P-38 | [731698ee](https://github.com/Markhhyu/ClearRoll/commit/731698ee9cdca03e32dee09acf6b2e3066feecac) → [838284ba](https://github.com/Markhhyu/ClearRoll/commit/838284bae22aa3461082af6baddd408806f92add) | [1/0/0/0](https://github.com/Markhhyu/ClearRoll/pull/438/checks) | Linux 软件设备上限定复现，停止同条件采集。补 Windows 真实设备和回退对照再评议。 |

### 历史 · 远端分支清单

共 16 个。相对各自基线计算 `git rev-list --left-right --count 基线...分支` 的可达提交数，计入非一父历史，左右均非零也不能直接判定冲突。两条基线对自身为零。无开放 PR 不意味着可以清理。

| 远端分支 | 头提交 | 对照线 | 仅对照 / 仅分支 | 用途 |
| --- | --- | --- | ---: | --- |
| `Markhhyu/cr-r4-r3-948f` | [46d9d3d3](https://github.com/Markhhyu/ClearRoll/commit/46d9d3d33f4d6bd33e4780e2497d6e17921cfc93) | 研究 | 0 / 9 | [#457](https://github.com/Markhhyu/ClearRoll/pull/457) |
| `dot/product-export-receipt-bytes` | [42141bfc](https://github.com/Markhhyu/ClearRoll/commit/42141bfcca7d80a8331cc80b96776c6409c2817f) | 产品 | 10 / 1 | [#463](https://github.com/Markhhyu/ClearRoll/pull/463) |
| `dot/product-live-mailbox-delivery` | [e837d061](https://github.com/Markhhyu/ClearRoll/commit/e837d061e1bb3a6d66021e14cd28595bf2f8fc62) | 产品 | 14 / 2 | [#462](https://github.com/Markhhyu/ClearRoll/pull/462) |
| `dot/product-portrait-empty-undo` | [e2ab8718](https://github.com/Markhhyu/ClearRoll/commit/e2ab87184425aab69cc5d4cf336d519cc50e5d6d) | 产品 | 4 / 1 | [#466](https://github.com/Markhhyu/ClearRoll/pull/466) |
| `dot/product-portrait-release-receipt` | [d3b87170](https://github.com/Markhhyu/ClearRoll/commit/d3b871706863bbd707c486ea529de40bc1d36cd5) | 产品 | 6 / 1 | [#464](https://github.com/Markhhyu/ClearRoll/pull/464) |
| `fix/product-compare-bf50` | [7c9e2e1d](https://github.com/Markhhyu/ClearRoll/commit/7c9e2e1db26fdfb177feb921fd968b650095be3f) | 产品 | 50 / 1 | [#441](https://github.com/Markhhyu/ClearRoll/pull/441) |
| `fix/project-output-check-0b79` | [99dcb96d](https://github.com/Markhhyu/ClearRoll/commit/99dcb96d7bf4385f48057256c4b54f6334eb863c) | 产品 | 4 / 3 | [#465](https://github.com/Markhhyu/ClearRoll/pull/465) |
| `main` | [0aa751fc](https://github.com/Markhhyu/ClearRoll/commit/0aa751fca2204a0946e768cb3a487e7b38789bfb) | 产品 | 0 / 0 | 产品基线 |
| `research/b1-thumb-live-35cc` | [1bb0446b](https://github.com/Markhhyu/ClearRoll/commit/1bb0446bf7ec19455c3adca652b2306b7b0d5207) | 研究 | 247 / 14 | [#374](https://github.com/Markhhyu/ClearRoll/pull/374) |
| `research/b5-device-e41c` | [7c93b26a](https://github.com/Markhhyu/ClearRoll/commit/7c93b26a2ba3a29715628aa6022a7441174cecae) | 研究 | 531 / 0 | 无开放 PR |
| `research/camera-raw-static-08dd` | [6cd330c6](https://github.com/Markhhyu/ClearRoll/commit/6cd330c604047b94123ce07feadbc80a04c7751f) | 研究 | 0 / 2 | [#459](https://github.com/Markhhyu/ClearRoll/pull/459) |
| `research/cr396-raw-input-b34b` | [a3f94c50](https://github.com/Markhhyu/ClearRoll/commit/a3f94c5079da751daf2471f69f3913d6f22d7c19) | 研究 | 14 / 3 | [#425](https://github.com/Markhhyu/ClearRoll/pull/425) |
| `research/cr396-stage2-white-delivery` | [f453c84b](https://github.com/Markhhyu/ClearRoll/commit/f453c84b31515705a1dd05c5acdbc3f54737b0b2) | 研究 | 14 / 2 | [#416](https://github.com/Markhhyu/ClearRoll/pull/416) |
| `research/cr396-stage3-white-b34b` | [d04b1391](https://github.com/Markhhyu/ClearRoll/commit/d04b1391e39588f85cdba7e63745b1f98c0d4f63) | 研究 | 14 / 3 | [#418](https://github.com/Markhhyu/ClearRoll/pull/418) |
| `research/cr396-white-key-b34b` | [b2984e19](https://github.com/Markhhyu/ClearRoll/commit/b2984e19a9766ceb06504c14d029beec958efc5b) | 研究 | 14 / 9 | [#421](https://github.com/Markhhyu/ClearRoll/pull/421) |
| `research/imaging-next` | [80f4948a](https://github.com/Markhhyu/ClearRoll/commit/80f4948a133890659f41d3896f5d0146ffb386e0) | 研究 | 0 / 0 | [#314](https://github.com/Markhhyu/ClearRoll/pull/314) · 研究基线，勿整线集成 |

`research/b5-device-e41c` 的 `7c93b26a` 已是研究线祖先，保留研究来源。#416、#418、#421 记录不同阶段，先核后继试验和冲突再决定是否需要整合。#374 的旧分支保留失败证据。任何后续操作都需重新确认归属及最新引用。
