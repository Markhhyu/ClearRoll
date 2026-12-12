// User-facing edit schema, pinned to FilmParams, Adjustments (incl. local masks),
// Geometry, DecodeSettings, and Sidecar display flags (`noFilm`, `border`).
// Values outside UI/engine ranges are refused, never silently clamped.
import { HSL_BANDS, HSL_RANGE } from '../src/shared/adjustments';
import {
  DODGE_BURN_EV_RANGE,
  DODGE_BURN_MAX_LAYERS,
  LOCAL_GRADE_RANGE,
  type LocalMaskKind,
} from '../src/shared/localAdjust';
import {
  CAMERA_FILTERS,
  DENSITY_GAMMA_RANGE,
  DEVELOPMENT_PUSH_RANGE,
  DEVELOPMENT_TEMPERATURE_RANGE,
  DIFFUSION_FILTER_FAMILIES,
  EFFECT_RANGES,
  ENLARGER_BLUR_RANGE,
  ENLARGER_DICHROICS,
  EXPOSURE_METHODS,
  FILM_EDGE_FORMATS,
  FILM_FRAMES,
  ILLUMINANTS,
  LENS_ASTIGMATISM_RANGE,
  LENS_BLUR_RANGE,
  LENS_CA_RANGE,
  LENS_COMA_RANGE,
  LENS_CURVATURE_RANGE,
  LENS_GLOW_RANGE,
  LENS_LOCA_RANGE,
  OVERSCAN_CARRIERS,
  PAPER_SURFACES,
  GLARE_MODELS,
  HALATION_BASE_MATERIALS,
  PRINT_GRAIN_RANGE,
  ENLARGER_CALLIER_Q_RANGE,
  BW_SILVER_TONES,
  CAMERA_SSF_PROFILES,
  FUJI_FOURTH_LAYER_MODES,
  GRAIN_MODELS,
  SCANNER_MODELS,
  SCANNER_AMOUNT_RANGE,
  SCANNER_BLUR_RANGE,
  TRIX_D76_TIMES,
} from '../src/shared/params';
import { CAMERA_PROFILE_SOURCES, COLOR_CALIBRATION_MODES, LENS_OPCODE_MODES, newSidecar, type Sidecar } from '../src/shared/sidecar';
import type { StockCatalog } from '../src/shared/stocks';
import { WB_MODES } from '../src/shared/whiteBalance';
import { INPUT_COLOR_SPACE_OVERRIDES } from '../src/shared/protocol';
import { LAYER2_RANGES, LOCAL_MASK_KINDS, STOCK_CATALOG_FIELDS } from './schema.generated';

export class Refused extends Error {
  readonly refused = true;
}

export type Document = Pick<Sidecar, 'params' | 'adjustments' | 'geometry' | 'decode' | 'noFilm'> & {
  border: string;
};

export interface Field {
  path: string;
  type: string;
  min?: number;
  max?: number;
  enum?: readonly string[];
  intEnum?: readonly number[];
  bands?: readonly string[];
  readOnly?: string;
  doc: string;
}

export function document(s: Sidecar): Document {
  return structuredClone({
    params: s.params,
    adjustments: s.adjustments,
    geometry: s.geometry,
    decode: s.decode,
    noFilm: s.noFilm,
    border: s.border ?? '',
  });
}

const READ_ONLY_DOCS: Record<string, string> = {
  'params.filmFormatMM': 'Derived by frame size and crop.',
  'params.decodeCurveText': 'Derived from params.decodeCurve control points.',
  'params.placementIsRight': 'Internal half-frame pair placement side.',
  'params.pairSplit': 'Internal half-frame pair split ratio.',
  'params.filmEdge.framing': 'Derived by crop and gate framing.',
  'params.filmEdge.pair': 'Derived from half-frame pair status.',
  'params.filmEdge.seeded': 'Derived by session seed assignment.',
  'params.dateBack.text': 'Derived from capture metadata.',
  'params.dateBack.textB': 'Derived from capture metadata.',
  'params.dateBack.dataText': 'Derived from capture metadata.',
  'params.dateBack.customText': 'Desktop date-back override.',
  'params.dateBack.camera': 'Derived from camera/film format.',
  'params.dateBack.framing': 'Derived by frame framing.',
  'params.dateBack.frameScale': 'Derived by frame framing.',
};

