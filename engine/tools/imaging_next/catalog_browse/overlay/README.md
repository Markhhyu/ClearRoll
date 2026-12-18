# CR-65F-BROWSE-AB-80D7 · R2 research overlay

独立研究接线模块，仅以纯文本变换注入隔离研究副本，不改产品源码、协议、索引或默认值。

## 使用

```js
import { transform } from './engine/tools/imaging_next/catalog_browse/overlay/index.mjs';

for (const relative of [
  'src/adapters/catalog/sqliteCatalog.ts',
  'src/state/library.ts',
  'src/windows/LibraryView.tsx',
]) {
  const source = readFile(relative);
  const transformed = transform(relative, source);
}
```

- `transform(relativeFromDesktop, source)` 输入 `src/...` 正斜杠相对路径，返回新源码字符串。
- 非目标路径原样返回。三个目标文件先校验基线 LF 归一化 SHA-256，再校验唯一结构锚点与替换边界；任何漂移直接抛错，不输出半成品。输出保留原文件换行风格。
- 纯文本、确定性、无文件 I/O、不依赖额外生成文件或新增依赖；注入代码只使用现有模块与 `globalThis`。
- `src/shared/catalog.ts` 不变。

## 运行期接口

加载后可从 `window.__crBrowse`（Node 环境为 `globalThis.__crBrowse`）读取/设置：

- `arm`: 可写，`'A'`/`'B'`，缺省或非法值按 `'A'`；每次 `refreshCatalogBrowse()` 入口读取。
- `loadProof`: 当前绑定快照的完整加载证明（`source`, `complete`, `bound`, `persisted`, `lineage`, `pages`, `rawRows`, `decodedEntries`, `droppedRows`, `rawUniquePaths`, `duplicateRows`, `invalidRows`, `nextRowTerminated`, `revisionStable`, `revisionValid`, `cursorValid`, `pageLengthsValid`, `pathsStable`, `anomalies`, `agentRevision`, `updatedAt`, `pageLog`, `sqliteReady`, `inTauri`, `conflictStale`, `catalogTag`, `currentCatalogTag`, `loadCatalogTag`, `error`, `lastLoad` 等）。
- `state`: 库状态摘要（`catalogIsPersisted`, `catalogTag`, `persistedTag`, `snapshotComplete`, `snapshotBound`, `browseResult` 摘要, `visibleCount`, `selection`, `anchor`, `filters`, `sort`, `inFlight`, `generation` 等）。
- `visible`: 完整有序可见路径数组（纯窥视，不写 `visibleCache`、不发事件；供计时结束后读取）。
- `inFlight`: `{ refresh, query }` 当前在途计数。
- `events`: 有界事件数组（上限 4096），每条含 `seq, t, type, gen, arm`。
- `reactCommits` / `recomputes`: 最近列表提交/重算记录（同时进入 `events`）。
- `clear()`: 只清事件与提交/重算记录，保留 `arm`、在途计数与加载证明；`seq` 继续单调递增。

事件类型与关键字段：

- `refresh`: `eligible`（基线原本会发起原生查询）、`shortcut`（B 短路径命中）、`skip`（原始早退原因或 `arm-b-snapshot`）、`shortcutBlocked`、`cleared`。
- `page`: 仅原生查询，`index` 从 1 开始，`after`, `count`, `nextCursor`, `ms`, `adapter`。
- `applied`: `mode: 'native' | 'memory'`、`pages`、`paths`、`ms`、`clearedOld`。
- `dropped`: `reason`（`stale-result`、`arm-b-clear`、`stale-response`、`cursor-loop`、`query-error` 等），旧请求事件保留其原始 `gen`，另带 `currentGen`；查询相关 `dropped.pages` 是页号（从 1 开始，失败/迟到所在页），不是已累计路径数（`entries` 才是已累计条目数）。
- `recompute`: `visibleEntries` 缓存未命中时记录，`mode: 'native' | 'memory'`，不在缓存命中热路径触发。
- `react-commit`: 仅 `entries` 引用变化时记录（`useLayoutEffect(..., [entries])`），`entries` 为总数，`first` 为第一项 path，另附 `last`；不读 DOM、不触发布局。事件带 `gen`（注册表中最近一次 browse generation；A 原生结果先应用再提交，B 的即时内存渲染发生在后续 refresh effect 之前，因此其 `gen` 可能是上一代/0，不代表未来代次，源码注释已说明）。
- `settled`: 每个 `refreshCatalogBrowse` 在 `finally` 退出时恰好一条，含减计数后的 `refresh` 与 `query` 当前在途数和该次调用自己的 `gen`。

## B 分支与证明失效

B 仅在同时满足以下条件时跳过本次 `port.query`：

