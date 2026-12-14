// sidecar.ts — a frame's edits, in the macOS `Sidecar` JSON shape
// (`Model/Sidecar.swift`, schemaVersion 3).
//
// Where it lives is the core's business (`src-tauri/src/files.rs`:
// `<app data>/Sidecars/<file>-<sha256(path)[:16]>.spektra.json`). What is in
// it is this file's. Keys the port does not model (masks, the
// pair's fields) are carried through untouched, so opening a Mac sidecar here
// and saving it does not lose anything the Mac wrote.

import { type Adjustments, ADJUSTMENTS_DEFAULT, decodeAdjustments } from './adjustments.ts';
import { type Geometry, GEOMETRY_DEFAULT, decodeGeometry, encodeGeometry } from './geometry.ts';
import { type InstantCaptionOptions, type InstantDateStyle } from './instantFrame.ts';
import { type FilmParams, FILM_PARAMS_DEFAULT, clamp, decodeFilmParams } from './params.ts';
import { decodeRetouchOps, encodeRetouchOps, type RetouchOp } from './retouch.ts';
import { INPUT_COLOR_SPACE_OVERRIDES, type InputColorSpaceOverride } from './protocol.ts';

/** Current sidecar file-format version written by this build. */
export const CURRENT_SCHEMA_VERSION = 3;

/** Default imaging process version when omitted in legacy/v1 sidecars. */
export const DEFAULT_PROCESS_VERSION = 1;
export const LINEAR_PROCESS_VERSION = 2;
export type ProcessVersion = typeof DEFAULT_PROCESS_VERSION | typeof LINEAR_PROCESS_VERSION;
const processVersions = [DEFAULT_PROCESS_VERSION, LINEAR_PROCESS_VERSION];
export const legacyProcessVersions = [DEFAULT_PROCESS_VERSION] as const;

export type FrameState = 'unprocessed' | 'processed' | 'stale';

/** Per-photograph instant-print appearance overrides; absent fields fall back to app defaults. */
export interface InstantOverrides {
  cardVisible?: boolean;
  captionEnabled?: boolean;
  captionText?: string;
  captionFields?: InstantCaptionOptions;
  development?: number;
  gloss?: number;
}

/**
 * WP-3I §6.3: which of the Lensfun profile's corrections the decode applies.
 * A missing key means on, because that is HEAD's behaviour ("the profile has it,
 * it is on"); only an explicit `false` is stored, so an older sidecar and an
 * untouched one write nothing here.
 */
export interface LensEffects {
  distortion?: boolean;
  tca?: boolean;
  vignetting?: boolean;
}

export const LENS_EFFECT_KEYS = ['distortion', 'tca', 'vignetting'] as const;
export type LensEffectKey = (typeof LENS_EFFECT_KEYS)[number];

/**
 * WP-3I §6.2: a manual Lensfun pick that takes precedence over the EXIF names.
 * `lens` is required; the rest fall back to the file's own metadata.
 */
export interface LensSelection {
  /** Absent: match the EXIF camera model. */
  camera?: string;
  lens: string;
  /** Absent: the EXIF focal length. */
  focalMm?: number;
  /** Absent: the EXIF f-number. */
  aperture?: number;
}

/** WP-3I §2.1-3: the DNG's own embedded lens opcodes; absent means `ignore`. */
export type LensOpcodesMode = 'ignore' | 'apply';
export const LENS_OPCODE_MODES: readonly LensOpcodesMode[] = ['ignore', 'apply'];

export interface DecodeSettings {
  whiteBalance: string;
  temperature: number;
  tint: number;
  lensCorrection: boolean;
  /** Optional non-RAW input colour space override (`auto` / omitted = detect ICC or format). */
  inputColorSpaceOverride?: InputColorSpaceOverride;
  /** WP-3I §6.3: per-correction switches for `lensCorrection`; absent = every one on. */
  lensEffects?: LensEffects;
  /** WP-3I §6.2: manual lens pick; absent = automatic EXIF matching (HEAD). */
  lensSelection?: LensSelection;
  /** WP-3I §2.1-3: consume the DNG's opcode lists; absent = ignore them (HEAD). */
  lensOpcodes?: LensOpcodesMode;
  /** WP-3I §2.1-1: dual-illuminant colour matrices; absent = the decoder's matrix (HEAD). */
  colorCalibration?: ColorCalibrationMode;
  /** WP-3I §2.1-2: a `.dcp` or the DNG's embedded profile; absent = no tables (HEAD). */
  cameraProfile?: CameraProfileSetting;
}

