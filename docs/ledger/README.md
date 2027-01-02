# ClearRoll 项目台账

**[五条主线与阶段安排](../product/ROADMAP-5.md#sequence)**　[研究交接](RESEARCH.md#independent) · [产品评议](PRODUCT.md#intake) · [摄影验收](../product/PHOTO-WORKFLOW-5.md#five-checks) · [工程条件](QUALITY.md#toolchain)

**近期摄影任务是让摄影师选准一套印相。** 从[顺光、逆光、室内混合光三张人像](../product/PHOTO-WORKFLOW-5.md#trials)开始。P-44 核无胶片底片与 50D 配 2383、2393 的高光、肤色和质感，P-17、P-22、P-24 在真实桌面核选片、纠错、单张交付与手改保护。只读试印与存储评审并行，已解释的输出差异不重复测试。

[重开同图时颗粒是否变化](../product/PORTRAIT-TRIALS.md#grain-glare)已在合成 DNG 上分开验证普通预览与 PNG。跨打开路线的纹理变化与三张实拍的缩览判断分别记录。

**从这里接手第五版。** 在[交付表](DELIVERY.md#v5)核对最新对账提交及在途 PR，再按[产品进展](PRODUCT.md#v5-progress)或[研究交接](RESEARCH.md#independent)找到证据。开工前对照远端目标与正在修改的文件，不能把下方统计快照当成实时状态。

[精细打样与成片](../product/P44-PROOF.md#proof-order)已补颗粒开启、交换顺序和重开。实拍人像的观感判断与这次合成图验证分开。

**按[第五版分工](../product/ROADMAP-5.md#sequence)接手。** 产品并行做 [P-22 桌面首段](PRODUCT.md#p22)和三张实拍选择。P-26 至 P-28 处理[整组恢复前置](../product/PHOTO-WORKFLOW-5.md#recovery)，成片、恢复或授权缺一，P-29 保持只读。研究从[独立研发任务](https://github.com/Markhhyu/ClearRoll/blob/research/imaging-next/docs/imaging-next/WORK.md#independent)选题，R-05 保留既有证据。这里的[研究索引](RESEARCH.md#independent)只跟踪跨线决定。旧作品兼容[暂缓](../product/ROADMAP-5.md#scope)，仍保护原片、现有文件和当前编辑。

出现[外部编辑警告](../product/PHOTO-WORKFLOW-5.md#close-conflict)时，取消重载可保留窗口里的调色。需要留一份时先另存预设，再决定是否重载。预设不保证保存全部编辑历史。

首批编辑、构图、交付归属和正常关窗已有主线修复。[三张恢复与争写](RESEARCH.md#storage)已有研究候选对照，产品已核[单张编辑强停](../product/PHOTO-WORKFLOW-5.md#edit-interruption)、[多入口提交](../product/PHOTO-WORKFLOW-5.md#multi-editor)、[冲突时的试印与导出](../product/PHOTO-WORKFLOW-5.md#export-conflict)和[捕获后的重试](../product/PHOTO-WORKFLOW-5.md#export-queue)，[连修三张](../product/PHOTO-WORKFLOW-5.md#edit-chain)也已按各自的正式配方重开。整组接管仍待验。三张试印与印相风格比较只读，混合输入中断见[质量台账](QUALITY.md#host-exits)。[正式版 4.1.0](https://github.com/Markhhyu/ClearRoll/releases/tag/v4.1.0)不含第五版改动。

[快速切图时保存的是哪一张](../product/PHOTO-WORKFLOW-5.md#switch-save)已有主线实测。写入失败仍可能亮绿，需看错误提示并核对文件。[#558](https://github.com/Markhhyu/ClearRoll/pull/558) 的提示修复仅在隔离候选验证。

[精细打样与后台批量](../product/P44-BATCH-PROOF.md)列出三图交错顺序、文件核验和可复现的颗粒差异。[打样前固定颗粒](../product/P44-BATCH-PROOF.md#ui-grain-seed)补充实际操作与恢复默认的差别。需要精确复交时保留已核对的文件。

[撤销后立即切图](../product/PHOTO-WORKFLOW-5.md#undo-save)已分开核对画布、正式文件和保存回执。临时文件写完仍可能在重开后读到撤销前的版本。

[研究复盘与整体设计评估](ASSESSMENT.md)保留三端实测、五项设计取舍与停止理由。原始清点截至 2026-12-29 16:47 UTC+8，产品 `0aa751fc`、研究 `80f4948a`。历史反例用于复验，当前进度按后续交付判断。

[撤销写入被拒后怎么退出](../product/PHOTO-WORKFLOW-5.md#close-undo)已用真实窗口核对。保留窗口并解除占用后再关，强停会丢失只在内存里的撤销稿。

| 要回答的问题 | 查哪里 | 怎么用 |
| --- | --- | --- |
| 还有什么要做 | [产品工作流](PRODUCT.md) | P-01 至 P-52，含现版验收、选片、单张、同步、交付、研究评议和暂停项。先看本轮交付，再核 P0 风险与前置条件。 |
| 试过什么，为什么停止 | [成像研究](RESEARCH.md#independent) | 五线按 R-01 至 R-54 对照原反例与产品决定，历史结论按批次保留。已有失败不能作为新一轮授权。 |
| 老规划是否漏项 | [架构遗留](LEGACY.md) | 12 项跟进决定，另有 F2 全部 30 条原始明细的索引。 |
| 质量风险在哪里 | [代码与验收缺口](QUALITY.md) | Q-01 至 Q-12，结合原反例与新增稳定性记录，区分已观察症状、根因和未覆盖路径。 |
| 谁在改，已合入什么，证据够吗 | [分支与交付](DELIVERY.md#v5) | 先看第五版增量，再查第四版统计。PR 检查、主线 CI 与安装包分别判断。 |

原始 115 条记录按决定编号。单项可能对应多个 PR，研究源头和产品复现各保留一条，不能直接加总成未完成需求或按数量计算进度。现行决策见[第五版总规划](../product/ROADMAP-5.md)和[摄影任务](../product/PHOTO-WORKFLOW-5.md)。[第四版](../product/ROADMAP-4.md)、[第三版](../product/ROADMAP.md)及[旧工作流](../product/PHOTO-WORKFLOW.md)保留原反例。计划中的“尚未开工”是成文时状态，交付进度按提交和验收记录核对。

P-13 和 Q-08 的[换件后封面复核](../product/PHOTO-WORKFLOW-5.md#post-restore)区分已归档的发布历史、当前可选成片和保存的草稿顺序。

P-13 和 Q-08 的[跨入口换版](../product/PHOTO-WORKFLOW-5.md#post-conflict)分别核对当前窗口草稿、项目里最后一次保存和成片回执。

[P-13 与 Q-08 的渠道并发对照](../product/PHOTO-WORKFLOW-5.md#post-channel)区分同渠道文案冲突、其他渠道的独立改动和过期的 CLI 项目凭据。

## 第四版当时的缺口排序

以下为历史快照，旧作迁移和当时的排序不再用于第五版排期。责任列给出承接角色，具体接单以原任务或 PR 回执为准。每项先对账已有证据，仅补差异。外部发布、真机数据、持久化和扩大写入仍需各自授权。

| 顺序 | 责任与关联 | 已有依据 | 下一步和退出条件 |
| --- | --- | --- | --- |
| 1 | 产品集成人、独立验收 · P-01、P-02、P-07 | 旧作迁移、镜头重开、宿主与导出有版本记录 | 锁定候选，按标签后差异决定补验清单。重开旧作、版本和输出一致，未覆盖项不得沿用旧结论。 |
| 2 | 桌面与 CLI/MCP · P-03 至 P-10、P-14、P-21、Q-01 至 Q-03、Q-07 | [#441](https://github.com/Markhhyu/ClearRoll/pull/441)、[#456](https://github.com/Markhhyu/ClearRoll/pull/456)、[#460](https://github.com/Markhhyu/ClearRoll/pull/460) 至 [#462](https://github.com/Markhhyu/ClearRoll/pull/462)、[#464](https://github.com/Markhhyu/ClearRoll/pull/464)、[#466](https://github.com/Markhhyu/ClearRoll/pull/466) 有分项证据 | 同一组合先测比较失败、丢回信、换图、撤权和手改，再验重复操作与撤销。未知不自动重写，任何误写先停对应入口。 |
| 3 | 导出与项目 · P-11 至 P-13、Q-08 | [#440](https://github.com/Markhhyu/ClearRoll/pull/440)、[#453](https://github.com/Markhhyu/ClearRoll/pull/453)、[#463](https://github.com/Markhhyu/ClearRoll/pull/463)、[#465](https://github.com/Markhhyu/ClearRoll/pull/465) 覆盖不同层 | [单张中断](../product/PHOTO-WORKFLOW-5.md#export-interruption)已有桌面候选。[三张部分完成](../product/PHOTO-WORKFLOW-5.md#batch-interruption)已核，续核目标移走和登记部分失败。逐张核盘，零覆盖、零重复、零假成功。 |
| 4 | 同步与存储 · P-23 至 P-29 | 预览和合成判断已有，缺真实恢复 | 先评审记录上限、归属、删除与迁移。未获准或不能证明只撤销本批未再改动者，保持预览。 |
| 5 | 摄影流程复核 · P-30 至 P-34 | 三张对照、七张越界、100 选 24 有既定判据 | 前置通过后再做手工对照。三张须稳定少一步，第七张不得越界，再评议真实小组。30% 为整组待测目标。 |
| 并行静态准备 | 研究负责人 · R-01 至 R-06 | [#438](https://github.com/Markhhyu/ClearRoll/pull/438)、[#447](https://github.com/Markhhyu/ClearRoll/pull/447) 已有结论，[#457](https://github.com/Markhhyu/ClearRoll/pull/457)、[#459](https://github.com/Markhhyu/ClearRoll/pull/459) 分开跟进。前者首批采集失败，后者另有合成对照 | 不重复首两轮。先判同名换版能否在桌面触发，核对两份机型用例及 F01 专项，不重派 C1。仅一个主要设备问题，产品优先。 |

**导出与项目 · P-11 至 P-13、Q-08 · [三张换件对照](../product/PHOTO-WORKFLOW-5.md#registration-swap)。** 已核部分登记、原件移走和强停。另核目标晚到、取消、丢回执和登记失败。逐张核盘，零覆盖、零重复、零假成功。

**关联复核**　R-01 → P-38，R-02、R-03 → P-39，R-04 → P-42，R-07 → P-40，R-09 → P-44，R-14 → P-43，R-34 至 R-36 → P-08、P-09、P-11、P-23，R-37、R-38 → P-41。同一问题保留原编号和原复核者，不因跨分支重复立项。风险相同的改动由同一负责人核对组合版本，文档、静态评审与不重叠的设计可以并行。

## 验收证据按版本使用

下表摘录已有脱敏记录，未在本次盘点重跑。完整报告或私人材料不入库。新发现的记录按所测提交追溯，证据冲突时保留两份并标出差异。

| 证据基线 | 已有结果 | 不覆盖 |
| --- | --- | --- |
| `9aadb849` · [#430](https://github.com/Markhhyu/ClearRoll/pull/430) 后候选 | 手动镜头重开、24 个原尺寸 TIFF、10 组 19 步桌面检查 | 不能单独证明带胶片的大图批量与之后的协议变化 |
| `86eddf40` · [#435](https://github.com/Markhhyu/ClearRoll/pull/435) 后候选 | 4.0.1、4.0.2 旧编辑迁移，大图带胶片逐张和队列 3/3 一致。10 组 19 步、[#434](https://github.com/Markhhyu/ClearRoll/pull/434) 双端交错读写有记录 | 148 个 Playwright 为模拟宿主。前端单测有 2 项真实宿主另跑，Rust 默认忽略 3 项。Linux 图形桌面、跨设备另列 |
| `f31ebe02` · [#439](https://github.com/Markhhyu/ClearRoll/pull/439) 标签包 | Windows 隔离桌面与实际宿主、单张导出、更新检查、模型安装重开与移除有记录 | 旧作深迁移及大批处理沿用前一候选，Linux 构建不等于图形实测。标签后改动未随此版发布 |
| [#456](https://github.com/Markhhyu/ClearRoll/pull/456) 与 [#460](https://github.com/Markhhyu/ClearRoll/pull/460) 早期组合 | [#456](https://github.com/Markhhyu/ClearRoll/pull/456) 的 `037b50bf` 试合记录有 14 项打分用例通过。[#460](https://github.com/Markhhyu/ClearRoll/pull/460) 在 [#440](https://github.com/Markhhyu/ClearRoll/pull/440) 后另跑真实桌面换图、撤销与重开 | 试合副本未提交。未以同一最终组合完成全部真实桌面场景，不能直接关闭 Q-07 |

## 后续怎样维护

1. **登记**　用稳定编号搜索目标和反例，核对[开放 PR](https://github.com/Markhhyu/ClearRoll/pulls)、分支、已有认领及研究停止条件。按 P、R、A、Q 各自递增，不复用旧编号。需求或收益待核时，写明潜在改善和如何取得证据。建立基准与验证可行性可以作为首个阶段。
2. **认领**　写清目标分支、唯一写入者、复核人、依赖、允许修改的文件、资源与停止条件。运行中使用独立工作树及输出。无人回执标待确认，不能凭分支名推定在做或空闲。
3. **验收**　开工前记正常对照、反例与通过线。随代码或研究结论更新原条目，链接 PR、实际构建、检查、实测、缺项和复核入口。区分模拟、真实宿主、真实桌面、实拍与跨设备。头提交变化后重核影响范围。阶段依赖、技术取舍、产品目标或验收变化同时修订对应规划。
4. **收尾**　独立复核和剩余风险分列，获准合入后补合入提交，发版后补标签。清理仅处理已核实的本任务临时对象。保留负结果、阻断、返工及恢复条件。分列预估、明确限制及来源、实际工作量、等待与设备占用。实耗不明就标未知。
5. **刷新**　以 [AGENTS.md](../../AGENTS.md) 为准。每次交付只维护受影响的行，产品承接研究要回填验证范围和未解决问题。双周或专项盘点再按同一时间窗更新统计，产品标签至主线按一父历史去重，直推单列。原始失败和当时的判据保留。按[第五版排期](../product/ROADMAP-5.md#sequence)复评储备项，包括因时间推迟的旧项。写明放弃的损失、缺什么、谁来补、下次检查的条件。

新增任务可复制下面一行，先写入对应主题表。未开工项无需预建分支。

| 编号 | 目标 | 状态 | 证据 | 下一步与通过条件 |
| --- | --- | --- | --- | --- |
| 对应系列的下一号 | 用户场景与优先级 | 待评估 / 待验 / 受阻 / 长期储备 / 结束 | 需求出处、负责人、复核人、目标与版本、PR、实测或缺项 | 依赖、反例、阶段成果、预期收益、复评、停止和回退条件 |
