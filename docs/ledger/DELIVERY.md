# 分支、PR 和验收对账

[回到台账](README.md) · [当前开放 PR](https://github.com/Markhhyu/ClearRoll/pulls) · [已合入记录](https://github.com/Markhhyu/ClearRoll/pulls?q=is%3Apr+is%3Amerged) · [分支](https://github.com/Markhhyu/ClearRoll/branches/all) · [实际作业](https://github.com/Markhhyu/ClearRoll/actions)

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

## 产品待审与草稿

| PR 与范围 | 关联项 | PR 头 → 合入提交或状态 | CI 成 / 跳 / 待 / 其他 | 验收记录与待核边界 |
| --- | --- | --- | --- | --- |
| [#441](https://github.com/Markhhyu/ClearRoll/pull/441) 比较缺图与 CLI 输出 | P-02 P-03 P-04 | [7c9e2e1d](https://github.com/Markhhyu/ClearRoll/commit/7c9e2e1db26fdfb177feb921fd968b650095be3f) → 开放 · 待算 | [9/3/0/0](https://github.com/Markhhyu/ClearRoll/pull/441/checks) | 4.1.0 上 Node、Rust 合成 PNG 与真实宿主复现，重开 +0.4 EV → 0。独立复核、客户端收到、并发接管待核。 |
| [#462](https://github.com/Markhhyu/ClearRoll/pull/462) 桌面回信失败 | P-03 Q-07 | [e837d061](https://github.com/Markhhyu/ClearRoll/commit/e837d061e1bb3a6d66021e14cd28595bf2f8fc62) → 草稿 · 待算 | [6/6/0/0](https://github.com/Markhhyu/ClearRoll/pull/462/checks) | 模拟调用。补真实通讯、拒绝旧确认与成功重试，不能由响应构造推定已送达。 |
| [#463](https://github.com/Markhhyu/ClearRoll/pull/463) 缺字节数的导出回执 | P-12 Q-08 | [42141bfc](https://github.com/Markhhyu/ClearRoll/commit/42141bfcca7d80a8331cc80b96776c6409c2817f) → 草稿 · 待算 | [6/1/3/0](https://github.com/Markhhyu/ClearRoll/pull/463/checks) | 271 项定向通过，2 项真实宿主未运行。补实际大小、响应缺项和未知状态。 |
| [#464](https://github.com/Markhhyu/ClearRoll/pull/464) 人像释放回执 | P-21 Q-02 | [d3b87170](https://github.com/Markhhyu/ClearRoll/commit/d3b871706863bbd707c486ea529de40bc1d36cd5) → 草稿 · 待算 | [5/4/1/0](https://github.com/Markhhyu/ClearRoll/pull/464/checks) | 释放工作区时保留已确认行。16 项定向与 23 项合成联合验证。与逐行写后读取失败分开核验。 |
| [#465](https://github.com/Markhhyu/ClearRoll/pull/465) 成片路径逐项核对 | P-13 Q-08 | [99dcb96d](https://github.com/Markhhyu/ClearRoll/commit/99dcb96d7bf4385f48057256c4b54f6334eb863c) → 开放 · 待算 | [5/4/1/0](https://github.com/Markhhyu/ClearRoll/pull/465/checks) | 29 项定向，jsdom 与模拟平台。补实机同名跨目录、文件移动和切换原片。路径存在不保证内容一致。 |
| [#466](https://github.com/Markhhyu/ClearRoll/pull/466) 全跳过时保留有效撤销 | P-21 Q-07 | [e2ab8718](https://github.com/Markhhyu/ClearRoll/commit/e2ab87184425aab69cc5d4cf336d519cc50e5d6d) → 草稿 · 待算 | [6/1/3/0](https://github.com/Markhhyu/ClearRoll/pull/466/checks) | 合成 35 项定向和 44 项联合通过。零张成功、部分成功和回执未知分别验，旧撤销不被空操作覆盖。 |

## 4.1.0 后的产品主线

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

## 研究线的全部开放项及第四版关键结果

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

## 远端分支清单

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
