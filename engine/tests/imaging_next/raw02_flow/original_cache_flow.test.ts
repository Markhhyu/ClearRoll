// RAW-02 original cache regressions: process-version keys, cache invalidation
// and late cache/decoded-source responses. Pure CPU mocked session only.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { encodeSidecar, newSidecar } from '@shared/sidecar';
import type { HelloResult } from '@shared/protocol';
import type { RgbaImage } from '../../../../desktop/src/host/client';
import type * as SessionModule from '../../../../desktop/src/state/session';
import type * as FramesModule from '../../../../desktop/src/state/frames';
import type { DisplayCacheDescriptor } from '../../../../desktop/src/state/displayCache';

const fake = vi.hoisted(() => ({
  key: vi.fn(), read: vi.fn(), write: vi.fn(), peek: vi.fn(), forget: vi.fn(),
  open: vi.fn(), close: vi.fn(), render: vi.fn(), source: vi.fn(), load: vi.fn(), save: vi.fn(),
  profileRoots: vi.fn(),
}));
vi.mock('../../../../desktop/src/state/displayCache', () => ({
  displayCacheKey: fake.key, readDisplayCache: fake.read, writeDisplayCache: fake.write,
  forgetDisplayMemoryCache: fake.forget, peekDisplayCache: fake.peek,
}));
vi.mock('../../../../desktop/src/ports/host', () => ({
  HostCallError: class extends Error {
    readonly code: string;
    readonly method: string;
    constructor(method: string, code: string, message: string) { super(message); this.code = code; this.method = method; }
  },
  hostPort: () => ({
    open: fake.open, close: fake.close, renderView: fake.render, renderSource: fake.source,
    setParams: async () => ({}), setProfileRoots: async () => {},
    thumbnail: async () => { throw new Error('No embedded fixture'); },
  }),
}));
vi.mock('../../../../desktop/src/ports/packs', () => ({
  packPort: () => ({ profileRoots: fake.profileRoots, list: async () => ({ packs: [] }) }),
}));
vi.mock('../../../../desktop/src/platform', () => ({
  platform: () => ({
    log: vi.fn(), sidecarLoad: fake.load, sidecarSave: fake.save, setTitle: async () => {},
    storeRead: async () => null, storeWrite: async () => {},
  }),
  baseName: (p: string) => p.split(/[\\/]/).pop() ?? p,
  dirName: (p: string) => p.replace(/[\\/][^\\/]*$/, ''),
}));

let session: typeof SessionModule;
let frames: typeof FramesModule;
const state = () => session.sessionStore.getState();
const hello = {
  methods: ['render_view', 'render_source', 'pick_neutral', 'redecode'],
  process_versions: [1, 2],
  view_formats: ['rgba8', 'rgba16'],
} as HelloResult;
const image = (colorSpace: string): RgbaImage => ({
  width: 6, height: 4, data: new Uint8Array(96), colorSpace, format: 'rgba8',
});
const descriptorOf = (key: string) => JSON.parse(key) as DisplayCacheDescriptor;
const settle = () => vi.advanceTimersByTimeAsync(1);

beforeEach(async () => {
  vi.useFakeTimers();
  vi.resetModules();
  vi.clearAllMocks();
  fake.key.mockImplementation(async (descriptor: DisplayCacheDescriptor) => JSON.stringify(descriptor));
  fake.read.mockResolvedValue(null);
  fake.peek.mockReturnValue(null);
  fake.write.mockResolvedValue(true);
  fake.open.mockResolvedValue({ session: 's1', width: 6000, height: 4000, kind: 'raw', metadata: {} });
  fake.close.mockResolvedValue(undefined);
  fake.render.mockImplementation(async (_sid: string, tier: string) =>
    ({ ...image('native'), tier, reprinted: true, ms: 1 }));
  fake.source.mockImplementation(async () => image('source'));
  fake.save.mockResolvedValue('/owned/a.json');
  fake.profileRoots.mockResolvedValue([]);
  session = await import('../../../../desktop/src/state/session');
  frames = await import('../../../../desktop/src/state/frames');
  session.sessionStore.setState({ hello, hostState: { phase: 'ready', hello } });
});
afterEach(() => { vi.clearAllTimers(); vi.useRealTimers(); });

