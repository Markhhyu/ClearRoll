// CR-65F-BROWSE-AB-80D7 R2 research overlay.
//
// Pure text transform applied by the coordinator to an isolated research copy
// of the desktop sources. It never edits product files itself. Every target is
// anchored to the frozen base commit source (LF-normalized SHA-256) and to
// unique structural anchors; any drift throws instead of emitting a partially
// rewritten module.

import { createHash } from 'node:crypto';

const BASE_LF_SHA256 = {
  'src/adapters/catalog/sqliteCatalog.ts':
    '0b104498e488dc7d10795f9151e73683861e5b8aab001fb6bef0fcafa95a1f1d',
  'src/state/library.ts':
    '6ed2145d0cab02806be8b2890ac28465b257fd0a750f8e461ebab744df28c31a',
  'src/windows/LibraryView.tsx':
    '14bd7b751c99f9e2ba34951a6dcea406dc5225a7e52e4180d1561da854d2fae3',
};

const REGISTRY = `
/* cr65f-browse overlay: lightweight observation only (research build) */
type __CrArm = 'A' | 'B';
type __CrPageLog = { afterRow: number; count: number; nextRow: number | null; agentRevision: number | null; ms: number };
type __CrProof = {
  source: string; complete: boolean; inProgress: boolean; inTauri: boolean; sqliteReady: boolean;
  pages: number; rawRows: number; decodedEntries: number; droppedRows: number;
  rawUniquePaths: number; duplicateRows: number; invalidRows: number;
  nextRowTerminated: boolean; revisionStable: boolean; revisionValid: boolean;
  cursorValid: boolean; pageLengthsValid: boolean; pathsStable: boolean; anomalies: string[];
  agentRevision: number | null;
  updatedAt: number | null; durationMs: number; t: number; error: string | null;
  pageLog: __CrPageLog[]; catalogTag: number | null;
};
type __CrAdapter = {
  inTauri: boolean; sqliteReady: boolean; snapshotComplete: boolean; persistedRef: object | null;
  conflictStale: boolean; latestLoad: __CrProof | null; completeProof: __CrProof | null;
  lineage: string | null; queryAdapter: string | null; queryCount: number;
  portIdentity: object | null; portSupportsNative: unknown;
};
type __CrReg = {
  seq: number; events: Record<string, unknown>[]; commits: Record<string, unknown>[];
  recomputes: Record<string, unknown>[]; tags: WeakMap<object, number>; nextTag: number;
  adapter: __CrAdapter; currentGen: number; currentArm: __CrArm; lastCommitEntries: object | null;
};
const __crHost = globalThis as unknown as Record<PropertyKey, unknown>;
const __crKey = Symbol.for('clearroll.crBrowse.reg');
const __crReg = (__crHost[__crKey] ??= {
  seq: 0,
  events: [],
  commits: [],
  recomputes: [],
  tags: new WeakMap<object, number>(),
  nextTag: 1,
  adapter: {
    inTauri: false,
    sqliteReady: false,
    snapshotComplete: false,
    persistedRef: null,
    conflictStale: false,
    latestLoad: null,
    completeProof: null,
    lineage: null,
    queryAdapter: null,
    queryCount: 0,
    portIdentity: null,
    portSupportsNative: null,
  },
  currentGen: 0,
  currentArm: 'A',
  lastCommitEntries: null,
} as __CrReg) as __CrReg;
function __crNow(): number {
  return typeof performance !== 'undefined' && typeof performance.now === 'function' ? performance.now() : Date.now();
}
function __crTag(value: object): number {
  let id = __crReg.tags.get(value);
  if (id === undefined) { id = __crReg.nextTag++; __crReg.tags.set(value, id); }
  return id;
}
function __crReadArm(): __CrArm {
  const api = (typeof window !== 'undefined'
    ? (window as unknown as { __crBrowse?: { arm?: unknown } }).__crBrowse
    : undefined)
    ?? (globalThis as unknown as { __crBrowse?: { arm?: unknown } }).__crBrowse;
  return api && api.arm === 'B' ? 'B' : 'A';
}
function __crPush(fields: Record<string, unknown>): Record<string, unknown> {
  const event: Record<string, unknown> = {
    ...fields,
    seq: ++__crReg.seq,
    t: __crNow(),
    gen: (fields.gen as number | undefined) ?? __crReg.currentGen,
    arm: (fields.arm as __CrArm | undefined) ?? __crReg.currentArm,
  };
  __crReg.events.push(event);
  if (__crReg.events.length > 4096) __crReg.events.splice(0, __crReg.events.length - 4096);
  return event;
}
`;

