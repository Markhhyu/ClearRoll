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
- `loadProof`: 当前绑定快照的完整加载证明（`source`, `complete`, `bound`, `persisted`, `lineage`, `pages`, `rawRows`, `decodedEntries`, `droppedRows`, `nextRowTerminated`, `revisionStable`, `agentRevision`, `updatedAt`, `pageLog`, `sqliteReady`, `inTauri`, `conflictStale`, `catalogTag`, `currentCatalogTag`, `loadCatalogTag`, `error`, `lastLoad` 等）。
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
- `dropped`: `reason`（`stale-result`、`arm-b-clear`、`stale-response`、`cursor-loop`、`query-error` 等），旧请求事件保留其原始 `gen`，另带 `currentGen`。
- `recompute`: `visibleEntries` 缓存未命中时记录，`mode: 'native' | 'memory'`，不在缓存命中热路径触发。
- `react-commit`: 仅 `entries` 引用变化时记录（`useLayoutEffect(..., [entries])`），`entries` 为总数，`first` 为第一项 path，另附 `last`；不读 DOM、不触发布局。
- `settled`: 每个 `refreshCatalogBrowse` 在 `finally` 退出时恰好一条，含减计数后的 `refresh` 与 `query` 当前在途数和该次调用自己的 `gen`。

## B 分支与证明失效

B 仅在同时满足以下条件时跳过本次 `port.query`：

1. 原 `refreshCatalogBrowse` 全部守卫成立（原本会查）。
2. 曾完整加载 SQLite 快照（全部 `catalog_db_load` 页、游标终止、页非空、`agentRevision` 稳定）或由其全量保存/已保存增量演进；`sqliteReady === true`。
3. 当前 `store().catalog` 就是已确认持久化的完整快照对象（`persistedRef === catalog`），且 `catalog === persistedCatalog`，未处于 `Agent changed the library` 冲突陈旧态。

跳过时先递增 `browseGeneration`（旧请求无论何时返回都只记原 `gen` 的 `dropped`，不能写入），仅当存在旧 `browseResult` 时 `set({ browseResult: null })`，并清陈旧结果。以下情况均不跳过而回到原守卫/原 500 分页查询：未保存乐观修改、`Agent changed the library` 冲突回滚、增量保存后无证明演进（如冲突/迁移后）、快照不完整或外部注入对象、重载失败或页版本变化、legacy JSON 迁移、`supportsNativeQuery() === false`、无匹配原生筛选、缺失集合、smart/keyword/search 等。

注意：`reload 失败` 会按真实 `sqliteCatalog.load()` 语义重置 `sqliteReady=false`、清空完整证明；此时原守卫按 `supportsNativeQuery()===false` 早退。若外部强制 `supportsNativeQuery()===true`，B 仍因无完整证明回到原生查询。

## 自测

依赖：本树 `desktop/node_modules`（`npm ci --ignore-scripts --no-audit --no-fund` 已准备）+ Node v26.15.0（原生 TS 加载 `desktop/src/shared/catalog.ts`，测试进程内用本树 TypeScript 转译真实变换后的三个模块）。

```powershell
node --test --test-isolation=none engine/tools/imaging_next/catalog_browse/overlay/overlay.test.mjs
```

`--test-isolation=none` 在受限 shell 中避免子进程 spawn 限制；普通终端也可直接 `node --test engine/tools/imaging_next/catalog_browse/overlay/overlay.test.mjs`。

覆盖：

- 变换纯函数性、非目标不变、三个目标锚点/哈希漂移抛错、换行保留、TS/TSX 转译。
- 真实变换后的 `sqliteCatalog.ts` + `state/library.ts` + `LibraryView.tsx` 在进程内模拟 IPC（含 snapshot 多页 1000、query 500 分页、延迟/失败/重复游标/写失败/冲突注入）下的行为。
- 完整/不完整快照、页终止/版本/行数证明、legacy 迁移、重载失败、外部注入快照、A→B→A、迟到响应与原始 `gen`、未保存编辑、冲突回滚与恢复、全量保存演进、无查询保护、页边界 0/499/500/501/1001、选择/范围/导出交接一致、`inFlight` 与 `settled` 排空、React 列表提交去重、事件字段与 `clear()`。

自测只覆盖研究接线与模拟 IPC，不代表真实 Tauri/Windows、Vite 构建产物、外部 CDP 计时或 R1 oracle 的完整验收；这些由主控在隔离研究副本执行。
