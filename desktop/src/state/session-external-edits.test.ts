import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { decodeSidecar, encodeSidecar, newSidecar } from '@shared/sidecar';
import { resolveFilmEdgeParams } from '@shared/filmEdge';
import { createLocalAdjustment } from '@shared/localAdjust';
import type { HelloResult } from '@shared/protocol';
import type * as SessionModule from './session';
const fake = vi.hoisted(() => ({ changes: vi.fn(), load: vi.fn(), snapshot: vi.fn(), save: vi.fn(), open: vi.fn(), close: vi.fn(),
  solve: vi.fn(), setRoots: vi.fn(), confirm: vi.fn(), message: vi.fn(), invalidate: vi.fn() }));
vi.mock('../ports/packs', () => ({ packPort: () => ({
  list: async () => ({ packs: [] }), profileRoots: async () => ['/owned/retained'],
}) }));
vi.mock('../platform', () => ({ platform: () => ({ agentChanges: fake.changes, sidecarLoad: fake.load, sidecarSave: fake.save,
  sidecarSnapshot: fake.snapshot.getMockImplementation() ? fake.snapshot : undefined,
  confirm: fake.confirm, message: fake.message, log: vi.fn(), setTitle: vi.fn() }), baseName: (p: string) => p.split('/').pop(), dirName: () => '/owned' }));
vi.mock('./thumbs', () => ({ thumbs: { invalidate: fake.invalidate, setPrint: vi.fn() } }));
vi.mock('./displayCache', () => ({ displayCacheKey: async () => null, readDisplayCache: async () => null, writeDisplayCache: async () => true,
  forgetDisplayMemoryCache: vi.fn(), peekDisplayCache: vi.fn(() => null) }));
vi.mock('../ports/host', () => ({ HostCallError: class extends Error {}, hostPort: () => ({ open: fake.open, close: fake.close, solve: fake.solve,
  setProfileRoots: fake.setRoots,
  setParams: async () => ({}), renderView: async (_sid: string, tier: string) => {
    if (renderFailure) throw new Error(renderFailure);
    return { width: 2, height: 1, data: new Uint8Array(8), tier, ms: 1 };
  },
  thumbnail: async () => { throw new Error('No embedded preview'); } }) }));
let session: typeof SessionModule;
let renderFailure = '';
const path = '/owned/a.NEF', other = '/owned/b.NEF';
const hello = { methods: ['render_view'] } as HelloResult;
const saved = () => { const s = structuredClone(newSidecar()); s.params.filmEdge.seeded = true; s.state = 'processed'; return s; };
const state = () => session.sessionStore.getState();
beforeEach(async () => {
  renderFailure = '';
  vi.useFakeTimers(); vi.resetModules(); vi.clearAllMocks();
  fake.snapshot.mockReset();
  fake.changes.mockResolvedValue({ revision: '1', paths: [path] });
  fake.save.mockReset().mockResolvedValue('/owned/sidecar.json'); fake.confirm.mockResolvedValue(false);
  fake.load.mockResolvedValue(encodeSidecar(saved())); fake.close.mockResolvedValue(undefined);
  fake.open.mockResolvedValue({ session: 'new', width: 20, height: 10, kind: 'raw', metadata: {} });
  session = await import('./session');
  session.sessionStore.setState({ selection: path, sidecar: saved(), engineSession: 'old', frameKind: 'raw',
    frames: [path, other].map((p) => ({ path: p, name: p, size: 1, mtime_ms: 0 })),
    hello, hostState: { phase: 'ready', hello }, nativeSize: { width: 20, height: 10 } });
});
afterEach(() => { vi.clearAllTimers(); vi.useRealTimers(); });

