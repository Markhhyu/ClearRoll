// These exercise the session doors and their wire/persistence output, not
// just the picker styling: a disabled paper row once hid scan_film=false.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { HelloResult, HostState } from '@shared/protocol';
import type * as StocksModule from '@shared/stocks';
import type * as SessionModule from './session';
import { StockCatalog } from '@shared/stocks';
import { decodeSidecar, encodeSidecar, newSidecar } from '@shared/sidecar';
import { createLocalAdjustment, createDodgeBurnLayer } from '@shared/localAdjust';
import { createRetouchOp } from '@shared/retouch';
import type { FileEntry } from '../platform';
import stockData from '../../../assets/FilmStocks/StockCatalog.json';

const fake = vi.hoisted(() => ({
  onState: null as ((state: HostState) => void) | null,
  loadCatalog: vi.fn(),
  state: vi.fn(),
  listImages: vi.fn<(dir: string) => Promise<FileEntry[]>>(),
  expandPaths: vi.fn<(paths: string[]) => Promise<FileEntry[]>>(),
  load: vi.fn(),
  save: vi.fn(async (_path: string, _sidecar: unknown) => ''),
  open: vi.fn(async () => ({ session: 's1', width: 6, height: 4, kind: 'raw', metadata: { orientation: 1 } })),
  setParams: vi.fn(async () => ({})),
  setProfileRoots: vi.fn(async (_roots: string[]) => {}),
  profileRoots: vi.fn(),
  render: vi.fn(async () => ({ width: 6, height: 4, data: new Uint8Array(96), colorSpace: 'sRGB', tier: 'preview', reprinted: false, ms: 1 })),
}));
vi.mock('@shared/stocks', async (original) => ({ ...(await original<typeof StocksModule>()), loadCatalog: fake.loadCatalog }));
vi.mock('../ports/host', () => ({
  HostCallError: class extends Error {},
  hostPort: () => ({
    setParams: fake.setParams,
    setProfileRoots: fake.setProfileRoots,
    render: fake.render,
    open: fake.open,
    close: async () => {},
    thumbnail: async () => { throw new Error('No fixture thumbnail'); },
    onState: (cb: (state: HostState) => void) => { fake.onState = cb; },
    state: fake.state,
  }),
}));
vi.mock('../ports/packs', () => ({ packPort: () => ({ list: async () => ({ packs: [] }), profileRoots: fake.profileRoots, lut: async (ref: unknown) => ref }) }));
vi.mock('../platform', () => ({
  platform: () => ({
    log: () => {}, sidecarLoad: fake.load, sidecarSave: fake.save,
    listImages: fake.listImages, expandPaths: fake.expandPaths, setTitle: async () => {},
    onOpenPaths: () => {}, onDrop: () => {}, takeLaunchPaths: async () => [],
  }),
  baseName: (p: string) => p.split(/[\\/]/).pop() ?? p,
  dirName: (p: string) => p.replace(/[\\/][^\\/]*$/, ''),
}));

const SLIDES = ['fujifilm_provia_100f', 'fujifilm_velvia_100', 'kodak_ektachrome_100', 'kodak_kodachrome_64'];
const catalog = new StockCatalog(SLIDES.map((id) => ({ id, name: id, stage: 'filming', use: 'still', type: 'positive', hasPreviewLUT: false })));
const ready = { phase: 'ready', hello: {} as HelloResult } as const;
const slideSidecar = () => ({ ...newSidecar(), params: { ...newSidecar().params, filmStock: SLIDES[0]!, scanFilm: false }, state: 'processed' as const });
let session: typeof SessionModule;

