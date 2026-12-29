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
  cropSnapshot: Geometry | null;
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
  resetCrop(): void;
  applyCrop(): void;
  cancelCrop(): void;
  resetCropToOriginal(): void;
}

export function createGeometryActions<S extends GeometryActionState>(deps: GeometryActionDeps<S>): GeometryActions {
  function setGeometry(fn: (g: Geometry) => Geometry, opts: { coalesce?: boolean } = {}) {
    const s = deps.get();
    if (s.pair || s.batchExporting) return; // a pair's holes are placed independently; batch export locks edits
    const previous = s.sidecar.geometry;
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
    if (jsonEqual(next, s.sidecar.geometry)) return;
    if (!opts.coalesce) deps.pushUndo();
    deps.set({ sidecar: { ...s.sidecar, geometry: next },
      savedGeometry: s.selection ? { ...s.savedGeometry, [s.selection]: next } : s.savedGeometry } as Partial<S>);
    deps.scheduleSave();
    deps.resolveCurrentFilmEdge();
    if (settingsStore.getState().recalculateEffectsAfterCrop) deps.recomputeFilmFormat();
    if (deps.hostViews() && deps.get().tool !== 'crop' && !deps.get().batchExporting) deps.requestPrint();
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

  /** Leave crop mode without keeping any of this session's crop/rotate edits. */
  function cancelCrop() {
    const s = deps.get();
    if (s.batchExporting || s.tool !== 'crop') return;
    const snapshot = s.cropSnapshot;
    if (!snapshot) { deps.setTool('select'); return; }
    deps.set({
      sidecar: { ...s.sidecar, geometry: snapshot },
      savedGeometry: s.selection ? { ...s.savedGeometry, [s.selection]: snapshot } : s.savedGeometry,
      cropSnapshot: null,
      autoLevelStatus: { phase: 'idle' },
    } as Partial<S>);
    deps.resolveCurrentFilmEdge();
    if (settingsStore.getState().recalculateEffectsAfterCrop) deps.recomputeFilmFormat();
    deps.scheduleSave();
    deps.setTool('select');
  }

  /** Restore the frame's original geometry (full frame, no rotation/flips). */
  function resetCropToOriginal() {
    if (deps.get().batchExporting) return;
    setGeometry(() => GEOMETRY_DEFAULT);
    deps.set({ autoLevelStatus: { phase: 'idle' } } as Partial<S>);
    deps.setTool('select');
  }

  return { setGeometry, resetCrop, applyCrop, cancelCrop, resetCropToOriginal };
}
