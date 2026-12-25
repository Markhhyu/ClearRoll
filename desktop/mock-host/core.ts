// core.ts — a stand-in for `spektralab-host` (HOST-PROTOCOL.md), for
// development without the C++ engine.
//
// Pure TypeScript with no Node imports, so the same handler runs behind the
// stdio wrapper (`main.ts`, spawned by the Tauri core under
// `SPEKTRALAB_MOCK_HOST=1`) and in the browser shim the Playwright layout
// harness uses (`src/host/browserShim.ts`).
//
// It is honest about being a mock: `hello.build_info` says so, pictures are
// synthetic (a deterministic landscape per path, so different frames look
// different), and every parameter the interface sends visibly moves the
// picture so a broken wire is a picture that does not change. It speaks only
// erasable TypeScript so `node main.ts` runs it without a build step.

import schemaFields from './schema-fields.json' with { type: 'json' };
import { mockView } from './view.ts';
import type { Adjustments } from '../src/shared/adjustments.ts';
import type { Geometry } from '../src/shared/geometry.ts';
import { GEOMETRY_DEFAULT, outputSize } from '../src/shared/geometry.ts';
import { decodeLocalAdjustments, maskWeight } from '../src/shared/localAdjust.ts';
import { decodePair, sourcePairLayout, type HalfFramePair } from '../src/shared/pair.ts';
import { INPUT_COLOR_SPACE_OVERRIDES, type FileMetadata, type PairInfo } from '../src/shared/protocol.ts';

export interface MockRequest {
  id: number;
  method: string;
  params: Record<string, unknown>;
  payload?: Uint8Array;
}

export interface MockReply {
  header: Record<string, unknown>;
  payload?: Uint8Array;
}

export interface MockOptions {
  /** Test both the new source-view option and conservative legacy negotiation. */
  supportsNoFilm?: boolean;
  /** Report the real host's `unsupported_features` list (default true). */
  realisticUnsupported?: boolean;
  /** Native size of every synthetic frame. */
  nativeWidth?: number;
  nativeHeight?: number;
  /** A fixed delay per render, ms (to exercise the tiers). */
  renderDelayMs?: number;
  /** Paths `probe`/`open` treat as missing (tests). */
  missing?: (path: string) => boolean;
}

type Value = number | boolean | string;

interface SchemaField {
  name: string;
  path: string;
  type: string;
  layer: string;
  live: boolean;
  range?: number[];
}

const FIELDS = schemaFields as SchemaField[];

const DEFAULTS: Record<string, Value> = {
  film_stock: 'kodak_portra_400',
  print_stock: 'kodak_portra_endura',
  exposure_compensation_ev: 0,
  auto_exposure: true,
  auto_exposure_method: 'center_weighted',
  film_format_mm: 36,
  print_exposure: 1,
  filter_shift_scale: 1,
  grain_active: true,
  grain_sublayers_active: true,
  halation_active: true,
  halation_amount: 1,
  dir_couplers_active: true,
  dir_couplers_amount: 1,
  glare_active: true,
  glare_amount: 1,
  grain_amount: 1,
  halation_scatter_amount: 1,
  density_curve_gamma: 1,
  input_color_space: 'ProPhoto RGB',
  output_color_space: 'ProPhoto RGB',
  output_cctf_encoding: true,
  geometry_crop_w: 1,
  geometry_crop_h: 1,
  contrast_mask_core: 1,
  contrast_mask_scale: 0.03,
  contrast_mask_scheme: 'gaussian',
  scene_latitude_norm: 'power',
  scene_latitude_highlight_knee: 2,
  scene_latitude_shadow_knee: -2,
  scene_latitude_rolloff: 2,
  scene_latitude_max_lift: 4,
  preview_long_edge: 2560,
  overscan_format: '135',
  overscan_mode: 'strip',
  date_imprint_ev: 3.5,
  date_imprint_size: 1,
  date_imprint_style: 'lcd',
  date_imprint_placement: 'frame',
  date_imprint_corner: 'br',
};

function defaultFor(f: SchemaField): Value {
  if (f.name in DEFAULTS) return DEFAULTS[f.name]!;
  switch (f.type) {
    case 'bool':
      return false;
    case 'str':
      return '';
    default:
      return f.range ? Math.max(f.range[0]!, Math.min(0, f.range[1]!)) : 0;
  }
}

export const UNSUPPORTED_ON_PORT = [
  'contrast_mask',
  'overscan',
  'date_imprint',
];

const STOCKS: Record<string, number> = {};
function stockHue(id: string): number {
  if (!(id in STOCKS)) STOCKS[id] = (hash(id) % 360) / 360;
  return STOCKS[id]!;
}

function hash(s: string): number {
  let h = 2166136261;
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return h >>> 0;
}

interface Session {
  id: string;
  path: string;
  width: number;
  height: number;
  params: Record<string, Value>;
  seed: number;
  decodeKey: string;
  viewPrints: Map<string, { width: number; height: number; data: Uint8Array }>;
  sourceGeometry?: Geometry;
  pair?: HalfFramePair;
  pairInfo?: PairInfo;
}

/**
 * WP-3I §6.2/§6.3 + §2.1-3: the lens half of a decode request. Absent fields mean
 * HEAD (`auto` match, every correction on, opcodes ignored), and `present` says
 * whether the request named any of them — only then may the reply echo a lens block,
 * so a plain `open` reply stays byte-identical to the one this mock sent before.
 */
interface LensRequest {
  correction: boolean;
  effects: { distortion: boolean; tca: boolean; vignetting: boolean };
  selection?: { camera?: string; lens: string; focal_mm?: number; aperture?: number };
  opcodes: 'ignore' | 'apply';
  present: boolean;
}

/** The synthetic Lensfun entry the mock pretends to ship for every frame. */
const MOCK_LENS_PROFILE = 'Mock Lens 50mm f/1.8';

/** The synthetic camera profile every `.dng` stands in as carrying. */
const MOCK_CAMERA_PROFILE = 'Mock Standard';

/** A `decode.camera_profile` request (§4/§7.1). */
interface CameraProfileRequest {
  source: 'embedded' | 'file';
  path?: string;
}

/**
 * One validated decode request. `lens` is always present (absent fields mean HEAD);
 * `profile` and `color` exist only when the request named them, so a default decode
 * still produces the HEAD reply.
 */
interface DecodeRequest {
  key: string;
  lens: LensRequest;
  profile?: CameraProfileRequest;
  color?: 'decoder' | 'dng-dual';
}

function readLensEffects(value: unknown, effects: LensRequest['effects']): void {
  if (!value || typeof value !== 'object' || Array.isArray(value))
    throw new HostError('bad_request', 'lens_effects must be an object');
  for (const [key, flag] of Object.entries(value as Record<string, unknown>)) {
    if (key !== 'distortion' && key !== 'tca' && key !== 'vignetting')
      throw new HostError('bad_request', `decode.lens_effects.${key} is not supported`);
    if (typeof flag !== 'boolean')
      throw new HostError('bad_request', `decode.lens_effects.${key} must be boolean`);
    effects[key] = flag;
  }
}

function readLensSelection(value: unknown): NonNullable<LensRequest['selection']> {
  if (!value || typeof value !== 'object' || Array.isArray(value))
    throw new HostError('bad_request', 'lens_selection must be an object');
  const chosen: NonNullable<LensRequest['selection']> = { lens: '' };
  for (const [key, field] of Object.entries(value as Record<string, unknown>)) {
    if (key === 'camera') {
      if (typeof field !== 'string')
        throw new HostError('bad_request', 'decode.lens_selection.camera must be a string');
      chosen.camera = field;
    } else if (key === 'lens') {
      if (typeof field !== 'string' || field.length === 0)
        throw new HostError('bad_request', 'decode.lens_selection.lens must be a non-empty string');
      chosen.lens = field;
    } else if (key === 'focal_mm' || key === 'aperture') {
      const limit = key === 'focal_mm' ? 100000 : 1000;
      if (typeof field !== 'number' || !Number.isFinite(field) || !(field > 0 && field <= limit))
        throw new HostError('bad_request', `decode.lens_selection.${key} must be a positive number`);
      chosen[key] = field;
    } else {
      throw new HostError('bad_request', `decode.lens_selection.${key} is not supported`);
    }
  }
  if (!chosen.lens) throw new HostError('bad_request', 'decode.lens_selection.lens is required');
  return chosen;
}