beforeEach(async () => {
  vi.useFakeTimers();
  vi.spyOn(performance, 'now').mockReturnValue(10_000);
  vi.clearAllMocks();
  vi.resetModules();
  vi.stubGlobal('window', { addEventListener: vi.fn() });
  fake.onState = null;
  fake.state.mockResolvedValue(ready);
  fake.load.mockResolvedValue(null);
  fake.profileRoots.mockResolvedValue([]);
  fake.loadCatalog.mockResolvedValue(new StockCatalog(stockData.stocks));
  session = await import('./session');
  session.sessionStore.setState({
    catalog, hostState: ready, selection: '/owned/a.ARW', picked: ['/owned/a.ARW'], engineSession: 's1',
    nativeSize: { width: 6, height: 4 }, sidecar: newSidecar(), undo: [], redo: [],
  });
});
afterEach(() => { vi.clearAllTimers(); vi.useRealTimers(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

it('opens no engine session and schedules no save for an unknown process version', async () => {
  fake.load.mockResolvedValue({ ...encodeSidecar(newSidecar()), processVersion: 99 });
  await session.select('/owned/future.ARW');
  await vi.advanceTimersByTimeAsync(1000);
  expect(session.sessionStore.getState().lastError).toMatch(/unsupported process version/);
  expect(fake.open).not.toHaveBeenCalled();
  expect(fake.save).not.toHaveBeenCalled();
});

it.each([false, true])('opens a PV2 photograph according to host support (%s)', async (supported) => {
  const hello = { process_versions: supported ? [1, 2] : [1] } as HelloResult;
  session.sessionStore.setState({ hello, hostState: { phase: 'ready', hello } });
  fake.load.mockResolvedValue({ ...encodeSidecar(newSidecar()), processVersion: 2 });
  await session.select('/owned/linear.ARW');
  if (supported) {
    expect(fake.open).toHaveBeenCalledWith('/owned/linear.ARW', expect.anything(), expect.anything(), 2);
    expect(session.sessionStore.getState().sidecar.processVersion).toBe(2);
  } else {
    await vi.advanceTimersByTimeAsync(1000);
    expect(fake.open).not.toHaveBeenCalled();
    expect(fake.save).not.toHaveBeenCalled();
  }
});

it('saves a chosen process version and restores it through undo and redo', async () => {
  const hello = { process_versions: [1, 2] } as HelloResult;
  session.sessionStore.setState({ hello });
  session.setProcessVersion(2);
  await session.flushSave();
  expect(decodeSidecar(fake.save.mock.calls.at(-1)?.[1]).processVersion).toBe(2);
  session.undo();
  expect(session.sessionStore.getState().sidecar.processVersion).toBeUndefined();
  session.redo();
  expect(session.sessionStore.getState().sidecar.processVersion).toBe(2);
});

it('protects hosts and recipes that cannot use the linear process', () => {
  session.setProcessVersion(2);
  expect(session.sessionStore.getState().sidecar.processVersion).toBeUndefined();
  const hello = { process_versions: [1, 2] } as HelloResult;
  const sidecar = { ...newSidecar(), params: { ...newSidecar().params, digitalIntermediate: true } };
  session.sessionStore.setState({ hello, sidecar });
  session.setProcessVersion(2);
  expect(session.sessionStore.getState().sidecar.processVersion).toBeUndefined();
});

describe('new photograph stock preferences', () => {
  beforeEach(async () => {
    session.sessionStore.setState({ catalog: new StockCatalog(stockData.stocks) });
    const { settingsStore } = await import('./settings');
    settingsStore.setState({ newPhotoFilmStock: 'kodak_gold_200', newPhotoPrintStock: 'kodak_2383' });
  });

  it('uses the preferred film and paper before opening a photograph with no saved edits', async () => {
    await session.select('/owned/new.ARW');
    expect(fake.open).toHaveBeenCalledWith('/owned/new.ARW', expect.objectContaining({
      film_stock: 'kodak_gold_200', print_stock: 'kodak_2383', scan_film: false,
    }), expect.anything(), 1);
    await session.flushSave();
    expect(decodeSidecar(fake.save.mock.calls.at(-1)?.[1]).params).toMatchObject({
      filmStock: 'kodak_gold_200', printStock: 'kodak_2383',
    });
  });

  it('retains saved stocks and edits when the application defaults change', async () => {
    const saved = structuredClone(newSidecar());
    saved.params.filmStock = 'kodak_ektar_100';
    saved.params.printStock = 'kodak_supra_endura';
    saved.params.exposureCompensationEV = 1.25;
    saved.adjustments.exposure = 0.5;
    fake.load.mockResolvedValue(encodeSidecar(saved));
    await session.select('/owned/existing.ARW');
    expect(session.sessionStore.getState().sidecar.params).toMatchObject({
      filmStock: saved.params.filmStock, printStock: saved.params.printStock, exposureCompensationEV: 1.25,
    });
    expect(session.sessionStore.getState().sidecar.adjustments).toEqual(saved.adjustments);
    const { settingsStore } = await import('./settings');
    settingsStore.getState().set('newPhotoFilmStock', 'kodak_tri_x_400');
    expect(session.sessionStore.getState().sidecar.params.filmStock).toBe('kodak_ektar_100');
  });

  it('uses a compatible silver paper for a new black-and-white photograph', async () => {
    const { settingsStore } = await import('./settings');
    settingsStore.getState().set('newPhotoFilmStock', 'kodak_tri_x_400');
    await session.select('/owned/new-bw.ARW');
    expect(fake.open).toHaveBeenCalledWith('/owned/new-bw.ARW', expect.objectContaining({
      film_stock: 'kodak_tri_x_400', print_stock: 'ilford_multigrade_iv_rc', scan_film: false,
    }), expect.anything(), 1);
  });

  it('opens a preferred reversal film as a direct scan', async () => {
    const { settingsStore } = await import('./settings');
    settingsStore.getState().set('newPhotoFilmStock', 'fujifilm_provia_100f');
    await session.select('/owned/new-slide.ARW');
    expect(fake.open).toHaveBeenCalledWith('/owned/new-slide.ARW', expect.objectContaining({
      film_stock: 'fujifilm_provia_100f', scan_film: true,
    }), expect.anything(), 1);
  });
});

describe('black-and-white settings through the editor and persistence doors', () => {
  const released = new StockCatalog(stockData.stocks);
  const silverPaper = 'ilford_multigrade_iv_rc';
  const stocks = ['kodak_tri_x_400', 'ilford_hp5_plus_400', 'kodak_tmax_100', 'fujifilm_neopan_acros_100_ii'];
  const invalidSilver = () => ({ ...newSidecar(), params: { ...newSidecar().params, filmStock: stocks[0]!, extendedDynamicRange: true } });
  beforeEach(() => { session.sessionStore.setState({ catalog: released }); });

  it.each(stocks)('choosing %s selects silver paper and preserves saved model preferences', async (filmStock) => {
    const initial = structuredClone(newSidecar());
    initial.params.extendedDynamicRange = true;
    initial.params.exposureCompensationEV = 1.25;
    session.sessionStore.setState({ sidecar: initial });
    session.selectFilmStock(filmStock);
    expect(session.sessionStore.getState().sidecar.params).toMatchObject({ filmStock, printStock: silverPaper,
      scanFilm: false, extendedDynamicRange: true, effects: { grainLayered: true }, exposureCompensationEV: 1.25 });
    expect(fake.setParams).toHaveBeenCalledWith('s1', expect.objectContaining({ film_stock: filmStock,
      print_stock: silverPaper, grain_sublayers_active: false, extended_dynamic_range: false, y_filter_neutral: 68 }));
    await session.flushSave();
    expect(decodeSidecar(fake.save.mock.calls.at(-1)?.[1]).params).toMatchObject({ printStock: silverPaper, extendedDynamicRange: true });
  });

  it('blocks incompatible paper actions and returns to a declared colour paper in one undo step', async () => {
    session.selectFilmStock('kodak_tri_x_400');
    await vi.advanceTimersByTimeAsync(1000);
    const silver = session.sessionStore.getState().sidecar;
    const undoCount = session.sessionStore.getState().undo.length;
    fake.setParams.mockClear();
    session.selectPrintStock('kodak_supra_endura');
    expect(session.sessionStore.getState().sidecar).toBe(silver);
    expect(session.sessionStore.getState().undo).toHaveLength(undoCount);
    expect(fake.setParams).not.toHaveBeenCalled();
    session.selectFilmStock('kodak_portra_400');
    expect(session.sessionStore.getState().sidecar.params).toMatchObject({ printStock: 'kodak_portra_endura', scanFilm: false });
    await vi.advanceTimersByTimeAsync(1000);
    expect(fake.setParams).toHaveBeenCalledWith('s1', expect.objectContaining({ grain_sublayers_active: true, grain_amount: 1 }));
    session.undo();
    expect(session.sessionStore.getState().sidecar.params).toEqual(silver.params);
    session.redo();
    expect(session.sessionStore.getState().sidecar.params.printStock).toBe('kodak_portra_endura');
  });

  it('repairs a restored silver-film/colour-paper pair before opening the engine', async () => {
    fake.load.mockResolvedValue(encodeSidecar(invalidSilver()));
    await session.select('/owned/silver.ARW');
    expect(fake.open).toHaveBeenCalledWith('/owned/silver.ARW', expect.objectContaining({ film_stock: 'kodak_tri_x_400',
      print_stock: silverPaper, y_filter_neutral: 68, extended_dynamic_range: false }), expect.anything(), 1);
    expect(session.sessionStore.getState().undo).toHaveLength(0);
    await session.flushSave();
    expect(decodeSidecar(fake.save.mock.calls.at(-1)?.[1]).params).toMatchObject({ printStock: silverPaper, extendedDynamicRange: true });
  });

  it('normalizes both active and offline clipboard targets without copying solved colour values', async () => {
    session.sessionStore.setState({ clipboard: { groups: ['filmAndPaper'], settings: invalidSilver(), sourceName: 'silver' },
      picked: ['/owned/a.ARW', '/owned/b.ARW'] });
    await session.pasteSettings();
    expect(session.sessionStore.getState().sidecar.params.printStock).toBe(silverPaper);
    const saved = fake.save.mock.calls.find(([path]) => path === '/owned/b.ARW');
    expect(decodeSidecar(saved?.[1]).params).toMatchObject({ printStock: silverPaper, extendedDynamicRange: true });
  });

  it('sends extended_dynamic_range=false when switching to uncalibrated film and restores on Portra 400', async () => {
    const initial = structuredClone(newSidecar());
    initial.params.filmStock = 'kodak_portra_400';
    initial.params.printStock = 'kodak_2383';
    initial.params.extendedDynamicRange = true;
    session.sessionStore.setState({ sidecar: initial });

    session.selectFilmStock('kodak_vision3_50d');
    await vi.advanceTimersByTimeAsync(1000);
    expect(session.sessionStore.getState().sidecar.params.extendedDynamicRange).toBe(true);
    expect(fake.setParams).toHaveBeenCalledWith('s1', expect.objectContaining({
      film_stock: 'kodak_vision3_50d',
      print_stock: 'kodak_2383',
      extended_dynamic_range: false,
    }));

    fake.setParams.mockClear();
    session.selectFilmStock('kodak_portra_400');
    await vi.advanceTimersByTimeAsync(1000);
    expect(fake.setParams).toHaveBeenCalledWith('s1', expect.objectContaining({
      film_stock: 'kodak_portra_400',
      extended_dynamic_range: true,
    }));
  });
});

describe('positive film uses direct scanning at every session door', () => {
  it('reorders filmstrip entries without moving the open frame or editing its parameters', () => {
    const names = ['/owned/a.ARW', '/owned/b.ARW', '/owned/c.ARW'];
    const frames = names.map((path) => ({ path, name: path, size: 1, mtime_ms: 1 }));
    session.sessionStore.setState({ frames, picked: names.slice(0, 2) });
    const before = session.sessionStore.getState();
    session.moveFrame(names[0]!, names[2]!);
    expect(session.sessionStore.getState().frames.map((f) => f.path)).toEqual([names[1], names[2], names[0]]);
    expect(session.sessionStore.getState()).toMatchObject({ selection: before.selection, picked: before.picked, engineSession: 's1' });
    expect(session.sessionStore.getState().sidecar).toBe(before.sidecar);
    session.sessionStore.setState({ batchExporting: true });
    session.moveFrame(names[0]!, names[1]!);
    expect(session.sessionStore.getState().frames.at(-1)?.path).toBe(names[0]);
  });
  it.each(SLIDES)('selecting %s retains the paper and sends scan_film=true', async (filmStock) => {
    const printStock = session.sessionStore.getState().sidecar.params.printStock;
    // The film picker's real callback enters here.
    session.setParams((p) => ({ ...p, filmStock }));
    expect(session.sessionStore.getState().sidecar.params).toMatchObject({ filmStock, printStock, scanFilm: true });
    expect(fake.setParams).toHaveBeenCalledWith('s1', expect.objectContaining({ film_stock: filmStock, scan_film: true }));
    await session.flushSave();
    expect(decodeSidecar(fake.save.mock.calls.at(-1)?.[1]).params).toMatchObject({ filmStock, printStock, scanFilm: true });
  });

  it('selecting a slide and enabling direct scanning form one undo step', () => {
    const original = session.sessionStore.getState().sidecar.params;
    session.setParams((p) => ({ ...p, filmStock: SLIDES[0]! }));
    expect(session.sessionStore.getState().undo).toHaveLength(1);
    session.undo();
    expect(session.sessionStore.getState().sidecar.params).toEqual(original);
    session.redo();
    expect(session.sessionStore.getState().sidecar.params).toMatchObject({ filmStock: SLIDES[0], scanFilm: true, printStock: original.printStock });
  });

  it('normalizes a restored legacy undo entry too', () => {
    session.sessionStore.setState({ undo: [slideSidecar()] });
    session.undo();
    expect(session.sessionStore.getState().sidecar.params.scanFilm).toBe(true);
  });

  it('preserves intentional direct scanning for negatives, including after leaving a slide', () => {
    session.setParams((p) => ({ ...p, scanFilm: true }));
    session.setParams((p) => ({ ...p, filmStock: SLIDES[0]! }));
    session.setParams((p) => ({ ...p, filmStock: 'kodak_portra_400' }));
    session.setParams((p) => ({ ...p, exposureCompensationEV: 1 }));
    expect(session.sessionStore.getState().sidecar.params.scanFilm).toBe(true);
    session.setParams((p) => ({ ...p, scanFilm: false }));
    expect(session.sessionStore.getState().sidecar.params.scanFilm).toBe(false);
  });

  it.each(SLIDES)('returning from %s to Ektar follows its declared paper, with the earlier pairing restored by undo', async (filmStock) => {
    const released = new StockCatalog(stockData.stocks);
    const before = session.sessionStore.getState().sidecar;
    session.sessionStore.setState({ catalog: released, sidecar: { ...before, params: { ...before.params, printStock: 'kodak_supra_endura' } } });
    const printStock = released.stock('kodak_ektar_100')!.targetPrint;
    expect(printStock).toBe('kodak_portra_endura');
    session.selectFilmStock(filmStock);
    expect(session.sessionStore.getState().sidecar.params.printStock).toBe('kodak_supra_endura');
    await vi.advanceTimersByTimeAsync(1000);
    fake.setParams.mockClear();
    session.selectFilmStock('kodak_ektar_100');
    expect(session.sessionStore.getState().sidecar.params).toMatchObject({ filmStock: 'kodak_ektar_100', scanFilm: false, printStock });
    await vi.advanceTimersByTimeAsync(1000);
    expect(fake.setParams).toHaveBeenCalledWith('s1', expect.objectContaining({ film_stock: 'kodak_ektar_100', scan_film: false }));
    await session.flushSave();
    expect(decodeSidecar(fake.save.mock.calls.at(-1)?.[1]).params.scanFilm).toBe(false);
    session.undo();
    expect(session.sessionStore.getState().sidecar.params).toMatchObject({ filmStock, scanFilm: true, printStock: 'kodak_supra_endura' });
    session.redo();
    expect(session.sessionStore.getState().sidecar.params).toMatchObject({ scanFilm: false, printStock });
  });

  it('reselecting a saved negative restores printing without resetting other edits', () => {
    session.sessionStore.setState({ sidecar: { ...newSidecar(), params: { ...newSidecar().params, filmStock: 'kodak_ektar_100', scanFilm: true, exposureCompensationEV: 1.5 } } });
    session.selectFilmStock('kodak_ektar_100');
    expect(session.sessionStore.getState().sidecar.params).toMatchObject({ scanFilm: false, exposureCompensationEV: 1.5 });
    session.setParams((p) => ({ ...p, scanFilm: true }));
    session.setParams((p) => ({ ...p, exposureCompensationEV: 2 }));
    expect(session.sessionStore.getState().sidecar.params.scanFilm).toBe(true);
  });

  it('repairs a saved slide before its first open and persists the repair', async () => {
    fake.load.mockResolvedValue(encodeSidecar(slideSidecar()));
    await session.select('/owned/old-slide.ARW');
    expect(fake.open).toHaveBeenCalledWith('/owned/old-slide.ARW', expect.objectContaining({ scan_film: true }), expect.anything(), 1);
    expect(session.sessionStore.getState().undo).toHaveLength(0);
    await session.flushSave();
    expect(decodeSidecar(fake.save.mock.calls.at(-1)?.[1]).params.scanFilm).toBe(true);
  });

  it('repairs pasted film settings for the active frame and offline frames', async () => {
    fake.load.mockResolvedValue(encodeSidecar(newSidecar()));
    session.sessionStore.setState({
      clipboard: { groups: ['filmAndPaper'], settings: slideSidecar(), sourceName: 'legacy' },
      picked: ['/owned/a.ARW', '/owned/b.ARW'],
    });
    await session.pasteSettings();
    expect(session.sessionStore.getState().sidecar.params.scanFilm).toBe(true);
    const offline = fake.save.mock.calls.find(([path]) => path === '/owned/b.ARW');
    expect(decodeSidecar(offline?.[1]).params.scanFilm).toBe(true);
  });

  it('repairs invalid offline settings on sync even if the clip itself is unchanged', async () => {
    const sc = slideSidecar();
    session.sessionStore.setState({ sidecar: sc, picked: ['/owned/a.ARW', '/owned/b.ARW'] });
    fake.load.mockResolvedValue(encodeSidecar(sc));
    await session.syncSettings();
    expect(fake.save).toHaveBeenCalledWith('/owned/b.ARW', expect.objectContaining({ params: expect.objectContaining({ scanFilm: true }) }));
  });

  it('pastes a PV2 look to the open and offline photos and restores the prior look on undo', async () => {
    const hello = { process_versions: [1, 2] } as HelloResult;
    const lut = { id: 'org.example.look', version: '2.0.0' };
    const lookLut = { ...lut, strength: 37 };
    const source = { ...newSidecar(), processVersion: 2 as const };
    source.adjustments = { ...source.adjustments, lookLut };
    const old = { ...lut, version: '1.0.0' };
    const target = { ...newSidecar(), processVersion: 2 as const, packs: { lut: old } };
    target.adjustments = { ...target.adjustments, lookLut: { ...old, strength: 37 } };
    session.sessionStore.setState({
      hello, hostState: { phase: 'ready', hello }, sidecar: source, clipboardGroups: ['postGrade'],
    });
    session.copySettings();
    const picked = ['/owned/a.ARW', '/owned/b.ARW'];
    session.sessionStore.setState({ sidecar: target, picked });
    fake.load.mockResolvedValue(encodeSidecar(target));
    await session.pasteSettings();
    await session.flushSave();
    for (const path of picked) {
      const saved = fake.save.mock.calls.find(([name]) => name === path)?.[1];
      expect(saved).toMatchObject({ processVersion: 2, adjustments: { lookLut }, packs: { lut } });
    }
    session.undo();
    expect(session.sessionStore.getState().sidecar.adjustments.lookLut).toEqual(target.adjustments.lookLut);
    session.redo();
    expect(session.sessionStore.getState().sidecar.adjustments.lookLut).toEqual(lookLut);
  });

  it('keeps the exact pinned film and paper with Copy/Paste and Sync, including an offline frame', async () => {
    const film = { id: 'org.example.film', version: '1.0.0' };
    const print = { id: 'org.example.print', version: '1.0.0' };
    const border = { id: 'org.example.border', version: '1.0.0' };
    const preset = { id: 'org.example.preset', version: '1.0.0' };
    const params = { ...newSidecar().params, filmStock: 'packed_film', printStock: 'packed_paper' };
    const source = { ...newSidecar(), params, packs: { film, print } };
    const old = { ...film, version: '0.9.0' };
    const target = { ...newSidecar(), params, border: 'target-card', packs: { film: old, border, preset } };
    // Material validation resolves both pins. Later rendering still sees
    // the original unavailable runtime roots in this clipboard-only fixture.
    fake.profileRoots.mockResolvedValueOnce(['film-v1']).mockResolvedValueOnce(['paper-v1']);
    // Neither pack is active. Pasting must keep the source pins and IDs,
    // never look up an unpinned stock or replace either one with a built-in.
    session.sessionStore.setState({ sidecar: source, clipboardGroups: ['filmAndPaper'] });
    session.copySettings();
    session.sessionStore.setState({ sidecar: target, stalePacks: [old], picked: ['/owned/a.ARW', '/owned/b.ARW'] });
    fake.load.mockResolvedValue(encodeSidecar(target));
    await session.pasteSettings(); await session.flushSave();
    const saved = (path: string) => decodeSidecar(fake.save.mock.calls.find(([name]) => path === name)?.[1]);
    for (const path of ['/owned/a.ARW', '/owned/b.ARW']) {
      expect(saved(path)).toMatchObject({ params, border: 'target-card', packs: { film, print, border, preset } });
    }
    expect(fake.setParams).not.toHaveBeenCalled();
    expect(session.sessionStore.getState().stalePacks).not.toContain(old);
    fake.save.mockClear();
    fake.profileRoots.mockResolvedValueOnce(['film-v1']).mockResolvedValueOnce(['paper-v1']);
    await session.syncSettings(['filmAndPaper']);
    expect(saved('/owned/b.ARW').packs).toEqual({ film, print, border, preset });
  });

  it('does not repair an old packed stock using the active version’s different polarity or paper pairing', async () => {
    const film = { id: 'org.example.film', version: '1.0.0' };
    fake.profileRoots.mockResolvedValueOnce(['film-v1']).mockResolvedValueOnce(['paper-v1']);
    const activeFilm = { ...film, version: '2.0.0' };
    const print = { id: 'org.example.print', version: '1.0.0' };
    const packedFilm = { id: 'packed_film', name: 'Packed film', stage: 'filming', use: 'still', type: 'positive',
      hasPreviewLUT: false, monochrome: true, pack: activeFilm };
    const packedPaper = { id: 'packed_paper', name: 'Packed paper', stage: 'printing', use: 'still', type: 'positive',
      hasPreviewLUT: false, pack: print };
    const params = { ...newSidecar().params, filmStock: packedFilm.id, printStock: packedPaper.id, scanFilm: false };
    const source = { ...newSidecar(), params, packs: { film, print } };
    session.sessionStore.setState({
      catalog: new StockCatalog([...stockData.stocks, packedFilm, packedPaper]),
      clipboard: { groups: ['filmAndPaper'], settings: source, sourceName: 'old version' },
    });
    await session.pasteSettings(); await session.flushSave();
    expect(decodeSidecar(fake.save.mock.calls.at(-1)?.[1])).toMatchObject({
      params: { filmStock: packedFilm.id, printStock: packedPaper.id, scanFilm: false }, packs: { film, print },
    });
  });

  it('clears stale live profile references when pasting built-in stocks', async () => {
    const unavailable = { id: 'org.example.unavailable', version: '1.0.0' };
    const builtIn = newSidecar();
    session.sessionStore.setState({
      sidecar: { ...builtIn, packs: { film: unavailable } }, stalePacks: [unavailable],
      clipboard: { groups: ['filmAndPaper'], settings: builtIn, sourceName: 'studio' },
    });
    await session.pasteSettings(); await session.flushSave();
    expect(session.sessionStore.getState().stalePacks).toEqual([]);
    expect(decodeSidecar(fake.save.mock.calls.at(-1)?.[1]).packs).toBeUndefined();
  });

  it('waits for the catalog before opening restored settings on startup', async () => {
    let resolveCatalog!: (value: StockCatalog) => void;
    fake.loadCatalog.mockReturnValue(new Promise<StockCatalog>((resolve) => { resolveCatalog = resolve; }));
    session.sessionStore.setState({ catalog: new StockCatalog([]), hostState: { phase: 'starting' }, engineSession: null, sidecar: slideSidecar() });
    const boot = session.boot();
    await vi.advanceTimersByTimeAsync(0);
    expect(fake.open).not.toHaveBeenCalled();
    resolveCatalog(catalog);
    await boot;
    await vi.advanceTimersByTimeAsync(0);
    expect(fake.open).toHaveBeenCalledWith('/owned/a.ARW', expect.objectContaining({ scan_film: true }), expect.anything(), 1);
  });

  it('normalizes restored settings before reopening after a host restart', async () => {
    await session.boot();
    await vi.advanceTimersByTimeAsync(0);
    fake.open.mockClear();
    session.sessionStore.setState({ sidecar: slideSidecar() });
    fake.onState?.({ phase: 'restarting', reason: 'test restart', attempt: 1 });
    fake.onState?.({ phase: 'ready', hello: {} as HelloResult });
    await vi.advanceTimersByTimeAsync(0);
    expect(fake.open).toHaveBeenCalledWith('/owned/a.ARW', expect.objectContaining({ scan_film: true }), expect.anything(), 1);
  });
});


describe('startup state ordering', () => {
  it('does not let an older starting snapshot overwrite the ready event', async () => {
    let resolveState!: (state: HostState) => void;
    fake.state.mockReturnValue(new Promise<HostState>((resolve) => { resolveState = resolve; }));
    session.sessionStore.setState({ hostState: { phase: 'starting' }, engineSession: null });
    const pending = session.boot();
    await vi.advanceTimersByTimeAsync(0);
    fake.onState?.(ready);
    resolveState({ phase: 'starting' });
    await pending;
    expect(session.sessionStore.getState().hostState.phase).toBe('ready');
  });

  it('shows a startup IPC failure instead of waiting forever', async () => {
    fake.state.mockRejectedValue(new Error('IPC unavailable'));
    session.sessionStore.setState({ hostState: { phase: 'starting' }, engineSession: null });
    await session.boot();
    expect(session.sessionStore.getState().hostState).toMatchObject({ phase: 'failed', reason: expect.stringContaining('IPC unavailable') });
  });
});


describe('feedback: reset the full capture setup', () => {
  it('resets stocks, effects and camera decode together, preserves crop/grade and undoes once', () => {
    const before = newSidecar();
    before.params = { ...before.params, filmStock: 'kodak_ektar_100', printStock: 'kodak_supra_endura', grainActive: false, exposureCompensationEV: 2, printBrightnessStops: 1 };
    before.decode = { ...before.decode, whiteBalance: 'Custom', temperature: 3200 };
    before.adjustments = { ...before.adjustments, exposure: 0.5 };
    before.geometry = { ...before.geometry, quarterTurns: 1 };
    session.sessionStore.setState({ sidecar: before });
    session.resetParams();
    const after = session.sessionStore.getState();
    expect(after.sidecar.params).toEqual(newSidecar().params);
    expect(after.sidecar.decode).toEqual(newSidecar().decode);
    expect(after.sidecar.adjustments).toEqual(before.adjustments);
    expect(after.sidecar.geometry).toEqual(before.geometry);
    expect(after.undo).toHaveLength(1);
    session.undo();
    expect(session.sessionStore.getState().sidecar.params).toEqual(before.params);
    expect(session.sessionStore.getState().sidecar.decode).toEqual(before.decode);
  });
});

describe('explicit import scope', () => {
  const entry = (path: string): FileEntry => ({ path, name: path.split('/').pop()!, size: 1, mtime_ms: 0 });
  const one = entry('/owned/new.ARW');
  const old = [entry('/owned/old-roll/a.NEF'), entry('/owned/old-roll/b.NEF')];

  beforeEach(() => {
    session.sessionStore.setState({ selection: null, engineSession: null, frames: [], picked: [] });
    fake.listImages.mockResolvedValue([one, ...old]);
    fake.expandPaths.mockImplementation(async (paths) => paths.map(entry));
  });

  it('stays empty after restart, then opens only the requested file despite a saved folder', async () => {
    const { settingsStore } = await import('./settings');
    settingsStore.getState().set('lastFolder', '/owned/old-roll');
    await session.boot();
    expect(session.sessionStore.getState().frames).toEqual([]);
    await session.openPaths([one.path]);
    expect(session.sessionStore.getState().frames).toEqual([one]);
    expect(session.sessionStore.getState().selection).toBe(one.path);
    expect(fake.listImages).not.toHaveBeenCalled();
  });

  it('replaces an existing roll with explicitly selected files, even if they were already in it', async () => {
    session.sessionStore.setState({ frames: [one, ...old] });
    await session.openPaths([one.path, old[0]!.path]);
    expect(session.sessionStore.getState().frames).toEqual([one, old[0]]);
    expect(fake.listImages).not.toHaveBeenCalled();
  });

  it('still imports folder contents through both folder and dropped-path doors', async () => {
    fake.listImages.mockResolvedValue(old);
    await session.openFolder('/owned/old-roll');
    expect(session.sessionStore.getState().frames).toEqual(old);
    fake.expandPaths.mockResolvedValue([one, ...old]);
    await session.openPaths(['/owned']);
    expect(session.sessionStore.getState().frames).toEqual([one, ...old]);
  });

  it('does not change the library during batch export or for empty/unsupported input', async () => {
    session.sessionStore.setState({ frames: old, batchExporting: true });
    await session.openPaths([one.path]);
    expect(fake.expandPaths).not.toHaveBeenCalled();
    session.sessionStore.setState({ batchExporting: false });
    await session.openPaths([]);
    fake.expandPaths.mockResolvedValue([]);
    await session.openPaths(['/owned/readme.txt']);
    expect(session.sessionStore.getState().frames).toEqual(old);
  });
});


describe('content-pack refs in editor edits', () => {
  it('keeps a pinned border and the history of the applied preset through a film edit', () => {
    const border = { id: 'org.example.border', version: '1.0.0' };
    const preset = { id: 'org.example.preset', version: '1.0.0' };
    const sidecar = { ...newSidecar(), border: 'custom-card', packs: { border, preset } };
    session.sessionStore.setState({ sidecar });
    session.setParams((p) => ({ ...p, exposureCompensationEV: p.exposureCompensationEV + 1 }));
    expect(session.sessionStore.getState().sidecar.packs).toEqual({ border, preset });
  });

  it('persists a preset pack ref even when the applied values did not change', async () => {
    const preset = { id: 'org.example.preset', version: '1.0.0' };
    session.setPresetPackRef(preset);
    await session.flushSave();
    expect(decodeSidecar(fake.save.mock.calls.at(-1)?.[1]).packs).toEqual({ preset });
  });

  it('re-links an absent border version explicitly and leaves the rendered photograph open', async () => {
    const { registerPackPaperStyles } = await import('@shared/instantFrame');
    const border = { id: 'org.example.border', version: '1.0.0' };
    const next = { ...border, version: '2.0.0' };
    session.sessionStore.setState({ sidecar: { ...newSidecar(), border: 'custom-card', packs: { border } } });
    registerPackPaperStyles([{ id: 'custom-card', name: { en: 'Card', zh: '卡片' }, group: 'classic',
      base: [1, 2, 3], accent: [4, 5, 6], ink: [7, 8, 9], pattern: 'solid', frequency: 0, duty: 0, pack: next }]);
    expect(session.sessionStore.getState().sidecar.packs?.border).toEqual(border);
    await session.relinkPacks();
    expect(decodeSidecar(fake.save.mock.calls.at(-1)?.[1]).packs).toEqual({ border: next });
    expect(fake.open).not.toHaveBeenCalled();
    expect(session.sessionStore.getState().engineSession).toBe('s1');
  });

  it('undoes and redoes a packed stock together with its exact pin', () => {
    const film = { id: 'org.example.film', version: '1.0.0' };
    const packed = { id: 'pack-film-stock', name: 'Pack film', stage: 'filming', use: 'still',
      type: 'negative', hasPreviewLUT: false, pack: film };
    const before = session.sessionStore.getState().sidecar.params.filmStock;
    session.sessionStore.setState({ catalog: new StockCatalog([packed]) });
    session.selectFilmStock(packed.id);
    session.undo();
    expect(session.sessionStore.getState().sidecar.params.filmStock).toBe(before);
    expect(session.sessionStore.getState().sidecar.packs?.film).toBeUndefined();
    session.redo();
    expect(session.sessionStore.getState().sidecar.params.filmStock).toBe(packed.id);
    expect(session.sessionStore.getState().sidecar.packs?.film).toEqual(film);
  });

  it('rebuilds live film and print from new roots when a profile version changes without changing the stock id', async () => {
    const old = { id: 'org.example.film', version: '1.0.0' };
    const current = { ...old, version: '2.0.0' };
    const packed = { id: 'pack-film-stock', name: 'Pack film', stage: 'filming', use: 'still',
      type: 'negative', hasPreviewLUT: false, pack: current };
    session.sessionStore.setState({ catalog: new StockCatalog([packed]) });
    const initial = session.sessionStore.getState().sidecar;
    const sidecar = { ...initial, params: { ...initial.params, filmStock: packed.id }, packs: { film: old } };
    session.sessionStore.setState({ sidecar });
    fake.profileRoots.mockResolvedValueOnce(['C:/Packs/org.example.film/1.0.0/files']);
    await session.requestPrint({ full: false });
    fake.setParams.mockClear();
    fake.render.mockClear();
    session.sessionStore.setState({ sidecar: { ...sidecar, packs: { film: current } } });
    fake.profileRoots.mockResolvedValueOnce(['C:/Packs/org.example.film/2.0.0/files']);
    await session.requestPrint({ full: false });
    expect(fake.setProfileRoots).toHaveBeenLastCalledWith(['C:/Packs/org.example.film/2.0.0/files']);
    expect(fake.setParams).toHaveBeenCalledWith('s1', expect.objectContaining({
      film_stock: packed.id, print_stock: sidecar.params.printStock,
    }));
    const setRoots = fake.setProfileRoots.mock.invocationCallOrder.at(-1)!;
    expect(setRoots).toBeLessThan(fake.setParams.mock.invocationCallOrder[0]!);
    expect(fake.setParams.mock.invocationCallOrder[0]).toBeLessThan(fake.render.mock.invocationCallOrder[0]!);
  });

  it('develops an available exact profile pin without an active catalogue row', async () => {
    const pin = { id: 'org.example.profile', version: '1.0.0' };
    const saved = newSidecar();
    saved.params.filmStock = 'retained_profile';
    saved.packs = { film: pin };
    fake.load.mockResolvedValue(encodeSidecar(saved));
    fake.profileRoots.mockResolvedValue(['C:/Packs/profile/1.0.0/files']);
    await session.select('/owned/retained.ARW');
    expect(fake.profileRoots).toHaveBeenCalledWith([pin]);
    expect(fake.setProfileRoots).toHaveBeenCalledWith(['C:/Packs/profile/1.0.0/files']);
    expect(fake.open).toHaveBeenCalledWith('/owned/retained.ARW', expect.objectContaining({ film_stock: 'retained_profile' }), expect.anything(), 1);
    expect(session.sessionStore.getState().sidecar.packs).toEqual({ film: pin });
    expect(session.sessionStore.getState().stalePacks).toEqual([]);
  });

  it('does not develop an unavailable exact profile pin or replace it', async () => {
    const pin = { id: 'org.example.profile', version: '1.0.0' };
    const saved = newSidecar();
    saved.params.filmStock = 'retained_profile';
    saved.packs = { film: pin };
    fake.load.mockResolvedValue(encodeSidecar(saved));
    await session.select('/owned/incompatible.ARW');
    expect(fake.profileRoots).toHaveBeenCalledWith([pin]);
    expect(fake.open).not.toHaveBeenCalled();
    expect(session.sessionStore.getState()).toMatchObject({
      sidecar: { packs: { film: pin }, params: { filmStock: 'retained_profile' } }, stalePacks: [pin],
    });
  });

  it('revalidates an already running profile after installed packs change', async () => {
    const pin = { id: 'org.example.profile', version: '1.0.0' };
    const saved = newSidecar();
    saved.params.filmStock = 'retained_profile';
    saved.packs = { film: pin };
    fake.load.mockResolvedValue(encodeSidecar(saved));
    fake.profileRoots.mockResolvedValue(['C:/Packs/profile/1.0.0/files']);
    await session.select('/owned/retained.ARW');

    fake.setParams.mockClear();
    fake.render.mockClear();
    fake.profileRoots.mockResolvedValue([]);
    await session.refreshPackCatalog();
    await session.requestPrint();
    expect(fake.setParams).not.toHaveBeenCalled();
    expect(fake.render).not.toHaveBeenCalled();
    expect(session.sessionStore.getState().stalePacks).toEqual([pin]);

    fake.profileRoots.mockResolvedValue(['C:/Packs/profile/1.0.0/files']);
    await session.refreshPackCatalog();
    await session.requestPrint();
    expect(fake.setParams).toHaveBeenCalledWith(expect.any(String), expect.objectContaining({ film_stock: 'retained_profile' }));
    expect(session.sessionStore.getState().stalePacks).toEqual([]);
  });

  it('uses newly selected pack roots before sending the stock to the live host', async () => {
    const film = { id: 'org.example.film', version: '1.0.0' };
    const packed = { id: 'pack-film-stock', name: 'Pack film', stage: 'filming', use: 'still',
      type: 'negative', hasPreviewLUT: false, pack: film };
    session.sessionStore.setState({ catalog: new StockCatalog([packed]) });
    fake.profileRoots.mockResolvedValueOnce(['C:/Packs/org.example.film/1.0.0/files']);
    session.selectFilmStock(packed.id);
    await vi.waitFor(() => expect(fake.setParams).toHaveBeenCalledWith('s1', expect.objectContaining({ film_stock: packed.id })));
    expect(fake.profileRoots).toHaveBeenCalledWith([film]);
    expect(fake.setProfileRoots).toHaveBeenCalledWith(['C:/Packs/org.example.film/1.0.0/files']);
    expect(fake.setProfileRoots.mock.invocationCallOrder[0]).toBeLessThan(fake.setParams.mock.invocationCallOrder[0]!);
  });
});

describe('curated film look transitions', () => {
  const slide = 'fujifilm_provia_100f', negative = 'kodak_ektar_100';
  const airy = 'builtin:fuji-sp3000-airy';
  const released = new StockCatalog(stockData.stocks);
  const current = () => session.sessionStore.getState().sidecar;
  beforeEach(() => { session.sessionStore.setState({ catalog: released }); });

  it.each([slide, negative, 'fujifilm_pro_400h'])('restores the direct pick for %s, even after re-opening', async stock => {
    const { applyBuiltinPreset } = await import('./presets');
    session.selectFilmStock(stock);
    const direct = current().params;
    expect(applyBuiltinPreset(airy)).toBe(true);
    expect(current().params.scannerModel).toBe('frontier_sp3000');
    session.setParams(p => ({ ...p, yFilterShift: 0.4, effects: { ...p.effects, glare: 1.6 } }));
    session.setAdjustments(a => ({ ...a, exposure: 0.75 }));
    await session.flushSave();
    const saved = fake.save.mock.calls.at(-1)![1];
    expect(saved).toMatchObject({ curatedLookId: airy });
    session.sessionStore.setState({ sidecar: decodeSidecar(JSON.parse(JSON.stringify(saved))) });
    session.selectFilmStock(stock);
    expect(current().params).toEqual(direct);
    expect(encodeSidecar(current())).not.toHaveProperty('curatedLookId');
    expect(current().adjustments.exposure).toBe(0);
    session.undo();
    expect(current().adjustments.exposure).toBe(0.75);
    expect(current().params.scannerModel).toBe('frontier_sp3000');
    session.redo();
    expect(current().params).toEqual(direct);
    session.undo();
    session.selectFilmStock(negative);
    expect(current().params.scannerModel).toBe('off');
  });

  it('resets the global recipe in one step while keeping the photograph and local work', async () => {
    const { applyBuiltinPreset } = await import('./presets');
    const sc = current();
    const local = [createLocalAdjustment('linear')], dodgeBurn = [createDodgeBurnLayer('brush')];
    const photo = {
      geometry: { ...sc.geometry, crop: { x: 0.1, y: 0.1, width: 0.8, height: 0.8 } },
      decode: { ...sc.decode, whiteBalance: 'custom', temperature: 5100 },
      retouch: [createRetouchOp({ strokes: [{ points: [[0.3, 0.5]], radius: 0.02 }] })],
    };
    session.sessionStore.setState({ sidecar: { ...sc, ...photo,
      params: { ...sc.params, filmFrame: 'custom', sideLengthMM: 40, filmFormatMM: 60,
        scannerLensBlur: 1, printBrightnessStops: -0.5, effects: { ...sc.params.effects, grain: 0.6 } },
      adjustments: { ...sc.adjustments, contrast: 12, local, dodgeBurn },
    } });
    const before = current();
    applyBuiltinPreset(airy);
    expect(current()).toMatchObject({ ...photo, adjustments: { contrast: 0, local, dodgeBurn },
      params: { filmFrame: sc.params.filmFrame, sideLengthMM: 24, printBrightnessStops: 0.45, scannerLensBlur: 0.4, effects: { grain: sc.params.effects.grain } } });
    session.undo();
    expect(current().params).toEqual(before.params);
    expect(current().adjustments).toEqual(before.adjustments);
    session.redo();
    session.selectFilmStock(negative);
    expect(current()).toMatchObject({ ...photo, adjustments: { contrast: 0, local, dodgeBurn },
      params: { printBrightnessStops: 0, scannerModel: 'off', diffusionFilter: { active: false } } });
  });

  it('starts clean even when switching looks or applying the same one again', async () => {
    const { applyBuiltinPreset } = await import('./presets');
    applyBuiltinPreset(airy);
    const clean = current();
    for (const id of ['builtin:gold-200-vintage', airy]) {
      applyBuiltinPreset(id);
      session.setParams(p => ({ ...p, mFilterShift: 0.4 }));
      session.setAdjustments(a => ({ ...a, contrast: 17 }));
      applyBuiltinPreset(airy);
      expect(current().params).toEqual(clean.params);
      expect(current().adjustments).toEqual(clean.adjustments);
    }
  });

  it('resets every built-in on a trial pick, including its paper and development settings', async () => {
    const { applyBuiltinPreset } = await import('./presets');
    const { BUILTIN_FILM_PRESETS } = await import('@shared/presets');
    session.selectFilmStock(negative);
    const direct = current().params;
    for (const preset of BUILTIN_FILM_PRESETS) {
      expect(applyBuiltinPreset(preset.id)).toBe(true);
      expect(current().curatedLookId).toBe(preset.id);
      session.selectFilmStock(negative, true);
      expect(current().params).toEqual(direct);
    }
  });

  it('clears a PV2 global LUT and its pins together and restores them on undo', async () => {
    const { applyBuiltinPreset } = await import('./presets');
    const lut = { id: 'org.example.look', version: '2.0.0' };
    const lookLut = { ...lut, strength: 37 };
    const sc = { ...current(), processVersion: 2, packs: { lut }, adjustments: { ...current().adjustments, lookLut } };
    session.sessionStore.setState({ sidecar: decodeSidecar(encodeSidecar(sc)) });
    applyBuiltinPreset(airy);
    expect(encodeSidecar(current())).not.toHaveProperty('adjustments.lookLut');
    expect(encodeSidecar(current())).not.toHaveProperty('packs.lut');
    session.undo();
    expect(current()).toMatchObject({ packs: { lut }, adjustments: { lookLut } });
  });

  it('clears the curated selection on a stock paste but keeps it for exposure-only edits', async () => {
    const { applyBuiltinPreset } = await import('./presets');
    const { applyClip, clipChanges } = await import('@shared/clipboard');
    applyBuiltinPreset(airy);
    const target = current();
    const source = { ...target, curatedLookId: undefined };
    const clip = { groups: ['filmAndPaper' as const], settings: source, sourceName: 'plain' };
    expect(clipChanges({ ...clip, settings: target }, target)).toBe(false);
    expect(clipChanges(clip, target)).toBe(true);
    expect(applyClip(clip, target).curatedLookId).toBeUndefined();
    expect(applyClip({ ...clip, groups: ['exposure'] }, target).curatedLookId).toBe(airy);
  });

  it.each(['personal', 'packed'])('rejects a %s preset without changing the grade, pack, history or disk', async (id) => {
    const { applyPreset, presetsStore } = await import('./presets');
    const previous = { id: 'org.example.look', version: '1.0.0' };
    const before = { ...current(), packs: { preset: previous } };
    session.sessionStore.setState({ sidecar: before });
    const params = { ...before.params, autoExposure: false, sceneLatitude: { ...before.params.sceneLatitude,
      active: true, highlightRoom: 1, shadowRoom: 1, highlightKnee: 0, shadowKnee: 1 } };
    const patch = { name: 'Look', createdAt: 0, params, adjustments: { ...before.adjustments, contrast: 17 } };
    const pack = id === 'packed' ? { ...previous, version: '2.0.0' } : undefined;
    presetsStore.setState({ presets: [{ ...patch, id, pack }] });
    expect(applyPreset(id)).toBe(false);
    expect(session.sessionStore.getState().latitude.refusal?.code).toBe('knees_cross');
    expect(current()).toBe(before);
    expect(session.sessionStore.getState().undo).toHaveLength(0);
    expect(await session.flushSave()).toBe(true);
    expect(fake.save).not.toHaveBeenCalled();
    expect(fake.setParams).not.toHaveBeenCalled();
  });

  it('accepts a grade-only preset and pins a pack with identical values', async () => {
    const { applyPreset, presetsStore } = await import('./presets');
    const before = current();
    const pack = { id: 'org.example.look', version: '1.0.0' };
    const patch = { name: 'Look', createdAt: 0, params: before.params, adjustments: { ...before.adjustments, contrast: 17 } };
    presetsStore.setState({ presets: [{ ...patch, id: 'grade' }, { ...patch, id: 'packed', pack }] });
    expect(applyPreset('grade')).toBe(true);
    expect(current().params).toBe(before.params);
    const grade = current().adjustments;
    expect(grade.contrast).toBe(17);
    expect(applyPreset('packed')).toBe(true);
    expect(current().adjustments).toBe(grade);
    expect(current().packs?.preset).toEqual(pack);
    expect(await session.flushSave()).toBe(true);
    expect(decodeSidecar(fake.save.mock.calls.at(-1)?.[1])).toMatchObject({ adjustments: { contrast: 17 }, packs: { preset: pack } });
  });

  it('does not carry a curated reset into a personal preset on the same stock', async () => {
    const { applyBuiltinPreset, applyPreset, presetsStore } = await import('./presets');
    applyBuiltinPreset(airy);
    presetsStore.setState({ presets: [{ id: 'mine', createdAt: 0, name: 'Mine', params: current().params,
      adjustments: { ...current().adjustments, contrast: 17 } }] });
    expect(applyPreset('mine')).toBe(true);
    session.selectFilmStock(negative);
    expect(current().adjustments.contrast).toBe(17);
  });

  it('keeps ordinary stock edits, even on an unmarked photo with a similar scanner setup', () => {
    session.selectFilmStock('fujifilm_pro_400h');
    session.setParams(p => ({ ...p, scannerModel: 'frontier_sp3000', printBrightnessStops: 0.45 }));
    session.setAdjustments(a => ({ ...a, contrast: 17 }));
    for (const stock of [slide, negative]) {
      session.selectFilmStock(stock);
      expect(current().params).toMatchObject({ scannerModel: 'frontier_sp3000', printBrightnessStops: 0.45 });
      expect(current().adjustments.contrast).toBe(17);
    }
  });
});
