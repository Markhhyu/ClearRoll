// localAdjust.ts — per-photo local adjustments: masked grades applied by the
// native host after the engine has rendered the print. The host owns the pixel
// pass (engine/host/local_adjust.cpp); this module owns the wire shape, the
// validation and the mask maths used by the panel and by the tests.
//
// Mask coordinates are normalised over the rendered frame (after crop,
// rotation and pair layout), so a mask follows the output picture.

import { clamp } from './params.ts';

import { LOCAL_MASK_KINDS } from './params.generated.ts';

export type LocalMaskKind = (typeof LOCAL_MASK_KINDS)[number];

export interface BrushStroke {
  /** Normalised frame coordinates in stroke order. */
  points: [number, number][];
  /** Radius as a fraction of the short side. */
  radius: number;
  /** Edge softness as a fraction of the radius. */
  feather: number;
  /** An erase stroke subtracts coverage. */
  erase?: boolean;
}

export interface LocalAdjustment {
  id: string;
  /** User-facing name; absent means the kind's label. */
  name?: string;
  /** A hidden layer is not rendered and its mask preview is empty. Absent
   *  means visible. */
  enabled?: boolean;
  /** `subject` is separated by the host from the rendered frame; `invert`
   *  selects the background. Its x0/../radius fields are unused. */
  kind: LocalMaskKind;
  /** Linear gradient: the mask ramps from 0 at (x0, y0) to 1 at (x1, y1). */
  x0: number;
  y0: number;
  x1: number;
  y1: number;
  /** Normalised centre; radius is a fraction of frame width. */
  cx: number;
  cy: number;
  radius: number;
  /** Vertical radius in frame heights. Absent in legacy radial masks. */
  radiusY?: number;
  /** Clockwise rotation in degrees (screen coordinates). Absent in legacy radial masks. */
  angle?: number;
  feather: number;
  invert: boolean;
  /** Exposure in EV; the other grades are -100..100 UI units. */
  exposure: number;
  contrast: number;
  saturation: number;
  temperature: number;
  tint: number;
  highlights: number;
  shadows: number;
  /** Grade strength, 1 = as drawn. Absent means 1. */
  opacity?: number;
  /** Local monochrome, 0..100 UI units. Absent means 0. */
  grayscale?: number;
  /** Luma restriction window over log2(Y / midGrey) mapped through [-6, +4]
   *  stops, so the sliders read 0..1 across ten stops around mid grey. The
   *  defaults leave every pixel selected. */
  lumaLow?: number;
  lumaHigh?: number;
  /** Window softness as a fraction of the same stop range. */
  lumaFeather?: number;
  /** Circular hue window in degrees; a tolerance of 0 disables it. */
  colorHue?: number;
  colorTolerance?: number;
  /** Saturation floor that gates the hue window, 0..1. */
  colorSaturation?: number;
  /** Local clarity, -100..100 UI units: adds back the detail a blurred copy of
   *  the frame removed, inside the mask. Part of the PV2 pipeline. */
  clarity?: number;
  /** Up to four boolean shapes folded into this mask (union/intersect/
   *  subtract). The layer keeps one grade for the combined region. */
  components?: LocalMaskComponent[];
  /** Brush strokes (for `brush` layers) or optional Add/Subtract refinement strokes (for `subject` layers). */
  strokes?: BrushStroke[];
  /** Brush UI mode: new strokes subtract coverage. */
  brushErase?: boolean;
  /** Refinement brush size for `subject` layers (normalised width fraction, independent of `radius`). */
  brushRadius?: number;
  /** Refinement brush softness for `subject` layers (0.05..1, independent of subject edge `feather`). */
  brushFeather?: number;
}

export interface LocalGrade {
  exposure: number;
  contrast: number;
  saturation: number;
  temperature: number;
  tint: number;
  highlights: number;
  shadows: number;
}

export const LOCAL_GRADE_DEFAULT: LocalGrade = {
  exposure: 0,
  contrast: 0,
  saturation: 0,
  temperature: 0,
  tint: 0,
  highlights: 0,
  shadows: 0,
};

