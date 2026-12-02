import { describe, expect, it } from 'vitest';
import { ALL_FEATURES } from '@shared/params';
import { newSidecar } from '@shared/sidecar';
import { createGeometryActions, type GeometryActionState } from './geometry';

function harness(over: Partial<GeometryActionState> = {}, hostViews = true) {
  let state: GeometryActionState = {
    sidecar: newSidecar(), pair: null, nativeSize: null, gate: ALL_FEATURES,
    selection: '/a.ARW', savedGeometry: {}, tool: 'select', batchExporting: false,
    ...over,
  };
  const calls = { undo: 0, save: 0, print: 0, resolve: 0, recompute: 0 };
  const actions = createGeometryActions({
    get: () => state,
    set: (partial) => { state = { ...state, ...partial }; },
    pushUndo: () => { calls.undo++; },
    scheduleSave: () => { calls.save++; },
    requestPrint: () => { calls.print++; },
    recomputeFilmFormat: () => { calls.recompute++; },
    resolveCurrentFilmEdge: () => { calls.resolve++; },
    hostViews: () => hostViews,
  });
  return { actions, calls, state: () => state };
}

const crop = { x: 0.1, y: 0.2, width: 0.5, height: 0.6 };

describe('geometry actions', () => {
  it('commits a crop with one undo, the saved geometry and one render', () => {
    const h = harness();
    h.actions.setGeometry((g) => ({ ...g, crop }));
    expect(h.state().sidecar.geometry.crop).toEqual(crop);
    expect(h.state().savedGeometry['/a.ARW']?.crop).toEqual(crop);
    expect(h.calls).toMatchObject({ undo: 1, save: 1, resolve: 1, print: 1 });
  });

  it('does not push undo for a coalesced gesture', () => {
    const h = harness();
    h.actions.setGeometry((g) => ({ ...g, crop }), { coalesce: true });
    expect(h.calls.undo).toBe(0);
    expect(h.calls.save).toBe(1);
  });

  it('ignores a pair and an unchanged geometry', () => {
    const pair = harness({ pair: {} as GeometryActionState['pair'] });
    pair.actions.setGeometry((g) => ({ ...g, crop }));
    expect(pair.calls.undo).toBe(0);
    const same = harness();
    same.actions.setGeometry((g) => g);
    expect(same.calls.undo).toBe(0);
    expect(same.calls.save).toBe(0);
  });

  it('saves geometry without a render when the host has no view methods', () => {
    const h = harness({}, false);
    h.actions.setGeometry((g) => ({ ...g, crop }));
    expect(h.calls.save).toBe(1);
    expect(h.calls.print).toBe(0);
  });
});