function readLensOpcodes(value: unknown): LensRequest['opcodes'] {
  if (typeof value !== 'string') throw new HostError('bad_request', 'lens_opcodes must be a string');
  if (value !== 'ignore' && value !== 'apply')
    throw new HostError('bad_request', 'decode.lens_opcodes must be ignore or apply');
  return value;
}

function readColorCalibration(value: unknown): 'decoder' | 'dng-dual' {
  if (typeof value !== 'string') throw new HostError('bad_request', 'color_calibration must be a string');
  if (value !== 'decoder' && value !== 'dng-dual')
    throw new HostError('bad_request', 'decode.color_calibration must be decoder or dng-dual');
  return value;
}

function readCameraProfile(value: unknown): CameraProfileRequest {
  if (!value || typeof value !== 'object' || Array.isArray(value))
    throw new HostError('bad_request', 'camera_profile must be an object');
  let source: string | undefined;
  let path: string | undefined;
  for (const [key, field] of Object.entries(value as Record<string, unknown>)) {
    if (key === 'source') {
      if (typeof field !== 'string')
        throw new HostError('bad_request', 'decode.camera_profile.source must be a string');
      source = field;
    } else if (key === 'path') {
      if (typeof field !== 'string')
        throw new HostError('bad_request', 'decode.camera_profile.path must be a string');
      path = field;
    } else {
      throw new HostError('bad_request', `decode.camera_profile.${key} is not supported`);
    }
  }
  if (source !== 'embedded' && source !== 'file')
    throw new HostError('bad_request', 'decode.camera_profile.source must be embedded or file');
  return { source, ...(path === undefined ? {} : { path }) };
}

function readInputColorSpace(value: unknown): string {
  if (typeof value !== 'string') throw new HostError('bad_request', 'input_color_space_override must be string');
  if (!INPUT_COLOR_SPACE_OVERRIDES.includes(value as (typeof INPUT_COLOR_SPACE_OVERRIDES)[number]))
    throw new HostError('bad_request', 'decode.input_color_space_override must be auto, srgb, display-p3, adobe-rgb, or linear-prophoto');
  return value;
}

/**
 * `engine/host/decode_wire.cpp::pair_decode_wire()`: a half-frame hole persists the
 * sidecar schema, not the flat decode wire, so it is translated here before the same
 * validation a single frame gets. Nested objects only rename their own keys — an
 * unknown sub-field must reach the validator and be refused there, never vanish in
 * the translation.
 */
export function pairDecodeWire(settings: Record<string, unknown>): Record<string, unknown> {
  const wire: Record<string, unknown> = {};
  for (const [camel, name] of [
    ['rawMode', 'raw_mode'],
    ['lensCorrection', 'lens_correction'],
    ['lensOpcodes', 'lens_opcodes'],
    ['colorCalibration', 'color_calibration'],
  ] as const) {
    if (camel in settings) wire[name] = settings[camel];
  }
  const nested = (camel: string, name: string, renames: Record<string, string> = {}) => {
    const value = settings[camel];
    if (!value || typeof value !== 'object' || Array.isArray(value)) return;
    wire[name] = Object.fromEntries(Object.entries(value as Record<string, unknown>)
      .map(([key, field]) => [renames[key] ?? key, field]));
  };
  nested('lensEffects', 'lens_effects');
  nested('lensSelection', 'lens_selection', { focalMm: 'focal_mm' });
  nested('cameraProfile', 'camera_profile');
  if (typeof settings.inputColorSpaceOverride === 'string') wire.input_color_space_override = settings.inputColorSpaceOverride;
  // `as_shot` is what an absent white balance already means. The host writes it anyway;
  // skipping it keeps a default hole's wire free of a key that changes nothing.
  if (typeof settings.whiteBalance === 'string' && settings.whiteBalance !== 'As Shot') {
    wire.white_balance = { mode: 'custom', temperature_k: settings.temperature, tint: settings.tint };
  }
  return wire;
}

/** What `hello.methods` lists: every method `dispatch` answers. */
const METHODS = [
  'hello', 'ping', 'shutdown', 'cancel', 'prefetch', 'params_schema', 'print_lut_catalog', 'memory_report', 'probe', 'thumbnail',
  'open', 'open_pair', 'update_pair', 'redecode', 'close', 'set_params', 'get_params', 'solve', 'render', 'render_view', 'scene_latitude', 'overscan_geometry',
  'render_source', 'mask_preview', 'sample_linear_print', 'preview_stock_lut', 'progress', 'export_image', 'export_frame', 'export_cineon', 'render_proof', 'export_cube', 'export_di',
  'configure_ai_models', 'configure_ai_runtime', 'ai_runtime_status', 'ai_unload', 'retouch_apply', 'retouch_sync',
];

class HostError extends Error {
  code: string;
  constructor(code: string, message: string) {
    super(message);
    this.code = code;
  }
}

export class MockHost {
  private sessions = new Map<string, Session>();
  private next = 1;
  private listeners = new Set<(event: Record<string, unknown>) => void>();
  private opts: Required<Omit<MockOptions, 'missing'>> & { missing?: (p: string) => boolean };
  private aiRuntimeConfig = {
    ep_preference: 'auto',
    idle_timeout_secs: 120,
    device_id: 0,
    intra_threads: 0,
    smart_cli_path: '',
    smart_model_path: '',
  };

  private aiStatusPayload() {
    const smartConfigured = this.aiRuntimeConfig.smart_model_path.length > 0;
    return {
      ort_loaded: false,
      ort_dll_path: '',
      available_providers: ['CPUExecutionProvider'],
      idle_timeout_secs: this.aiRuntimeConfig.idle_timeout_secs,
      ep_preference: this.aiRuntimeConfig.ep_preference,
      device_id: this.aiRuntimeConfig.device_id,
      intra_threads: this.aiRuntimeConfig.intra_threads,
      tasks: {
        'subject-segmentation': { configured: false, loaded: false, available: false, backend: 'onnx', provider: 'none', status: 'not configured' },
        'inpaint-fast': { configured: false, loaded: false, available: false, backend: 'onnx', provider: 'none', status: 'not configured' },
        'inpaint-smart': {
          configured: smartConfigured,
          loaded: false,
          available: smartConfigured,
          backend: 'sd-worker',
          provider: smartConfigured ? 'sd-worker' : 'none',
          model_path: this.aiRuntimeConfig.smart_model_path,
          status: smartConfigured ? 'configured (mock)' : 'not configured',
        },
      },
      smart_worker: {
        configured: smartConfigured,
        running: false,
        worker_path: '',
        cli_path: this.aiRuntimeConfig.smart_cli_path,
        model_path: this.aiRuntimeConfig.smart_model_path,
        status: smartConfigured ? 'configured (mock)' : 'not configured',
      },
    };
  }

  private aiCapabilitiesPayload() {
    return {
      ort_loaded: false,
      ep_preference: this.aiRuntimeConfig.ep_preference,
      available_providers: ['CPUExecutionProvider'],
      idle_timeout_secs: this.aiRuntimeConfig.idle_timeout_secs,
      device_id: this.aiRuntimeConfig.device_id,
      intra_threads: this.aiRuntimeConfig.intra_threads,
      configured_tasks: this.aiRuntimeConfig.smart_model_path ? ['inpaint-smart'] : [],
      smart_worker_configured: this.aiRuntimeConfig.smart_model_path.length > 0,
    };
  }

  constructor(opts: MockOptions = {}) {
    this.opts = {
      supportsNoFilm: opts.supportsNoFilm ?? true,
      realisticUnsupported: opts.realisticUnsupported ?? true,
      nativeWidth: opts.nativeWidth ?? 3000,
      nativeHeight: opts.nativeHeight ?? 2000,
      renderDelayMs: opts.renderDelayMs ?? 0,
      missing: opts.missing,
    };
  }

  /** The protocol's events (`{"event": ...}` headers), as the Tauri core relays them. */
  onEvent(cb: (event: Record<string, unknown>) => void): () => void {
    this.listeners.add(cb);
    return () => void this.listeners.delete(cb);
  }

  private emit(event: Record<string, unknown>) {
    for (const cb of this.listeners) cb(event);
  }

