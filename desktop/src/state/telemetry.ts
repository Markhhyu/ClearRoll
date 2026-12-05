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

let renderer: RendererTelemetry | null = null;
let lastHistogramGpuAccelerated: boolean | null = null;
let gpuHistogramCount = 0;
let cpuHistogramCount = 0;
let canvasDrawCount = 0;
let renderCount = 0;
let recentRenders: RenderTelemetryEvent[] = [];
let errorCount = 0;
let recentErrors: RuntimeErrorEvent[] = [];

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
