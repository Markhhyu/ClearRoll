// testBridge.ts — opt-in automation & telemetry bridge (`CLEARROLL_TEST_BRIDGE=1`
// on desktop, `?testBridge=1` in the browser harness).
//
// Normal production launches never mount `window.__CLEARROLL_TEST__`. When
// enabled, this exposes serializable app/render state, non-modal file open and
// export helpers, and pixel sanity stats so automated verification can drive
// the packaged ClearRoll binary end-to-end without touching real user data.

import type { Adjustments } from '@shared/adjustments';
import { host } from '../host/client';
import { platform } from '../platform';
import { captureExportFrames, exportFrame, type ExportOutcome } from '../export/exporter';
import { DEFAULT_RECIPES, type ExportFormat, type ExportRecipe } from '../export/recipes';
import { instantCaptionSettings } from '../export/captionSettings';
import { frameImages } from '../state/frames';
import { libraryStore } from '../state/library';
import {
  beginGesture,
  openFolder,
  openPaths,
  redo,
  selectFilmStock,
  selectPrintStock,
  sessionStore,
  setAdjustments,
  setDecode,
  toggleNoFilm,
  undo,
  zoomToFit,
} from '../state/session';
import { settingsStore } from '../state/settings';
import {
  clearRuntimeErrors,
  getTelemetrySnapshot,
  recordRuntimeError,
  type TelemetrySnapshot,
} from '../state/telemetry';
import { currentModule, showModule } from '../windows/ModuleBar';

export interface FramePixelStats {
  width: number;
  height: number;
  format: 'rgba8' | 'rgba16';
  colorSpace: string;
  tier: string;
  sampleCount: number;
  nonZeroPixels: number;
  meanLuma: number;
  minLuma: number;
  maxLuma: number;
  stdDevLuma: number;
  checksum: number;
}

export interface ClearRollTestStateSnapshot {
  module: 'library' | 'develop' | 'export';
  hostState: unknown;
  hello: {
    hostVersion?: string;
    device?: string;
    api?: string;
    vramMb?: number;
    methods?: string[];
  } | null;
  selection: string | null;
  frameCount: number;
  frameKind: string | null;
  nativeSize: { width: number; height: number } | null;
  engineSession: string | null;
  imageVersion: number;
  badge: string | null;
  developing: boolean;
  redecoding: boolean;
  batchExporting: boolean;
  savingEdits: boolean;
  print: {
    width: number;
    height: number;
    format: 'rgba8' | 'rgba16';
    tier: string;
    colorSpace: string;
    ms: number;
    reprinted: boolean;
    bytes: number;
  } | null;
  params: {
    filmStock: string;
    printStock: string;
    scanFilm: boolean;
    noFilm: boolean;
    exposureCompensationEV: number;
    lensCorrection: boolean;
  };
  adjustments: {
    enabled: boolean;
    exposure: number;
    temperature: number;
    tint: number;
    contrast: number;
    saturation: number;
  };
  decode: {
    whiteBalance: string;
    temperature: number;
    tint: number;
    lensCorrection: boolean;
  };
  catalogSummary: {
    totalStocks: number;
    filmStocks: string[];
    printStocks: string[];
  };
  library: {
    open: boolean;
    entryCount: number;
    selectionCount: number;
  };
  status: string;
  lastError: string | null;
}

export interface ClearRollTestBridge {
  readonly version: number;
  readonly config: {
    enabled: true;
    dataDir: string | null;
    platform: 'tauri' | 'browser';
  };
  getState(): ClearRollTestStateSnapshot;
  getTelemetry(): Promise<{
    telemetry: TelemetrySnapshot;
    hostDiagnostics: unknown;
    memoryReport: Record<string, unknown> | null;
  }>;
  waitForHostReady(timeoutMs?: number): Promise<ClearRollTestStateSnapshot>;
  waitForRender(minImageVersion?: number, timeoutMs?: number): Promise<ClearRollTestStateSnapshot>;
  openPaths(paths: string[]): Promise<void>;
  openFolder(dir: string): Promise<void>;
  showModule(module: 'library' | 'develop' | 'export'): void;
  selectFilmStock(stock: string, keepPaper?: boolean): void;
  selectPrintStock(stock: string): void;
  toggleNoFilm(): void;
  beginGesture(): void;
  setExposure(ev: number): void;
  setAdjustments(patch: Partial<Adjustments>): void;
  setLensCorrection(enabled: boolean): void;
  undo(): void;
  redo(): void;
  zoomToFit(): void;
  exportCurrent(opts: {
    dir: string;
    format?: Exclude<ExportFormat, 'di'>;
    quality?: number;
    longEdge?: number;
  }): Promise<ExportOutcome>;
  sampleFrameStats(): FramePixelStats | null;
  clearErrors(): void;
}

