import { describe, expect, it, vi } from 'vitest';
import type { HelloResult, HostState } from '@shared/protocol';
import { createLocalAdjustment } from '@shared/localAdjust';
import { GEOMETRY_DEFAULT } from '@shared/geometry';
import { ADJUSTMENTS_DEFAULT } from '@shared/adjustments';
import { Host } from './client';
import type { Transport } from './transport';

const hello = {
  protocol: 1,
  host_version: '0.1.0',
  build_info: 'test',
  resources_dir: '',
  backend: { api: 'vulkan', device_name: 'test' },
  capabilities: null,
  view_formats: ['rgba8', 'rgba16'],
  view_options: ['no_film'],
  prefetch: true,
} as HelloResult;

function mockTransport() {
  let stateCb: ((s: HostState) => void) | null = null;
  const stateSpy = vi.fn(async (): Promise<HostState> => ({ phase: 'ready', hello }));
  const requestSpy = vi.fn(async (_method: string, params: Record<string, unknown>) => ({
    result: {
      image: { width: 2, height: 2, format: 'rgba8', color_space: 'sRGB', row_bytes: 8 },
      tier: 'live',
      print_cached: true,
      generation: params.generation ?? 1,
    },
    payload: new Uint8Array(2 * 2 * 4),
  }));
  const restartSpy = vi.fn(async () => {});
  const transport: Transport = {
    kind: 'tauri',
    request: requestSpy,
    state: stateSpy,
    onState: (cb) => { stateCb = cb; return () => { stateCb = null; }; },
    onEvent: () => () => {},
    restart: restartSpy,
    diagnostics: async () => ({}),
  };
  return { transport, stateSpy, requestSpy, emitState: (s: HostState) => stateCb?.(s) };
}

it('keeps per-request provenance through mask and view calls, including an older host', async () => {
  const { transport, requestSpy } = mockTransport();
  const outcome = {
    source: 'ai', cache: 'prediction', inferred: false, model: 'isnet', provider: 'CPU',
    requested_ep: 'cpu', requested_device: 0, device: null, reason: 'none', cpu_fallback: false,
  };
  const pixels = new Uint8Array([0, 255]);
  const host = new Host(transport);
  const options = {
    width: 2, height: 1, layer: createLocalAdjustment('subject'), geometry: GEOMETRY_DEFAULT,
    source_geometry: GEOMETRY_DEFAULT, process_version: 2, no_film: true,
  };
  const base = await requestSpy('fixture', {});
  requestSpy.mockResolvedValueOnce({ result: { ...base.result, ...{ width: 2, height: 1, subject_ai: outcome } }, payload: pixels });
  expect(await host.maskPreview('s1', options)).toEqual({ pixels, subjectOutcome: outcome });
  requestSpy.mockResolvedValueOnce({ result: { ...base.result, ...{ width: 2, height: 1 } }, payload: pixels });
  expect((await host.maskPreview('s1', options)).subjectOutcome).toBeUndefined();
  requestSpy.mockResolvedValueOnce({ ...base, result: { ...base.result, ...{ subject_ai: outcome } } });
  const reply = await host.renderView('s1', 'live', {
    display: 'srgb', generation: 1, adjustments: ADJUSTMENTS_DEFAULT, geometry: GEOMETRY_DEFAULT, format: 'rgba8',
  });
  expect(reply.subjectOutcome).toEqual(outcome);
});

it('keeps print and linear view mask provenance in separate replies', async () => {
  const { transport, requestSpy } = mockTransport();
  const base = await requestSpy('fixture', {});
  const print = { source: 'colour', inferred: false, reason: 'model_missing' };
  const local = { source: 'ai', inferred: false, cache: 'mask' };
  const response = (extra: object, length: number) => ({
    result: { ...base.result, ...extra }, payload: new Uint8Array(length),
  });
  requestSpy.mockResolvedValueOnce(response({
    image: { width: 1, height: 1, row_bytes: 12, format: 'rgb32f', linear: true, color_space: 'ProPhoto RGB' },
    process_version: 2, subject_ai: print,
  }, 12));
  requestSpy.mockResolvedValueOnce(response({
    width: 1, height: 1, geometry: [], cmax_bytes: 4, layer_count: 1, layer_bytes: 512, mask_bytes: 4,
    transform: { target_cctf_mode: 0, gamut_compress: { algorithm: 'cam16ucs', cmax_rows: 1, cmax_cols: 1 } },
    subject_ai: local,
  }, 520));
  const input = await new Host(transport).prepareLinearPreview('s1', {
    generation: 1, adjustments: ADJUSTMENTS_DEFAULT, geometry: GEOMETRY_DEFAULT, display: 'srgb',
  }, () => true);
  expect(input.printSubject).toEqual(print);
  expect(input.localSubject).toEqual(local);
});