export const LOCAL_GRADE_RANGE = {
  exposure: [-4, 4] as [number, number],
  contrast: [-100, 100] as [number, number],
  saturation: [-100, 100] as [number, number],
  temperature: [-100, 100] as [number, number],
  tint: [-100, 100] as [number, number],
  highlights: [-100, 100] as [number, number],
  shadows: [-100, 100] as [number, number],
};

const KIND_GEOMETRY: Record<LocalMaskKind, Pick<LocalAdjustment, 'x0' | 'y0' | 'x1' | 'y1' | 'cx' | 'cy' | 'radius'>> = {
  linear: { x0: 0.5, y0: 0.0, x1: 0.5, y1: 1.0, cx: 0.5, cy: 0.5, radius: 0.5 },
  radial: { x0: 0.5, y0: 0.0, x1: 0.5, y1: 1.0, cx: 0.5, cy: 0.5, radius: 0.5 },
  // Subject/background masks have no user geometry; keep neutral values so
  // the wire shape stays identical to the other kinds.
  subject: { x0: 0.5, y0: 0.0, x1: 0.5, y1: 1.0, cx: 0.5, cy: 0.5, radius: 0.5 },
  brush: { x0: 0.5, y0: 0.0, x1: 0.5, y1: 1.0, cx: 0.5, cy: 0.5, radius: 0.5 },
};

let nextId = 1;
let nextDodgeId = 1;

export function createLocalAdjustment(kind: LocalMaskKind): LocalAdjustment {
  return {
    id: `local-${nextId++}`,
    kind,
    ...KIND_GEOMETRY[kind],
    feather: 0.35,
    invert: false,
    ...LOCAL_GRADE_DEFAULT,
  };
}

export function localAdjustmentLabel(a: LocalAdjustment, index: number): string {
  const kind =
    a.kind === 'radial' ? 'Radial'
    : a.kind === 'subject' ? (a.invert ? 'Background' : 'Subject')
    : a.kind === 'brush' ? 'Brush' : 'Linear';
  return `${kind} ${index + 1}`;
}

// ------------------------------------------------------- optical dodge/burn
//
// WP-3E: one layer per mask shape, one grade — the paper exposure change in
// stops. `ev` is the *net* change of the paper exposure inside the mask
// (`m = 2^ΔEV`), negative dodges and positive burns, and the host applies it
// between the print exposure multiply and the paper's H&D curve. There is no
// contrast/saturation/temperature here on purpose: the colour comes from the
// paper's own three curves, not from a per-channel gain.

/** Paper exposure change per layer, in stops (negative dodges, positive burns). */
export const DODGE_BURN_EV_RANGE: [number, number] = LOCAL_GRADE_RANGE.exposure;
/** The host refuses more, so the panel stops adding before it would. */
export const DODGE_BURN_MAX_LAYERS = 16;
export const LOCAL_MAX_LAYERS = 16;

/**
 * A print-side dodge/burn layer (sidecar `adjustments.dodgeBurn`). The mask
 * fields are the WP-3C shape contract — same geometry, same feather, same
 * components — so one shape never means two different weights. `opacity`,
 * `grayscale`, the luma window and the colour window are deliberately absent:
 * at this stage the picture is `log10(H)` and has no luma or hue to gate on.
 */
export interface DodgeBurnLayer {
  /** UI selection, rename and undo; never reaches the pixels. */
  id: string;
  kind: LocalMaskKind;
  /** A hidden layer contributes nothing. Absent means visible. */
  enabled?: boolean;
  /** User-facing name; absent means the kind's label. */
  name?: string;
  /** Inverts the shape, exactly as `LocalAdjustment.invert` does. */
  invert?: boolean;
  x0: number;
  y0: number;
  x1: number;
  y1: number;
  cx: number;
  cy: number;
  radius: number;
  radiusY?: number;
  angle?: number;
  feather: number;
  /** Brush strokes, or a subject mask's add/subtract refinement strokes. */
  strokes?: BrushStroke[];
  /** Up to four boolean shapes folded into this mask. */
  components?: LocalMaskComponent[];
  /** Paper exposure change over the mask, in stops: `-4…+4`, absent/0 = none. */
  ev: number;
}