describe('automatic filtration belongs to one editor and request', () => {
  const shifts = () => [state().sidecar.params.yFilterShift, state().sidecar.params.mFilterShift];
  const edit = (yFilterShift: number, mFilterShift: number) =>
    session.setParams((p) => ({ ...p, yFilterShift, mFilterShift }));
  function start() {
    let resolve!: () => void, reject!: (error: Error) => void;
    fake.solve.mockReturnValueOnce(new Promise<void>((ok, fail) => { resolve = ok; reject = fail; }));
    const done = session.solveNow();
    expect(fake.solve).toHaveBeenLastCalledWith(state().engineSession, 'both');
    expect(state().developing).toBe(true);
    return async (fail = false) => {
      if (fail) reject(new Error('late solve'));
      else resolve();
      await done;
    };
  }
  beforeEach(() => {
    fake.solve.mockReset();
    const original = saved();
    original.params.yFilterShift = 0.4;
    original.params.mFilterShift = -0.3;
    const second = saved();
    second.params.yFilterShift = 0.65;
    second.params.mFilterShift = -0.35;
    fake.load.mockImplementation(async (p: string) => encodeSidecar(p === path ? original : second));
    session.sessionStore.setState({ sidecar: original });
  });

  it('reports a current failure, then processes and saves normally on retry', async () => {
    await start()(true);
    expect(state().lastError).toContain('late solve');
    expect(shifts()).toEqual([0.4, -0.3]);
    expect(state().developing).toBe(false);
    const complete = start();
    const sidecar = state().sidecar;
    session.sessionStore.setState({ sidecar: { ...sidecar, raw: { ...sidecar.raw, _spkRevision: 'receipt' } } });
    await complete();
    expect(shifts()).toEqual([0, 0]);
    expect(state().developing).toBe(false);
    expect(await session.flushSave()).toBe(true);
    expect(fake.save).toHaveBeenCalledOnce();
    expect(fake.save.mock.calls[0]![0]).toBe(path);
    expect(decodeSidecar(fake.save.mock.calls[0]![1]).params).toMatchObject({ yFilterShift: 0, mFilterShift: 0 });
  });

  it.each([false, true])('does not write a different or reopened frame (return = %s)', async (back) => {
    const complete = start();
    await session.select(other);
    if (back) await session.select(path);
    await session.flushSave();
    expect(state().selection).toBe(back ? path : other);
    expect(shifts()).toEqual(back ? [0.4, -0.3] : [0.65, -0.35]);
    const before = state();
    fake.save.mockClear();
    await complete();
    await session.flushSave();
    expect(state().sidecar).toBe(before.sidecar);
    expect(state().undo).toBe(before.undo);
    expect(state().status).toBe(before.status);
    expect(fake.save).not.toHaveBeenCalled();
  });

  it.each(['pending', 'saved', 'undo', 'redo', 'restore', 'brightness'])('preserves %s edits', async (mode) => {
    const complete = start();
    if (mode === 'brightness') session.setParams(p => ({ ...p, printBrightnessStops: 0.4 }));
    else edit(0.25, -0.15);
    if (mode === 'undo' || mode === 'redo') session.undo();
    if (mode === 'redo') session.redo();
    if (mode === 'restore') edit(0.4, -0.3);
    if (mode !== 'pending') await session.flushSave();
    const before = state();
    fake.save.mockClear();
    await complete();
    expect(state().sidecar).toBe(before.sidecar);
    expect(state().undo).toBe(before.undo);
    expect(state().developing).toBe(false);
    await session.flushSave();
    expect(fake.save).toHaveBeenCalledTimes(mode === 'pending' ? 1 : 0);
  });

  it('never publishes an obsolete error over a manual edit or a newer status', async () => {
    const complete = start();
    edit(0.25, -0.15);
    await vi.advanceTimersByTimeAsync(1); // Drain the manual edit's own preview before observing the rejection.
    session.setStatus('new status');
    await complete(true);
    expect(state()).toMatchObject({ lastError: null, status: 'new status', developing: false });
    expect(shifts()).toEqual([0.25, -0.15]);
  });

  it('cancels the solve when navigation begins, even if the draft is abandoned', async () => {
    const complete = start();
    let release!: () => void;
    fake.load.mockImplementationOnce(() => new Promise(resolve => { release = () => resolve(null); }));
    const opening = session.select(other);
    await vi.advanceTimersByTimeAsync(1);
    await session.select(path);
    release();
    await opening;
    const retry = start();
    await complete();
    expect(state().developing).toBe(true);
    expect(shifts()).toEqual([0.4, -0.3]);
    await retry();
    expect(shifts()).toEqual([0, 0]);
    expect(state().developing).toBe(false);
  });

  it('retires pending work on a window close, even if the same document stays open', async () => {
    const complete = start();
    expect(await session.prepareWindowClose()).toBe(true);
    await complete();
    expect(shifts()).toEqual([0.4, -0.3]);
    expect(state().developing).toBe(false);
    await session.flushSave();
    expect(fake.save).not.toHaveBeenCalled();
  });

  it.each([false, true])('retires work when identical profile roots are reloaded (failure = %s)', async (failure) => {
    const pin = { id: 'org.example.profile', version: '1.0.0' };
    session.sessionStore.setState({ sidecar: { ...state().sidecar, packs: { film: pin } } });
    await session.requestPrint({ full: false });
    await session.flushSave();
    fake.save.mockClear();
    const complete = start();
    await session.refreshPackCatalog();
    await session.requestPrint({ full: false });
    await session.flushSave();
    expect(shifts()).toEqual([0.4, -0.3]);
    fake.save.mockClear();
    const before = state();
    await complete(failure);
    expect(state().sidecar).toBe(before.sidecar);
    expect(state().status).toBe(before.status);
    expect(state().lastError).toBeNull();
    expect(state().developing).toBe(false);
    await session.flushSave();
    expect(fake.save).not.toHaveBeenCalled();
    await start()();
    expect(shifts()).toEqual([0, 0]);
  });

  it.each(['success', 'failure', 'close', 'edit'])('keeps a single solve while configuring profiles (%s)', async (mode) => {
    const pin = { id: 'org.example.profile', version: '1.0.0' };
    session.sessionStore.setState({ sidecar: { ...state().sidecar, packs: { film: pin } } });
    // Start with a developed image, then invalidate just its pinned roots.
    await session.requestPrint({ full: false });
    await session.flushSave();
    await session.refreshPackCatalog();
    fake.setRoots.mockClear();
    let release!: () => void;
    fake.setRoots.mockReturnValueOnce(new Promise<void>(resolve => { release = resolve; }));
    if (mode === 'failure') fake.solve.mockRejectedValueOnce(new Error('current solve'));
    const first = session.solveNow();
    await vi.advanceTimersByTimeAsync(1);
    expect(fake.setRoots).toHaveBeenCalledOnce();
    const second = session.solveNow();
    if (mode === 'close') await session.prepareWindowClose();
    if (mode === 'edit') edit(0.25, -0.15);
    expect(fake.solve).not.toHaveBeenCalled();
    release();
    await Promise.all([first, second]);
    expect(state().developing).toBe(false);
    expect(fake.solve).toHaveBeenCalledTimes(mode === 'close' || mode === 'edit' ? 0 : 1);
    expect(shifts()).toEqual(mode === 'success' ? [0, 0] : mode === 'edit' ? [0.25, -0.15] : [0.4, -0.3]);
    if (mode === 'failure') expect(state().lastError).toContain('current solve');
    else expect(state().lastError).toBeNull();
  });

  for (const oldFirst of [true, false]) {
    for (const oldFails of [true, false]) {
      it.each([true, false])(`restart with reused id (old first=${oldFirst}, old failed=${oldFails}, new failed=%s)`, async (newFails) => {
        const old = start();
        session.sessionStore.setState({ hostState: { phase: 'restarting', reason: 'test', attempt: 1 } });
        session.sessionStore.setState({ hostState: { phase: 'ready', hello } });
        expect(state().developing).toBe(false);
        const current = start();
        if (!oldFirst) await current(newFails);
        await vi.advanceTimersByTimeAsync(1); // Exclude the newer solve's preview from the late-reply interval.
        const before = state();
        await old(oldFails);
        expect(state()).toBe(before);
        if (oldFirst) await current(newFails);
        expect(state().developing).toBe(false);
        expect(shifts()).toEqual(newFails ? [0.4, -0.3] : [0, 0]);
        expect(!!state().lastError).toBe(newFails);
        await session.flushSave();
        expect(fake.save).toHaveBeenCalledTimes(newFails ? 0 : 1);
      });
    }
  }
});

