// Linear RGB, HWC float32. Fix all arithmetic before quantizing to avoid libm noise.
import { createHash } from 'node:crypto';
import { mkdirSync, writeFileSync } from 'node:fs';
import { endianness } from 'node:os';
import { join } from 'node:path';

export const sha = bytes => createHash('sha256').update(bytes).digest('hex');

export function scene(id) {
  if (endianness() !== 'LE' || ![0, 1].includes(id)) throw Error('expected little endian scene 0/1');
  let state = 65080 + id;
  const pixels = new Float32Array(1024 * 1024 * 3);
  let i = 0;
  for (let y = 0; y < 1024; y++) {
    for (let x = 0; x < 1024; x++) {
      state = (Math.imul(1664525, state) + 1013904223) >>> 0;
      const grain = (state >>> 24) / 32768;
      const dx = x - (id ? 649 : 374);
      const dy = y - (id ? 561 : 458);
      const r = id ? (dx / 239) ** 2 + (dy / 314) ** 2 : (dx * dx + dy * dy) / (272 * 272);
      const light = 0.78 - 0.28 * r - 0.00036 * (dx + dy);
      const sky = 0.024 + (x + 2 * y) / 65536;
      const fg = id ? [0.08, 0.77, 0.98] : [1, 0.24, 0.04];
      for (let c = 0; c < 3; c++) {
        pixels[i++] = grain + (r < 1 ? light * fg[c] : sky * (1 + (id ? 2 - c : c) * 0.4));
      }
    }
  }
  return Buffer.from(pixels.buffer);
}

export function generate(dir) {
  mkdirSync(dir);
  return [0, 1].map(id => {
    const bytes = scene(id);
    writeFileSync(join(dir, id + '.f32'), bytes, { flag: 'wx' });
    return sha(bytes);
  });
}

if (import.meta.main) console.log(generate(process.argv[2]));
