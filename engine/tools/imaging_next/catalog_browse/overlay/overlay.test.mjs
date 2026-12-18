import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { transform } from './index.mjs';
import {
  MockCatalogDb,
  createBrowseRuntime,
  createLibraryViewRenderer,
  loadRealCatalog,
  repoRoot,
  transpileTransformed,
} from './harness.mjs';

const clone = (value) => JSON.parse(JSON.stringify(value));
const flush = async (count = 10) => {
  for (let i = 0; i < count; i += 1) await Promise.resolve();
};

let realModCache = null;
async function realMod() {
  if (!realModCache) realModCache = await loadRealCatalog();
  return realModCache;
}

function entry(path, overrides = {}) {
  const name = path.split('/').pop();
  const folder = path.slice(0, path.length - name.length - 1);
  return {
    path,
    name,
    folder,
    size: 10,
    mtimeMs: 1000,
    importedAt: 1000,
    rating: 0,
    flag: 'none',
    keywords: [],
    edited: false,
    thumb: false,
    label: 'none',
    title: '',
    caption: '',
    ...overrides,
  };
}

function catalogOf(entries, extra = {}) {
  return {
    version: 1,
    folders: [...new Set(entries.map((item) => item.folder))].map((path, index) => ({ path, addedAt: index + 1 })),
    entries,
    collections: [],
    smartCollections: [],
    lastView: 'library',
    lastSelection: null,
    updatedAt: 5000,
    ...extra,
  };
}

async function bootRuntime(doc, opts = {}) {
  const runtime = await createBrowseRuntime({ initialDoc: doc });
  await runtime.boot(opts);
  return runtime;
}

function assertEventsShape(events) {
  let previousSeq = -Infinity;
  for (const event of events) {
    assert.equal(typeof event.seq, 'number');
    assert.ok(event.seq > previousSeq, 'event seq must increase');
    previousSeq = event.seq;
    assert.equal(typeof event.t, 'number');
    assert.ok(Number.isFinite(event.t));
    assert.equal(typeof event.type, 'string');
    assert.equal(typeof event.gen, 'number');
    assert.ok(event.arm === 'A' || event.arm === 'B');
  }
}

function eventsFor(runtime, gen) {
  return runtime.api().events.filter((event) => event.gen === gen);
}

function refreshGen(runtime) {
  const rows = runtime.api().events.filter((event) => event.type === 'refresh');
  assert.ok(rows.length > 0, 'refresh event missing');
  return rows[rows.length - 1].gen;
}

function settledEvent(runtime, gen) {
  const rows = eventsFor(runtime, gen).filter((event) => event.type === 'settled');
  assert.equal(rows.length, 1, `expected one settled event for gen ${gen}`);
  return rows[0];
}

test('transform: anchored pure text transform, non-target identity, drift throws', async () => {
  const targets = [
    'src/adapters/catalog/sqliteCatalog.ts',
    'src/state/library.ts',
    'src/windows/LibraryView.tsx',
  ];
  for (const relative of targets) {
    const source = readFileSync(resolve(repoRoot, 'desktop', relative), 'utf8');
    const first = transform(relative, source);
    const second = transform(relative, source);
    assert.equal(first, second, 'transform must be deterministic/pure');
    assert.notEqual(first, source, 'target must be instrumented');
    const compile = transpileTransformed(relative);
    assert.equal(typeof compile, 'string');
    assert.throws(
      () => transform(relative, `${source}\n`),
      /anchor drift/,
      `modified source must throw for ${relative}`,
    );
    assert.throws(
      () => transform(relative, first),
      /anchor drift/,
      `already transformed source must throw for ${relative}`,
    );
  }
  const untouched = 'export const value = 1;\n';
  assert.equal(transform('src/shared/catalog.ts', untouched), untouched);
  assert.equal(transform('src/main.tsx', untouched), untouched);

  const sqliteSource = readFileSync(resolve(repoRoot, 'desktop/src/adapters/catalog/sqliteCatalog.ts'), 'utf8');
  const sqliteOut = transform('src/adapters/catalog/sqliteCatalog.ts', sqliteSource);
  assert.match(sqliteOut, /catalog_db_load/);
  assert.match(sqliteOut, /nextRowTerminated/);
  assert.match(sqliteOut, /snapshotComplete/);

  const librarySource = readFileSync(resolve(repoRoot, 'desktop/src/state/library.ts'), 'utf8');
  const libraryOut = transform('src/state/library.ts', librarySource);
  for (const marker of [
    'get loadProof()',
    "type: 'refresh'",
    "type: 'page'",
    "type: 'applied'",
    "type: 'dropped'",
    "type: 'recompute'",
    "type: 'settled'",
    'eligible: __crEligible',
    'shortcut: __crShortcut',
    '__crBrowse = __crApi',
  ]) {
    assert.ok(libraryOut.includes(marker), `library transform missing ${marker}`);
  }
  assert.equal(libraryOut.includes('__crMarkFullSave'), false);
  assert.equal(libraryOut.includes('__crMarkPersistedRef'), false);
  assert.equal(libraryOut.includes('sqlite-save'), false);
  assert.equal(libraryOut.includes("'evolved'"), false);
  assert.equal(sqliteOut.includes('sqlite-save'), false);
  assert.ok(sqliteOut.includes('__crInvalidateSnapshotProof();'));

  const viewSource = readFileSync(resolve(repoRoot, 'desktop/src/windows/LibraryView.tsx'), 'utf8');
  const viewOut = transform('src/windows/LibraryView.tsx', viewSource);
  assert.match(viewOut, /useLayoutEffect\(\(\) => \{\n    __crRecordReactCommit\(entries\);\n  \}, \[entries\]\);/);
  assert.match(viewOut, /entries: entries\.length/);
  assert.match(viewOut, /first: entries\[0\]\?\.path \?\? null/);
  assert.match(viewOut, /if \(__crReg\.lastCommitEntries === entries\) return;/);
  assert.match(sqliteOut, /clearroll\.crBrowse\.portIdentity/);
  assert.match(libraryOut, /__crInvalidateLibraryProof/);
  assert.match(libraryOut, /active-port-changed/);

  // EOL style is preserved (library.ts is CRLF, sqliteCatalog.ts is LF).
  const sqliteCrlf = transform('src/adapters/catalog/sqliteCatalog.ts', sqliteSource.replace(/\n/g, '\r\n'));
  assert.ok(sqliteCrlf.includes('\r\n'));
  assert.ok(!/[^\r]\n/.test(sqliteCrlf));
  const libraryLf = transform('src/state/library.ts', librarySource.replace(/\r\n/g, '\n'));
  assert.ok(!libraryLf.includes('\r'));
});

test('snapshot load proof: multi-page termination, row counts and stable revision', async () => {
  const entries = Array.from({ length: 1205 }, (_, index) => entry(
    `/proof/p${String(index).padStart(4, '0')}.ARW`,
    { flag: index % 7 === 0 ? 'pick' : 'none' },
  ));
  const runtime = await bootRuntime(catalogOf(entries));
  const proof = runtime.api().loadProof;
  assert.equal(proof.source, 'sqlite');
  assert.equal(proof.complete, true);
  assert.equal(proof.bound, true);
  assert.equal(proof.persisted, true);
  assert.equal(proof.lineage, 'load');
  assert.equal(proof.pages, 2);
  assert.equal(proof.pageLog.length, 2);
  assert.equal(proof.nextRowTerminated, true);
  assert.equal(proof.revisionStable, true);
  assert.equal(proof.revisionValid, true);
  assert.equal(proof.cursorValid, true);
  assert.equal(proof.pageLengthsValid, true);
  assert.equal(proof.pathsStable, true);
  assert.equal(proof.rawRows, 1205);
  assert.equal(proof.decodedEntries, 1205);
  assert.equal(proof.rawUniquePaths, 1205);
  assert.equal(proof.duplicateRows, 0);
  assert.equal(proof.invalidRows, 0);
  assert.equal(proof.droppedRows, 0);
  assert.deepEqual(proof.anomalies, []);
  assert.equal(proof.agentRevision, 0);
  assert.equal(proof.lastLoad.complete, true);
  assert.equal(proof.lastLoad.pages, 2);
  assert.equal(typeof proof.durationMs, 'number');
  assert.ok(proof.durationMs >= 0);
  const state = runtime.api().state;
  assert.equal(state.snapshotComplete, true);
  assert.equal(state.snapshotBound, true);
  assert.equal(state.catalogEntries, 1205);
  assert.equal(state.supportsNative, true);
  assert.deepEqual(state.inFlight, { refresh: 0, query: 0 });
});

