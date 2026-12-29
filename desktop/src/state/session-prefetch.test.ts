import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { encodeSidecar, newSidecar } from '@shared/sidecar';
import type { HelloResult } from '@shared/protocol';
import type { RenderReply } from '../host/client';
import type * as SessionModule from './session';

const fake = vi.hoisted(() => ({
  open: vi.fn(),
  cancel: vi.fn(async () => true),
  close: vi.fn(async () => {}),
  redecode: vi.fn(),
  renderView: vi.fn(),
  renderSource: vi.fn(),
  prefetch: vi.fn(async () => {}),
  setParams: vi.fn(async () => ({})),
  load: vi.fn<(p: string) => Promise<unknown>>(),
  profileRoots: vi.fn(async () => ['']),
}));

vi.mock('../ports/host', () => ({
  HostCallError: class extends Error { code = 'err'; },
  hostPort: () => ({
    open: fake.open,
    cancel: fake.cancel,
    close: fake.close,
    redecode: fake.redecode,
    renderView: fake.renderView,
    renderSource: fake.renderSource,
    prefetch: fake.prefetch,
    setParams: fake.setParams,
    setProfileRoots: fake.profileRoots,
    thumbnail: async () => { throw new Error('no embedded'); },
  }),
}));

vi.mock('../ports/packs', () => ({
  packPort: () => ({ profileRoots: fake.profileRoots }),
}));

vi.mock('../platform', () => ({
  platform: () => ({
    log: vi.fn(),
    sidecarLoad: fake.load,
    sidecarSave: async () => '',
    pairLoad: async () => ({ left: null, right: null }),
    setTitle: async () => {},
  }),
  baseName: (p: string) => p.split('/').pop()!,
  dirName: (p: string) => p.slice(0, p.lastIndexOf('/')),
}));

const hello: HelloResult = {
  protocol: 1,
  host_version: '0.1.0',
  build_info: 'test',
  resources_dir: '',
  backend: { api: 'vulkan', device_name: 'test' },
  capabilities: null,
  methods: ['open', 'redecode', 'render_view', 'render_source', 'prefetch'],
  prefetch: true,
  view_formats: ['rgba8', 'rgba16'],
};

const frameReply = (tier: 'live' | 'full'): RenderReply => ({
  width: 6,
  height: 4,
  data: new Uint8Array(6 * 4 * (tier === 'full' ? 8 : 4)),
  format: tier === 'full' ? 'rgba16' : 'rgba8',
  colorSpace: 'sRGB',
  tier,
  reprinted: true,
  ms: 1,
});

