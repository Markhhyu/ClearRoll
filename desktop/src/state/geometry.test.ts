import { describe, expect, it } from 'vitest';
import { ALL_FEATURES } from '@shared/params';
import { GEOMETRY_DEFAULT } from '@shared/geometry';
import { newSidecar } from '@shared/sidecar';
import { createGeometryActions, startCrop, toolGeometry, type GeometryActionState } from './geometry';

function harness(over: Partial<GeometryActionState> = {}, hostViews = true) {
  let state: GeometryActionState = {
    sidecar: newSidecar(), pair: null, nativeSize: null, nativeSizePending: false, retouchActive: false, gate: ALL_FEATURES,
    selection: '/a.ARW', savedGeometry: {}, tool: 'select', batchExporting: false,
    cropSnapshot: null, autoLevelStatus: { phase: 'idle' },
    ...over,
  };
  const calls = { undo: 0, save: 0, print: 0, resolve: 0, recompute: 0, tool: '' };
  const actions = createGeometryActions({
    get: () => state,
    set: (partial) => { state = { ...state, ...partial }; },
    pushUndo: () => { calls.undo++; },
    scheduleSave: () => { calls.save++; },
    requestPrint: () => { calls.print++; },
    recomputeFilmFormat: () => { calls.recompute++; },
    resolveCurrentFilmEdge: () => { calls.resolve++; },
    hostViews: () => hostViews,
    setTool: (tool) => { calls.tool = tool; },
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

  it('resets the crop and leaves crop mode', () => {
    const h = harness({
      sidecar: { ...newSidecar(), geometry: { ...GEOMETRY_DEFAULT, crop } },
      savedGeometry: { '/a.ARW': { ...GEOMETRY_DEFAULT, crop } },
    });
    h.actions.resetCrop();
    expect(h.state().sidecar.geometry).toEqual(GEOMETRY_DEFAULT);
    expect(h.state().savedGeometry['/a.ARW']).toEqual(GEOMETRY_DEFAULT);
  });

  it('discards the draft without ever changing saved geometry, derived values or history', () => {
    const snapshot = { ...GEOMETRY_DEFAULT, quarterTurns: 1 };
    const h = harness({ tool: 'crop', cropSnapshot: startCrop(snapshot), sidecar: { ...newSidecar(), geometry: snapshot },
      savedGeometry: { '/a.ARW': snapshot } });
    h.actions.setGeometry(g => ({ ...g, crop }));
    expect(toolGeometry(h.state()).crop).toEqual(crop);
    h.actions.cancelCrop();
    expect(h.state().sidecar.geometry).toEqual(snapshot);
    expect(h.state().savedGeometry['/a.ARW']).toEqual(snapshot);
    expect(h.state().cropSnapshot).toBeNull();
    expect(h.calls).toMatchObject({ undo: 0, resolve: 0, recompute: 0, save: 0, tool: 'select' });
  });

  it('commits crop mode without touching the geometry', () => {
    const h = harness({ tool: 'crop' });
    h.actions.applyCrop();
    expect(h.state().autoLevelStatus).toEqual({ phase: 'idle' });
    expect(h.calls.tool).toBe('select');
    expect(h.state().sidecar.geometry).toEqual(GEOMETRY_DEFAULT);
  });

  it('blocks geometry edits and crop transitions while batchExporting is active (Trap 34)', () => {
    const snapshot = { ...GEOMETRY_DEFAULT, quarterTurns: 1 };
    const h = harness({ batchExporting: true, tool: 'crop', cropSnapshot: startCrop(snapshot) });
    h.actions.setGeometry((g) => ({ ...g, crop }));
    h.actions.applyCrop();
    h.actions.cancelCrop();
    h.actions.resetCropToOriginal();
    expect(h.state().sidecar.geometry).toEqual(GEOMETRY_DEFAULT);
    expect(h.calls.undo).toBe(0);
    expect(h.calls.save).toBe(0);
    expect(h.calls.tool).toBe('');
  });
});
