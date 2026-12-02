import { describe, expect, it } from 'vitest';
import { GEOMETRY_DEFAULT } from '@shared/geometry';
import { instantPaperStyle } from '@shared/instantFrame';
import { cardStrips, computeLayout } from './layout';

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
