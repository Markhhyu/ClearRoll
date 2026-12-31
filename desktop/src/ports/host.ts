// host.ts - the port the application layer sees for the engine host.
//
// The shape mirrors the client's methods, minus the transport: a caller can
// open a frame, render a view, solve, export or ask for a thumbnail, and it
// never knows whether the answer came from the C++ host, the browser mock or
// (later) another process.

import type { Adjustments } from '@shared/adjustments';
import type { DisplayImage } from '@shared/displayImage';
import type { Geometry } from '@shared/geometry';
import type { LinearPreviewInput } from '@shared/linearViewport';
import type { HalfFramePair } from '@shared/pair';
import type { LocalAdjustment } from '@shared/localAdjust';
import type { AiRuntimeCapabilities, AiRuntimeConfigPatch, AiRuntimeStatus, AiUnloadResult, DisplaySpace, HelloResult, HostState, OpenResult, PrefetchItem, ProbeResult, ProofStats, RenderTrace, RetouchApplyResult, RetouchSyncResult, SampleLinearPrintResult, TargetColorSpace, Tier, WireParams, ViewportROI } from '@shared/protocol';

/** The one error a port call throws: the host's code, for callers to branch on. */
export class HostCallError extends Error {
  readonly code: string;
  readonly method: string;
  constructor(method: string, code: string, message: string) {
    super(message);
    this.name = 'HostCallError';
    this.code = code;
    this.method = method;
  }
}

/** Display pixels, already encoded and top row first (HOST-PROTOCOL.md §2). */
export type HostImage = DisplayImage & { format: 'rgba8' | 'rgba16' };

export interface RenderOptions {
  readonly reprint?: boolean;
  readonly progressId?: string;
}

export interface RenderViewOptions {
  readonly viewport_roi?: ViewportROI;
  /** Override the editor's material roots for this frame only. [] selects built-ins. */
  readonly profile_roots?: readonly string[];
  readonly adjustments: Adjustments;
  readonly geometry: Geometry;
  readonly display: DisplaySpace;
  /** Bumped by the caller; a reply with another generation is dropped. */
  readonly generation: number;
  readonly trace_id?: string;
  /** The desktop has a key for persisting this response. */
  readonly cache_display_frame?: boolean;
  readonly process_version?: number;
  readonly long_edge?: number;
  readonly source_geometry?: Geometry;
  readonly params?: WireParams;
  readonly progress_id?: string;
  readonly no_film?: boolean;
  readonly format?: 'rgba8' | 'rgba16';
  /** Display-target gamut compression, without proof statistics or format changes. */
  readonly output_gamut?: boolean;
  /** Live Develop-canvas soft-proofing: route through the CAM16-UCS export intent. */
  readonly export_intent?: boolean;
  readonly color_space?: TargetColorSpace;
}

export type TrialPort = Pick<HostPort, 'open' | 'renderView' | 'close' | 'retouchSync' | 'cancel'>;
export interface TrialWorker {
  host: TrialPort;
  hello: HelloResult;
  release(): Promise<void>;
}

export interface RenderReply extends HostImage {
  readonly tier: Tier;
  /** The print was reused from the cache; the film was not redeveloped. */
  readonly reprinted: boolean;
  readonly ms: number;
  readonly proofStats?: ProofStats;
  readonly proofColorSpace?: string;
  readonly trace?: RenderTrace;
}

export interface MaskPreviewOptions {
  readonly width: number;
  readonly height: number;
  readonly layer: Pick<LocalAdjustment, 'kind' | 'x0' | 'y0' | 'x1' | 'y1' | 'cx' | 'cy' | 'radius'
    | 'radiusY' | 'angle' | 'feather' | 'invert' | 'strokes' | 'enabled' | 'components'>;
  readonly geometry: Geometry;
  readonly source_geometry: Geometry;
  readonly process_version: number;
  readonly no_film: boolean;
}

/**
 * The calls the application layer may make. Adding one is a contract change
 * for every host implementation (Tauri, browser mock, future plugin host), so
 * it stays the set the app actually uses.
 */