test('snapshot proof anomalies preserve original load and A behavior but disable B (mutations)', async () => {
  const cleanEntries = (count = 1005, flag = 'pick') => Array.from({ length: count }, (_, index) => entry(
    `/mut/p${String(index).padStart(4, '0')}.ARW`,
    { flag },
  ));
  const bootMutated = async (doc, setup, opts = { filters: { flag: 'pick' } }) => {
    const runtime = await createBrowseRuntime({ initialDoc: doc });
    if (setup) setup(runtime.db, runtime);
    await runtime.boot(opts);
    return runtime;
  };
  const assertAnomalyDisablesB = async (runtime, anomaly, expectedVisible) => {
    const proof = runtime.api().loadProof;
    assert.equal(proof.source, 'sqlite');
    assert.equal(proof.complete, false, `proof must be incomplete for ${anomaly}`);
    assert.equal(proof.bound, false);
    assert.equal(proof.persisted, false);
    assert.equal(proof.lineage, null);
    assert.ok(proof.anomalies.includes(anomaly), `missing anomaly ${anomaly}: ${proof.anomalies}`);
    assert.equal(runtime.api().state.snapshotComplete, false);
    assert.equal(runtime.api().state.sqliteReady, true, 'original load still succeeds (sqliteReady=true)');
    assert.equal(runtime.api().state.supportsNative, true);
    runtime.setArm('A');
    runtime.db.resetQueryCounter();
    await runtime.refresh();
    assert.ok(runtime.db.queryCallCount > 0, 'A still queries natively');
    const pathsA = runtime.visible();
    if (expectedVisible !== undefined) assert.equal(pathsA.length, expectedVisible);
    const genA = refreshGen(runtime);
    assert.equal(eventsFor(runtime, genA).find((event) => event.type === 'refresh').eligible, true);
    assert.equal(eventsFor(runtime, genA).find((event) => event.type === 'applied').mode, 'native');
    runtime.setArm('B');
    runtime.db.resetQueryCounter();
    await runtime.refresh();
    assert.ok(runtime.db.queryCallCount > 0, `B must fall back to native query for ${anomaly}`);
    const genB = refreshGen(runtime);
    const refreshB = eventsFor(runtime, genB).find((event) => event.type === 'refresh');
    assert.equal(refreshB.eligible, true);
    assert.equal(refreshB.shortcut, false);
    assert.equal(refreshB.shortcutBlocked, 'no-complete-snapshot');
    assert.equal(eventsFor(runtime, genB).find((event) => event.type === 'applied').mode, 'native');
    assert.deepEqual(runtime.visible(), pathsA);
    return pathsA;
  };

  // 1. Non-final page not full (999 entries with nextRow still non-null).
  {
    const runtime = await bootMutated(catalogOf(cleanEntries()), (db) => {
      db.hooks.mutateLoadPage = (page, pageNumber) => (
        pageNumber === 1 ? { ...page, entries: page.entries.slice(0, 999) } : page
      );
    });
    assert.equal(runtime.api().loadProof.pageLengthsValid, false);
    assert.equal(runtime.api().loadProof.pages, 2);
    assert.equal(runtime.api().loadProof.rawRows, 1004);
    assert.equal(runtime.api().loadProof.decodedEntries, 1004);
    const paths = await assertAnomalyDisablesB(runtime, 'non-final-page-not-full', 1004);
    assert.equal(runtime.api().state.catalogEntries, 1004);
    assert.equal(paths.length, 1004);
  }
  // 2. Oversized page with a phantom entry absent from SQLite: A must stay DB-truth.
  {
    const runtime = await bootMutated(catalogOf(cleanEntries()), (db) => {
      db.hooks.mutateLoadPage = (page, pageNumber) => (
        pageNumber === 1
          ? { ...page, entries: [...page.entries, entry('/phantom/extra.ARW', { flag: 'pick' })] }
          : page
      );
    });
    assert.equal(runtime.api().loadProof.pageLengthsValid, false);
    assert.equal(runtime.api().loadProof.rawRows, 1006);
    assert.equal(runtime.api().loadProof.decodedEntries, 1006);
    assert.equal(runtime.api().state.catalogEntries, 1006);
    const paths = await assertAnomalyDisablesB(runtime, 'page-length-exceeds-limit', 1005);
    assert.equal(paths.includes('/phantom/extra.ARW'), false);
    assert.equal(runtime.visible().length, 1005);
  }
  // 3. Final page nextRow is undefined rather than an explicit null.
  {
    const runtime = await bootMutated(catalogOf(cleanEntries()), (db) => {
      db.hooks.mutateLoadPage = (page, pageNumber) => {
        if (pageNumber !== 2) return page;
        const copy = { ...page };
        delete copy.nextRow;
        return copy;
      };
    });
    assert.equal(runtime.api().loadProof.nextRowTerminated, false);
    assert.equal(runtime.api().loadProof.rawRows, 1005);
    await assertAnomalyDisablesB(runtime, 'final-next-row-not-null', 1005);
  }
  // 4. Empty final page after a non-null cursor.
  {
    const runtime = await bootMutated(catalogOf(cleanEntries()), (db) => {
      db.hooks.mutateLoadPage = (page, pageNumber) => (
        pageNumber === 2 ? { ...page, entries: [], nextRow: null } : page
      );
    });
    assert.equal(runtime.api().loadProof.pageLengthsValid, false);
    assert.equal(runtime.api().loadProof.rawRows, 1000);
    await assertAnomalyDisablesB(runtime, 'empty-final-page-after-cursor', 1000);
  }
  // 5. Revision missing on every page (original equality check still passes).
  {
    const runtime = await bootMutated(catalogOf(cleanEntries()), (db) => {
      db.hooks.mutateLoadPage = (page) => ({ ...page, agentRevision: undefined });
    });
    const proof = runtime.api().loadProof;
    assert.equal(proof.revisionValid, false);
    assert.equal(proof.revisionStable, false);
    assert.equal(proof.agentRevision, null);
    await assertAnomalyDisablesB(runtime, 'invalid-agent-revision', 1005);
  }
  // 5b. Revision missing only on page 2; original comparison (undefined !== 0) throws.
  {
    const runtime = await createBrowseRuntime({ initialDoc: catalogOf(cleanEntries()) });
    runtime.db.hooks.mutateLoadPage = (page, pageNumber) => (
      pageNumber === 2 ? { ...page, agentRevision: undefined } : page
    );
    await assert.rejects(() => runtime.boot(), /Agent changed catalogue during loading/);
    assert.equal(runtime.port.supportsNativeQuery(), false);
    assert.equal(runtime.api().loadProof.complete, false);
    assert.equal(runtime.api().loadProof.revisionStable, false);
  }
  // 6. Duplicate case-insensitive raw paths collapse in decodeCatalog: proof off,
  //    A query still works; a later clean complete reload re-enables B.
  {
    const doc = catalogOf([
      entry('/dup/A.ARW', { flag: 'pick' }),
      entry('/dup/a.ARW', { flag: 'pick' }),
      entry('/dup/b.ARW', { flag: 'pick' }),
    ]);
    const runtime = await bootMutated(doc, null);
    const proof = runtime.api().loadProof;
    assert.equal(proof.rawRows, 3);
    assert.equal(proof.decodedEntries, 2);
    assert.equal(proof.droppedRows, 1);
    assert.equal(proof.duplicateRows, 1);
    assert.equal(proof.rawUniquePaths, 2);
    assert.equal(proof.pathsStable, true);
    const paths = await assertAnomalyDisablesB(runtime, 'duplicate-raw-paths', 2);
    assert.deepEqual([...paths].sort(), ['/dup/A.ARW', '/dup/b.ARW']);
    assert.ok(proof.anomalies.includes('raw-decoded-count-mismatch'));
    assert.ok(proof.anomalies.includes('rows-dropped-by-decode'));
    assert.equal(runtime.api().state.catalogEntries, 2);
    runtime.db.externalAgentWrite((current) => ({
      ...current,
      entries: current.entries.filter((item) => item.path !== '/dup/a.ARW'),
    }));
    await runtime.refreshAgentProjects();
    assert.equal(runtime.api().loadProof.complete, true);
    assert.equal(runtime.api().loadProof.rawRows, 2);
    runtime.setArm('B');
    runtime.db.resetQueryCounter();
    await runtime.refresh();
    assert.equal(runtime.db.queryCallCount, 0);
    assert.equal(eventsFor(runtime, refreshGen(runtime)).find((event) => event.type === 'refresh').shortcut, true);
    assert.deepEqual([...runtime.visible()].sort(), ['/dup/A.ARW', '/dup/b.ARW']);
  }
  // 7. Invalid cursor keeps the original throw; proof disabled.
  {
    const runtime = await createBrowseRuntime({ initialDoc: catalogOf(cleanEntries()) });
    runtime.db.hooks.mutateLoadPage = (page, pageNumber) => (
      pageNumber === 1 ? { ...page, nextRow: 0 } : page
    );
    await assert.rejects(() => runtime.boot(), /Invalid catalogue snapshot cursor/);
    assert.equal(runtime.port.supportsNativeQuery(), false);
    assert.equal(runtime.api().loadProof.complete, false);
    assert.equal(runtime.api().loadProof.cursorValid, false);
    assert.ok(runtime.api().loadProof.anomalies.includes('invalid-cursor'));
  }
});

