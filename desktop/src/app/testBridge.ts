// testBridge.ts — opt-in automation & telemetry bridge (`CLEARROLL_TEST_BRIDGE=1`
// on desktop, `?testBridge=1` in the browser harness).
//
// Normal production launches never mount `window.__CLEARROLL_TEST__`. When
// enabled, this exposes full serializable app/sidecar state, non-modal edit/mask/
// geometry/decode/batch helpers, canvas output & histogram readbacks, pixel/ROI
// analytics, and Tauri/host log tails so automated verification can drive and
// inspect ClearRoll end-to-end without touching real user data.

import { curveTables, type Adjustments } from '@shared/adjustments';
import type { Geometry } from '@shared/geometry';
import {
  analyzePixels,
  type ImageAnalytics,
  type NormalizedRoi,
} from '@shared/imageStats';
import {
  clampLocalAdjustment,
  createLocalAdjustment,
  type LocalAdjustment,
  type LocalMaskKind,
} from '@shared/localAdjust';
import { encodeSceneCurve, type FilmParams } from '@shared/params';
import type { DecodeSettings, Sidecar } from '@shared/sidecar';
import { computeHistogram, histogramStats } from '../canvas/histogram-core';
import { getCurrentHistogram, getCurrentOutput } from '../canvas/output';
import { runBatch } from '../export/batchRunner';
import { instantCaptionSettings } from '../export/captionSettings';
import { captureExportFrames, exportFrame, type ExportOutcome } from '../export/exporter';
import { DEFAULT_RECIPES, type ExportFormat, type ExportRecipe } from '../export/recipes';
import { host } from '../host/client';
import { POOL_MAX_WORKERS, poolAvailable, poolEnsure, poolShutdown, poolTransport } from '../host/pool';
import { platform, type TestBridgeLogs } from '../platform';
import { frameImages } from '../state/frames';
import { libraryStore } from '../state/library';
import {
  applyCrop,
  beginGesture,
  makePair,
  openFolder,
  openPaths,
  placeScene,
  redo,
  refreshLatitude,
  resetAdjustments,
  resetCrop,
  resetParams,
  resetScenePlacement,
  select,
  selectFilmStock,
  selectPrintStock,
  sessionStore,
  setAdjustments,
  setComparePosition,
  setDecode,
  setGeometry,
  setOriginal,
  setParams,
  solveNow,
  toggleCompare,
  toggleNoFilm,
  undo,
  zoomToFit,
} from '../state/session';
import { settingsStore, type Settings } from '../state/settings';
import {
  clearRuntimeErrors,
  getTelemetrySnapshot,
  recordRuntimeError,
  type TelemetrySnapshot,
} from '../state/telemetry';
import { currentModule, showModule } from '../windows/ModuleBar';

export interface FramePixelStats extends ImageAnalytics {
  colorSpace: string;
  tier: string;
}

export interface ClearRollHistogramSummary {
  source: 'live' | 'output' | 'print';
  mean: number;
  clippedLow: number;
  clippedHigh: number;
  total: number;
  meanRgb: [number, number, number];
}

