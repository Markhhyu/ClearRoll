// collage.ts -- layout and drawing for the instant-print collage.
//
// The composer works on the proof pixels the host already returns: each frame
// arrives as a finished instant card (development, gloss and handwriting
// included), so the collage never re-implements the engine or the card.

import { t } from '../i18n';

export type CollageStyle = 'grid' | 'strip' | 'scrapbook';

export const COLLAGE_STYLES: { id: CollageStyle; label: () => string }[] = [
  { id: 'grid', label: () => t('collage.grid') },
  { id: 'strip', label: () => t('collage.strip') },
  { id: 'scrapbook', label: () => t('collage.scrapbook') },
];

export interface CollageSlot {
  /** Fractions of the poster, top-left origin. */
  x: number;
  y: number;
  width: number;
  height: number;
  /** Degrees; the scrapbook tilts prints like a real pile. */
  rotation: number;
}

export const COLLAGE_WIDTH = 2400;
export const COLLAGE_HEIGHT = 3000;

const SCRAPBOOK: readonly CollageSlot[] = [
  { x: 0.06, y: 0.09, width: 0.48, height: 0.35, rotation: -6 },
  { x: 0.50, y: 0.06, width: 0.44, height: 0.33, rotation: 5 },
  { x: 0.10, y: 0.43, width: 0.42, height: 0.31, rotation: 3 },
  { x: 0.54, y: 0.41, width: 0.40, height: 0.33, rotation: -4 },
  { x: 0.05, y: 0.72, width: 0.34, height: 0.20, rotation: 4 },
  { x: 0.40, y: 0.73, width: 0.30, height: 0.19, rotation: -3 },
  { x: 0.71, y: 0.71, width: 0.24, height: 0.18, rotation: 6 },
  { x: 0.18, y: 0.15, width: 0.30, height: 0.23, rotation: 7 },
  { x: 0.56, y: 0.57, width: 0.33, height: 0.25, rotation: -5 },
];

/** Slots are fractions of the poster; the drawing step multiplies by its size. */
export function collageLayout(count: number, style: CollageStyle): CollageSlot[] {
  if (count <= 0) return [];
  if (style === 'scrapbook') return SCRAPBOOK.slice(0, count).map((slot) => ({ ...slot }));
  if (style === 'strip') {
    const n = count;
    const top = 0.075, bottom = 0.10, gap = 0.022;
    const height = (1 - top - bottom - gap * (n - 1)) / n;
    const width = Math.min(0.44, (height * COLLAGE_HEIGHT * 0.73) / COLLAGE_WIDTH);
    return Array.from({ length: n }, (_, i) => ({
      x: (1 - width) / 2, y: top + i * (height + gap), width, height, rotation: 0,
    }));
  }
  const cols = count <= 3 ? count : count === 4 ? 2 : 3;
  const rows = Math.ceil(count / cols);
  const margin = 0.055, top = 0.075, bottom = 0.10, gap = 0.026;
  const width = (1 - 2 * margin - gap * (cols - 1)) / cols;
  const maxHeight = (1 - top - bottom - gap * (rows - 1)) / rows;
  // A grid of cards should look like cards, not like cells stretched to the
  // poster: cap each row at the 600/i-Type card's 0.73 width/height ratio and
  // centre the shorter block vertically.
  const idealHeight = (width * COLLAGE_WIDTH) / (0.73 * COLLAGE_HEIGHT);
  const height = Math.min(maxHeight, idealHeight);
  const blockHeight = height * rows + gap * (rows - 1);
  const y0 = top + (1 - top - bottom - blockHeight) / 2;
  return Array.from({ length: count }, (_, i) => ({
    x: margin + (i % cols) * (width + gap),
    y: y0 + Math.floor(i / cols) * (height + gap),
    width,
    height,
    rotation: 0,
  }));
}

export interface CollageImage {
  width: number;
  height: number;
  source: CanvasImageSource;
  instant: boolean;
}

export interface CollageTransform {
  /** Centre of the print, fractions of the poster. */
  x: number;
  y: number;
  /** Multiplies the slot's fitted print size. */
  scale: number;
  /** Degrees, independent of the slot's initial tilt. */
  rotation: number;
}

/** The starting placement: each slot's centre and tilt, at 100 %. */
export function defaultTransforms(count: number, style: CollageStyle): CollageTransform[] {
  return collageLayout(count, style).map((slot) => ({
    x: slot.x + slot.width / 2, y: slot.y + slot.height / 2, scale: 1, rotation: slot.rotation,
  }));
}

export interface CollageGeometry {
  image: CollageImage;
  /** Centre in poster pixels. */
  x: number;
  y: number;
  /** Fitted print size at this transform, in poster pixels. */
  width: number;
  height: number;
  rotation: number;
  /** White margin for a non-instant proof (0 for a host-drawn card). */
  matte: number;
}

export function collageGeometry(
  images: readonly CollageImage[], style: CollageStyle, transforms: readonly CollageTransform[],
  W: number, H: number,
): CollageGeometry[] {
  const slots = collageLayout(images.length, style);
  return images.map((image, i) => {
    const slot = slots[i];
    if (!slot) throw new Error('collage geometry is missing a slot');
    const transform = transforms[i] ?? {
      x: slot.x + slot.width / 2, y: slot.y + slot.height / 2, scale: 1, rotation: slot.rotation,
    };
    const boxW = slot.width * W, boxH = slot.height * H;
    const matte = image.instant ? 0 : Math.min(boxW, boxH) * 0.045;
    const fit = Math.min((boxW - matte * 2) / image.width, (boxH - matte * 2) / image.height);
    const scale = Math.max(0.05, transform.scale);
    return {
      image, x: transform.x * W, y: transform.y * H, width: image.width * fit * scale,
      height: image.height * fit * scale, rotation: transform.rotation, matte: matte * scale,
    };
  });
}