export function isInputColorSpaceOverride(value: unknown): value is InputColorSpaceOverride {
  return typeof value === 'string' && (INPUT_COLOR_SPACE_OVERRIDES as readonly string[]).includes(value);
}

/**
 * Only switched-off corrections are modelled: "all on" is the default, so a value
 * that only repeats defaults decodes to `undefined` and writes nothing back.
 */
export function decodeLensEffects(value: unknown): LensEffects | undefined {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return undefined;
  const o = value as Record<string, unknown>;
  const out: LensEffects = {};
  for (const key of LENS_EFFECT_KEYS) if (o[key] === false) out[key] = false;
  return Object.keys(out).length ? out : undefined;
}

/** A manual pick needs a lens name; blank strings are not a selection. */
export function decodeLensSelection(value: unknown): LensSelection | undefined {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return undefined;
  const o = value as Record<string, unknown>;
  const lens = typeof o.lens === 'string' ? o.lens.trim() : '';
  if (!lens) return undefined;
  const out: LensSelection = { lens };
  if (typeof o.camera === 'string' && o.camera.trim()) out.camera = o.camera.trim();
  if (typeof o.focalMm === 'number' && Number.isFinite(o.focalMm) && o.focalMm > 0) out.focalMm = o.focalMm;
  if (typeof o.aperture === 'number' && Number.isFinite(o.aperture) && o.aperture > 0) out.aperture = o.aperture;
  return out;
}

export function isLensOpcodesMode(value: unknown): value is LensOpcodesMode {
  return value === 'ignore' || value === 'apply';
}

/**
 * WP-3I §2.1-1: interpolate the DNG's two `ColorMatrix`/`CalibrationIlluminant`
 * pairs instead of LibRaw's single matrix. Absent means `decoder`, i.e. HEAD.
 */
export type ColorCalibrationMode = 'decoder' | 'dng-dual';
export const COLOR_CALIBRATION_MODES: readonly ColorCalibrationMode[] = ['decoder', 'dng-dual'];

export function isColorCalibrationMode(value: unknown): value is ColorCalibrationMode {
  return value === 'decoder' || value === 'dng-dual';
}

/**
 * WP-3I §2.1-2: where the HueSatMap/LookTable tables that follow the colour matrix come
 * from — a `.dcp` on disk, or the DNG's own embedded profile. Absent means no camera
 * profile, i.e. the HEAD decode.
 */
export type CameraProfileSetting = { source: 'file'; path: string } | { source: 'embedded' };
export const CAMERA_PROFILE_SOURCES = ['file', 'embedded'] as const;

/** Whitelisted parse: an unknown source, or a `file` source without a path, is no profile. */
export function decodeCameraProfile(value: unknown): CameraProfileSetting | undefined {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return undefined;
  const o = value as Record<string, unknown>;
  if (o.source === 'embedded') return { source: 'embedded' };
  if (o.source !== 'file') return undefined;
  const path = typeof o.path === 'string' ? o.path.trim() : '';
  return path ? { source: 'file', path } : undefined;
}

/** The `.dcp` path of a `file` profile; `undefined` for the embedded source or none. */
export function cameraProfilePath(setting: CameraProfileSetting | undefined): string | undefined {
  return setting?.source === 'file' ? setting.path : undefined;
}

export const DECODE_DEFAULT: DecodeSettings = {
  whiteBalance: 'As Shot',
  temperature: 5500,
  tint: 0,
  lensCorrection: false,
};

export interface PackRef {
  id: string;
  version: string;
}

/** The content packs a frame's choices came from; absent means built-ins. */
export type PackRefs = Partial<Record<'film' | 'print' | 'preset' | 'lut' | 'border' | 'watermark', PackRef>>;

