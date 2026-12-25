// RAW-02 Layer 2 neutral eyedropper regressions (request version, source
// generation, switch/cancel and out-of-order double-click guards).
// Pure CPU mocked unit tests; no host, GPU or real material.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { newSidecar } from '@shared/sidecar';
import type { HelloResult } from '@shared/protocol';
import type * as SessionModule from '../../../../desktop/src/state/session';

const fake = vi.hoisted(() => ({
  sampleLinearPrint: vi.fn(),
  renderView: vi.fn(),
  save: vi.fn(),
  load: vi.fn(),
}));

vi.mock('../../../../desktop/src/ports/host', () => ({
  HostCallError: class extends Error {
    readonly code: string;
    readonly method: string;
    constructor(method: string, code: string, message: string) {
      super(message); this.code = code; this.method = method;
    }
  },
  hostPort: () => ({
    sampleLinearPrint: fake.sampleLinearPrint,
    renderView: fake.renderView,
    setParams: async () => ({}),
    close: async () => {},
    renderSource: async () => ({ width: 2, height: 2, data: new Uint8Array(16), colorSpace: 'sRGB', format: 'rgba8' }),
    setProfileRoots: async () => {},
    state: async () => ({ phase: 'ready', hello: { process_versions: [1, 2] } }),
    onState: () => () => {},
  }),
}));
vi.mock('../../../../desktop/src/ports/packs', () => ({
  packPort: () => ({ profileRoots: async () => [], list: async () => ({ packs: [] }) }),
}));
vi.mock('../../../../desktop/src/platform', () => ({
  platform: () => ({
    log: vi.fn(),
    sidecarLoad: fake.load,
    sidecarSave: fake.save,
    setTitle: async () => {},
    confirm: async () => false,
    message: async () => {},
    storeRead: async () => null,
    storeWrite: async () => {},
  }),
  baseName: (p: string) => p.split(/[\\/]/).pop() ?? p,
  dirName: (p: string) => p.replace(/[\\/][^\\/]*$/, ''),
}));

let session: typeof SessionModule;
const state = () => session.sessionStore.getState();
const hello = {
  methods: ['render_view', 'render_source', 'pick_neutral', 'redecode', 'sample_linear_print'],
  process_versions: [1, 2],
} as HelloResult;
const sample = (rgb: [number, number, number]) => ({ rgb, width: 100, height: 100, radius: 2 });

beforeEach(async () => {
  vi.useFakeTimers();
  vi.resetModules();
  vi.clearAllMocks();
  fake.renderView.mockResolvedValue({
    width: 4, height: 4, data: new Uint8Array(64), colorSpace: 'sRGB', format: 'rgba8', tier: 'live', reprinted: true, ms: 1,
  });
  fake.save.mockResolvedValue('/owned/a.json');
  fake.load.mockResolvedValue(null);
  session = await import('../../../../desktop/src/state/session');
  session.sessionStore.setState({
    selection: '/owned/a.ARW',
    picked: ['/owned/a.ARW'],
    engineSession: 's1',
    hello,
    hostState: { phase: 'ready', hello },
    frameKind: 'raw',
    nativeSize: { width: 6000, height: 4000 },
    sidecar: { ...newSidecar(), processVersion: 2 },
  });
});
afterEach(() => { vi.clearAllTimers(); vi.useRealTimers(); });