describe('Host cached ready state & prefetch', () => {
  it('keeps local mask and grade timings alongside the traced GPU stages', async () => {
    const { transport, requestSpy } = mockTransport();
    requestSpy.mockImplementationOnce(async () => ({
      result: {
        image: { width: 2, height: 2, format: 'rgba8', color_space: 'sRGB', row_bytes: 8 },
        generation: 1, tier: 'live', print_cached: true, trace_id: 'first-edit',
        trace_stages_ms: { view: 17 }, timings_ms: { total: 8123, local_mask: 8030, local_grade: 6 },
      },
      payload: new Uint8Array(16),
    }));
    const image = await new Host(transport).renderView('s1', 'live', {
      adjustments: ADJUSTMENTS_DEFAULT, geometry: GEOMETRY_DEFAULT,
      display: 'srgb', generation: 1, trace_id: 'first-edit', format: 'rgba8',
    });
    expect(image.trace?.stages).toEqual({ view: 17, local_mask: 8030, local_grade: 6 });
  });

  it('reuses cached ready state across renderView calls and invalidates on state change or restart', async () => {
    const { transport, stateSpy, requestSpy, emitState } = mockTransport();
    const client = new Host(transport);
    client.onState(() => {});

    const opts = {
      adjustments: ADJUSTMENTS_DEFAULT,
      geometry: GEOMETRY_DEFAULT,
      display: 'srgb' as const,
      generation: 1,
    };

    await client.renderView('s1', 'live', { ...opts, format: 'rgba8' });
    await client.renderView('s1', 'live', { ...opts, generation: 2, format: 'rgba8' });
    expect(stateSpy).toHaveBeenCalledTimes(1);

    emitState({ phase: 'restarting', reason: 'test', attempt: 1 });
    await client.renderView('s1', 'live', { ...opts, generation: 3, format: 'rgba8' });
    expect(stateSpy).toHaveBeenCalledTimes(2);

    await client.restart();
    await client.renderView('s1', 'live', { ...opts, generation: 4, format: 'rgba8' });
    expect(stateSpy).toHaveBeenCalledTimes(3);
    expect(requestSpy).toHaveBeenCalledTimes(4);
  });

  it('forwards prefetch items to transport', async () => {
    const { transport, requestSpy } = mockTransport();
    const client = new Host(transport);
    await client.prefetch([{ path: '/a.ARW', decode: { raw_mode: 'headroom' } }]);
    expect(requestSpy).toHaveBeenCalledWith(
      'prefetch',
      { items: [{ path: '/a.ARW', decode: { raw_mode: 'headroom' } }] },
      { timeoutMs: 5000 },
    );
  });
});