const SQLITE_LOAD = () => `    async load() {
      sqliteReady = false;
      const __crStart = __crNow();
      const __crInTauri = inTauri();
      __crReg.adapter.inTauri = __crInTauri;
      __crReg.adapter.sqliteReady = false;
      __crInvalidateSnapshotProof();
      const __crProof: __CrProof = {
        source: __crInTauri ? 'none' : 'browser-json',
        complete: false,
        inProgress: true,
        inTauri: __crInTauri,
        sqliteReady: false,
        pages: 0,
        rawRows: 0,
        decodedEntries: 0,
        droppedRows: 0,
        rawUniquePaths: 0,
        duplicateRows: 0,
        invalidRows: 0,
        nextRowTerminated: false,
        revisionStable: false,
        revisionValid: false,
        cursorValid: true,
        pageLengthsValid: true,
        pathsStable: false,
        anomalies: [],
        agentRevision: null,
        updatedAt: null,
        durationMs: 0,
        t: __crStart,
        error: null,
        pageLog: [],
        catalogTag: null,
      };
      __crReg.adapter.latestLoad = __crProof;
      const __crAnomaly = (reason: string): void => {
        if (!__crProof.anomalies.includes(reason)) __crProof.anomalies.push(reason);
      };
      const __crValidRevision = (value: unknown): value is number =>
        typeof value === 'number' && Number.isSafeInteger(value) && value >= 0;
      const __crFinishProof = (catalog: Catalog | null, complete: boolean, source: string, error: string | null): void => {
        __crProof.inProgress = false;
        __crProof.complete = complete;
        __crProof.source = source;
        __crProof.error = error;
        __crProof.sqliteReady = complete || (inTauri() && sqliteReady);
        __crProof.durationMs = __crNow() - __crStart;
        if (catalog) __crProof.catalogTag = __crTag(catalog);
        __crReg.adapter.latestLoad = __crProof;
        if (complete && catalog) __crReg.adapter.completeProof = __crProof;
      };
      try {
        if (!inTauri()) {
          __crProof.source = 'browser-json';
          const legacyCatalog = await legacy.load();
          __crFinishProof(legacyCatalog, false, 'browser-json', null);
          return legacyCatalog;
        }
        let document: CatalogSnapshotPage | null = null;
        try {
          const __t0 = __crNow();
          document = await invoke<CatalogSnapshotPage | null>('catalog_db_load', { limit: CATALOG_PAGE_SIZE });
          if (document) {
            __crProof.pages = 1;
            const __firstEntries = (document as unknown as { entries?: unknown }).entries;
            const __firstArray = Array.isArray(__firstEntries);
            const __firstCount = __firstArray ? __firstEntries.length : 0;
            if (!__firstArray) {
              __crProof.pageLengthsValid = false;
              __crAnomaly('first-page-entries-not-array');
            } else if (__firstCount > CATALOG_PAGE_SIZE) {
              __crProof.pageLengthsValid = false;
              __crAnomaly('page-length-exceeds-limit');
            }
            if (__firstArray && document.nextRow != null && __firstCount !== CATALOG_PAGE_SIZE) {
              __crProof.pageLengthsValid = false;
              __crAnomaly('non-final-page-not-full');
            }
            __crProof.pageLog.push({
              afterRow: 0,
              count: __firstCount,
              nextRow: typeof document.nextRow === 'number' ? document.nextRow : null,
              agentRevision: __crValidRevision(document.agentRevision) ? document.agentRevision : null,
              ms: __crNow() - __t0,
            });
          }
        } catch {
          // An older shell without the command falls through to the JSON store.
        }
        if (document) {
          const entries = [...document.entries];
          let afterRow = 0;
          let nextRow = document.nextRow;
          let __lastNextRow: unknown = document.nextRow;
          __crProof.source = 'sqlite';
          __crProof.rawRows = entries.length;
          __crProof.revisionValid = __crValidRevision(document.agentRevision);
          __crProof.revisionStable = __crProof.revisionValid;
          __crProof.agentRevision = __crProof.revisionValid ? document.agentRevision : null;
          if (!__crProof.revisionValid) __crAnomaly('invalid-agent-revision');
          const __docMeta = document as unknown as Record<string, unknown>;
          __crProof.updatedAt = typeof __docMeta.updatedAt === 'number' && Number.isFinite(__docMeta.updatedAt)
            ? __docMeta.updatedAt : null;
          try {
            while (nextRow != null) {
              if (!Number.isSafeInteger(nextRow) || nextRow <= afterRow) {
                __crProof.cursorValid = false;
                __crAnomaly('invalid-cursor');
                throw new Error('Invalid catalogue snapshot cursor');
              }
              afterRow = nextRow;
              const __t0 = __crNow();
              const page = await invoke<CatalogSnapshotPage | null>('catalog_db_load', { limit: CATALOG_PAGE_SIZE, afterRow });
              if (!page) {
                __crProof.pageLog.push({
                  afterRow, count: 0, nextRow: null, agentRevision: null, ms: __crNow() - __t0,
                });
                __crAnomaly('missing-page');
                throw new Error('The catalogue snapshot disappeared during loading');
              }
              const __pageEntries = (page as unknown as { entries?: unknown }).entries;
              const __pageArray = Array.isArray(__pageEntries);
              const __pageCount = __pageArray ? __pageEntries.length : 0;
              if (!__pageArray) {
                __crProof.pageLengthsValid = false;
                __crAnomaly('page-entries-not-array');
              } else if (__pageCount > CATALOG_PAGE_SIZE) {
                __crProof.pageLengthsValid = false;
                __crAnomaly('page-length-exceeds-limit');
              }
              if (__pageArray && page.nextRow != null && __pageCount !== CATALOG_PAGE_SIZE) {
                __crProof.pageLengthsValid = false;
                __crAnomaly('non-final-page-not-full');
              }
              if (__pageArray && page.nextRow === null && __pageCount === 0) {
                __crProof.pageLengthsValid = false;
                __crAnomaly('empty-final-page-after-cursor');
              }
              if (page.agentRevision !== document.agentRevision) {
                __crProof.revisionStable = false;
                __crProof.pageLog.push({
                  afterRow,
                  count: __pageCount,
                  nextRow: typeof page.nextRow === 'number' ? page.nextRow : null,
                  agentRevision: __crValidRevision(page.agentRevision) ? page.agentRevision : null,
                  ms: __crNow() - __t0,
                });
                __crAnomaly(__crValidRevision(page.agentRevision) ? 'revision-changed' : 'invalid-page-revision');
                throw new Error('Agent changed catalogue during loading');
              }
              if (!__crValidRevision(page.agentRevision)) {
                __crProof.revisionValid = false;
                __crProof.revisionStable = false;
                __crAnomaly('invalid-page-revision');
              }
              entries.push(...page.entries);
              __crProof.rawRows = entries.length;
              __crProof.pages += 1;
              __crProof.pageLog.push({
                afterRow,
                count: __pageCount,
                nextRow: typeof page.nextRow === 'number' ? page.nextRow : null,
                agentRevision: __crValidRevision(page.agentRevision) ? page.agentRevision : null,
                ms: __crNow() - __t0,
              });
              __lastNextRow = page.nextRow;
              nextRow = page.nextRow;
            }
          } catch (e) {
            __crFinishProof(null, false, 'sqlite', String(e));
            throw e;
          }
          __crProof.nextRowTerminated = __lastNextRow === null;
          if (!__crProof.nextRowTerminated) __crAnomaly('final-next-row-not-null');
          sqliteReady = true;
          __crReg.adapter.sqliteReady = true;
          __crReg.adapter.inTauri = inTauri();
          const decoded = decodeCatalog({ ...document, entries });
          __crProof.decodedEntries = decoded.entries.length;
          __crProof.droppedRows = Math.max(0, entries.length - decoded.entries.length);
          const __rawKeys = new Set<string>();
          let __rawInvalid = 0;
          let __rawDuplicate = 0;
          for (const raw of entries) {
            if (!raw || typeof raw !== 'object') {
              __rawInvalid += 1;
              continue;
            }
            const rawPath = (raw as unknown as Record<string, unknown>).path;
            if (typeof rawPath !== 'string' || rawPath.trim() === '') {
              __rawInvalid += 1;
              continue;
            }
            const key = rawPath.toLowerCase();
            if (__rawKeys.has(key)) __rawDuplicate += 1;
            else __rawKeys.add(key);
          }
          __crProof.rawUniquePaths = __rawKeys.size;
          __crProof.duplicateRows = __rawDuplicate;
          __crProof.invalidRows = __rawInvalid;
          if (__rawInvalid > 0) __crAnomaly('invalid-raw-rows');
          if (__rawDuplicate > 0) __crAnomaly('duplicate-raw-paths');
          if (__crProof.rawRows !== __crProof.decodedEntries) __crAnomaly('raw-decoded-count-mismatch');
          if (__crProof.droppedRows !== 0) __crAnomaly('rows-dropped-by-decode');
          const __decodedKeys = new Set<string>();
          for (const item of decoded.entries) {
            const key = item.path.toLowerCase();
            if (__decodedKeys.has(key)) __crAnomaly('decoded-duplicate-paths');
            else __decodedKeys.add(key);
          }
          let __pathsStable = __decodedKeys.size === __rawKeys.size;
          if (__pathsStable) {
            for (const key of __rawKeys) {
              if (!__decodedKeys.has(key)) {
                __pathsStable = false;
                break;
              }
            }
          }
          __crProof.pathsStable = __pathsStable;
          if (!__pathsStable) __crAnomaly('path-set-changed');
          const __proofComplete = __crProof.revisionValid && __crProof.revisionStable &&
            __crProof.nextRowTerminated && __crProof.cursorValid && __crProof.pageLengthsValid &&
            __crProof.pathsStable && __crProof.rawRows === __crProof.decodedEntries &&
            __crProof.droppedRows === 0 && __crProof.duplicateRows === 0 && __crProof.invalidRows === 0 &&
            __crProof.anomalies.length === 0;
          __crFinishProof(decoded, __proofComplete, 'sqlite', null);
          if (__proofComplete) {
            __crReg.adapter.snapshotComplete = true;
            __crReg.adapter.persistedRef = decoded;
            __crReg.adapter.conflictStale = false;
            __crReg.adapter.lineage = 'load';
            __crReg.adapter.portIdentity = __crPortToken;
            __crReg.adapter.portSupportsNative = __crSupportsNativeQuery;
          } else {
            __crInvalidateSnapshotProof();
            __crReg.adapter.conflictStale = false;
          }
          return decoded;
        }
        __crProof.source = 'legacy-json';
        const migrated = await legacy.load();
        if (migrated.entries.length) {
          sqliteReady = await invoke('catalog_db_save', { catalog: encodeCatalog(migrated) }).then(() => true, () => false);
          __crReg.adapter.sqliteReady = sqliteReady;
          __crReg.adapter.inTauri = inTauri();
        }
        __crProof.decodedEntries = migrated.entries.length;
        __crProof.pathsStable = false;
        __crFinishProof(migrated, false, 'legacy-json', null);
        __crInvalidateSnapshotProof();
        return migrated;
      } catch (e) {
        if (__crProof.inProgress) {
          __crReg.adapter.sqliteReady = sqliteReady;
          __crFinishProof(null, false, __crProof.source, String(e));
        }
        throw e;
      }
    },
`;