export interface PhotoRecipe {
  schemaVersion: number;
  /** Imaging algorithm version (`1` when omitted); separated from file-format `schemaVersion`. */
  processVersion?: number;
  /** Set when opened from a newer `schemaVersion > CURRENT_SCHEMA_VERSION` (read-only protection). */
  futureSchemaVersion?: number;
  decoder: string;
  decode: DecodeSettings;
  params: FilmParams;
  /** Explicit provenance for a curated look, including after manual edits. */
  curatedLookId?: string;
  adjustments: Adjustments;
  geometry: Geometry;
  /** Per photograph viewing choice; never a film parameter or clipboard group. */
  noFilm: boolean;
  /** The user's crop, restored when a film gate is switched off. */
  heldCrop?: Geometry | null;
  solvedEV?: number | null;
  placementNeedsFit: boolean;
  packs?: PackRefs;
  /** The instant card's paper border; absent uses the app's default style. */
  border?: string;
  /** Per-photograph instant-print caption/development/gloss overrides. */
  instant?: InstantOverrides;
  /** Non-destructive pre-film object removal strokes (source coordinates). */
  retouch?: RetouchOp[];
  state: FrameState;
  /** Everything as read, for the keys the port carries but does not model. */
  raw: Record<string, unknown>;
}

export interface PhotoVariant {
  id: string;
  name: string;
  recipe: PhotoRecipe;
  /** The nested recipe still matches the saved JSON until edited or replaced. */
  fromDisk?: boolean;
  raw?: Record<string, unknown>;
}

interface OpaqueRow {
  index: number;
  value: unknown;
}

export interface PhotoDocument {
  activeVariantId: string;
  variants: PhotoVariant[];
  snapshots: PhotoSnapshot[];
  unknownVariants?: OpaqueRow[];
  unknownSnapshots?: OpaqueRow[];
}

export interface PhotoSnapshot extends PhotoVariant {
  variantId: string;
  createdAt: string;
}

export interface Sidecar extends PhotoRecipe {
  document?: PhotoDocument;
}

export const ORIGINAL_VARIANT_ID = 'original';

/** The editable recipe excludes the file identity, save revision and enclosing document. */
function variantPayload(raw: Record<string, unknown>) {
  const payload = { ...raw };
  for (const key of ['source', '_spkRevision', 'variants', 'activeVariantId', 'snapshots']) delete payload[key];
  return payload;
}

export function newSidecar(): Sidecar {
  return {
    schemaVersion: CURRENT_SCHEMA_VERSION,
    decoder: 'libraw',
    decode: DECODE_DEFAULT,
    params: FILM_PARAMS_DEFAULT,
    adjustments: ADJUSTMENTS_DEFAULT,
    geometry: GEOMETRY_DEFAULT,
    noFilm: false,
    solvedEV: null,
    placementNeedsFit: false,
    state: 'unprocessed',
    raw: {},
  };
}

export function sidecarProcessVersion(s: Pick<Sidecar, 'processVersion'>): number {
  return typeof s.processVersion === 'number' && Number.isInteger(s.processVersion) && s.processVersion >= 1
    ? s.processVersion
    : DEFAULT_PROCESS_VERSION;
}

export function isFutureSchemaSidecar(s: Pick<Sidecar, 'schemaVersion' | 'futureSchemaVersion'>): boolean {
  return (s.futureSchemaVersion ?? s.schemaVersion) > CURRENT_SCHEMA_VERSION;
}

export function isKnownProcessVersion(value: unknown): value is ProcessVersion {
  return value === DEFAULT_PROCESS_VERSION || value === LINEAR_PROCESS_VERSION;
}

function supportedProcessVersion(s: Pick<Sidecar, 'processVersion' | 'raw'>, available: readonly number[]): ProcessVersion | undefined {
  const value = s.processVersion ?? (Object.hasOwn(s.raw, 'processVersion') ? s.raw.processVersion : DEFAULT_PROCESS_VERSION);
  return isKnownProcessVersion(value) && available.includes(value) ? value : undefined;
}

export function hasUnsupportedProcessVersion(s: Pick<Sidecar, 'processVersion' | 'raw'>, available: readonly number[] = processVersions): boolean {
  return supportedProcessVersion(s, available) == null;
}

export function renderProcessVersion(s: Pick<Sidecar, 'processVersion' | 'raw'>, available: readonly number[] = processVersions): ProcessVersion {
  const version = supportedProcessVersion(s, available);
  if (version == null) throw new Error('Unsupported photograph process version. Update ClearRoll to develop this photograph.');
  return version;
}

