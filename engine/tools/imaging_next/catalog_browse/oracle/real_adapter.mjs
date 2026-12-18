/**
 * Real-module Vitest adapter for CR-65F-BROWSE-AB-80D7 R2 verification.
 *
 * Explicit boundary separation (never conflated):
 * - REAL PRODUCT MODULES:
 *     * desktop/src/shared/catalog.ts (+ shared deps)
 *     * desktop/src/ports/catalog.ts
 *     * desktop/src/adapters/catalog/sqliteCatalog.ts (overlay-transformed in R2)
 *     * desktop/src/state/library.ts (overlay-transformed in R2)
 *     * desktop/src/state/settings.ts
 * - SIMULATED IPC BOUNDARY:
 *     * @tauri-apps/api/core `invoke` routed via AsyncLocalStorage to per-adapter
 *       OracleSqliteDb (`node:sqlite`) + deterministic fault/defer hooks
 *     * host/transport `inTauri() => true`
 *     * minimal platform() / openCollectionFromLibrary / currentSelection stubs
 * - SIMULATED UI INTERACTIONS:
 *     * LibraryView.tsx keyboard `moveSelection` over real `visibleEntries()`/`selectOnly()`
 *     * ExportPage.tsx `selected`/`current` target derivation over real `openSelection()`
 */

import { AsyncLocalStorage } from 'node:async_hooks';
import { OracleSqliteDb } from './browse_oracle.mjs';

export const BOUNDARY_DECLARATION = Object.freeze({
  realModules: [
    'desktop/src/shared/catalog.ts',
    'desktop/src/ports/catalog.ts',
    'desktop/src/adapters/catalog/sqliteCatalog.ts',
    'desktop/src/state/library.ts',
    'desktop/src/state/settings.ts',
  ],
  simulatedIpc: [
    '@tauri-apps/api/core::invoke -> OracleSqliteDb (node:sqlite) via AsyncLocalStorage',
    'desktop/src/host/transport::inTauri -> true',
    'desktop/src/platform::platform (minimal non-FS stubs)',
    'desktop/src/app/openCollection::openCollectionFromLibrary (handoff spy)',
    'desktop/src/app/selection::currentSelection -> null',
  ],
  simulatedUi: [
    'LibraryView.tsx moveSelection (columns/skip over real visibleEntries + selectOnly)',
    'ExportPage.tsx scope target projection (over real openSelection handoff)',
  ],
});

const ctxStorage = new AsyncLocalStorage();

function clone(v) {
  return JSON.parse(JSON.stringify(v));
}

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

/** Shared simulated IPC router installed by real_browse.test.mjs vi.mock hooks. */
export const ipcRouter = {
  invoke(cmd, args = {}) {
    const ctx = ctxStorage.getStore();
    if (!ctx) throw new Error(`Simulated IPC invoke(${cmd}) called outside adapter context`);
    return ctx.handleInvoke(cmd, args);
  },
  openCollectionFromLibrary(folder, files, focusPath, picked = []) {
    const ctx = ctxStorage.getStore();
    if (ctx) {
      ctx.captureOpenCollection(folder, files, focusPath, picked);
    }
    return Promise.resolve();
  },
};

function makeEmptyRefreshStats() {
  return {
    queryCalls: 0,
    skippedNativeQuery: false,
    fallbackUsed: false,
    browseResultPublished: false,
    errors: 0,
    recordedQueries: [],
    crBrowseEvents: [],
  };
}

/**
 * Create an isolated adapter bound to fresh REAL desktop module instances
 * (`library.ts`, `sqliteCatalog.ts`, `ports/catalog.ts`, `settings.ts`).
 */