const SQLITE_HELPERS = `
function __crInvalidateSnapshotProof(): void {
  __crReg.adapter.snapshotComplete = false;
  __crReg.adapter.persistedRef = null;
  __crReg.adapter.completeProof = null;
  __crReg.adapter.lineage = null;
  __crReg.adapter.portIdentity = null;
  __crReg.adapter.portSupportsNative = null;
}
`;

const SQLITE_QUERY = () => `    async query(query) {
      const __crNative = inTauri();
      __crReg.adapter.inTauri = __crNative;
      __crReg.adapter.sqliteReady = sqliteReady;
      __crReg.adapter.queryAdapter = __crNative ? 'sqlite' : 'json';
      __crReg.adapter.queryCount += 1;
      if (!__crNative) return legacy.query(query);
      const page = await invoke<CatalogPage>('catalog_db_query', { query });
      return { entries: decodeCatalog({ entries: page.entries }).entries, nextCursor: page.nextCursor };
    },
`;

const SQLITE_SAVE = () => `    async save(catalog: Catalog) {
      if (!inTauri()) {
        __crReg.adapter.inTauri = false;
        const result = await legacy.save(catalog);
        __crInvalidateSnapshotProof();
        __crReg.adapter.conflictStale = false;
        return result;
      }
      await invoke('catalog_db_save', { catalog: encodeCatalog(catalog) });
      sqliteReady = true;
      __crReg.adapter.inTauri = true;
      __crReg.adapter.sqliteReady = true;
      __crInvalidateSnapshotProof();
      __crReg.adapter.conflictStale = false;
    },
`;

