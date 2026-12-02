// host.ts - the port the application layer sees for the engine host.
//
// W2 draft: this is the shape, not the wiring. `host/client.ts` keeps serving
// the app until the session is sliced; the point of the port is that `app/`
// and `state/` import this file, never `../host/client`, so a mock (or a
// second host process) can stand in.

import type { Adjustments } from '@shared/adjustments';
import type { Geometry } from '@shared/geometry';
import type { DisplaySpace, HelloResult, HostState, OpenResult, ProbeResult, Tier, WireParams } from '@shared/protocol';

/** Display pixels, already encoded and top row first (HOST-PROTOCOL.md §2). */
export interface HostImage {
  readonly width: number;
  readonly height: number;
  readonly data: Uint8Array;
  readonly format: 'rgba8' | 'rgba16';
  readonly colorSpace: string;
}

export interface RenderViewRequest {
  readonly tier: Tier;
  readonly adjustments: Adjustments;
  readonly geometry: Geometry;
  readonly display: DisplaySpace;
  /** Bumped by the caller; a reply with another generation is dropped. */
  readonly generation: number;
  readonly longEdge?: number;
  readonly noFilm?: boolean;
  readonly progressId?: string;
}

export interface RenderViewReply {
  readonly image: HostImage;
  readonly tier: Tier;
  /** The print was reused from the cache; the film was not redeveloped. */
  readonly reprinted: boolean;
  readonly ms: number;
}

/**
 * The calls the application layer may make. Deliberately narrow: adding one
 * is a contract change for every host implementation (Tauri, browser mock,
 * future out-of-process plugin host), so it stays the minimum the app uses.
 */
export interface HostPort {
  state(): Promise<HostState>;
  hello(): Promise<HelloResult>;
  open(path: string, params: WireParams, decode?: Readonly<Record<string, unknown>> | null): Promise<OpenResult>;
  close(session: string): Promise<void>;
  renderView(session: string, request: RenderViewRequest): Promise<RenderViewReply>;
  /** True when the request carrying `progressId` was still running. */
  cancel(session: string, progressId: string): Promise<boolean>;
  /** An embedded or rendered thumbnail; the filmstrip's 320 px pictures. */
  thumbnail(path: string, longEdge: number, embeddedOnly?: boolean): Promise<HostImage>;
  /** Metadata-only read, for the library's capture time. */
  probe(path: string): Promise<ProbeResult>;
}

let installed: HostPort | null = null;

/** Before the composition root runs the app has no engine; every call fails loudly. */
const missing: HostPort = {
  state: async () => { throw new Error('host port is not installed'); },
  hello: async () => { throw new Error('host port is not installed'); },
  open: async () => { throw new Error('host port is not installed'); },
  close: async () => { throw new Error('host port is not installed'); },
  renderView: async () => { throw new Error('host port is not installed'); },
  cancel: async () => { throw new Error('host port is not installed'); },
  thumbnail: async () => { throw new Error('host port is not installed'); },
  probe: async () => { throw new Error('host port is not installed'); },
};

/** Called once by the composition root (main.tsx) before `boot()`. */
export function installHostPort(port: HostPort): void {
  installed = port;
}

export function hostPort(): HostPort {
  return installed ?? missing;
}
