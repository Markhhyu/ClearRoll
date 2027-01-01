// session.ts — the one session (the Mac's `Model/Session.swift`, reduced to
// what this port carries): the library, the open frame and its edits, the
// engine session behind it, undo, the clipboard and the view.
//
// Three kinds of edit, three costs (ARCHITECTURE.md §7.1):
//   params      → a `set_params` delta and a render (reprint if print-only)
//   adjustments → a cached GPU view; never re-develops the film
//   geometry    → cached GPU view after commit; crop gestures draw locally
//
// Pixels do not live in this store: `frames.ts` holds them, and the store
// carries a version number the canvas watches.

import { createStore } from 'zustand/vanilla';
import { useStore } from 'zustand';
import type { HelloResult, HostState, FileMetadata, InputProfileInfo, PairInfo, Tier } from '@shared/protocol';
import {
  type FeatureGate,
  type FilmParams,
  type AEMethod,
  type FilmSide,
  ALL_FEATURES,
  FILM_FRAME_CUSTOM,
  filmFrameNamed,
  normalizeStockPair,

  jsonEqual,
  clamp,
} from '@shared/params';
import { type Adjustments } from '@shared/adjustments';
import { type Geometry, frameFilmFormat, GEOMETRY_DEFAULT, outputSize, withLockedRatio } from '@shared/geometry';
import { instantFrameFamily, instantTargetRatio } from '@shared/instantFrame';
import { wireRetouchOps } from '@shared/retouch';
import { cachedDisplayDescriptor, previewEdge, previewParams, singleGate, stateForView, viewFormatFor, viewLongEdge } from './displayRecipe';
export { viewLongEdge } from './displayRecipe';
import { createRetouchActions, RETOUCH_DRAFT_DEFAULT, RETOUCH_INITIAL, type RetouchState } from './retouch';
import { canvasGeometryFor, edgeEffective, gateFramed, resolveFilmEdgeParams, sourceGeometryFor, stagedGateFramed } from '@shared/filmEdge';
import { type HalfFramePair, type PairLayer, type PairPlacement, type PairSide, PAIR_SIDES,
  decodePair, encodePair, isPairPath, pairFilmFormat, pairRects, pairSnapshotFor, pairWithMeterReadings, resolvePairParams } from '@shared/pair';
import {
  type DecodeSettings, type InstantOverrides, type PackRef, type Sidecar, DECODE_DEFAULT, LINEAR_PROCESS_VERSION,
  activatePhotoVariant, canSaveSidecar, capturePhotoSnapshot, copyPhotoVariant, decodeSidecar, encodeSidecar, hasUnsupportedProcessVersion, isFutureSchemaSidecar, isKnownProcessVersion,
  legacyProcessVersions, newSidecar, renderProcessVersion, restorePhotoSnapshot, sidecarProcessVersion,
} from '@shared/sidecar';
import { decodeWire, isRawPath, modeOf } from '@shared/whiteBalance';
import { solveLayer2Neutral, type NeutralRefusal } from '@shared/neutralPicker';
import { EMPTY_CATALOG, type Stock, type StockCatalog, loadCatalog } from '@shared/stocks';
import { activeReplacementBorder, instantPaperStyle } from '@shared/instantFrame';
import { packLabel } from '@shared/packRefs';
import { packPort } from '../ports/packs';
import { adjacentPhoto } from '@shared/photoScope';
import { flowScope, flowStore, pinPhoto, endPhotoFlow, changeMembers, visibleStrip } from './photoFlow';
import { closeLibraryView, notifyLibraryOpened } from '../app/libraryActions';
import { placementIntent } from '@shared/latitude';
import { clearDetail, detailFor, needsDetail } from './viewportDetail';
import { cancelNavigationRequests, navigationRequest, navigationV2 } from './navigationRequests';
import { HostCallError, hostPort, type HostImage, type RenderViewOptions } from '../ports/host';
import { type FileEntry, baseName, dirName, platform } from '../platform';
import { forgetRecentFolder, instantAppearanceFor, rememberFolder, settingsStore, useSettings } from './settings';
import { newPhotoSidecar } from '@shared/newPhotoDefaults';
import { frameImages } from './frames';
import { canConfirmPrint, commitPrint, isCurrentPrint, notePrintDrawn } from './printReview';
import { makeThumbFromPrint, THUMB_EDGE } from '../image/thumbnail';
import { thumbs } from './thumbs';
import { frameOrder } from './frameOrder';
import { displayCacheKey, forgetDisplayMemoryCache, probeCameraPreviews, readDisplayCache, writeDisplayCache, type DisplayCacheDescriptor } from './displayCache';
import { t } from '../i18n';
import { hostMessage } from '../i18n/hostMessages';
import { clampZoom, steppedZoom } from '@shared/zoom';
import {
  VIEW_INITIAL, applyFitZoom, currentFitZoom, mergeView, resizeCanvas,
  setComparePosition as setComparePositionState, setComparing as setComparingState,
  setDisplaySpace as setDisplaySpaceState, setSoftProofState, showOriginal,
  type SoftProofState, type ViewSliceState, type ViewState,
} from './view';
import { cameraParams, enlargerParams as filmEnlargerParams, pairFocus as filmPairFocus, shownAdjustments, shownDecode } from './film';
import { IMPORT_PREVIEW_LONG_EDGE, IMPORT_PREVIEW_MAX_BYTES, renderScheduler } from './renderScheduler';
import { createFilmActions, type FilmActions } from './filmActions';
import { CLIPBOARD_INITIAL, createClipboardActions, type ClipboardActions, type ClipboardState } from './clipboard';
import { applyPagePatch, PAGES_INITIAL, type PagePatch, type PagesState } from './pages';
import { changeCropGate, createGeometryActions, startCrop, stepCrop, toolGeometry, type CropDraft, type GeometryActions } from './geometry';
import { createPairController, type PairController } from './pairController';
import { createAdjustmentActions, type AdjustmentActions } from './adjustments';
import { createMaskActions, hasDrawableMask, MASK_INITIAL, type MaskState } from './masks';
import { createSidecarPersistence, sidecarContent } from './sidecarPersistence';
import { createEditorFailures } from './editorFailures';
import { createSessionRuntime, effectiveNoFilm, printViewport, profileRefKey, profileRefs, shouldMapOutputGamut, type PrintOptions, type RenderSyncState } from './sessionRuntime';
export { effectiveNoFilm };
import { createHostLifecycle } from './hostLifecycle';
import { FrameNavigation, elapsed } from './frameNavigation';
import { createFrameOpenLifecycle, createReviewGuard, readFrameDraft } from './frameOpen';
import { matchesPreviewRevision, readEditSnapshot, readPreviewSnapshot } from './editSnapshot';
import { createAutoSolve } from './autoSolve';
import { createLatitudeActions, LATITUDE_INITIAL, type LatitudeState } from './latitude';
import type { BuiltinPreset } from '@shared/presets';
import { hasCuratedLook } from '@shared/filmLook';
import { createHistoryActions, markUndoBoundary, resetUndoCoalescing, type HistoryActions, type UndoEntry } from './history';
import { finishRender, recordDecode } from './telemetry';
export { cameraParams, shownAdjustments, shownDecode };
import { registerOpenCollectionHandler } from '../app/openCollection';
import { readForEditor, registerSelectionReader } from '../app/selection';

export type Tool = 'select' | 'hand' | 'crop' | 'neutral' | 'layer2-neutral';

/** Crop ▸ Auto level. The canvas owns the pixels and only has the uncropped
 * frame while the crop tool's view is up, so the panel files a request and the
 * canvas answers it. Transient UI state: never written to the sidecar. */
export type AutoLevelStatus =
  | { phase: 'idle' }
  | { phase: 'pending'; request: number }
  | { phase: 'done'; request: number; angle: number; confidence: number; kind: 'horizontal' | 'vertical' | null }
  | { phase: 'level'; request: number; angle: number; confidence: number; kind: 'horizontal' | 'vertical' | null }
  | { phase: 'failed'; request: number; reason: string };

/** Under this the frame is left alone: straightening a tenth of a degree only
 * shrinks the crop. */
export const AUTO_LEVEL_LEVEL_DEG = 0.15;

export type { UndoEntry } from './history';

export type { LatitudeState } from './latitude';
export type { SoftProofState } from './view';

export interface SessionState extends ViewSliceState, ClipboardState, PagesState, MaskState, RetouchState {
  // host
  hostState: HostState;
  hello: HelloResult | null;
  gate: FeatureGate;
  unsupported: string[];
  catalog: StockCatalog;
  segmentationModelInstalled: boolean;
  inpaintFastModelInstalled: boolean;
  inpaintSmartModelInstalled: boolean;
  // library
  folder: string | null;
  frames: FileEntry[];
  selection: string | null;
  picked: string[];
  savedGeometry: Record<string, Geometry>;
  thumbVersion: number;
  // the open frame
  sidecar: Sidecar;
  pair: HalfFramePair | null;
  pairInfo: PairInfo | null;
  pairLayer: PairLayer;
  pairPlacing: boolean;
  engineSession: string | null;
  nativeSize: { width: number; height: number } | null;
  /** A camera preview or a staged RAW decode cannot define a 1:1 view. */
  nativeSizePending: boolean;
  metadata: FileMetadata | null;
  /** The open frame's kind as the host decoded it (`raw`, `tiff`, …); null until it lands. */
  frameKind: string | null;
  /** Non-RAW input colour profile provenance reported by the host (`embedded-icc`, `assumed-linear-prophoto`, etc.). */
  inputProfile: InputProfileInfo | null;
  /** A decode-setting change (white balance) is being re-decoded. */
  redecoding: boolean;
  imageVersion: number;
  badge: Tier | null;
  /** Pinned pack versions this frame names but the disk no longer has. */
  stalePacks: PackRef[];
  developing: boolean;
  /** True while the host is running first-time AI subject segmentation for the active frame/geometry. */
  subjectDetecting: boolean;
  status: string;
  /** The last Layer 2 neutral pick's outcome, kept under its button: the
   * status bar clears on the next view render, this note does not. */
  layer2NeutralNote: string;
  lastError: string | null;
  /** A sidecar write is in flight (the status bar dot shows it). */
  savingEdits: boolean;
  /** When the current photo's edits were last written to disk. */
  lastSavedAt: number | null;
  /** Disk edits never silently replace unsaved edits in the current editor. */
  externalEditConflict: boolean;
  latitude: LatitudeState;
  exposureReadings: { key: string; ev: number }[];
  // view
  tool: Tool;
  /** In-memory composition and its private undo history. */
  cropSnapshot: CropDraft | null;
  /** Crop ▸ Auto level requests, answered by the canvas (see AutoLevelStatus). */
  autoLevelRequest: number;
  autoLevelStatus: AutoLevelStatus;
  /** Actual WebGL limit; null until the canvas has created its context. */
  maxTextureSize: number | null;
  // edits
  undo: UndoEntry[];
  redo: UndoEntry[];
}

const INITIAL: SessionState = {
  hostState: { phase: 'starting' },
  hello: null,
  gate: ALL_FEATURES,
  unsupported: [],
  catalog: EMPTY_CATALOG,
  segmentationModelInstalled: false,
  inpaintFastModelInstalled: false,
  inpaintSmartModelInstalled: false,
  folder: null,
  frames: [],
  selection: null,
  picked: [],
  savedGeometry: {},
  thumbVersion: 0,
  sidecar: newSidecar(),
  pair: null,
  pairInfo: null,
  pairLayer: 'film',
  pairPlacing: false,
  engineSession: null,
  nativeSize: null,
  nativeSizePending: false,
  metadata: null,
  frameKind: null,
  inputProfile: null,
  redecoding: false,
  imageVersion: 0,
  badge: null,
  stalePacks: [],
  developing: false,
  subjectDetecting: false,
  status: '',
  layer2NeutralNote: '',
  lastError: null,
  savingEdits: false,
  lastSavedAt: null,
  externalEditConflict: false,
  ...LATITUDE_INITIAL,
  exposureReadings: [],
  ...MASK_INITIAL,
  tool: 'select',
  cropSnapshot: null,
  autoLevelRequest: 0,
  autoLevelStatus: { phase: 'idle' },
  ...VIEW_INITIAL,
  maxTextureSize: null,
  undo: [],
  redo: [],
  ...CLIPBOARD_INITIAL,
  ...PAGES_INITIAL,
  ...RETOUCH_INITIAL,
};

export const sessionStore = createStore<SessionState>(() => INITIAL);
export const useSession = <T>(sel: (s: SessionState) => T): T => useStore(sessionStore, sel);

export function useFrameInstant() {
  const overrides = useSession((s) => s.sidecar.instant);
  const settings = useSettings((s) => s);
  return instantAppearanceFor(overrides, settings);
}
/** The crop panel's auto-level caption. */
export const useAutoLevelStatus = (): AutoLevelStatus => useSession((s) => s.autoLevelStatus);
const get = () => sessionStore.getState();
const set = (p: Partial<SessionState>) => sessionStore.setState(p);
const hostProcessVersions = (s: Pick<SessionState, 'hello'> = get()): readonly number[] =>
  s.hello?.process_versions ?? legacyProcessVersions;

const {
  clearLatitude, refreshLatitude, scheduleLatitudeRefresh, placementReady, currentPlacementWindow,
  resetScenePlacement, placeScene, resolvePendingPlacement, placementPending,
} = createLatitudeActions({
  get, set, wireParams, pushUndo, setParams, scheduleSave, scheduleDerivedSave, requestPrint,
  decodePending: () => renderScheduler.decodePending(),
  pairPending: () => renderScheduler.pairPending(),
  renderInFlight: () => renderScheduler.inFlight,
});
export { refreshLatitude, placementReady, currentPlacementWindow, resetScenePlacement, placeScene };

const { editShapeMask, editBrushMask, clearMaskEditing, setDodgeBrushErase } = createMaskActions({
  get,
  set: (patch) => {
    const leavingRetouch = !!(patch.shapeMaskId || patch.brushMaskId) && get().retouchActive;
    set(leavingRetouch ? { ...patch, retouchActive: false } : patch);
    if (leavingRetouch && !get().sidecar.noFilm && hostViews() && !get().batchExporting) {
      void requestPrint();
    }
  },
  selectTool: () => setTool('select'),
});
export { editShapeMask, editBrushMask, setDodgeBrushErase };

export function selectLocalMask(id: string | null) {
  set({ selectedMaskId: id });
}

export function toggleMaskOverlay() {
  const s = get();
  if (s.hello?.methods?.includes('mask_preview') && hasDrawableMask(s.sidecar.adjustments))
    set({ maskOverlay: !s.maskOverlay });
}

export function setMaskOverlayMode(mode: MaskState['maskOverlayMode']) {
  set({ maskOverlayMode: mode });
}

// Test bridge and panel switch: same gate as the `O` key, so an agent cannot
// leave the overlay on for a host that has no `mask_preview` or a photo with
// no local masks.
export function setMaskOverlay(enabled: boolean) {
  const s = get();
  if (!s.hello?.methods?.includes('mask_preview') || !hasDrawableMask(s.sidecar.adjustments)) {
    if (enabled) set({ maskOverlay: false });
    return;
  }
  if (s.maskOverlay !== enabled) set({ maskOverlay: enabled });
}

const {
  setRetouchActive,
  updateRetouchDraft,
  startRetouchDraftStroke,
  appendRetouchDraftPoint,
  commitRetouchDraftStroke,
  undoRetouchDraftStroke,
  clearRetouchDraft,
  setRetouchHighlight,
  applyRetouchDraft,
  cancelRetouch,
  regenerateRetouchOp,
  toggleRetouchOp,
  deleteRetouchOp,
  clearAllRetouchOps,
} = createRetouchActions({
  get,
  set,
  pushUndo: () => {
    resetUndoCoalescing(-Infinity);
    pushUndo();
  },
  scheduleSave,
  requestPrint: () => { void requestPrint(); },
  invalidateView: () => renderScheduler.invalidate(),
  clearMaskEditing,
  selectTool: () => setTool('select'),
  ensureFullEraseSource,
  onRetouchApplied: () => {
    appliedRetouch = get().sidecar.retouch;
    sessionRuntime.clearSubjectCache();
  },
  translateMessage: hostMessage,
});
export {
  setRetouchActive,
  updateRetouchDraft,
  startRetouchDraftStroke,
  appendRetouchDraftPoint,
  commitRetouchDraftStroke,
  undoRetouchDraftStroke,
  clearRetouchDraft,
  setRetouchHighlight,
  applyRetouchDraft,
  cancelRetouch,
  regenerateRetouchOp,
  toggleRetouchOp,
  deleteRetouchOp,
  clearAllRetouchOps,
};

let filmActionsCache: FilmActions | null = null;
function filmActions(): FilmActions {
  filmActionsCache ??= createFilmActions({
    get, set, pushUndo, scheduleSave,
    requestPrint: () => { void requestPrint(); },
    filmStageParams, derivedFilmFormat: derived, edgeTransition, resolveCurrentFilmEdge, discardModePreview,
    resetUndoCoalescing: () => resetUndoCoalescing(-Infinity),
    updatePair, cameraExposureBaseline,
  });
  return filmActionsCache;
}

let geometryActionsCache: GeometryActions | null = null;
function geometryActions(): GeometryActions {
  geometryActionsCache ??= createGeometryActions({
    get, set, pushUndo, scheduleSave,
    requestPrint: () => { void requestPrint(); },
    recomputeFilmFormat, resolveCurrentFilmEdge, hostViews,
    setTool,
  });
  return geometryActionsCache;
}

let pairActionsCache: PairController | null = null;
function pairActions(): PairController {
  pairActionsCache ??= createPairController({
    get, set, pushUndo, scheduleSave, scheduleDerivedSave, resolveCurrentFilmEdge,
    flushSave, newEditorSidecar, select, saveFrameOrder, setTool, noteError,
    scheduleLatitudeRefresh, closeEngineSession, hostProcessVersions,
    pairSourceSidecars, pendingPairDecodes,
    resetUndoCoalescing: () => resetUndoCoalescing(0),
    markStale: () => {
      renderScheduler.invalidate();
      renderScheduler.clearFull();
      renderScheduler.clearPair();
    },
    requestPrint: (defer) => {
      if (defer) renderScheduler.schedulePair(() => void requestPrint());
      else void requestPrint();
    },
  });
  return pairActionsCache;
}

let adjustmentActionsCache: AdjustmentActions | null = null;
function adjustments(): AdjustmentActions {
  adjustmentActionsCache ??= createAdjustmentActions({
    get, set, pushUndo, scheduleSave, hostViews, scheduleLocalFull: () => sessionRuntime.scheduleLocalFull(),
    requestPrint: (opts) => { void requestPrint(opts); },
    updatePair,
  });
  return adjustmentActionsCache;
}

