# 工程质量与验收缺口

[回到台账](README.md) · [产品验收](PRODUCT.md) · [逐项交付证据](DELIVERY.md) · [原验证清单](../VERIFY-CHECKLIST.md)

代码抽查和规模统计固定在 [af74e93d](https://github.com/Markhhyu/ClearRoll/tree/af74e93d3f453565ee05bae02a3161218c322cb5)。后续提交见交付表。下列 P0 表示应先复现或排除，状态为「待复现」的项目不能当作已有用户事故。本次没有运行写入故障实验。

## 本轮先核画质与实际修图体验

[P-22 桌面首段](../product/PHOTO-WORKFLOW-5.md#workspace)先核从图库进入、调整和返回时的照片、焦点、取景与修订。[三张试印](../product/PHOTO-WORKFLOW-5.md#trials)在固定布局内交换逐张和六格的先后顺序，按下表分别核配方与成片、物理参考与观感、误选与总耗时。缺操作者时只签技术复验，缺独立参考时不签物理还原。现有证据均不足以签收整组。

[导出页精细打样](../product/P44-PROOF.md#proof-order)单列普通帧、打样原始缓冲、画布内存和文件解码值。比较前核对同一会话、尺寸、色彩空间与位深，另验 ICC。自动刷新的画布不能代替按下导出前的画布。

[第一轮记录](../product/PORTRAIT-TRIALS.md)分开列出半尺寸 RAW 的 9 份文件、实拍衍生 TIFF 桌面操作和未验项。室内 2393 在同一条件下切换输出意图能重复消除显示精度差异。

[桌面复查](../product/PORTRAIT-TRIALS.md#native-check)中，切换软打样会改变画布的可见范围。100% 比较按照片坐标取交集并核对错开一像素的反例。三张全尺寸 RAW 的七份软打样整帧均与 TIFF16 按最近值降至 8 位的结果相同。实际可见区域合计 45 个通道值差 1 码，缩小的导出卡片另计。HDR 扩展轮中止，不签默认 HDR、实屏或 JPEG。

[同修订打样与后台批量](../product/P44-BATCH-PROOF.md)须同时查原生回执、源文件、完整配方、ICC 和像素。默认组的差异可用首次取样复现。关颗粒或显式指定不同种子时，两个独立对照组的 48 份批量成片与打样逐码相同。本轮观察到回执乱序，继续按请求编号及路径核对。 [界面复验](../product/P44-BATCH-PROOF.md#ui-grain-seed)另核每次可见值、五次手调保存、重开读回和后台文件。默认 0 仅确认请求值，未取得内部随机数。

[普通预览复验](../product/PORTRAIT-TRIALS.md#ordinary-display)固定片种、印片、胶片种子和白平衡。七份原尺寸文件逐一对照上轮主图及 ICC。100% 仅签收同一可见区，适屏按独立缩图报告残差。保留[松手重试反例](../../desktop/src/state/session-preview.test.ts)，分别验证旧交互失败、精细帧在途和再次拖动，检查最后调节值与画布。本机两图交替计时中，24 次正式拖动都看到新图并在松手后收到精细帧。逆光 100% 平移有一轮偏慢，保留长尾风险。 后续[中键平移](../product/PORTRAIT-TRIALS.md#pan-release)单独计松手，64 次正式落点与各自成片同区一致。程序直接平移没有松手，原长尾另留。

[试印采用复核](../product/PORTRAIT-TRIALS.md#raw-adoption)分开验证 800 像素试片、原尺寸细节和确认后文件。用[独立进程的能力差异](../../desktop/src/panels/matrixSession.test.ts)和[单张直扫转负片](../../desktop/src/panels/FilmTrials.detail.test.tsx)检查请求。未来版本从无胶片入口试选时仍可看，采用前按实际宿主检查能否保存。保留[可写、只读和半格反例](../../desktop/src/panels/FilmTrials.continuity.test.tsx)。只验试印入口，未穷举异常的旧文档组合。

**[立即放大的显存保护](../product/PORTRAIT-TRIALS.md#zoom-memory)。** 六格可点时仍有约 856 MiB 前台空闲缓冲。合入版首次放大触发 512 MiB 停批线。用[原尺寸缓存回读](../../engine/tests/host_view_tier_cache.py)和[宿主专项](../../engine/tests/host_memory.py)核对释放范围、重复回收、缓存命中与恢复像素。切行、关窗、宿主替换、超时和迟到回复另有[队列反例](../../desktop/src/panels/matrixSession.test.ts)。候选快速四轮 16 次未触线，最低观测空闲 1290 MiB。原版快速组已中止，速度仅比较另批稳定顺序。保留旧版宿主没有回收能力的限制。

**[同图重复与跨路线](../product/PORTRAIT-TRIALS.md#grain-glare)。** 复验记录实际预取、解码和显示档位。比较 PNG 时分别核对文件字节、ICC 和解码像素。固定种子的诊断结果单列，不能代替默认行为。

**[三张人像的缩览](../product/PORTRAIT-TRIALS.md#thumbnail-order)。** 原成片派生图的采样核对均差影响明显，转换顺序影响极值。等亮后 2383 局部亮边存在轻微混淆，核不同会改变结论。原尺寸六区与成片降位相同。真人交换入口时另记是否误选与回看次数。

**[私有打开与取消](../product/PORTRAIT-TRIALS.md#private-cancel)。** 原宿主在渲染阶段收到取消仍写出合成图片。嵌套打开曾清除外层任务标记。复验同时检查排队取消、原请求身份、已有目标字节、临时文件和恢复的缓存印片。保留交互宿主与管道导出的范围区分。

**冷启动与画质。** [建表分区](../../engine/src/core/cam16_rows.hpp)在部分线程无法启动时由当前线程完成剩余行。[分区回归](../../engine/tests/dump_setup.cpp)和两次完整初始化数据比对通过，另对照五个空间共 230,400 个色域表值。只改试印显示时，六格中位增加 168.5 毫秒，超过限定的 100 毫秒。并行建表后独立复测增加 42.5 毫秒，P95 增加 12 毫秒。保留低并发设备和跨平台待验项。

<a id="portrait-originals"></a>

**原片核对已结案。** 用户确认亲自删除了 A、B 原片所在的两个目录，两份原件无法完成终检，按用户删除记录，未计入原件复核通过数。C 原件的文件标识、内容、修改时间和同名前缀文件清单与初查一致。三份隔离副本的内容校验值均与各自原片初读值一致。保留副本与试印证据，不恢复目录。

| 风险 | 已有证据 | 要排除的反例 |
| --- | --- | --- |
| 配方错了，文件仍与打样一致 | [P-44](PRODUCT.md#p44) 证明指定尺寸下的显示精度。研究另有[错误亮度对照](RESEARCH.md#v5-order) | 先验实际印片、放相绝对值、保留项和当前修订，再比同目标打样与成片。更新中或绘制失败不能沿用旧确认 |
| 亮度差掩盖肤色和质感 | [三张人像](../product/PORTRAIT-TRIALS.md#image)已分别核普通预览、成片和等亮度，未做人评 | 原亮度、等亮度分别看，保留看不出差异的结果。核高光过渡、肤色、发丝、暗部、颗粒及光晕。盲评和独立物理参考各自判定 |
| 操作变少却更易选错 | [六格脚本对照](../FILM-TRIAL-MATRIX.md)减少了点击，部分放大变慢，另有[后台中断](#host-exits) | 真人在桌面核对放大位置、目标、版本、误选、纠错和总等待。来源改回原值仍须重新确认，隐藏项、未选项和手调不能被改写 |

<a id="host-exits"></a>

## 宿主退出与试印中断

截至产品 [f61935cd](https://github.com/Markhhyu/ClearRoll/tree/f61935cdc31f29ecd624aa44f25d4b7a1991b729)，以下是独立观察，均未定位根因。保留失败时的构建、输入类型与操作顺序，不把后台中断直接判成进程退出，也不合并计算发生率。

| 证据 | 观察与处理 | 哪些条件仍未验证 |
| --- | --- | --- |
| [#485](https://github.com/Markhhyu/ClearRoll/pull/485) · Windows MinGW 附加序列 | 合成 DNG、PNG 和半格切换。增加调用编号后原版和候选均在导出对照前的第 39 次请求 `preview_image` 退出，代码 `0xc0000374`。缩短序列未复现 | 保留完整序列与宿主版本，区分首次退出的位置与后续对照。不能凭 P-13 交付验证通过或短序列正常关闭此项 |
| [#493](https://github.com/Markhhyu/ClearRoll/pull/493) · 已弃用的前台方案 | 前台宿主另开会话，第二张打开时曾意外退出。改为独占空闲后台进程并与批量任务互斥 | 隔离只保护前台。其他路径再现时核对进程角色、最后一条请求和退出状态，不为重测恢复旧方案 |
| [#494](https://github.com/Markhhyu/ClearRoll/pull/494) · 三张试印 | 补查 #493 基线时，混合输入 PV2 曾在进入印相同步预览前出现一次后台中断。Windows 调试版 PV1、PV2 在公开 A7 IV 样本加两张合成图上另验单张采用 A、隐藏 B、只比 C，重开后 C 的四项均保留 | 从六格、单张采用到退出的完整流程只在全合成输入上两版走通。混合输入稳定性仍缺证据。故障提示和真实中断分开验收 |
| [#495](https://github.com/Markhhyu/ClearRoll/pull/495) · [试印状态](../FILM-TRIAL-MATRIX.md) | 旧版合并提示。Windows 桌面实际占用后台，公开 A7 IV 三份副本与全合成输入均为零行，关闭后配方字节及修改时间不变。释放后全合成 PV1、PV2 分别完成六格。启动失败、在途失败后撤下画面和迟到结果不能恢复旧轮次，均由[受控用例](../../desktop/src/panels/TrialMatrix.test.tsx)验证 | 该轮未复现真实退出，也未定位 #494 那次中断。下次发生时分别记录进程角色、最后请求、退出状态、前台是否可用和后台是否释放。未验混合输入稳定性，继续保留单张退路 |

**P-17 · 2027-01-01 [混合输入受控退出](../FILM-TRIAL-MATRIX.md#worker-loss)。** 真实 Windows 桌面与合成 DNG、PNG，PV2。原版延迟通知后收到 `not_running`，仍能退回六格查看差异。修复版原尺寸请求收到回执后直接提示中断，画布和差异为零。正常通知、延迟通知各一次，原前台继续编辑和保存，两次手动重开均换新后台。受控终止未改三份输入和已存编辑，不等于自然中断复现或整机强停恢复。保留 #494 的缺口。

**P-28 · [撤销拒写后遇到外改](../product/PHOTO-WORKFLOW-5.md#close-conflict)。** Windows 实测分开核对先关窗、先收到变更、只改邻片及取消后强停。原生拒绝、窗口保留和保存图标分别判定。`8808372d` 曾误报已保存，[#558](https://github.com/Markhhyu/ClearRoll/pull/558) 对照未再误报。不能凭图标强停。

**另查 P-07。** [试印计时预跑](../FILM-TRIAL-MATRIX.md)混用相机与合成图元数据时，只切图也会重算片幅、边框和日期参数并更新版本。该预跑已剔除。以元数据匹配与错配、只切图与打开六格分别对照，核对配方和修订，区分必要适配与意外保存。该现象不能归因于六格写入。

**P-28 · [保存中撤销](../product/PHOTO-WORKFLOW-5.md#undo-save)。** 已确认的撤销在切回和重开后保持。写入被拒时留在 B，画布为撤销稿，正式文件仍为上版。原版旧绿点曾与失败提示并存，不能用作成功依据。解除占用后重新点邻片并核对正式文件。

**P-28 · 2027-01-01 [连修三张](../product/PHOTO-WORKFLOW-5.md#edit-chain)。** A 已确认，B 从阴影 20 改到 49，C 无手调。正常关闭对照与五个强停时点均按 B 的正式文件恢复。只改 B 曝光再重开仍区分这两版。A 的文件和画面不变，C 的默认配方与手调分开判。[保存时切向邻片](../product/PHOTO-WORKFLOW-5.md#switch-save)已另核回执归属。整组接管和断电另验。

**P-28 · 2027-01-01 [多入口与调色稿](../product/PHOTO-WORKFLOW-5.md#multi-editor)。** 原版拒绝过期写入后仍亮绿，邻片写入也能误停当前图。修复后 130 ms 待写与冲突均不显示已保存，原生回执相同才排除历史路径。两版各 6 组隔离 Windows 实测。回执逆序、切换、溢出和读失败另有单测。未确认为正式版本的窗口稿强停可丢失，预存预设只验证调色取回。

**P-28 · 2027-01-01 [窗口稿、试印和文件版本](../product/PHOTO-WORKFLOW-5.md#export-conflict)。** 合成 DNG 实测。已知冲突仍能点采用并反复要求重开，修复后标明草稿并禁用采用。正式文件版本过期时拒绝导出。普通保存失败且基线有效时，校样和同版 PNG 像素一致。重开后的默认颗粒均差 0.597 级、峰值 7 级，固定种子后零差。不同版对照可分，不外推实拍画质。

**P-28 · 2027-01-01 [排队、执行和重试](../product/PHOTO-WORKFLOW-5.md#export-queue)。** Windows 合成 DNG，锁前可保存新手调，持锁时另一窗口写入被拒。自动换名保留原任务，过期稿重提零写入，确认重载后按新版出片。仅改阴影的两版均差 4.216 级，原摘要无法区分。修复摘要和解锁后固定来源失败，20 对同条件校样与文件均逐字节一致。全局手调关闭、Cineon 及首次主体识别提示仅作界面和状态回归。落盘后丢回执见 [Q-08 单张中断](../product/PHOTO-WORKFLOW-5.md#export-interruption)，限独立验证范围。

**P-28 · [快速切图与保存](../product/PHOTO-WORKFLOW-5.md#switch-save)。** Windows 隔离三张 DNG。原生保存失败后，`8808372d` 仍显示上次成功的绿点。错误文字、内存稿和正式文件须分别查。解锁再点邻片可续写。未发现 B 回执把 C 标为已保存。画布按实际显示代次与配方核对，默认颗粒与眩光开启时另记不同打开路线的差异。

**P-28 · 2027-01-01 [编辑进程强停](../product/PHOTO-WORKFLOW-5.md#edit-interruption)。** 单张合成 DNG 复验正常关闭和七个异常退出窗口。临时文件只写一半或同步完毕都不应取代正式配方。替换已完成而前台未收到确认时，重开应读新配方。另构造进程号和序号复用，原版报文件存在，修复后在不改旧文件的情况下保存。与试印后台中断、自然退出原因、系统断电和多张恢复分开验收。

**P-28 · [拒写后的关窗与重试](../product/PHOTO-WORKFLOW-5.md#close-undo)。** 警告关闭后保留编辑器。重试成功后旧错误阻止定调由 [#582](https://github.com/Markhhyu/ClearRoll/pull/582) 修复，待写或冲突时沿用上次绿点由 [#558](https://github.com/Markhhyu/ClearRoll/pull/558) 修复。均已合入，分项复验范围见[对账](DELIVERY.md#v5)。

## 先查可能改变用户照片的路径

按[本轮范围](../product/ROADMAP-5.md#sequence)处理现实风险。下表保留各入口的验收条件，P-26 至 P-28 未过仍阻断新增组写。没有新反例或受影响的改动时，不因清单仍有待验项就追加同类外围测试。

| 编号 | 目标 | 状态 | 证据 | 下一步与通过条件 |
| --- | --- | --- | --- | --- |
| Q-01 | P0 批量人像切页后保留排除项 | 面板与开发桌面通过[切页复核](../product/PHOTO-WORKFLOW-5.md#portrait-scope) | [切页重挂](../../desktop/src/panels/RightRail.tsx#L55) · [面板测试](../../desktop/src/panels/rail/grade/PortraitBatchPanel.test.tsx) | [A、B 预览与撤销](../product/PHOTO-WORKFLOW-5.md#portrait-scope)。真机另核排除行无写入、全跳过保留上笔撤销、后续手改不被撤回。关联 P-21、P-28。 |
| Q-02 | P0 人像保存后的读回失败 | [桌面实写丢回执](../product/PHOTO-WORKFLOW-5.md#portrait-scope)与合成注入已复现，原生异常分类待核 | [写后读回](../../desktop/src-tauri/src/workspace.rs#L151-L157) · [失败分支](../../desktop/src/state/portraitBatch.ts#L140-L154) · [确认数与撤销范围](../../desktop/src/panels/rail/grade/PortraitBatchPanel.test.tsx) | [#464](https://github.com/Markhhyu/ClearRoll/pull/464) 将工作区释放失败单独告警，保留已确认行和撤销记录。逐行写后读回失败仍须独立验证。写入、撤销均须在原生隔离库区分提交前拒绝与落盘后失败。核对文件、重开与新手改。未知不得自动重试，仍需修正底层跳过分类。关联 P-10、P-28。 |
| Q-03 | 批量人像应用、撤销时停止 | 合成面板确认缺主动停止 | [仅扫描有停止控制器](../../desktop/src/panels/rail/grade/PortraitBatchPanel.tsx#L48) · [逐行循环](../../desktop/src/state/portraitBatch.ts#L118) | 对照主动停止与撤权。停止后不启动下一张，区分已写、未写、未知，重开只撤销本次成功且未改者。[#445](https://github.com/Markhhyu/ClearRoll/pull/445) 的撤权覆盖不能代替主动停止。 |
| Q-04 | 导出队列背压与逐项完成 | 断言缺口 | [分段队列](../../engine/host/export_pipeline.hpp#L50) · [现有测试](../../engine/tests/host_export_pipeline.cpp#L52) | 入口在类内未见深度上限，先核上层准入。阻塞下游再测各级峰值、每个任务仅完成一次、取消和排空。现有计数与并发峰值不能证明这些性质。 |
| Q-05 | 并行测试是否误连旧前端 | 有历史反例 | [服务配置](../../desktop/playwright.config.ts#L36) · [记录](../VERIFY-CHECKLIST.md#L570) | 两工作树分别构建，核服务端口、目录与版本归属。已有服务来源不明即停，隔离 Storage 及后端。 |
| Q-06 | 验收报告可追溯 | 编辑模式已核执行，构建来源仍需复核 | [#488](https://github.com/Markhhyu/ClearRoll/pull/488) [适用范围](../VERIFY-CHECKLIST.md#edit-regressions) · [统一脚本](../../scripts/agent-verify.mjs) · [模板](../../.github/PULL_REQUEST_TEMPLATE.md) | 编辑模式核实际宿主、回执、跳过和零用例。摘要不能证明已按当前提交重编。核对源码、构建、作业与脱敏报告，另验桌面和实拍。其他模式仍须逐项检查跳过原因。 |
| Q-07 | 产品路径改动后的组合回归 | 多项交叉 | [#441](https://github.com/Markhhyu/ClearRoll/pull/441) [#456](https://github.com/Markhhyu/ClearRoll/pull/456) [#460](https://github.com/Markhhyu/ClearRoll/pull/460) [#461](https://github.com/Markhhyu/ClearRoll/pull/461) [#462](https://github.com/Markhhyu/ClearRoll/pull/462) [#466](https://github.com/Markhhyu/ClearRoll/pull/466) · [比较与写入](../product/PHOTO-WORKFLOW-4.md#single) | [人像批次反例](../../desktop/src/app/desktopControl-portrait-undo.test.ts)覆盖全部跳过时消耗预览并保留上次撤销、部分写入只撤销确认行。模拟端口不证明真实通信可靠。分开测服务端生成、客户端接收、桌面回信、撤权、无变化、换图和手改。先锁定组合提交，检查每个入口的计划失效与重新比较。 |
| Q-08 | 同名导出、回执及登记 | 内容核对已修，[单张](../product/PHOTO-WORKFLOW-5.md#export-interruption)与[三张回执边界](../product/PHOTO-WORKFLOW-5.md#batch-interruption)已核，大批待验 | [#485](https://github.com/Markhhyu/ClearRoll/pull/485) [#467](https://github.com/Markhhyu/ClearRoll/pull/467) · [#440](https://github.com/Markhhyu/ClearRoll/pull/440) [#453](https://github.com/Markhhyu/ClearRoll/pull/453) [#463](https://github.com/Markhhyu/ClearRoll/pull/463) [#465](https://github.com/Markhhyu/ClearRoll/pull/465) · P-12、P-13 | 任务开始后才出现同名目标，再模拟写成但回执缺失、字节数不明及登记冲突。先核原路径再决定，文件数、版本、配方、登记逐一相符。 |

**Q-08 · [三张换件对照](../product/PHOTO-WORKFLOW-5.md#registration-swap)。** 已核相同长度和时间、相同字节不同身份、移走和两张独立登记。仍逐一核文件数、版本、配方与登记。

**Q-08 · [编辑草稿时另一入口换版](../product/PHOTO-WORKFLOW-5.md#post-conflict)。** 拒绝旧请求后仍需保留窗口里的文案和原封面位置。对照无冲突保存、保存前换版、核验后提交前换版、先保存后换版及重开。确认预览仅更新本地选择，随后保存才允许写库。关闭前未保存的内存文案不保证恢复。

**Q-08 · [同渠道冲突与跨渠道保存](../product/PHOTO-WORKFLOW-5.md#post-channel)。** 核查当前窗口、另一入口的项目凭据、原生拒写、重读后的请求和落库结果。旧确认不能套到后来更新的文案，重试不得重复写入。保持成片、封面引用和各自的本地发布标记可查。 [封面暂缺时跨渠道保存](../product/PHOTO-WORKFLOW-5.md#post-restore-channel)另核可用照片、历史引用和库中完整顺序。明确拒写只重试一次，未知回执仍需另查。

**Q-08 · [同名文件复位](../product/PHOTO-WORKFLOW-5.md#post-restore)。** 先核每个项目自己的回执，再查标记、可选项和草稿顺序。原版重开仍保存错误封面。集成回归同时检查原件复位、[跨入口换版](../product/PHOTO-WORKFLOW-5.md#post-conflict)时保留未提交稿、明确确认后只存新回执。旧版已经存错的顺序仍需手动纠正。

### 批量确认与写后核对

原版面板保留了预览，却在切页重挂后丢失排除项。候选把两者放在同一份会话状态里。另一个入口的[实时人像清单测试](../../desktop/src/app/desktopControl-portrait-scope.test.ts)核对七份报告与六对图像的差别。两组均使用合成候选，无法证明人脸测量、真人审阅或原生文件恢复。

**Q-02 异常对照。** 隔离目录实写合成 JSON，运行前端应用与撤销逻辑，以替身模拟原生交换、修订和异常。写前拒绝与写成后返回同一冲突错误都报零张确认。A、B、C 各写一次，仅 B 写后读回失败，实际写三张，确认两张。手改 C 后撤销只恢复 A，B 保留未确认的改动，C 未被覆盖。另一组两张均恢复，读回失败一张，只确认一张。未在 Rust 存储层注入，不能据此确认真机异常后的恢复能力。

面板显示确认数、未确认时的核对提示和当前可撤销路径。上次确认写成 A、本次 B 未收到修订时，撤销仅涉及 A，须另核 B。底层仍把读回错误列作跳过。[#464](https://github.com/Markhhyu/ClearRoll/pull/464) 处理拿到修订后的锁释放异常，[#466](https://github.com/Markhhyu/ClearRoll/pull/466) 处理实时工具全跳过后的旧撤销，均不覆盖写后读回。

**Q-03 操作边界。** 合成扫描在 A 后取消，未启动 B。模拟实时工具在 B 撤权，未启动 C。面板在应用与撤销各自首行等待期间均无停止按钮，释放首行后继续第二行。保留[扫描及撤权回归](../../desktop/src/state/portraitBatch.test.ts)，后续另核主动停止与跨进程恢复。

## 结构与修改频率

以文件大小定位复核入口，以修改频次决定拆分时机。行数包含空行、注释和文件内测试，频次为最近 100 个主线一父提交中触及该路径的提交数，同次合入只计一次。不同模块之间的行数不评价好坏。

| 范围 | 文件 | 行数 | 至少千行 | 最大文件 | 高频路径示例 |
| --- | ---: | ---: | ---: | --- | --- |
| desktop/src | 246 | 49,385 | 8 | state/session.ts 3,069 | state/session.ts 14 次，windows/LibraryView.tsx 8 次 |
| desktop/agent | 9 | 2,157 | 1 | workspace.ts 1,100 | workspace.ts 9 次 |
| desktop/src-tauri/src | 52 | 20,316 | 2 | host.rs 1,418 | lib.rs 11 次，agent/edit_patch.rs 5 次 |
| engine/src 原生 | 88 | 32,703 | 7 | pipeline/pipeline.cpp 4,795 | pipeline/engine.cpp、pipeline/pipeline.cpp 各 2 次 |
| engine/host | 94 | 26,418 | 8 | session_handlers.cpp 1,772 | session_handlers.cpp 4 次 |
| engine/src/shaders | 100 | 7,483 | 0 | vulkan/spk_overscan_body.glsl 465 | vulkan/spk_view_pack.comp 1 次 |

复核时以 `git ls-tree -r --name-only af74e93d` 枚举 Git 对象，按 blob 分行。前端取 ts、tsx，Node 取 ts，Rust 取 rs，原生取 cpp、h、hpp、c、cc、inl，着色器取 comp、glsl。排除 `.test.`、`.spec.`、test、tests、generated、vendor 目录与独立 tests.rs。用 `git log -100 --first-parent --diff-merges=first-parent --name-only --pretty=format: af74e93d` 统计相同路径。该窗口不涵盖全部历史，也不估算测试覆盖率。

| 编号 | 目标 | 状态 | 证据 | 下一步与通过条件 |
| --- | --- | --- | --- | --- |
| Q-09 | 降低多人修改热点的成本 | 建议随变更治理 | [会话](../../desktop/src/state/session.ts) · [桌面入口](../../desktop/src-tauri/src/lib.rs) · [Node 工作区](../../desktop/agent/workspace.ts) | 同一写入路径指定一个集成人。改动时拆单一职责，先固定保存、取消、回退反例。引擎低频大文件暂不整体重写。 |
| Q-10 | 规则执行与例外追溯 | 规划同步提醒试行 | [CI](../../.github/workflows/desktop.yml) · [本地与 CI 提醒](../VERIFY-CHECKLIST.md#plan-sync) · [开发规则](../../AGENTS.md) | 逐项列出适用检查、实际执行、未执行原因、独立复核和回退。首轮回放漏掉 [#488](https://github.com/Markhhyu/ClearRoll/pull/488) 的验收工具改动，已补规则和[用例](../../scripts/check-plan-sync.test.mjs)。按 PR 复核提醒、漏报和返工，暂不拦截。检查通过不自动授予合并权限。仓库保护配置单独核实，变更另议。 |
| Q-11 | 旧接口需求与当前契约一致 | 文档标记滞后 | [R4 仍标 open](../../desktop/PROTOCOL-REQUESTS.md#L76) · [no_film 契约](../../desktop/HOST-PROTOCOL.md#L566) | R1、R3 已落地，R2 部分拒绝。R4 先查 hello、打样、导出及不支持时回退，再决定是否关闭旧条目，避免重做。 |
| Q-12 | 工程负责人 · 双平台类型检查成本 | 待等价复核 | R-54 · [工具链对照](https://github.com/Markhhyu/ClearRoll/blob/d09afa74/docs/imaging-next/TOOLCHAIN.md) | 按下列条件评议，架构检查与 ESLint 保留 TS6 API。 |

<a id="toolchain"></a>

**Q-12 · 工程基础设施。** 历史本机三个项目仅类型检查的中位数从 27.812 秒降到 1.329 秒。先在 Windows 和 Linux 对齐输入清单与编译选项，放入已知错误和正常对照，比较退出状态、诊断位置、构建、冷暖耗时和维护成本。交叉核 Q-05、Q-06 的运行来源，按 Q-09～Q-11 记录重复规则与返工。漏检、路径不全或没有可重复净节省就保留 TS6。

## 验收复核方式

1. 从[交付表](DELIVERY.md)找任务关联的 PR 头提交、合入提交和实际检查。若报告源提交更早，逐路径说明差异及可复用范围。历史 CI 失败要区分作业取消、真实失败和后续重跑。
2. [前端检查](../../desktop/package.json)含类型、lint、架构、死代码等检查。浏览器模拟可覆盖状态及界面。Rust、引擎、物理与真机检查按[验证矩阵](../VERIFY-CHECKLIST.md)另选，不能把打包跳过记作产品测试失败。
3. 复核时分别记录正常对照、故障反例、重启读回、用户可见结果及取消回退。实拍只用获准的隔离副本，原始材料、设备身份、原始日志和配置留在本地。对外只保留脱敏结论。未确认写入结果先对账。
4. 规划完成、实现、验证、合入、发布分别更新。独立评审要有可追溯结论，GitHub 评审条数不能代表其他渠道验收。无测试或零用例均不得自动转成通过。
