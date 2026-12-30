import { beforeEach, describe, expect, it, vi } from 'vitest';
import { decodeSidecar, newSidecar, type Sidecar } from '@shared/sidecar';
import { readForEditor, registerSelectionReader } from '../app/selection';
import { createClipboardActions, type ClipboardState } from './clipboard';

const io = vi.hoisted(() => ({
  confirm: vi.fn<() => Promise<boolean>>(),
  load: vi.fn<(path: string) => Promise<unknown>>(),
  snapshot: vi.fn(),
  save: vi.fn<(path: string, data: unknown) => Promise<string>>(),
}));
vi.mock('../platform', () => ({
  baseName: (path: string) => path.split('/').pop(),
  platform: () => ({ confirm: io.confirm, sidecarLoad: io.load, sidecarSave: io.save,
    sidecarSnapshot: io.snapshot.getMockImplementation() ? io.snapshot : undefined }),
}));

function deferredRead() {
  let finish!: (value: unknown) => void;
  const pending = new Promise<unknown>((resolve) => { finish = resolve; });
  io.load.mockReturnValueOnce(pending);
  return finish;
}

function edit(exposure: number) {
  const sidecar = newSidecar();
  sidecar.adjustments = { ...sidecar.adjustments, exposure };
  return sidecar;
}

function editor(draft = false) {
  const clipboard: ClipboardState = {
    clipboardGroups: ['postGrade'],
    clipboard: { groups: ['postGrade'], settings: edit(2), sourceName: 'source' },
  };
  let state = {
    ...clipboard, selection: 'a', picked: ['a', 'b'], sidecar: edit(1),
    pair: null, batchExporting: false, stalePacks: [], status: '',
  };
  const saved: string[] = [];
  const pushUndo = vi.fn();
  const actions = createClipboardActions({
    get: () => state,
    set: (patch) => { state = { ...state, ...patch }; },
    newEditorSidecar: () => newSidecar(), filmStageSidecar: (s: Sidecar) => s,
    hasDraft: () => draft, processVersions: () => [1, 2], pushUndo, resetUndoCoalescing: vi.fn(),
    scheduleSave: () => { saved.push(state.selection); },
    requestPrint: vi.fn(), scheduleRedecode: vi.fn(),
  });
  return {
    ...actions, pushUndo, saved, current: () => state,
    select(path: string) {
      state = { ...state, picked: [path], selection: path, sidecar: edit(-1), status: 'Opening ' + path };
    },
  };
}

beforeEach(() => {
  registerSelectionReader(() => null);
  io.confirm.mockReset().mockResolvedValue(false);
  io.snapshot.mockReset();
  io.load.mockReset().mockResolvedValue(null);
  io.save.mockReset().mockResolvedValue('ok');
});

