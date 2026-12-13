import { expect, it } from 'vitest';
import { diagnosticReport } from './diagnosticReport';
import type { TelemetrySnapshot } from '../state/telemetry';

it('omits local paths, arguments, frame metadata and logs unless explicitly included', () => {
  const d = { state: { phase: 'ready', detail: 'D:/secret/photo.ARW' }, launch: { program: 'D:/secret/host.exe', args: ['D:/secret'], origin: 'bundled sidecar' }, stderr_tail: ['photo.ARW failed'] };
  const h = { host_version: '1', backend: { api: 'Vulkan', device_name: 'GPU' }, unrelated: 'secret' };
  expect(JSON.stringify(diagnosticReport({ version: '1.3.1' }, h, d, false))).not.toMatch(/secret|photo|stderr|program|unrelated/);
  expect(JSON.stringify(diagnosticReport(null, h, d, true))).toContain('D:/secret/photo.ARW');
});

it('keeps free-form pack activation errors out of private reports', () => {
  const packs = { packs: [{ id: 'film', blocked: true, activationError: 'missing D:/private folder/manifest.json' }] };
  const report = (paths: boolean) => diagnosticReport(null, null, null, paths, null, { packs });
  expect(JSON.stringify(report(false))).not.toContain('private folder');
  expect(report(false).packs?.items[0]?.blocked).toBe(true);
  expect(report(true).packs?.items[0]?.activationError).toBe('missing D:/private folder/manifest.json');
});

it('includes sanitized render pool, packs, and frontend telemetry in privacy-safe bundles', () => {
  const telemetry: TelemetrySnapshot = {
    linearPreview: null, linearDrawCount: 0, recentLinearDraws: [],
    renderer: { backend: 'webgpu', displayPrecision: 'float16', hdrMode: 'extended', maxTexture: 16384, updatedAt: 1 },
    lastHistogramGpuAccelerated: true,
    gpuHistogramCount: 4,
    cpuHistogramCount: 0,
    canvasDrawCount: 10,
    renderCount: 2,
    staleDrops: 0,
    decodeMs: [],
    recentRenders: [],
    errorCount: 1,
    recentErrors: [{ kind: 'pageerror', message: 'failed on D:/secret/photo.ARW', at: 123 }],
  };
  const report = diagnosticReport(
    { version: '3.5.0', os: 'windows' },
    { host_version: '0.1.0', backend: { api: 'vulkan', device_name: 'RTX' } },
    { state: { phase: 'ready' }, launch: { origin: 'bundled sidecar', mock: false } },
    false,
    null,
    {
      pool: {
        workers: 2,
        max: 4,
        processes: 1,
        states: [{ index: 0, busy: false, state: { phase: 'ready' }, diagnostics: { stderr_tail: ['D:/secret/photo.ARW'] } }],
      },
      packs: {
        root: 'D:/AppData/secret/Packs',
        packs: [{ id: 'clearroll.inpaint.smart', version: '1.0.0', kind: 'model', active: '1.0.0', path: 'D:/AppData/secret/pack' }],
      },
      telemetry,
    },
  );
  const serialized = JSON.stringify(report);
  expect(serialized).not.toMatch(/secret|photo\.ARW|stderr_tail/);
  expect(report.render_pool).toMatchObject({ workers: 2, processes: 1, states: [{ index: 0, busy: false, phase: 'ready' }] });
  expect(report.packs).toMatchObject({ count: 1, items: [{ id: 'clearroll.inpaint.smart', version: '1.0.0', kind: 'model' }] });
  expect(report.frontend_telemetry?.renderer?.backend).toBe('webgpu');
  expect(report.frontend_telemetry?.recentErrors).toEqual([{ kind: 'pageerror', at: 123 }]);
});
