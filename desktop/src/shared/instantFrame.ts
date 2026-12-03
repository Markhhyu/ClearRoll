// Instant-print cards.
//
// The engine has no integral-instant format: its `overscan` draws film strips
// (135, 120, sprockets, edge print), and an instant photograph is a card with
// the emulsion window inside it. The host therefore composes the card around
// the finished pixels at export (`engine/host/instant_frame.hpp`,
// `compose_instant_frame`), and the export proof is the export's own pixels,
// so the card shown in the proof is the card the file gets.
//
// This module owns the two things the frontend must agree on with the host:
// which stock belongs to which physical card, and which paper border the card
// wears. `engine/host/instant_frame.hpp` holds the same style table; a style
// added here without its C++ twin previews but does not reach the file.

export type InstantFrameFamily =
  | 'polaroid600'
  | 'polaroid_spectra'
  | 'instax_mini'
  | 'instax_square'
  | 'instax_wide';

import type { PackRef } from './sidecar';

export type InstantPaperGroup = 'classic' | 'color' | 'pattern' | 'metal';
export type InstantPaperPattern = 'solid' | 'gradient' | 'stripes' | 'rainbow' | 'dots' | 'checker' | 'pinstripe';
export type Rgb = readonly [number, number, number];

export interface InstantPaperStyle {
  id: string;
  name: { en: string; zh: string };
  group: InstantPaperGroup;
  base: Rgb;
  accent: Rgb;
  ink: Rgb;
  pattern: InstantPaperPattern;
  /** Stripes across the width, dot columns, or checker cells. */
  frequency: number;
  /** Stripes: the lit fraction of a period. Dots: radius in tile units. */
  duty: number;
  /** The stock's own paper: the host falls back to `family.paper`. */
  auto?: boolean;
  /** Present on a style that ships in a content pack. */
  pack?: PackRef;
}

/** The border picker's order; groups are the filter chips. */
export const INSTANT_PAPER_GROUPS: { id: InstantPaperGroup; name: { en: string; zh: string } }[] = [
  { id: 'classic', name: { en: 'Classic', zh: '经典' } },
  { id: 'color', name: { en: 'Colour', zh: '彩色' } },
  { id: 'pattern', name: { en: 'Pattern', zh: '图案' } },
  { id: 'metal', name: { en: 'Metallic', zh: '金属' } },
];

/**
 * Paper borders. The colours are sRGB code values: the host writes the same
 * numbers into the exported card, and the canvas paints them in CSS.
 *
 * Keep this table in step with `kPapers` in `engine/host/instant_frame.hpp`.
 * `auto` is the stock's own paper (white for Polaroid, cooler white for
 * Instax) and is the default, so an older saved session keeps the card it had.
 */