export interface HostPort {
  beginTrial?(signal: AbortSignal, failed: () => void): Promise<TrialWorker>;
  state(): Promise<HostState>;
  hello(): Promise<HelloResult>;
  restart(): Promise<void>;
  diagnostics(): Promise<unknown>;
  memoryReport(timeoutMs?: number): Promise<Record<string, unknown>>;
  trimIdleMemory(): Promise<number>;
  onState(cb: (state: HostState) => void): () => void;
  onEvent?(cb: (event: Record<string, unknown>) => void): () => void;
  /** The current frame's pack profile roots; the host clears them per request. */
  setProfileRoots?(roots: string[]): Promise<void>;
  configureAiRuntime?(patch: AiRuntimeConfigPatch): Promise<{ ai: AiRuntimeStatus; ai_runtime: AiRuntimeCapabilities }>;
  aiRuntimeStatus?(): Promise<AiRuntimeStatus>;
  aiUnload?(task?: string): Promise<AiUnloadResult>;
  /** An isolated preview supplies its own roots, even for built-in materials,
   * and must not populate the editor's reverse-navigation cache. */
  open(path: string, params: WireParams, decode?: object | null, processVersion?: number, progressId?: string,
       trial?: { profileRoots: readonly string[] }): Promise<OpenResult>;
  openPair(path: string, params: WireParams, pair: HalfFramePair, processVersion?: number): Promise<OpenResult>;
  close(session: string): Promise<void>;
  render(session: string, tier: Tier, opts?: RenderOptions): Promise<RenderReply>;
  renderView(session: string, tier: Tier, opts: RenderViewOptions): Promise<RenderReply>;
  prepareLinearPreview?(session: string, opts: RenderViewOptions, isCurrent: () => boolean): Promise<LinearPreviewInput>;
  maskPreview?(session: string, options: MaskPreviewOptions): Promise<Uint8Array>;
  renderSource(session: string, opts: { long_edge: number; display: DisplaySpace; generation: number }): Promise<HostImage>;
  updatePair(session: string, pair: HalfFramePair, params: WireParams, processVersion?: number): Promise<OpenResult>;
  setParams(session: string, delta: WireParams): Promise<WireParams>;
  redecode(session: string, decode: object, processVersion?: number, progressId?: string): Promise<OpenResult>;
  sceneLatitude(session: string, request: Record<string, unknown>, snapshot?: { params?: WireParams; source_geometry?: Geometry }): Promise<Record<string, unknown>>;
  solve(session: string, target?: string): Promise<Record<string, unknown>>;
  pickNeutral(session: string, x: number, y: number, side?: 'left' | 'right'): Promise<{ temperature_k: number; tint: number }>;
  /** The PV2 linear print's pre-grade colour at one normalized source point. */
  sampleLinearPrint(session: string, x: number, y: number, radius?: number): Promise<SampleLinearPrintResult>;
  thumbnail(path: string, longEdge: number, embeddedOnly?: boolean, progressId?: string): Promise<HostImage>;
  probe(path: string): Promise<ProbeResult>;
  prefetch?(items: PrefetchItem[]): Promise<void>;
  retouchApply?(session: string, op: Record<string, unknown>, ops?: Record<string, unknown>[], progressId?: string): Promise<RetouchApplyResult>;
  retouchSync?(session: string, ops: Record<string, unknown>[], progressId?: string): Promise<RetouchSyncResult>;
  cancel(session: string, progressId: string): Promise<boolean>;
}

let installed: HostPort | null = null;

/** Before the composition root runs the app has no engine; every call fails loudly. */
function missing(): never {
  throw new Error('host port is not installed');
}

const uninstalled: HostPort = {
  state: async () => missing(),
  hello: async () => missing(),
  restart: async () => missing(),
  diagnostics: async () => missing(),
  memoryReport: async () => missing(),
  trimIdleMemory: async () => missing(),
  onState: () => missing(),
  open: async () => missing(),
  openPair: async () => missing(),
  close: async () => missing(),
  render: async () => missing(),
  renderView: async () => missing(),
  renderSource: async () => missing(),
  updatePair: async () => missing(),
  setParams: async () => missing(),
  redecode: async () => missing(),
  sceneLatitude: async () => missing(),
  solve: async () => missing(),
  pickNeutral: async () => missing(),
  sampleLinearPrint: async () => missing(),
  thumbnail: async () => missing(),
  probe: async () => missing(),
  cancel: async () => missing(),
};

/** Called once by the composition root (main.tsx) before `boot()`. */
export function installHostPort(port: HostPort): void {
  installed = port;
}

export function hostPort(): HostPort {
  return installed ?? uninstalled;
}
