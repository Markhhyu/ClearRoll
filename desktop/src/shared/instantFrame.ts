// Instant-print cards.
//
// The engine has no integral-instant format: its `overscan` draws film strips
// (135, 120, sprockets, edge print), and an instant photograph is a card with
// the emulsion window inside it. The host therefore composes the card around
// the finished pixels at export (`engine/host/output.cpp`, `compose_instant_frame`),
// and the export proof is the export's own pixels, so the card shown in the
// proof is the card the file gets.
//
// This module owns the one thing the frontend must agree on with the host:
// which stock belongs to which physical card.

export type InstantFrameFamily =
  | 'polaroid600'
  | 'polaroid_spectra'
  | 'instax_mini'
  | 'instax_square'
  | 'instax_wide';

/** Film stock id -> physical card. Aliases share their emulsion's card. */
const STOCK_FAMILY: Record<string, InstantFrameFamily> = {
  polaroid_600: 'polaroid600',
  polaroid_sx70: 'polaroid600',
  polaroid_itype: 'polaroid600',
  polaroid_spectra: 'polaroid_spectra',
  fujifilm_instax_mini: 'instax_mini',
  fujifilm_instax_square: 'instax_square',
  fujifilm_instax_wide: 'instax_wide',
};

export function instantFrameFamily(filmStock: string | undefined | null): InstantFrameFamily | null {
  return filmStock ? STOCK_FAMILY[filmStock] ?? null : null;
}

/** The wire object `export_frame` and `render_proof` take, or undefined. */
export function instantFrameRequest(
  filmStock: string | undefined | null,
  enabled: boolean | undefined,
  caption?: string,
  finish?: { development?: number; gloss?: number },
) {
  const family = instantFrameFamily(filmStock);
  if (!enabled || !family) return undefined;
  const request: { family: string; caption?: string; development?: number; gloss?: number } = { family };
  if (caption) request.caption = caption;
  const development = finish?.development;
  if (development !== undefined && Number.isFinite(development) && development < 1) {
    request.development = Math.max(0, Math.min(1, development));
  }
  const gloss = finish?.gloss;
  if (gloss && Number.isFinite(gloss)) request.gloss = Math.max(0, Math.min(1, gloss));
  return request;
}

/** Card proportions, mirroring `kFrameFamilies` in `engine/host/output.cpp`.
 *  Fractions of the image's short side; `hand` is the wide foot of a Polaroid. */
export const INSTANT_FRAME_METRICS: Record<InstantFrameFamily, { side: number; top: number; bottom: number }> = {
  polaroid600: { side: 4.5 / 79, top: 4.5 / 79, bottom: 23.5 / 79 },
  polaroid_spectra: { side: 5 / 73, top: 14.5 / 73, bottom: 14.5 / 73 },
  instax_mini: { side: 12 / 46, top: 4 / 46, bottom: 4 / 46 },
  instax_square: { side: 12 / 62, top: 5 / 62, bottom: 5 / 62 },
  instax_wide: { side: 4.5 / 62, top: 12 / 62, bottom: 12 / 62 },
};

export function instantCardSize(width: number, height: number, family: InstantFrameFamily) {
  const m = INSTANT_FRAME_METRICS[family];
  const s = Math.min(width, height);
  const side = Math.max(1, Math.round(s * m.side));
  const top = Math.max(1, Math.round(s * m.top));
  const bottom = Math.max(1, Math.round(s * m.bottom));
  return { width: width + 2 * side, height: height + top + bottom, side, top, bottom };
}

/** Unrounded margins for drawing (display/device pixels), same ratios. */
export interface CardMargins {
  left: number;
  top: number;
  right: number;
  bottom: number;
}

export function cardMargins(width: number, height: number, family: InstantFrameFamily): CardMargins {
  const m = INSTANT_FRAME_METRICS[family];
  const s = Math.min(width, height);
  return { left: s * m.side, right: s * m.side, top: s * m.top, bottom: s * m.bottom };
}

/** The card's paper, as a CSS colour. The host uses the same values. */
export const INSTANT_FRAME_PAPER: Record<InstantFrameFamily, string> = {
  polaroid600: 'rgb(247, 243, 235)',
  polaroid_spectra: 'rgb(247, 243, 235)',
  instax_mini: 'rgb(250, 250, 249)',
  instax_square: 'rgb(250, 250, 249)',
  instax_wide: 'rgb(250, 250, 249)',
};

export interface CaptionSource {
  /** EXIF `datetime_original` (`2026:11:30 12:34:56`) or an ISO date. */
  date?: string | null;
  /** The stock's display name; " (estimated)" is dropped. */
  film?: string | null;
  shutterS?: number | null;
  aperture?: number | null;
  iso?: number | null;
  /** A user line; empty keeps the automatic one. */
  custom?: string | null;
}

const ASCII = /[^\x20-\x7e]/g;

/** "2026:11:30 12:34:56" / "2026-11-30T12:34:56" -> "2026 11 30". */
export function formatInstantDate(value: string | null | undefined): string {
  const m = /^(\d{4})[-:](\d{2})[-:](\d{2})/.exec((value ?? '').trim());
  return m ? `${m[1]} ${m[2]} ${m[3]}` : '';
}

function shutterText(s: number | null | undefined): string {
  if (!s || !Number.isFinite(s) || s <= 0) return '';
  return s >= 1 ? `${Number(s.toFixed(1))}s` : `1/${Math.round(1 / s)}`;
}

/**
 * The handwritten foot of the card: date on one line, film and exposure on
 * the next. The host sets ASCII only (its caption font has no CJK glyphs), so
 * anything outside printable ASCII is dropped here rather than exported as a
 * box.
 */
export function buildInstantCaption(src: CaptionSource): string {
  const custom = (src.custom ?? '').replace(/\s+/g, ' ').replace(ASCII, '').trim().slice(0, 80);
  if (custom) return custom;

  const lines: string[] = [];
  const date = formatInstantDate(src.date);
  if (date) lines.push(date);

  const film = (src.film ?? '').replace(/\s*\(estimated\)\s*$/i, '').replace(ASCII, '').trim();
  const exposure = [src.shutterS !== undefined ? shutterText(src.shutterS) : '', src.aperture ? `f/${Number(src.aperture.toFixed(1))}` : '',
    src.iso ? `ISO ${Math.round(src.iso)}` : ''].filter(Boolean).join('  ');
  const second = [film, exposure].filter(Boolean).join('  ');
  if (second) lines.push(second);
  return lines.join('\n');
}