export function canSaveSidecar(s: Pick<Sidecar, 'schemaVersion' | 'futureSchemaVersion' | 'processVersion' | 'raw'>,
                               available: readonly number[] = processVersions): boolean {
  return !isFutureSchemaSidecar(s) && !hasUnsupportedProcessVersion(s, available);
}

/** Create an explicitly writable current-schema copy of a future-version sidecar. */
export function cloneAsCurrentSchema(s: Sidecar): Sidecar {
  const { futureSchemaVersion: _ignored, ...rest } = structuredClone(s);
  return {
    ...rest,
    schemaVersion: CURRENT_SCHEMA_VERSION,
  };
}

function decodePackRefs(value: unknown): PackRefs | undefined {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return undefined;
  const o = value as Record<string, unknown>;
  const out: PackRefs = {};
  for (const key of ['film', 'print', 'preset', 'lut', 'border', 'watermark'] as const) {
    const ref = o[key];
    if (!ref || typeof ref !== 'object') continue;
    const r = ref as Record<string, unknown>;
    if (typeof r.id === 'string' && r.id && typeof r.version === 'string' && r.version) out[key] = { id: r.id, version: r.version };
  }
  return Object.keys(out).length ? out : undefined;
}

/** Swift encodes a payload-less enum case as `{"processed": {}}`. */
function decodeState(v: unknown): FrameState {
  if (typeof v === 'string' && ['unprocessed', 'processed', 'stale'].includes(v)) return v as FrameState;
  if (v && typeof v === 'object') {
    const k = Object.keys(v)[0];
    if (k === 'processed' || k === 'stale' || k === 'unprocessed') return k;
  }
  return 'unprocessed';
}

function decodeInstantCaptionFields(value: unknown): InstantCaptionOptions | undefined {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return undefined;
  const o = value as Record<string, unknown>;
  const out: InstantCaptionOptions = {};
  for (const key of ['date', 'film', 'shutter', 'aperture', 'iso'] as const) {
    if (typeof o[key] === 'boolean') out[key] = o[key];
  }
  if (o.dateStyle === 'space' || o.dateStyle === 'dash' || o.dateStyle === 'dot') {
    out.dateStyle = o.dateStyle as InstantDateStyle;
  }
  return Object.keys(out).length ? out : undefined;
}

export function decodeInstantOverrides(value: unknown): InstantOverrides | undefined {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return undefined;
  const o = value as Record<string, unknown>;
  const out: InstantOverrides = {};
  if (typeof o.cardVisible === 'boolean') out.cardVisible = o.cardVisible;
  if (typeof o.captionEnabled === 'boolean') out.captionEnabled = o.captionEnabled;
  if (typeof o.captionText === 'string') out.captionText = o.captionText;
  const fields = decodeInstantCaptionFields(o.captionFields);
  if (fields) out.captionFields = fields;
  if (typeof o.development === 'number' && Number.isFinite(o.development)) out.development = clamp(o.development, 0, 1);
  if (typeof o.gloss === 'number' && Number.isFinite(o.gloss)) out.gloss = clamp(o.gloss, 0, 1);
  return Object.keys(out).length ? out : undefined;
}

export function encodeInstantOverrides(value: InstantOverrides | undefined): InstantOverrides | undefined {
  return decodeInstantOverrides(value);
}