let historyActionsCache: HistoryActions | null = null;
function historyActions(): HistoryActions {
  historyActionsCache ??= createHistoryActions({
    get, set, restore, snapshot: historySnapshot,
    status: (text) => set({ status: text }),
  });
  return historyActionsCache;
}

// ------------------------------------------------------------ preview queue

const pendingPairDecodes = new Map<string, DecodeSettings>();
const frameOpen = createFrameOpenLifecycle();
function beginFrame() {
  cancelSolve();
  cancelNavigationRequests();
  return frameOpen.begin();
}
const navigation = new FrameNavigation();
export const getNavigationTrace = () => ({
  ...navigation.snapshot(), fullSource: !!get().engineSession && !get().nativeSizePending,
});

function clearNavigation() {
  const gen = beginFrame();
  navigation.clear();
  importPreviews.setCurrent(null);
  return gen;
}

function currentFrame(path: string, generation: number) {
  return generation === frameOpen.current && get().selection === path;
}
const cameraDescriptor = (path: string): DisplayCacheDescriptor => ({ kind: 'original', sources: [path],
  configuration: { version: 1, embeddedCameraPreview: true, longEdge: IMPORT_PREVIEW_LONG_EDGE, display: 'srgb', format: 'rgba8' } });

/** Import previews never open an engine session or fall back to RAW decode. */
export const importPreviews = renderScheduler.createImportPreviewQueue(async ({ path }, signal) => {
  if (!get().hello?.thumbnail_options?.includes('embedded-only')) return 'skipped';
  const key = await displayCacheKey(cameraDescriptor(path));
  if (signal.aborted) return;
  if (!key) return 'skipped'; // Persistent prebuilding requires the native file-identity key.
  const paths = get().frames.map((f) => f.path), index = paths.indexOf(get().selection ?? '');
  const near = Math.abs(paths.indexOf(path) - index) <= 1;
  // Neighbour film pictures are display-only too; prime at most two, never
  // decode a second RAW or create another GPU session for prefetching. Prefer
  // an existing full picture before letting its camera JPEG consume RAM too.
  let fullReady = false;
  if (near && !signal.aborted) {
    const raw = path === get().selection ? null : await platform().sidecarLoad(path).catch(() => null);
    const sidecar = path === get().selection ? get().sidecar : raw ? filmStageSidecar(decodeSidecar(raw)) : null;
    if (sidecar?.params.filmEdge.seeded && !signal.aborted) {
      const snapshot = { ...get(), selection: path, pair: null, sidecar, tool: 'select' as const, cropSnapshot: null, view: { ...get().view, fit: true } };
      const desc = cachedDisplayDescriptor('print', snapshot);
      if (desc) {
        const printKey = await displayCacheKey(desc);
        if (!signal.aborted) {
          forgetDisplayMemoryCache(key);
          fullReady = !!await readDisplayCache(printKey);
        }
      }
    }
  }
  if (signal.aborted) return;
  const retain = near && !fullReady;
  const found = await readDisplayCache(key, { retain });
  if (signal.aborted) return;
  if (!found) {
    const image = await hostPort().thumbnail(path, IMPORT_PREVIEW_LONG_EDGE, true);
    if (signal.aborted) return;
    // Do not retain or write a result outside the requested output budget.
    if (image.format !== 'rgba8' || image.width > IMPORT_PREVIEW_LONG_EDGE || image.height > IMPORT_PREVIEW_LONG_EDGE
      || image.data.byteLength > IMPORT_PREVIEW_MAX_BYTES) return 'skipped';
    if (!await writeDisplayCache(key, image, { retain, category: 'camera' })) return 'skipped';
  }
});
function foregroundWork() {
  renderScheduler.foregroundWork();
  thumbs.setPaused?.(true);
}
let previewLibraryVisible = false;

/** The Library keeps the selected editor frame alive. Visibility, not an
 * empty selection, is what makes the shared host available for this queue. */
export function setPreviewLibraryVisible(visible: boolean) {
  if (visible === previewLibraryVisible) return;
  previewLibraryVisible = visible;
  if (!visible) {
    foregroundWork();
    // Don't replay an old success banner on the next visit. Leave incomplete
    // or paused work intact so it can resume with the same progress.
    const { total, completed } = importPreviews.getSnapshot();
    if (total > 0 && completed === total) importPreviews.cancel();
  }
  resumePreviewsWhenIdle();
}

let prefetchGeneration = 0;
let prefetchDirection = 1;
let lastPrefetchSignature: string | null = null;

function cancelAdjacentPrefetch() {
  prefetchGeneration++;
  lastPrefetchSignature = null;
}

async function scheduleAdjacentPrefetch() {
  const s = get();
  const port = hostPort();
  if (!port.prefetch || (!s.hello?.prefetch && !s.hello?.methods?.includes('prefetch'))) return;
  if (s.batchExporting || s.developing || s.redecoding || s.exportOpen || !s.selection || s.frames.length < 2) return;
  const idx = s.frames.findIndex((f) => f.path === s.selection);
  if (idx < 0) return;
  const step = navigationV2(s.hello) ? prefetchDirection : 1;
  const candidatePaths = [s.frames[idx + step]?.path, s.frames[idx - step]?.path]
    .filter((p): p is string => !!p && p !== s.selection && !isPairPath(p));
  const uniquePaths = Array.from(new Set(candidatePaths));
  if (!uniquePaths.length) return;
  const sel = s.selection;
  const gen = ++prefetchGeneration;
  const items: { path: string; decode?: object | null }[] = [];
  for (const p of uniquePaths) {
    const raw = await platform().sidecarLoad(p).catch(() => undefined);
    if (gen !== prefetchGeneration || get().selection !== sel || get().batchExporting) return;
    if (raw === undefined) continue; // Never decode a broken recipe with new-photo defaults.
    const sc = raw ? decodeSidecar(raw) : newSidecar();
    const decode = decodeWire(sc.decode, isRawPath(p));
    items.push(decode ? { path: p, decode } : { path: p });
  }
  const signature = `${sel}|${JSON.stringify(items)}`;
  if (signature === lastPrefetchSignature) return;
  lastPrefetchSignature = signature;
  await port.prefetch(items).catch(() => {});
}

function resumePreviewsWhenIdle() {
  // The visible filmstrip can resume after an edit settles. Only the bulk
  // camera-preview prebuild must wait for the Library.
  renderScheduler.resumePreviewsWhenIdle(() => {
    const s = get();
    return !s.developing && !s.redecoding && !s.batchExporting
      && !s.exportOpen && !originalInFlight && s.hostState.phase === 'ready';
  }, () => {
    thumbs.setPaused?.(false);
    if (!lastPrefetchSignature) void scheduleAdjacentPrefetch();
  }, () => previewLibraryVisible);
}
function queueImportPreviews() {
  const s = get();
  if (!s.hello?.thumbnail_options?.includes('embedded-only') || !s.frames.length) {
    importPreviews.cancel();
    return;
  }
  const frames = s.frames;
  importPreviews.planWhenIdle(async (signal) => {
    const raw = frames.filter((f) => isRawPath(f.path));
    const missing = [];
    // Bounded native calls keep foreground opens responsive. A probe only
    // excludes hits; each miss is re-keyed by the runner before extraction.
    for (let i = 0; i < raw.length; i += 64) {
      const batch = raw.slice(i, i + 64);
      const hits = await probeCameraPreviews(batch.map((f) => cameraDescriptor(f.path)));
      if (signal.aborted || !hits) return [];
      for (const [j, f] of batch.entries()) {
        if (!hits[j]) missing.push({ path: f.path, key: JSON.stringify([f.path, f.size, f.mtime_ms]) });
      }
    }
    return missing;
  }, s.selection);
}
let agentRevision: string | undefined;
let agentPolling = false;
let agentPollTimer: ReturnType<typeof setInterval> | null = null;
let pendingExternalPaths = new Set<string>();
const pairSourceSidecars = new Map<string, Sidecar>();
let originalInFlight = false;
let lastOriginalKey: string | null = null;
let neutralPairSide: PairSide | null = null;
let neutralPreviousOriginal: boolean | null = null;
/** Record only the texture actually used by this draw, never the badge. */
export function notePreviewDrawn(showingPrint = true, nativePrint = false, drawn = frameImages.print) {
  const image = showingPrint ? drawn : frameImages.original;
  const s = get();
  notePrintDrawn(showingPrint && !originalVisible(s) ? drawn : null);
  if (!image) return;
  if (showingPrint) finishRender(image, 'presented');
  if (navigation.active?.path !== s.selection) return;
  navigation.draw(image, nativePrint && showingPrint && !s.view.fit && s.view.zoom === 1
    && navigation.active.session === s.engineSession && !s.redecoding && (detailFor(frameImages.print)?.image === image || viewLongEdge(s) === 0));
}

const editorFailures = createEditorFailures();
function noteError(op: string, e: unknown, retry?: 'save' | 'live' | 'full') {
  const msg = e instanceof HostCallError ? `${hostMessage(e.message)} (${e.code})` : e instanceof Error ? hostMessage(e.message) : String(e);
  platform().log('error', `${op}: ${msg}`);
  const issue = { lastError: `${op}: ${msg}`, status: t('session.failed', { op, msg }) };
  if (retry) editorFailures.record(retry, get(), issue);
  set(issue);
}

function wireParams(p: FilmParams) {
  return previewParams(get(), p);
}

export function hostViews(): boolean { return !!get().hello?.methods?.includes('render_view'); }

function originalVisible(s: Pick<SessionState, 'showingOriginal' | 'comparing' | 'tool'>): boolean {
  return s.showingOriginal || s.comparing || s.tool === 'crop' || s.tool === 'neutral';
}

let activeRetouchSync: { session: string; progressId: string } | null = null;
// Undefined is an unpatched source. Null means replay is pending or failed.
let appliedRetouch: Sidecar['retouch'] | null;
function cancelActiveRetouchSync(): void {
  const prev = activeRetouchSync;
  if (!prev) return;
  activeRetouchSync = null;
  void Promise.resolve(hostPort().cancel?.(prev.session, prev.progressId)).catch(() => {});
}

async function syncRetouchWithCancel(session: string, ops: Sidecar['retouch']) {
  cancelActiveRetouchSync();
  const progressId = `retouch-sync-${Date.now()}-${Math.floor(Math.random() * 1e6)}`;
  const token = { session, progressId };
  activeRetouchSync = token;
  appliedRetouch = null;
  try {
    const result = await hostPort().retouchSync?.(session, wireRetouchOps(ops), progressId);
    if (activeRetouchSync === token && result) appliedRetouch = ops;
    return result;
  } finally {
    if (activeRetouchSync === token) activeRetouchSync = null;
  }
}

function cacheDisplay(key: string | null, image: Parameters<typeof writeDisplayCache>[1], sourceSize: SessionState['nativeSize'], retain = true) {
  if (!key) return;
  // The film canvas may include an edge or an upstream source cut. Retain the
  // decoded source dimensions separately for editing before native open lands.
  const cachedImage = { ...image, cachedSourceSize: sourceSize };
  void writeDisplayCache(key, cachedImage, { retain, category: 'print' }).catch(() => {});
}
async function warmDisplayFromCache(path: string, generation: number, cameraPending: boolean) {
  const s = get();
  await Promise.all((['print', 'original'] as const).map(async (kind) => {
    const descriptor = cachedDisplayDescriptor(kind, s); if (!descriptor) return;
    const stamp = JSON.stringify(descriptor);
    const read = async (d: DisplayCacheDescriptor, retain = true) => {
      const key = await displayCacheKey(d);
      return currentFrame(path, generation) ? readDisplayCache(key, { retain }) : null;
    };
    let image = await read(descriptor, kind === 'print');
    if (!currentFrame(path, generation)) return;
    let tier: 'full' | 'live' = 'full';
    if (!image && kind === 'print') {
      const live = cachedDisplayDescriptor(kind, s, 'live');
      if (live) image = await read(live);
      tier = 'live';
    }
    if (!image && kind === 'original' && !s.pair && !cameraPending)
      image = await read(cameraDescriptor(path), false);
    if (!image || generation !== frameOpen.current || get().selection !== path || JSON.stringify(cachedDisplayDescriptor(kind, get())) !== stamp) return;
    if (kind === 'print') {
      if (frameImages.print) return;
      frameImages.print = { ...image, tier, reprinted: false, ms: 0 };
      navigation.publish(frameImages.print, 'film-cache');
      const source = (image as typeof image & { cachedSourceSize?: SessionState['nativeSize'] }).cachedSourceSize;
      set({ imageVersion: get().imageVersion + 1, nativeSize: get().nativeSize ?? source ?? image.nativeSize ?? null,
        status: t('session.showingCachedPreviewWhileTheEngineOpens') });
    } else if (lastOriginalKey === null) {
      if (!frameImages.print) navigation.publish(image, 'source-cache');
      frameImages.original = image; set({ imageVersion: get().imageVersion + 1 });
    }
  }));
}

export function noteTextureLimit(maxTextureSize: number) {
  const before = viewLongEdge(get());
  if (get().maxTextureSize === maxTextureSize) return;
  set({ maxTextureSize });
  if (hostViews() && before !== viewLongEdge(get()) && !get().batchExporting) void requestPrint();
  if (originalVisible(get())) void refreshOriginal();
}

export function noteHdrOutput(hdrOutput: ViewSliceState['hdrOutput']) {
  if (get().hdrOutput !== hdrOutput) set({ hdrOutput });
}

export function noteHdrPreview(active: boolean) {
  if (get().hdrPreviewActive !== active) set({ hdrPreviewActive: active });
}

export function noteDisplaySpace(displaySpace: 'srgb' | 'display-p3') {
  if (get().displaySpace === displaySpace) return;
  setDisplaySpaceState(set, get, displaySpace);
  if (hostViews() && !get().batchExporting) void requestPrint();
  if (originalVisible(get()) || lastOriginalKey !== null) void refreshOriginal();
}

export function setSoftProof(patch: Partial<SoftProofState>) {
  if (!setSoftProofState(set, get, patch)) return;
  if (hostViews() && !get().batchExporting) void requestPrint();
}

export function toggleSoftProof() {
  setSoftProof({ enabled: !get().softProof.enabled });
}

/**
 * As Shot keeps the camera's pair in the sidecar too, once a decode reported
 * it (the Mac does the same when the decode lands). Derived: no undo step.
 */
function noteAsShot() {
  const s = get();
  const shot = s.metadata?.as_shot;
  const d = s.sidecar.decode;
  if (!shot || modeOf(d) !== 'As Shot') return;
  if (d.temperature === shot.temperature_k && d.tint === shot.tint) return;
  set({ sidecar: { ...s.sidecar, decode: { ...d, temperature: shot.temperature_k, tint: shot.tint } } });
  scheduleDerivedSave();
}

async function resolveProfileRoots(refs: PackRef[]) {
  const roots: string[] = [];
  const missing: PackRef[] = [];
  for (const ref of refs) {
    const [root] = await packPort().profileRoots([ref]);
    if (root) roots.push(root);
    else missing.push(ref);
  }
  return { roots, missing };
}

function reportStaleProfiles(stale: PackRef[]) {
  set({ stalePacks: stale, status: t('session.thePinnedContentPackVersionIsUnavailable', { value: packLabel(stale) }) });
}

const renderSync: RenderSyncState = {
  sentParams: null, sentPair: null, configuredProfileRefKey: '', pendingFullDecode: null,
};

const sessionRuntime = createSessionRuntime({
  get, getForView: () => stateForView(get()), set, sync: renderSync, hostViews, hostProcessVersions, viewLongEdge, viewFormatFor, previewEdge,
  cameraDescriptor, cachedDisplayDescriptor, cacheDisplay, wireParams, resolveProfileRoots, reportStaleProfiles,
  foregroundWork, resumePreviewsWhenIdle, flushSave, resolveCurrentFilmEdge, adoptPairMeterReadings,
  refreshOriginal: () => {
    lastOriginalKey = null;
    void refreshOriginal();
  },
  notePrintCommitted(sid, image) {
    navigation.engine(sid, image, image.ms, get().displaySpace, !get().nativeSizePending);
    commitPrint(image, sid, get().selection);
    return editorFailures.recover(image.tier === 'full' ? 'full' : 'live', get());
  },
  notePairExposure, noteError, refreshExposureReading, resolvePendingPlacement,
  upgradeDecode: () => { void redecodeNow('full-resolution'); },
  refreshThumb, scheduleLatitudeRefresh,
});

export function canQuickExportCurrent(): boolean {
  const s = get();
  return !navigation.pending && !linearGradeActive() && !s.retouchBusy &&
    effectiveNoFilm(s) === (!s.pair && s.sidecar.noFilm) && canConfirmPrint(s, sentDecode, appliedRetouch);
}

export function currentStyleBaseline() {
  const s = get();
  if (!s.selection) return null;
  return hasPendingEdits() ? sidecarContent(encodeSidecar(s.sidecar)) : sidecarPersistence.documentContent(s.selection);
}

export function pinCurrentPhoto(source: boolean): boolean {
  const s = get(), frame = frameImages.print;
  if (!s.selection || !canEditPhotoVariants(s) || s.tool !== 'select' || navigation.pending ||
      !frame || !isCurrentPrint(frame, s) ||
      s.badge !== 'full' || renderScheduler.decodePending() || s.nativeSizePending ||
      s.exportOpen || s.softProof.enabled || s.stalePacks.length || s.lastError) return false;
  const baseline = currentStyleBaseline();
  if (baseline === null) return false;
  pinPhoto(s.selection, frame, s.sidecar, s, source, baseline, hasPendingEdits(),
    source ? sidecarPersistence.observePendingSave() : undefined);
  return true;
}

export function requestPrint(opts?: PrintOptions, scheduledAt?: number): Promise<void> {
  return sessionRuntime.requestPrint(opts, scheduledAt);
}

/** PACKS.md §10.4: the instant card's border belongs to the frame. */
export function setFrameBorder(border: string): void {
  const s = get();
  if (!s.selection || s.batchExporting) return;
  const style = instantPaperStyle(border);
  if (style.id !== border) return;
  const packs = { ...(s.sidecar.packs ?? {}) };
  if (style.pack) packs.border = style.pack;
  else delete packs.border;
  set({ sidecar: { ...s.sidecar, border, packs } });
  scheduleSave();
}

