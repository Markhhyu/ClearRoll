import { beforeEach, describe, expect, it, vi } from 'vitest';
import { newSidecar, type Sidecar } from '@shared/sidecar';
import { createClipboardActions, type ClipboardState } from './clipboard';

const io = vi.hoisted(() => ({
  load: vi.fn<(path: string) => Promise<unknown>>(),
  save: vi.fn<(path: string, data: unknown) => Promise<string>>(),
}));
vi.mock('../platform', () => ({
  baseName: (path: string) => path.split('/').pop(),
  platform: () => ({ sidecarLoad: io.load, sidecarSave: io.save }),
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

function editor() {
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
    processVersions: () => [1, 2], pushUndo, resetUndoCoalescing: vi.fn(),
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
    expect(io.save).toHaveBeenCalledWith('b', expect.objectContaining({ adjustments: expect.objectContaining({ exposure: 2 }) }));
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
        expect(io.save.mock.calls.map(([p]) => p)).toEqual([path === 'b' ? 'c' : 'b']);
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