const LIBRARY_HELPERS = `
let __crRefreshInFlight = 0;
let __crQueryInFlight = 0;
const __crPortSymbol = Symbol.for('clearroll.crBrowse.portIdentity');
function __crPortTokenOf(port: unknown): object | null {
  if (!port || (typeof port !== 'object' && typeof port !== 'function')) return null;
  const token = (port as unknown as Record<PropertyKey, unknown>)[__crPortSymbol];
  return token && typeof token === 'object' ? token as object : null;
}
function __crPortMatchesProof(): boolean {
  const ad = __crReg.adapter;
  if (ad.portIdentity === null) return false;
  const port = catalogPort();
  const token = __crPortTokenOf(port);
  if (token !== null && token === ad.portIdentity) return true;
  return typeof ad.portSupportsNative === 'function' &&
    port.supportsNativeQuery === (ad.portSupportsNative as () => boolean);
}
function __crProofBound(catalog: Catalog): boolean {
  const ad = __crReg.adapter;
  return ad.snapshotComplete === true && ad.conflictStale !== true &&
    ad.persistedRef === catalog && ad.sqliteReady === true && __crPortMatchesProof();
}
function __crInvalidateLibraryProof(): void {
  __crReg.adapter.conflictStale = true;
  __crInvalidateProofForPort();
}
function __crInvalidateProofForPort(): void {
  __crReg.adapter.snapshotComplete = false;
  __crReg.adapter.persistedRef = null;
  __crReg.adapter.completeProof = null;
  __crReg.adapter.portIdentity = null;
  __crReg.adapter.portSupportsNative = null;
  __crReg.adapter.lineage = null;
}
`;

