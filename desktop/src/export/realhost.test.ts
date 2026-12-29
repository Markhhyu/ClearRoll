// Against the real engine host, when one is staged: the export path end to
// end — open a deterministic linear TIFF and a preview-free Bayer DNG, render
// the print as rgba16 in ProPhoto, crop + quarter turn + grade through
// `filePixels`, hand it to `write_image`, and check the file the host wrote.
//
//   SPEKTRALAB_HOST_DIR=../build/host-linux-x64 npx vitest run realhost
// Requires Python 3 to generate the DNG with the engine smoke fixture writer.
// Add SPEKTRALAB_TEST_RAW=/path/x.CR2 to exercise a camera file as well.
//
// Without an explicitly configured host or RAW, skip. Broken explicit
// staging must fail rather than masquerade as verification.

import { execFileSync, spawn } from 'node:child_process';
import { createHash } from 'node:crypto';
import { existsSync } from 'node:fs';
import { mkdtempSync, readFileSync, rmSync, statSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import { FrameDecoder, encodeFrame } from '@shared/framing';
import { ADJUSTMENTS_DEFAULT, PROPHOTO_MID_GREY } from '@shared/adjustments';
import { GEOMETRY_DEFAULT, outputSize } from '@shared/geometry';
import type { ExportFrameResult } from '@shared/protocol';
import { filePixels } from './exporter';

const dir = process.env.CLEARROLL_HOST_DIR ?? process.env.SPEKTRALAB_HOST_DIR;
const raw = process.env.CLEARROLL_TEST_RAW ?? process.env.SPEKTRALAB_TEST_RAW;
const hostNames = process.platform === 'win32'
  ? ['clearroll-host.exe', 'spektralab-host.exe']
  : ['clearroll-host', 'spektralab-host'];
const resolveHostExe = (d: string) => hostNames.map((n) => join(d, n)).find((p) => existsSync(p)) ?? join(d, hostNames[0]!);
const enabled = dir !== undefined || raw !== undefined;
const rawGenerator = fileURLToPath(new URL('../../scripts/make-realhost-raw.py', import.meta.url));

// Same uncompressed, untagged RGB16 ramp as engine/tests/host_smoke.py.
// An untagged RGB16 TIFF enters the host as linear ProPhoto; no RAW or
// test-time TIFF dependency is needed to exercise the real render path.
function writeLinearTiff(path: string) {
  const width = 128, height = 96;
  const ifdOffset = 8;
  const bitsOffset = ifdOffset + 2 + 9 * 12 + 4;
  const pixelsOffset = bitsOffset + 6;
  const pixelsBytes = width * height * 6;
  const entries: [tag: number, type: number, count: number, value: number][] = [
    [256, 4, 1, width], [257, 4, 1, height], [258, 3, 3, bitsOffset],
    [259, 3, 1, 1], [262, 3, 1, 2], [273, 4, 1, pixelsOffset],
    [277, 3, 1, 3], [278, 4, 1, height], [279, 4, 1, pixelsBytes],
  ];
  const bytes = Buffer.alloc(pixelsOffset + pixelsBytes);
  bytes.write('II');
  bytes.writeUInt16LE(42, 2);
  bytes.writeUInt32LE(ifdOffset, 4);
  bytes.writeUInt16LE(entries.length, ifdOffset);
  entries.forEach(([tag, type, count, value], i) => {
    const offset = ifdOffset + 2 + i * 12;
    bytes.writeUInt16LE(tag, offset);
    bytes.writeUInt16LE(type, offset + 2);
    bytes.writeUInt32LE(count, offset + 4);
    bytes.writeUInt32LE(value, offset + 8);
  });
  for (let i = 0; i < 3; i++) bytes.writeUInt16LE(16, bitsOffset + 2 * i);
  for (let y = 0; y < height; y++) {
    for (let x = 0; x < width; x++) {
      const offset = pixelsOffset + 6 * (y * width + x);
      bytes.writeUInt16LE(Math.floor(65535 * x / (width - 1) / 4), offset);
      bytes.writeUInt16LE(Math.floor(65535 * y / (height - 1) / 4), offset + 2);
      bytes.writeUInt16LE(8000, offset + 4);
    }
  }
  writeFileSync(path, bytes);
}

function hostConn(d: string) {
  const p = spawn(resolveHostExe(d), ['--resources', join(d, 'engine')], { stdio: ['pipe', 'pipe', 'inherit'] });
  const dec = new FrameDecoder();
  type Reply = { header: Record<string, unknown>; payload: Uint8Array };
  const waiting = new Map<number, { resolve: (r: Reply) => void; reject: (error: Error) => void }>();
  let failure: Error | undefined;
  const fail = (error: Error) => {
    failure ??= error;
    for (const request of waiting.values()) request.reject(failure);
    waiting.clear();
  };
  p.on('error', fail);
  p.stdin!.on('error', fail);
  const closed = new Promise<void>((done) => {
    p.once('close', (code, signal) => {
      fail(new Error(`Host closed before replying (${signal ?? code}).`));
      done();
    });
  });
  p.stdout!.on('data', (c: Buffer) => {
    for (const f of dec.push(new Uint8Array(c))) {
      const h = f.header as Record<string, unknown>;
      if (typeof h.id === 'number') {
        waiting.get(h.id)?.resolve({ header: h, payload: f.payload });
        waiting.delete(h.id);
      }
    }
  });
  let id = 1;
  return {
    call(method: string, params: Record<string, unknown>, payload?: Uint8Array) {
      if (failure) return Promise.reject(failure);
      const i = id++;
      return new Promise<Reply>((resolve, reject) => {
        waiting.set(i, { resolve, reject });
        p.stdin!.write(encodeFrame({ id: i, method, params }, payload));
      });
    },
    async close() {
      p.stdin!.end();
      // Close before removing the source/output directory, particularly on
      // Windows where an open handle can prevent file removal.
      const deadline = setTimeout(() => p.kill(), 2000);
      try {
        await closed;
      } finally {
        clearTimeout(deadline);
      }
    },
  };
}

describe.skipIf(!enabled)('the real host', () => {
  const cases = ['linear TIFF', 'synthetic RAW'];
  if (raw !== undefined) cases.push('camera RAW');
  it.each(cases)('writes a %s canvas frame (crop + turn + grade) through write_image', async (kind) => {
    if (!dir) throw new Error('CLEARROLL_HOST_DIR must point to a staged host.');
    const hostDir = resolve(dir);
    const hostExe = resolveHostExe(hostDir);
    const resources = join(hostDir, 'engine');
    expect(statSync(hostExe, { throwIfNoEntry: false })?.isFile(), `Host executable missing: ${hostExe}`).toBe(true);
    expect(statSync(resources, { throwIfNoEntry: false })?.isDirectory(), `Host resources missing: ${resources}`).toBe(true);
    if (kind === 'camera RAW' && !raw) throw new Error('CLEARROLL_TEST_RAW must point to a RAW file.');
    const tmp = mkdtempSync(join(tmpdir(), 'spk-export-'));
    let h: ReturnType<typeof hostConn> | undefined;
    try {
      const source = kind === 'camera RAW' ? resolve(raw!)
        : join(tmp, kind === 'linear TIFF' ? 'linear.tif' : 'bayer.dng');
      if (kind === 'linear TIFF') writeLinearTiff(source);
      else if (kind === 'synthetic RAW') {
        const py = process.env.CLEARROLL_PYTHON ?? process.env.PYTHON ?? (process.platform === 'win32' ? 'py' : 'python3');
        const pyArgs = py === 'py' ? ['-3', '-B', rawGenerator, source] : ['-B', rawGenerator, source];
        execFileSync(py, pyArgs, { timeout: 15_000 });
      } else expect(statSync(source, { throwIfNoEntry: false })?.isFile(), `RAW fixture missing: ${source}`).toBe(true);

      h = hostConn(hostDir);
      const hello = await h.call('hello', {});
      expect((hello.header.result as { methods: string[] }).methods).toContain('write_image');
      const probe = await h.call('probe', { path: source });
      expect(probe.header.ok, JSON.stringify(probe.header.error)).toBe(true);
      expect(probe.header.result).toMatchObject({ kind: kind === 'linear TIFF' ? 'tiff' : 'raw' });
      const open = await h.call('open', { path: source, params: { preview_long_edge: 800 } });
      expect(open.header.ok, JSON.stringify(open.header.error)).toBe(true);
      const sid = (open.header.result as { session: string }).session;
      const r = await h.call('render', { session: sid, tier: 'live', format: 'rgba16', display: 'prophoto' });
      expect(r.header.ok, JSON.stringify(r.header.error)).toBe(true);
      const img = (r.header.result as { image: { width: number; height: number; color_space: string } }).image;
      expect(img.color_space).toMatch(/ProPhoto/i);
      expect(r.payload.byteLength).toBe(img.width * img.height * 8);
      const src = new Uint16Array(r.payload.buffer.slice(r.payload.byteOffset, r.payload.byteOffset + img.width * img.height * 8));
      const g = { ...GEOMETRY_DEFAULT, crop: { x: 0.1, y: 0.1, width: 0.6, height: 0.7 }, quarterTurns: 1 };
      const out = outputSize(g, img);
      const px = filePixels(src, img, g, { ...ADJUSTMENTS_DEFAULT, exposure: 0.5 }, out, PROPHOTO_MID_GREY);
      const target = join(tmp, 'proof.tif');
      const w = await h.call('write_image', { path: target, format: 'tiff16', color_space: 'prophoto', width: out.width, height: out.height }, new Uint8Array(px.buffer));
      expect(w.header.ok, JSON.stringify(w.header.error)).toBe(true);
      expect(statSync(target, { throwIfNoEntry: false })?.isFile()).toBe(true);
      expect(statSync(target).size).toBeGreaterThan(out.width * out.height * 6);
      // A quarter turn: the file is taller than wide for a landscape frame.
      const res = w.header.result as { width: number; height: number };
      expect([res.width, res.height]).toEqual([out.width, out.height]);
      expect(img.width > img.height ? res.height > res.width : true).toBe(true);
      expect(readFileSync(target).subarray(0, 2).toString()).toBe('II');

      if (kind === 'linear TIFF') {
        const path = join(tmp, 'delivery.jpg');
        const reply = await h.call('export_frame', { session: sid, path, format: 'jpeg', color_space: 'sRGB' });
        expect(reply.header.ok, JSON.stringify(reply.header.error)).toBe(true);
        expect(reply.payload.byteLength).toBe(0);
        const receipt = reply.header.result as ExportFrameResult;
        const bytes = readFileSync(path);
        expect(receipt.bytes).toBe(bytes.length);
        expect(receipt.content_sha256).toBe(createHash('sha256').update(bytes).digest('hex'));
      }
    } finally {
      await h?.close();
      rmSync(tmp, { recursive: true, force: true });
    }
  }, 300_000);
});
