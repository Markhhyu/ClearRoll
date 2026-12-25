// client.ts — the host's methods (HOST-PROTOCOL.md §3) as typed calls.
//
// Everything above this file speaks in these types; nothing above it knows
// whether the host is the C++ engine, the stdio mock or the in-page shim.

import type {
  AiRuntimeCapabilities,
  SubjectOutcome,
  AiRuntimeConfigPatch,
  AiRuntimeStatus,
  AiUnloadResult,
  FileMetadata,
  HelloResult,
  HostState,
  ImageInfo,
  LinearPrintResult,
  LinearViewPlanResult,
  OpenResult,
  ParamsSchema,
  PrefetchItem,
  ProbeResult,
  ProofStats,
  RenderProofResult,
  RenderTrace,
  RenderViewResult,
  RetouchApplyResult,
  RetouchSyncResult,
  OutputFormat,
  SampleLinearPrintResult,
  TargetColorSpace,
  Tier,
  WireParams,
} from '@shared/protocol';
import { browserTransport } from './browserShim';
import { tauriTransport } from './tauriTransport';
import { HostCallError, inTauri, type Transport } from './transport';
import { gradeRequest } from '@shared/adjustments';
import type { DisplayImage } from '@shared/displayImage';
import type { Geometry } from '@shared/geometry';
import type { LinearPreviewInput } from '@shared/linearViewport';
import type { MaskPreviewOptions, MaskPreviewReply, RenderViewOptions } from '../ports/host';
import type { ProofReply } from '../ports/exportHost';
import type { HalfFramePair } from '@shared/pair';

export { HostCallError };

/** Display-encoded top-first pixels. RGBA16 is little-endian UNORM16. */
export type RgbaImage = DisplayImage;

export interface RenderReply extends RgbaImage {
  subjectOutcome?: SubjectOutcome;
  tier: Tier;
  reprinted: boolean;
  ms: number;
  proofStats?: ProofStats;
  proofColorSpace?: string;
  trace?: RenderTrace;
}

export function displayImage(info: ImageInfo, payload: Uint8Array): RgbaImage {
  if (!info || (info.format !== 'rgba8' && info.format !== 'rgba16'))
    throw new HostCallError('render', 'bad_request', 'unsupported display pixel format');
  const bytes = info.format === 'rgba16' ? 8 : 4;
  const tight = info.width * bytes, stride = info.row_bytes || tight;
  if (!Number.isSafeInteger(info.width) || !Number.isSafeInteger(info.height) || info.width <= 0 || info.height <= 0 ||
      !Number.isSafeInteger(stride) || stride < tight || payload.byteLength !== stride * info.height)
    throw new HostCallError('render', 'internal', 'invalid display pixel dimensions or payload');
  let data = payload;
  if (stride !== tight) {
    data = new Uint8Array(tight * info.height);
    for (let y = 0; y < info.height; y++) data.set(payload.subarray(y * stride, y * stride + tight), y * tight);
  }
  return { width: info.width, height: info.height, data, format: info.format, colorSpace: info.color_space };
}

export class Host {
  readonly transport: Transport;
  private cachedReadyState: Extract<HostState, { phase: 'ready' }> | null = null;
  constructor(t: Transport) {
    this.transport = t;
  }

  get kind() {
    return this.transport.kind;
  }

  private async call<T>(method: string, params: Record<string, unknown> = {}, timeoutMs?: number) {
    const r = await this.transport.request(method, params, { timeoutMs });
    return { result: r.result as T, payload: r.payload };
  }

  /** A versioned picker/source reply must prove which decoded source it came
   * from. Missing echo is only tolerated for a PV1 request on a legacy host
   * that does not advertise PV2. */
  private async verifyProcessVersionEcho(method: string, requested: number,
                                         echoed: number | undefined, mismatch: string): Promise<void> {
    if (echoed !== undefined) {
      if (echoed !== requested) throw new HostCallError(method, 'internal', mismatch);
      return;
    }
    const state = this.cachedReadyState ?? await this.transport.state();
    if (state.phase === 'ready') this.cachedReadyState = state;
    const versions = state.phase === 'ready' ? (state.hello.process_versions ?? [1]) : null;
    if (requested === 1 && versions !== null && !versions.includes(2)) return;
    throw new HostCallError(method, 'internal', `${method}: process version echo missing`);
  }