function decodePhotoRecipe(raw: unknown): PhotoRecipe {
  const o = raw && typeof raw === 'object' && !Array.isArray(raw) ? (raw as Record<string, unknown>) : {};
  const d = o.decode && typeof o.decode === 'object' ? (o.decode as Record<string, unknown>) : {};
  let geometry = GEOMETRY_DEFAULT;
  if (o.geometry) geometry = decodeGeometry(o.geometry);
  else if (o.crop) geometry = decodeGeometry({ crop: o.crop });
  const retouch = decodeRetouchOps(o.retouch);
  const instant = decodeInstantOverrides(o.instant);
  const rawSchema = typeof o.schemaVersion === 'number' && Number.isInteger(o.schemaVersion) && o.schemaVersion >= 1
    ? o.schemaVersion
    : CURRENT_SCHEMA_VERSION;
  const futureSchemaVersion = rawSchema > CURRENT_SCHEMA_VERSION ? rawSchema : undefined;
  const processVersion = typeof o.processVersion === 'number' && Number.isInteger(o.processVersion) && o.processVersion >= 1
    ? o.processVersion
    : undefined;
  // WP-3I: the lens group is an explicit opt-in. Parsing is whitelisted so a bad or
  // older value never becomes a request the host would refuse.
  const lensEffects = decodeLensEffects(d.lensEffects);
  const lensSelection = decodeLensSelection(d.lensSelection);
  const cameraProfile = decodeCameraProfile(d.cameraProfile);
  return {
    schemaVersion: futureSchemaVersion ?? CURRENT_SCHEMA_VERSION,
    ...(processVersion != null ? { processVersion } : {}),
    ...(futureSchemaVersion != null ? { futureSchemaVersion } : {}),
    decoder: typeof o.decoder === 'string' ? o.decoder : 'coreimage',
    decode: {
      whiteBalance: typeof d.whiteBalance === 'string' ? d.whiteBalance : DECODE_DEFAULT.whiteBalance,
      temperature: typeof d.temperature === 'number' ? d.temperature : DECODE_DEFAULT.temperature,
      tint: typeof d.tint === 'number' ? d.tint : DECODE_DEFAULT.tint,
      lensCorrection: d.lensCorrection === true,
      ...(isInputColorSpaceOverride(d.inputColorSpaceOverride) && d.inputColorSpaceOverride !== 'auto'
        ? { inputColorSpaceOverride: d.inputColorSpaceOverride }
        : {}),
      ...(lensEffects ? { lensEffects } : {}),
      ...(lensSelection ? { lensSelection } : {}),
      ...(d.lensOpcodes === 'apply' ? { lensOpcodes: 'apply' as const } : {}),
      ...(d.colorCalibration === 'dng-dual' ? { colorCalibration: 'dng-dual' as const } : {}),
      ...(cameraProfile ? { cameraProfile } : {}),
    },
    params: o.params ? decodeFilmParams(o.params) : FILM_PARAMS_DEFAULT,
    ...(typeof o.curatedLookId === 'string' && o.curatedLookId.startsWith('builtin:') ? { curatedLookId: o.curatedLookId } : {}),
    adjustments: o.adjustments ? decodeAdjustments(o.adjustments) : ADJUSTMENTS_DEFAULT,
    geometry,
    noFilm: o.noFilm === true,
    heldCrop: o.heldCrop ? decodeGeometry(o.heldCrop) : null,
    solvedEV: typeof o.solvedEV === 'number' ? o.solvedEV : null,
    placementNeedsFit: o.placementNeedsFit === true,
    packs: decodePackRefs(o.packs),
    border: typeof o.border === 'string' && o.border ? o.border : undefined,
    ...(instant ? { instant } : {}),
    ...(retouch ? { retouch } : {}),
    state: decodeState(o.state),
    raw: o,
  };
}

function decodeNamedRecipe(row: unknown): PhotoVariant | null {
  if (!row || typeof row !== 'object' || Array.isArray(row)) return null;
  const { id, name, recipe: value, ...extra } = row as Record<string, unknown>;
  if (typeof id !== 'string' || !id || !value || typeof value !== 'object' || Array.isArray(value)) return null;
  return { id, name: typeof name === 'string' ? name : '', recipe: decodePhotoRecipe(variantPayload(value as Record<string, unknown>)), raw: extra };
}

function decodeEntries<T extends PhotoVariant>(rows: unknown, decode: (row: unknown) => T | null) {
  const entries: T[] = [];
  const unknown: OpaqueRow[] = [];
  const seen = new Set<string>();
  if (Array.isArray(rows)) for (const [index, row] of rows.entries()) {
    const item = decode(row);
    if (item && !seen.has(item.id)) {
      seen.add(item.id);
      entries.push({ ...item, fromDisk: true });
    } else unknown.push({ index, value: row });
  }
  return { entries, unknown, seen };
}

