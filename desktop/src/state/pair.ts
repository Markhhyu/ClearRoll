// pair.ts — the half-frame edit door, out of the session store.
//
// Every hole edit goes through `updatePair`: it round-trips the pair through
// the shared decoder (so a malformed edit cannot land), pushes undo at the
// gesture's boundary, marks the frame stale, saves and asks for a render —
// deferred while a slider is still moving. The session injects those effects.

import { jsonEqual, type FilmParams } from '@shared/params';
import { decodePair, encodePair, type HalfFramePair } from '@shared/pair';
import type { Sidecar } from '@shared/sidecar';

export interface PairActionState {
  pair: HalfFramePair | null;
  sidecar: Sidecar;
  batchExporting: boolean;
}

export interface PairActionDeps<S extends PairActionState> {
  get(): S;
  set(partial: Partial<S>): void;
  pushUndo(): void;
  /** The step boundary owns the undo boundary: drop the coalescing window. */
  resetUndoCoalescing(): void;
  resolveCurrentFilmEdge(): void;
  scheduleSave(): void;
  /** Any older render is obsolete; drop its timer and bump the generation. */
  markStale(): void;
  /** Defer while a slider is moving; the caller owns the timer. */
  requestPrint(defer: boolean): void;
}

export interface PairActions {
  updatePair(fn: (pair: HalfFramePair) => HalfFramePair, opts?: { step?: boolean; defer?: boolean; params?: FilmParams; coalesce?: boolean }): void;
}

export function createPairActions<S extends PairActionState>(deps: PairActionDeps<S>): PairActions {
  function updatePair(fn: (pair: HalfFramePair) => HalfFramePair,
                      opts: { step?: boolean; defer?: boolean; params?: FilmParams; coalesce?: boolean } = {}) {
    const s = deps.get(); if (!s.pair || s.batchExporting) return;
    const next = decodePair(encodePair(fn(s.pair)));
    if (!next || (jsonEqual(next, s.pair) && (!opts.params || jsonEqual(opts.params, s.sidecar.params)))) return;
    if (opts.step) deps.resetUndoCoalescing();
    // Canvas pointer-down owns the undo boundary for the whole gesture, even
    // when its moves span more than the ordinary 500 ms edit debounce.
    if (!opts.coalesce) deps.pushUndo();
    deps.set({ pair: next, sidecar: { ...s.sidecar, params: opts.params ?? s.sidecar.params, state: 'stale' } } as Partial<S>);
    deps.resolveCurrentFilmEdge(); deps.scheduleSave();
    deps.markStale();
    deps.requestPrint(!!opts.defer);
  }
  return { updatePair };
}