  state(): Promise<HostState> {
    return this.transport.state().then((s) => {
      this.cachedReadyState = s.phase === 'ready' ? s : null;
      return s;
    });
  }
  onState(cb: (s: HostState) => void) {
    return this.transport.onState((s) => {
      this.cachedReadyState = s.phase === 'ready' ? s : null;
      cb(s);
    });
  }
  onEvent(cb: (e: Record<string, unknown>) => void) {
    return this.transport.onEvent(cb);
  }
  restart() {
    this.cachedReadyState = null;
    return this.transport.restart();
  }
  diagnostics() {
    return this.transport.diagnostics();
  }
  async memoryReport(timeoutMs = 30_000): Promise<Record<string, unknown>> {
    return (await this.call<Record<string, unknown>>('memory_report', {}, timeoutMs)).result;
  }

  async hello(): Promise<HelloResult> {
    return (await this.call<HelloResult>('hello')).result;
  }
  async paramsSchema(): Promise<ParamsSchema> {
    return (await this.call<ParamsSchema>('params_schema')).result;
  }
  async probe(path: string): Promise<ProbeResult> {
    return (await this.call<ProbeResult>('probe', { path })).result;
  }
  async prefetch(items: PrefetchItem[]): Promise<void> {
    await this.call('prefetch', { items }, 5_000);
  }
  async thumbnail(path: string, longEdge: number, embeddedOnly = false): Promise<RgbaImage> {
    const r = await this.call<{ image: ImageInfo; orientation?: number }>('thumbnail',
      { path, long_edge: longEdge, ...(embeddedOnly ? { embedded_only: true } : {}) }, 60_000);
    return displayImage(r.result.image, r.payload);
  }
  async open(path: string, params: WireParams, decode?: object | null, processVersion?: number): Promise<OpenResult> {
    return (await this.call<OpenResult>('open', { path, params, decode: decode ?? undefined, process_version: processVersion }, 300_000)).result;
  }
  async openPair(path: string, params: WireParams, pair: HalfFramePair, processVersion?: number): Promise<OpenResult> {
    return (await this.call<OpenResult>('open_pair', { path, params, pair: structuredClone(pair), process_version: processVersion }, 600_000)).result;
  }
  async updatePair(session: string, pair: HalfFramePair, params: WireParams, processVersion?: number): Promise<OpenResult> {
    return (await this.call<OpenResult>('update_pair', { session, params, pair: structuredClone(pair), process_version: processVersion }, 600_000)).result;
  }
  /** Decode the session's file again with other decode settings; params are kept (R2). */
  async redecode(session: string, decode: object, processVersion?: number): Promise<OpenResult> {
    return (await this.call<OpenResult>('redecode', { session, decode, process_version: processVersion }, 300_000)).result;
  }
  async renderSource(session: string, opts: { long_edge: number; display: 'srgb' | 'display-p3'; generation: number; process_version: number }): Promise<RgbaImage> {
    const r = await this.call<{ image: ImageInfo; generation: number; process_version?: number }>('render_source', { session, ...opts }, 180_000);
    const i = r.result.image;
    if (r.result.generation !== opts.generation || !i || i.width <= 0 || i.height <= 0 ||
        i.row_bytes !== i.width * 4 || r.payload.byteLength !== i.width * i.height * 4)
      throw new HostCallError('render_source', 'internal', 'invalid or outdated decoded source response');
    await this.verifyProcessVersionEcho('render_source', opts.process_version, r.result.process_version,
      'decoded source process version mismatch');
    return displayImage(i, r.payload);
  }
  async maskPreview(session: string, options: MaskPreviewOptions): Promise<MaskPreviewReply> {
    const { layer, ...view } = options;
    const r = await this.call<{ width: number; height: number; subject_ai?: SubjectOutcome }>(
      'mask_preview', { session, ...view, adjustments: { localAdjustments: [layer] } }, 180_000,
    );
    if (r.result.width !== view.width || r.result.height !== view.height || r.payload.byteLength !== view.width * view.height)
      throw new HostCallError('mask_preview', 'internal', 'invalid mask coverage payload');
    return { pixels: r.payload, subjectOutcome: r.result.subject_ai };
  }
  async pickNeutral(session: string, x: number, y: number, processVersion: number, side?: 'left' | 'right'): Promise<{ temperature_k: number; tint: number }> {
    const r = await this.call<{ temperature_k: number; tint: number; process_version?: number }>(
      'pick_neutral', { session, x, y, process_version: processVersion, ...(side ? { side } : {}) }, 30_000);
    await this.verifyProcessVersionEcho('pick_neutral', processVersion, r.result.process_version,
      'neutral pick process version mismatch');
    return { temperature_k: r.result.temperature_k, tint: r.result.tint };
  }
  /**
   * The mean of one small patch of the PV2 linear print, before Layer 2
   * (`sample_linear_print`). `x`/`y` are normalized whole-source coordinates;
   * `radius` is a print-pixel radius (0…8, the host defaults to 2 = 5×5).
   * The host answers `unsupported` for a process version 1 session.
   */
  async sampleLinearPrint(session: string, x: number, y: number, processVersion: number, radius?: number): Promise<SampleLinearPrintResult> {
    const r = await this.call<SampleLinearPrintResult & { process_version?: number }>('sample_linear_print',
      { session, x, y, process_version: processVersion, ...(radius === undefined ? {} : { radius }) }, 30_000);
    const sample = r.result;
    if (!sample || !Array.isArray(sample.rgb) || sample.rgb.length !== 3 || !sample.rgb.every(Number.isFinite)
      || !Number.isSafeInteger(sample.width) || sample.width <= 0
      || !Number.isSafeInteger(sample.height) || sample.height <= 0
      || !Number.isInteger(sample.radius) || sample.radius < 0 || sample.radius > 8)
      throw new HostCallError('sample_linear_print', 'internal', 'invalid linear print sample');
    await this.verifyProcessVersionEcho('sample_linear_print', processVersion, sample.process_version,
      'linear print process version mismatch');
    return { rgb: sample.rgb, width: sample.width, height: sample.height, radius: sample.radius };
  }
  async close(session: string): Promise<void> {
    await this.call('close', { session });
  }
  async setParams(session: string, delta: WireParams): Promise<WireParams> {
    return (await this.call<{ params: WireParams }>('set_params', { session, delta })).result.params;
  }
  async solve(session: string, target = 'both'): Promise<Record<string, unknown>> {
    return (await this.call<Record<string, unknown>>('solve', { session, target }, 120_000)).result;
  }
  async render(session: string, tier: Tier, opts: { reprint?: boolean; progressId?: string } = {}): Promise<RenderReply> {
    const t0 = performance.now();
    const r = await this.call<{ image: ImageInfo; tier: Tier; reprinted: boolean }>(
      'render',
      { session, tier, reprint: opts.reprint ?? false, format: 'rgba8', display: 'srgb', progress_id: opts.progressId },
      tier === 'full' ? 900_000 : 180_000,
    );
    return { ...displayImage(r.result.image, r.payload), tier: r.result.tier ?? tier, reprinted: !!r.result.reprinted, ms: performance.now() - t0 };
  }
  async sceneLatitude(session: string, request: Record<string, unknown>, snapshot?: { params?: WireParams; source_geometry?: Geometry }): Promise<Record<string, unknown>> {
    return (await this.call<Record<string, unknown>>('scene_latitude', { session, request, ...snapshot })).result;
  }

