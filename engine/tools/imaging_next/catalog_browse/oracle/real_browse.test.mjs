/**
 * R2 Real-Module Acceptance Harness (Vitest, single worker, lightweight CPU).
 *
 * Modes:
 * - Default (`baseline-a`, pre-overlay): verifies REAL untransformed desktop
 *   `library.ts` + `sqliteCatalog.ts` + `shared/catalog.ts` on Arm A across
 *   frozen scenarios (using Oracle B stand-in only for the pair.b comparison
 *   slot on shared scenarios; B-only scenarios T16/T25 skipped until overlay).
 * - Overlay (`CR65F_MODE=overlay` or `CR65F_OVERLAY_PATH=<path>`): runs the
 *   FULL 25/25 frozen acceptance suite on REAL transformed Arm A and Arm B
 *   with ZERO referenceAdapter involvement and verifies `window.__crBrowse`
 *   event/settled/loadProof contracts.
 */

import { existsSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it, vi } from 'vitest';
import {
  buildAcceptanceScenarios,
  createReferenceAdapter,
  loadRealTsCatalog,
  runAcceptanceSuite,
} from './browse_oracle.mjs';
import { BOUNDARY_DECLARATION, createRealDesktopAdapter, ipcRouter } from './real_adapter.mjs';

vi.mock('@tauri-apps/api/core', () => ({
  invoke: (cmd, args) => ipcRouter.invoke(cmd, args),
}));

vi.mock('../../../../../desktop/src/host/transport', () => ({
  inTauri: () => true,
}));

vi.mock('../../../../../desktop/src/app/openCollection', () => ({
  openCollectionFromLibrary: (folder, files, focusPath, picked) =>
    ipcRouter.openCollectionFromLibrary(folder, files, focusPath, picked),
  registerOpenCollectionHandler: () => {},
}));

vi.mock('../../../../../desktop/src/app/selection', () => ({
  currentSelection: () => null,
}));

vi.mock('../../../../../desktop/src/platform', () => ({
  baseName: (p) => p.split(/[\\/]/).pop() ?? p,
  joinPath: (dir, name) => `${dir.replace(/[\\/]+$/, '')}/${name}`,
  platform: () => ({
    storeRead: async () => null,
    storeWrite: async () => {},
    catalogThumbRead: async () => null,
    catalogThumbSave: async () => '',
    catalogThumbRemove: async () => {},
    renameImage: async () => {},
    pathExists: async () => false,
    sidecarLoad: async () => null,
    log: () => {},
  }),
}));

const OVERLAY_PATH = process.env.CR65F_OVERLAY_PATH
  ? resolve(process.env.CR65F_OVERLAY_PATH)
  : process.env.CR65F_MODE === 'overlay'
    ? resolve(import.meta.dirname, '../overlay/index.mjs')
    : null;
const OVERLAY_ACTIVE = Boolean(OVERLAY_PATH && existsSync(OVERLAY_PATH));

// Scenarios that assert Arm B-specific skip/invalidation/rollback behavior
// (not present in untransformed baseline desktop code; executed once overlay is active).
const ARM_B_ONLY_SCENARIOS = new Set([
  'T16_armB_skip_invalidates_inflight_native_request',
  'T25_aba_rollback_and_anti_cheat_proof',
]);

