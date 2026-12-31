import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ALL_FEATURES } from '@shared/params';
import type { HelloResult } from '@shared/protocol';
import { encodeSidecar, newSidecar } from '@shared/sidecar';
import { StockCatalog } from '@shared/stocks';
import type * as SessionModule from './session';
import type { DisplayCacheDescriptor } from './displayCache';
import stockData from '../../../assets/FilmStocks/StockCatalog.json';

const fake = vi.hoisted(() => ({
  render: vi.fn(),
  load: vi.fn(),
  save: vi.fn(),
  key: vi.fn(),
  thumbnail: vi.fn(),
  invalidate: vi.fn(),
  thumb: vi.fn(),
}));

vi.mock('../ports/host', () => ({
  HostCallError: class extends Error {},
  hostPort: () => ({
    renderView: fake.render,
    render: vi.fn(),
    setParams: async () => ({}),
    close: async () => {},
    renderSource: async () => ({ width: 6, height: 4, data: new Uint8Array(96), colorSpace: 'srgb', format: 'rgba8' }),
    thumbnail: async () => { throw new Error('No embedded fixture'); },
    open: async () => ({ session: 's2', width: 6000, height: 4000, kind: 'raw', metadata: {} }),
  }),
}));
vi.mock('../platform', () => ({
  platform: () => ({ log: vi.fn(), sidecarLoad: fake.load, sidecarSave: fake.save, setTitle: async () => {} }),
  baseName: (p: string) => p.split('/').pop()!,
  dirName: (p: string) => p.slice(0, p.lastIndexOf('/')),
}));
vi.mock('./displayCache', () => ({
  displayCacheKey: fake.key,
  readDisplayCache: async () => null,
  writeDisplayCache: async () => true,
  forgetDisplayMemoryCache: vi.fn(),
  peekDisplayCache: () => null,
}));
vi.mock('./frames', () => ({ frameImages: { print: null, original: null } }));
vi.mock('../image/thumbnail', () => ({ THUMB_EDGE: 320, makeThumbFromPrint: fake.thumb }));
vi.mock('./thumbs', () => ({ thumbs: { invalidate: fake.invalidate, setPrint: fake.thumbnail, setPaused: vi.fn() } }));

let session: typeof SessionModule;
const state = () => session.sessionStore.getState();
const hello = {
  methods: ['render_view', 'render_source'],
  view_options: ['no_film', 'export_intent'],
  export_spaces: ['sRGB', 'display-p3', 'prophoto', 'adobe-rgb', 'rec2020'],
} as HelloResult;

const settle = () => vi.advanceTimersByTimeAsync(1);

beforeEach(async () => {
  vi.useFakeTimers();
  vi.resetModules();
  vi.resetAllMocks();
  vi.spyOn(performance, 'now').mockReturnValue(10000);
  fake.load.mockResolvedValue(null);
  fake.save.mockResolvedValue('');
  fake.key.mockImplementation(async (d: DisplayCacheDescriptor) => JSON.stringify(d));
  fake.thumb.mockResolvedValue('blob:fixture-thumbnail');
  fake.render.mockImplementation(async (_sid: string, tier: string, opts: { export_intent?: boolean; color_space?: string }) => ({
    width: 6,
    height: 4,
    nativeSize: { width: 6000, height: 4000 },
    data: new Uint8Array(96),
    format: 'rgba8' as const,
    colorSpace: 'sRGB',
    tier,
    reprinted: false,
    ms: 2,
    ...(opts.export_intent
      ? {
          proofStats: { pixels: 24, moved_fraction: 0.25, outside_fraction: 0.125, clipped_fraction: 0.04 },
          proofColorSpace: opts.color_space ?? 'sRGB',
        }
      : {}),
  }));
  session = await import('./session');
  const sc = structuredClone(newSidecar());
  sc.params.filmEdge.seeded = true;
  session.sessionStore.setState({
    selection: '/owned/a.ARW',
    engineSession: 's1',
    hello,
    hostState: { phase: 'ready', hello },
    gate: structuredClone(ALL_FEATURES),
    nativeSize: { width: 6000, height: 4000 },
    frameKind: 'raw',
    catalog: new StockCatalog(stockData.stocks),
    sidecar: sc,
  });
  // Settle initial frame render and any initial film-edge save timer.
  await session.requestPrint();
  await vi.advanceTimersByTimeAsync(1000);
  fake.render.mockClear();
  fake.save.mockClear();
});