/** Save the card appearance with the frame so previews and exports share the same values. */
export function setFrameInstant(patch: InstantOverrides, selection = get().selection): void {
  const s = get();
  if (!selection || s.selection !== selection || s.pair || s.batchExporting || isFutureSchemaSidecar(s.sidecar)
    || hasUnsupportedProcessVersion(s.sidecar, hostProcessVersions(s))) return;
  const current = instantAppearanceFor(s.sidecar.instant, settingsStore.getState());
  const instant = { ...current, ...patch, captionFields: { ...current.captionFields, ...patch.captionFields } };
  if (jsonEqual(current, instant)) return;
  set({ sidecar: { ...s.sidecar, instant } });
  scheduleSave();
}

/** Persist which packaged edit was applied, even if its values were identical. */
export function setPresetPackRef(ref: PackRef): void {
  const s = get();
  if (!s.selection || s.batchExporting || jsonEqual(s.sidecar.packs?.preset, ref)) return;
  set({ sidecar: { ...s.sidecar, packs: { ...(s.sidecar.packs ?? {}), preset: ref } } });
  scheduleSave();
}

/** PACKS.md §10.3: moving a frame to the active version is a click, not a fallback. */
export async function relinkPacks(): Promise<void> {
  const s = get();
  if (!s.selection || s.batchExporting) return;
  const stale = s.stalePacks;
  const packs = { ...(s.sidecar.packs ?? {}) };
  const replacement = activeReplacementBorder(s.sidecar.border, packs.border);
  if (replacement) packs.border = replacement;
  let profileRelinked = false;
  for (const ref of stale) {
    for (const kind of ['film', 'print'] as const) {
      if (packs[kind]?.id !== ref.id || packs[kind].version !== ref.version) continue;
      const stockId = kind === 'film' ? s.sidecar.params.filmStock : s.sidecar.params.printStock;
      const active = s.catalog.stock(stockId)?.pack;
      if (active?.id === ref.id) {
        packs[kind] = active;
        profileRelinked = true;
      }
    }
  }
  if ((profileRelinked && s.cropSnapshot) || JSON.stringify(packs) === JSON.stringify(s.sidecar.packs)) return;
  set({ sidecar: { ...s.sidecar, packs } });
  scheduleSave();
  if (!await flushSave()) return;
  // A profile might have blocked Develop. A border-only relink just changes
  // the card and must not throw away the developed photograph.
  if (profileRelinked && get().selection === s.selection) await select(s.selection, { externalReload: true });
}

export function commitAdjustments(): void {
  sessionRuntime.commitAdjustments();
}

interface LinearViewportRequest {
  readonly session: string;
  readonly options: RenderViewOptions;
  current(): boolean;
}

type DrawLinearGrade = (adjustments: Adjustments, inputAt: number) => boolean;
type ReadHighlights = () => Promise<{ peakLinear: number; aboveWhite: number; allAboveWhite: number; pixels: number }>;
let linearViewport: {
  request: LinearViewportRequest;
  draw: DrawLinearGrade;
  sample: () => Promise<HostImage>;
  highlights?: ReadHighlights;
} | undefined;
let linearGesture: typeof linearViewport;
type LinearDraftSample = { session: string; options: RenderViewOptions; image: Promise<HostImage> };
let sampleOnLinearCommit: ((sample: LinearDraftSample) => void) | undefined;

// Use the same eligibility checks for the preview and its menu explanation.
function linearViewportBlocker(s: SessionState) {
  if (s.softProof.enabled) return 'Proof';
  if (s.showingOriginal || s.comparing) return 'Original';
  if (s.tool === 'crop') return 'Crop';
  if (s.retouchActive) return 'Retouch';
  if (s.pair) return 'Pair';
  if (s.batchExporting || s.exportOpen) return 'Export';
  if (!s.view.fit) return 'Fit';
  if (s.redecoding || !s.engineSession) return 'Waiting';
  const versions = hostProcessVersions(s);
  if (hasUnsupportedProcessVersion(s.sidecar, versions)) return 'Unsupported';
  if (renderProcessVersion(s.sidecar, versions) !== LINEAR_PROCESS_VERSION) return 'Process';
  const methods = s.hello?.methods;
  if (!methods?.includes('render_linear_print') || !methods.includes('prepare_linear_view')) return 'Unsupported';
  return null;
}

function linearViewportEligible(s: SessionState): boolean {
  return !!frameImages.print && !linearViewportBlocker(s);
}

export function hdrPreviewStatus(s: SessionState) {
  if (s.hdrPreviewActive) return 'Active';
  if (!s.selection) return 'NoPhoto';
  const blocker = linearViewportBlocker(s);
  if (blocker) return blocker;
  if (s.hdrOutput === 'sdr') return 'Display';
  if (s.hdrOutput === 'standardCanvas') return 'Canvas';
  return 'Waiting';
}

export function linearViewportRequest(): LinearViewportRequest | null {
  const s = get();
  const sid = s.engineSession;
  if (!sid || !linearViewportEligible(s)) return null;
  const gen = renderScheduler.current;
  const frame = frameImages.print;
  const bypassFilm = effectiveNoFilm(s);
  const edge = Math.min(previewEdge(), Math.max(640, Math.max(s.canvasPx.width, s.canvasPx.height) || 1280));
  return {
    session: sid,
    options: {
      adjustments: s.sidecar.adjustments,
      process_version: 2,
      no_film: bypassFilm,
      geometry: canvasGeometryFor(s.sidecar.params, s.sidecar.geometry, s.gate, bypassFilm),
      source_geometry: sourceGeometryFor(s.sidecar.params, s.sidecar.geometry, s.gate, bypassFilm) ?? GEOMETRY_DEFAULT,
      display: s.displaySpace,
      generation: gen,
      long_edge: edge,
    },
    current: () => {
      const current = get();
      return current.engineSession === sid && current.displaySpace === s.displaySpace &&
        current.sidecar.adjustments === s.sidecar.adjustments && current.sidecar.geometry === s.sidecar.geometry &&
        current.sidecar.params === s.sidecar.params && current.sidecar.decode === s.sidecar.decode &&
        frameImages.print === frame && renderScheduler.isCurrent(gen) && linearViewportEligible(current);
    },
  };
}

export function registerLinearViewport(request: LinearViewportRequest, draw: DrawLinearGrade,
                                       sample: () => Promise<HostImage>, highlights?: ReadHighlights): () => void {
  const entry = { request, draw, sample, highlights };
  linearViewport = entry;
  return () => { if (linearViewport === entry) linearViewport = undefined; };
}

/** Explicit menu or verification request only. Never sample during a slider gesture. */
export async function measureLinearHighlights() {
  const entry = linearViewport;
  if (!entry?.highlights || !get().hdrPreviewActive || !entry.request.current() || linearGesture) throw new Error('No settled HDR preview');
  const result = await entry.highlights();
  if (entry !== linearViewport || !get().hdrPreviewActive || !entry.request.current() || linearGesture) throw new Error('HDR preview changed');
  return result;
}

/** Arm one readback for the opt-in verification bridge. */
export function sampleNextLinearCommit(receive: (sample: LinearDraftSample) => void): void {
  if (!linearGesture?.request.current()) throw new Error('There is no current linear viewport gesture');
  if (linearGesture.highlights) throw new Error('SDR host parity requires a standard linear preview');
  sampleOnLinearCommit = receive;
}

export function linearGradeActive(): boolean {
  return !!linearGesture?.request.current();
}

export function previewLinearAdjustment(update: (a: Adjustments) => Adjustments, inputAt: number): boolean {
  const viewport = linearViewport;
  if (!viewport?.request.current() || renderScheduler.inFlight || originalInFlight ||
      renderScheduler.decodePending() || (linearGesture && linearGesture !== viewport)) return false;
  if (!viewport.draw(update(get().sidecar.adjustments), inputAt)) return false;
  if (!linearGesture) {
    foregroundWork();
    renderScheduler.clearFull();
    renderScheduler.clearZoomDetail();
    renderScheduler.clearLocalFull();
  }
  linearGesture = viewport;
  return true;
}

/** Keep the last pointer position in the control while this PV1 frame is
 * rendering. A different edit or session must never receive that position. */
export function gradeDragGuard() {
  const s = get();
  if (!shouldMapOutputGamut(s, renderProcessVersion(s.sidecar, hostProcessVersions(s)), effectiveNoFilm(s))) return;
  const { engineSession, selection, sidecar, tool, displaySpace, undo } = s;
  const generation = frameOpen.current;
  return (): 'stale' | 'busy' | 'ready' => {
    const now = get();
    const next = now.sidecar;
    if (!engineSession || generation !== frameOpen.current || navigation.pending || now.externalEditConflict ||
        now.engineSession !== engineSession || now.selection !== selection || now.tool !== tool ||
        now.batchExporting || now.exportOpen || now.redecoding || now.retouchActive || now.pair ||
        now.softProof.enabled || now.displaySpace !== displaySpace || next.noFilm !== sidecar.noFilm ||
        next.document?.activeVariantId !== sidecar.document?.activeVariantId || now.undo !== undo ||
        next.processVersion !== sidecar.processVersion || next.params !== sidecar.params ||
        next.geometry !== sidecar.geometry || next.decode !== sidecar.decode ||
        next.adjustments !== sidecar.adjustments) return 'stale';
    return renderScheduler.localEditActive && renderScheduler.inFlight ? 'busy' : 'ready';
  };
}

export function commitLinearAdjustment(update: (a: Adjustments) => Adjustments): void {
  const gesture = linearGesture;
  const receiver = sampleOnLinearCommit;
  linearGesture = undefined;
  sampleOnLinearCommit = undefined;
  if (!gesture) {
    commitAdjustments();
    return;
  }
  if (!gesture.request.current()) {
    commitAdjustments();
    resumePreviewsWhenIdle();
    return;
  }
  // The slider created its undo boundary at pointer-down. Freeze only the
  // released value, then confirm it on the host at the draft's target size.
  setAdjustments(update, { coalesce: true, longEdge: gesture.request.options.long_edge });
  if (receiver) receiver({ session: gesture.request.session, options: gesture.request.options, image: gesture.sample() });
  resumePreviewsWhenIdle();
}

/** Compare a proposed grade on the active GPU print without committing a slider. */
export async function previewLiveGrade(adjustments: Adjustments) {
  const s = get();
  if (!s.engineSession || !canEditPhotoVariants(s) || !hostViews()) throw new Error('Editor not ready');
  const bypass = effectiveNoFilm(s);
  return hostPort().renderView(s.engineSession, frameImages.print?.tier ?? 'preview', {
    process_version: renderProcessVersion(s.sidecar, hostProcessVersions(s)),
    no_film: bypass, cache_display_frame: false, adjustments,
    geometry: canvasGeometryFor(s.sidecar.params, s.sidecar.geometry, s.gate, bypass),
    source_geometry: sourceGeometryFor(s.sidecar.params, s.sidecar.geometry, s.gate, bypass) ?? GEOMETRY_DEFAULT,
    display: 'srgb', generation: renderScheduler.current, long_edge: 640, format: 'rgba8',
  });
}

async function refreshThumb() {
  const s = get();
  if (navigation.pending || !s.selection || !frameImages.print) return;
  const gen = renderScheduler.current;
  try {
    // The filmstrip expects the WHOLE photograph so it can apply orientation
    // and the crop mask once. A displayed render_view has already baked them.
    // Request a small uncropped view from the same GPU print cache instead of
    // copying/encoding a full-resolution image in the browser.
    const img = hostViews() && s.engineSession ? await hostPort().renderView(s.engineSession, frameImages.print.tier, {
      process_version: renderProcessVersion(s.sidecar, hostProcessVersions(s)),
      cache_display_frame: false,
      ...(s.sidecar.noFilm ? { no_film: true } : {}),
      adjustments: s.sidecar.adjustments, geometry: GEOMETRY_DEFAULT,
      source_geometry: sourceGeometryFor(s.sidecar.params, s.sidecar.geometry, s.gate, s.sidecar.noFilm) ?? GEOMETRY_DEFAULT,
      display: 'srgb', generation: gen, long_edge: THUMB_EDGE, format: 'rgba8',
    }) : frameImages.print;
    if (gen !== renderScheduler.current || get().selection !== s.selection) return;
    const url = await makeThumbFromPrint(img);
    if (url && gen === renderScheduler.current && get().selection === s.selection) {
      thumbs.setPrint(s.selection, url, !!sourceGeometryFor(s.sidecar.params, s.sidecar.geometry, s.gate, s.sidecar.noFilm));
      set({ thumbVersion: get().thumbVersion + 1 });
    } else if (url) URL.revokeObjectURL(url);
  } catch {
    // Thumbnail refresh is best-effort; never fail or overwrite a completed full render.
  }
}

// -------------------------------------------------------------- persistence

const sidecarPersistence = createSidecarPersistence({
  get,
  set,
  canSave: (state) => !hasUnsupportedProcessVersion(state.sidecar, hostProcessVersions(state)),
  pendingPairDecodes,
  writePairDecode,
  noteError: (op, error) => noteError(op, error, 'save'),
  failures: editorFailures,
});

function scheduleDerivedSave() {
  sidecarPersistence.scheduleDerivedSave();
}

function scheduleSave() {
  sidecarPersistence.scheduleSave();
}

/** All callers wait on the same write, including edits made while it is in flight. */
export function flushSave(): Promise<boolean> {
  return sidecarPersistence.flushSave();
}

/** Ordinary navigation and clean shutdown have always kept the framing.
 * An autosave, export or background flush must never accept a draft. */
async function saveBeforeLeaving(expected = get().cropSnapshot): Promise<boolean> {
  // Resolving a dropped file, folder or sidecar can outlive the crop that
  // was visible when the user requested the switch.
  if (get().cropSnapshot && get().cropSnapshot !== expected) return false;
  if (get().tool === 'crop') applyCrop();
  return await flushSave() && !get().cropSnapshot;
}

const journalPath = (path: string) => /^[a-z]:[\\/]/i.test(path) ? path.replaceAll('\\', '/').toLowerCase() : path.replaceAll('\\', '/');
function currentHasExternalChange() {
  const s = get();
  return [s.selection, s.pair?.left?.path, s.pair?.right?.path].some((p) => p && pendingExternalPaths.has(journalPath(p)));
}

/** The journal is a notification only. Save safety comes from the revision
 * token carried by each Sidecar.raw snapshot, not from polling timing. */
export async function pollAgentChanges(): Promise<void> {
  if (agentPolling) return;
  agentPolling = true;
  try {
    const journal = await platform().agentChanges();
    if (agentRevision === undefined) { agentRevision = journal?.revision ?? ''; return; }
    if (journal && journal.revision !== agentRevision) {
      const pending = new Set(pendingExternalPaths);
      for (const path of journal.paths) pending.add(journalPath(path));
      const s = get(), generation = frameOpen.current;
      // The journal retains older paths. Another photo's write must not
      // invalidate the current undo stack or pause a still-current draft.
      const path = s.selection, receipt = s.sidecar.raw._spkRevision;
      const stamp = (receipt as { stamp?: unknown } | null)?.stamp;
      if (path && !s.pair && !isPairPath(path) && typeof stamp === 'string' && stamp.trim()
        && (journal.all || pending.has(journalPath(path)))) {
        if (sidecarPersistence.activeWrite) return;
        const disk = await readPreviewSnapshot(path).catch(() => null);
        // A local save can publish before its receipt arrives, or advance
        // the receipt after the read. Retry the whole notification at idle.
        if (sidecarPersistence.activeWrite || !matchesPreviewRevision(receipt, get().sidecar.raw._spkRevision)) return;
        if (disk && matchesPreviewRevision(disk.token, receipt)) pending.delete(journalPath(path));
        else pending.add(journalPath(path));
      } else if (journal.all && path) {
        // Without a single-photo receipt, compare the saved snapshots,
        // including both pair sources. A failed read cannot clear a warning.
        try {
          const baseline = sidecarPersistence.documentContent(path) ?? sidecarContent(encodeSidecar(s.sidecar));
          const raw = await platform().sidecarLoad(path);
          if (sidecarContent(raw) !== baseline) pending.add(journalPath(path));
          if (s.pair) {
            const diskPair = decodePair(await platform().pairLoad(path));
            if (!diskPair || JSON.stringify(encodePair(diskPair)) !== sidecarPersistence.pairContent(path)) pending.add(journalPath(path));
            for (const side of PAIR_SIDES) {
              const hole = s.pair[side]; if (!hole) continue;
              const source = pairSourceSidecars.get(hole.path);
              const disk = await platform().sidecarLoad(hole.path);
              if (!source || sidecarContent(disk) !== sidecarContent(encodeSidecar(source))) pending.add(journalPath(hole.path));
            }
          }
        } catch (e) {
          pending.add(journalPath(path));
          platform().log('warn', `external edits: ${String(e)}`);
        }
      }
      if (frameOpen.current !== generation || get().selection !== s.selection || get().frames !== s.frames) return;
      pendingExternalPaths = pending;
      agentRevision = journal.revision;
      const geometry = { ...get().savedGeometry };
      for (const frame of s.frames) {
        // Any source change can affect an unopened pair's thumbnail.
        if (!journal.all && !pendingExternalPaths.has(journalPath(frame.path)) && !isPairPath(frame.path)) continue;
        thumbs.invalidate(frame.path); delete geometry[frame.path];
        if (frame.path !== s.selection) void platform().sidecarLoad(frame.path).then((raw) => {
          if (get().selection !== frame.path && get().frames.some((f) => f.path === frame.path) && raw)
            set({ savedGeometry: { ...get().savedGeometry, [frame.path]: decodeSidecar(raw).geometry } });
        }).catch(() => {});
      }
      set({ savedGeometry: geometry, thumbVersion: get().thumbVersion + 1 });
    }
    if (!currentHasExternalChange()) return;
    const s = get();
    if (s.externalEditConflict) return;
    if (sidecarPersistence.hasPendingWrites) { sidecarPersistence.markExternalConflict(); return; }
    if (!s.selection || s.batchExporting || s.developing || s.redecoding || s.exportOpen || s.tool !== 'select'
      || s.pairPlacing || renderScheduler.inFlight || originalInFlight || renderScheduler.decodePending() || renderScheduler.pairPending() || placementPending()) return;
    await select(s.selection, { externalReload: true });
  } catch (e) {
    platform().log('warn', `external edits: ${String(e)}`);
  } finally { agentPolling = false; }
}

export async function reloadExternalEdits(): Promise<void> {
  const activeWrite = sidecarPersistence.activeWrite;
  if (activeWrite) await activeWrite;
  const s = get();
  if (!s.selection || s.batchExporting || s.developing || s.redecoding) return;
  if ((s.externalEditConflict || s.cropSnapshot) && !await platform().confirm(t('session.reloadExternalEdits'),
    t('session.reloadTheSavedVersionThisDiscardsThe'))) return;
  if (get().selection !== s.selection || get().sidecar !== s.sidecar || get().pair !== s.pair || get().cropSnapshot !== s.cropSnapshot) return;
  if (s.cropSnapshot) cancelCrop();
  sidecarPersistence.discardPendingWrites();
  await select(s.selection, { externalReload: true });
}