export const INSTANT_PAPER_STYLES: InstantPaperStyle[] = [
  // Classic papers ---------------------------------------------------------
  { id: 'auto', name: { en: 'Stock White', zh: '原厂白' }, group: 'classic',
    base: [247, 243, 235], accent: [247, 243, 235], ink: [74, 68, 58], pattern: 'solid', frequency: 0, duty: 0, auto: true },
  { id: 'classic', name: { en: 'Classic White', zh: '经典白' }, group: 'classic',
    base: [247, 243, 235], accent: [247, 243, 235], ink: [74, 68, 58], pattern: 'solid', frequency: 0, duty: 0 },
  { id: 'pure', name: { en: 'Pure White', zh: '纯白' }, group: 'classic',
    base: [250, 250, 249], accent: [250, 250, 249], ink: [74, 68, 58], pattern: 'solid', frequency: 0, duty: 0 },
  { id: 'ivory', name: { en: 'Warm Ivory', zh: '暖象牙' }, group: 'classic',
    base: [245, 236, 218], accent: [245, 236, 218], ink: [82, 70, 55], pattern: 'solid', frequency: 0, duty: 0 },
  { id: 'cream', name: { en: 'Cream', zh: '奶油' }, group: 'classic',
    base: [243, 229, 204], accent: [243, 229, 204], ink: [84, 70, 52], pattern: 'solid', frequency: 0, duty: 0 },

  // Coloured papers --------------------------------------------------------
  { id: 'black', name: { en: 'Obsidian', zh: '曜石黑' }, group: 'color',
    base: [24, 24, 26], accent: [24, 24, 26], ink: [214, 210, 202], pattern: 'solid', frequency: 0, duty: 0 },
  { id: 'charcoal', name: { en: 'Charcoal', zh: '炭灰' }, group: 'color',
    base: [47, 47, 50], accent: [47, 47, 50], ink: [214, 210, 202], pattern: 'solid', frequency: 0, duty: 0 },
  { id: 'blush', name: { en: 'Blush', zh: '樱粉' }, group: 'color',
    base: [246, 214, 214], accent: [246, 214, 214], ink: [94, 64, 64], pattern: 'solid', frequency: 0, duty: 0 },
  { id: 'rose', name: { en: 'Rose', zh: '玫瑰' }, group: 'color',
    base: [233, 167, 173], accent: [233, 167, 173], ink: [93, 48, 56], pattern: 'solid', frequency: 0, duty: 0 },
  { id: 'peach', name: { en: 'Peach', zh: '蜜桃' }, group: 'color',
    base: [248, 206, 178], accent: [248, 206, 178], ink: [96, 63, 42], pattern: 'solid', frequency: 0, duty: 0 },
  { id: 'butter', name: { en: 'Butter', zh: '奶油黄' }, group: 'color',
    base: [247, 232, 168], accent: [247, 232, 168], ink: [84, 72, 38], pattern: 'solid', frequency: 0, duty: 0 },
  { id: 'mint', name: { en: 'Mint', zh: '薄荷' }, group: 'color',
    base: [197, 228, 211], accent: [197, 228, 211], ink: [47, 79, 66], pattern: 'solid', frequency: 0, duty: 0 },
  { id: 'sage', name: { en: 'Sage', zh: '鼠尾草' }, group: 'color',
    base: [207, 219, 194], accent: [207, 219, 194], ink: [61, 74, 51], pattern: 'solid', frequency: 0, duty: 0 },
  { id: 'sky', name: { en: 'Sky', zh: '晴空' }, group: 'color',
    base: [198, 221, 239], accent: [198, 221, 239], ink: [44, 68, 88], pattern: 'solid', frequency: 0, duty: 0 },
  { id: 'ice', name: { en: 'Ice', zh: '冰川' }, group: 'color',
    base: [218, 235, 242], accent: [218, 235, 242], ink: [50, 74, 84], pattern: 'solid', frequency: 0, duty: 0 },
  { id: 'lilac', name: { en: 'Lilac', zh: '丁香' }, group: 'color',
    base: [221, 209, 234], accent: [221, 209, 234], ink: [70, 55, 85], pattern: 'solid', frequency: 0, duty: 0 },
  { id: 'lavender', name: { en: 'Lavender', zh: '薰衣草' }, group: 'color',
    base: [197, 184, 223], accent: [197, 184, 223], ink: [60, 45, 88], pattern: 'solid', frequency: 0, duty: 0 },
  { id: 'coral', name: { en: 'Coral', zh: '珊瑚' }, group: 'color',
    base: [242, 162, 149], accent: [242, 162, 149], ink: [96, 46, 38], pattern: 'solid', frequency: 0, duty: 0 },
  { id: 'navy', name: { en: 'Navy', zh: '藏青' }, group: 'color',
    base: [35, 52, 79], accent: [35, 52, 79], ink: [216, 220, 228], pattern: 'solid', frequency: 0, duty: 0 },
  { id: 'emerald', name: { en: 'Emerald', zh: '翡翠' }, group: 'color',
    base: [31, 92, 74], accent: [31, 92, 74], ink: [214, 226, 220], pattern: 'solid', frequency: 0, duty: 0 },
  { id: 'wine', name: { en: 'Wine', zh: '酒红' }, group: 'color',
    base: [92, 35, 46], accent: [92, 35, 46], ink: [230, 214, 214], pattern: 'solid', frequency: 0, duty: 0 },

  // Gradients and printed patterns ----------------------------------------
  { id: 'sunset', name: { en: 'Sunset Ombre', zh: '落日渐变' }, group: 'pattern',
    base: [250, 199, 150], accent: [214, 126, 152], ink: [86, 50, 52], pattern: 'gradient', frequency: 0, duty: 0 },
  { id: 'aurora', name: { en: 'Aurora', zh: '极光' }, group: 'pattern',
    base: [176, 226, 222], accent: [168, 180, 232], ink: [43, 63, 72], pattern: 'gradient', frequency: 0, duty: 0 },
  { id: 'rainbow', name: { en: 'Rainbow', zh: '彩虹' }, group: 'pattern',
    base: [247, 243, 235], accent: [230, 77, 60], ink: [74, 68, 58], pattern: 'rainbow', frequency: 5, duty: 0 },
  { id: 'candy', name: { en: 'Candy Stripe', zh: '糖果条' }, group: 'pattern',
    base: [250, 244, 240], accent: [240, 150, 164], ink: [90, 55, 62], pattern: 'stripes', frequency: 14, duty: 0.5 },
  { id: 'pinstripe', name: { en: 'Pinstripe', zh: '细条纹' }, group: 'pattern',
    base: [246, 243, 236], accent: [72, 88, 112], ink: [70, 64, 54], pattern: 'pinstripe', frequency: 40, duty: 0.22 },
  { id: 'polka', name: { en: 'Polka Dot', zh: '波点' }, group: 'pattern',
    base: [250, 247, 240], accent: [60, 60, 64], ink: [70, 64, 54], pattern: 'dots', frequency: 6, duty: 0.16 },
  { id: 'checker', name: { en: 'Checker', zh: '棋盘' }, group: 'pattern',
    base: [248, 246, 241], accent: [38, 38, 42], ink: [74, 68, 58], pattern: 'checker', frequency: 16, duty: 0.5 },

  // Metallic papers --------------------------------------------------------
  { id: 'gold', name: { en: 'Champagne Gold', zh: '香槟金' }, group: 'metal',
    base: [237, 212, 148], accent: [189, 150, 76], ink: [70, 55, 25], pattern: 'gradient', frequency: 0, duty: 0 },
  { id: 'silver', name: { en: 'Silver', zh: '银' }, group: 'metal',
    base: [230, 232, 234], accent: [172, 177, 183], ink: [60, 60, 62], pattern: 'gradient', frequency: 0, duty: 0 },
  { id: 'copper', name: { en: 'Copper', zh: '古铜' }, group: 'metal',
    base: [218, 158, 116], accent: [151, 88, 51], ink: [246, 235, 222], pattern: 'gradient', frequency: 0, duty: 0 },
];

