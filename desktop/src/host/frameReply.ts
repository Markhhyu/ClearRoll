// frameReply.ts — unpacks Rust host/pool replies, fetching large pixel
// payloads over the zero-copy `spkframe://` custom protocol when signalled.

import { tagFrameTransportId } from '@shared/displayImage';
import { decodeFrame } from '@shared/framing';
import { HostCallError, type Reply } from './transport';

interface TauriInternalsLike {
  convertFileSrc?: (filePath: string, protocol?: string) => string;
}

export function resolveFrameUrl(id: string): string {
  const internals = (globalThis as unknown as {
    window?: { __TAURI_INTERNALS__?: TauriInternalsLike };
    __TAURI_INTERNALS__?: TauriInternalsLike;
  });
  const conv = internals.window?.__TAURI_INTERNALS__?.convertFileSrc ?? internals.__TAURI_INTERNALS__?.convertFileSrc;
  if (typeof conv === 'function') return conv(id, 'spkframe');
  return `spkframe://localhost/${encodeURIComponent(id)}`;
}

export async function unpackHostReply(method: string, buf: ArrayBuffer): Promise<Reply> {
  const { header, payload } = decodeFrame(new Uint8Array(buf));
  const h = header as {
    ok: boolean;
    result?: Record<string, unknown>;
    error?: { code: string; message: string };
    _frame_id?: number;
  };
  if (!h.ok) throw new HostCallError(method, h.error?.code ?? 'internal', h.error?.message ?? 'unknown error');
  if (typeof h._frame_id === 'number') {
    const res = await fetch(resolveFrameUrl(String(h._frame_id)));
    if (!res.ok) {
      throw new HostCallError(method, 'ipc_frame_missing', `spkframe fetch failed (${res.status})`);
    }
    const bytes = new Uint8Array(await res.arrayBuffer());
    tagFrameTransportId(bytes, h._frame_id);
    return { result: h.result ?? {}, payload: bytes };
  }
  return { result: h.result ?? {}, payload };
}
