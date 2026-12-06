// presets.ts — a preset is a small JSON document holding the film parameters and
// the adjustment layers of one photograph. Applying it is non-destructive: it
// only writes the sidecar of the open photograph, exactly like an edit.
//
// Presets live in one store entry (`Presets/presets.json`), next to the catalog.

import type { Adjustments } from './adjustments';
import { ADJUSTMENTS_DEFAULT } from './adjustments';
import {
  type FilmParams,
  DEVELOPMENT_DEFAULT,
  DIFFUSION_FILTER_DEFAULT,
  EFFECTS_DEFAULT,
  FILM_PARAMS_DEFAULT,
  LENS_CHARACTER_DEFAULT,
} from './params';
import type { PackRef } from './sidecar';

export const PRESETS_STORE_AREA = 'Presets';
export const PRESETS_STORE_NAME = 'presets.json';
export const PRESETS_SCHEMA_VERSION = 1;

export interface Preset {
  id: string;
  name: string;
  createdAt: number;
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

export function createPreset(name: string, params: FilmParams, adjustments: Adjustments, now = Date.now()): Preset {
  return {
    id: presetId(now),
    name: name.trim() || 'Preset',
    createdAt: now,
    params: clone(params),
    adjustments: clone(adjustments),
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
      params: clone(p.params as FilmParams),
      adjustments: clone(p.adjustments as Adjustments),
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
  nameEn: string;
  nameZh: string;
  descriptionEn: string;
  descriptionZh: string;
  params: FilmParams;
  adjustments: Adjustments;
}

function builtinLook(
  id: string,
  nameEn: string,
  nameZh: string,
  descriptionEn: string,
  descriptionZh: string,
  patch: Partial<FilmParams>,
  adjustments: Partial<Adjustments> = {},
): BuiltinPreset {
  return {
    id,
    nameEn,
    nameZh,
    descriptionEn,
    descriptionZh,
    params: clone({ ...FILM_PARAMS_DEFAULT, ...patch }),
    adjustments: clone({ ...ADJUSTMENTS_DEFAULT, ...adjustments }),
  };
}

/** Curated physically grounded film/minilab/optical looks ready for one-click application. */
export const BUILTIN_FILM_PRESETS: readonly BuiltinPreset[] = [
  builtinLook(
    'builtin:portra-minilab-soft',
    'Noritsu Portrait Soft',
    '诺日士人像柔扫',
    'Portra 400 on Portra Endura with EDR highlight roll-off, modeled Noritsu HS-1800 minilab separation, subtle 1/8 Black Pro-Mist, and gentle scanner optics.',
    'Portra 400 配 Portra Endura 相纸，开启 EDR 高光展宽、诺日士 HS-1800 物理建模扫描后端、1/8 黑柔与柔和扫描微柔，适合人像与日常抓拍。',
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
    'Fuji SP3000 Airy',
    '富士 SP3000 通透日系',
    'Pro 400H on Crystal Archive Type II (+1/3 EV overexposed, +0.45 print stops), modeled Frontier SP-3000 Hyper-Tone/Hyper-Sharpness backend, and 1/8 Glimmerglass.',
    'Pro 400H 配富士 Crystal Archive 相纸，适度过曝并提升扩印亮度（+0.45 档），结合富士 Frontier SP-3000 物理建模扫描后端与 1/8 闪柔，呈现通透日系质感。',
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
    'Kodak Gold Vintage Lens',
    '柯达 Gold 暖阳老镜',
    'Gold 200 on Portra Endura with warm yellow filter balance, gentle field curvature, spherical glow, and classic lens CA.',
    'Gold 200 配暖黄偏置与老镜头微场曲、球差柔晕和自然色散，还原暖阳消费卷的生活感。',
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
    'CineStill 800T Cinema Glow',
    'CineStill 800T 电影柔光',
    'CineStill 800T on Vision 2383 print film with physical red back-reflection halation and 1/4 Black Pro-Mist.',
    'CineStill 800T 配 Kodak 2383 电影拷贝相纸、无防光晕红晕与 1/4 黑柔滤镜，突出夜景与逆光电影氛围。',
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
    'Vision3 250D Cinema',
    'Vision3 250D 电影胶片',
    'Kodak Vision3 250D printed to 2383 cinema print stock with clean scanner optics and 1/8 Glimmerglass highlight polish.',
    'Vision3 250D 电影负片印制到 2383 电影发行正片，结合柔和扫描光学与 1/8 闪柔高光柔化。',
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
    'Tri-X 400 Darkroom',
    'Tri-X 400 经典暗房',
    'Kodak Tri-X 400 pushed +1 stop onto Ilford Multigrade IV RC paper with crisp silver-halide grain and optical glare.',
    'Tri-X 400 迫冲 +1 档印制在 Ilford 多级黑白相纸上，配合有机银盐颗粒质感与暗房防光晕柔化。',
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
