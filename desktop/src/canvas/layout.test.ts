import { describe, expect, it } from 'vitest';
import { GEOMETRY_DEFAULT } from '@shared/geometry';
import { instantPaperStyle } from '@shared/instantFrame';
import { alignLayoutToTexture, cardStrips, computeLayout } from './layout';

const VIEW = { fit: true, zoom: 1, cx: 0.5, cy: 0.5 };

describe('canvas layout with an instant card', () => {
  it('keeps the plain fit when no card is drawn', () => {
    const l = computeLayout({ width: 1000, height: 800 }, { width: 1000, height: 1000 }, GEOMETRY_DEFAULT, false, VIEW, 0);
    expect(l.fitZoom).toBeCloseTo(0.8);
    expect(l.offset.x).toBeCloseTo(100);
    expect(l.offset.y).toBeCloseTo(0);
    expect(l.card).toBeNull();
  });

  it('fits and centres the whole 600 card, foot included', () => {
    const l = computeLayout({ width: 1000, height: 800 }, { width: 1000, height: 1000 }, GEOMETRY_DEFAULT, false, VIEW, 0, 'polaroid600');
    expect(l.card).not.toBeNull();
    const card = l.card!;
    // 1000 px image: side 4.5/79, foot 23.5/79, both scaled by the fit zoom.
    expect(card.margins.top).toBeCloseTo((4.5 / 79) * 1000 * l.zoom, 4);
    expect(card.height).toBeCloseTo(800, 4);
    expect(card.x + card.width / 2).toBeCloseTo(500, 4);
    expect(card.y).toBeCloseTo(0, 4);
    // The picture sits inside the card, not under its paper.
    expect(l.offset.x).toBeCloseTo(card.x + card.margins.left, 6);
    expect(l.offset.y).toBeCloseTo(card.y + card.margins.top, 6);
    expect(l.offset.y + l.outSize.height + card.margins.bottom).toBeCloseTo(card.y + card.height, 6);
  });

  it('uses the short side, so a landscape keeps the same border weight', () => {
    const square = computeLayout({ width: 1000, height: 1000 }, { width: 1000, height: 1000 }, GEOMETRY_DEFAULT, false, VIEW, 0, 'polaroid600');
    const landscape = computeLayout({ width: 1000, height: 1000 }, { width: 1500, height: 1000 }, GEOMETRY_DEFAULT, false, VIEW, 0, 'polaroid600');
    expect(landscape.card!.margins.top / landscape.zoom).toBeCloseTo(square.card!.margins.top / square.zoom, 6);
  });

  it('splits the card into four strips that do not overlap the picture', () => {
    const l = computeLayout({ width: 1000, height: 800 }, { width: 1000, height: 1000 }, GEOMETRY_DEFAULT, false, VIEW, 0, 'polaroid600');
    const image = { x: l.offset.x, y: l.offset.y, width: l.outSize.width, height: l.outSize.height };
    const strips = cardStrips(l.card!, image);
    const area = strips.reduce((sum, s) => sum + s.width * s.height, 0);
    const card = l.card!;
    expect(area).toBeCloseTo(card.width * card.height - image.width * image.height, 4);
    const top = strips.find((s) => s.key === 'top')!;
    expect(top.y + top.height).toBeCloseTo(image.y, 6);
    const bottom = strips.find((s) => s.key === 'bottom')!;
    expect(bottom.y).toBeCloseTo(image.y + image.height, 6);
    const left = strips.find((s) => s.key === 'left')!;
    expect(left.x + left.width).toBeCloseTo(image.x, 6);
  });

  it('still scales margins when zoomed in, and leaves the picture where the view put it', () => {
    const l = computeLayout({ width: 1000, height: 800 }, { width: 1000, height: 1000 }, GEOMETRY_DEFAULT, false,
      { fit: false, zoom: 0.5, cx: 0.5, cy: 0.5 }, 0, 'instax_mini');
    expect(l.zoom).toBe(0.5);
    expect(l.outSize).toEqual({ width: 500, height: 500 });
    expect(l.card!.margins.left).toBeCloseTo(0.5 * 1000 * (12 / 46), 6);
    expect(l.offset.x).toBeCloseTo(250, 6);
    expect(l.offset.y).toBeCloseTo(150, 6);
  });

  it('carries the chosen paper border and its base colour', () => {
    const l = computeLayout({ width: 1000, height: 800 }, { width: 1000, height: 1000 }, GEOMETRY_DEFAULT, false, VIEW, 0,
      'polaroid600', instantPaperStyle('black'));
    expect(l.card!.style.id).toBe('black');
    expect(l.card!.paper).toBe('rgb(24, 24, 26)');
    const auto = computeLayout({ width: 1000, height: 800 }, { width: 1000, height: 1000 }, GEOMETRY_DEFAULT, false, VIEW, 0,
      'instax_mini', instantPaperStyle('auto'));
    expect(auto.card!.paper).toBe('rgb(250, 250, 249)');
  });
});

