// filmActions.ts — the Layer 1 editing door, out of the session store.
//
// `commit` is the only way a film parameter changes: it asks the session for
// the film-stage normalisation, pushes undo, runs the film-edge transition,
// saves and requests a render. The stock picks, the bypass toggle and the
// camera/enlarger controls are the same door with their own guards. Everything
// they need is injected, so undo and the pair update stay the session's.

import { sourceGeometryFor } from '@shared/filmEdge';
import { cleanFilmRecipe, stockRecipe } from '@shared/filmLook';
import type { BuiltinPreset } from '@shared/presets';
import { placementKneeIssue } from '@shared/latitude';
import { jsonEqual, applyAEMethod, clamp, sceneLatitudeForWire, type AEMethod, type FeatureGate, type FilmParams } from '@shared/params';
import { PAIR_SIDES, printTrim, type HalfFramePair } from '@shared/pair';
import { packRefsFor } from '@shared/packRefs';
import type { StockCatalog } from '@shared/stocks';
import type { Sidecar } from '@shared/sidecar';
import { cameraParams, enlargerParams, pairFocus, type FilmState } from './film';
import type { LatitudeState } from './latitude';
import type { HistoryState } from './history';

export interface FilmActionState extends FilmState, HistoryState {
  engineSession: string | null;
  gate: FeatureGate;
  latitude: LatitudeState;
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
  derivedFilmFormat(side: FilmParams['filmSide'], mm: number): number;
  /** Geometry/held-crop changes when the film edge turns on or off. */
  edgeTransition(sidecar: Sidecar, next: FilmParams): Sidecar;
  resolveCurrentFilmEdge(): void;
  discardModePreview(): void;
  /** A discrete pick must not coalesce with a slider gesture. */
  resetUndoCoalescing(): void;
  /** The pair edit door; undo, save and render stay in the session. */
  updatePair(fn: (pair: HalfFramePair) => HalfFramePair, opts?: { step?: boolean; defer?: boolean; params?: FilmParams; coalesce?: boolean }): void;
  /** The metered exposure for the focused hole, when one is available. */
  cameraExposureBaseline(s?: S): number | null;
}

export interface FilmActions {
  /** True when accepted locally, including a valid edit with identical values. */
  setParams(fn: (p: FilmParams) => FilmParams, source?: 'preset'): boolean;
  selectFilmLook(preset: BuiltinPreset): boolean;
  selectFilmStock(filmStock: string, keepPaper?: boolean): void;
  toggleNoFilm(): void;
  selectPrintStock(printStock: string): void;
  changeFilmBody(): void;
  advanceFilm(): void;
  setCamera(fn: (p: FilmParams) => FilmParams, exposureOnly?: boolean): void;
  setCameraMetering(method: AEMethod): void;
  setCameraExposureTotal(total: number): void;
  beginCameraExposureGesture(): (total: number) => void;
  resetCameraExposure(scope?: 'exposure' | 'section'): void;
  setEnlarger(fn: (p: FilmParams) => FilmParams): void;
  resetEnlarger(): void;
}

function randomSeed(max = 2147483647) {
  return (crypto.getRandomValues(new Uint32Array(1))[0]! % max) + 1;
}