function pushUndo() {
  historyActions().pushUndo();
}

/**
 * A positive has no paper stage (`Session.applyFilmStageRule` on the Mac).
 * Keep the paper choice, and leave negatives alone: scanning a negative
 * without paper is an explicit option too. This is session policy, not an
 * engine restriction on experiments with positive-to-paper rendering.
 */
function filmStageParams(p: FilmParams): FilmParams {
  return normalizeStockPair(p, get().catalog);
}

/** Resolve metadata only for the currently opened source, never while loading
 * a new sidecar with the previous photo's metadata still in the store. */
function resolveCurrentFilmEdge() {
  const s = get();
  if (!s.nativeSize) return;
  let sc = s.sidecar;
  if (singleGate(s)) {
    // Only full dimensions can establish a new persistent crop. Keep the
    // original available even if the user switches photos before promotion.
    const fit = s.nativeSizePending ? stagedGateFramed : gateFramed;
    const geometry = fit(sc.geometry, sc.params.filmEdge, s.nativeSize);
    if (!jsonEqual(geometry, sc.geometry) && (!s.nativeSizePending || !sc.heldCrop))
      sc = { ...sc, geometry: s.nativeSizePending ? sc.geometry : geometry, heldCrop: sc.heldCrop ?? sc.geometry };
  }
  const params = s.pair ? resolvePairParams(sc.params, s.pair, s.pairInfo?.left?.metadata ?? s.metadata, s.pairInfo?.right?.metadata ?? null, s.catalog)
    : resolveFilmEdgeParams(sc.params, sc.geometry, s.metadata, s.catalog, s.nativeSize);
  if (!jsonEqual(params, sc.params)) sc = { ...sc, params };
  if (sc !== s.sidecar) { set({ sidecar: sc }); scheduleDerivedSave(); }
}

function edgeTransition(sc: Sidecar, next: FilmParams): Sidecar {
  const s = get(), was = edgeEffective(sc.params.filmEdge, s.gate), now = edgeEffective(next.filmEdge, s.gate);
  let geometry = sc.geometry, heldCrop = sc.heldCrop;
  if (next.filmEdge.cameraSeed !== sc.params.filmEdge.cameraSeed) settingsStore.getState().set('filmEdgeBodySeed', next.filmEdge.cameraSeed);
  if (s.pair) {
    if (s.pair.onStrip !== now) set({ pair: { ...s.pair, onStrip: now } });
    return { ...sc, params: { ...next, filmEdge: { ...next.filmEdge, format: '135_half', pair: true } }, geometry: GEOMETRY_DEFAULT, heldCrop: null };
  }
  if (!was && now) heldCrop = geometry;
  if (was && !now) {
    geometry = heldCrop ?? { ...geometry, lockedRatio: null };
    heldCrop = null;
    if (s.nativeSize && !s.nativeSizePending)
      next = { ...next, filmFormatMM: frameFilmFormat(next.filmSide, next.sideLengthMM, geometry, s.nativeSize,
        settingsStore.getState().recalculateEffectsAfterCrop) };
  }
  if (was !== now || (now && next.filmEdge.format !== sc.params.filmEdge.format)) {
    const fit = (g: Geometry) => s.nativeSize && !s.nativeSizePending ? gateFramed(g, next.filmEdge, s.nativeSize) : g;
    if (now) geometry = fit(geometry);
    if (s.cropSnapshot) set({ cropSnapshot: changeCropGate(s.cropSnapshot, geometry, was, now ? fit : null) });
  }
  return { ...sc, params: next, geometry, heldCrop, state: sc.state === 'processed' ? 'stale' : sc.state };
}

function randomSeed(max = 2147483647) { return (crypto.getRandomValues(new Uint32Array(1))[0]! % max) + 1; }
export function changeFilmBody() { filmActions().changeFilmBody(); }
export function advanceFilm() { filmActions().advanceFilm(); }
export function flipFilmGate() {
  const s = stateForView(get());
  if (!s.nativeSize || !singleGate(s)) return;
  const geometry = toolGeometry(s), { params } = s.sidecar;
  setGeometry(() => gateFramed(geometry, params.filmEdge, s.nativeSize!, (geometry.lockedRatio ?? 1) < 1));
}
async function seedFilmEdge(path: string, gen: number, reviewIndex?: number) {
  if (get().sidecar.params.filmEdge.seeded) return;
  const digest = new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(path.replaceAll('\\', '/'))));
  if (gen !== frameOpen.current || get().selection !== path) return;
  const s = get(), f = s.sidecar.params.filmEdge;
  if (f.seeded) return;
  let body = settingsStore.getState().filmEdgeBodySeed;
  if (!body) { body = randomSeed(999); settingsStore.getState().set('filmEdgeBodySeed', body); }
  const index = reviewIndex ?? s.frames.findIndex((v) => v.path === path);
  const frameSeed = new DataView(digest.buffer).getUint32(0, false) & 0x7fffffff;
  set({ sidecar: { ...s.sidecar, params: { ...s.sidecar.params, filmEdge: { ...f, seeded: true, cameraSeed: body, frameSeed, frameNumber: index < 0 ? 0 : index % 99 + 1 } } } });
  scheduleDerivedSave();
}

function filmStageSidecar(sc: Sidecar): Sidecar {
  let params = sc.params;
  if (sc.packs?.film || sc.packs?.print) {
    // A saved pack recipe names exact profiles. The active catalogue may
    // describe a different version; neither opening nor clipboard paste
    // should substitute a paper and still leave the original pin attached.
    const catalog = get().catalog;
    const stock = catalog.stock(params.filmStock);
    if (!params.scanFilm && (!sc.packs.film || jsonEqual(stock?.pack, sc.packs.film)) && catalog.isPositive(params.filmStock))
      params = { ...params, scanFilm: true };
  } else {
    params = filmStageParams(params);
  }
  if (sc.placementNeedsFit) {
    const intent = placementIntent(params.sceneLatitude);
    if (!jsonEqual(intent, params.sceneLatitude)) params = { ...params, sceneLatitude: intent };
  }
  return params === sc.params ? sc : { ...sc, params, state: sc.state === 'processed' ? 'stale' : sc.state };
}

/** Presets need the local acceptance result before applying the grade. */
export function setParams(fn: (p: FilmParams) => FilmParams, source: 'preset'): boolean;
export function setParams(fn: (p: FilmParams) => FilmParams): void;
export function setParams(fn: (p: FilmParams) => FilmParams, source?: 'preset') {
  const accepted = filmActions().setParams(fn, source);
  return source === 'preset' ? accepted : undefined;
}

export function selectFilmLook(preset: BuiltinPreset) {
  return filmActions().selectFilmLook(preset);
}

/** A stock pick starts its normal viewing stage: slides scan, negatives print.
 * Unlike restoring/pasting explicit settings, it must not inherit a slide's
 * scanFilm flag. Re-picking a negative also repairs an old saved direct scan.
 * Manual no-paper selection remains available until the next stock pick.
 */
export function selectFilmStock(filmStock: string, keepPaper = false) {
  filmActions().selectFilmStock(filmStock, keepPaper);
}

/** The source choice is a frame edit, never a copied film parameter. */
export function toggleNoFilm() {
  filmActions().toggleNoFilm();
}

export function canChooseProcessVersion(s: SessionState): boolean {
  const versions = hostProcessVersions(s);
  return !!s.selection && !!s.engineSession && !s.batchExporting && !s.pair &&
    !s.sidecar.params.digitalIntermediate && versions.includes(LINEAR_PROCESS_VERSION) &&
    !isFutureSchemaSidecar(s.sidecar) && !hasUnsupportedProcessVersion(s.sidecar, versions);
}

export function setProcessVersion(version: number) {
  const s = get();
  if (!isKnownProcessVersion(version) || !canChooseProcessVersion(s) ||
      !hostProcessVersions(s).includes(version) || sidecarProcessVersion(s.sidecar) === version) return;
  resetUndoCoalescing(-Infinity);
  pushUndo();
  set({ sidecar: { ...s.sidecar, processVersion: version }, showingOriginal: false, comparing: false });
  scheduleSave();
  void requestPrint();
}

function discardModePreview() {
  // A film canvas may include a baked gate/crop. Never reinterpret those
  // pixels using the bypass geometry while its replacement is in flight.
  frameImages.print = null;
  const s = get();
  if (s.selection) thumbs.invalidate(s.selection);
  clearLatitude();
  set({ imageVersion: s.imageVersion + 1, thumbVersion: s.thumbVersion + 1, badge: null,
    showingOriginal: false, comparing: false, view: { ...s.view, fit: true, cx: .5, cy: .5 } });
}

/** Guard the action as well as the paper row: shortcuts and future callers
 * cannot send a silver/colour mismatch around the disabled picker. */
export function selectPrintStock(printStock: string) {
  filmActions().selectPrintStock(printStock);
}

/** A Layer 2 edit: reuse the GPU print cache and update the display output. */
export function setAdjustments(fn: (a: Adjustments) => Adjustments,
                               opts: { coalesce?: boolean; full?: boolean; longEdge?: number; render?: boolean } = {}) {
  adjustments().setAdjustments(fn, opts);
}

/** Draft crop edits draw locally; committed geometry refreshes the GPU view. */
export function setGeometry(fn: (g: Geometry) => Geometry, opts: { coalesce?: boolean } = {}) {
  geometryActions().setGeometry(fn, opts);
}

/** Crop the open frame to the instant card's own image window. Explicit: this
 *  is an undoable composition edit, never something a stock pick does behind
 *  the photographer's back. */
export function fitInstantPrint() {
  const s = get();
  if (!s.selection || !s.nativeSize || s.batchExporting || s.pair) return;
  const family = instantFrameFamily(s.sidecar.params.filmStock);
  if (!family) return;
  const geometry = toolGeometry(s);
  const out = outputSize(geometry, s.nativeSize);
  const target = instantTargetRatio(family, out.width, out.height);
  const turns = ((geometry.quarterTurns % 4) + 4) % 4;
  // lockedRatio is the crop's pixel ratio; a quarter turn swaps the output.
  const sourceRatio = turns % 2 === 1 ? 1 / target : target;
  setGeometry((g) => withLockedRatio(g, sourceRatio, s.nativeSize!));
}

/**
 * Crop ▸ Auto level (the Mac's "Straighten on the horizon"). The canvas owns
 * the pixels, and only the *uncropped* print is worth measuring, so this files
 * a request and the canvas answers it with resolveAutoLevel /
 * rejectAutoLevel once that image is the one on screen.
 */
export function requestAutoLevel() {
  setTool('crop');
  const request = get().autoLevelRequest + 1;
  set({ autoLevelRequest: request, autoLevelStatus: { phase: 'pending', request } });
}

/** The canvas's answer. A hair off level changes nothing: the crop stays put. */
export function resolveAutoLevel(angle: number, confidence: number, kind?: 'horizontal' | 'vertical') {
  const s = get();
  if (s.autoLevelStatus.phase !== 'pending') return;
  const found = { request: s.autoLevelStatus.request, angle, confidence, kind: kind ?? null };
  set({ autoLevelStatus: Math.abs(angle) < AUTO_LEVEL_LEVEL_DEG ? { phase: 'level', ...found } : { phase: 'done', ...found } });
}

/** The canvas could not measure this frame (no clear line, or no uncropped print). */
export function rejectAutoLevel(reason: string) {
  const s = get();
  if (s.autoLevelStatus.phase !== 'pending') return;
  set({ autoLevelStatus: { phase: 'failed', request: s.autoLevelStatus.request, reason } });
}

/**
 * A decode edit (camera white balance): the host decodes the file again
 * (`redecode`, R2) and the frame re-renders with the same params. Debounced:
 * a decode is the slow part of an open, so a drag decodes once it settles.
 */
export function setDecode(fn: (d: DecodeSettings) => DecodeSettings) {
  const s = get();
  if (s.batchExporting) return;
  if (s.pair) { void setPairDecode(fn); return; }
  const next = fn(s.sidecar.decode);
  if (jsonEqual(next, s.sidecar.decode)) return;
  pushUndo();
  set({ sidecar: { ...get().sidecar, decode: next, state: get().sidecar.state === 'processed' ? 'stale' : get().sidecar.state } });
  scheduleSave();
  scheduleRedecode();
}

/** Whether this host can re-decode (it lists `redecode` in `hello.methods`). */
export function hostRedecodes(methods: readonly string[] | undefined): boolean {
  return !!methods?.includes('redecode');
}

/** The wire decode the engine session was last decoded with. */
let sentDecode: string | null = null;

function scheduleRedecode() {
  foregroundWork();
  renderScheduler.clearDecode();
  // Whatever full render was coming would show the old decode.
  renderScheduler.clearFull();
  renderScheduler.invalidate();
  renderScheduler.bumpOriginal();
  renderScheduler.bumpNeutral();
  renderScheduler.scheduleDecode(() => void redecodeNow());
}

let redecodeGen = 0;
let redecodeInFlight: Promise<void> | null = null;
let pendingRedecodeReason: 'white-balance' | 'full-resolution' | null = null;

async function redecodeNow(reason: 'white-balance' | 'full-resolution' = 'white-balance') {
  if (redecodeInFlight) {
    pendingRedecodeReason = pendingRedecodeReason === 'white-balance' || reason === 'white-balance'
      ? 'white-balance'
      : reason;
    return;
  }
  renderScheduler.decodeStarted();
  renderScheduler.clearFull();
  const s = get();
  const sid = s.engineSession;
  if (!sid || !s.selection) { resumePreviewsWhenIdle(); return; }
  const raw = isRawFrame();
  const baseWire = decodeWire(s.sidecar.decode, raw);
  const key = JSON.stringify(baseWire);
  const wire = baseWire ?? (!raw && sentDecode !== null && sentDecode.includes('input_color_space_override')
    ? { input_color_space_override: 'auto' as const }
    : null);
  if (!wire || key === sentDecode || !hostRedecodes(s.hello?.methods)) {
    void requestPrint();
    return;
  }
  const gen = ++redecodeGen;
  let finishDecode!: () => void;
  redecodeInFlight = new Promise<void>((resolve) => { finishDecode = resolve; });
  const fullResolution = reason === 'full-resolution';
  const preGen = renderScheduler.current;
  let upgradeToFullGen: number | null = null;
  let needsRequestPrint = false;
  set({
    redecoding: true,
    status: fullResolution
      ? t('session.decodingTheFullResolution')
      : t('session.decodingWithTheNewWhiteBalance'),
  });
  clearLatitude();
  try {
    const started = performance.now();
    const r = await navigationRequest(get().hello, sid, (...progress) =>
      hostPort().redecode(sid, wire, renderProcessVersion(get().sidecar, hostProcessVersions()), ...progress));
    platform().log('info', `session: redecode ${JSON.stringify({ reason, call_ms: elapsed(started),
      bayer_reused: r.bayer_reused, decode_ms: r.timings_ms?.decode, superseded: gen !== redecodeGen || get().engineSession !== sid })}`);
    if (gen !== redecodeGen || get().engineSession !== sid) return;
    if (fullResolution && navigation.active?.session === sid) navigation.active.trace.bayerReused = r.bayer_reused;
    recordDecode(r.timings_ms?.decode);
    if (navigation.active?.session === sid && fullResolution) navigation.active.trace.upgradeMs = elapsed(started);
    sentDecode = key;
    sessionRuntime.clearSubjectCache();
    set({
      nativeSize: { width: r.width, height: r.height },
      nativeSizePending: false,
      metadata: r.metadata ?? get().metadata,
      inputProfile: r.input_profile ?? null,
      status: '',
    });
    lastOriginalKey = null;
    const beforeGate = get().sidecar;
    const promotion = s.nativeSizePending && !get().pair;
    if (promotion) resolveFullFormat();
    const cur = get();
    if (
      fullResolution
      && (!promotion || (cur.sidecar === beforeGate && renderSync.sentParams?.filmFormatMM === cur.sidecar.params.filmFormatMM))
      && preGen === renderScheduler.current
      && !!frameImages.print
      && hostViews()
      && cur.view.fit
      && cur.tool !== 'crop'
      && Math.max(r.width, r.height) > previewEdge()
    ) {
      upgradeToFullGen = preGen;
    } else {
      needsRequestPrint = true;
    }
  } catch (e) {
    if (gen === redecodeGen && get().engineSession === sid) noteError(t('session.whiteBalance'), e);
  } finally {
    redecodeInFlight = null;
    finishDecode();
    const isCurrent = gen === redecodeGen && get().engineSession === sid;
    if (isCurrent) set({ redecoding: false });
    const queued = pendingRedecodeReason;
    pendingRedecodeReason = null;
    if (queued && get().engineSession) {
      void redecodeNow(queued);
    } else {
      if (isCurrent) {
        if (upgradeToFullGen !== null) void sessionRuntime.renderFull(upgradeToFullGen);
        else if (needsRequestPrint) void requestPrint();
        if (!navigationV2(get().hello) || originalVisible(get())) void refreshOriginal();
        if (navigationV2(get().hello) && !navigation.pending) void scheduleAdjacentPrefetch();
      }
      resumePreviewsWhenIdle();
    }
  }
}

// A patch made from the staged half-size RAW cannot be reused by a full export.
// Join the preview upgrade (including queued decode changes), or start it now.
async function ensureFullEraseSource(sid: string): Promise<void> {
  if (!isRawFrame() || !hostRedecodes(get().hello?.methods)) return;
  const ready = () => sentDecode === JSON.stringify(decodeWire(get().sidecar.decode, true));
  if (!get().redecoding && !ready()) {
    renderScheduler.clearDecode();
    if (renderSync.pendingFullDecode === sid) renderSync.pendingFullDecode = null;
    await redecodeNow('full-resolution');
  }
  while (redecodeInFlight && get().engineSession === sid) await redecodeInFlight;
  if (get().engineSession === sid && !ready()) throw new Error(t('retouch.fullResolutionRequired'));
}

function isRawFrame(): boolean {
  const s = get();
  if (s.frameKind) return s.frameKind === 'raw';
  return !!s.selection && isRawPath(s.selection);
}

export function beginGeometryGesture() {
  const draft = get().cropSnapshot;
  if (!draft) return beginGesture();
  if (draft.coalescing) set({ cropSnapshot: { ...draft, coalescing: false } });
}

export function beginGesture() {
  // A new drag/key action is an undo boundary even when it follows a prior
  // gesture quickly; updates within this gesture still coalesce normally.
  resetUndoCoalescing(-Infinity);
  pushUndo();
  markUndoBoundary();
}