export function decodeSidecar(raw: unknown): Sidecar {
  const recipe = decodePhotoRecipe(raw);
  const { entries: variants, unknown: unknownVariants, seen } = decodeEntries(recipe.raw.variants, decodeNamedRecipe);
  if (!variants.length) return recipe;
  const { entries: snapshots, unknown: unknownSnapshots } = decodeEntries(recipe.raw.snapshots, (row): PhotoSnapshot | null => {
    const item = decodeNamedRecipe(row);
    const { variantId, createdAt } = item?.raw ?? {};
    return item && typeof variantId === 'string' && seen.has(variantId) && typeof createdAt === 'string' && Number.isFinite(Date.parse(createdAt))
      ? { ...item, variantId, createdAt } : null;
  });
  const stored = recipe.raw.activeVariantId;
  const activeVariantId = typeof stored === 'string' && seen.has(stored) ? stored : variants[0]!.id;
  return { ...recipe, document: { activeVariantId, variants, snapshots, unknownVariants, unknownSnapshots } };
}

/** Carry newer nested keys inside params, decode, and adjustments without putting
 * them on the engine wire. Current modeled values always win, including false,
 * null and whole arrays. Top-level optional keys with explicit deletion semantics
 * (heldCrop, solvedEV, border, instant, retouch, packs) are handled explicitly below. */
function preserveUnknownNested(raw: unknown, current: unknown): unknown {
  if (!current || typeof current !== 'object' || Array.isArray(current)) return current;
  const old = raw && typeof raw === 'object' && !Array.isArray(raw) ? raw as Record<string, unknown> : {};
  const out: Record<string, unknown> = { ...old, ...current };
  for (const [key, value] of Object.entries(current)) out[key] = preserveUnknownNested(old[key], value);
  return out;
}

