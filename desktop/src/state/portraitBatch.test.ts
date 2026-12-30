import { expect, it, vi, beforeEach } from 'vitest';
import { distinctFaces } from './locateFaces';
import { scanPortraits, applyPortraits, type PortraitRow } from './portraitBatch';
import { newSidecar } from '@shared/sidecar';

const f = vi.hoisted(() => ({
  begin: vi.fn(async () => 61), end: vi.fn(), swap: vi.fn(), load: vi.fn(),
  pending: vi.fn(() => false), set: vi.fn(), index: vi.fn(), save: vi.fn(async () => true),
}));
vi.mock('../platform', () => ({
  platform: () => ({ workspaceBegin: f.begin, workspaceEnd: f.end, portraitSwap: f.swap, sidecarLoad: f.load }),
}));
vi.mock('./session', () => ({
  sessionStore: { getState: () => ({ selection: 'unrelated' }), setState: f.set }, flushSave: f.save, hasPendingEdits: f.pending,
}));
vi.mock('./library', () => ({ indexPortraitEdits: f.index }));
beforeEach(() => { vi.clearAllMocks(); f.pending.mockReturnValue(false); });

it('does not flush a draft to scan portraits, including one queued during lease acquisition', async () => {
  f.pending.mockReturnValue(true);
  await expect(scanPortraits(['a'], {})).rejects.toThrow();
  expect(f.begin).not.toHaveBeenCalled();
  f.pending.mockReturnValue(false);
  f.begin.mockImplementationOnce(async () => { f.pending.mockReturnValue(true); return 61; });
  await expect(scanPortraits(['a'], {})).rejects.toThrow();
  expect(f.save).not.toHaveBeenCalled();
  expect(f.load).not.toHaveBeenCalled();
  expect(f.end).toHaveBeenCalledWith(61);
  expect(f.set).toHaveBeenLastCalledWith({ batchExporting: false });
});

it('keeps a second person distinct while merging adjacent YuNet detections', () => {
  const a = { x: 15, y: 20, w: 75, h: 95, score: .96 };
  const b = { ...a, x: 132 };
  expect(distinctFaces([{ ...a, x: 16, score: .81 }, a, b])).toEqual([a, b]);
});
it('cancels without writing and always releases the workspace and editing locks', async () => {
  const ctrl = new AbortController();
  ctrl.abort();
  await expect(scanPortraits(['a'], {}, undefined, ctrl.signal)).rejects.toThrow();
  expect(f.swap).not.toHaveBeenCalled();
  expect(f.end).toHaveBeenCalledWith(61);
  expect(f.set).toHaveBeenLastCalledWith({ batchExporting: false });
});
it('binds each apply and undo to the preview grant and stops on revocation', async () => {
  const item = { path: 'a', revision: 'missing', previous: null, next: newSidecar() } as PortraitRow;
  const reason = 'AGENT_ACCESS_CHANGED';
  f.swap.mockResolvedValueOnce('written-a').mockRejectedValueOnce(reason).mockRejectedValueOnce(reason);
  const action = await applyPortraits([item, { ...item, path: 'b' }, { ...item, path: 'c' }], 'first');
  expect(f.swap).toHaveBeenLastCalledWith('b', 'missing', expect.any(Object), 'first');
  expect(action.changed).toBe(1);
  expect(action.skipped).toEqual([{ path: 'b', reason }, { path: 'c', reason }]);
  const restored = await action.undo();
  expect(restored.restored).toBe(0);
  expect(restored.skipped).toEqual([{ path: 'a', reason }]);
  expect(f.swap).toHaveBeenLastCalledWith('a', 'written-a', null, 'first');
  expect(f.swap).toHaveBeenCalledTimes(3);
  expect(f.end).toHaveBeenCalledTimes(2);
});

it('only undoes successfully changed rows and skips later conflicts', async () => {
  const item = { path: 'a', revision: 'missing', previous: null, next: newSidecar() } as PortraitRow;
  f.swap.mockResolvedValueOnce('written-a').mockRejectedValueOnce(new Error('conflict')).mockRejectedValueOnce(new Error('new edit'));
  const action = await applyPortraits([item, { ...item, path: 'b' }]);
  expect(action.changed).toBe(1);
  expect(action.skipped).toEqual([{ path: 'b', reason: 'conflict' }]);
  const restored = await action.undo();
  expect(f.swap).toHaveBeenLastCalledWith('a', 'written-a', null, undefined);
  expect(f.swap).toHaveBeenCalledTimes(3);
  expect(restored.restored).toBe(0);
  expect(restored.skipped).toEqual([{ path: 'a', reason: 'new edit' }]);
});

it('keeps the confirmed row and its undo after a workspace release reply fails', async () => {
  const item = { path: 'a', revision: 'missing', previous: null, next: newSidecar() } as PortraitRow;
  f.swap.mockResolvedValueOnce('written-a').mockResolvedValueOnce('restored-a');
  f.end.mockRejectedValueOnce(new Error('release reply lost')).mockRejectedValueOnce(new Error('undo release reply lost'));
  const action = await applyPortraits([item]);
  expect(action.changed).toBe(1);
  expect(action.skipped).toEqual([]);
  expect(action.warnings.join(' ')).toContain('release reply lost');
  expect(f.set).toHaveBeenLastCalledWith({ batchExporting: false });
  const restored = await action.undo();
  expect(restored.restored).toBe(1);
  expect(restored.warnings.join(' ')).toContain('undo release reply lost');
  expect(f.swap).toHaveBeenLastCalledWith('a', 'written-a', null, undefined);
  expect(f.swap).toHaveBeenCalledTimes(2);
  expect(f.end).toHaveBeenCalledTimes(2);
});

it('preserves the original error if the operation and workspace release both fail', async () => {
  const original = new Error('could not verify draft');
  f.pending.mockReturnValueOnce(false).mockImplementationOnce(() => { throw original; });
  f.end.mockRejectedValueOnce(new Error('release reply lost'));
  await expect(applyPortraits([])).rejects.toBe(original);
  expect(f.end).toHaveBeenCalledWith(61);
  expect(f.swap).not.toHaveBeenCalled();
  expect(f.set).toHaveBeenLastCalledWith({ batchExporting: false });
});

it('does not return an applicable scan result after an unconfirmed release', async () => {
  f.end.mockRejectedValueOnce(new Error('scan release reply lost'));
  await expect(scanPortraits([], {})).rejects.toThrow('scan release reply lost');
  expect(f.swap).not.toHaveBeenCalled();
  expect(f.set).toHaveBeenLastCalledWith({ batchExporting: false });
});