describe('adjacent photo background prefetch', () => {
  let session: typeof SessionModule;

  beforeEach(async () => {
    vi.useFakeTimers();
    vi.resetModules();
    vi.clearAllMocks();
    vi.stubGlobal('window', { addEventListener: vi.fn() });
    fake.load.mockImplementation(async (p: string) => {
      const sc = newSidecar();
      sc.params = { ...sc.params, filmEdge: { ...sc.params.filmEdge, seeded: true } };
      if (p.endsWith('03.ARW')) {
        sc.decode = {
          ...sc.decode,
          whiteBalance: 'Custom',
          temperature: 6200,
          tint: 12,
          lensCorrection: true,
        };
      }
      return encodeSidecar(sc);
    });
    fake.open.mockResolvedValue({
      session: 's1',
      width: 7028,
      height: 4688,
      kind: 'raw',
      metadata: {},
      params: {},
    });
    fake.redecode.mockResolvedValue({
      session: 's1',
      width: 7028,
      height: 4688,
      kind: 'raw',
      metadata: {},
      params: {},
    });
    fake.renderView.mockImplementation(async (_sid: string, tier: 'live' | 'full') => frameReply(tier));
    fake.renderSource.mockResolvedValue(frameReply('live'));
    session = await import('./session');
    session.sessionStore.setState({
      hello,
      hostState: { phase: 'ready', hello },
      frames: [
        { path: '/roll/01.ARW', name: '01.ARW', size: 1, mtime_ms: 1 },
        { path: '/roll/02.ARW', name: '02.ARW', size: 1, mtime_ms: 1 },
        { path: '/roll/03.ARW', name: '03.ARW', size: 1, mtime_ms: 1 },
        { path: '/roll/pair.spektrapair', name: 'pair.spektrapair', size: 1, mtime_ms: 1 },
      ],
    });
  });

  afterEach(() => {
    vi.clearAllTimers();
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  function enableNavigation() {
    const v2 = { ...hello, capabilities: { raw_navigation_v2: true } } as HelloResult;
    session.sessionStore.setState({ hello: v2, hostState: { phase: 'ready', hello: v2 } });
  }

  it('warms the reverse neighbour first without waiting for the filmstrip idle delay', async () => {
    enableNavigation();
    await session.select('/roll/03.ARW');
    await vi.advanceTimersByTimeAsync(10);
    fake.prefetch.mockClear();
    await session.select('/roll/02.ARW');
    await vi.advanceTimersByTimeAsync(10);
    expect(fake.prefetch).toHaveBeenCalledWith([
      expect.objectContaining({ path: '/roll/01.ARW' }),
      expect.objectContaining({ path: '/roll/03.ARW' }),
    ]);
    expect(fake.renderSource).not.toHaveBeenCalled();
    expect(fake.renderView).toHaveBeenCalledWith('s1', 'live', expect.objectContaining({ progress_id: expect.any(String) }));
  });

  it('skips an unreadable neighbour instead of warming a default recipe for it', async () => {
    enableNavigation();
    fake.load.mockImplementation(async path => {
      if (path === '/roll/03.ARW') throw Error('broken recipe');
      return null;
    });
    await session.select('/roll/02.ARW');
    await vi.advanceTimersByTimeAsync(10);
    expect(fake.load).toHaveBeenCalledWith('/roll/03.ARW');
    expect(fake.prefetch).toHaveBeenCalledWith([expect.objectContaining({ path: '/roll/01.ARW' })]);
  });

  it('targets only the superseded open and still releases a late session', async () => {
    enableNavigation();
    let finish!: () => void;
    fake.open.mockImplementationOnce(() => new Promise(resolve => {
      finish = () => resolve({ session: 'late', width: 12, height: 8, metadata: {}, params: {} });
    }));
    const first = session.select('/roll/01.ARW');
    await vi.advanceTimersByTimeAsync(10);
    const token = fake.open.mock.calls[0]?.[4];
    expect(token).toMatch(/^navigation-/);
    const second = session.select('/roll/02.ARW');
    expect(fake.cancel).toHaveBeenCalledWith('', token);
    finish();
    await Promise.all([first, second]);
    expect(fake.close).toHaveBeenCalledWith('late');
    expect(session.sessionStore.getState().selection).toBe('/roll/02.ARW');
    expect(fake.open.mock.calls[1]?.[4]).not.toBe(token);
  });

  it('prefetches adjacent N+1 and N-1 neighbors with their sidecar decode options when idle', async () => {
    await session.select('/roll/02.ARW');
    await vi.advanceTimersByTimeAsync(2000);
    expect(fake.prefetch).toHaveBeenCalledTimes(1);
    expect(fake.prefetch).toHaveBeenCalledWith([
      {
        path: '/roll/03.ARW',
        decode: expect.objectContaining({
          white_balance: { mode: 'custom', temperature_k: 6200, tint: 12 },
          lens_correction: true,
        }),
      },
      {
        path: '/roll/01.ARW',
        decode: expect.objectContaining({ white_balance: { mode: 'as_shot' } }),
      },
    ]);
  });

  it('skips half-frame .spektrapair neighbors', async () => {
    await session.select('/roll/03.ARW');
    await vi.advanceTimersByTimeAsync(2000);
    expect(fake.prefetch).toHaveBeenCalledTimes(1);
    expect(fake.prefetch).toHaveBeenCalledWith([
      {
        path: '/roll/02.ARW',
        decode: expect.objectContaining({ white_balance: { mode: 'as_shot' } }),
      },
    ]);
  });

  it('skips redundant redecode when open replies full_resolution / prefetch_hit', async () => {
    fake.open.mockResolvedValueOnce({
      session: 's1',
      width: 7028,
      height: 4688,
      kind: 'raw',
      metadata: {},
      params: {},
      full_resolution: true,
      timings_ms: { decode: 0, open: 120, prefetch_hit: true },
    });
    await session.select('/roll/02.ARW');
    await vi.advanceTimersByTimeAsync(500);
    expect(fake.redecode).not.toHaveBeenCalled();
  });

  it('cancels stale prefetch if selection moves while idle sidecar loads are pending', async () => {
    let releaseSidecar!: (v: unknown) => void;
    fake.load.mockImplementation(async (p: string) => {
      if (p.endsWith('02.ARW')) {
        return new Promise((resolve) => {
          releaseSidecar = resolve;
        });
      }
      const sc = newSidecar();
      sc.params = { ...sc.params, filmEdge: { ...sc.params.filmEdge, seeded: true } };
      return encodeSidecar(sc);
    });
    await session.select('/roll/01.ARW');
    await vi.advanceTimersByTimeAsync(2000);
    expect(fake.prefetch).not.toHaveBeenCalled();
    await session.select('/roll/03.ARW');
    releaseSidecar(null);
    await vi.advanceTimersByTimeAsync(10);
    expect(fake.prefetch).not.toHaveBeenCalled();
  });

  it('performs exactly one live and one post-redecode full render during staged RAW open', async () => {
    const events: string[] = [];
    fake.open.mockResolvedValueOnce({
      session: 's1',
      width: 3504,
      height: 2336,
      kind: 'raw',
      metadata: {},
      params: {},
      full_resolution: false,
    });
    fake.redecode.mockImplementationOnce(async () => {
      events.push('redecode:start');
      await new Promise((resolve) => setTimeout(resolve, 500));
      events.push('redecode:end');
      return {
        session: 's1',
        width: 7008,
        height: 4672,
        kind: 'raw',
        metadata: {},
        params: {},
      };
    });
    fake.renderView.mockImplementation(async (_sid: string, tier: 'live' | 'full', opts: { long_edge?: number }) => {
      if (opts?.long_edge !== 320) events.push(`render:${tier}`);
      return frameReply(tier);
    });

    await session.select('/roll/02.ARW');
    await vi.advanceTimersByTimeAsync(1000);

    expect(events).toEqual(['render:live', 'redecode:start', 'redecode:end', 'render:full']);
  });
});