export function fields(catalog: StockCatalog): Field[] {
  const out = new Map<string, Field>();
  const add = (
    path: string,
    type: string,
    range?: readonly number[],
    choices?: readonly string[],
    intEnum?: readonly number[],
  ) =>
    out.set(path, {
      path,
      type,
      doc: path.replaceAll('.', ' / '),
      ...(range ? { min: range[0], max: range[1] } : {}),
      ...(choices ? { enum: choices } : {}),
      ...(intEnum ? { intEnum } : {}),
    });
  const numbers = (prefix: string, entries: Record<string, readonly number[]>) =>
    Object.entries(entries).forEach(([key, r]) => add(`${prefix}.${key}`, 'number', r));
  const bools = (prefix: string, keys: string) =>
    keys.split(' ').forEach((k) => add(prefix ? `${prefix}.${k}` : k, 'boolean'));

  add('noFilm', 'boolean');
  add('border', 'string');

  for (const [key, kind] of Object.entries(STOCK_CATALOG_FIELDS)) {
    add(`params.${key}`, 'string', undefined, catalog[kind].map((stock) => stock.id));
  }
  numbers('params', {
    exposureCompensationEV: [-4, 4],
    exposureBaselineEV: [-6, 6],
    exposureTimeS: [0, 3600],
    sideLengthMM: [1, 500],
    printBrightnessStops: [-3, 3],
    yFilterShift: [-1, 1],
    mFilterShift: [-1, 1],
    preflashExposure: [0, 0.03],
    lensBlurUm: LENS_BLUR_RANGE,
    densityCurveGamma: DENSITY_GAMMA_RANGE,
    scanUnsharpSigma: [0.1, 5],
    scanUnsharpAmount: [0, 4],
    scannerLensBlur: SCANNER_BLUR_RANGE,
    enlargerLensBlur: ENLARGER_BLUR_RANGE,
    printGrainAmount: PRINT_GRAIN_RANGE,
    enlargerCallierQ: ENLARGER_CALLIER_Q_RANGE,
  });
  bools(
    'params',
    'autoExposure grainActive halationActive glareActive scanFilm digitalIntermediate extendedDynamicRange printEffects scannerWhiteCorrection halationRenormalize scannerBlackCorrection',
  );
  add('params.filmSeed', 'integer', [0, 2147483647]);
  add('params.autoExposureMethod', 'string', undefined, EXPOSURE_METHODS);
  add('params.filmFrame', 'string', undefined, [...FILM_FRAMES.map((f) => f.id), 'Custom']);
  add('params.filmSide', 'string', undefined, ['short', 'long']);
  add('params.scanIlluminant', 'string', undefined, ILLUMINANTS);
  add('params.viewingIlluminant', 'string', undefined, ILLUMINANTS);
  add('params.cameraFilter', 'string', undefined, CAMERA_FILTERS);
  add('params.enlargerDichroics', 'string', undefined, ENLARGER_DICHROICS);
  add('params.paperSurface', 'string', undefined, PAPER_SURFACES);
  add('params.glareModel', 'string', undefined, GLARE_MODELS);
  add('params.halationBaseMaterial', 'string', undefined, HALATION_BASE_MATERIALS);
  add('params.bwSilverTone', 'string', undefined, BW_SILVER_TONES);
  add('params.cameraSsfProfile', 'string', undefined, CAMERA_SSF_PROFILES);
  add('params.fujiFourthLayer', 'string', undefined, FUJI_FOURTH_LAYER_MODES);
  add('params.grainModel', 'string', undefined, GRAIN_MODELS);
  add('params.scannerModel', 'string', undefined, SCANNER_MODELS);
  add('params.scannerAmount', 'number', SCANNER_AMOUNT_RANGE);
  add('params.overscanCarrier', 'string', undefined, OVERSCAN_CARRIERS);

  bools('params.development', 'active');
  numbers('params.development', {
    pushStops: DEVELOPMENT_PUSH_RANGE,
    temperatureC: DEVELOPMENT_TEMPERATURE_RANGE,
  });
  add('params.development.trixD76Minutes', 'integer', [0, 12], undefined, TRIX_D76_TIMES);

  bools('params.diffusionFilter', 'active');
  add('params.diffusionFilter.family', 'string', undefined, DIFFUSION_FILTER_FAMILIES);
  add('params.diffusionFilter.strength', 'number', [0, 2]);

  bools('params.lensCharacter', 'active');
  numbers('params.lensCharacter', {
    fieldCurvatureUm: LENS_CURVATURE_RANGE,
    astigmatismUm: LENS_ASTIGMATISM_RANGE,
    fieldExponent: [1, 4],
    sharpRadius: [0, 1],
    comaUm: LENS_COMA_RANGE,
    sphericalAmount: LENS_GLOW_RANGE,
    sphericalUm: [5, 200],
    lateralCaR: LENS_CA_RANGE,
    lateralCaB: LENS_CA_RANGE,
    locaUm: LENS_LOCA_RANGE,
    locaHighlightGate: [0, 4],
  });
  add('params.lensCharacter.locaSign', 'string', undefined, ['purple', 'green']);

  for (const c of ['rgb', 'luma', 'red', 'green', 'blue']) {
    add(`params.decodeCurve.${c}.points`, 'points');
  }

  numbers('params.effects', EFFECT_RANGES);
  bools('params.effects', 'grainLayered antihalationRemoved couplersActive');

  bools('params.filmEdge', 'active');
  add('params.filmEdge.format', 'string', undefined, FILM_EDGE_FORMATS);
  for (const [key, values] of Object.entries({
    view: ['strip', 'carrier'],
    gate: ['auto', 'square', 'rounded', 'eared', 'shouldered', 'kicked'],
    holes: ['white', 'black'],
  })) {
    add(`params.filmEdge.${key}`, 'string', undefined, values);
  }
  for (const key of ['cameraSeed', 'frameSeed']) add(`params.filmEdge.${key}`, 'integer', [0, 2147483647]);
  add('params.filmEdge.frameNumber', 'integer', [0, 99]);
  numbers('params.filmEdge', { fog: [0, 4], leaks: [0, 4], falloff: [0, 1.5], fNumber: [0, 64] });
  add('params.filmEdge.edgeText', 'string');

  bools('params.dateBack', 'active withData');
  for (const [key, values] of Object.entries({
    face: ['lcd', 'dots', 'data'],
    order: ['us', 'japan'],
    placement: ['frame', 'rebate'],
    corner: ['tl', 'tr', 'bl', 'br'],
  })) {
    add(`params.dateBack.${key}`, 'string', undefined, values);
  }
  numbers('params.dateBack', { insetXMM: [0, 30], insetYMM: [0, 30], size: [0.4, 3], brightnessEV: [-2, 8] });

  bools('adjustments', 'enabled');
  numbers('adjustments', LAYER2_RANGES);
  for (const [key, label] of Object.entries({ hue: 'Hue', sat: 'Saturation', lum: 'Luminance' })) {
    const path = `adjustments.hsl.${key}`;
    out.set(path, {
      path, type: 'hsl_bands', bands: HSL_BANDS, min: -HSL_RANGE, max: HSL_RANGE,
      doc: `${label} mixer. Replace all ${HSL_BANDS.length} values in order (${HSL_BANDS.join(', ')}). Zero is neutral.`,
    });
  }
  numbers('adjustments.vignette', { amount: [-100, 100], midpoint: [0, 100] });
  for (const c of ['rgb', 'luma', 'red', 'green', 'blue']) add(`adjustments.curves.${c}.points`, 'points');
  // WP-3D parametric curve: four -100..100 zone sliders. The desktop tone panel
  // writes them together with the `curves.luma.points` they derive; a patch may
  // also set a non-zero slider on its own, because decode/agent merge re-derive
  // the luma points from it. The host never reads `parametric` — it is the
  // slider record, not a second pixel path.
  for (const key of ['highlights', 'lights', 'darks', 'shadows']) {
    const path = `adjustments.curves.parametric.${key}`;
    add(path, 'number', [-100, 100]);
    out.get(path)!.doc = 'Parametric tone slider -100..100. A non-zero record re-derives curves.luma.points; all zeros keeps the stored curve.';
  }
  for (const z of ['master', 'shadows', 'midtones', 'highlights']) {
    numbers(`adjustments.colorBalance.${z}`, { hue: [0, 360], saturation: [0, 1], luminance: [-1, 1] });
  }
  // WP-3D balance: a sibling of the four zones, so it is added beside that
  // loop instead of inside it (the loop's entries are zone-shaped).
  add('adjustments.colorBalance.balance', 'number', [-100, 100]);
  add('adjustments.local', 'local_masks');
  add('adjustments.dodgeBurn', 'dodge_burn_layers');

  numbers('geometry.crop', { x: [0, 1], y: [0, 1], width: [0, 1], height: [0, 1] });
  numbers('geometry', { angle: [-45, 45] });
  add('geometry.quarterTurns', 'integer', [0, 3]);
  bools('geometry', 'flipH flipV');
  add('geometry.aspect', 'string', undefined, [
    'free',
    'original',
    'originalPortrait',
    'square',
    'r3x2',
    'r2x3',
    'r4x3',
    'r3x4',
    'r16x9',
    'r9x16',
    'r5x4',
    'r4x5',
    'r7x5',
    'r5x7',
  ]);

  add('decode.whiteBalance', 'string', undefined, WB_MODES);
  numbers('decode', { temperature: [2000, 12000], tint: [-150, 150] });
  bools('decode', 'lensCorrection');
  add('decode.inputColorSpaceOverride', 'string', undefined, [...INPUT_COLOR_SPACE_OVERRIDES]);
  // WP-3I §6.2/§6.3 + §2.1-3: the lens group. Every one of these is an explicit
  // opt-in, so the agent surface names them; omitting them keeps the host on HEAD.
  add('decode.lensOpcodes', 'string', undefined, [...LENS_OPCODE_MODES]);
  out.get('decode.lensOpcodes')!.doc = 'Consume the DNG embedded lens opcodes. Cannot combine with lensCorrection; the host refuses both.';
  bools('decode.lensEffects', 'distortion tca vignetting');
  for (const key of ['distortion', 'tca', 'vignetting'] as const) {
    out.get(`decode.lensEffects.${key}`)!.doc = `Lensfun ${key} correction. Absent and true are the same (on); only false is stored.`;
  }
  add('decode.lensSelection.lens', 'string');
  add('decode.lensSelection.camera', 'string');
  add('decode.lensSelection.focalMm', 'number', [1, 2000]);
  add('decode.lensSelection.aperture', 'number', [0.5, 64]);
  out.get('decode.lensSelection.lens')!.doc = 'Manual Lensfun lens name; takes precedence over the EXIF lens. Required for a manual pick.';
  out.get('decode.lensSelection.camera')!.doc = 'Manual Lensfun camera name; absent falls back to the EXIF model.';
  out.get('decode.lensSelection.focalMm')!.doc = 'Focal length for the manual pick; absent uses the EXIF focal length.';
  out.get('decode.lensSelection.aperture')!.doc = 'F-number for the manual pick; absent uses the EXIF f-number.';
  // WP-3I §2.1-1/2: the decode-stage colour calibration, also an explicit opt-in.
  add('decode.colorCalibration', 'string', undefined, [...COLOR_CALIBRATION_MODES]);
  out.get('decode.colorCalibration')!.doc = 'Interpolate the DNG two ColorMatrix/CalibrationIlluminant pairs; `decoder` (absent) keeps the single matrix.';
  // The profile is a union (§2.1-2) and this field model has no union type, so the two
  // members are two leaves: `source` picks the branch, `path` is only read for `file`.
  add('decode.cameraProfile.source', 'string', undefined, [...CAMERA_PROFILE_SOURCES]);
  add('decode.cameraProfile.path', 'string');
  out.get('decode.cameraProfile.source')!.doc = 'Camera profile source: `file` (.dcp at `path`) or `embedded` (the DNG own profile). Required for a profile.';
  out.get('decode.cameraProfile.path')!.doc = 'Path of the .dcp for `source: file`; ignored for `embedded`.';

  function walk(v: unknown, path: string) {
    if (out.has(path)) return;
    if (v && typeof v === 'object' && !Array.isArray(v)) {
      for (const [k, x] of Object.entries(v)) walk(x, path ? `${path}.${k}` : k);
    } else {
      out.set(path, {
        path,
        type: typeof v,
        doc: path,
        readOnly: path.startsWith('params.sceneLatitude')
          ? 'Use place_scene: a solved placement must pass the engine Fit.'
          : path.startsWith('params.contrastMask')
            ? 'Tone Mask is withdrawn in this version.'
            : (READ_ONLY_DOCS[path] ?? 'Derived by the application.'),
      });
    }
  }
  walk(document(newSidecar()), '');
  for (const key of ['geometry.lockedRatio', 'geometry.intendedSize']) {
    if (!out.has(key)) out.set(key, { path: key, type: 'derived', doc: key, readOnly: 'Derived by crop and film edge.' });
  }
  return [...out.values()];
}

