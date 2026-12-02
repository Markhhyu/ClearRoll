// layout.ts -- where the picture sits on the canvas.
//
// Kept out of Canvas.tsx so the geometry (including the instant-print card)
// is a pure function that tests can drive without a WebGL context.

import { GEOMETRY_DEFAULT, outputSize, type Geometry } from '@shared/geometry';
import {
  cardMargins,
  DEFAULT_INSTANT_PAPER,
  instantPaperBase,
  instantPaperStyle,
  rgbCss,
  type CardMargins,
  type InstantFrameFamily,
  type InstantPaperStyle,
} from '@shared/instantFrame';

export interface Layout {
  viewport: { width: number; height: number };
  offset: { x: number; y: number };
  outSize: { width: number; height: number };
  out: { width: number; height: number };
  zoom: number;
  fitZoom: number;
  display: Geometry;
  native: { width: number; height: number };
  /** Device-pixel card around the picture, when the film is an instant stock. */
  card: CardLayout | null;
}

export interface CardLayout {
  family: InstantFrameFamily;
  /** The border the card wears; `auto` is the stock's own paper. */
  style: InstantPaperStyle;
  /** The unpainted paper colour, for the development veil. */
  paper: string;
  /** The whole card, in the same device pixels as `offset`. */
  x: number;
  y: number;
  width: number;
  height: number;
  margins: CardMargins;
}

export function displayGeometry(g: Geometry, cropping: boolean): Geometry {
  return cropping ? { ...GEOMETRY_DEFAULT, quarterTurns: g.quarterTurns, flipH: g.flipH, flipV: g.flipV } : g;
}

const NO_CARD: CardMargins = { left: 0, top: 0, right: 0, bottom: 0 };

export function computeLayout(
  viewport: { width: number; height: number },
  native: { width: number; height: number },
  g: Geometry,
  cropping: boolean,
  view: { fit: boolean; zoom: number; cx: number; cy: number },
  margin: number,
  cardFamily: InstantFrameFamily | null = null,
  paperStyle: InstantPaperStyle = instantPaperStyle(DEFAULT_INSTANT_PAPER),
): Layout {
  const display = displayGeometry(g, cropping);
  const out = outputSize(display, native);
  const base = cardFamily ? cardMargins(out.width, out.height, cardFamily) : NO_CARD;
  const cardWidth = out.width + base.left + base.right;
  const cardHeight = out.height + base.top + base.bottom;
  // The card's margins scale linearly with the image, so one ratio gives the
  // exact fit for both axes.
  const fitZoom = Math.max(
    0,
    Math.min((viewport.width - 2 * margin) / cardWidth, (viewport.height - 2 * margin) / cardHeight),
  );
  const zoom = view.fit || cropping ? fitZoom : view.zoom;
  const outSize = { width: out.width * zoom, height: out.height * zoom };
  const margins: CardMargins = {
    left: base.left * zoom,
    top: base.top * zoom,
    right: base.right * zoom,
    bottom: base.bottom * zoom,
  };

  let ox: number;
  let oy: number;
  if (view.fit || cropping) {
    // Centre the card, not the picture: the Polaroid foot is part of the print.
    ox = (viewport.width - (outSize.width + margins.left + margins.right)) / 2 + margins.left;
    oy = (viewport.height - (outSize.height + margins.top + margins.bottom)) / 2 + margins.top;
  } else {
    const cx = view.cx;
    const cy = view.cy;
    ox = viewport.width / 2 - cx * outSize.width;
    oy = viewport.height / 2 - cy * outSize.height;
    // Smaller than the canvas: centred on that axis.
    if (outSize.width <= viewport.width) ox = (viewport.width - outSize.width) / 2;
    if (outSize.height <= viewport.height) oy = (viewport.height - outSize.height) / 2;
  }

  const card: CardLayout | null = cardFamily
    ? {
      family: cardFamily,
      style: paperStyle,
      paper: rgbCss(instantPaperBase(paperStyle, cardFamily)),
      x: ox - margins.left,
      y: oy - margins.top,
      width: outSize.width + margins.left + margins.right,
      height: outSize.height + margins.top + margins.bottom,
      margins,
    }
    : null;

  return { viewport, offset: { x: ox, y: oy }, outSize, out, zoom, fitZoom, display, native, card };
}

export interface CardStrip {
  key: 'top' | 'right' | 'bottom' | 'left';
  x: number;
  y: number;
  width: number;
  height: number;
}

/** Four paper strips around the picture; they never overlap it. */
export function cardStrips(card: CardLayout, image: { x: number; y: number; width: number; height: number }): CardStrip[] {
  const m = card.margins;
  return [
    { key: 'top', x: card.x, y: card.y, width: card.width, height: m.top },
    { key: 'right', x: image.x + image.width, y: image.y, width: m.right, height: image.height },
    { key: 'bottom', x: card.x, y: image.y + image.height, width: card.width, height: m.bottom },
    { key: 'left', x: card.x, y: image.y, width: m.left, height: image.height },
  ];
}