  /** Progress events for a request that carries a `progress_id`, in the
   * protocol's stages; the render delay paces them so a bar can be seen. */
  private async progress(p: Record<string, unknown>) {
    if (typeof p.progress_id !== 'string') return;
    const stages = [[0, 'render'], [0.5, 'transform'], [1, 'done']] as const;
    for (const [fraction, stage] of stages) {
      if (this.opts.renderDelayMs && fraction > 0) await sleep(this.opts.renderDelayMs);
      this.emit({ event: 'progress', session: String(p.session ?? ''), progress_id: p.progress_id, fraction, stage });
    }
  }

  async handle(req: MockRequest): Promise<MockReply> {
    try {
      if (req.method === 'export_frame' && req.payload?.length) throw new HostError('bad_request', 'export_frame accepts no image payload');
      // A real IPC frame snapshots the request. In-page calls must not retain
      // mutable UI settings while a delayed mock render is in flight.
      const { result, payload } = await this.dispatch(req.method, structuredClone(req.params ?? {}));
      return { header: { id: req.id, ok: true, result }, payload };
    } catch (e) {
      const err = e instanceof HostError ? e : new HostError('internal', String((e as Error)?.message ?? e));
      return { header: { id: req.id, ok: false, error: { code: err.code, message: err.message } } };
    }
  }

  private session(params: Record<string, unknown>): Session {
    const s = this.sessions.get(String(params.session ?? ''));
    if (!s) throw new HostError('not_found', `no session ${String(params.session)}`);
    return s;
  }

  // Proofs and exports may carry only `source_path`: the real host opens a
  // private session for them. Mirror that here so a collage can prove frames
  // that are not the open editor.
  private sourceSession(params: Record<string, unknown>): Session {
    if (params.session) return this.session(params);
    const path = String(params.source_path ?? '');
    if (!path) throw new HostError('bad_request', 'a proof needs session or source_path');
    if (this.opts.missing?.(path)) throw new HostError('not_found', `${path}: no such file`);
    const values: Record<string, Value> = {};
    for (const f of FIELDS) values[f.name] = defaultFor(f);
    const incoming = (params.params ?? {}) as Record<string, unknown>;
    this.validate(incoming);
    Object.assign(values, incoming);
    const { width, height } = this.dims(path);
    return { id: 'private', path, width, height, params: values, seed: hash(path), decodeKey: '', viewPrints: new Map() };
  }

  private capabilities() {
    return {
      version: 'mock-1.3.1',
      engine: 'spektrafilm.mock',
      max_mp: 200,
      max_pixels: 200e6,
      max_texture_dimension_2d: 16384,
      tiers: { live: 2560, preview: 2560, full: null },
      transport_version: 1,
      schema_version: 1,
      backend: {
        spectral: 'mock',
        gpu: 'Mock GPU (no engine)',
        gpu_available: true,
        render_core: 'mock',
        unsupported_features: this.opts.realisticUnsupported ? UNSUPPORTED_ON_PORT : [],
      },
    };
  }

  private dims(path: string): { width: number; height: number } {
    // Portrait for every third file, so turns and the filmstrip get exercised.
    const portrait = hash(path) % 3 === 0;
    const { nativeWidth: w, nativeHeight: h } = this.opts;
    return portrait ? { width: h, height: w } : { width: w, height: h };
  }

  private kind(path: string): string {
    const ext = path.split('.').pop()?.toLowerCase() ?? '';
    if (ext === 'tif' || ext === 'tiff') return 'tiff';
    if (ext === 'jpg' || ext === 'jpeg') return 'jpeg';
    if (ext === 'png') return 'png';
    return 'raw';
  }

  /**
   * The decode request, validated the way the real host validates it
   * (`decode_options()`): the same codes and messages for the WP-3I keys, because a mock
   * that accepts what the host refuses gives `dev:mock`, the Playwright shim and the
   * agent smoke test a wrong lesson. White balance keeps HEAD's lenient handling — only
   * the RAW-only rule is enforced here.
   */
  private readDecode(path: string, decode: unknown): DecodeRequest {
    const lens: LensRequest = {
      correction: false,
      effects: { distortion: true, tca: true, vignetting: true },
      opcodes: 'ignore',
      present: false,
    };
    const d = decode && typeof decode === 'object' ? decode as Record<string, unknown> : null;
    if (!d) return { key: this.decodeKey(null, lens), lens };
    let profile: CameraProfileRequest | undefined;
    let color: DecodeRequest['color'];
    for (const k of Object.keys(d)) {
      if (k === 'raw_mode' || k === 'white_balance') continue;
      if (k === 'lens_correction') {
        if (typeof d[k] !== 'boolean') throw new HostError('bad_request', 'lens_correction must be boolean');
        lens.correction = d[k] === true;
        if (lens.correction) lens.present = true;
      } else if (k === 'lens_effects') {
        readLensEffects(d[k], lens.effects);
        lens.present = true;
      } else if (k === 'lens_selection') {
        lens.selection = readLensSelection(d[k]);
        lens.present = true;
      } else if (k === 'lens_opcodes') {
        lens.opcodes = readLensOpcodes(d[k]);
        lens.present = true;
      } else if (k === 'color_calibration') {
        color = readColorCalibration(d[k]);
      } else if (k === 'camera_profile') {
        profile = readCameraProfile(d[k]);
      } else if (k === 'input_color_space_override') {
        readInputColorSpace(d[k]);
      } else {
        throw new HostError('unsupported', `decode.${k} is not supported`);
      }
    }
    if (d.white_balance && this.kind(path) !== 'raw')
      throw new HostError('unsupported', 'white balance at decode needs a RAW file');
    // §2.3-1: the profile and the file's own opcodes would correct distortion and
    // vignetting twice, so the host refuses the pair instead of guessing.
    if (lens.correction && lens.opcodes === 'apply')
      throw new HostError('bad_request', 'decode.lens_correction and decode.lens_opcodes cannot both be enabled: '
        + 'the lens profile and the DNG opcodes would correct distortion and vignetting twice');
    return {
      key: this.decodeKey(d, lens, profile, color),
      lens,
      ...(profile ? { profile } : {}),
      ...(color ? { color } : {}),
    };
  }

  /**
   * A hole's persisted decode is the sidecar schema, not the flat decode wire, so it is
   * translated (`pair_decode_wire()`) and then validated exactly like a single frame.
   */
  private holeRequest(path: string, settings: unknown): DecodeRequest | null {
    if (!settings || typeof settings !== 'object' || Array.isArray(settings)) return null;
    return this.readDecode(path, pairDecodeWire(settings as Record<string, unknown>));
  }

  /** A decode identity: a request must not alias a frame decoded without it. */
  private decodeKey(decode: Record<string, unknown> | null, lens: LensRequest,
    profile?: CameraProfileRequest, color?: DecodeRequest['color']): string {
    const wb = (decode?.white_balance ?? {}) as Record<string, unknown>;
    return JSON.stringify([
      decode?.raw_mode ?? 'compatible16',
      wb.mode === 'custom' ? [wb.temperature_k, wb.tint ?? 0] : 'as_shot',
      lens.correction,
      lens.opcodes,
      lens.selection ?? null,
      lens.effects,
      profile ?? null,
      color ?? null,
    ]);
  }

  private snapshot(s: Session, params: Record<string, Value>) {
    this.validate(params);
    if (Object.entries(params).some(([key, value]) => s.params[key] !== value)) {
      Object.assign(s.params, params);
      s.viewPrints.clear();
    }
  }

  private noFilm(p: Record<string, unknown>, s: Session | null, cineon = false): boolean {
    if ('no_film' in p && typeof p.no_film !== 'boolean') throw new HostError('bad_request', 'no_film must be boolean');
    if (cineon && p.no_film === true) throw new HostError('bad_request', 'no_film cannot write a Digital Intermediate');
    const active = p.no_film === true;
    if (active && !this.opts.supportsNoFilm) throw new HostError('unsupported', 'no_film is not supported by this host');
    if (active && (s?.pair || /\.spektrapair$/i.test(String(p.source_path ?? ''))))
      throw new HostError('unsupported', 'no_film is not available for half-frame pairs');
    return active;
  }

