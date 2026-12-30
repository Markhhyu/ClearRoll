import { describe, expect, it } from 'vitest';
import { BUILTIN_FILM_PRESETS } from '@shared/presets';
import { ALL_FEATURES, SCENE_LATITUDE_DEFAULT } from '@shared/params';
import type { HalfFramePair } from '@shared/pair';
import { newSidecar } from '@shared/sidecar';
import type { StockCatalog } from '@shared/stocks';
import type { FilmActionState } from './filmActions';
import { createFilmActions } from './filmActions';
import { LATITUDE_INITIAL } from './latitude';

function harness(over: Partial<FilmActionState> = {}) {
  let state: FilmActionState = {
    ...LATITUDE_INITIAL,
    engineSession: 's1', undo: [], redo: [],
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
  const crossed = { ...SCENE_LATITUDE_DEFAULT, active: true, highlightRoom: 1, shadowRoom: 1, highlightKnee: 0, shadowKnee: 1 };

  it('checks the primary wire placement even when the right hole is focused', () => {
    const h = harness();
    const before = h.state().sidecar;
    h.actions.setParams((p) => ({ ...p, placementIsRight: true, sceneLatitudeOther: crossed }));
    expect(h.state().latitude.refusal?.code).toBe('knees_cross');
    expect(h.state().sidecar).toBe(before);
    expect(h.calls).toMatchObject({ undo: 0, save: 0, print: 0 });
  });

  it('preserves inactive settings, single-ended curves and a valid gap', () => {
    for (const sceneLatitude of [{ ...crossed, active: false }, { ...crossed, highlightRoom: 0 },
      { ...crossed, shadowRoom: 0 }, { ...crossed, shadowKnee: -1 }]) {
      const h = harness();
      h.actions.setParams((p) => ({ ...p, sceneLatitude }));
      expect(h.state().sidecar.params.sceneLatitude).toEqual(sceneLatitude);
      expect(h.calls).toMatchObject({ undo: 1, save: 1, print: 1 });
    }
  });

  it('keeps a dormant curve while placement is unavailable and checks it when re-enabled', () => {
    const unsupported = harness({ gate: { ...ALL_FEATURES, sceneLatitude: false } });
    unsupported.actions.setParams((p) => ({ ...p, sceneLatitude: crossed }));
    expect(unsupported.state().sidecar.params.sceneLatitude).toEqual(crossed);
    const noDi = harness({ gate: { ...ALL_FEATURES, digitalIntermediate: false } });
    noDi.actions.setParams((p) => ({ ...p, digitalIntermediate: true, sceneLatitude: crossed }));
    expect(noDi.state().latitude.refusal?.code).toBe('knees_cross');
    const h = harness();
    h.actions.setParams((p) => ({ ...p, digitalIntermediate: true, scanFilm: false, sceneLatitude: crossed }));
    expect(h.state().sidecar.params.sceneLatitude).toEqual(crossed);
    h.actions.setParams((p) => ({ ...p, scanFilm: true }));
    expect(h.state().sidecar.params.scanFilm).toBe(false);
    expect(h.calls).toMatchObject({ undo: 1, save: 1, print: 1 });
  });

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

  it.each([false, true])('never partially resets a blocked camera section (paired %s)', paired => {
    const sidecar = newSidecar();
    Object.assign(sidecar.params, { cameraSsfProfile: 'sony_a7m4', exposureBaselineEV: 1, sceneLatitudeOther: crossed, placementIsRight: true });
    const hole = { path: '/a.NEF', exposureEV: 0, exposureBaselineEV: 1, autoExposure: false };
    const pair = paired ? { left: hole, right: null } as unknown as HalfFramePair : null;
    for (const batchExporting of [false, true]) {
      const h = harness({ sidecar, pair, pairLayer: 'left', batchExporting });
      h.actions.resetCameraExposure('section');
      expect(h.state().sidecar).toBe(sidecar);
      expect(h.state().pair).toBe(pair);
      expect(h.updates).toHaveLength(0);
      expect(h.calls).toMatchObject({ undo: 0, save: 0, print: 0 });
      if (!batchExporting) expect(h.state().latitude.refusal?.code).toBe('knees_cross');
    }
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