/** A fresh layer with the kind's neutral geometry and no exposure change. */
export function createDodgeBurnLayer(kind: LocalMaskKind): DodgeBurnLayer {
  return {
    id: `dodge-${nextDodgeId++}`,
    kind,
    ...KIND_GEOMETRY[kind],
    feather: 0.35,
    invert: false,
    ev: 0,
  };
}

export function clampDodgeBurnLayer(a: DodgeBurnLayer): DodgeBurnLayer {
  return {
    ...a,
    ...(typeof a.name === 'string' && a.name.trim() ? { name: a.name.trim().slice(0, 64) } : {}),
    ...(typeof a.enabled === 'boolean' ? { enabled: a.enabled } : {}),
    x0: clamp(a.x0, -1, 2),
    y0: clamp(a.y0, -1, 2),
    x1: clamp(a.x1, -1, 2),
    y1: clamp(a.y1, -1, 2),
    cx: clamp(a.cx, -1, 2),
    cy: clamp(a.cy, -1, 2),
    radius: a.kind === 'brush' ? clamp(a.radius, BRUSH_RADIUS_MIN, BRUSH_RADIUS_MAX) : clamp(a.radius, 0.02, 2),
    ...(a.radiusY !== undefined && { radiusY: clamp(a.radiusY, 0.02, 2) }),
    ...(a.angle !== undefined && { angle: clamp(a.angle, -180, 180) }),
    feather: clamp(a.feather, 0, 2),
    invert: a.invert === true,
    ev: clamp(a.ev, DODGE_BURN_EV_RANGE[0], DODGE_BURN_EV_RANGE[1]),
    ...(Array.isArray(a.components) && a.components.length > 0 ? { components: clampComponents(a.components) } : {}),
    ...(a.kind === 'brush' && { strokes: clampBrush(a.strokes) }),
    ...(a.kind === 'subject' && Array.isArray(a.strokes) && a.strokes.length > 0 && { strokes: clampBrush(a.strokes) }),
  };
}

/**
 * Tolerant decode for sidecars, the same rules `decodeLocalAdjustments` uses: a
 * layer with an unknown kind is dropped, geometry and `ev` are clamped, and at
 * most 16 layers survive. A missing field, a missing array and junk all decode
 * to `[]`, which is what documents written before WP-3E contain.
 */
export function decodeDodgeBurn(raw: unknown): DodgeBurnLayer[] {
  if (!Array.isArray(raw)) return [];
  const out: DodgeBurnLayer[] = [];
  for (const entry of raw) {
    const o = obj(entry);
    const kind = LOCAL_MASK_KINDS.find((value) => value === o.kind);
    if (!kind) continue;
    const id = typeof o.id === 'string' && o.id ? o.id : `dodge-${nextDodgeId++}`;
    const base = createDodgeBurnLayer(kind);
    out.push(
      clampDodgeBurnLayer({
        ...base,
        id,
        ...(typeof o.name === 'string' && o.name.trim() ? { name: o.name } : {}),
        ...(typeof o.enabled === 'boolean' && { enabled: o.enabled }),
        x0: num(o.x0, base.x0),
        y0: num(o.y0, base.y0),
        x1: num(o.x1, base.x1),
        y1: num(o.y1, base.y1),
        cx: num(o.cx, base.cx),
        cy: num(o.cy, base.cy),
        radius: num(o.radius, base.radius),
        ...(typeof o.radiusY === 'number' && Number.isFinite(o.radiusY) && { radiusY: o.radiusY }),
        ...(typeof o.angle === 'number' && Number.isFinite(o.angle) && { angle: o.angle }),
        feather: num(o.feather, base.feather),
        invert: typeof o.invert === 'boolean' ? o.invert : base.invert,
        ev: num(o.ev, 0),
        ...(Array.isArray(o.components) && o.components.length > 0 && { components: clampComponents(o.components) }),
        ...(kind === 'brush' && { strokes: clampBrush(o.strokes) }),
        ...(kind === 'subject' && Array.isArray(o.strokes) && o.strokes.length > 0 && { strokes: clampBrush(o.strokes) }),
      }),
    );
    if (out.length >= DODGE_BURN_MAX_LAYERS) break;
  }
  // Re-seed ids so freshly created layers never collide with decoded ones.
  for (const layer of out) {
    const match = /^dodge-(\d+)$/.exec(layer.id);
    if (match) nextDodgeId = Math.max(nextDodgeId, Number(match[1]) + 1);
  }
  return out;
}

