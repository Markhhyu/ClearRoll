# CR-65F-BROWSE-AB-80D7 · R1 独立验收预登记（冻结版）

- **任务编号**：`CR-65F-BROWSE-AB-80D7`
- **轮次**：`R1a`（R1 `f8e3478` 预检修订版，仍先于正式候选实现冻结判据）
- **R1a 修订理由**：
  1. **移除 `backgroundDrainMs >= firstScreenMs` 顺序假设**：原 `stats_oracle.mjs`（`f8e3478` L190–193）误要求排空耗时不小于首屏耗时；实际上 Arm B 在 `useEffect` 内同步排空，而首屏正确可用需等待图片解码与跨帧提交，Arm A 在小库/快查场景下也可能先排空后出首屏。修订后去除该顺序假设，保留 `listStableMs >= firstScreenMs`、三项指标正有限校验、主组双顺序 ≥5% 且 ≥2 ms、保护组零退化门槛及全部变异，并新增 `first=40, stable=40, drain=5` 正例。
  2. **收紧 Arm B 快照绑定范围**：Arm B 快照绑定**仅限完整 SQLite `load()` 返回的原 `Catalog` 对象引用**；本地保存（`save` / `upsertEntries` / `deleteEntries`）产生的新 `Catalog` 对象无完整快照等价证明，必须显式回退至 Arm A 原生查询，直至再次经由完整 `load()` 返回新快照对象。
  3. **明确测量场景分层**：正式配对裁决以**单选暖读**为主；首次/冷启动加载与快速连续切换作为独立诊断另报，不混入单选暖读主配对统计。
- **基线提交**：`2d0fa95f820c566c50aa9a74d9d60a02c350c825`
- **角色与独占目录**：Antigravity 独立验收者，独占 `engine/tools/imaging_next/catalog_browse/oracle/`
- **参考产品源码（只读）**：
  - `desktop/src/windows/LibraryView.tsx`
  - `desktop/src/state/library.ts`
  - `desktop/src/shared/catalog.ts`
  - `desktop/src/adapters/catalog/sqliteCatalog.ts`
  - 辅助对照：`desktop/src/ports/catalog.ts`、`desktop/src/windows/ModuleBar.tsx`、`desktop/src/export/ExportPage.tsx`、`desktop/src-tauri/src/catalog_db.rs`
- **研究隔离证据目录**：`../cr65f-browse-ab-80d7-evidence/antigravity/`（进程内隔离 `APPDATA`、`LOCALAPPDATA`、`CLEARROLL_TEST_DATA_DIR`、`WEBVIEW2_USER_DATA_FOLDER`、`npm_config_cache`）
- **不做范围**：不做 C/D/7A；不修改产品源码、协议、SQLite 索引、schema 或默认值；不触碰私人数据、安装版、真桌面或外网。

---

## 1. 两臂定义与唯一变量

### Arm A（基线对照）
保留现有 `LibraryView` + `state/library.ts` + `sqliteCatalog.ts` 行为：
1. 变更筛选条件时，`LibraryView` 通过 `useLibrary(visibleEntries)` 立即按内存 `catalog.entries` 计算首屏可见列表（内存即时筛选）。
2. `useEffect(() => void refreshCatalogBrowse(), [catalog, filters, persistedCatalog])` 触发原生查询：当 `open === true`、`catalog === persistedCatalog`、`port.supportsNativeQuery() === true`、无 `smartId`/`keyword`/非空 `search.trim()`、至少启用一个原生可查筛选且 `collectionId`（若有）存在于 `catalog.collections` 时，按每页 `limit: 500` 以 `after` 游标连续翻页调用 `port.query(...)` 直至 `nextCursor === null`。
3. 完整翻页后写入 `browseResult: { catalog, filters, paths }`，触发 `visibleEntries` 按 `paths` 集合重算并重新排序。