test('A -> B -> A: native 500 pagination, real B skip with stale clear, full parity', async () => {
  const entries = [];
  for (let i = 0; i < 503; i += 1) {
    entries.push(entry(`/aba/p${String(i).padStart(4, '0')}.ARW`, {
      flag: 'pick',
      mtimeMs: 5000 + (i % 9),
      importedAt: 1000 + i,
    }));
  }
  for (let i = 0; i < 3; i += 1) entries.push(entry(`/aba/n${i}.ARW`, { mtimeMs: 7000 + i }));
  const runtime = await bootRuntime(catalogOf(entries), { filters: { flag: 'pick' } });
  assert.equal(runtime.api().arm, 'A');
  assert.equal(runtime.api().state.arm, 'A');

  runtime.setArm('A');
  const qa1 = await runtime.refresh();
  const pathsA1 = runtime.visible();
  assert.deepEqual(pathsA1, runtime.api().visible);
  assert.equal(pathsA1.length, 503);
  assert.equal(qa1, 2);
  const genA1 = refreshGen(runtime);
  const a1Events = eventsFor(runtime, genA1);
  const a1Refresh = a1Events.find((event) => event.type === 'refresh');
  assert.deepEqual(
    { eligible: a1Refresh.eligible, shortcut: a1Refresh.shortcut, skip: a1Refresh.skip },
    { eligible: true, shortcut: false, skip: null },
  );
  const a1Pages = a1Events.filter((event) => event.type === 'page');
  assert.equal(a1Pages.length, 2);
  assert.equal(a1Pages[0].index, 1);
  assert.equal(a1Pages[0].after, null);
  assert.equal(a1Pages[0].count, 500);
  assert.equal(a1Pages[0].adapter, 'sqlite');
  assert.notEqual(a1Pages[0].nextCursor, null);
  assert.equal(a1Pages[1].index, 2);
  assert.equal(a1Pages[1].after, a1Pages[0].nextCursor);
  assert.equal(a1Pages[1].count, 3);
  assert.equal(a1Pages[1].nextCursor, null);
  const a1Applied = a1Events.find((event) => event.type === 'applied');
  assert.equal(a1Applied.mode, 'native');
  assert.equal(a1Applied.pages, 2);
  assert.equal(a1Applied.paths, 503);
  assert.equal(settledEvent(runtime, genA1).refresh, 0);
  assert.equal(settledEvent(runtime, genA1).query, 0);
  assert.notEqual(runtime.api().state.browseResult, null);

  runtime.setArm('B');
  const qb = await runtime.refresh();
  const pathsB = runtime.visible();
  assert.equal(qb, 0);
  assert.deepEqual(pathsB, pathsA1);
  assert.equal(runtime.api().state.browseResult, null);
  const genB = refreshGen(runtime);
  const bEvents = eventsFor(runtime, genB);
  const bRefresh = bEvents.find((event) => event.type === 'refresh');
  assert.deepEqual(
    { eligibility: bRefresh.eligible, shortcut: bRefresh.shortcut, skip: bRefresh.skip },
    { eligibility: true, shortcut: true, skip: 'arm-b-snapshot' },
  );
  assert.equal(bEvents.filter((event) => event.type === 'page').length, 0);
  assert.equal(bEvents.find((event) => event.type === 'applied').mode, 'memory');
  assert.equal(bEvents.find((event) => event.type === 'dropped' && event.reason === 'arm-b-clear').reason, 'arm-b-clear');
  const bSettled = settledEvent(runtime, genB);
  assert.equal(bSettled.refresh, 0);
  assert.equal(bSettled.query, 0);
  assert.equal(runtime.api().inFlight.refresh, 0);
  assert.equal(runtime.api().inFlight.query, 0);

  runtime.setArm('A');
  const qa2 = await runtime.refresh();
  const pathsA2 = runtime.visible();
  assert.equal(qa2, 2);
  assert.deepEqual(pathsA2, pathsA1);
  const genA2 = refreshGen(runtime);
  assert.equal(eventsFor(runtime, genA2).filter((event) => event.type === 'page').length, 2);
  assert.equal(eventsFor(runtime, genA2).find((event) => event.type === 'applied').mode, 'native');
  assert.notEqual(runtime.api().state.browseResult, null);
  assert.equal(settledEvent(runtime, genA2).refresh, 0);
  assert.equal(settledEvent(runtime, genA2).query, 0);
  assertEventsShape(runtime.api().events);

  // Observation getters do not emit events or mutate the store.
  const eventCount = runtime.api().events.length;
  const stateSnapshot = clone(runtime.api().state);
  assert.deepEqual(runtime.api().visible, pathsA1);
  assert.equal(runtime.api().state.visibleCount, 503);
  assert.equal(runtime.api().events.length, eventCount);
  assert.deepEqual(runtime.api().state.selection, stateSnapshot.selection);

  // clear() keeps arm and complete proof, and seq remains monotonic.
  const oldSeq = runtime.api().events.at(-1).seq;
  runtime.setArm('B');
  runtime.api().clear();
  assert.equal(runtime.api().events.length, 0);
  assert.equal(runtime.api().arm, 'B');
  assert.equal(runtime.api().loadProof.complete, true);
  await runtime.refresh();
  assert.ok(runtime.api().events[0].seq > oldSeq);
  assertEventsShape(runtime.api().events);

  // Invalid arm falls back to A.
  runtime.setArm('Z');
  await runtime.refresh();
  const refreshEvents = runtime.api().events.filter((event) => event.type === 'refresh');
  assert.equal(refreshEvents.at(-1).arm, 'A');
  assert.equal(refreshEvents.at(-1).shortcut, false);
});

test('selection, range, keyboard target and export handoff are identical across arms', async () => {
  const entries = Array.from({ length: 130 }, (_, index) => entry(
    `/sel/p${String(index).padStart(3, '0')}.ARW`,
    { flag: index % 2 === 0 ? 'pick' : 'none', mtimeMs: 100 + (index % 5) },
  ));
  const doc = catalogOf(entries);
  const makeArm = async (arm) => {
    const runtime = await bootRuntime(clone(doc), { filters: { flag: 'pick' } });
    runtime.setArm(arm);
    await runtime.refresh();
    runtime.library.selectAll();
    const all = clone(runtime.store.getState().selection);
    runtime.library.clearSelection();
    runtime.library.selectOnly(runtime.visible()[2]);
    runtime.library.selectRange(runtime.visible()[12]);
    const range = clone(runtime.store.getState().selection);
    await runtime.library.openSelection(undefined, runtime.visible()[12]);
    const handed = clone(runtime.openCollectionCalls.at(-1));
    return { visible: runtime.visible(), all, range, handed };
  };
  const a = await makeArm('A');
  const b = await makeArm('B');
  assert.deepEqual(b, a);
  assert.ok(a.all.length > 0);
  assert.ok(a.handed.files.length > 0);
});

test('page boundaries 0/499/500/501/1001 match A pages and B skip', async () => {
  for (const count of [0, 499, 500, 501, 1001]) {
    const entries = Array.from({ length: count + 4 }, (_, index) => entry(
      `/pg/p${String(index).padStart(4, '0')}.ARW`,
      { flag: index < count ? 'pick' : 'none' },
    ));
    const runtime = await bootRuntime(catalogOf(entries), { filters: { flag: 'pick' } });
    runtime.setArm('A');
    const queriesA = await runtime.refresh();
    const expectedPages = count === 0 || count <= 500 ? 1 : count <= 1000 ? 2 : 3;
    assert.equal(queriesA, expectedPages, `A pages for ${count}`);
    const pathsA = runtime.visible();
    assert.equal(pathsA.length, count);
    const genA = refreshGen(runtime);
    const pages = eventsFor(runtime, genA).filter((event) => event.type === 'page');
    assert.equal(pages.length, expectedPages);
    assert.deepEqual(pages.map((page) => page.index), Array.from({ length: expectedPages }, (_, i) => i + 1));
    if (count === 501) {
      assert.equal(pages[0].count, 500);
      assert.equal(pages[1].count, 1);
      assert.equal(pages[1].nextCursor, null);
      assert.equal(pages[0].nextCursor, pathsA[499]);
    }
    runtime.setArm('B');
    const queriesB = await runtime.refresh();
    assert.equal(queriesB, 0);
    assert.deepEqual(runtime.visible(), pathsA);
    assert.equal(runtime.api().state.browseResult, null);
  }
});