function encodePhotoRecipe(s: PhotoRecipe, options?: { allowFutureOverwrite?: boolean }): Record<string, unknown> {
  if (isFutureSchemaSidecar(s) && !options?.allowFutureOverwrite) {
    return structuredClone(s.raw);
  }
  const out: Record<string, unknown> = { ...s.raw };
  delete out.crop; // legacy key, superseded by geometry
  out.schemaVersion = CURRENT_SCHEMA_VERSION;
  if (s.processVersion != null && (s.processVersion >= 2 || s.raw.processVersion != null)) {
    out.processVersion = s.processVersion;
  } else {
    delete out.processVersion;
  }
  out.decoder = s.decoder;
  const encodedDecode = preserveUnknownNested(s.raw.decode, s.decode) as Record<string, unknown>;
  if (!s.decode.inputColorSpaceOverride || s.decode.inputColorSpaceOverride === 'auto') {
    delete encodedDecode.inputColorSpaceOverride;
  }
  // WP-3I: the lens group has explicit deletion semantics. An absent value is HEAD
  // (auto match, every correction on, opcodes ignored), so it writes no key — that is
  // what keeps a sidecar this build never touched byte-identical.
  const effects = decodeLensEffects(s.decode.lensEffects);
  const storedEffects = encodedDecode.lensEffects;
  if (effects) {
    // Unknown future sub-keys inside `lensEffects` ride along, like every other nested object.
    encodedDecode.lensEffects = { ...(storedEffects && typeof storedEffects === 'object' && !Array.isArray(storedEffects)
      ? storedEffects as Record<string, unknown> : {}), ...effects };
  } else if (storedEffects && typeof storedEffects === 'object' && !Array.isArray(storedEffects)) {
    const kept = storedEffects as Record<string, unknown>;
    for (const key of LENS_EFFECT_KEYS) delete kept[key];
    if (!Object.keys(kept).length) delete encodedDecode.lensEffects;
  } else {
    delete encodedDecode.lensEffects;
  }
  const selection = decodeLensSelection(s.decode.lensSelection);
  if (selection) encodedDecode.lensSelection = selection;
  else delete encodedDecode.lensSelection;
  if (s.decode.lensOpcodes === 'apply') encodedDecode.lensOpcodes = 'apply';
  else delete encodedDecode.lensOpcodes;
  // §2.1-1/2: `decoder` and "no file" are the defaults, so they write no key either.
  if (s.decode.colorCalibration === 'dng-dual') encodedDecode.colorCalibration = 'dng-dual';
  else delete encodedDecode.colorCalibration;
  const profile = decodeCameraProfile(s.decode.cameraProfile);
  if (profile) encodedDecode.cameraProfile = profile;
  else delete encodedDecode.cameraProfile;
  out.decode = encodedDecode;
  out.params = preserveUnknownNested(s.raw.params, s.params);
  if (s.curatedLookId) out.curatedLookId = s.curatedLookId;
  else delete out.curatedLookId;
  const encodedAdjustments = preserveUnknownNested(s.raw.adjustments, s.adjustments) as Record<string, unknown>;
  // An empty print-side dodge/burn list is the sidecar's "absent" state: a file
  // written before WP-3E (or one whose last layer was deleted) must keep its
  // exact bytes instead of growing an empty array on every save.
  if (Array.isArray(encodedAdjustments.dodgeBurn) && encodedAdjustments.dodgeBurn.length === 0) {
    delete encodedAdjustments.dodgeBurn;
  }
  out.adjustments = encodedAdjustments;
  out.geometry = encodeGeometry(s.geometry);
  if (s.noFilm) out.noFilm = true;
  else delete out.noFilm;
  if (s.heldCrop) out.heldCrop = encodeGeometry(s.heldCrop);
  else delete out.heldCrop;
  if (s.solvedEV != null) out.solvedEV = s.solvedEV;
  else delete out.solvedEV;
  if (s.placementNeedsFit) out.placementNeedsFit = true;
  else delete out.placementNeedsFit;
  // Pin the selected version in the dependency list as well. A legacy
  // packs.lut pin alone has no strength and must never activate a look.
  const packs = { ...s.packs };
  const pin = s.adjustments.lookLut;
  if (pin) {
    packs.lut = { id: pin.id, version: pin.version };
    // Never copy a raw descriptor or sample payload into a saved look.
    (out.adjustments as Record<string, unknown>).lookLut = { ...packs.lut, strength: pin.strength };
  } else if (s.raw.adjustments && typeof s.raw.adjustments === 'object' && 'lookLut' in s.raw.adjustments) {
    delete packs.lut;
    delete (out.adjustments as Record<string, unknown>).lookLut;
  }
  if (Object.keys(packs).length) out.packs = packs;
  else delete out.packs;
  if (s.border) out.border = s.border;
  else delete out.border;
  const instant = encodeInstantOverrides(s.instant);
  if (instant) out.instant = instant;
  else delete out.instant;
  const retouch = encodeRetouchOps(s.retouch);
  if (retouch) out.retouch = retouch;
  else delete out.retouch;
  out.state = { [s.state]: {} };
  // `source` is written by the core from the file itself.
  return out;
}

// Opaque and duplicate rows stay in place. A new copy or snapshot is appended
// after all existing rows, so the first decodable occurrence of an id stays first.
function restoreRowOrder(rows: unknown[], opaque: OpaqueRow[] = []): unknown[] {
  if (!opaque.length) return rows;
  const result: unknown[] = [];
  let next = 0;
  for (const { index, value } of opaque) {
    while (result.length < index && next < rows.length) result.push(rows[next++]);
    result.push(value);
  }
  return result.concat(rows.slice(next));
}

function storedRecipe(entry: PhotoVariant): Record<string, unknown> {
  const { recipe } = entry;
  if (!entry.fromDisk) return variantPayload(encodePhotoRecipe(recipe));
  // Decoding is lossy for unsupported masks, custom pack fields and invalid
  // process versions. Use the original, envelope-free JSON for untouched rows.
  const raw = recipe.raw;
  if (!canSaveSidecar(recipe)) return raw;
  const out = { ...raw };
  // Preserve the pin-only contract even if a saved look contained sample data.
  for (const [section, key, pin] of [
    ['adjustments', 'lookLut', recipe.adjustments.lookLut],
    ['packs', 'lut', recipe.packs?.lut],
  ] as const) {
    const fields = raw[section];
    if (fields && typeof fields === 'object' && !Array.isArray(fields) && Object.hasOwn(fields, key)) {
      const copy: Record<string, unknown> = { ...fields };
      if (pin) copy[key] = pin;
      else delete copy[key];
      out[section] = copy;
    }
  }
  return out;
}

