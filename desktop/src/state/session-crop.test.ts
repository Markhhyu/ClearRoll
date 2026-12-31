import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { GEOMETRY_DEFAULT, type Geometry } from '@shared/geometry';
import { resolveFilmEdgeParams } from '@shared/filmEdge';
import { decodeSidecar, encodeSidecar, newSidecar } from '@shared/sidecar';
import { StockCatalog } from '@shared/stocks';
import type { HelloResult } from '@shared/protocol';
import stockData from '../../../assets/FilmStocks/StockCatalog.json';
import type * as Session from './session';

type Doc = ReturnType<typeof encodeSidecar>;
const fake = vi.hoisted(() => ({
  save: vi.fn(async (_path: string, _doc: Doc) => ({ token: 'saved' })),
  load: vi.fn(), message: vi.fn(), render: vi.fn(), files: vi.fn(),
}));
vi.mock('../platform', () => ({
  platform: () => ({ log: vi.fn(), message: fake.message, setTitle: vi.fn(), sidecarSave: fake.save, sidecarLoad: fake.load,
    expandPaths: fake.files, listImages: fake.files, pathExists: async () => true }),
  baseName: (p: string) => p.split('/').pop()!, dirName: () => '/owned',
}));
vi.mock('../ports/host', () => ({
  HostCallError: class extends Error {},
  hostPort: () => ({
    renderView: fake.render, renderSource: fake.render, setParams: async () => ({}), close: async () => {},
    open: async () => ({ session: 'second', width: 6000, height: 4000, kind: 'raw', metadata: {} }),
    thumbnail: async () => { throw new Error('No thumbnail'); },
  }),
}));

let session: typeof Session;
const state = () => session.sessionStore.getState();
const a = '/owned/a.ARW';
const b = '/owned/b.ARW';
const initial = structuredClone(GEOMETRY_DEFAULT);
const cropped = { x: .2, y: .1, width: .5, height: .5 };
const resize = (g: Geometry) => ({ ...g, crop: cropped });
const turn = (g: Geometry) => ({ ...g, quarterTurns: 1 });
const pause = () => vi.advanceTimersByTimeAsync(650);
const docs = () => fake.save.mock.calls.map(([, doc]) => doc);

beforeEach(async () => {
  vi.useFakeTimers();
  vi.resetModules();
  vi.clearAllMocks();
  let revision = 0;
  fake.save.mockImplementation(async () => ({ token: 'r' + ++revision }));
  fake.load.mockResolvedValue(null);
  fake.render.mockResolvedValue({ width: 600, height: 400, data: new Uint8Array(0), colorSpace: 'sRGB', tier: 'full' });
  session = await import('./session');
  const { settingsStore } = await import('./settings');
  settingsStore.setState({ recalculateEffectsAfterCrop: true });
  const hello = { methods: ['render_view', 'render_source'], process_versions: [1, 2] } as HelloResult;
  const sidecar = structuredClone(newSidecar());
  sidecar.raw._spkRevision = 'r0';
  // Start from the already-open frame, including the derived metadata its
  // first print would otherwise populate independently of editing.
  const nativeSize = { width: 6000, height: 4000 };
  const catalog = new StockCatalog(stockData.stocks);
  const metadata = { datetime_original: '2026-10-01T00:00:00', aperture: 2.8 };
  sidecar.params = resolveFilmEdgeParams(sidecar.params, sidecar.geometry, metadata, catalog, nativeSize);
  session.sessionStore.setState({
    selection: a, picked: [a], engineSession: 's1', hello, hostState: { phase: 'ready', hello },
    nativeSize, frameKind: 'raw', savedGeometry: { [a]: initial }, catalog, sidecar, metadata,
  });
  await vi.advanceTimersByTimeAsync(1000);
  expect(docs()).toHaveLength(0);
});
afterEach(() => { vi.clearAllTimers(); vi.useRealTimers(); vi.restoreAllMocks(); });

async function draft() {
  session.setTool('crop');
  session.setGeometry(resize);
  await pause();
  session.setGeometry(turn);
  await pause();
}