test('query failures and duplicate cursor never publish partial results; recovery works', async () => {
  const entries = Array.from({ length: 503 }, (_, index) => entry(
    `/fail/p${String(index).padStart(4, '0')}.ARW`,
    { flag: 'pick' },
  ));
  const runtime = await bootRuntime(catalogOf(entries), { filters: { flag: 'pick' } });
  runtime.setArm('A');

  // Page 1 failure.
  runtime.db.hooks.failQueryAt.set(1, new Error('page one rejected'));
  runtime.db.resetQueryCounter();
  await runtime.refresh();
  assert.equal(runtime.db.queryCallCount, 1);
  let gen = refreshGen(runtime);
  let events = eventsFor(runtime, gen);
  assert.equal(events.filter((event) => event.type === 'page').length, 0);
  let dropped = events.find((event) => event.type === 'dropped');
  assert.equal(dropped.reason, 'query-error');
  assert.equal(dropped.pages, 1, 'dropped.pages is the failing page number');
  assert.equal(dropped.entries, 0);
  assert.match(dropped.message, /page one rejected/);
  assert.equal(events.some((event) => event.type === 'applied'), false);
  assert.equal(runtime.api().state.browseResult, null);
  assert.equal(runtime.visible().length, 503);
  assert.equal(settledEvent(runtime, gen).refresh, 0);
  assert.equal(settledEvent(runtime, gen).query, 0);

  // Page 2 failure: page 1 is observed but never published.
  runtime.db.hooks.failQueryAt.set(2, new Error('page two rejected'));
  runtime.db.resetQueryCounter();
  await runtime.refresh();
  assert.equal(runtime.db.queryCallCount, 2);
  gen = refreshGen(runtime);
  events = eventsFor(runtime, gen);
  assert.equal(events.filter((event) => event.type === 'page').length, 1);
  dropped = events.find((event) => event.type === 'dropped');
  assert.equal(dropped.reason, 'query-error');
  assert.equal(dropped.pages, 2, 'dropped.pages is the failing page number, not path count');
  assert.equal(dropped.entries, 500);
  assert.equal(events.some((event) => event.type === 'applied'), false);
  assert.equal(runtime.api().state.browseResult, null);

  // Duplicate cursor loop.
  runtime.db.hooks.duplicateCursorAt.set(1, '/fail/p0000.ARW');
  runtime.db.hooks.duplicateCursorAt.set(2, '/fail/p0000.ARW');
  runtime.db.resetQueryCounter();
  await runtime.refresh();
  assert.equal(runtime.db.queryCallCount, 2);
  gen = refreshGen(runtime);
  events = eventsFor(runtime, gen);
  dropped = events.find((event) => event.type === 'dropped');
  assert.equal(dropped.reason, 'cursor-loop');
  assert.equal(dropped.pages, 2);
  assert.equal(runtime.api().state.browseResult, null);

  // Recovery.
  runtime.db.resetQueryCounter();
  await runtime.refresh();
  assert.equal(runtime.db.queryCallCount, 2);
  gen = refreshGen(runtime);
  assert.equal(eventsFor(runtime, gen).find((event) => event.type === 'applied').mode, 'native');
  assert.equal(runtime.api().state.browseResult.size, 503);
  assert.equal(runtime.visible().length, 503);
});

test('late native response: original generation is recorded, B skip invalidates and clears', async () => {
  const entries = [];
  for (let i = 0; i < 503; i += 1) {
    entries.push(entry(`/late/a${String(i).padStart(4, '0')}.ARW`, { flag: 'pick' }));
  }
  for (let i = 0; i < 10; i += 1) entries.push(entry(`/late/b${String(i).padStart(2, '0')}.ARW`, { flag: 'none' }));
  const runtime = await bootRuntime(catalogOf(entries), { filters: { flag: 'pick' } });

  runtime.setArm('A');
  await runtime.refresh(); // publish a same-object result first
  assert.notEqual(runtime.api().state.browseResult, null);
  runtime.api().clear();

  runtime.db.hooks.deferQueries = true;
  runtime.db.resetQueryCounter();
  const oldRefresh = runtime.refresh();
  for (let i = 0; i < 20 && runtime.db.hooks.pendingQueries.length === 0; i += 1) await Promise.resolve();
  assert.equal(runtime.db.hooks.pendingQueries.length, 1);
  assert.deepEqual(runtime.api().inFlight, { refresh: 1, query: 1 });
  const oldGen = refreshGen(runtime);

  runtime.setArm('B');
  const queriesB = await runtime.refresh();
  assert.equal(queriesB, 0);
  const newGen = refreshGen(runtime);
  assert.ok(newGen > oldGen);
  const bEvents = eventsFor(runtime, newGen);
  assert.equal(bEvents.find((event) => event.type === 'refresh').shortcut, true);
  assert.equal(bEvents.find((event) => event.type === 'applied').mode, 'memory');
  assert.ok(bEvents.some((event) => event.type === 'dropped' && event.reason === 'arm-b-clear'));
  assert.equal(runtime.api().state.browseResult, null);
  const bSettled = settledEvent(runtime, newGen);
  assert.equal(bSettled.refresh, 1, 'older refresh promise is still pending when B settles');
  assert.equal(bSettled.query, 1, 'old native query is still pending when B settles');
  assert.deepEqual(runtime.api().inFlight, { refresh: 1, query: 1 });

  runtime.db.resolveQuery(0);
  await oldRefresh;
  const oldEvents = eventsFor(runtime, oldGen);
  const oldPage = oldEvents.find((event) => event.type === 'page');
  assert.equal(oldPage.gen, oldGen);
  const staleDrop = oldEvents.find((event) => event.type === 'dropped');
  assert.equal(staleDrop.reason, 'stale-response');
  assert.equal(staleDrop.gen, oldGen, 'dropped event keeps the original generation');
  assert.equal(staleDrop.pages, 1, 'late dropped.pages is the page number');
  assert.equal(staleDrop.entries, 0);
  assert.ok(staleDrop.currentGen >= newGen);
  assert.equal(oldEvents.some((event) => event.type === 'applied'), false);
  assert.equal(settledEvent(runtime, oldGen).refresh, 0);
  assert.equal(settledEvent(runtime, oldGen).query, 0);
  assert.equal(runtime.api().state.browseResult, null);
  assert.deepEqual(runtime.api().inFlight, { refresh: 0, query: 0 });
  const expected = entries.filter((item) => item.flag === 'pick').map((item) => item.path);
  assert.deepEqual([...runtime.visible()].sort(), [...expected].sort());
  assert.equal(runtime.visible().length, 503);
  assertEventsShape(runtime.api().events);
});

test('B skip with no old result does not call set; with old result clears exactly once', async () => {
  const entries = Array.from({ length: 12 }, (_, index) => entry(
    `/setstate/p${String(index).padStart(2, '0')}.ARW`,
    { flag: 'pick' },
  ));
  const runtime = await bootRuntime(catalogOf(entries), { filters: { flag: 'pick' } });
  runtime.setArm('B');
  // Seed no browseResult: skip must not write the store.
  assert.equal(runtime.store.getState().browseResult, null);
  let notifications = 0;
  const unsubscribe = runtime.store.subscribe(() => { notifications += 1; });
  await runtime.refresh();
  unsubscribe();
  assert.equal(notifications, 0);
  assert.equal(runtime.api().state.browseResult, null);

  // Seed a same-object result and re-run B: exactly one set clears it.
  runtime.setArm('A');
  await runtime.refresh();
  assert.notEqual(runtime.store.getState().browseResult, null);
  runtime.setArm('B');
  let notifications2 = 0;
  const unsubscribe2 = runtime.store.subscribe(() => { notifications2 += 1; });
  await runtime.refresh();
  unsubscribe2();
  assert.equal(notifications2, 1);
  assert.equal(runtime.store.getState().browseResult, null);
});

