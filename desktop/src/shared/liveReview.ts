// Features are computed on source previews. A change in exposure or framing
// still counts, even when the background is almost identical.
import type { CatalogEntry } from './catalog';

export interface Probe {
  pixels: Uint8ClampedArray;
  aspect: number;
  sharpness: number;
  clipped: number;
}

export function measure(data: Uint8ClampedArray, aspect: number): Probe {
  const side = 160;
  if (data.length !== side * side * 4) throw new Error('Invalid review preview');
  const luma = new Float32Array(side * side);
  const pixels = new Uint8ClampedArray(32 * 32 * 3);
  const sums = new Uint16Array(pixels.length);
  let clipped = 0;
  for (let i = 0; i < luma.length; i++) {
    const y = Math.floor(i / side);
    const x = i % side;
    const v = data[i * 4]! * .2126 + data[i * 4 + 1]! * .7152 + data[i * 4 + 2]! * .0722;
    luma[i] = v;
    if (v < 4 || v > 251) clipped++;
    const offset = (Math.floor(y / 5) * 32 + Math.floor(x / 5)) * 3;
    for (let c = 0; c < 3; c++) sums[offset + c] = sums[offset + c]! + data[4 * i + c]!;
  }
  for (let i = 0; i < sums.length; i++) pixels[i] = sums[i]! / 25;
  let detail = 0;
  for (let y = 1; y < side - 1; y++) {
    for (let x = 1; x < side - 1; x++) {
      const i = y * side + x;
      const lap = 4 * luma[i]! - luma[i - 1]! - luma[i + 1]! - luma[i - side]! - luma[i + side]!;
      const weight = x > 40 && x < 120 && y > 20 && y < 110 ? 3 : 1;
      detail += weight * Math.min(Math.abs(lap), 100);
    }
  }
  return { pixels, aspect, sharpness: detail / luma.length, clipped: clipped / luma.length };
}

function distance(a: Probe, b: Probe) {
  if (Math.abs(Math.log(a.aspect / b.aspect)) > .05) return Infinity;
  let total = 0;
  let middle = 0;
  for (let i = 0; i < a.pixels.length; i++) {
    const d = Math.abs(a.pixels[i]! - b.pixels[i]!);
    total += d;
    const x = Math.floor(i / 3) % 32;
    const y = Math.floor(i / 96);
    if (x >= 8 && x < 24 && y >= 4 && y < 24) middle += d;
  }
  return .5 * (total / a.pixels.length + middle / (16 * 20 * 3));
}

type Entry = Pick<CatalogEntry, 'path' | 'folder' | 'capturedAt' | 'edited' | 'flag' | 'rating' | 'label'>;
export interface Candidate { entry: Entry; probe: Probe }
const protectedPhoto = (e: Entry) => e.edited || e.flag !== 'none' || e.rating > 0 || e.label !== 'none';
export function captureTime(e: Entry) {
  const stamp = e.capturedAt?.replace(/^(\d{4}):(\d\d):(\d\d) /, '$1-$2-$3T');
  return stamp ? Date.parse(stamp) : NaN;
}
function merit(c: Candidate) {
  return Math.log1p(c.probe.sharpness) - 2 * c.probe.clipped;
}

export function bursts(items: Candidate[], seconds: number, mode: 'strict' | 'balanced' | 'loose') {
  const limit = { strict: 6, balanced: 12, loose: 19 }[mode];
  const rows = items.map(c => ({ ...c, time: captureTime(c.entry) }))
    .filter(c => c.entry.flag !== 'reject' && Number.isFinite(c.time))
    .sort((a, b) => a.time - b.time || a.entry.path.localeCompare(b.entry.path));
  const used = new Set<string>();
  const groups = [];
  for (const [i, seed] of rows.entries()) {
    if (used.has(seed.entry.path)) continue;
    const matches = [seed];
    for (let j = i + 1; j < rows.length; j++) {
      const next = rows[j]!;
      if (next.time - seed.time > seconds * 1000) break;
      if (seed.entry.folder !== next.entry.folder || used.has(next.entry.path)) continue;
      if (distance(seed.probe, next.probe) <= limit) matches.push(next);
    }
    if (matches.length < 2) continue;
    const [keeper] = matches.sort((a, b) => Number(protectedPhoto(b.entry)) - Number(protectedPhoto(a.entry))
      || merit(b) - merit(a));
    const members = matches.filter(c => distance(c.probe, keeper!.probe) <= limit);
    if (members.length < 2) continue;
    for (const c of members) used.add(c.entry.path);
    groups.push({
      keep: keeper!.entry.path,
      reject: members.filter(c => c !== keeper && !protectedPhoto(c.entry)).map(c => c.entry.path),
      members: members.map(c => ({ path: c.entry.path, protected: protectedPhoto(c.entry),
        difference: +distance(c.probe, keeper!.probe).toFixed(2), sharpness: +c.probe.sharpness.toFixed(2),
        clipping: +c.probe.clipped.toFixed(3) })),
    });
  }
  return groups;
}