export function computeFramePixelStats(
  print: NonNullable<typeof frameImages.print>,
): FramePixelStats {
  const { width, height, data, format = 'rgba8', colorSpace, tier } = print;
  const totalPixels = Math.max(0, width * height);
  const step = Math.max(1, Math.floor(totalPixels / 4096));
  const is16 = format === 'rgba16';
  const view = is16
    ? new Uint16Array(data.buffer, data.byteOffset, Math.floor(data.byteLength / 2))
    : null;
  const scale = is16 ? 1 / 65535 : 1 / 255;

  let sampleCount = 0;
  let nonZeroPixels = 0;
  let sum = 0;
  let sumSq = 0;
  let minLuma = Number.POSITIVE_INFINITY;
  let maxLuma = Number.NEGATIVE_INFINITY;
  let checksum = 2166136261;

  for (let p = 0; p < totalPixels; p += step) {
    const base = p * 4;
    let r: number;
    let g: number;
    let b: number;
    if (view) {
      if (base + 2 >= view.length) break;
      r = view[base]! * scale;
      g = view[base + 1]! * scale;
      b = view[base + 2]! * scale;
    } else {
      if (base + 2 >= data.length) break;
      r = data[base]! * scale;
      g = data[base + 1]! * scale;
      b = data[base + 2]! * scale;
    }
    const luma = 0.2126 * r + 0.7152 * g + 0.0722 * b;
    sampleCount += 1;
    if (r > 0 || g > 0 || b > 0) nonZeroPixels += 1;
    sum += luma;
    sumSq += luma * luma;
    if (luma < minLuma) minLuma = luma;
    if (luma > maxLuma) maxLuma = luma;
    checksum = Math.imul(checksum ^ Math.round(r * 255), 16777619) >>> 0;
    checksum = Math.imul(checksum ^ Math.round(g * 255), 16777619) >>> 0;
    checksum = Math.imul(checksum ^ Math.round(b * 255), 16777619) >>> 0;
  }

  const meanLuma = sampleCount > 0 ? sum / sampleCount : 0;
  const variance = sampleCount > 0 ? Math.max(0, sumSq / sampleCount - meanLuma * meanLuma) : 0;
  return {
    width,
    height,
    format,
    colorSpace,
    tier,
    sampleCount,
    nonZeroPixels,
    meanLuma,
    minLuma: sampleCount > 0 ? minLuma : 0,
    maxLuma: sampleCount > 0 ? maxLuma : 0,
    stdDevLuma: Math.sqrt(variance),
    checksum,
  };
}

