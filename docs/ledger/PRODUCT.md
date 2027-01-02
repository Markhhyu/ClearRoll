# 产品工作流

[回到台账](README.md) · [近期交付和增量](DELIVERY.md) · [质量与风险](QUALITY.md)

<a id="v5-progress"></a>

## 第五版主线进展

**[五条主线](../product/ROADMAP-5.md#sequence)的产品责任。** RAW 和胶片科学由 P-43、P-44 接成片证据。实时暗房与专业输出见[新增评议](#intake)。P-22、P-41 接实际工作流。工程基础设施先核 P-38、P-42 和 [Q-12](QUALITY.md#toolchain)。研究结论按[交接表](RESEARCH.md#independent)逐项评议，不据规划改变默认。

**2027-01-01 · 下一项交付。** 桌面负责人先把 P-22 [图库往返与单张精修](../product/PHOTO-WORKFLOW-5.md#workspace)接入真实桌面，保留原入口。用[三张人像](../product/PHOTO-WORKFLOW-5.md#trials)分别核 P-17 逐张与六格的误选和纠错、P-24 单张定调后另外两张的只读差异、P-44 原尺寸判断与同一修订的成片。按[本轮安排](../product/ROADMAP-5.md#sequence)处理危及作品或错误交付的缺陷，其余外围场景不扩测。研究选题见[独立研究索引](RESEARCH.md#independent)，交付和未验项见[本轮对账](DELIVERY.md#v5)。

**[第一轮实拍](../product/PORTRAIT-TRIALS.md)。** 半尺寸 RAW 已核无胶片和两种印相的 9 份打样。无胶片 TIFF 另在桌面对照两入口，核单张重开、登记及只读范围。用户确认主动删除了 A、B 原片所在的两个目录，原件无法终检。C 原件复核通过，三份隔离副本均与初读一致。详见[原片核对](QUALITY.md#portrait-originals)。[全尺寸复查](../product/PORTRAIT-TRIALS.md#native-check)已从三张 RAW 直接交付七份 TIFF16。逆光 2393 加阴影后亮度回升，暗部块间起伏未增。缺摄影师的选择和纠错记录。

**P-22 的桌面验收。** [#520](https://github.com/Markhhyu/ClearRoll/pull/520) 仍是合成原型。现版先留人工基线，桌面候选用同一任务复核放大位置、焦点、参考版本和定调来源。试印失败能回单张，修改后重审。若双栏妨碍判断肤色或发丝，保留全幅瞬切。布局与试印入口分别对照，按[三张收益判据](../product/PHOTO-WORKFLOW-5.md#delivery)决定保留范围。

**2026-12-30 08:18 UTC+8 · 产品 [f61935cd](https://github.com/Markhhyu/ClearRoll/tree/f61935cdc31f29ecd624aa44f25d4b7a1991b729)。** [首批任务](../product/ROADMAP-5.md#first)已有分项修复。按实际变更复核剩余缺口，保留原版反例。下列结果来自各 PR 的构建，未对这一合并版本重新做整套测试或安装版验收。

| 工作 | 已合入的范围 | 接手时还要核对 |
| --- | --- | --- |
| [拒绝编辑后继续操作](../product/PHOTO-WORKFLOW-5.md#rejected-edit) | [#483](https://github.com/Markhhyu/ClearRoll/pull/483) 保护参数、帧快照与预设。交叉转折点被拒后，下一笔有效，保留[宿主回归](../../engine/tests/host_rejected_edit.py) | 复用双会话及重开证据。若入口或必验条件变化，增补有差异的路径 |
| 构图、取景和交付 | P-39 修复热缓存、首帧网格和旧作取景。P-13 按内容核对同名成片 | 见各行及[宿主异常记录](QUALITY.md#host-exits)。编辑回归工具 [#488](https://github.com/Markhhyu/ClearRoll/pull/488) 只覆盖[三组原生合成用例](../VERIFY-CHECKLIST.md#edit-regressions) |
| 草稿与预览 | P-07 区分取消与确认。P-17 保留单张采用，新增只读三张试印。P-24 按保存版本比较印相字段 | 三张实拍已做分项核对，真人判断仍缺。P-44 对接 [R-05 同帧画质](RESEARCH.md)。批量套用还需核对所选风格与实际成片、通过 P-26 至 P-28 并取得授权 |

历史底稿取自 `main@af74e93d`。更新见[交付表](DELIVERY.md)，未修订的历史状态仅指原提交。证据路径相对 `docs/`，`9fb59147@` 指向 [12 月 27 日原计划](https://github.com/Markhhyu/ClearRoll/blob/9fb5914738629f3b8fcb694dab0809423faeda4b/docs/product/ROADMAP.md)及[原工作流](https://github.com/Markhhyu/ClearRoll/blob/9fb5914738629f3b8fcb694dab0809423faeda4b/docs/product/PHOTO-WORKFLOW.md)。现行优先级见[第五版总规划](../product/ROADMAP-5.md)和[摄影任务](../product/PHOTO-WORKFLOW-5.md)。历史反例、画质和技术回退要求按 [第三版计划](../product/ROADMAP.md) 第 9 行保留，暂缓旧作兼容，不沿用旧排期。

“已实现”限于该行描述的范围。“待核”表示先检查原证据适用的提交、环境和用例，仅补缺项。“有限定实测”引用历史记录。本表没有重新执行测试。P0 仅阻断受影响的路径和依赖项，排入台账不授予写入、数据访问、实验、合并或发布权限。

**已有实测的归属**　`9aadb849` 已有手动镜头重开记录。`86eddf40` 另有两版迁移、大 RAW 开关胶片及逐张和队列对照、10 组 19 步和 CLI/MCP 专项。`f31ebe02` 的标签包仅复核部分路径。P-01、P-02 先核这些差异，不从零重做。单项证据不自动转移到现在的主线。

### 现版验收、单张确认与交付

| 编号 | 目标 | 状态 | 证据 | 下一步与通过条件 |
| --- | --- | --- | --- | --- |
| P-01 | P0 现版作品与输出 | 现版差异待核，旧作兼容暂缓 | [product/ROADMAP-4.md:11,21](https://github.com/Markhhyu/ClearRoll/blob/af74e93d3f453565ee05bae02a3161218c322cb5/docs/product/ROADMAP-4.md#L11) · [#428](https://github.com/Markhhyu/ClearRoll/pull/428) [#429](https://github.com/Markhhyu/ClearRoll/pull/429) [#430](https://github.com/Markhhyu/ClearRoll/pull/430) [#444](https://github.com/Markhhyu/ClearRoll/pull/444) | 以 `86eddf40` 专项验收为起点，按变更核带胶片大 RAW 批量、手选镜头重开、取消与 PNG/TIFF 解码。用当前构建新建并保存，核对重开修订与输出，逐项注明复用依据。 |
| P-02 | P0 CLI、MCP 与宿主一致 | 已实现待核 | [#434](https://github.com/Markhhyu/ClearRoll/pull/434) · [product/ROADMAP.md:24,28–29](https://github.com/Markhhyu/ClearRoll/blob/af74e93d3f453565ee05bae02a3161218c322cb5/docs/product/ROADMAP.md#L24) | 用真实宿主核对 14 个照片、10 个实时、11 个项目与版本工具。分列 Node、Rust 实际调用、错误、旧参数与能力回退。 |
| P-03 | P0 看图确认前交付双图 | 边界待核 | [#434](https://github.com/Markhhyu/ClearRoll/pull/434) · Q-07 · [#441](https://github.com/Markhhyu/ClearRoll/pull/441) [#461](https://github.com/Markhhyu/ClearRoll/pull/461) [#462](https://github.com/Markhhyu/ClearRoll/pull/462) · [product/PHOTO-WORKFLOW-4.md:28–29](https://github.com/Markhhyu/ClearRoll/blob/af74e93d3f453565ee05bae02a3161218c322cb5/docs/product/PHOTO-WORKFLOW-4.md#L28) | 第二张读失败、渲染恢复或解锁失败后，依赖看图的旧确认不可写入。无图、仅单侧输出、跨进程直接编辑另验，合法令牌不能证明看过图。 |
| P-04 | P0 CLI 输出文件可读且保护原件 | 边界待核 | [#441](https://github.com/Markhhyu/ClearRoll/pull/441) · [product/PHOTO-WORKFLOW-4.md:30,34](https://github.com/Markhhyu/ClearRoll/blob/af74e93d3f453565ee05bae02a3161218c322cb5/docs/product/PHOTO-WORKFLOW-4.md#L30) · [#434](https://github.com/Markhhyu/ClearRoll/pull/434) | 退出后检查单边、双边及复制所得各层路径。保留项可读，别名、硬链接、半格两孔和已有输出均不误覆盖。 |
| P-05 | 单张比较可信 | 已实现待核 | [#434](https://github.com/Markhhyu/ClearRoll/pull/434) [#455](https://github.com/Markhhyu/ClearRoll/pull/455) · [product/ROADMAP.md:21](https://github.com/Markhhyu/ClearRoll/blob/af74e93d3f453565ee05bae02a3161218c322cb5/docs/product/ROADMAP.md#L21) · [product/PHOTO-WORKFLOW-4.md:15](https://github.com/Markhhyu/ClearRoll/blob/af74e93d3f453565ee05bae02a3161218c322cb5/docs/product/PHOTO-WORKFLOW-4.md#L15) | 固定版本、构图、尺度、种子和色域。错版、尺寸不同、空样本或无效缓冲明确不可比，像素等价须另核全帧。 |
| P-06 | P0 单张确认绑定和撤权 | 已实现待核 | [#434](https://github.com/Markhhyu/ClearRoll/pull/434) [#445](https://github.com/Markhhyu/ClearRoll/pull/445) [#449](https://github.com/Markhhyu/ClearRoll/pull/449) [#452](https://github.com/Markhhyu/ClearRoll/pull/452) · [product/ROADMAP.md:19](https://github.com/Markhhyu/ClearRoll/blob/af74e93d3f453565ee05bae02a3161218c322cb5/docs/product/ROADMAP.md#L19) · [VERIFY-CHECKLIST.md:150–159](https://github.com/Markhhyu/ClearRoll/blob/af74e93d3f453565ee05bae02a3161218c322cb5/docs/VERIFY-CHECKLIST.md#L150) | 在锁内复核来源、活动版本、候选、材料和授权。换图、切版、改补丁、读图期间撤权、重放均零误写。有效操作只改指定版本。 |
| P-07 | P0 巡片不误存，切换不丢草稿 | 草稿、旧作分项通过 | [#489](https://github.com/Markhhyu/ClearRoll/pull/489) [#490](https://github.com/Markhhyu/ClearRoll/pull/490) · [#442](https://github.com/Markhhyu/ClearRoll/pull/442) · [product/LIVE-DRAFT-GUARD.md:16–26](https://github.com/Markhhyu/ClearRoll/blob/af74e93d3f453565ee05bae02a3161218c322cb5/docs/product/LIVE-DRAFT-GUARD.md#L16) | [裁剪取消](../product/PHOTO-WORKFLOW-5.md#crop-draft)零写入，正常换片保留确认的差异。[预览旧作](../VERIFY-CHECKLIST.md#浏览旧作不迁移编辑记录)不迁移。[胶片曝光拖动](../product/PHOTO-WORKFLOW-5.md#一次拖动只撤销一步)（[#496](https://github.com/Markhhyu/ClearRoll/pull/496)）在公开 A7 IV 上从三步撤销收敛到一步。松手换片后重开保留终值，读取中折返保留一步撤销，快速导出另按 P-11 核对。浏览器曾在首次宽容度结果展开时录到滑杆下移约 198 像素，按下落在统计区。[首次点击](../product/PHOTO-WORKFLOW-5.md#统计到达时保住首次点击)在 A7 IV 桌面从错位 211 像素改为原位命中。新测量前禁用旧建议。另核建议与实际值、中灰限制及双侧完整性。另核[仅换片时版本变化](QUALITY.md#host-exits)，覆盖草稿、冲突、重开与双片竞争。 |
| P-08 | P0 并发保存、首写与半格归属 | 已实现待核 | [#411](https://github.com/Markhhyu/ClearRoll/pull/411) [#442](https://github.com/Markhhyu/ClearRoll/pull/442) [#449](https://github.com/Markhhyu/ClearRoll/pull/449) · [STAGE1-COUNTEREXAMPLES.md:37–41](https://github.com/Markhhyu/ClearRoll/blob/af74e93d3f453565ee05bae02a3161218c322cb5/docs/STAGE1-COUNTEREXAMPLES.md#L37) · [VERIFY-CHECKLIST.md:159](https://github.com/Markhhyu/ClearRoll/blob/af74e93d3f453565ee05bae02a3161218c322cb5/docs/VERIFY-CHECKLIST.md#L159) | 重放双读者、同写者迟交、首次保存、外部改回原值、编辑器接管及跨进程重开。旧请求不得覆盖新编辑。新建再撤销的空记录计数限当前工作区实例。 |
| P-09 | P0 迟到自动配光 | 保留回归 | [#422](https://github.com/Markhhyu/ClearRoll/pull/422) · [AUTO-SOLVE.md:11–28,49](https://github.com/Markhhyu/ClearRoll/blob/af74e93d3f453565ee05bae02a3161218c322cb5/docs/AUTO-SOLVE.md#L11) | 已有受控合成桌面旧版、修复、撤回错误落盘 4、0、4。复核换片、手改、关闭、材料重配，正常求解仍保存。自然迟到另记。 |
| P-10 | P0 保存结果与后续通知分开 | 已实现待核 | [#434](https://github.com/Markhhyu/ClearRoll/pull/434) · [product/ROADMAP.md:20](https://github.com/Markhhyu/ClearRoll/blob/af74e93d3f453565ee05bae02a3161218c322cb5/docs/product/ROADMAP.md#L20) · [product/PHOTO-WORKFLOW-4.md:32](https://github.com/Markhhyu/ClearRoll/blob/af74e93d3f453565ee05bae02a3161218c322cb5/docs/product/PHOTO-WORKFLOW-4.md#L32) | 落盘前、通知、后续预览或响应失败分别注入。读回区分已写、未写和未知，未知先对账，不自动重写。 |
| P-11 | P0 打样与排队导出使用确认版本 | 快速导出分项通过，队列来源已加保护，整体验收待核 | [#497](https://github.com/Markhhyu/ClearRoll/pull/497) [#410](https://github.com/Markhhyu/ClearRoll/pull/410) [#422](https://github.com/Markhhyu/ClearRoll/pull/422) · [9fb59147@product/PHOTO-WORKFLOW.md:60](https://github.com/Markhhyu/ClearRoll/blob/9fb5914738629f3b8fcb694dab0809423faeda4b/docs/product/PHOTO-WORKFLOW.md#L60) | [快速导出当前照片](../product/PHOTO-WORKFLOW-5.md#快速导出只接受已画出的当前版本)在撤销、白平衡和临时修饰三路核对，四次不匹配均停写，重新确认的三份 TIFF16 与独立结果逐像素及 ICC 一致。另验导出页打样更新、绘制失败和历史同时跨过白平衡与修饰。[队列来源](../product/PHOTO-WORKFLOW-5.md#queue-source)在真实桌面从同名替换后误写两张变为 A 写成、B 拒绝，重提 B 成功。普通照片无编辑记录也保留来源键。另验后台片捕获前、宿主读入时及材料、滤色和输出设置。拒绝旧 PV2 不兼容快照，保护现有文件，重新获取后须再确认。 |
| P-12 | P0 逐张与队列导出对账 | [单张](../product/PHOTO-WORKFLOW-5.md#export-interruption)及[三张中断](../product/PHOTO-WORKFLOW-5.md#batch-interruption)已合入，限 Windows 合成输入，实拍与大批待验 | [#422](https://github.com/Markhhyu/ClearRoll/pull/422) [#440](https://github.com/Markhhyu/ClearRoll/pull/440) [#463](https://github.com/Markhhyu/ClearRoll/pull/463) · [product/ROADMAP-4.md:23](https://github.com/Markhhyu/ClearRoll/blob/af74e93d3f453565ee05bae02a3161218c322cb5/docs/product/ROADMAP-4.md#L23) | 缺字节回执的 [#463](https://github.com/Markhhyu/ClearRoll/pull/463) 和 [#467](https://github.com/Markhhyu/ClearRoll/pull/467) 分别覆盖桌面及 Node、原生 CLI 及 MCP。桌面与 Node 对缺失或非法字节数返回未确认，即使有内容摘要也不登记或自动重试。Node 与原生入口在登记前对比回执与磁盘长度。5 字节文件曾被 4 字节回执误确认。合成回归覆盖比实际长度少一或多一，原生普通及 Cineon 导出即使摘要正确也返回未知。[交互宿主私有打开](../product/PORTRAIT-TRIALS.md#private-cancel)已修正渲染开始后取消仍落盘，合成回归另核已有目标内容不变。继续复核晚到同名文件与内容归属。核当前、所选、拼图与隐藏项，再测同名、取消、丢回执、重试。文件可读，版本和配方对应，登记失败保留文件，零误覆盖或重复导出。 |
| P-13 | 项目登记、草稿和发布记录 | 主线按内容核对，[换版](../product/PHOTO-WORKFLOW-5.md#post-conflict)与[渠道并发](../product/PHOTO-WORKFLOW-5.md#post-channel)已合入，安装版待验 | [#485](https://github.com/Markhhyu/ClearRoll/pull/485) [交付用例](../product/PHOTO-WORKFLOW-5.md#artifact) · [#453](https://github.com/Markhhyu/ClearRoll/pull/453) · [product/PHOTO-WORKFLOW.md:16–18](https://github.com/Markhhyu/ClearRoll/blob/af74e93d3f453565ee05bae02a3161218c322cb5/docs/product/PHOTO-WORKFLOW.md#L16) | [同名替换反例](https://github.com/Markhhyu/ClearRoll/blob/0c6a503970112ce47ad566fb434d2c257ecc9fd5/docs/imaging-next/DECISION-STUDY.md)。保留历史交付，缺证或替换后不认领。已覆盖写成后登记前中断、两次重开和本地标记。[单张重开](../product/PHOTO-WORKFLOW-5.md#export-interruption)保留提示。[三张中断](../product/PHOTO-WORKFLOW-5.md#batch-interruption)另核乱序回执和只补必要项。提示不能作为跨进程登记凭证，另核 Q-08。 |

**P-12、P-13 · [三张换件对照](../product/PHOTO-WORKFLOW-5.md#registration-swap)。** 已核预检、读回和部分登记，晚到同名另验。分清写入回执、登记和当前可用性。已覆盖写成后登记前中断、两次重开和本地标记。进程退出后未知项须对账，另核 Q-08。

**P-13 · [草稿封面恢复](../product/PHOTO-WORKFLOW-5.md#post-restore)。** 修改其余照片时保留暂不可用的 B 的位置，当前回执和文件内容重新相符才恢复可选。若编辑期间出现新回执，仍需查看新版、确认并另行保存。已归档的发布记录不回填到当前版本。[跨渠道实测](../product/PHOTO-WORKFLOW-5.md#post-restore-channel)中，另一入口保存抖音稿后，小红书移除 C 的结果仍是 BA，B 复位后继续作封面。安装版待验。

<a id="p22"></a>

### 选片、定调与逐张调整

**P-22 从第一阶段并行。** 第五版将[修图界面重构](../product/ROADMAP-5.md#workspace)列为必做项，替代第四版的暂停决定。按[修图体验专项](../product/UX-5.md)先做左选材料、右调参数的固定双栏，保留单栏和自适应作对照。[连续精修工作台](../photo-preview/README.md#p22)保留原位精调与试印，补齐合成样片的选择性同步、手改保护与按序撤销。新增大图比选、锁定取景、同号版本选择、同步大图和独立确认进度。已复核双击、自动换片焦点、参考遮挡、试印残留、筛选后同步与退出专注。本轮依次核对直接保留胜出片、两图独立定位、勾选项导航、手调例外、固定本组和跳过回看。混合画幅用较小一张的面积做对照。产品桌面负责人复用原操作，独立复核者按[界面任务](../product/PHOTO-WORKFLOW-5.md#workspace)验焦点、范围、可见面积、完成率和审美反馈。桌面默认布局未改。

| 编号 | 目标 | 状态 | 证据 | 下一步与通过条件 |
| --- | --- | --- | --- | --- |
| P-14 | 当前片、组员、隐藏项和参考片分离 | 已实现待核 | [#408](https://github.com/Markhhyu/ClearRoll/pull/408) [#422](https://github.com/Markhhyu/ClearRoll/pull/422) [#456](https://github.com/Markhhyu/ClearRoll/pull/456) [#460](https://github.com/Markhhyu/ClearRoll/pull/460) · [PHOTO-FLOW.md:9–13](https://github.com/Markhhyu/ClearRoll/blob/af74e93d3f453565ee05bae02a3161218c322cb5/docs/PHOTO-FLOW.md#L9) · [VERIFY-CHECKLIST.md:161–166](https://github.com/Markhhyu/ClearRoll/blob/af74e93d3f453565ee05bae02a3161218c322cb5/docs/VERIFY-CHECKLIST.md#L161) | 点编辑与 Enter 打开同一高亮片，单图打标只改当前片，移动跳过隐藏项。改参考图不改变定调来源和勾选。回图库检查筛选、滚动位置和元数据。 |
| P-15 | 图库按需看原图 100% | 已实现待核 | [#420](https://github.com/Markhhyu/ClearRoll/pull/420) · [LIBRARY-DETAIL.md:7–20](https://github.com/Markhhyu/ClearRoll/blob/af74e93d3f453565ee05bae02a3161218c322cb5/docs/LIBRARY-DETAIL.md#L7) | 对照带坐标图与横竖 RAW 的落点、方向、物理像素和色域。取消不闪旧图，核独立会话释放、缓存和峰值。 |
| P-16 | 连续试片和自动换纸提示 | 已实现待核 | [#422](https://github.com/Markhhyu/ClearRoll/pull/422) [#448](https://github.com/Markhhyu/ClearRoll/pull/448) · [STAGE1-COUNTEREXAMPLES.md:19–22](https://github.com/Markhhyu/ClearRoll/blob/af74e93d3f453565ee05bae02a3161218c322cb5/docs/STAGE1-COUNTEREXAMPLES.md#L19) | 从 50D 选 2393 再选 +0.75 EV，跨页保留组合，不兼容明确提示。取消零保存，采用仅一次撤销。 |
| P-17 | 单张采用和三张试印 | 单张可采用，三张只读。[原生 RAW 六格与采用已核](../product/PORTRAIT-TRIALS.md#raw-adoption)，真人未验 | [#491](https://github.com/Markhhyu/ClearRoll/pull/491) [#493](https://github.com/Markhhyu/ClearRoll/pull/493) [六格实测](../FILM-TRIAL-MATRIX.md) · [#424](https://github.com/Markhhyu/ClearRoll/pull/424) · [FILM-TRIAL-DETAIL.md:16–28](https://github.com/Markhhyu/ClearRoll/blob/af74e93d3f453565ee05bae02a3161218c322cb5/docs/FILM-TRIAL-DETAIL.md#L16) | 单张两侧都绘成才允许采用。六格用一张公开实拍和两张合成图核对原寸，已查合成图裁切、旋转和宿主工作集采样峰值。[#495](https://github.com/Markhhyu/ClearRoll/pull/495) 分验后台占用和受控失败，另以合成 DNG 和两张 PNG 复验[受控退出与重开](../FILM-TRIAL-MATRIX.md#worker-loss)。[自然中断](QUALITY.md#host-exits)原因未定。按[三张实拍流程](../product/PHOTO-WORKFLOW-5.md#trials)与逐张入口交换先后，核构图、肤色、误选、纠错、等待及整机显存峰值。 |
| P-18 | 试片收藏与显式锁纸 | 条件继续 | [product/ROADMAP-4.md:39](https://github.com/Markhhyu/ClearRoll/blob/af74e93d3f453565ee05bae02a3161218c322cb5/docs/product/ROADMAP-4.md#L39) · [#448](https://github.com/Markhhyu/ClearRoll/pull/448) | 先核搜索、锁定与保留相纸的现行行为，记录反复查找组合的次数和成本。仅有自动换纸提示不能证明新增锁定有价值。 |
| P-19 | 组内审片与版本进度 | 会话内已实现，持久化待取证 | [#427](https://github.com/Markhhyu/ClearRoll/pull/427) [#454](https://github.com/Markhhyu/ClearRoll/pull/454) · [GROUP-REVIEW.md:5–19](https://github.com/Markhhyu/ClearRoll/blob/af74e93d3f453565ee05bae02a3161218c322cb5/docs/GROUP-REVIEW.md#L5) · [product/ROADMAP-4.md:39](https://github.com/Markhhyu/ClearRoll/blob/af74e93d3f453565ee05bae02a3161218c322cb5/docs/product/ROADMAP-4.md#L39) | 验证筛选不改分母、隐藏待审可找回、待存时安全切片。持久化先等 P-27 的修订与存储约定，再证重开丢进度的成本及审片标记与版本的对应关系。 |
| P-20 | 参考调色保留原开关 | 已实现待核 | [#450](https://github.com/Markhhyu/ClearRoll/pull/450) · [product/PHOTO-WORKFLOW.md:14](https://github.com/Markhhyu/ClearRoll/blob/af74e93d3f453565ee05bae02a3161218c322cb5/docs/product/PHOTO-WORKFLOW.md#L14) | 核零强度、无差异、原调色关闭与正常候选。无变化时保留开关，切参考不换定调来源，肤色偏好另验。 |
| P-21 | 单人定位、逐张微调与人像撤销 | 桌面切页、单张排除和撤销实测通过 | [#445](https://github.com/Markhhyu/ClearRoll/pull/445) [#449](https://github.com/Markhhyu/ClearRoll/pull/449) [#464](https://github.com/Markhhyu/ClearRoll/pull/464) · Q-01 至 Q-03 · [9fb59147@product/PHOTO-WORKFLOW.md:40,64](https://github.com/Markhhyu/ClearRoll/blob/9fb5914738629f3b8fcb694dab0809423faeda4b/docs/product/PHOTO-WORKFLOW.md#L40) | [面板清单](../product/PHOTO-WORKFLOW-5.md#portrait-scope)随预览保留排除项。补核手动与单脸定位、补光位置、无脸或多人转人工、层数与材料限制。保留可容纳的普通局部层，逐张核应用、撤销和跳过原因。 |
| P-22 | 选片到交付的界面重构、视觉品质和易用性 | 第五版必做，连续精修工作台 48 组显示、8 组比选及同步专项、三张合成图流程通过，旧版三种布局留作对照。真人与桌面未验 | [#413](https://github.com/Markhhyu/ClearRoll/pull/413) · [原判据](https://github.com/Markhhyu/ClearRoll/blob/9fb5914738629f3b8fcb694dab0809423faeda4b/docs/product/PHOTO-WORKFLOW.md#L85) · [#520](https://github.com/Markhhyu/ClearRoll/pull/520) · [本轮结果与缺口](../photo-preview/README.md#p22) | 先交付[桌面首段](../product/PHOTO-WORKFLOW-5.md#workspace)，比较现版、局部调整与重排。另验保留与跳过、同号版本、固定范围、横竖幅与跨片撤销。实测首屏、跨屏、焦点与 1440×900 竖幅面积目标。首次使用、熟练操作和视觉偏好分列，按 P-33、P-34 另验整组收益。 |

### 同步、撤销与恢复

正常关窗、异常退出和整组恢复分别判定。[P-28 拒写关窗](../product/PHOTO-WORKFLOW-5.md#close-undo)已核正常关窗、两种应用退出入口和强停。重试后恢复定调片功能的修复已在桌面复验。旧作迁移按[本阶段范围](../product/ROADMAP-5.md#scope)暂缓。

- **P-27 · 当前批次历史。** [研究已完成候选对照](RESEARCH.md#storage)，保留[三张中断用例](../product/PHOTO-WORKFLOW-5.md#recovery)验证产品接入。评审[恢复方案](../BATCH-UNDO-PREVIEW.md#接入前待评审的历史与恢复方案)时先确认谁能写、怎样认领同一笔操作和保留未决记录。
- **P-28 · [撤销稿遇到外改](../product/PHOTO-WORKFLOW-5.md#close-conflict)。** 已核受阻关窗和重载续写。旧稿误报已保存 [#558](https://github.com/Markhhyu/ClearRoll/pull/558)、重试成功后仍阻止定调 [#582](https://github.com/Markhhyu/ClearRoll/pull/582) 已分别修复并合入，未以合并版重跑全部时序。
- **P-29 · 成片和恢复分别验收。** P-44、P-17、P-24 的成片与试印证据限定可跟随的字段。另须通过 P-26 至 P-28 且获写入授权。任一缺证，新增批量套用保持只读。

| 编号 | 目标 | 状态 | 证据 | 下一步与通过条件 |
| --- | --- | --- | --- | --- |
| P-23 | 普通同步和粘贴保护独立版本 | 已实现待核 | [#422](https://github.com/Markhhyu/ClearRoll/pull/422) [#428](https://github.com/Markhhyu/ClearRoll/pull/428) · [STAGE1-COUNTEREXAMPLES.md:30–41](https://github.com/Markhhyu/ClearRoll/blob/af74e93d3f453565ee05bae02a3161218c322cb5/docs/STAGE1-COUNTEREXAMPLES.md#L30) · [9fb59147@product/ROADMAP.md:43](https://github.com/Markhhyu/ClearRoll/blob/9fb5914738629f3b8fcb694dab0809423faeda4b/docs/product/ROADMAP.md#L43) | 对齐原 50 例与后续证据，补真实多目标、跨进程和未存来源。顶层与活动版本分别改，兄弟版本、未知层和未选字段不变。 |
| P-24 | 定调组曲线、HSL 与印相预览 | 已合入，只读。[隐藏 B、仅比 C 已核](../product/PORTRAIT-TRIALS.md#delivery) | [#492](https://github.com/Markhhyu/ClearRoll/pull/492) [#494](https://github.com/Markhhyu/ClearRoll/pull/494) [定调复核](../PHOTO-FLOW.md) · [#422](https://github.com/Markhhyu/ClearRoll/pull/422) · [PHOTO-FLOW.md:3,12–19](https://github.com/Markhhyu/ClearRoll/blob/af74e93d3f453565ee05bae02a3161218c322cb5/docs/PHOTO-FLOW.md#L3) | 固定时只认对应保存修订，改回原值仍须重新定调。比较负片、印片、材料版本和绝对放相亮度，保留每张曝光及白平衡。[单张研究](https://github.com/Markhhyu/ClearRoll/blob/20cda2d8a842f47a36527483ef2f1732ecf12169/docs/imaging-next/R05-STYLE-PROOF.md)验证绝对值和保留项。真实多目标仍须按 P-44 复验实际印相与导出。另核 24 张与筛后 12 张分别为 23、11 个目标，不扩大清单。 |
| P-25 | 图库同步差异与排除 | 已实现待核 | [#443](https://github.com/Markhhyu/ClearRoll/pull/443) [#451](https://github.com/Markhhyu/ClearRoll/pull/451) · [BATCH-UNDO-PREVIEW.md:5–17](https://github.com/Markhhyu/ClearRoll/blob/af74e93d3f453565ee05bae02a3161218c322cb5/docs/BATCH-UNDO-PREVIEW.md#L5) | 核九组设置及六类筛选，逐项核曲线、HSL、色彩平衡与暗角。筛选不改变选片，确认排除只更新选片，来源或目标变化撤下旧结论。 |
| P-26 | P0 首次组写保护手改 | 单张关窗通过，三张仅研究候选 | [product/ROADMAP-4.md:24,29](https://github.com/Markhhyu/ClearRoll/blob/af74e93d3f453565ee05bae02a3161218c322cb5/docs/product/ROADMAP-4.md#L24) · [BATCH-UNDO-PREVIEW.md:62](https://github.com/Markhhyu/ClearRoll/blob/af74e93d3f453565ee05bae02a3161218c322cb5/docs/BATCH-UNDO-PREVIEW.md#L62) | [正常关窗](../product/PHOTO-WORKFLOW-5.md#window-close)时，保存完成又有输入须承接最新修订，外改或新裁剪不得覆盖。另验编辑器、自动保存和组写争用时，手改再调回也不能被覆盖或批次撤销。固定来源版本、目标、排除项和字段授权。保留曝光、白平衡、构图、局部及归属不明的调整。冲突跳过，范围改变须重看。 |
| P-27 | P0 历史留存与清理 | 研究已比较，产品待选型 | [三张对照与争写](RESEARCH.md#storage) · [#443](https://github.com/Markhhyu/ClearRoll/pull/443) · [BATCH-UNDO-PREVIEW.md:37–42,57–64](https://github.com/Markhhyu/ClearRoll/blob/af74e93d3f453565ee05bae02a3161218c322cb5/docs/BATCH-UNDO-PREVIEW.md#L37) | 核统一写入、写前副本、代次和回执。比较多批与只读模式的占用，验证空间不足、保留期、备份恢复和未决项清理保护。试算上限未启用，持久化另须授权。 |
| P-28 | P0 中断恢复与条件撤销 | [单张关窗与强停](../product/PHOTO-WORKFLOW-5.md#edit-interruption)、[多入口拒绝旧稿](../product/PHOTO-WORKFLOW-5.md#multi-editor)、[三张逐张恢复](../product/PHOTO-WORKFLOW-5.md#edit-chain)已核，[保存中撤销并换片](../product/PHOTO-WORKFLOW-5.md#undo-save)已核单图写入，整组接管仍为研究候选 | [#525](https://github.com/Markhhyu/ClearRoll/pull/525) · [草稿与重开](RESEARCH.md#storage) · [#412](https://github.com/Markhhyu/ClearRoll/pull/412) [#443](https://github.com/Markhhyu/ClearRoll/pull/443) · [BATCH-UNDO-PREVIEW.md:46–55,68](https://github.com/Markhhyu/ClearRoll/blob/af74e93d3f453565ee05bae02a3161218c322cb5/docs/BATCH-UNDO-PREVIEW.md#L46) | [正常关窗](../product/PHOTO-WORKFLOW-5.md#window-close)与强停分开核对。单张以正式替换为界，未写入的内存调整不保证找回。已核对同名残留不被覆盖且能续写。过期稿不会覆盖已确认的手调，预设可在另一副本取回本例调色。[试印和导出已核](../product/PHOTO-WORKFLOW-5.md#export-conflict)。冲突时保留只读比较，捕获时版本过期拒写。普通保存失败仍可在原版本上导出当前稿。[任务捕获后再改稿](../product/PHOTO-WORKFLOW-5.md#export-queue)已核单张排队、自动换名与用户重提。回执按捕获的曝光、阴影及启用状态显示。工作区忙后须等补写和重绘分别确认，固定来源已复验。桌面回执丢失时保留上次确认写入清单，实测只撤回 A，未确认的 B 需单独核对。限当前会话。实时工具的 [#466](https://github.com/Markhhyu/ClearRoll/pull/466)、锁释放和 Q-02 写后读回分别核对。获准后用隔离副本演示取消、崩溃、丢回执、跨进程接管及撤销中断。未知先读回，只恢复本批成功且后续未变项。 |
| P-29 | 风格、同光线、自定义及二次同步 | 只读，待成片、恢复验收及写入授权 | [product/ROADMAP-4.md:32,38](https://github.com/Markhhyu/ClearRoll/blob/af74e93d3f453565ee05bae02a3161218c322cb5/docs/product/ROADMAP-4.md#L32) · [9fb59147@product/PHOTO-WORKFLOW.md:47–53](https://github.com/Markhhyu/ClearRoll/blob/9fb5914738629f3b8fcb694dab0809423faeda4b/docs/product/PHOTO-WORKFLOW.md#L47) | 逐字段列依赖与生效值，区分风格和曝光，允许纠正误分组。首次写入与再次同步须分别验收，缺可信历史停在预览。 |

**P-28 · [切图中的回执](../product/PHOTO-WORKFLOW-5.md#switch-save)。** 选框先移到 C 时仍由 B 占用编辑器。保存迟到、追加手调、点回 B 和真实写入拒绝均按原照片核对。`8808372d` 同图新稿误报已保存，[#558](https://github.com/Markhhyu/ClearRoll/pull/558) 隔离复验消除此误报。未放行整组写入。

### 摄影自动化与整组验证

| 编号 | 目标 | 状态 | 证据 | 下一步与通过条件 |
| --- | --- | --- | --- | --- |
| P-30 | 摄影 Skill 三张对照 | 相关单张安全通过后限量验证 | [product/PHOTO-WORKFLOW-4.md:18,40–47](https://github.com/Markhhyu/ClearRoll/blob/af74e93d3f453565ee05bae02a3161218c322cb5/docs/product/PHOTO-WORKFLOW-4.md#L18) | 明确读图、回传、保存、导出及项目权限。合成 A 定调、B 隐藏带手改、仅 C 为目标。手工和现有工具互换先后，均少一步，耗时不增，零新增纠错、越界或质量回退。 |
| P-31 | 第七张未展示时限制人像应用 | [开发版桌面与 CLI](../product/PHOTO-WORKFLOW-5.md#portrait-scope)七项实测，限实时人像 | [product/PHOTO-WORKFLOW-4.md:51–59](https://github.com/Markhhyu/ClearRoll/blob/af74e93d3f453565ee05bae02a3161218c322cb5/docs/product/PHOTO-WORKFLOW-4.md#L51) · [#445](https://github.com/Markhhyu/ClearRoll/pull/445) [#449](https://github.com/Markhhyu/ClearRoll/pull/449) | [成功项超过六个](../product/PHOTO-WORKFLOW-5.md#portrait-scope)须明确列出本次联系表内的路径。核七张均测量成功、补看、写入和撤销。省略范围或含第七项的混选均零写，显式六项实写实撤。另验安装版 CLI/MCP、确认后再修改和独立直接编辑。 |
| P-32 | 小组实拍与离群片建议 | 条件继续 | [product/PHOTO-WORKFLOW-4.md:47,65](https://github.com/Markhhyu/ClearRoll/blob/af74e93d3f453565ee05bae02a3161218c322cb5/docs/product/PHOTO-WORKFLOW-4.md#L47) · [product/PHOTO-WORKFLOW.md:23](https://github.com/Markhhyu/ClearRoll/blob/af74e93d3f453565ee05bae02a3161218c322cb5/docs/product/PHOTO-WORKFLOW.md#L23) | 最小对照通过后用获准主流微单副本盲核成片与误选。同光线比较剪切、明暗和色偏，不能对齐或采样时不排名，无判别收益不增评分接口。 |
| P-33 | 100 选 24、整组导出与恢复 | 条件继续 | [product/PHOTO-WORKFLOW-4.md:65–70](https://github.com/Markhhyu/ClearRoll/blob/af74e93d3f453565ee05bae02a3161218c322cb5/docs/product/PHOTO-WORKFLOW-4.md#L65) · [product/ROADMAP-4.md:38](https://github.com/Markhhyu/ClearRoll/blob/af74e93d3f453565ee05bae02a3161218c322cb5/docs/product/ROADMAP-4.md#L38) | P-29 的小组验证有可重复收益后，先定调 1 张、预览 23 张。恢复通过且获准后验重复零写、二次同步 22 条曲线和 23 份 HSL，保留三处手改。重开核 24 个输出，其余 76 张不变。 |
| P-34 | 整组收益能否达到三成 | 目标待测 | [product/PHOTO-WORKFLOW.md:30](https://github.com/Markhhyu/ClearRoll/blob/af74e93d3f453565ee05bae02a3161218c322cb5/docs/product/PHOTO-WORKFLOW.md#L30) · [product/PHOTO-WORKFLOW-4.md:47,65,70](https://github.com/Markhhyu/ClearRoll/blob/af74e93d3f453565ee05bae02a3161218c322cb5/docs/product/PHOTO-WORKFLOW-4.md#L47) | 预定样本、轮次和冷暖顺序，计到最后正确文件且队列排空。耗时、点击、面板切换各降 30%，分列中位、P95、人工与失败。三张试验不估长尾，任何误写或错帧立即停。 |
| P-35 | 无人值守、自动逐张纠偏、长期偏好与内置助手 | 暂停 | [product/ROADMAP-4.md:40](https://github.com/Markhhyu/ClearRoll/blob/af74e93d3f453565ee05bae02a3161218c322cb5/docs/product/ROADMAP-4.md#L40) · [product/ROADMAP.md:30](https://github.com/Markhhyu/ClearRoll/blob/af74e93d3f453565ee05bae02a3161218c322cb5/docs/product/ROADMAP.md#L30) | 先证真实收益、逐项授权、隐私保护、低置信度转人工及故障恢复。新增缓存、持久偏好和数据写入单独评审。 |
| P-36 | 多人自动选脸、特殊画幅和第二套 MCP | 暂停 | [product/ROADMAP-4.md:41](https://github.com/Markhhyu/ClearRoll/blob/af74e93d3f453565ee05bae02a3161218c322cb5/docs/product/ROADMAP-4.md#L41) · [product/ROADMAP.md:28–31](https://github.com/Markhhyu/ClearRoll/blob/af74e93d3f453565ee05bae02a3161218c322cb5/docs/product/ROADMAP.md#L28) | 有常见瓶颈或明确失败案例再对照现有能力和局部改动，接口归产品线。多人人像当前保留人工选择。 |
| P-37 | 重做配光、普通同步或单张比较，按按钮加工具 | 本轮结束 | [product/ROADMAP-4.md:42](https://github.com/Markhhyu/ClearRoll/blob/af74e93d3f453565ee05bae02a3161218c322cb5/docs/product/ROADMAP-4.md#L42) | 只保留回归。现版复现缺陷或现有组合无法消除已证明的重复操作时，另提最小变更。 |

### 从研究返回产品的待决事项与维护

<a id="p44"></a>

**[P-44 · 导出页精细打样](../product/P44-PROOF.md#proof-order)。** 默认颗粒开启时，同一次打开内，先打样和先导出均与交付的 PNG 像素一致。切换打开路线会换颗粒，交付前以当前照片的精细打样核对细节。

**P-44 已复验 [R-05](RESEARCH.md#v5-order) 的指定条件。** [真实桌面打样与文件](../product/P44-PROOF.md)在 PV1、50D + 2383、sRGB 下，三项 TIFF 在 8 位显示精度内逐码一致。JPEG 显示压缩前效果，Q95 编码复现了成片差异。保留精细打样和默认设置。P-17、P-24 可复用同尺寸对照方法，风格和批量跟随仍须独立验收。 [全尺寸桌面](../product/PORTRAIT-TRIALS.md#native-check)另核 7 份 sRGB 软打样整帧，均与 TIFF16 降位相同。可见画布及缩小的导出页最大差 1 码。

**P-44 · [普通预览](../product/PORTRAIT-TRIALS.md#ordinary-display)。** PV1 单张 sRGB 印片在主画布使用成片的色度压缩。三张人像七组 100% 共同区域逐码相同，室内适屏均差下降 45%–48%，原尺寸 TIFF16 主图与 ICC 都未改变。另修正松手后旧渲染重试可能漏掉精细帧的问题。适屏、交互中间帧和其他入口不据此签收逐码相同。 [放大平移](../product/PORTRAIT-TRIALS.md#pan-release)实测两张人像各两轮，松手至细节中位约 263 → 93 毫秒，核对同一位置、撤销状态和快导保护。

**P-44 · [后台交付](../product/P44-BATCH-PROOF.md)。** 三张合成图，24 次精细打样均和同会话单张相同。默认组 24 份后台成片的颗粒与打样有别，混排未见跨图继承。保留现有默认。[从界面固定后再打样](../product/P44-BATCH-PROOF.md#ui-grain-seed)，两图重开和调阴影后保留各自种子，5 份固定成片逐码相同。恢复默认不保证相同。撤销、重做后的打样归属另验。

**[试印到成片](../product/PORTRAIT-TRIALS.md#raw-adoption)。** 单张和六格按候选配方及实际渲染进程选择显示变换。三种光线、两种印片在 100% 所取六区与各自 TIFF16 降位相同。逆光单张采用 2393，放相从 +0.25 到 +0.75 挡，阴影 +20 保留，撤销、重做、保存和重开均核对。六格保持只读，不据此扩大组写范围。

**[P-44 · 六格立即放大](../product/PORTRAIT-TRIALS.md#zoom-memory)。** 前台先归还空闲缓冲，保留当前图和印片。原版初次放大空闲只剩 206 MiB 停批，候选四轮均完成，最低 1290 MiB。六格缩览与原版一致，六个原尺寸区域与 TIFF16 降位最大差 0。另批稳定顺序中位 1519.5 → 1514.5 毫秒。只在本机同组三张验证，保留真人判断和旧宿主差异。

**[P-44 · 同一作品重新打开](../product/PORTRAIT-TRIALS.md#grain-glare)。** 单张合成 DNG 预取命中与分段打开时，默认颗粒取样不同，实际导出也有差异。相纸眩光单开时没有重现。暂不改默认种子。

**[P-44 · 缩览误选风险](../product/PORTRAIT-TRIALS.md#thumbnail-order)。** 六份成片与同尺寸实时试印逐格对照。等亮时局部亮边可能更贴近另一列，取决于采样方式。原尺寸仍为判图依据。保留真人核对，不改胶片默认值。

**下一项验收。** [三张成片](../product/PORTRAIT-TRIALS.md#native-check)先看原亮度，再看等亮度。核逆光面部阴影和室内环境色会否改变选择，记录判断依据、无法判断和纠错。没有独立参考时不判物理准确，没有真人判断时不签体验。

以下列的是产品复现、采用与回退条件。研究记录由研究线维护，产品线不重复派发原实验。逐项核对最新主线、增加单项、撤回单项三组结果。改变成像语义的候选仍须独立准入，见 [product/ROADMAP.md:31](https://github.com/Markhhyu/ClearRoll/blob/af74e93d3f453565ee05bae02a3161218c322cb5/docs/product/ROADMAP.md#L31) 与 [9fb59147@product/ROADMAP.md:65,79–82](https://github.com/Markhhyu/ClearRoll/blob/9fb5914738629f3b8fcb694dab0809423faeda4b/docs/product/ROADMAP.md#L65)。

| 编号 | 目标 | 状态 | 证据 | 下一步与通过条件 |
| --- | --- | --- | --- | --- |
| P-38 | Vulkan 清零后读取同步 | 研究有据，待单项评议 | [#438](https://github.com/Markhhyu/ClearRoll/pull/438) · [9fb59147@product/ROADMAP.md:58](https://github.com/Markhhyu/ClearRoll/blob/9fb5914738629f3b8fcb694dab0809423faeda4b/docs/product/ROADMAP.md#L58) | 保留原验证层负例，单独评议清零屏障。核 Windows 真机、Linux、Vulkan 1.0/1.2、普通批处理、取消与导出。不得据 Linux 软件设备结果推断 Windows 根因。 |
| P-39 | 构图缓存错帧与冷开网格 | 主线分项通过，保留回归 | [#484](https://github.com/Markhhyu/ClearRoll/pull/484) [#486](https://github.com/Markhhyu/ClearRoll/pull/486) [#487](https://github.com/Markhhyu/ClearRoll/pull/487) · [#447](https://github.com/Markhhyu/ClearRoll/pull/447) · [9fb59147@product/ROADMAP.md:59](https://github.com/Markhhyu/ClearRoll/blob/9fb5914738629f3b8fcb694dab0809423faeda4b/docs/product/ROADMAP.md#L59) | [翻转与平移](../product/PHOTO-WORKFLOW-5.md#geometry)的 live、TIFF16 与冷开一致，指定在途取消未交付旧结果。含片边的首帧与[撤销重开](../product/PHOTO-WORKFLOW-5.md#gate-history)已分验。另核带片边路径取消和实际屏幕显示。 |
| P-40 | 取色、线性采样与原图缓存 | 待产品复现 | [9fb59147@product/ROADMAP.md:60](https://github.com/Markhhyu/ClearRoll/blob/9fb5914738629f3b8fcb694dab0809423faeda4b/docs/product/ROADMAP.md#L60) · [#429](https://github.com/Markhhyu/ClearRoll/pull/429) | 核三条请求的源与版本、内存与磁盘、切版后迟到响应。保留导航取消及 Bayer 复用，数字中间片与半格单列。 |
| P-41 | 主体模型回退与局部笔画 | 分项待评议 | [9fb59147@product/ROADMAP.md:61](https://github.com/Markhhyu/ClearRoll/blob/9fb5914738629f3b8fcb694dab0809423faeda4b/docs/product/ROADMAP.md#L61) · [VERIFY-CHECKLIST.md:613–630](https://github.com/Markhhyu/ClearRoll/blob/af74e93d3f453565ee05bae02a3161218c322cb5/docs/VERIFY-CHECKLIST.md#L613) | 区分缺模型、无效设备、估算、真实推理和两级缓存。CPU 光学与 GPU 图层分别验证空笔、远处不变及近处差异，核小主体、多人、逆光、发丝、撤销和输出。 |
| P-42 | 同名材料切换的参考光缓存 | 撤回未验，暂停 | [#457](https://github.com/Markhhyu/ClearRoll/pull/457) · [#404](https://github.com/Markhhyu/ClearRoll/pull/404) · [9fb59147@product/ROADMAP.md:62](https://github.com/Markhhyu/ClearRoll/blob/9fb5914738629f3b8fcb694dab0809423faeda4b/docs/product/ROADMAP.md#L62) | 先解决 R-04 洁净重建差异，核对真实内容包可达性后再决定是否恢复同名往返、参考光别名、建表输入、全幅与导出验证。不能推定内置 50D 已出错。 |
| P-43 | 镜头畸变校正坐标 | 待产品复现 | [#402](https://github.com/Markhhyu/ClearRoll/pull/402) · [9fb59147@product/ROADMAP.md:63](https://github.com/Markhhyu/ClearRoll/blob/9fb5914738629f3b8fcb694dab0809423faeda4b/docs/product/ROADMAP.md#L63) | 用实际镜头路径重放偏差点，核原生 CPU、边界饱和、Vulkan 与导出。与 [#430](https://github.com/Markhhyu/ClearRoll/pull/430) 手选镜头重开分别验收。 |
| P-44 | 本轮优先 · 画质与胶片质感 | [已核三张原尺寸成片与普通预览](#p44)，待真人判断观感和误选 | [打样与成片](../product/P44-PROOF.md) · [单张对照](../product/PHOTO-WORKFLOW-5.md#single) · [9fb59147@product/ROADMAP.md:71–75](https://github.com/Markhhyu/ClearRoll/blob/9fb5914738629f3b8fcb694dab0809423faeda4b/docs/product/ROADMAP.md#L71) · [product/ROADMAP.md:9](https://github.com/Markhhyu/ClearRoll/blob/af74e93d3f453565ee05bae02a3161218c322cb5/docs/product/ROADMAP.md#L9) | 短曝参考验亮边，无胶片与 50D 配 2383、2393 分列肤色、暗部纹理、颗粒与光晕。R-13 真伪色边与 R-47 等亮弱纹理分别复核。先排错帧、尺度、ICC 干扰，再按独立组盲评。预设收益和非劣界，客观误差与偏好分列，缺参考或保护项失败不提名。 |
| P-45 | 模型目录重试与更新安装交接 | 目录有限定实测，安装待核 | [#437](https://github.com/Markhhyu/ClearRoll/pull/437) [#446](https://github.com/Markhhyu/ClearRoll/pull/446) · [RELEASE-RUNBOOK.md:119–161](https://github.com/Markhhyu/ClearRoll/blob/af74e93d3f453565ee05bae02a3161218c322cb5/docs/RELEASE-RUNBOOK.md#L119) | 分别核临时 503、签名和包错误。真实更新另核保存失败、安装器启动失败与成功交接，模拟 Windows 流程不可替代安装验收。 |

### 补充维护项

| 编号 | 目标 | 状态 | 证据 | 下一步与通过条件 |
| --- | --- | --- | --- | --- |
| P-46 | 样片标签筛选和批量撤标 | 交互待核 | [#458](https://github.com/Markhhyu/ClearRoll/pull/458) | 同一标签的大小写别名应命中同一批次，撤标后重开确认。单独记录浏览器未启动的尝试。 |
| P-47 | 配置迁移后的显示缓存与安装依赖 | 历史问题已关闭 | [Issue 188](https://github.com/Markhhyu/ClearRoll/issues/188) · [Issue 3](https://github.com/Markhhyu/ClearRoll/issues/3) | 仅在迁移或打包改动后核旧缓存回收、全新环境宿主启动与运行库完整性。若有新反例再开缺陷。 |

<a id="intake"></a>

### 研究候选的产品评议

2027-01-02 · 对照[五线交接](RESEARCH.md#independent)和[摄影验收](../product/PHOTO-WORKFLOW-5.md#five-checks)。负责人先核需求、实际路径与独立对照，决定限定采用、补条件或保留基线。试接与发布另行确认。

| 编号 | 目标与责任人 | 状态 | 证据 | 下一步与退出条件 |
| --- | --- | --- | --- | --- |
| P-48 | S · RAW 负责人，完整解包与快速开片 | 限定布局待评议 | R-50 · [留出验证](https://github.com/Markhhyu/ClearRoll/blob/d09afa74/docs/imaging-next/DECISION-STUDY.md) | 先列当前入口与已验布局交集。核完整性、黑白位、掩膜、低内存、取消排空和下一张，只读开片单独评议。P-33、P-34 后续另核整组收益，不把组写和操作步数目标用作开片前置。未覆盖或坏块回原生解码，损坏仍须拒绝。 |
| P-49 | S · 桌面与引擎负责人，精确预览 | 先分解等待 | R-23、R-42 · [返回与续拖](https://github.com/Markhhyu/ClearRoll/blob/d09afa74/docs/imaging-next/R05-RAW-RETURN.md) | P-07、P-22 核有无在途帧、未到期高清、早续拖和切图失败。全程核末笔、撤销、保存、精确呈现与排空。无整段收益不换画布或调度。 |
| P-50 | A · 局部工具负责人，实时光学加减光 | 待原型评议 | R-51 · [网格与松手提交](../superpowers/specs/2026-12-11-wp3e-optical-dodge-burn-design.md) | 同底色下查零图、细笔、远场、撤销和导出，再单验首笔换底色。误伤远场或精确帧不符即保留现有路径。 |
| P-51 | A · 色彩负责人，跨屏与 HDR | 待设备 | R-30、R-52 · [增益图评估](../superpowers/specs/2026-12-12-wp-3j-hdr-evaluation.md) | 先排近黑异常。核 ICC、多屏切换、打样与峰值，读取不支持 HDR 的结果。SDR 底图必须保持，设备未验不开放默认。 |
| P-52 | A · 扫描负责人，真负片翻拍 | 待同卷实物 | R-53 · [背光漂移](../superpowers/specs/2026-12-13-wp-3j-negative-spectral-drift.md) | 分离背光、密度、扫描和数字印相，另用独立片卷复核。仅片边匹配或合成可逆时不承诺跨光源共用标定。 |
