# 成像研究与单项回迁

[回到台账](README.md) · [研究 PR 与分支](DELIVERY.md) · [产品侧复现决定](PRODUCT.md)

历史底稿取自研究线 [80f4948a](https://github.com/Markhhyu/ClearRoll/tree/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next)，表内研究文档相对于此目录。PR 中的后续材料单列，产品改动以产品台账为准。数字均来自各项冻结版本的历史记录，本次未重跑实验。R-01 至 R-45 保留原追踪编号，R-46 起与研究线共用任务号。

<a id="v5-order"></a>

## 第五版的交接与研究顺序

<a id="independent"></a>

### 独立研发与产品采用

**2027-01-02 · 五条主线的交接。** 对照产品 `fa35d5b3` 和研究 [`d09afa74`](https://github.com/Markhhyu/ClearRoll/tree/d09afa74)。研究负责人在[研究台账](https://github.com/Markhhyu/ClearRoll/blob/research/imaging-next/docs/imaging-next/WORK.md#independent)维护假设、投入与复评，本表记录影响的产品决定。按[摄影任务](../product/PHOTO-WORKFLOW-5.md#five-checks)验收，见[产品评议](PRODUCT.md#intake)和[工程条件](QUALITY.md#toolchain)。原题的暂停、失败与限定通过只适用于原批次，重排没有新增试接、采集或发布。

| 主线 | 优先接收的证据 | 谁据此作决定，何时复评 |
| --- | --- | --- |
| RAW 成像 | S · R-13 真色、细纹和 [R-47 注入前方向保护](https://github.com/Markhhyu/ClearRoll/blob/d09afa74/docs/imaging-next/R47-GUARD.md#next)。R-09 短曝和 R-10 全幅资源分别补条件。 | P-44 核原尺寸、等亮与精确成片。R-06、R-11、R-15、R-49 先查身份和校色路径，R-12 核 DNG 黑位，R-14 交 P-43。R-16 等独立高感短板。 |
| 胶片科学 | S · R-32 先分离 50D 显影、散射和扫描。R-18～R-21 补选表来源、滤色单位与扫描对照，R-46 拆印相，R-48 挑战空间结构，R-26、R-27、R-49 隔离光谱信息损失。 | P-44 分开接收数字、实物与盲评。P-17、P-24 看换印片是否影响选择。R-08 淘汰 K，保留暗阶问题。R-05、R-07 相同条件只做必要回归。 |
| 实时暗房 | S · R-23、R-42 交 P-49，R-50 交 P-48。A · R-51 交 P-50，R-28、R-29 将首笔切底与笔刷分开。 | P-07、P-22 核最后一次意图，P-33、P-34 核总等待。R-31、R-41、R-45 仅针对真实瓶颈评缓存、分块、显存和推理常驻。R-40、R-43 原方案结束。 |
| 专业摄影工作流 | A · R-30 先做无扰动近黑归因，R-52 交 P-51，R-53 交 P-52。R-37、R-38 核主体边缘、模型来源及失效。R-22 核分组与人评，R-44 核大库读写。 | P-21、P-31、P-41 先验手动控制、发丝及多人范围。P-30、P-32 只评可拒绝的辅助建议，P-35、P-36 不扩权。P-15、P-19 核图库标记和恢复。 |
| 工程基础设施 | R-01、R-04、R-39 分开交同步、材料撤回与宿主退出证据。R-17、R-24、R-25 和 R-33 按候选补基准、第二设备、公共入口和独立撤回。 | P-38、P-42 及[质量表](QUALITY.md)先核反例。R-54 交 Q-12。P-02、Q-09～Q-11 核参数单源及跨端维护。R-02、R-03、R-34～R-36 保留产品回归。 |

**新增交接项。** 从旧研究拆出能单独改变产品决定的问题，沿用原始证据和成本。状态由产品接收人维护。

| 研究编号 | 证据入口 | 当前产品决定 |
| --- | --- | --- |
| R-50 · 完整并行解包 | [J641](https://github.com/Markhhyu/ClearRoll/blob/d09afa74/docs/imaging-next/REVISION-5.md#j641)、[#480](https://github.com/Markhhyu/ClearRoll/pull/480) | P-48 先评已验 Sony ARW 布局。36 对首图均快，但仅 6 对达到 250 ms，校验范围不缩小。 |
| R-51 · 实时加减光 | [旧设计](../superpowers/specs/2026-12-11-wp3e-optical-dodge-burn-design.md)、[首笔对照](https://github.com/Markhhyu/ClearRoll/blob/d09afa74/docs/imaging-next/PRINT-NARROW.md) | P-50 先评局部更新能否改善松手前反馈，独立验证网格精度和光学底色。 |
| R-52 · 专业显示与 HDR | [A-01、A-04、A-08](LEGACY.md) | P-51 先核目标设备、ICC 和 SDR 降级，保留默认。 |
| R-53 · 负片翻拍 | [A-05](LEGACY.md) | P-52 先核同卷实物。数字对照不能代替真实扫描。 |
| R-54 · 工具链 | [编译与诊断](https://github.com/Markhhyu/ClearRoll/blob/d09afa74/docs/imaging-next/TOOLCHAIN.md) | Q-12 先核双平台诊断，不替换 TS6 API。 |

**R-47 交接更新。** [#620](https://github.com/Markhhyu/ClearRoll/pull/620) 已合入研究线。合成解析中 56 对在颜色处理前亮度已反向，退回该组合。P-44 尚未实拍验证该候选，不能从提亮推断恢复细节。以下按日期保留早期状态。

**2027-01-02 复评。** 对照[研究线截至 #617 的四题结果](https://github.com/Markhhyu/ClearRoll/blob/9e35679b37500e0ef76b573f35896a117788ebec/docs/imaging-next/REVISION-5.md#route-order)，默认印相已有数字对照，两版暗部候选均有交界越线，极暗细线先后出现红、蓝通道反相。颗粒只保留配对诊断，校色仍缺独立实测参照。P-44 保留现有配方和验收要求，四题均未提名。按[产品排期](../product/ROADMAP-5.md#sequence)区分本批结论和方向价值，研究准备、储备和复评见[原题台账](https://github.com/Markhhyu/ClearRoll/blob/research/imaging-next/docs/imaging-next/WORK.md#next-two)。

#### 2027-01-01 起的产品接收记录（状态限各次交接时）

研究集成人在[研究台账](https://github.com/Markhhyu/ClearRoll/blob/research/imaging-next/docs/imaging-next/WORK.md#independent)维护问题、排期、预算、实验状态和复核。下表只标产品可能受影响的决定。第五版分工已随产品 [#595](https://github.com/Markhhyu/ClearRoll/pull/595) 和研究 [#594](https://github.com/Markhhyu/ClearRoll/pull/594) 合入。R-46 已交付首轮限定结论，R-47 至 R-49 仍为规划，尚无新候选交产品试接。

| 研究问题 | 产品接收什么证据 | 当前边界 |
| --- | --- | --- |
| R-46 · 50D 换印片，哪些因素影响最终颜色 | P-44 核固定负片、实际滤色和处理路径下的成片对照。P-17、P-24 再判哪些字段适合跟随 | [四组光学对照](https://github.com/Markhhyu/ClearRoll/blob/9fa0459cab9e7f58168db519f423860096025c83/docs/imaging-next/R46-PRINT.md#result)（[研究 #596](https://github.com/Markhhyu/ClearRoll/pull/596)）中，暗灰和中暖色由材料主导，[中灰](https://github.com/Markhhyu/ClearRoll/blob/research/imaging-next/docs/imaging-next/R05-PRINT-AB.md#path)的排序不能外推全图。仅合成输入，未验默认路径、实拍或人眼偏好。未提名、未采用，保留逐张确认及现有配方 |
| R-47 · 逆光人像的高光、肤色和暗部 | P-44 分别核真实细节、近黑层次和肤色副作用 | 阴影提亮不证明恢复纹理。R-09 短曝与 R-10 资源限制保留 |
| R-48 · 50D 颗粒与光晕 | P-44 分别核纹理统计、亮边扩散和人眼偏好 | [固定取样](../product/P44-BATCH-PROOF.md#ui-grain-seed)只验证复现，R-32 缺独立片卷不签物理标定 |
| R-49 · A7 IV 机身识别和跨光源校色 | 先核实际配置、关闭旁路与误识别，再看独立光源下的颜色得失 | R-06 识别未过，R-15 仍受阻，保留默认配置 |

**交接规则。** 研究交付新结论时，在对应行链接证据、受影响产品项和是否采用。产品实际试接、限制或否决时，回填研究原条目，注明构建、未验范围与重启条件。不能同步时登记原因和承接人。常规保存、导出、发布及界面回归在[产品台账](PRODUCT.md#v5-progress)维护，不新增 R-05 任务。一个试验只记一次，未提名也可以是有效研究结论。

### R-05 历史证据与产品复验

以下按各次提交保留当时的交接与待验项，现行排期见[第五版规划](../product/ROADMAP-5.md#sequence)。P-44 核成片，P-17、P-22、P-24 核[真实桌面试印](../product/PHOTO-WORKFLOW-5.md#trials)。配方正确、物理依据和真人选择分别验收。参照 R-22 的许可与独立分组，避免用调参照片证明优胜。

[第一轮回填](../product/PORTRAIT-TRIALS.md)交 [R-05](https://github.com/Markhhyu/ClearRoll/blob/research/imaging-next/docs/imaging-next/WORK.md#r05-offline)。PV1 室内 2393 的同帧输出意图对照已复现，停止重复该条件。优先核对逆光面部阴影和室内环境色会否改变实际选择，缺独立片卷不判物理优胜。[全尺寸复查](../product/PORTRAIT-TRIALS.md#native-check)已核三张 RAW 的七份同修订软打样、文件和登记。逆光 2393 加阴影后近黑减少，不能推断恢复细节。交 R-05 记录，真人选择另验。

**P-44 回填 R-05。** [同目标普通预览](../product/PORTRAIT-TRIALS.md#ordinary-display)的 100% 主画布在七份同区实测中均与成片降位相同。保留[研究基线](https://github.com/Markhhyu/ClearRoll/blob/research/imaging-next/docs/imaging-next/R05-PORTRAITS.md#native-check)和适屏残差。旧矩阵路径的偏色不作为修改胶片或暗部配方的依据。研究线另记同组结果，流畅度与真人选择分别判定。后续[松手取细节](../product/PORTRAIT-TRIALS.md#pan-release)与[切回后恢复](https://github.com/Markhhyu/ClearRoll/blob/52f75e6a854d8b05dc801a1ed23e6d51726f3d99/docs/imaging-next/R05-RAW-RETURN.md)按各自手势和终点记录。

[试印入口](../product/PORTRAIT-TRIALS.md#raw-adoption)已单独验证六个同源局部、两次采用和筛选后的保留项。回填 [R-05](https://github.com/Markhhyu/ClearRoll/blob/research/imaging-next/docs/imaging-next/WORK.md#r05-offline) 时分开列出原尺寸零差、缩览残差和真人待验项。研究交接只含汇总。

[六格快速放大](../product/PORTRAIT-TRIALS.md#zoom-memory)已把整卡低水位、前台临时池和后台原尺寸渲染分开核对。回填 [R-05 人像记录](https://github.com/Markhhyu/ClearRoll/blob/research/imaging-next/docs/imaging-next/R05-PORTRAITS.md)，只接收汇总。重复回看、切行与登记已核，未评估其他设备。

[R-05 同尺寸对照](../product/PORTRAIT-TRIALS.md#thumbnail-order)复用三种光线下的六对画布与成片。固定实时图，只换派生图滤波，均差从 4.06 到 1.38 码。取样域会影响极值。等亮亮边的局部混淆随核改变，保留原尺寸核对和真人判断。汇总回填同一份研究记录，不调整配方。

**P-44 → R-05 · [颗粒与相纸眩光](../product/PORTRAIT-TRIALS.md#grain-glare)。** 合成同图的开关对照已覆盖单张前台导出。[研究记录](https://github.com/Markhhyu/ClearRoll/blob/research/imaging-next/docs/imaging-next/R05-PORTRAITS.md)另列随机数取用顺序与分层验证。没有真人偏好或物理标定结论。

**先决定是否要改成像，再固定风格字段。** [研究线](https://github.com/Markhhyu/ClearRoll/blob/research/imaging-next/docs/imaging-next/REVISION-5.md#intake)先核 R-10 资源、获准输入和参考。R-05 交 P-44 的结论必须写明最后一致和首次稳定分歧的阶段，或说明预期变换、未见分歧、不可比的条件。分别交解码、胶片与印相、显示或导出负责人。只评估有证据的那一段，允许保留现状。材料切版有疑点时，受影响组合先比独立冷开，不据此否定内置材料。

P-44 按[单张任务](../product/PHOTO-WORKFLOW-5.md#single)复验后，P-17、P-24 才能把已验证的效果作为 P-29 的依据。P-26 至 P-28 的存储与恢复不等画质结论。缺证时保留只读流程。旧作回放与迁移按[本阶段范围](../product/ROADMAP-5.md#scope)暂缓，历史失败和技术撤回仍保留。

**2026-12-31 · [研究台账](https://github.com/Markhhyu/ClearRoll/blob/research/imaging-next/docs/imaging-next/WORK.md#r05-offline)交接。** 研究 [#517](https://github.com/Markhhyu/ClearRoll/pull/517) 分开比较材料与默认滤色。[单张换印片](https://github.com/Markhhyu/ClearRoll/blob/6fcb0218b60bbeb69ea80f2e222343d41794dc40/docs/imaging-next/R05-STYLE-PROOF.md)把 50D 目标从 2383、+1.25 挡改到 2393、+0.75 挡，保留曝光和白平衡。漏传或误加亮度仍能通过同一错误配方的打样与文件对照，故先验实际字段。[片边对照](https://github.com/Markhhyu/ClearRoll/blob/6fcb0218b60bbeb69ea80f2e222343d41794dc40/docs/imaging-next/R05-STYLE-EDGE.md)另核两种构图及换负片时的联动冲突。仅一张实拍目标，不能签收真人偏好或整组跟随。

<a id="storage"></a>

**恢复交 P-26 至 P-28。** [三张中断](https://github.com/Markhhyu/ClearRoll/blob/6fcb0218b60bbeb69ea80f2e222343d41794dc40/docs/imaging-next/R05-STYLE-BATCH.md)主批与补批共 15 次中断、62 次重复请求零新增写入。SQLite 能证明同一事务的库内提交，无法单凭这一点确认旁车。[#522](https://github.com/Markhhyu/ClearRoll/pull/522)、[#523](https://github.com/Markhhyu/ClearRoll/pull/523) 另验争写和队列，[#526](https://github.com/Markhhyu/ClearRoll/pull/526) 回填正常关窗，[#527](https://github.com/Markhhyu/ClearRoll/pull/527) 至 [#531 草稿确认](https://github.com/Markhhyu/ClearRoll/blob/6fcb0218b60bbeb69ea80f2e222343d41794dc40/docs/imaging-next/R05-DRAFT-DECISION.md)分出预览、松手、撤销和取消。提交前强停仍可能丢失最后输入。产品补验真实编辑器接管、历史留存和条件撤销，未知结果先核实，不自动重写。

**P-13 回填 R-05。** [同路径恢复](../product/PHOTO-WORKFLOW-5.md#post-restore)发现可选状态恢复后封面仍会改变。由[研究线交付记录](https://github.com/Markhhyu/ClearRoll/blob/research/imaging-next/docs/imaging-next/R05-STYLE-EXIT.md)承接，区分项目的当前回执和存档。合成成片仅用于核对归属，画质与胶片观感仍按实拍验收。

**P-12、P-13 → R-05 · 2027-01-01。** [产品单张导出中断](../product/PHOTO-WORKFLOW-5.md#export-interruption)保留人工核对提示。文件发布、写入回执和登记提交分别核验，原进程的登记凭证不能由提示重建。回填[退出研究记录](https://github.com/Markhhyu/ClearRoll/blob/research/imaging-next/docs/imaging-next/R05-STYLE-EXIT.md)。未引入跨进程补写或自动补登。

**多张导出 → R-05。** [三张实测](../product/PHOTO-WORKFLOW-5.md#batch-interruption)分别核对已回执、未确认与未派发。双通道能在 B 未回执时先完成 C。回填接在[研究 #565](https://github.com/Markhhyu/ClearRoll/pull/565)之后，由研究侧[退出记录](https://github.com/Markhhyu/ClearRoll/blob/research/imaging-next/docs/imaging-next/R05-STYLE-EXIT.md)承接。未将提示当作登记权限。

**P-13 回填 R-05。** [编辑时换版](../product/PHOTO-WORKFLOW-5.md#post-conflict)暴露出拒绝写入后封面错位的问题。由[研究线退出记录](https://github.com/Markhhyu/ClearRoll/blob/research/imaging-next/docs/imaging-next/R05-STYLE-EXIT.md)承接。合成样本只验证交付归属，不评定画质或胶片观感。

**P-13 回填 R-05。** [草稿渠道并发](../product/PHOTO-WORKFLOW-5.md#post-channel)用相同成片检查文案、次序与发布标记，结果回填[研究线实测记录](https://github.com/Markhhyu/ClearRoll/blob/research/imaging-next/docs/imaging-next/R05-STYLE-EXIT.md)。不扩大交付及发布权限。 [组合补验](../product/PHOTO-WORKFLOW-5.md#post-restore-channel)另核暂不可用封面复位后与另一渠道更新共存。

**P-12、P-13 → R-05 · 换件与部分登记。** [三张换件对照](../product/PHOTO-WORKFLOW-5.md#registration-swap)分别核对写入回执、项目记录和可用成片。研究侧由[退出与恢复记录](https://github.com/Markhhyu/ClearRoll/blob/research/imaging-next/docs/imaging-next/R05-STYLE-EXIT.md)承接本次独立验证。批量套用权限不变，自动补登仍未开放。

**调度交 P-07、P-22。** [#532](https://github.com/Markhhyu/ClearRoll/pull/532) 至 [#536](https://github.com/Markhhyu/ClearRoll/pull/536) 定位撤销再拖时整次预览漏更。[高清暂缓](https://github.com/Markhhyu/ClearRoll/blob/6fcb0218b60bbeb69ea80f2e222343d41794dc40/docs/imaging-next/R05-DRAG-HOLD.md#decision)仅在合成色卡改善本组漏更，完整时间改善方向不一，慢切图仍可能重启旧任务，未回迁。停止同条件复跑。只有常用流程出现可复现阻塞、明确影响采用决定的新证据或安全反例时再评，累计同题投入。不能占用画质验证的优先顺序。

**P-28 → R-05 · [撤销稿与另一入口](../product/PHOTO-WORKFLOW-5.md#close-conflict)。** 同片冲突保护外部正式修订和当前会话内的撤销稿。预设仅核调色，强停不恢复内存稿。回填[退出研究记录](https://github.com/Markhhyu/ClearRoll/blob/research/imaging-next/docs/imaging-next/R05-STYLE-EXIT.md)，不扩大组写范围。

**此前交接。** 核至产品 [f61935cd](https://github.com/Markhhyu/ClearRoll/tree/f61935cdc31f29ecd624aa44f25d4b7a1991b729) 与[研究 0c0335da](https://github.com/Markhhyu/ClearRoll/blob/0c0335dae53ee8bfd4ffd7e8006c7a96bc0931d9/docs/imaging-next/REVISION-5.md#intake)。[六项验证 #480](https://github.com/Markhhyu/ClearRoll/blob/0c6a503970112ce47ad566fb434d2c257ecc9fd5/docs/imaging-next/DECISION-STUDY.md)中的反例已交[产品主线](PRODUCT.md#v5-progress)。拒绝编辑后恢复见 [#483](https://github.com/Markhhyu/ClearRoll/pull/483)，构图见 P-39，文件归属见 P-13。产品负责剩余缺口和[宿主异常](QUALITY.md#host-exits)。研究保留原对照，不重复扩样。三张试印和印相比较只读，不能代替色彩验证或放行组写。

**R-05 → P-26、P-28 · 2026-12-31。** [研究 #524](https://github.com/Markhhyu/ClearRoll/pull/524) 已合入研究线。保存结束回调中的新编辑能被正常退出丢掉。[产品关窗复验](../product/PHOTO-WORKFLOW-5.md#window-close)在 Windows RAW 上重现并保住了最后一笔。研究中的[分段草稿登记](https://github.com/Markhhyu/ClearRoll/blob/5e0360f37bfdb4dd4399f1b32a85ef1cfdf85bcf/docs/imaging-next/R05-STYLE-EXIT.md#storage)仍是候选。强停时没有登记的输入不保证能找回，不能据此放行组写。

**P-28 → R-05 · [撤销与迟到回执](../product/PHOTO-WORKFLOW-5.md#undo-save)。** 暂挂回执只推进当前作品的写入依据。撤销回到同样字节仍有新修订。退出边界按正式替换判断，回填[中断研究](https://github.com/Markhhyu/ClearRoll/blob/research/imaging-next/docs/imaging-next/R05-STYLE-EXIT.md)。未扩大整组撤销或恢复范围。

**P-28 → R-05 · 连续编辑。** [三张 Windows 实测](../product/PHOTO-WORKFLOW-5.md#edit-chain)按每张正式旁车恢复。目录可核对项目、照片及配方索引，不能单凭「已修改」确认手调。回填[退出研究记录](https://github.com/Markhhyu/ClearRoll/blob/research/imaging-next/docs/imaging-next/R05-STYLE-EXIT.md)。维持整组接管与有条件撤销的独立门槛。

**P-28 → R-05 · 2027-01-01。** [产品多入口复核](../product/PHOTO-WORKFLOW-5.md#multi-editor)区分只读、同值重写、版本冲突和旧路径误报。同步到[研究退出记录](https://github.com/Markhhyu/ClearRoll/blob/research/imaging-next/docs/imaging-next/R05-STYLE-EXIT.md)。当前稿、显式保存的预设和已确认作品分别核对。未增加持久化草稿或组写入口。

**P-28 → R-05 · 2027-01-01。** [试印和导出归属](../product/PHOTO-WORKFLOW-5.md#export-conflict)已区分窗口预览、作品确认与文件写入。回填[研究记录](https://github.com/Markhhyu/ClearRoll/blob/research/imaging-next/docs/imaging-next/R05-STYLE-EXIT.md)，固定颗粒对照仅用隔离副本。组写、断电和未存稿恢复不在本次验收内。

**P-28 → R-05 · [导出任务捕获后](../product/PHOTO-WORKFLOW-5.md#export-queue)。** 单张已捕获任务沿用原配方。失败后重新提交必须再核对当前照片。文件、正式手调和结果摘要分开验收，摘要无法唯一标识修订。回填[研究记录](https://github.com/Markhhyu/ClearRoll/blob/research/imaging-next/docs/imaging-next/R05-STYLE-EXIT.md)，不外推多张接管。

**P-28 → R-05 · 切图。** [实测与回执](../product/PHOTO-WORKFLOW-5.md#switch-save)分别核对缩略图选框、编辑器、保存凭据与实际文件。主线失败后的提示和候选结果分开登记。回填[退出研究记录](https://github.com/Markhhyu/ClearRoll/blob/research/imaging-next/docs/imaging-next/R05-STYLE-EXIT.md)，不改变草稿、接管和组写的验收条件。

**P-28 → R-05 · 2027-01-01。** [单张产品强停](../product/PHOTO-WORKFLOW-5.md#edit-interruption)复验文件写入前、临时写入中、替换后未回执和已确认再编辑。修复临时文件名复用阻断保存。回填[退出研究记录](https://github.com/Markhhyu/ClearRoll/blob/research/imaging-next/docs/imaging-next/R05-STYLE-EXIT.md)。产品仍按正式旁车重开，未引入草稿数据库，未扩大多张写入。

**P-28 → R-05 · [真实拒写与退出](../product/PHOTO-WORKFLOW-5.md#close-undo)。** 分别核对警告、阻止退出、重试凭据、重开与编辑器可用性。强停只恢复此前正式版本。回填[退出研究](https://github.com/Markhhyu/ClearRoll/blob/research/imaging-next/docs/imaging-next/R05-STYLE-EXIT.md)，未扩大组写。

**P-44 → R-05 · [先打样还是先导出](../product/P44-PROOF.md#proof-order)。** 已核单张同会话交付。印相缓存与预取源图分开核对，跨路线颗粒变化留在[研究记录](https://github.com/Markhhyu/ClearRoll/blob/research/imaging-next/docs/imaging-next/R05-STYLE-PROOF.md)中，未改默认取样。

**R-05 → P-44 · 2026-12-30。** [#514](https://github.com/Markhhyu/ClearRoll/pull/514) 已合入研究线。[六组交叉](https://github.com/Markhhyu/ClearRoll/blob/e2a61a0b89c263b010ff91959d13fb1e6df90050/docs/imaging-next/R05-CROSS.md#quiet)确认 PV1 半幅 50D + 2383 在目标矩阵后、色域压缩前一致，普通预览跳过、文件执行 CAM16-UCS 色域压缩。交换和撤回均符合预期。[P-44 桌面复验](../product/P44-PROOF.md)在产品 `f0da6213` 以全源缩图另验导出页。TIFF 同尺寸降至显示精度后零差，JPEG Q95 差异可由编码复现。保留默认，结束此项。其他配方、原尺寸输出和观感仍缺证。

<a id="pool-grain"></a>

**P-44 → R-05 · 2027-01-01。** [后台颗粒复核](../product/P44-BATCH-PROOF.md)把[单会话证据](https://github.com/Markhhyu/ClearRoll/pull/589)拓展到独立批量宿主。按每条新管线的共同初值预测，精确复现默认组 24 个文件。不能由此推断不同照片调用了同一份作品。[界面固定与恢复默认](../product/P44-BATCH-PROOF.md#ui-grain-seed)另核五次手调、八帧打样和六件后台交付。研究线在 [R-05 交接](https://github.com/Markhhyu/ClearRoll/blob/research/imaging-next/docs/imaging-next/WORK.md#r05-offline)另提记录，互链见本轮两份 PR。

**第一轮补记。** [R-05 半幅实拍](https://github.com/Markhhyu/ClearRoll/blob/c754e91d3c2d096e85da3302103483c1941d54b4/docs/imaging-next/R05-HALF.md)两批均停在空载准入。首批 PV1 在三种配方下的软打样与同目标量化文件一致，普通预览与文件有差；PV2 尚未启动。当时待核输出变换，后续只解决了上面这一格。稳定时段、资源与预算不具备时不继续开批，保留全幅阻断。

出现新差异时才核 [R-05 同帧首差](https://github.com/Markhhyu/ClearRoll/blob/research/imaging-next/docs/imaging-next/REVISION-5.md#quality)能否比较。准入受阻就记录缺项，不自动加测桌面架构或曝光插值。截尾解包与本机线程数微调停止。[完整并行解包](https://github.com/Markhhyu/ClearRoll/blob/research/imaging-next/docs/imaging-next/REVISION-5.md#j641)交 P-48 评议已验范围，有新布局证据或实际取消阻塞才重开解包实验。旧方案的停批条件仍有效，重开旧批须核新依据、原授权和独立复核。这里不新增实测或移植授权。

以下记录依据 [第四版](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/REVISION-4.md)及当时的实验记录。第一、二轮已完成限定验证。第三轮的换版阻塞见 R-04，机身身份见 R-06。另见 [#459](https://github.com/Markhhyu/ClearRoll/pull/459)，`d8c41249` 为设计，[`6cd330c6` 的 F01 对照](https://github.com/Markhhyu/ClearRoll/blob/6cd330c6/scripts/camera-redecode/README.md#L3)已登记单个合成机型的宿主试验。整套 C1 仍未通过。当时每轮只占一个主要研究时段，按两轮同一阻塞、预算耗尽或两次双周无新判别证据暂停。现行排期看[第五版](../product/ROADMAP-5.md#sequence)，原批次限制与负结果保留。

## 正确性排查与 RAW 画质

**R-05、R-06 的现行用例。** 下表保留原批次口径和停止原因。第五版新任务用当前构建新建的作品和同版保存副本核对冷开、切换、重开、打样与文件，取代 R-05 原定的新旧作品对照。PV1、PV2 按实际路径和反例需要选取。R-06 的配方对照指关闭候选后恢复当前基线。两项均不要求历史作品回放。

研究设备按[本轮安排](https://github.com/Markhhyu/ClearRoll/blob/research/imaging-next/docs/imaging-next/REVISION-5.md#intake)使用。先查在途记录，停批后须满足原重启条件。半幅、全幅分别核对，失败批次不得拼接。

| 编号 | 目标 | 状态 | 证据 | 下一步与通过条件 |
| --- | --- | --- | --- | --- |
| R-01 | Vulkan 清零同步 | 限定复现，结束采集 | [#338](https://github.com/Markhhyu/ClearRoll/pull/338) [#387](https://github.com/Markhhyu/ClearRoll/pull/387) [#438](https://github.com/Markhhyu/ClearRoll/pull/438)，[WORK.md:3–5](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/WORK.md#L3) | `86eddf40` Linux 软件 Vulkan 1.2 四格冲突 1/0/0/0。仅单项评议，另验真实设备、1.0、当前修订重开、取消、导出与撤回。 |
| R-02 | 构图后复用错帧 | 产品 P-39 已分项修复 | [#484](https://github.com/Markhhyu/ClearRoll/pull/484) · [#349](https://github.com/Markhhyu/ClearRoll/pull/349) [#351](https://github.com/Markhhyu/ClearRoll/pull/351) [#352](https://github.com/Markhhyu/ClearRoll/pull/352) [#391](https://github.com/Markhhyu/ClearRoll/pull/391) [#447](https://github.com/Markhhyu/ClearRoll/pull/447)，[BOARD.md:9](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/BOARD.md#L9)，[WORK.md:11–13](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/WORK.md#L11) | `c03f20d3` 默认调度下，单改键使翻转、平移差异 2037、1033 像素归零，撤回复现。产品另验翻转、平移的实时预览和 TIFF16，四项差异归零，指定运行中取消已验。带片边路径和物理上屏分开核。 |
| R-03 | 冷开首帧网格 | 产品 P-39 已分项修复 | [#486](https://github.com/Markhhyu/ClearRoll/pull/486) [#487](https://github.com/Markhhyu/ClearRoll/pull/487) · [#447](https://github.com/Markhhyu/ClearRoll/pull/447)，[M-COMPOSITION-R4.md:5–31](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/M-COMPOSITION-R4.md#L5) | 仅改网格使 3855 个差异像素归零，缓存键无法解决。产品另核带片边首帧和当前作品取景，保留各自的撤回与重开对照。 |
| R-04 | 同名材料换版 | 撤回复验受阻，暂停 | [#404](https://github.com/Markhhyu/ClearRoll/pull/404) [#416](https://github.com/Markhhyu/ClearRoll/pull/416) [#418](https://github.com/Markhhyu/ClearRoll/pull/418) [#421](https://github.com/Markhhyu/ClearRoll/pull/421) [#457](https://github.com/Markhhyu/ClearRoll/pull/457)，[REVISION-4.md:41–51](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/REVISION-4.md#L41) | 旧合成对照消除 12 份偏差，36 份不变。桌面换版中步已消除偏差，撤回构建对象摘要不同，未采到撤回帧。两批已用尽。先证明洁净重建可重复，保留安装、固定引用、驻留、换回与冷开对照要求。 |
| R-05 | RAW-01 同帧首差与印相 | [PV1 单格已定位](#v5-order)，全幅受限，三光线已核指定 PV1 画面，偏好待验 | [P-44 反馈](../product/P44-PROOF.md) · [#379](https://github.com/Markhhyu/ClearRoll/pull/379) [#380](https://github.com/Markhhyu/ClearRoll/pull/380) [#381](https://github.com/Markhhyu/ClearRoll/pull/381) [#382](https://github.com/Markhhyu/ClearRoll/pull/382) [#438](https://github.com/Markhhyu/ClearRoll/pull/438) [#457](https://github.com/Markhhyu/ClearRoll/pull/457) [#459](https://github.com/Markhhyu/ClearRoll/pull/459)，[RAW01-R4.md:3–33](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/RAW01-R4.md#L3) | 先核主流微单样片许可、R-10 资源余量严格为正及实际生效路径。当前作品与重开、PV1/PV2、默认、无胶片、50D + 2383 与 2393 分列。对齐帧、尺度和输出变换，定位首个可重复差异。预期变换已解释则结束。缺证即停，数值、实物还原与偏好分别判断。 |
| R-06 | RAW-05 与 C1 机身身份 | C 限定签收，C1 未过 | [#388](https://github.com/Markhhyu/ClearRoll/pull/388) [#457](https://github.com/Markhhyu/ClearRoll/pull/457) [#459](https://github.com/Markhhyu/ClearRoll/pull/459)，[BOARD.md:37–41](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/BOARD.md#L37) | 历史 CPU 13 个应拒项误认 12 个，GPU 批作废。合并两份静态用例清单，分开核升档、换句柄与导出提示。别名全中、误命中为零、关闭旁路与旧配方不变。 |
| R-07 | RAW-02 桌面与成片对照 | 仅限已见样本 | [#383](https://github.com/Markhhyu/ClearRoll/pull/383) [#384](https://github.com/Markhhyu/ClearRoll/pull/384) [#385](https://github.com/Markhhyu/ClearRoll/pull/385) [#386](https://github.com/Markhhyu/ClearRoll/pull/386)，[BOARD.md:23–33,43–47](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/BOARD.md#L23) | 36 份 Default 原生观察视场不齐，不能排名。复用分段结果，另核吸管、原图缓存、数字中间片及半格，先确认首差。 |
| R-08 | RAW-02H–L 暗阶反转 | 已否决当前候选 | [BOARD.md:17–25](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/BOARD.md#L17) | 表身份已核，I 新增 89 项超限、J 约束冲突、K/L 暴露新增误差。保留原表和格内回落反例，不扩大该候选。 |
| R-09 | RAW-03 高光恢复 | 等独立短曝组 | [#386](https://github.com/Markhhyu/ClearRoll/pull/386) [#398](https://github.com/Markhhyu/ClearRoll/pull/398)，[BOARD.md:31–35](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/BOARD.md#L31)，[REVISION-4.md:65,73](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/REVISION-4.md#L65) | 合成题 24 项判定全对。停止筛查 918 对同快门输入。等独立包围组，核配准、运动、剪切、有效分母和重复误差。 |
| R-10 | CR396 输入与全幅资源 | 合成复验通过，实测阻断 | [#406](https://github.com/Markhhyu/ClearRoll/pull/406)，[BOARD.md:13–15](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/BOARD.md#L13) | 108、28、36 项通过，原版全幅四格均未准入。等授权、独立组、排空与资源余量复核，旧预算不得借用。 |
| R-11 | RAW-04 校色与解码 | 合成限定，未提名 | [#392](https://github.com/Markhhyu/ClearRoll/pull/392)，[RAW04-B1.md:3–5](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/RAW04-B1.md#L3)，[RAW-QUALITY-V3.md:42–52](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/RAW-QUALITY-V3.md#L42) | 启用外部表同时切换 RCD 与 AHD 路径。固定相同 CPU 路径单验校色，另报实际开关总差。 |
| R-12 | DNG 有效区与空间黑位 | 暂停扩测 | [#425](https://github.com/Markhhyu/ClearRoll/pull/425)，[REVISION-4.md:66](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/REVISION-4.md#L66) | 合成错位 24/80 降至 0/80，保留黑位与 CFA 独立回归。待实际主流机型受影响且原点与所选帧同源可核。 |
| R-13 | RAW-06、RAW-07、RAW-09 去边、去噪、重建与锐化 | 旧批结束，S 级准备 | [#399](https://github.com/Markhhyu/ClearRoll/pull/399)，[REVISION-3.md:30](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/REVISION-3.md#L30)，[REVISION-4.md:68](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/REVISION-4.md#L68) | 保留真洋红细线、无噪纹理损失与扫描锐化新增 5 个零值。接缝仅限定通过。先在当前链复核[合成反例](https://github.com/Markhhyu/ClearRoll/blob/d09afa74/docs/imaging-next/RAW06-B2.md)，分离重建、降噪、去边与提亮。 |
| R-14 | RAW-08 镜头坐标 | 保留失败，A 级路径复核 | [#402](https://github.com/Markhhyu/ClearRoll/pull/402)，[REVISION-3.md:33](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/REVISION-3.md#L33) | 抽查 CPU 累加误差超 0.05 像素，离线直算消除抽查超限。等实际路径确认后比 Vulkan、边界、同版重开和成片。 |
| R-15 | C2、C3、RAW-10 跨光源与成片 | 等依赖 | [WORK.md:140–142](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/WORK.md#L140)，[RAW-QUALITY-V3.md:38](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/RAW-QUALITY-V3.md#L38) | C2 等 C1、S1。C3 等 C2、A3 和独立实拍组。叠加光谱重建另过 S4，用另一未见组比较四臂。 |
| R-16 | RAW-11、RAW-12 联合 AI 与扩展覆盖 | A 级储备 | [RAW-QUALITY-V3.md:39–40](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/RAW-QUALITY-V3.md#L39) | 独立高感组证实传统方案短板后，先比等成本方案，核许可、虚构细节及回退。跨机身、镜头、设备分别留出。 |

## 原 29 项工作包与逐路线签收

原编号和依赖见 [WORK.md](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/WORK.md#L121-L155)。C1–C3 见 R-06、R-15。原总表的“当前均未签收”早于 [看板](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/BOARD.md) 后续记录。C、P、S、G 各有严格限定的探索签收。A、L、D、V 未见放行记录。RAW 输入诊断单列，不赋予 V1 资格。

| 编号 | 目标 | 状态 | 证据 | 下一步与通过条件 |
| --- | --- | --- | --- | --- |
| R-17 | B0、B1 基准与旧模式 | 部分通过 | [BOARD.md:77–88](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/BOARD.md#L77)，[WORK.md:127–128,215](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/WORK.md#L127) | 双构建、七组材料及三张 RAW 回放有记录。新版本重新绑定清单，另核当前新建、另存、重开、打样及 TIFF16。 |
| R-18 | B2 历史四项失败 | 原九项中五过四未过 | [BOARD.md:85,117–126,133–141](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/BOARD.md#L85) | 镜头仍需点径、离轴距离和通道位移对照，保留八个无越界亮点。其余三项见 R-19 至 R-21。 |
| R-19 | B2 材料目录和双槽选表 | 数值读回通过，来源未签 | [#375](https://github.com/Markhhyu/ClearRoll/pull/375) [#376](https://github.com/Markhhyu/ClearRoll/pull/376) [#403](https://github.com/Markhhyu/ClearRoll/pull/403)，[REVISION-3.md:34](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/REVISION-3.md#L34) | 11 对材料 22 槽一致。核生产烘焙来源、异常目录、换行与实际损坏，保留旧表及错表负例。 |
| R-20 | B2 滤色头 | 三对原判据未过，暂停 | [#400](https://github.com/Markhhyu/ClearRoll/pull/400)，[BOARD.md:123](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/BOARD.md#L123)，[REVISION-3.md:31](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/REVISION-3.md#L31) | 同填 +0.4 在原生和桌面分别为 0.4 和 16 CC。等物理单位、零点与实物对照，按原阈值复核多曝光。 |
| R-21 | B2 扫描光 | 暂停 | [#401](https://github.com/Markhhyu/ClearRoll/pull/401)，[REVISION-3.md:32](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/REVISION-3.md#L32) | 灰片最大响应 89 码低于 132。分开核积分、图案敏感性及实物参照，复核日志、帧头和回放绑定。 |
| R-22 | B3 许可、分组、封存与盲评 | 工具已验，[真人盲评](../product/PHOTO-WORKFLOW-5.md#trials)来源待核 | [#329](https://github.com/Markhhyu/ClearRoll/pull/329) [#343](https://github.com/Markhhyu/ClearRoll/pull/343) [#346](https://github.com/Markhhyu/ClearRoll/pull/346)，[BOARD.md:95–115](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/BOARD.md#L95) | 复用合成分层、跨路线去重和预检。S3、C3 单项及组合、D3 分别盘点独立组。A 的历史旧作缺口留档，本轮改核当前副本。L 缺事件，P 和 V2 缺观察者证据。 |
| R-23 | B4 桌面等待与资源 | S 级准备，原计时不能拆分归因 | [#315](https://github.com/Markhhyu/ClearRoll/pull/315) [#316](https://github.com/Markhhyu/ClearRoll/pull/316) [#317](https://github.com/Markhhyu/ClearRoll/pull/317) [#320](https://github.com/Markhhyu/ClearRoll/pull/320) [#334](https://github.com/Markhhyu/ClearRoll/pull/334)，[BOARD.md:362–373](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/BOARD.md#L362)，[WORK.md:213](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/WORK.md#L213) | 131 帧只确认既有端点。补排队、复制、桥接到正确全帧的测点和独立批次，报告 P50、P95、峰值、取消及排空。 |
| R-24 | B5 逐路线签收与跨设备 | 部分限定，暂停扩测 | [#342](https://github.com/Markhhyu/ClearRoll/pull/342) [#373](https://github.com/Markhhyu/ClearRoll/pull/373)，[BOARD.md:88–93,343–360](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/BOARD.md#L88)，[WORK.md:179–194](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/WORK.md#L179) | 预检只查结构。每项须独立核 B1–B4、错误对照、权限和版本。跨设备等第二设备同构建、驱动与重放证据。 |
| R-25 | A1、A2、A3 旧链与公共入口 | 等具体接入需求与当前基线证据 | [WORK.md:133–135,185,217](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/WORK.md#L133) | 按[研究台账](https://github.com/Markhhyu/ClearRoll/blob/research/imaging-next/docs/imaging-next/WORK.md#route-signoff)核当前副本、模型身份与撤回。A 线签收后依次验 Hanatos 等价封装、能力与失效、切换及恢复。混用模型立即停。C3、L2 试接须先过 A3。 |
| R-26 | S1、S2 光谱积分与去窗 | S1 限定通过，去窗结束 | [#397](https://github.com/Markhhyu/ClearRoll/pull/397)，[BOARD.md:69–71](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/BOARD.md#L69)，[REVISION-3.md:28](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/REVISION-3.md#L28) | 原表回注与独立模拟已验。去窗 N 误差从 0.1930 升至 0.2484 EV，保留 H。等可区分机制的独立材料。 |
| R-27 | S3、S4 光谱筛选与 GPU | 等独立组 | [WORK.md:136–139](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/WORK.md#L136)，[REVISION-2.md:27–30](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/REVISION-2.md#L27) | S2 后仅用未参与调参的验证组，最多提名一个。S4 等 S3、A3，核 1.0/1.2 误差、显存与回退。 |
| R-28 | P1 光学底色与首笔 | 限定通过，扩展批作废 | [#395](https://github.com/Markhhyu/ClearRoll/pull/395)，[BOARD.md:61–67](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/BOARD.md#L61) | 50D+2383 限定裁框中两笔相对活动零图，远场均不变。扩展批显存超线，等稳定环境或新方法后另开完整批。 |
| R-29 | P2、P3 印相选择 | 未放行 | [WORK.md:143–145,211](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/WORK.md#L143)，[REVISION-2.md:35–37](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/REVISION-2.md#L35) | 先证实用户困扰和切换接受度。P2 评显式光学与可撤回性，P3 验查表底色、0 EV 与连续性，按需求择项。 |
| R-30 | G1、G2 近黑蓝紫跳变 | G1 限定，A 级准备无扰动定位，G2 暂停 | [#390](https://github.com/Markhhyu/ClearRoll/pull/390)，[BOARD.md:504–513](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/BOARD.md#L504) | 近邻蓝通道跳变 566 码，插桩改变 14319 个位置，整批拒收。等原始位模式及不扰动的首差定位。 |
| R-31 | L1、L2 坐标与整机缓存 | 暂缓 | [BOARD.md:134–137](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/BOARD.md#L134)，[WORK.md:148–149,190](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/WORK.md#L148) | 等真实换片事件与 B4 计时。L1 核表字节、并发淘汰和频度。L2 等 L1、A3，再验整机尾延迟与恢复。 |
| R-32 | D1、D2、D3 材料物理标定 | S 级准备[分离对照](../../engine/tests/VISION3-DIR-SPLIT-P1C.md)，实物等独立片卷，[观感另验](../product/PHOTO-WORKFLOW-5.md#trials) | [WORK.md:150–152,191](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/WORK.md#L150)，[README.md:75](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/README.md#L75) | 分片种取显影工艺与实测来源，单验颗粒、光晕、MTF。等独立片卷再与 WP-3J 协调扫描和印相实证。 |
| R-33 | V1、V2、V3 产品采用 | 无已提名候选 | [#314](https://github.com/Markhhyu/ClearRoll/pull/314) [#433](https://github.com/Markhhyu/ClearRoll/pull/433)，[WORK.md:163–175](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/WORK.md#L163)，[MCP-BOUNDARY.md:29–34](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/MCP-BOUNDARY.md#L29) | 逐项签收后 V1 验开关、资源不足及撤回，V2 独立新构建真机复核，V3 出最小清单。产品另行确认，禁止整线合入。 |

## 交还产品的回归与技术选型

下列历史反例由产品线按最新提交核对。同一缺陷只在产品台账派一次，保留原实验与撤回依据。旧结果不能推断当前产品发生率。

| 编号 | 目标 | 状态 | 证据 | 下一步与通过条件 |
| --- | --- | --- | --- | --- |
| R-34 | M-Q1–Q3 迟到配光与保存 | 转产品回归 | [#389](https://github.com/Markhhyu/ClearRoll/pull/389) [#405](https://github.com/Markhhyu/ClearRoll/pull/405) [#411](https://github.com/Markhhyu/ClearRoll/pull/411) [#422](https://github.com/Markhhyu/ClearRoll/pull/422)，[M-GUARD.md:3–5](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/M-GUARD.md#L3)，[M-SAVE.md:3](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/M-SAVE.md#L3) | 受控回放错误落盘 9→0。[#405](https://github.com/Markhhyu/ClearRoll/pull/405) 的保护经 `04376afd` 随 [#422](https://github.com/Markhhyu/ClearRoll/pull/422) 集成。核切图、来回切换、同一写者迟交和多进程重开。 |
| R-35 | M-Q4、Q5、Q7 配方归属与字段 | 转产品回归 | [#389](https://github.com/Markhhyu/ClearRoll/pull/389)，[M-OWNERSHIP.md:3](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/M-OWNERSHIP.md#L3)，[M-FIELDS.md:3](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/M-FIELDS.md#L3)，[M-PROJECTION.md:3](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/M-PROJECTION.md#L3) | 旧主线仅改前端后 50 例仍有 2 次覆盖。用当前产品重放未开目标、兄弟变体、未知字段和竞争写入，要求零误写。 |
| R-36 | M-Q6、Q6b 版本拒绝与排队快照 | 转产品回归 | [M-PV2.md:3](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/M-PV2.md#L3)，[M-DISPATCH.md:3](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/M-DISPATCH.md#L3) | 历史合成拒绝后重试仍失败，旧任务保留原标记。核兼容性、完整重提、拒绝时文件不变与排队逐项校验。 |
| R-37 | 主体修整 CPU 与 GPU 局部性 | 限定复验，暂停扩展 | [#354](https://github.com/Markhhyu/ClearRoll/pull/354) [#358](https://github.com/Markhhyu/ClearRoll/pull/358) [#360](https://github.com/Markhhyu/ClearRoll/pull/360) [#361](https://github.com/Markhhyu/ClearRoll/pull/361) [#393](https://github.com/Markhhyu/ClearRoll/pull/393)，[BOARD.md:81–82](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/BOARD.md#L81)，[M-SUBJECT.md:3](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/M-SUBJECT.md#L3) | 两类远场修复分别保留，GPU 近场仍有跨版差异。等当前故障或首差指向此处，重测远场、近场、空笔及撤销。 |
| R-38 | 推理来源与失败回退 | 单项证据留存 | [#363](https://github.com/Markhhyu/ClearRoll/pull/363) [#394](https://github.com/Markhhyu/ClearRoll/pull/394)，[M-FALLBACK.md:3–5](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/M-FALLBACK.md#L3) | 故障仍可能生成颜色估算蒙版。现版核不可用设备、缺模型、真实推理、内存命中与跨进程预测复用，不由蒙版非空判成功。 |
| R-39 | 6.5B 宿主二次打开 | 指定回归通过，根因未明 | [#337](https://github.com/Markhhyu/ClearRoll/pull/337) [#338](https://github.com/Markhhyu/ClearRoll/pull/338) [#366](https://github.com/Markhhyu/ClearRoll/pull/366)，[REVISION-3.md:103](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/REVISION-3.md#L103) | 计数版异常、清零同步和[后续产品观察](QUALITY.md#host-exits)分开，未证同因。出现同签名或新定位手段后重评，未复现不记修复。 |
| R-40 | 6.5C RAW 读取及预读 | 本路线结束 | [#339](https://github.com/Markhhyu/ClearRoll/pull/339)，[REVISION-3.md:104](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/REVISION-3.md#L104) | 解析复用区间跨零，预读收益仅限暖缓存至装箱。真实连续切图若由读取主导，再验像素、元数据、内存和取消。 |
| R-41 | 6.5D、7A 与大规模替换 | 旧融合及整体横评停止 | [#321](https://github.com/Markhhyu/ClearRoll/pull/321) [#322](https://github.com/Markhhyu/ClearRoll/pull/322) [#323](https://github.com/Markhhyu/ClearRoll/pull/323) [#324](https://github.com/Markhhyu/ClearRoll/pull/324) [#325](https://github.com/Markhhyu/ClearRoll/pull/325) [#326](https://github.com/Markhhyu/ClearRoll/pull/326) [#333](https://github.com/Markhhyu/ClearRoll/pull/333) [#335](https://github.com/Markhhyu/ClearRoll/pull/335) [#336](https://github.com/Markhhyu/ClearRoll/pull/336) [#340](https://github.com/Markhhyu/ClearRoll/pull/340)，[BOARD.md:167–178](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/BOARD.md#L167)，[REVISION-4.md:76](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/REVISION-4.md#L76) | DIR 局部窗口缩短 1.55%，整机收益未证。保留 C++20、FP32 和双档兼容。新故障或等待目标明确后才比单项与简单方案。 |
| R-42 | 6.5E 帧传输、主体笔画与编码 | 旧批暂停，按 P-49 归因 | [#341](https://github.com/Markhhyu/ClearRoll/pull/341) [#364](https://github.com/Markhhyu/ClearRoll/pull/364) [#369](https://github.com/Markhhyu/ClearRoll/pull/369) [#370](https://github.com/Markhhyu/ClearRoll/pull/370) [#371](https://github.com/Markhhyu/ClearRoll/pull/371)，[BOARD.md:55–59](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/BOARD.md#L55)，[REVISION-3.md:106](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/REVISION-3.md#L106) | 取帧快 4.69 ms，提交慢 5.40 ms。正文或编码减少仍需稳定画布收益，等整机瓶颈和无扰动对照。 |
| R-43 | 异步缩略图 | 已回退，结束 | [#372](https://github.com/Markhhyu/ClearRoll/pull/372) [#374](https://github.com/Markhhyu/ClearRoll/pull/374)，[BOARD.md:51](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/BOARD.md#L51)，[REVISION-4.md:75](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/REVISION-4.md#L75) | 保留同步方案、P03 长稳失败与切图保存反例。保存问题另核，不以草稿仍开放推断继续开发。 |
| R-44 | 6.5F 图库、数据库与编解码 | 保留现状 | [#345](https://github.com/Markhhyu/ClearRoll/pull/345) [#348](https://github.com/Markhhyu/ClearRoll/pull/348) [#350](https://github.com/Markhhyu/ClearRoll/pull/350) [#353](https://github.com/Markhhyu/ClearRoll/pull/353)，[REVISION-3.md:107](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/REVISION-3.md#L107) | 合成恢复不足以签收真实图库。等高频操作瓶颈明确后核完整读写、备份与中断恢复。 |
| R-45 | 6.5F 常驻与显存极限 | 常驻暂停，DIR-27 结束 | [#355](https://github.com/Markhhyu/ClearRoll/pull/355) [#356](https://github.com/Markhhyu/ClearRoll/pull/356) [#357](https://github.com/Markhhyu/ClearRoll/pull/357) [#359](https://github.com/Markhhyu/ClearRoll/pull/359) [#362](https://github.com/Markhhyu/ClearRoll/pull/362) [#367](https://github.com/Markhhyu/ClearRoll/pull/367) [#368](https://github.com/Markhhyu/ClearRoll/pull/368)，[REVISION-3.md:108–109](https://github.com/Markhhyu/ClearRoll/blob/80f4948a133890659f41d3896f5d0146ffb386e0/docs/imaging-next/REVISION-3.md#L108) | 热调用改善未证实整机收益。预筛最高 4943 MiB，未达 5709 MiB，目标实拍未启动。等新设备、方案或故障，重新准入不拼批。 |