describe('RAW-02 original cache process-version isolation', () => {
  it('reads and writes original cache entries under process-version-specific keys', async () => {
    fake.load.mockResolvedValue(encodeSidecar({ ...newSidecar(), processVersion: 2 }));
    await session.select('/owned/a.ARW');
    await settle();
    const pv2Original = fake.key.mock.calls
      .map(([descriptor]) => descriptor as DisplayCacheDescriptor)
      .filter((descriptor) => descriptor.kind === 'original'
        && !(descriptor.configuration as { embeddedCameraPreview?: boolean }).embeddedCameraPreview);
    expect(pv2Original.length).toBeGreaterThan(0);
    expect(pv2Original.every((descriptor) =>
      (descriptor.configuration as { processVersion?: number }).processVersion === 2)).toBe(true);
    expect(fake.source).toHaveBeenCalledWith('s1', expect.objectContaining({ process_version: 2 }));
    expect(fake.write.mock.calls.some(([key]) => {
      const descriptor = descriptorOf(key as string);
      return descriptor.kind === 'original'
        && (descriptor.configuration as { processVersion?: number }).processVersion === 2;
    })).toBe(true);

    session.setProcessVersion(1);
    await settle();
    await session.refreshOriginal();
    await settle();
    const pv1Keys = fake.key.mock.calls
      .map(([descriptor]) => descriptor as DisplayCacheDescriptor)
      .filter((descriptor) => descriptor.kind === 'original'
        && !(descriptor.configuration as { embeddedCameraPreview?: boolean }).embeddedCameraPreview
        && (descriptor.configuration as { processVersion?: number }).processVersion === 1);
    expect(pv1Keys.length).toBeGreaterThan(0);
    expect(fake.source).toHaveBeenLastCalledWith('s1', expect.objectContaining({ process_version: 1 }));
    expect(fake.write.mock.calls.some(([key]) => {
      const descriptor = descriptorOf(key as string);
      return descriptor.kind === 'original'
        && (descriptor.configuration as { processVersion?: number }).processVersion === 1;
    })).toBe(true);
  });

  it('discards a late original cache read after a process-version switch', async () => {
    fake.load.mockResolvedValue(null);
    let releaseOldCache!: () => void;
    fake.read.mockImplementation(async (key: string) => {
      const descriptor = descriptorOf(key);
      if (descriptor.kind === 'original') {
        return await new Promise<RgbaImage | null>((resolve) => {
          releaseOldCache = () => resolve(image('cached-old-original'));
        });
      }
      return null;
    });
    await session.select('/owned/a.ARW');
    await settle();
    expect(state().engineSession).toBe('s1');
    expect(frames.frameImages.original?.colorSpace).toBe('source');
    session.setProcessVersion(2);
    await settle();
    expect(state().sidecar.processVersion).toBe(2);
    expect(frames.frameImages.original).toBeNull();
    releaseOldCache();
    await settle();
    expect(frames.frameImages.original?.colorSpace).not.toBe('cached-old-original');
  });

  it('returns null display descriptors for an unsupported process version', async () => {
    const { cachedDisplayDescriptor } = await import('../../../../desktop/src/state/displayRecipe');
    const unknown = {
      ...state(), selection: '/owned/a.ARW', view: { ...state().view, fit: true },
      sidecar: { ...newSidecar(), processVersion: 99 },
    };
    expect(cachedDisplayDescriptor('original', unknown)).toBeNull();
    expect(cachedDisplayDescriptor('print', unknown)).toBeNull();
  });
});
