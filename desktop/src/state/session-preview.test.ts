import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { HelloResult } from '@shared/protocol';
import type { RenderReply } from '../host/client';
import type * as SessionModule from './session';
import { newSidecar } from '@shared/sidecar';

const fake = vi.hoisted(() => ({
  setParams: vi.fn(async () => ({})), renderView: vi.fn(), render: vi.fn(),
  open: vi.fn(), close: vi.fn(async () => {}), thumbnail: vi.fn(), sidecarLoad: vi.fn<() => Promise<unknown>>(), logs: [] as string[],
  redecode: vi.fn(), retouchApply: vi.fn(), retouchSync: vi.fn(), cancel: vi.fn(async () => true),
  cacheKey: vi.fn<(_descriptor: { configuration: Record<string, unknown> }) => Promise<string | null>>(),
  frames: { print: null as RenderReply | null, original: null as RenderReply | null },
}));
vi.mock('../ports/host', () => ({ HostCallError: class extends Error {}, hostPort: () => fake }));
vi.mock('../ports/frameCache', () => ({ frameCache: () => ({
  available: () => true, key: fake.cacheKey, write: async () => true,
}) }));
vi.mock('./frames', () => ({ frameImages: fake.frames }));
vi.mock('../image/thumbnail', () => ({ makeThumbFromPrint: async () => null, THUMB_EDGE: 320 }));
vi.mock('../platform', () => ({
  platform: () => ({ log: (_level: string, message: string) => fake.logs.push(message), sidecarSave: async () => '', sidecarLoad: fake.sidecarLoad }),
  baseName: (path: string) => path.split('/').pop(), dirName: () => '/owned',
}));

const frame = (red: number): RenderReply => ({ width: 1, height: 1, data: new Uint8Array([red, 80, 60, 255]),
  colorSpace: 'sRGB', tier: 'live', reprinted: true, ms: 1 });
let session: typeof SessionModule;

beforeEach(async () => {
  vi.useFakeTimers();
  vi.resetModules();
  vi.clearAllMocks();
  vi.stubGlobal('window', { addEventListener: vi.fn() });
  fake.frames.print = null;
  fake.frames.original = null;
  fake.sidecarLoad.mockReset().mockResolvedValue(null);
  fake.cacheKey.mockReset().mockResolvedValue(null);
  fake.redecode.mockReset().mockResolvedValue({ width: 7028, height: 4688 });
  fake.retouchApply.mockReset().mockResolvedValue({});
  fake.logs.length = 0;
  fake.renderView.mockReset().mockResolvedValue(frame(200));
  session = await import('./session');
  session.sessionStore.setState({ selection: '/owned/frame.ARW', picked: ['/owned/frame.ARW'], engineSession: 's1',
    hello: { methods: ['render_view'] } as HelloResult, sidecar: newSidecar(), nativeSize: { width: 1, height: 1 },
    imageVersion: 0, displaySpace: 'srgb' });
});
afterEach(() => { vi.clearAllTimers(); vi.useRealTimers(); vi.unstubAllGlobals(); });

async function openForReview(methods = ['render_view'], path = '/owned/review.ARW') {
  const sidecar = newSidecar();
  sidecar.params.filmEdge.seeded = true;
  const hello = { methods } as HelloResult;
  fake.sidecarLoad.mockResolvedValueOnce(sidecar);
  fake.open.mockResolvedValueOnce({ session: 'review', width: 1, height: 1, kind: path.endsWith('.ARW') ? 'raw' : 'raster',
    metadata: {}, params: {}, full_resolution: true });
  session.sessionStore.setState({ hello, hostState: { phase: 'ready', hello } });
  await session.select(path);
  await vi.advanceTimersByTimeAsync(1000);
  expect(session.sessionStore.getState().engineSession).toBe('review');
  fake.renderView.mockClear();
}

describe('frame navigation', () => {
  const frames = Array.from({ length: 20 }, (_, i) => ({ path: `/owned/${i}.ARW`, name: `${i}.ARW`, size: 1, mtime_ms: 0 }));
  const path = (i: number) => frames[i]!.path;
  const state = () => session.sessionStore.getState();
  const tick = () => vi.advanceTimersByTimeAsync(0);
  function start(index = 0, methods = ['render_view']) {
    const hello = { methods, thumbnail_options: ['embedded-only'] } as HelloResult;
    const sidecar = newSidecar();
    sidecar.params.filmEdge.seeded = true;
    fake.sidecarLoad.mockResolvedValue(sidecar);
    fake.thumbnail.mockReset().mockResolvedValue(frame(80));
    fake.open.mockReset().mockResolvedValue({ session: 's2', width: 6000, height: 4000, kind: 'raw' });
    session.sessionStore.setState({ frames, selection: path(index), picked: [path(index)], hello,
      nativeSize: { width: 6000, height: 4000 }, hostState: { phase: 'ready', hello } });
  }
  function holdDraft() {
    let release!: () => void;
    fake.sidecarLoad.mockImplementationOnce(() => new Promise((resolve) => { release = () => resolve(null); }));
    return () => release();
  }
  it.each([0, 7])('reverses relative to the pending target from %i', async (index) => {
    start(index);
    const release = holdDraft();
    session.selectRelative(1); await tick();
    session.selectRelative(-1); release();
    await vi.advanceTimersByTimeAsync(200);
    expect(state().selection).toBe(path(index));
    expect(state().picked).toEqual([path(index)]);
    expect(fake.close).not.toHaveBeenCalled();
  });
  it('keeps exactly the exposure gesture on A when B is abandoned during sidecar load', async () => {
    start();
    const sidecar = newSidecar();
    sidecar.params.filmEdge.framing = '0.000000,0.000000,1.000000,1.000000,0.0000,0,0,0';
    Object.assign(sidecar.params, { autoExposure: false, exposureBaselineEV: .25, exposureCompensationEV: -.5, printBrightnessStops: .75 });
    session.sessionStore.setState({ sidecar });
    const drag = session.beginCameraExposureGesture();
    drag(0); drag(1);
    const release = holdDraft();
    session.click(path(1)); await tick();
    expect(session.getNavigationTrace().pending).not.toBeNull();
    session.click(path(0)); release(); await vi.advanceTimersByTimeAsync(700);
    expect(session.getNavigationTrace().pending).toBeNull();
    expect(fake.close).not.toHaveBeenCalled();
    expect(state().selection).toBe(path(0));
    expect(state().engineSession).toBe('s1');
    expect(state().sidecar.params).toMatchObject({ exposureBaselineEV: 1.5, exposureCompensationEV: -.5, printBrightnessStops: .75 });
    expect(state().undo).toHaveLength(1);
    session.undo();
    expect(state().sidecar.params).toEqual(sidecar.params);
  });
  it('clicking the active editor cancels the pending draft', async () => {
    start();
    const release = holdDraft();
    session.click(path(1)); await tick();
    session.click(path(0)); release(); await tick();
    expect(state().selection).toBe(path(0));
    expect(fake.close).not.toHaveBeenCalled();
  });
  it('accumulates all 19 steps, committing only the last one', async () => {
    start();
    for (let i = 1; i < 20; i++) session.selectRelative(1);
    await vi.advanceTimersByTimeAsync(200);
    expect(state().selection).toBe(path(19));
    const { entries, dropped } = session.getNavigationTrace();
    expect(dropped).toBe(0);
    expect(entries.map((e) => e.index)).toEqual(Array.from({ length: 19 }, (_, i) => i + 1));
    expect(entries.filter((e) => e.status === 'superseded')).toHaveLength(18);
    expect(fake.open.mock.calls.map(([p]) => p)).toEqual([path(19)]);
    expect(fake.thumbnail.mock.calls.map(([p]) => p)).toEqual([path(19)]);
  });
  it('binds early 100% to the destination without zooming the old editor', async () => {
    start();
    const release = holdDraft();
    session.click(path(1)); await tick();
    session.zoomTo(1); await tick();
    expect(state().view.fit).toBe(true);
    expect(fake.renderView).not.toHaveBeenCalled();
    release(); await tick();
    expect(state().view).toMatchObject({ fit: false, zoom: 1 });
  });
  it('does not count A live pixels or their draw on B while reading B', async () => {
    start();
    let finish!: (r: RenderReply) => void;
    fake.renderView.mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; }));
    const live = session.requestPrint(); await tick();
    const release = holdDraft();
    session.click(path(1)); await tick();
    finish(frame(5)); await live;
    session.notePreviewDrawn();
    expect(fake.logs.filter((s) => s.includes('preview_visible'))).toEqual([]);
    release(); await tick();
    session.notePreviewDrawn(false);
    expect(fake.logs.filter((s) => s.includes('preview_visible'))).toHaveLength(2);
  });
  it('invalidates both a camera preview and an open when the roll empties', async () => {
    start();
    session.sessionStore.setState({ frames: [frames[1]!] });
    let camera!: (r: RenderReply) => void, opened!: (r: unknown) => void;
    fake.thumbnail.mockImplementationOnce(() => new Promise((resolve) => { camera = resolve; }));
    fake.open.mockImplementationOnce(() => new Promise((resolve) => { opened = resolve; }));
    const open = session.select(path(1)); await tick();
    await session.removeFrames([path(1)]);
    camera(frame(2)); await tick();
    opened({ session: 'removed', width: 6000, height: 4000 }); await open;
    expect(state().selection).toBeNull();
    expect(fake.frames).toEqual({ print: null, original: null });
    expect(state().engineSession).toBeNull();
    expect(fake.close).toHaveBeenCalledWith('removed');
  });
  it('skips the fallback open for an obsolete rejected half decode', async () => {
    start(0, ['render_view', 'redecode']);
    let reject!: () => void;
    fake.open.mockImplementationOnce(() => new Promise((_, fail) => { reject = () => fail(new Error('unsupported')); }));
    const first = session.select(path(1)); await tick();
    const second = session.select(path(2)); reject();
    await Promise.all([first, second]);
    expect(fake.open.mock.calls.map(([p]) => p)).toEqual([path(1), path(2)]);
  });
  it('discards pending zoom and restores picks after a failed draft', async () => {
    start();
    fake.sidecarLoad.mockRejectedValueOnce(new Error('bad sidecar'));
    session.selectRelative(1);
    session.zoomTo(1); await tick();
    expect(state().picked).toEqual([path(0)]);
    expect(session.getNavigationTrace().entries[0]?.status).toBe('failed');
    session.selectRelative(1); await tick();
    expect(state().selection).toBe(path(1));
    expect(state().view.fit).toBe(true);
  });
  it('does not reopen a removed pending target after the draft resolves', async () => {
    start();
    const release = holdDraft();
    session.selectRelative(1); await tick();
    await session.removeFrames([path(1)]);
    release(); await vi.advanceTimersByTimeAsync(200);
    expect(state().selection).toBe(path(0));
    expect(session.getNavigationTrace().pending).toBeNull();
    expect(fake.open).not.toHaveBeenCalled();
  });
  it('resumes a committed editor still in dwell if its replacement fails', async () => {
    start();
    session.selectRelative(1); await tick();
    expect(state().selection).toBe(path(1));
    expect(state().engineSession).toBeNull();
    fake.sidecarLoad.mockRejectedValueOnce(new Error('unreadable'));
    session.selectRelative(1);
    await vi.advanceTimersByTimeAsync(200);
    expect(fake.open.mock.calls.map(([p]) => p)).toEqual([path(1)]);
    expect(state().engineSession).toBe('s2');
    expect(state().picked).toEqual([path(1)]);
  });
  it('blocks the pending photo, then allows the same drawn print after an early reversal', async () => {
    await openForReview();
    start();
    await session.requestPrint();
    await vi.advanceTimersByTimeAsync(1000);
    session.notePreviewDrawn();
    expect(session.canQuickExportCurrent()).toBe(true);
    const release = holdDraft();
    session.selectRelative(1); await tick();
    expect(session.canQuickExportCurrent()).toBe(false);
    session.selectRelative(-1); release();
    await vi.advanceTimersByTimeAsync(200);
    expect(state().selection).toBe(path(0));
    expect(session.canQuickExportCurrent()).toBe(true);
  });
  it('requires a full source and a native draw even after a zoom command', async () => {
    start(0, ['render_view', 'redecode']);
    let upgraded!: () => void;
    fake.redecode.mockImplementationOnce(() => new Promise((resolve) => {
      upgraded = () => resolve({ width: 12000, height: 8000 });
    }));
    const opening = session.select(path(1));
    session.zoomTo(1); await opening; await tick();
    const entry = () => session.getNavigationTrace().entries.at(-1)!;
    expect(state().nativeSizePending).toBe(true);
    session.notePreviewDrawn(true, true);
    expect(entry().detailDrawMs).toBeUndefined();
    upgraded(); await tick();
    expect(state().nativeSizePending).toBe(false);
    session.notePreviewDrawn(true, false);
    expect(entry().detailDrawMs).toBeUndefined();
    session.notePreviewDrawn(true, true);
    expect(entry().detailDrawMs).toBeDefined();
  });
});

