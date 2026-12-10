// clipboard.ts — RFC-027's settings clipboard (`Model/SettingsClipboard.swift`):
// what Copy Settings takes and what Paste Settings writes, in groups ticked
// at copy time. Pure: Sidecar in, Sidecar out.
//
// A paste writes *settings, not solved numbers*: the target meters its own
// exposure and fits its own Scene Placement (`placementNeedsFit`).

import type { Sidecar } from './sidecar.ts';
import { jsonEqual } from './params.ts';
import { placementIntent } from './latitude.ts';

export const CLIPBOARD_GROUPS = [
  'filmAndPaper',
  'development',
  'exposure',
  'whiteBalance',
  'filmEffects',
  'printEffects',
  'scannerAndMask',
  'scenePlacement',
  'postGrade',
  'localMasks',
  'geometry',
  'framing',
] as const;
export type ClipboardGroup = (typeof CLIPBOARD_GROUPS)[number];

/** Groups selected by default for Copy/Sync Settings. Per-photo spatial or
 * framing choices (`localMasks`, `geometry`, `framing`) stay opt-in. */
export const DEFAULT_CLIPBOARD_GROUPS: readonly ClipboardGroup[] = [
  'filmAndPaper',
  'development',
  'exposure',
  'whiteBalance',
  'filmEffects',
  'printEffects',
  'scannerAndMask',
  'scenePlacement',
  'postGrade',
];

export const GROUP_PATHS: Record<ClipboardGroup, string[]> = {
  filmAndPaper: ['params.filmStock', 'params.printStock', 'params.scanFilm', 'params.digitalIntermediate', 'params.extendedDynamicRange'],
  development: ['params.development'],
  exposure: ['params.autoExposure', 'params.autoExposureMethod', 'params.exposureCompensationEV', 'params.exposureBaselineEV', 'params.printBrightnessStops'],
  whiteBalance: ['decode.whiteBalance', 'decode.temperature', 'decode.tint', 'params.yFilterShift', 'params.mFilterShift'],
  filmEffects: [
    'params.filmFormatMM',
    'params.filmFrame',
    'params.filmSide',
    'params.sideLengthMM',
    'params.grainActive',
    'params.halationActive',
    'params.glareActive',
    'params.effects',
  ],
  printEffects: ['params.printEffects', 'params.preflashExposure'],
  scannerAndMask: [
    'params.scannerModel',
    'params.scannerAmount',
    'params.scannerWhiteCorrection',
    'params.scannerBlackCorrection',
    'params.scannerLensBlur',
    'params.scanUnsharpSigma',
    'params.scanUnsharpAmount',
    'params.contrastMask',
    'params.enlargerLensBlur',
    'params.enlargerDichroics',
    'params.enlargerCallierQ',
    'params.paperSurface',
    'params.printGrainAmount',
    'params.bwSilverTone',
    'params.scanIlluminant',
    'params.viewingIlluminant',
    'params.cameraFilter',
    'params.cameraSsfProfile',
    'params.fujiFourthLayer',
    'params.grainModel',
    'params.halationBaseMaterial',
    'params.glareModel',
    'params.diffusionFilter',
    'params.lensCharacter',
    'params.decodeCurve',
    'params.decodeCurveText',
  ],
  scenePlacement: ['params.sceneLatitude', 'placementNeedsFit'],
  postGrade: [
    'adjustments.enabled',
    'adjustments.temperature',
    'adjustments.tint',
    'adjustments.exposure',
    'adjustments.contrast',
    'adjustments.brightness',
    'adjustments.saturation',
    'adjustments.highlights',
    'adjustments.shadows',
    'adjustments.blackPoint',
    'adjustments.whitePoint',
    'adjustments.curves',
    'adjustments.colorBalance',
    'adjustments.vignette',
  ],
  localMasks: ['adjustments.local'],
  geometry: ['geometry'],
  framing: ['params.filmEdge', 'params.dateBack', 'params.overscanCarrier', 'border', 'instant'],
};

export interface SettingsClip {
  groups: ClipboardGroup[];
  settings: Sidecar;
  sourceName: string;
}

type Obj = Record<string, unknown>;

function getPath(o: Obj, path: string): unknown {
  return path.split('.').reduce<unknown>((v, k) => (v && typeof v === 'object' ? (v as Obj)[k] : undefined), o);
}
function setPath(o: Obj, path: string, value: unknown): Obj {
  const [head, ...rest] = path.split('.');
  if (!rest.length) return { ...o, [head!]: value };
  return { ...o, [head!]: setPath(((o[head!] as Obj) ?? {}) as Obj, rest.join('.'), value) };
}

/** The clip applied to a target sidecar. */
export function applyClip(clip: SettingsClip, target: Sidecar): Sidecar {
  let out = target as unknown as Obj;
  const src = clip.settings as unknown as Obj;
  for (const g of clip.groups) {
    for (const path of GROUP_PATHS[g]) {
      if (path === 'placementNeedsFit') continue;
      out = setPath(out, path, structuredClone(getPath(src, path)));
    }
    if (g === 'filmAndPaper') {
      // Stock IDs and their exact pack versions are one setting. A missing
      // source pin means built-in, not that the target's older pin wins.
      const packs = { ...((out.packs as Sidecar['packs']) ?? target.packs) };
      for (const kind of ['film', 'print'] as const) {
        const ref = clip.settings.packs?.[kind];
        if (ref) packs[kind] = structuredClone(ref); else delete packs[kind];
      }
      out = setPath(out, 'packs', Object.keys(packs).length ? packs : undefined);
    }
    if (g === 'framing') {
      const packs = { ...((out.packs as Sidecar['packs']) ?? target.packs) };
      const ref = clip.settings.packs?.border;
      if (ref) packs.border = structuredClone(ref); else delete packs.border;
      out = setPath(out, 'packs', Object.keys(packs).length ? packs : undefined);
    }
    if (g === 'scenePlacement') {
      // The pull-backs travel; the fitted curve is the source photograph's own
      // and is re-fitted on the target.
      const sl = placementIntent(clip.settings.params.sceneLatitude);
      out = setPath(out, 'params.sceneLatitude', sl);
      const active = sl.highlightPullBack > 0 || sl.shadowPullBack > 0;
      out = setPath(out, 'placementNeedsFit', active);
    }
  }
  return out as unknown as Sidecar;
}

export function clipChanges(clip: SettingsClip, target: Sidecar): boolean {
  const next = applyClip(clip, target);
  return !jsonEqual(
    {
      p: next.params,
      d: next.decode,
      a: next.adjustments,
      g: next.geometry,
      f: next.placementNeedsFit,
      b: next.border,
      i: next.instant,
      film: next.packs?.film,
      print: next.packs?.print,
      borderPack: next.packs?.border,
    },
    {
      p: target.params,
      d: target.decode,
      a: target.adjustments,
      g: target.geometry,
      f: target.placementNeedsFit,
      b: target.border,
      i: target.instant,
      film: target.packs?.film,
      print: target.packs?.print,
      borderPack: target.packs?.border,
    },
  );
}