const LIBRARY_REFRESH = `export async function refreshCatalogBrowse(): Promise<void> {
  const generation = ++browseGeneration;
  const __crArm = __crReadArm();
  __crReg.currentGen = generation;
  __crReg.currentArm = __crArm;
  __crRefreshInFlight += 1;
  const __crT0 = __crNow();
  try {
    const { catalog, filters, open, persistedCatalog, browseResult } = store();
    const port = catalogPort();
    let __crPortMismatch = false;
    if (__crReg.adapter.portIdentity !== null && !__crPortMatchesProof()) {
      __crPortMismatch = true;
      __crInvalidateProofForPort();
    }
    const { folder, ratingMin, collectionId, flag, label, editedOnly, lens, iso, filmStock } = filters;
    const hasFlag = flag !== 'all';
    const hasLabel = label !== 'all';
    const __crHasFilter = !!(folder || ratingMin || collectionId || hasFlag || hasLabel || editedOnly || lens || iso !== undefined || filmStock);
    let __crNativeOk = false;
    let __crSkip: string | null = null;
    if (!open) __crSkip = 'not-open';
    else if (catalog !== persistedCatalog) __crSkip = 'not-clean';
    else {
      __crNativeOk = !!port.supportsNativeQuery?.();
      if (!__crNativeOk) __crSkip = 'no-native';
      else if (filters.smartId) __crSkip = 'smart-filter';
      else if (filters.keyword) __crSkip = 'keyword-filter';
      else if (filters.search.trim()) __crSkip = 'search-filter';
      else if (!__crHasFilter) __crSkip = 'no-filter';
      else if (collectionId && !catalog.collections.some((collection) => collection.id === collectionId)) __crSkip = 'missing-collection';
    }
    const __crEligible = __crSkip === null;
    let __crShortcut = false;
    let __crShortcutBlocked: string | null = null;
    if (__crEligible && __crArm === 'B') {
      const __crAd = __crReg.adapter;
      if (__crAd.snapshotComplete === true && __crAd.conflictStale !== true &&
          __crAd.persistedRef === catalog && __crAd.sqliteReady === true && __crPortMatchesProof()) {
        __crShortcut = true;
        __crSkip = 'arm-b-snapshot';
      } else if (__crAd.conflictStale === true) {
        __crShortcutBlocked = 'conflict-stale';
      } else if (__crPortMismatch) {
        __crShortcutBlocked = 'active-port-changed';
      } else if (__crAd.snapshotComplete !== true || __crAd.sqliteReady !== true) {
        __crShortcutBlocked = 'no-complete-snapshot';
      } else if (__crAd.persistedRef !== catalog) {
        __crShortcutBlocked = 'snapshot-object-mismatch';
      } else if (!__crPortMatchesProof()) {
        __crShortcutBlocked = 'active-port-changed';
      } else {
        __crShortcutBlocked = 'not-persisted';
      }
    } else if (__crEligible) {
      __crShortcutBlocked = 'arm-a';
    }
    const __crStaleClear = !!(browseResult && (browseResult.catalog !== catalog || browseResult.filters !== filters || !open));
    __crPush({
      type: 'refresh',
      gen: generation,
      arm: __crArm,
      eligible: __crEligible,
      shortcut: __crShortcut,
      skip: __crSkip,
      shortcutBlocked: __crShortcutBlocked,
      cleared: __crStaleClear,
    });
    if (browseResult && (browseResult.catalog !== catalog || browseResult.filters !== filters || !open)) {
      set({ browseResult: null });
      __crPush({ type: 'dropped', gen: generation, arm: __crArm, reason: 'stale-result' });
    }
    if (!open || catalog !== persistedCatalog || !__crNativeOk) return;
    if (filters.smartId || filters.keyword || filters.search.trim()) return;
    if (!folder && !ratingMin && !collectionId && !hasFlag && !hasLabel && !editedOnly && !lens && iso === undefined && !filmStock) return;
    if (collectionId && !catalog.collections.some((collection) => collection.id === collectionId)) return;
    if (__crShortcut) {
      let __crClearedOld = false;
      if (store().browseResult !== null) {
        set({ browseResult: null });
        __crClearedOld = true;
        __crPush({ type: 'dropped', gen: generation, arm: __crArm, reason: 'arm-b-clear' });
      }
      __crPush({
        type: 'applied', gen: generation, arm: __crArm, mode: 'memory', pages: 0, paths: null,
        ms: __crNow() - __crT0, clearedOld: __crClearedOld,
      });
      return;
    }
    const query: CatalogQuery = { limit: 500,
      ...(folder ? { folder } : {}),
      ...(ratingMin ? { ratingMin } : {}),
      ...(hasFlag ? { flag } : {}),
      ...(hasLabel ? { label } : {}),
      ...(editedOnly ? { editedOnly: true } : {}),
      ...(collectionId ? { collectionId } : {}),
      ...(lens ? { lens } : {}),
      ...(iso !== undefined ? { iso } : {}),
      ...(filmStock ? { filmStock } : {}),
    };
    const current = () => {
      const live = store();
      return generation === browseGeneration && live.open && live.catalog === catalog &&
        live.persistedCatalog === catalog && live.filters === filters;
    };
    const paths = new Set<string>();
    const cursors = new Set<string>();
    let __crPageIndex = 0;
    try {
      let after: string | null = null;
      do {
        __crPageIndex += 1;
        const __crPageAfter = after;
        const __crPageStart = __crNow();
        __crQueryInFlight += 1;
        let page: Awaited<ReturnType<typeof port.query>>;
        try {
          page = await port.query(after === null ? query : { ...query, after });
        } finally {
          __crQueryInFlight -= 1;
        }
        __crPush({
          type: 'page', gen: generation, arm: __crArm, index: __crPageIndex, after: __crPageAfter,
          count: page.entries.length, nextCursor: page.nextCursor, ms: __crNow() - __crPageStart,
          adapter: __crReg.adapter.queryAdapter ?? 'unknown',
        });
        if (!current()) {
          __crPush({
            type: 'dropped', gen: generation, arm: __crArm, reason: 'stale-response',
            stage: 'after-page', pages: __crPageIndex, entries: paths.size, currentGen: browseGeneration,
          });
          return;
        }
        for (const entry of page.entries) paths.add(entry.path);
        after = page.nextCursor;
        if (after !== null) {
          if (cursors.has(after)) {
            __crPush({
              type: 'dropped', gen: generation, arm: __crArm, reason: 'cursor-loop',
              pages: __crPageIndex, after,
            });
            return;
          }
          cursors.add(after);
        }
      } while (after !== null);
      set({ browseResult: { catalog, filters, paths } });
      __crPush({
        type: 'applied', gen: generation, arm: __crArm, mode: 'native', pages: __crPageIndex,
        paths: paths.size, ms: __crNow() - __crT0,
      });
    } catch (e) {
      __crPush({
        type: 'dropped', gen: generation, arm: __crArm, reason: 'query-error',
        message: String(e), pages: __crPageIndex, entries: paths.size,
        adapter: __crReg.adapter.queryAdapter ?? 'unknown',
      });
    }
  } finally {
    __crRefreshInFlight -= 1;
    __crPush({
      type: 'settled', gen: generation, arm: __crArm,
      refresh: __crRefreshInFlight, query: __crQueryInFlight, ms: __crNow() - __crT0,
    });
  }
}
`;

