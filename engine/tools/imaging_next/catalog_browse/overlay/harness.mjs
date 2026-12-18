// Self-test harness for the CR-65F browse overlay.
//
// Loads the REAL transformed desktop modules (state/library.ts and
// adapters/catalog/sqliteCatalog.ts) in-process with a simulated Tauri IPC
// catalog DB and in-memory platform ports. No product file is modified.

import { existsSync, readFileSync } from 'node:fs';
import { createRequire, registerHooks } from 'node:module';
import { dirname, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { transform } from './index.mjs';

const here = dirname(fileURLToPath(import.meta.url));
export const repoRoot = resolve(here, '../../../../..');
const desktopRequire = createRequire(resolve(repoRoot, 'desktop/package.json'));
const ts = desktopRequire('typescript');

const clone = (value) => (value === undefined ? undefined : JSON.parse(JSON.stringify(value)));
const byteCompare = (a, b) => Buffer.compare(Buffer.from(a, 'utf8'), Buffer.from(b, 'utf8'));

let catalogPromise = null;
let hooksRegistered = false;

export async function loadRealCatalog() {
  if (catalogPromise) return catalogPromise;
  const sharedDir = resolve(repoRoot, 'desktop/src/shared');
  if (!hooksRegistered) {
    registerHooks({
      resolve(specifier, context, nextResolve) {
        if (
          (specifier.startsWith('./') || specifier.startsWith('../')) &&
          !specifier.endsWith('.ts') &&
          !specifier.endsWith('.js') &&
          context.parentURL?.startsWith('file:')
        ) {
          const tsPath = resolve(dirname(fileURLToPath(context.parentURL)), `${specifier}.ts`);
          if (tsPath.startsWith(sharedDir) && existsSync(tsPath)) {
            return { url: pathToFileURL(tsPath).href, shortCircuit: true };
          }
        }
        return nextResolve(specifier, context);
      },
    });
    hooksRegistered = true;
  }
  catalogPromise = await import(pathToFileURL(resolve(sharedDir, 'catalog.ts')).href);
  return catalogPromise;
}

const compiledCache = new Map();

export function transpileTransformed(relativeFromDesktop) {
  const key = relativeFromDesktop;
  if (compiledCache.has(key)) return compiledCache.get(key);
  const source = readFileSync(resolve(repoRoot, 'desktop', relativeFromDesktop), 'utf8');
  const transformed = transform(relativeFromDesktop, source);
  const output = ts.transpileModule(transformed, {
    compilerOptions: {
      module: ts.ModuleKind.CommonJS,
      target: ts.ScriptTarget.ES2022,
      esModuleInterop: true,
      jsx: ts.JsxEmit.ReactJSX,
    },
    reportDiagnostics: true,
    fileName: relativeFromDesktop.split('/').pop(),
  });
  const errors = (output.diagnostics ?? []).filter((d) => d.category === ts.DiagnosticCategory.Error);
  if (errors.length) {
    throw new Error(
      `Transformed ${relativeFromDesktop} has syntax errors: `
      + errors.map((d) => ts.flattenDiagnosticMessageText(d.messageText, '\n')).join('; '),
    );
  }
  compiledCache.set(key, output.outputText);
  return output.outputText;
}

export function evaluateCjs(code, requireFn, filename = 'transformed.js') {
  const module = { exports: {} };
  const fn = new Function('require', 'module', 'exports', '__filename', '__dirname', code);
  fn(requireFn, module, module.exports, filename, dirname(filename));
  return module.exports;
}

function folderKey(folder) {
  return folder.replaceAll('\\', '/').replace(/\/+$/, '').toLowerCase();
}

function folderContains(folder, entryFolder) {
  const f = folderKey(folder);
  const e = folderKey(entryFolder);
  return e === f || e.startsWith(`${f}/`);
}

const CATALOG_META_KEYS = [
  'version', 'folders', 'collections', 'smartCollections', 'lastView', 'lastSelection', 'updatedAt',
];

/**
 * In-memory mock of the desktop/src-tauri/src/catalog_db.rs commands.
 * Rowids follow insertion/upsert order so snapshot paging and iteration order
 * match the real table; query results sort by path (SQLite BINARY order).
 */
export class MockCatalogDb {
  constructor(realMod, initialDoc = null) {
    this.realMod = realMod;
    this.initialized = false;
    this.rows = [];
    this.nextRowId = 1;
    this.meta = {
      version: 1,
      folders: [],
      collections: [],
      smartCollections: [],
      lastView: 'library',
      lastSelection: null,
      updatedAt: 0,
    };
    this.agentRevision = 0;
    this.legacyStore = new Map();
    this.queryCallCount = 0;
    this.loadPageCounter = 0;
    this.queryLog = [];
    this.hooks = {
      failLoadAtPage: new Map(),
      onLoadPage: new Map(),
      mutateLoadPage: null,
      failQueryAt: new Map(),
      duplicateCursorAt: new Map(),
      deferQueries: false,
      pendingQueries: [],
      deferWrites: false,
      pendingWrites: [],
      failAllWrites: null,
      failUpsertOnce: null,
      failSaveOnce: null,
      failUpsertAlways: null,
      failSaveAlways: null,
      failLoadFirstIfEmpty: false,
    };
    if (initialDoc) this.saveInto(initialDoc);
  }

  writeDocument(doc, { bumpRevision = false } = {}) {
    const entries = Array.isArray(doc.entries) ? doc.entries : [];
    const oldRowIds = new Map(this.rows.map((row) => [row.path, row.rowid]));
    const nextRows = [];
    const seen = new Set();
    for (const entry of entries) {
      if (!entry || typeof entry.path !== 'string') continue;
      if (seen.has(entry.path)) continue;
      seen.add(entry.path);
      const rowid = oldRowIds.get(entry.path) ?? this.nextRowId++;
      nextRows.push({ rowid, path: entry.path, entry: clone(entry) });
    }
    this.rows = nextRows.sort((a, b) => a.rowid - b.rowid);
    for (const key of CATALOG_META_KEYS) {
      if (doc[key] !== undefined) this.meta[key] = clone(doc[key]);
    }
    this.initialized = true;
    if (bumpRevision) this.agentRevision += 1;
  }

  saveInto(doc) {
    this.writeDocument(doc);
  }

  externalAgentWrite(mutator) {
    const doc = this.currentDocument();
    const next = mutator(clone(doc)) ?? doc;
    this.writeDocument(next, { bumpRevision: true });
  }

  currentDocument() {
    return {
      ...clone(this.meta),
      entries: this.rows.map((row) => clone(row.entry)),
      agentRevision: this.agentRevision,
    };
  }

  loadPage(limit, afterRow = 0) {
    if (!this.initialized) return null;
    const candidates = this.rows.filter((row) => row.rowid > afterRow);
    const pageRows = candidates.slice(0, limit);
    const nextRow = candidates.length > limit ? pageRows[pageRows.length - 1].rowid : null;
    const entries = pageRows.map((row) => clone(row.entry));
    const page = afterRow === 0
      ? {
        version: this.meta.version,
        folders: clone(this.meta.folders),
        entries,
        collections: clone(this.meta.collections),
        smartCollections: clone(this.meta.smartCollections),
        lastView: this.meta.lastView,
        lastSelection: clone(this.meta.lastSelection),
        updatedAt: this.meta.updatedAt,
        agentRevision: this.agentRevision,
        nextRow,
      }
      : { entries, agentRevision: this.agentRevision, nextRow };
    return page;
  }

  queryEntries(query) {
    const limit = query.limit ?? 200;
    if (!Number.isInteger(limit) || limit < 1 || limit > 1000) throw new RangeError('catalog query limit must be 1-1000');
    const after = query.after ?? '';
    const collection = query.collectionId === undefined ? null
      : new Set(
        (this.meta.collections.find((item) => item.id === query.collectionId)?.paths ?? [])
          .filter((path) => typeof path === 'string')
          .map((path) => path.toLowerCase()),
      );
    const matched = this.rows
      .filter((row) => byteCompare(row.path, after) > 0)
      .filter((row) => query.folder === undefined || folderContains(query.folder, row.entry.folder ?? dirnameFallback(row.path)))
      .filter((row) => row.entry.rating >= (query.ratingMin ?? 0))
      .filter((row) => query.flag === undefined || row.entry.flag === query.flag)
      .filter((row) => query.label === undefined || row.entry.label === query.label)
      .filter((row) => !query.editedOnly || row.entry.edited === true)
      .filter((row) => !query.lens || row.entry.shooting?.lens === query.lens)
      .filter((row) => query.iso === undefined || row.entry.shooting?.iso === query.iso)
      .filter((row) => !query.filmStock || row.entry.filmStock === query.filmStock)
      .filter((row) => !query.collectionId || (collection && collection.has(row.path.toLowerCase())))
      .sort((a, b) => byteCompare(a.path, b.path));
    const pageRows = matched.slice(0, limit);
    return {
      entries: pageRows.map((row) => clone(row.entry)),
      nextCursor: matched.length > limit ? pageRows[pageRows.length - 1].path : null,
    };
  }

  _takeWriteError(kind) {
    if (this.hooks.failAllWrites) return this.hooks.failAllWrites;
    const once = kind === 'upsert' ? this.hooks.failUpsertOnce : this.hooks.failSaveOnce;
    if (once) {
      if (kind === 'upsert') this.hooks.failUpsertOnce = null;
      else this.hooks.failSaveOnce = null;
      return once;
    }
    return kind === 'upsert' ? this.hooks.failUpsertAlways : this.hooks.failSaveAlways;
  }

  _checkRevision(agentRevision) {
    if ((agentRevision ?? 0) !== this.agentRevision) {
      throw new Error('Agent changed the library. Reload before saving.');
    }
  }

  _doUpsert(entries, updatedAt) {
    for (const entry of entries) {
      const existing = this.rows.find((row) => row.path === entry.path);
      if (existing) existing.entry = clone(entry);
      else this.rows.push({ rowid: this.nextRowId++, path: entry.path, entry: clone(entry) });
    }
    this.meta.updatedAt = updatedAt;
    this.initialized = true;
  }

  _doDelete(paths, updatedAt) {
    const wanted = new Set(paths);
    this.rows = this.rows.filter((row) => !wanted.has(row.path));
    this.meta.updatedAt = updatedAt;
    this.initialized = true;
  }

  _runWrite(exec) {
    if (this.hooks.deferWrites) {
      return new Promise((resolveWrite, rejectWrite) => {
        this.hooks.pendingWrites.push({
          finish: () => {
            try {
              exec();
              resolveWrite();
            } catch (error) {
              rejectWrite(error);
            }
          },
          reject: rejectWrite,
        });
      });
    }
    try {
      exec();
      return Promise.resolve();
    } catch (error) {
      return Promise.reject(error);
    }
  }

  async invoke(method, args = {}) {
    switch (method) {
      case 'catalog_db_load': {
        if (!this.initialized) return null;
        const afterRow = args.afterRow ?? 0;
        if (afterRow === 0) this.loadPageCounter = 1;
        else this.loadPageCounter += 1;
        const fail = this.hooks.failLoadAtPage.get(this.loadPageCounter);
        if (fail) {
          this.hooks.failLoadAtPage.delete(this.loadPageCounter);
          throw fail;
        }
        const onPage = this.hooks.onLoadPage.get(this.loadPageCounter);
        if (onPage) {
          this.hooks.onLoadPage.delete(this.loadPageCounter);
          onPage(this);
        }
        const page = this.loadPage(args.limit, afterRow);
        if (typeof this.hooks.mutateLoadPage === 'function') {
          return this.hooks.mutateLoadPage(page, this.loadPageCounter, args);
        }
        return page;
      }
      case 'catalog_db_query': {
        this.queryCallCount += 1;
        const call = this.queryCallCount;
        this.queryLog.push(clone(args.query));
        const exec = () => {
          const fail = this.hooks.failQueryAt.get(call);
          if (fail) {
            this.hooks.failQueryAt.delete(call);
            throw fail;
          }
          let page = this.queryEntries(args.query);
          if (this.hooks.duplicateCursorAt.has(call)) {
            const cursor = this.hooks.duplicateCursorAt.get(call);
            this.hooks.duplicateCursorAt.delete(call);
            page = { ...page, nextCursor: cursor };
          }
          return page;
        };
        if (this.hooks.deferQueries) {
          return new Promise((resolveQuery, rejectQuery) => {
            this.hooks.pendingQueries.push({
              call,
              query: clone(args.query),
              resolve: () => {
                try {
                  resolveQuery(exec());
                } catch (error) {
                  rejectQuery(error);
                }
              },
              reject: rejectQuery,
            });
          });
        }
        return exec();
      }
      case 'catalog_db_save': {
        return this._runWrite(() => {
          const error = this._takeWriteError('save');
          if (error) throw error;
          this._checkRevision(args.catalog?.agentRevision);
          this.writeDocument(args.catalog);
        });
      }
      case 'catalog_db_upsert_entries': {
        return this._runWrite(() => {
          if (!this.initialized) throw new Error('catalog database is not initialized');
          const error = this._takeWriteError('upsert');
          if (error) throw error;
          this._checkRevision(args.agentRevision);
          this._doUpsert(args.entries ?? [], args.updatedAt);
        });
      }
      case 'catalog_db_delete_entries': {
        return this._runWrite(() => {
          if (!this.initialized) throw new Error('catalog database is not initialized');
          const error = this._takeWriteError('upsert');
          if (error) throw error;
          this._checkRevision(args.agentRevision);
          this._doDelete(args.paths ?? [], args.updatedAt);
        });
      }
      case 'catalog_agent_revision':
        return this.initialized ? this.agentRevision : 0;
      case 'store_read':
        return clone(this.legacyStore.get(`${args.area}/${args.name}`) ?? null);
      case 'store_write':
        this.legacyStore.set(`${args.area}/${args.name}`, clone(args.value));
        return null;
      default:
        throw new Error(`MockCatalogDb invoke: unsupported method ${method}`);
    }
  }

  resolveQuery(index = 0) {
    const item = this.hooks.pendingQueries.splice(index, 1)[0];
    if (!item) throw new Error(`No pending query at ${index}`);
    item.resolve();
    return item;
  }

  rejectQuery(index, error) {
    const item = this.hooks.pendingQueries.splice(index, 1)[0];
    if (!item) throw new Error(`No pending query at ${index}`);
    item.reject(error);
    return item;
  }

  finishWrite(index = 0) {
    const item = this.hooks.pendingWrites.splice(index, 1)[0];
    if (!item) throw new Error(`No pending write at ${index}`);
    item.finish();
    return item;
  }

  failWrite(index, error = new Error('injected write failure')) {
    const item = this.hooks.pendingWrites.splice(index, 1)[0];
    if (!item) throw new Error(`No pending write at ${index}`);
    item.reject(error);
    return item;
  }

  resetQueryCounter() {
    this.queryCallCount = 0;
    this.queryLog.length = 0;
  }
}

function dirnameFallback(path) {
  const at = Math.max(path.lastIndexOf('/'), path.lastIndexOf('\\'));
  return at > 0 ? path.slice(0, at) : path;
}

function makeZustand() {
  function createStore(initializer) {
    const listeners = new Set();
    let state;
    const setState = (partial) => {
      const next = typeof partial === 'function' ? partial(state) : partial;
      state = { ...state, ...next };
      for (const listener of listeners) listener(state);
    };
    const getState = () => state;
    const subscribe = (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    };
    state = initializer(setState, getState);
    return { getState, setState, subscribe };
  }
  return {
    vanilla: { createStore },
    react: { useStore: (store, selector) => selector(store.getState()) },
  };
}

export async function createBrowseRuntime(options = {}) {
  const realMod = await loadRealCatalog();
  const registryKey = Symbol.for('clearroll.crBrowse.reg');
  delete globalThis[registryKey];
  delete globalThis.__crBrowse;
  const db = options.db ?? new MockCatalogDb(realMod, options.initialDoc ?? null);
  const flags = { inTauri: options.inTauri ?? true };
  const openCollectionCalls = [];
  const zustand = makeZustand();
  const settingsState = { libraryScope: 'all' };
  const settingsStore = {
    getState: () => settingsState,
    set: (key, value) => { settingsState[key] = value; },
  };
  let installedPort = null;

  const sqliteJs = transpileTransformed('src/adapters/catalog/sqliteCatalog.ts');
  const sqliteRequire = (specifier) => {
    switch (specifier) {
      case '@tauri-apps/api/core':
        return { invoke: (method, args) => db.invoke(method, args) };
      case '@shared/catalog':
        return realMod;
      case '../../host/transport':
        return { inTauri: () => flags.inTauri };
      case '../../ports/catalog':
        return { createPlatformCatalogPort: () => makeLegacyPort(db, realMod) };
      default:
        throw new Error(`Unexpected sqliteCatalog require: ${specifier}`);
    }
  };
  const sqliteModule = evaluateCjs(sqliteJs, sqliteRequire, 'sqliteCatalog.ts');
  let port = sqliteModule.createSqliteCatalogPort();
  installedPort = () => port;

  const libraryJs = transpileTransformed('src/state/library.ts');
  const platformStub = {
    kind: 'tauri',
    log: () => {},
    renameImage: async () => {},
    sidecarLoad: async () => null,
    sidecarSave: async () => '',
    storeRead: async () => null,
    storeWrite: async () => {},
    expandPaths: async () => [],
    pathExists: async () => false,
  };
  const libraryRequire = (specifier) => {
    switch (specifier) {
      case 'zustand/vanilla':
        return zustand.vanilla;
      case 'zustand':
        return zustand.react;
      case '@shared/catalog':
        return realMod;
      case '@shared/publication':
        return { readDrafts: () => ({}) };
      case '@shared/creativeProject':
        return {
          linkShot: (catalog) => catalog,
          markPublication: (catalog) => catalog,
          recordOutputs: (catalog) => catalog,
        };
      case '../platform':
        return {
          baseName: (path) => path.split(/[\\/]/).pop() ?? path,
          joinPath: (folder, name) => `${folder}/${name}`,
          platform: () => platformStub,
        };
      case '../ports/host':
        return {
          hostPort: () => ({
            thumbnail: async () => { throw new Error('No preview'); },
            probe: async () => { throw new Error('No probe'); },
            state: async () => null,
          }),
        };
      case '../ports/pool':
        return {
          poolPort: () => ({
            available: () => false,
            maxWorkers: 1,
            ensure: async () => ({ workers: 0 }),
            shutdown: async () => {},
            thumbnail: async () => { throw new Error('No preview'); },
            probe: async () => { throw new Error('No probe'); },
          }),
        };
      case '../ports/catalog':
        return { catalogPort: () => installedPort() };
      case '../app/openCollection':
        return {
          openCollectionFromLibrary: async (folder, files, active, picked) => {
            openCollectionCalls.push({ folder, files: clone(files), active, picked: clone(picked) });
          },
        };
      case '../app/libraryActions':
        return { registerLibraryActions: () => {} };
      case '../app/selection':
        return { currentSelection: () => null };
      case './thumbs':
        return { thumbs: { setFallback: () => {} } };
      case '@shared/samples':
        return { updateSamples: (catalog) => catalog };
      case './settings':
        return { settingsStore };
      case '@shared/fileTypes':
        return { matchesImportFormat: () => true };
      case '@shared/whiteBalance':
        return { isRawPath: () => false };
      case '@shared/xmp':
        return { decodeXmp: () => ({}), encodeXmp: () => '' };
      case '@shared/clipboard':
        return { DEFAULT_CLIPBOARD_GROUPS: [] };
      case '@shared/librarySync':
        return { canSyncRecipe: () => true, encodeLibrarySync: () => '' };
      case '@shared/sidecar':
        return {
          decodeSidecar: () => ({ params: {} }),
          legacyProcessVersions: {},
          newSidecar: () => ({ params: {} }),
        };
      case '../i18n':
        return { t: (key) => String(key) };
      default:
        throw new Error(`Unexpected library require: ${specifier}`);
    }
  };
  const libraryModule = evaluateCjs(libraryJs, libraryRequire, 'library.ts');
  const store = libraryModule.libraryStore;

  const runtime = {
    realMod,
    db,
    port,
    library: libraryModule,
    store,
    api: () => globalThis.__crBrowse,
    events: () => globalThis.__crBrowse.events,
    setArm(arm) { globalThis.__crBrowse.arm = arm; },
    flags,
    openCollectionCalls,
    setPort(next) {
      port = next;
      runtime.port = next;
    },
    createPort() {
      return sqliteModule.createSqliteCatalogPort();
    },
    wrapPort(overrides) {
      const base = port;
      const wrapper = {
        supportsNativeQuery: () => base.supportsNativeQuery?.(),
        agentRevision: (...a) => base.agentRevision(...a),
        query: (...a) => base.query(...a),
        load: (...a) => base.load(...a),
        save: (...a) => base.save(...a),
        upsertEntries: (...a) => base.upsertEntries(...a),
        deleteEntries: (...a) => base.deleteEntries(...a),
        thumbSave: (...a) => base.thumbSave(...a),
        thumbRead: (...a) => base.thumbRead(...a),
        thumbRemove: (...a) => base.thumbRemove(...a),
        ...overrides,
      };
      const identity = Object.getOwnPropertyDescriptor(
        base,
        Symbol.for('clearroll.crBrowse.portIdentity'),
      );
      if (identity) {
        Object.defineProperty(wrapper, Symbol.for('clearroll.crBrowse.portIdentity'), {
          value: identity.value,
          enumerable: false,
        });
      }
      port = wrapper;
      runtime.port = port;
      return port;
    },
    async boot(opts = {}) {
      await libraryModule.bootLibrary();
      if (opts.filters || opts.sort || opts.open !== undefined) {
        store.setState({
          ...(opts.filters ? { filters: { ...realMod.FILTERS_DEFAULT, ...opts.filters } } : {}),
          ...(opts.sort ? { sort: { ...realMod.SORT_DEFAULT, ...opts.sort } } : {}),
          ...(opts.open !== undefined ? { open: opts.open } : {}),
        });
      } else {
        store.setState({ filters: { ...realMod.FILTERS_DEFAULT }, sort: { ...realMod.SORT_DEFAULT }, open: true });
      }
      return store.getState().catalog;
    },
    setFilters(patch) {
      libraryModule.setFilters(patch);
      return store.getState().filters;
    },
    resetFilters(filters = {}) {
      store.setState({ filters: { ...realMod.FILTERS_DEFAULT, ...filters } });
      return store.getState().filters;
    },
    async refresh() {
      const before = db.queryCallCount;
      await libraryModule.refreshCatalogBrowse();
      return db.queryCallCount - before;
    },
    visible() {
      return libraryModule.visibleEntries().map((entry) => entry.path);
    },
    async refreshAgentProjects() {
      await libraryModule.refreshAgentProjects();
    },
    clearEvents() {
      const api = globalThis.__crBrowse;
      const before = api.events.length;
      api.clear();
      return before;
    },
    eventsFor(gen, type = null) {
      return globalThis.__crBrowse.events.filter((event) => event.gen === gen && (type === null || event.type === type));
    },
    lastEvent(type = null) {
      const events = globalThis.__crBrowse.events;
      for (let i = events.length - 1; i >= 0; i -= 1) {
        if (type === null || events[i].type === type) return events[i];
      }
      return null;
    },
    async settle() {
      for (let i = 0; i < 20; i += 1) await Promise.resolve();
      const events = globalThis.__crBrowse.events;
      const last = events[events.length - 1];
      if (last && last.type === 'settled') return last;
      for (let i = events.length - 1; i >= 0; i -= 1) if (events[i].type === 'settled') return events[i];
      return null;
    },
    close() {},
  };
  return runtime;
}

export function createLibraryViewRenderer(runtime) {
  const realMod = runtime.realMod;
  const js = transpileTransformed('src/windows/LibraryView.tsx');
  const slots = [];
  let cursor = 0;
  let pendingLayout = [];
  const sameDeps = (a, b) => Array.isArray(a) && Array.isArray(b) && a.length === b.length
    && a.every((value, index) => Object.is(value, b[index]));
  const react = {
    memo: (component) => component,
    useCallback: (fn, deps) => {
      const index = cursor++;
      const prev = slots[index];
      if (!prev || prev.kind !== 'callback' || !sameDeps(prev.deps, deps)) slots[index] = { kind: 'callback', fn, deps };
      return slots[index].fn;
    },
    useEffect: (fn, deps) => {
      const index = cursor++;
      const prev = slots[index];
      if (!prev || prev.kind !== 'effect' || !sameDeps(prev.deps, deps)) slots[index] = { kind: 'effect', deps };
    },
    useLayoutEffect: (fn, deps) => {
      const index = cursor++;
      const prev = slots[index];
      if (!prev || prev.kind !== 'layout' || !sameDeps(prev.deps, deps)) {
        slots[index] = { kind: 'layout', deps };
        pendingLayout.push(fn);
      }
    },
    useState: (init) => {
      const index = cursor++;
      if (!slots[index] || slots[index].kind !== 'state') {
        slots[index] = { kind: 'state', value: typeof init === 'function' ? init() : init };
      }
      return [slots[index].value, (next) => {
        slots[index].value = typeof next === 'function' ? next(slots[index].value) : next;
      }];
    },
    useRef: (init) => {
      const index = cursor++;
      if (!slots[index] || slots[index].kind !== 'ref') slots[index] = { kind: 'ref', value: { current: init } };
      return slots[index].value;
    },
    useMemo: (fn, deps) => {
      const index = cursor++;
      const prev = slots[index];
      if (!prev || prev.kind !== 'memo' || !sameDeps(prev.deps, deps)) {
        slots[index] = { kind: 'memo', value: fn(), deps };
      }
      return slots[index].value;
    },
  };
  const reactProxy = new Proxy(react, {
    get(target, prop) {
      if (prop in target) return target[prop];
      return prop === '__esModule' ? true : () => null;
    },
  });
  const jsxRuntime = { jsx: () => null, jsxs: () => null, Fragment: Symbol('Fragment') };
  const componentStub = new Proxy({ __esModule: true }, {
    get(target, prop) {
      return prop === '__esModule' ? true : () => null;
    },
  });
  const settingsState = { libraryThumbSize: 180 };
  const settingsStore = {
    getState: () => settingsState,
    set: (key, value) => { settingsState[key] = value; },
  };
  const sessionState = { selection: null, catalog: { stock: () => null } };
  const platformStub = {
    log: () => {},
    sidecarLoad: async () => null,
  };
  const requireFn = (specifier) => {
    switch (specifier) {
      case 'react':
        return reactProxy;
      case 'react/jsx-runtime':
        return jsxRuntime;
      case '@radix-ui/react-dropdown-menu':
      case '@radix-ui/react-dialog':
        return componentStub;
      case '@shared/catalog':
        return realMod;
      case '@shared/creativeProject':
        return { isProject: () => false };
      case '../i18n':
        return { t: (key) => String(key) };
      case './actions':
        return { importFolderDialog: () => {}, openFilesDialog: () => {} };
      case '../controls/icons':
        return { Import: () => null };
      case '../controls/HelpTip':
        return { HelpTip: () => null };
      case './PreviewBuildStatus':
      case './LibraryReviewPreview':
      case './LibraryCompareDialog':
      case './ProjectDesk':
      case './LibraryFolderTree':
        return componentStub;
      case '../platform':
        return {
          baseName: (path) => path.split(/[\\/]/).pop() ?? path,
          platform: () => platformStub,
        };
      case '../state/session':
        return {
          importPreviews: () => {},
          useSession: (selector) => selector(sessionState),
        };
      case '../state/settings':
        return {
          LIBRARY_THUMB_SIZE: { min: 120, max: 320, step: 20 },
          settingsStore,
          useSettings: (selector) => selector(settingsState),
        };
      case '../state/library':
        return runtime.library;
      case './library.css':
        return {};
      case './virtualGrid':
        return {
          computeGridColumns: () => 4,
          computeVirtualGridWindow: ({ totalCount }) => ({
            totalCount,
            startIndex: 0,
            endIndex: Math.min(totalCount, 8),
            topSpacerPx: 0,
            bottomSpacerPx: 0,
          }),
          estimateRowHeight: () => 120,
          scrollTopForIndex: () => null,
        };
      default:
        throw new Error(`Unexpected LibraryView require: ${specifier}`);
    }
  };
  const module = evaluateCjs(js, requireFn, 'LibraryView.tsx');
  return {
    module,
    render() {
      cursor = 0;
      pendingLayout = [];
      module.LibraryView({ positionRef: { current: null } });
      const callbacks = pendingLayout;
      pendingLayout = [];
      for (const callback of callbacks) callback();
      return callbacks.length;
    },
  };
}

function makeLegacyPort(db, realMod) {
  return {
    async load() {
      const raw = await db.invoke('store_read', { area: 'Catalog', name: 'catalog.json' });
      return realMod.decodeCatalog(raw);
    },
    async query(q) {
      const catalog = await this.load();
      const limit = q.limit ?? 200;
      const collection = q.collectionId === undefined ? null
        : new Set(catalog.collections.find((item) => item.id === q.collectionId)?.paths ?? []);
      const rows = catalog.entries
        .filter((entry) => entry.path > (q.after ?? '')
          && (q.folder === undefined || folderContains(q.folder, entry.folder))
          && entry.rating >= (q.ratingMin ?? 0)
          && (q.flag === undefined || entry.flag === q.flag)
          && (q.label === undefined || entry.label === q.label)
          && (!q.editedOnly || entry.edited)
          && (!q.lens || entry.shooting?.lens === q.lens)
          && (q.iso === undefined || entry.shooting?.iso === q.iso)
          && (!q.filmStock || entry.filmStock === q.filmStock)
          && (!collection || collection.has(entry.path.toLowerCase())))
        .sort((a, b) => (a.path < b.path ? -1 : a.path > b.path ? 1 : 0));
      const entries = rows.slice(0, limit);
      return { entries, nextCursor: rows.length > limit ? entries[limit - 1].path : null };
    },
    async save(catalog) {
      await db.invoke('store_write', { area: 'Catalog', name: 'catalog.json', value: realMod.encodeCatalog(catalog) });
    },
    async upsertEntries() { throw new Error('legacy port has no incremental upsert'); },
    async deleteEntries() { throw new Error('legacy port has no incremental delete'); },
    thumbSave: async () => '',
    thumbRead: async () => null,
    thumbRemove: async () => {},
  };
}