/**
 * Does any layer still move the paper exposure? A hidden layer or one at 0 EV
 * changes no pixel, so the host must never be asked to inject a map for it.
 */
export function dodgeBurnActive(layers: readonly DodgeBurnLayer[] | null | undefined): boolean {
  return !!layers?.some((layer) => layer.enabled !== false && Number.isFinite(layer.ev) && layer.ev !== 0);
}

function num(v: unknown, fallback: number): number {
  return typeof v === 'number' && Number.isFinite(v) ? v : fallback;
}

function obj(v: unknown): Record<string, unknown> {
  return v && typeof v === 'object' && !Array.isArray(v) ? (v as Record<string, unknown>) : {};
}

export const BRUSH_RADIUS_MIN = 0.0005;
export const BRUSH_RADIUS_MAX = 0.3;
export const BRUSH_SLIDER_MAX = 0.2;

/** Shared by saved recipes, strict agent edits and the native contract generator. */
export const LOCAL_OPTION_RANGE = {
  clarity: [-100, 100], opacity: [0, 1], grayscale: [0, 100],
  lumaLow: [-0.5, 1.5], lumaHigh: [-0.5, 1.5], lumaFeather: [0, 0.5],
  colorHue: [0, 360], colorTolerance: [0, 180], colorSaturation: [0, 1],
  brushRadius: [BRUSH_RADIUS_MIN, BRUSH_RADIUS_MAX], brushFeather: [0.05, 1],
} as const;

/** Quadratic slider curve: half the track covers 0.05%..5.0% for fine edge work. */
export function brushSliderToRadius(t: number): number {
  const u = clamp(t, 0, 1);
  return BRUSH_RADIUS_MIN + u * u * (BRUSH_SLIDER_MAX - BRUSH_RADIUS_MIN);
}

export function radiusToBrushSlider(radius: number): number {
  const r = clamp(radius, BRUSH_RADIUS_MIN, BRUSH_SLIDER_MAX);
  return Math.sqrt((r - BRUSH_RADIUS_MIN) / (BRUSH_SLIDER_MAX - BRUSH_RADIUS_MIN));
}

export function formatBrushRadius(radius: number): string {
  const pct = radius * 100;
  if (pct < 1) return `${pct.toFixed(2)}%`;
  if (pct < 5) return `${pct.toFixed(1)}%`;
  return `${Math.round(pct)}%`;
}

export function parseBrushRadiusToSlider(text: string): number | null {
  const cleaned = text.replaceAll('−', '-').replace(',', '.').trim();
  const n = Number.parseFloat(cleaned);
  if (!Number.isFinite(n)) return null;
  return radiusToBrushSlider(clamp(n / 100, BRUSH_RADIUS_MIN, BRUSH_SLIDER_MAX));
}

function clampBrush(raw: unknown): BrushStroke[] {
  if (!Array.isArray(raw)) return [];
  const out: BrushStroke[] = [];
  for (const entry of raw.slice(0, 128)) {
    const o = obj(entry);
    const points: [number, number][] = [];
    if (Array.isArray(o.points)) {
      for (const point of o.points.slice(0, 4096)) {
        if (!Array.isArray(point) || point.length < 2) continue;
        const x = Number(point[0]), y = Number(point[1]);
        if (!Number.isFinite(x) || !Number.isFinite(y)) continue;
        points.push([clamp(x, 0, 1), clamp(y, 0, 1)]);
      }
    }
    if (!points.length) continue;
    out.push({
      points,
      radius: clamp(num(o.radius, 0.04), BRUSH_RADIUS_MIN, 0.5),
      feather: clamp(num(o.feather, 0.5), 0.01, 1),
      ...(o.erase === true && { erase: true }),
    });
  }
  return out;
}