describe('only a finished crop belongs to the photograph', () => {
  it('keeps local gesture history isolated from the document, including a cancelled pointer press', async () => {
    session.setTool('crop');
    session.beginGeometryGesture();
    session.setGeometry(resize, { coalesce: true });
    await pause();
    session.setGeometry(g => ({ ...g, crop: { ...g.crop, x: .1 } }), { coalesce: true });
    session.beginGeometryGesture();
    session.setGeometry(turn, { coalesce: true });
    session.beginGeometryGesture();
    expect(state().undo).toHaveLength(0);
    expect(state().cropSnapshot?.undo).toHaveLength(2);
    session.undo();
    expect(state().cropSnapshot?.geometry).toMatchObject({ crop: { x: .1 }, quarterTurns: 0 });
    session.undo();
    expect(state().cropSnapshot?.geometry).toStrictEqual(initial);
    session.redo();
    expect(state().cropSnapshot?.geometry.crop.x).toBe(.1);
    session.cancelCrop();
    await pause();
    expect(docs()).toHaveLength(0);
    expect(state().undo).toHaveLength(0);
    expect(state().redo).toHaveLength(0);
  });

  it('discards a removed film gate and its private ratio lock', async () => {
    session.setParams(p => ({ ...p, filmEdge: { ...p.filmEdge, active: true, seeded: true, format: '135' } }));
    await pause();
    expect(state().sidecar.heldCrop).toStrictEqual(initial);
    session.setTool('crop');
    session.flipFilmGate();
    expect(state().cropSnapshot?.geometry.lockedRatio).toBeCloseTo(2 / 3);
    session.setParams(p => ({ ...p, filmEdge: { ...p.filmEdge, active: false } }));
    await pause();
    const count = docs().length;
    expect(state().sidecar.geometry).toStrictEqual(initial);
    expect(state().cropSnapshot?.geometry).toStrictEqual(initial);
    session.undo();
    session.applyCrop();
    await pause();
    expect(state().sidecar.geometry).toStrictEqual(initial);
    expect(state().sidecar.heldCrop).toBeNull();
    expect(docs()).toHaveLength(count);
  });

  it('fits a new gate to the draft only on screen and restores the unframed draft on removal', async () => {
    session.setTool('crop');
    session.setGeometry(resize);
    session.setParams(p => ({ ...p, filmEdge: { ...p.filmEdge, active: true, seeded: true, format: '135' } }));
    await pause();
    expect(state().sidecar.heldCrop).toStrictEqual(initial);
    expect(state().sidecar.geometry.crop.width).toBeCloseTo(1);
    expect(state().cropSnapshot?.geometry).toMatchObject({ lockedRatio: 1.5,
      crop: { ...cropped, y: expect.closeTo(cropped.y, 12) } });
    session.setParams(p => ({ ...p, filmEdge: { ...p.filmEdge, format: '120_6x6' } }));
    await pause();
    expect(state().cropSnapshot?.geometry.lockedRatio).toBe(1);
    expect(state().cropSnapshot?.geometry.crop.width).toBeLessThan(state().sidecar.geometry.crop.width);
    session.setParams(p => ({ ...p, filmEdge: { ...p.filmEdge, active: false } }));
    await pause();
    expect(state().cropSnapshot?.geometry).toStrictEqual(resize(initial));
    expect(state().sidecar.geometry).toStrictEqual(initial);
    session.applyCrop();
    await pause();
    expect(state().sidecar.geometry).toStrictEqual(resize(initial));
    session.undo();
    expect(state().sidecar.geometry).toStrictEqual(initial);
  });

  it.each([false, true])('does not accept a crop opened while another photo is being read (reopen=%s)', async reopen => {
    let release!: (value: null) => void;
    const reading = new Promise<void>(resolve => {
      fake.load.mockImplementationOnce(() => new Promise<null>(done => { release = done; resolve(); }));
    });
    if (reopen) await draft();
    const pending = session.select(b);
    await reading;
    if (reopen) session.cancelCrop();
    session.setTool('crop');
    session.setGeometry(resize);
    release(null);
    await pending;
    await pause();
    expect(state().selection).toBe(a);
    expect(state().cropSnapshot?.geometry).toStrictEqual(resize(initial));
    expect(docs()).toHaveLength(0);
    session.cancelCrop();
    expect(state().sidecar.geometry).toStrictEqual(initial);
  });

  it.each(['folder', 'drop'])('does not finish a new crop while resolving a %s', async source => {
    let release!: () => void;
    fake.files.mockImplementationOnce(() => new Promise(resolve => {
      release = () => resolve([{ path: b, name: 'b.ARW', size: 10, mtime_ms: 5 }]);
    }));
    if (source === 'folder') await draft();
    const opening = source === 'folder' ? session.openFolder('/owned') : session.openPaths([b]);
    expect(fake.files).toHaveBeenCalledOnce();
    if (source === 'folder') session.cancelCrop();
    session.setTool('crop');
    session.setGeometry(resize);
    release();
    await opening;
    await pause();
    expect(docs()).toHaveLength(0);
    expect(state().selection).toBe(a);
    expect(state().cropSnapshot?.geometry).toStrictEqual(resize(initial));
    expect(state().sidecar.geometry).toStrictEqual(initial);
  });

  it('keeps a draft started while a collection checks whether the active frame can be reused', async () => {
    session.setAdjustments(x => ({ ...x, exposure: .75 }));
    await pause();
    expect(await session.flushSave()).toBe(true);
    fake.save.mockClear();
    let release!: () => void;
    fake.load.mockImplementationOnce(() => new Promise(resolve => { release = () => resolve(null); }));
    const opening = session.openCollection('/owned', [{ path: a, name: 'a.ARW', size: 10, mtime_ms: 5 }], a);
    await vi.advanceTimersByTimeAsync(0);
    expect(fake.load).toHaveBeenCalledOnce();
    session.setTool('crop');
    session.setGeometry(resize);
    release();
    await opening;
    await pause();
    expect(docs()).toHaveLength(0);
    expect(state().engineSession).toBe('s1');
    expect(state().cropSnapshot?.geometry).toStrictEqual(resize(initial));
    expect(state().sidecar.geometry).toStrictEqual(initial);
    expect(state().sidecar.adjustments.exposure).toBe(.75);
  });

  it('refuses review navigation until the photographer has left crop mode', async () => {
    await draft();
    await expect(session.focusForReview('/owned', [], b, () => {})).rejects.toThrow('Finish current edit');
    expect(docs()).toHaveLength(0);
    expect(state().selection).toBe(a);
    expect(state().cropSnapshot?.geometry).toStrictEqual(turn(resize(initial)));
  });

  it('keeps A and the final edit after a failed save on the way to B', async () => {
    await draft();
    fake.save.mockRejectedValueOnce(new Error('disk full'));
    await session.select(b);
    expect(state().selection).toBe(a);
    expect(state().sidecar.geometry).toStrictEqual(turn(resize(initial)));
    expect(session.hasPendingEdits()).toBe(true);
    expect(await session.flushSave()).toBe(true);
    expect(docs()).toHaveLength(2);
    for (const doc of docs()) expect(decodeSidecar(doc).geometry).toStrictEqual(turn(resize(initial)));
  });

  it('never hands a draft to a virtual copy, a restored version or a same-frame reload', async () => {
    await draft();
    const before = state().cropSnapshot;
    session.createPhotoVariant('copy B');
    expect(state().sidecar.document).toBeUndefined();
    session.savePhotoSnapshot('committed');
    await pause();
    const shot = state().sidecar.document!.snapshots[0]!;
    expect(shot.recipe.geometry).toMatchObject({ crop: initial.crop, quarterTurns: 0 });
    await session.selectPhotoSnapshot(shot.id);
    await session.select(a, { externalReload: true });
    expect(state().cropSnapshot).toBe(before);
    expect(state().sidecar.geometry).toStrictEqual(initial);
    expect(docs()).toHaveLength(1);
    session.cancelCrop();
    session.createPhotoVariant('copy B');
    expect(state().sidecar.document?.variants.length).toBe(2);
  });

  it('freezes the committed geometry for a queued export and snapshots across apply and undo', async () => {
    const { captureExportFrames } = await import('../export/exporter');
    const capture = async () => {
      const s = state();
      const [result] = await captureExportFrames([a], {
        path: a, sidecar: s.sidecar, native: s.nativeSize!, metadata: s.metadata,
      }, s.catalog, s.gate, true);
      if (!result || 'error' in result) throw new Error(result?.error ?? 'no export');
      return result.frame;
    };
    await draft();
    const queued = capture();
    session.savePhotoSnapshot('before');
    session.applyCrop();
    expect((await queued).geometry).toStrictEqual(initial);
    const accepted = await capture();
    expect(accepted.geometry).toStrictEqual(turn(resize(initial)));
    expect(state().sidecar.document?.snapshots[0]?.recipe.geometry).toMatchObject({ crop: initial.crop, quarterTurns: 0 });
    session.undo();
    expect((await capture()).geometry).toStrictEqual(initial);
    expect(accepted.geometry).toStrictEqual(turn(resize(initial)));
  });

  it('cancels after two long pauses and an explicit flush without touching the document or redo', async () => {
    session.setAdjustments(x => ({ ...x, exposure: .75 }));
    await pause();
    session.undo();
    await pause();
    expect(state().redo).toHaveLength(1);
    const before = structuredClone(state().sidecar);
    const at = state().lastSavedAt;
    fake.save.mockClear();
    await draft();
    expect(await session.flushSave()).toBe(true);
    expect(state().savedGeometry[a]).toStrictEqual(initial);
    session.cancelCrop();
    await pause();
    expect(docs()).toHaveLength(0);
    expect(state().sidecar).toStrictEqual(before);
    expect(state().lastSavedAt).toBe(at);
    expect(state().undo).toHaveLength(0);
    session.redo();
    expect(state().sidecar.adjustments.exposure).toBe(.75);
    expect(state().sidecar.geometry).toStrictEqual(initial);
  });

  it.each(['cancel', 'unchanged', 'back'] as const)('does not write a no-op (%s)', async mode => {
    session.setTool('crop');
    if (mode === 'back') { session.setGeometry(resize); await pause(); session.setGeometry(() => initial); }
    if (mode === 'cancel') session.cancelCrop();
    else session.applyCrop();
    await pause();
    expect(docs()).toHaveLength(0);
    expect(state().undo).toHaveLength(0);
    expect(state().sidecar.geometry).toStrictEqual(initial);
  });

  it.each(['apply', 'toolbar', 'close'] as const)('writes only the final crop once on %s and undoes it as one edit', async mode => {
    await draft();
    expect(docs()).toHaveLength(0);
    if (mode === 'apply') session.applyCrop();
    else if (mode === 'toolbar') session.setTool('select');
    else expect(await session.prepareWindowClose()).toBe(true);
    await pause();
    expect(docs()).toHaveLength(1);
    expect(decodeSidecar(docs()[0]).geometry).toStrictEqual(turn(resize(initial)));
    expect(docs()[0]).toMatchObject({ _spkRevision: 'r0' });
    expect(state().undo).toHaveLength(1);
    session.undo();
    await pause();
    expect(state().sidecar.geometry).toStrictEqual(initial);
    expect(decodeSidecar(docs()[1]).geometry).toStrictEqual(initial);
    expect(docs()[1]).toMatchObject({ _spkRevision: 'r1' });
    session.redo();
    expect(state().sidecar.geometry).toStrictEqual(turn(resize(initial)));
  });

  it.each([false, true])('saves other edits with the old crop, including derived fields (finish=%s)', async finish => {
    session.setParams(p => ({ ...p, filmEdge: { ...p.filmEdge, active: true, seeded: true, format: '135' },
      dateBack: { ...p.dateBack, active: true } }));
    await pause();
    const sc = state().sidecar;
    const original = encodeSidecar(sc);
    fake.save.mockClear();
    session.setAdjustments(x => ({ ...x, exposure: .75 }));
    session.setTool('crop');
    session.setGeometry(resize);
    await pause();
    session.setParams(p => ({ ...p, exposureCompensationEV: 1 }));
    session.setGeometry(turn);
    expect(await session.flushSave()).toBe(true);
    await pause();
    const writes = docs();
    expect(writes).toHaveLength(2);
    for (const d of writes) {
      expect(d).toMatchObject({ geometry: original.geometry, heldCrop: original.heldCrop,
        adjustments: { exposure: .75 }, params: { filmFormatMM: sc.params.filmFormatMM,
          filmEdge: sc.params.filmEdge, dateBack: sc.params.dateBack } });
    }
    expect(writes[1]).toMatchObject({ params: { exposureCompensationEV: 1 }, _spkRevision: 'r2' });
    if (finish) session.applyCrop(); else session.cancelCrop();
    await pause();
    expect(docs()).toHaveLength(finish ? 3 : 2);
    if (finish) {
      expect(state().sidecar.geometry.quarterTurns).toBe(1);
      expect(docs()[2]).toMatchObject({ _spkRevision: 'r3' });
      session.undo();
    }
    expect(state().sidecar).toMatchObject({ geometry: sc.geometry, heldCrop: sc.heldCrop,
      adjustments: { exposure: .75 }, params: { exposureCompensationEV: 1, filmFormatMM: sc.params.filmFormatMM } });
  });

  it('preserves an in-flight edit and advances the revision before finishing the crop', async () => {
    let release!: (result: {token: string}) => void;
    fake.save.mockImplementationOnce(() => new Promise(resolve => { release = resolve; }));
    session.setAdjustments(x => ({ ...x, exposure: .75 }));
    const saving = session.flushSave();
    await draft();
    expect(docs()).toHaveLength(1);
    session.applyCrop();
    release({token: 'next'});
    expect(await saving).toBe(true);
    await pause();
    expect(docs()).toHaveLength(2);
    expect(decodeSidecar(docs()[0]).geometry).toStrictEqual(initial);
    expect(decodeSidecar(docs()[1]).geometry).toStrictEqual(turn(resize(initial)));
    expect(docs()[1]).toMatchObject({ _spkRevision: 'next' });
  });

  it('finishes the old frame before switching and keeps the new frame independent', async () => {
    await draft();
    await session.select(b);
    await pause();
    expect(fake.save.mock.calls.filter(([path]) => path === a)).toHaveLength(1);
    expect(decodeSidecar(docs()[0]).geometry).toStrictEqual(turn(resize(initial)));
    expect(state().selection).toBe(b);
    expect(state().cropSnapshot).toBeNull();
    expect(state().sidecar.geometry).toStrictEqual(initial);
  });

  it('leaves a new crop draft open when a close started saving the previous one', async () => {
    await draft();
    let finish!: (value: { token: string }) => void;
    fake.save.mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
    const closing = session.prepareWindowClose();
    await vi.advanceTimersByTimeAsync(1);
    session.setTool('crop');
    session.setGeometry(turn);
    const reopened = state().cropSnapshot;
    expect(reopened).toBeTruthy();
    finish({ token: 'r1' });
    expect(await closing).toBe(false);
    expect(session.canCloseWindow()).toBe(false);
    expect(state().cropSnapshot).toBe(reopened);
    expect(docs()).toHaveLength(1);
    session.cancelCrop();
    expect(await session.prepareWindowClose()).toBe(true);
    expect(docs()).toHaveLength(1);
  });

  it('never advances past a revision conflict when closing with a pending crop', async () => {
    await draft();
    fake.save.mockRejectedValueOnce(new Error('EXTERNAL_EDIT_CONFLICT'));
    expect(await session.prepareWindowClose()).toBe(false);
    expect(state().externalEditConflict).toBeTruthy();
    expect(await session.flushSave()).toBe(false);
    await pause();
    expect(docs()).toHaveLength(1);
    expect(state().selection).toBe(a);
    expect(state().sidecar.geometry).toStrictEqual(turn(resize(initial)));
  });
});
