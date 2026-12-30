// testBridge.ts — opt-in automation & telemetry bridge (`CLEARROLL_TEST_BRIDGE=1`
// on desktop, `?testBridge=1` in the browser harness).
//
// Normal production launches never mount `window.__CLEARROLL_TEST__`. When
// enabled, this exposes full serializable app/sidecar state, non-modal edit/mask/
// geometry/decode/batch helpers, canvas output & histogram readbacks, pixel/ROI
// analytics, and Tauri/host log tails so automated verification can drive and
// inspect ClearRoll end-to-end without touching real user data.

import { readPhotoFlow } from './photoWorkflow';
import { hasOpenDraft } from './selection';
import en from '../../../assets/i18n/en.json';
import { curveTables, withDodgeBurn, type Adjustments } from '@shared/adjustments';
import { libraryCollections, libraryPhotos, type ColorLabel, type Flag, type LibraryFilters, type Rating, type ShootingMetadata, type SortSetting } from '@shared/catalog';
import type { ImportFormat } from '@shared/fileTypes';
import type { Geometry } from '@shared/geometry';
import {
  analyzePixels,
  type ImageAnalytics,
  type NormalizedRoi,
} from '@shared/imageStats';
import { instantFrameFamily } from '@shared/instantFrame';
import {
  clampDodgeBurnLayer,
  clampLocalAdjustment,
  createDodgeBurnLayer,
  createLocalAdjustment,
  type DodgeBurnLayer,
  type LocalAdjustment,
  type LocalMaskKind,
} from '@shared/localAdjust';
import { newHole } from '@shared/pair';
import { encodeSceneCurve, type FilmParams } from '@shared/params';
import { BUILTIN_FILM_PRESETS } from '@shared/presets';
import type { CameraProfileMetadata, ProofStats, TargetColorSpace, ViewportROI } from '@shared/protocol';
import type { CanvasSurround, ThemeId } from '@shared/theme';
import {
  hasUnsupportedProcessVersion,
  legacyProcessVersions,
  sidecarProcessVersion,
  type CameraProfileSetting,
  type ColorCalibrationMode,
  type DecodeSettings,
  type LensOpcodesMode,
  type LensSelection,
  type Sidecar,
} from '@shared/sidecar';
import { computeHistogram, histogramStats } from '../canvas/histogram-core';
import { displayDrawSnapshot } from '../image/displayProfile';
import { getCurrentHistogram, getCurrentOutput } from '../canvas/output';
import { runBatch } from '../export/batchRunner';
import { instantCaptionSettings } from '../export/captionSettings';
import {
  COLLAGE_HEIGHT,
  COLLAGE_WIDTH,
  defaultTransforms,
  drawCollage,
  type CollageImage,
  type CollageStyle,
} from '../export/collage';
import type { ProjectTarget, ProjectCollection } from '@shared/creativeProject';
import { isProject } from '@shared/creativeProject';
import { projectExports } from '../export/projectExports';
import { captureExportFrames, exportFrame, ExportTargets, renderProof, type ExportOutcome } from '../export/exporter';
import {
  DEFAULT_RECIPES,
  type ExportFormat,
  type ExportRecipe,
  type ExportSpace,
  type WatermarkSettings,
} from '../export/recipes';
import { host } from '../host/client';
import { renderRequestCount } from '../host/tauriTransport';
import { measureLinearHighlights, sampleNextLinearCommit } from '../state/session';
import { toolGeometry } from '../state/geometry';
import { POOL_MAX_WORKERS, poolAvailable, poolEnsure, poolShutdown, poolTransport } from '../host/pool';
import { platform, type TestBridgeLogs } from '../platform';
import { packPort, type InstalledPack } from '../ports/packs';
import { frameImages } from '../state/frames';
import { detailFor, enableViewportForTest } from '../state/viewportDetail';
import { cameraProfileOf, colorCalibrationOf, withCameraProfile, withColorCalibration } from '../state/calibration';
import { effectiveLensEffects, lensOpcodesOf, lensSelectionOf, withLensEffects, withLensOpcodes, withLensSelection } from '../state/lens';
import {
  importPaths,
  saveProject,
  assignProjectPhotos,
  importCatalogXmp,
  exportCatalogXmp,
  libraryStore,
  createCollectionFromSelection,
  createSmartCollectionFromFilters,
  deleteCollectionById,
  deleteSmartCollectionById,
  removeFromCatalog,
  renameEntryFile,
  selectOnly,
  setColorLabel,
  setFilters,
  setFlag,
  setRating,
  setSort,
  syncDevelopSettings,
  toggleKeyword,
  toggleSelection,
  visibleEntries,
} from '../state/library';
import type { PagePatch } from '../state/pages';
import {
  applyBuiltinPreset,
  applyPreset,
  deletePreset,
  presetsStore,
  renamePreset,
  saveCurrentPreset,
} from '../state/presets';
import {
  applyCrop,
  beginGesture,
  copySettings,
  createPhotoVariant,
  savePhotoSnapshot,
  makePair,
  openFolder,
  openPaths,
  pasteSettings,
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
  getNavigationTrace,
  setView,
  selectRelative,
  click,
  zoomTo,
  setAdjustments,
  setComparePosition,
  setDecode,
  setFrameBorder,
  setGeometry,
  setMaskOverlay,
  setMaskOverlayMode,
  selectLocalMask,
  setOriginal,
  setPages,
  setParams,
  setSoftProof,
  solveNow,
  toggleCompare,
  toggleNoFilm,
  setProcessVersion,
  type SoftProofState,
  undo,
  updatePair,
  zoomToFit,
} from '../state/session';
import { settingsStore, type Settings } from '../state/settings';
import {
  clearRuntimeErrors,
  getTelemetrySnapshot,
  installGlobalErrorCapture,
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
  hdrPreviewActive: boolean;
  nativeSize: { width: number; height: number } | null;
  engineSession: string | null;
  imageVersion: number;
  badge: string | null;
  developing: boolean;
  subjectDetecting: boolean;
  /** `O` overlay state: which mask is drawn and in which style. */
  maskOverlay: { enabled: boolean; mode: 'red' | 'alpha'; selected: string | null };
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
    exposureTimeS: number;
    paperSurface: string;
    glareModel: string;
    printGrainAmount: number;
    halationBaseMaterial: string;
    enlargerCallierQ: number;
    bwSilverTone: string;
    cameraSsfProfile: string;
    fujiFourthLayer: string;
    grainModel: string;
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
    inputColorSpaceOverride: string;
    /** WP-3I §6.3: the switches as they apply (a missing sidecar key means on). */
    lensEffects: { distortion: boolean; tca: boolean; vignetting: boolean };
    /** WP-3I §6.2: the manual pick, or null for automatic EXIF matching. */
    lensSelection: LensSelection | null;
    /** WP-3I §2.1-3: `ignore` unless the sidecar opted into the DNG opcodes. */
    lensOpcodes: LensOpcodesMode;
    /** WP-3I §2.1-1: `decoder` unless the sidecar opted into the DNG's dual matrices. */
    colorCalibration: ColorCalibrationMode;
    /** WP-3I §2.1-2: the chosen profile source, or null for none. */
    cameraProfile: CameraProfileSetting | null;
  };
  cameraProfileReport: CameraProfileMetadata | null;
  inputProfile: {
    source: string;
    profile_name?: string;
  } | null;
  localMaskCount: number;
  /**
   * WP-3E print-side optical dodge/burn: the layer count and a read-only
   * serialisation of every layer's shape kind, visibility and EV. The full
   * records live in `getFullSidecar().adjustments.dodgeBurn`.
   */
  dodgeBurn: {
    count: number;
    layers: { id: string; kind: LocalMaskKind; name: string | null; enabled: boolean; invert: boolean; ev: number }[];
  };
  comparing: boolean;
  showingOriginal: boolean;
  pairActive: boolean;
  border: string;
  pair: {
    active: boolean;
    left: string | null;
    right: string | null;
    complete: boolean;
  };
  presets: {
    ready: boolean;
    count: number;
    builtinCount: number;
  };
  clipboard: {
    hasCopied: boolean;
    sourcePending: boolean;
    groups: string[];
  };
  sidecarVersion: {
    schemaVersion: number;
    processVersion: number;
    processVersionSupported: boolean;
    hostProcessVersions: number[];
    futureSchemaVersion: number | null;
  };
  pages: {
    settingsOpen: boolean;
    exportOpen: boolean;
    aboutOpen: boolean;
    shortcutsOpen: boolean;
    historyOpen: boolean;
  };
  view: {
    zoom: number;
    fit: boolean;
    tool: string;
  };
  softProof: {
    enabled: boolean;
    targetColorSpace: TargetColorSpace;
    stats: ProofStats | null;
  };
  catalogSummary: {
    totalStocks: number;
    filmStocks: string[];
    printStocks: string[];
  };
  library: {
    open: boolean;
    entryCount: number;
    visibleCount: number;
    selectionCount: number;
    collectionCount: number;
    smartCollectionCount: number;
    importing: boolean;
  };
  settings: {
    theme: ThemeId;
    canvasSurround: CanvasSurround;
    hdrPreview: boolean;
  };
  status: string;
  lastError: string | null;
}

