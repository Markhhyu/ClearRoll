import type { StringKey } from './translationKeys';
// presets.ts — a preset is a small JSON document holding the film parameters and
// the adjustment layers of one photograph. Applying it is non-destructive: it
// only writes the sidecar of the open photograph, exactly like an edit.
//
// Presets live in one store entry (`Presets/presets.json`), next to the catalog.

import type { Adjustments } from './adjustments';
import { ADJUSTMENTS_DEFAULT, decodeAdjustments } from './adjustments';
import {
  type FilmParams,
  DEVELOPMENT_DEFAULT,
  DIFFUSION_FILTER_DEFAULT,
  EFFECTS_DEFAULT,
  FILM_PARAMS_DEFAULT,
  LENS_CHARACTER_DEFAULT,
} from './params';
import { DEFAULT_PROCESS_VERSION, LINEAR_PROCESS_VERSION, sidecarProcessVersion, type PackRef, type Sidecar } from './sidecar';

export const PRESETS_STORE_AREA = 'Presets';
export const PRESETS_STORE_NAME = 'presets.json';
export const PRESETS_SCHEMA_VERSION = 1;

export interface Preset {
  id: string;
  name: string;
  createdAt: number;
  /** Source only. Applying a preset never changes the target process. */
  processVersion?: number;
  params: FilmParams;
  adjustments: Adjustments;
  /** Present on a preset that ships in a content pack; those are read-only. */
  pack?: PackRef;
}

export interface PresetsFile {
  schemaVersion: number;
  presets: Preset[];
}

export const EMPTY_PRESETS: PresetsFile = { schemaVersion: PRESETS_SCHEMA_VERSION, presets: [] };

/** A stable, readable id for a new preset. */
export function presetId(now = Date.now(), seed = Math.random()): string {
  const salt = Math.floor(seed * 0xffffff).toString(36).padStart(4, '0');
  return `preset-${now.toString(36)}-${salt}`;
}

function clone<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T;
}

// Missing means a pre-versioning preset. An explicitly malformed version
// must not gain legacy permission to install a look on a linear photo.
export function presetProcessVersion(value: unknown): number | undefined {
  if (value === undefined) return undefined;
  return typeof value === 'number' && Number.isInteger(value) && value > 0 ? value : DEFAULT_PROCESS_VERSION;
}

export function createPreset(name: string, source: Pick<Sidecar, 'params' | 'adjustments' | 'processVersion'>, now = Date.now()): Preset {
  const processVersion = sidecarProcessVersion(source);
  const adjustments = clone(source.adjustments);
  // PV1 keeps a dormant selection for switching back to PV2 on this photo.
  if (processVersion !== LINEAR_PROCESS_VERSION) delete adjustments.lookLut;
  return {
    id: presetId(now),
    name: name.trim() || 'Preset',
    createdAt: now,
    processVersion,
    params: clone(source.params),
    adjustments,
  };
}

/** Tolerant decoder: drops malformed entries instead of losing the whole file. */
export function decodePresets(raw: unknown): PresetsFile {
  const source = raw as Partial<PresetsFile> | null | undefined;
  const list = Array.isArray(source?.presets) ? source!.presets : [];
  const seen = new Set<string>();
  const presets: Preset[] = [];
  for (const item of list) {
    if (!item || typeof item !== 'object') continue;
    const p = item as Partial<Preset>;
    if (typeof p.id !== 'string' || p.id === '' || seen.has(p.id)) continue;
    if (typeof p.name !== 'string') continue;
    if (!p.params || typeof p.params !== 'object' || !p.adjustments || typeof p.adjustments !== 'object') continue;
    seen.add(p.id);
    const pack = p.pack && typeof p.pack === 'object' && typeof p.pack.id === 'string' && typeof p.pack.version === 'string'
      ? { id: p.pack.id, version: p.pack.version } : undefined;
    presets.push({
      id: p.id,
      name: p.name,
      createdAt: typeof p.createdAt === 'number' ? p.createdAt : 0,
      processVersion: presetProcessVersion(p.processVersion),
      params: clone(p.params as FilmParams),
      // Decode through the live schema: a preset saved before a newer control
      // existed (WP-3D's HSL mixer or `curves.parametric`) must apply as a
      // complete `Adjustments`, not leave the panel reading undefined fields.
      adjustments: decodeAdjustments(p.adjustments),
      ...(pack ? { pack } : {}),
    });
  }
  return { schemaVersion: PRESETS_SCHEMA_VERSION, presets };
}

export function encodePresets(file: PresetsFile): PresetsFile {
  return { schemaVersion: PRESETS_SCHEMA_VERSION, presets: file.presets.map((p) => ({ ...p, params: clone(p.params), adjustments: clone(p.adjustments) })) };
}