function validateNumberIn(v: unknown, path: string, lo: number, hi: number): void {
  if (typeof v !== 'number' || !Number.isFinite(v) || v < lo || v > hi) {
    throw new Refused(`${path} must be number in ${lo}..${hi}.`);
  }
}

function validatePoints(v: unknown, path: string): void {
  if (
    !Array.isArray(v) ||
    v.length < 2 ||
    v.length > 256 ||
    v.some(
      (p) =>
        !Array.isArray(p) ||
        p.length !== 2 ||
        p.some((x) => typeof x !== 'number' || !Number.isFinite(x) || x < 0 || x > 1),
    ) ||
    v[0]![0] !== 0 ||
    v.at(-1)![0] !== 1 ||
    v.some((p, i) => i > 0 && p[0] <= v[i - 1]![0])
  ) {
    throw new Refused(`${path} needs 2–256 ascending [x,y] points within 0..1, starting 0 ending 1.`);
  }
}

function validateLocalMasks(v: unknown, path: string): void {
  if (!Array.isArray(v) || v.length > 16) {
    throw new Refused(`${path} must be an array of at most 16 mask objects.`);
  }
  const allowedKeys = new Set([
    'id',
    'kind',
    'x0',
    'y0',
    'x1',
    'y1',
    'cx',
    'cy',
    'radius',
    'radiusY',
    'feather',
    'invert',
    'exposure',
    'contrast',
    'saturation',
    'temperature',
    'tint',
    'highlights',
    'shadows',
    'strokes',
    'brushErase',
    'clarity',
  ]);
  for (let i = 0; i < v.length; i++) {
    const m = v[i];
    const p = `${path}[${i}]`;
    if (!m || typeof m !== 'object' || Array.isArray(m)) {
      throw new Refused(`${p} must be an object.`);
    }
    const obj = m as Record<string, unknown>;
    for (const k of Object.keys(obj)) {
      if (!allowedKeys.has(k)) throw new Refused(`${p}.${k} is not a valid local mask field.`);
    }
    if (typeof obj.id !== 'string' || !obj.id) throw new Refused(`${p}.id must be a non-empty string.`);
    if (typeof obj.kind !== 'string' || !LOCAL_MASK_KINDS.includes(obj.kind as LocalMaskKind)) {
      throw new Refused(`${p}.kind must be ${LOCAL_MASK_KINDS.join(', ')}.`);
    }
    for (const coord of ['x0', 'y0', 'x1', 'y1', 'cx', 'cy']) {
      validateNumberIn(obj[coord], `${p}.${coord}`, -1, 2);
    }
    validateNumberIn(obj.radius, `${p}.radius`, 0.02, 2);
    if (obj.radiusY !== undefined) validateNumberIn(obj.radiusY, `${p}.radiusY`, 0.02, 2);
    validateNumberIn(obj.feather, `${p}.feather`, 0, 2);
    if (typeof obj.invert !== 'boolean') throw new Refused(`${p}.invert must be boolean.`);
    for (const [gk, [lo, hi]] of Object.entries(LOCAL_GRADE_RANGE)) {
      validateNumberIn(obj[gk], `${p}.${gk}`, lo, hi);
    }
    if (obj.clarity !== undefined) validateNumberIn(obj.clarity, `${p}.clarity`, -100, 100);
    if (obj.brushErase !== undefined && typeof obj.brushErase !== 'boolean') {
      throw new Refused(`${p}.brushErase must be boolean.`);
    }
    if (obj.strokes !== undefined) {
      if (!Array.isArray(obj.strokes) || obj.strokes.length > 128) {
        throw new Refused(`${p}.strokes must be an array of at most 128 strokes.`);
      }
      for (let j = 0; j < obj.strokes.length; j++) {
        const st = obj.strokes[j];
        if (!st || typeof st !== 'object' || Array.isArray(st)) {
          throw new Refused(`${p}.strokes[${j}] must be an object.`);
        }
        const so = st as Record<string, unknown>;
        if (!Array.isArray(so.points) || so.points.length === 0 || so.points.length > 4096) {
          throw new Refused(`${p}.strokes[${j}].points must have 1..4096 points.`);
        }
        validateNumberIn(so.radius, `${p}.strokes[${j}].radius`, 0.002, 0.5);
        validateNumberIn(so.feather, `${p}.strokes[${j}].feather`, 0.01, 1);
      }
    }
  }
}

