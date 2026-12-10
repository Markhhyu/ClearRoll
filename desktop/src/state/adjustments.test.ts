import { describe, expect, it } from 'vitest';
import { ADJUSTMENTS_DEFAULT } from '@shared/adjustments';
import { newHole, newPair } from '@shared/pair';
import { newSidecar } from '@shared/sidecar';
import { createAdjustmentActions, type AdjustmentActionState } from './adjustments';

function harness(over: Partial<AdjustmentActionState> = {}) {
  let state: AdjustmentActionState = {
    sidecar: newSidecar(), pair: null, pairLayer: 'film', batchExporting: false,
    canvasPx: { width: 800, height: 600 }, ...over,
  };
  const calls = { undo: 0, save: 0, localFull: 0, prints: [] as { full?: boolean; longEdge?: number }[] };
  const actions = createAdjustmentActions({
    get: () => state,
    set: (partial) => { state = { ...state, ...partial }; },
    pushUndo: () => { calls.undo++; },
    scheduleSave: () => { calls.save++; },
    hostViews: () => true,
    scheduleLocalFull: () => { calls.localFull++; },
    requestPrint: (opts) => { calls.prints.push(opts ?? {}); },
    updatePair: (fn) => { state = { ...state, pair: fn(state.pair!) }; },
  });
  return { actions, calls, state: () => state };
}

describe('adjustment actions', () => {
  it('writes a grade with undo, save and one full render', () => {
    const h = harness();
    h.actions.setAdjustments((a) => ({ ...a, exposure: 1 }));
    expect(h.state().sidecar.adjustments.exposure).toBe(1);
    expect(h.calls).toMatchObject({ undo: 1, save: 1 });
    expect(h.calls.prints).toEqual([{ full: true, longEdge: undefined }]);
  });

  it('coalesces a gesture and caps a local frame to the canvas', () => {
    const h = harness();
    h.actions.setAdjustments((a) => ({ ...a, exposure: 1 }), { coalesce: true, full: false });
    expect(h.calls.undo).toBe(0);
    expect(h.calls.prints[0]?.full).toBe(false);
    expect(h.calls.prints[0]?.longEdge).toBe(800);
    expect(h.calls.localFull).toBe(1);
  });

  it('routes a hole grade through the pair door', () => {
    const pair = newPair('/roll'); pair.left = newHole('/a.ARW');
    const h = harness({ pair, pairLayer: 'left' });
    h.actions.setAdjustments((a) => ({ ...a, exposure: 0.5 }));
    expect((h.state().pair?.left as unknown as { adjustments: { exposure: number } }).adjustments.exposure).toBe(0.5);
    expect(h.state().sidecar.adjustments.exposure).toBe(ADJUSTMENTS_DEFAULT.exposure);
  });

  it('resets every grade to the default', () => {
    const h = harness();
    h.actions.setAdjustments((a) => ({ ...a, exposure: 1 }));
    h.actions.resetAdjustments();
    expect(h.state().sidecar.adjustments).toEqual(ADJUSTMENTS_DEFAULT);
  });

  it('skips host render scheduling for UI-only tool updates when render is false', () => {
    const h = harness();
    h.actions.setAdjustments((a) => ({ ...a, exposure: 0.25 }), { coalesce: true, render: false });
    expect(h.state().sidecar.adjustments.exposure).toBe(0.25);
    expect(h.calls.undo).toBe(0);
    expect(h.calls.save).toBe(1);
    expect(h.calls.prints).toEqual([]);
    expect(h.calls.localFull).toBe(0);
  });

  it('blocks adjustment mutations while batchExporting is active (Trap 34)', () => {
    const h = harness({ batchExporting: true });
    h.actions.setAdjustments((a) => ({ ...a, exposure: 1.5 }));
    expect(h.state().sidecar.adjustments.exposure).toBe(ADJUSTMENTS_DEFAULT.exposure);
    expect(h.calls.undo).toBe(0);
    expect(h.calls.save).toBe(0);
    expect(h.calls.prints).toEqual([]);
  });
});