  async prepareLinearPreview(session: string, opts: RenderViewOptions, isCurrent: () => boolean): Promise<LinearPreviewInput> {
    const params = { ...structuredClone(opts), session, tier: 'live', ...gradeRequest(opts.adjustments) };
    const print = await this.call<LinearPrintResult>('render_linear_print', params, 180_000);
    const { image } = print.result;
    if (!isCurrent() || print.result.generation !== opts.generation) throw new Error('Superseded linear print');
    if (print.result.process_version !== 2 || image.format !== 'rgb32f' || !image.linear ||
        image.color_space !== 'ProPhoto RGB' || image.width <= 0 || image.height <= 0 ||
        !Number.isSafeInteger(image.width) || !Number.isSafeInteger(image.height) ||
        image.row_bytes !== image.width * 12 || print.payload.byteLength !== image.row_bytes * image.height) {
      throw new HostCallError('render_linear_print', 'internal', 'invalid linear print payload');
    }
    const plan = await this.call<LinearViewPlanResult>('prepare_linear_view', {
      ...params, print_width: image.width, print_height: image.height,
    }, 180_000);
    const header = plan.result;
    if (!isCurrent() || header.generation !== opts.generation) throw new Error('Superseded linear viewport');
    const { transform, geometry, cmax_bytes, layer_count, layer_bytes, mask_bytes } = header;
    const { gamut_compress: gamut } = transform;
    const final = geometry.at(-1) ?? image;
    const display = transform.target_color_space === 'Display P3' ? 'display-p3' : 'srgb';
    if (transform.target_cctf_mode !== 0 || display !== opts.display || gamut.algorithm !== 'cam16ucs' ||
        header.width !== final.width || header.height !== final.height ||
        cmax_bytes <= 0 || cmax_bytes !== gamut.cmax_rows * gamut.cmax_cols * 4 ||
        // 128 floats per mask: see `layerStride` in layer2_linear.slang.
        layer_count < 0 || layer_count > 16 || layer_bytes !== layer_count * 128 * 4 ||
        mask_bytes < (layer_count ? 4 : 0) || mask_bytes % 4 ||
        plan.payload.byteLength !== cmax_bytes + layer_bytes + mask_bytes) {
      throw new HostCallError('prepare_linear_view', 'internal', 'invalid linear viewport plan');
    }
    const maskOffset = cmax_bytes + layer_bytes;
    return {
      printSubject: print.result.subject_ai, localSubject: header.subject_ai,
      width: image.width, height: image.height, pixels: print.payload, geometry,
      local: layer_count ? {
        count: layer_count,
        layers: plan.payload.subarray(cmax_bytes, maskOffset),
        masks: plan.payload.subarray(maskOffset),
      } : undefined,
      target: {
        display, matrix: transform.matrix, toXyz: gamut.m_to_xyz, toRgb: gamut.m_to_rgb,
        constants: gamut.k, rows: gamut.cmax_rows, columns: gamut.cmax_cols,
        lightness: gamut.lightness_compression_active, cmax: plan.payload.subarray(0, cmax_bytes),
      },
    };
  }