/**
 * Print-side optical dodge/burn (WP-3E). One grade per layer — `ev`, the paper
 * exposure change in stops — plus the WP-3C mask geometry. Refused rather than
 * clamped, like every other agent field; the app itself clamps a decoded
 * sidecar, because a stored file is data, not a request.
 */
function validateDodgeBurnLayers(v: unknown, path: string): void {
  if (!Array.isArray(v) || v.length > DODGE_BURN_MAX_LAYERS) {
    throw new Refused(`${path} must be an array of at most ${DODGE_BURN_MAX_LAYERS} dodge/burn layers.`);
  }
  const allowedKeys = new Set([
    'id',
    'kind',
    'enabled',
    'name',
    'invert',
    'x0',
    'y0',
    'x1',
    'y1',
    'cx',
    'cy',
    'radius',
    'radiusY',
    'angle',
    'feather',
    'ev',
    'strokes',
  ]);
  const [evMin, evMax] = DODGE_BURN_EV_RANGE;
  for (let i = 0; i < v.length; i++) {
    const m = v[i];
    const p = `${path}[${i}]`;
    if (!m || typeof m !== 'object' || Array.isArray(m)) {
      throw new Refused(`${p} must be an object.`);
    }
    const obj = m as Record<string, unknown>;
    for (const k of Object.keys(obj)) {
      if (!allowedKeys.has(k)) throw new Refused(`${p}.${k} is not a valid dodge/burn layer field.`);
    }
    if (typeof obj.id !== 'string' || !obj.id) throw new Refused(`${p}.id must be a non-empty string.`);
    if (typeof obj.kind !== 'string' || !LOCAL_MASK_KINDS.includes(obj.kind as LocalMaskKind)) {
      throw new Refused(`${p}.kind must be ${LOCAL_MASK_KINDS.join(', ')}.`);
    }
    for (const coord of ['x0', 'y0', 'x1', 'y1', 'cx', 'cy']) {
      validateNumberIn(obj[coord], `${p}.${coord}`, -1, 2);
    }
    validateNumberIn(obj.radius, `${p}.radius`, 0.02, 2);
    if (obj.radiusY !== undefined) validateNumberIn(obj.radiusY, `${p}.radiusY`, 0.02, 2);
    if (obj.angle !== undefined) validateNumberIn(obj.angle, `${p}.angle`, -180, 180);
    validateNumberIn(obj.feather, `${p}.feather`, 0, 2);
    if (typeof obj.invert !== 'boolean') throw new Refused(`${p}.invert must be boolean.`);
    if (obj.enabled !== undefined && typeof obj.enabled !== 'boolean') {
      throw new Refused(`${p}.enabled must be boolean.`);
    }
    if (obj.name !== undefined && (typeof obj.name !== 'string' || obj.name.length > 64)) {
      throw new Refused(`${p}.name must be a string of at most 64 characters.`);
    }
    // The net paper exposure change: negative dodges, positive burns.
    validateNumberIn(obj.ev, `${p}.ev`, evMin, evMax);
    if (obj.strokes !== undefined) {
      if (!Array.isArray(obj.strokes) || obj.strokes.length > 128) {
        throw new Refused(`${p}.strokes must be an array of at most 128 strokes.`);
      }
      for (let j = 0; j < obj.strokes.length; j++) {
        const st = obj.strokes[j];
        if (!st || typeof st !== 'object' || Array.isArray(st)) {
          throw new Refused(`${p}.strokes[${j}] must be an object.`);
        }
        const so = st as Record<string, unknown>;
        if (!Array.isArray(so.points) || so.points.length === 0 || so.points.length > 4096) {
          throw new Refused(`${p}.strokes[${j}].points must have 1..4096 points.`);
        }
        validateNumberIn(so.radius, `${p}.strokes[${j}].radius`, 0.002, 0.5);
        validateNumberIn(so.feather, `${p}.strokes[${j}].feather`, 0.01, 1);
      }
    }
  }
}

