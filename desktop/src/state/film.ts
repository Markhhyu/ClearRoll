// film.ts — the read model of the open frame: which half-frame hole has focus,
// and what the camera / enlarger controls see for it.
//
// The first film/camera slice. The state still lives in `Sidecar`; these are
// the pure selectors every panel and action reads, so the pairing rules stop
// being duplicated between the rails and the session.

import type { Adjustments } from '@shared/adjustments';
import type { FilmParams } from '@shared/params';
import { PAIR_SIDES, type HalfFramePair, type PairLayer, type PairSide } from '@shared/pair';
import type { DecodeSettings, Sidecar } from '@shared/sidecar';

export interface FilmState {
  sidecar: Sidecar;
  pair: HalfFramePair | null;
  pairLayer: PairLayer;
}

/** The hole the camera controls edit; null when there is no pair. */
export function pairFocus(s: FilmState): PairSide | null {
  if (!s.pair) return null;
  const preferred = s.pairLayer === 'film' ? (s.sidecar.params.placementIsRight ? 'right' : 'left') : s.pairLayer;
  return s.pair[preferred] ? preferred : PAIR_SIDES.find((side) => s.pair![side]) ?? null;
}

export function shownAdjustments(s: FilmState): Adjustments {
  return s.pair && s.pairLayer !== 'film' ? s.pair[s.pairLayer]?.adjustments ?? s.sidecar.adjustments : s.sidecar.adjustments;
}

export function shownDecode(s: FilmState): DecodeSettings {
  const side = pairFocus(s);
  return side ? s.pair![side]!.decode : s.sidecar.decode;
}

/** Camera exposure controls for the focused hole (or the frame itself). */
export function cameraParams(s: FilmState): FilmParams {
  const side = pairFocus(s), hole = side ? s.pair![side] : null;
  return hole ? { ...s.sidecar.params, exposureCompensationEV: hole.exposureEV, exposureBaselineEV: hole.exposureBaselineEV ?? 0, autoExposure: hole.autoExposure,
    autoExposureMethod: hole.meterMethod ?? s.sidecar.params.autoExposureMethod } : s.sidecar.params;
}

/** Enlarger controls for the focused hole (or the frame itself). */
export function enlargerParams(s: FilmState): FilmParams {
  const own = s.pair && s.pairLayer !== 'film' ? s.pair[s.pairLayer]?.print : null;
  return own ? { ...s.sidecar.params, printBrightnessStops: own.brightnessStops, yFilterShift: own.yFilterShift,
    mFilterShift: own.mFilterShift, preflashExposure: own.preflashExposure } : s.sidecar.params;
}