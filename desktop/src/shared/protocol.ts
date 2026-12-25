// protocol.ts — the types of `desktop/HOST-PROTOCOL.md`, as the app reads them.
//
// The host owns the contract; this file is the frontend's reading of it. Every
// optional field here is optional because the protocol says so or because a
// request in `desktop/PROTOCOL-REQUESTS.md` has not landed yet — read the
// comment before making one required.

import type { OUTPUT_FORMATS, TARGET_COLOR_SPACES } from './params.generated.ts';

export type HostErrorCode =
  | 'bad_request'
  | 'not_found'
  | 'decode_failed'
  | 'engine_error'
  | 'unsupported'
  | 'cancelled'
  | 'destination_exists'
  | 'io_error'
  | 'internal'
  // Frontend-side codes (never sent by the host):
  | 'host_exited'
  | 'timeout'
  | 'not_running';

/** Per-request subject result. A loaded ORT session is not execution evidence. */
export interface SubjectOutcome {
  source: 'ai' | 'colour' | 'ellipse' | 'unknown' | 'failed';
  inferred: boolean;
  cache: 'none' | 'mask' | 'prediction';
  model: string;
  provider: string | null;
  requested_ep: string;
  requested_device: number | null;
  device: number | null;
  cpu_fallback: boolean;
  reason: string;
}

export interface SubjectContract {
  version: 1;
  device_min: -1;
  device_max: 15;
  allow_cpu_fallback: boolean;
  pv2_allow_heuristic: boolean;
}

export interface HostError {
  subject_ai?: SubjectOutcome;
  code: HostErrorCode | string;
  message: string;
}

export interface RequestHeader {
  id: number;
  method: string;
  params: Record<string, unknown>;
}

export interface ResponseHeaderOk {
  id: number;
  ok: true;
  result: Record<string, unknown>;
}
export interface ResponseHeaderErr {
  id: number;
  ok: false;
  error: HostError;
}
export type ResponseHeader = ResponseHeaderOk | ResponseHeaderErr;

export interface EventHeader {
  event: string;
  [k: string]: unknown;
}

export type PixelFormat = 'rgba8' | 'rgba16';
export type DisplaySpace = 'srgb' | 'display-p3';
export type TargetColorSpace = (typeof TARGET_COLOR_SPACES)[number]['value'];
export type OutputFormat = (typeof OUTPUT_FORMATS)[number];

export interface ProofStats {
  pixels: number;
  moved_fraction: number;
  outside_fraction: number;
  clipped_fraction: number;
}

/**
 * WP-3E: the print-side optical dodge/burn map the host injected for this
 * render. `active` means a contributing layer set reached the print; `width` x
 * `height` is the float32 EV grid in the visible frame (0 when inactive), and
 * `uploaded` is false on a cache hit. Additive: an older host omits it.
 */
export interface OpticalDodgeBurnStats {
  active: boolean;
  width: number;
  height: number;
  bytes: number;
  uploaded: boolean;
  ms: number;
}

export interface ImageInfo {
  width: number;
  height: number;
  format: PixelFormat;
  color_space: string;
  row_bytes: number;
  source_width?: number;
  source_height?: number;
}

export interface Capabilities {
  subject_ai?: SubjectContract;
  version?: string;
  engine?: string;
  max_mp?: number;
  max_pixels?: number;
  max_texture_dimension_2d?: number;
  tiers?: Record<string, number | null>;
  transport_version?: number;
  schema_version?: number;
  backend?: {
    spectral?: string;
    gpu?: string;
    gpu_available?: boolean;
    vulkan_api_version?: '1.0' | '1.2';
    render_core?: string;
    unsupported_features?: string[];
    [k: string]: unknown;
  };
  [k: string]: unknown;
}

/**
 * A processed-view capability advertised in `hello.view_options`. The type
 * stays open (`string & Record<never, never>`) because a newer host must keep
 * working with this desktop; the values the app checks are named so a typo is
 * a type error. `optical_dodge_burn` (WP-3E) means `adjustments.opticalDodgeBurn`
 * is applied to the print before the paper curves on `render_view`,
 * `render_linear_print`, `export_frame` and `render_proof`.
 */
