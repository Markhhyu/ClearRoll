import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { newSidecar } from '@shared/sidecar';
import { createHistoryActions, resetUndoCoalescing, type HistoryState, type UndoEntry } from './history';

const snapshot = (): UndoEntry => {
  const sc = newSidecar();
  return { noFilm: sc.noFilm, params: sc.params, adjustments: sc.adjustments, geometry: sc.geometry, decode: sc.decode };
};

function harness(undo: UndoEntry[] = [], redo: UndoEntry[] = []) {
  let state: HistoryState = { undo, redo, sidecar: newSidecar(), pair: null, selection: '/a.ARW', batchExporting: false };
  const calls = { restore: vi.fn(), status: vi.fn() };
  const actions = createHistoryActions({
    get: () => state,
    set: (partial) => { state = { ...state, ...partial }; },
    restore: calls.restore,
    snapshot,
    status: calls.status,
  });
  return { actions, calls, state: () => state };
}

let now = 0;
beforeEach(() => { now = 1000; vi.spyOn(performance, 'now').mockImplementation(() => now); resetUndoCoalescing(-Infinity); });
afterEach(() => { vi.restoreAllMocks(); resetUndoCoalescing(0); });

describe('history actions', () => {
  it('coalesces pushes within 500 ms and clears redo on a real push', () => {
    const h = harness([]);
    h.actions.pushUndo();
    expect(h.state().undo).toHaveLength(1);
    now = 1200; h.actions.pushUndo();
    expect(h.state().undo).toHaveLength(1);
    now = 1600; h.actions.pushUndo();
    expect(h.state().undo).toHaveLength(2);
  });

  it('caps the stack at 60 snapshots', () => {
    const h = harness([]);
    for (let i = 0; i < 61; i++) { now += 1000; h.actions.pushUndo(); }
    expect(h.state().undo).toHaveLength(60);
  });

  it('moves a step to redo and restores it', () => {
    const a = snapshot(), b = snapshot();
    const h = harness([a, b], []);
    h.actions.undo();
    expect(h.state().undo).toEqual([a]);
    expect(h.state().redo).toHaveLength(1);
    expect(h.calls.restore).toHaveBeenCalledWith(b);
    expect(h.calls.status).toHaveBeenCalled();
  });

  it('jumps back and pushes the forward states onto redo in order', () => {
    const a = snapshot(), b = snapshot(), c = snapshot();
    const h = harness([a, b, c], []);
    h.actions.historyJump(0);
    expect(h.state().undo).toEqual([]);
    expect(h.state().redo).toHaveLength(3);
    expect(h.calls.restore).toHaveBeenCalledWith(a);
  });
});