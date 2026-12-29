import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { HelloResult } from '@shared/protocol';
import { GEOMETRY_DEFAULT, outputSize, straightened } from '@shared/geometry';
import { gateFramed } from '@shared/filmEdge';
import { createDodgeBurnLayer } from '@shared/localAdjust';
import { newSidecar, decodeSidecar, encodeSidecar } from '@shared/sidecar';
import { StockCatalog } from '@shared/stocks';
import { FILM_FRAME_CUSTOM } from '@shared/params';
import type * as SessionModule from './session';
import stockData from '../../../assets/FilmStocks/StockCatalog.json';
const fake = vi.hoisted(() => ({ load: vi.fn(), save: vi.fn(async (_path: string, _sidecar: unknown) => ''),
  params: vi.fn(async (_sid: string, _patch: Record<string, unknown>) => ({})),
  open: vi.fn(async () => ({ session: 's2', width: 6000, height: 4000, kind: 'raw', metadata: { datetime_original: '2026-10-01T00:00:00', aperture: 2.8 } })),
  redecode: vi.fn(), probe: vi.fn(),
  render: vi.fn(async (_sid: string, _tier: string, _options: unknown) => ({ width: 600, height: 420, nativeSize: { width: 6100, height: 4200 }, data: new Uint8Array(0), colorSpace: 'sRGB', ms: 1, tier: 'preview' })),
  source: vi.fn(async () => ({ width: 600, height: 400, data: new Uint8Array(0), colorSpace: 'sRGB' })),
}));
vi.mock('../ports/host', () => ({ HostCallError: class extends Error {}, hostPort: () => ({
  renderView: fake.render, renderSource: fake.source, setParams: fake.params, close: async () => {},
  thumbnail: async () => { throw new Error('No fixture thumbnail'); },
  open: fake.open, redecode: fake.redecode,
}) }));
vi.mock('../ports/exportHost', () => ({ exportHostPort: () => ({ probe: fake.probe }) }));
vi.mock('../platform', () => ({ platform: () => ({ log: vi.fn(), sidecarLoad: fake.load, sidecarSave: fake.save, setTitle: async () => {} }),
  baseName: (p: string) => p.split('/').pop()!, dirName: (p: string) => p.slice(0, p.lastIndexOf('/')) }));
let session: typeof SessionModule;
const state = () => session.sessionStore.getState();
const crop = { ...GEOMETRY_DEFAULT, crop: { x: .2, y: .1, width: .5, height: .7 }, angle: 4 };
const hello = { methods: ['render_view', 'render_source', 'pick_neutral', 'redecode'] } as HelloResult;
let clock = 10000;
beforeEach(async () => {
  vi.useFakeTimers(); vi.resetModules(); vi.clearAllMocks();
  clock = 10000; vi.spyOn(performance, 'now').mockImplementation(() => clock);
  fake.load.mockResolvedValue(null);
  session = await import('./session');
  session.sessionStore.setState({ selection: '/owned/a.ARW', picked: ['/owned/a.ARW'], engineSession: 's1', hello,
    hostState: { phase: 'ready', hello }, nativeSize: { width: 6000, height: 4000 }, frameKind: 'raw',
    catalog: new StockCatalog(stockData.stocks), sidecar: { ...structuredClone(newSidecar()), geometry: crop },
    metadata: { datetime_original: '2026-10-01T00:00:00', aperture: 2.8 } });
});
afterEach(() => { vi.clearAllTimers(); vi.useRealTimers(); vi.restoreAllMocks(); });
const settle = () => vi.advanceTimersByTimeAsync(1);

async function holdPreview(sc: ReturnType<typeof newSidecar>, full: { width: number; height: number }, id: string) {
  fake.load.mockResolvedValue(encodeSidecar(sc));
  fake.open.mockResolvedValueOnce({ session: id, width: Math.ceil(full.width / 2), height: Math.ceil(full.height / 2),
    kind: 'raw', metadata: { datetime_original: '2026-10-01T00:00:00', aperture: 2.8 } });
  let promote!: () => void;
  fake.redecode.mockImplementationOnce(() => new Promise(resolve => {
    promote = () => resolve({ ...full, metadata: { datetime_original: '2026-10-15T00:00:00', aperture: 5.6 } });
  }));
  await session.select('/owned/' + id + '.ARW');
  await vi.advanceTimersByTimeAsync(1200);
  expect(fake.redecode).toHaveBeenCalledOnce();
  expect(state().nativeSizePending).toBe(true);
  return async () => {
    promote();
    await vi.advanceTimersByTimeAsync(1200);
    expect(state().nativeSizePending).toBe(false);
    expect(state().nativeSize).toEqual(full);
  };
}