### Arm B（候选方案）
**唯一变量**：当且仅当同时满足以下全部条件时，在 `refreshCatalogBrowse` 跳过本次原生 `port.query` 分页，继续沿用原有内存路径（`visibleEntries` 中 `paths = null` 分支）：
1. **完整 SQLite 快照已加载且严格绑定原返回对象**（`completeSqliteSnapshot === true`）：当前 `catalog` 必须是经由完整 `catalog_db_load` 全部页加载完成所返回的**原 `Catalog` 对象引用**，未被未完成/失败的 `load()` 重置，也未因外部代理冲突（`Agent changed the library`）失效；本地保存（`save` / `upsertEntries` / `deleteEntries`）生成的新 `Catalog` 对象无完整快照证明，**必须回退至 Arm A**；
2. **同一已持久化版本**（`catalog === persistedCatalog` 且与已确认持久化的完整快照版本一致，无未保存乐观修改）；
3. **原本会查**（Arm A 原本会发起 `port.query` 的全部前置条件均成立：`open === true`、`supportsNativeQuery() === true`、无 `smartId`/`keyword`/非空 `search.trim()`、至少有一个原生筛选字段激活、若设 `collectionId` 则存在于 `catalog.collections`）。

**Arm B 跳过时必须同时履行的状态不变式**：
- 必须递增 `browseGeneration`（使任何先前在途的原生请求立即失效，迟到响应不得写入 `browseResult`）；
- 必须清除陈旧 `browseResult`（设为 `null`），不得残留先前筛选或先前目录版本的 `browseResult`；
- 本次触发对 `port.query` 的调用次数必须严格为 `0`；
- `visibleEntries()` 沿用原内存路径，其完整可见有序路径、数量、排序并列次序、选择、Shift 范围、键盘导航及导出目标必须与 Arm A **逐项完全一致**。

**其他路径不变**：
- `!open`、`catalog !== persistedCatalog`、`!supportsNativeQuery()`、`smartId`、`keyword`、`search.trim() !== ''`、全默认无筛选、缺失的 `collectionId`：两臂均不发起 `port.query`，均递增代次并清除陈旧 `browseResult`；
- 若 `supportsNativeQuery() === true` 且满足原本会查条件，但**并非**完整 SQLite 快照（例如快照未完整加载、重载失败后未恢复、外部冲突回滚到陈旧 `persistedCatalog`、或外部注入未验证完整性的状态）：Arm B **不得跳过**，必须退回与 Arm A 相同的原生 500 分页路径，确保不静默使用不完整或漂移快照。

---

## 2. 禁止“两臂均回退”作弊检查

在任何声明“A/B 等价”或“A/B 配对计时”的合格目标场景中，必须同时验证两臂的实际执行路径：
- **Arm A 必须真实完成原生分页**：
  - `armA.queryCalls === expectedPages`（`0/499/500` 条匹配为 `1` 页，`501` 条匹配为 `2` 页，`primary` 20,000 条为 `40` 页，`small` 1,200 条为 `3` 页，`sparse` 2,000 条为 `4` 页，`cluster` 60,000 条为 `120` 页）；
  - `armA.browseResultPublished === true` 且 `browseResult.paths.size === expectedMatchCount`；
  - `armA.fallbackUsed === false` 且 `armA.errors === 0`。
- **Arm B 必须真实命中跳过路径**：
  - `armB.queryCalls === 0`；
  - `armB.skippedNativeQuery === true`；
  - `armB.browseResult === null`（无陈旧结果残留）；
  - `armB.snapshotComplete === true` 且 `armB.persistedVersionMatch === true`；
  - `armB.errors === 0`。
- **若 Arm A 也未查询（如意外回退到内存）或 Arm B 未跳过，直接判定为硬失败（`INVALID_HARD_FAIL`）**，不得把双回退记为通过。

---

## 3. 冻结的通过例与反例矩阵

所有用例均由 `browse_oracle.mjs` 使用真实 `desktop/src/shared/catalog.ts` 与独立 `node:sqlite` 真值引擎双重计算预期结果，覆盖以下 13 类必查域：

