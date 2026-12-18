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