describe('saving before leaving a frame', () => {
  it('keeps the current editor intact when the next photo has unreadable edits', async () => {
    const before = state().sidecar;
    fake.load.mockRejectedValueOnce(new Error('invalid sidecar JSON'));
    await session.select(other);
    expect(state().selection).toBe(path);
    expect(state().sidecar).toBe(before);
    expect(state().engineSession).toBe('old');
    expect(state().lastError).toContain('invalid sidecar JSON');
    expect(fake.open).not.toHaveBeenCalled();
    expect(fake.close).not.toHaveBeenCalled();
    expect(fake.save).not.toHaveBeenCalled();
    await session.select(other);
    expect(state().selection).toBe(other);
  });

  it('ignores a delayed read error once another open has succeeded', async () => {
    let reject!: (error: Error) => void;
    fake.load.mockImplementationOnce(() => new Promise((_, fail) => { reject = fail; }));
    const pending = session.select(other);
    await vi.advanceTimersByTimeAsync(1);
    const newest = '/owned/c.NEF';
    await session.select(newest);
    await vi.advanceTimersByTimeAsync(1000); // Let the new frame finish rendering first.
    expect(state().selection).toBe(newest);
    const status = state().status;
    reject(new Error('stale read error'));
    await pending;
    expect(state().selection).toBe(newest);
    expect(state().lastError).toBeNull();
    expect(state().status).toBe(status);
    expect(fake.open).toHaveBeenCalledOnce();
  });

  it('keeps the current frame and its changes when a write fails, then retries on navigation', async () => {
    session.setAdjustments((a) => ({ ...a, exposure: 0.75 }));
    fake.save.mockRejectedValueOnce(new Error('disk write failed'));
    await session.select(other);
    expect(state().selection).toBe(path);
    expect(state().sidecar.adjustments.exposure).toBe(0.75);
    expect(fake.close).not.toHaveBeenCalled();
    await session.select(other);
    expect(fake.save.mock.calls[1]).toEqual([path, expect.objectContaining({
      adjustments: expect.objectContaining({ exposure: 0.75 }),
    })]);
    expect(state().selection).toBe(other);
  });

  it.each([false, true])('keeps the last exposure when switching during an earlier save (conflict %s)', async conflict => {
    // B is a 2:1 frame with a 24 mm short edge. Start with its derived
    // dimensions so opening it cannot trigger an unrelated format repair.
    const b = saved();
    b.params.filmFormatMM = 48;
    b.params = resolveFilmEdgeParams(b.params, b.geometry, null, state().catalog, { width: 20, height: 10 });
    fake.load.mockResolvedValue(encodeSidecar(b));
    const sidecar = saved();
    Object.assign(sidecar.params, { autoExposure: false, exposureBaselineEV: .25, exposureCompensationEV: -.5, printBrightnessStops: .75 });
    session.sessionStore.setState({ sidecar });
    let complete!: (value: string) => void;
    fake.save.mockImplementationOnce(() => new Promise<string>(resolve => { complete = resolve; }));
    const drag = session.beginCameraExposureGesture();
    drag(0);
    const first = session.flushSave();
    await vi.advanceTimersByTimeAsync(1);
    expect(fake.save).toHaveBeenCalledOnce();
    drag(1);
    if (conflict) fake.save.mockRejectedValueOnce(new Error('EXTERNAL_EDIT_CONFLICT: changed outside'));
    const switching = session.select(other);
    await vi.advanceTimersByTimeAsync(1);
    expect(fake.close).not.toHaveBeenCalled();
    complete('/owned/sidecar.json');
    await first; await switching;
    await vi.advanceTimersByTimeAsync(700);
    expect(fake.save.mock.calls.map(([p, doc]) => [p, doc.params.exposureBaselineEV,
      doc.params.exposureCompensationEV, doc.params.printBrightnessStops])).toEqual([[path, .5, -.5, .75], [path, 1.5, -.5, .75]]);
    if (conflict) {
      expect(state().externalEditConflict).toBe(true);
      expect(state().selection).toBe(path);
      expect(state().sidecar.params.exposureBaselineEV).toBe(1.5);
      expect(state().undo).toHaveLength(1);
      expect(fake.close).not.toHaveBeenCalled();
      await session.flushSave();
      expect(fake.save).toHaveBeenCalledTimes(2);
    } else {
      expect(state().selection).toBe(other);
      expect(state().undo).toHaveLength(0);
      const neighbour = state().sidecar;
      drag(3);
      expect(state().sidecar).toBe(neighbour);
    }
  });

  it('drains edits made while a save is in flight before granting a window close', async () => {
    let complete!: (value: string) => void;
    fake.save.mockImplementationOnce(() => new Promise<string>((resolve) => { complete = resolve; }));
    session.setAdjustments((a) => ({ ...a, exposure: 0.5 }));
    const closing = session.prepareWindowClose();
    await vi.advanceTimersByTimeAsync(1);
    session.setAdjustments((a) => ({ ...a, exposure: 0.75 }));
    complete('/owned/sidecar.json');
    expect(await closing).toBe(true);
    expect(fake.save.mock.calls.map(([, sidecar]) => sidecar.adjustments.exposure)).toEqual([0.5, 0.75]);
  });

  it('retires the previous save indicator as soon as another edit is scheduled', async () => {
    session.setAdjustments((a) => ({ ...a, exposure: 0.25 }));
    expect(await session.flushSave()).toBe(true);
    expect(state().lastSavedAt).not.toBeNull();
    session.setAdjustments((a) => ({ ...a, exposure: 1.125 }));
    expect(state().lastSavedAt).toBeNull();
    await vi.advanceTimersByTimeAsync(130);
    expect(fake.save).toHaveBeenCalledOnce();
    expect(state().lastSavedAt).toBeNull();
    await vi.advanceTimersByTimeAsync(500);
    expect(fake.save).toHaveBeenCalledTimes(2);
    expect(state().lastSavedAt).not.toBeNull();
  });

  const editAtSaveEnd = (count: number) => session.sessionStore.subscribe((next, prev) => {
    if (prev.savingEdits && !next.savingEdits && count-- > 0) {
      session.setAdjustments((a) => ({ ...a, exposure: a.exposure + 0.125 }));
    }
  });

  it('saves the edit from the saving→idle notification against the latest confirmed revision', async () => {
    fake.save.mockResolvedValueOnce({ token: 'r1' }).mockResolvedValueOnce({ token: 'r2' });
    session.setAdjustments((a) => ({ ...a, exposure: 1 }));
    const stop = editAtSaveEnd(1);
    try {
      expect(await session.prepareWindowClose()).toBe(true);
      expect(fake.save.mock.calls.map(([, doc]) => doc.adjustments.exposure)).toEqual([1, 1.125]);
      expect(fake.save.mock.calls[1]?.[1]._spkRevision).toBe('r1');
      expect(session.hasPendingEdits()).toBe(false);
      expect(fake.message).not.toHaveBeenCalled();
    } finally { stop(); }
  });

  it('stops after one extra drain if the user keeps editing and can close on retry', async () => {
    session.setAdjustments((a) => ({ ...a, exposure: 1 }));
    const stop = editAtSaveEnd(3);
    try {
      expect(await session.prepareWindowClose()).toBe(false);
      expect(fake.save).toHaveBeenCalledTimes(2);
      expect(state().sidecar.adjustments.exposure).toBe(1.25);
      expect(session.hasPendingEdits()).toBe(true);
      expect(fake.message).toHaveBeenCalledOnce();
    } finally { stop(); }
    expect(await session.prepareWindowClose()).toBe(true);
    expect(fake.save.mock.calls.map(([, doc]) => doc.adjustments.exposure)).toEqual([1, 1.125, 1.25]);
  });

  it.each(['disk full', 'EXTERNAL_EDIT_CONFLICT'])('keeps a late edit on %s without overwriting', async error => {
    fake.save.mockResolvedValueOnce({ token: 'r1' }).mockRejectedValueOnce(new Error(error));
    session.setAdjustments((a) => ({ ...a, exposure: 1 }));
    const stop = editAtSaveEnd(1);
    try {
      expect(await session.prepareWindowClose()).toBe(false);
      expect(state().sidecar.adjustments.exposure).toBe(1.125);
      expect(session.hasPendingEdits()).toBe(true);
      expect(fake.save).toHaveBeenCalledTimes(2);
    } finally { stop(); }
    const conflict = error === 'EXTERNAL_EDIT_CONFLICT';
    expect(state().externalEditConflict).toBe(conflict);
    expect(state().lastSavedAt).toBeNull();
    expect(await session.prepareWindowClose()).toBe(!conflict);
    expect(state().lastSavedAt !== null).toBe(!conflict);
    expect(fake.save).toHaveBeenCalledTimes(conflict ? 2 : 3);
    expect(fake.save.mock.calls.at(-1)![1]).toMatchObject({ _spkRevision: 'r1', adjustments: { exposure: 1.125 } });
  });

  it.each(['save first', 'print first'])('recovers a blocked render and save only on their own confirmations (%s)', async order => {
    renderFailure = 'render busy';
    session.setAdjustments(a => ({ ...a, exposure: 0.875 }), { render: false });
    await session.requestPrint();
    expect(state().lastError).toContain('render busy');
    fake.save.mockRejectedValueOnce(new Error('writer busy'));
    expect(await session.flushSave()).toBe(false);
    expect(state().lastError).toContain('writer busy');
    renderFailure = '';
    if (order === 'save first') {
      expect(await session.flushSave()).toBe(true);
      expect(state().lastError).toContain('render busy');
      await session.requestPrint();
    } else {
      await session.requestPrint();
      expect(state().lastError).toContain('writer busy');
      expect(state().status).toContain('writer busy');
      expect(await session.flushSave()).toBe(true);
    }
    expect(state().lastSavedAt).not.toBeNull();
    expect(state().lastError).toBeNull();
    expect(state().status).not.toContain('writer busy');
  });

  it.each(['save first', 'print first'])('keeps both failures when the save fails before rendering (%s)', async order => {
    session.setAdjustments(a => ({ ...a, exposure: 0.875 }), { render: false });
    fake.save.mockRejectedValueOnce(new Error('writer busy'));
    expect(await session.flushSave()).toBe(false);
    renderFailure = 'render busy';
    await session.requestPrint();
    expect(state().lastError).toContain('render busy');
    renderFailure = '';
    if (order === 'save first') {
      expect(await session.flushSave()).toBe(true);
      expect(state().lastError).toContain('render busy');
      await session.requestPrint();
    } else {
      await session.requestPrint();
      expect(state().lastError).toContain('writer busy');
      expect(state().status).toContain('writer busy');
      expect(session.hasPendingEdits()).toBe(true);
      expect(await session.flushSave()).toBe(true);
    }
    expect(state().lastError).toBeNull();
  });

  it('keeps the saving warning during first subject detection until a successful write', async () => {
    session.setAdjustments(a => ({ ...a, local: [createLocalAdjustment('subject')] }), { render: false });
    fake.save.mockRejectedValueOnce(new Error('writer busy'));
    expect(await session.flushSave()).toBe(false);
    const seen: string[] = [];
    const stop = session.sessionStore.subscribe(next => { if (next.subjectDetecting) seen.push(next.status); });
    try { await session.requestPrint(); } finally { stop(); }
    expect(seen.length).toBeGreaterThan(0);
    expect(seen.every(text => text.includes('writer busy'))).toBe(true);
    expect(state().subjectDetecting).toBe(false);
    expect(state().status).toContain('writer busy');
    expect(await session.flushSave()).toBe(true);
    expect(state().status).toBe('');
    expect(state().lastError).toBeNull();
  });

  it('keeps a newer error or status when the same draft is saved again', async () => {
    for (const lastError of [null, 'unrelated read failure']) {
      session.setAdjustments(a => ({ ...a, exposure: a.exposure + 0.25 }), { render: false });
      fake.save.mockRejectedValueOnce(new Error('writer busy'));
      expect(await session.flushSave()).toBe(false);
      session.sessionStore.setState({ status: 'newer notice', ...(lastError && { lastError }) });
      expect(await session.flushSave()).toBe(true);
      expect(state()).toMatchObject({ lastError, status: 'newer notice' });
    }
  });

  it('clears only the resolved write error when the same editor saves again', async () => {
    session.setAdjustments(a => ({ ...a, exposure: 0.75 }), { render: false });
    fake.save.mockRejectedValueOnce(new Error('blocked file'));
    expect(await session.prepareWindowClose()).toBe(false);
    expect(state().lastError).toContain('blocked file');
    expect(state().status).toContain('blocked file');
    fake.save.mockRejectedValueOnce(new Error('still blocked'));
    expect(await session.flushSave()).toBe(false);
    expect(state().lastError).toContain('still blocked');
    expect(await session.flushSave()).toBe(true);
    expect(state()).toMatchObject({ lastError: null, status: '' });
  });

  it.each([false, true])('keeps newer editor feedback when retry succeeds (new error %s)', async newerError => {
    session.setAdjustments(a => ({ ...a, exposure: 0.75 }), { render: false });
    fake.save.mockRejectedValueOnce(new Error('save denied'));
    expect(await session.flushSave()).toBe(false);
    let finish!: () => void;
    fake.save.mockImplementationOnce(() => new Promise(resolve => { finish = () => resolve('/owned/sidecar.json'); }));
    session.setAdjustments(a => ({ ...a, exposure: 1.25 }), { render: false });
    const retry = session.flushSave();
    await Promise.resolve();
    expect(state().lastError).toContain('save denied');
    session.sessionStore.setState({ status: 'new status', ...(newerError ? { lastError: 'preview failed' } : {}) });
    finish();
    expect(await retry).toBe(true);
    expect(state()).toMatchObject({ lastError: newerError ? 'preview failed' : null, status: 'new status' });
  });

  it.each(['disk full', 'EXTERNAL_EDIT_CONFLICT'])('retains the error until the whole retry succeeds (%s)', async error => {
    session.setAdjustments(a => ({ ...a, exposure: 0.75 }), { render: false });
    fake.save.mockRejectedValueOnce(new Error('blocked file'));
    expect(await session.flushSave()).toBe(false);
    const observed: (string | null)[] = [];
    fake.save.mockImplementationOnce(async () => {
      session.setAdjustments(a => ({ ...a, exposure: 1 }), { render: false });
      return { token: 'retry' };
    }).mockRejectedValueOnce(new Error(error));
    const stop = session.sessionStore.subscribe(s => observed.push(s.lastError));
    try {
      expect(await session.flushSave()).toBe(false);
    } finally { stop(); }
    expect(fake.save).toHaveBeenCalledTimes(3);
    expect(observed).not.toContain(null);
    expect(state().externalEditConflict).toBe(error === 'EXTERNAL_EDIT_CONFLICT');
    expect(state().lastError).toBeTruthy();
    expect(state().lastError).not.toContain('blocked file');
    expect(session.hasPendingEdits()).toBe(true);
  });

  it('reports a failed close and lets the next close retry the same edit', async () => {
    session.setAdjustments((a) => ({ ...a, exposure: 0.75 }));
    fake.save.mockRejectedValueOnce(new Error('disk write failed'));
    expect(await session.prepareWindowClose()).toBe(false);
    expect(fake.message).toHaveBeenCalledWith(expect.any(String), expect.stringContaining('disk write failed'), 'warning');
    expect(await session.prepareWindowClose()).toBe(true);
    expect(state().lastError).toBeNull();
    expect(state().status).not.toContain('disk write failed');
    expect(fake.save).toHaveBeenCalledTimes(2);
  });
});