export interface ClearRollBatchExportResult {
  workers: number;
  totalMs: number;
  items: { path: string; ms: number; outcome: ExportOutcome }[];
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
  geometry: Pick<Geometry, 'crop' | 'angle' | 'quarterTurns' | 'flipH' | 'flipV'>;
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
  localMaskCount: number;
  comparing: boolean;
  showingOriginal: boolean;
  pairActive: boolean;
  view: {
    zoom: number;
    fit: boolean;
    tool: string;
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
  getFullSidecar(): Sidecar;
  getTelemetry(): Promise<{
    telemetry: TelemetrySnapshot;
    hostDiagnostics: unknown;
    memoryReport: Record<string, unknown> | null;
  }>;
  readLogs(maxLines?: number): Promise<TestBridgeLogs>;
  waitForHostReady(timeoutMs?: number): Promise<ClearRollTestStateSnapshot>;
  waitForRender(minImageVersion?: number, timeoutMs?: number): Promise<ClearRollTestStateSnapshot>;
  openPaths(paths: string[]): Promise<void>;
  openFolder(dir: string): Promise<void>;
  selectFrame(path: string): Promise<void>;
  makePair(): Promise<void>;
  showModule(module: 'library' | 'develop' | 'export'): void;
  selectFilmStock(stock: string, keepPaper?: boolean): void;
  selectPrintStock(stock: string): void;
  toggleNoFilm(): void;
  beginGesture(): void;
  setExposure(ev: number): void;
  setFilmExposure(ev: number): void;
  setParams(patch: Record<string, unknown>): void;
  setAdjustments(patch: Partial<Adjustments>): void;
  setGeometry(patch: Partial<Geometry>): void;
  applyCrop(): void;
  resetCrop(): void;
  setDecode(patch: Partial<DecodeSettings>): void;
  setLensCorrection(enabled: boolean): void;
  solveNow(): Promise<void>;
  resetParams(): void;
  resetAdjustments(): void;
  refreshLatitude(): Promise<unknown>;
  placeScene(side: 'highlight' | 'shadow', value: number): void;
  resetScenePlacement(): void;
  addLocalMask(kind: LocalMaskKind, patch?: Partial<LocalAdjustment>): string;
  updateLocalMask(id: string, patch: Partial<LocalAdjustment>): boolean;
  removeLocalMask(id: string): boolean;
  clearLocalMasks(): void;
  toggleCompare(): void;
  setOriginal(on: boolean): void;
  setComparePosition(pos: number): void;
  setSettings(patch: Partial<Settings>): void;
  undo(): void;
  redo(): void;
  zoomToFit(): void;
  exportCurrent(opts: {
    dir: string;
    format?: ExportFormat;
    quality?: number;
    longEdge?: number;
  }): Promise<ExportOutcome>;
  exportBatch(opts: {
    paths?: string[];
    dir: string;
    format?: ExportFormat;
    quality?: number;
    longEdge?: number;
    workers?: number;
  }): Promise<ClearRollBatchExportResult>;
  sampleFrameStats(roi?: NormalizedRoi): FramePixelStats | null;
  sampleOutputStats(roi?: NormalizedRoi): FramePixelStats | null;
  getHistogramStats(): ClearRollHistogramSummary | null;
  clearErrors(): void;
}

export function computeFramePixelStats(
  print: {
    width: number;
    height: number;
    data: Uint8Array;
    format?: 'rgba8' | 'rgba16';
    colorSpace: string;
    tier: string;
  },
  roi?: NormalizedRoi,
): FramePixelStats {
  const analytics = analyzePixels(
    {
      width: print.width,
      height: print.height,
      data: print.data,
      format: print.format ?? 'rgba8',
    },
    roi ? { roi } : {},
  );
  return {
    ...analytics,
    colorSpace: print.colorSpace,
    tier: print.tier,
  };
}

function deepMergeObjects<T extends Record<string, unknown>>(
  base: T,
  patch: Record<string, unknown>,
): T {
  const out: Record<string, unknown> = structuredClone(base);
  for (const [k, v] of Object.entries(patch)) {
    if (k === '__proto__' || k === 'prototype' || k === 'constructor') continue;
    const prev = out[k];
    if (
      v &&
      typeof v === 'object' &&
      !Array.isArray(v) &&
      prev &&
      typeof prev === 'object' &&
      !Array.isArray(prev)
    ) {
      out[k] = deepMergeObjects(prev as Record<string, unknown>, v as Record<string, unknown>);
    } else {
      out[k] = structuredClone(v);
    }
  }
  return out as T;
}

function channelMean(bins: Uint32Array, total: number): number {
  if (!total) return 0;
  let weighted = 0;
  for (let i = 0; i < bins.length; i++) weighted += i * bins[i]!;
  return weighted / total / 255;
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
    geometry: {
      crop: structuredClone(s.sidecar.geometry.crop),
      angle: s.sidecar.geometry.angle,
      quarterTurns: s.sidecar.geometry.quarterTurns,
      flipH: s.sidecar.geometry.flipH,
      flipV: s.sidecar.geometry.flipV,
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
    localMaskCount: s.sidecar.adjustments.local?.length ?? 0,
    comparing: s.comparing,
    showingOriginal: s.showingOriginal,
    pairActive: s.pair !== null,
    view: {
      zoom: s.view.zoom,
      fit: s.view.fit,
      tool: s.tool,
    },
    catalogSummary: {
      totalStocks: s.catalog.stocks.length,
      filmStocks: s.catalog.films.map((f) => f.id),
      printStocks: s.catalog.papers.map((p) => p.id),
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

function makeRecipe(opts: {
  dir: string;
  format?: ExportFormat;
  quality?: number;
  longEdge?: number;
}): ExportRecipe {
  const format = opts.format ?? 'jpeg';
  const baseRecipe = DEFAULT_RECIPES.find((r) => r.format === format) ?? DEFAULT_RECIPES[0]!;
  return {
    ...structuredClone(baseRecipe),
    format,
    bitDepth: format === 'tiff' ? 16 : baseRecipe.bitDepth,
    quality: opts.quality ?? baseRecipe.quality,
    longEdge: opts.longEdge ?? 0,
    folder: { kind: 'fixed', path: opts.dir },
    subfolder: '',
    existing: 'overwrite',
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
    version: 2,
    config: {
      enabled: true,
      dataDir: cfg.dataDir,
      platform: platform().kind,
    },
    getState: buildStateSnapshot,
    getFullSidecar: () => structuredClone(sessionStore.getState().sidecar),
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
    readLogs: (maxLines = 200) => platform().testBridgeReadLogs(maxLines),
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
    selectFrame: (path) => select(path),
    makePair: () => makePair(false),
    showModule: (module) => showModule(module),
    selectFilmStock: (stock, keepPaper = false) => selectFilmStock(stock, keepPaper),
    selectPrintStock: (stock) => selectPrintStock(stock),
    toggleNoFilm: () => toggleNoFilm(),
    beginGesture: () => beginGesture(),
    setExposure: (ev) => {
      setAdjustments((a) => ({ ...a, enabled: true, exposure: ev }));
    },
    setFilmExposure: (ev) => {
      setParams((p) => ({ ...p, exposureCompensationEV: ev }));
    },
    setParams: (patch) => {
      setParams((p) => {
        const merged = deepMergeObjects(p as unknown as Record<string, unknown>, patch) as unknown as FilmParams;
        if ('decodeCurve' in patch) {
          merged.decodeCurveText = encodeSceneCurve(curveTables(merged.decodeCurve));
        }
        return merged;
      });
    },
    setAdjustments: (patch) => {
      setAdjustments((a) => ({ ...a, ...patch }));
    },
    setGeometry: (patch) => {
      setGeometry((g) => ({
        ...g,
        ...patch,
        crop: patch.crop ? { ...g.crop, ...patch.crop } : g.crop,
      }));
    },
    applyCrop: () => applyCrop(),
    resetCrop: () => resetCrop(),
    setDecode: (patch) => {
      setDecode((d) => ({ ...d, ...patch }));
    },
    setLensCorrection: (enabled) => {
      setDecode((d) => ({ ...d, lensCorrection: enabled }));
    },
    solveNow: () => solveNow(),
    resetParams: () => resetParams(),
    resetAdjustments: () => resetAdjustments(),
    refreshLatitude: () => refreshLatitude(),
    placeScene: (side, value) => placeScene(side, value),
    resetScenePlacement: () => resetScenePlacement(),
    addLocalMask(kind, patch = {}) {
      const base = createLocalAdjustment(kind);
      const mask = clampLocalAdjustment({ ...base, ...patch, id: base.id, kind });
      setAdjustments((a) => ({
        ...a,
        enabled: true,
        local: [...(a.local ?? []), mask],
      }));
      return mask.id;
    },
    updateLocalMask(id, patch) {
      let found = false;
      setAdjustments((a) => {
        const next = (a.local ?? []).map((m) => {
          if (m.id !== id) return m;
          found = true;
          return clampLocalAdjustment({ ...m, ...patch, id: m.id });
        });
        return { ...a, enabled: true, local: next };
      });
      return found;
    },
    removeLocalMask(id) {
      let removed = false;
      setAdjustments((a) => {
        const prev = a.local ?? [];
        const next = prev.filter((m) => m.id !== id);
        removed = next.length !== prev.length;
        return removed ? { ...a, local: next } : a;
      });
      return removed;
    },
    clearLocalMasks() {
      setAdjustments((a) => ({ ...a, local: [] }));
    },
    toggleCompare: () => toggleCompare(),
    setOriginal: (on) => setOriginal(on),
    setComparePosition: (pos) => setComparePosition(pos),
    setSettings: (patch) => {
      settingsStore.setState(patch);
    },
    undo: () => undo(),
    redo: () => redo(),
    zoomToFit: () => zoomToFit(),
    async exportCurrent(opts) {
      const s = sessionStore.getState();
      if (!s.selection || !s.engineSession) {
        return { kind: 'failed', message: 'No active image session selected to export.' };
      }
      const recipe = makeRecipe(opts);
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
    async exportBatch(opts) {
      const s = sessionStore.getState();
      if (s.batchExporting) {
        throw new Error('A batch export is already running.');
      }
      const targetPaths = opts.paths && opts.paths.length
        ? [...opts.paths]
        : s.picked.length
          ? [...s.picked]
          : s.selection
            ? [s.selection]
            : [];
      if (!targetPaths.length) {
        throw new Error('No frames available for batch export.');
      }
      const recipe = makeRecipe(opts);
      const settings = settingsStore.getState();
      const methods = s.hello?.methods ? [...s.hello.methods] : undefined;
      const paper = s.hello?.frame_options?.includes('instant-paper') ? settings.instantPaper : 'auto';
      const selected = s.selection
        ? {
            path: s.selection,
            sidecar: structuredClone(s.sidecar),
            session: !s.developing && !s.redecoding ? s.engineSession ?? undefined : undefined,
            native: s.nativeSize ?? undefined,
            dateTaken: s.metadata?.datetime_original,
            metadata: s.metadata,
            pair: s.pair,
            pairInfo: s.pairInfo,
          }
        : null;
      const started = performance.now();
      sessionStore.setState({ batchExporting: true });
      try {
        const prepared = await captureExportFrames(
          targetPaths,
          selected,
          s.catalog,
          s.gate,
          settings.recalculateEffectsAfterCrop,
          () => false,
          settings,
          instantCaptionSettings(),
          { development: settings.instantDevelopment, gloss: settings.instantGloss, paper },
        );
        const { results, workers } = await runBatch({
          items: prepared,
          wantedWorkers: opts.workers ?? (settings.renderPoolWorkers || 1),
          pool: {
            maxWorkers: POOL_MAX_WORKERS,
            available: () => poolAvailable(),
            ensure: (count) => poolEnsure(count),
            shutdown: () => poolShutdown(),
            transport: (lane) => poolTransport(lane),
          },
          beginLease: () => platform().workspaceBegin(),
          endLease: (lease) => (lease === null ? Promise.resolve() : platform().workspaceEnd(lease)),
          runOne: async (item, _lane, transport) => {
            const t0 = performance.now();
            if ('error' in item) {
              return {
                path: item.path,
                ms: Math.round(performance.now() - t0),
                outcome: { kind: 'failed', message: item.error } as ExportOutcome,
              };
            }
            const laneTransport = transport as ReturnType<typeof poolTransport> | undefined;
            const outcome = await exportFrame(recipe, item.frame, s.catalog, methods, {
              transport: laneTransport,
              tiffOptions: s.hello?.tiff_options,
              frameOptions: s.hello?.frame_options,
            });
            return {
              path: item.frame.path,
              ms: Math.round(performance.now() - t0),
              outcome,
            };
          },
        });
        return {
          workers,
          totalMs: Math.round(performance.now() - started),
          items: results,
        };
      } finally {
        sessionStore.setState({ batchExporting: false });
      }
    },
    sampleFrameStats(roi) {
      return frameImages.print ? computeFramePixelStats(frameImages.print, roi) : null;
    },
    sampleOutputStats(roi) {
      const out = getCurrentOutput();
      if (!out) return null;
      const cs = out.colorSpace === 'display-p3' ? 'Display P3' : 'sRGB';
      return computeFramePixelStats(
        { width: out.width, height: out.height, data: out.data, format: 'rgba8', colorSpace: cs, tier: 'output' },
        roi,
      );
    },
    getHistogramStats() {
      const live = getCurrentHistogram();
      if (live) {
        const st = histogramStats(live);
        return {
          source: 'live',
          ...st,
          meanRgb: [
            channelMean(live.r, st.total),
            channelMean(live.g, st.total),
            channelMean(live.b, st.total),
          ],
        };
      }
      const out = getCurrentOutput();
      if (out) {
        const h = computeHistogram(out.data);
        const st = histogramStats(h);
        return {
          source: 'output',
          ...st,
          meanRgb: [
            channelMean(h.r, st.total),
            channelMean(h.g, st.total),
            channelMean(h.b, st.total),
          ],
        };
      }
      const print = frameImages.print;
      if (!print) return null;
      const analytics = analyzePixels({
        width: print.width,
        height: print.height,
        data: print.data,
        format: print.format ?? 'rgba8',
      });
      return {
        source: 'print',
        mean: analytics.meanLuma,
        clippedLow: analytics.clippedLowFraction,
        clippedHigh: analytics.clippedHighFraction,
        total: analytics.sampleCount,
        meanRgb: analytics.meanRgb,
      };
    },
    clearErrors: () => clearRuntimeErrors(),
  };

  (window as unknown as Record<string, unknown>).__CLEARROLL_TEST__ = bridge;
  return bridge;
}