/** Draw the poster into a canvas whose width/height the caller owns. */
export function drawCollage(
  canvas: HTMLCanvasElement, images: readonly CollageImage[], style: CollageStyle,
  transforms: readonly CollageTransform[], selected = -1, title = '',
): void {
  const ctx = canvas.getContext('2d');
  if (!ctx) throw new Error('2D canvas is unavailable');
  const W = canvas.width, H = canvas.height;
  const k = W / COLLAGE_WIDTH;

  const paper = ctx.createLinearGradient(0, 0, W, H);
  paper.addColorStop(0, '#eee7da');
  paper.addColorStop(0.55, '#e4dbc9');
  paper.addColorStop(1, '#d8cdb8');
  ctx.fillStyle = paper;
  ctx.fillRect(0, 0, W, H);
  // A mild vignette keeps the eye on the prints without looking like a filter.
  const vignette = ctx.createRadialGradient(W / 2, H * 0.42, H * 0.15, W / 2, H * 0.5, H * 0.78);
  vignette.addColorStop(0, 'rgba(255,255,255,0.20)');
  vignette.addColorStop(1, 'rgba(60,48,32,0.16)');
  ctx.fillStyle = vignette;
  ctx.fillRect(0, 0, W, H);

  const geometry = collageGeometry(images, style, transforms, W, H);
  geometry.forEach((g) => {
    const w = g.width, h = g.height;
    ctx.save();
    ctx.translate(g.x, g.y);
    ctx.rotate((g.rotation * Math.PI) / 180);
    ctx.shadowColor = 'rgba(40, 30, 18, 0.38)';
    ctx.shadowBlur = 28 * k;
    ctx.shadowOffsetY = 18 * k;
    if (!g.image.instant) {
      ctx.fillStyle = '#fbf8f1';
      ctx.fillRect(-w / 2 - g.matte, -h / 2 - g.matte, w + g.matte * 2, h + g.matte * 2);
    }
    ctx.drawImage(g.image.source, -w / 2, -h / 2, w, h);
    ctx.restore();
  });

  const chosen = selected >= 0 ? geometry[selected] : undefined;
  if (chosen) {
    ctx.save();
    ctx.translate(chosen.x, chosen.y);
    ctx.rotate((chosen.rotation * Math.PI) / 180);
    const pad = 10 * k;
    // A dark under-stroke keeps the gold selection readable over both paper
    // and a bright photograph.
    ctx.strokeStyle = 'rgba(24, 19, 12, 0.62)';
    ctx.lineWidth = Math.max(3, 6 * k);
    ctx.setLineDash([12 * k, 8 * k]);
    ctx.strokeRect(-chosen.width / 2 - pad, -chosen.height / 2 - pad,
      chosen.width + pad * 2, chosen.height + pad * 2);
    ctx.strokeStyle = '#ffd37a';
    ctx.lineWidth = Math.max(1.5, 3 * k);
    ctx.strokeRect(-chosen.width / 2 - pad, -chosen.height / 2 - pad,
      chosen.width + pad * 2, chosen.height + pad * 2);
    ctx.setLineDash([]);
    ctx.fillStyle = '#ffd37a';
    ctx.strokeStyle = '#3a3126';
    ctx.lineWidth = Math.max(2, 3 * k);
    ctx.beginPath();
    ctx.arc(chosen.width / 2, chosen.height / 2, Math.max(6, 14 * k), 0, Math.PI * 2);
    ctx.fill();
    ctx.stroke();
    ctx.restore();
  }

  // The footer is deliberately small and letter-spaced: it is a maker's mark,
  // not a caption competing with the prints.
  ctx.fillStyle = 'rgba(74, 64, 52, 0.78)';
  ctx.font = `600 ${Math.max(10, 28 * k)}px "Segoe UI", system-ui, sans-serif`;
  ctx.textAlign = 'left';
  ctx.fillText(title, W * 0.055, H * 0.955);
  ctx.textAlign = 'right';
  ctx.font = `${Math.max(11, 34 * k)}px "Patrick Hand", "Segoe Print", cursive`;
  ctx.fillText(new Date().toLocaleDateString('en-CA'), W * 0.945, H * 0.957);
}

/** Which print is under a poster-space point? Topmost (last drawn) wins. */
export function collageHitTest(
  px: number, py: number, images: readonly CollageImage[], style: CollageStyle,
  transforms: readonly CollageTransform[], W: number, H: number,
): number | null {
  const geometry = collageGeometry(images, style, transforms, W, H);
  for (let i = geometry.length - 1; i >= 0; i--) {
    const g = geometry[i]!;
    const dx = px - g.x, dy = py - g.y;
    const angle = (-g.rotation * Math.PI) / 180;
    const lx = dx * Math.cos(angle) - dy * Math.sin(angle);
    const ly = dx * Math.sin(angle) + dy * Math.cos(angle);
    const halfW = g.width / 2 + g.matte, halfH = g.height / 2 + g.matte;
    if (Math.abs(lx) <= halfW && Math.abs(ly) <= halfH) return i;
  }
  return null;
}