describe('film edge and date back session', () => {
  it.each([
    { staged: false, height: 4688 },
    { staged: true, height: 4688 },
    { staged: true, height: 4687 },
  ])('keeps the saved source crop through redraw, brush history and reopen ($staged, $height)', async ({ staged, height }) => {
    const saved = structuredClone(newSidecar());
    saved.processVersion = 2;
    saved.state = 'processed';
    saved.params.filmEdge = { ...saved.params.filmEdge, active: true, seeded: true,
      cameraSeed: 3, frameSeed: 7, format: '135' };
    const h = height === 4688 ? .999431234250483 : 7028 / (1.5 * height);
    const expected = { ...GEOMETRY_DEFAULT, lockedRatio: 1.5, intendedSize: { width: 1, height: h },
      crop: { x: 0, y: (1 - h) / 2, width: 1, height: h } };
    saved.geometry = expected;
    saved.heldCrop = crop;
    const layer = createDodgeBurnLayer('brush');
    layer.ev = 1.5;
    layer.strokes = [{ points: [[.22, .28], [.26, .30]], radius: .08, feather: .35 }];
    saved.adjustments.dodgeBurn = [layer];
    fake.load.mockResolvedValue(encodeSidecar(saved));
    const caps = { ...hello, process_versions: [1, 2], methods: staged ? hello.methods : ['render_view'] };
    session.sessionStore.setState({ hello: caps, hostState: { phase: 'ready', hello: caps } });
    const open = async (path: string) => {
      fake.open.mockResolvedValueOnce({ session: 'opened', width: staged ? 3514 : 7028,
        height: staged ? 2344 : height, kind: 'raw', metadata: { datetime_original: '2026-10-01T00:00:00', aperture: 2.8 } });
      fake.redecode.mockResolvedValue({ width: 7028, height });
      fake.render.mockClear();
      await session.select(path);
      await vi.advanceTimersByTimeAsync(1200);
      expect(state().nativeSize).toEqual({ width: 7028, height });
      expect(fake.render).toHaveBeenCalled();
      for (const call of fake.render.mock.calls)
        expect(call).toEqual(['opened', expect.any(String), expect.objectContaining({
          geometry: GEOMETRY_DEFAULT, source_geometry: expected, process_version: 2,
        })]);
    };
    const check = async (ev: number, undo: number) => {
      await settle();
      expect(state().sidecar.geometry).toStrictEqual(expected);
      expect(state().sidecar.heldCrop).toEqual(crop);
      expect(state().undo).toHaveLength(undo);
      expect(state().sidecar.adjustments.dodgeBurn?.[0]?.ev).toBe(ev);
      expect(fake.render).toHaveBeenLastCalledWith('opened', expect.any(String), expect.objectContaining({
        geometry: GEOMETRY_DEFAULT, source_geometry: expected, process_version: 2,
        adjustments: expect.objectContaining({ dodgeBurn: [expect.objectContaining({ ev })] }),
      }));
      fake.render.mockClear();
    };
    await open('/owned/old.ARW');
    await check(1.5, 0);
    await session.flushSave();
    fake.save.mockClear();
    await session.requestPrint();
    await check(1.5, 0);
    await session.flushSave();
    expect(fake.save).not.toHaveBeenCalled();
    clock += 1000;
    session.beginGesture();
    session.setAdjustments(a => ({ ...a, dodgeBurn: [{ ...layer, ev: .75 }] }));
    await check(.75, 1);
    session.undo(); await check(1.5, 0);
    session.redo(); await check(.75, 1);
    session.undo(); await check(1.5, 0);
    await session.flushSave();
    const encoded = fake.save.mock.calls.at(-1)![1];
    expect(decodeSidecar(encoded)).toMatchObject({ geometry: expected, heldCrop: crop,
      params: { filmEdge: { cameraSeed: 3, frameSeed: 7, seeded: true } } });
    fake.load.mockResolvedValue(encoded);
    await open('/owned/reopened.ARW');
    await check(1.5, 0);
  });
  it.each([true, false])('refits a private crop and its history when full RAW dimensions arrive (apply=%s)', async apply => {
    const sc = structuredClone(newSidecar());
    const full = { width: 4000, height: 3000 };
    const promote = await holdPreview(sc, full, 'crop');
    const free = { ...GEOMETRY_DEFAULT, crop: { x: .2, y: .1, width: .5, height: .5 } };
    session.setTool('crop');
    session.setGeometry(() => free);
    session.setParams(p => ({ ...p, filmEdge: { ...p.filmEdge, active: true, seeded: true, format: '135' } }));
    await session.flushSave();
    for (const [, data] of fake.save.mock.calls) expect(decodeSidecar(data).geometry).toEqual(sc.geometry);
    await promote();
    const edge = state().sidecar.params.filmEdge;
    const accepted = gateFramed(sc.geometry, edge, full);
    const candidate = gateFramed(free, edge, full);
    expect(candidate).not.toEqual(accepted);
    expect(state().sidecar.geometry).toEqual(accepted);
    expect(state().cropSnapshot?.geometry).toEqual(candidate);
    session.undo();
    expect(state().cropSnapshot?.geometry).toEqual(accepted);
    session.redo();
    expect(state().cropSnapshot?.geometry).toEqual(candidate);
    if (apply) session.applyCrop(); else session.cancelCrop();
    await session.flushSave();
    expect(state().sidecar.geometry).toEqual(apply ? candidate : accepted);
    expect(decodeSidecar(fake.save.mock.calls.at(-1)![1]).geometry).toEqual(apply ? candidate : accepted);
  });

  it.each([null, 1.5])('fits stale gate %s for display without saving the staged crop', async lock => {
    const sc = structuredClone(newSidecar());
    sc.params.filmEdge = { ...sc.params.filmEdge, active: true, seeded: true, format: '135' };
    sc.geometry = { ...GEOMETRY_DEFAULT, lockedRatio: lock };
    const full = lock ? { width: 4000, height: 3000 } : { width: 7028, height: 4687 };
    const half = { width: Math.ceil(full.width / 2), height: Math.ceil(full.height / 2) };
    const promote = await holdPreview(sc, full, 'staged');
    expect(fake.render).toHaveBeenCalledWith('staged', 'live', expect.objectContaining({
      source_geometry: gateFramed(sc.geometry, sc.params.filmEdge, half),
    }));
    expect(state().sidecar.geometry).toEqual(sc.geometry);
    await session.flushSave();
    for (const [, data] of fake.save.mock.calls) expect(decodeSidecar(data).geometry).toEqual(sc.geometry);
    fake.render.mockClear();
    await promote();
    const direct = gateFramed(sc.geometry, sc.params.filmEdge, full);
    expect(state().sidecar).toMatchObject({ geometry: direct, heldCrop: sc.geometry,
      params: { filmEdge: { fNumber: 5.6 }, dateBack: { text: "'26 10 15" } } });
    expect(fake.render).toHaveBeenLastCalledWith('staged', expect.any(String),
      expect.objectContaining({ source_geometry: direct }));
  });
  it.each([true, false])('uses the displayed gate to derive the film size (crop effects %s)', async recalculate => {
    const { settingsStore } = await import('./settings');
    settingsStore.setState({ recalculateEffectsAfterCrop: recalculate });
    const sc = structuredClone(newSidecar());
    sc.params.filmEdge = { ...sc.params.filmEdge, active: true, seeded: true, format: '135' };
    sc.geometry = { ...GEOMETRY_DEFAULT, lockedRatio: 1.5 };
    sc.params.filmFormatMM = 35;
    const source = { session: 'roll', kind: 'raw', metadata: { datetime_original: '2026-10-01T00:00:00', aperture: 2.8 } };
    const full = { width: 4032, height: 3024 };
    const promote = await holdPreview(sc, full, 'roll');
    const wireFormat = () => fake.params.mock.calls.map(([, delta]) => delta.film_format_mm).filter(v => v != null).at(-1);
    const expected = recalculate ? 36 : 32; // 4032 × 2688 gate, 4032 × 3024 source
    expect(wireFormat()).toBe(expected);
    await session.flushSave();
    for (const [, data] of fake.save.mock.calls) expect(decodeSidecar(data).params.filmFormatMM).toBe(35);
    await promote();
    expect(wireFormat()).toBe(expected);
    expect(state().sidecar.params.filmFormatMM).toBe(expected);
    expect(state().undo).toHaveLength(0);
    await session.flushSave();
    const saved = decodeSidecar(fake.save.mock.calls.at(-1)![1]);
    expect(saved.params.filmFormatMM).toBe(expected);
    const direct = { ...hello, methods: ['render_view'] };
    session.sessionStore.setState({ hello: direct, hostState: { phase: 'ready', hello: direct } });
    for (const [name, edit] of [['direct', sc], ['reopen', saved]] as const) {
      fake.load.mockResolvedValue(encodeSidecar(edit));
      fake.open.mockResolvedValueOnce({ ...source, ...full });
      await session.select('/owned/' + name + '.ARW');
      await settle();
      expect(state().sidecar.geometry).toEqual(saved.geometry);
      expect(state().sidecar.params.filmFormatMM).toBe(expected);
      session.setParams(p => ({ ...p, filmEdge: { ...p.filmEdge, active: false } }));
      await settle();
      expect(state().sidecar.geometry).toEqual(sc.geometry);
      // Closing returns the original 4:3 crop, the same one export receives.
      expect(state().sidecar.params.filmFormatMM).toBe(32);
      expect(wireFormat()).toBe(32);
      await session.flushSave();
      expect(decodeSidecar(fake.save.mock.calls.at(-1)![1]).params.filmFormatMM).toBe(32);
      session.undo(); await settle();
      expect(state().sidecar.params.filmFormatMM).toBe(expected);
      expect(wireFormat()).toBe(expected);
    }
  });
  it.each([false, true])('keeps a flip independent of framing during the first preview (film bypass %s)', async noFilm => {
    const sc = structuredClone(newSidecar());
    sc.noFilm = noFilm;
    sc.params.filmEdge = { ...sc.params.filmEdge, active: true, seeded: true, format: '135' };
    const full = noFilm ? { width: 4000, height: 3000 } : { width: 7028, height: 4687 };
    const h = noFilm ? 1 : 7028 / (1.5 * 4687);
    sc.geometry = { ...GEOMETRY_DEFAULT, lockedRatio: 1.5, intendedSize: { width: 1, height: h },
      crop: { x: 0, y: (1 - h) / 2, width: 1, height: h } };
    sc.heldCrop = crop;
    const promote = await holdPreview(sc, full, 'flip');
    const flipped = { ...sc.geometry, flipH: true, quarterTurns: 1 };
    session.setGeometry(g => ({ ...g, flipH: true, quarterTurns: 1 }));
    await settle();
    expect(state().sidecar.geometry).toEqual(flipped);
    await session.flushSave();
    expect(decodeSidecar(fake.save.mock.calls.at(-1)![1])).toMatchObject({ geometry: flipped, heldCrop: crop });
    fake.render.mockClear();
    await promote();
    expect(state().sidecar).toMatchObject({ geometry: flipped, heldCrop: crop });
    // A separate unrotated thumbnail may follow the last display request.
    const display = fake.render.mock.calls.filter(([, , options]) => options && typeof options === 'object' && 'trace_id' in options);
    expect(display.at(-1)?.[1]).toBe('full');
    for (const call of display) expect(call).toEqual(['flip', expect.any(String), expect.objectContaining({
      geometry: noFilm ? flipped : GEOMETRY_DEFAULT, source_geometry: noFilm ? GEOMETRY_DEFAULT : flipped,
    })]);
    session.undo(); await settle();
    expect(state().sidecar.geometry).toEqual(sc.geometry);
    if (!noFilm) expect(state().sidecar.params.filmFormatMM).toBeCloseTo(24 * 7028 / 4687, 10);
  });
  it.each([['close', false], ['flip', false], ['close', true], ['flip', true]] as const)(
    'uses the full format through %s before promotion and undo after (crop effects %s)', async (action, recalculate) => {
    const { settingsStore } = await import('./settings');
    settingsStore.setState({ recalculateEffectsAfterCrop: recalculate });
    const sc = structuredClone(newSidecar());
    sc.params.filmEdge = { ...sc.params.filmEdge, active: true, seeded: true, format: '135' };
    sc.params.filmFormatMM = 35;
    sc.geometry = { ...GEOMETRY_DEFAULT, lockedRatio: 1.5 };
    const promote = await holdPreview(sc, { width: 4032, height: 3024 }, 'format');
    const close = () => session.setParams(p => ({ ...p, filmEdge: { ...p.filmEdge, active: false } }));
    if (action === 'close') close();
    else session.setGeometry(g => ({ ...g, flipH: true }));
    await settle();
    await promote();
    const check = async (active: boolean) => {
      await settle();
      const mm = active && recalculate ? 36 : 32;
      expect(state().sidecar.params.filmEdge.active).toBe(active);
      expect(state().sidecar.params.filmFormatMM).toBe(mm);
      const sizes = fake.params.mock.calls.map(([, delta]) => delta.film_format_mm).filter(v => v != null);
      expect(sizes.at(-1)).toBe(mm);
      await session.flushSave();
      expect(decodeSidecar(fake.save.mock.calls.at(-1)![1]).params.filmFormatMM).toBe(mm);
    };
    await check(action === 'flip');
    session.undo(); await check(true);
    session.redo(); await check(action === 'flip');
    if (action === 'flip') { close(); await check(false); }
  });
  it.each([true, false])('resets a portrait to the original gate (pending %s)', async pending => {
    const sc = structuredClone(newSidecar());
    sc.params.filmEdge = { ...sc.params.filmEdge, active: true, seeded: true, format: '135' };
    sc.geometry = { ...GEOMETRY_DEFAULT, lockedRatio: 2 / 3, intendedSize: { width: .8, height: .8 },
      crop: { x: .1, y: .1, width: .8, height: .8 } };
    const promote = await holdPreview(sc, { width: 4000, height: 6000 }, 'portrait');
    if (!pending) await promote();
    session.resetCropToOriginal();
    if (pending) await promote();
    await settle();
    expect(state().sidecar.geometry).toMatchObject({ lockedRatio: 2 / 3, crop: GEOMETRY_DEFAULT.crop });
    await session.flushSave();
    expect(decodeSidecar(fake.save.mock.calls.at(-1)![1]).geometry).toEqual(state().sidecar.geometry);
    session.undo(); await settle();
    expect(state().sidecar.geometry).toEqual(sc.geometry);
  });
  it('never replaces the film size of an ordinary photo with a rounded preview value', async () => {
    const sc = structuredClone(newSidecar());
    const full = { width: 7028, height: 4687 };
    const mm = 24 * full.width / full.height;
    sc.params.filmFormatMM = mm;
    const promote = await holdPreview(sc, full, 'normal');
    expect(state().sidecar.params.filmFormatMM).toBeCloseTo(mm, 10);
    await session.flushSave();
    for (const [, data] of fake.save.mock.calls) expect(decodeSidecar(data).params.filmFormatMM).toBeCloseTo(mm, 10);
    await promote();
    expect(state().sidecar.params.filmFormatMM).toBeCloseTo(mm, 10);
    expect(state().sidecar.geometry).toEqual(GEOMETRY_DEFAULT);
  });
  it.each([[7028, 4687], [7027, 4688]])('retains tilt intent when edited on the preview of %i × %i', async (width, height) => {
    const sc = structuredClone(newSidecar());
    sc.params.filmEdge = { ...sc.params.filmEdge, active: true, seeded: true, format: '135' };
    const h = width / (1.5 * height);
    sc.geometry = { ...GEOMETRY_DEFAULT, lockedRatio: 1.5, intendedSize: { width: 1, height: h },
      crop: { x: 0, y: (1 - h) / 2, width: 1, height: h } };
    const promote = await holdPreview(sc, { width, height }, 'tilt');
    session.setGeometry(g => straightened(g, 6, state().nativeSize!));
    await settle();
    await promote();
    const tilted = state().sidecar.geometry;
    expect(tilted.angle).toBe(6);
    expect(tilted.intendedSize).toEqual(sc.geometry.intendedSize);
    session.setGeometry(g => straightened(g, 0, state().nativeSize!));
    await settle();
    expect(state().sidecar.geometry).toEqual(sc.geometry);
    await session.flushSave();
    expect(decodeSidecar(fake.save.mock.calls.at(-1)![1]).geometry).toEqual(sc.geometry);
  });
  it.each([false, true])('exports with the full gate when a preview edit was saved (still selected %s)', async selected => {
    const { captureExportFrames } = await import('../export/exporter');
    const full = { width: 4032, height: 3024 };
    const sc = structuredClone(newSidecar());
    sc.params.filmEdge.seeded = true;
    const promote = await holdPreview(sc, full, 'batch');
    session.setParams(p => ({ ...p, filmEdge: { ...p.filmEdge, format: '135', active: true } }));
    await settle();
    await session.flushSave();
    const data = fake.save.mock.calls.at(-1)![1];
    const saved = decodeSidecar(data);
    expect(saved).toMatchObject({ geometry: sc.geometry, heldCrop: sc.geometry });
    const path = '/owned/batch.ARW';
    fake.load.mockResolvedValue(data);
    fake.probe.mockResolvedValue({ ...full, metadata: { datetime_original: '2026-10-15T00:00:00' } });
    fake.save.mockClear();
    const current = selected ? { path, session: 'half', native: state().nativeSize!, metadata: state().metadata,
      dateTaken: '2026-10-01T00:00:00', nativeSizePending: true,
      sidecar: state().sidecar } : null;
    const [result] = await captureExportFrames([path], current, state().catalog, state().gate, true);
    if (!result || 'error' in result) throw Error(result?.error ?? 'missing snapshot');
    expect(fake.probe).toHaveBeenCalledWith(path);
    expect(result.frame.session).toBeUndefined();
    expect(result.frame.native).toEqual(full);
    expect(result.frame.geometry).toEqual(GEOMETRY_DEFAULT);
    expect(outputSize(result.frame.sourceGeometry!, full)).toEqual({ width: 4032, height: 2688 });
    expect(result.frame.params.filmFormatMM).toBe(36);
    expect(result.frame.dateTaken).toBe('2026-10-15T00:00:00');
    expect(result.frame.params.dateBack.text).toBe("'26 10 15");
    expect(result.frame.filmSourceGeometry).toEqual(result.frame.sourceGeometry);
    expect(state().sidecar.geometry).toEqual(sc.geometry);
    expect(decodeSidecar(data)).toEqual(saved);
    expect(fake.save).not.toHaveBeenCalled();
    await promote();
    expect(result.frame.sourceGeometry).toEqual(state().sidecar.geometry);
  });
  it.each([true, false])('swaps the displayed portrait gate on the first click (pending %s)', async pending => {
    const full = { width: 4000, height: 6000 };
    const sc = structuredClone(newSidecar());
    sc.params.filmEdge.seeded = true;
    const promote = await holdPreview(sc, full, 'swap');
    if (!pending) await promote();
    session.setParams(p => ({ ...p, filmEdge: { ...p.filmEdge, format: '135', active: true } }));
    await settle();
    clock += 1000;
    session.flipFilmGate();
    if (pending) await promote();
    await settle();
    expect(state().sidecar.geometry.lockedRatio).toBe(1.5);
    expect(outputSize(state().sidecar.geometry, full)).toEqual({ width: 4000, height: 2667 });
    await session.flushSave();
    expect(decodeSidecar(fake.save.mock.calls.at(-1)![1])).toMatchObject({ geometry: state().sidecar.geometry, heldCrop: sc.geometry });
    session.undo(); await settle();
    expect(state().sidecar.geometry.lockedRatio).toBe(2 / 3);
    expect(outputSize(state().sidecar.geometry, full)).toEqual(full);
  });
  it('uses the new crop size after an explicit resize and retains it while moving and straightening', async () => {
    const sc = structuredClone(newSidecar());
    sc.params.filmEdge = { ...sc.params.filmEdge, active: true, seeded: true, format: '135' };
    sc.geometry = { ...GEOMETRY_DEFAULT, lockedRatio: 1.5, intendedSize: { width: 1, height: 1 } };
    session.sessionStore.setState({ sidecar: sc });
    session.setGeometry(g => ({ ...g, crop: { x: .1, y: .1, width: .8, height: .8 } }));
    await settle();
    expect(state().sidecar.geometry.intendedSize).toEqual({ width: .8, height: .8 });
    session.setGeometry(g => ({ ...g, crop: { ...g.crop, x: .11 } }));
    for (const angle of [6, 0]) {
      session.setGeometry(g => straightened(g, angle, state().nativeSize!));
      await settle();
    }
    expect(state().sidecar.geometry.crop.width).toBe(.8);
    expect(state().sidecar.geometry.crop.x).toBeCloseTo(.11, 12);
    session.resetCrop();
    await settle();
    expect(state().sidecar.geometry.crop).toEqual(GEOMETRY_DEFAULT.crop);
  });
  it('retains the user film format while the edge owns it, including rejected edits and undo', async () => {
    session.setFilmFrame(FILM_FRAME_CUSTOM.id);
    session.setFilmSide('long');
    session.setSideLengthMM(52);
    await settle();
    const original = structuredClone(state().sidecar.params);
    clock += 1000;
    session.setParams((p) => ({ ...p, filmEdge: { ...p.filmEdge, active: true, format: '135_half' } }));
    await settle();
    const history = state().undo.length;
    fake.params.mockClear();
    session.setFilmFrame('135');
    session.setFilmSide('short');
    session.setSideLengthMM(90);
    await settle();
    for (const key of ['filmFrame', 'filmSide', 'sideLengthMM', 'filmFormatMM'] as const)
      expect(state().sidecar.params[key]).toEqual(original[key]);
    expect(state().undo).toHaveLength(history);
    expect(fake.params).not.toHaveBeenCalled();
    clock += 1000;
    session.setParams((p) => ({ ...p, filmEdge: { ...p.filmEdge, active: false } }));
    await settle();
    expect(state().sidecar.params).toMatchObject({ filmFrame: FILM_FRAME_CUSTOM.id, filmSide: 'long', sideLengthMM: 52 });
    session.undo(); await settle();
    expect(state().sidecar.params.filmEdge.active).toBe(true);
    session.redo(); await settle();
    expect(state().sidecar.params).toMatchObject({ filmFrame: FILM_FRAME_CUSTOM.id, filmSide: 'long', sideLengthMM: 52 });
  });
  it('only edits a custom side length, and an unsupported edge does not lock the format', async () => {
    session.setFilmFrame('135'); await settle();
    const before = structuredClone(state().sidecar.params);
    const history = state().undo.length;
    session.setSideLengthMM(90); await settle();
    expect(state().sidecar.params).toEqual(before);
    expect(state().undo).toHaveLength(history);
    session.sessionStore.setState({ gate: { ...state().gate, overscan: false } });
    session.setParams((p) => ({ ...p, filmEdge: { ...p.filmEdge, active: true } })); await settle();
    session.setFilmFrame(FILM_FRAME_CUSTOM.id);
    session.setSideLengthMM(60); await settle();
    expect(state().sidecar.params).toMatchObject({ filmFrame: FILM_FRAME_CUSTOM.id, sideLengthMM: 60 });
  });
  it('takes and restores the held crop, with one undo entry and a native source cut', async () => {
    session.setParams((p) => ({ ...p, filmEdge: { ...p.filmEdge, active: true, format: '135_half' } }));
    await settle();
    const held = state().sidecar;
    expect(held.heldCrop).toEqual(crop);
    expect(held.geometry.lockedRatio).toBe(4 / 3);
    expect(state().undo).toHaveLength(1);
    expect(fake.render).toHaveBeenLastCalledWith('s1', 'live', expect.objectContaining({ geometry: GEOMETRY_DEFAULT, source_geometry: held.geometry }));
    expect(fake.params).toHaveBeenCalledWith('s1', expect.objectContaining({ overscan_active: true, overscan_f_number: 2.8 }));
    clock += 1000;
    session.setParams((p) => ({ ...p, filmEdge: { ...p.filmEdge, active: false } })); await settle();
    expect(state().sidecar).toMatchObject({ geometry: crop, heldCrop: null });
    expect(fake.render).toHaveBeenLastCalledWith('s1', 'live', expect.objectContaining({ geometry: crop, source_geometry: GEOMETRY_DEFAULT }));
    session.undo(); await settle();
    expect(state().sidecar).toMatchObject({ geometry: held.geometry, heldCrop: crop });
    session.redo(); await settle();
    expect(state().sidecar).toMatchObject({ geometry: crop, heldCrop: null });
  });
  it('frames on the original without repeatedly developing film, then commits one source cut', async () => {
    session.setParams((p) => ({ ...p, filmEdge: { ...p.filmEdge, active: true } })); await settle();
    fake.render.mockClear();
    session.setTool('crop'); await settle();
    session.setGeometry((g) => ({ ...g, crop: { ...g.crop, x: g.crop.x + .01 } }), { coalesce: true });
    session.setGeometry((g) => ({ ...g, crop: { ...g.crop, x: g.crop.x + .01 } }), { coalesce: true });
    await settle();
    expect(fake.render).not.toHaveBeenCalled();
    expect(fake.source).toHaveBeenCalled();
    session.setTool('select'); await settle();
    expect(fake.render).toHaveBeenCalledTimes(1);
    expect(fake.render).toHaveBeenCalledWith('s1', 'live', expect.objectContaining({ source_geometry: state().sidecar.geometry, geometry: GEOMETRY_DEFAULT }));
    session.setOriginal(true); session.toggleCompare(); session.startNeutralPick();
    expect(state()).toMatchObject({ tool: 'select', showingOriginal: false, comparing: false });
  });
  it('seeds each newly opened frame once, persists it, repairs restored framing and resolves ISO dates', async () => {
    const saved = { ...newSidecar(), geometry: crop, params: { ...newSidecar().params,
      filmEdge: { ...newSidecar().params.filmEdge, active: true }, dateBack: { ...newSidecar().params.dateBack, active: true } } };
    fake.load.mockResolvedValue(encodeSidecar(saved));
    await session.select('/owned/b.ARW');
    expect(state().sidecar.params.filmEdge).toMatchObject({ seeded: true, frameSeed: expect.any(Number), cameraSeed: expect.any(Number) });
    expect(state().sidecar.params.filmEdge.frameSeed).not.toBe(1);
    expect(state().sidecar.heldCrop).toEqual(crop);
    expect(state().undo).toHaveLength(0);
    expect(fake.params).toHaveBeenCalledWith('s2', expect.objectContaining({ date_imprint_text: "'26 10 1" }));
    await session.flushSave();
    const encoded = fake.save.mock.calls.at(-1)![1];
    const first = decodeSidecar(encoded);
    fake.load.mockResolvedValue(encoded);
    await session.select('/owned/c.ARW'); // saved seed belongs to edit even after a path move
    expect(state().sidecar.params.filmEdge.frameSeed).toBe(first.params.filmEdge.frameSeed);
    expect(state().sidecar.params.filmEdge.cameraSeed).toBe(first.params.filmEdge.cameraSeed);
  });
  it('date alone cuts nonidentity geometry, while an unsupported backend retains the user crop', async () => {
    session.setParams((p) => ({ ...p, filmFormatMM: 36, dateBack: { ...p.dateBack, active: true } })); await settle();
    expect(fake.render).toHaveBeenLastCalledWith('s1', 'live', expect.objectContaining({ source_geometry: crop, geometry: GEOMETRY_DEFAULT }));
    session.sessionStore.setState({ gate: { ...state().gate, dateImprint: false, overscan: false } });
    await session.requestPrint();
    expect(fake.render).toHaveBeenLastCalledWith('s1', 'live', expect.objectContaining({ source_geometry: GEOMETRY_DEFAULT, geometry: crop }));
    expect(state().sidecar.geometry).toEqual(crop);
  });
});