export const DEFAULT_INSTANT_PAPER = 'auto';

let packPaperStyles: InstantPaperStyle[] = [];
let retainedPaperStyles: InstantPaperStyle[] = [];

/** Register the installed border packs' styles (replaces the previous set). */
export function registerPackPaperStyles(styles: InstantPaperStyle[], retained: InstantPaperStyle[] = []): void {
  packPaperStyles = styles;
  retainedPaperStyles = retained;
}

export function allPaperStyles(): InstantPaperStyle[] {
  return [...INSTANT_PAPER_STYLES, ...packPaperStyles];
}

export function instantPaperStyle(id: string | undefined | null): InstantPaperStyle {
  const found = id ? allPaperStyles().find((s) => s.id === id) : undefined;
  return found ?? INSTANT_PAPER_STYLES[0]!;
}

/** Resolve a pinned border by its exact provider, version and style id.
 * Built-in defaults apply only to unpinned frames. */
export function framePaperStyle(id: string | undefined, ref?: PackRef): InstantPaperStyle | undefined {
  if (!ref) return instantPaperStyle(id);
  const matches = (style: InstantPaperStyle) =>
    style.id === id && style.pack?.id === ref.id && style.pack.version === ref.version;
  return packPaperStyles.find(matches) ?? retainedPaperStyles.find(matches);
}

