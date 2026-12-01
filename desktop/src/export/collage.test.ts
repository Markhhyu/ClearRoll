import { describe, expect, it } from 'vitest';
import { collageGeometry, collageHitTest, collageLayout, defaultTransforms, type CollageImage } from './collage';

const inside = (slot: { x: number; y: number; width: number; height: number }) =>
  slot.x >= 0 && slot.y >= 0 && slot.x + slot.width <= 1.001 && slot.y + slot.height <= 1.001;

describe('collage layout', () => {
  it('grids two, four and nine prints without overlap', () => {
    for (const count of [2, 4, 9]) {
      const slots = collageLayout(count, 'grid');
      expect(slots).toHaveLength(count);
      for (const slot of slots) expect(inside(slot)).toBe(true);
      for (let i = 0; i < slots.length; i++) {
        for (let j = i + 1; j < slots.length; j++) {
          const a = slots[i]!, b = slots[j]!;
          const overlap = a.x < b.x + b.width && b.x < a.x + a.width && a.y < b.y + b.height && b.y < a.y + a.height;
          expect(overlap).toBe(false);
        }
      }
    }
  });

  it('stacks a vertical strip', () => {
    const slots = collageLayout(3, 'strip');
    expect(slots).toHaveLength(3);
    for (const slot of slots) expect(inside(slot)).toBe(true);
    expect(slots[1]!.y).toBeGreaterThan(slots[0]!.y);
    expect(slots[2]!.y).toBeGreaterThan(slots[1]!.y);
    expect(slots.every((slot) => slot.rotation === 0)).toBe(true);
  });

  it('tilts the scrapbook prints and never repeats a slot', () => {
    const slots = collageLayout(4, 'scrapbook');
    expect(slots).toHaveLength(4);
    expect(slots.some((slot) => slot.rotation !== 0)).toBe(true);
    expect(new Set(slots.map((slot) => `${slot.x},${slot.y}`)).size).toBe(4);
    for (const slot of slots) expect(inside(slot)).toBe(true);
  });

  it('returns nothing for an empty selection', () => {
    expect(collageLayout(0, 'grid')).toEqual([]);
  });

  it('starts every print at its slot centre and finds it again', () => {
    const images: CollageImage[] = [{ width: 800, height: 1000, source: {} as CanvasImageSource, instant: true }];
    const transforms = defaultTransforms(1, 'grid');
    const [slot] = collageLayout(1, 'grid');
    expect(transforms[0]!.x).toBeCloseTo(slot!.x + slot!.width / 2);
    expect(collageHitTest(transforms[0]!.x * 2400, transforms[0]!.y * 3000, images, 'grid', transforms, 2400, 3000)).toBe(0);
    expect(collageHitTest(0, 0, images, 'grid', transforms, 2400, 3000)).toBeNull();
    expect(collageGeometry(images, 'grid', transforms, 2400, 3000)[0]!.width).toBeGreaterThan(0);
  });

  it('moves the hit area with the print', () => {
    const images: CollageImage[] = [{ width: 800, height: 1000, source: {} as CanvasImageSource, instant: true }];
    const transforms = defaultTransforms(2, 'grid');
    transforms[0] = { ...transforms[0]!, x: 0.2, y: 0.2, scale: 1.4, rotation: 12 };
    expect(collageHitTest(0.2 * 2400, 0.2 * 3000, images, 'grid', transforms, 2400, 3000)).toBe(0);
    expect(collageGeometry(images, 'grid', transforms, 2400, 3000)[0]!.rotation).toBe(12);
  });
});