export type ViewOption =
  | 'no_film'
  | 'export_intent'
  | 'optical_dodge_burn'
  | (string & Record<never, never>);

export interface HelloResult {
  protocol: number;
  host_version: string;
  build_info: string;
  backend: {
    api: string;
    device_name: string;
    driver?: string;
    vram_mb?: number;
    /** False when the engine could not start (no Vulkan device); `error` says why. */
    available?: boolean;
    error?: string;
    math_mode?: string;
    render_core?: string;
  };
  /** Null when the engine could not start. */
  capabilities: Capabilities | null;
  resources_dir: string;
  /** The methods this host answers (R1's `write_image` among them). */
  methods?: string[];
  /** Accepted values for the optional top-level process_version field. */
  process_versions?: number[];
  /** Actual host output transforms and ICCs, in recipe wire names. */
  export_spaces?: string[];
  output_formats?: OutputFormat[];
  /** Processed display pixel transports, independent of output/file encodings. */
  view_formats?: PixelFormat[];
  /** Optional processed-view modes; absent means legacy film-only rendering. */
  view_options?: ViewOption[];
  /** Optional RAW preview modes; embedded-only never falls back to RAW decode. */
  thumbnail_options?: string[];
  tiff_options?: string[];
  /** "no-film": export_frame and render_proof take `no_film` -- the decode instead of the print (R4). */
  frame_options?: string[];
  /** Frontend-side: true when the mock host answered. */
  mock?: boolean;
  /** True when the interactive host runs a background adjacent-photo pre-decoder. */
  prefetch?: boolean;
  /** True when this host runs the multi-stage batch export pipeline. */
  export_pipeline?: boolean;
  /** Optional centralized AI runtime capabilities (Phase 1A+). */
  ai_runtime?: AiRuntimeCapabilities;
}

export type AiModelTask = 'subject-segmentation' | 'inpaint-fast' | 'inpaint-smart';
export type AiEpPreference = 'auto' | 'dml' | 'cuda' | 'tensorrt' | 'openvino' | 'cpu';

export interface AiRuntimeCapabilities {
  ort_loaded: boolean;
  ort_version?: string;
  ep_preference?: AiEpPreference | string;
  available_providers?: string[];
  idle_timeout_secs?: number;
  device_id?: number;
  intra_threads?: number;
  configured_tasks: string[];
  smart_worker_configured: boolean;
}

export interface AiRuntimeConfigPatch {
  ep_preference?: AiEpPreference;
  idle_timeout_secs?: number;
  device_id?: number;
  intra_threads?: number;
  smart_worker_path?: string;
  smart_cli_path?: string;
  smart_model_path?: string;
}

export interface AiRuntimeTaskStatus {
  configured: boolean;
  loaded: boolean;
  available: boolean;
  backend: string;
  precision?: string;
  pack_id?: string;
  provider?: string;
  model_path?: string;
  status: string;
}

export interface AiRuntimeSmartWorkerStatus {
  configured: boolean;
  running: boolean;
  worker_path?: string;
  cli_path?: string;
  model_path?: string;
  status: string;
}

export interface AiRuntimeStatus {
  ort_loaded: boolean;
  ort_version?: string;
  ort_dll_path?: string;
  available_providers?: string[];
  idle_timeout_secs: number;
  ep_preference: string;
  device_id: number;
  intra_threads: number;
  tasks: Record<string, AiRuntimeTaskStatus>;
  smart_worker: AiRuntimeSmartWorkerStatus;
}

export interface AiUnloadResult {
  unloaded: number;
  ai: AiRuntimeStatus;
}

export interface RetouchApplyResult {
  subject_ai?: SubjectOutcome;
  op_id: string;
  bbox: { x: number; y: number; w: number; h: number };
  backend_used: string;
  elapsed_ms: number;
  cache_hit: boolean;
  applied_count: number;
}

export interface RetouchSyncResult {
  subject_ai?: SubjectOutcome;
  applied_count: number;
  cache_hits: number;
  elapsed_ms: number;
}

export interface PrefetchItem {
  path: string;
  decode?: object | null;
}