export function clampLocalAdjustment(a: LocalAdjustment): LocalAdjustment {
  return {
    ...a,
    ...(typeof a.name === 'string' && a.name.trim() ? { name: a.name.trim().slice(0, 64) } : {}),
    ...(typeof a.enabled === 'boolean' ? { enabled: a.enabled } : {}),
    x0: clamp(a.x0, -1, 2),
    y0: clamp(a.y0, -1, 2),
    x1: clamp(a.x1, -1, 2),
    y1: clamp(a.y1, -1, 2),
    cx: clamp(a.cx, -1, 2),
    cy: clamp(a.cy, -1, 2),
    radius: a.kind === 'brush' ? clamp(a.radius, BRUSH_RADIUS_MIN, BRUSH_RADIUS_MAX) : clamp(a.radius, 0.02, 2),
    ...(a.radiusY !== undefined && { radiusY: clamp(a.radiusY, 0.02, 2) }),
    ...(a.angle !== undefined && { angle: clamp(a.angle, -180, 180) }),
    feather: clamp(a.feather, 0, 2),
    exposure: clamp(a.exposure, ...LOCAL_GRADE_RANGE.exposure),
    contrast: clamp(a.contrast, ...LOCAL_GRADE_RANGE.contrast),
    saturation: clamp(a.saturation, ...LOCAL_GRADE_RANGE.saturation),
    temperature: clamp(a.temperature, ...LOCAL_GRADE_RANGE.temperature),
    tint: clamp(a.tint, ...LOCAL_GRADE_RANGE.tint),
    highlights: clamp(a.highlights, ...LOCAL_GRADE_RANGE.highlights),
    shadows: clamp(a.shadows, ...LOCAL_GRADE_RANGE.shadows),
    ...(typeof a.opacity === 'number' && Number.isFinite(a.opacity) ? { opacity: clamp(a.opacity, ...LOCAL_OPTION_RANGE.opacity) } : {}),
    ...(typeof a.grayscale === 'number' && Number.isFinite(a.grayscale) ? { grayscale: clamp(a.grayscale, ...LOCAL_OPTION_RANGE.grayscale) } : {}),
    ...(typeof a.lumaLow === 'number' && Number.isFinite(a.lumaLow) ? { lumaLow: clamp(a.lumaLow, ...LOCAL_OPTION_RANGE.lumaLow) } : {}),
    ...(typeof a.lumaHigh === 'number' && Number.isFinite(a.lumaHigh) ? { lumaHigh: clamp(a.lumaHigh, ...LOCAL_OPTION_RANGE.lumaHigh) } : {}),
    ...(typeof a.lumaFeather === 'number' && Number.isFinite(a.lumaFeather)
      ? { lumaFeather: clamp(a.lumaFeather, ...LOCAL_OPTION_RANGE.lumaFeather) } : {}),
    ...(typeof a.colorHue === 'number' && Number.isFinite(a.colorHue) ? { colorHue: clamp(a.colorHue, ...LOCAL_OPTION_RANGE.colorHue) } : {}),
    ...(typeof a.colorTolerance === 'number' && Number.isFinite(a.colorTolerance)
      ? { colorTolerance: clamp(a.colorTolerance, ...LOCAL_OPTION_RANGE.colorTolerance) } : {}),
    ...(typeof a.colorSaturation === 'number' && Number.isFinite(a.colorSaturation)
      ? { colorSaturation: clamp(a.colorSaturation, ...LOCAL_OPTION_RANGE.colorSaturation) } : {}),
    ...(typeof a.clarity === 'number' && Number.isFinite(a.clarity) ? { clarity: clamp(a.clarity, ...LOCAL_OPTION_RANGE.clarity) } : {}),
    ...(Array.isArray(a.components) && a.components.length > 0 ? { components: clampComponents(a.components) } : {}),
    ...(a.kind === 'brush' && { strokes: clampBrush(a.strokes) }),
    ...(a.kind === 'subject' && Array.isArray(a.strokes) && a.strokes.length > 0 && { strokes: clampBrush(a.strokes) }),
    ...((a.kind === 'brush' || a.kind === 'subject') && a.brushErase === true ? { brushErase: true } : {}),
    ...(a.kind === 'subject' && typeof a.brushRadius === 'number' && Number.isFinite(a.brushRadius)
      ? { brushRadius: clamp(a.brushRadius, ...LOCAL_OPTION_RANGE.brushRadius) } : {}),
    ...(a.kind === 'subject' && typeof a.brushFeather === 'number' && Number.isFinite(a.brushFeather)
      ? { brushFeather: clamp(a.brushFeather, ...LOCAL_OPTION_RANGE.brushFeather) } : {}),
  };
}