describe('one texture pixel per canvas device pixel', () => {
  const native = { width: 7028, height: 4688 };
  const viewport = { width: 1501, height: 901 };
  const view = { fit: false, zoom: 0.5, cx: 0.5, cy: 0.5 };
  const texture = { width: 3514, height: 2344, processedGeometry: GEOMETRY_DEFAULT };
  // Mirrors the two pixel-center equations in spk_view_geometry and sample16.
  const lerpAt = (texel: number, sample: (i: number) => number) => {
    const lo = Math.floor(texel);
    const fraction = texel - lo;
    return sample(lo) * (1 - fraction) + sample(lo + 1) * fraction;
  };
  const nativeBars = (i: number) => Math.floor(i / 2) % 2;
  const halfTexture = (i: number) => lerpAt((i + 0.5) * 2 - 0.5, nativeBars);
  const canvasLinePair = (layout: ReturnType<typeof computeLayout>) => [111, 112].map((x) => {
    const uv = (x + 0.5 - layout.offset.x) / layout.outSize.width;
    return lerpAt(uv * texture.width - 0.5, halfTexture);
  });

  it('preserves full contrast at 50% on an odd-sized viewport', () => {
    const layout = computeLayout(viewport, native, GEOMETRY_DEFAULT, false, view, 0);
    expect(layout.offset).toEqual({ x: -1006.5, y: -721.5 });
    expect(canvasLinePair(layout)).toEqual([0.5, 0.5]);
    const aligned = alignLayoutToTexture(layout, texture);
    expect(aligned.outSize).toEqual({ width: 3514, height: 2344 });
    expect(aligned.offset).toEqual({ x: -1006, y: -721 });
    expect(canvasLinePair(aligned)).toEqual([1, 0]);
  });

  it('maps a host-sized fractional-zoom result one-to-one instead of filtering it again', () => {
    const layout = computeLayout(viewport, native, GEOMETRY_DEFAULT, false, { ...view, zoom: 0.7632 }, 0, 'instax_mini');
    const host = { ...texture, width: 5364, height: 3578 };
    const aligned = alignLayoutToTexture(layout, host);
    expect(layout.outSize.width).not.toBe(host.width);
    expect(aligned.outSize).toEqual({ width: host.width, height: host.height });
    expect(aligned.offset.x % 1 || 0).toBe(0);
    expect(aligned.offset.y % 1 || 0).toBe(0);
    expect(aligned.card!.width - aligned.card!.margins.left - aligned.card!.margins.right).toBeCloseTo(host.width);
  });

  it('leaves a scaled preview or stale geometry untouched', () => {
    const layout = computeLayout(viewport, native, GEOMETRY_DEFAULT, false, view, 0);
    const scaled = { ...texture, width: 2560, height: 1708 };
    const stale = { ...texture, processedGeometry: { ...GEOMETRY_DEFAULT, quarterTurns: 1 } };
    expect(alignLayoutToTexture(layout, scaled)).toBe(layout);
    expect(alignLayoutToTexture(layout, stale)).toBe(layout);
    expect(alignLayoutToTexture(layout, null)).toBe(layout);
  });

  it('moves an instant card and its strips together with the panned picture', () => {
    const layout = computeLayout(viewport, native, GEOMETRY_DEFAULT, false, { ...view, cx: 0.44, cy: 0.62 }, 0, 'instax_mini');
    const aligned = alignLayoutToTexture(layout, texture);
    const image = { ...aligned.offset, ...aligned.outSize };
    const strips = cardStrips(aligned.card!, image);
    expect(aligned.offset.x).toBe(Math.round(layout.offset.x));
    expect(aligned.offset.y).toBe(Math.round(layout.offset.y));
    expect(aligned.offset.x).toBeCloseTo(aligned.card!.x + aligned.card!.margins.left, 8);
    expect(aligned.offset.y).toBeCloseTo(aligned.card!.y + aligned.card!.margins.top, 8);
    expect(strips.find((s) => s.key === 'top')!.y + strips.find((s) => s.key === 'top')!.height).toBeCloseTo(aligned.offset.y, 8);
  });
});
