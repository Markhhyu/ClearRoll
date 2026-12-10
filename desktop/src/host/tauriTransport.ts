// tauriTransport.ts — the Tauri core's `host_request` and its events.

import { invoke } from '@tauri-apps/api/core';
import { listen } from '@tauri-apps/api/event';
import { encodeFrame } from '@shared/framing';
import type { HostState } from '@shared/protocol';
import { unpackHostReply } from './frameReply';
import { type RequestOptions, type Transport } from './transport';

let renderRequests = 0;

export function renderRequestCount(): number {
  return renderRequests;
}

export function tauriTransport(): Transport {
  // listen() registers through async IPC. Do not read a startup snapshot
  // until registration finishes, or a ready event can fall into the gap.
  let stateSubscription: Promise<unknown> = Promise.resolve();
  return {
    kind: 'tauri',
    async request(method, params, opts: RequestOptions = {}) {
      if (method === 'render' || method.startsWith('render_') || method === 'prepare_linear_view') renderRequests++;
      if (opts.payload) {
        const body = encodeFrame({ method, params, timeout_ms: opts.timeoutMs }, opts.payload);
        const buf = await invoke<ArrayBuffer>('host_request_upload', body);
        return unpackHostReply(method, buf);
      }
      const buf = await invoke<ArrayBuffer>('host_request', { method, params, timeoutMs: opts.timeoutMs });
      return unpackHostReply(method, buf);
    },
    async state() {
      await stateSubscription;
      return invoke<HostState>('host_state');
    },
    onState(cb) {
      const un = listen<HostState>('host-state', (e) => cb(e.payload));
      stateSubscription = un;
      return () => void un.then((f) => f()).catch(() => {});
    },
    onEvent(cb) {
      const un = listen<Record<string, unknown>>('host-event', (e) => cb(e.payload));
      return () => void un.then((f) => f());
    },
    restart: () => invoke('host_restart'),
    diagnostics: () => invoke('host_diagnostics'),
  };
}