// Tolerant decode for sidecars; unknown layers are dropped rather than
// poisoning the whole photo's edit state.
export function decodeLocalAdjustments(raw: unknown): LocalAdjustment[] {
  if (!Array.isArray(raw)) return [];
  const out: LocalAdjustment[] = [];
  for (const entry of raw) {
    const o = obj(entry);
    const kind = LOCAL_MASK_KINDS.find((value) => value === o.kind);
    if (!kind) continue;
    const id = typeof o.id === 'string' && o.id ? o.id : `local-${nextId++}`;
    const base = createLocalAdjustment(kind);
    out.push(
      clampLocalAdjustment({
        ...base,
        id,
        ...(typeof o.name === 'string' && o.name.trim() ? { name: o.name } : {}),
        ...(typeof o.enabled === 'boolean' && { enabled: o.enabled }),
        x0: num(o.x0, base.x0),
        y0: num(o.y0, base.y0),
        x1: num(o.x1, base.x1),
        y1: num(o.y1, base.y1),
        cx: num(o.cx, base.cx),
        cy: num(o.cy, base.cy),
        radius: num(o.radius, base.radius),
        ...(typeof o.radiusY === 'number' && Number.isFinite(o.radiusY) && { radiusY: o.radiusY }),
        ...(typeof o.angle === 'number' && Number.isFinite(o.angle) && { angle: o.angle }),
        feather: num(o.feather, base.feather),
        invert: typeof o.invert === 'boolean' ? o.invert : base.invert,
        exposure: num(o.exposure, 0),
        contrast: num(o.contrast, 0),
        saturation: num(o.saturation, 0),
        temperature: num(o.temperature, 0),
        tint: num(o.tint, 0),
        highlights: num(o.highlights, 0),
        shadows: num(o.shadows, 0),
        ...(typeof o.opacity === 'number' && Number.isFinite(o.opacity) && { opacity: o.opacity }),
        ...(typeof o.grayscale === 'number' && Number.isFinite(o.grayscale) && { grayscale: o.grayscale }),
        ...(typeof o.lumaLow === 'number' && Number.isFinite(o.lumaLow) && { lumaLow: o.lumaLow }),
        ...(typeof o.lumaHigh === 'number' && Number.isFinite(o.lumaHigh) && { lumaHigh: o.lumaHigh }),
        ...(typeof o.lumaFeather === 'number' && Number.isFinite(o.lumaFeather) && { lumaFeather: o.lumaFeather }),
        ...(typeof o.colorHue === 'number' && Number.isFinite(o.colorHue) && { colorHue: o.colorHue }),
        ...(typeof o.colorTolerance === 'number' && Number.isFinite(o.colorTolerance) && { colorTolerance: o.colorTolerance }),
        ...(typeof o.colorSaturation === 'number' && Number.isFinite(o.colorSaturation) && { colorSaturation: o.colorSaturation }),
        ...(typeof o.clarity === 'number' && Number.isFinite(o.clarity) && { clarity: o.clarity }),
        ...(Array.isArray(o.components) && o.components.length > 0 && { components: clampComponents(o.components) }),
        ...(kind === 'brush' && { strokes: clampBrush(o.strokes) }),
        ...(kind === 'subject' && Array.isArray(o.strokes) && o.strokes.length > 0 && { strokes: clampBrush(o.strokes) }),
        ...((kind === 'brush' || kind === 'subject') && o.brushErase === true ? { brushErase: true } : {}),
        ...(kind === 'subject' && typeof o.brushRadius === 'number' && Number.isFinite(o.brushRadius)
          ? { brushRadius: o.brushRadius } : {}),
        ...(kind === 'subject' && typeof o.brushFeather === 'number' && Number.isFinite(o.brushFeather)
          ? { brushFeather: o.brushFeather } : {}),
      }),
    );
    if (out.length >= LOCAL_MAX_LAYERS) break;
  }
  // Re-seed ids so freshly created layers never collide with decoded ones.
  for (const layer of out) {
    const match = /^local-(\d+)$/.exec(layer.id);
    if (match) nextId = Math.max(nextId, Number(match[1]) + 1);
  }
  return out;
}