  async renderView(session: string, tier: Tier, opts: RenderViewOptions): Promise<RenderReply> {
    const t0 = performance.now();
    const snapshot = structuredClone(opts);
    const state = this.cachedReadyState ?? await this.transport.state();
    if (state.phase === 'ready') this.cachedReadyState = state;
    if (snapshot.no_film && !(state.phase === 'ready' && state.hello.view_options?.includes('no_film')))
      throw new HostCallError('render_view', 'unsupported', 'This engine does not support no_film viewing.');
    if (snapshot.export_intent && !(state.phase === 'ready' && state.hello.view_options?.includes('export_intent')))
      throw new HostCallError('render_view', 'unsupported', 'This engine does not support live soft-proofing.');
    const supports16 = state.phase === 'ready' && !!state.hello.view_formats?.includes('rgba16');
    const format: 'rgba8' | 'rgba16' = snapshot.export_intent || snapshot.format === 'rgba8'
      ? 'rgba8'
      : supports16 ? 'rgba16' : 'rgba8';
    const r = await this.call<RenderViewResult>(
      'render_view', { session, tier, ...snapshot, ...gradeRequest(snapshot.adjustments, snapshot.process_version), format },
      tier === 'full' ? 900_000 : 180_000,
    );
    if (r.result.generation !== snapshot.generation) throw new HostCallError('render_view', 'internal', 'view generation mismatch');
    const image = r.result.image;
    const ms = performance.now() - t0;
    const engineMs = r.result.timings_ms?.total;
    const trace: RenderTrace | undefined = snapshot.trace_id && snapshot.trace_id === r.result.trace_id
      && typeof engineMs === 'number' && Number.isFinite(engineMs) && engineMs >= 0
      ? { id: snapshot.trace_id, engineMs, transportMs: Math.max(0, ms - engineMs), stages: {
        ...r.result.trace_stages_ms,
        local_mask: r.result.timings_ms.local_mask, local_grade: r.result.timings_ms.local_grade,
      } }
      : undefined;
    return {
      ...displayImage(image, r.payload),
      subjectOutcome: r.result.subject_ai,
      processedGeometry: snapshot.geometry,
      pairInfo: r.result.pair_info,
      nativeSize: image.source_width && image.source_height ? { width: image.source_width, height: image.source_height } : undefined,
      tier: r.result.tier,
      reprinted: r.result.print_cached,
      ms,
      ...(trace ? { trace } : {}),
      ...(r.result.proof_stats ? { proofStats: r.result.proof_stats } : {}),
      ...(r.result.proof_color_space ? { proofColorSpace: r.result.proof_color_space } : {}),
    };
  }
  async renderProof(params: Record<string, unknown> & { generation: number }): Promise<ProofReply> {
    const snapshot = structuredClone(params);
    const r = await this.call<RenderProofResult>('render_proof', snapshot, 1_800_000);
    const i = r.result.image;
    if (r.result.generation !== snapshot.generation || !i || i.width <= 0 || i.height <= 0 ||
        i.row_bytes !== i.width * 4 || r.payload.byteLength !== i.width * i.height * 4)
      throw new HostCallError('render_proof', 'internal', 'invalid or outdated proof response');
    return { ...displayImage(i, r.payload), proof: r.result };
  }
  /** True when the request carrying `progressId` was running (else it is refused when it reaches the worker). */
  async cancel(session: string, progressId: string): Promise<boolean> {
    return !!(await this.call<{ was_running?: boolean }>('cancel', { session, progress_id: progressId })).result?.was_running;
  }
  async exportImage(params: {
    session: string;
    path: string;
    format: OutputFormat;
    quality?: number;
    color_space?: TargetColorSpace;
    long_edge?: number;
    overwrite?: boolean;
  }): Promise<{ path: string; width: number; height: number; bytes: number }> {
    return (await this.call<{ path: string; width: number; height: number; bytes: number }>('export_image', params, 1_800_000)).result;
  }
  async exportCube(printStock: string, path: string, size?: number): Promise<{ path: string; manifest_path?: string; ocio_path?: string; size?: number }> {
    return (await this.call<{ path: string; manifest_path?: string; ocio_path?: string; size?: number }>('export_cube', { print_stock: printStock, path, size }, 600_000)).result;
  }
  async exportDi(session: string, printStock: string, path: string): Promise<{ path: string }> {
    return (await this.call<{ path: string }>('export_di', { session, print_stock: printStock, path }, 1_800_000)).result;
  }
  async retouchApply(
    session: string,
    op: Record<string, unknown>,
    ops?: Record<string, unknown>[],
    progressId?: string,
  ): Promise<RetouchApplyResult> {
    return (await this.call<RetouchApplyResult>(
      'retouch_apply',
      { session, op, ...(ops ? { ops } : {}), ...(progressId ? { progress_id: progressId } : {}) },
      600_000,
    )).result;
  }
  async retouchSync(session: string, ops: Record<string, unknown>[], progressId?: string): Promise<RetouchSyncResult> {
    return (await this.call<RetouchSyncResult>('retouch_sync', {
      session,
      ops,
      ...(progressId ? { progress_id: progressId } : {}),
    }, 600_000)).result;
  }
  async configureAiRuntime(patch: AiRuntimeConfigPatch): Promise<{ ai: AiRuntimeStatus; ai_runtime: AiRuntimeCapabilities }> {
    return (await this.call<{ ai: AiRuntimeStatus; ai_runtime: AiRuntimeCapabilities }>('configure_ai_runtime', patch as Record<string, unknown>)).result;
  }
  async aiRuntimeStatus(): Promise<AiRuntimeStatus> {
    return (await this.call<AiRuntimeStatus>('ai_runtime_status')).result;
  }
  async aiUnload(task?: string): Promise<AiUnloadResult> {
    return (await this.call<AiUnloadResult>('ai_unload', task ? { task } : {})).result;
  }
}

export type { FileMetadata };

let instance: Host | null = null;
/** The one host connection for this webview. */
export function host(): Host {
  if (!instance) instance = new Host(inTauri() ? tauriTransport() : browserTransport());
  return instance;
}