afterEach(() => {
  vi.clearAllTimers();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe('live develop soft-proofing', () => {
  it('maps single-photo PV1 sRGB previews without changing fit precision or reusing matrix-only cache entries', async () => {
    const { cachedDisplayDescriptor } = await import('./displayRecipe');
    session.sessionStore.setState({ hello: { ...hello, view_formats: ['rgba8', 'rgba16'] } });
    const original = cachedDisplayDescriptor('original', state());
    const old = cachedDisplayDescriptor('print', state());
    const oldLive = cachedDisplayDescriptor('print', state(), 'live');
    const capable: HelloResult = { ...hello, view_formats: ['rgba8', 'rgba16'],
      view_options: [...hello.view_options!, 'output_gamut'] };
    session.sessionStore.setState({ hello: capable });
    const sc = state().sidecar;
    expect(cachedDisplayDescriptor('original', state())).toEqual(original);
    expect(cachedDisplayDescriptor('print', state())).not.toEqual(old);
    expect(cachedDisplayDescriptor('print', state(), 'live')).not.toEqual(oldLive);
    await session.requestPrint({ full: false });
    expect(fake.render).toHaveBeenCalledWith('s1', 'live',
      expect.objectContaining({ output_gamut: true, format: 'rgba8' }));
    expect(fake.render).toHaveBeenCalledTimes(1);
    await session.requestPrint();
    await vi.advanceTimersByTimeAsync(1500);
    expect(fake.render).toHaveBeenCalledWith('s1', 'full',
      expect.objectContaining({ output_gamut: true, format: 'rgba16' }));
    expect(fake.render.mock.calls.every(([, , req]) => !req.export_intent)).toBe(true);
    for (const tier of ['live', 'full'] as const) {
      expect(cachedDisplayDescriptor('print', state(), tier)?.configuration).toMatchObject({ outputGamut: true });
    }
    session.setSoftProof({ enabled: true, targetColorSpace: 'adobe-rgb' });
    await settle();
    expect(fake.render.mock.calls.at(-1)?.[2]).toMatchObject({ export_intent: true, color_space: 'adobe-rgb' });
    expect(fake.render.mock.calls.at(-1)?.[2]).not.toHaveProperty('output_gamut');
    expect(cachedDisplayDescriptor('print', state())?.configuration).not.toHaveProperty('outputGamut');
    session.toggleSoftProof();
    await settle();
    expect(fake.render.mock.calls.at(-1)?.[2]).toMatchObject({ output_gamut: true });
    expect(state().sidecar).toBe(sc);
    expect(fake.save).not.toHaveBeenCalled();
  });

  it('invalidates pending slider positions after a new edit, a switch or an export', async () => {
    session.sessionStore.setState({ hello: { ...hello, view_options: ['output_gamut'] } });
    session.sessionStore.setState({ engineSession: null });
    expect(session.gradeDragGuard()?.()).toBe('stale');
    session.sessionStore.setState({ engineSession: 's1' });
    const before = session.gradeDragGuard()!;
    const sidecar = state().sidecar;
    session.sessionStore.setState({ sidecar: { ...sidecar, document: {
      ...sidecar.document!, activeVariantId: 'other',
    } } });
    expect(before()).toBe('stale');
    session.sessionStore.setState({ sidecar });
    session.setAdjustments(a => ({ ...a, shadows: 12 }), { full: false });
    const guard = session.gradeDragGuard()!;
    expect(guard()).toBe('busy');
    await settle();
    expect(guard()).toBe('ready');
    session.sessionStore.setState({ batchExporting: true });
    expect(guard()).toBe('stale');
    session.sessionStore.setState({ batchExporting: false, selection: '/owned/b.ARW' });
    expect(guard()).toBe('stale');
    session.sessionStore.setState({ selection: '/owned/a.ARW' });
    session.setAdjustments(a => ({ ...a, shadows: 8 }), { full: false });
    expect(guard()).toBe('stale');
    await settle();
  });

  it('keeps legacy hosts, PV2, P3, pairs and film bypass out of the PV1 mapping', async () => {
    const { shouldMapOutputGamut } = await import('./sessionRuntime');
    const s = state();
    expect(shouldMapOutputGamut(s, 1, false)).toBe(false);
    const capable = { ...s, hello: { ...hello, view_options: ['output_gamut'] } };
    expect(shouldMapOutputGamut(capable, 1, false)).toBe(true);
    expect(shouldMapOutputGamut(capable, 2, false)).toBe(false);
    expect(shouldMapOutputGamut({ ...capable, displaySpace: 'display-p3' }, 1, false)).toBe(false);
    expect(shouldMapOutputGamut({ ...capable, pair: {} as NonNullable<typeof s.pair> }, 1, false)).toBe(false);
    expect(shouldMapOutputGamut(capable, 1, true)).toBe(false);
    for (const mode of [{ digitalIntermediate: true }, { scanFilm: true }]) {
      const sidecar = { ...s.sidecar, params: { ...s.sidecar.params, ...mode } };
      expect(shouldMapOutputGamut({ ...capable, sidecar }, 1, false)).toBe(false);
    }
  });

  it('routes renderView with export_intent and target color_space while keeping Sidecar and undo completely untouched', async () => {
    const sidecarRefBefore = state().sidecar;
    const sidecarBefore = encodeSidecar(sidecarRefBefore);
    const undoBefore = state().undo.length;

    session.setSoftProof({ enabled: true, targetColorSpace: 'adobe-rgb' });
    await settle();

    expect(state().softProof).toEqual({ enabled: true, targetColorSpace: 'adobe-rgb' });
    expect(fake.render).toHaveBeenCalledWith(
      's1',
      'live',
      expect.objectContaining({
        export_intent: true,
        color_space: 'adobe-rgb',
        display: 'srgb',
        format: 'rgba8',
      }),
    );
    expect(state().softProofStats).toEqual({
      pixels: 24,
      moved_fraction: 0.25,
      outside_fraction: 0.125,
      clipped_fraction: 0.04,
    });
    expect(state().sidecar).toBe(sidecarRefBefore);
    expect(encodeSidecar(state().sidecar)).toStrictEqual(sidecarBefore);
    expect(state().undo).toHaveLength(undoBefore);

    await vi.advanceTimersByTimeAsync(1000);
    expect(fake.save).not.toHaveBeenCalled();

    // Toggling off clears softProofStats and restores normal render_view without export_intent.
    session.toggleSoftProof();
    await settle();
    expect(state().softProof.enabled).toBe(false);
    expect(state().softProofStats).toBeNull();
    const lastCall = fake.render.mock.calls.at(-1)?.[2] as Record<string, unknown>;
    expect(lastCall.export_intent).toBeUndefined();
    expect(state().sidecar).toBe(sidecarRefBefore);
    expect(encodeSidecar(state().sidecar)).toStrictEqual(sidecarBefore);
    expect(fake.save).not.toHaveBeenCalled();
  });
});