it('sends explicit process_version for picker and source requests and rejects mismatched replies', async () => {
  const { transport } = mockTransport();
  const requestSpy = vi.fn(async (method: string, params: Record<string, unknown>): Promise<{ result: Record<string, unknown>; payload: Uint8Array }> => {
    if (method === 'pick_neutral')
      return { result: { temperature_k: 6000, tint: 2, process_version: 2 }, payload: new Uint8Array() };
    if (method === 'sample_linear_print')
      return { result: { rgb: [0.5, 0.6, 0.7], width: 2, height: 2, radius: 2, process_version: 2 }, payload: new Uint8Array() };
    return {
      result: { image: { width: 1, height: 1, row_bytes: 4, format: 'rgba8', color_space: 'sRGB' },
        generation: params.generation, process_version: 2 },
      payload: new Uint8Array(4),
    };
  });
  const host = new Host({ ...transport, request: requestSpy });
  expect(await host.pickNeutral('s1', 0.5, 0.5, 2, 'left')).toEqual({ temperature_k: 6000, tint: 2 });
  expect(await host.sampleLinearPrint('s1', 0.5, 0.5, 2)).toEqual({ rgb: [0.5, 0.6, 0.7], width: 2, height: 2, radius: 2 });
  expect((await host.renderSource('s1', { long_edge: 2560, display: 'srgb', generation: 9, process_version: 2 })).width).toBe(1);
  expect(requestSpy).toHaveBeenCalledWith('pick_neutral',
    { session: 's1', x: 0.5, y: 0.5, process_version: 2, side: 'left' }, { timeoutMs: 30000 });
  expect(requestSpy).toHaveBeenCalledWith('sample_linear_print',
    { session: 's1', x: 0.5, y: 0.5, process_version: 2 }, { timeoutMs: 30000 });
  expect(requestSpy).toHaveBeenCalledWith('render_source',
    { session: 's1', long_edge: 2560, display: 'srgb', generation: 9, process_version: 2 }, { timeoutMs: 180000 });

  requestSpy.mockResolvedValueOnce({ result: { temperature_k: 6000, tint: 2, process_version: 1 }, payload: new Uint8Array() });
  await expect(host.pickNeutral('s1', 0.5, 0.5, 2)).rejects.toThrow(/process version/i);
  requestSpy.mockResolvedValueOnce({ result: { rgb: [0.5, 0.6, 0.7], width: 2, height: 2, radius: 2, process_version: 1 }, payload: new Uint8Array() });
  await expect(host.sampleLinearPrint('s1', 0.5, 0.5, 2)).rejects.toThrow(/process version/i);
  requestSpy.mockResolvedValueOnce({
    result: { image: { width: 1, height: 1, row_bytes: 4, format: 'rgba8', color_space: 'sRGB' }, generation: 10, process_version: 1 },
    payload: new Uint8Array(4),
  });
  await expect(host.renderSource('s1', { long_edge: 2560, display: 'srgb', generation: 10, process_version: 2 }))
    .rejects.toThrow(/process version/i);
});

it('rejects a missing process_version echo except for PV1 on a legacy host', async () => {
  const missingEcho = (processVersions?: number[]) => {
    const requestSpy = vi.fn(async (method: string, params: Record<string, unknown>): Promise<{ result: Record<string, unknown>; payload: Uint8Array }> => {
      if (method === 'pick_neutral') return { result: { temperature_k: 6000, tint: 2 }, payload: new Uint8Array() };
      if (method === 'sample_linear_print')
        return { result: { rgb: [0.5, 0.6, 0.7], width: 2, height: 2, radius: 2 }, payload: new Uint8Array() };
      return {
        result: { image: { width: 1, height: 1, row_bytes: 4, format: 'rgba8', color_space: 'sRGB' },
          generation: params.generation },
        payload: new Uint8Array(4),
      };
    });
    const stateHello = processVersions === undefined ? hello : { ...hello, process_versions: processVersions };
    const transport: Transport = {
      kind: 'tauri',
      request: requestSpy,
      state: async () => ({ phase: 'ready', hello: stateHello }),
      onState: () => () => {},
      onEvent: () => () => {},
      restart: async () => {},
      diagnostics: async () => ({}),
    };
    return new Host(transport);
  };
  const multi = missingEcho([1, 2]);
  for (const version of [1, 2]) {
    await expect(multi.pickNeutral('s1', 0.5, 0.5, version)).rejects.toThrow(/process version/i);
    await expect(multi.sampleLinearPrint('s1', 0.5, 0.5, version)).rejects.toThrow(/process version/i);
    await expect(multi.renderSource('s1', { long_edge: 2560, display: 'srgb', generation: 1, process_version: version }))
      .rejects.toThrow(/process version/i);
  }
  const legacy = missingEcho([1]);
  expect(await legacy.pickNeutral('s1', 0.5, 0.5, 1)).toEqual({ temperature_k: 6000, tint: 2 });
  expect(await legacy.sampleLinearPrint('s1', 0.5, 0.5, 1)).toEqual({ rgb: [0.5, 0.6, 0.7], width: 2, height: 2, radius: 2 });
  expect((await legacy.renderSource('s1', { long_edge: 2560, display: 'srgb', generation: 1, process_version: 1 })).width).toBe(1);
  await expect(legacy.pickNeutral('s1', 0.5, 0.5, 2)).rejects.toThrow(/process version/i);
  const undeclared = missingEcho();
  expect((await undeclared.renderSource('s1', { long_edge: 2560, display: 'srgb', generation: 1, process_version: 1 })).width).toBe(1);
});