describe(`CR-65F-BROWSE-AB-80D7 real-module verification [${OVERLAY_ACTIVE ? 'overlay:A+B' : 'baseline-a:A-real'}]`, () => {
  it('declares explicit real-module, simulated-IPC, and simulated-UI boundaries', () => {
    expect(BOUNDARY_DECLARATION.realModules).toContain('desktop/src/state/library.ts');
    expect(BOUNDARY_DECLARATION.realModules).toContain('desktop/src/adapters/catalog/sqliteCatalog.ts');
    expect(BOUNDARY_DECLARATION.simulatedIpc.length).toBeGreaterThan(0);
    expect(BOUNDARY_DECLARATION.simulatedUi.length).toBeGreaterThan(0);
  });

  if (OVERLAY_ACTIVE) {
    it('passes all 25/25 frozen scenarios on REAL transformed Arm A and Arm B (zero referenceAdapter)', async () => {
      const factory = (arm, opts) =>
        createRealDesktopAdapter(arm, { ...opts, vi, mode: 'overlay' });
      const res = await runAcceptanceSuite(factory);
      expect(res.failed, JSON.stringify(res.results.filter((r) => !r.ok), null, 2)).toBe(0);
      expect(res.passed).toBe(25);
    });

    it('emits window.__crBrowse refresh/page/applied/settled/loadProof events with zero leaked inFlight', async () => {
      const realMod = await loadRealTsCatalog();
      const adapter = await createRealDesktopAdapter('A', { vi, realCatalogMod: realMod, mode: 'overlay' });
      try {
        await adapter.bootFromDb({
          version: 1,
          folders: [{ path: '/p', addedAt: 1 }],
          entries: [
            { path: '/p/a.ARW', name: 'a.ARW', folder: '/p', size: 1, mtimeMs: 2, importedAt: 1, rating: 5, flag: 'pick', keywords: [], edited: false, thumb: false, label: 'none', title: '', caption: '' },
          ],
          collections: [],
          smartCollections: [],
          lastView: 'library',
          lastSelection: null,
          updatedAt: 1,
        }, { open: true });
        expect(adapter.crBrowse).toBeTruthy();
        adapter.crBrowse.clear();
        adapter.setFilters({ flag: 'pick' });
        await adapter.refreshCatalogBrowse();
        const evA = [...adapter.crBrowse.events];
        expect(evA.some((e) => e.type === 'refresh' && e.arm === 'A' && e.shortcut === false)).toBe(true);
        expect(evA.some((e) => e.type === 'page' && e.index === 1)).toBe(true);
        expect(evA.some((e) => e.type === 'settled' && e.refresh === 0 && e.query === 0)).toBe(true);
        expect(adapter.crBrowse.inFlight).toEqual({ refresh: 0, query: 0 });

        adapter.crBrowse.clear();
        adapter.setArm('B');
        await adapter.refreshCatalogBrowse();
        const evB = [...adapter.crBrowse.events];
        expect(evB.some((e) => e.type === 'refresh' && e.arm === 'B' && e.shortcut === true)).toBe(true);
        expect(evB.some((e) => e.type === 'page')).toBe(false);
        expect(evB.some((e) => e.type === 'settled' && e.refresh === 0 && e.query === 0)).toBe(true);
        expect(adapter.crBrowse.inFlight).toEqual({ refresh: 0, query: 0 });
      } finally {
        adapter.close();
      }
    });

    it('closes F2-F5 regressions on real transformed overlay (droppedRows, missing rev, conflictStale, dropped pages, portIdentity)', async () => {
      const realMod = await loadRealTsCatalog();

      // F2a: droppedRows > 0 must NOT mark snapshotComplete or allow Arm B skip
      {
        const b = await createRealDesktopAdapter('B', { vi, realCatalogMod: realMod, mode: 'overlay' });
        try {
          b.db.saveInto(realMod.encodeCatalog({
            version: 1, folders: [{ path: '/f2', addedAt: 1 }],
            entries: [{ path: '/f2/a.ARW', name: 'a.ARW', folder: '/f2', size: 1, mtimeMs: 1, importedAt: 1, rating: 0, flag: 'pick', keywords: [], edited: false, thumb: false, label: 'none', title: '', caption: '' }],
            collections: [], smartCollections: [], lastView: 'library', lastSelection: null, updatedAt: 1,
          }));
          // Insert a second row differing only in case so decodeCatalog drops it (rawRows=2, decoded=1, droppedRows=1)
          b.db.db.prepare(
            "INSERT INTO entries(path, folder, name, rating, flag, label, captured_at, edited, json) VALUES ('/f2/A.ARW','/f2','A.ARW',0,'pick','none','',0,?)",
          ).run(JSON.stringify({ path: '/f2/A.ARW', name: 'A.ARW', folder: '/f2', flag: 'pick', rating: 0, label: 'none', keywords: [], edited: false, thumb: false, title: '', caption: '', size: 1, mtimeMs: 1, importedAt: 1 }));
          await b.bootFromDb(null, { open: true });
          expect(b.crBrowse.loadProof.complete).toBe(false);
          expect(b.crBrowse.loadProof.droppedRows).toBe(1);
          b.setFilters({ flag: 'pick' });
          const st = await b.refreshCatalogBrowse();
          expect(st.skippedNativeQuery).toBe(false);
          expect(st.queryCalls).toBe(1);
        } finally {
          b.close();
        }
      }

      // F2b: missing/undefined agentRevision must NOT mark snapshotComplete
      {
        const b = await createRealDesktopAdapter('B', { vi, realCatalogMod: realMod, mode: 'overlay' });
        try {
          b.db.saveInto(realMod.encodeCatalog({
            version: 1, folders: [{ path: '/f2b', addedAt: 1 }],
            entries: [{ path: '/f2b/a.ARW', name: 'a.ARW', folder: '/f2b', size: 1, mtimeMs: 1, importedAt: 1, rating: 0, flag: 'pick', keywords: [], edited: false, thumb: false, label: 'none', title: '', caption: '' }],
            collections: [], smartCollections: [], lastView: 'library', lastSelection: null, updatedAt: 1,
          }));
          const origLoadPage = b.db.loadPage.bind(b.db);
          b.db.loadPage = (...args) => {
            const p = origLoadPage(...args);
            delete p.agentRevision;
            return p;
          };
          await b.bootFromDb(null, { open: true });
          expect(b.crBrowse.loadProof.complete).toBe(false);
          b.setFilters({ flag: 'pick' });
          const st = await b.refreshCatalogBrowse();
          expect(st.skippedNativeQuery).toBe(false);
          expect(st.queryCalls).toBe(1);
        } finally {
          b.close();
        }
      }

      // F3: Agent conflict sets conflictStale=true even if store().catalog changed/reverted before rejection
      {
        const b = await createRealDesktopAdapter('B', { vi, realCatalogMod: realMod, mode: 'overlay' });
        try {
          await b.bootFromDb({
            version: 1, folders: [{ path: '/f3', addedAt: 1 }],
            entries: [{ path: '/f3/a.ARW', name: 'a.ARW', folder: '/f3', size: 1, mtimeMs: 1, importedAt: 1, rating: 0, flag: 'pick', keywords: [], edited: false, thumb: false, label: 'none', title: '', caption: '' }],
            collections: [], smartCollections: [], lastView: 'library', lastSelection: null, updatedAt: 1,
          }, { open: true });
          const c0 = b.getState().catalog;
          b.queryHooks.deferSave = true;
          b.queryHooks.nextSaveError = new Error('Agent changed the library');
          const pending = b.setRating(5, ['/f3/a.ARW']);
          // Revert store catalog back to c0 BEFORE Save 1 rejects
          b._internals.libraryMod.libraryStore.setState({ catalog: c0 });
          for (let tick = 0; tick < 6 && b.queryHooks.deferredSaves.length < 1; tick += 1) await Promise.resolve();
          b.queryHooks.deferredSaves[0].finish();
          for (let tick = 0; tick < 6 && b.queryHooks.deferredSaves.length < 2; tick += 1) await Promise.resolve();
          if (b.queryHooks.deferredSaves[1]) b.queryHooks.deferredSaves[1].finish();
          await pending;
          expect(b.crBrowse.loadProof.conflictStale).toBe(true);
          b.setFilters({ flag: 'pick' });
          const st = await b.refreshCatalogBrowse();
          expect(st.skippedNativeQuery).toBe(false);
          expect(st.queryCalls).toBe(1);
        } finally {
          b.close();
        }
      }

      // F4: dropped (query-error) logs pages = page index (2), NOT paths.size (500)
      {
        const a = await createRealDesktopAdapter('A', { vi, realCatalogMod: realMod, mode: 'overlay' });
        try {
          const entries = Array.from({ length: 505 }, (_, i) => ({
            path: `/f4/p${String(i).padStart(4, '0')}.ARW`, name: `p${i}.ARW`, folder: '/f4',
            size: 1, mtimeMs: 1, importedAt: 1, rating: 0, flag: 'pick', keywords: [], edited: false, thumb: false, label: 'none', title: '', caption: '',
          }));
          await a.bootFromDb({
            version: 1, folders: [{ path: '/f4', addedAt: 1 }], entries,
            collections: [], smartCollections: [], lastView: 'library', lastSelection: null, updatedAt: 1,
          }, { open: true });
          a.crBrowse.clear();
          a.setFilters({ flag: 'pick' });
          a.queryHooks.failAtCall.set(2, new Error('boom page 2'));
          await a.refreshCatalogBrowse();
          const errEv = a.crBrowse.events.find((e) => e.type === 'dropped' && e.reason === 'query-error');
          expect(errEv).toBeTruthy();
          expect(errEv.pages).toBe(2);
          expect(errEv.entries).toBe(500);
        } finally {
          a.close();
        }
      }

      // F5: replacing catalogPort() with another port lacking matching portIdentity blocks Arm B skip
      {
        const b = await createRealDesktopAdapter('B', { vi, realCatalogMod: realMod, mode: 'overlay' });
        try {
          await b.bootFromDb({
            version: 1, folders: [{ path: '/f5', addedAt: 1 }],
            entries: [{ path: '/f5/a.ARW', name: 'a.ARW', folder: '/f5', size: 1, mtimeMs: 1, importedAt: 1, rating: 0, flag: 'pick', keywords: [], edited: false, thumb: false, label: 'none', title: '', caption: '' }],
            collections: [], smartCollections: [], lastView: 'library', lastSelection: null, updatedAt: 1,
          }, { open: true });
          let altQueries = 0;
          const origPort = b._internals.wrappedPort;
          b._internals.catalogPortMod.installCatalogPort({
            supportsNativeQuery: () => true,
            query: async (q) => {
              altQueries += 1;
              return origPort.query(q);
            },
            load: () => origPort.load(),
            save: (c) => origPort.save(c),
            thumbSave: () => Promise.resolve(''),
            thumbRead: () => Promise.resolve(null),
            thumbRemove: () => Promise.resolve(),
          });
          b.setFilters({ flag: 'pick' });
          const st = await b.refreshCatalogBrowse();
          expect(st.skippedNativeQuery).toBe(false);
          expect(altQueries).toBe(1);
        } finally {
          b.close();
        }
      }
    });
  } else {
    it('verifies REAL untransformed Arm A (library.ts + sqliteCatalog.ts) across all 23 Arm-A frozen scenarios', async () => {
      const realMod = await loadRealTsCatalog();
      const armAScenarios = buildAcceptanceScenarios(realMod)
        .filter((s) => !ARM_B_ONLY_SCENARIOS.has(s.id))
        .map((s) => s.id);
      expect(armAScenarios.length).toBe(23);

      let realArmACount = 0;
      const factory = (arm, opts) => {
        if (arm === 'A') {
          realArmACount += 1;
          return createRealDesktopAdapter('A', { ...opts, vi, mode: 'baseline-a' });
        }
        // Baseline-A pre-overlay mode: Arm B candidate does not exist yet;
        // pair.b holds the frozen oracle stand-in strictly to cross-check real Arm A.
        return createReferenceAdapter('B', opts);
      };

      const res = await runAcceptanceSuite(factory, { onlyIds: armAScenarios });
      expect(realArmACount).toBe(23);
      expect(res.failed, JSON.stringify(res.results.filter((r) => !r.ok), null, 2)).toBe(0);
      expect(res.passed).toBe(23);
    });
  }
});
