// RAW-02 D-F05 reproduction: PV2 Layer 2 neutral eyedropper gaps, recorded only.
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
  HostCallError: class extends Error {},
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

describe('D-F05 PV2 Layer 2 neutral eyedropper gaps (reproduced, not fixed)', () => {
  it('reproduces sampleLinearPrint omitting process_version on the wire', async () => {
    const { Host } = await import('../../../../desktop/src/host/client');
    const calls: { method: string; params: Record<string, unknown> }[] = [];
    const host = new Host({
      kind: 'tauri' as never,
      request: async (method: string, params: Record<string, unknown>) => {
        calls.push({ method, params });
        return { result: { rgb: [0.2, 0.2, 0.2], width: 100, height: 100, radius: 2 }, payload: new Uint8Array() };
      },
      state: async () => ({ phase: 'ready', hello }),
      onState: () => () => {}, onEvent: () => () => {},
      restart: async () => {}, diagnostics: async () => ({}),
    });
    await host.sampleLinearPrint('s1', 0.5, 0.5);
    expect(calls[0]?.method).toBe('sample_linear_print');
    expect(calls[0]?.params).not.toHaveProperty('process_version');
  });

  it('reproduces a late Layer 2 neutral pick landing after PV2 to PV1 switch', async () => {
    let resolveSample!: (value: { rgb: [number, number, number]; width: number; height: number; radius: number }) => void;
    fake.sampleLinearPrint.mockImplementationOnce(() => new Promise((resolve) => { resolveSample = resolve; }));
    session.startLayer2NeutralPick();
    expect(state().tool).toBe('layer2-neutral');
    const pending = session.pickLayer2NeutralAt(0.5, 0.5);
    session.setProcessVersion(1);
    expect(state().sidecar.processVersion).toBe(1);
    // Gap 1: the tool remains active on PV1 after switching down.
    expect(state().tool).toBe('layer2-neutral');
    resolveSample({ rgb: [0.25, 0.2, 0.15], width: 100, height: 100, radius: 2 });
    await pending;
    // Gap 2: the late PV2 sample still writes the PV1 Layer 2 sliders.
    expect(state().sidecar.adjustments.temperature).not.toBe(0);
  });

  it('reproduces concurrent Layer 2 neutral picks lacking a generation guard', async () => {
    let resolveFirst!: (value: { rgb: [number, number, number]; width: number; height: number; radius: number }) => void;
    let resolveSecond!: (value: { rgb: [number, number, number]; width: number; height: number; radius: number }) => void;
    fake.sampleLinearPrint
      .mockImplementationOnce(() => new Promise((resolve) => { resolveFirst = resolve; }))
      .mockImplementationOnce(() => new Promise((resolve) => { resolveSecond = resolve; }));
    session.startLayer2NeutralPick();
    const first = session.pickLayer2NeutralAt(0.2, 0.2);
    const second = session.pickLayer2NeutralAt(0.8, 0.8);
    resolveSecond({ rgb: [0, 0, 0], width: 100, height: 100, radius: 2 });
    await second;
    expect(state().tool).toBe('layer2-neutral');
    expect(state().sidecar.adjustments.temperature).toBe(0);
    resolveFirst({ rgb: [0.25, 0.2, 0.15], width: 100, height: 100, radius: 2 });
    await first;
    // Gap 3: the earlier click arrives late and overwrites the refused second click.
    expect(state().sidecar.adjustments.temperature).not.toBe(0);
  });
});