1. 原 `refreshCatalogBrowse` 全部守卫成立（原本会查）。
2. 当前 `store().catalog` 就是一次**完整 SQLite `load()` 原样返回**的快照对象（`persistedRef === catalog`），且该次加载证明全部成立：首末页游标合理、最终页显式 `nextRow === null`、每页条目数合理（非末页满 1000、末页不超限且多页时不空）、每页有效且稳定非负安全整数 `agentRevision`、`rawRows === decodedEntries`、无重复路径/无效行丢失、解码前后路径集合稳定、无任何 `anomalies`；`sqliteReady === true`。
3. `catalog === persistedCatalog`，且当前不在 `Agent changed the library` 冲突陈旧态。

跳过时先递增 `browseGeneration`（旧请求无论何时返回都只记原 `gen` 的 `dropped`，不能写入），仅当存在旧 `browseResult` 时 `set({ browseResult: null })`，并清陈旧结果。

**任何成功写入都会使证明失效**：增量 `upsertEntries`/`deleteEntries` 或全量 `save` 成功后清空 `snapshotComplete/persistedRef/completeProof/lineage`，不新建 `save`/`evolved` 证明；因此完整 `load` 之后的 `setFlag` 持久化、全量保存（含 upsert 失败后的全量回退）都必须让 B 走原生查询，直到下一次完整 `load()` 返回新快照对象（例如 `bootLibrary` 或 `refreshAgentProjects` 完整重载）才重新允许跳过。

**冲突与端口绑定**：`saveError` 收到 `Agent changed the library` 时，无论当前 `store().catalog` 是否仍等于该次失败保存的 catalog（例如延迟的 C1 保存失败、当前已回到 C0），都立即作废旧证明（`conflictStale=true` 且清空快照/持久化绑定），原产品回滚 `set({catalog: persistedCatalog, ...})` 仍只在其原守卫成立时执行。证明同时绑定产生它的真实 `catalogPort`：`createSqliteCatalogPort()` 在端口对象上定义非枚举 `Symbol.for('clearroll.crBrowse.portIdentity')` 身份 token，并记录其 `supportsNativeQuery` 函数引用；B 及 `loadProof/state.portBound` 要求当前 active `catalogPort()` 的 token 相同（或透传的 `supportsNativeQuery` 为同一函数），否则作废旧证明并以 `active-port-changed` 走原生查询。模拟适配器的透明包装需将非枚举 symbol 身份透传到包装对象（自测 `wrapPort` 已透传）。

以下情况均不跳过而保留原守卫/原 500 分页查询：未保存乐观修改、`Agent changed the library` 冲突（含延迟/已回滚情形）、已保存新对象、active `catalogPort` 被替换、快照证明异常（页/游标/revision/计数/重复路径等，原加载与 A 行为不变但 B 禁用）、重载失败或页版本变化、legacy JSON 迁移、外部注入对象、`supportsNativeQuery() === false`、无匹配原生筛选、缺失集合、smart/keyword/search 等。

注意：`reload 失败` 会按真实 `sqliteCatalog.load()` 语义重置 `sqliteReady=false`、清空完整证明；此时原守卫按 `supportsNativeQuery()===false` 早退。若外部强制 `supportsNativeQuery()===true`，B 仍因无完整证明回到原生查询。

## 自测

依赖：本树 `desktop/node_modules`（`npm ci --ignore-scripts --no-audit --no-fund` 已准备）+ Node v26.15.0（原生 TS 加载 `desktop/src/shared/catalog.ts`，测试进程内用本树 TypeScript 转译真实变换后的三个模块）。

```powershell
node --test --test-isolation=none engine/tools/imaging_next/catalog_browse/overlay/overlay.test.mjs
```

`--test-isolation=none` 在受限 shell 中避免子进程 spawn 限制；普通终端也可直接 `node --test engine/tools/imaging_next/catalog_browse/overlay/overlay.test.mjs`。

覆盖（19 项）：

- 变换纯函数性、非目标不变、三个目标锚点/哈希漂移抛错、换行保留、TS/TSX 转译。
- 真实变换后的 `sqliteCatalog.ts` + `state/library.ts` + `LibraryView.tsx` 在进程内模拟 IPC（含 snapshot 多页 1000、query 500 分页、延迟/失败/重复游标/写失败/冲突注入）下的行为。
- 完整/不完整快照、页终止/版本/行数证明与变异异常（非满非末页、超限/幻影页、末页缺显式 null、游标后空末页、无效 revision、跨页 revision 变化、重复路径丢失、非法游标原样抛错）、legacy 迁移、重载失败、外部注入快照、A→B→A、迟到响应与原始 `gen`/页号、未保存编辑、冲突回滚与恢复、延迟 C1/当前 C0 冲突作废旧证明、增量/全量保存后证明失效且必须原生查询、透明包装端口透传与替换 active `catalogPort` 后旧证明失效/新端口完整重载恢复、无查询保护、页边界 0/499/500/501/1001、选择/范围/导出交接一致、`inFlight` 与 `settled` 排空、React 列表提交去重与 `gen`、事件字段与 `clear()`。

自测只覆盖研究接线与模拟 IPC，不代表真实 Tauri/Windows、Vite 构建产物、外部 CDP 计时或 R1 oracle 的完整验收；这些由主控在隔离研究副本执行。