/** The patch an apply writes into the sidecar. */
export interface PresetPatch {
  params: FilmParams;
  adjustments: Adjustments;
}

export function patchFromPreset(preset: Preset): PresetPatch {
  return { params: clone(preset.params), adjustments: clone(preset.adjustments) };
}

export interface BuiltinPreset {
  id: string;
  name: StringKey;
  description: StringKey;
  params: FilmParams;
  adjustments: Adjustments;
}

function builtinLook(
  id: string,
  name: StringKey,
  description: StringKey,
  patch: Partial<FilmParams>,
  adjustments: Partial<Adjustments> = {},
): BuiltinPreset {
  return {
    id,
    name,
    description,
    params: clone({ ...FILM_PARAMS_DEFAULT, ...patch }),
    adjustments: clone({ ...ADJUSTMENTS_DEFAULT, ...adjustments }),
  };
}

/** Curated physically grounded film/minilab/optical looks ready for one-click application. */
export const BUILTIN_FILM_PRESETS: readonly BuiltinPreset[] = [
  builtinLook(
    'builtin:portra-minilab-soft',
    'presets.portraMinilabSoft.name',
    'presets.portraMinilabSoft.description',
    {
      filmStock: 'kodak_portra_400',
      printStock: 'kodak_portra_endura',
      extendedDynamicRange: true,
      scannerModel: 'noritsu_hs1800',
      scannerLensBlur: 0.45,
      diffusionFilter: { ...DIFFUSION_FILTER_DEFAULT, active: true, family: 'black_pro_mist', strength: 0.125 },
      effects: { ...EFFECTS_DEFAULT, glare: 2.5 },
    },
  ),
  builtinLook(
    'builtin:fuji-sp3000-airy',
    'presets.fujiSp3000Airy.name',
    'presets.fujiSp3000Airy.description',
    {
      filmStock: 'fujifilm_pro_400h',
      printStock: 'fujifilm_crystal_archive_typeii',
      exposureCompensationEV: 0.33,
      printBrightnessStops: 0.45,
      scannerModel: 'frontier_sp3000',
      scannerLensBlur: 0.4,
      yFilterShift: -0.05,
      diffusionFilter: { ...DIFFUSION_FILTER_DEFAULT, active: true, family: 'glimmerglass', strength: 0.125 },
      effects: { ...EFFECTS_DEFAULT, glare: 2.0 },
    },
  ),
  builtinLook(
    'builtin:gold-200-vintage',
    'presets.gold200Vintage.name',
    'presets.gold200Vintage.description',
    {
      filmStock: 'kodak_gold_200',
      printStock: 'kodak_portra_endura',
      scannerLensBlur: 0.5,
      yFilterShift: 0.12,
      lensCharacter: {
        ...LENS_CHARACTER_DEFAULT,
        active: true,
        fieldCurvatureUm: 18,
        sphericalAmount: 0.1,
        sphericalUm: 55,
        lateralCaR: 0.35,
        lateralCaB: -0.35,
      },
      effects: { ...EFFECTS_DEFAULT, halation: 1.25, glare: 3.0 },
    },
  ),
  builtinLook(
    'builtin:cinestill-800t-glow',
    'presets.cinestill800tGlow.name',
    'presets.cinestill800tGlow.description',
    {
      filmStock: 'cinestill_800t',
      printStock: 'kodak_2383',
      scannerLensBlur: 0.35,
      diffusionFilter: { ...DIFFUSION_FILTER_DEFAULT, active: true, family: 'black_pro_mist', strength: 0.25 },
      effects: { ...EFFECTS_DEFAULT, glare: 2.0 },
    },
  ),
  builtinLook(
    'builtin:vision3-250d-cinema',
    'presets.vision3250dCinema.name',
    'presets.vision3250dCinema.description',
    {
      filmStock: 'kodak_vision3_250d',
      printStock: 'kodak_2383',
      scannerLensBlur: 0.35,
      diffusionFilter: { ...DIFFUSION_FILTER_DEFAULT, active: true, family: 'glimmerglass', strength: 0.125 },
      effects: { ...EFFECTS_DEFAULT, glare: 1.5 },
    },
  ),
  builtinLook(
    'builtin:trix-400-darkroom',
    'presets.trix400Darkroom.name',
    'presets.trix400Darkroom.description',
    {
      filmStock: 'kodak_tri_x_400',
      printStock: 'ilford_multigrade_iv_rc',
      development: { ...DEVELOPMENT_DEFAULT, active: true, pushStops: 1 },
      scannerLensBlur: 0.35,
      effects: { ...EFFECTS_DEFAULT, grain: 1.1, glare: 2.0 },
    },
  ),
];

export function patchFromBuiltinPreset(preset: BuiltinPreset): PresetPatch {
  return { params: clone(preset.params), adjustments: clone(preset.adjustments) };
}