| 编号 | 类别 | 冻结覆盖内容 | 关键验收断言 |
|---|---|---|---|
| `T01`–`T04` | 页边界 `0/499/500/501`（含 `1001`） | 匹配数 `0`、`499`、`500`、`501` 与 `1001` | A 精确调用 `1/1/1/2`（及 `3`）页且游标边界一致；B `0` 次查询；两臂可见路径序列、长度、最终集合一致 |
| `T05`–`T07` | 排序并列与插入顺序 | 全部 6 个 `SortKey`（`name`、`folder`、`rating`、`imported`、`captured`、`date`）及升/降序；含 `IMG_2` vs `IMG_10` 自然数排序、`photo.arw` vs `PHOTO.ARW` 与 `café` vs `cafe` 的 `sensitivity: 'base'` 并列、同名跨目录条目逆路径顺序插入、`capturedAt` 合法/缺测/损坏回退 `mtimeMs` | 并列次序必须严格保持 `catalog.entries`（SQLite `rowid`）插入顺序，不得退化为 SQLite `e.path` 序；`rating`/`date`/`imported`/`captured` 并列时次级 `name` 始终升序 |
| `T08`–`T10` | 筛选组合与非原生路径 | 9 个原生筛选全组合；`flag: 'none'`、`label: 'none'` 激活；`filmStock: null` 旁路与具体胶片区分；缺失 `collectionId`；空白 `search: '   '`（仍属原生可查）vs 非空 `search: ' a '`；`smartId`（预设 + 附加筛选）；`keyword`；`FILTERS_DEFAULT` | 原生可查组：A 查、B 跳过；非原生组：A/B 均不查且均清陈旧结果；所有组两臂可见有序路径完全一致 |
| `T11` | Unicode 与路径语义 | CJK `照片`、Emoji、重音字母、大小写混合集合成员、Windows `\` 与 `/` 混用、尾斜杠、目录前缀边界（`/a/b` 命中 `/a/b/c` 但绝不命中 `/a/bc`）、BOM/前后空白解码 | SQLite `catalog_key`/`catalog_folder_contains`、真实 `decodeCatalog`/`filterEntries` 与两臂输出逐项一致 |
| `T12`–`T14` | 选择、范围、键盘与导出目标 | `selectOnly`、`toggleSelection`、正向/反向/无锚点/离视图锚点 `selectRange`（不篡改 `anchor`）、`selectAll`、`selectVisiblePaths`（可见通过/越界抛错）、键盘 `moveSelection`（左/右/上/下多列网格、Loupe 步长 1、`skip` 参考图）、`openSelection` + `ModuleBar` 导出交接 + `ExportPage`（`selected` 与 `current` 范围） | 两臂的 `selection`、`anchor`、键盘移动结果、编辑器胶片条全序 `files`、导出目标 `picked` 与 `active` 完全一致 |
| `T15`–`T16` | 快速切换与竞态 | 快速连续切换 `F1 -> F2 -> F3`；`F1 -> F2 -> F1`（复用对象引用）；慢响应乱序返回；以及先前在途原生请求与 Arm B 跳过交错的竞态 | `browseGeneration` 必然递增；任何迟到响应均被丢弃；不得写入过期 `browseResult`；终态严格等于最后筛选 |
| `T17` | 过期与陈旧结果清理 | 已有 `browseResult` 时切到 B 跳过筛选、切到非原生筛选 | 陈旧 `browseResult` 必须立即清为 `null`，不残留过期路径集合 |
| `T18`–`T19` | 查询失败与重复游标 | 第 1 页拒收、第 2 页翻页中途拒收、重复游标环防御、失败后下一次刷新恢复 | 失败/重复游标不得发布半套 `browseResult`（保持 `null`）；本地内存视图保持完整正确；恢复后正常一致 |
| `T20`–`T21` | 未保存修改与冲突回滚 | 乐观编辑（`setFlag`/`setRating`/`setColorLabel`/`setEntryMetadata`/`removeFromCatalog`/`renameEntryFile`/`createCollectionFromSelection`）期间 `catalog !== persistedCatalog`；在途查询在未保存期间返回；非冲突保存失败保留未保存态；`Agent changed the library` 冲突回滚至陈旧 `persistedCatalog` | 未保存期间两臂均不查询且立即可见乐观值；冲突回滚后快照已陈旧，B 不得盲目跳过，直至重载完整新快照 |
| `T22` | 关闭与重开 | `open: true -> false -> true`（关闭期间无额外刷新时在途回复拦截、陈旧结果清除及重开 `libraryScope` 恢复） | 关闭后在途请求不得回写且陈旧结果清零；重开后同完整持久化快照 B 正常跳过，结果与 A 一致 |
| `T23` | 数据变化与外部重载 | 增删改名、打标进出当前筛选、`persistEntries` 成功后恢复 `catalog === persistedCatalog`、`refreshAgentProjects` 检出新 `agentRevision` 并重载完整快照 | 每次数据变化后可见集合、排序和导出目标立即正确；新完整快照持久化后 B 重新生效 |
| `T24` | 非完整快照与重载失败保护 | `supportsNativeQuery() === false`；快照未完整加载（外部注入未登记快照）；多页快照重载中途失败导致 `sqliteReady = false` | 非完整快照或重载失败后 B 禁止跳过，显式回退原生查询 |
| `T25` | 防双回退与 A→B→A 回退 | `A -> B -> A` 完整往返验证 | A 真实执行 500 分页、B 真实跳过并清陈旧结果、切回 A 后完整恢复原生分页且无状态泄漏 |

---

## 4. 变异自证（Mutation Self-Verification）

冻结前必须实跑 `browse_oracle.mjs --self-test` 与 `stats_oracle.mjs --self-test`：
- `browse_oracle.mjs` 包含 **29 个独立变异体**（覆盖双臂回退作弊、B 不跳过、B 不递增代次、B 不清陈旧 `browseResult`、B 对非完整快照/重载失败/代理冲突/本地保存新对象错误跳过、未保存态返回陈旧结果、排序退化为 SQLite 路径序/非自然数/区分大小写/降序反排次级名/缺 `mtimeMs` 回退、目录前缀漏洞、500/501 偏移、第 2 页失败发布半套、重复游标、快切过期覆盖、关闭后回写、空白搜索误判、`flag:'none'` 漏查、缺失集合误查、范围篡改锚点、键盘列步长错、导出含隐藏项、重开残留、A→B→A 泄漏、Unicode 集合大小写失配）。要求 **29/29 全部被拒绝**。
- `stats_oracle.mjs` 包含 **2 个正例（含 `first=40, stable=40, drain=5` 排空早于首屏正例）与 13 个统计与防作弊变异体**（含单顺序未达 5%、未达 2 ms、后台改善冒充首屏主指标、三保护组任一退化、正确性失败叠加加速、双臂回退、B 未跳过、顺序表错误、缺对/重复对、稳定小于首屏、排空非正）。要求 **15/15 全部通过**。

---

## 5. 基准分组、分离指标与统计失败阈值

### 5.1 合成数据分组、场景分层与配对顺序
沿用 6.5F 合成分布，固定种子与精确顺序。**正式配对以单选暖读为主；首次加载（冷/首轮）与快速连续切换另报，不与单选暖读混计。**

| 分组 ID | 角色 | 条目总数 | 命中模式（`flag: 'pick'`） | 预期命中数 | Arm A 原生页数（limit=500） | 配对数 | 固定配对顺序 |
|---|---|---:|---|---:|---:|---:|---|
| `primary` | 主组 | 100,000 | 分散 20% | 20,000 | 40 | 6 | `AB, BA, BA, AB, AB, BA` |
| `small` | 保护组 1 | 6,000 | 分散 20% | 1,200 | 3 | 2 | `AB, BA` |
| `sparse` | 保护组 2 | 100,000 | 分散 2% | 2,000 | 4 | 2 | `AB, BA` |
| `cluster` | 保护组 3 | 100,000 | 聚集 60% | 60,000 | 120 | 2 | `AB, BA` |

### 5.2 严格分离的三项时延指标
三项指标均以同一用户筛选动作发起时刻 `t0` 为起点，使用单调时钟（ms），**严禁合并或互相替代**：
1. **`firstScreenMs`（主指标 · 首屏正确可用）**：从动作发起到首屏可见切片完成计算、就绪且经核验与真值首屏有序路径完全一致的耗时。
2. **`listStableMs`（次指标 1 · 列表稳定）**：从动作发起到最终 `visibleEntries` 与 `browseResult` 达到稳态、不再发生后续集合重算或重排的耗时（Arm A 含全部原生分页结束后的 `browseResult` 写入与二次重算；Arm B 为即时计算完成且跳过确认稳定）。
3. **`backgroundDrainMs`（次指标 2 · 后台排空）**：从动作发起到所有异步浏览任务及在途 `port.query` 彻底排空（0 待决请求）的耗时。

结构约束：每臂三项指标均为有限正数，且满足 `firstScreenMs <= listStableMs`（允许 `1e-6` ms 浮点容差）。**不假设 `backgroundDrainMs >= firstScreenMs`**（Arm B 可在 `useEffect` 内同步排空而首屏仍待图片解码与跨帧，Arm A 亦可能先排空）。

### 5.3 配对统计公式与冻结阈值
对每组每个指标的每一对 $i$：
- 配对绝对差：$\Delta_i = B_i - A_i$（ms，负值表示 B 更快）
- 配对相对变化：$\text{pct}_i = 100 \times \frac{B_i - A_i}{A_i}$（以 $A_i > 0$ 为分母）
- 汇总：总计及按顺序分层（`AB`、`BA`）分别计算 `P50`（偶数取中间两数均值）、最近秩 `P95`（第 $\lceil 0.95 n \rceil$ 项）、最小值、最大值及改善对数（$\Delta_i < 0$）。

**冻结判定规则**：
1. **正确性优先（性能不抵正确性）**：任一对任一臂出现可见路径哈希不符、选区/导出目标哈希不符、错误非零、Arm A 回退/页数不符、Arm B 未跳过/快照不完整/陈旧 `browseResult` 未清、配对顺序/数量不符或指标非法，均直接判 `INVALID_HARD_FAIL`，终止性能裁决。
2. **主组探索信号**：仅当主组 `primary` 的主指标 **`firstScreenMs`** 在 **`AB` 与 `BA` 两个顺序上的配对中位数同时满足** `pct.p50 <= -5.0%` **且** `deltaMs.p50 <= -2.0 ms` 时，才记为存在探索信号（`primarySignal = true`）。`listStableMs` 与 `backgroundDrainMs` 单独报告，**不能替代 `firstScreenMs` 触发主信号**。
3. **保护组零退化门槛（保护不容许退化）**：对全部三个保护组（`small`、`sparse`、`cluster`），在 `AB` 与 `BA` 两个顺序上，主指标 `firstScreenMs` 及分离指标 `listStableMs`、`backgroundDrainMs` 的配对中位均**不容许任何退化**（须满足 `deltaMs.p50 <= 0` 且 `pct.p50 <= 0`）。任一保护组任一顺序任一指标出现 `deltaMs.p50 > 0`，即记保护组退化失败（`guardPass = false`）。
4. **描述性样本限定（样本只描述）**：主组 6 对、保护组每顺序仅 1 对，结果仅供合成研究描述，不作显著性推断，不外推真实图库、真实 Tauri IPC 或其他设备，**不授权修改产品默认值或启动 7A**。

---

## 6. 回退与停止条件

- **即时停止**：等价失败、双臂均回退、非完整快照误跳过、未保存态泄漏、统计口径混用、输入/快照漂移、隔离破坏或超时，立即停止裁决并保留失败证据。
- **回退方式**：显式选择 Arm A（关闭 Arm B 跳过开关），验证 `A -> B -> A` 往返下 Arm A 完整恢复 500 分页原生查询、精确游标与相同可见/选择/导出输出，且无残留状态。

---

## 7. R2 集成冻结版复验接口

集成冻结版完成后，本目录脚本无需改断言即可直接复验：
1. **等价与状态机复验**：`node browse_oracle.mjs --runner <adapter.mjs> [--report <evidence-path>]`
   - `<adapter.mjs>` 导出 `async function createBrowseAdapter(arm, options)`，返回统一状态与操作句柄，由本真值器驱动全部 `T01`–`T25` 正反例、竞态、故障注入与 `A -> B -> A` 回退检查。
2. **独立统计复算**：`node stats_oracle.mjs --input <pairs.json> [--report <evidence-path>]`
   - 从原始配对样本独立校验组别、顺序、反作弊字段、完整可见与导出哈希，逐项复算全部配对统计与冻结裁决。
3. **自检与变异证明**：`node --test oracle.test.mjs`
