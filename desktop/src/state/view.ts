// view.ts — the first slice out of the session store: what the canvas shows,
// not what the picture is.
//
// The slice owns the state (view, canvas size, fit zoom, original/compare,
// display space) and the pure mutations. `session.ts` keeps the orchestration
// that a mutation triggers (a render request, the original preview) and
// composes the initial state with `VIEW_INITIAL`.

import { clamp } from '@shared/params';
import type { ProofStats, TargetColorSpace } from '@shared/protocol';

export interface SoftProofState {
  enabled: boolean;
  targetColorSpace: TargetColorSpace;
}

export type ReviewLights = 'on' | 'dim' | 'off';

export interface ViewState {
  /** Fit the output to the canvas; when false, `zoom` is native px → device px. */
  fit: boolean;
  zoom: number;
  /** Pan: the output point (0…1) at the canvas centre. */
  cx: number;
  cy: number;
}

export interface ViewSliceState {
  view: ViewState;
  fitZoom: number;
  /** The canvas in device px (the navigator draws the visible part from it). */
  canvasPx: { width: number; height: number };
  showingOriginal: boolean;
  comparing: boolean;
  comparePosition: number;
  displaySpace: 'srgb' | 'display-p3';
  /** Output reported by the current display and canvas, before any photo is drawn. */
  hdrOutput: 'unknown' | 'sdr' | 'standardCanvas' | 'extended';
  /** Last submitted edit frame, independent of the display's capabilities. */
  hdrPreviewActive: boolean;
  reviewLights: ReviewLights;
  clippingWarnings: boolean;
  /** Pure view state for live Develop-canvas soft-proofing; never written to Sidecar. */
  softProof: SoftProofState;
  softProofStats: ProofStats | null;
}

export const VIEW_INITIAL: ViewSliceState = {
  view: { fit: true, zoom: 1, cx: 0.5, cy: 0.5 },
  fitZoom: 1,
  canvasPx: { width: 1, height: 1 },
  showingOriginal: false,
  comparing: false,
  comparePosition: 0.5,
  displaySpace: 'srgb',
  hdrOutput: 'unknown',
  hdrPreviewActive: false,
  reviewLights: 'on',
  clippingWarnings: false,
  softProof: { enabled: false, targetColorSpace: 'sRGB' },
  softProofStats: null,
};

/** The zoom the current fit implies; the canvas measures it and the menus read it. */
export let currentFitZoom = 1;

type Setter<S> = (partial: Partial<S>) => void;
type Getter<S> = () => S;

export function mergeView<S extends ViewSliceState>(set: Setter<S>, get: Getter<S>, v: Partial<ViewState>): void {
  set({ view: { ...get().view, ...v } } as Partial<S>);
}

/** True when the size actually changed. */
export function resizeCanvas<S extends ViewSliceState>(set: Setter<S>, get: Getter<S>, width: number, height: number): boolean {
  const c = get().canvasPx;
  if (c.width === width && c.height === height) return false;
  set({ canvasPx: { width, height } } as Partial<S>);
  return true;
}

export function applyFitZoom<S extends ViewSliceState>(set: Setter<S>, get: Getter<S>, z: number): void {
  currentFitZoom = z;
  if (Math.abs(get().fitZoom - z) > 1e-4) set({ fitZoom: z } as Partial<S>);
}

export function showOriginal<S extends ViewSliceState>(set: Setter<S>, on: boolean): void {
  set({ showingOriginal: on } as Partial<S>);
}

export function setComparing<S extends ViewSliceState>(set: Setter<S>, on: boolean): void {
  set({ comparing: on } as Partial<S>);
}

export function setComparePosition<S extends ViewSliceState>(set: Setter<S>, get: Getter<S>, p: number): void {
  const v = clamp(p, 0, 1);
  if (v !== get().comparePosition) set({ comparePosition: v } as Partial<S>);
}

export function setDisplaySpace<S extends ViewSliceState>(set: Setter<S>, get: Getter<S>, displaySpace: 'srgb' | 'display-p3'): void {
  if (get().displaySpace !== displaySpace) set({ displaySpace } as Partial<S>);
}

export function setSoftProofState<S extends ViewSliceState>(
  set: Setter<S>,
  get: Getter<S>,
  patch: Partial<SoftProofState>,
): boolean {
  const prev = get().softProof;
  const next: SoftProofState = {
    enabled: patch.enabled ?? prev.enabled,
    targetColorSpace: patch.targetColorSpace ?? prev.targetColorSpace,
  };
  if (next.enabled === prev.enabled && next.targetColorSpace === prev.targetColorSpace) return false;
  set({ softProof: next, ...(next.enabled ? {} : { softProofStats: null }) } as Partial<S>);
  return true;
}