export interface SchemaField {
  name: string;
  path: string;
  type: 'float' | 'bool' | 'str' | 'int' | string;
  layer: 'shoot' | 'print';
  default: number | boolean | string;
  live: boolean;
  range?: [number, number];
}
export interface ParamsSchema {
  subject_ai?: SubjectContract;
  schema_version: number;
  fields: SchemaField[];
}

export interface FileMetadata {
  lens_correction?: {
    available: boolean;
    applied: boolean;
    profile?: string;
    reason?: string;
    distortion: boolean;
    tca: boolean;
    vignetting: boolean;
    scale: number;
    focus_distance_m?: number;
    focus_distance_assumed?: boolean;
    /** WP-3I: how the profile was chosen — the EXIF match or `decode.lensSelection`. */
    selection?: 'auto' | 'manual';
    /** WP-3I: the manual request the host honoured, echoed for the panel. */
    requested?: { camera?: string; lens: string; focal_mm?: number; aperture?: number };
  };
  /**
   * WP-3I: what the host did with the camera profile (`.dcp` or a DNG's own
   * profile tables). Absent on a host that predates the capability; treat a
   * missing block as "not enabled".
   */
  profile?: CameraProfileMetadata;
  /** WP-3I: the DNG OpcodeList1/2/3 inventory and what was applied. */
  lens_opcodes?: LensOpcodesMetadata;
  /**
   * WP-3I: DNG dual-illuminant colour calibration. Absent when the host does
   * not implement `decode.colorCalibration`; `available` is false for a file
   * that cannot be interpolated (no second ColorMatrix, or an unknown
   * CalibrationIlluminant2).
   */
  color_calibration?: ColorCalibrationMetadata;
  make?: string;
  model?: string;
  lens?: string;
  iso?: number;
  shutter_s?: number;
  aperture?: number;
  focal_mm?: number;
  exposure_program?: number;
  exposure_bias_ev?: number;
  focal_35mm?: number;
  datetime_original?: string;
  orientation?: number;
  /** The camera's white balance (R2): RAW only. */
  as_shot?: { temperature_k: number; tint: number };
}

/** `metadata.profile` (HOST-PROTOCOL.md, WP-3I §4.2/§7.1). */
export type ProfileEncoding = 'linear' | 'sRGB' | 'unsupported';
export interface ProfileTableMetadata {
  hue: number;
  sat: number;
  val: number;
  encoding: ProfileEncoding;
}
export interface CameraProfileMetadata {
  requested: boolean;
  applied: boolean;
  source: 'embedded' | 'file';
  present: boolean;
  path?: string;
  name?: string;
  copyright?: string;
  calibration_signature?: string;
  unique_camera_model?: string;
  hue_sat_map?: ProfileTableMetadata & { interpolated: boolean };
  look_table?: ProfileTableMetadata;
  encoding_ignored_for_2_5d: boolean;
  weight_g: number;
  white_point_k: number;
  ignored: string[];
  reason?: string;
}

/** `metadata.lens_opcodes` (WP-3I §5.6/§7.1). */
export interface LensOpcodesMetadata {
  requested: 'ignore' | 'apply';
  present: boolean;
  applied: boolean;
  lists: { '1': number; '2': number; '3': number };
  applied_ids: number[];
  skipped_optional: number[];
  skipped_unsupported: number[];
  unsupported_names?: string[];
  deferred_full_size: boolean;
  reason?: string;
}

/** `metadata.color_calibration` (WP-3I §3/§7.1). */
export interface ColorCalibrationMetadata {
  requested: 'decoder' | 'dng-dual';
  available: boolean;
  illuminant1_k: number;
  illuminant2_k: number;
  weight_g: number;
  white_point: { temperature_k: number; tint: number };
  reason?: string;
  /**
   * Read-only measurement interface, present **only** when `color_calibration:
   * "dng-dual"` was applied to this frame. Row-major 3×3 (`[r0c0, r0c1, r0c2,
   * r1c0, …]`): the decoder matrix that produced the pixels (M_old, taken from
   * `RawMetadata::camera_to_output`).
   */
  camera_to_output?: number[];
  /**
   * Only with `camera_to_output`: row-major 3×3 of the gain this decode actually
   * applied, G = M_new · M_old⁻¹ (same convention as `camera_to_output`).
   */
  gain?: number[];
  /** Only when the matrices are present; names where M_old came from. */
  matrices_from?: 'camera_to_output';
}

