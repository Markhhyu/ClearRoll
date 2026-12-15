import { describe, expect, it } from 'vitest';
import { ADJUSTMENTS_DEFAULT as base } from './adjustments';
import { createLocalAdjustment, decodeLocalAdjustments, LOCAL_MAX_LAYERS } from './localAdjust';
import { faceBox, portraitLayers, portraitMeter, portraitRecipe, withoutPortrait } from './portraitLight';

const face = { x: 50, y: 50, width: 40 };
const names = ['Fill', 'Side', 'Window'];
function scene(left = 70, right = 152, bg = 244) {
  const width = 200, height = 120;
  const data = new Uint8Array(width * height * 4);
  for (let y = 0; y < height; y++) for (let x = 0; x < width; x++) {
    const v = Math.abs(x - 100) > 30 || Math.abs(y - 60) > 34 ? bg : x < 100 ? left : right;
    data.set([v + 7, v, v - 6, 255], 4 * (y * width + x));
  }
  return { width, height, data, colorSpace: 'srgb' };
}

describe('portrait lighting', () => {
  it('meters the displayed face, fills the shadow side and protects distant highlights', () => {
    const { layers, meter } = portraitRecipe(base, scene(), face, names);
    expect(layers.map(l => l.name)).toEqual(names);
    expect(meter.left).toBeLessThan(meter.right);
    expect(layers[1]!.cx).toBeLessThan(.5);
    expect(layers[2]!.invert).toBe(true);
    expect(layers[2]!.highlights).toBeLessThan(0);
    expect(layers[2]!.lumaLow).toBeGreaterThan(.65);
    expect(portraitRecipe(base, scene(152, 70), { ...face, window: 'keep' }, names).layers[1]!.cx).toBeGreaterThan(.5);
    expect(portraitRecipe(base, scene(), { ...face, window: 'keep' }, names).layers).toHaveLength(2);
  });
  it('preserves bright faces and neutral shadow detail', () => {
    const { layers, meter } = portraitRecipe(base, scene(248, 248, 140), face, names);
    expect(layers).toHaveLength(1);
    expect(meter.clipped).toBe(1);
    expect(layers[0]!.exposure).toBe(0);
    expect(layers[0]!.shadows).toBe(0);
    expect(layers[0]!.highlights).toBeLessThan(0);
  });
  it('strength scales legacy PV1 sliders and PV2 opacity separately', () => {
    const p = { ...face, amount: 50 };
    const old = portraitRecipe(base, scene(), p, names, false).layers;
    const modern = portraitRecipe(base, scene(), p, names).layers;
    expect(old[0]!.opacity).toBeUndefined();
    expect(old[0]!.lumaHigh).toBeUndefined();
    expect(old[0]!.exposure).toBeCloseTo(modern[0]!.exposure / 2);
    expect(modern[0]!.opacity).toBe(.5);
  });
  it('replaces only its own layers after sidecar decode, without touching the base grade', () => {
    const original = { ...base, exposure: .36, local: [createLocalAdjustment('brush')] };
    const { next } = portraitRecipe(original, scene(), face, names);
    const decoded = { ...next, local: decodeLocalAdjustments(next.local) };
    expect(portraitLayers(decoded)).toHaveLength(3);
    const second = portraitRecipe(decoded, scene(125, 125, 110), face, names);
    expect(second.next.local).toHaveLength(2);
    // Brush decoding normalizes absent strokes to an empty list.
    expect(withoutPortrait(next)).toEqual(original);
    expect(second.next.local![0]).toBe(decoded.local[0]);
    expect(withoutPortrait(second.next)).toEqual({ ...original, local: decodeLocalAdjustments(original.local) });
    expect(original.local).toHaveLength(1);
  });
  it('uses short-edge percentages in both orientations and refuses invalid samples or a full stack', () => {
    expect(faceBox({ width: 200, height: 100 }, face)).toMatchObject({ rx: .1, ry: .26 });
    expect(faceBox({ width: 100, height: 200 }, face)).toMatchObject({ rx: .2, ry: .13 });
    expect(() => portraitMeter(scene(), { ...face, x: 0 })).toThrow();
    expect(() => portraitMeter({ ...scene(), format: 'rgba16' }, face)).toThrow();
    const local = Array.from({ length: LOCAL_MAX_LAYERS }, () => createLocalAdjustment('radial'));
    expect(() => portraitRecipe({ ...base, local }, scene(), face, names)).toThrow('portrait.full');
  });
});