function restore(e: UndoEntry) {
  const s = get();
  const decodeMoved = !jsonEqual(e.decode, s.sidecar.decode);
  const retouchMoved = !jsonEqual(wireRetouchOps(e.retouch), wireRetouchOps(s.sidecar.retouch));
  const noFilm = e.noFilm ?? false;
  const packs = { ...s.sidecar.packs };
  for (const kind of ['film', 'print', 'preset', 'lut'] as const) {
    const ref = e.packPins?.[kind];
    if (ref) packs[kind] = ref; else delete packs[kind];
  }
  set({
    // Undoing (or jumping) the pick removes its result; the note must not keep
    // claiming a white balance the sliders no longer hold.
    layer2NeutralNote: '',
    pair: e.pair ?? null,
    sidecar: filmStageSidecar({
      ...s.sidecar,
      packs: Object.keys(packs).length ? packs : undefined,
      noFilm,
      processVersion: e.processVersion,
      params: e.params,
      curatedLookId: e.curatedLookId,
      adjustments: e.adjustments,
      geometry: e.geometry,
      heldCrop: e.heldCrop ?? null,
      decode: e.decode,
      placementNeedsFit: e.placementNeedsFit ?? false,
      ...(e.retouch?.length ? { retouch: e.retouch } : { retouch: undefined }),
    }),
  });
  if (noFilm !== s.sidecar.noFilm) discardModePreview();
  if (e.nativeSizePending && !s.nativeSizePending && s.nativeSize && !e.pair) resolveFullFormat();
  for (const side of PAIR_SIDES) {
    const hole = e.pair?.[side];
    if (hole && !jsonEqual(hole.decode, s.pair?.[side]?.decode))
      pendingPairDecodes.set(hole.path, hole.decode);
  }
  scheduleSave();
  if (pendingPairDecodes.size) void flushSave();
  if (decodeMoved && !get().pair) scheduleRedecode();
  else if (retouchMoved && !get().pair && get().engineSession && hostPort().retouchSync) {
    renderScheduler.invalidate();
    void syncRetouchWithCancel(get().engineSession!, e.retouch)
      .then(() => requestPrint())
      .catch((err) => noteError(t('session.retouchSync'), err));
  } else void requestPrint();
}

function historySnapshot(): UndoEntry {
  const s = get();
  return { noFilm: s.sidecar.noFilm, processVersion: s.sidecar.processVersion, params: s.sidecar.params, adjustments: s.sidecar.adjustments,
    ...(s.nativeSizePending ? { nativeSizePending: true } : {}),
    geometry: s.sidecar.geometry, heldCrop: s.sidecar.heldCrop, pair: s.pair, decode: s.sidecar.decode,
    placementNeedsFit: s.sidecar.placementNeedsFit,
    curatedLookId: s.sidecar.curatedLookId,
    packPins: { film: s.sidecar.packs?.film, print: s.sidecar.packs?.print, preset: s.sidecar.packs?.preset, lut: s.sidecar.packs?.lut },
    ...(s.sidecar.retouch?.length ? { retouch: s.sidecar.retouch } : {}) };
}

function stepCropHistory(direction: 'undo' | 'redo') {
  const s = get();
  if (!s.cropSnapshot) return false;
  if (s.selection && !s.batchExporting) set({ cropSnapshot: stepCrop(s.cropSnapshot, direction) });
  return true;
}

export function undo() {
  if (stepCropHistory('undo')) return;
  historyActions().undo();
}

export function redo() {
  if (stepCropHistory('redo')) return;
  historyActions().redo();
}

/** Jump the history stack to a snapshot (0 = oldest edit; `undo.length` is
 * the present). Forward states move onto the redo stack in order, so a jump
 * and later Redo walk back through exactly the states this stack held. */
export function historyJump(index: number) {
  if (get().cropSnapshot) return;
  historyActions().historyJump(index);
}

// ------------------------------------------------------------ film format

function derived(side: FilmSide, mm: number) {
  const s = get();
  if (s.pair) return pairFilmFormat({ ...s.sidecar.params, filmSide: side, sideLengthMM: mm }, s.pair);
  return frameFilmFormat(side, mm, s.sidecar.geometry, s.nativeSize, settingsStore.getState().recalculateEffectsAfterCrop);
}

/** A gate can be turned off between the first print and full decode.
 * Derive the final film size for the current crop even in that case. */
function resolveFullFormat() {
  if (singleGate(get())) {
    resolveCurrentFilmEdge();
    const { cropSnapshot: draft, sidecar, nativeSize } = get();
    if (draft && nativeSize) {
      // The draft and its undo entries were edited against the first RAW
      // view. Fit them at full size without making any of them persistent.
      const fit = (g: Geometry) => g === draft.base ? sidecar.geometry
        : gateFramed(g, sidecar.params.filmEdge, nativeSize);
      set({ cropSnapshot: { ...draft, base: sidecar.geometry, geometry: fit(draft.geometry),
        undo: draft.undo.map(fit), redo: draft.redo.map(fit) } });
    }
  }
  updateFilmFormat();
}

// -------------------------------------------------------------- half frames

export function canMakePair(): boolean {
  return pairActions().canMakePair();
}
export async function makePair(enter = false) {
  await pairActions().makePair(enter);
}

function adoptPairMeterReadings(requested: HalfFramePair, info: PairInfo | undefined, requestedMethod: FilmParams['autoExposureMethod']) {
  pairActions().adoptPairMeterReadings(requested, info, requestedMethod);
}

export function updatePair(fn: (pair: HalfFramePair) => HalfFramePair, opts: { step?: boolean; defer?: boolean; params?: FilmParams; coalesce?: boolean } = {}) {
  pairActions().updatePair(fn, opts);
}
export function setPairLayer(pairLayer: PairLayer) {
  pairActions().setPairLayer(pairLayer);
}
export function pairFocus(s = get()): PairSide | null {
  return filmPairFocus(s);
}
export function setCamera(fn: (p: FilmParams) => FilmParams, exposureOnly = false) {
  filmActions().setCamera(fn, exposureOnly);
}
// Meter readings are tied to source/decode/geometry/method snapshots. Read
// the native cached meter after the matching render, never after a newer edit.
function exposureKey(s: SessionState, side: PairSide | null = pairFocus(s)): string {
  const h = side ? s.pair?.[side] : null;
  return JSON.stringify([s.engineSession, s.selection, side, h?.path, h?.decode ?? s.sidecar.decode,
    h?.geometry ?? sourceGeometryFor(s.sidecar.params, s.sidecar.geometry, s.gate, s.sidecar.noFilm),
    h?.meterMethod ?? s.sidecar.params.autoExposureMethod]);
}
function rememberExposure(key: string, ev: unknown) {
  if (typeof ev !== 'number' || !Number.isFinite(ev) || Math.abs(ev) > 64) return;
  set({ exposureReadings: [...get().exposureReadings.filter((r) => r.key !== key).slice(-7), { key, ev }] });
}
function notePairExposure(s: SessionState) {
  for (const side of PAIR_SIDES) {
    if (s.pair?.[side]?.autoExposure && s.pairInfo?.[side]?.available)
      rememberExposure(exposureKey(s, side), s.pairInfo[side]!.metered_ev);
  }
}
async function refreshExposureReading(gen: number) {
  const s = get(), key = exposureKey(s);
  if (!s.engineSession || !s.sidecar.params.autoExposure || s.sidecar.noFilm || s.pair
    || !s.hello?.methods?.includes('solve') || s.exposureReadings.some((r) => r.key === key)) return;
  try {
    const result = await hostPort().solve(s.engineSession, 'exposure');
    if (gen !== renderScheduler.current || exposureKey(get()) !== key || get().redecoding) return;
    const solved = result.solved_params as Record<string, unknown> | undefined;
    rememberExposure(key, solved?.exposure_compensation_ev);
  } catch (e) {
    if (gen === renderScheduler.current && exposureKey(get()) === key) noteError(t('session.exposureMeter'), e);
  }
}
export function cameraExposureBaseline(s = get()): number | null {
  const p = cameraParams(s);
  if (!p.autoExposure) return p.exposureBaselineEV;
  if (!s.engineSession || s.redecoding || renderScheduler.decodePending()) return null;
  return s.exposureReadings.find((r) => r.key === exposureKey(s))?.ev ?? null;
}
export function cameraExposureTotal(s = get()): number | null {
  const baseline = cameraExposureBaseline(s);
  return baseline === null ? null : baseline + cameraParams(s).exposureCompensationEV;
}
export function setCameraMetering(method: AEMethod) {
  filmActions().setCameraMetering(method);
}
export function setCameraExposureTotal(total: number) {
  filmActions().setCameraExposureTotal(total);
}
export function beginCameraExposureGesture() {
  return filmActions().beginCameraExposureGesture();
}
export function resetCameraExposure() {
  filmActions().resetCameraExposure();
}
export function resetCameraSection() {
  filmActions().resetCameraExposure('section');
}
export function enlargerParams(s: SessionState): FilmParams {
  return filmEnlargerParams(s);
}
export function setEnlarger(fn: (p: FilmParams) => FilmParams) {
  filmActions().setEnlarger(fn);
}
export function resetEnlarger() {
  filmActions().resetEnlarger();
}
async function writePairDecode(path: string, decode: DecodeSettings, current: () => boolean): Promise<void> {
  await pairActions().writePairDecode(path, decode, current);
}
async function setPairDecode(fn: (d: DecodeSettings) => DecodeSettings) {
  await pairActions().setPairDecode(fn);
}
export function setPairPlacement(side: PairSide, fn: (p: PairPlacement) => PairPlacement, defer = true, coalesce = false) {
  pairActions().setPairPlacement(side, fn, defer, coalesce);
}
export function commitPairPlacement() {
  pairActions().commitPairPlacement();
}
export async function choosePairHole(side: PairSide) {
  await pairActions().choosePairHole(side);
}
export function togglePairPlacing() {
  pairActions().togglePairPlacing();
}
export async function setPairHole(side: PairSide, path: string | null) {
  await pairActions().setPairHole(side, path);
}
export function swapPairHoles() {
  pairActions().swapPairHoles();
}
export function pairCanvasRects() {
  return pairActions().pairCanvasRects();
}
export function pairComplete(s = get()) {
  return pairActions().pairComplete(s);
}
export async function removePair() {
  await pairActions().removePair();
}

/** Take frames off the roll for this session. The files and their settings
 * stay where they are, and the folder lists them again when it is opened
 * next; only the roll on the filmstrip forgets them. An open frame that goes
 * hands the canvas to its nearest remaining neighbour, the next one first. */
export async function removeFrames(paths: readonly string[]) {
  const s = get();
  const gone = new Set(paths);
  if (s.batchExporting || !gone.size) return;
  const frames = s.frames.filter((f) => !gone.has(f.path));
  if (frames.length === s.frames.length) return;
  if (!s.selection || !gone.has(s.selection)) {
    if (navigation.pending && gone.has(navigation.pending.path)) abandonDraft('superseded');
    for (const path of gone) thumbs.invalidate(path);
    endPhotoFlow();
    set({ frames, picked: get().picked.filter((p) => !gone.has(p)), thumbVersion: s.thumbVersion + 1 });
    saveFrameOrder();
    return;
  }
  const at = s.frames.findIndex((f) => f.path === s.selection);
  const next = s.frames.slice(at + 1).find((f) => !gone.has(f.path))
    ?? s.frames.slice(0, Math.max(0, at)).reverse().find((f) => !gone.has(f.path)) ?? null;
  try {
    // The open frame's settings go to disk first. `flushSave` reports its
    // own failure and leaves the save pending; a frame whose settings are
    // not saved, or that sits on an external edit conflict, stays.
    if (!await saveBeforeLeaving()) {
      const why = get().lastError;
      set({ status: why ? t('session.notRemoved', { why }) : t('session.notRemovedTheOpenPhotoHasUnsaved') });
      return;
    }
    // The canvas moved on while the save ran: this command is stale.
    if (get().selection !== s.selection || get().frames !== s.frames) return;
    const gen = clearNavigation();
    await closeEngineSession();
    if (frameOpen.current !== gen) return;
    // Nothing of the frame outlives it: the uploaded pictures, its size and
    // metadata, the badge (the `openFolder` reset, minus the roll itself).
    frameImages.print = null;
    frameImages.original = null;
    for (const path of gone) thumbs.invalidate(path);
    endPhotoFlow();
    set({
      frames, picked: s.picked.filter((p) => !gone.has(p)), selection: null, pair: null, pairInfo: null, pairLayer: 'film', pairPlacing: false,
      nativeSize: null, nativeSizePending: false, metadata: null, frameKind: null, inputProfile: null, badge: null, developing: false, redecoding: false,
      undo: [], redo: [], showingOriginal: false, tool: 'select', cropSnapshot: null,
      layer2NeutralNote: '',
      imageVersion: get().imageVersion + 1, thumbVersion: get().thumbVersion + 1,
      status: next ? get().status : t('session.theRollIsEmpty'),
    });
    saveFrameOrder();
    if (next) await select(next.path);
    else if (get().folder) void platform().setTitle(`ClearRoll — ${baseName(get().folder!)}`);
  } catch (e) { noteError(t('session.removingFromTheRoll'), e); }
}

/** The frames a menu command removes: the picked set, else the open frame. */
export function removeSelectedFrames() {
  const s = get();
  const targets = s.picked.length ? s.picked : s.selection ? [s.selection] : [];
  if (!validEditorTargets(targets)) {
    set({ status: t('flow.blocked') });
    return Promise.resolve();
  }
  return removeFrames(targets);
}

function updateFilmFormat(): boolean {
  if (get().nativeSizePending && !get().pair) return false;
  const p = get().sidecar.params;
  const mm = derived(p.filmSide, p.sideLengthMM);
  // Derived, not an edit: no undo step (the Mac writes it before the open).
  if (Math.abs(mm - p.filmFormatMM) > 0.001) {
    set({ sidecar: { ...get().sidecar, params: { ...get().sidecar.params, filmFormatMM: mm } } });
    scheduleDerivedSave();
    return true;
  }
  return false;
}

export function recomputeFilmFormat() {
  if (updateFilmFormat()) void requestPrint();
}

export function setFilmFrame(id: string) {
  if (edgeEffective(get().sidecar.params.filmEdge, get().gate)) return;
  setParams((p) => {
    const f = filmFrameNamed(id);
    const side = id === FILM_FRAME_CUSTOM.id ? p.sideLengthMM : p.filmSide === 'short' ? f.short : f.long;
    return { ...p, filmFrame: f.id, sideLengthMM: side, filmFormatMM: derived(p.filmSide, side) };
  });
}
export function setFilmSide(side: FilmSide) {
  if (edgeEffective(get().sidecar.params.filmEdge, get().gate)) return;
  setParams((p) => {
    const mm = p.filmFrame !== FILM_FRAME_CUSTOM.id ? (side === 'short' ? filmFrameNamed(p.filmFrame).short : filmFrameNamed(p.filmFrame).long) : p.sideLengthMM;
    return { ...p, filmSide: side, sideLengthMM: mm, filmFormatMM: derived(side, mm) };
  });
}
export function setSideLengthMM(mm: number) {
  const s = get();
  // The edge owns its physical gate. Keep the user's dormant format intact;
  // a late field blur must not change it or turn a preset into Custom.
  if (edgeEffective(s.sidecar.params.filmEdge, s.gate) || s.sidecar.params.filmFrame !== FILM_FRAME_CUSTOM.id) return;
  setParams((p) => {
    const v = clamp(mm, 1, 500);
    return { ...p, filmFrame: FILM_FRAME_CUSTOM.id, sideLengthMM: v, filmFormatMM: derived(p.filmSide, v) };
  });
}

// ------------------------------------------------------------------ library

export async function openFolder(dir: string) {
  if (get().batchExporting) return;
  const cropAtOpen = get().cropSnapshot;
  try {
    const files = await platform().listImages(dir);
    // An explicit folder open restores only that folder's pair recipes.
    // Single-file open below never scans the parent or revives an old roll.
    if (platform().pairList) files.push(...await platform().pairList(dir));
    await setLibrary(dir, files, { cropAtOpen });
    settingsStore.getState().set('lastFolder', dir);
    rememberFolder(dir);
    const first = get().frames[0];
    if (first) await select(first.path);
  } catch (e) {
    noteError(t('session.openingTheFolder'), e);
    // A folder that is gone (moved, deleted, a drive unplugged) leaves the
    // recent list rather than failing again on every visit.
    const there = await Promise.resolve().then(() => platform().pathExists(dir)).catch(() => true);
    if (!there) {
      forgetRecentFolder(dir);
      set({ status: t('session.isNoLongerThereItLeftOpen', { value: baseName(dir) }) });
    }
  }
}

/** One door for dropped, argv and dialog paths (`Session.dropped(files:)`). */
export async function openPaths(paths: string[]) {
  if (get().batchExporting || !paths.length) return;
  const cropAtOpen = get().cropSnapshot;
  try {
    let entries = await platform().expandPaths(paths);
    if (!entries.length) {
      set({ status: t('session.nothingThereClearrollCanOpen') });
      return;
    }
    // expandPaths expands only explicitly supplied directories. Opening a
    // file must not scan its parent (and recursively pull old rolls back in).
    // Replace the roll even when the chosen files were already in it.
    const singleFile = paths.length === 1 && entries.length === 1 && paths[0] === entries[0]!.path;
    const folder = paths.length === 1 && !singleFile ? paths[0]! : dirName(entries[0]!.path);
    // Folder launch/drop follows the same deliberate pair discovery as the
    // folder picker. A single photo never scans its parent for old pairs.
    for (const explicit of paths) if (!entries.some((f) => f.path === explicit) && typeof platform().pairList === 'function') {
      const listed = await platform().pairList(explicit);
      const known = new Set(entries.map((f) => f.path));
      entries.push(...listed.filter((f) => !known.has(f.path)));
    }
    let copiedPair = false;
    // External recipes are read-only. Import into the application's pair store
    // before editing; source files and the shared recipe remain untouched.
    entries = await Promise.all(entries.map(async (entry) => {
      if (!isPairPath(entry.path)) return entry;
      const pair = decodePair(await platform().pairLoad(entry.path));
      if (!pair) throw new Error(t('session.thePairRecipeIsMissingOrInvalid'));
      const own = await platform().pairList(pair.folder);
      const samePath = (p: string) => p.replaceAll('\\', '/').toLocaleLowerCase();
      if (own.some((f) => samePath(f.path) === samePath(entry.path))) return entry;
      const saved = await platform().sidecarLoad(entry.path);
      const imported = await platform().pairCreate(pair.folder, encodePair(pair));
      if (saved) {
        // Import is create-only. A revision belongs to the external source.
        const copy = { ...saved } as Record<string, unknown>;
        delete copy._spkRevision;
        await platform().sidecarSave(imported.path, copy);
      }
      copiedPair = true;
      return imported;
    }));
    await setLibrary(folder, entries, { cropAtOpen });
    // Every photo opened here becomes a catalog entry too, so the library shows
    // what has been opened before. Going through the tiny action registry avoids
    // a static module cycle or ineffective dynamic import of library.ts.
    void notifyLibraryOpened(entries, folder).catch(() => undefined);
    // A folder came in whole (launch, drop): it is one people may want back.
    if (!singleFile && paths.length === 1) rememberFolder(folder);
    if (paths.every((path) => entries.some((entry) => entry.path === path))) {
      closeLibraryView();
      setPages({ exportOpen: false });
    }
    await select(get().frames[0]!.path);
    if (copiedPair) set({ status: t('session.importedAnEditableCopyOfThePair') });
  } catch (e) {
    noteError(t('session.opening'), e);
  }
}