export function encodeSidecar(s: Sidecar, options?: { allowFutureOverwrite?: boolean }): Record<string, unknown> {
  const out = encodePhotoRecipe(s, options);
  if (!s.document || (isFutureSchemaSidecar(s) && !options?.allowFutureOverwrite)) return out;
  const { activeVariantId, variants, snapshots, unknownVariants, unknownSnapshots } = s.document;
  const active = variantPayload(out);
  out.activeVariantId = activeVariantId;
  out.variants = restoreRowOrder(variants.map((variant) => ({
    ...variant.raw,
    id: variant.id,
    name: variant.name,
    recipe: variant.id === activeVariantId ? active : storedRecipe(variant),
  })), unknownVariants);
  if (snapshots.length || unknownSnapshots?.length) out.snapshots = restoreRowOrder(snapshots.map((snapshot) => ({
    ...snapshot.raw,
    id: snapshot.id,
    name: snapshot.name,
    variantId: snapshot.variantId,
    createdAt: snapshot.createdAt,
    recipe: storedRecipe(snapshot),
  })), unknownSnapshots);
  return out;
}

function capturePhotoRecipe({ document: _document, ...recipe }: Sidecar): PhotoRecipe {
  return structuredClone({ ...recipe, raw: variantPayload(recipe.raw) });
}

function currentDocument(sidecar: Sidecar, recipe: PhotoRecipe): PhotoDocument {
  return sidecar.document ?? {
    activeVariantId: ORIGINAL_VARIANT_ID,
    variants: [{ id: ORIGINAL_VARIANT_ID, name: '', recipe }],
    snapshots: [],
    unknownVariants: Array.isArray(sidecar.raw.variants) ? sidecar.raw.variants.map((value, index) => ({ index, value })) : undefined,
    unknownSnapshots: Array.isArray(sidecar.raw.snapshots) ? sidecar.raw.snapshots.map((value, index) => ({ index, value })) : undefined,
  };
}

function storeActiveRecipe(document: PhotoDocument, recipe: PhotoRecipe): PhotoVariant[] {
  return document.variants.map((variant) => variant.id === document.activeVariantId ? { ...variant, recipe, fromDisk: false } : variant);
}

export function copyPhotoVariant(sidecar: Sidecar, id: string, name: string): Sidecar {
  const recipe = capturePhotoRecipe(sidecar);
  const document = currentDocument(sidecar, recipe);
  return { ...sidecar, document: {
    ...document,
    activeVariantId: id,
    variants: [...storeActiveRecipe(document, recipe), { id, name, recipe: structuredClone(recipe) }],
  } };
}

export function capturePhotoSnapshot(sidecar: Sidecar, id: string, name: string, createdAt: string): Sidecar {
  const recipe = capturePhotoRecipe(sidecar);
  const document = currentDocument(sidecar, recipe);
  const snapshot = { id, name, createdAt, variantId: document.activeVariantId, recipe: structuredClone(recipe) };
  return { ...sidecar, document: { ...document, snapshots: [...document.snapshots, snapshot] } };
}

export function activatePhotoVariant(sidecar: Sidecar, id: string): Sidecar | null {
  const document = sidecar.document;
  if (!document || document.activeVariantId === id) return null;
  const target = document.variants.find((variant) => variant.id === id);
  if (!target) return null;
  return applyDocumentRecipe(sidecar, document, id, target.recipe);
}

export function restorePhotoSnapshot(sidecar: Sidecar, id: string): Sidecar | null {
  const document = sidecar.document;
  const snapshot = document?.snapshots.find((entry) => entry.id === id);
  if (!document || !snapshot) return null;
  return applyDocumentRecipe(sidecar, document, snapshot.variantId, snapshot.recipe);
}

function applyDocumentRecipe(sidecar: Sidecar, document: PhotoDocument, variantId: string, target: PhotoRecipe): Sidecar {
  const recipe = structuredClone(target);
  const raw = {
    ...recipe.raw,
    source: sidecar.raw.source,
    _spkRevision: sidecar.raw._spkRevision,
    snapshots: sidecar.raw.snapshots,
  };
  return {
    ...recipe,
    raw,
    document: { ...document, activeVariantId: variantId, variants: storeActiveRecipe(document, capturePhotoRecipe(sidecar)) },
  };
}
