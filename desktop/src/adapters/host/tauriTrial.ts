import { invoke } from '@tauri-apps/api/core';
import { listen } from '@tauri-apps/api/event';
import type { HelloResult } from '@shared/protocol';
import { Host } from '../../host/client';
import { unpackHostReply } from '../../host/frameReply';
import { HostCallError, type TrialWorker } from '../../ports/host';

/** The editor and a background worker both start counting at s1. Every
 * operation, including cancel and release, must name this sheet's owner. */
export async function beginTrial(signal: AbortSignal, failed: () => void): Promise<TrialWorker> {
  if (signal.aborted) throw Error('Expired trial');
  const id = await invoke<number>('trial_begin').catch((error: unknown) => {
    // Only a refusal to reserve the background slot means it is busy.
    if (error === 'background host busy') throw new HostCallError('trial_begin', 'busy', error);
    throw error;
  });
  let hello: HelloResult | undefined;
  let unlisten: (() => void) | undefined;
  let released: Promise<void> | undefined;
  const release = () => {
    signal.removeEventListener('abort', stop);
    unlisten?.();
    unlisten = undefined;
    return released ??= invoke<void>('trial_end', { id });
  };
  function stop() { void release().catch(() => {}); }
  signal.addEventListener('abort', stop, { once: true });
  let interrupted = false;
  const expired = () => signal.aborted || !!released || interrupted;
  const check = () => { if (expired()) throw Error('Expired trial'); };
  const interrupt = () => {
    if (expired()) return;
    interrupted = true;
    failed();
  };
  try {
    check();
    unlisten = await listen<number>('trial-failed', event => {
      if (event.payload === id) interrupt();
    });
    check();
    const client = new Host({
      kind: 'tauri',
      state: async () => hello ? { phase: 'ready', hello } : { phase: 'starting' },
      async request(method, params, options) {
        check();
        const buffer = await invoke<ArrayBuffer>('trial_request', { id, method, params, timeoutMs: options?.timeoutMs });
        // Pending requests can fail before the exit event reaches this sheet.
        // Only a lost worker invalidates every row. Image errors stay local.
        const reply = await unpackHostReply(method, buffer).catch((error: unknown) => {
          if (error instanceof HostCallError && (error.code === 'host_exited' || error.code === 'not_running')) interrupt();
          throw error;
        });
        check();
        return reply;
      },
      onState: () => () => {}, onEvent: () => () => {},
      restart: async () => { throw Error('Reopen the trial'); },
      diagnostics: async () => ({}),
    });
    hello = await client.hello();
    check();
    return {
      hello, release,
      host: {
        open: (...args) => client.open(...args),
        close: session => client.close(session),
        cancel: (session, job) => client.cancel(session, job),
        retouchSync: (...args) => client.retouchSync(...args),
        async renderView(...args) {
          const reply = await client.renderView(...args);
          return { ...reply, format: reply.format ?? 'rgba8' };
        },
      },
    };
  } catch (error) {
    await release();
    throw error;
  }
}