  /**
   * `metadata` as `probe`/`open`/`redecode` report it. `profile` is always there because
   * the host has always answered "does this file carry tables of its own?" at probe time;
   * every other WP-3I block appears only when the request named the field it describes.
   */
  private metadata(path: string, request?: DecodeRequest): FileMetadata {
    const h = hash(path);
    const raw = this.kind(path) === 'raw';
    const model = 'Synthetic ' + (100 + (h % 900));
    const ownLens = '50mm f/1.8';
    return {
      ...(raw ? { as_shot: { temperature_k: 4800 + (h % 9) * 100, tint: (h % 7) - 3 } } : {}),
      make: 'Mock',
      model,
      lens: ownLens,
      iso: [100, 200, 400, 800][h % 4],
      shutter_s: [1 / 60, 1 / 125, 1 / 250][h % 3],
      aperture: [2, 2.8, 4, 5.6][h % 4],
      focal_mm: 50,
      ...this.decodeEcho(path, model, ownLens, request),
      datetime_original: '2026:09:' + String(10 + (h % 18)).padStart(2, '0') + ' 12:34:56',
      orientation: 1,
    };
  }

  /**
   * WP-3I §7.1: the `lens_correction` / `profile` / `lens_opcodes` /
   * `color_calibration` blocks, in the host's order. `profile` is the probe-time answer
   * about the file itself; the other three appear only when the request named them, so a
   * default decode keeps the shape this mock has always sent apart from `profile`.
   */
  private decodeEcho(path: string, model: string, ownLens: string, request?: DecodeRequest): Partial<FileMetadata> {
    return {
      ...(request?.lens.present ? this.lensCorrectionEcho(model, ownLens, request.lens) : {}),
      profile: this.profileEcho(path, model, request?.profile),
      ...(request?.lens.present ? { lens_opcodes: this.opcodeEcho(path, request.lens) } : {}),
      ...(request?.color ? { color_calibration: this.colorEcho(path, request.color) } : {}),
    };
  }

  /**
   * The synthetic Lensfun face. The mock ships no database, so it pretends every frame
   * has one profile and matches a manual pick against the frame's own EXIF names (or
   * that profile name). That is enough for `dev:mock` to show the "manual" marker and
   * for a wrong manual name to land on the host's refusal path.
   */
  private lensCorrectionEcho(model: string, ownLens: string, lens: LensRequest): Pick<FileMetadata, 'lens_correction'> {
    const requested = lens.selection;
    let reason = '';
    if (requested?.camera && requested.camera !== model) reason = 'manually selected camera is not in the lens database';
    else if (requested && requested.lens !== ownLens && requested.lens !== MOCK_LENS_PROFILE) reason = 'manually selected lens is not in the lens database';
    const available = reason === '';
    // §6.3: a switch turned off subtracts that correction; with all three off the
    // profile stays available and nothing is applied — not an error (§6.3-3).
    const effectsOff = !lens.effects.distortion && !lens.effects.tca && !lens.effects.vignetting;
    const applied = lens.correction && available && !effectsOff;
    return {
      lens_correction: {
        available,
        applied,
        profile: available ? MOCK_LENS_PROFILE : '',
        reason,
        distortion: available && lens.effects.distortion,
        tca: available && lens.effects.tca,
        vignetting: available && lens.effects.vignetting,
        scale: applied && (lens.effects.distortion || lens.effects.tca) ? 1.01 : 1,
        focus_distance_m: 0,
        focus_distance_assumed: true,
        selection: requested ? 'manual' : 'auto',
        ...(requested ? { requested: {
          ...(requested.camera ? { camera: requested.camera } : {}),
          lens: requested.lens,
          ...(requested.focal_mm ? { focal_mm: requested.focal_mm } : {}),
          ...(requested.aperture ? { aperture: requested.aperture } : {}),
        } } : {}),
      },
    };
  }

  /** The DNG inventory is synthetic: a `.dng` stands in as a file with one FixVignetteRadial. */
  private opcodeEcho(path: string, lens: LensRequest): NonNullable<FileMetadata['lens_opcodes']> {
    const isDng = this.kind(path) === 'raw' && /\.dng$/i.test(path);
    const applied = lens.opcodes === 'apply' && isDng;
    return {
      requested: lens.opcodes,
      present: isDng,
      applied,
      lists: { '1': 0, '2': 0, '3': isDng ? 1 : 0 },
      applied_ids: applied ? [3] : [],
      skipped_optional: [],
      skipped_unsupported: [],
      deferred_full_size: false,
      ...(isDng ? {} : { reason: 'this file is not a DNG; no embedded opcode lists' }),
    };
  }

  /**
   * `metadata.profile` (design §4.2/§7.1). The host answers "what profile tables would
   * follow the matrix" on every probe, so this block is always present: a `.dng` stands in
   * as a file with one synthetic profile (the `dev:mock` embedded switch needs something
   * to offer), while every other input says why it carries none. A `.dcp` request is
   * reported honestly — the mock has no filesystem, so it cannot read one.
   */
  private profileEcho(path: string, model: string, requested?: CameraProfileRequest): NonNullable<FileMetadata['profile']> {
    const isDng = this.kind(path) === 'raw' && /\.dng$/i.test(path);
    const file = requested?.source === 'file';
    const source = requested?.source ?? 'embedded';
    if (!isDng || file) {
      return {
        requested: requested !== undefined,
        applied: false,
        source,
        present: false,
        ...(requested?.source === 'file' && requested.path ? { path: requested.path } : {}),
        encoding_ignored_for_2_5d: false,
        weight_g: 1,
        white_point_k: 6504,
        ignored: [],
        reason: file
          ? 'the mock host does not read profile files'
          : 'this file is not a DNG; no embedded camera profile',
      };
    }
    return {
      requested: requested !== undefined,
      applied: requested !== undefined,
      source: 'embedded',
      present: true,
      name: MOCK_CAMERA_PROFILE,
      copyright: 'mock host (desktop/mock-host)',
      calibration_signature: 'com.mock',
      unique_camera_model: model,
      hue_sat_map: { hue: 90, sat: 30, val: 1, encoding: 'linear', interpolated: false },
      look_table: { hue: 32, sat: 16, val: 1, encoding: 'sRGB' },
      encoding_ignored_for_2_5d: false,
      weight_g: 1,
      white_point_k: 6504,
      ignored: [],
    };
  }

  /** `metadata.color_calibration`: the mock has no dual-illuminant matrices to interpolate. */
  private colorEcho(path: string, mode: 'decoder' | 'dng-dual'): NonNullable<FileMetadata['color_calibration']> {
    const isDng = this.kind(path) === 'raw' && /\.dng$/i.test(path);
    return {
      requested: mode,
      available: false,
      illuminant1_k: 0,
      illuminant2_k: 0,
      weight_g: 0,
      white_point: { temperature_k: 0, tint: 0 },
      reason: isDng ? 'the mock host has no dual-illuminant calibration' : 'this file is not a DNG; no dual-illuminant calibration',
    };
  }

  /**
   * Per-hole metadata. A hole's persisted decode goes through the same translation and
   * validation as a single frame (`holeRequest`), so its metadata echo is identical in
   * shape: `selection`/`requested`, the three sub-switches and the opcode inventory.
   * `rawPair` is the recipe exactly as the client wrote it: the real host reads the pair
   * as JSON, so a hole is validated as written rather than as `decodePair()` rounded it.
   */
  private pairDescription(pair: HalfFramePair, rawPair?: unknown) {
    const raw = rawPair && typeof rawPair === 'object' && !Array.isArray(rawPair) ? rawPair as Record<string, unknown> : {};
    const info: PairInfo = {};
    for (const side of ['left', 'right'] as const) {
      const hole = pair[side];
      const stored = raw[side];
      const storedDecode = stored && typeof stored === 'object' && !Array.isArray(stored)
        ? (stored as Record<string, unknown>).decode
        : undefined;
      if (hole && !this.opts.missing?.(hole.path)) info[side] = { ...this.dims(hole.path), kind: this.kind(hole.path) as 'raw',
        available: true, metadata: this.metadata(hole.path, this.holeRequest(hole.path, storedDecode ?? hole.decode) ?? undefined),
        ...(hole.autoExposure ? { metered_ev: 0 } : {}) };
      else info[side] = { width: 0, height: 0, available: false, error: hole ? 'Synthetic missing photograph' : 'Empty hole' };
    }
    const layout = sourcePairLayout(pair, { left: info.left?.available ? info.left : undefined, right: info.right?.available ? info.right : undefined });
    info.gates = ['left', 'right'].map(side => { const r = layout.rects[side as 'left' | 'right'];
      return { x: r.x / layout.size.width, y: r.y / layout.size.height, width: r.width / layout.size.width, height: r.height / layout.size.height }; });
    return { info, layout };
  }

