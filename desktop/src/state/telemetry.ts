// telemetry.ts — lightweight runtime telemetry for render timing, renderer
// backend, GPU histogram usage, and errors observed under CLARROLL_TEST_BRIDGE=1.

export interface RendererTelemetry {
  backend: 'webgpu' | 'webgl2';
  displayPrecision: 'float16' | 'unorm8';
  hdrMode: 'extended' | 'standard';
  maxTexture: number;
  updatedAt: number;
}

export interface RenderTelemetryEvent {
  tier: 'live' | 'preview' | 'full';
  width: number;
  height: number;
  format: 'rgba8' | 'rgba16';
  ms: number;
  reprinted: boolean;
  requestMs: number;
  at: number;
}

export interface RuntimeErrorEvent {
  kind: 'console' | 'pageerror' | 'unhandledrejection';
  message: string;
  at: number;
}

export interface TelemetrySnapshot {
  renderer: RendererTelemetry | null;
  lastHistogramGpuAccelerated: boolean | null;
  gpuHistogramCount: number;
  cpuHistogramCount: number;
  canvasDrawCount: number;
  renderCount: number;
  recentRenders: RenderTelemetryEvent[];
  errorCount: number;
  recentErrors: RuntimeErrorEvent[];
}

const MAX_RECENT_RENDERS = 30;
const MAX_RECENT_ERRORS = 50;
const ERROR_LOG_WINDOW_MS = 60_000;
const ERROR_LOG_MAX_PER_WINDOW = 20;

let renderer: RendererTelemetry | null = null;
let lastHistogramGpuAccelerated: boolean | null = null;
let gpuHistogramCount = 0;
let cpuHistogramCount = 0;
let canvasDrawCount = 0;
let renderCount = 0;
let recentRenders: RenderTelemetryEvent[] = [];
let errorCount = 0;
let recentErrors: RuntimeErrorEvent[] = [];
let globalErrorCaptureInstalled = false;

/**
 * Capture uncaught window errors and unhandled promise rejections into the
 * bounded in-memory ring buffer and forward rate-limited entries to disk logs.
 */
export function installGlobalErrorCapture(onLog?: (message: string) => void): void {
  if (globalErrorCaptureInstalled || typeof window === 'undefined') return;
  globalErrorCaptureInstalled = true;
  let windowStart = 0;
  let sentInWindow = 0;
  let suppressed = 0;

  const forward = (kind: RuntimeErrorEvent['kind'], message: string) => {
    recordRuntimeError(kind, message);
    if (!onLog) return;
    const now = Date.now();
    if (now - windowStart >= ERROR_LOG_WINDOW_MS) {
      if (suppressed > 0) {
        onLog(`ui: suppressed ${suppressed} repeated runtime error(s) in the previous minute`);
        suppressed = 0;
      }
      windowStart = now;
      sentInWindow = 0;
    }
    if (sentInWindow < ERROR_LOG_MAX_PER_WINDOW) {
      sentInWindow += 1;
      onLog(`ui ${kind}: ${message}`);
    } else {
      suppressed += 1;
    }
  };

  window.addEventListener('error', (event) => {
    const loc = event.filename ? ` (${event.filename}:${event.lineno}:${event.colno})` : '';
    forward('pageerror', `${event.message || String(event.error ?? 'Unknown error')}${loc}`);
  });
  window.addEventListener('unhandledrejection', (event) => {
    const reason = event.reason instanceof Error
      ? `${event.reason.name}: ${event.reason.message}`
      : String(event.reason);
    forward('unhandledrejection', reason);
  });
}

export function recordRenderer(info: Omit<RendererTelemetry, 'updatedAt'>): void {
  renderer = { ...info, updatedAt: Date.now() };
}

export function recordHistogramSource(gpuAccelerated: boolean): void {
  lastHistogramGpuAccelerated = gpuAccelerated;
  if (gpuAccelerated) gpuHistogramCount += 1;
  else cpuHistogramCount += 1;
}

export function recordCanvasDraw(): void {
  canvasDrawCount += 1;
}

export function recordRender(event: RenderTelemetryEvent): void {
  renderCount += 1;
  recentRenders.push(event);
  if (recentRenders.length > MAX_RECENT_RENDERS) {
    recentRenders = recentRenders.slice(recentRenders.length - MAX_RECENT_RENDERS);
  }
}

export function recordRuntimeError(kind: RuntimeErrorEvent['kind'], message: string): void {
  errorCount += 1;
  recentErrors.push({ kind, message: String(message), at: Date.now() });
  if (recentErrors.length > MAX_RECENT_ERRORS) {
    recentErrors = recentErrors.slice(recentErrors.length - MAX_RECENT_ERRORS);
  }
}

export function clearRuntimeErrors(): void {
  errorCount = 0;
  recentErrors = [];
}

export function getTelemetrySnapshot(): TelemetrySnapshot {
  return {
    renderer: renderer ? { ...renderer } : null,
    lastHistogramGpuAccelerated,
    gpuHistogramCount,
    cpuHistogramCount,
    canvasDrawCount,
    renderCount,
    recentRenders: recentRenders.slice(),
    errorCount,
    recentErrors: recentErrors.slice(),
  };
}

export function resetTelemetryForTest(): void {
  renderer = null;
  lastHistogramGpuAccelerated = null;
  gpuHistogramCount = 0;
  cpuHistogramCount = 0;
  canvasDrawCount = 0;
  renderCount = 0;
  recentRenders = [];
  errorCount = 0;
  recentErrors = [];
}