describe('external edit journal', () => {
  it('keeps undo and autosave when another photo changes and this receipt is still current', async () => {
    const token = { stamp: 'one' };
    await session.pollAgentChanges();
    fake.save.mockResolvedValueOnce({ token });
    session.setAdjustments((a) => ({ ...a, exposure: 0.625 }));
    expect(await session.flushSave()).toBe(true);
    fake.snapshot.mockResolvedValue({ raw: {}, token: { stamp: 'one', previewOnly: true } });
    session.setAdjustments((a) => ({ ...a, exposure: 1.125 }));
    const undo = state().undo;
    fake.changes.mockResolvedValue({ revision: '2', paths: [path, other] });
    await session.pollAgentChanges();
    await vi.advanceTimersByTimeAsync(700);
    expect(state().externalEditConflict).toBe(false);
    expect(state().undo).toBe(undo);
    expect(fake.open).not.toHaveBeenCalled();
    expect(fake.invalidate).toHaveBeenCalledWith(other);
    expect(fake.snapshot).toHaveBeenCalledWith(path, 'preview');
    expect(fake.save.mock.calls[1]?.[1]._spkRevision).toEqual(token);
    expect(fake.save.mock.calls[1]?.[1].adjustments.exposure).toBe(1.125);
  });

  it.each(['snapshot first', 'save first'])('rechecks an overlapping local save (%s)', async order => {
    await session.pollAgentChanges();
    const one = { stamp: 'one' }, two = { stamp: 'two' };
    fake.save.mockResolvedValueOnce({ token: one });
    session.setAdjustments((a) => ({ ...a, exposure: 0.25 }));
    await session.flushSave();
    session.setAdjustments((a) => ({ ...a, exposure: 0.625 }));
    const undo = state().undo;
    let finishRead!: (raw: unknown) => void, finishWrite!: (saved: unknown) => void;
    fake.load.mockImplementationOnce(() => new Promise(resolve => { finishRead = resolve; }));
    fake.save.mockImplementationOnce(() => new Promise(resolve => { finishWrite = resolve; }));
    fake.changes.mockResolvedValue({ revision: '2', paths: [path, other] });
    const poll = session.pollAgentChanges();
    await vi.advanceTimersByTimeAsync(510);
    const saving = session.flushSave();
    if (order === 'snapshot first') {
      finishWrite({ token: two });
      await saving;
      finishRead({ _spkRevision: one });
    } else {
      finishRead({ _spkRevision: two });
      await poll;
      finishWrite({ token: two });
    }
    await poll;
    expect(await saving).toBe(true);
    fake.load.mockResolvedValue({ ...encodeSidecar(state().sidecar), _spkRevision: two });
    await session.pollAgentChanges();
    expect(state().sidecar.raw._spkRevision).toEqual(two);
    expect(state().externalEditConflict).toBe(false);
    expect(state().undo).toBe(undo);
    expect(fake.open).not.toHaveBeenCalled();
    expect(fake.invalidate).toHaveBeenCalledWith(other);
  });

  it('still invalidates the changed neighbour after navigating during receipt lookup', async () => {
    const third = '/owned/c.NEF';
    session.sessionStore.setState({ frames: [...state().frames, { path: third, name: third, size: 1, mtime_ms: 0 }] });
    await session.pollAgentChanges();
    fake.save.mockResolvedValueOnce({ token: { stamp: 'one' } });
    session.setAdjustments((a) => ({ ...a, exposure: 0.25 }));
    await session.flushSave();
    let finish!: (raw: unknown) => void;
    fake.load.mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
    fake.changes.mockResolvedValue({ revision: '2', paths: [path, other] });
    const poll = session.pollAgentChanges();
    await vi.advanceTimersByTimeAsync(1);
    await session.select(third);
    session.setAdjustments((a) => ({ ...a, exposure: 0.625 }));
    const undo = state().undo;
    finish({ _spkRevision: { stamp: 'one' } });
    await poll;
    await session.pollAgentChanges();
    expect(fake.invalidate).toHaveBeenCalledWith(other);
    expect(state().selection).toBe(third);
    expect(state().sidecar.adjustments.exposure).toBe(0.625);
    expect(state().externalEditConflict).toBe(false);
    expect(state().undo).toBe(undo);
  });

  it.each(['changed', 'missing', 'empty', 'unreadable'])('protects a draft when the receipt is %s', async kind => {
    await session.pollAgentChanges();
    fake.save.mockResolvedValueOnce({ token: { stamp: 'one' } });
    session.setAdjustments((a) => ({ ...a, exposure: 0.25 }));
    expect(await session.flushSave()).toBe(true);
    if (kind === 'unreadable') fake.snapshot.mockRejectedValue(new Error('read failure'));
    else fake.snapshot.mockResolvedValue({ raw: {}, token: kind === 'missing' ? undefined : { stamp: kind === 'empty' ? ' ' : 'two' } });
    session.setAdjustments((a) => ({ ...a, exposure: 1.125 }));
    fake.changes.mockResolvedValue({ revision: '2', paths: [path] });
    await session.pollAgentChanges();
    await vi.advanceTimersByTimeAsync(700);
    expect(state().externalEditConflict).toBe(true);
    expect(state().lastSavedAt).toBeNull();
    expect(state().sidecar.adjustments.exposure).toBe(1.125);
    expect(fake.save).toHaveBeenCalledOnce();
  });

  it('takes the first journal as a cursor, then refreshes a clean selected frame and invalidates other thumbnails', async () => {
    await session.pollAgentChanges(); expect(fake.load).not.toHaveBeenCalled(); expect(fake.open).not.toHaveBeenCalled();
    const next = saved(); next.adjustments.exposure = 1.75;
    fake.load.mockResolvedValue(encodeSidecar(next));
    fake.changes.mockResolvedValue({ revision: '2', paths: [path, other] });
    await session.pollAgentChanges();
    expect(fake.open).toHaveBeenCalledOnce(); expect(fake.close).toHaveBeenCalledWith('old');
    expect(state().sidecar.adjustments.exposure).toBe(1.75);
    expect(fake.invalidate).toHaveBeenCalledWith(other);
  });
  it('preserves local edits and stops autosave, including navigation, until an explicit reload is accepted', async () => {
    await session.pollAgentChanges();
    session.setAdjustments((a) => ({ ...a, exposure: 2 }));
    fake.changes.mockResolvedValue({ revision: '2', paths: [path] });
    await session.pollAgentChanges(); await vi.advanceTimersByTimeAsync(700);
    expect(state().externalEditConflict).toBe(true); expect(state().sidecar.adjustments.exposure).toBe(2);
    expect(fake.save).not.toHaveBeenCalled();
    await session.select(other); expect(state().selection).toBe(path);
    await session.reloadExternalEdits(); expect(state().sidecar.adjustments.exposure).toBe(2);
    fake.confirm.mockResolvedValue(true);
    await session.reloadExternalEdits();
    expect(state().externalEditConflict).toBe(false); expect(state().sidecar.adjustments.exposure).toBe(0);
    expect(fake.open).toHaveBeenCalledOnce();
  });
  it('rejects a disk refresh that finishes after a new local edit', async () => {
    await session.pollAgentChanges();
    let finish!: (value: unknown) => void;
    fake.load.mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; }));
    fake.changes.mockResolvedValue({ revision: '2', paths: [path] });
    const pending = session.pollAgentChanges(); await vi.advanceTimersByTimeAsync(1);
    session.setAdjustments((a) => ({ ...a, contrast: 30 }));
    finish(encodeSidecar(saved())); await pending;
    expect(fake.close).not.toHaveBeenCalled(); expect(fake.open).not.toHaveBeenCalled();
    expect(state().sidecar.adjustments.contrast).toBe(30); expect(state().externalEditConflict).toBe(true);
  });
  it('keeps a change pending while a batch holds the editor, then refreshes at idle', async () => {
    await session.pollAgentChanges(); session.sessionStore.setState({ batchExporting: true });
    fake.changes.mockResolvedValue({ revision: '2', paths: [path] });
    await session.pollAgentChanges(); expect(fake.open).not.toHaveBeenCalled();
    session.sessionStore.setState({ batchExporting: false });
    await session.pollAgentChanges(); expect(fake.open).toHaveBeenCalledOnce();
  });
  it('handles a native revision conflict even before the next journal poll, retaining the edit snapshot token', async () => {
    const token = { key: '/owned/a.json', base: 'a'.repeat(64) };
    session.sessionStore.setState({ sidecar: decodeSidecar({ ...encodeSidecar(saved()), _spkRevision: token }) });
    session.setAdjustments((a) => ({ ...a, exposure: 2 }));
    fake.save.mockRejectedValue(new Error('EXTERNAL_EDIT_CONFLICT: changed outside'));
    await session.flushSave();
    expect(fake.save.mock.calls[0]?.[1]._spkRevision).toEqual(token);
    expect(state().externalEditConflict).toBe(true); expect(state().sidecar.adjustments.exposure).toBe(2);
    await session.flushSave(); expect(fake.save).toHaveBeenCalledOnce();
  });
  it('keeps explicit changes and protects the draft if an overflow read fails repeatedly', async () => {
    await session.pollAgentChanges();
    session.setAdjustments((a) => ({ ...a, exposure: 0.625 }));
    fake.load.mockRejectedValue(new Error('disk unavailable'));
    fake.changes.mockResolvedValue({ revision: '2', paths: [path, other], all: true });
    await session.pollAgentChanges();
    await session.pollAgentChanges();
    await vi.advanceTimersByTimeAsync(700);
    expect(state().externalEditConflict).toBe(true);
    expect(state().sidecar.adjustments.exposure).toBe(0.625);
    expect(fake.save).not.toHaveBeenCalled();
    expect(fake.invalidate).toHaveBeenCalledWith(other);
  });

  it('detects an omitted photo replaced with identical settings by its native stamp', async () => {
    await session.pollAgentChanges();
    fake.save.mockResolvedValueOnce({ token: { stamp: 'one' } });
    session.setAdjustments((a) => ({ ...a, exposure: 0.25 }));
    await session.flushSave();
    const raw = encodeSidecar(state().sidecar);
    fake.load.mockResolvedValue(raw);
    fake.snapshot.mockResolvedValue({ raw, token: { stamp: 'two' } });
    session.setAdjustments((a) => ({ ...a, exposure: 1.125 }));
    fake.changes.mockResolvedValue({ revision: '2', paths: [other], all: true });
    await session.pollAgentChanges();
    expect(fake.snapshot).toHaveBeenCalledWith(path, 'preview');
    expect(fake.load).not.toHaveBeenCalledWith(path);
    expect(state().externalEditConflict).toBe(true);
    expect(fake.save).toHaveBeenCalledOnce();
  });

  it('checks the saved selected snapshot when a bounded journal overflow omits its path', async () => {
    await session.pollAgentChanges();
    const next = saved(); next.adjustments.exposure = 1;
    fake.load.mockResolvedValue(encodeSidecar(next));
    fake.changes.mockResolvedValue({ revision: '2', paths: [other], all: true });
    await session.pollAgentChanges();
    expect(state().sidecar.adjustments.exposure).toBe(1); expect(fake.open).toHaveBeenCalledOnce();
  });
  it('does not reopen unchanged selected pixels merely because other paths overflowed', async () => {
    await session.pollAgentChanges();
    fake.changes.mockResolvedValue({ revision: '2', paths: [other], all: true });
    await session.pollAgentChanges();
    expect(fake.open).not.toHaveBeenCalled(); expect(state().externalEditConflict).toBe(false);
    expect(fake.invalidate).toHaveBeenCalledWith(path);
  });
});