  /** Synthetic control fixture only: actual pair pixel parity is tested against the native host. */
  private pairPixels(s: Session, width: number, height: number) {
    if (!s.pair) return paint(width, height, s.seed, s.params);
    const out = new Uint8Array(width * height * 4); for (let i = 3; i < out.length; i += 4) out[i] = 255;
    const gates = this.pairDescription(s.pair).info.gates!;
    for (const [i, side] of (['left', 'right'] as const).entries()) {
      const hole = s.pair[side]; if (!hole || this.opts.missing?.(hole.path)) continue;
      const g = gates[i]!, x = Math.round(g.x * width), y = Math.round(g.y * height);
      const w = Math.max(1, Math.min(width - x, Math.round(g.width * width))), h = Math.max(1, Math.min(height - y, Math.round(g.height * height)));
      const params = { ...s.params, exposure_compensation_ev: Number(s.params.exposure_compensation_ev ?? 0) + hole.exposureEV,
        print_exposure: hole.print ? 2 ** hole.print.brightnessStops : s.params.print_exposure! };
      const seed = hash(hole.path + JSON.stringify([hole.placement, hole.geometry, hole.decode]));
      const pixels = mockView(paint(w, h, seed, params), w, h, hole.adjustments ?? undefined, GEOMETRY_DEFAULT, 'srgb', 0).data;
      for (let row = 0; row < h; ++row) out.set(pixels.subarray(row * w * 4, (row + 1) * w * 4), ((y + row) * width + x) * 4);
    }
    return out;
  }

