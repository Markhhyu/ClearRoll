// whiteBalance.ts — camera white balance at decode (the Mac's
// `DecodeSettings.WhiteBalance` and `WhiteBalanceBoxes` in `Model/Sidecar.swift`,
// the setters in `Model/Session.swift`), and its wire form (HOST-PROTOCOL §3,
// `open.decode.white_balance`, R2).
//
// The two "As Shot" boxes, as the Mac defines them:
//  - a box is ticked when the decode uses the camera's value for that axis:
//    `As Shot`, or `Custom` pinned exactly to the camera's value (the same
//    picture, so the same state);
//  - ticking pins that axis to the camera's value; both ticked is `As Shot`,
//    one ticked is `Custom` with the other axis where it was;
//  - unticking, or dragging the slider, is `Custom` at the current value;
//  - a preset sets the numbers itself.
// With no As Shot pair known yet (no decode has landed) the boxes read
// unticked and do nothing.

import type { InputColorSpaceOverride } from './protocol.ts';
import {
  decodeCameraProfile,
  decodeLensEffects,
  decodeLensSelection,
  type CameraProfileSetting,
  type ColorCalibrationMode,
  type DecodeSettings,
  type LensEffects,
  type LensOpcodesMode,
} from './sidecar.ts';
import { matchesImportFormat } from './fileTypes.ts';

export type WhiteBalanceMode = 'As Shot' | 'Daylight' | 'Cloudy' | 'Shade' | 'Tungsten' | 'Fluorescent' | 'Custom';
export const WB_MODES: WhiteBalanceMode[] = ['As Shot', 'Daylight', 'Cloudy', 'Shade', 'Tungsten', 'Fluorescent', 'Custom'];
export const WB_KELVIN: Partial<Record<WhiteBalanceMode, number>> = {
  Daylight: 5500,
  Cloudy: 6500,
  Shade: 7500,
  Tungsten: 3200,
  Fluorescent: 4000,
};

/** The slider ranges (the Mac's rows); the wire takes 2000–50000 K. */
export const TEMPERATURE_RANGE: [number, number] = [2000, 12000];
export const TINT_RANGE: [number, number] = [-150, 150];

export interface AsShot {
  temperature: number;
  tint: number;
}

export function modeOf(d: DecodeSettings): WhiteBalanceMode {
  return (WB_MODES as string[]).includes(d.whiteBalance) ? (d.whiteBalance as WhiteBalanceMode) : 'As Shot';
}

/** What the rows show: for As Shot, the camera's pair once a decode reported it. */
export function shownDecode(d: DecodeSettings, asShot: AsShot | null): DecodeSettings {
  if (modeOf(d) === 'As Shot' && asShot) return { ...d, temperature: asShot.temperature, tint: asShot.tint };
  return d;
}

export interface Boxes {
  temp: boolean;
  tint: boolean;
}

export function boxesOf(d: DecodeSettings, asShot: AsShot | null): Boxes {
  if (!asShot) return { temp: false, tint: false };
  const following = modeOf(d) === 'As Shot';
  return { temp: following || d.temperature === asShot.temperature, tint: following || d.tint === asShot.tint };
}

/** One box ticked or unticked (`undefined` leaves a box alone). */
export function applyBoxes(d: DecodeSettings, asShot: AsShot | null, change: Partial<Boxes>): DecodeSettings {
  if (!asShot) return d;
  const b = { ...boxesOf(d, asShot), ...change };
  const base = shownDecode(d, asShot);
  return {
    ...base,
    temperature: b.temp ? asShot.temperature : base.temperature,
    tint: b.tint ? asShot.tint : base.tint,
    whiteBalance: b.temp && b.tint ? 'As Shot' : 'Custom',
  };
}

export function withTemperature(d: DecodeSettings, asShot: AsShot | null, kelvin: number): DecodeSettings {
  return { ...shownDecode(d, asShot), temperature: Math.round(kelvin), whiteBalance: 'Custom' };
}

export function withTint(d: DecodeSettings, asShot: AsShot | null, tint: number): DecodeSettings {
  return { ...shownDecode(d, asShot), tint: Math.round(tint * 10) / 10, whiteBalance: 'Custom' };
}