export async function createRealDesktopAdapter(arm, options = {}) {
  const { vi, db = new OracleSqliteDb(), realCatalogMod, mode = 'baseline-a' } = options;
  if (!vi) throw new Error('createRealDesktopAdapter requires Vitest `vi` for per-instance module isolation');

  // Ensure window exists for overlay instrumentation (`window.__crBrowse`)
  if (typeof globalThis.window === 'undefined') {
    globalThis.window = globalThis;
  }

  // Isolate module-level singletons AND overlay global registry Symbol per adapter instance.
  const regKey = Symbol.for('clearroll.crBrowse.reg');
  const prevReg = globalThis[regKey];
  const prevCrBrowse = globalThis.window.__crBrowse;
  const prevGlobalCrBrowse = globalThis.__crBrowse;
  delete globalThis[regKey];
  delete globalThis.window.__crBrowse;
  delete globalThis.__crBrowse;
  vi.resetModules();

  // Sequential import ensures sqliteCatalog.ts and library.ts bind to the SAME fresh __crReg.
  const catalogShared = await import('../../../../../desktop/src/shared/catalog');
  const catalogPortMod = await import('../../../../../desktop/src/ports/catalog');
  const sqliteMod = await import('../../../../../desktop/src/adapters/catalog/sqliteCatalog');
  const libraryMod = await import('../../../../../desktop/src/state/library');
  const settingsMod = await import('../../../../../desktop/src/state/settings');

  const ownReg = globalThis[regKey] ?? null;
  const ownCrBrowse = globalThis.window.__crBrowse ?? globalThis.__crBrowse ?? null;
  if (prevReg !== undefined) globalThis[regKey] = prevReg;
  else delete globalThis[regKey];
  if (prevCrBrowse !== undefined) globalThis.window.__crBrowse = prevCrBrowse;
  else delete globalThis.window.__crBrowse;
  if (prevGlobalCrBrowse !== undefined) globalThis.__crBrowse = prevGlobalCrBrowse;
  else delete globalThis.__crBrowse;

  if (mode === 'overlay' && !ownCrBrowse) {
    throw new Error(
      `Overlay mode active but __crBrowse was not registered. refreshCatalogBrowse=${libraryMod.refreshCatalogBrowse.toString().slice(0, 140)}`,
    );
  }

  const realMod = realCatalogMod ?? catalogShared;
  let currentArm = arm;
  let supportsNativeOverride = null;
  let totalQueryCalls = 0;
  let loadPageCallCount = 0;
  let syntheticGenCounter = 0;
  let lastOpenCollection = null;
  let lastRefreshStats = makeEmptyRefreshStats();
  let activeRefresh = null;

  const queryHooks = {
    failAtCall: new Map(),
    deferAll: false,
    deferredQueue: [],
    duplicateCursorAtCall: new Map(),
    failLoadAtPage: new Map(),
    nextSaveError: null,
    deferSave: false,
    deferredSaves: [],
  };

  function resetQueryHooks() {
    queryHooks.failAtCall.clear();
    queryHooks.deferAll = false;
    queryHooks.deferredQueue.length = 0;
    queryHooks.duplicateCursorAtCall.clear();
    queryHooks.failLoadAtPage.clear();
    queryHooks.nextSaveError = null;
    queryHooks.deferSave = false;
    queryHooks.deferredSaves.length = 0;
  }

  function syncCrBrowse() {
    if (ownReg !== null) {
      globalThis[regKey] = ownReg;
    }
    if (ownCrBrowse) {
      globalThis.window.__crBrowse = ownCrBrowse;
      globalThis.__crBrowse = ownCrBrowse;
      ownCrBrowse.arm = currentArm;
    }
  }

  const ctx = {
    captureOpenCollection(folder, files, focusPath, picked) {
      const filmstripPaths = files.map((f) => f.path);
      const active = focusPath ?? picked.at(-1) ?? filmstripPaths[0] ?? null;
      lastOpenCollection = {
        folder,
        filmstripPaths,
        active,
        picked: [...picked],
        // ExportPage.tsx:306 scope projection
        exportSelectedScope: picked.length ? [...picked] : active ? [active] : [],
        exportCurrentScope: active ? [active] : [],
      };
    },
    async handleInvoke(cmd, args) {
      if (cmd === 'catalog_agent_revision') {
        return db.agentRevision();
      }
      if (cmd === 'catalog_db_load') {
        loadPageCallCount = args.afterRow ? loadPageCallCount + 1 : 1;
        if (queryHooks.failLoadAtPage.has(loadPageCallCount)) {
          const err = queryHooks.failLoadAtPage.get(loadPageCallCount);
          queryHooks.failLoadAtPage.delete(loadPageCallCount);
          throw err;
        }
        return db.loadPage(args.limit ?? 1000, args.afterRow ?? 0);
      }
      if (cmd === 'catalog_db_save') {
        const execSave = () => {
          if (queryHooks.nextSaveError) {
            const err = queryHooks.nextSaveError;
            queryHooks.nextSaveError = null;
            throw err;
          }
          db.saveInto(args.catalog);
        };
        if (queryHooks.deferSave) {
          const d = deferred();
          queryHooks.deferredSaves.push({
            finish: () => {
              try {
                execSave();
                d.resolve();
              } catch (e) {
                d.reject(e);
              }
            },
            reject: (e) => d.reject(e),
          });
          return d.promise;
        }
        execSave();
        return;
      }
      if (cmd === 'catalog_db_upsert_entries') {
        const execUpsert = () => {
          if (queryHooks.nextSaveError) {
            // Keep nextSaveError set so library.ts's immediate fallback port.save() sees the same disk error.
            throw queryHooks.nextSaveError;
          }
          db.upsertEntries(args.entries, args.updatedAt, args.agentRevision ?? 0);
        };
        if (queryHooks.deferSave) {
          const d = deferred();
          queryHooks.deferredSaves.push({
            finish: () => {
              try {
                execUpsert();
                d.resolve();
              } catch (e) {
                d.reject(e);
              }
            },
            reject: (e) => d.reject(e),
          });
          return d.promise;
        }
        execUpsert();
        return;
      }
      if (cmd === 'catalog_db_delete_entries') {
        const execDel = () => {
          if (queryHooks.nextSaveError) {
            // Keep nextSaveError set so library.ts's immediate fallback port.save() sees the same disk error.
            throw queryHooks.nextSaveError;
          }
          db.deleteEntries(args.paths, args.updatedAt, args.agentRevision ?? 0);
        };
        if (queryHooks.deferSave) {
          const d = deferred();
          queryHooks.deferredSaves.push({
            finish: () => {
              try {
                execDel();
                d.resolve();
              } catch (e) {
                d.reject(e);
              }
            },
            reject: (e) => d.reject(e),
          });
          return d.promise;
        }
        execDel();
        return;
      }
      if (cmd === 'catalog_db_query') {
        totalQueryCalls += 1;
        const refreshRec = activeRefresh ?? lastRefreshStats;
        refreshRec.queryCalls += 1;
        refreshRec.recordedQueries.push(clone(args.query));
        const callNum = refreshRec.queryCalls;

        const execQuery = () => {
          if (queryHooks.failAtCall.has(callNum)) {
            const err = queryHooks.failAtCall.get(callNum);
            queryHooks.failAtCall.delete(callNum);
            refreshRec.errors += 1;
            refreshRec.fallbackUsed = true;
            throw err;
          }
          const raw = db.queryEntries(args.query);
          let nextCursor = raw.nextCursor;
          if (queryHooks.duplicateCursorAtCall.has(callNum)) {
            nextCursor = queryHooks.duplicateCursorAtCall.get(callNum);
          }
          return { entries: raw.entries, nextCursor };
        };

        if (queryHooks.deferAll) {
          const d = deferred();
          queryHooks.deferredQueue.push({
            q: clone(args.query),
            resolve: () => {
              try {
                d.resolve(execQuery());
              } catch (e) {
                d.reject(e);
              }
            },
            resolveCustom: (page) => d.resolve(page),
            reject: (e) => {
              refreshRec.errors += 1;
              refreshRec.fallbackUsed = true;
              d.reject(e);
            },
          });
          return d.promise;
        }
        return execQuery();
      }
      throw new Error(`Unexpected simulated IPC command: ${cmd}`);
    },
  };

  const runInCtx = (fn) => {
    syncCrBrowse();
    return ctxStorage.run(ctx, fn);
  };

  // Install REAL createSqliteCatalogPort() into REAL ports/catalog.ts,
  // explicitly forwarding the non-enumerable portIdentity Symbol token.
  const rawPort = runInCtx(() => sqliteMod.createSqliteCatalogPort());
  const portIdKey = Symbol.for('clearroll.crBrowse.portIdentity');
  const wrappedPort = {
    ...rawPort,
    supportsNativeQuery: () => (supportsNativeOverride !== null ? supportsNativeOverride : rawPort.supportsNativeQuery()),
    load: () => runInCtx(() => rawPort.load()),
    query: (q) => runInCtx(() => rawPort.query(q)),
    save: (c) => runInCtx(() => rawPort.save(c)),
    agentRevision: () => runInCtx(() => rawPort.agentRevision()),
    upsertEntries: (e, u, r) => runInCtx(() => rawPort.upsertEntries(e, u, r)),
    deleteEntries: (p, u, r) => runInCtx(() => rawPort.deleteEntries(p, u, r)),
  };
  if (Object.prototype.hasOwnProperty.call(rawPort, portIdKey)) {
    Object.defineProperty(wrappedPort, portIdKey, {
      value: rawPort[portIdKey],
      enumerable: false,
      configurable: false,
      writable: false,
    });
  }
  catalogPortMod.installCatalogPort(wrappedPort);

  const readBrowseGeneration = () => {
    if (ownCrBrowse && Array.isArray(ownCrBrowse.events) && ownCrBrowse.events.length > 0) {
      const lastWithGen = [...ownCrBrowse.events].reverse().find((ev) => typeof ev.gen === 'number');
      if (lastWithGen) return lastWithGen.gen;
    }
    return syntheticGenCounter;
  };

  const readSnapshotComplete = () => {
    if (ownCrBrowse && 'loadProof' in ownCrBrowse) {
      const proof = ownCrBrowse.loadProof;
      const liveCat = libraryMod.libraryStore.getState().catalog;
      if (!proof) return false;
      if (typeof proof === 'object') {
        if ('complete' in proof && !proof.complete) return false;
        if ('catalog' in proof && proof.catalog !== liveCat) return false;
        if ('valid' in proof && !proof.valid) return false;
      }
      return Boolean(proof);
    }
    return wrappedPort.supportsNativeQuery();
  };

  return {
    get arm() {
      return currentArm;
    },
    get mode() {
      return mode;
    },
    get crBrowse() {
      return ownCrBrowse;
    },
    /** Expose real modules strictly for F2-F5 overlay regression probes. */
    _internals: {
      libraryMod,
      catalogPortMod,
      wrappedPort,
      runInCtx,
    },
    setArm(nextArm) {
      currentArm = nextArm;
      syncCrBrowse();
    },
    db,
    queryHooks,
    resetQueryHooks,
    setSupportsNativeOverride(val) {
      supportsNativeOverride = val;
    },
    injectIncompleteSnapshot(partialCatalog) {
      // Force supportsNativeQuery=true without going through a complete sqlite load()
      supportsNativeOverride = true;
      libraryMod.libraryStore.setState({
        catalog: partialCatalog,
        persistedCatalog: partialCatalog,
        browseResult: null,
        ready: true,
        open: true,
      });
    },
    seedBrowseResult(browseResult) {
      libraryMod.libraryStore.setState({ browseResult });
    },
    async bootFromDb(initialCatalog, opts = {}) {
      if (initialCatalog) db.saveInto(realMod.encodeCatalog(initialCatalog));
      settingsMod.settingsStore.setState({ libraryScope: 'all' });
      loadPageCallCount = 0;
      await runInCtx(() => libraryMod.bootLibrary());
      const loaded = libraryMod.libraryStore.getState().catalog;
      libraryMod.libraryStore.setState({
        open: opts.open ?? (loaded.entries.length > 0 || loaded.collections.some((c) => c.project)),
        filters: opts.filters ? { ...realMod.FILTERS_DEFAULT, ...opts.filters } : { ...realMod.FILTERS_DEFAULT },
        sort: opts.sort ? { ...opts.sort } : { ...realMod.SORT_DEFAULT },
        selection: [],
        anchor: null,
        error: null,
      });
      return loaded;
    },
    async refreshAgentProjects() {
      const before = libraryMod.libraryStore.getState().catalog;
      loadPageCallCount = 0;
      await runInCtx(() => libraryMod.refreshAgentProjects());
      return libraryMod.libraryStore.getState().catalog !== before;
    },
    setFilters(patch, exactObject = null) {
      if (exactObject !== null) {
        libraryMod.libraryStore.setState({ filters: exactObject });
        return exactObject;
      }
      runInCtx(() => libraryMod.setFilters(patch));
      return libraryMod.libraryStore.getState().filters;
    },
    setSort(sort) {
      libraryMod.setSort({ ...sort });
    },
    setLibraryOpen(open) {
      runInCtx(() => libraryMod.setLibraryOpen(open));
    },
    async refreshCatalogBrowse() {
      const stats = makeEmptyRefreshStats();
      lastRefreshStats = stats;
      const prevActive = activeRefresh;
      activeRefresh = stats;
      const eventStart = ownCrBrowse?.events?.length ?? 0;
      const prevBrowseResult = libraryMod.libraryStore.getState().browseResult;
      syntheticGenCounter += 1;
      try {
        await runInCtx(() => libraryMod.refreshCatalogBrowse());
      } finally {
        activeRefresh = prevActive;
      }
      const nextBrowseResult = libraryMod.libraryStore.getState().browseResult;
      stats.browseResultPublished = nextBrowseResult !== null && nextBrowseResult !== prevBrowseResult;
      if (ownCrBrowse && Array.isArray(ownCrBrowse.events)) {
        const newEvents = ownCrBrowse.events.slice(eventStart);
        stats.crBrowseEvents = newEvents;
        stats.skippedNativeQuery = newEvents.some((ev) => ev.type === 'refresh' && ev.shortcut === true);
      }
      return stats;
    },
    visibleEntries: () => runInCtx(() => libraryMod.visibleEntries()),
    visiblePaths: () => runInCtx(() => libraryMod.visibleEntries().map((e) => e.path)),
    selectOnly: (path) => libraryMod.selectOnly(path),
    toggleSelection: (path) => libraryMod.toggleSelection(path),
    selectRange: (path) => libraryMod.selectRange(path),
    selectAll: () => libraryMod.selectAll(),
    clearSelection: () => libraryMod.clearSelection(),
    selectVisiblePaths: (paths) => libraryMod.selectVisiblePaths(paths),
    // Simulated UI interaction mirroring LibraryView.tsx:735-750 over real visibleEntries/selectOnly
    moveSelection(delta, skip) {
      const list = libraryMod.visibleEntries();
      const sel = libraryMod.libraryStore.getState().selection;
      const idx = list.findIndex((e) => e.path === sel.at(-1));
      let next = Math.max(0, Math.min(list.length - 1, idx < 0 ? 0 : idx + delta));
      if (skip && list[next]?.path === skip) next += Math.sign(delta);
      const entry = list[next];
      if (!entry) return;
      libraryMod.selectOnly(entry.path);
    },
    // Drives real library.openSelection + captures simulated openCollectionFromLibrary handoff
    openSelectionForExport(paths, focusPath) {
      lastOpenCollection = null;
      void runInCtx(() => libraryMod.openSelection(paths, focusPath));
      return lastOpenCollection;
    },
    setFlag: (flag, paths) => runInCtx(() => libraryMod.setFlag(flag, paths)),
    setRating: (rating, paths) => runInCtx(() => libraryMod.setRating(rating, paths)),
    setColorLabel: (label, paths) => runInCtx(() => libraryMod.setColorLabel(label, paths)),
    setEntryMetadata: (path, patch) => runInCtx(() => libraryMod.setEntryMetadata(path, patch)),
    removeFromCatalog: (paths) => runInCtx(() => libraryMod.removeFromCatalog(paths)),
    renameEntryFile(fromPath, toPath) {
      const newName = toPath.split(/[\\/]/).pop() ?? toPath;
      return runInCtx(() => libraryMod.renameEntryFile(fromPath, newName));
    },
    createCollectionFromSelection(name, paths) {
      const savePromise = runInCtx(() => libraryMod.createCollectionFromSelection(name, paths));
      const cols = libraryMod.libraryStore.getState().catalog.collections;
      return { collection: cols.at(-1) ?? null, savePromise };
    },
    getState() {
      const s = libraryMod.libraryStore.getState();
      return {
        ...s,
        libraryScope: settingsMod.settingsStore.getState().libraryScope,
        browseGeneration: readBrowseGeneration(),
        totalQueryCalls,
        lastRefreshStats: clone(lastRefreshStats),
        lastOpenCollection: lastOpenCollection ? clone(lastOpenCollection) : null,
        snapshotComplete: readSnapshotComplete(),
        sqliteReady: rawPort.supportsNativeQuery(),
      };
    },
    close() {
      db.close();
    },
  };
}