async function setLibrary(
  folder: string,
  files: FileEntry[],
  options: { preserveActive?: boolean; picked?: string[]; review?: boolean; cropAtOpen?: CropDraft | null },
) {
  foregroundWork();
  cancelAdjacentPrefetch();
  files = frameOrder.apply(folder, files);
  const saved = options.review || (options.preserveActive ? await flushSave() : await saveBeforeLeaving(options.cropAtOpen));
  if (!saved || hasPendingEdits()) throw new Error(get().lastError ??
    t('session.theCurrentPhotoHasUnsavedSettings'));
  // Re-entering the same library page must not throw away thumbnails that are
  // already decoded: that made the strip visibly rebuild itself every time.
  const sameSet = get().folder === folder &&
    get().frames.length === files.length &&
    get().frames.every((f, i) => f.path === files[i]!.path && f.size === files[i]!.size && f.mtime_ms === files[i]!.mtime_ms);
  const flow = flowStore.getState();
  const group = new Set(flow.roll);
  if (!sameSet && !(options.picked && flow.source && files.every(f => group.has(f.path)))) endPhotoFlow(true);
  if (options.picked && !flowStore.getState().source) changeMembers(options.picked);
  if (options.preserveActive) {
    if (sameSet) {
      if (options.picked) set({ picked: options.picked });
      resumePreviewsWhenIdle();
      return;
    }
    const cur = get();
    thumbs.reset();
    set({
      folder,
      frames: files,
      picked: options.picked ?? (cur.selection ? [cur.selection] : []),
      savedGeometry: cur.selection && cur.savedGeometry[cur.selection]
        ? { [cur.selection]: cur.savedGeometry[cur.selection]! }
        : {},
      thumbVersion: cur.thumbVersion + 1,
    });
  } else {
    clearNavigation();
    const closing = closeEngineSession();
    if (!sameSet) thumbs.reset();
    frameImages.print = null;
    frameImages.original = null;
    set({ folder, frames: files, selection: null, developing: false, nativeSize: null, nativeSizePending: false,
      picked: [], savedGeometry: {}, thumbVersion: get().thumbVersion + 1, imageVersion: get().imageVersion + 1, badge: null,
      autoLevelStatus: { phase: 'idle' } });
    await closing;
  }
  queueImportPreviews();
  void platform().setTitle(`ClearRoll — ${baseName(folder)}`);
  // The thumbnails' crop masks come from each frame's saved geometry.
  void Promise.all(
    files.map(async (f) => {
      const raw = await platform().sidecarLoad(f.path).catch(() => null);
      return raw ? ([f.path, decodeSidecar(raw).geometry] as const) : null;
    }),
  ).then((rows) => {
    const g: Record<string, Geometry> = {};
    for (const r of rows) if (r) g[r[0]] = r[1];
    set({ savedGeometry: { ...g, ...get().savedGeometry } });
  });
}

/**
 * Open a whole collection with one frame focused. The library uses this so the
 * filmstrip carries the filtered catalog set: after opening a photo the user
 * can click any other thumbnail instead of going back to the library grid.
 * The list is authoritative (it comes from the catalog, not from expanding a
 * folder again), so a filtered collection keeps its order and members.
 */
export async function openCollection(folder: string, files: FileEntry[], focusPath?: string, picked: string[] = []): Promise<void> {
  if (get().batchExporting || !files.length) return;
  try {
    const target = focusPath && files.some((f) => f.path === focusPath) ? focusPath : files[0]!.path;
    const cur = get();
    let preserveActive = false;
    if (
      cur.selection === target &&
      Boolean(cur.engineSession) &&
      !cur.developing &&
      !cur.redecoding &&
      !cur.externalEditConflict &&
      !cur.pair &&
      sidecarPersistence.documentContent(target) !== null
    ) {
      if (!await flushSave()) return;
      const disk = await readPreviewSnapshot(target).catch(() => null);
      preserveActive =
        disk !== null &&
        get().selection === target &&
        Boolean(get().engineSession) &&
        matchesPreviewRevision(disk.token, get().sidecar.raw._spkRevision) &&
        sidecarContent(disk.raw) === sidecarPersistence.documentContent(target);
    }
    await setLibrary(folder, files, {
      cropAtOpen: cur.cropSnapshot,
      preserveActive,
      picked: picked.includes(target) ? picked : undefined,
    });
    void notifyLibraryOpened(files, folder).catch(() => undefined);
    if (!preserveActive) {
      if (picked.includes(target)) set({ picked });
      await select(target);
    }
  } catch (e) {
    noteError(t('session.openingFromTheLibrary'), e);
  }
}

/** Move one thumbnail into the hovered slot without touching selection,
 * editor session, parameters or the selected export set. */
export function moveFrame(path: string, target: string) {
  const s = get();
  if (s.batchExporting || path === target) return;
  const from = s.frames.findIndex((f) => f.path === path), to = s.frames.findIndex((f) => f.path === target);
  if (from < 0 || to < 0) return;
  const frames = [...s.frames], [frame] = frames.splice(from, 1);
  frames.splice(to, 0, frame!);
  set({ frames });
}

export function saveFrameOrder() {
  const s = get();
  if (!s.batchExporting && s.folder) frameOrder.save(s.folder, s.frames);
}

async function closeEngineSession() {
  clearDetail();
  const sid = get().engineSession;
  void cancelRetouch();
  if (sid) cancelNavigationRequests(sid);
  sessionRuntime.discardPendingPreview();
  cancelAdjacentPrefetch();
  redecodeGen++;
  pendingRedecodeReason = null;
  sessionRuntime.clearSubjectCache();
  set({
    engineSession: null,
    redecoding: false,
    subjectDetecting: false,
    retouchBusy: false,
    retouchProgress: null,
    retouchActiveProgressId: null,
  });
  renderSync.sentParams = null;
  renderSync.sentPair = null;
  sidecarPersistence.clearSavedPair();
  pairActions().invalidatePairHoles();
  renderScheduler.clearPair();
  clearLatitude();
  renderScheduler.bumpOriginal();
  lastOriginalKey = null;
  renderScheduler.bumpNeutral();
  neutralPreviousOriginal = null;
  sentDecode = null;
  appliedRetouch = undefined;
  renderScheduler.invalidate();
  renderScheduler.clearFull();
  renderScheduler.clearLocalFull();
  renderScheduler.clearZoomDetail();
  renderScheduler.clearDecode();
  cancelActiveRetouchSync();
  renderScheduler.decodeStarted();
  if (sid) await hostPort().close(sid).catch(() => {});
}

function abandonDraft(reason: 'failed' | 'superseded') {
  const target = navigation.pending?.path;
  const { selection, picked, developing, engineSession, lastError } = get();
  const gen = beginFrame();
  navigation.abort(reason);
  importPreviews.setCurrent(selection);
  if (picked.length === 1 && picked[0] === target && selection !== target)
    set({ picked: selection ? [selection] : [] });
  // A may already be committed, but its dwell/open was invalidated by B.
  // Resume A with the intact editor document, behind any outstanding close.
  if (selection && developing && !engineSession && navigation.active?.path === selection) {
    void frameOpen.enqueue(async () => {
      if (!currentFrame(selection, gen)) return;
      await seedFilmEdge(selection, gen);
      if (!currentFrame(selection, gen) || get().engineSession) return;
      await develop(selection, gen);
      if (currentFrame(selection, gen) && lastError && !get().lastError) set({ lastError });
    });
    return;
  }
  set({ developing: false });
  resumePreviewsWhenIdle();
}

/** A plain click: picks exactly this frame and opens it (`Session.click`). */
export function click(path: string, additive = false) {
  const s = get();
  if (s.batchExporting) return;
  if (!additive) {
    set({ picked: [path] });
    void select(path, { deferDecode: true });
    return;
  }
  togglePick(path);
}

export function togglePick(path: string) {
  const s = get();
  if (s.batchExporting) return;
  if (flowStore.getState().source) {
    const { members } = flowStore.getState();
    changeMembers(members.includes(path) ? members.filter(p => p !== path) : [...members, path]);
    return;
  }
  if (!s.picked.includes(path)) set({ picked: [...s.picked, path] });
  else if (path !== s.selection) set({ picked: s.picked.filter((p) => p !== path) });
  changeMembers(get().picked);
}

export function selectAllFrames() {
  const s = get();
  if (s.batchExporting || !s.frames.length) return;
  const paths = flowScope(s).visible;
  changeMembers(paths);
  if (!flowStore.getState().source) set({ picked: [...paths] });
  if (!s.selection && paths[0]) void select(paths[0]);
}

export function selectRelative(delta: number) {
  const s = get();
  const target = navigation.pending?.path ?? s.selection;
  if (s.batchExporting || !target) return;
  const scope = flowScope(s);
  if (delta === 1 || delta === -1) {
    const path = adjacentPhoto(scope, delta, target);
    if (path) click(path);
    return;
  }
  const i = scope.visible.indexOf(target);
  const j = clamp(i + delta, 0, scope.visible.length - 1);
  if (i >= 0 && j !== i) click(scope.visible[j]!);
}

/** A discrete edit (an eye toggle, a rename) starts its own undo step
 *  instead of coalescing into the drag that happened in the previous 500 ms. */
export function undoBoundary() {
  resetUndoCoalescing(-Infinity);
}

export function canEditCurrentRecipe(s: SessionState): boolean {
  return !!s.selection && !!s.engineSession && !s.batchExporting && !s.developing && !s.redecoding
    && !s.retouchBusy && !s.externalEditConflict && canSaveSidecar(s.sidecar, hostProcessVersions(s));
}

export function canEditPhotoVariants(s: SessionState): boolean {
  return !s.pair && canEditCurrentRecipe(s);
}

export function createPhotoVariant(name: string): void {
  const s = get();
  const label = name.trim();
  if (!label || s.cropSnapshot || !canEditPhotoVariants(s)) return;
  set({ sidecar: copyPhotoVariant(s.sidecar, crypto.randomUUID(), label), undo: [], redo: [] });
  resetUndoCoalescing(-Infinity);
  scheduleSave();
}

export async function selectPhotoVariant(id: string): Promise<void> {
  const s = get();
  if (s.selection && canEditPhotoVariants(s)) await select(s.selection, { variantId: id });
}

export function savePhotoSnapshot(name: string): void {
  const s = get();
  const label = name.trim();
  if (!label || !canEditPhotoVariants(s)) return;
  set({ sidecar: capturePhotoSnapshot(s.sidecar, crypto.randomUUID(), label, new Date().toISOString()) });
  scheduleSave();
}

export async function selectPhotoSnapshot(id: string): Promise<void> {
  const s = get();
  if (s.selection && canEditPhotoVariants(s)) await select(s.selection, { snapshotId: id });
}

function newEditorSidecar(path: string): Sidecar {
  // A pair recipe owns its shared look. Only an ordinary photograph without
  // a saved sidecar inherits application preferences; decoding and reset stay neutral.
  return isPairPath(path) ? newSidecar() : newPhotoSidecar(get().catalog, settingsStore.getState());
}

// A live request cannot authorize saving the previous frame. Keep it open
// until the target has loaded and the editor and library are still current.
export async function focusForReview(folder: string, files: FileEntry[], target: string, validate: () => void) {
  if (navigation.pending) throw new Error('Photo switch in progress');
  const check = createReviewGuard(get, hasPendingEdits, validate);
  check();
  const active = get();
  if (active.selection === target && active.engineSession) {
    const { raw, token } = await readPreviewSnapshot(target);
    check();
    if (navigation.pending || sidecarContent(raw) !== sidecarPersistence.documentContent(target) ||
        !matchesPreviewRevision(token, active.sidecar.raw._spkRevision)) {
      throw new Error('Photo changed. Reload it before reviewing.');
    }
  }
  const index = frameOrder.apply(folder, files).findIndex(f => f.path === target);
  await select(target, { review: { check, index } });
  if (navigation.pending || get().selection !== target || !get().engineSession || get().lastError) throw new Error('Could not open photo');
  validate();
  await setLibrary(folder, files, { preserveActive: true, picked: [target], review: true });
}

/**
 * Put a frame on the canvas. **Not guarded by `batchExporting`**: it is the
 * export run's own door (AGENTS.md trap 34). Everything a person does goes
 * through `click`/`openPaths`, which are.
 */
export async function select(path: string, options: {
  externalReload?: boolean; deferDecode?: boolean; variantId?: string; snapshotId?: string;
  review?: { check(): void; index: number };
} = {}): Promise<void> {
  const prior = get();
  const restoreDocument = options.variantId !== undefined || options.snapshotId !== undefined;
  if (prior.cropSnapshot && (options.externalReload || restoreDocument)) return;
  if (!restoreDocument && !options.externalReload && path === prior.selection && prior.engineSession) {
    if (navigation.pending) {
      abandonDraft('superseded');
      navigation.reuse(prior.frames.findIndex((f) => f.path === path), frameOpen.current, path);
    }
    return;
  }
  const gen = beginFrame();
  const index = options.review?.index ?? prior.frames.findIndex((f) => f.path === path);
  prefetchDirection = index < prior.frames.findIndex((f) => f.path === prior.selection) ? -1 : 1;
  const openTrace = navigation.begin(path, index, gen);
  foregroundWork();
  if (!options.externalReload) cancelActiveRetouchSync();
  cancelAdjacentPrefetch();
  importPreviews.setCurrent(path);
  thumbs.setPaused?.(true);
  try {
  // Read the embedded preview in parallel with the document, but keep the
  // previous photo visible until the new selection is safe to commit.
  const camera = isRawPath(path) && get().hello?.thumbnail_options?.includes('embedded-only')
    ? readCameraPreview(path, gen).catch(() => null) : null;
  if (!options.externalReload && !options.review && (!await flushSave() || gen !== frameOpen.current)) return;
  openTrace.saveMs = elapsed(openTrace.started);
  const draftStarted = performance.now();
  const draft = await readFrameDraft(path, {
    readSidecar: (file) => readForEditor(file, () => readEditSnapshot(file)),
    readPair: (file) => platform().pairLoad(file),
    newEditorSidecar, filmStageSidecar, gate: () => get().gate,
    current: () => gen === frameOpen.current,
  }).catch((error: unknown) => {
    if (gen !== frameOpen.current) return null;
    noteError(t('session.opening3', { value: baseName(path) }), error);
    return null;
  });
  if (!draft || gen !== frameOpen.current || draft.kind === 'obsolete') return;
  openTrace.draftMs = elapsed(draftStarted);
  if (draft.kind === 'invalid-pair') {
    noteError(t('session.openingPair'), new Error(t('session.thePairRecipeIsMissingOrInvalid')));
    return;
  }
  const { raw, loaded, pair, sources, pairDocument } = draft;
  // Read first while the old editor stays usable. An edit made during that
  // I/O wins; never close its engine or replace its snapshot with disk data.
  if (options.externalReload && (get().selection !== prior.selection || get().sidecar !== prior.sidecar || get().pair !== prior.pair ||
      get().cropSnapshot !== prior.cropSnapshot || sidecarPersistence.hasPendingWrites)) {
    if (get().selection === prior.selection) sidecarPersistence.markExternalConflict();
    return;
  }
  // The old editor remains live while the next sidecar is read. Drain any
  // edits made during that read before committing the selection.
  if (options.review) options.review.check();
  else if (!options.externalReload && (!await saveBeforeLeaving(prior.cropSnapshot) || gen !== frameOpen.current || hasPendingEdits())) return;
  let sidecar = draft.sidecar;
  if (restoreDocument) {
    const current = get();
    if (current.selection !== path || !canEditPhotoVariants(current)) return;
    const restored = options.snapshotId !== undefined ? restorePhotoSnapshot(current.sidecar, options.snapshotId)
      : options.variantId !== undefined ? activatePhotoVariant(current.sidecar, options.variantId) : null;
    if (!restored || !canSaveSidecar(restored, hostProcessVersions(current))) return;
    sidecar = filmStageSidecar(restored);
    resetUndoCoalescing(-Infinity);
  }
  const closeStarted = performance.now();
  const closing = closeEngineSession().then(() => {
    openTrace.closeMs = elapsed(closeStarted);
  });
  frameImages.print = null;
  frameImages.original = null;
  // Reload may follow a batch undo that removed the document altogether.
  // Never write defaults back over the version we just reconciled.
  sidecarPersistence.adoptSavedSelection(path, raw, pairDocument, !!options.review || !!options.externalReload);
  pairSourceSidecars.clear(); for (const [source, own] of sources) pairSourceSidecars.set(source, own);
  pendingExternalPaths.clear();
  set({
    selection: path,
    ...MASK_INITIAL,
    retouchActive: false,
    retouchDraft: {
      ...get().retouchDraft,
      strokes: [],
      erase: RETOUCH_DRAFT_DEFAULT.erase,
      source: undefined,
      pickSource: false,
      spotPreview: false,
    },
    retouchBusy: false,
    retouchProgress: null,
    retouchActiveProgressId: null,
    retouchError: null,
    retouchHighlightId: null,
    picked: get().picked.includes(path) ? get().picked : [path],
    sidecar, stalePacks: [],
    externalEditConflict: false, lastError: null,
    lastSavedAt: null, savingEdits: false,
    pair, pairInfo: null, pairLayer: 'film', pairPlacing: false,
    nativeSize: null,
    nativeSizePending: isRawPath(path),
    metadata: null,
    frameKind: null,
    inputProfile: null,
    badge: null,
    developing: true,
    undo: [],
    redo: [],
    imageVersion: get().imageVersion + 1,
    view: navigation.commit(),
    showingOriginal: false,
    tool: 'select',
    layer2NeutralNote: '',
    cropSnapshot: null,
    // A measured horizon belongs to the frame that was open, not the next one.
    autoLevelStatus: { phase: 'idle' },
    status: t('session.opening2', { value: baseName(path) }),
  });
  if (sidecar !== loaded) scheduleDerivedSave();
  if (camera) void camera.then((img) => {
    if (!currentFrame(path, gen) || frameImages.original || frameImages.print) return;
    if (!img) { void loadOriginal(path, gen); return; }
    frameImages.original = img;
    navigation.publish(img, 'camera-preview');
    set({ imageVersion: get().imageVersion + 1 });
  });
  await seedFilmEdge(path, gen, options.review?.index);
  if (gen !== frameOpen.current) return;
  openTrace.prepareMs = elapsed(openTrace.started);
  const warming = warmDisplayFromCache(path, gen, !!camera).catch(() => {});
  // Display cache I/O is independent of the old host job. Engine opens remain
  // serialized so a stale decode is closed before another RAW allocates.
  const dwell = options.deferDecode && !get().batchExporting
    ? frameOpen.dwell() : Promise.resolve();
  const queued = performance.now();
  await frameOpen.enqueue(async () => {
    await closing; await dwell;
    if (!currentFrame(path, gen)) return;
    openTrace.queuedMs = elapsed(queued);
    // Do not hold engine work hostage to a slow disk cache. Cache warmup may
    // finish later; its generation/descriptor guards still protect the view.
    void warming;
    if (!camera && !frameImages.original && !frameImages.print) void loadOriginal(path, gen);
    if (gen !== frameOpen.current) return;
    await develop(path, gen);
  });
  } finally {
    // Do not unpause the filmstrip thumbnails here: that lets them start
    // host decodes while the first render_view is still on the wire, which is
    // exactly the multi-second first-paint delay. resumePreviewsWhenIdle owns
    // the unpause once the editor is idle (or back in the library).
    if (gen === frameOpen.current) {
      if (navigation.pending) abandonDraft('failed');
      else {
        set({ developing: false });
        resumePreviewsWhenIdle();
      }
    }
  }
}

