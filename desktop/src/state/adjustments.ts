// adjustments.ts — the Layer 2 edit door, out of the session store.
//
// A grade changes the print's display output, not the film: the engine reuses
// its print cache. A half-frame hole carries its own adjustments, so that
// branch goes through the pair door. Undo, save and the render request stay
// injected; a local slider can cap the interaction frame to the canvas.

import { ADJUSTMENTS_DEFAULT, type Adjustments } from '@shared/adjustments';
import { jsonEqual } from '@shared/params';
import type { HalfFramePair } from '@shared/pair';
import { shownAdjustments, type FilmState } from './film';

export interface AdjustmentActionState extends FilmState {
  batchExporting: boolean;
  canvasPx: { width: number; height: number };
}

export interface AdjustmentActionDeps<S extends AdjustmentActionState> {
  get(): S;
  set(partial: Partial<S>): void;
  pushUndo(): void;
  scheduleSave(): void;
  hostViews(): boolean;
  /** A local grade closes the gap between interaction and the quiet full frame. */
  scheduleLocalFull(): void;
  requestPrint(opts?: { full?: boolean; longEdge?: number }): void;
  updatePair(fn: (pair: HalfFramePair) => HalfFramePair): void;
}

export interface AdjustmentActions {
  setAdjustments(fn: (a: Adjustments) => Adjustments, opts?: { coalesce?: boolean; full?: boolean; longEdge?: number; render?: boolean }): void;
  resetAdjustments(): void;
}

export function createAdjustmentActions<S extends AdjustmentActionState>(deps: AdjustmentActionDeps<S>): AdjustmentActions {
  const { get, set } = deps;

  function setAdjustments(fn: (a: Adjustments) => Adjustments,
                          opts: { coalesce?: boolean; full?: boolean; longEdge?: number; render?: boolean } = {}) {
    const s = get();
    if (s.batchExporting) return;
    if (s.pair && s.pairLayer !== 'film' && s.pair[s.pairLayer]) {
      const side = s.pairLayer, next = fn(shownAdjustments(s));
      deps.updatePair((p) => ({ ...p, [side]: { ...p[side]!, adjustments: next } })); return;
    }
    const next = fn(s.sidecar.adjustments);
    if (jsonEqual(next, s.sidecar.adjustments)) return;
    if (!opts.coalesce) deps.pushUndo();
    set({ sidecar: { ...s.sidecar, adjustments: next } } as Partial<S>);
    deps.scheduleSave();
    if (opts.render !== false && deps.hostViews() && !s.batchExporting) {
      const full = opts.full !== false;
      // A local slider must not render the 4096 px preview tier while the fitted
      // canvas is much smaller: the wait would be seen as "nothing happens until
      // I release". Cap the interaction frame to the visible canvas; the full
      // frame still lands after the quiet window.
      const longEdge = full ? opts.longEdge
        : Math.max(640, Math.min(2048, Math.max(s.canvasPx.width, s.canvasPx.height) || 1280));
      deps.requestPrint({ full, longEdge });
      if (!full) deps.scheduleLocalFull();
    }
  }

  return {
    setAdjustments,
    resetAdjustments() {
      setAdjustments(() => ({ ...ADJUSTMENTS_DEFAULT }));
    },
  };
}