describe('processed preview scheduling', () => {
  it('does not delay the live frame for a cold display-cache fingerprint', async () => {
    let finishKey!: (value: string | null) => void;
    const key = new Promise<string | null>((resolve) => { finishKey = resolve; });
    fake.cacheKey.mockReturnValue(key);
    const pending = session.requestPrint();
    await vi.advanceTimersByTimeAsync(0);
    const painted = fake.frames.print?.data[0];
    finishKey(null);
    await pending;
    expect(fake.cacheKey).toHaveBeenCalled();
    expect(painted).toBe(200);
  });

  it('a grade edit requests a cached view without resending film parameters', async () => {
    await session.requestPrint();
    fake.setParams.mockClear();
    fake.renderView.mockClear();
    session.setAdjustments((a) => ({ ...a, exposure: 1.25 }));
    await vi.advanceTimersByTimeAsync(0);
    expect(fake.setParams).not.toHaveBeenCalled();
    expect(fake.render).not.toHaveBeenCalled();
    expect(fake.renderView).toHaveBeenCalledWith('s1', 'live', expect.objectContaining({
      adjustments: expect.objectContaining({ exposure: 1.25 }), display: 'srgb', generation: expect.any(Number),
    }));
  });

  it('keeps PV2 display cache keys separate from the legacy preview', async () => {
    session.sessionStore.setState({ hello: { methods: ['render_view'], process_versions: [1, 2] } as HelloResult });
    await session.requestPrint();
    const legacy = fake.cacheKey.mock.calls.at(0)![0].configuration;
    expect(legacy.processVersion).toBeUndefined();
    fake.cacheKey.mockClear();
    const state = session.sessionStore.getState();
    session.sessionStore.setState({ sidecar: { ...state.sidecar, processVersion: 2 } });
    await session.requestPrint();
    expect(fake.cacheKey.mock.calls.at(0)![0].configuration).toEqual({ ...legacy, processVersion: 2 });
  });

  it('coalesces rapid edits and never publishes an older generation', async () => {
    let release!: (reply: RenderReply) => void;
    fake.renderView.mockImplementationOnce(() => new Promise((resolve) => { release = resolve; }));
    const pending = session.requestPrint();
    await vi.advanceTimersByTimeAsync(0);
    const firstGen = fake.renderView.mock.calls[0]![2].generation as number;
    session.setAdjustments((a) => ({ ...a, exposure: 1 }));
    session.setAdjustments((a) => ({ ...a, exposure: 2 }));
    release(frame(10));
    await pending;
    expect(fake.renderView).toHaveBeenCalledTimes(2);
    expect(fake.renderView.mock.calls[1]![2]).toMatchObject({ adjustments: { exposure: 2 } });
    expect(fake.renderView.mock.calls[1]![2].generation).toBeGreaterThan(firstGen);
    expect(session.sessionStore.getState().imageVersion).toBe(1);
    expect(fake.frames.print?.data[0]).toBe(200);
    const { getTelemetrySnapshot } = await import('./telemetry');
    const snapshot = getTelemetrySnapshot();
    expect(snapshot.staleDrops).toBe(1);
    expect(snapshot.recentRenders.map((event) => event.status)).toEqual(['stale', 'ready']);
  });

  it('logs the engine mask and transport split for a slow first view', async () => {
    fake.renderView.mockImplementationOnce(async (_sid, _tier, opts) => {
      await new Promise((resolve) => setTimeout(resolve, 8200));
      return { ...frame(200), trace: { id: opts.trace_id, engineMs: 8110, transportMs: 90,
        stages: { local_mask: 7900, local_grade: 12 } } };
    });
    const rendering = session.requestPrint();
    await vi.advanceTimersByTimeAsync(8200);
    await rendering;
    const line = fake.logs.find((v) => v.startsWith('session: slow render_view live'))!;
    expect(JSON.parse(line.slice(line.indexOf('{')))).toMatchObject({
      engine_ms: 8110, transport_ms: 90, stages_ms: { local_mask: 7900, local_grade: 12 },
    });
  });

  it('requires the latest print on canvas, including after undo and late submissions', async () => {
    await openForReview();
    fake.renderView.mockImplementation(async () => frame(100));
    await session.requestPrint();
    await vi.advanceTimersByTimeAsync(1000);
    const first = fake.frames.print;
    expect(session.sessionStore.getState().badge).toBe('full');
    expect(session.canQuickExportCurrent()).toBe(false);
    session.notePreviewDrawn();
    expect(session.canQuickExportCurrent()).toBe(true);
    session.setAdjustments(a => ({ ...a, exposure: 1 }));
    expect(session.canQuickExportCurrent()).toBe(false);
    await vi.advanceTimersByTimeAsync(1000);
    const edited = fake.frames.print;
    session.notePreviewDrawn();
    expect(session.canQuickExportCurrent()).toBe(true);

    session.undo();
    expect(session.canQuickExportCurrent()).toBe(false);
    await vi.advanceTimersByTimeAsync(1000);
    expect(session.canQuickExportCurrent()).toBe(false);
    session.notePreviewDrawn(true, false, first);
    expect(session.canQuickExportCurrent()).toBe(false);
    session.notePreviewDrawn();
    expect(session.canQuickExportCurrent()).toBe(true);
    session.notePreviewDrawn(true, false, edited);
    expect(session.canQuickExportCurrent()).toBe(false);
    session.notePreviewDrawn();
    expect(session.canQuickExportCurrent()).toBe(true);
  });

  it('does not use an original, split, substitute or an earlier session as confirmation', async () => {
    await openForReview();
    await session.requestPrint();
    await vi.advanceTimersByTimeAsync(1000);
    session.notePreviewDrawn();
    expect(session.canQuickExportCurrent()).toBe(true);
    session.notePreviewDrawn(false);
    expect(session.canQuickExportCurrent()).toBe(false);
    session.sessionStore.setState({ comparing: true });
    session.notePreviewDrawn();
    session.sessionStore.setState({ comparing: false });
    expect(session.canQuickExportCurrent()).toBe(false);
    session.notePreviewDrawn(true, false, frame(55));
    expect(session.canQuickExportCurrent()).toBe(false);
    session.notePreviewDrawn();
    expect(session.canQuickExportCurrent()).toBe(true);
    session.sessionStore.setState({ nativeSizePending: true });
    expect(session.canQuickExportCurrent()).toBe(false);
    session.sessionStore.setState({ nativeSizePending: false, engineSession: 'new' });
    session.notePreviewDrawn();
    expect(session.canQuickExportCurrent()).toBe(false);
  });

  it('cannot use another exposure to confirm a rejected white balance, and recovers on a matching decode', async () => {
    await openForReview(['render_view', 'redecode']);
    session.notePreviewDrawn();
    expect(session.canQuickExportCurrent()).toBe(true);
    fake.redecode.mockRejectedValueOnce(new Error('decode refused'));
    session.setDecode(d => ({ ...d, whiteBalance: 'Custom', temperature: 4200, tint: 5 }));
    await vi.advanceTimersByTimeAsync(1000);
    expect(session.sessionStore.getState().lastError).toContain('decode refused');
    session.setParams(p => ({ ...p, exposureBaselineEV: 1.25 }));
    await vi.advanceTimersByTimeAsync(1000);
    session.notePreviewDrawn();
    expect(session.canQuickExportCurrent()).toBe(false);
    session.setDecode(d => ({ ...d, temperature: 5100 }));
    await vi.advanceTimersByTimeAsync(1000);
    expect(fake.redecode.mock.calls.at(-1)?.[1]).toMatchObject({ white_balance: { mode: 'custom', temperature_k: 5100 } });
    expect(session.canQuickExportCurrent()).toBe(false);
    session.notePreviewDrawn();
    expect(session.canQuickExportCurrent()).toBe(true);
  });

  it.each([true, false])('checks actual settings on an older host with camera defaults (custom %s)', async (custom) => {
    const { HostCallError } = await import('../ports/host');
    const unsupported = Object.assign(new HostCallError('open', 'unsupported', 'unsupported'), { code: 'unsupported' });
    fake.open.mockRejectedValueOnce(unsupported);
    const sc = newSidecar();
    if (custom) sc.decode = { ...sc.decode, whiteBalance: 'Custom', temperature: 4200, tint: 5 };
    sc.params.filmEdge.seeded = true;
    fake.sidecarLoad.mockResolvedValueOnce(sc);
    const hello = { methods: ['render_view'] } as HelloResult;
    fake.open.mockResolvedValueOnce({ session: 'legacy', width: 1, height: 1, kind: 'raw', metadata: {}, params: {} });
    session.sessionStore.setState({ hello, hostState: { phase: 'ready', hello } });
    await session.select('/owned/legacy.ARW');
    await vi.advanceTimersByTimeAsync(1000);
    expect(fake.open).toHaveBeenCalledTimes(2);
    expect(fake.open.mock.calls.at(-1)?.[2]).toBeUndefined();
    session.notePreviewDrawn();
    expect(session.canQuickExportCurrent()).toBe(!custom);
  });

  it('accepts a raster opened without any decode override', async () => {
    await openForReview(['render_view', 'redecode'], '/owned/photo.png');
    session.notePreviewDrawn();
    expect(session.canQuickExportCurrent()).toBe(true);
  });

  it('does not upgrade rejected film parameters into a current full frame', async () => {
    await openForReview();
    session.sessionStore.setState({ nativeSize: { width: 7028, height: 4688 } });
    fake.renderView.mockImplementation(async () => frame(98));
    await session.requestPrint();
    await vi.advanceTimersByTimeAsync(1000);
    session.notePreviewDrawn();
    expect(session.canQuickExportCurrent()).toBe(true);
    const draws = fake.renderView.mock.calls.length;
    fake.setParams.mockRejectedValueOnce(new Error('exposure rejected'));
    session.setParams(p => ({ ...p, autoExposure: false, exposureBaselineEV: 1.25 }));
    await vi.advanceTimersByTimeAsync(1000);
    expect(session.sessionStore.getState().lastError).toContain('exposure rejected');
    session.notePreviewDrawn();
    expect(session.canQuickExportCurrent()).toBe(false);
    expect(fake.renderView).toHaveBeenCalledTimes(draws);
    session.setParams(p => ({ ...p, exposureBaselineEV: .5 }));
    await vi.advanceTimersByTimeAsync(1000);
    expect(session.canQuickExportCurrent()).toBe(false);
    session.notePreviewDrawn();
    expect(session.canQuickExportCurrent()).toBe(true);
  });

  it('requires the saved film mode, not the temporary retouch bypass', async () => {
    await openForReview();
    const s = session.sessionStore.getState();
    session.sessionStore.setState({ gate: { ...s.gate, noFilm: true }, retouchActive: true });
    await session.requestPrint();
    await vi.advanceTimersByTimeAsync(1000);
    session.notePreviewDrawn();
    expect(fake.renderView.mock.calls[0]?.[2]).toMatchObject({ no_film: true });
    expect(session.canQuickExportCurrent()).toBe(false);
    session.setRetouchActive(false);
    expect(session.canQuickExportCurrent()).toBe(false);
    await vi.advanceTimersByTimeAsync(1000);
    session.notePreviewDrawn();
    expect(session.canQuickExportCurrent()).toBe(true);
    session.sessionStore.setState({ retouchActive: true, sidecar: { ...s.sidecar, noFilm: true } });
    await session.requestPrint();
    await vi.advanceTimersByTimeAsync(1000);
    session.notePreviewDrawn();
    expect(session.canQuickExportCurrent()).toBe(true);
  });

  async function startPanReview() {
    await openForReview();
    fake.renderView.mockImplementation(async () => frame(101));
    session.sessionStore.setState({
      nativeSize: { width: 7028, height: 4688 }, canvasPx: { width: 800, height: 500 },
      hello: { methods: ['render_view'], view_options: ['viewport_roi', 'output_gamut'] } as HelloResult,
    });
    await session.requestPrint();
    await vi.advanceTimersByTimeAsync(1000);
    session.setView({ fit: false, zoom: 1, cx: .5, cy: .5 });
    await vi.advanceTimersByTimeAsync(1000);
    fake.renderView.mockClear();
  }

  it('requests the last uncovered pan position once on release, waiting for its draw before export', async () => {
    await startPanReview();
    const { detailFor } = await import('./viewportDetail');
    const old = detailFor(fake.frames.print)!.image;
    const pan = session.beginCanvasPan();
    pan.move({ cx: .2, cy: .6 });
    await vi.advanceTimersByTimeAsync(110);
    pan.move({ cx: .75, cy: .25 });
    await vi.advanceTimersByTimeAsync(20);
    expect(fake.renderView).not.toHaveBeenCalled();
    pan.finish();
    pan.finish();
    await vi.advanceTimersByTimeAsync(0);
    expect(fake.renderView).toHaveBeenCalledOnce();
    expect(fake.renderView.mock.calls[0]![2]).toMatchObject({
      output_gamut: true, viewport_roi: { x: 4679, y: 730, width: 1184, height: 884 },
    });
    session.notePreviewDrawn(true, true, old);
    expect(session.canQuickExportCurrent()).toBe(false);
    session.notePreviewDrawn(true, true, detailFor(fake.frames.print)!.image);
    expect(session.canQuickExportCurrent()).toBe(true);
    await vi.advanceTimersByTimeAsync(220);
    expect(fake.renderView).toHaveBeenCalledOnce();
  });

  it('does not replace a covering tile, flush a later wheel zoom or move the next photo', async () => {
    await startPanReview();
    const near = session.beginCanvasPan();
    near.move({ cx: .51, cy: .5 });
    near.finish();
    await vi.advanceTimersByTimeAsync(180);
    expect(fake.renderView).not.toHaveBeenCalled();
    const pan = session.beginCanvasPan();
    pan.move({ cx: .2, cy: .4 });
    session.setView({ zoom: 1.1, cx: .8 }, { deferDetail: true });
    pan.move({ cx: .1, cy: .5 });
    pan.finish();
    expect(session.sessionStore.getState().view.cx).toBe(.8);
    await vi.advanceTimersByTimeAsync(159);
    expect(fake.renderView).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1);
    expect(fake.renderView).toHaveBeenCalledOnce();
    const obsolete = session.beginCanvasPan();
    session.sessionStore.setState({ selection: '/owned/other.ARW', engineSession: 'other' });
    obsolete.move({ cx: .1, cy: .5 });
    obsolete.finish();
    expect(session.sessionStore.getState().view.cx).toBe(.8);
    await vi.advanceTimersByTimeAsync(200);
    expect(fake.renderView).toHaveBeenCalledOnce();
  });

  it('leaves a quiet pan alone if its detail has already been requested before release', async () => {
    await startPanReview();
    const pan = session.beginCanvasPan();
    pan.move({ cx: .1, cy: .5 });
    await vi.advanceTimersByTimeAsync(160);
    expect(fake.renderView).toHaveBeenCalledOnce();
    pan.finish();
    await vi.advanceTimersByTimeAsync(200);
    expect(fake.renderView).toHaveBeenCalledOnce();
  });

  it('retains the wheel request if a pan starts before a fractional zoom settles', async () => {
    await startPanReview();
    session.setView({ fit: false, zoom: .8 }, { deferDetail: true });
    await vi.advanceTimersByTimeAsync(30);
    const pan = session.beginCanvasPan();
    pan.move({ cx: .25, cy: .4 });
    pan.finish();
    await vi.advanceTimersByTimeAsync(100);
    expect(fake.renderView).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(60);
    expect(fake.renderView).toHaveBeenCalledOnce();
    expect(fake.renderView.mock.calls[0]![2]).toMatchObject({ long_edge: 5623 });
  });

  it('uses an arriving current tile if it already covers the last move', async () => {
    await startPanReview();
    let finish!: () => void;
    fake.renderView.mockImplementationOnce(() => new Promise(resolve => { finish = () => resolve(frame(29)); }));
    const pan = session.beginCanvasPan();
    pan.move({ cx: .2, cy: .5 });
    await vi.advanceTimersByTimeAsync(160);
    pan.move({ cx: .21, cy: .5 });
    finish();
    await vi.advanceTimersByTimeAsync(10);
    pan.finish();
    await vi.advanceTimersByTimeAsync(200);
    expect(fake.renderView).toHaveBeenCalledOnce();
    const { detailFor } = await import('./viewportDetail');
    expect(detailFor(fake.frames.print)!.image.data[0]).toBe(29);
  });

  it('recovers the actually visible region after zoom and a reversed pan while a tile was in flight', async () => {
    await openForReview();
    const { detailFor } = await import('./viewportDetail');
    fake.renderView.mockImplementation(async () => frame(101));
    session.sessionStore.setState({
      nativeSize: { width: 7028, height: 4688 }, canvasPx: { width: 800, height: 500 },
      hello: { methods: ['render_view'], view_options: ['viewport_roi'] } as HelloResult,
    });
    await session.requestPrint();
    await vi.advanceTimersByTimeAsync(1000);
    const base = fake.frames.print;
    session.notePreviewDrawn();
    expect(session.canQuickExportCurrent()).toBe(true);
    session.setView({ fit: false, zoom: 1, cx: .5, cy: .5 }, { deferDetail: true });
    expect(session.canQuickExportCurrent()).toBe(false);
    await vi.advanceTimersByTimeAsync(1000);
    const first = detailFor(base)!.image;
    session.notePreviewDrawn(true, true, first);
    expect(session.canQuickExportCurrent()).toBe(true);
    let finish!: () => void;
    fake.renderView.mockImplementationOnce(() => new Promise(resolve => { finish = () => resolve(frame(12)); }));
    session.setView({ cx: .1 });
    await vi.advanceTimersByTimeAsync(200);
    expect(finish).toBeTypeOf('function');
    session.setView({ cx: .5 });
    finish();
    await vi.advanceTimersByTimeAsync(1000);
    const last = detailFor(base)!.image;
    session.notePreviewDrawn(true, true, first);
    expect(session.canQuickExportCurrent()).toBe(false);
    session.notePreviewDrawn(true, true, last);
    expect(session.canQuickExportCurrent()).toBe(true);
    expect(last.data[0]).toBe(101);
  });

  it('requires the visible tile, also accepting the full-frame retry when a tile fails', async () => {
    await openForReview();
    const { detailFor } = await import('./viewportDetail');
    fake.renderView.mockImplementation(async () => frame(120));
    const state = session.sessionStore.getState;
    session.sessionStore.setState({
      nativeSize: { width: 7028, height: 4688 }, canvasPx: { width: 800, height: 500 },
      hello: { methods: ['render_view'], view_options: ['viewport_roi'] } as HelloResult,
    });
    await session.requestPrint();
    session.notePreviewDrawn();
    expect(session.canQuickExportCurrent()).toBe(false);
    await vi.advanceTimersByTimeAsync(1000);
    const base = fake.frames.print;
    session.sessionStore.setState({ view: { ...state().view, fit: false, zoom: 1, cx: .5, cy: .5 } });
    await session.requestPrint();
    const tile = detailFor(base)!.image;
    session.notePreviewDrawn(true, false, base);
    expect(session.canQuickExportCurrent()).toBe(false);
    session.notePreviewDrawn(true, true, tile);
    expect(session.canQuickExportCurrent()).toBe(true);
    session.sessionStore.setState({ view: { ...state().view, cx: .1 } });
    expect(session.canQuickExportCurrent()).toBe(false);
    fake.renderView.mockRejectedValueOnce(new Error('tile unavailable'));
    await session.requestPrint();
    expect(detailFor(fake.frames.print)).toBeUndefined();
    expect(session.canQuickExportCurrent()).toBe(false);
    session.notePreviewDrawn();
    expect(session.canQuickExportCurrent()).toBe(true);
  });

  it('correlates host timing with the first canvas submission of that frame', async () => {
    fake.renderView.mockImplementation(async (_sid, _tier, opts) => ({
      ...frame(200), ms: 12, format: 'rgba8',
      trace: { id: opts.trace_id, engineMs: 8, transportMs: 4, stages: { film: 2, print: 1, view: 2, pack: 1, readback: 2 } },
    }));
    await session.requestPrint();
    const { getTelemetrySnapshot } = await import('./telemetry');
    expect(getTelemetrySnapshot().recentRenders.at(-1)).toMatchObject({ status: 'ready' });
    session.notePreviewDrawn();
    const sample = getTelemetrySnapshot().recentRenders.at(-1);
    expect(sample).toMatchObject({
      traceId: fake.renderView.mock.calls[0]![2].trace_id, status: 'presented',
      schedule_ms: expect.any(Number), engine_ms: 8, transport_ms: 4, present_ms: expect.any(Number),
      engine_stages_ms: { film: 2, print: 1, view: 2, pack: 1, readback: 2 },
    });
    session.notePreviewDrawn();
    expect(getTelemetrySnapshot().recentRenders.at(-1)).toEqual(sample);
  });

  it('changing display gamut preserves edits and does not re-develop the film', async () => {
    await session.requestPrint();
    const saved = structuredClone(session.sessionStore.getState().sidecar);
    fake.setParams.mockClear();
    fake.renderView.mockClear();
    session.noteDisplaySpace('display-p3');
    await vi.advanceTimersByTimeAsync(0);
    expect(session.sessionStore.getState().sidecar).toEqual(saved);
    expect(fake.setParams).not.toHaveBeenCalled();
    expect(fake.renderView).toHaveBeenCalledWith('s1', 'live', expect.objectContaining({ display: 'display-p3' }));
  });

  it('drops an old session result after selection changes', async () => {
    let release!: (reply: RenderReply) => void;
    fake.renderView.mockImplementationOnce(() => new Promise((resolve) => { release = resolve; }));
    const pending = session.requestPrint();
    await vi.advanceTimersByTimeAsync(0);
    session.sessionStore.setState({ engineSession: 's2', selection: '/owned/next.ARW' });
    release(frame(10));
    await pending;
    expect(fake.frames.print).toBeNull();
    expect(session.sessionStore.getState().imageVersion).toBe(0);
  });

  it('renders the full source after idle but returns only Fit display pixels and an uncropped thumbnail', async () => {
    const sidecar = newSidecar();
    sidecar.geometry = { ...sidecar.geometry, crop: { x: 0.2, y: 0.1, width: 0.7, height: 0.8 }, quarterTurns: 1 };
    session.sessionStore.setState({ nativeSize: { width: 7028, height: 4688 }, maxTextureSize: 8192,
      canvasPx: { width: 1600, height: 1000 }, sidecar });
    fake.renderView.mockImplementation(async (_sid: string, tier: string) => ({ ...frame(200), tier }));
    await session.requestPrint();
    await vi.advanceTimersByTimeAsync(400);
    const calls = fake.renderView.mock.calls;
    expect(calls).toHaveLength(3);
    expect(calls[0]).toEqual(['s1', 'live', expect.objectContaining({ long_edge: 2560, geometry: sidecar.geometry })]);
    expect(calls[1]).toEqual(['s1', 'full', expect.objectContaining({ long_edge: 2560, geometry: sidecar.geometry })]);
    expect(calls[2]).toEqual(['s1', 'full', expect.objectContaining({ long_edge: 320,
      geometry: expect.objectContaining({ crop: { x: 0, y: 0, width: 1, height: 1 }, quarterTurns: 0 }) })]);
    expect(session.sessionStore.getState().badge).toBe('full');
  });

  it('requests native output at 100 percent and never re-renders merely to pan', async () => {
    session.sessionStore.setState({ nativeSize: { width: 7028, height: 4688 }, maxTextureSize: 8192 });
    await session.requestPrint();
    fake.renderView.mockClear();
    fake.setParams.mockClear();
    session.setView({ fit: false, zoom: 1 });
    await vi.advanceTimersByTimeAsync(0);
    expect(fake.renderView).toHaveBeenCalledOnce();
    expect(fake.renderView.mock.calls[0]![2]).toMatchObject({ long_edge: 0 });
    expect(fake.setParams).not.toHaveBeenCalled();
    session.setView({ cx: 0.6, cy: 0.4 });
    session.noteCanvasPx(1000, 700);
    await vi.advanceTimersByTimeAsync(0);
    expect(fake.renderView).toHaveBeenCalledOnce();
  });

  it('keeps the current picture for zoom detail, uses bounded live frames during zoomed slider drags, and settles back to full on commit', async () => {
    session.sessionStore.setState({
      nativeSize: { width: 7028, height: 4688 },
      maxTextureSize: 8192,
      canvasPx: { width: 1600, height: 1000 },
    });
    await session.requestPrint();
    const old = fake.frames.print;
    fake.renderView.mockClear();
    let release!: (reply: RenderReply) => void;
    fake.renderView.mockImplementationOnce(() => new Promise((resolve) => { release = resolve; }));
    session.setView({ fit: false, zoom: 0.7632 });
    await vi.advanceTimersByTimeAsync(0);
    expect(fake.frames.print).toBe(old);
    expect(fake.renderView).toHaveBeenCalledWith('s1', 'full', expect.objectContaining({ long_edge: 5364 }));
    release({ ...frame(201), width: 5364, height: 3578, tier: 'full' });
    await vi.advanceTimersByTimeAsync(0);
    expect(session.sessionStore.getState().badge).toBe('full');
    expect(fake.frames.print?.width).toBe(5364);

    // Dragging an adjustment slider while zoomed in must use the fast bounded
    // live tier instead of blocking on a 5364 px full readback on every tick.
    fake.renderView.mockClear();
    let releaseDrag!: (reply: RenderReply) => void;
    fake.renderView.mockImplementationOnce(() => new Promise((resolve) => { releaseDrag = resolve; }));
    session.setAdjustments((a) => ({ ...a, exposure: 0.2 }), { full: false });
    await vi.advanceTimersByTimeAsync(0);
    expect(fake.renderView).toHaveBeenCalledWith('s1', 'live', expect.objectContaining({
      long_edge: 1600,
      adjustments: expect.objectContaining({ exposure: 0.2 }),
    }));
    // Releasing the slider while the final live drag frame is still in flight
    // must settle back to full detail once that frame completes.
    session.commitAdjustments();
    releaseDrag({ ...frame(202), width: 1600, height: 1067, tier: 'live' });
    await vi.advanceTimersByTimeAsync(0);
    expect(fake.renderView).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(400);
    expect(fake.renderView).toHaveBeenCalledWith('s1', 'full', expect.objectContaining({
      long_edge: 5364,
      adjustments: expect.objectContaining({ exposure: 0.2 }),
    }));
  });

  it('applies updated interactive options when a slider drag starts during an in-flight render', async () => {
    session.sessionStore.setState({
      nativeSize: { width: 7028, height: 4688 },
      maxTextureSize: 8192,
      canvasPx: { width: 1400, height: 900 },
      view: { fit: false, zoom: 0.65, cx: 0.5, cy: 0.5 },
    });
    fake.frames.print = { ...frame(100), width: 4569, height: 3047, tier: 'full' };
    let release!: (reply: RenderReply) => void;
    fake.renderView.mockImplementationOnce(() => new Promise((resolve) => { release = resolve; }));
    const pending = session.requestPrint();
    await vi.advanceTimersByTimeAsync(0);
    expect(fake.renderView).toHaveBeenCalledWith('s1', 'full', expect.objectContaining({ long_edge: 4569 }));
    session.setAdjustments((a) => ({ ...a, exposure: 0.5 }), { full: false });
    release({ ...frame(101), width: 4569, height: 3047, tier: 'full' });
    await pending;
    expect(fake.renderView).toHaveBeenCalledTimes(2);
    expect(fake.renderView.mock.calls[1]![1]).toBe('live');
    expect(fake.renderView.mock.calls[1]![2]).toMatchObject({
      long_edge: 1400,
      adjustments: expect.objectContaining({ exposure: 0.5 }),
    });
  });

  it('bounds high-DPI Fit and native zoom to the actual texture limit', () => {
    session.sessionStore.setState({ nativeSize: { width: 10000, height: 7000 }, maxTextureSize: 4096,
      canvasPx: { width: 5500, height: 3600 } });
    expect(session.viewLongEdge(session.sessionStore.getState())).toBe(4096);
    session.sessionStore.setState({ view: { fit: false, zoom: 1, cx: 0.5, cy: 0.5 } });
    expect(session.viewLongEdge(session.sessionStore.getState())).toBe(4096);
    session.sessionStore.setState({ maxTextureSize: 16384 });
    expect(session.viewLongEdge(session.sessionStore.getState())).toBe(0);
    session.sessionStore.setState({ view: { fit: true, zoom: 1, cx: 0.5, cy: 0.5 } });
    expect(session.viewLongEdge(session.sessionStore.getState())).toBe(5500);
  });

  it.each([true, false])('counts final live work in the mapped release delay (capable=%s)', async (capable) => {
    const hello = { ...session.sessionStore.getState().hello!, view_options: capable ? ['output_gamut'] : [] };
    session.sessionStore.setState({ hello, nativeSize: { width: 4688, height: 7028 } });
    let release!: (reply: RenderReply) => void;
    fake.renderView.mockImplementationOnce(() => new Promise(resolve => { release = resolve; }));
    session.setAdjustments(a => ({ ...a, shadows: 20 }), { full: false });
    await vi.advanceTimersByTimeAsync(0);
    session.commitAdjustments();
    await vi.advanceTimersByTimeAsync(100);
    release(frame(100));
    await vi.advanceTimersByTimeAsync(capable ? 299 : 399);
    expect(fake.renderView).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(1);
    expect(fake.renderView.mock.calls[1]?.[1]).toBe('full');
  });

  it('does not spend the old release delay on a pending white balance decode', async () => {
    const hello = { ...session.sessionStore.getState().hello!, view_options: ['output_gamut'] };
    session.sessionStore.setState({ hello, nativeSize: { width: 4688, height: 7028 } });
    let release!: (reply: RenderReply) => void;
    fake.renderView.mockImplementationOnce(() => new Promise(resolve => { release = resolve; }));
    session.setAdjustments(a => ({ ...a, shadows: 20 }), { full: false });
    await vi.advanceTimersByTimeAsync(0);
    session.commitAdjustments();
    await vi.advanceTimersByTimeAsync(200);
    session.setDecode(d => ({ ...d, whiteBalance: 'Custom', temperature: 4200, tint: 5 }));
    await vi.advanceTimersByTimeAsync(60);
    release(frame(100));
    await vi.advanceTimersByTimeAsync(289);
    expect(fake.renderView.mock.calls.some(([, tier]) => tier === 'full')).toBe(false);
    await vi.advanceTimersByTimeAsync(410);
    expect(session.sessionStore.getState().badge).toBe('full');
  });

  it('settles a drag released while a previous full frame is still running', async () => {
    session.sessionStore.setState({ nativeSize: { width: 4688, height: 7028 } });
    fake.renderView.mockImplementation(async (_sid: string, tier: RenderReply['tier']) =>
      ({ ...frame(tier === 'full' ? 201 : 200), tier }));
    let release!: (reply: RenderReply) => void;
    fake.renderView.mockResolvedValueOnce(frame(100))
      .mockImplementationOnce(() => new Promise((resolve) => { release = resolve; }));
    await session.requestPrint();
    await vi.advanceTimersByTimeAsync(400);
    session.setAdjustments((a) => ({ ...a, shadows: 20 }), { full: false });
    session.commitAdjustments();
    release({ ...frame(10), tier: 'full' });
    await vi.advanceTimersByTimeAsync(400);
    const canvas = fake.renderView.mock.calls.filter(([, , req]) => req.trace_id);
    expect(canvas.map(([, tier]) => tier)).toEqual(['live', 'full', 'live', 'full']);
    expect(canvas.at(-1)?.[2].adjustments.shadows).toBe(20);
    expect(session.sessionStore.getState().badge).toBe('full');
    expect(fake.frames.print?.data[0]).toBe(201);
  });

  it('settles the released shadows value after the superseded drag request fails', async () => {
    session.sessionStore.setState({ nativeSize: { width: 4688, height: 7028 } });
    fake.renderView.mockImplementation(async (_sid: string, tier: RenderReply['tier']) =>
      ({ ...frame(tier === 'full' ? 201 : 200), tier }));
    let reject!: (reason: Error) => void;
    fake.renderView.mockImplementationOnce(() => new Promise((_resolve, no) => { reject = no; }));
    session.setAdjustments((a) => ({ ...a, shadows: 5 }), { full: false });
    await vi.advanceTimersByTimeAsync(0);
    session.setAdjustments((a) => ({ ...a, shadows: 20 }), { full: false });
    session.commitAdjustments();
    reject(new Error('obsolete drag'));
    await vi.advanceTimersByTimeAsync(6000);
    const canvas = fake.renderView.mock.calls.filter(([, , req]) => req.trace_id);
    expect(canvas.map(([, tier]) => tier)).toEqual(['live', 'live', 'full']);
    expect(canvas.at(-1)?.[2].adjustments.shadows).toBe(20);
    expect(session.sessionStore.getState().badge).toBe('full');
    expect(fake.frames.print?.data[0]).toBe(201);
    expect(session.sessionStore.getState().lastError).toBeNull();
  });

  it('holds full for a new drag that replaces a released edit before retry', async () => {
    session.sessionStore.setState({ nativeSize: { width: 4688, height: 7028 } });
    let reject!: (reason: Error) => void;
    fake.renderView.mockImplementationOnce(() => new Promise((_resolve, no) => { reject = no; }));
    session.setAdjustments((a) => ({ ...a, shadows: 5 }), { full: false });
    await vi.advanceTimersByTimeAsync(0);
    session.commitAdjustments();
    session.setAdjustments((a) => ({ ...a, shadows: 30 }), { full: false });
    reject(new Error('obsolete drag'));
    await vi.advanceTimersByTimeAsync(1000);
    expect(fake.renderView.mock.calls.map(([, tier]) => tier)).toEqual(['live', 'live']);
    session.commitAdjustments();
    await vi.advanceTimersByTimeAsync(400);
    const canvas = fake.renderView.mock.calls.filter(([, , req]) => req.trace_id);
    expect(canvas.map(([, tier]) => tier)).toEqual(['live', 'live', 'full']);
    expect(canvas.at(-1)?.[2].adjustments.shadows).toBe(30);
  });

  it('retries the latest edit after an obsolete render fails without exposing that error', async () => {
    let reject!: (reason: Error) => void;
    fake.renderView.mockImplementationOnce(() => new Promise((_resolve, no) => { reject = no; }));
    const pending = session.requestPrint();
    await vi.advanceTimersByTimeAsync(0);
    session.setAdjustments((a) => ({ ...a, exposure: 2 }));
    reject(new Error('obsolete request failed'));
    await pending;
    await vi.advanceTimersByTimeAsync(0);
    expect(fake.renderView).toHaveBeenCalledTimes(2);
    expect(fake.frames.print?.data[0]).toBe(200);
    expect(session.sessionStore.getState().lastError).toBeNull();
  });

  it('discards the idle full-quality reply when a new grade arrives during it', async () => {
    let release!: (reply: RenderReply) => void;
    session.sessionStore.setState({ nativeSize: { width: 7028, height: 4688 } });
    fake.renderView.mockResolvedValueOnce(frame(100))
      .mockImplementationOnce(() => new Promise((resolve) => { release = resolve; }));
    await session.requestPrint();
    await vi.advanceTimersByTimeAsync(400);
    expect(fake.renderView.mock.calls[1]![1]).toBe('full');
    session.setAdjustments((a) => ({ ...a, contrast: 30 }));
    release({ ...frame(10), tier: 'full' });
    await vi.advanceTimersByTimeAsync(0);
    expect(fake.renderView).toHaveBeenCalledTimes(3);
    expect(fake.renderView.mock.calls[2]![2]).toMatchObject({ adjustments: { contrast: 30 } });
    expect(fake.frames.print?.data[0]).toBe(200);
    expect(session.sessionStore.getState().imageVersion).toBe(2);
  });

  it('paints the embedded camera preview before the engine open is sent', async () => {
    let resolveOpen!: (value: unknown) => void;
    fake.thumbnail.mockResolvedValue(frame(50));
    // A saved film-edge seed keeps real WebCrypto off this fake-timer path.
    const saved = newSidecar();
    saved.params.filmEdge.seeded = true;
    let finishRead!: (value: unknown) => void;
    fake.sidecarLoad.mockImplementationOnce(() => new Promise((resolve) => { finishRead = resolve; }));
    fake.open.mockImplementation(() => new Promise((resolve) => { resolveOpen = resolve; }));
    const hello = { methods: ['render_view'], thumbnail_options: ['embedded-only'] } as HelloResult;
    session.sessionStore.setState({ selection: null, engineSession: null, hello, hostState: { phase: 'ready', hello } });
    const opening = session.select('/owned/new.ARW');
    await vi.advanceTimersByTimeAsync(0);
    expect(fake.thumbnail).toHaveBeenCalledWith('/owned/new.ARW', 512, true);
    expect(fake.frames.original).toBeNull();
    expect(fake.open).not.toHaveBeenCalled();
    finishRead(saved);
    await vi.advanceTimersByTimeAsync(0);
    expect(fake.thumbnail).toHaveBeenCalledTimes(1);
    const thumbnailOrder = fake.thumbnail.mock.invocationCallOrder[0]!;
    const openOrder = fake.open.mock.invocationCallOrder[0]!;
    expect(thumbnailOrder).toBeLessThan(openOrder);
    expect(fake.frames.original?.data[0]).toBe(50);
    expect(fake.logs.some((message) => message.includes('"source":"camera-preview"'))).toBe(true);
    resolveOpen({ session: 'new', width: 1, height: 1, kind: 'raw', metadata: {}, params: {}, timings_ms: {} });
    await opening;
    await vi.advanceTimersByTimeAsync(0);
  });

  it('records decode phases and the first actual preview commit/draw, not merely open completion', async () => {
    fake.thumbnail.mockResolvedValue(frame(50));
    const raw = { open: 1, unpack: 2, process: 3, convert: 4, total: 10, openmp_enabled: true, workers: 8 };
    fake.open.mockResolvedValue({ session: 'new', width: 1, height: 1, kind: 'raw', metadata: {}, params: {},
      timings_ms: { decode: 12, open: 5, raw } });
    session.sessionStore.setState({ selection: null, engineSession: null,
      hostState: { phase: 'ready', hello: { methods: ['render_view'] } as HelloResult } });
    await session.select('/owned/new.ARW');
    await vi.advanceTimersByTimeAsync(0);
    const open = fake.logs.find((message) => message.startsWith('session: open '));
    expect(open).toContain('"raw":{"open":1,"unpack":2,"process":3,"convert":4,"total":10,"openmp_enabled":true,"workers":8}');
    const engineEvents = () => fake.logs.filter((message) => message.startsWith('session: first_view '));
    expect(engineEvents().filter((message) => message.includes('"event":"committed"'))).toHaveLength(1);
    expect(fake.logs.some((message) => message.includes('"event":"draw_submitted"'))).toBe(false);
    session.notePreviewDrawn();
    session.notePreviewDrawn();
    expect(engineEvents().filter((message) => message.includes('"event":"draw_submitted"'))).toHaveLength(1);
    expect(fake.logs.filter((message) => message.startsWith('session: preview_visible ') && message.includes('"event":"draw_submitted"'))).toHaveLength(1);
  });

  it('requests rgba8 for zoomed detail above preview edge and keeps rgba16 for Fit', async () => {
    const hello = { methods: ['render_view'], view_formats: ['rgba8', 'rgba16'] } as HelloResult;
    session.sessionStore.setState({ hello, nativeSize: { width: 7028, height: 4688 }, maxTextureSize: 8192 });
    await session.requestPrint();
    expect(fake.renderView).toHaveBeenCalledWith('s1', 'live', expect.objectContaining({ format: 'rgba8' }));
    await vi.advanceTimersByTimeAsync(400);
    expect(fake.renderView).toHaveBeenCalledWith('s1', 'full', expect.objectContaining({ format: 'rgba16', long_edge: 2560 }));
    fake.renderView.mockClear();
    session.setView({ fit: false, zoom: 1 });
    await vi.advanceTimersByTimeAsync(0);
    expect(fake.renderView).toHaveBeenCalledWith('s1', 'full', expect.objectContaining({ format: 'rgba8', long_edge: 0 }));
  });

  it('coalesces rapid deferred wheel zoom ticks into one zoomed render after settling', async () => {
    session.sessionStore.setState({ nativeSize: { width: 7028, height: 4688 }, maxTextureSize: 8192 });
    await session.requestPrint();
    fake.renderView.mockClear();
    session.setView({ fit: false, zoom: 0.55 }, { deferDetail: true });
    await vi.advanceTimersByTimeAsync(50);
    session.setView({ fit: false, zoom: 0.7 }, { deferDetail: true });
    await vi.advanceTimersByTimeAsync(50);
    session.setView({ fit: false, zoom: 0.85 }, { deferDetail: true });
    expect(fake.renderView).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(160);
    expect(fake.renderView).toHaveBeenCalledTimes(1);
    expect(fake.renderView).toHaveBeenCalledWith('s1', 'full', expect.objectContaining({ long_edge: 5974 }));
  });

  async function stagedErase() {
    const hello = { methods: ['render_view', 'redecode', 'retouch_apply', 'retouch_sync'] } as HelloResult;
    fake.open.mockResolvedValueOnce({ session: 'half', width: 3514, height: 2344, kind: 'raw', metadata: {}, params: {} });
    session.sessionStore.setState({ hello, hostState: { phase: 'ready', hello } });
    await session.select('/owned/staged.ARW');
    expect(fake.open.mock.calls.at(-1)?.[2]).toMatchObject({ half_size: true });
    session.sessionStore.setState({ retouchActive: true, retouchDraft: {
      ...session.sessionStore.getState().retouchDraft, mode: 'smart', strokes: [{ points: [[0.5, 0.5]], radius: 0.03 }],
    } });
  }

  it.each([false, true])('waits for the full RAW before removal (decode already running: %s)', async (started) => {
    let finish!: () => void;
    fake.redecode.mockImplementationOnce(() => new Promise((resolve) => {
      finish = () => resolve({ width: 7028, height: 4688 });
    }));
    await stagedErase();
    if (started) await vi.advanceTimersByTimeAsync(1);
    expect(fake.redecode).toHaveBeenCalledTimes(started ? 1 : 0);
    const applying = session.applyRetouchDraft();
    await vi.advanceTimersByTimeAsync(1);
    expect(fake.retouchApply).not.toHaveBeenCalled();
    expect(fake.redecode).toHaveBeenCalledTimes(1);
    expect(fake.redecode.mock.calls[0]![1]).not.toHaveProperty('half_size');
    finish();
    await applying;
    expect(fake.retouchApply).toHaveBeenCalledTimes(1);
    expect(session.sessionStore.getState().nativeSize).toEqual({ width: 7028, height: 4688 });
    await session.regenerateRetouchOp(session.sessionStore.getState().sidecar.retouch![0]!.id);
    expect(fake.retouchSync).toHaveBeenCalledTimes(1);
    expect(fake.redecode).toHaveBeenCalledTimes(1);
  });

  it('keeps the draft on a failed full decode and allows retry', async () => {
    await stagedErase();
    fake.redecode.mockRejectedValueOnce(new Error('failed decode'));
    await session.applyRetouchDraft();
    expect(fake.retouchApply).not.toHaveBeenCalled();
    expect(session.sessionStore.getState()).toMatchObject({ retouchBusy: false, retouchError: expect.any(String) });
    expect(session.sessionStore.getState().retouchDraft.strokes).toHaveLength(1);
    await session.applyRetouchDraft();
    expect(fake.retouchApply).toHaveBeenCalledTimes(1);
  });

  it('can cancel while waiting for a full RAW without consuming the draft', async () => {
    await stagedErase();
    const applying = session.applyRetouchDraft();
    await session.cancelRetouch();
    await applying;
    expect(fake.retouchApply).not.toHaveBeenCalled();
    expect(fake.cancel).not.toHaveBeenCalled();
    expect(session.sessionStore.getState()).toMatchObject({ retouchBusy: false, retouchActiveProgressId: null });
    expect(session.sessionStore.getState().retouchDraft.strokes).toHaveLength(1);
  });

  it('attributes slow retouch replay to retouch, not open transport', async () => {
    const sc = newSidecar();
    sc.params.filmEdge.seeded = true;
    sc.retouch = [{
      id: 'r1', enabled: true, mode: 'fast', seed: 1, feather: 0.25, protectSubject: false,
      strokes: [{ points: [[0.5, 0.5]], radius: 0.03 }],
    }];
    fake.sidecarLoad.mockResolvedValueOnce(sc);
    fake.open.mockResolvedValueOnce({ session: 's-retouch', width: 2000, height: 1500, kind: 'raw', metadata: {},
      params: {}, timings_ms: { decode: 12, open: 5 } });
    fake.retouchSync.mockImplementationOnce(() => new Promise((resolve) =>
      setTimeout(() => resolve({ applied_count: 1, cache_hits: 1, elapsed_ms: 4890 }), 5000)));
    const hello = { methods: ['render_view', 'retouch_sync', 'redecode'] } as HelloResult;
    session.sessionStore.setState({ selection: null, engineSession: null, hello, hostState: { phase: 'ready', hello } });
    const selecting = session.select('/owned/retouched.ARW');
    await vi.advanceTimersByTimeAsync(0);
    expect(fake.open.mock.calls.at(-1)?.[2]).not.toMatchObject({ half_size: true });
    expect(session.sessionStore.getState().engineSession).toBeNull();
    await vi.advanceTimersByTimeAsync(5000);
    await selecting;
    const line = fake.logs.find((v) => v.startsWith('session: open '))!;
    expect(JSON.parse(line.slice('session: open '.length))).toMatchObject({
      queue_transport_ms: 0, retouch_sync_ms: 5000, retouch_engine_ms: 4890, retouch_cache_hits: 1, retouch_applied: 1,
    });
  });

  it('cancels manual removal on a switch and keeps staged opening for disabled erases', async () => {
    const sc = newSidecar();
    sc.params.filmEdge.seeded = true;
    sc.retouch = [{
      id: 'disabled', enabled: false, mode: 'fast', seed: 1, feather: 0.25, protectSubject: false,
      strokes: [{ points: [[0.5, 0.5]], radius: 0.03 }],
    }];
    fake.sidecarLoad.mockResolvedValueOnce(sc);
    fake.open.mockResolvedValueOnce({ session: 's-raw', width: 2000, height: 1500, kind: 'raw', metadata: {},
      params: {}, full_resolution: true, timings_ms: {} });
    const hello = { methods: ['render_view', 'retouch_sync', 'redecode'] } as HelloResult;
    session.sessionStore.setState({ retouchBusy: true, retouchActiveProgressId: 'manual-erase', hello, hostState: { phase: 'ready', hello } });
    await session.select('/owned/disabled.ARW');
    expect(fake.cancel).toHaveBeenCalledWith('s1', 'manual-erase');
    expect(fake.open.mock.calls.at(-1)?.[2]).toMatchObject({ half_size: true });
    expect(fake.retouchSync).not.toHaveBeenCalled();
  });

  it('waits for full resolution when re-enabling a disabled fast removal', async () => {
    await stagedErase();
    const { sidecar, retouchDraft } = session.sessionStore.getState();
    session.sessionStore.setState({ sidecar: { ...sidecar, retouch: [{
      id: 'disabled', enabled: false, mode: 'fast', seed: 1, feather: 0.25, protectSubject: false,
      strokes: retouchDraft.strokes,
    }] } });
    const toggling = session.toggleRetouchOp('disabled');
    expect(fake.retouchSync).not.toHaveBeenCalled();
    await toggling;
    expect(fake.redecode).toHaveBeenCalledTimes(1);
    expect(fake.retouchSync).toHaveBeenCalledTimes(1);
  });

  it('does not submit a pending removal after switching to another session', async () => {
    await stagedErase();
    const applying = session.applyRetouchDraft();
    session.sessionStore.setState({ selection: '/owned/next.ARW', engineSession: 'next' });
    await applying;
    expect(fake.retouchApply).not.toHaveBeenCalled();
    expect(session.sessionStore.getState().retouchBusy).toBe(false);
  });

  it('keeps the session available to disable edits if a removal model is missing', async () => {
    const sc = newSidecar();
    sc.params.filmEdge.seeded = true;
    sc.retouch = [{
      id: 'unavailable', enabled: true, mode: 'smart', seed: 1, feather: 0.25, protectSubject: false,
      strokes: [{ points: [[0.5, 0.5]], radius: 0.03 }],
    }];
    fake.sidecarLoad.mockResolvedValueOnce(sc);
    fake.open.mockResolvedValueOnce({ session: 'unsupported', width: 2000, height: 1500, kind: 'raw', metadata: {},
      params: {}, timings_ms: {} });
    fake.retouchSync.mockRejectedValueOnce(new Error('model unavailable'));
    const hello = { methods: ['render_view', 'retouch_sync', 'redecode'] } as HelloResult;
    session.sessionStore.setState({ hello, hostState: { phase: 'ready', hello } });
    await session.select('/owned/missing.ARW');
    expect(session.sessionStore.getState()).toMatchObject({ engineSession: 'unsupported', retouchError: 'model unavailable' });
    expect(fake.renderView).not.toHaveBeenCalled();
    session.setParams(p => ({ ...p, exposureBaselineEV: 1.25 }));
    await vi.advanceTimersByTimeAsync(1000);
    session.notePreviewDrawn();
    expect(session.canQuickExportCurrent()).toBe(false);
    fake.retouchSync.mockResolvedValueOnce({});
    await session.toggleRetouchOp('unavailable');
    await vi.advanceTimersByTimeAsync(1000);
    expect(session.sessionStore.getState().sidecar.retouch?.[0]?.enabled).toBe(false);
    session.notePreviewDrawn();
    expect(session.canQuickExportCurrent()).toBe(true);
  });

  it('cancels an in-flight retouch_sync when switching to another photograph', async () => {
    let resolveSync!: (value: { applied_count: number; cache_hits: number; elapsed_ms: number }) => void;
    fake.retouchSync.mockImplementationOnce(() => new Promise((r) => { resolveSync = r; }))
      .mockResolvedValue({ applied_count: 0, cache_hits: 0, elapsed_ms: 1 });
    const withRetouch = newSidecar();
    withRetouch.params.filmEdge.seeded = true;
    withRetouch.retouch = [{
      id: 'r1', enabled: true, mode: 'smart', seed: 1, feather: 0.25, protectSubject: false,
      strokes: [{ points: [[0.5, 0.5]], radius: 0.03 }],
    }];
    const nextSidecar = newSidecar();
    nextSidecar.params.filmEdge.seeded = true;
    fake.sidecarLoad.mockResolvedValueOnce(withRetouch).mockResolvedValueOnce(nextSidecar);
    fake.open.mockResolvedValueOnce({ session: 's-retouch', width: 2000, height: 1500, kind: 'raw', metadata: {}, params: {}, timings_ms: {} })
      .mockResolvedValueOnce({ session: 's-next', width: 2000, height: 1500, kind: 'raw', metadata: {}, params: {}, timings_ms: {} });
    const hello = { methods: ['render_view', 'retouch_sync'] } as HelloResult;
    session.sessionStore.setState({ selection: null, engineSession: null, hello, hostState: { phase: 'ready', hello } });

    const firstOpen = session.select('/owned/first.ARW');
    await vi.advanceTimersByTimeAsync(0);
    expect(fake.retouchSync).toHaveBeenCalledTimes(1);
    const progressId = fake.retouchSync.mock.calls[0]![2] as string;
    expect(progressId).toMatch(/^retouch-sync-/);

    const secondOpen = session.select('/owned/second.ARW');
    await vi.advanceTimersByTimeAsync(0);
    expect(fake.cancel).toHaveBeenCalledWith('s-retouch', progressId);
    resolveSync({ applied_count: 1, cache_hits: 0, elapsed_ms: 500 });
    await Promise.all([firstOpen, secondOpen]);
    expect(fake.close).toHaveBeenCalledWith('s-retouch');
    expect(session.sessionStore.getState().engineSession).toBe('s-next');
  });

  it('preserves pending live-tier drag options when a background full render finishes mid-drag', async () => {
    session.sessionStore.setState({
      nativeSize: { width: 7028, height: 4688 },
      maxTextureSize: 8192,
      canvasPx: { width: 1400, height: 900 },
      view: { fit: false, zoom: 1, cx: 0.5, cy: 0.5 },
    });
    await session.requestPrint();
    fake.renderView.mockClear();

    // Start a background full render (e.g. idle settle) and hold it in flight.
    let releaseFull!: (reply: RenderReply) => void;
    fake.renderView.mockImplementationOnce(() => new Promise((resolve) => { releaseFull = resolve; }));
    await vi.advanceTimersByTimeAsync(400);
    expect(fake.renderView).toHaveBeenCalledTimes(1);
    expect(fake.renderView.mock.calls[0]![1]).toBe('full');
    expect(fake.renderView.mock.calls[0]![2]).toMatchObject({ cache_display_frame: false });

    // While that full render is in flight, the user drags a slider ({ full: false }).
    session.setAdjustments((a) => ({ ...a, exposure: 0.75 }), { full: false });
    const [sid, , { progress_id }] = fake.renderView.mock.calls[0]!;
    expect(progress_id).toMatch(/^preview-/);
    expect(fake.cancel).toHaveBeenCalledWith(sid, progress_id);
    releaseFull({ ...frame(150), tier: 'full' });
    await vi.advanceTimersByTimeAsync(0);

    // Catch-up render must honor pendingPrintOpts ({ full: false }) on the live tier, NOT full!
    expect(fake.renderView).toHaveBeenCalledTimes(2);
    expect(fake.renderView.mock.calls[1]![1]).toBe('live');
    expect(fake.renderView.mock.calls[1]![2]).toMatchObject({
      adjustments: { exposure: 0.75 },
      long_edge: 1400,
    });
  });

  it('ignores thumbnail refresh failures after a full render succeeds', async () => {
    session.sessionStore.setState({
      nativeSize: { width: 7028, height: 4688 },
      maxTextureSize: 8192,
      canvasPx: { width: 1600, height: 1000 },
    });
    await session.requestPrint();
    fake.renderView.mockClear();
    fake.renderView
      .mockResolvedValueOnce({ ...frame(220), tier: 'full' })
      .mockRejectedValueOnce(new Error('transient thumb error'));

    await vi.advanceTimersByTimeAsync(400);
    expect(session.sessionStore.getState().badge).toBe('full');
    expect(session.sessionStore.getState().lastError).toBeNull();
  });

  it('blocks openCollection and solveNow while batchExporting is active', async () => {
    session.sessionStore.setState({
      batchExporting: true,
      frames: [{ path: '/owned/frame.ARW', name: 'frame.ARW', size: 1, mtime_ms: 0 }],
    });
    await session.openCollection('/other', [{ path: '/other/b.ARW', name: 'b.ARW', size: 1, mtime_ms: 0 }]);
    expect(session.sessionStore.getState().frames.map((f) => f.path)).toEqual(['/owned/frame.ARW']);
    await session.solveNow();
    expect(session.sessionStore.getState().developing).toBe(false);
  });
});
