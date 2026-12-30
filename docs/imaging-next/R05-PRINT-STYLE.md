# R-05 · 目标已有放相调整时，印相风格传什么

**本轮验证的是请求里的绝对放相亮度。** 同一处理版本内，A 从 +0.25 挡选到 +0.75 挡。C、D、E 从三个不同起点出发，产品只读预览都指向 +0.75 挡，分别保留各自的曝光和白平衡。仅用起点为 0 的 C，无法发现把 +0.75 误加到目标上的错误。

[后续真机验证](R05-STYLE-PROOF.md#controls)沿用 +1.25 挡的起点，复核了一张实际 RAW 的打样与成片。误加到 +2 挡改变了小图全部像素。[片边和 EDR 实测](R05-STYLE-EDGE.md)再用保存记录核了四项联动拒绝、两组同负片复用及独立片号对照。下文保留原合成对照。

2026-12-30。按[三张试印用例](https://github.com/Markhhyu/ClearRoll/blob/4f6d289ddb7475e8c2ad298069ee879ba3e2f8db/docs/product/PHOTO-WORKFLOW-5.md#L148-L161)和[印相风格复核说明](https://github.com/Markhhyu/ClearRoll/blob/4f6d289ddb7475e8c2ad298069ee879ba3e2f8db/docs/PHOTO-FLOW.md#L21-L32)，用产品 `4f6d289d` 的真实 TypeScript 函数、[内置目录](https://github.com/Markhhyu/ClearRoll/blob/4f6d289ddb7475e8c2ad298069ee879ba3e2f8db/assets/FilmStocks/StockCatalog.json)和合成编辑记录核对。研究基线 `72e90897`。本项上限 90 分钟含复核，零实拍、零宿主、零 GPU。未改产品、未保存作品。

## 起点怎样影响判断

A、B、C 同版，A 是来源，B 有手改并隐藏。A、C 手动测光，均从 50D + 2383 开始。按[半挡步进](https://github.com/Markhhyu/ClearRoll/blob/4f6d289ddb7475e8c2ad298069ee879ba3e2f8db/desktop/src/panels/FilmTrials.tsx#L163-L173)和[采用项](https://github.com/Markhhyu/ClearRoll/blob/4f6d289ddb7475e8c2ad298069ee879ba3e2f8db/desktop/src/panels/FilmTrials.tsx#L270-L276)构造 A 已选定 50D + 2393 的记录，保留原曝光基准、旧补偿、成片曝光均为 0 EV，色温 5500 K。未点击试片或执行采用。另加 D、E 两个合成目标，仍从 50D + 2383 开始。

分别在 PV1、PV2 调用[只读范围函数](https://github.com/Markhhyu/ClearRoll/blob/4f6d289ddb7475e8c2ad298069ee879ba3e2f8db/desktop/src/shared/photoScope.ts#L27-L60)。三张时目标仅 C，扩展组目标为 C、D、E，隐藏 B 和来源 A 都不进目标。传给函数的是已知可见列表，未运行图库筛选、刷新或修订监控。以下两列误算由脚本故意构造，产品实测列是每版相同的读回结果。

| 目标 | 起点，挡 | 误用 A 的增量 +0.5 | 误加 +0.75 | 产品投影，挡 | 保留的负片基准 / 旧补偿 / 成片曝光，EV | 自定色温，K |
| --- | ---: | ---: | ---: | ---: | --- | ---: |
| C | 0 | +0.5 | +0.75 | +0.75 | +0.25 / −0.5 / +1 | 6400 |
| D | −0.5 | 0 | +0.25 | +0.75 | −0.75 / +0.5 / −0.5 | 4200 |
| E | +1.25 | +1.75 | +2 | +0.75 | −0.5 / +0.5 / +0.25 | 7100 |

**E 应下调半挡。** 两种误算都会让它继续上调。C、D 的负片基准与旧补偿相加都为 −0.25，A、E 都为 0。每项分别核对，检查合计值会漏掉串改。两版共六个内置目标对照，每个都另跑三种[普通复制](https://github.com/Markhhyu/ClearRoll/blob/4f6d289ddb7475e8c2ad298069ee879ba3e2f8db/desktop/src/shared/clipboard.ts#L51-L93)。默认组连四项保留值都换成 A 的，单选胶片相纸遗漏放相亮度，加入曝光后又覆盖负片基准和旧补偿。维持普通复制语义，未重复[产品已有穷举](https://github.com/Markhhyu/ClearRoll/blob/4f6d289ddb7475e8c2ad298069ee879ba3e2f8db/desktop/src/shared/printStyle.test.ts#L26-L48)。

## 实际比较了哪些值

1. [投影](https://github.com/Markhhyu/ClearRoll/blob/4f6d289ddb7475e8c2ad298069ee879ba3e2f8db/desktop/src/shared/recipeProjection.ts#L203-L209)只准改 `params.filmStock`、`params.printStock`、`params.printBrightnessStops` 和材料依赖 `packs.film`、`packs.print`。对[顶层与当前版本](https://github.com/Markhhyu/ClearRoll/blob/4f6d289ddb7475e8c2ad298069ee879ba3e2f8db/desktop/src/shared/recipeProjection.ts#L231-L260)分别构造预期，逐项比完整原始对象。两层用不同滤色、预闪、构图、局部调整和后期色温，防止用顶层覆盖当前版本。非活动版本、快照、交付状态、修订、未知字段和边框依赖不变。再用同名不同标识的合成材料，每版各验一次同时带入两份包版本、一次回到内置并移除两份依赖。
2. 每版五个有效对照都核[比较结果](https://github.com/Markhhyu/ClearRoll/blob/4f6d289ddb7475e8c2ad298069ee879ba3e2f8db/desktop/src/shared/printStyle.ts#L112-L137)，只返回前后材料、放相值、处理版本和四项保留值。向已投影的副本重复投影均返回 `null`，比较的前后值相同。所有来源和目标、隐藏 B 的原始及已解码内容均与调用前一致。
3. [解析片边](https://github.com/Markhhyu/ClearRoll/blob/4f6d289ddb7475e8c2ad298069ee879ba3e2f8db/desktop/src/shared/filmEdge.ts#L114-L131)后按函数默认的 `ALL_FEATURES`（未与宿主协商能力）逐项核[完整参数](https://github.com/Markhhyu/ClearRoll/blob/4f6d289ddb7475e8c2ad298069ee879ba3e2f8db/desktop/src/shared/params.ts#L987-L1012)。[亮度换算](https://github.com/Markhhyu/ClearRoll/blob/4f6d289ddb7475e8c2ad298069ee879ba3e2f8db/desktop/src/shared/params.ts#L722-L725)为 `print_exposure = 2^(-0.75) = 0.5946035575013605`，用独立常数断言。内置对照的请求只变 `print_stock` 和 `print_exposure`，合成包对照还变 `film_stock`。两层的黄/品红偏移分别为 +0.125/−0.125、−0.25/+0.5，缩放均为 40，预闪分别为 0.02、0.01。放相挡数相同仍允许这些参数不同。
4. 用[解码请求](https://github.com/Markhhyu/ClearRoll/blob/4f6d289ddb7475e8c2ad298069ee879ba3e2f8db/desktop/src/shared/whiteBalance.ts#L123-L162)的 RAW 分支核对自定色温与色调，用[后期请求](https://github.com/Markhhyu/ClearRoll/blob/4f6d289ddb7475e8c2ad298069ee879ba3e2f8db/desktop/src/shared/adjustments.ts#L255-L281)核成片曝光、后期色温和局部调整。PV2 还保留有效的光学局部曝光参数。这里仅生成请求，不读取 RAW 或证明笔画已采样。

## 仅有投影为什么不够

每版 13 个反例均由[产品比较函数](https://github.com/Markhhyu/ClearRoll/blob/4f6d289ddb7475e8c2ad298069ee879ba3e2f8db/desktop/src/shared/printStyle.ts#L40-L137)按预期拒绝，且输入保持不变。

| 故意错配 | 每版次数 | 返回的原因 |
| --- | ---: | --- |
| 处理版本不同、直扫、来源自动测光、彩负配黑白相纸 | 4 | `version`、`process`、`manual`、`process` |
| 印片冒充负片、目录缺包、仅当前版本包过期 | 3 | `material` |
| 放相 7 挡会被限幅、当前版本与顶层负片基准冲突 | 2 | `variant` |
| 50D 和 Portra 400 双向切换，目标保留 EDR 开关但[生效值](https://github.com/Markhhyu/ClearRoll/blob/4f6d289ddb7475e8c2ad298069ee879ba3e2f8db/desktop/src/shared/params.ts#L917-L929)反转 | 2 | `edrOn`、`edrOff` |
| 仅当前版本启用片边，Portra 400 换 50D，135 文字改变或 120 方幅不再支持 | 2 | `edgeText`、`edgeFormat` |

后两组另行直接调用 `previewPrintRecipe` 都得到了副本。EDR 开关仍为真，实际请求一开一关。片边存档文字未变，解析后的文字却从 `KODAK PORTRA 400` 变为 `EASTMAN 5203`。保留 `comparePrintStyle` 这一步，遇联动要求重选。[外围读取](https://github.com/Markhhyu/ClearRoll/blob/4f6d289ddb7475e8c2ad298069ee879ba3e2f8db/desktop/src/state/styleReview.ts#L43-L106)另核保存修订、缺失记录和实际安装包。本轮只验证内存目录与版本依赖，未验证这些外围检查。

## 复验与交接

研究树根目录使用本地含产品提交的 Git 仓库、支持原生 TypeScript 和 `registerHooks` 的 Node.js，实测 Node 26.15。`$Lab` 为仓库外已建的独占本地临时目录绝对路径。按当前环境的测试互斥规则执行下列命令。

~~~powershell
node scripts/v5-quality/test_print_style.mjs $Lab
~~~

[加载器](../../scripts/v5-quality/print_style.mjs)通过 `git show` 将固定提交的模块和目录提取到新的 `print-style-*` 子目录，直接导入原代码，无须安装依赖。仅适配 JSON 导入，调用界面翻译会报错。[对照脚本](../../scripts/v5-quality/test_print_style.mjs)断言失败即退出，成功输出 `syntheticRecipesOnly` 的两版明细。子目录只含可重建的模块、目录数据、翻译资源和加载配置，交集成人统一清理。

- **P-17 / P-24** 可继续单张采用、只读试印和按上述条件逐张比较。保留现有五项投影及联动判断，避免修改普通复制或再建一套字段维护规则。
- **P-29** 仍不增加批量跟随项。`fullDelta` 只覆盖桌面准备发送的参数，[引擎接收](https://github.com/Markhhyu/ClearRoll/blob/4f6d289ddb7475e8c2ad298069ee879ba3e2f8db/engine/src/core/params.cpp#L79-L88)后仍可能按材料选用不同印相、校准和色相路径。[此前印相研究](R05-PRINT.md)及[P-44 单张复核](R05-CROSS.md#p44)不能代签本轮各目标成片。还须独立通过[恢复与写入条件](https://github.com/Markhhyu/ClearRoll/blob/4f6d289ddb7475e8c2ad298069ee879ba3e2f8db/docs/ledger/PRODUCT.md#L59-L67)。
- **后续 C** 只评估是否值得上机。本轮已能区分误加、漏传和覆盖，不再扩大复制组合。只有实际印相和成片差异会改变跟随字段的取舍时，才另核授权与预算，优先保留一个非零起点，按同一修订核对精细预览和文件。未启动真机试验。