const LIBRARY_VISIBLE = `export function visibleEntries(state = store()): CatalogEntry[] {
  const { catalog, filters, sort, browseResult } = state;
  const paths = browseResult?.catalog === catalog && browseResult.filters === filters ? browseResult.paths : null;
  if (visibleCache?.catalog === catalog && visibleCache.filters === filters && visibleCache.sort === sort &&
      visibleCache.paths === paths) return visibleCache.entries;
  const __crStart = __crNow();
  const __crMode = paths ? 'native' : 'memory';
  const __crCatalogTag = __crTag(catalog);
  const __crFiltersTag = __crTag(filters);
  // Use the exact same entry objects/insertion order as the in-memory view:
  // sort ties and optimistic metadata must not depend on SQLite path order.
  const candidates = paths ? catalog.entries.filter((entry) => paths.has(entry.path))
    : filterEntries(sourceEntries(catalog, filters), filters);
  const entries = sortEntries(candidates, sort);
  visibleCache = { catalog, filters, sort, paths, entries };
  const __crEvent = __crPush({
    type: 'recompute', gen: browseGeneration, arm: __crReadArm(), mode: __crMode,
    catalogTag: __crCatalogTag, filtersTag: __crFiltersTag, sortKey: sort.key,
    descending: sort.descending, candidates: candidates.length, result: entries.length,
    ms: __crNow() - __crStart,
  });
  __crReg.recomputes.push(__crEvent);
  if (__crReg.recomputes.length > 512) __crReg.recomputes.splice(0, __crReg.recomputes.length - 512);
  return entries;
}
`;

const LIBRARY_API = `const __crPeekVisible = (): CatalogEntry[] => {
  const state = store();
  const paths = state.browseResult?.catalog === state.catalog && state.browseResult.filters === state.filters
    ? state.browseResult.paths : null;
  if (visibleCache?.catalog === state.catalog && visibleCache.filters === state.filters &&
      visibleCache.sort === state.sort && visibleCache.paths === paths) return visibleCache.entries;
  const candidates = paths ? state.catalog.entries.filter((entry) => paths.has(entry.path))
    : filterEntries(sourceEntries(state.catalog, state.filters), state.filters);
  return sortEntries(candidates, state.sort);
};
const __crCloneProof = (proof: __CrProof | null): Record<string, unknown> | null => {
  if (!proof) return null;
  return { ...proof, pageLog: proof.pageLog.map((item) => ({ ...item })) };
};
const __crBuildLoadProof = (): Record<string, unknown> => {
  const state = store();
  const ad = __crReg.adapter;
  const currentTag = __crTag(state.catalog);
  const base = ad.completeProof;
  const latest = ad.latestLoad;
  const bound = __crProofBound(state.catalog);
  const stats = __crCloneProof((bound && base ? base : latest) ?? base);
  return {
    ...(stats ?? {
      source: 'none', complete: false, inProgress: false, inTauri: ad.inTauri, sqliteReady: ad.sqliteReady,
      pages: 0, rawRows: 0, decodedEntries: 0, droppedRows: 0, nextRowTerminated: false,
      rawUniquePaths: 0, duplicateRows: 0, invalidRows: 0, revisionStable: false, revisionValid: false,
      cursorValid: true, pageLengthsValid: true, pathsStable: false, anomalies: [],
      agentRevision: null, updatedAt: null, durationMs: 0, t: __crNow(),
      error: null, pageLog: [], catalogTag: null,
    }),
    complete: bound,
    bound,
    persisted: bound && state.catalog === state.persistedCatalog,
    persistedRefMatch: ad.persistedRef === state.catalog,
    portBound: __crPortMatchesProof(),
    lineage: bound ? ad.lineage : null,
    conflictStale: ad.conflictStale,
    snapshotComplete: ad.snapshotComplete,
    sqliteReady: ad.sqliteReady,
    inTauri: ad.inTauri,
    currentCatalogTag: currentTag,
    loadCatalogTag: base?.catalogTag ?? null,
    error: ad.conflictStale ? 'Agent changed the library' : ((latest?.error ?? base?.error ?? null)),
    lastLoad: __crCloneProof(latest),
  };
};
const __crBuildState = (): Record<string, unknown> => {
  const state = store();
  const ad = __crReg.adapter;
  const port = catalogPort();
  const bound = __crProofBound(state.catalog);
  return {
    t: __crNow(),
    arm: __crReadArm(),
    generation: browseGeneration,
    ready: state.ready,
    open: state.open,
    busy: state.busy,
    catalogTag: __crTag(state.catalog),
    persistedTag: state.persistedCatalog ? __crTag(state.persistedCatalog) : null,
    catalogIsPersisted: state.catalog === state.persistedCatalog,
    filtersTag: __crTag(state.filters),
    filters: { ...state.filters },
    sort: { ...state.sort },
    selection: [...state.selection],
    anchor: state.anchor,
    catalogEntries: state.catalog.entries.length,
    agentRevision: state.catalog.agentRevision ?? 0,
    updatedAt: state.catalog.updatedAt,
    browseResult: state.browseResult ? {
      catalogBound: state.browseResult.catalog === state.catalog,
      filtersBound: state.browseResult.filters === state.filters,
      size: state.browseResult.paths.size,
    } : null,
    snapshotComplete: bound,
    snapshotBound: ad.persistedRef === state.catalog,
    persistedRefMatch: ad.persistedRef === state.catalog,
    portBound: __crPortMatchesProof(),
    conflictStale: ad.conflictStale,
    lineage: bound ? ad.lineage : null,
    sqliteReady: ad.sqliteReady,
    inTauri: ad.inTauri,
    supportsNative: !!port.supportsNativeQuery?.(),
    visibleCount: __crPeekVisible().length,
    inFlight: { refresh: __crRefreshInFlight, query: __crQueryInFlight },
  };
};
const __crApi = {
  version: 'cr65f-browse-r2',
  arm: 'A' as string,
  get loadProof() { return __crBuildLoadProof(); },
  get state() { return __crBuildState(); },
  get visible() { return __crPeekVisible().map((entry) => entry.path); },
  get inFlight() { return { refresh: __crRefreshInFlight, query: __crQueryInFlight }; },
  get events() { return __crReg.events.slice(); },
  get recomputes() { return __crReg.recomputes.slice(); },
  get reactCommits() { return __crReg.commits.slice(); },
  clear() {
    __crReg.events.length = 0;
    __crReg.commits.length = 0;
    __crReg.recomputes.length = 0;
  },
};
(globalThis as unknown as { __crBrowse?: typeof __crApi }).__crBrowse = __crApi;
if (typeof window !== 'undefined') {
  (window as unknown as { __crBrowse?: typeof __crApi }).__crBrowse = __crApi;
}
`;