  private async dispatch(method: string, p: Record<string, unknown>): Promise<{ result: unknown; payload?: Uint8Array }> {
    switch (method) {
      case 'hello':
        return {
          result: {
            protocol: 1,
            host_version: '1.3.1-mock',
            build_info: 'mock host (desktop/mock-host) — synthetic pictures, no engine',
            backend: { api: 'mock', device_name: 'Mock GPU', driver: 'none' },
            capabilities: this.capabilities(),
            resources_dir: '(mock)',
            methods: METHODS,
            export_spaces: ['sRGB', 'display-p3', 'prophoto', 'adobe-rgb', 'rec2020'],
            tiff_options: ['lzw', 'preview-page'],
            thumbnail_options: ['embedded-only'],
            // Print-side optical dodge/burn (WP-3E) is a view option, like
            // `no_film`: the harness always advertises it so the masks page's
            // section, the O overlay and the print-side layers can be driven.
            view_options: [
              ...(this.opts.supportsNoFilm ? ['no_film'] : []),
              'export_intent',
              'optical_dodge_burn',
            ],
            // Both process versions, so a frame can be switched between the
            // encoded (PV1) and the linear (PV2) pipeline in the harness — the
            // dodge/burn stage only exists in PV2, and `setProcessVersion`
            // refuses a version the host does not list here.
            process_versions: [1, 2],
            ai_runtime: this.aiCapabilitiesPayload(),
            frame_options: [
              ...(this.opts.supportsNoFilm ? ['no-film'] : []),
              'instant-card',
              'instant-paper',
            ],
          },
        };
      case 'ping':
      case 'shutdown':
        return { result: {} };
      case 'cancel':
        return { result: { was_running: false } };
      case 'prefetch': {
        const items = Array.isArray(p.items) ? p.items.length : 0;
        return { result: { queued: items } };
      }
      case 'params_schema':
        return {
          result: {
            schema_version: 1,
            fields: FIELDS.map((f) => ({ ...f, default: defaultFor(f) })),
          },
        };
      case 'print_lut_catalog':
        return { result: { stocks: [] } };
      case 'memory_report':
        return { result: { persistent: { bytes: 0 }, sessions: [] } };
      case 'probe': {
        const path = String(p.path ?? '');
        if (this.opts.missing?.(path)) throw new HostError('not_found', `${path}: no such file`);
        return { result: { kind: this.kind(path), ...this.dims(path), metadata: this.metadata(path) } };
      }
      case 'thumbnail': {
        const path = String(p.path ?? '');
        if ('embedded_only' in p && typeof p.embedded_only !== 'boolean')
          throw new HostError('bad_request', 'embedded_only must be boolean');
        if (this.opts.missing?.(path)) throw new HostError('not_found', `${path}: no such file`);
        if (p.embedded_only && (this.kind(path) !== 'raw' || /\.(?:heic|heif|hif|exr|spektrapair)$/i.test(path)))
          throw new HostError('unsupported', 'embedded_only thumbnails require a RAW file');
        const edge = Math.max(16, Math.min(1024, Number(p.long_edge ?? 256)));
        const { width, height } = this.dims(path);
        const s = edge / Math.max(width, height);
        const w = Math.max(1, Math.round(width * s));
        const h = Math.max(1, Math.round(height * s));
        const pixels = paint(w, h, hash(path), null);
        return { result: { image: imageInfo(w, h), source: this.kind(path) === 'raw' ? 'embedded' : 'decode', orientation_applied: true }, payload: pixels };
      }
      case 'open': {
        const path = String(p.path ?? '');
        if (this.opts.missing?.(path)) throw new HostError('not_found', `${path}: no such file`);
        const params: Record<string, Value> = {};
        for (const f of FIELDS) params[f.name] = defaultFor(f);
        const incoming = (p.params ?? {}) as Record<string, unknown>;
        this.validate(incoming);
        Object.assign(params, incoming);
        const decode = this.readDecode(path, p.decode);
        const id = 's' + this.next++;
        const { width, height } = this.dims(path);
        this.sessions.set(id, { id, path, width, height, params, seed: hash(path), decodeKey: decode.key, viewPrints: new Map() });
        return {
          result: {
            session: id,
            width,
            height,
            kind: this.kind(path),
            metadata: this.metadata(path, decode),
            params,
            timings_ms: { decode: 12, open: 3 },
          },
        };
      }
      case 'open_pair':
      case 'update_pair': {
        const pair = decodePair(p.pair); if (!pair) throw new HostError('bad_request', 'invalid pair recipe');
        const old = method === 'update_pair' ? this.session(p) : null;
        if (old && !old.pair) throw new HostError('bad_request', 'update_pair needs a pair session');
        const path = old?.path ?? String(p.path ?? '');
        const incoming = (p.params ?? {}) as Record<string, Value>; this.validate(incoming);
        const params: Record<string, Value> = old ? { ...old.params } : Object.fromEntries(FIELDS.map(f => [f.name, defaultFor(f)]));
        Object.assign(params, incoming, { auto_exposure: false });
        const { info, layout } = this.pairDescription(pair, p.pair), id = old?.id ?? 's' + this.next++;
        const s: Session = { id, path, ...layout.size, params, seed: hash(path), decodeKey: '', viewPrints: new Map(), pair, pairInfo: info };
        this.sessions.set(id, s);
        return { result: { session: id, ...layout.size, kind: 'pair', metadata: info.left?.metadata ?? info.right?.metadata ?? {}, pair_info: info, params, timings_ms: { decode: 0, open: 0 } } };
      }
      case 'redecode': {
        const s = this.session(p);
        const decode = this.readDecode(s.path, p.decode);
        s.viewPrints.clear();
        s.decodeKey = decode.key;
        return {
          result: { session: s.id, width: s.width, height: s.height, kind: this.kind(s.path), metadata: this.metadata(s.path, decode), params: s.params, timings_ms: { decode: 12, open: 3 } },
        };
      }
      case 'close':
        this.sessions.delete(String(p.session ?? ''));
        return { result: {} };
      case 'set_params': {
        const s = this.session(p);
        const delta = (p.delta ?? {}) as Record<string, unknown>;
        this.validate(delta);
        Object.assign(s.params, delta);
        s.viewPrints.clear();
        return { result: { params: s.params } };
      }
      case 'get_params':
        return { result: { params: this.session(p).params } };
      case 'solve': {
        const s = this.session(p);
        return {
          result: {
            solved_params: { c_filter_neutral: 0, m_filter_neutral: 55, y_filter_neutral: 65, ...(!s.pair ? { exposure_compensation_ev:
              ({ balanced: .3, center: .1, protect_highlights: -.4, protect_shadows: .6 } as Record<string, number>)[String(s.params.auto_exposure_method)] ?? 0 } : {}) },
            exposure_ev_by_method: { balanced: 0.3, center: 0.1, protect_highlights: -0.4, protect_shadows: 0.6 },
            session: s.id,
          },
        };
      }
      case 'render': {
        const s = this.session(p);
        const tier = String(p.tier ?? 'preview');
        const format = String(p.format ?? 'rgba8');
        if (format !== 'rgba8' && format !== 'rgba16') throw new HostError('bad_request', `format ${format}`);
        const preview = Number(s.params.preview_long_edge ?? 2560) || 2560;
        const scale = tier === 'full' ? 1 : Math.min(1, preview / Math.max(s.width, s.height));
        const w = Math.max(1, Math.round(s.width * scale));
        const h = Math.max(1, Math.round(s.height * scale));
        if (this.opts.renderDelayMs) await sleep(tier === 'full' ? this.opts.renderDelayMs * 3 : this.opts.renderDelayMs);
        const rgba8 = paint(w, h, s.seed, s.params);
        let payload: Uint8Array = rgba8;
        if (format === 'rgba16') {
          payload = new Uint8Array(w * h * 8);
          const dv = new DataView(payload.buffer);
          for (let i = 0; i < w * h * 4; i++) dv.setUint16(i * 2, rgba8[i]! * 257, true);
        }
        return {
          result: {
            image: {
              width: w,
              height: h,
              format,
              color_space: format === 'rgba8' ? (p.display === 'display-p3' ? 'Display P3' : 'sRGB') : 'ProPhoto RGB',
              row_bytes: w * (format === 'rgba8' ? 4 : 8),
            },
            tier,
            reprinted: Boolean(p.reprint),
            timings_ms: { render: 5 },
          },
          payload,
        };
      }
      case 'render_view': {
        const s = this.session(p);
        const noFilm = this.noFilm(p, s);
        if (p.params) this.snapshot(s, p.params as Record<string, Value>);
        if (!noFilm && p.source_geometry && JSON.stringify(p.source_geometry) !== JSON.stringify(s.sourceGeometry ?? GEOMETRY_DEFAULT)) {
          s.sourceGeometry = structuredClone(p.source_geometry as Geometry); s.viewPrints.clear();
        }
        const tier = String(p.tier ?? 'live');
        const display = String(p.display ?? 'srgb');
        if (display !== 'srgb' && display !== 'display-p3') throw new HostError('bad_request', 'preview display must be srgb or display-p3');
        if ('export_intent' in p && typeof p.export_intent !== 'boolean')
          throw new HostError('bad_request', 'export_intent must be a boolean');
        const exportIntent = p.export_intent === true;
        const proofColorSpace = exportIntent ? String(p.color_space ?? (display === 'display-p3' ? 'display-p3' : 'sRGB')) : '';
        if (exportIntent && !['sRGB', 'display-p3', 'prophoto', 'adobe-rgb', 'rec2020'].includes(proofColorSpace))
          throw new HostError('bad_request', 'unsupported target colour space');
        const cached = !noFilm && s.viewPrints.has(tier);
        let print = noFilm ? undefined : s.viewPrints.get(tier);
        if (!print) {
          const edge = Number(s.params.preview_long_edge ?? 2560) || 2560;
          const scale = tier === 'full' ? 1 : Math.min(1, edge / Math.max(s.width, s.height));
          const width = Math.max(1, Math.round(s.width * scale)), height = Math.max(1, Math.round(s.height * scale));
          print = mockView(noFilm ? paint(width, height, s.seed, null) : this.pairPixels(s, width, height), width, height, undefined,
            noFilm ? GEOMETRY_DEFAULT : s.sourceGeometry ?? GEOMETRY_DEFAULT, 'srgb', 0);
          if (!noFilm) s.viewPrints.set(tier, print);
        }
        if (this.opts.renderDelayMs) await sleep(tier === 'full' ? this.opts.renderDelayMs * 3 : this.opts.renderDelayMs);
        const view = mockView(print.data, print.width, print.height, p.adjustments as Adjustments | undefined,
          p.geometry as Geometry | undefined, display, Number(p.long_edge ?? 0));
        let proofStats: { pixels: number; moved_fraction: number; outside_fraction: number; clipped_fraction: number } | undefined;
        if (exportIntent) {
          const pixels = view.width * view.height;
          let clipped = 0;
          for (let i = 0; i < view.data.length; i += 4) {
            const r = view.data[i]!, g = view.data[i + 1]!, b = view.data[i + 2]!;
            if (r === 0 || g === 0 || b === 0 || r === 255 || g === 255 || b === 255) clipped++;
          }
          const clippedFraction = pixels > 0 ? clipped / pixels : 0;
          proofStats = {
            pixels,
            moved_fraction: proofColorSpace === 'prophoto' ? 0 : Math.min(1, clippedFraction * 0.5),
            outside_fraction: proofColorSpace === 'prophoto' ? 0 : Math.min(1, clippedFraction * 0.25),
            clipped_fraction: clippedFraction,
          };
        }
        return {
          result: { image: { ...imageInfo(view.width, view.height), color_space: display === 'display-p3' ? 'Display P3' : 'sRGB', processed: true,
            source_width: outputSize(noFilm ? GEOMETRY_DEFAULT : s.sourceGeometry ?? GEOMETRY_DEFAULT, s).width,
            source_height: outputSize(noFilm ? GEOMETRY_DEFAULT : s.sourceGeometry ?? GEOMETRY_DEFAULT, s).height },
            tier, print_cached: cached, generation: p.generation, pair_info: s.pairInfo,
            ...(proofStats ? { proof_stats: proofStats, proof_color_space: proofColorSpace } : {}),
            timings_ms: { mock_view: 5 } },
          payload: view.data,
        };
      }
      case 'render_proof': {
        // Synthetic protocol fixture only; not a colour or gamut-stat oracle.
        const s = this.sourceSession(p);
        const cineon = p.format === 'di';
        const noFilm = this.noFilm(p, s, cineon);
        if (p.params) this.snapshot(s, p.params as Record<string, Value>);
        const edge = Number(p.proof_long_edge);
        if (!Number.isInteger(edge) || edge < 1 || edge > 4096) throw new HostError('bad_request', 'invalid proof size');
        const display = String(p.display ?? 'srgb');
        if (!['srgb', 'display-p3'].includes(display)) throw new HostError('bad_request', 'invalid proof display');
        const source = mockView(paint(s.width, s.height, s.seed, noFilm ? null : s.params), s.width, s.height,
          undefined, noFilm ? GEOMETRY_DEFAULT : p.source_geometry as Geometry | undefined, 'srgb', 0);
        const file = mockView(source.data, source.width, source.height,
          cineon ? undefined : p.adjustments as Adjustments | undefined, p.geometry as Geometry | undefined, 'srgb', cineon ? 0 : Number(p.long_edge ?? 0));
        const view = mockView(file.data, file.width, file.height, undefined, GEOMETRY_DEFAULT, display, edge);
        return { result: { image: { ...imageInfo(view.width, view.height), color_space: display },
          generation: p.generation, file_width: file.width, file_height: file.height,
          color_space: cineon ? 'ProPhoto RGB' : p.color_space, bit_depth: cineon || p.format === 'tiff16' ? 16 : 8,
          ...(cineon ? { encoding: 'cineon' } : {}),
          compression_simulated: false, print_cached: false,
          stats: { pixels: file.width * file.height, moved_fraction: 0, clipped_fraction: 0, outside_fraction: 0 },
          timings_ms: { print: 0, post: 0, readback: 0, total: 0 }, mock: true }, payload: view.data };
      }
      case 'mask_preview': {
        this.session(p);
        const width = Number(p.width), height = Number(p.height);
        const layers = decodeLocalAdjustments((p.adjustments as { localAdjustments?: unknown } | undefined)?.localAdjustments);
        if (layers.length !== 1 || !Number.isInteger(width) || !Number.isInteger(height)
          || width < 1 || height < 1 || width > 1024 || height > 1024)
          throw new HostError('bad_request', 'mask_preview requires one layer and dimensions within 1..1024');
        const layer = layers[0]!;
        if (layer.kind === 'subject') throw new HostError('unsupported', 'subject preview requires the native host');
        const coverage = new Uint8Array(width * height);
        // A hidden layer previews as empty, exactly like the native host.
        if (layer.enabled === false) return { result: { width, height }, payload: coverage };
        for (let y = 0; y < height; y++) {
          for (let x = 0; x < width; x++) {
            coverage[y * width + x] = Math.round(255 * maskWeight(layer, (x + .5) / width, (y + .5) / height, width / height));
          }
        }
        return { result: { width, height }, payload: coverage };
      }
      case 'sample_linear_print': {
        // The Layer 2 eyedropper's sample (HOST-PROTOCOL.md §3). The colour is
        // fixed on purpose: a cool grey that `solveLayer2Neutral` must answer
        // with temperature 93 / tint 23 (the hand check in
        // `src/shared/neutralPicker.ts`), so the e2e can name the numbers
        // instead of re-deriving the model. The mock has no PV2 pipeline, so
        // the version gate stays the caller's (hello.methods + process version).
        const s = this.session(p);
        const version = p.process_version;
        if (version !== undefined && version !== 1 && version !== 2)
          throw new HostError('bad_request', 'unsupported process_version; this host supports versions 1 and 2');
        if (version === 1)
          throw new HostError('unsupported', 'sample_linear_print requires a process_version 2 session');
        const { x, y } = p;
        if (typeof x !== 'number' || typeof y !== 'number' || !Number.isFinite(x) || !Number.isFinite(y)
          || x < 0 || x > 1 || y < 0 || y > 1)
          throw new HostError('bad_request', 'sample_linear_print: x and y must be normalized source coordinates between 0 and 1');
        const radius = p.radius === undefined ? 2 : p.radius;
        if (typeof radius !== 'number' || !Number.isInteger(radius) || radius < 0 || radius > 8)
          throw new HostError('bad_request', 'sample_linear_print: radius must be a whole number of pixels between 0 and 8');
        return { result: { rgb: [0.5, 0.6, 0.7], width: s.width, height: s.height, radius,
          ...(version === undefined ? {} : { process_version: version }) } };
      }
      case 'render_source': {
        // The decoded source, before film, grade and crop: the synthetic picture without a print.
        const s = this.session(p);
        const version = p.process_version;
        if (version !== undefined && version !== 1 && version !== 2)
          throw new HostError('bad_request', 'unsupported process_version; this host supports versions 1 and 2');
        const processVersion = version === undefined ? 1 : version;
        const display = String(p.display ?? 'srgb');
        if (display !== 'srgb' && display !== 'display-p3') throw new HostError('bad_request', 'display must be srgb or display-p3');
        const le = Number(p.long_edge ?? 0);
        const k = le > 0 ? Math.min(1, le / Math.max(s.width, s.height)) : 1;
        const w = Math.max(1, Math.round(s.width * k)), h = Math.max(1, Math.round(s.height * k));
        return { result: { image: { ...imageInfo(w, h), color_space: display === 'display-p3' ? 'Display P3' : 'sRGB' },
          generation: p.generation, source: 'decoded', process_version: processVersion }, payload: paint(w, h, s.seed, null) };
      }
      case 'scene_latitude':
        return { result: latitude(this.session(p), (p.request ?? {}) as Record<string, unknown>) };
      case 'overscan_geometry':
        throw new HostError('unsupported', 'overscan is not available on this host');
      case 'preview_stock_lut': {
        const w = 64, h = 64;
        return { result: { image: imageInfo(w, h) }, payload: paint(w, h, hash(String(p.print_stock)), null) };
      }
      case 'progress':
        return { result: { fraction: 1, stage: 'done' } };
      case 'export_image': {
        const s = this.session(p);
        const le = Number(p.long_edge ?? 0);
        const k = le > 0 ? Math.min(1, le / Math.max(s.width, s.height)) : 1;
        return {
          result: {
            path: String(p.path),
            width: Math.round(s.width * k),
            height: Math.round(s.height * k),
            bytes: 0,
            mock: true,
          },
        };
      }
      case 'export_cineon':
      case 'export_frame': {
        const s = p.session ? this.session(p) : null;
        const noFilm = this.noFilm(p, s, method === 'export_cineon');
        const sourcePath = s?.path ?? String(p.source_path ?? '');
        if (!sourcePath || !p.path) throw new HostError('bad_request', 'export needs source_path or session and path');
        if (this.opts.missing?.(sourcePath)) throw new HostError('not_found', `${sourcePath}: no such file`);
        if (!['jpeg', 'png', 'tiff8', 'tiff16'].includes(String(p.format ?? 'tiff16'))) throw new HostError('bad_request', 'unsupported export format');
        const decode = this.readDecode(sourcePath, p.decode);
        const editor = s && (p.decode === undefined || decode.key === s.decodeKey) ? s : null;
        if (p.params) {
          this.validate(p.params as Record<string, unknown>);
          if (editor) this.snapshot(editor, p.params as Record<string, Value>);
        }
        const native = s ? { width: s.width, height: s.height } : this.dims(sourcePath);
        const cut = outputSize(noFilm ? GEOMETRY_DEFAULT : (p.source_geometry as Geometry | undefined) ?? GEOMETRY_DEFAULT, native);
        const out = outputSize((p.geometry as Geometry | undefined) ?? GEOMETRY_DEFAULT, cut);
        const edge = method === 'export_cineon' ? 0 : Number(p.long_edge ?? 0);
        const scale = edge > 0 ? Math.min(1, edge / Math.max(out.width, out.height)) : 1;
        await this.progress(p);
        return { result: { path: String(p.path), width: Math.max(1, Math.round(out.width * scale)),
          height: Math.max(1, Math.round(out.height * scale)), bytes: 0, color_space: p.color_space ?? 'srgb',
          generation: p.generation, print_cached: !noFilm && (editor?.viewPrints.has('full') ?? false), exif_copied: true,
          ...(method === 'export_cineon' ? { encoding: 'cineon', primaries: 'ProPhoto RGB', view_luts: [] } : {}),
          timings_ms: { print: 0, post: 0, readback: 0, encode_write: 0, total: 0 }, mock: true } };
      }
      case 'export_cube':
      case 'export_di':
        return { result: { path: String(p.path), mock: true } };
      case 'configure_ai_models':
        return { result: { ai_runtime: this.aiCapabilitiesPayload() } };
      case 'configure_ai_runtime': {
        if (typeof p.ep_preference === 'string') this.aiRuntimeConfig.ep_preference = p.ep_preference;
        if (typeof p.idle_timeout_secs === 'number') this.aiRuntimeConfig.idle_timeout_secs = p.idle_timeout_secs;
        if (typeof p.device_id === 'number') this.aiRuntimeConfig.device_id = p.device_id;
        if (typeof p.intra_threads === 'number') this.aiRuntimeConfig.intra_threads = p.intra_threads;
        if (typeof p.smart_cli_path === 'string') this.aiRuntimeConfig.smart_cli_path = p.smart_cli_path;
        if (typeof p.smart_model_path === 'string') this.aiRuntimeConfig.smart_model_path = p.smart_model_path;
        return { result: { ai: this.aiStatusPayload(), ai_runtime: this.aiCapabilitiesPayload() } };
      }
      case 'ai_runtime_status':
        return { result: this.aiStatusPayload() };
      case 'ai_unload':
        return { result: { unloaded: 0, ai: this.aiStatusPayload() } };
      case 'retouch_apply': {
        const s = this.session(p);
        if (s.pair) throw new HostError('bad_request', 'retouch is only supported on single-photo sessions');
        const op = (p.op ?? {}) as { id?: string };
        return {
          result: {
            op_id: String(op.id ?? 'retouch-1'),
            bbox: { x: 0, y: 0, w: Math.min(512, s.width), h: Math.min(512, s.height) },
            backend_used: 'mock',
            elapsed_ms: 1,
            cache_hit: false,
            applied_count: 1,
          },
        };
      }
      case 'retouch_sync': {
        const s = this.session(p);
        if (s.pair) throw new HostError('bad_request', 'retouch is only supported on single-photo sessions');
        const ops = Array.isArray(p.ops) ? p.ops : [];
        return { result: { applied_count: ops.length, cache_hits: ops.length, elapsed_ms: 1 } };
      }
      default:
        throw new HostError('bad_request', `unknown method ${method}`);
    }
  }