function clamp01(v: number): number {
  return v < 0 ? 0 : v > 1 ? 1 : v;
}

// Boolean components: at most four, geometry clamped like a layer's, unknown
// operators and kinds dropped rather than poisoning the photo's edit state.
function clampComponents(raw: unknown): LocalMaskComponent[] {
  if (!Array.isArray(raw)) return [];
  const out: LocalMaskComponent[] = [];
  for (const entry of raw) {
    if (!entry || typeof entry !== 'object') continue;
    const o = entry as Record<string, unknown>;
    const kind = LOCAL_MASK_KINDS.find((value) => value === o.kind);
    const op = (['union', 'intersect', 'subtract'] as const).find((value) => value === o.op);
    if (!kind || !op) continue;
    const num = (value: unknown, fallback: number) =>
      typeof value === 'number' && Number.isFinite(value) ? value : fallback;
    const component: LocalMaskComponent = {
      op,
      kind,
      x0: clamp(num(o.x0, 0.5), -1, 2),
      y0: clamp(num(o.y0, 0), -1, 2),
      x1: clamp(num(o.x1, 0.5), -1, 2),
      y1: clamp(num(o.y1, 1), -1, 2),
      cx: clamp(num(o.cx, 0.5), -1, 2),
      cy: clamp(num(o.cy, 0.5), -1, 2),
      radius: clamp(num(o.radius, 0.3), 0.02, 2),
      feather: clamp(num(o.feather, 0.15), 0, 2),
    };
    if (typeof o.radiusY === 'number' && Number.isFinite(o.radiusY)) component.radiusY = clamp(o.radiusY, 0.02, 2);
    if (typeof o.angle === 'number' && Number.isFinite(o.angle)) component.angle = clamp(o.angle, -180, 180);
    if (o.invert === true) component.invert = true;
    if (kind === 'brush' || kind === 'subject') {
      const strokes = clampBrush(o.strokes);
      if (strokes.length > 0) component.strokes = strokes;
    }
    out.push(component);
    if (out.length >= 4) break;
  }
  return out;
}

function smooth01(v: number): number {
  const t = clamp01(v);
  return t * t * (3 - 2 * t);
}

/** How a boolean component folds into its mask. */
export type MaskCombine = 'union' | 'intersect' | 'subtract';

/** One extra shape in a mask: the layer keeps a single grade for the combined
 *  region. `subject` and `brush` components are supported, but the panel only
 *  offers the two geometric kinds. */
export interface LocalMaskComponent {
  op: MaskCombine;
  kind: LocalMaskKind;
  invert?: boolean;
  x0: number;
  y0: number;
  x1: number;
  y1: number;
  cx: number;
  cy: number;
  radius: number;
  radiusY?: number;
  angle?: number;
  feather: number;
  strokes?: BrushStroke[];
}

/** A component with a sane default: a centred ellipse, or a vertical gradient. */
export function createMaskComponent(kind: LocalMaskKind, op: MaskCombine = 'subtract'): LocalMaskComponent {
  return {
    op,
    kind,
    x0: 0.5, y0: 0.0, x1: 0.5, y1: 1.0,
    cx: 0.5, cy: 0.5, radius: 0.3,
    feather: 0.15,
  };
}

/**
 * The mask geometry a weight needs. Both a local grade and a print-side
 * dodge/burn layer satisfy it, so one evaluator serves both — a shape must not
 * mean two different coverages depending on the panel that drew it.
 */
export type MaskShape = Pick<
  LocalAdjustment,
  'kind' | 'x0' | 'y0' | 'x1' | 'y1' | 'cx' | 'cy' | 'radius' | 'radiusY' | 'angle' | 'feather' | 'strokes' | 'components'
