import { beforeEach, describe, expect, it, vi } from 'vitest';
import { encodeFrame } from '@shared/framing';
import { resolveFrameUrl, unpackHostReply } from './frameReply';

const g = globalThis as unknown as {
  window?: { __TAURI_INTERNALS__?: { convertFileSrc?: (path: string, protocol?: string) => string } };
};

function toArrayBuffer(bytes: Uint8Array): ArrayBuffer {
  return bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength) as ArrayBuffer;
}

describe('unpackHostReply', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    g.window = {};
  });

  it('decodes inline framed replies directly', async () => {
    const body = new Uint8Array([10, 20, 30, 40]);
    const frame = encodeFrame({ ok: true, result: { width: 1, height: 1 } }, body);
    const reply = await unpackHostReply('render_view', toArrayBuffer(frame));
    expect(reply.result).toEqual({ width: 1, height: 1 });
    expect(reply.payload).toEqual(body);
  });

  it('fetches large payloads over spkframe protocol via convertFileSrc when _frame_id is present', async () => {
    const convertFileSrc = vi.fn((id: string, proto?: string) => `http://${proto}.localhost/${id}`);
    g.window = { __TAURI_INTERNALS__: { convertFileSrc } };
    const pixels = new Uint8Array([1, 2, 3, 4, 5, 6]);
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      new Response(pixels, { status: 200 }),
    );

    const frame = encodeFrame({ ok: true, result: { width: 2, height: 1 }, _frame_id: 42 });
    const reply = await unpackHostReply('render_view', toArrayBuffer(frame));

    expect(convertFileSrc).toHaveBeenCalledWith('42', 'spkframe');
    expect(fetchSpy).toHaveBeenCalledWith('http://spkframe.localhost/42');
    expect(reply.result).toEqual({ width: 2, height: 1 });
    expect(reply.payload).toEqual(pixels);
  });

  it('falls back to spkframe://localhost URL when convertFileSrc is absent', () => {
    expect(resolveFrameUrl('99')).toBe('spkframe://localhost/99');
  });

  it('throws HostCallError when custom protocol fetch returns 404', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(new Response(null, { status: 404 }));
    const frame = encodeFrame({ ok: true, result: {}, _frame_id: 7 });
    await expect(unpackHostReply('render_view', toArrayBuffer(frame))).rejects.toMatchObject({
      code: 'ipc_frame_missing',
    });
  });

  it('throws HostCallError on ok: false responses', async () => {
    const frame = encodeFrame({ ok: false, error: { code: 'engine_error', message: 'boom' } });
    await expect(unpackHostReply('render_view', toArrayBuffer(frame))).rejects.toMatchObject({
      code: 'engine_error',
      message: 'boom',
    });
  });
});