export function activeReplacementBorder(id: string | undefined, ref: PackRef | undefined): PackRef | undefined {
  if (!ref || framePaperStyle(id, ref)) return undefined;
  return packPaperStyles.find((style) => style.id === id && style.pack?.id === ref.id)?.pack;
}

/** The paper a style paints for a card, before any pattern. `auto` asks the
 *  stock: Polaroid's warm card, Instax's cooler one. */
export function instantPaperBase(style: InstantPaperStyle, family: InstantFrameFamily): Rgb {
  if (!style.auto) return style.base;
  return INSTANT_FRAME_PAPER_RGB[family];
}

export function instantPaperInk(style: InstantPaperStyle, family: InstantFrameFamily): Rgb {
  if (!style.auto) return style.ink;
  const base = instantPaperBase(style, family);
  const luma = 0.2126 * base[0] + 0.7152 * base[1] + 0.0722 * base[2];
  return luma > 150 ? [74, 68, 58] : [214, 210, 202];
}

export const rgbCss = (c: Rgb): string => `rgb(${c[0]}, ${c[1]}, ${c[2]})`;

const RAINBOW: Rgb[] = [
  [217, 74, 74],
  [235, 144, 61],
  [239, 203, 73],
  [67, 156, 104],
  [62, 112, 181],
];

export interface PaperPaint {
  backgroundColor: string;
  backgroundImage?: string;
  backgroundSize?: string;
  backgroundPosition?: string;
  backgroundRepeat?: string;
}

/**
 * CSS paint for paper. With `card` the four paper strips each see the same
 * full-card paint, positioned by the strip's offset, so a gradient or stripe
 * runs across the whole border instead of restarting at each strip.
 */