const LIBRARYVIEW_COMMIT = `function __crRecordReactCommit(entries: readonly CatalogEntry[]): void {
  if (__crReg.lastCommitEntries === entries) return;
  __crReg.lastCommitEntries = entries;
  // gen is the latest browse generation observed in the registry when React
  // commits this entries reference. A native apply sets currentGen before its
  // commit; the immediate B memory render happens before the following refresh
  // effect, so its gen is the preceding generation (0 before any refresh).
  const event = __crPush({
    type: 'react-commit',
    gen: __crReg.currentGen,
    arm: __crReadArm(),
    entries: entries.length,
    first: entries[0]?.path ?? null,
    last: entries.length > 0 ? entries[entries.length - 1]?.path ?? null : null,
  });
  __crReg.commits.push(event);
  if (__crReg.commits.length > 512) __crReg.commits.splice(0, __crReg.commits.length - 512);
}
`;

function sha256(text) {
  return createHash('sha256').update(text, 'utf8').digest('hex');
}

function replaceRange(text, relative, startAnchor, endAnchor, replacement) {
  const start = text.indexOf(startAnchor);
  if (start < 0) throw new Error(`CR browse overlay anchor missing in ${relative}: ${JSON.stringify(startAnchor.slice(0, 60))}`);
  if (text.indexOf(startAnchor, start + startAnchor.length) >= 0) {
    throw new Error(`CR browse overlay anchor ambiguous in ${relative}: ${JSON.stringify(startAnchor.slice(0, 60))}`);
  }
  const end = text.indexOf(endAnchor, start + startAnchor.length);
  if (end < 0) throw new Error(`CR browse overlay end anchor missing in ${relative}: ${JSON.stringify(endAnchor.slice(0, 60))}`);
  if (text.indexOf(endAnchor, end + endAnchor.length) >= 0) {
    throw new Error(`CR browse overlay end anchor ambiguous in ${relative}: ${JSON.stringify(endAnchor.slice(0, 60))}`);
  }
  return text.slice(0, start) + replacement + text.slice(end);
}

function replaceOnce(text, relative, anchor, replacement) {
  const at = text.indexOf(anchor);
  if (at < 0) throw new Error(`CR browse overlay anchor missing in ${relative}: ${JSON.stringify(anchor.slice(0, 60))}`);
  if (text.indexOf(anchor, at + anchor.length) >= 0) {
    throw new Error(`CR browse overlay anchor ambiguous in ${relative}: ${JSON.stringify(anchor.slice(0, 60))}`);
  }
  return text.slice(0, at) + replacement + text.slice(at + anchor.length);
}