> & { invert?: boolean };

// Client-side mask weight, mirroring engine/host/local_adjust.cpp. Used by the
// tests and by the panel's position readout; the host stays authoritative.
export function maskWeight(a: MaskShape, x: number, y: number, aspect = 1): number {
  let weight = shapeWeight(a, a.kind, x, y, aspect);
  for (const component of a.components ?? []) {
    const other = shapeWeight(component, component.kind, x, y, aspect);
    if (component.op === 'union') weight = weight + other - weight * other;
    else if (component.op === 'intersect') weight *= other;
    else weight *= 1 - other;
  }
  return clamp01(weight);
}

// One shape's own weight, invert included, for the primary mask or a component.
function shapeWeight(
  a: Pick<LocalAdjustment, 'x0' | 'y0' | 'x1' | 'y1' | 'cx' | 'cy' | 'radius' | 'radiusY' | 'angle' | 'feather' | 'strokes'> & { invert?: boolean },
  kind: LocalMaskKind, x: number, y: number, aspect: number,
): number {
  // The host owns the subject/background segmentation (engine/host/subject_mask.cpp);
  // there is no client-side shape to evaluate, and guessing one would make the
  // panel disagree with the rendered frame. Report full weight — `invert` is the
  // host's to apply — so this never crashes or invents a mask.
  if (kind === 'subject') return 1;
  if (kind === 'brush') {
    let weight = 0;
    const invAspect = 1 / Math.max(aspect, 1e-4);
    for (const stroke of a.strokes ?? []) {
      let covered = 0;
      const r = Math.max(stroke.radius, BRUSH_RADIUS_MIN);
      const feather = Math.max(stroke.feather, 0.01) * r;
      for (let i = 0; i < stroke.points.length; ++i) {
        const [px, py] = stroke.points[i]!;
        covered = Math.max(covered, smooth01((r - Math.hypot(x - px, (y - py) * invAspect)) / feather));
        if (i === 0) continue;
        const [qx, qy] = stroke.points[i - 1]!;
        const vx = px - qx, vy = (py - qy) * invAspect;
        const len2 = vx * vx + vy * vy;
        const t = len2 < 1e-12 ? 0 : clamp(((x - qx) * vx + ((y - qy) * invAspect) * vy) / len2, 0, 1);
        const dx = x - (qx + t * vx), dy = (y - qy) * invAspect - t * vy;
        covered = Math.max(covered, smooth01((r - Math.hypot(dx, dy)) / feather));
      }
      if (stroke.erase) weight *= 1 - covered;
      else weight = Math.max(weight, covered);
    }
    return a.invert ? 1 - weight : weight;
  }
  let weight: number;
  if (kind === 'radial') {
    const safeAspect = Math.max(aspect, 1e-4);
    const rx = Math.max(a.radius, 1e-3);
    const effRy = a.radiusY !== undefined ? Math.max(a.radiusY, 1e-3) : rx / safeAspect;
    const ry = Math.max(effRy / safeAspect, 1e-5);
    const vx = x - a.cx;
    const vy = (y - a.cy) / safeAspect;
    const rad = ((a.angle ?? 0) * Math.PI) / 180;
    const cosA = Math.cos(rad);
    const sinA = Math.sin(rad);
    const lx = vx * cosA + vy * sinA;
    const ly = -vx * sinA + vy * cosA;
    const d = Math.hypot(lx / rx, ly / ry);
    const edge = Math.max(a.feather * 0.5, 1e-3);
    weight = smooth01((1 - d) / edge);
  } else {
    const dx = a.x1 - a.x0;
    const dy = a.y1 - a.y0;
    const len2 = dx * dx + dy * dy;
    const t = len2 < 1e-9 ? (x >= a.x0 ? 1 : 0) : ((x - a.x0) * dx + (y - a.y0) * dy) / len2;
    // `feather` is the width of the transition band, as a fraction of the
    // gradient; tiny values collapse it to a hard edge at the midpoint.
    const fe = clamp(a.feather, 0.02, 1);
    weight = smooth01((t - (1 - fe) / 2) / fe);
  }
  return a.invert ? 1 - weight : weight;
}
