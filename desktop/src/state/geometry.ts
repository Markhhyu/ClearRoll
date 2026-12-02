// geometry.ts — the committed geometry edit, out of the session store.
//
// Draft crop drags are drawn by the canvas; this module owns the moment a
// geometry edit becomes real: undo, the film-edge gate framing, the saved
// per-frame geometry, the effects recompute and the render request. The
// session injects those side effects, so the rule is testable without a store.

import { edgeEffective, gateFramed } from '@shared/filmEdge';
import { jsonEqual, type FeatureGate } from '@shared/params';
import type { Geometry } from '@shared/geometry';
import type { HalfFramePair } from '@shared/pair';
import type { Sidecar } from '@shared/sidecar';
import { settingsStore } from './settings';

export interface GeometryActionState {
  sidecar: Sidecar;
  pair: HalfFramePair | null;
  nativeSize: { width: number; height: number } | null;
  gate: FeatureGate;
  selection: string | null;
  savedGeometry: Record<string, Geometry>;
  tool: string;
  batchExporting: boolean;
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
}

export interface GeometryActions {
  setGeometry(fn: (g: Geometry) => Geometry, opts?: { coalesce?: boolean }): void;
}

export function createGeometryActions<S extends GeometryActionState>(deps: GeometryActionDeps<S>): GeometryActions {
  function setGeometry(fn: (g: Geometry) => Geometry, opts: { coalesce?: boolean } = {}) {
    const s = deps.get();
    if (s.pair) return; // a pair's holes are placed independently
    let next = fn(s.sidecar.geometry);
    if (s.nativeSize && edgeEffective(s.sidecar.params.filmEdge, s.gate))
      next = gateFramed(next, s.sidecar.params.filmEdge, s.nativeSize, (next.lockedRatio ?? 1) >= 1);
    if (jsonEqual(next, s.sidecar.geometry)) return;
    if (!opts.coalesce) deps.pushUndo();
    deps.set({ sidecar: { ...s.sidecar, geometry: next },
      savedGeometry: s.selection ? { ...s.savedGeometry, [s.selection]: next } : s.savedGeometry } as Partial<S>);
    deps.scheduleSave();
    deps.resolveCurrentFilmEdge();
    if (settingsStore.getState().recalculateEffectsAfterCrop) deps.recomputeFilmFormat();
    if (deps.hostViews() && deps.get().tool !== 'crop' && !deps.get().batchExporting) deps.requestPrint();
  }
  return { setGeometry };
}