export interface ClearRollTestLibrarySnapshot {
  total: number;
  visible: {
    path: string;
    name: string;
    rating: number;
    flag: string;
    colorLabel: string;
    keywords: string[];
    edited: boolean;
    shooting?: ShootingMetadata;
    filmStock?: string | null;
  }[];
  selection: string[];
  collections: { id: string; name: string; count: number }[];
  smartCollections: { id: string; name: string }[];
}

export interface ClearRollTestExportOptions {
  dir: string;
  format?: ExportFormat;
  bitDepth?: 8 | 16;
  colorSpace?: ExportSpace;
  quality?: number;
  longEdge?: number;
  instantFrame?: boolean;
  watermark?: WatermarkSettings;
  existing?: ExportRecipe['existing'];
}

export interface ClearRollTestBatchExportOptions extends ClearRollTestExportOptions {
  paths?: string[];
  workers?: number;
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
  createPhotoVariant(name: string): void;
  savePhotoSnapshot(name: string): void;
  displayDraw: typeof displayDrawSnapshot;
  linearViewportState(): Pick<TelemetrySnapshot, 'linearPreview' | 'linearDrawCount' | 'recentLinearDraws' | 'staleDrops'> & { renderRequests: number };
  measureLinearHighlights: typeof measureLinearHighlights;
  captureLinearViewport(): void;
  compareLinearViewport(): Promise<{ width: number; height: number; maxCodeDelta: number; meanCodeDelta: number; maxByteDelta: number; changedChannels: number }>;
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
  photoFlow(): ReturnType<typeof readPhotoFlow>;
  clickFrame(path: string): void;
  selectRelative(delta: 1 | -1): void;
  zoomTo(zoom: number): void;
  getNavigationTrace(): ReturnType<typeof getNavigationTrace>;
  panTo(cx: number, cy: number): void;
  enableViewportForTest(value: boolean): void;
  viewportDetail(): { region: ViewportROI; stats: FramePixelStats } | null;
  makePair(): Promise<void>;
  updatePair(patch: {
    rightPath?: string | null;
    spacingMM?: number;
    onStrip?: boolean;
    turned?: boolean;
  }): void;
  showModule(module: 'library' | 'develop' | 'export'): void;
  setPages(patch: PagePatch): void;
  selectFilmStock(stock: string, keepPaper?: boolean): void;
  selectPrintStock(stock: string): void;
  setFrameBorder(border: string): void;
  toggleNoFilm(): void;
  setProcessVersion(version: number): void;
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
  /** WP-3I §6.3: flip single Lensfun corrections; an omitted key is left alone. */
  setLensEffects(patch: Partial<{ distortion: boolean; tca: boolean; vignetting: boolean }>): void;
  /** WP-3I §6.2: pin a manual lens pick; `null` returns to automatic matching. */
  setLensSelection(selection: LensSelection | null): void;
  /** WP-3I §2.1-3: consume the file's embedded lens opcodes. */
  setLensOpcodes(mode: LensOpcodesMode): void;
  /** WP-3I §2.1-1: interpolate the DNG's two ColorMatrix/CalibrationIlluminant pairs. */
  setColorCalibration(mode: ColorCalibrationMode): void;
  /** WP-3I §2.1-2: pin a `.dcp` or the embedded profile; `null` clears it. */
  setCameraProfile(profile: CameraProfileSetting | null): void;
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
  addDodgeBurnLayer(kind: LocalMaskKind, patch?: Partial<DodgeBurnLayer>): string;
  updateDodgeBurnLayer(id: string, patch: Partial<DodgeBurnLayer>): boolean;
  removeDodgeBurnLayer(id: string): boolean;
  clearDodgeBurn(): void;
  /** `O` overlay for the Develop canvas: enable, restyle or focus one mask. */
  setMaskOverlay(patch: { enabled?: boolean; mode?: 'red' | 'alpha'; selected?: string | null }): void;
  toggleCompare(): void;
  setOriginal(on: boolean): void;
  setComparePosition(pos: number): void;
  setSettings(patch: Partial<Settings>): void;
  undo(): void;
  redo(): void;
  zoomToFit(): void;
  exportCurrent(opts: ClearRollTestExportOptions): Promise<ExportOutcome>;
  exportBatch(opts: ClearRollTestBatchExportOptions): Promise<ClearRollBatchExportResult>;
  composeCollage(opts: {
    paths?: string[];
    style?: CollageStyle;
    title?: string;
    outputPath?: string;
  }): Promise<{ width: number; height: number; nonZeroPixels: number; outputPath?: string }>;
  libraryImport(paths: string[], format?: ImportFormat, target?: ProjectTarget): Promise<void>;
  createProject(name: string, brief: string, shots: string[]): Promise<string | null>;
  linkProject(target: ProjectTarget, paths: string[]): Promise<void>;
  getProjects(): ProjectCollection[];
  librarySelect(paths: string[]): void;
  libraryGetEntries(): ClearRollTestLibrarySnapshot;
  libraryImportXmp(path: string, source: string): Promise<boolean>;
  libraryExportXmp(path: string, destination: string): Promise<boolean>;
  librarySetRating(rating: Rating, paths?: string[]): Promise<void>;
  librarySetFlag(flag: Flag, paths?: string[]): Promise<void>;
  librarySetColorLabel(label: ColorLabel, paths?: string[]): Promise<void>;
  libraryToggleKeyword(keyword: string, paths?: string[]): Promise<void>;
  librarySetFilters(patch: Partial<LibraryFilters>): void;
  librarySetSort(sort: SortSetting): void;
  libraryCreateCollection(name: string, paths?: string[]): Promise<string | null>;
  libraryDeleteCollection(id: string): Promise<void>;
  libraryCreateSmartCollection(name: string): Promise<string | null>;
  libraryDeleteSmartCollection(id: string): Promise<void>;
  librarySyncDevelop(paths?: string[]): Promise<void>;
  libraryRenameEntry(path: string, newName: string): Promise<void>;
  libraryRemove(paths?: string[]): Promise<void>;
  listPresets(): {
    user: { id: string; name: string; pack?: { id: string; version: string } }[];
    builtin: { id: string; name: string }[];
  };
  savePreset(name: string): Promise<string | null>;
  applyPreset(id: string): boolean;
  applyBuiltinPreset(id: string): boolean;
  renamePreset(id: string, name: string): Promise<void>;
  deletePreset(id: string): Promise<void>;
  copySettings(): void;
  pasteSettings(): Promise<void>;
  getPacks(): Promise<{
    root: string;
    packs: InstalledPack[];
    presets: number;
    borders: number;
    watermarks: number;
  }>;
  saveDiagnosticBundle(path: string, includePaths?: boolean): Promise<string>;
  getAgentAccess(): Promise<unknown>;
  setAgentAccess(enabled: boolean): Promise<unknown>;
  sampleFrameStats(roi?: NormalizedRoi): FramePixelStats | null;
  sampleOutputStats(roi?: NormalizedRoi): FramePixelStats | null;
  getHistogramStats(): ClearRollHistogramSummary | null;
  setSoftProof(patch: Partial<SoftProofState>): SoftProofState;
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
  const geometry = toolGeometry(s);
  const st = settingsStore.getState();
  const lib = libraryStore.getState();
  const pr = presetsStore.getState();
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
    hdrPreviewActive: s.hdrPreviewActive,
    nativeSize: s.nativeSize,
    engineSession: s.engineSession,
    imageVersion: s.imageVersion,
    badge: s.badge,
    developing: s.developing,
    subjectDetecting: s.subjectDetecting,
    maskOverlay: { enabled: s.maskOverlay, mode: s.maskOverlayMode, selected: s.selectedMaskId },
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
      exposureTimeS: s.sidecar.params.exposureTimeS,
      paperSurface: s.sidecar.params.paperSurface,
      glareModel: s.sidecar.params.glareModel,
      printGrainAmount: s.sidecar.params.printGrainAmount,
      halationBaseMaterial: s.sidecar.params.halationBaseMaterial,
      enlargerCallierQ: s.sidecar.params.enlargerCallierQ,
      bwSilverTone: s.sidecar.params.bwSilverTone,
      cameraSsfProfile: s.sidecar.params.cameraSsfProfile,
      fujiFourthLayer: s.sidecar.params.fujiFourthLayer,
      grainModel: s.sidecar.params.grainModel,
      lensCorrection: s.sidecar.decode.lensCorrection,
    },
    geometry: {
      crop: structuredClone(geometry.crop),
      angle: geometry.angle,
      quarterTurns: geometry.quarterTurns,
      flipH: geometry.flipH,
      flipV: geometry.flipV,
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
      inputColorSpaceOverride: s.sidecar.decode.inputColorSpaceOverride ?? 'auto',
      lensEffects: effectiveLensEffects(s.sidecar.decode),
      lensSelection: lensSelectionOf(s.sidecar.decode) ?? null,
      lensOpcodes: lensOpcodesOf(s.sidecar.decode),
      colorCalibration: colorCalibrationOf(s.sidecar.decode),
      cameraProfile: cameraProfileOf(s.sidecar.decode) ?? null,
    },
    cameraProfileReport: s.metadata?.profile ? structuredClone(s.metadata.profile) : null,
    inputProfile: s.inputProfile ? { ...s.inputProfile } : null,
    localMaskCount: s.sidecar.adjustments.local?.length ?? 0,
    dodgeBurn: {
      count: s.sidecar.adjustments.dodgeBurn?.length ?? 0,
      layers: (s.sidecar.adjustments.dodgeBurn ?? []).map((layer) => ({
        id: layer.id,
        kind: layer.kind,
        name: layer.name ?? null,
        enabled: layer.enabled !== false,
        invert: layer.invert === true,
        ev: layer.ev,
      })),
    },
    comparing: s.comparing,
    showingOriginal: s.showingOriginal,
    pairActive: s.pair !== null,
    border: s.sidecar.border ?? '',
    pair: {
      active: s.pair !== null,
      left: s.pair?.left?.path ?? null,
      right: s.pair?.right?.path ?? null,
      complete: Boolean(s.pair?.left && s.pair?.right),
    },
    presets: {
      ready: pr.ready,
      count: pr.presets.length,
      builtinCount: BUILTIN_FILM_PRESETS.length,
    },
    clipboard: {
      hasCopied: s.clipboard !== null,
      sourcePending: !!s.selection && hasOpenDraft(s.selection),
      groups: [...s.clipboardGroups],
    },
    sidecarVersion: {
      schemaVersion: s.sidecar.schemaVersion,
      processVersion: sidecarProcessVersion(s.sidecar),
      processVersionSupported: !hasUnsupportedProcessVersion(s.sidecar, s.hello?.process_versions ?? legacyProcessVersions),
      hostProcessVersions: [...(s.hello?.process_versions ?? [1])],
      futureSchemaVersion: s.sidecar.futureSchemaVersion ?? null,
    },
    pages: {
      settingsOpen: s.settingsOpen,
      exportOpen: s.exportOpen,
      aboutOpen: s.aboutOpen,
      shortcutsOpen: s.shortcutsOpen,
      historyOpen: s.historyOpen,
    },
    view: {
      zoom: s.view.zoom,
      fit: s.view.fit,
      tool: s.tool,
    },
    softProof: {
      enabled: s.softProof.enabled,
      targetColorSpace: s.softProof.targetColorSpace,
      stats: s.softProofStats ? { ...s.softProofStats } : null,
    },
    catalogSummary: {
      totalStocks: s.catalog.stocks.length,
      filmStocks: s.catalog.films.map((f) => f.id),
      printStocks: s.catalog.papers.map((p) => p.id),
    },
    library: {
      open: lib.open,
      entryCount: libraryPhotos(lib.catalog.entries).length,
      visibleCount: visibleEntries(lib).length,
      selectionCount: lib.selection.length,
      collectionCount: lib.catalog.collections.length,
      smartCollectionCount: lib.catalog.smartCollections.length,
      importing: lib.busy !== null || lib.progress !== null,
    },
    settings: {
      theme: st.theme,
      canvasSurround: st.canvasSurround,
      hdrPreview: st.hdrPreview,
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
  installGlobalErrorCapture();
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

function makeRecipe(opts: ClearRollTestExportOptions): ExportRecipe {
  const format = opts.format ?? 'jpeg';
  const baseRecipe = DEFAULT_RECIPES.find((r) => r.format === format) ?? DEFAULT_RECIPES[0]!;
  return {
    ...structuredClone(baseRecipe),
    format,
    bitDepth: opts.bitDepth ?? (format === 'tiff' || format === 'di' ? 16 : baseRecipe.bitDepth),
    colorSpace: opts.colorSpace ?? baseRecipe.colorSpace,
    quality: opts.quality ?? baseRecipe.quality,
    longEdge: opts.longEdge ?? 0,
    ...(opts.instantFrame !== undefined ? { instantFrame: opts.instantFrame } : {}),
    ...(opts.watermark !== undefined ? { watermark: opts.watermark } : {}),
    folder: { kind: 'fixed', path: opts.dir },
    subfolder: '',
    existing: opts.existing ?? 'overwrite',
  };
}

function proofToCanvas(image: { width: number; height: number; data: Uint8Array; format?: 'rgba8' | 'rgba16' }): HTMLCanvasElement {
  const c = document.createElement('canvas');
  c.width = image.width;
  c.height = image.height;
  const ctx = c.getContext('2d');
  if (!ctx) throw new Error('2D canvas is unavailable');
  if (image.format === 'rgba16') {
    const out = new Uint8ClampedArray(image.width * image.height * 4);
    for (let i = 0, j = 0; i < out.length; i += 4, j += 8) {
      out[i] = image.data[j + 1]!;
      out[i + 1] = image.data[j + 3]!;
      out[i + 2] = image.data[j + 5]!;
      out[i + 3] = 255;
    }
    ctx.putImageData(new ImageData(out, image.width, image.height), 0, 0);
  } else {
    ctx.putImageData(new ImageData(new Uint8ClampedArray(image.data), image.width, image.height), 0, 0);
  }
  return c;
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
  let linearSample: Parameters<Parameters<typeof sampleNextLinearCommit>[0]>[0] | undefined;
  const bridge: ClearRollTestBridge = {
    version: 3,
    config: {
      enabled: true,
      dataDir: cfg.dataDir,
      platform: platform().kind,
    },
    getState: buildStateSnapshot,
    displayDraw: displayDrawSnapshot,
    getFullSidecar: () => structuredClone(sessionStore.getState().sidecar),
    createPhotoVariant,
    savePhotoSnapshot,
    linearViewportState() {
      const { linearPreview, linearDrawCount, recentLinearDraws, staleDrops } = getTelemetrySnapshot();
      return { linearPreview, linearDrawCount, recentLinearDraws, staleDrops, renderRequests: renderRequestCount() };
    },
    measureLinearHighlights,
    captureLinearViewport() {
      sampleNextLinearCommit((sample) => { linearSample = sample; });
    },
    async compareLinearViewport() {
      const sample = linearSample;
      linearSample = undefined;
      const s = sessionStore.getState();
      if (!sample || s.engineSession !== sample.session) throw new Error('No captured draft for this photo');
      const draft = await sample.image;
      const native = await host().renderView(sample.session, 'live', {
        ...sample.options, format: 'rgba16', adjustments: s.sidecar.adjustments,
      });
      if (draft.width !== native.width || draft.height !== native.height || native.format !== 'rgba16') {
        throw new Error(`Draft ${draft.width}×${draft.height} and host ${native.width}×${native.height} do not match`);
      }
      const a = new DataView(draft.data.buffer, draft.data.byteOffset, draft.data.byteLength);
      const b = new DataView(native.data.buffer, native.data.byteOffset, native.data.byteLength);
      let maxCodeDelta = 0, maxByteDelta = 0, sum = 0, changedChannels = 0;
      for (let i = 0; i < a.byteLength; i += 2) {
        const va = a.getUint16(i, true), vb = b.getUint16(i, true);
        const delta = Math.abs(va - vb);
        maxCodeDelta = Math.max(delta, maxCodeDelta);
        maxByteDelta = Math.max(maxByteDelta, Math.abs(Math.round(va / 257) - Math.round(vb / 257)));
        sum += delta;
        if (delta) changedChannels++;
      }
      return { width: draft.width, height: draft.height, maxCodeDelta, maxByteDelta,
        meanCodeDelta: sum / (a.byteLength / 2), changedChannels };
    },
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
    photoFlow: readPhotoFlow,
    clickFrame: (path) => click(path),
    selectRelative,
    zoomTo,
    getNavigationTrace,
    enableViewportForTest,
    panTo: (cx, cy) => setView({ cx, cy }),
    viewportDetail() {
      const detail = detailFor(frameImages.print);
      if (!detail) return null;
      return { region: detail.region, stats: computeFramePixelStats(detail.image,
        { x: 0.45, y: 0.45, width: 0.1, height: 0.1 }) };
    },
    makePair: () => makePair(false),
    updatePair: (patch) => {
      updatePair((pair) => ({
        ...pair,
        ...(patch.rightPath !== undefined
          ? { right: patch.rightPath ? newHole(patch.rightPath) : null }
          : {}),
        ...(patch.spacingMM !== undefined ? { spacingMM: patch.spacingMM } : {}),
        ...(patch.onStrip !== undefined ? { onStrip: patch.onStrip } : {}),
        ...(patch.turned !== undefined ? { turned: patch.turned } : {}),
      }));
    },
    showModule: (module) => showModule(module),
    setPages: (patch) => setPages(patch),
    selectFilmStock: (stock, keepPaper = false) => selectFilmStock(stock, keepPaper),
    selectPrintStock: (stock) => selectPrintStock(stock),
    setFrameBorder: (border) => setFrameBorder(border),
    toggleNoFilm: () => toggleNoFilm(),
    setProcessVersion,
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
    setLensEffects: (patch) => {
      setDecode((d) => withLensEffects(d, patch));
    },
    setLensSelection: (selection) => {
      setDecode((d) => withLensSelection(d, selection));
    },
    setLensOpcodes: (mode) => {
      setDecode((d) => withLensOpcodes(d, mode));
    },
    setColorCalibration: (mode) => {
      setDecode((d) => withColorCalibration(d, mode));
    },
    setCameraProfile: (profile) => {
      setDecode((d) => withCameraProfile(d, profile));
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
    addDodgeBurnLayer(kind, patch = {}) {
      const base = createDodgeBurnLayer(kind);
      const layer = clampDodgeBurnLayer({ ...base, ...patch, id: base.id, kind });
      setAdjustments((a) => withDodgeBurn(a, [...(a.dodgeBurn ?? []), layer]));
      return layer.id;
    },
    updateDodgeBurnLayer(id, patch) {
      let found = false;
      setAdjustments((a) => withDodgeBurn(a, (a.dodgeBurn ?? []).map((layer) => {
        if (layer.id !== id) return layer;
        found = true;
        return clampDodgeBurnLayer({ ...layer, ...patch, id: layer.id });
      })));
      return found;
    },
    removeDodgeBurnLayer(id) {
      let removed = false;
      setAdjustments((a) => {
        const prev = a.dodgeBurn ?? [];
        const next = prev.filter((layer) => layer.id !== id);
        removed = next.length !== prev.length;
        return removed ? withDodgeBurn(a, next) : a;
      });
      return removed;
    },
    clearDodgeBurn() {
      setAdjustments((a) => withDodgeBurn(a, []));
    },
    setMaskOverlay(patch) {
      if (patch.mode) setMaskOverlayMode(patch.mode);
      if (patch.selected !== undefined) selectLocalMask(patch.selected);
      if (patch.enabled !== undefined) setMaskOverlay(patch.enabled);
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
        nativeSizePending: s.nativeSizePending,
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
        { format: recipe.format, processVersions: s.hello?.process_versions ?? legacyProcessVersions },
      );
      const item = captured[0];
      if (!item || 'error' in item) {
        return { kind: 'failed', message: item && 'error' in item ? item.error : 'Failed to capture export frame.' };
      }
      const outputs = projectExports();
      const outcome = await exportFrame(recipe, item.frame, s.catalog, s.hello?.methods, {
        tiffOptions: s.hello?.tiff_options,
        outputFormats: s.hello?.output_formats,
        frameOptions: s.hello?.frame_options, processVersions: s.hello?.process_versions,
      });
      outputs.add(item.frame, outcome);
      await outputs.flush();
      return outcome;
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
            nativeSizePending: s.nativeSizePending,
            native: s.nativeSize ?? undefined,
            dateTaken: s.metadata?.datetime_original,
            metadata: s.metadata,
            pair: s.pair,
            pairInfo: s.pairInfo,
          }
        : null;
      const outputs = projectExports();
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
          { format: recipe.format, processVersions: s.hello?.process_versions ?? legacyProcessVersions },
        );
        const targets = new ExportTargets(prepared);
        const { results, workers } = await runBatch({
          items: prepared,
          wantedWorkers: opts.workers ?? (settings.renderPoolWorkers || 1),
          budget: {
            gpuBudgetGiB: settings.renderGpuBudgetGiB,
            hostBudgetGiB: settings.renderHostBudgetGiB,
            dimensions: (item) => 'error' in item ? 'skip' : item.frame.native ?? null,
            sample: () => methods?.includes('memory_report') ? host().memoryReport(1500) : Promise.resolve({}),
          },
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
              targets,
              tiffOptions: s.hello?.tiff_options,
              outputFormats: s.hello?.output_formats,
              frameOptions: s.hello?.frame_options, processVersions: s.hello?.process_versions,
            });
            outputs.add(item.frame, outcome);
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
        await outputs.flush();
        sessionStore.setState({ batchExporting: false });
      }
    },
    async composeCollage(opts) {
      const s = sessionStore.getState();
      const targetPaths = opts.paths && opts.paths.length
        ? opts.paths.slice(0, 9)
        : s.picked.length
          ? s.picked.slice(0, 9)
          : s.selection
            ? [s.selection]
            : [];
      if (!targetPaths.length) {
        throw new Error('No frames available to compose collage.');
      }
      const settings = settingsStore.getState();
      const paper = s.hello?.frame_options?.includes('instant-paper') ? settings.instantPaper : 'auto';
      const selected = s.selection
        ? {
            path: s.selection,
            sidecar: structuredClone(s.sidecar),
            session: !s.developing && !s.redecoding ? s.engineSession ?? undefined : undefined,
            nativeSizePending: s.nativeSizePending,
            native: s.nativeSize ?? undefined,
            dateTaken: s.metadata?.datetime_original,
            metadata: s.metadata,
            pair: s.pair,
            pairInfo: s.pairInfo,
          }
        : null;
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
      const recipe: ExportRecipe = { ...DEFAULT_RECIPES[0]!, format: 'jpeg', longEdge: 900, instantFrame: true };
      const images: CollageImage[] = [];
      for (const item of prepared) {
        if ('error' in item) continue;
        const proof = await renderProof(recipe, item.frame, s.catalog, s.hello?.methods, 'srgb', 900, 1, {
          frameOptions: s.hello?.frame_options, processVersions: s.hello?.process_versions,
        });
        if (!proof) continue;
        images.push({
          width: proof.width,
          height: proof.height,
          source: proofToCanvas(proof),
          instant: !item.frame.noFilm && Boolean(instantFrameFamily(item.frame.params.filmStock)),
        });
      }
      if (!images.length) {
        throw new Error('No frame could be rendered for the collage.');
      }
      const style = opts.style ?? 'grid';
      const width = Math.round(COLLAGE_WIDTH / 2);
      const height = Math.round(COLLAGE_HEIGHT / 2);
      const canvas = document.createElement('canvas');
      canvas.width = width;
      canvas.height = height;
      drawCollage(canvas, images, style, defaultTransforms(images.length, style), -1, opts.title ?? 'ClearRoll');
      const ctx = canvas.getContext('2d');
      if (!ctx) throw new Error('2D canvas is unavailable');
      const data = new Uint8Array(ctx.getImageData(0, 0, width, height).data.buffer);
      const analytics = analyzePixels({ width, height, data, format: 'rgba8' });
      if (opts.outputPath) {
        const blob = await new Promise<Blob>((resolveBlob, rejectBlob) => {
          canvas.toBlob(
            (b) => (b ? resolveBlob(b) : rejectBlob(new Error('Collage JPEG encode failed'))),
            'image/jpeg',
            0.9,
          );
        });
        const bytes = new Uint8Array(await blob.arrayBuffer());
        await platform().saveImage(opts.outputPath, bytes);
      }
      return {
        width,
        height,
        nonZeroPixels: analytics.nonZeroPixels,
        ...(opts.outputPath ? { outputPath: opts.outputPath } : {}),
      };
    },
    libraryImport: importPaths,
    createProject: (name, brief, shots) => saveProject(name, brief, shots.map((title) => ({ title }))),
    linkProject: assignProjectPhotos,
    getProjects: () => structuredClone(libraryStore.getState().catalog.collections.filter(isProject)),
    librarySelect(paths) {
      if (!paths.length) {
        libraryStore.setState({ selection: [] });
        return;
      }
      selectOnly(paths[0]!);
      for (let i = 1; i < paths.length; i++) toggleSelection(paths[i]!);
    },
    libraryGetEntries() {
      const lib = libraryStore.getState();
      const photos = libraryPhotos(lib.catalog.entries);
      return {
        total: photos.length,
        visible: visibleEntries(lib).map((e) => ({
          path: e.path,
          name: e.name,
          rating: e.rating,
          flag: e.flag,
          colorLabel: e.label,
          keywords: [...e.keywords],
          edited: e.edited,
          ...(e.shooting && { shooting: { ...e.shooting } }),
          ...(e.filmStock !== undefined && { filmStock: e.filmStock }),
        })),
        selection: [...lib.selection],
        collections: libraryCollections(lib.catalog.collections, photos).map(({ id, name, count }) => ({ id, name, count })),
        smartCollections: lib.catalog.smartCollections.map((sc) => ({
          id: sc.id,
          name: sc.name,
        })),
      };
    },
    librarySetRating: (rating, paths) => setRating(rating, paths),
    libraryImportXmp: (path, source) => importCatalogXmp(path, source),
    libraryExportXmp: (path, destination) => exportCatalogXmp(path, destination),
    librarySetFlag: (flag, paths) => setFlag(flag, paths),
    librarySetColorLabel: (label, paths) => setColorLabel(label, paths),
    libraryToggleKeyword: (keyword, paths) => toggleKeyword(keyword, paths),
    librarySetFilters: (patch) => setFilters(patch),
    librarySetSort: (sort) => setSort(sort),
    async libraryCreateCollection(name, paths) {
      await createCollectionFromSelection(name, paths);
      const found = [...libraryStore.getState().catalog.collections].reverse().find((c) => c.name === name.trim());
      return found?.id ?? null;
    },
    libraryDeleteCollection: (id) => deleteCollectionById(id),
    async libraryCreateSmartCollection(name) {
      await createSmartCollectionFromFilters(name);
      const found = [...libraryStore.getState().catalog.smartCollections].reverse().find((c) => c.name === name.trim());
      return found?.id ?? null;
    },
    libraryDeleteSmartCollection: (id) => deleteSmartCollectionById(id),
    librarySyncDevelop: (paths) => syncDevelopSettings(paths),
    libraryRenameEntry: (path, newName) => renameEntryFile(path, newName),
    libraryRemove: (paths) => removeFromCatalog(paths),
    listPresets() {
      const user = presetsStore.getState().presets.map((p) => ({
        id: p.id,
        name: p.name,
        ...(p.pack ? { pack: { ...p.pack } } : {}),
      }));
      const builtin = BUILTIN_FILM_PRESETS.map((b) => ({ id: b.id, name: en[b.name] }));
      return { user, builtin };
    },
    savePreset: (name) => saveCurrentPreset(name),
    applyPreset: (id) => applyPreset(id),
    applyBuiltinPreset: (id) => applyBuiltinPreset(id),
    renamePreset: (id, name) => renamePreset(id, name),
    deletePreset: (id) => deletePreset(id),
    copySettings: () => copySettings(),
    pasteSettings: () => pasteSettings(),
    async getPacks() {
      const [list, presets, borders, watermarks] = await Promise.all([
        packPort().list().catch(() => ({ root: '', packs: [] as InstalledPack[] })),
        packPort().presets().catch(() => []),
        packPort().borders().catch(() => []),
        packPort().watermarks().catch(() => []),
      ]);
      return {
        root: list.root,
        packs: list.packs,
        presets: presets.length,
        borders: borders.length,
        watermarks: watermarks.length,
      };
    },
    saveDiagnosticBundle: (path, includePaths = false) =>
      platform().diagnosticsSaveBundle(path, { app: buildStateSnapshot() }, includePaths),
    getAgentAccess: () => platform().agentAccessGet(),
    setAgentAccess: (enabled) => platform().agentAccessSet(enabled),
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
    setSoftProof(patch) {
      setSoftProof(patch);
      return { ...sessionStore.getState().softProof };
    },
    clearErrors: () => clearRuntimeErrors(),
  };

  (window as unknown as Record<string, unknown>).__CLEARROLL_TEST__ = bridge;
  return bridge;
}
