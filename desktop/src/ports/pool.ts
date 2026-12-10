// pool.ts - the render pool port: extra host processes borrowed for batch work.
//
// The interactive host owns the editing session; a pool worker answers
// self-contained requests only (thumbnail, probe, export). The state layer
// asks this port, so it never names the Tauri pool commands.

import type { ProbeResult } from '@shared/protocol';
import type { HostImage } from './host';
import type { ExportEndpoint } from './exportHost';

export interface PoolWorker {
  index: number;
  busy: boolean;
  state: Record<string, unknown>;
  diagnostics: Record<string, unknown>;
}

export interface PoolSummary {
  workers: number;
  max: number;
  states: PoolWorker[];
}

export interface PoolPort {
  /** Mirrors MAX_WORKERS in src-tauri/src/pool.rs. */
  readonly maxWorkers: number;
  available(): boolean;
  ensure(count: number): Promise<{ workers: number }>;
  shutdown(): Promise<void>;
  state(): Promise<PoolSummary | null>;
  exportWorker(worker: number): ExportEndpoint;
  thumbnail(worker: number, path: string, longEdge: number, embeddedOnly: boolean): Promise<HostImage>;
  probe(worker: number, path: string): Promise<ProbeResult>;
}

const disabled: PoolPort = {
  maxWorkers: 0,
  available: () => false,
  ensure: async () => ({ workers: 0 }),
  shutdown: async () => {},
  state: async () => null,
  exportWorker: () => { throw new Error('pool is not installed'); },
  thumbnail: async () => { throw new Error('pool is not installed'); },
  probe: async () => { throw new Error('pool is not installed'); },
};

let installed: PoolPort | null = null;

export function installPoolPort(port: PoolPort): void {
  installed = port;
}

export function poolPort(): PoolPort {
  return installed ?? disabled;
}