export function createFilmActions<S extends FilmActionState>(deps: FilmActionDeps<S>): FilmActions {
  const { get, set } = deps;

  function setParams(fn: (p: FilmParams) => FilmParams, source?: 'preset', coalesce = false) {
    const { sidecar, batchExporting } = get();
    if (batchExporting) return false;
    const recipe = source === 'preset' && sidecar.curatedLookId ? { ...sidecar, curatedLookId: undefined } : sidecar;
    return commit(recipe, fn(sidecar.params), coalesce);
  }

  // Direct edits bypass the placement slider's fit. Reject the complete
  // change before touching history, paired exposures or the save queue.
  function acceptsPlacement(s: S, next: FilmParams) {
    const { enabled, primary } = sceneLatitudeForWire(next, s.gate);
    const refusal = enabled && placementKneeIssue(primary);
    if (!refusal) return true;
    set({ latitude: { ...s.latitude, refusal } } as Partial<S>);
    return false;
  }

  // A look replaces both layers in one undo/save/render. Edge transitions
  // still compare against the old gate, even when the new recipe is a preset.
  function commit(recipe: Sidecar, params = recipe.params, coalesce = false) {
    const s = get();
    const resetGrade = recipe.adjustments !== s.sidecar.adjustments;
    // Stock format is an effect setting. Derive the reset size from the
    // current photo and crop, just as on first open. Pairs resolve it below.
    const next = deps.filmStageParams(resetGrade && !s.pair
      ? { ...params, filmFormatMM: deps.derivedFilmFormat(params.filmSide, params.sideLengthMM) }
      : params);
    if (!acceptsPlacement(s, next)) return false;
    if (jsonEqual(next, s.sidecar.params) &&
        (recipe === s.sidecar || jsonEqual({ ...recipe, params: next }, s.sidecar))) return true;
    if (!coalesce) deps.pushUndo();
    const edge = deps.edgeTransition({ ...recipe, params: s.sidecar.params }, next);
    const derived = packRefsFor(edge.params, get().catalog);
    const packs = { ...edge.packs };
    if (derived?.film) packs.film = derived.film; else delete packs.film;
    if (derived?.print) packs.print = derived.print; else delete packs.print;
    // A slider edit must not drop a pinned border/preset or silently move
    // an unchanged stock forward to the active version.
    if (edge.params.filmStock === s.sidecar.params.filmStock && edge.packs?.film) packs.film = edge.packs.film;
    if (edge.params.printStock === s.sidecar.params.printStock && edge.packs?.print) packs.print = edge.packs.print;
    set({
      sidecar: { ...edge, packs: Object.values(packs).some(Boolean) ? packs : undefined },
      ...(resetGrade ? { layer2NeutralNote: '' } : {}),
    } as Partial<S>);
    if (s.sidecar.noFilm && !edge.noFilm) deps.discardModePreview();
    deps.resolveCurrentFilmEdge();
    if (sourceGeometryFor(get().sidecar.params, get().sidecar.geometry, s.gate, get().sidecar.noFilm))
      set({ showingOriginal: false, comparing: false } as Partial<S>);
    deps.scheduleSave();
    deps.requestPrint();
    return true;
  }

  function setCamera(fn: (p: FilmParams) => FilmParams, exposureOnly = false, coalesce = false) {
    const s = get(), side = pairFocus(s);
    if (!s.pair || !side) { setParams(fn, undefined, coalesce); return; }
    const before = cameraParams(s), next = fn(before), hole = s.pair[side]!;
    let params = s.sidecar.params; let pair = s.pair;
    // The camera profile belongs to the pair. A section reset must change
    // it and the focused exposure in a single undo, save and render.
    if (next.cameraSsfProfile !== before.cameraSsfProfile) {
      params = { ...params, cameraSsfProfile: next.cameraSsfProfile };
      if (!acceptsPlacement(s, params)) return;
    }
    if (!exposureOnly && next.exposureCompensationEV !== hole.exposureEV && hole.exposureScope === 'film') {
      const print = printTrim(params);
      for (const other of PAIR_SIDES) if (pair[other] && !pair[other]!.print) pair = { ...pair, [other]: { ...pair[other]!, print } };
      params = { ...params, printBrightnessStops: clamp(params.printBrightnessStops + next.exposureCompensationEV - hole.exposureEV, -3, 3) };
    }
    pair = { ...pair, [side]: { ...pair[side]!, exposureEV: clamp(next.exposureCompensationEV, -5, 5), exposureBaselineEV: next.exposureBaselineEV, autoExposure: next.autoExposure, meterMethod: next.autoExposureMethod } };
    deps.updatePair(() => pair, { params, defer: true, coalesce });
  }

  function setCameraExposureTotal(total: number, coalesce = false) {
    const baseline = deps.cameraExposureBaseline();
    if (baseline === null || !Number.isFinite(total)) return;
    // The slider owns pre-scene exposure, just like the automatic meter.
    // Moving the legacy post-scene compensation instead would also change
    // print normalization. Preserve that legacy term when opening old recipes.
    setCamera((q) => ({ ...q, autoExposure: false,
      exposureBaselineEV: clamp(total - q.exposureCompensationEV, -64, 64) }), true, coalesce);
  }

  function setEnlarger(fn: (p: FilmParams) => FilmParams) {
    const s = get(); if (!s.pair) { setParams(fn); return; }
    const before = enlargerParams(s), next = fn(before), film = printTrim(s.sidecar.params);
    const changes = (['printBrightnessStops', 'yFilterShift', 'mFilterShift', 'preflashExposure'] as const).filter((k) => next[k] !== before[k]);
    if (!changes.length) return;
    const ownKey = { printBrightnessStops: 'brightnessStops', yFilterShift: 'yFilterShift', mFilterShift: 'mFilterShift', preflashExposure: 'preflashExposure' } as const;
    const bounded = (key: typeof changes[number], value: number) => key === 'printBrightnessStops' ? clamp(value, -3, 3) : key === 'preflashExposure' ? clamp(value, 0, .03) : clamp(value, -1, 1);
    let pair = s.pair, params = s.sidecar.params;
    const side = s.pairLayer !== 'film' && pair[s.pairLayer] ? s.pairLayer : null;
    if (side) {
      for (const other of PAIR_SIDES) if (pair[other] && !pair[other]!.print) pair = { ...pair, [other]: { ...pair[other]!, print: film } };
      let print = { ...pair[side]!.print! };
      for (const key of changes) {
        print = { ...print, [ownKey[key]]: bounded(key, next[key]) };
        if (pair[side]!.printScope === 'film') params = { ...params, [key]: bounded(key, params[key] + next[key] - before[key]) };
      }
      pair = { ...pair, [side]: { ...pair[side]!, print } };
    } else {
      for (const key of changes) {
        const moved = next[key] - before[key]; params = { ...params, [key]: bounded(key, next[key]) };
        for (const other of PAIR_SIDES) if (pair[other]?.print) pair = { ...pair, [other]: { ...pair[other]!, print: { ...pair[other]!.print!, [ownKey[key]]: bounded(key, pair[other]!.print![ownKey[key]] + moved) } } };
      }
    }
    deps.updatePair(() => pair, { params });
  }

  return {
    setParams,
    selectFilmLook(preset) {
      const s = get();
      if (s.batchExporting || !s.selection) return false;
      deps.resetUndoCoalescing();
      return commit(cleanFilmRecipe(s.sidecar, preset));
    },
    selectFilmStock(filmStock, keepPaper = false) {
      const s = get();
      if (s.batchExporting) return;
      deps.resetUndoCoalescing();
      commit(stockRecipe(s.sidecar, filmStock, s.catalog, keepPaper));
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
    setCamera,
    setCameraMetering(method) {
      const p = cameraParams(get());
      if (method === 'custom') {
        const baseline = deps.cameraExposureBaseline();
        if (baseline === null || !p.autoExposure) return;
        deps.resetUndoCoalescing();
        setCamera((q) => ({ ...q, autoExposure: false, exposureBaselineEV: baseline }), true);
      } else {
        if (p.autoExposure && (p.autoExposureMethod ?? 'legacy') === method) return;
        deps.resetUndoCoalescing();
        setCamera((q) => ({ ...applyAEMethod(q, method), exposureBaselineEV: 0, exposureCompensationEV: 0 }), true);
      }
    },
    setCameraExposureTotal,
    /** Only the first accepted change owns a snapshot. A queued move must never
     * follow a switch, an undo or another gesture into a different edit. */
    beginCameraExposureGesture() {
      const initial = get();
      const { selection, undo: startUndo } = initial;
      const side = pairFocus(initial), variant = initial.sidecar.document?.activeVariantId;
      let { engineSession, undo, redo } = initial;
      let cancelled = false;
      return (total: number) => {
        const s = get();
        if (cancelled || !selection || s.batchExporting || s.selection !== selection ||
            (engineSession !== null && s.engineSession !== engineSession) || pairFocus(s) !== side ||
            s.sidecar.document?.activeVariantId !== variant || s.undo !== undo || s.redo !== redo) {
          cancelled = true;
          return;
        }
        // A saved manual exposure can be dragged before open() first replies.
        engineSession ??= s.engineSession;
        const p = cameraParams(s);
        if (!Number.isFinite(total) || (!p.autoExposure && p.exposureBaselineEV + p.exposureCompensationEV === total)) return;
        // A full stack remains at 60 entries. Use its identity, not its length.
        const continuing = undo !== startUndo;
        if (!continuing) deps.resetUndoCoalescing();
        setCameraExposureTotal(total, continuing);
        ({ undo, redo } = get());
      };
    },
    resetCameraExposure(scope = 'exposure') {
      const s = get(), p = cameraParams(s);
      const exposure = p.autoExposure || p.exposureBaselineEV !== 0 || p.exposureCompensationEV !== 0;
      const profile = scope === 'section' && p.cameraSsfProfile !== 'off';
      if (s.batchExporting || (!exposure && !profile)) return;
      deps.resetUndoCoalescing();
      // Do not materialise an inherited metering method on an untouched hole.
      if (!exposure) { setParams(q => ({ ...q, cameraSsfProfile: 'off' })); return; }
      setCamera(q => ({ ...q, autoExposure: false, exposureBaselineEV: 0, exposureCompensationEV: 0,
        cameraSsfProfile: profile ? 'off' : q.cameraSsfProfile }), true);
    },
    setEnlarger,
    resetEnlarger() {
      const s = get(), neutral = { brightnessStops: 0, yFilterShift: 0, mFilterShift: 0, preflashExposure: 0 };
      if (!s.pair) { setEnlarger((p) => ({ ...p, printBrightnessStops: 0, yFilterShift: 0, mFilterShift: 0, preflashExposure: 0 })); return; }
      let pair = s.pair;
      if (s.pairLayer !== 'film' && pair[s.pairLayer]) {
        for (const side of PAIR_SIDES) if (pair[side] && !pair[side]!.print) pair = { ...pair, [side]: { ...pair[side]!, print: printTrim(s.sidecar.params) } };
        pair = { ...pair, [s.pairLayer]: { ...pair[s.pairLayer]!, print: neutral } };
        deps.updatePair(() => pair, { step: true });
      } else {
        for (const side of PAIR_SIDES) if (pair[side]) pair = { ...pair, [side]: { ...pair[side]!, print: null } };
        deps.updatePair(() => pair, { step: true, params: { ...s.sidecar.params, printBrightnessStops: 0, yFilterShift: 0, mFilterShift: 0, preflashExposure: 0 } });
      }
    },
  };
}