export function validate(patch: unknown, catalog: StockCatalog): string[] {
  const map = new Map(fields(catalog).map((f) => [f.path, f]));
  const leaves: string[] = [];
  const branches = new Set(
    [...map.keys()].flatMap((p) =>
      p
        .split('.')
        .slice(0, -1)
        .map((_, i) => p.split('.').slice(0, i + 1).join('.')),
    ),
  );
  const object = (x: unknown): x is Record<string, unknown> => !!x && typeof x === 'object' && !Array.isArray(x);
  if (!object(patch)) throw new Refused('The patch must be an object.');
  function walk(v: unknown, path: string) {
    const f = map.get(path);
    if (!f) {
      if (!branches.has(path) || !object(v)) throw new Refused(`${path} is not an editable field or object.`);
      for (const [k, x] of Object.entries(v)) walk(x, `${path}.${k}`);
      return;
    }
    if (f.readOnly) throw new Refused(`${path} is read-only: ${f.readOnly}`);
    if (f.type === 'hsl_bands') {
      const count = f.bands!.length;
      if (!Array.isArray(v) || v.length !== count) throw new Refused(`${path} must contain exactly ${count} numbers.`);
      for (let i = 0; i < count; i++) validateNumberIn(v[i], `${path}[${i}]`, f.min!, f.max!);
    } else if (f.type === 'points') {
      validatePoints(v, path);
    } else if (f.type === 'local_masks') {
      validateLocalMasks(v, path);
    } else if (f.type === 'dodge_burn_layers') {
      validateDodgeBurnLayers(v, path);
    } else if (f.type === 'number' || f.type === 'integer') {
      if (
        typeof v !== 'number' ||
        !Number.isFinite(v) ||
        (f.type === 'integer' && !Number.isInteger(v)) ||
        v < f.min! ||
        v > f.max!
      ) {
        throw new Refused(`${path} must be ${f.type} in ${f.min}..${f.max}.`);
      }
      if (f.intEnum && !f.intEnum.includes(v)) {
        throw new Refused(`${path} must be one of ${f.intEnum.join(', ')}.`);
      }
    } else if (typeof v !== f.type || (f.enum && !f.enum.includes(v as string))) {
      throw new Refused(`${path} must be ${f.enum?.join(', ') ?? f.type}.`);
    }
    leaves.push(path);
  }
  for (const [k, v] of Object.entries(patch)) walk(v, k);
  return leaves;
}

export function merge<T>(original: T, patch: unknown): T {
  if (!patch || typeof patch !== 'object' || Array.isArray(patch)) return structuredClone(patch) as T;
  const out = structuredClone(original) as Record<string, unknown>;
  for (const [k, v] of Object.entries(patch)) {
    if (k === '__proto__' || k === 'prototype' || k === 'constructor') throw new Refused('Invalid object key');
    out[k] = v && typeof v === 'object' && !Array.isArray(v) ? merge(out[k] ?? {}, v) : structuredClone(v);
  }
  return out as T;
}