export function instantPaperPaint(
  style: InstantPaperStyle, family: InstantFrameFamily,
  card?: { width: number; height: number; offsetX: number; offsetY: number },
): PaperPaint {
  const base = rgbCss(instantPaperBase(style, family));
  const accent = rgbCss(style.accent);
  const fullW = card ? `${card.width}px` : '100%';
  const fullH = card ? `${card.height}px` : '100%';
  const at = card ? `${-card.offsetX}px ${-card.offsetY}px` : '0 0';
  const images: string[] = [];
  const sizes: string[] = [];
  const positions: string[] = [];
  const repeats: string[] = [];
  const layer = (image: string, size: string, repeat: 'repeat' | 'no-repeat') => {
    images.push(image);
    sizes.push(size);
    positions.push(at);
    repeats.push(repeat);
  };
  // Edge falloff first: CSS paints the first background layer on top. The
  // host's paper_vignette() uses the same 1.8 % corner falloff.
  layer(
    'radial-gradient(ellipse at 50% 50%, rgba(0,0,0,0) 55%, rgba(0,0,0,0.025) 100%)',
    `${fullW} ${fullH}`,
    'no-repeat',
  );
  switch (style.pattern) {
    case 'solid':
      break;
    case 'gradient':
      layer(`linear-gradient(to bottom, ${base} 0%, ${accent} 100%)`, `${fullW} ${fullH}`, 'no-repeat');
      break;
    case 'rainbow': {
      const stops = RAINBOW.map((c, i) => `${rgbCss(c)} ${i * 20}% ${(i + 1) * 20}%`).join(', ');
      layer(`linear-gradient(to bottom, ${stops})`, `${fullW} ${fullH}`, 'no-repeat');
      break;
    }
    case 'stripes':
    case 'pinstripe': {
      const period = 100 / style.frequency;
      const lit = period * style.duty;
      layer(`repeating-linear-gradient(90deg, ${accent} 0 ${lit}%, ${base} ${lit}% ${period}%)`,
        `${fullW} ${fullH}`, 'no-repeat');
      break;
    }
    case 'dots': {
      const tile = 100 / style.frequency;
      layer(
        `radial-gradient(ellipse ${style.duty * 100}% ${style.duty * 100}% at 50% 50%, ${accent} 0 99%, transparent 100%)`,
        card ? `${card.width / style.frequency}px ${card.height / style.frequency}px` : `${tile}% ${tile}%`,
        'repeat',
      );
      break;
    }
    case 'checker': {
      const half = style.frequency / 2;
      layer(
        `conic-gradient(${accent} 0 25%, ${base} 0 50%, ${accent} 0 75%, ${base} 0)`,
        card ? `${card.width / half}px ${card.height / half}px` : `${100 / half}% ${100 / half}%`,
        'repeat',
      );
      break;
    }
  }
  return {
    backgroundColor: base,
    backgroundImage: images.join(', '),
    backgroundSize: sizes.join(', '),
    backgroundPosition: positions.join(', '),
    backgroundRepeat: repeats.join(', '),
  };
}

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
  finish?: { development?: number; gloss?: number; paper?: string; paperStyle?: InstantPaperStyle },
) {
  const family = instantFrameFamily(filmStock);
  if (!enabled || !family) return undefined;
  const request: {
    family: string; caption?: string; development?: number; gloss?: number; paper?: string;
    paper_style?: { base: readonly number[]; accent: readonly number[]; ink: readonly number[]; pattern: string; frequency: number; duty: number };
  } = { family };
  if (caption) request.caption = caption;
  // `auto` means the stock's own paper, which is what an absent `paper` has
  // always meant. Only a real choice goes on the wire.
  const style = finish?.paperStyle ?? instantPaperStyle(finish?.paper);
  if (style.pack) {
    // The host validates `paper` against its built-in table before reading
    // `paper_style`. A pack's id must not go through that gate.
    request.paper_style = {
      base: style.base, accent: style.accent, ink: style.ink,
      pattern: style.pattern, frequency: style.frequency, duty: style.duty,
    };
  } else if (style.id !== DEFAULT_INSTANT_PAPER) {
    request.paper = style.id;
  }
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

/** The image window's aspect, in the card's own landscape orientation. */
export const INSTANT_IMAGE_ASPECT: Record<InstantFrameFamily, number> = {
  polaroid600: 1,
  polaroid_spectra: 92 / 73,
  instax_mini: 62 / 46,
  instax_square: 1,
  instax_wide: 99 / 62,
};

/** The image window's short physical side, for the print MTF. */
const INSTANT_IMAGE_SHORT_MM: Record<InstantFrameFamily, number> = {
  polaroid600: 79,
  polaroid_spectra: 73,
  instax_mini: 46,
  instax_square: 62,
  instax_wide: 62,
};

/** The published 600/SX-70 resolution band is 7-10 lp/mm; 8 is its centre. */
export const INSTANT_MTF_LPMM = 8;

/**
 * Gaussian sigma in print pixels for 50 % contrast at `lpmm`. The same formula
 * is in engine/host/instant_mtf.hpp; the line-pair check pins the 50 % point.
 */
export function instantMtfSigmaPx(family: InstantFrameFamily, width: number, height: number, lpmm = INSTANT_MTF_LPMM): number {
  const shortPx = Math.min(width, height);
  const shortMM = INSTANT_IMAGE_SHORT_MM[family];
  if (!(shortPx > 0) || !(shortMM > 0) || !(lpmm > 0)) return 0;
  const fPx = lpmm * shortMM / shortPx;
  return fPx > 0 ? 0.1874 / fPx : 0;
}

const PORTRAIT_SWAPS_MARGINS: Record<InstantFrameFamily, boolean> = {
  polaroid600: false,
  polaroid_spectra: true,
  instax_mini: true,
  instax_square: false,
  instax_wide: true,
};

/**
 * The card is a physical rectangle, not a responsive frame. A portrait image
 * on a landscape card is the same print rotated 90°: the short-side margins
 * become the top and bottom, and the long-side margins become left and right.
 * Square cards (600, Instax SQUARE) do not rotate.
 */
export function instantFrameMetrics(
  width: number, height: number, family: InstantFrameFamily,
): { side: number; top: number; bottom: number } {
  const metrics = INSTANT_FRAME_METRICS[family];
  if (height > width && PORTRAIT_SWAPS_MARGINS[family]) {
    return { side: metrics.top, top: metrics.side, bottom: metrics.side };
  }
  return metrics;
}

/** The image ratio a print of this family should have, in the orientation the
 *  current output already uses. */
export function instantTargetRatio(family: InstantFrameFamily, width: number, height: number): number {
  const base = INSTANT_IMAGE_ASPECT[family];
  if (base === 1) return 1;
  return height > width ? 1 / base : base;
}

export function instantCardSize(width: number, height: number, family: InstantFrameFamily) {
  const m = instantFrameMetrics(width, height, family);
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
  const m = instantFrameMetrics(width, height, family);
  const s = Math.min(width, height);
  return { left: s * m.side, right: s * m.side, top: s * m.top, bottom: s * m.bottom };
}

/** The stock's own paper, as sRGB code values. The host uses the same values. */
export const INSTANT_FRAME_PAPER_RGB: Record<InstantFrameFamily, Rgb> = {
  polaroid600: [247, 243, 235],
  polaroid_spectra: [247, 243, 235],
  instax_mini: [250, 250, 249],
  instax_square: [250, 250, 249],
  instax_wide: [250, 250, 249],
};

/** The card's paper, as a CSS colour. */
export const INSTANT_FRAME_PAPER: Record<InstantFrameFamily, string> = {
  polaroid600: rgbCss(INSTANT_FRAME_PAPER_RGB.polaroid600),
  polaroid_spectra: rgbCss(INSTANT_FRAME_PAPER_RGB.polaroid_spectra),
  instax_mini: rgbCss(INSTANT_FRAME_PAPER_RGB.instax_mini),
  instax_square: rgbCss(INSTANT_FRAME_PAPER_RGB.instax_square),
  instax_wide: rgbCss(INSTANT_FRAME_PAPER_RGB.instax_wide),
};

export interface CaptionSource {
  /** EXIF `datetime_original` (`2026:11:30 12:34:56`) or an ISO date. */
  date?: string | null;
  /** The stock's display name; a trailing parenthetical is dropped. */
  film?: string | null;
  shutterS?: number | null;
  aperture?: number | null;
  iso?: number | null;
  /** A user line or template; empty builds from the selected fields. */
  custom?: string | null;
}

export type InstantDateStyle = 'space' | 'dash' | 'dot';

export const INSTANT_DATE_STYLES: { id: InstantDateStyle; label: { en: string; zh: string } }[] = [
  { id: 'space', label: { en: '2026 11 28', zh: '2026 11 28' } },
  { id: 'dash', label: { en: '2026-11-28', zh: '2026-11-28' } },
  { id: 'dot', label: { en: '2026.11.28', zh: '2026.11.28' } },
];

/** What the auto caption includes. Absent means "on". */
export interface InstantCaptionOptions {
  date?: boolean;
  film?: boolean;
  shutter?: boolean;
  aperture?: boolean;
  iso?: boolean;
  dateStyle?: InstantDateStyle;
}

export const INSTANT_CAPTION_TOKENS = ['date', 'film', 'shutter', 'aperture', 'iso'] as const;

const MAX_CAPTION_LINES = 4;
/** The host's `instant_frame.caption` is capped at 200 bytes. */
export const MAX_CAPTION_BYTES = 200;
const MAX_LINE_CHARS = 80;

export function instantCaptionBytes(text: string): number {
  return new TextEncoder().encode(text).length;
}

/** Chinese text uses the bundled brush face; ASCII keeps Patrick Hand. */
export function instantCaptionFontCss(text: string): string {
  return /\P{ASCII}/u.test(text)
    ? '"Ma Shan Zheng", "Patrick Hand", "Segoe Script", cursive'
    : '"Patrick Hand", "Segoe Script", cursive';
}

/** "2026:11:30 12:34:56" / "2026-11-30T12:34:56" -> the chosen date style. */
export function formatInstantDate(value: string | null | undefined, style: InstantDateStyle = 'space'): string {
  const m = /^(\d{4})[-:](\d{2})[-:](\d{2})/.exec((value ?? '').trim());
  if (!m) return '';
  if (style === 'dash') return `${m[1]}-${m[2]}-${m[3]}`;
  if (style === 'dot') return `${m[1]}.${m[2]}.${m[3]}`;
  return `${m[1]} ${m[2]} ${m[3]}`;
}

function shutterText(s: number | null | undefined): string {
  if (!s || !Number.isFinite(s) || s <= 0) return '';
  return s >= 1 ? `${Number(s.toFixed(1))}s` : `1/${Math.round(1 / s)}`;
}

function apertureText(a: number | null | undefined): string {
  return a && Number.isFinite(a) ? `f/${Number(a.toFixed(1))}` : '';
}

function isoText(iso: number | null | undefined): string {
  return iso && Number.isFinite(iso) ? `ISO ${Math.round(iso)}` : '';
}

function filmText(film: string | null | undefined): string {
  // A catalogue qualifier ("(estimated)", "(mini emulsion)", "(600
  // emulsion)") is metadata, not something a photographer writes on the print.
  return (film ?? '').replace(/\s*\([^)]*\)\s*$/i, '').trim();
}