describe('RAW-02 Layer 2 neutral eyedropper', () => {
  it('sends explicit process_version on sample_linear_print and rejects a mismatched reply', async () => {
    const { Host } = await import('../../../../desktop/src/host/client');
    const calls: { method: string; params: Record<string, unknown> }[] = [];
    let replyVersion: number | undefined = 2;
    const host = new Host({
      kind: 'tauri' as never,
      request: async (method: string, params: Record<string, unknown>) => {
        calls.push({ method, params });
        return { result: { ...sample([0.5, 0.6, 0.7]), process_version: replyVersion }, payload: new Uint8Array() };
      },
      state: async () => ({ phase: 'ready', hello }),
      onState: () => () => {}, onEvent: () => () => {},
      restart: async () => {}, diagnostics: async () => ({}),
    });
    expect(await host.sampleLinearPrint('s1', 0.5, 0.5, 2)).toEqual(sample([0.5, 0.6, 0.7]));
    expect(calls[0]).toEqual({ method: 'sample_linear_print',
      params: { session: 's1', x: 0.5, y: 0.5, process_version: 2 } });
    replyVersion = 1;
    await expect(host.sampleLinearPrint('s1', 0.5, 0.5, 2)).rejects.toThrow(/process version/i);
  });

  it('rejects a missing process_version echo for every explicit sample request', async () => {
    const { Host } = await import('../../../../desktop/src/host/client');
    for (const processVersions of [[1, 2], [1]]) {
      const host = new Host({
        kind: 'tauri' as never,
        request: async () => ({ result: sample([0.5, 0.6, 0.7]), payload: new Uint8Array() }),
        state: async () => ({ phase: 'ready', hello: { ...hello, process_versions: processVersions } }),
        onState: () => () => {}, onEvent: () => () => {},
        restart: async () => {}, diagnostics: async () => ({}),
      });
      for (const version of [1, 2]) {
        await expect(host.sampleLinearPrint('s1', 0.5, 0.5, version)).rejects.toThrow(/process version/i);
      }
    }
  });

  it('disarms and drops a late PV2 sample after switching to PV1 and back', async () => {
    let resolveSample!: (value: ReturnType<typeof sample>) => void;
    fake.sampleLinearPrint.mockImplementationOnce(() => new Promise((resolve) => { resolveSample = resolve; }));
    session.startLayer2NeutralPick();
    expect(state().tool).toBe('layer2-neutral');
    const pending = session.pickLayer2NeutralAt(0.5, 0.5);
    expect(fake.sampleLinearPrint).toHaveBeenCalledWith('s1', 0.5, 0.5, 2);
    session.setProcessVersion(1);
    expect(state().sidecar.processVersion).toBe(1);
    expect(state().tool).toBe('select');
    session.setProcessVersion(2);
    expect(state().sidecar.processVersion).toBe(2);
    expect(state().tool).toBe('select');
    resolveSample(sample([0.25, 0.2, 0.15]));
    await pending;
    expect(state().sidecar.adjustments.temperature).toBe(0);
    expect(state().sidecar.adjustments.tint).toBe(0);
  });

  it('discards an in-flight sample across full-resolution redecode or a rejected out-of-bounds second click', async () => {
    let resolveSample!: (value: ReturnType<typeof sample>) => void;
    fake.sampleLinearPrint.mockImplementationOnce(() => new Promise((resolve) => { resolveSample = resolve; }));
    session.startLayer2NeutralPick();
    const pending = session.pickLayer2NeutralAt(0.5, 0.5);
    session.sessionStore.setState({ redecoding: true });
    session.sessionStore.setState({ redecoding: false, nativeSize: { width: 7028, height: 4688 } });
    resolveSample(sample([0.25, 0.2, 0.15]));
    await pending;
    expect(state().sidecar.adjustments.temperature).toBe(0);

    session.startLayer2NeutralPick();
    let resolveFirst!: (value: ReturnType<typeof sample>) => void;
    fake.sampleLinearPrint.mockImplementationOnce(() => new Promise((resolve) => { resolveFirst = resolve; }));
    const first = session.pickLayer2NeutralAt(0.4, 0.4);
    await session.pickLayer2NeutralAt(1.5, 0.5);
    resolveFirst(sample([0.25, 0.2, 0.15]));
    await first;
    expect(state().sidecar.adjustments.temperature).toBe(0);
    expect(state().sidecar.adjustments.tint).toBe(0);
  });

  it('drops a late sample after tool cancel, photo switch-back or decode change', async () => {
    let resolveSample!: (value: ReturnType<typeof sample>) => void;
    fake.sampleLinearPrint.mockImplementationOnce(() => new Promise((resolve) => { resolveSample = resolve; }));
    session.startLayer2NeutralPick();
    const cancelled = session.pickLayer2NeutralAt(0.5, 0.5);
    session.setTool('select');
    resolveSample(sample([0.25, 0.2, 0.15]));
    await cancelled;
    expect(state().sidecar.adjustments.temperature).toBe(0);

    const selection = state().selection, engineSession = state().engineSession;
    fake.sampleLinearPrint.mockImplementationOnce(() => new Promise((resolve) => { resolveSample = resolve; }));
    session.startLayer2NeutralPick();
    const switched = session.pickLayer2NeutralAt(0.4, 0.4);
    session.sessionStore.setState({ selection: '/owned/b.ARW', engineSession: 's2' });
    session.sessionStore.setState({ selection, engineSession });
    expect(state().tool).toBe('select');
    resolveSample(sample([0.25, 0.2, 0.15]));
    await switched;
    expect(state().sidecar.adjustments.temperature).toBe(0);

    fake.sampleLinearPrint.mockImplementationOnce(() => new Promise((resolve) => { resolveSample = resolve; }));
    session.startLayer2NeutralPick();
    const decoded = session.pickLayer2NeutralAt(0.3, 0.3);
    session.setDecode((decode) => ({ ...decode, whiteBalance: 'Custom', temperature: 6000 }));
    resolveSample(sample([0.25, 0.2, 0.15]));
    await decoded;
    expect(state().sidecar.adjustments.temperature).toBe(0);
    expect(state().sidecar.adjustments.tint).toBe(0);
  });

  it('keeps a refused or failed second click and discards the first late sample', async () => {
    let resolveFirst!: (value: ReturnType<typeof sample>) => void;
    let resolveSecond!: (value: ReturnType<typeof sample>) => void;
    fake.sampleLinearPrint
      .mockImplementationOnce(() => new Promise((resolve) => { resolveFirst = resolve; }))
      .mockImplementationOnce(() => new Promise((resolve) => { resolveSecond = resolve; }));
    session.startLayer2NeutralPick();
    const first = session.pickLayer2NeutralAt(0.2, 0.2);
    const second = session.pickLayer2NeutralAt(0.8, 0.8);
    resolveSecond(sample([0, 0, 0]));
    await second;
    expect(state().tool).toBe('layer2-neutral');
    expect(state().sidecar.adjustments.temperature).toBe(0);
    resolveFirst(sample([0.25, 0.2, 0.15]));
    await first;
    expect(state().sidecar.adjustments.temperature).toBe(0);
    expect(state().sidecar.adjustments.tint).toBe(0);

    let resolveLate!: (value: ReturnType<typeof sample>) => void;
    fake.sampleLinearPrint
      .mockImplementationOnce(() => new Promise((resolve) => { resolveLate = resolve; }))
      .mockRejectedValueOnce(new Error('host sample failed'));
    const stale = session.pickLayer2NeutralAt(0.2, 0.2);
    const failed = session.pickLayer2NeutralAt(0.8, 0.8);
    await failed;
    expect(state().tool).toBe('layer2-neutral');
    resolveLate(sample([0.25, 0.2, 0.15]));
    await stale;
    expect(state().sidecar.adjustments.temperature).toBe(0);
    expect(state().sidecar.adjustments.tint).toBe(0);

    fake.sampleLinearPrint.mockResolvedValueOnce(sample([0.5, 0.6, 0.7]));
    await session.pickLayer2NeutralAt(0.5, 0.5);
    expect(state().sidecar.adjustments.temperature).toBe(93);
    expect(state().sidecar.adjustments.tint).toBe(23);
    expect(state().tool).toBe('select');
  });
});