function buildStateSnapshot(): ClearRollTestStateSnapshot {
  const s = sessionStore.getState();
  const lib = libraryStore.getState();
  const print = frameImages.print;
  return {
    module: currentModule(),
    hostState: s.hostState,
    hello: s.hello
      ? {
          hostVersion: s.hello.host_version,
          device: s.hello.backend?.device_name,
          api: s.hello.backend?.api,
          vramMb: s.hello.backend?.vram_mb,
          methods: s.hello.methods ? [...s.hello.methods] : undefined,
        }
      : null,
    selection: s.selection,
    frameCount: s.frames.length,
    frameKind: s.frameKind,
    nativeSize: s.nativeSize,
    engineSession: s.engineSession,
    imageVersion: s.imageVersion,
    badge: s.badge,
    developing: s.developing,
    redecoding: s.redecoding,
    batchExporting: s.batchExporting,
    savingEdits: s.savingEdits,
    print: print
      ? {
          width: print.width,
          height: print.height,
          format: print.format ?? 'rgba8',
          tier: print.tier,
          colorSpace: print.colorSpace,
          ms: print.ms,
          reprinted: print.reprinted,
          bytes: print.data.byteLength,
        }
      : null,
    params: {
      filmStock: s.sidecar.params.filmStock,
      printStock: s.sidecar.params.printStock,
      scanFilm: s.sidecar.params.scanFilm,
      noFilm: s.sidecar.noFilm,
      exposureCompensationEV: s.sidecar.params.exposureCompensationEV,
      lensCorrection: s.sidecar.decode.lensCorrection,
    },
    adjustments: {
      enabled: s.sidecar.adjustments.enabled,
      exposure: s.sidecar.adjustments.exposure,
      temperature: s.sidecar.adjustments.temperature,
      tint: s.sidecar.adjustments.tint,
      contrast: s.sidecar.adjustments.contrast,
      saturation: s.sidecar.adjustments.saturation,
    },
    decode: {
      whiteBalance: s.sidecar.decode.whiteBalance,
      temperature: s.sidecar.decode.temperature,
      tint: s.sidecar.decode.tint,
      lensCorrection: s.sidecar.decode.lensCorrection,
    },
    catalogSummary: {
      totalStocks: s.catalog.stocks.length,
      filmStocks: s.catalog.films.slice(0, 12).map((f) => f.id),
      printStocks: s.catalog.papers.slice(0, 12).map((p) => p.id),
    },
    library: {
      open: lib.open,
      entryCount: lib.catalog.entries.length,
      selectionCount: lib.selection.length,
    },
    status: s.status,
    lastError: s.lastError,
  };
}

function waitUntil(
  predicate: () => boolean,
  timeoutMs: number,
  timeoutLabel: string,
): Promise<void> {
  if (predicate()) return Promise.resolve();
  return new Promise((resolve, reject) => {
    const started = Date.now();
    const timer = window.setInterval(() => {
      if (predicate()) {
        window.clearInterval(timer);
        resolve();
        return;
      }
      if (Date.now() - started >= timeoutMs) {
        window.clearInterval(timer);
        reject(new Error(`Timed out after ${timeoutMs} ms waiting for ${timeoutLabel}`));
      }
    }, 25);
  });
}

let errorHooksInstalled = false;
function installErrorCapture(): void {
  if (errorHooksInstalled || typeof window === 'undefined') return;
  errorHooksInstalled = true;
  window.addEventListener('error', (event) => {
    recordRuntimeError('pageerror', event.message || String(event.error ?? 'Unknown error'));
  });
  window.addEventListener('unhandledrejection', (event) => {
    recordRuntimeError('unhandledrejection', event.reason instanceof Error ? event.reason.message : String(event.reason));
  });
  const origError = console.error.bind(console);
  console.error = (...args: unknown[]) => {
    try {
      const msg = args
        .map((a) => (a instanceof Error ? a.message : typeof a === 'string' ? a : JSON.stringify(a)))
        .join(' ');
      recordRuntimeError('console', msg);
    } catch {
      recordRuntimeError('console', String(args[0] ?? 'console.error'));
    }
    origError(...args);
  };
}