test('unsaved optimistic edit: stale in-flight reply dropped, no query/skip until persisted', async () => {
  const doc = catalogOf([
    entry('/edit/a.ARW', { flag: 'pick' }),
    entry('/edit/b.ARW', { flag: 'pick' }),
    entry('/edit/c.ARW', { flag: 'none' }),
  ]);
  const runtime = await bootRuntime(clone(doc), { filters: { flag: 'pick' } });
  runtime.setArm('A');
  await runtime.refresh();
  assert.notEqual(runtime.api().state.browseResult, null);
  runtime.api().clear();

  runtime.db.hooks.deferQueries = true;
  const inflight = runtime.refresh();
  for (let i = 0; i < 20 && runtime.db.hooks.pendingQueries.length === 0; i += 1) await Promise.resolve();
  const oldGen = refreshGen(runtime);
  assert.deepEqual(runtime.api().inFlight, { refresh: 1, query: 1 });

  runtime.db.hooks.deferWrites = true;
  const saving = runtime.library.setFlag('none', ['/edit/a.ARW']);
  await flush(2);
  assert.equal(runtime.db.hooks.pendingWrites.length, 1);
  assert.notEqual(runtime.store.getState().catalog, runtime.store.getState().persistedCatalog);
  runtime.db.resolveQuery(0);
  await inflight;
  const oldEvents = eventsFor(runtime, oldGen);
  assert.equal(oldEvents.find((event) => event.type === 'dropped').reason, 'stale-response');
  assert.equal(oldEvents.some((event) => event.type === 'applied'), false);
  assert.deepEqual(runtime.visible(), ['/edit/b.ARW']);

  runtime.db.hooks.deferQueries = false;
  runtime.setArm('B');
  const queryCalls = await runtime.refresh();
  assert.equal(queryCalls, 0);
  let gen = refreshGen(runtime);
  let refresh = eventsFor(runtime, gen).find((event) => event.type === 'refresh');
  assert.deepEqual(
    { eligible: refresh.eligible, shortcut: refresh.shortcut, skip: refresh.skip },
    { eligible: false, shortcut: false, skip: 'not-clean' },
  );
  assert.equal(eventsFor(runtime, gen).some((event) => event.type === 'page'), false);
  assert.equal(runtime.api().state.browseResult, null);
  assert.deepEqual(runtime.visible(), ['/edit/b.ARW']);

  // The write was queued while deferWrites was true; finish it manually.
  runtime.db.finishWrite(0);
  runtime.db.hooks.deferWrites = false;
  await saving;
  assert.equal(runtime.store.getState().catalog, runtime.store.getState().persistedCatalog);
  // A saved new object has no complete-load proof: B must query natively.
  assert.equal(runtime.api().loadProof.complete, false);
  assert.equal(runtime.api().loadProof.bound, false);
  assert.equal(runtime.api().loadProof.persisted, false);
  assert.equal(runtime.api().loadProof.persistedRefMatch, false);
  assert.equal(runtime.api().loadProof.lineage, null);
  assert.equal(runtime.api().state.snapshotComplete, false);
  assert.equal(runtime.api().state.snapshotBound, false);

  runtime.setArm('B');
  runtime.db.resetQueryCounter();
  const queryCallsB = await runtime.refresh();
  assert.equal(queryCallsB, 1, 'B must query natively after a saved edit');
  gen = refreshGen(runtime);
  refresh = eventsFor(runtime, gen).find((event) => event.type === 'refresh');
  assert.deepEqual(
    { eligible: refresh.eligible, shortcut: refresh.shortcut, blocked: refresh.shortcutBlocked },
    { eligible: true, shortcut: false, blocked: 'no-complete-snapshot' },
  );
  assert.equal(eventsFor(runtime, gen).find((event) => event.type === 'applied').mode, 'native');
  assert.deepEqual(runtime.visible(), ['/edit/b.ARW']);

  // Only a fresh complete load restores the B shortcut.
  runtime.db.externalAgentWrite((current) => current);
  await runtime.refreshAgentProjects();
  assert.equal(runtime.api().loadProof.complete, true);
  assert.equal(runtime.api().loadProof.lineage, 'load');
  runtime.db.resetQueryCounter();
  const queryCallsReloaded = await runtime.refresh();
  assert.equal(queryCallsReloaded, 0);
  assert.equal(eventsFor(runtime, refreshGen(runtime)).find((event) => event.type === 'refresh').shortcut, true);
  assert.deepEqual(runtime.visible(), ['/edit/b.ARW']);
});

test('save error paths: non-conflict stays unsaved; Agent conflict rolls back and B queries until reload', async () => {
  const doc = catalogOf([
    entry('/err/a.ARW', { flag: 'pick' }),
    entry('/err/b.ARW', { flag: 'none' }),
  ]);
  // Non-conflict disk error: stays unsaved and no query/skip.
  {
    const runtime = await bootRuntime(clone(doc), { filters: { flag: 'pick' } });
    runtime.setArm('B');
    runtime.db.hooks.failAllWrites = new Error('disk full');
    await runtime.library.setFlag('pick', ['/err/b.ARW']);
    assert.match(runtime.store.getState().error, /disk full/);
    assert.notEqual(runtime.store.getState().catalog, runtime.store.getState().persistedCatalog);
    const queries = await runtime.refresh();
    assert.equal(queries, 0);
    const gen = refreshGen(runtime);
    const refresh = eventsFor(runtime, gen).find((event) => event.type === 'refresh');
    assert.deepEqual(
      { eligible: refresh.eligible, shortcut: refresh.shortcut, skip: refresh.skip },
      { eligible: false, shortcut: false, skip: 'not-clean' },
    );
    assert.equal(runtime.api().loadProof.complete, false);
    assert.deepEqual(runtime.visible(), ['/err/a.ARW', '/err/b.ARW']);
    // Clear error; next saved edit restores clean persisted state but keeps B off
    // until a fresh complete load supplies a new proof object.
    runtime.db.hooks.failAllWrites = null;
    await runtime.library.setFlag('pick', ['/err/b.ARW']);
    assert.equal(runtime.store.getState().catalog, runtime.store.getState().persistedCatalog);
    assert.equal(runtime.api().loadProof.complete, false);
    assert.equal(runtime.api().loadProof.lineage, null);
    runtime.db.resetQueryCounter();
    await runtime.refresh();
    assert.equal(runtime.db.queryCallCount, 1);
    let refreshAfterSave = eventsFor(runtime, refreshGen(runtime)).find((event) => event.type === 'refresh');
    assert.equal(refreshAfterSave.shortcut, false);
    assert.equal(refreshAfterSave.shortcutBlocked, 'no-complete-snapshot');
    assert.deepEqual(runtime.visible(), ['/err/a.ARW', '/err/b.ARW']);
    runtime.db.externalAgentWrite((current) => current);
    await runtime.refreshAgentProjects();
    runtime.db.resetQueryCounter();
    await runtime.refresh();
    assert.equal(runtime.db.queryCallCount, 0);
    refreshAfterSave = eventsFor(runtime, refreshGen(runtime)).find((event) => event.type === 'refresh');
    assert.equal(refreshAfterSave.shortcut, true);
    assert.deepEqual(runtime.visible(), ['/err/a.ARW', '/err/b.ARW']);
  }
  // Agent conflict rollback.
  {
    const runtime = await bootRuntime(clone(doc), { filters: { flag: 'pick' } });
    runtime.setArm('B');
    await runtime.refresh();
    runtime.db.externalAgentWrite((current) => ({
      ...current,
      entries: current.entries.map((item) => {
        if (item.path === '/err/a.ARW') return { ...item, flag: 'none' };
        if (item.path === '/err/b.ARW') return { ...item, flag: 'pick' };
        return item;
      }),
    }));
    await runtime.library.setRating(5, ['/err/a.ARW']);
    assert.equal(runtime.store.getState().catalog, runtime.store.getState().persistedCatalog);
    assert.equal(runtime.api().state.conflictStale, true);
    assert.equal(runtime.api().loadProof.complete, false);
    assert.equal(runtime.api().loadProof.conflictStale, true);
    runtime.db.resetQueryCounter();
    await runtime.refresh();
    assert.equal(runtime.db.queryCallCount, 1, 'B must fall back to the native query after conflict rollback');
    const conflictGen = refreshGen(runtime);
    const conflictRefresh = eventsFor(runtime, conflictGen).find((event) => event.type === 'refresh');
    assert.deepEqual(
      { eligible: conflictRefresh.eligible, shortcut: conflictRefresh.shortcut, blocked: conflictRefresh.shortcutBlocked },
      { eligible: true, shortcut: false, blocked: 'conflict-stale' },
    );
    assert.equal(eventsFor(runtime, conflictGen).find((event) => event.type === 'applied').mode, 'native');
    // Reload complete snapshot after external agent revision bump.
    await runtime.refreshAgentProjects();
    assert.equal(runtime.api().state.conflictStale, false);
    assert.equal(runtime.api().loadProof.complete, true);
    assert.equal(runtime.api().state.agentRevision, 1);
    runtime.db.resetQueryCounter();
    await runtime.refresh();
    assert.equal(runtime.db.queryCallCount, 0);
    const reloadedGen = refreshGen(runtime);
    assert.equal(eventsFor(runtime, reloadedGen).find((event) => event.type === 'refresh').shortcut, true);
    assert.deepEqual(runtime.visible(), ['/err/b.ARW']);
  }
});

