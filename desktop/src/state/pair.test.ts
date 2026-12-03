import { describe, expect, it } from 'vitest';
import { newSidecar } from '@shared/sidecar';
import { newHole, newPair } from '@shared/pair';
import { createPairActions, type PairActionState } from './pair';

function harness(over: Partial<PairActionState> = {}) {
  const pair = newPair('/roll');
  pair.left = newHole('/a.ARW');
  let state: PairActionState = { pair, sidecar: newSidecar(), batchExporting: false, ...over };
  const calls = { undo: 0, step: 0, resolve: 0, save: 0, stale: 0, prints: [] as boolean[] };
  const actions = createPairActions({
    get: () => state,
    set: (partial) => { state = { ...state, ...partial }; },
    pushUndo: () => { calls.undo++; },
    resetUndoCoalescing: () => { calls.step++; },
    resolveCurrentFilmEdge: () => { calls.resolve++; },
    scheduleSave: () => { calls.save++; },
    markStale: () => { calls.stale++; },
    requestPrint: (defer) => { calls.prints.push(defer); },
  });
  return { actions, calls, state: () => state };
}

describe('pair edit door', () => {
  it('writes a hole edit and asks for one render', () => {
    const h = harness();
    h.actions.updatePair((p) => ({ ...p, left: { ...p.left!, exposureEV: 1 } }));
    expect(h.state().pair?.left?.exposureEV).toBe(1);
    expect(h.state().sidecar.state).toBe('stale');
    expect(h.calls).toMatchObject({ undo: 1, resolve: 1, save: 1, stale: 1 });
    expect(h.calls.prints).toEqual([false]);
  });

  it('is a no-op without a pair or during a batch', () => {
    const none = harness({ pair: null });
    none.actions.updatePair((p) => p);
    expect(none.calls.undo).toBe(0);
    const batch = harness({ batchExporting: true });
    batch.actions.updatePair((p) => ({ ...p, left: { ...p.left!, exposureEV: 1 } }));
    expect(batch.calls.undo).toBe(0);
  });

  it('drops the coalescing window on a step and keeps it for a gesture', () => {
    const h = harness();
    h.actions.updatePair((p) => ({ ...p, left: { ...p.left!, exposureEV: 2 } }), { step: true });
    expect(h.calls.step).toBe(1);
    const g = harness();
    g.actions.updatePair((p) => ({ ...p, left: { ...p.left!, exposureEV: 2 } }), { coalesce: true, defer: true });
    expect(g.calls.undo).toBe(0);
    expect(g.calls.prints).toEqual([true]);
  });

  it('carries the film params alongside the hole edit', () => {
    const h = harness();
    const params = { ...h.state().sidecar.params, printBrightnessStops: 0.5 };
    h.actions.updatePair((p) => p, { params });
    expect(h.state().sidecar.params.printBrightnessStops).toBe(0.5);
    expect(h.calls.stale).toBe(1);
  });
});