  private validate(delta: Record<string, unknown>) {
    for (const [k, v] of Object.entries(delta)) {
      const f = FIELDS.find((x) => x.name === k);
      if (!f) throw new HostError('bad_request', `unknown parameter '${k}'`);
      const t = typeof v;
      const ok =
        (f.type === 'bool' && t === 'boolean') ||
        (f.type === 'str' && t === 'string') ||
        ((f.type === 'float' || f.type === 'int') && t === 'number');
      if (!ok) throw new HostError('bad_request', `parameter '${k}' has the wrong type`);
      if (f.range && typeof v === 'number' && (v < f.range[0]! - 1e-9 || v > f.range[1]! + 1e-9))
        throw new HostError('bad_request', `parameter '${k}' = ${v} is outside ${f.range[0]}…${f.range[1]}`);
      // The real host refuses an explicit request for an unported feature.
      if (this.opts.realisticUnsupported && v === true) {
        const gate: Record<string, string> = {
          digital_intermediate: 'digital_intermediate',
          scene_latitude_active: 'scene_latitude_mapping',
          contrast_mask_active: 'contrast_mask',
          overscan_active: 'overscan',
          date_imprint_active: 'date_imprint',
        };
        if (gate[k]) throw new HostError('unsupported', `${gate[k]} is not available on this host`);
      }
    }
  }
}