test('failed/incomplete snapshot blocks B; reload failure resets proof; full recovery restores B', async () => {
  const entries = Array.from({ length: 1005 }, (_, index) => entry(
    `/guard/g${String(index).padStart(4, '0')}.ARW`,
    { flag: index < 10 ? 'pick' : 'none' },
  ));
  const runtime = await bootRuntime(catalogOf(entries), { filters: { flag: 'pick' } });
  assert.equal(runtime.api().loadProof.pages, 2);
  assert.equal(runtime.api().loadProof.complete, true);

  // Injected/untrusted decoded snapshot object while supportsNativeQuery stays true.
  const originalCatalog = runtime.store.getState().catalog;
  const originalPersisted = runtime.store.getState().persistedCatalog;
  const injected = (await realMod()).decodeCatalog(clone(catalogOf(entries)));
  runtime.store.setState({ catalog: injected, persistedCatalog: injected, browseResult: null });
  runtime.setArm('B');
  runtime.db.resetQueryCounter();
  await runtime.refresh();
  assert.equal(runtime.db.queryCallCount, 1, 'B must not skip an unbound snapshot');
  let gen = refreshGen(runtime);
  let refresh = eventsFor(runtime, gen).find((event) => event.type === 'refresh');
  assert.deepEqual(
    { eligible: refresh.eligible, shortcut: refresh.shortcut, blocked: refresh.shortcutBlocked },
    { eligible: true, shortcut: false, blocked: 'snapshot-object-mismatch' },
  );
  assert.equal(eventsFor(runtime, gen).find((event) => event.type === 'applied').mode, 'native');
  assert.equal(runtime.api().loadProof.complete, false);
  assert.equal(runtime.api().loadProof.bound, false);
  // Restoring the bound object re-enables B skip.
  runtime.store.setState({ catalog: originalCatalog, persistedCatalog: originalPersisted, browseResult: null });
  runtime.db.resetQueryCounter();
  await runtime.refresh();
  assert.equal(runtime.db.queryCallCount, 0);
  assert.equal(eventsFor(runtime, refreshGen(runtime)).find((event) => event.type === 'refresh').shortcut, true);

  // Reload failure at snapshot page 2 (also tests revision mismatch proof).
  runtime.db.externalAgentWrite((current) => current);
  runtime.db.hooks.onLoadPage.set(2, (db) => {
    db.externalAgentWrite((current) => current);
  });
  await assert.rejects(() => runtime.refreshAgentProjects(), /Agent changed catalogue during loading/);
  assert.equal(runtime.api().loadProof.complete, false);
  const failedLoad = runtime.api().loadProof.lastLoad;
  assert.equal(failedLoad.complete, false);
  assert.equal(failedLoad.revisionStable, false);
  assert.match(failedLoad.error, /Agent changed catalogue during loading/);
  assert.equal(runtime.api().state.snapshotComplete, false);
  assert.equal(runtime.api().state.sqliteReady, false);
  assert.equal(runtime.port.supportsNativeQuery(), false);
  runtime.setArm('B');
  runtime.db.resetQueryCounter();
  await runtime.refresh();
  assert.equal(runtime.db.queryCallCount, 0);
  gen = refreshGen(runtime);
  refresh = eventsFor(runtime, gen).find((event) => event.type === 'refresh');
  assert.deepEqual(
    { eligible: refresh.eligible, shortcut: refresh.shortcut, skip: refresh.skip },
    { eligible: false, shortcut: false, skip: 'no-native' },
  );

  // Even if supportsNativeQuery is forced true, an incomplete proof must fall back to querying.
  runtime.wrapPort({ supportsNativeQuery: () => true });
  runtime.db.resetQueryCounter();
  await runtime.refresh();
  assert.equal(runtime.db.queryCallCount, 1, 'B must query after failed snapshot load');
  gen = refreshGen(runtime);
  refresh = eventsFor(runtime, gen).find((event) => event.type === 'refresh');
  assert.deepEqual(
    { eligible: refresh.eligible, shortcut: refresh.shortcut, blocked: refresh.shortcutBlocked },
    { eligible: true, shortcut: false, blocked: 'no-complete-snapshot' },
  );
  assert.equal(eventsFor(runtime, gen).find((event) => event.type === 'applied').mode, 'native');

  // Failed page-2 load (plain error) also keeps proof invalid.
  runtime.db.externalAgentWrite((current) => current);
  runtime.db.hooks.failLoadAtPage.set(2, new Error('snapshot page two failed'));
  await assert.rejects(() => runtime.refreshAgentProjects(), /snapshot page two failed/);
  assert.equal(runtime.api().loadProof.complete, false);
  assert.match(runtime.api().loadProof.lastLoad.error, /snapshot page two failed/);

  // Complete reload recovers proof and B skip.
  runtime.db.hooks.failLoadAtPage.clear();
  runtime.db.hooks.onLoadPage.clear();
  await runtime.refreshAgentProjects();
  assert.equal(runtime.api().loadProof.complete, true);
  assert.equal(runtime.api().loadProof.pages, 2);
  assert.equal(runtime.api().state.snapshotComplete, true);
  runtime.setArm('B');
  runtime.db.resetQueryCounter();
  await runtime.refresh();
  assert.equal(runtime.db.queryCallCount, 0);
  assert.equal(eventsFor(runtime, refreshGen(runtime)).find((event) => event.type === 'refresh').shortcut, true);
});

test('legacy JSON migration is not a complete SQLite snapshot: B falls back to native query', async () => {
  const real = await realMod();
  const doc = catalogOf([
    entry('/legacy/a.ARW', { flag: 'pick' }),
    entry('/legacy/b.ARW', { flag: 'pick' }),
  ]);
  const db = new MockCatalogDb(real, null);
  db.legacyStore.set('Catalog/catalog.json', real.encodeCatalog(doc));
  const runtime = await createBrowseRuntime({ db });
  await runtime.boot({ filters: { flag: 'pick' } });
  assert.equal(runtime.api().loadProof.source, 'legacy-json');
  assert.equal(runtime.api().loadProof.complete, false);
  assert.equal(runtime.api().state.snapshotBound, false);
  assert.equal(runtime.api().state.supportsNative, true);
  runtime.setArm('B');
  runtime.db.resetQueryCounter();
  await runtime.refresh();
  assert.equal(runtime.db.queryCallCount, 1, 'B must not skip after legacy migration');
  const gen = refreshGen(runtime);
  const refresh = eventsFor(runtime, gen).find((event) => event.type === 'refresh');
  assert.deepEqual(
    { eligible: refresh.eligible, shortcut: refresh.shortcut, blocked: refresh.shortcutBlocked },
    { eligible: true, shortcut: false, blocked: 'no-complete-snapshot' },
  );
  assert.deepEqual(runtime.visible(), ['/legacy/a.ARW', '/legacy/b.ARW']);
});

