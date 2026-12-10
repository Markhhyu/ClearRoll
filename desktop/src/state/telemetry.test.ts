import { beforeEach, describe, expect, it } from 'vitest';
import {
  clearRuntimeErrors,
  getTelemetrySnapshot,
  recordCanvasDraw,
  recordHistogramSource,
  recordRender,
  recordRenderer,
  recordRuntimeError,
  resetTelemetryForTest,
} from './telemetry';

describe('telemetry store', () => {
  beforeEach(() => {
    resetTelemetryForTest();
  });

  it('tracks renderer backend, histogram acceleration, draw count, renders, and capped errors', () => {
    recordRenderer({ backend: 'webgpu', displayPrecision: 'float16', hdrMode: 'standard', maxTexture: 16384 });
    recordHistogramSource(true);
    recordHistogramSource(false);
    recordCanvasDraw();
    recordCanvasDraw();

    for (let i = 0; i < 35; i++) {
      recordRender({
        tier: i % 2 === 0 ? 'live' : 'full',
        width: 1200,
        height: 800,
        format: i % 2 === 0 ? 'rgba8' : 'rgba16',
        ms: 10 + i,
        reprinted: i === 0,
        requestMs: 14 + i,
        at: 1000 + i,
        traceId: `view-${i}`,
        status: 'ready',
        schedule_ms: 2,
      }, {}, 0);
    }

    for (let i = 0; i < 55; i++) {
      recordRuntimeError('console', `err-${i}`);
    }

    const snap = getTelemetrySnapshot();
    expect(snap.renderer?.backend).toBe('webgpu');
    expect(snap.renderer?.displayPrecision).toBe('float16');
    expect(snap.gpuHistogramCount).toBe(1);
    expect(snap.cpuHistogramCount).toBe(1);
    expect(snap.lastHistogramGpuAccelerated).toBe(false);
    expect(snap.canvasDrawCount).toBe(2);
    expect(snap.renderCount).toBe(35);
    expect(snap.recentRenders).toHaveLength(30);
    expect(snap.recentRenders[0]?.ms).toBe(15);
    expect(snap.errorCount).toBe(55);
    expect(snap.recentErrors).toHaveLength(50);
    expect(snap.recentErrors[0]?.message).toBe('err-5');

    clearRuntimeErrors();
    const afterClear = getTelemetrySnapshot();
    expect(afterClear.errorCount).toBe(0);
    expect(afterClear.recentErrors).toEqual([]);
  });
});
