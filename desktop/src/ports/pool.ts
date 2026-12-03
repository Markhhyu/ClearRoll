// pool.ts - the render pool port: extra host processes borrowed for batch work.
//
// The interactive host owns the editing session; a pool worker answers
// self-contained requests only (thumbnail, probe, export). The state layer
// asks this port, so it never names the Tauri pool commands.

import type { ProbeResult } from '@shared/protocol';
import type { HostImage } from './host';

export interface PoolPort {
  /** Mirrors MAX_WORKERS in src-tauri/src/pool.rs. */
  readonly maxWorkers: number;
  available(): boolean;
  ensure(count: number): Promise<{ workers: number }>;
  shutdown(): Promise<void>;
  thumbnail(worker: number, path: string, longEdge: number, embeddedOnly: boolean): Promise<HostImage>;
  probe(worker: number, path: string): Promise<ProbeResult>;
}

const disabled: PoolPort = {
  maxWorkers: 0,
  available: () => false,
  ensure: async () => ({ workers: 0 }),
  shutdown: async () => {},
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