test('original guards unchanged: open/dirty/native/custom/no-filter/missing-collection; whitespace search queries', async () => {
  const entries = Array.from({ length: 5 }, (_, index) => entry(
    `/guard/x${index}.ARW`,
    { flag: index < 3 ? 'pick' : 'none', keywords: index === 0 ? ['k'] : [] },
  ));
  const extra = {
    collections: [{ id: 'col', name: 'Col', paths: ['/guard/x0.arw'], createdAt: 1 }],
    smartCollections: [{ id: 'smart', name: 'Smart', filters: { flag: 'pick' }, createdAt: 1 }],
  };
  const runtime = await bootRuntime(catalogOf(entries, extra), { filters: { flag: 'pick' } });
  const cases = [
    { arm: 'A', skip: 'not-open', mutate: () => runtime.store.setState({ open: false }), restore: () => runtime.store.setState({ open: true }) },
    { arm: 'B', skip: 'not-open', mutate: () => runtime.store.setState({ open: false }), restore: () => runtime.store.setState({ open: true }) },
    { arm: 'A', skip: 'smart-filter', filters: { smartId: 'smart' } },
    { arm: 'B', skip: 'smart-filter', filters: { smartId: 'smart' } },
    { arm: 'A', skip: 'keyword-filter', filters: { keyword: 'k' } },
    { arm: 'B', skip: 'keyword-filter', filters: { keyword: 'k' } },
    { arm: 'A', skip: 'search-filter', filters: { search: ' a ' } },
    { arm: 'B', skip: 'search-filter', filters: { search: ' a ' } },
    { arm: 'A', skip: 'no-filter', filters: {} },
    { arm: 'B', skip: 'no-filter', filters: {} },
    { arm: 'A', skip: 'missing-collection', filters: { collectionId: 'missing' } },
    { arm: 'B', skip: 'missing-collection', filters: { collectionId: 'missing' } },
  ];
  for (const item of cases) {
    // Seed a matching old browseResult when possible, then make it stale/closed.
    runtime.setArm(item.arm);
    runtime.resetFilters({ flag: 'pick' });
    runtime.store.setState({ open: true });
    await runtime.refresh();
    runtime.db.resetQueryCounter();
    if (item.mutate) item.mutate();
    if (item.filters) runtime.resetFilters(item.filters);
    await runtime.refresh();
    const gen = refreshGen(runtime);
    const refresh = eventsFor(runtime, gen).find((event) => event.type === 'refresh');
    assert.equal(refresh.eligible, false, `eligible for ${item.skip}/${item.arm}`);
    assert.equal(refresh.shortcut, false, `shortcut for ${item.skip}/${item.arm}`);
    assert.equal(refresh.skip, item.skip, `skip for ${item.skip}/${item.arm}`);
    assert.equal(runtime.db.queryCallCount, 0, `queryCalls for ${item.skip}/${item.arm}`);
    assert.equal(eventsFor(runtime, gen).some((event) => event.type === 'page'), false);
    assert.equal(settledEvent(runtime, gen).refresh, 0);
    assert.equal(runtime.api().state.browseResult, null);
    if (item.mutate) item.restore();
  }
  // supportsNativeQuery=false guard with a clean runtime.
  for (const arm of ['A', 'B']) {
    const rt = await bootRuntime(catalogOf(entries, extra), { filters: { flag: 'pick' } });
    rt.setArm('A');
    await rt.refresh();
    assert.notEqual(rt.api().state.browseResult, null);
    rt.setArm(arm);
    rt.wrapPort({ supportsNativeQuery: () => false });
    rt.resetFilters({ folder: '/guard' });
    rt.db.resetQueryCounter();
    await rt.refresh();
    assert.equal(rt.db.queryCallCount, 0);
    assert.equal(rt.api().state.browseResult, null);
    const gen = refreshGen(rt);
    assert.equal(eventsFor(rt, gen).find((event) => event.type === 'dropped').reason, 'stale-result');
    const refresh = eventsFor(rt, gen).find((event) => event.type === 'refresh');
    assert.deepEqual(
      { eligible: refresh.eligible, shortcut: refresh.shortcut, skip: refresh.skip },
      { eligible: false, shortcut: false, skip: 'no-native' },
    );
  }
  // Whitespace-only search remains natively queryable; B still skips.
  {
    const rt2 = await bootRuntime(catalogOf(entries, extra), { filters: { flag: 'pick', search: '   ' } });
    rt2.db.resetQueryCounter();
    rt2.setArm('A');
    await rt2.refresh();
    assert.equal(rt2.db.queryCallCount, 1);
    const aGen = refreshGen(rt2);
    assert.equal(eventsFor(rt2, aGen).find((event) => event.type === 'refresh').eligible, true);
    rt2.setArm('B');
    rt2.db.resetQueryCounter();
    await rt2.refresh();
    assert.equal(rt2.db.queryCallCount, 0);
    assert.equal(eventsFor(rt2, refreshGen(rt2)).find((event) => event.type === 'refresh').shortcut, true);
    assert.deepEqual(rt2.visible().sort(), ['/guard/x0.ARW', '/guard/x1.ARW', '/guard/x2.ARW']);
  }
});

test('full save fallback after upsert failure does not create proof; B queries until fresh complete load', async () => {
  const doc = catalogOf([
    entry('/save/a.ARW', { flag: 'none' }),
    entry('/save/b.ARW', { flag: 'none' }),
  ]);
  const runtime = await bootRuntime(clone(doc), { filters: { flag: 'pick' } });
  runtime.setArm('B');
  runtime.db.hooks.failUpsertOnce = new Error('upsert unsupported');
  await runtime.library.setFlag('pick', ['/save/a.ARW']);
  assert.equal(runtime.store.getState().catalog, runtime.store.getState().persistedCatalog);
  assert.equal(runtime.api().loadProof.complete, false);
  assert.equal(runtime.api().loadProof.bound, false);
  assert.equal(runtime.api().loadProof.persisted, false);
  assert.equal(runtime.api().loadProof.lineage, null);
  assert.notEqual(runtime.api().loadProof.source, 'sqlite-save');
  assert.equal(runtime.api().state.snapshotComplete, false);
  runtime.db.resetQueryCounter();
  await runtime.refresh();
  assert.equal(runtime.db.queryCallCount, 1);
  const gen = refreshGen(runtime);
  const refresh = eventsFor(runtime, gen).find((event) => event.type === 'refresh');
  assert.deepEqual(
    { eligible: refresh.eligible, shortcut: refresh.shortcut, blocked: refresh.shortcutBlocked },
    { eligible: true, shortcut: false, blocked: 'no-complete-snapshot' },
  );
  assert.equal(eventsFor(runtime, gen).find((event) => event.type === 'applied').mode, 'native');
  assert.deepEqual(runtime.visible(), ['/save/a.ARW']);

  runtime.db.externalAgentWrite((current) => current);
  await runtime.refreshAgentProjects();
  assert.equal(runtime.api().loadProof.complete, true);
  assert.equal(runtime.api().loadProof.lineage, 'load');
  runtime.db.resetQueryCounter();
  await runtime.refresh();
  assert.equal(runtime.db.queryCallCount, 0);
  assert.equal(eventsFor(runtime, refreshGen(runtime)).find((event) => event.type === 'refresh').shortcut, true);
  assert.deepEqual(runtime.visible(), ['/save/a.ARW']);
});

test('inFlight and settled drain values under concurrent deferred query; events have required fields', async () => {
  const entries = Array.from({ length: 8 }, (_, index) => entry(
    `/drain/p${index}.ARW`,
    { flag: 'pick' },
  ));
  const runtime = await bootRuntime(catalogOf(entries), { filters: { flag: 'pick' } });
  runtime.setArm('A');
  runtime.db.hooks.deferQueries = true;
  const refresh = runtime.refresh();
  for (let i = 0; i < 20 && runtime.db.hooks.pendingQueries.length === 0; i += 1) await Promise.resolve();
  assert.deepEqual(runtime.api().inFlight, { refresh: 1, query: 1 });
  assert.deepEqual(runtime.api().state.inFlight, { refresh: 1, query: 1 });
  const gen = refreshGen(runtime);
  runtime.db.resolveQuery(0);
  await refresh;
  const settled = settledEvent(runtime, gen);
  assert.equal(settled.refresh, 0);
  assert.equal(settled.query, 0);
  assert.deepEqual(runtime.api().inFlight, { refresh: 0, query: 0 });
  assertEventsShape(runtime.api().events);
  for (const event of runtime.api().events) {
    assert.ok('seq' in event && 't' in event && 'type' in event && 'gen' in event && 'arm' in event);
  }
});