export interface ProbeResult {
  pair_info?: PairInfo;
  kind: 'raw' | 'tiff' | 'jpeg' | 'png' | 'heic' | 'exr' | 'pair';
  width: number;
  height: number;
  metadata: FileMetadata;
}

export type WireValue = number | boolean | string;
export type WireParams = Record<string, WireValue>;

export interface PairInfo {
  left?: { width: number; height: number; kind?: string; metadata?: FileMetadata; available: boolean; error?: string; metered_ev?: number; metered_for?: string };
  right?: { width: number; height: number; kind?: string; metadata?: FileMetadata; available: boolean; error?: string; metered_ev?: number; metered_for?: string };
  gates?: { x: number; y: number; width: number; height: number }[];
}

export type InputColorSpaceOverride = 'auto' | 'srgb' | 'display-p3' | 'adobe-rgb' | 'linear-prophoto';
export const INPUT_COLOR_SPACE_OVERRIDES: readonly InputColorSpaceOverride[] = [
  'auto',
  'srgb',
  'display-p3',
  'adobe-rgb',
  'linear-prophoto',
];

export type InputProfileSource = 'embedded-icc' | 'assumed-linear-prophoto' | 'assumed-srgb' | 'user-override';

export interface InputProfileInfo {
  source: InputProfileSource;
  profile_name?: string;
}

export interface OpenResult {
  session: string;
  /** Photograph process version selected for this session. */
  process_version?: number;
  width: number;
  height: number;
  /** `raw` | `tiff` | `jpeg` | `png` | `heic` | `exr`. */
  kind?: string;
  metadata: FileMetadata;
  params: WireParams;
  /** Engine-detected input colour space and transfer decoding metadata. */
  detected_input?: {
    input_color_space?: string;
    input_cctf_decoding?: boolean;
    input_color_space_source?: string;
  };
  /** Non-RAW raster input colour profile provenance reported by the host decoder. */
  input_profile?: InputProfileInfo;
  /** Engine working/output colour space (read this; never hardcode — Trap 28). */
  output_color_space?: string;
  pair_info?: PairInfo;
  /** True when an initial `half_size` request was promoted to full-res (e.g. from prefetch). */
  full_resolution?: boolean;
  /** The DIR coupler amount this build applied, as a fraction of the requested
   *  value. 1.0 = as requested; <1.0 = the monotone guard trimmed it near the
   *  1.7 ceiling (HOST-PROTOCOL.md). Additive; absent on older hosts. */
  coupler_scale?: number;
  timings_ms?: { decode?: number; open?: number; prefetch_hit?: boolean; raw?: RawTimings };
}

export interface RawTimings {
  open: number; unpack: number; process: number; convert: number; total: number;
  openmp_enabled: boolean; workers: number;
}

export interface RenderTrace {
  id: string;
  engineMs: number;
  transportMs: number;
  stages: Partial<Record<'film' | 'print' | 'view' | 'pack' | 'readback' | 'local_mask' | 'local_grade', number>>;
}

/** Display pixels from the cached print, recipe adjustments and geometry. */
export interface RenderViewResult {
  subject_ai?: SubjectOutcome;
  image: ImageInfo;
  tier: Tier;
  generation: number;
  print_cached: boolean;
  /** Effective photograph process version for this frame. */
  process_version?: number;
  pair_info?: PairInfo;
  proof_stats?: ProofStats;
  proof_color_space?: string;
  /** WP-3E: what the print-side optical dodge/burn map did this render. */
  optical_dodge_burn?: OpticalDodgeBurnStats;
  trace_id?: string;
  trace_stages_ms?: RenderTrace['stages'];
  timings_ms: {
    print: number; post: number; readback: number; total: number;
    /** GPU view, before the host local grade. `total` includes the grade. */
    render?: number;
    local?: number;
    /** Host rasterisation of the optical dodge/burn EV grid (0 on a cache hit). */
    optical_dodge_burn?: number;
    local_unpack?: number; local_linear?: number; local_mask?: number;
    local_grade?: number; local_encode?: number; local_pack?: number;
  };
}

