import { beforeEach, expect, it, vi } from 'vitest';
import { newPair } from '@shared/pair';
import { newSidecar } from '@shared/sidecar';
import { createSidecarPersistence } from './sidecarPersistence';

const { save, pairSave } = vi.hoisted(() => ({ save: vi.fn(), pairSave: vi.fn() }));
vi.mock('../platform', () => ({ platform: () => ({ sidecarSave: save, pairSave }) }));
vi.mock('../app/libraryActions', () => ({ notifyLibraryRecipeSaved: vi.fn() }));

function editor() {
  let state: ReturnType<Parameters<typeof createSidecarPersistence>[0]['get']> = {
    selection: 'photo', sidecar: newSidecar(), pair: null, hello: null, savedGeometry: {},
    savingEdits: false, externalEditConflict: false, lastSavedAt: null, status: '', lastError: null,
  };
  const queue = createSidecarPersistence({
    get: () => state, set: patch => { state = { ...state, ...patch }; }, canSave: () => true,
    pendingPairDecodes: new Map(), writePairDecode: vi.fn(), noteError: vi.fn(),
  });
  return {
    queue, read: () => state,
    pair() { state = { ...state, pair: newPair('/roll') }; },
    edit(y: number) {
      const sc = state.sidecar;
      state = { ...state, sidecar: { ...sc, params: { ...sc.params, yFilterShift: y } } };
      queue.scheduleSave();
    },
    reopen() {
      state = { ...state, sidecar: { ...newSidecar(), raw: { _spkRevision: 'new reader' } } };
      queue.adoptSavedSelection('photo', state.sidecar.raw, null);
    },
  };
}

function deferred() {
  let resolve!: (result: unknown) => void;
  let reject!: (err: Error) => void;
  save.mockImplementationOnce(() => new Promise((ok, fail) => { resolve = ok; reject = fail; }));
  return { complete: (token: string) => resolve({ path: 'photo', token }), fail: () => reject(new Error('EXTERNAL_EDIT_CONFLICT')) };
}

beforeEach(() => { save.mockReset(); pairSave.mockReset(); });

it('observes just one draft stamp without starting a save or sharing the write receipt', async () => {
  const { queue, edit } = editor();
  expect(queue.observePendingSave()).toBeUndefined();
  edit(1);
  const pin = queue.observePendingSave();
  expect(queue.observePendingSave()).toBe(pin);
  expect(save).not.toHaveBeenCalled();
  save.mockResolvedValueOnce({ path: 'photo', token: { stamp: 'first', other: 'private' } });
  expect(await queue.flushSave()).toBe(true);
  expect(pin).toStrictEqual({ stamp: 'first' });
  expect(queue.observePendingSave()).toBeUndefined();
  for (const value of [2, 1]) {
    edit(value);
    save.mockResolvedValueOnce({ path: 'photo', token: { stamp: 'later-' + value } });
    expect(await queue.flushSave()).toBe(true);
  }
  expect(pin).toStrictEqual({ stamp: 'first' });
  expect(save).toHaveBeenCalledTimes(3);
});

it.each(['supersede', 'reopen', 'conflict', 'normal'])('binds a pin during an in-flight save (%s)', async action => {
  const { queue, edit, reopen } = editor();
  let finish!: (value: unknown) => void;
  save.mockImplementationOnce(() => new Promise(done => { finish = done; }));
  edit(1);
  const first = queue.flushSave();
  await Promise.resolve();
  expect(save).toHaveBeenCalledTimes(1);
  const pin = queue.observePendingSave();
  if (action === 'reopen') reopen();
  if (action === 'conflict') queue.markExternalConflict();
  if (action === 'supersede') {
    edit(2);
    save.mockResolvedValueOnce({ path: 'photo', token: { stamp: 'second' } });
  }
  const newer = action === 'supersede' ? queue.observePendingSave() : undefined;
  finish({ path: 'photo', token: { stamp: 'first' } });
  expect(await first).toBe(action === 'normal' || action === 'supersede');
  expect(pin).toEqual(action === 'normal' ? { stamp: 'first' } : {});
  if (action === 'supersede') expect(newer).toEqual({ stamp: 'second' });
});

it('chains the first receipt to a newer edit, without rebasing the old payload', async () => {
  const { queue, edit, read } = editor(), first = deferred();
  save.mockResolvedValueOnce({ path: 'photo', token: 'second' });
  edit(0.1);
  const writing = queue.flushSave();
  await Promise.resolve();
  edit(0.2);
  expect(queue.flushSave()).toBe(writing);
  first.complete('first');
  expect(await writing).toBe(true);
  expect(save.mock.calls.map(([, doc]) => [doc._spkRevision, doc.params.yFilterShift])).toEqual([[undefined, 0.1], ['first', 0.2]]);
  expect(read().sidecar.params.yFilterShift).toBe(0.2);
  expect(read().sidecar.raw._spkRevision).toBe('second');
  expect(queue.hasPendingWrites).toBe(false);
});

it.each(['success', 'failure'])('ignores a late %s after reopening the same path', async outcome => {
  const { queue, edit, read, reopen } = editor(), first = deferred(), second = deferred();
  edit(1);
  const retired = queue.flushSave();
  await Promise.resolve();
  reopen();
  edit(2);
  const current = queue.flushSave();
  await Promise.resolve();
  const untouched = read();
  if (outcome === 'success') first.complete('old receipt'); else first.fail();
  expect(await retired).toBe(false);
  expect(read()).toBe(untouched);
  expect(read().savingEdits).toBe(true);
  expect(queue.activeWrite).toBe(current);
  expect(save.mock.calls[1]![1]._spkRevision).toBe('new reader');
  second.complete('new receipt');
  expect(await current).toBe(true);
  expect(read().sidecar.raw._spkRevision).toBe('new receipt');
  expect(read().savingEdits).toBe(false);
});

it('checks ownership again at the pair document and continues with the joint receipt', async () => {
  const { queue, read, edit, pair } = editor();
  pair();
  save.mockResolvedValueOnce({ path: 'record', token: 'record1' })
    .mockResolvedValueOnce({ path: 'record', token: 'record2' });
  pairSave.mockResolvedValueOnce({ token: 'pair1' });
  edit(1);
  expect(await queue.flushSave()).toBe(true);
  expect(pairSave).toHaveBeenCalledWith('photo', expect.anything(), 'record1');
  expect(read().sidecar.raw._spkRevision).toBe('pair1');
  edit(2);
  expect(await queue.flushSave()).toBe(true);
  expect(save.mock.calls[1]![1]._spkRevision).toBe('pair1');
  expect(pairSave).toHaveBeenCalledTimes(1);
});

it('keeps the draft and stops if a competing pair writer won after the sidecar receipt', async () => {
  const { queue, read, edit, pair } = editor();
  pair();
  save.mockResolvedValueOnce({ path: 'record', token: 'stale' });
  pairSave.mockRejectedValueOnce(new Error('EXTERNAL_EDIT_CONFLICT'));
  edit(1);
  expect(await queue.flushSave()).toBe(false);
  expect(read().externalEditConflict).toBe(true);
  expect(read().pair?.folder).toBe('/roll');
  expect(read().sidecar.params.yFilterShift).toBe(1);
  expect(read().lastSavedAt).toBeNull();
  expect(await queue.flushSave()).toBe(false);
  expect(pairSave).toHaveBeenCalledTimes(1);
  expect(save).toHaveBeenCalledTimes(1);
});