function sleep(ms: number) {
  return new Promise((r) => setTimeout(r, ms));
}

function imageInfo(w: number, h: number) {
  return { width: w, height: h, format: 'rgba8', color_space: 'sRGB', row_bytes: w * 4 };
}

/**
 * A synthetic landscape: sky gradient, sun, hills, a few "buildings", per-path
 * colours. With params, a crude print: exposure, filters, stock tint, grain.
 * Deliberately has a distinct top-left corner (a small red square) so a flip
 * or a quarter turn is visible.
 */
export function paint(w: number, h: number, seed: number, params: Record<string, Value> | null): Uint8Array {
  const out = new Uint8Array(w * h * 4);
  const hue = (seed % 360) / 360;
  const sunX = 0.25 + ((seed >>> 8) % 50) / 100;
  const sunY = 0.2 + ((seed >>> 16) % 20) / 100;
  let gain = 1;
  let yShift = 0;
  let mShift = 0;
  let tint = 0;
  let grain = 0;
  let contrast = 1;
  let scanNeg = false;
  if (params) {
    const pe = Number(params.print_exposure ?? 1);
    gain = Math.pow(1 / Math.max(pe, 0.05), 0.6) * Math.pow(2, Number(params.exposure_compensation_ev ?? 0) * 0.15);
    const scale = Number(params.filter_shift_scale ?? 1) / 40;
    yShift = Number(params.y_filter_shift ?? 0) * scale;
    mShift = Number(params.m_filter_shift ?? 0) * scale;
    tint = stockHue(String(params.film_stock ?? '')) - 0.5 + (stockHue(String(params.print_stock ?? '')) - 0.5) * 0.5;
    grain = params.grain_active ? 0.05 * Number(params.grain_amount ?? 1) : 0;
    contrast = 0.9 + stockHue(String(params.print_stock ?? '')) * 0.4;
    scanNeg = Boolean(params.scan_film) && String(params.film_stock ?? '').length % 2 === 0;
  }
  let rnd = seed || 1;
  for (let y = 0; y < h; y++) {
    const v = y / h;
    for (let x = 0; x < w; x++) {
      const u = x / w;
      let r: number, g: number, b: number;
      const horizon = 0.62 + 0.06 * Math.sin(u * 9 + hue * 6) + 0.03 * Math.sin(u * 23);
      if (v < horizon) {
        // sky
        const t = v / horizon;
        r = 0.35 + 0.4 * t + 0.2 * Math.cos(hue * 6.28);
        g = 0.5 + 0.3 * t;
        b = 0.9 - 0.2 * t + 0.1 * Math.sin(hue * 6.28);
        const d = Math.hypot((u - sunX) * (w / h), v - sunY);
        const sun = Math.max(0, 1 - d / 0.08);
        r += sun * 1.2;
        g += sun * 1.0;
        b += sun * 0.6;
        // buildings
        const bx = Math.floor(u * 14);
        const bh = 0.15 + ((hash(String(bx + seed)) % 100) / 100) * 0.25;
        if (v > horizon - bh && (bx + (seed & 1)) % 3 !== 0) {
          const lit = (Math.floor(u * w / 9) + Math.floor(v * h / 11)) % 5 === 0;
          r = lit ? 0.95 : 0.2;
          g = lit ? 0.8 : 0.22;
          b = lit ? 0.45 : 0.28;
        }
      } else {
        const t = (v - horizon) / (1 - horizon);
        r = 0.2 + 0.25 * (1 - t) + 0.1 * Math.sin(hue * 6.28 + 1);
        g = 0.35 + 0.2 * (1 - t);
        b = 0.15 + 0.1 * t;
      }
      if (u < 0.04 && v < 0.04 * (w / h)) {
        r = 1;
        g = 0.1;
        b = 0.1;
      }
      if (params) {
        r *= gain * (1 + tint * 0.3) * (1 - yShift * 0.1 - mShift * 0.0);
        g *= gain * (1 - mShift * 0.25);
        b *= gain * (1 - tint * 0.3) * (1 + yShift * 0.25);
        r = 0.5 + (r - 0.5) * contrast;
        g = 0.5 + (g - 0.5) * contrast;
        b = 0.5 + (b - 0.5) * contrast;
        if (grain) {
          rnd = (Math.imul(rnd, 1664525) + 1013904223) >>> 0;
          const n = ((rnd >>> 8) / 16777216 - 0.5) * grain;
          r += n;
          g += n;
          b += n;
        }
        if (scanNeg) {
          r = 1 - r * 0.6;
          g = 0.85 - g * 0.6;
          b = 0.7 - b * 0.6;
        }
      }
      const i = (y * w + x) * 4;
      out[i] = clamp8(r);
      out[i + 1] = clamp8(g);
      out[i + 2] = clamp8(b);
      out[i + 3] = 255;
    }
  }
  return out;
}

function clamp8(v: number): number {
  return v <= 0 ? 0 : v >= 1 ? 255 : Math.round(v * 255);
}

function latitude(s: Session, req: Record<string, unknown>) {
  const n = 64;
  const lo = -10;
  const hi = 10;
  const fractions: number[] = [];
  let total = 0;
  for (let i = 0; i < n; i++) {
    const c = lo + ((i + 0.5) * (hi - lo)) / n;
    const v = Math.exp(-((c + 0.5) ** 2) / 6) + 0.3 * Math.exp(-((c - 3) ** 2) / 1.5) * ((s.seed % 7) / 7);
    fractions.push(v);
    total += v;
  }
  for (let i = 0; i < n; i++) fractions[i] = fractions[i]! / total;
  const hp = Number(req.highlight_pull_back ?? 0);
  const sp = Number(req.shadow_pull_back ?? 0);
  const rampEV: number[] = [];
  const rampY: number[] = [];
  for (let e = -8; e <= 8; e += 0.25) {
    rampEV.push(e);
    rampY.push(0.9 / (1 + Math.exp(-(e + 0.5) / 1.2)) + 0.01);
  }
  const side = (on: boolean, pull: number, extreme: number, boundary: number) => ({
    on,
    pull_back: pull,
    minimum_pull_back: Math.max(0, Math.abs(extreme - boundary) - 0.2),
    scene_extreme_ev: extreme,
    medium_boundary_ev: boundary,
    knee: on ? boundary - Math.sign(boundary) * 1.5 : null,
    room: on ? 0.5 : null,
    landing_ev: boundary,
    slope_at_extreme: 0.3,
  });
  return {
    medium: { shadow_ev: -3.6, highlight_ev: 2.1, latitude_stops: 5.7, y_black: 0.01, y_white: 0.91, ramp_ev: rampEV, ramp_y: rampY },
    scene: {
      norm: 'power',
      samples: 65536,
      p0_1: -7.2,
      p1: -5.5,
      p50: -0.5,
      p99: 3.2,
      p99_9: 4.1,
      histogram: { lo_ev: lo, hi_ev: hi, fractions },
    },
    suggested: { highlight_pull_back: 2, shadow_pull_back: 3.5, margin_used: 0.25, valid: true },
    fit: {
      valid: true,
      issues: [],
      warnings: [],
      highlight: side(hp > 0, hp, 4.1, 2.1),
      shadow: side(sp > 0, sp, -7.2, -3.6),
      core_stops: 3,
      params_delta: {
        scene_latitude_active: hp > 0 || sp > 0,
        scene_latitude_norm: 'power',
        scene_latitude_highlight_knee: 2 - hp * 0.2,
        scene_latitude_highlight_room: hp * 0.1,
        scene_latitude_shadow_knee: -2 + sp * 0.2,
        scene_latitude_shadow_room: sp * 0.1,
        scene_latitude_rolloff: Number(req.rolloff ?? 2),
        scene_latitude_max_lift: Number(req.max_lift ?? 4),
      },
    },
  };
}