/** Tightly packed little-endian RGB float32 from the PV2 live print. */
export interface LinearPrintResult {
  subject_ai?: SubjectOutcome;
  image: {
    width: number;
    height: number;
    source_width: number;
    source_height: number;
    row_bytes: number;
    format: 'rgb32f';
    color_space: 'ProPhoto RGB';
    linear: true;
  };
  generation: number;
  print_cached: boolean;
  process_version: 2;
  /** WP-3E: what the print-side optical dodge/burn map did this print. */
  optical_dodge_burn?: OpticalDodgeBurnStats;
}

export interface LinearViewPlanResult {
  subject_ai?: SubjectOutcome;
  width: number;
  height: number;
  generation: number;
  geometry: Array<{ width: number; height: number; turns: number; flips: number; parameters: number[]; resize_filter?: 'mitchell' }>;
  transform: {
    target_cctf_mode: 0;
    target_color_space: 'sRGB' | 'Display P3';
    matrix: number[];
    gamut_compress: {
      algorithm: 'cam16ucs';
      m_to_xyz: number[];
      m_to_rgb: number[];
      k: number[];
      cmax_rows: number;
      cmax_cols: number;
      lightness_compression_active: boolean;
    };
  };
  cmax_bytes: number;
  layer_count: number;
  layer_bytes: number;
  mask_bytes: number;
}

/**
 * One small patch of the live-tier PV2 linear print (`sample_linear_print`),
 * read back before Layer 2 and before the display transform — the values the
 * grade's white-balance step multiplies first (HOST-PROTOCOL.md §3).
 */
export interface SampleLinearPrintResult {
  /** Linear ProPhoto RGB, signed and unclamped (out-of-gamut samples are valid). */
  rgb: [number, number, number];
  /** The print's own dimensions, not the source's. */
  width: number;
  height: number;
  /** The patch radius in print pixels (0 = one pixel, 8 = 17×17). */
  radius: number;
  /** Effective photograph process version echoed when the request supplied one. */
  process_version?: number;
}

/** File-resolution processing and selected-depth quantisation precede the
 * GPU proof downsample. The payload contains only display-ready RGBA8. */
export interface RenderProofResult {
  subject_ai?: SubjectOutcome;
  encoding?: 'cineon' | 'linear';
  image: ImageInfo;
  generation: number;
  file_width: number; file_height: number;
  color_space: string; bit_depth: 8 | 12 | 16 | 32;
  compression_simulated: false;
  print_cached: boolean;
  stats: ProofStats;
  timings_ms: RenderViewResult['timings_ms'];
}

/** export_frame always returns metadata, never a pixel payload. */
export interface ExportFrameResult {
  subject_ai?: SubjectOutcome;
  path: string; width: number; height: number; bytes: number; color_space: string;
  print_cached: boolean;
  timings_ms: { print: number; post: number; readback: number; encode_write: number; total: number;
    local?: number; local_unpack?: number; local_linear?: number; local_mask?: number;
    local_grade?: number; local_encode?: number; local_pack?: number;
    source?: { decode: number; open: number; raw?: RawTimings } };
}

export type Tier = 'live' | 'preview' | 'full';

export interface RenderResult {
  image: ImageInfo;
  tier: Tier;
  reprinted: boolean;
  timings_ms?: Record<string, number>;
}

export interface ExportImageParams {
  session: string;
  path: string;
  format: OutputFormat;
  quality?: number;
  color_space?: TargetColorSpace;
  long_edge?: number;
  overwrite?: boolean;
}

export interface ProgressEvent {
  event: 'progress';
  session: string;
  progress_id: string;
  fraction: number;
  stage?: string;
}

/** A response as the renderer receives it: header result + optional pixels. */
export interface HostReply<T = Record<string, unknown>> {
  result: T;
  /** Binary payload, if the response carried one. */
  payload?: Uint8Array;
}

/** The host's lifecycle as the main process reports it to the renderer. */
export type HostState =
  | { phase: 'starting' }
  | { phase: 'ready'; hello: HelloResult }
  | { phase: 'restarting'; reason: string; attempt: number }
  | { phase: 'failed'; reason: string; detail?: string };
