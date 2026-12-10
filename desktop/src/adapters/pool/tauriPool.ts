// tauriPool.ts - the PoolPort adapter over the Tauri render pool.

import type { ImageInfo, ProbeResult } from '@shared/protocol';
import { displayImage } from '../../host/client';
import { POOL_MAX_WORKERS, poolAvailable, poolEnsure, poolShutdown, poolState, poolTransport } from '../../host/pool';
import type { HostImage } from '../../ports/host';
import type { PoolPort } from '../../ports/pool';

function image(info: ImageInfo, payload: Uint8Array): HostImage {
  const pixels = displayImage(info, payload);
  return { width: pixels.width, height: pixels.height, data: pixels.data, format: pixels.format ?? 'rgba8', colorSpace: pixels.colorSpace };
}

export function createTauriPoolPort(): PoolPort {
  return {
    maxWorkers: POOL_MAX_WORKERS,
    available: () => poolAvailable(),
    ensure: async (count) => ({ workers: (await poolEnsure(count)).workers }),
    shutdown: () => poolShutdown(),
    state: () => poolState(),
    exportWorker: (worker) => poolTransport(worker),
    async thumbnail(worker, path, longEdge, embeddedOnly) {
      const reply = await poolTransport(worker).request('thumbnail',
        { path, long_edge: longEdge, ...(embeddedOnly ? { embedded_only: true } : {}) }, { timeoutMs: 60_000 });
      return image((reply.result as { image: ImageInfo }).image, reply.payload);
    },
    async probe(worker, path) {
      const reply = await poolTransport(worker).request('probe', { path }, { timeoutMs: 30_000 });
      return reply.result as unknown as ProbeResult;
    },
  };
}
