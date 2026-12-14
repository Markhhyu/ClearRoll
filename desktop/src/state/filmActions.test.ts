import { describe, expect, it } from 'vitest';
import { BUILTIN_FILM_PRESETS } from '@shared/presets';
import { ALL_FEATURES } from '@shared/params';
import type { HalfFramePair } from '@shared/pair';
import { newSidecar } from '@shared/sidecar';
import type { StockCatalog } from '@shared/stocks';
import type { FilmActionState } from './filmActions';
import { createFilmActions } from './filmActions';

function harness(over: Partial<FilmActionState> = {}) {
  let state: FilmActionState = {
    sidecar: newSidecar(), pair: null, pairLayer: 'film', selection: '/a.ARW',
    batchExporting: false, gate: ALL_FEATURES, showingOriginal: false, comparing: false,
    catalog: { isPositive: () => false, canPrint: () => true } as unknown as StockCatalog,
    ...over,
  };
  const calls = { undo: 0, save: 0, print: 0, discard: 0, reset: 0 };
  const updates: unknown[] = [];
  const actions = createFilmActions({
    get: () => state,
    set: (partial) => { state = { ...state, ...partial }; },
    pushUndo: () => { calls.undo++; },
    scheduleSave: () => { calls.save++; },
    requestPrint: () => { calls.print++; },
    filmStageParams: (p) => p,
    derivedFilmFormat: () => 36,
    edgeTransition: (sidecar, params) => ({ ...sidecar, params }),
    resolveCurrentFilmEdge: () => {},
    discardModePreview: () => { calls.discard++; },
    resetUndoCoalescing: () => { calls.reset++; },
    updatePair: (fn, opts) => {
      state = { ...state, pair: fn(state.pair!),
        ...(opts?.params ? { sidecar: { ...state.sidecar, params: opts.params } } : {}) };
      updates.push(opts);
    },
    cameraExposureBaseline: () => null,
  });
  return { actions, calls, updates, state: () => state };
}

describe('film actions', () => {
  it('writes a parameter through the door: undo, save and one render', () => {
    const h = harness();
    h.actions.setParams((p) => ({ ...p, exposureCompensationEV: 1 }));
    expect(h.state().sidecar.params.exposureCompensationEV).toBe(1);
    expect(h.calls).toMatchObject({ undo: 1, save: 1, print: 1 });
  });

  it('commits a curated look and exits bypass with one undo, save and render', () => {
    const h = harness({ sidecar: { ...newSidecar(), noFilm: true } });
    h.actions.selectFilmLook(BUILTIN_FILM_PRESETS[0]!);
    expect(h.state().sidecar).toMatchObject({ noFilm: false, curatedLookId: BUILTIN_FILM_PRESETS[0]!.id });
    expect(h.calls).toMatchObject({ undo: 1, save: 1, print: 1, discard: 1 });
  });

  it('is a no-op while a batch owns the frame', () => {
    const h = harness({ batchExporting: true });
    h.actions.selectFilmLook(BUILTIN_FILM_PRESETS[0]!);
    h.actions.setParams((p) => ({ ...p, exposureCompensationEV: 1 }));
    expect(h.state().sidecar.params.exposureCompensationEV).toBe(0);
    expect(h.calls.undo).toBe(0);
  });

  it('exits film bypass as one undo step and discards the mode preview', () => {
    const sidecar = { ...newSidecar(), noFilm: true };
    const h = harness({ sidecar, gate: { ...ALL_FEATURES, noFilm: true } });
    h.actions.toggleNoFilm();
    expect(h.state().sidecar.noFilm).toBe(false);
    expect(h.calls).toMatchObject({ undo: 1, save: 1, print: 1, discard: 1, reset: 1 });
  });

  it('refuses a print stock the catalog cannot print', () => {
    const h = harness({ catalog: { isPositive: () => true, canPrint: () => true } as unknown as StockCatalog });
    h.actions.selectPrintStock('kodak_portra_endura');
    expect(h.state().sidecar.params.printStock).toBe(newSidecar().params.printStock);
    expect(h.calls.undo).toBe(0);
  });

  it('writes the focused hole exposure through the pair update', () => {
    const sidecar = newSidecar();
    const hole = { path: '/pair/a.ARW', decode: sidecar.decode, adjustments: sidecar.adjustments, exposureEV: 0, exposureBaselineEV: 0, autoExposure: false };
    const pair = { left: hole, right: null, onStrip: true } as unknown as HalfFramePair;
    const h = harness({ sidecar, pair, pairLayer: 'left' });
    h.actions.setCamera((p) => ({ ...p, exposureCompensationEV: 2 }), true);
    expect((h.state().pair as unknown as { left: { exposureEV: number } }).left.exposureEV).toBe(2);
    expect(h.updates).toHaveLength(1);
  });
});
