import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ALL_FEATURES, fullDelta } from '@shared/params';
import type { RetouchOp } from '@shared/retouch';
import { newSidecar } from '@shared/sidecar';
import { StockCatalog } from '@shared/stocks';
import {
  clearPreparedSession,
  prepareSessionForRecipe,
  retouchOpsDigest,
  type RecipePrepHost,
  type RecipeSnapshot,
} from './recipePrep';

const packFake = vi.hoisted(() => ({ profileRoots: vi.fn() }));
vi.mock('../ports/packs', () => ({ packPort: () => packFake }));

const catalog = new StockCatalog([
  { id: 'kodak_portra_400', name: 'Kodak Portra 400', stage: 'filming', type: 'negative', use: 'still', hasPreviewLUT: true },
  { id: 'kodak_portra_endura', name: 'Kodak Portra Endura', stage: 'printing', type: 'paper', use: 'still', hasPreviewLUT: true },
]);

function makeOp(id: string, x = 0.5): RetouchOp {
  return {
    id,
    enabled: true,
    mode: 'fast',
    feather: 0.25,
    protectSubject: false,
    seed: 1,
    strokes: [{ radius: 0.03, points: [[x, 0.5], [x + 0.05, 0.52]] }],
  };
}

function makeSnapshot(overrides: Partial<RecipeSnapshot> = {}): RecipeSnapshot {
  const sc = structuredClone(newSidecar());
  return {
    path: 'D:/photos/a.ARW',
    params: sc.params,
    gate: structuredClone(ALL_FEATURES),
    decode: sc.decode,
    ...overrides,
  };
}

describe('recipePrep', () => {
  beforeEach(() => {
    vi.resetAllMocks();
    packFake.profileRoots.mockResolvedValue([]);
  });

  it('keeps the process version on a prepared PV2 recipe', async () => {
    const host: RecipePrepHost = { retouchSync: vi.fn() };
    const result = await prepareSessionForRecipe(host, 'pv2', makeSnapshot({ processVersion: 2 }), { catalog, processVersions: [1, 2] });
    expect(result.processVersion).toBe(2);
  });

  it('checks the host before resolving packs or mutating the trial session', async () => {
    const host = { setProfileRoots: vi.fn(), retouchSync: vi.fn() };
    const snap = makeSnapshot({ processVersion: 2, retouch: [makeOp('one')],
      packs: { film: { id: 'org.example.film', version: '1.0.0' } } });
    packFake.profileRoots.mockResolvedValue(['C:/packs/film']);
    const options = { catalog, processVersions: [1], applyProfileRoots: true };
    await expect(prepareSessionForRecipe(host, 'trial', snap, options)).rejects.toThrow(/process version/i);
    expect(packFake.profileRoots).not.toHaveBeenCalled();
    expect(host.setProfileRoots).not.toHaveBeenCalled();
    expect(host.retouchSync).not.toHaveBeenCalled();
  });

  it('resolves profile roots, syncs retouch once per session digest, and re-syncs only when ops change', async () => {
    packFake.profileRoots.mockResolvedValue(['C:/packs/film-v1']);
    const host: RecipePrepHost = {
      retouchSync: vi.fn().mockResolvedValue({ applied_count: 1, cache_hits: 0, elapsed_ms: 4 }),
      setProfileRoots: vi.fn().mockResolvedValue(undefined),
    };
    const op1 = makeOp('r1');
    const snap = makeSnapshot({
      packs: { film: { id: 'custom-film', version: '1.0.0' } },
      retouch: [op1],
      scenePlacement: { mode: 'fit' },
    });

    const first = await prepareSessionForRecipe(host, 'trial-1', snap, {
      catalog,
      methods: ['retouch_sync', 'render_view'],
      applyProfileRoots: true,
      paramOverrides: { preview_long_edge: 800 },
    });

    expect(first.profileRoots).toEqual(['C:/packs/film-v1']);
    expect(host.setProfileRoots).toHaveBeenCalledWith(['C:/packs/film-v1']);
    expect(host.retouchSync).toHaveBeenCalledTimes(1);
    expect(first.retouchSynced).toBe(true);
    expect(first.params).toMatchObject({
      ...fullDelta(snap.params, snap.gate, catalog),
      preview_long_edge: 800,
    });
    expect(first.scenePlacement).toEqual({ mode: 'fit' });

    // Second call with identical retouch ops on the same session is idempotent.
    const second = await prepareSessionForRecipe(host, 'trial-1', snap, {
      catalog,
      methods: ['retouch_sync', 'render_view'],
    });
    expect(host.retouchSync).toHaveBeenCalledTimes(1);
    expect(second.retouchSynced).toBe(false);

    // Changing retouch ops triggers a fresh sync.
    const snap2 = makeSnapshot({ retouch: [op1, makeOp('r2', 0.2)] });
    const third = await prepareSessionForRecipe(host, 'trial-1', snap2, {
      catalog,
      methods: ['retouch_sync', 'render_view'],
    });
    expect(host.retouchSync).toHaveBeenCalledTimes(2);
    expect(third.retouchSynced).toBe(true);

    // Clearing the session allows re-syncing on a reused session handle.
    clearPreparedSession(host, 'trial-1');
    await prepareSessionForRecipe(host, 'trial-1', snap2, {
      catalog,
      methods: ['retouch_sync', 'render_view'],
    });
    expect(host.retouchSync).toHaveBeenCalledTimes(3);
  });

  it('throws a clear error when a pinned content pack cannot be resolved', async () => {
    packFake.profileRoots.mockResolvedValue([]);
    const host: RecipePrepHost = { retouchSync: vi.fn() };
    const snap = makeSnapshot({
      packs: { film: { id: 'missing-film', version: '2.0.0' } },
    });
    await expect(prepareSessionForRecipe(host, undefined, snap, { catalog })).rejects.toThrow(/missing-film/);
  });

  it('produces identical digests for equal retouch lists and empty string for no ops', () => {
    expect(retouchOpsDigest(undefined)).toBe('');
    expect(retouchOpsDigest([])).toBe('');
    const a = [makeOp('r1')];
    const b = [makeOp('r1')];
    expect(retouchOpsDigest(a)).toBe(retouchOpsDigest(b));
    expect(retouchOpsDigest(a)).not.toBe(retouchOpsDigest([makeOp('r2')]));
  });
});
