// tauriHostPort.ts - the HostPort adapter over the existing host client.
//
// This is the composition root's choice, not the state layer's: `host()`
// already picks the Tauri transport or the browser shim, and the adapter only
// narrows it to the port the application sees.

import { host } from '../../host/client';
import type { HostImage, HostPort, RenderViewRequest } from '../../ports/host';

type Pixels = { width: number; height: number; data: Uint8Array; format?: 'rgba8' | 'rgba16'; colorSpace: string };

function image(reply: Pixels): HostImage {
  return { width: reply.width, height: reply.height, data: reply.data, format: reply.format ?? 'rgba8', colorSpace: reply.colorSpace };
}

export function createTauriHostPort(): HostPort {
  return {
    state: () => host().state(),
    hello: () => host().hello(),
    open: (path, params, decode) => host().open(path, params, decode),
    close: (session) => host().close(session),
    async renderView(session: string, request: RenderViewRequest) {
      const reply = await host().renderView(session, request.tier, {
        adjustments: request.adjustments,
        geometry: request.geometry,
        display: request.display,
        generation: request.generation,
        long_edge: request.longEdge,
        no_film: request.noFilm,
        progress_id: request.progressId,
      });
      return { image: image(reply), tier: reply.tier, reprinted: reply.reprinted, ms: reply.ms };
    },
    cancel: (session, progressId) => host().cancel(session, progressId),
    async thumbnail(path, longEdge, embeddedOnly) {
      return image(await host().thumbnail(path, longEdge, embeddedOnly));
    },
    probe: (path) => host().probe(path),
  };
}

export type { HostImage };