test('Agent conflict invalidates proof even when catalog no longer matches the failed save (delayed C1, current C0)', async () => {
  const doc = catalogOf([
    entry('/f3/a.ARW', { flag: 'pick' }),
    entry('/f3/b.ARW', { flag: 'none' }),
  ]);
  const runtime = await bootRuntime(clone(doc), { filters: { flag: 'pick' } });
  const c0 = runtime.store.getState().catalog;
  const p0 = runtime.store.getState().persistedCatalog;
  runtime.setArm('B');
  runtime.db.resetQueryCounter();
  await runtime.refresh();
  assert.equal(runtime.db.queryCallCount, 0);
  assert.equal(eventsFor(runtime, refreshGen(runtime)).find((event) => event.type === 'refresh').shortcut, true);

  runtime.db.hooks.deferWrites = true;
  const saving = runtime.library.setFlag('none', ['/f3/a.ARW']);
  await flush(2);
  assert.equal(runtime.db.hooks.pendingWrites.length, 1);
  const c1 = runtime.store.getState().catalog;
  assert.notEqual(c1, c0);
  assert.notEqual(c1, p0);
  // Current catalog returns to C0 before the delayed C1 save rejects.
  runtime.store.setState({ catalog: c0, persistedCatalog: p0, browseResult: null });
  runtime.db.hooks.failSaveAlways = new Error('Agent changed the library. Reload before saving.');
  runtime.db.failWrite(0, new Error('Agent changed the library. Reload before saving.'));
  runtime.db.hooks.deferWrites = false;
  await saving;
  runtime.db.hooks.failSaveAlways = null;
  assert.equal(runtime.store.getState().catalog, c0, 'product rollback guard remains limited to current catalog');
  assert.equal(runtime.store.getState().persistedCatalog, p0);
  assert.equal(runtime.api().state.conflictStale, true);
  assert.equal(runtime.api().loadProof.complete, false);
  assert.equal(runtime.api().loadProof.bound, false);
  assert.equal(runtime.api().loadProof.lineage, null);
  assert.equal(runtime.api().state.snapshotComplete, false);

  runtime.setArm('B');
  runtime.db.resetQueryCounter();
  await runtime.refresh();
  assert.equal(runtime.db.queryCallCount, 1, 'B must not reuse the invalidated C0 proof');
  const gen = refreshGen(runtime);
  const refresh = eventsFor(runtime, gen).find((event) => event.type === 'refresh');
  assert.deepEqual(
    { eligible: refresh.eligible, shortcut: refresh.shortcut, blocked: refresh.shortcutBlocked },
    { eligible: true, shortcut: false, blocked: 'conflict-stale' },
  );
  assert.equal(eventsFor(runtime, gen).find((event) => event.type === 'applied').mode, 'native');
});

test('active catalogPort is bound into proof: transparent wrapper passes through, replacement invalidates', async () => {
  const entries = Array.from({ length: 5 }, (_, index) => entry(
    `/port/p${index}.ARW`,
    { flag: 'pick' },
  ));
  const runtime = await bootRuntime(catalogOf(entries), { filters: { flag: 'pick' } });
  const pathsBefore = runtime.visible();
  runtime.setArm('B');
  runtime.db.resetQueryCounter();
  await runtime.refresh();
  assert.equal(runtime.db.queryCallCount, 0);
  assert.equal(runtime.api().loadProof.complete, true);
  assert.equal(runtime.api().loadProof.portBound, true);

  // Transparent adapter wrapper must pass the non-enumerable identity through.
  runtime.wrapPort({});
  assert.equal(runtime.api().loadProof.complete, true);
  assert.equal(runtime.api().state.portBound, true);
  runtime.db.resetQueryCounter();
  await runtime.refresh();
  assert.equal(runtime.db.queryCallCount, 0);
  assert.equal(eventsFor(runtime, refreshGen(runtime)).find((event) => event.type === 'refresh').shortcut, true);

  // An untagged replacement port with the same delegated methods cannot reuse the old proof.
  const base = runtime.port;
  const replacement = {
    supportsNativeQuery: () => true,
    agentRevision: (...args) => base.agentRevision(...args),
    query: (...args) => base.query(...args),
    load: (...args) => base.load(...args),
    save: (...args) => base.save(...args),
    upsertEntries: (...args) => base.upsertEntries(...args),
    deleteEntries: (...args) => base.deleteEntries(...args),
    thumbSave: (...args) => base.thumbSave(...args),
    thumbRead: (...args) => base.thumbRead(...args),
    thumbRemove: (...args) => base.thumbRemove(...args),
  };
  runtime.setPort(replacement);
  assert.equal(runtime.api().loadProof.complete, false);
  assert.equal(runtime.api().loadProof.bound, false);
  assert.equal(runtime.api().loadProof.portBound, false);
  assert.equal(runtime.api().state.snapshotComplete, false);
  assert.equal(runtime.api().state.portBound, false);
  runtime.db.resetQueryCounter();
  await runtime.refresh();
  assert.equal(runtime.db.queryCallCount, 1);
  const changedGen = refreshGen(runtime);
  const changedRefresh = eventsFor(runtime, changedGen).find((event) => event.type === 'refresh');
  assert.deepEqual(
    { eligible: changedRefresh.eligible, shortcut: changedRefresh.shortcut, blocked: changedRefresh.shortcutBlocked },
    { eligible: true, shortcut: false, blocked: 'active-port-changed' },
  );
  assert.equal(eventsFor(runtime, changedGen).find((event) => event.type === 'applied').mode, 'native');
  assert.deepEqual(runtime.visible(), pathsBefore);

  // A fresh real port must complete a new full load before B can skip again.
  runtime.setPort(runtime.createPort());
  runtime.db.externalAgentWrite((current) => current);
  await runtime.refreshAgentProjects();
  assert.equal(runtime.api().loadProof.complete, true);
  assert.equal(runtime.api().loadProof.portBound, true);
  assert.equal(runtime.api().loadProof.lineage, 'load');
  runtime.setArm('B');
  runtime.db.resetQueryCounter();
  await runtime.refresh();
  assert.equal(runtime.db.queryCallCount, 0);
  assert.equal(eventsFor(runtime, refreshGen(runtime)).find((event) => event.type === 'refresh').shortcut, true);
  assert.deepEqual(runtime.visible(), pathsBefore);
});

test('React list commit event: total/first recorded only when the entries array reference changes', async () => {
  const entries = Array.from({ length: 6 }, (_, index) => entry(
    `/view/p${index}.ARW`,
    { flag: index < 4 ? 'pick' : 'none', name: `p${index}.ARW` },
  ));
  entries[0].name = 'p0.ARW';
  const runtime = await bootRuntime(catalogOf(entries), { filters: { flag: 'pick' } });
  runtime.setArm('B');
  await runtime.refresh();
  runtime.resetFilters({ flag: 'pick' });
  const lastGen = refreshGen(runtime);
  runtime.api().clear();
  const renderer = createLibraryViewRenderer(runtime);
  const layoutCount = renderer.render();
  assert.ok(layoutCount >= 1);
  let commits = runtime.api().reactCommits;
  assert.equal(commits.length, 1);
  assert.equal(commits[0].type, 'react-commit');
  assert.equal(commits[0].entries, 4);
  assert.equal(commits[0].first, runtime.visible()[0]);
  assert.equal(commits[0].last, runtime.visible().at(-1));
  assert.equal(runtime.api().events.filter((event) => event.type === 'react-commit').length, 1);
  assert.equal(typeof commits[0].t, 'number');
  assert.equal(typeof commits[0].seq, 'number');
  assert.equal(commits[0].gen, lastGen);
  assert.equal(commits[0].arm, 'B');
  assertEventsShape(runtime.api().events.filter((event) => event.type === 'react-commit'));

  // Same entries reference -> effect deps [entries] unchanged -> no duplicate commit.
  renderer.render();
  assert.equal(runtime.api().reactCommits.length, 1);

  // Filter change -> new visibleEntries array reference -> new commit.
  runtime.resetFilters({ flag: 'none' });
  renderer.render();
  commits = runtime.api().reactCommits;
  assert.equal(commits.length, 2);
  assert.equal(commits[1].entries, runtime.visible().length);
  assert.equal(commits[1].first, runtime.visible()[0] ?? null);

  // Sort change -> new entries reference -> new commit.
  runtime.store.setState({ sort: { key: 'name', descending: false } });
  renderer.render();
  assert.equal(runtime.api().reactCommits.length, 3);

  // clear() resets commit/recompute/events logs without touching arm/proof.
  const beforeSeq = runtime.api().events.at(-1).seq;
  runtime.api().clear();
  assert.equal(runtime.api().reactCommits.length, 0);
  assert.equal(runtime.api().recomputes.length, 0);
  assert.equal(runtime.api().events.length, 0);
  assert.equal(runtime.api().loadProof.complete, true);
  assert.equal(runtime.api().arm, 'B');
  renderer.render();
  assert.equal(runtime.api().reactCommits.length, 0, 'same entries ref remains deduped after clear');
  runtime.resetFilters({});
  renderer.render();
  assert.equal(runtime.api().reactCommits.length, 1);
  assert.ok(runtime.api().reactCommits[0].seq > beforeSeq);
});