export function withPreset(d: DecodeSettings, asShot: AsShot | null, mode: WhiteBalanceMode): DecodeSettings {
  const k = WB_KELVIN[mode];
  if (k !== undefined) return { ...d, whiteBalance: mode, temperature: k, tint: 0 };
  if (mode === 'As Shot') return { ...d, whiteBalance: mode, ...(asShot ? { temperature: asShot.temperature, tint: asShot.tint } : {}) };
  return { ...d, whiteBalance: mode };
}

export function isRawPath(path: string): boolean {
  return matchesImportFormat(path, 'raw');
}

export interface WireDecode {
  white_balance?: { mode: 'as_shot' } | { mode: 'custom'; temperature_k: number; tint: number };
  lens_correction?: boolean;
  input_color_space_override?: InputColorSpaceOverride;
  /** WP-3I §6.3: only the corrections switched off; a missing key is on. */
  lens_effects?: LensEffects;
  /**
   * WP-3I §6.2: a manual Lensfun pick. Sent even while `lens_correction` is off:
   * the host matches it for `metadata.lens_correction` either way, which is how the
   * panel learns whether the manual pick is usable before the toggle is turned on.
   */
  lens_selection?: { camera?: string; lens: string; focal_mm?: number; aperture?: number };
  /** WP-3I §2.1-3: consume the DNG's own opcode lists. */
  lens_opcodes?: LensOpcodesMode;
  /** WP-3I §2.1-1: interpolate the DNG's two ColorMatrix/CalibrationIlluminant pairs. */
  color_calibration?: ColorCalibrationMode;
  /** WP-3I §2.1-2: where the profile tables that follow the colour matrix come from. */
  camera_profile?: CameraProfileSetting;
}

/** `open.decode` / `redecode.decode` for RAW or explicit non-RAW input overrides; null otherwise. */
export function decodeWire(d: DecodeSettings, isRaw: boolean): WireDecode | null {
  // §2.1-2: the host applies a `.dcp` to raster inputs as well (the tables follow the
  // matrix, which both paths have), so the profile is sent on either branch.
  const profile = decodeCameraProfile(d.cameraProfile);
  const cameraProfile = profile ? { camera_profile: profile } : {};
  if (!isRaw) {
    const wire = {
      ...(d.inputColorSpaceOverride && d.inputColorSpaceOverride !== 'auto'
        ? { input_color_space_override: d.inputColorSpaceOverride }
        : {}),
      ...cameraProfile,
    };
    return Object.keys(wire).length ? wire : null;
  }
  // WP-3I: every key below is absent at HEAD, so an untouched sidecar sends the same
  // bytes as before and the host keeps its current decode path.
  const lens: WireDecode = {};
  if (d.lensCorrection) {
    lens.lens_correction = true;
    const effects = decodeLensEffects(d.lensEffects);
    if (effects) lens.lens_effects = effects;
  }
  const selection = decodeLensSelection(d.lensSelection);
  if (selection) {
    lens.lens_selection = {
      lens: selection.lens,
      ...(selection.camera ? { camera: selection.camera } : {}),
      ...(selection.focalMm != null ? { focal_mm: selection.focalMm } : {}),
      ...(selection.aperture != null ? { aperture: selection.aperture } : {}),
    };
  }
  if (d.lensOpcodes === 'apply') lens.lens_opcodes = 'apply';
  // §2.1-1/2: a dual-illuminant matrix and a `.dcp` file are decode-stage requests like
  // the lens group above, so HEAD's wire carries none of them either. A DNG's dual
  // matrices are a RAW/DNG request; the host refuses them on a raster source.
  if (d.colorCalibration === 'dng-dual') lens.color_calibration = 'dng-dual';
  Object.assign(lens, cameraProfile);
  if (modeOf(d) === 'As Shot') return { white_balance: { mode: 'as_shot' }, ...lens };
  const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v));
  return { white_balance: { mode: 'custom', temperature_k: clamp(d.temperature, 2000, 50000), tint: clamp(d.tint, -150, 150) }, ...lens };
}
