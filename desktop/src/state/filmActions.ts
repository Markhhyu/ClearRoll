// filmActions.ts — the Layer 1 editing door, out of the session store.
//
// `setParams` is the only way a film parameter changes: it asks the session for
// the film-stage normalisation, pushes undo, runs the film-edge transition,
// saves and requests a render. The stock picks and the bypass toggle are the
// same door with their own guards. Everything the door needs is injected, so
// undo remains the session's and this module stays testable with a fake store.

import { sourceGeometryFor } from '@shared/filmEdge';
import { jsonEqual, pickedFilmParams, type FeatureGate, type FilmParams } from '@shared/params';
import type { StockCatalog } from '@shared/stocks';
import type { Sidecar } from '@shared/sidecar';
import type { FilmState } from './film';

export interface FilmActionState extends FilmState {
  selection: string | null;
  batchExporting: boolean;
  gate: FeatureGate;
  catalog: StockCatalog;
  showingOriginal: boolean;
  comparing: boolean;
}

export interface FilmActionDeps<S extends FilmActionState> {
  get(): S;
  set(partial: Partial<S>): void;
  pushUndo(): void;
  scheduleSave(): void;
  requestPrint(): void;
  /** The session's Layer 1 normalisation (placement → intent, stage rules). */
  filmStageParams(p: FilmParams): FilmParams;
  /** Geometry/held-crop changes when the film edge turns on or off. */
  edgeTransition(sidecar: Sidecar, next: FilmParams): Sidecar;
  resolveCurrentFilmEdge(): void;
  discardModePreview(): void;
  /** A discrete pick must not coalesce with a slider gesture. */
  resetUndoCoalescing(): void;
}

export interface FilmActions {
  setParams(fn: (p: FilmParams) => FilmParams): void;
  selectFilmStock(filmStock: string, keepPaper?: boolean): void;
  toggleNoFilm(): void;
  selectPrintStock(printStock: string): void;
  changeFilmBody(): void;
  advanceFilm(): void;
}

function randomSeed(max = 2147483647) {
  return (crypto.getRandomValues(new Uint32Array(1))[0]! % max) + 1;
}

export function createFilmActions<S extends FilmActionState>(deps: FilmActionDeps<S>): FilmActions {
  const { get, set } = deps;

  function setParams(fn: (p: FilmParams) => FilmParams) {
    const s = get();
    if (s.batchExporting) return;
    const next = deps.filmStageParams(fn(s.sidecar.params));
    if (jsonEqual(next, s.sidecar.params)) return;
    deps.pushUndo();
    set({ sidecar: deps.edgeTransition(get().sidecar, next) } as Partial<S>);
    deps.resolveCurrentFilmEdge();
    if (sourceGeometryFor(get().sidecar.params, get().sidecar.geometry, s.gate, get().sidecar.noFilm))
      set({ showingOriginal: false, comparing: false } as Partial<S>);
    deps.scheduleSave();
    deps.requestPrint();
  }

  return {
    setParams,
    selectFilmStock(filmStock, keepPaper = false) {
      const s = get();
      if (s.batchExporting) return;
      // Stock picks are discrete edits, not a slider gesture to coalesce.
      deps.resetUndoCoalescing();
      if (s.sidecar.noFilm) {
        deps.pushUndo();
        set({ sidecar: { ...s.sidecar, noFilm: false } } as Partial<S>);
        deps.discardModePreview();
      }
      setParams((p) => pickedFilmParams(p, filmStock, get().catalog, keepPaper));
      // Re-picking the same film still exits bypass, even if its params match.
      if (s.sidecar.noFilm) { deps.scheduleSave(); deps.requestPrint(); }
    },
    toggleNoFilm() {
      const s = get();
      if (!s.selection || s.batchExporting || s.pair || (!s.sidecar.noFilm && !s.gate.noFilm)) return;
      deps.resetUndoCoalescing();
      deps.pushUndo();
      set({ sidecar: { ...s.sidecar, noFilm: !s.sidecar.noFilm } } as Partial<S>);
      deps.discardModePreview();
      deps.scheduleSave();
      deps.requestPrint();
    },
    selectPrintStock(printStock) {
      const { catalog, sidecar } = get();
      if (catalog.isPositive(sidecar.params.filmStock) || !catalog.canPrint(sidecar.params.filmStock, printStock)) return;
      setParams((p) => ({ ...p, printStock, scanFilm: false, digitalIntermediate: false }));
    },
    changeFilmBody() {
      setParams((p) => ({ ...p, filmEdge: { ...p.filmEdge, cameraSeed: randomSeed(999) } }));
    },
    advanceFilm() {
      setParams((p) => ({ ...p, filmEdge: { ...p.filmEdge, frameSeed: randomSeed() } }));
    },
  };
}