/** Paint the camera's own preview before the engine opens.
 *
 * A cold frame has no display-cache entry, and the engine's open + first render
 * is what costs seconds. The embedded preview is a few hundred milliseconds on
 * the host's single worker, so asking for it first gives the canvas its first
 * pixels almost immediately; the developed print replaces it when it lands.
 * This runs before `develop()` on purpose: the host serializes requests, and the
 * thumbnail has to reach the queue before the open job does.
 */
async function readCameraPreview(path: string, gen: number) {
  const cached = await displayCacheKey(cameraDescriptor(path))
    .then((key) => gen === frameOpen.current ? readDisplayCache(key, { retain: false }) : null).catch(() => null);
  if (gen !== frameOpen.current || cached) return cached;
  return navigationRequest(get().hello, '', (...progress) => hostPort().thumbnail(path, 512, true, ...progress));
}

async function loadOriginal(path: string, gen: number) {
  const openTrace = navigation.active?.trace;
  const needed = () => currentFrame(path, gen) && lastOriginalKey === null && !frameImages.original && !frameImages.print;
  if (!needed()) return;
  const started = performance.now();
  const publish = (img: Parameters<typeof writeDisplayCache>[1]) => {
    if (!needed()) return;
    if (openTrace?.generation === gen) openTrace.originalMs = elapsed(started);
    frameImages.original = img;
    navigation.publish(img, 'camera-preview');
    set({ imageVersion: get().imageVersion + 1 });
  };
  try {
    const key = await displayCacheKey(cameraDescriptor(path));
    if (!needed()) return;
    const img = await readDisplayCache(key, { retain: false });
    if (!needed()) return;
    if (img) publish(img);
    else void navigationRequest(get().hello, '', (...progress) =>
      hostPort().thumbnail(path, 2048, isRawPath(path) && !!get().hello?.thumbnail_options?.includes('embedded-only'), ...progress))
      .then((image) => {
        if (!needed()) return;
        void writeDisplayCache(key, image, { retain: false, category: isRawPath(path) ? 'camera' : 'print' });
        publish(image);
      }).catch(() => {});
  } catch {
    if (openTrace?.generation === gen) openTrace.originalMs = elapsed(started);
    /* no original to compare against; the print still shows */
  }
}

/** Current decode before film/post/crop. One bounded readback at a time; old
 * photo, decode, zoom and display requests never replace the latest result. */
export async function refreshOriginal(): Promise<void> {
  renderScheduler.bumpOriginal();
  if (originalInFlight) return;
  foregroundWork();
  originalInFlight = true;
  try {
    for (;;) {
      const s = get(), sid = s.engineSession, frame = s.selection;
      if (!sid || !frame || s.batchExporting || s.redecoding || renderScheduler.decodePending() || !s.hello?.methods?.includes('render_source')) return;
      const gen = renderScheduler.currentOriginal, decode = JSON.stringify(s.sidecar.decode);
      const edge = viewLongEdge({ ...s, sidecar: { ...s.sidecar, geometry: GEOMETRY_DEFAULT } });
      const key = JSON.stringify([sid, decode, edge, s.displaySpace]);
      if (lastOriginalKey === key) return;
      const current = () => get().engineSession === sid && get().selection === frame
        && JSON.stringify(get().sidecar.decode) === decode && get().displaySpace === s.displaySpace
        && !get().redecoding && !renderScheduler.decodePending();
      try {
        const descriptor = cachedDisplayDescriptor('original', s);
        const cacheKey = descriptor ? await displayCacheKey(descriptor) : null;
        if (gen !== renderScheduler.currentOriginal || !current()) continue;
        const image = await hostPort().renderSource(sid, { long_edge: edge, display: s.displaySpace, generation: gen });
        if (gen === renderScheduler.currentOriginal && current()) {
          frameImages.original = image;
          lastOriginalKey = key;
          set({ imageVersion: get().imageVersion + 1 });
          cacheDisplay(cacheKey, image, s.nativeSize, false);
        }
      } catch (e) {
        if (gen === renderScheduler.currentOriginal && current())
          platform().log('warn', `session: decoded source preview unavailable: ${e instanceof Error ? e.message : String(e)}`);
      }
      if (gen === renderScheduler.currentOriginal) return;
    }
  } finally { originalInFlight = false; resumePreviewsWhenIdle(); }
}

export function canPickNeutral(): boolean {
  const s = get();
  const side = pairFocus(s), raw = s.pair ? !!side && s.pairInfo?.[side]?.kind === 'raw' && s.pairInfo[side]?.available === true : isRawFrame();
  const sourceReady = s.pair ? !renderScheduler.pairPending() && JSON.stringify(pairSnapshotFor(s.pair, s.sidecar.params)) === renderSync.sentPair
    : !sourceGeometryFor(s.sidecar.params, s.sidecar.geometry, s.gate, s.sidecar.noFilm);
  return sourceReady && !!s.engineSession && !!s.selection && raw && !s.batchExporting && !s.developing
    && !s.redecoding && !renderScheduler.decodePending() && !!s.hello?.methods?.includes('pick_neutral') && hostRedecodes(s.hello.methods);
}

export function startNeutralPick() {
  if (!canPickNeutral()) return;
  if (get().tool === 'neutral') { setTool('select'); return; }
  neutralPreviousOriginal = get().showingOriginal;
  neutralPairSide = pairFocus();
  set({ pairPlacing: false });
  setTool('neutral');
  set({ showingOriginal: true, status: t('session.clickANeutralAreaInTheOriginal') });
  void refreshOriginal();
}

export async function pickNeutralAt(x: number, y: number): Promise<void> {
  if (get().tool !== 'neutral' || !canPickNeutral() || ![x, y].every(Number.isFinite)
    || x < 0 || x > 1 || y < 0 || y > 1) return;
  const s = get(), sid = s.engineSession!, frame = s.selection, decode = JSON.stringify(s.sidecar.decode);
  const side = neutralPairSide, pair = JSON.stringify(s.pair);
  if (s.pair && side) {
    const rect = pairRects(s.pair)[side];
    if (x < rect.x || y < rect.y || x > rect.x + rect.width || y > rect.y + rect.height) {
      set({ status: t('session.pickANeutralAreaInsideTheSelected') }); return;
    }
  }
  const gen = renderScheduler.bumpNeutral();
  const current = () => gen === renderScheduler.currentNeutral && get().engineSession === sid && get().selection === frame
    && get().tool === 'neutral' && JSON.stringify(get().sidecar.decode) === decode && JSON.stringify(get().pair) === pair && neutralPairSide === side;
  set({ status: t('session.measuringNeutralWhiteBalance') });
  try {
    const wb = side ? await hostPort().pickNeutral(sid, x, y, side) : await hostPort().pickNeutral(sid, x, y);
    if (!current()) return;
    if (!Number.isFinite(wb.temperature_k) || !Number.isFinite(wb.tint)
      || wb.temperature_k < 2000 || wb.temperature_k > 50000 || Math.abs(wb.tint) > 150)
      throw new Error(t('session.theNeutralMeasurementIsOutsideTheSupported'));
    setTool('select');
    resetUndoCoalescing(0);
    setDecode((d) => ({ ...d, whiteBalance: 'Custom', temperature: wb.temperature_k, tint: wb.tint }));
  } catch (e) {
    if (current()) noteError(t('session.neutralWhiteBalance'), e);
  }
}

/*
 * Layer 2's eyeballed white balance. The RAW picker above measures the decoded
 * sensor and writes the camera's white balance; this one measures the *print*
 * — the live-tier PV2 linear image the grade multiplies — and writes the two
 * Layer 2 sliders. `solveLayer2Neutral` is the inverse of the grade's first
 * step, so the sampled spot lands neutral on the next render.
 *
 * The host does the pixel read (`sample_linear_print`), the canvas supplies
 * normalized source coordinates, and this module owns the write. Nothing here
 * touches the camera decode or the original view: the picker works on the
 * developed picture the user is looking at.
 */
export function layer2NeutralBlockedReason(): string | null {
  const s = get();
  if (!s.engineSession || !s.selection) return t('gradeTab.layer2NeutralNoFrame');
  if (s.batchExporting || s.developing || s.redecoding) return t('gradeTab.layer2NeutralBusy');
  // A half-frame pair's live print is the composite sheet; a hole's grade is
  // not the whole picture, so a point sample could not be attributed to one
  // hole's sliders. The RAW picker has a side to disambiguate; this one does
  // not, and pinning a wrong hole's white balance is worse than saying no.
  if (s.pair) return t('gradeTab.layer2NeutralNoPair');
  // An older host has no such RPC; a PV1 photograph has no linear print for it
  // to read. Both are the button's disabled tooltip, not a runtime failure.
  if (!s.hello?.methods?.includes('sample_linear_print')) return t('gradeTab.layer2NeutralNeedsHost');
  const available = hostProcessVersions(s);
  if (hasUnsupportedProcessVersion(s.sidecar, available)
    || renderProcessVersion(s.sidecar, available) < LINEAR_PROCESS_VERSION) {
    return t('gradeTab.layer2NeutralNeedsPv2');
  }
  return null;
}

export function startLayer2NeutralPick() {
  if (layer2NeutralBlockedReason() !== null) return;
  if (get().tool === 'layer2-neutral') { setTool('select'); return; }
  set({ pairPlacing: false, layer2NeutralNote: '' });
  setTool('layer2-neutral');
  set({ status: t('gradeTab.layer2NeutralPickHint') });
}

/** The solve's refusal, worded for the status bar (each names the next move). */
function layer2NeutralRefusal(reason: NeutralRefusal): string {
  switch (reason) {
    case 'too-dark': return t('gradeTab.layer2NeutralTooDark');
    case 'degenerate': return t('gradeTab.layer2NeutralDegenerate');
    case 'out-of-range': return t('gradeTab.layer2NeutralOutOfRange');
  }
}

export async function pickLayer2NeutralAt(x: number, y: number): Promise<void> {
  if (get().tool !== 'layer2-neutral' || layer2NeutralBlockedReason() !== null
    || ![x, y].every(Number.isFinite) || x < 0 || x > 1 || y < 0 || y > 1) return;
  const s = get(), sid = s.engineSession!, frame = s.selection, decode = JSON.stringify(s.sidecar.decode);
  // A late answer must not land on another frame, another decode or a picker
  // the user already left (the same guard the RAW picker uses).
  const current = () => get().tool === 'layer2-neutral' && get().engineSession === sid
    && get().selection === frame && JSON.stringify(get().sidecar.decode) === decode;
  set({ status: t('gradeTab.layer2NeutralSampling') });
  try {
    const sample = await hostPort().sampleLinearPrint(sid, x, y);
    if (!current()) return;
    const solution = solveLayer2Neutral(sample.rgb);
    if (!solution.ok) {
      // Not a neutral surface: say why and stay in the tool so the next click
      // can pick a better spot. Never write a guess into the document.
      const refusal = layer2NeutralRefusal(solution.reason);
      set({ status: refusal, layer2NeutralNote: refusal });
      return;
    }
    setTool('select');
    // One `setAdjustments` call = one undo entry, one save, one repaint.
    setAdjustments((a) => ({ ...a, temperature: solution.temperature, tint: solution.tint }));
    const values = { temperature: solution.temperature, tint: solution.tint };
    const note = solution.clamped ? t('gradeTab.layer2NeutralClamped', values) : t('gradeTab.layer2NeutralApplied', values);
    // The status bar is the immediate answer; the note stays under the button
    // because the next view render clears the status line.
    set({ status: note, layer2NeutralNote: note });
  } catch (e) {
    if (current()) noteError(t('gradeTab.layer2NeutralPick'), e);
  }
}

async function develop(path: string, gen: number) {
  if (get().hostState.phase !== 'ready') {
    set({ status: t('session.waitingForTheEngine') });
    return;
  }
  if (hasUnsupportedProcessVersion(get().sidecar, hostProcessVersions())) {
    const message = t('session.thisPhotographUsesAnUnsupportedProcessVersion');
    set({ developing: false, lastError: message, status: message });
    return;
  }
  // §10.3: the sidecar's exact native version renders, even if the active
  // catalogue has no compatible version of that stock to offer.
  const refs = profileRefs(get().sidecar);
  const { roots, missing } = await resolveProfileRoots(refs);
  if (gen !== frameOpen.current) return;
  if (missing.length) { reportStaleProfiles(missing); return; }
  if (get().stalePacks.length) set({ stalePacks: [] });
  await hostPort().setProfileRoots?.(roots);
  if (!currentFrame(path, gen)) return;
  renderSync.configuredProfileRefKey = profileRefKey(refs);
  set({ developing: true, lastError: null });
  try {
    const t0 = performance.now();
    if (navigation.active?.trace.generation !== gen || navigation.active.path !== path) {
      navigation.begin(path, get().frames.findIndex((f) => f.path === path), gen, 'develop');
      navigation.commit();
    }
    const openTrace = navigation.active!.trace;
    openTrace.developStarted = t0;
    // Also covers a frame selected before the catalog loaded, and host
    // restarts. Repair old sidecars before the very first open payload.
    const sidecar = filmStageSidecar(get().sidecar);
    const processVersion = renderProcessVersion(sidecar, hostProcessVersions());
    if (sidecar !== get().sidecar) {
      set({ sidecar });
      scheduleDerivedSave();
    }
    const params = get().sidecar.params;
    const openingPair = get().pair ? pairSnapshotFor(get().pair!, params) : null;
    const decode = decodeWire(get().sidecar.decode, isRawPath(path));
    let openedDecode = decode;
    // A half-size AI erase would be replayed on the full RAW and can
    // invalidate a subject prediction. Keep staged opening for other edits.
    const replay = !openingPair && get().hello?.methods?.includes('retouch_sync') && sidecar.retouch?.some(op => op.enabled);
    const erase = replay && sidecar.retouch?.some(op => op.enabled && (op.mode === 'fast' || op.mode === 'smart'));
    const halfDecode = !openingPair && !erase && decode && isRawPath(path) && hostRedecodes(get().hello?.methods)
      ? { ...decode, half_size: true }
      : null;
    let staged = !!halfDecode;
    renderSync.pendingFullDecode = null;
    const openSource = (settings?: object | null) => navigationRequest(get().hello, '', (...progress) =>
      hostPort().open(path, wireParams(params), settings, processVersion, ...progress));
    const openStarted = performance.now();
    let r;
    try {
      if (openingPair) {
        if (!get().hello?.methods?.includes('open_pair')) throw new Error(t('session.thisEngineDoesNotSupportHalfFrame'));
        r = await hostPort().openPair(path, wireParams(params), openingPair, processVersion);
      } else r = await openSource(halfDecode ?? decode);
    } catch (e) {
      if (!currentFrame(path, gen)) return;
      if (staged) {
        // No half-size decode in this host: open the usual way.
        staged = false;
        r = await openSource(decode);
      } else {
        // A host without R2 refuses the decode key: open with the camera's own.
        if (!(decode && e instanceof HostCallError && e.code === 'unsupported')) throw e;
        r = await openSource(undefined);
        openedDecode = decodeWire(DECODE_DEFAULT, isRawPath(path));
      }
    }
    if (!currentFrame(path, gen)) {
      await hostPort().close(r.session).catch(() => {});
      return;
    }
    const openCallMs = elapsed(openStarted);
    recordDecode(r.timings_ms?.decode);
    // Publish a session only after its patches are ready. A viewport resize
    // must not enqueue a render of the unretouched source during replay.
    let retouchSyncMs: number | undefined;
    let retouch: Awaited<ReturnType<typeof syncRetouchWithCancel>>;
    let replayError: Error | undefined;
    if (replay) {
      const syncStarted = performance.now();
      try {
        retouch = await syncRetouchWithCancel(r.session, sidecar.retouch);
      } catch (err) {
        replayError = err instanceof Error ? err : new Error(String(err));
      }
      if (!currentFrame(path, gen)) {
        await hostPort().close(r.session).catch(() => {});
        return;
      }
      retouchSyncMs = elapsed(syncStarted);
    }
    renderSync.sentParams = params;
    renderSync.sentPair = openingPair ? JSON.stringify(pairWithMeterReadings(openingPair, openingPair, r.pair_info, params.autoExposureMethod)) : null;
    if (openingPair) adoptPairMeterReadings(openingPair, r.pair_info, params.autoExposureMethod);
    if (staged && (r.full_resolution || r.timings_ms?.prefetch_hit)) staged = false;
    renderSync.pendingFullDecode = staged ? r.session : null;
    sentDecode = staged ? null : JSON.stringify(openedDecode);
    set({
      engineSession: r.session,
      nativeSize: { width: r.width, height: r.height },
      nativeSizePending: staged,
      metadata: r.metadata,
      pairInfo: r.pair_info ?? null,
      frameKind: r.kind ?? (isRawPath(path) ? 'raw' : null),
      inputProfile: r.input_profile ?? null,
    });
    if (openingPair) notePairExposure(get());
    const active = navigation.active!;
    active.session = r.session;
    openTrace.openCallMs = openCallMs;
    openTrace.staged = staged;
    openTrace.decodeMs = r.timings_ms?.decode;
    openTrace.prefetchHit = r.timings_ms?.prefetch_hit;
    openTrace.prefetchMs = r.prefetch_ms;
    noteAsShot();
    if (replayError) {
      // Keep the source session for disabling an unavailable operation,
      // without presenting the unpatched render as the completed edit.
      set({ retouchError: replayError.message });
      noteError(t('session.retouchSync'), replayError);
      return;
    }
    resolveCurrentFilmEdge();
    platform().log(
      'info',
      `session: open ${JSON.stringify({ call_ms: openCallMs, develop_ms: elapsed(t0),
        save_ms: openTrace?.saveMs, draft_ms: openTrace?.draftMs, selection_ready_ms: openTrace?.prepareMs,
        close_ms: openTrace?.closeMs, queued_ms: openTrace?.queuedMs, staged,
        before_develop_ms: Math.round((t0 - openTrace.started) * 10) / 10,
        retouch_sync_ms: retouchSyncMs, retouch_engine_ms: retouch?.elapsed_ms,
        retouch_applied: retouch?.applied_count, retouch_cache_hits: retouch?.cache_hits,
        host_decode_ms: r.timings_ms?.decode, host_upload_ms: r.timings_ms?.open, raw: r.timings_ms?.raw,
        queue_transport_ms: r.timings_ms?.decode !== undefined && r.timings_ms?.open !== undefined
          ? Math.max(0, Math.round((openCallMs - r.timings_ms.decode - r.timings_ms.open) * 10) / 10) : null,
        original_thumbnail_ms: openTrace?.originalMs ?? null,
        core: get().hello?.capabilities?.backend?.render_core })}`,
    );
    recomputeFilmFormat();
    // `recomputeFilmFormat` may have queued a render already.
    if (!renderScheduler.inFlight) await requestPrint();
    if (gen !== frameOpen.current) return;
    if (!navigationV2(get().hello) || originalVisible(get())) void refreshOriginal();
    const sc = get().sidecar;
    if (sc.state === 'unprocessed') {
      set({ sidecar: { ...sc, state: 'processed' } });
      scheduleDerivedSave();
    }
  } catch (e) {
    if (currentFrame(path, gen)) {
      if (navigation.active) navigation.active.trace.status = 'failed';
      noteError(t('session.opening3', { value: baseName(path) }), e);
    }
  } finally {
    if (gen === frameOpen.current) {
      set({ developing: false });
      if (navigationV2(get().hello) && get().engineSession && !navigation.pending) void scheduleAdjacentPrefetch();
      resumePreviewsWhenIdle();
    }
  }
}

