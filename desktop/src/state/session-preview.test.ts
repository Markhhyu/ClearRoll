import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { HelloResult } from '@shared/protocol';
import type { RenderReply } from '../host/client';
import type * as SessionModule from './session';
import { newSidecar } from '@shared/sidecar';

const fake = vi.hoisted(() => ({
  encode: vi.fn(), setParams: vi.fn(async () => ({})), renderView: vi.fn(), render: vi.fn(),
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
vi.mock('../image/thumbnail', () => ({ makeThumbFromPrint: fake.encode, THUMB_EDGE: 320 }));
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
  fake.encode.mockReset().mockResolvedValue('blob:fresh');
  fake.renderView.mockReset().mockResolvedValue(frame(200));
  session = await import('./session');
  session.sessionStore.setState({ selection: '/owned/frame.ARW', picked: ['/owned/frame.ARW'], engineSession: 's1',
    hello: { methods: ['render_view'] } as HelloResult, sidecar: newSidecar(), nativeSize: { width: 1, height: 1 },
    imageVersion: 0, displaySpace: 'srgb' });
});
afterEach(() => { vi.clearAllTimers(); vi.useRealTimers(); vi.unstubAllGlobals(); });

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
      canvasPx: { width: 1600, height: 1000 }, sidecar,
      hostState: { phase: 'ready', hello: session.sessionStore.getState().hello! } });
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

  it('cancels a pending selection when the user immediately returns to the still-open frame', async () => {
    const saved = newSidecar();
    saved.params.filmEdge.seeded = true;
    let release!: (value: unknown) => void;
    fake.sidecarLoad.mockImplementationOnce(() => new Promise(resolve => { release = resolve; }));
    fake.open.mockResolvedValue({ session: 's2', width: 1, height: 1, kind: 'raw', metadata: {} });
    const opening = session.select('/owned/other.ARW');
    await vi.advanceTimersByTimeAsync(0);
    expect(fake.sidecarLoad).toHaveBeenCalled();
    await session.select('/owned/frame.ARW');
    release(saved);
    await opening;
    expect(session.sessionStore.getState()).toMatchObject({ selection: '/owned/frame.ARW', engineSession: 's1' });
    expect(fake.close).not.toHaveBeenCalled();
    expect(fake.open).not.toHaveBeenCalled();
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

describe('desktop print thumbnail admission', () => {
  beforeEach(() => {
    const hello = session.sessionStore.getState().hello!;
    session.sessionStore.setState({ hostState: { phase: 'ready', hello }, nativeSize: { width: 6000, height: 4000 } });
  });
  afterEach(() => vi.restoreAllMocks());

  it.each([true, false])('keeps the 400ms clock with background=%s and slow encoding', async background => {
    const lane = session.printThumbnails;
    expect(lane.snapshot().background).toBe(false);
    if (background) lane.begin(true);
    let release!: (url: string) => void;
    fake.encode.mockImplementationOnce(() => new Promise(resolve => { release = resolve; }));
    await session.requestPrint();
    await vi.advanceTimersByTimeAsync(399);
    expect(fake.encode).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1);
    expect(lane.snapshot()).toMatchObject({ active: 1, enqueued: 1, detached: Number(background) });
    expect(() => lane.begin(!background)).toThrow();
    expect(() => lane.read()).toThrow();
    const calls = fake.renderView.mock.calls.length;
    await vi.advanceTimersByTimeAsync(10);
    await session.requestPrint();
    expect(fake.renderView.mock.calls.length - calls).toBe(Number(background));
    release('blob:obsolete');
    await vi.advanceTimersByTimeAsync(400);
    expect(lane.read()).toMatchObject({ fresh: true, url: 'blob:fresh', delta: 1,
      stats: { committed: 1, discarded: 1, revoked: 1, overlaps: Number(background) } });
  });

  it('merges 100 refreshes, never encodes a superseded host response and finishes the winner', async () => {
    const lane = session.printThumbnails;
    const { renderScheduler } = await import('./renderScheduler');
    fake.frames.print = frame(17);
    let finish!: (reply: RenderReply) => void;
    fake.renderView.mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
    for (let i = 0; i < 100; i++) lane.submit(renderScheduler.current, 's1');
    expect(lane.snapshot()).toMatchObject({ active: 1, pending: 1, merged: 98 });
    expect(fake.renderView).toHaveBeenCalledOnce();
    finish(frame(5));
    await vi.advanceTimersByTimeAsync(0);
    expect(fake.encode).toHaveBeenCalledExactlyOnceWith(frame(200));
    expect(lane.read()).toMatchObject({ fresh: true, stats: { discarded: 99, started: 2, committed: 1 } });
  });

  it.each(['reset', 'invalidate', 'reload', 'frame', 'export', 'decode', 'restart', 'close'])(
    'never reinstalls a delayed URL after %s, including same-path reuse', async event => {
      const { thumbs } = await import('./thumbs');
      const { renderScheduler } = await import('./renderScheduler');
      const store = session.sessionStore, original = store.getState(), lane = session.printThumbnails;
      const revoke = vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {});
      fake.frames.print = frame(1);
      let release!: (url: string) => void;
      fake.encode.mockImplementationOnce(() => new Promise(resolve => { release = resolve; }));
      lane.submit(renderScheduler.current, 's1');
      await vi.advanceTimersByTimeAsync(0);
      if (event === 'reset') thumbs.reset();
      if (event === 'invalidate') thumbs.invalidate(original.selection!);
      if (event === 'frame') fake.frames.print = frame(2);
      if (event === 'reload') store.setState({ engineSession: null });
      if (event === 'export') store.setState({ batchExporting: true });
      if (event === 'decode') store.setState({ redecoding: true });
      if (event === 'restart') store.setState({ hostState: { phase: 'starting' } });
      if (event === 'close') await session.prepareWindowClose();
      store.setState(original);
      release('blob:old');
      await vi.advanceTimersByTimeAsync(0);
      expect(lane.read()).toMatchObject({ fresh: false, stats: { discarded: 1, committed: 0 } });
      expect(revoke).toHaveBeenCalledExactlyOnceWith('blob:old');
      expect(thumbs.peekPrint(original.selection!)).toBeNull();
    },
  );

  it('settles a drag and undo/redo over unfinished print requests', async () => {
    const lane = session.printThumbnails;
    lane.begin(true);
    session.undoBoundary();
    const requests: ((reply: RenderReply) => void)[] = [];
    fake.renderView.mockImplementation((_sid, tier, options) => options.long_edge === 320
      ? new Promise(resolve => requests.push(resolve))
      : Promise.resolve({ ...frame(99), tier }));
    for (let i = 1; i <= 50; i++) {
      session.setAdjustments(a => ({ ...a, exposure: i / 50 }), { full: false, coalesce: i > 1 });
      await vi.advanceTimersByTimeAsync(12);
    }
    expect(lane.snapshot().enqueued).toBe(0);
    session.commitAdjustments();
    await vi.advanceTimersByTimeAsync(400);
    expect(lane.snapshot().active).toBe(1);
    const ev = () => session.sessionStore.getState().sidecar.adjustments.exposure;
    expect(ev()).toBe(1);
    session.undo();
    expect(ev()).toBe(0);
    await vi.advanceTimersByTimeAsync(400);
    expect(lane.snapshot().pending).toBe(1);
    requests.shift()!(frame(100));
    await vi.advanceTimersByTimeAsync(0);
    expect(requests).toHaveLength(1);
    session.redo();
    expect(ev()).toBe(1);
    requests.shift()!(frame(101));
    await vi.advanceTimersByTimeAsync(400);
    requests.shift()!(frame(102));
    await vi.advanceTimersByTimeAsync(0);
    expect(fake.encode).toHaveBeenCalledExactlyOnceWith(frame(102));
    expect(lane.read()).toMatchObject({ fresh: true, stats: { committed: 1, discarded: 2 } });
  });

  it('finishes opening the chosen frame when a second draft interrupts its first render', async () => {
    const saved = newSidecar();
    saved.params.filmEdge.seeded = true;
    fake.sidecarLoad.mockResolvedValue(saved);
    fake.open.mockResolvedValue({ session: 'final', width: 1, height: 1, kind: 'raw', metadata: {} });
    session.sessionStore.setState({ developing: true });
    const other = session.select('/owned/other.ARW');
    await session.select('/owned/frame.ARW');
    await other;
    expect(session.sessionStore.getState()).toMatchObject({
      developing: false, engineSession: 'final', selection: '/owned/frame.ARW',
    });
  });

  it('holds synchronous admission even for a native-size shortcut', async () => {
    session.sessionStore.setState({ nativeSize: { width: 64, height: 64 } });
    const lane = session.printThumbnails;
    lane.begin(false);
    let release!: (url: string) => void;
    fake.encode.mockImplementationOnce(() => new Promise(resolve => { release = resolve; }));
    await session.requestPrint();
    await vi.advanceTimersByTimeAsync(400);
    await session.requestPrint();
    await vi.advanceTimersByTimeAsync(400);
    expect(lane.snapshot()).toMatchObject({ active: 1, enqueued: 1, overlaps: 0, waiting: 0 });
    release('blob:old');
    await vi.advanceTimersByTimeAsync(400);
    expect(lane.read()).toMatchObject({ fresh: true, stats: { detached: 0, overlaps: 0 } });
  });

  it('does not supersede an external reload with a same-frame click', async () => {
    let release!: (value: unknown) => void;
    fake.sidecarLoad.mockImplementationOnce(() => new Promise(resolve => { release = resolve; }));
    fake.open.mockResolvedValue({ session: 'reloaded', width: 1, height: 1, kind: 'raw', metadata: {} });
    const opening = session.select('/owned/frame.ARW', { externalReload: true });
    await vi.advanceTimersByTimeAsync(0);
    await session.select('/owned/frame.ARW');
    const saved = newSidecar();
    saved.params.filmEdge.seeded = true;
    release(saved);
    await opening;
    expect(session.sessionStore.getState().engineSession).toBe('reloaded');
  });

  it('keeps both synchronous callers waiting through a replacement', async () => {
    const { renderScheduler } = await import('./renderScheduler');
    fake.frames.print = frame(1);
    const lane = session.printThumbnails;
    lane.begin(false);
    const jobs: ((reply: RenderReply) => void)[] = [];
    fake.renderView.mockImplementation(() => new Promise(resolve => jobs.push(resolve)));
    const a = lane.submit(renderScheduler.current, 's1');
    lane.suspend();
    lane.restore();
    expect(lane.snapshot()).toMatchObject({ enqueued: 1, pending: 0 });
    const b = lane.submit(renderScheduler.current, 's1');
    const done = vi.fn();
    void Promise.all([a, b]).then(done);
    expect(b).toBeInstanceOf(Promise);
    jobs.shift()!(frame(2));
    await vi.advanceTimersByTimeAsync(0);
    expect(done).not.toHaveBeenCalled();
    jobs.shift()!(frame(3));
    await vi.advanceTimersByTimeAsync(0);
    expect(done).toHaveBeenCalledOnce();
    expect(lane.read().fresh).toBe(true);
  });

  it.each([true, false])('rearms filmstrip after a slow print with background=%s', async background => {
    if (background) session.printThumbnails.begin(true);
    const { thumbs } = await import('./thumbs');
    let release!: (url: string) => void;
    fake.encode.mockImplementationOnce(() => new Promise(resolve => { release = resolve; }));
    await session.requestPrint();
    await vi.advanceTimersByTimeAsync(2000);
    expect(session.printThumbnails.snapshot().active).toBe(1);
    expect(thumbs.snapshot().paused).toBe(true);
    release('blob:done');
    await vi.advanceTimersByTimeAsync(1200);
    expect(thumbs.snapshot().paused).toBe(false);
  });

  it('counts failures and recovers without a canvas error', async () => {
    const { renderScheduler } = await import('./renderScheduler');
    const lane = session.printThumbnails;
    fake.frames.print = frame(2);
    fake.renderView.mockRejectedValueOnce(new Error('timeout'));
    fake.encode.mockRejectedValueOnce(new Error('encoding')).mockResolvedValueOnce(null);
    for (let i = 0; i < 4; i++) {
      lane.submit(renderScheduler.current, 's1');
      await vi.advanceTimersByTimeAsync(0);
      expect(lane.idle()).toBe(true);
    }
    expect(lane.read()).toMatchObject({ fresh: true, stats: { errors: 3, committed: 1 } });
    expect(session.sessionStore.getState().lastError).toBeNull();
    expect(fake.logs).toContain('session: print thumbnail unavailable');
  });
});
