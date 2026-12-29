// geometry.ts — the committed geometry edit, out of the session store.
//
// Draft crop drags are drawn by the canvas; this module owns the moment a
// geometry edit becomes real: undo, the film-edge gate framing, the saved
// per-frame geometry, the effects recompute and the render request. The
// session injects those side effects, so the rule is testable without a store.

import { gateFramed } from '@shared/filmEdge';
import { jsonEqual, type FeatureGate } from '@shared/params';
import { GEOMETRY_DEFAULT, type Geometry } from '@shared/geometry';
import type { HalfFramePair } from '@shared/pair';
import type { Sidecar } from '@shared/sidecar';
import { singleGate } from './displayRecipe';
import { settingsStore } from './settings';

/** Only the crop controls and canvas see this history. The editor's sidecar
 * remains the document for saves, other edits, snapshots and exports. */
export interface CropDraft {
  base: Geometry;
  geometry: Geometry;
  /** A free crop temporarily hidden by a gate enabled during this draft. */
  held?: Geometry;
  undo: Geometry[];
  redo: Geometry[];
  coalescing: boolean;
}

export function startCrop(geometry: Geometry): CropDraft {
  return { base: geometry, geometry, undo: [], redo: [], coalescing: false };
}

/** Geometry history belongs to a single film gate. Never restore a removed
 * or differently shaped lock from that history, even via a local undo. */
export function changeCropGate(draft: CropDraft, base: Geometry, wasFramed: boolean,
  fit: ((g: Geometry) => Geometry) | null): CropDraft {
  const held = wasFramed ? draft.held : draft.geometry;
  const visible = fit ? fit(draft.geometry) : held ?? base;
  const next = startCrop(base);
  if (fit && held) next.held = held;
  if (!jsonEqual(visible, base)) {
    next.geometry = visible;
    next.undo.push(base);
  }
  return next;
}

export function toolGeometry(s: Pick<GeometryActionState, 'cropSnapshot' | 'sidecar' | 'tool'>): Geometry {
  const draft = s.tool === 'crop' && s.cropSnapshot;
  return draft && draft.geometry !== draft.base ? draft.geometry : s.sidecar.geometry;
}

export function stepCrop(draft: CropDraft, direction: 'undo' | 'redo'): CropDraft {
  const from = draft[direction];
  const geometry = from.at(-1);
  if (!geometry) return draft;
  const other = direction === 'undo' ? 'redo' : 'undo';
  return { ...draft, geometry, coalescing: false, [direction]: from.slice(0, -1),
    [other]: [...draft[other], draft.geometry] };
}

export interface GeometryActionState {
  sidecar: Sidecar;
  pair: HalfFramePair | null;
  nativeSize: { width: number; height: number } | null;
  nativeSizePending: boolean;
  retouchActive: boolean;
  gate: FeatureGate;
  selection: string | null;
  savedGeometry: Record<string, Geometry>;
  tool: string;
  batchExporting: boolean;
  cropSnapshot: CropDraft | null;
  autoLevelStatus: { phase: string };
}

export interface GeometryActionDeps<S extends GeometryActionState> {
  get(): S;
  set(partial: Partial<S>): void;
  pushUndo(): void;
  scheduleSave(): void;
  requestPrint(): void;
  recomputeFilmFormat(): void;
  resolveCurrentFilmEdge(): void;
  hostViews(): boolean;
  setTool(tool: string): void;
}

export interface GeometryActions {
  setGeometry(fn: (g: Geometry) => Geometry, opts?: { coalesce?: boolean }): void;
  finishCrop(): void;
  resetCrop(): void;
  applyCrop(): void;
  cancelCrop(): void;
  resetCropToOriginal(): void;
}

export function createGeometryActions<S extends GeometryActionState>(deps: GeometryActionDeps<S>): GeometryActions {
  function setGeometry(fn: (g: Geometry) => Geometry, opts: { coalesce?: boolean } = {}) {
    const s = deps.get();
    if (s.pair || s.batchExporting) return; // a pair's holes are placed independently; batch export locks edits
    const previous = toolGeometry(s);
    let next = fn(previous);
    if (s.nativeSize && singleGate(s)) {
      // Partial resize actions can inherit the old straightening limit.
      // A move or an angle change must retain the existing limit.
      if (next.angle === previous.angle && next.intendedSize === previous.intendedSize &&
          (next.crop.width !== previous.crop.width || next.crop.height !== previous.crop.height))
        next = { ...next, intendedSize: { width: next.crop.width, height: next.crop.height } };
      // Reset clears the lock, so derive the direction from the source.
      if (!s.nativeSizePending)
        next = gateFramed(next, s.sidecar.params.filmEdge, s.nativeSize,
          next.lockedRatio == null ? undefined : next.lockedRatio >= 1);
    }
    if (jsonEqual(next, previous)) return;
    if (s.tool === 'crop') {
      const draft = s.cropSnapshot ?? startCrop(previous);
      const undo = opts.coalesce && draft.coalescing ? draft.undo : [...draft.undo, previous].slice(-60);
      const cropSnapshot: CropDraft = { ...draft, geometry: jsonEqual(next, draft.base) ? draft.base : next,
        undo, redo: [], coalescing: !!opts.coalesce };
      deps.set({ cropSnapshot } as Partial<S>);
      return;
    }
    commit(s, next, opts.coalesce);
  }

  function commit(s: S, next: Geometry, coalesce = false) {
    if (!coalesce) deps.pushUndo();
    deps.set({ sidecar: { ...s.sidecar, geometry: next },
      savedGeometry: s.selection ? { ...s.savedGeometry, [s.selection]: next } : s.savedGeometry } as Partial<S>);
    deps.scheduleSave();
    deps.resolveCurrentFilmEdge();
    if (settingsStore.getState().recalculateEffectsAfterCrop) deps.recomputeFilmFormat();
    if (deps.hostViews() && deps.get().tool !== 'crop' && !deps.get().batchExporting) deps.requestPrint();
  }

  /** Called exactly once on a normal tool exit, before requesting its print. */
  function finishCrop() {
    const s = deps.get();
    if (!s.cropSnapshot || s.batchExporting || s.pair) return;
    const geometry = toolGeometry(s);
    if (!jsonEqual(geometry, s.sidecar.geometry)) commit(s, geometry);
  }

  function resetCrop() {
    setGeometry(() => GEOMETRY_DEFAULT);
  }

  /** Commit the draft crop and return to normal editing. */
  function applyCrop() {
    if (deps.get().batchExporting) return;
    if (deps.get().tool === 'crop') {
      deps.set({ autoLevelStatus: { phase: 'idle' } } as Partial<S>);
      deps.setTool('select');
    }
  }

  /** Discard only the draft. Other edits and their revision may have advanced. */
  function cancelCrop() {
    const s = deps.get();
    if (s.batchExporting || s.tool !== 'crop') return;
    deps.set({ cropSnapshot: null, autoLevelStatus: { phase: 'idle' } } as Partial<S>);
    deps.setTool('select');
  }

  /** Restore the frame's original geometry (full frame, no rotation/flips). */
  function resetCropToOriginal() {
    if (deps.get().batchExporting) return;
    setGeometry(() => GEOMETRY_DEFAULT);
    deps.set({ autoLevelStatus: { phase: 'idle' } } as Partial<S>);
    deps.setTool('select');
  }

  return { setGeometry, finishCrop, resetCrop, applyCrop, cancelCrop, resetCropToOriginal };
}