const { solveNow, cancelSolve } = createAutoSolve({
  store: sessionStore, sync: renderSync, requestPrint, noteError,
  resetFilters: () => setParams(p => ({ ...p, yFilterShift: 0, mFilterShift: 0 })),
});
export { solveNow };

export function resetParams() {
  const s = get();
  if (s.batchExporting || !s.selection) return;
  const defaults = newSidecar();
  resetUndoCoalescing(0);
  pushUndo();
  // One undo entry for the full capture setup; crop and Post-Dev stay put.
  restore({ ...s.sidecar, pair: s.pair, curatedLookId: undefined, params: defaults.params, decode: defaults.decode, placementNeedsFit: false });
  recomputeFilmFormat();
}
export function resetAdjustments() {
  adjustments().resetAdjustments();
}
export function resetCrop() {
  geometryActions().resetCrop();
}

/** Commit the draft crop and return to normal editing. */
export function applyCrop() {
  geometryActions().applyCrop();
}

/** Leave crop mode without keeping any of this session's crop/rotate edits. */
export function cancelCrop() {
  geometryActions().cancelCrop();
}

/** Restore the frame's original geometry (full frame, no rotation/flips). */
export function resetCropToOriginal() {
  geometryActions().resetCropToOriginal();
}

// ---------------------------------------------------------------- clipboard

let clipboardActionsCache: ClipboardActions | null = null;
function clipboardActions(): ClipboardActions {
  clipboardActionsCache ??= createClipboardActions({
    get, set, newEditorSidecar, filmStageSidecar,
    hasDraft: hasPendingEdits,
    validTargets: validEditorTargets,
    processVersions: hostProcessVersions,
    resetUndoCoalescing: () => resetUndoCoalescing(0),
    pushUndo, scheduleSave, scheduleRedecode,
    requestPrint: () => { void requestPrint(); },
  });
  return clipboardActionsCache;
}

export function copySettings() {
  clipboardActions().copySettings();
}

function validEditorTargets(explicit?: readonly string[]) {
  const s = get();
  const targets = explicit ?? (s.selection ? [s.selection, ...s.picked] : []);
  const { source, filter, open } = flowStore.getState();
  if (!targets.length || open || (source && targets.some(p => p !== s.selection))) return false;
  if (!filter.ratingMin && filter.label === 'all' && filter.flag === 'all') return true;
  const allowed = new Set(visibleStrip(s.frames));
  return targets.every(p => allowed.has(p));
}

export function pasteSettings(): Promise<void> {
  if (!validEditorTargets()) {
    set({ status: t('flow.blocked') });
    return Promise.resolve();
  }
  return clipboardActions().pasteSettings();
}

export function syncSettings(groups = get().clipboardGroups): Promise<void> {
  if (flowStore.getState().source || !validEditorTargets()) {
    set({ status: t('flow.blocked') });
    return Promise.resolve();
  }
  return clipboardActions().syncSettings(groups);
}

// --------------------------------------------------------------------- view

export { ZOOM_STEPS } from '@shared/zoom';

export function setView(v: Partial<ViewState>, opts?: { deferDetail?: boolean }) {
  updateView(v, opts);
}

function updateView(v: Partial<ViewState>, opts?: { deferDetail?: boolean; pointerPan?: boolean }) {
  if (navigation.viewChange(v)) return;
  const before = viewLongEdge(get());
  mergeView(set, get, v);
  const after = viewLongEdge(get());
  const pan = before === after && needsDetail(get());
  if (opts?.deferDetail || pan) {
    if (pan || before !== after || renderScheduler.zoomDetailPending()) {
      return renderScheduler.scheduleZoomDetail(() => {
        // A request already in flight may have delivered the new center
        // while we waited. Never use an older generation to confirm a pan.
        if (opts?.pointerPan) {
          const s = get();
          const tile = detailFor(frameImages.print);
          if (tile && isCurrentPrint(tile.image, s) && printViewport(s) && !needsDetail(s)) return;
        }
        if (hostViews() && !get().batchExporting) void requestPrint();
        if (originalVisible(get())) void refreshOriginal();
      });
    }
    return;
  }
  // A move that needs no tile must not cancel a pending wheel render.
  if (opts?.pointerPan && renderScheduler.zoomDetailPending()) return;
  renderScheduler.clearZoomDetail();
  if (hostViews() && before !== after && !get().batchExporting) void requestPrint();
  if (originalVisible(get())) void refreshOriginal();
}
/** Bind queued pointer moves to the photo and view that accepted the drag.
 * Wheel zoom and programmatic panTo have no explicit end of gesture. */
export function beginCanvasPan() {
  const { selection, engineSession, tool, sidecar, view } = get();
  const opened = frameOpen.current;
  const settled = !renderScheduler.zoomDetailPending();
  let expected = view;
  let flush: (() => void) | undefined;
  function current(s: SessionState) {
    return s.view === expected && s.selection === selection && s.engineSession === engineSession &&
      frameOpen.current === opened && !navigation.pending && s.tool === tool;
  }
  return {
    move(center: Pick<ViewState, 'cx' | 'cy'>) {
      if (!current(get())) return;
      flush = updateView(center, { pointerPan: true });
      expected = get().view;
    },
    finish() {
      const s = get();
      if (!flush || !settled || !current(s) || !engineSession || s.view.zoom !== 1 ||
          s.sidecar !== sidecar || s.redecoding || s.retouchActive || renderScheduler.inFlight ||
          renderScheduler.localEditActive || renderScheduler.decodePending() || renderScheduler.pairPending() ||
          !s.nativeSize || Math.max(s.nativeSize.width, s.nativeSize.height) <= previewEdge() ||
          !printViewport(s) || !needsDetail(s) ||
          !shouldMapOutputGamut(s, renderProcessVersion(sidecar, hostProcessVersions(s)), effectiveNoFilm(s))) return;
      flush();
    },
  };
}
export function zoomToFit() {
  setView({ fit: true, cx: 0.5, cy: 0.5 });
}
export function zoomTo(zoom: number) {
  setView({ fit: false, zoom: clampZoom(zoom, currentFitZoom) });
}
/** `fitZoom` is the zoom the fit currently implies (the canvas knows it). */
export function zoomStep(dir: 1 | -1, fitZoom: number) {
  const view = navigation.pending?.view ?? get().view;
  const cur = view.fit ? fitZoom : view.zoom;
  const next = steppedZoom(cur, dir, fitZoom);
  if (next !== cur) setView({ fit: false, zoom: next });
}
export { currentFitZoom };
export function noteCanvasPx(width: number, height: number) {
  const c = get().canvasPx;
  if (c.width === width && c.height === height) return;
  const before = viewLongEdge(get());
  resizeCanvas(set, get, width, height);
  if (hostViews() && (before !== viewLongEdge(get()) || needsDetail(get())) && !get().batchExporting) void requestPrint();
  if (originalVisible(get())) void refreshOriginal();
}
export function noteFitZoom(z: number) {
  applyFitZoom(set, get, z);
}

export function setTool(tool: Tool) {
  if (get().batchExporting && (tool === 'crop' || get().tool === 'crop')) return;
  clearMaskEditing();
  if (tool === 'crop' && get().pair) { togglePairPlacing(); return; }
  if (tool === 'select' && get().pairPlacing) { togglePairPlacing(); return; }
  const previous = get().tool;
  const leavingRetouch = get().retouchActive;
  if (tool === 'crop' && previous !== 'crop') set({ cropSnapshot: startCrop(get().sidecar.geometry) });
  if (previous === 'crop' && tool !== 'crop') {
    undoBoundary();
    geometryActions().finishCrop();
    undoBoundary();
    set({ cropSnapshot: null, autoLevelStatus: { phase: 'idle' } });
  }
  if (previous === 'neutral' && tool !== 'neutral') {
    renderScheduler.bumpNeutral();
    neutralPairSide = null;
    if (neutralPreviousOriginal !== null) set({ showingOriginal: neutralPreviousOriginal });
    neutralPreviousOriginal = null;
  }
  set({ tool, ...(leavingRetouch ? { retouchActive: false } : {}) });
  if (tool === 'crop') void refreshOriginal();
  if (((previous !== tool && (previous === 'crop' || tool === 'crop')) || (leavingRetouch && !get().sidecar.noFilm))
    && hostViews() && !get().batchExporting) {
    void requestPrint();
  }
}
export function setOriginal(on: boolean) {
  if (on && sourceGeometryFor(get().sidecar.params, get().sidecar.geometry, get().gate, get().sidecar.noFilm)) return;
  showOriginal(set, on);
  if (on) void refreshOriginal();
}
export function toggleCompare() {
  if (sourceGeometryFor(get().sidecar.params, get().sidecar.geometry, get().gate, get().sidecar.noFilm)) return;
  setComparingState(set, !get().comparing);
  if (get().comparing) void refreshOriginal();
}
export function setComparePosition(p: number) {
  setComparePositionState(set, get, p);
}

export function cycleReviewLights() {
  const next = { on: 'dim', dim: 'off', off: 'on' } as const;
  set({ reviewLights: next[get().reviewLights] });
}

export function restoreReviewLights() {
  set({ reviewLights: 'on' });
}

export function toggleClippingWarnings() {
  set({ clippingWarnings: !get().clippingWarnings });
}

export function setPages(p: PagePatch) {
  applyPagePatch(p, { get, set, pairComplete, foregroundWork, resumePreviewsWhenIdle });
}
export function setStatus(status: string) {
  set({ status });
}

// --------------------------------------------------------------------- boot

const hostLifecycle = createHostLifecycle({
  get,
  set,
  foregroundWork,
  clearSubjectCache: () => sessionRuntime.clearSubjectCache(),
  queueImportPreviews,
  resumePreviewsWhenIdle,
  reopenSelection() {
    const { selection, engineSession } = get();
    if (!selection) return;
    if (engineSession) {
      set({ engineSession: null });
      renderSync.sentParams = null;
    }
    if (navigation.pending) return;
    const generation = beginFrame();
    void develop(selection, generation);
  },
  invalidateRedecode() {
    redecodeGen++;
    pendingRedecodeReason = null;
  },
  resetSentParams: () => { renderSync.sentParams = null; },
});

export async function refreshPackCatalog() {
  const prevSegmentationInstalled = get().segmentationModelInstalled;
  const packList = await packPort().list().catch(() => null);
  const packs = packList?.packs ?? [];
  const isUsableModel = (pack: { kind?: string | null; disabled?: boolean; blocked?: boolean; active?: string | null; version?: string | null }) =>
    pack.kind === 'model' && !pack.disabled && !pack.blocked && Boolean(pack.active ?? pack.version);
  const segmentationModelInstalled = packs.some((pack) =>
    isUsableModel(pack) && (pack.modelTask == null || pack.modelTask === 'subject-segmentation'),
  );
  const inpaintFastModelInstalled = packs.some((pack) =>
    isUsableModel(pack) && pack.modelTask === 'inpaint-fast',
  );
  const inpaintSmartModelInstalled = packs.some((pack) =>
    isUsableModel(pack) && pack.modelTask === 'inpaint-smart',
  );
  const packStocks: Stock[] = packs.flatMap((pack) => (pack.stocks ?? []).map((stock): Stock => ({
    id: stock.id,
    name: stock.name ?? stock.id,
    stage: stock.stage ?? 'filming',
    use: stock.use ?? 'still',
    type: stock.type ?? null,
    targetPrint: stock.targetPrint ?? null,
    monochrome: stock.monochrome === true,
    hasPreviewLUT: false,
    pack: { id: pack.id, version: pack.version },
  })));
  set({ catalog: await loadCatalog(packStocks), segmentationModelInstalled, inpaintFastModelInstalled, inpaintSmartModelInstalled });
  const s = get();
  if (segmentationModelInstalled !== prevSegmentationInstalled) {
    sessionRuntime.clearSubjectCache();
    const hasSubjectMask = (s.sidecar.adjustments.local ?? []).some((l) => l.kind === 'subject');
    if (hasSubjectMask && hostViews() && s.engineSession && !s.batchExporting) {
      void requestPrint();
    }
  }
  const refs = profileRefs(s.sidecar);
  if (!s.selection || !refs.length) return;
  // Installing, disabling or removing a version may invalidate the native
  // roots without changing the pinned sidecar ids. Preserve the last pixels,
  // but force subsequent engine work to revalidate that exact selection.
  cancelSolve();
  renderSync.configuredProfileRefKey = null;
  renderScheduler.invalidate();
  try {
    const { missing } = await resolveProfileRoots(refs);
    if (get().selection !== s.selection || profileRefKey(profileRefs(get().sidecar)) !== profileRefKey(refs)) return;
    if (missing.length) reportStaleProfiles(missing);
    else if (get().stalePacks.length) set({ stalePacks: [] });
  } catch (e) {
    if (get().selection === s.selection && profileRefKey(profileRefs(get().sidecar)) === profileRefKey(refs))
      noteError(t('session.checkingPinnedProfiles'), e);
  }
}

export function canCloseWindow(): boolean {
  return !hasPendingEdits() && !get().cropSnapshot;
}

export async function prepareWindowClose(): Promise<boolean> {
  cancelSolve();
  if (await saveBeforeLeaving()) {
    if (canCloseWindow()) return true;
    // Publishing savingEdits=false can itself enqueue an edit. Drain once
    // more, without accepting a crop opened after the close request.
    if (!get().cropSnapshot && !get().externalEditConflict && await flushSave() && canCloseWindow()) return true;
  }
  await platform().message(t('session.editsCouldNotBeSaved'), get().lastError ??
    t('session.yourEditsAreStillOpenTryClosing'), 'warning');
  return false;
}

export async function boot() {
  // Polarity must be known before a ready notification opens a sidecar.
  // An empty, still-loading catalog is not evidence that a film is negative.
  await refreshPackCatalog();
  await hostLifecycle.connect();
  platform().onOpenPaths((paths) => void openPaths(paths));
  platform().onDrop((paths) => void openPaths(paths));
  const launch = await platform().takeLaunchPaths();
  if (launch.length) await openPaths(launch);
  if (platform().kind === 'browser') window.addEventListener('beforeunload', () => void saveBeforeLeaving());
  if (platform().kind === 'tauri' && !agentPollTimer) {
    void pollAgentChanges();
    agentPollTimer = setInterval(() => void pollAgentChanges(), 2000);
    window.addEventListener('focus', () => void pollAgentChanges());
  }
}

export const { syncAiRuntimeFromSettings } = hostLifecycle;

settingsStore.subscribe((next, prev) => {
  if (
    next.aiEpPreference !== prev.aiEpPreference
    || next.aiIdleTimeoutSecs !== prev.aiIdleTimeoutSecs
    || next.aiSmartCliPath !== prev.aiSmartCliPath
    || next.aiSmartModelPath !== prev.aiSmartModelPath
  ) {
    void syncAiRuntimeFromSettings();
  }
});

export function _internals() {
  return { get, set };
}

/** Upstream menu actions use the native view path and its cache invalidation. */
export const pickFilmStock = selectFilmStock;
export const noFilmShown = (s: Pick<SessionState, 'sidecar' | 'pair'>) => s.sidecar.noFilm && !s.pair;
export function setNoFilm(on: boolean) { if (get().sidecar.noFilm !== on) toggleNoFilm(); }
export function resetFilmStock() {
  if (get().batchExporting) return;
  resetUndoCoalescing(0);
  if (hasCuratedLook(get().sidecar)) return selectFilmStock('kodak_portra_400');
  setParams((p) => ({ ...p, filmStock: 'kodak_portra_400' }));
}

// The library hands a page to the editor through app/openCollection, never by
// importing this module: that dependency direction is what the arch gate checks.
registerOpenCollectionHandler(openCollection);
export function hasPendingEdits() {
  return sidecarPersistence.hasPendingWrites || get().externalEditConflict;
}
registerSelectionReader(() => get().selection, hasPendingEdits, () => navigation.pending?.path);