/**
 * The host's caption is at most four lines, 80 characters each, 200 bytes.
 * Normalise anything typed or templated to that envelope before it reaches
 * either the canvas or the wire.
 */
function captionLines(text: string): string[] {
  const out: string[] = [];
  for (const raw of text.replace(/\r\n?/g, '\n').split('\n')) {
    if (out.length >= MAX_CAPTION_LINES) break;
    // Control bytes would be written as boxes; keep the printable text and
    // collapse the spaces a template leaves behind.
    const cleaned = raw.replace(/\p{Cc}/gu, '').replace(/[ \t]+/g, ' ').trim();
    const line = Array.from(cleaned).slice(0, MAX_LINE_CHARS).join('');
    if (!line) continue;
    let piece = line;
    if (instantCaptionBytes([...out, piece].join('\n')) > MAX_CAPTION_BYTES) {
      // A Chinese character costs three bytes: fit as many as the byte budget
      // allows instead of dropping the whole line.
      piece = '';
      for (const character of Array.from(line)) {
        if (instantCaptionBytes([...out, piece + character].join('\n')) > MAX_CAPTION_BYTES) break;
        piece += character;
      }
      if (!piece) break;
    }
    out.push(piece);
  }
  return out;
}

/**
 * The handwritten foot of the card. With `custom` empty, the selected fields
 * make one or two lines (date, then film and exposure). With `custom` set, it
 * is the copy: `{date}`, `{film}`, `{shutter}`, `{aperture}` and `{iso}` are
 * replaced by the live values, and a custom string without tokens is used
 * literally. The host bundles a CJK face for Chinese; both ends share the
 * four-line, 200-byte envelope above.
 */
export function buildInstantCaption(src: CaptionSource, options: InstantCaptionOptions = {}): string {
  const values: Record<(typeof INSTANT_CAPTION_TOKENS)[number], string> = {
    date: formatInstantDate(src.date, options.dateStyle ?? 'space'),
    film: filmText(src.film),
    shutter: shutterText(src.shutterS),
    aperture: apertureText(src.aperture),
    iso: isoText(src.iso),
  };
  const custom = (src.custom ?? '').replace(/\r\n?/g, '\n').trim();
  if (custom) {
    const filled = custom.replace(/\{(date|film|shutter|aperture|iso)\}/g, (_, key: keyof typeof values) => values[key]);
    return captionLines(filled).join('\n');
  }

  const on = (flag: boolean | undefined) => flag !== false;
  const lines: string[] = [];
  if (on(options.date) && values.date) lines.push(values.date);

  const second = [
    on(options.film) ? values.film : '',
    on(options.shutter) ? values.shutter : '',
    on(options.aperture) ? values.aperture : '',
    on(options.iso) ? values.iso : '',
  ].filter(Boolean).join('  ');
  if (second) lines.push(second);
  return captionLines(lines.join('\n')).join('\n');
}