function transformSqlite(text) {
  let out = replaceOnce(
    text,
    'src/adapters/catalog/sqliteCatalog.ts',
    "import { createPlatformCatalogPort, type CatalogPage, type CatalogPort } from '../../ports/catalog';\n",
    "import { createPlatformCatalogPort, type CatalogPage, type CatalogPort } from '../../ports/catalog';\n"
      + REGISTRY + SQLITE_HELPERS,
  );
  out = replaceOnce(
    out,
    'src/adapters/catalog/sqliteCatalog.ts',
    '  let sqliteReady = false;\n  return {\n',
    '  let sqliteReady = false;\n  const __crPortToken = {};\n'
      + '  const __crSupportsNativeQuery = () => inTauri() && sqliteReady;\n'
      + '  const __crPort: CatalogPort = {\n',
  );
  out = replaceOnce(
    out,
    'src/adapters/catalog/sqliteCatalog.ts',
    '    supportsNativeQuery: () => inTauri() && sqliteReady,\n',
    '    supportsNativeQuery: __crSupportsNativeQuery,\n',
  );
  out = replaceOnce(
    out,
    'src/adapters/catalog/sqliteCatalog.ts',
    '    thumbSave: legacy.thumbSave,\n'
      + '    thumbRead: legacy.thumbRead,\n'
      + '    thumbRemove: legacy.thumbRemove,\n'
      + '  };\n'
      + '}\n',
    '    thumbSave: legacy.thumbSave,\n'
      + '    thumbRead: legacy.thumbRead,\n'
      + '    thumbRemove: legacy.thumbRemove,\n'
      + '  };\n'
      + "  Object.defineProperty(__crPort, Symbol.for('clearroll.crBrowse.portIdentity'), {\n"
      + '    value: __crPortToken,\n'
      + '    enumerable: false,\n'
      + '  });\n'
      + '  return __crPort;\n'
      + '}\n',
  );
  out = replaceRange(
    out,
    'src/adapters/catalog/sqliteCatalog.ts',
    '    async query(query) {\n',
    '    async load() {\n',
    SQLITE_QUERY(),
  );
  out = replaceRange(
    out,
    'src/adapters/catalog/sqliteCatalog.ts',
    '    async load() {\n',
    '    async save(catalog: Catalog) {\n',
    SQLITE_LOAD(),
  );
  out = replaceRange(
    out,
    'src/adapters/catalog/sqliteCatalog.ts',
    '    async save(catalog: Catalog) {\n',
    '    async upsertEntries(entries, updatedAt, agentRevision) {\n',
    SQLITE_SAVE(),
  );
  out = replaceOnce(
    out,
    'src/adapters/catalog/sqliteCatalog.ts',
    "      await invoke('catalog_db_upsert_entries', { entries, updatedAt: Math.trunc(updatedAt), ...(agentRevision && { agentRevision }) });\n",
    "      await invoke('catalog_db_upsert_entries', { entries, updatedAt: Math.trunc(updatedAt), ...(agentRevision && { agentRevision }) });\n"
      + '      __crInvalidateSnapshotProof();\n',
  );
  out = replaceOnce(
    out,
    'src/adapters/catalog/sqliteCatalog.ts',
    "      await invoke('catalog_db_delete_entries', { paths, updatedAt: Math.trunc(updatedAt), ...(agentRevision && { agentRevision }) });\n",
    "      await invoke('catalog_db_delete_entries', { paths, updatedAt: Math.trunc(updatedAt), ...(agentRevision && { agentRevision }) });\n"
      + '      __crInvalidateSnapshotProof();\n',
  );
  return out;
}

function transformLibrary(text) {
  let out = replaceOnce(
    text,
    'src/state/library.ts',
    "import { t } from '../i18n';\n",
    "import { t } from '../i18n';\n" + REGISTRY + LIBRARY_HELPERS,
  );
  out = replaceOnce(
    out,
    'src/state/library.ts',
    '  const message = String(error);\n  const { persistedCatalog } = store();\n',
    '  const message = String(error);\n'
      + "  if (message.includes('Agent changed the library')) __crInvalidateLibraryProof();\n"
      + '  const { persistedCatalog } = store();\n',
  );
  out = replaceRange(
    out,
    'src/state/library.ts',
    'export async function refreshCatalogBrowse(): Promise<void> {\n',
    '\nlet visibleCache: {',
    LIBRARY_REFRESH,
  );
  out = replaceRange(
    out,
    'src/state/library.ts',
    'export function visibleEntries(state = store()): CatalogEntry[] {\n',
    '\n/** Show the whole catalog (clears folder, collection and smart-collection scopes). */\n',
    LIBRARY_VISIBLE,
  );
  out = replaceOnce(
    out,
    'src/state/library.ts',
    'registerLibraryActions({\n',
    LIBRARY_API + 'registerLibraryActions({\n',
  );
  return out;
}

export function transform(relativeFromDesktop, source) {
  if (typeof relativeFromDesktop !== 'string' || typeof source !== 'string') {
    throw new TypeError('transform(relativeFromDesktop, source) expects two strings');
  }
  const expectedHash = BASE_LF_SHA256[relativeFromDesktop];
  if (!expectedHash) return source;
  const normalized = source.replace(/\r\n/g, '\n');
  const actualHash = sha256(normalized);
  if (actualHash !== expectedHash) {
    throw new Error(
      `CR browse overlay anchor drift: ${relativeFromDesktop} LF sha256 ${actualHash} != ${expectedHash}`,
    );
  }
  const hadCrlf = source.includes('\r\n');
  let out;
  if (relativeFromDesktop === 'src/adapters/catalog/sqliteCatalog.ts') out = transformSqlite(normalized);
  else if (relativeFromDesktop === 'src/state/library.ts') out = transformLibrary(normalized);
  else if (relativeFromDesktop === 'src/windows/LibraryView.tsx') out = transformLibraryView(normalized);
  else out = normalized;
  return hadCrlf ? out.replace(/\n/g, '\r\n') : out;
}

function transformLibraryView(text) {
  let out = replaceOnce(
    text,
    'src/windows/LibraryView.tsx',
    '\nconst RATING_OPTIONS: Rating[] = [0, 1, 2, 3, 4, 5];\n',
    REGISTRY + LIBRARYVIEW_COMMIT + '\nconst RATING_OPTIONS: Rating[] = [0, 1, 2, 3, 4, 5];\n',
  );
  out = replaceOnce(
    out,
    'src/windows/LibraryView.tsx',
    '  const gridRef = useRef<HTMLDivElement>(null);\n',
    `  const gridRef = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    __crRecordReactCommit(entries);
  }, [entries]);
`,
  );
  return out;
}
