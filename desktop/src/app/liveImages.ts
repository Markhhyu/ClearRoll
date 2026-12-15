import type { DisplayImage } from '@shared/displayImage';
import type { CatalogEntry } from '@shared/catalog';
import { captureTime, measure, type Candidate } from '@shared/liveReview';
import { catalogPort } from '../ports/catalog';
import { hostPort } from '../ports/host';
import { libraryStore } from '../state/library';

function canvas(w: number, h: number) {
  const node = document.createElement('canvas');
  node.width = w;
  node.height = h;
  const ctx = node.getContext('2d', { willReadFrequently: true });
  if (!ctx) throw new Error('No 2D canvas');
  return ctx;
}

export function source(image: DisplayImage) {
  const { width, height, data } = image;
  if (data.length !== width * height * 4) throw new Error('Invalid thumbnail');
  const ctx = canvas(width, height);
  ctx.putImageData(new ImageData(new Uint8ClampedArray(data), width, height), 0, 0);
  return ctx.canvas;
}

const cache = new Map<string, Candidate['probe']>();

async function analyze(entry: CatalogEntry) {
  const { path, mtimeMs, size } = entry;
  const key = JSON.stringify([path, mtimeMs, size]);
  const hit = cache.get(key);
  if (hit) return hit;
  let url = libraryStore.getState().thumbs[path];
  if (!url && entry.thumb) {
    const raw = await catalogPort().thumbRead(path);
    if (raw) url = 'data:image/jpeg;base64,' + raw;
  }
  const ctx = canvas(160, 160);
  let image: HTMLImageElement | HTMLCanvasElement;
  if (url) {
    const img = new Image();
    img.src = url;
    await img.decode();
    image = img;
  } else {
    image = source(await hostPort().thumbnail(path, 320));
  }
  ctx.drawImage(image, 0, 0, 160, 160);
  const probe = measure(ctx.getImageData(0, 0, 160, 160).data, image.width / image.height);
  if (cache.size >= 2000) cache.delete(cache.keys().next().value!);
  cache.set(key, probe);
  return probe;
}

export async function inspect(entries: CatalogEntry[]) {
  const items: Candidate[] = [];
  const skipped: string[] = [];
  let next = 0;
  async function worker() {
    while (next < entries.length) {
      const entry = entries[next++]!;
      if (entry.flag === 'reject') continue;
      if (!Number.isFinite(captureTime(entry))) {
        skipped.push(entry.path);
        continue;
      }
      try {
        items.push({ entry, probe: await analyze(entry) });
      } catch { skipped.push(entry.path); }
    }
  }
  await Promise.all([worker(), worker(), worker(), worker()]);
  return { items, skipped };
}

export function sheet(images: HTMLCanvasElement[], crop?: { centerX?: number; centerY?: number; size?: number }, pairs = false) {
  const columns = pairs ? 2 : Math.ceil(Math.sqrt(images.length));
  const edge = pairs ? 300 : Math.min(640, Math.floor(1800 / columns));
  const ctx = canvas(edge * columns, (edge + 24) * Math.ceil(images.length / columns));
  ctx.fillStyle = '#171717';
  ctx.fillRect(0, 0, ctx.canvas.width, ctx.canvas.height);
  ctx.fillStyle = 'white';
  ctx.font = '17px sans-serif';
  images.forEach((img, i) => {
    const x = (i % columns) * edge;
    const y = Math.floor(i / columns) * (edge + 24);
    const side = Math.min(img.width, img.height) * (crop?.size ?? 100) / 100;
    const w = crop?.size ? side : img.width;
    const h = crop?.size ? side : img.height;
    const left = Math.max(0, Math.min(img.width - w, (crop?.centerX ?? 50) * img.width / 100 - w / 2));
    const top = Math.max(0, Math.min(img.height - h, (crop?.centerY ?? 50) * img.height / 100 - h / 2));
    const k = edge / Math.max(w, h);
    ctx.drawImage(img, left, top, w, h, x + (edge - w * k) / 2, y + (edge - h * k) / 2, w * k, h * k);
    ctx.fillText(String(i + 1), x + 8, y + edge + 18);
  });
  return { columns, contactSheet: ctx.canvas.toDataURL('image/png').split(',')[1] };
}