let initialized = false;
export async function initTestBridge(): Promise<ClearRollTestBridge | null> {
  if (initialized) {
    return ((window as unknown as Record<string, unknown>).__CLEARROLL_TEST__ as ClearRollTestBridge | undefined) ?? null;
  }
  initialized = true;
  let cfg;
  try {
    cfg = await platform().testBridgeConfig();
  } catch {
    return null;
  }
  if (!cfg.enabled) return null;

  installErrorCapture();
  const bridge: ClearRollTestBridge = {
    version: 1,
    config: {
      enabled: true,
      dataDir: cfg.dataDir,
      platform: platform().kind,
    },
    getState: buildStateSnapshot,
    async getTelemetry() {
      let memoryReport: Record<string, unknown> | null = null;
      const phase = sessionStore.getState().hostState.phase;
      if (phase === 'ready' && sessionStore.getState().hello?.methods?.includes('memory_report')) {
        try {
          memoryReport = await host().memoryReport(5_000);
        } catch {
          memoryReport = null;
        }
      }
      return {
        telemetry: getTelemetrySnapshot(),
        hostDiagnostics: host().diagnostics(),
        memoryReport,
      };
    },
    async waitForHostReady(timeoutMs = 30_000) {
      await waitUntil(() => {
        const phase = sessionStore.getState().hostState.phase;
        if (phase === 'failed') {
          throw new Error(`Engine host failed: ${JSON.stringify(sessionStore.getState().hostState)}`);
        }
        return phase === 'ready';
      }, timeoutMs, 'host ready');
      return buildStateSnapshot();
    },
    async waitForRender(minImageVersion = 0, timeoutMs = 30_000) {
      await waitUntil(() => {
        const s = sessionStore.getState();
        return s.imageVersion > minImageVersion && !s.developing && !s.redecoding && frameImages.print !== null;
      }, timeoutMs, `render > imageVersion ${minImageVersion}`);
      return buildStateSnapshot();
    },
    openPaths: (paths) => openPaths(paths),
    openFolder: (dir) => openFolder(dir),
    showModule: (module) => showModule(module),
    selectFilmStock: (stock, keepPaper = false) => selectFilmStock(stock, keepPaper),
    selectPrintStock: (stock) => selectPrintStock(stock),
    toggleNoFilm: () => toggleNoFilm(),
    beginGesture: () => beginGesture(),
    setExposure: (ev) => {
      setAdjustments((a) => ({ ...a, enabled: true, exposure: ev }));
    },
    setAdjustments: (patch) => {
      setAdjustments((a) => ({ ...a, ...patch }));
    },
    setLensCorrection: (enabled) => {
      setDecode((d) => ({ ...d, lensCorrection: enabled }));
    },
    undo: () => undo(),
    redo: () => redo(),
    zoomToFit: () => zoomToFit(),
    async exportCurrent(opts) {
      const s = sessionStore.getState();
      if (!s.selection || !s.engineSession) {
        return { kind: 'failed', message: 'No active image session selected to export.' };
      }
      const format = opts.format ?? 'jpeg';
      const baseRecipe = DEFAULT_RECIPES.find((r) => r.format === format) ?? DEFAULT_RECIPES[0]!;
      const recipe: ExportRecipe = {
        ...structuredClone(baseRecipe),
        format,
        bitDepth: format === 'tiff' ? 16 : 8,
        quality: opts.quality ?? baseRecipe.quality,
        longEdge: opts.longEdge ?? 0,
        folder: { kind: 'fixed', path: opts.dir },
        subfolder: '',
        existing: 'overwrite',
      };
      const settings = settingsStore.getState();
      const paper = s.hello?.frame_options?.includes('instant-paper') ? settings.instantPaper : 'auto';
      const selected = {
        path: s.selection,
        sidecar: structuredClone(s.sidecar),
        session: !s.developing && !s.redecoding ? s.engineSession : undefined,
        native: s.nativeSize ?? undefined,
        dateTaken: s.metadata?.datetime_original,
        metadata: s.metadata,
        pair: s.pair,
        pairInfo: s.pairInfo,
      };
      const captured = await captureExportFrames(
        [s.selection],
        selected,
        s.catalog,
        s.gate,
        settings.recalculateEffectsAfterCrop,
        () => false,
        settings,
        instantCaptionSettings(),
        { development: settings.instantDevelopment, gloss: settings.instantGloss, paper },
      );
      const item = captured[0];
      if (!item || 'error' in item) {
        return { kind: 'failed', message: item && 'error' in item ? item.error : 'Failed to capture export frame.' };
      }
      return exportFrame(recipe, item.frame, s.catalog, s.hello?.methods, {
        tiffOptions: s.hello?.tiff_options,
        frameOptions: s.hello?.frame_options,
      });
    },
    sampleFrameStats() {
      return frameImages.print ? computeFramePixelStats(frameImages.print) : null;
    },
    clearErrors: () => clearRuntimeErrors(),
  };

  (window as unknown as Record<string, unknown>).__CLEARROLL_TEST__ = bridge;
  return bridge;
}