describe('editor batch settings', () => {
  it('pastes the live edit before waiting for disk and never pastes into a later selection', async () => {
    const e = editor();
    const finish = deferredRead();
    const done = e.pasteSettings();
    const original = e.current().sidecar;
    e.select('unrelated');
    finish(null);
    await done;
    expect(e.current().sidecar.adjustments.exposure).toBe(-1);
    expect(e.current().status).toBe('Opening unrelated');
    expect(original.adjustments.exposure).toBe(2);
    expect(e.pushUndo).toHaveBeenCalledTimes(1);
    expect(e.saved).toEqual(['a']);
    expect(io.save).not.toHaveBeenCalled();
  });

  for (const action of ['pasteSettings', 'syncSettings'] as const) {
    it(action + ' skips a target opened during its read or before its turn', async () => {
      for (const path of ['b', 'c']) {
        io.load.mockClear();
        io.save.mockClear();
        const e = editor();
        e.current().picked.push('c');
        const finish = deferredRead();
        const done = e[action]();
        e.select(path);
        finish(null);
        await done;
        expect(io.save).not.toHaveBeenCalled();
        if (path === 'c') expect(io.load).not.toHaveBeenCalledWith('c');
        expect(e.current().sidecar.adjustments.exposure).toBe(-1);
        expect(e.current().status).toBe('Opening ' + path);
      }
    });

    it(action + ' preserves failed reads, continues past write failures and reports partial success', async () => {
      const e = editor();
      e.current().picked = ['/photos/b.raw', 'c', 'd', 'd'];
      io.load.mockRejectedValueOnce(new Error('cannot read'));
      io.save.mockRejectedValueOnce(new Error('revision conflict'));
      await e[action]();
      expect(io.save.mock.calls.map(([p]) => p)).toEqual(['c', 'd']);
      expect(e.current().status).toContain('1');
      expect(e.current().status).toContain('2');
      expect(e.current().status).toContain('b.raw');
      expect(e.current().status).not.toContain('/photos');
      expect(e.saved).toEqual([]);
    });
  }

  it.each(['syncSettings', 'pasteSettings'] as const)('%s requires an explicit draft choice and a stable scope', async action => {
    const e = editor(true);
    e.copySettings();
    e.current().picked = ['b'];
    await e[action]();
    expect(io.confirm).toHaveBeenCalledOnce();
    expect(io.load).not.toHaveBeenCalled();
    io.confirm.mockImplementationOnce(async () => { e.current().picked = ['c']; return true; });
    await e[action]();
    expect(io.save).not.toHaveBeenCalled();
    expect(e.current().status).toBeTruthy();
    io.confirm.mockResolvedValueOnce(true);
    await e[action]();
    expect(io.save).toHaveBeenCalledTimes(1);
    expect(io.save.mock.calls[0]?.[0]).toBe('c');
  });

  it.each(['syncSettings', 'pasteSettings'] as const)('%s binds a new recipe to the original photo before saving', async action => {
    const e = editor();
    e.copySettings();
    e.current().picked = ['b'];
    const token = { stamp: 'original-file', base: 'missing', key: 'b' };
    io.snapshot.mockResolvedValue({ raw: null, token });
    await e[action]();
    expect(io.snapshot).toHaveBeenCalledExactlyOnceWith('b', 'edit');
    expect(io.save).toHaveBeenCalledExactlyOnceWith('b', expect.objectContaining({ _spkRevision: token }));
    expect(io.load).not.toHaveBeenCalled();
  });

  it('stops on a new source edit, even when the photo and target list are unchanged', async () => {
    const e = editor();
    const finish = deferredRead();
    const done = e.syncSettings();
    e.current().sidecar = edit(-0.5);
    finish(null);
    await done;
    expect(io.save).not.toHaveBeenCalled();
    expect(e.current().status).toBeTruthy();
  });

  it('does not transfer a missing pinned material or keep an older clip after invalid copy', async () => {
    const e = editor();
    e.current().sidecar.packs = { film: { id: 'example.missing', version: '3' } };
    await e.syncSettings(['filmAndPaper']);
    expect(io.save).not.toHaveBeenCalled();
    expect(e.current().status).toBeTruthy();
    e.current().sidecar.raw.activeVariantId = 'gone';
    e.copySettings();
    expect(e.current().clipboard).toBeNull();
  });

  it('does not commit while the editor reads the next frame before publishing its selection', async () => {
    const e = editor();
    const finish = deferredRead();
    const done = e.syncSettings();
    registerSelectionReader(() => 'a', undefined, () => 'b');
    finish(null);
    await done;
    expect(io.save).not.toHaveBeenCalled();
    expect(e.current().status).toContain('b');
  });

  it.each([true, false])('waits for a dispatched write before reading the editor baseline (success %s)', async success => {
    const e = editor();
    let settle!: () => void;
    let dispatch!: () => void;
    const sent = new Promise<void>(resolve => { dispatch = resolve; });
    io.save.mockImplementationOnce(() => new Promise<string>((resolve, reject) => {
      settle = () => success ? resolve('ok') : reject(new Error('conflict'));
      dispatch();
    }));
    const done = e.syncSettings();
    await sent;
    const load = vi.fn(async () => 'surviving revision');
    const read = readForEditor('b', load);
    await Promise.resolve();
    expect(load).not.toHaveBeenCalled();
    settle();
    await done;
    expect(await read).toBe('surviving revision');
    expect(load).toHaveBeenCalledOnce();
  });

  it('does not route unknown unselected local edits through the live serializer', async () => {
    const e = editor();
    const raw = { adjustments: { exposure: 1, local: [{ kind: 'future-mask', opacity: 4 }] } };
    e.current().sidecar = decodeSidecar(structuredClone(raw));
    e.current().picked = ['a'];
    await e.pasteSettings();
    expect(e.current().sidecar.raw).toEqual(raw);
    expect(e.current().sidecar.adjustments.exposure).toBe(1);
    expect(e.pushUndo).not.toHaveBeenCalled();
    expect(e.saved).toEqual([]);
    expect(e.current().status).toContain('a');
  });

  it('cancels the pending sync when the selected settings groups change', async () => {
    const e = editor();
    const finish = deferredRead();
    const done = e.syncSettings();
    e.current().clipboardGroups = ['geometry'];
    finish(null);
    await done;
    expect(io.save).not.toHaveBeenCalled();
    expect(e.current().status).toBeTruthy();
  });

  it('does not save a pending sync target after batch export starts', async () => {
    const e = editor();
    const finish = deferredRead();
    const done = e.syncSettings();
    e.current().batchExporting = true;
    e.current().status = 'Exporting';
    finish(null);
    await done;
    expect(io.save).not.toHaveBeenCalled();
    expect(e.current().status).toBe('Exporting');
  });

  it('skips unsupported and malformed data but keeps pair grades and new photos editable', async () => {
    const e = editor();
    e.current().picked = ['a', 'pair.spektrapair', 'future', 'broken', 'new'];
    io.load.mockImplementation(async (path) => {
      if (path === 'future') return { schemaVersion: 99 };
      if (path === 'broken') return [];
      return null;
    });
    await e.syncSettings();
    expect(io.save.mock.calls.map(([path]) => path)).toEqual(['pair.spektrapair', 'new']);
    expect(e.current().status).toContain('future');
  });
});
