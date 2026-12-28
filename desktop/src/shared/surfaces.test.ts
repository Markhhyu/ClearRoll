// Trap 33: give the frame a crop *and* a quarter turn, read every surface,
// compare with the canvas.

import { filePixels } from '../export/exporter';
import { ADJUSTMENTS_DEFAULT, SRGB_MID_GREY } from './adjustments';
import { describe, expect, it, vi } from 'vitest';
import type { HelloResult } from './protocol';
import { GEOMETRY_DEFAULT, type Geometry, outputSize, shaderMap, sourcePoint, uniform } from './geometry';
import { resampleOutput, thumbnailGeometryPlan } from './surfaces';

const image = { width: 60, height: 40 };
const g: Geometry = { ...GEOMETRY_DEFAULT, crop: { x: 0.2, y: 0.1, width: 0.5, height: 0.6 }, angle: 7, quarterTurns: 1, flipH: true };

/** A source whose every pixel says where it is (r = x, g = y). */
function coordinateImage(): Uint8Array {
  const px = new Uint8Array(image.width * image.height * 4);
  for (let y = 0; y < image.height; y++)
    for (let x = 0; x < image.width; x++) {
      const i = (y * image.width + x) * 4;
      px[i] = x * 4;
      px[i + 1] = y * 6;
      px[i + 2] = 0;
      px[i + 3] = 255;
    }
  return px;
}

describe('every surface shows the canvas frame', () => {
  it('a trial comparison requests the clicked region in the cropped, turned canvas grid', async () => {
    const { trialPoint, trialRegion } = await import('../panels/trialDetail');
    const out = outputSize(g, image);
    expect(out).toEqual({ width: 24, height: 30 }); // 60 × .5 by 40 × .6, then a quarter turn
    const rect = { left: 23, top: 44, width: 192, height: 240 };
    const point = trialPoint(rect, 167, 104)!;
    expect(point).toEqual({ x: .75, y: .25 });
    const tile = trialRegion(g, image, { width: 6, height: 7 }, point);
    expect(tile).toEqual({ x: 15, y: 4, width: 6, height: 7 });
    const pixels = resampleOutput(coordinateImage(), image, g, out.width, out.height, n => new Float32Array(n));
    const u = uniform(g, image);
    for (const [x, y] of [[tile.x, tile.y], [tile.x + tile.width - 1, tile.y + tile.height - 1]] as const) {
      const p = shaderMap(u, { x: (x + .5) / out.width, y: (y + .5) / out.height });
      const i = 4 * (y * out.width + x);
      expect(pixels[i]! / 4).toBeCloseTo(p.x * image.width - .5, 0);
      expect(pixels[i + 1]! / 6).toBeCloseTo(p.y * image.height - .5, 0);
    }
  });

  it('the exported pixels are the canvas map (shader) sampled', () => {
    const out = outputSize(g, image);
    const px = resampleOutput(coordinateImage(), image, g, out.width, out.height, (n) => new Float32Array(n));
    const u = uniform(g, image);
    for (const [x, y] of [
      [1, 1],
      [out.width - 2, 3],
      [5, out.height - 2],
    ] as const) {
      const s = shaderMap(u, { x: (x + 0.5) / out.width, y: (y + 0.5) / out.height });
      const i = (y * out.width + x) * 4;
      expect(px[i]! / 4).toBeCloseTo(s.x * image.width - 0.5, 0);
      expect(px[i + 1]! / 6).toBeCloseTo(s.y * image.height - 0.5, 0);
    }
  });

  it('pins the committed crop and quarter turn without applying geometry twice', async () => {
    const { referenceImage } = await import('../state/photoFlow');
    const out = outputSize(g, image);
    const data = resampleOutput(coordinateImage(), image, g, out.width, out.height, n => new Uint8Array(n));
    const frame = { ...out, data, processedGeometry: g, colorSpace: 'Display P3', tier: 'full' as const, reprinted: false, ms: 3 };
    const preview = referenceImage(frame);
    expect(preview).toEqual({ ...out, data, colorSpace: frame.colorSpace });
    expect(preview.data).not.toBe(frame.data);
  });

  it('the live grade A/B preview keeps the canvas crop and quarter turn', async () => {
    const { hostPort } = await import('../ports/host');
    const { sessionStore, previewLiveGrade } = await import('../state/session');
    const initial = sessionStore.getState();
    const preview = vi.spyOn(hostPort(), 'renderView').mockRejectedValue(new Error('captured'));
    try {
      sessionStore.setState({
        selection: '/photo.jpg', engineSession: 'test',
        hello: { methods: ['render_view'], process_versions: [1, 2] } as HelloResult,
        sidecar: { ...initial.sidecar, noFilm: true, geometry: g },
      });
      await expect(previewLiveGrade(ADJUSTMENTS_DEFAULT)).rejects.toThrow('captured');
      const options = preview.mock.calls[0]![2];
      expect(options.geometry).toEqual(g);
      expect(options.source_geometry).toEqual(GEOMETRY_DEFAULT);
      expect(options.cache_display_frame).toBe(false);
      expect(outputSize(options.geometry, image)).toEqual(outputSize(g, image));
    } finally {
      preview.mockRestore();
      sessionStore.setState(initial, true);
    }
  });

  it('the filmstrip outlines exactly the canvas output', () => {
    const plan = thumbnailGeometryPlan(g, image, 100);
    expect(plan.cropPolygon).not.toBeNull();
    // Invert the image transform: cell px → image px → normalised source.
    const [a, b, c, d, e, f] = plan.imageTransform;
    const det = a * d - b * c;
    const toSource = (p: { x: number; y: number }) => {
      const x = p.x - e;
      const y = p.y - f;
      return { x: (d * x - c * y) / det / image.width, y: (-b * x + a * y) / det / image.height };
    };
    const outline = plan.cropPolygon!.map(toSource);
    const canvasCorners = [
      { x: 0, y: 0 },
      { x: 1, y: 0 },
      { x: 1, y: 1 },
      { x: 0, y: 1 },
    ].map((p) => sourcePoint(g, p, image));
    for (const cc of canvasCorners) {
      const hit = outline.some((o) => Math.abs(o.x - cc.x) < 1e-9 && Math.abs(o.y - cc.y) < 1e-9);
      expect(hit).toBe(true);
    }
    // And the strip shows the photograph turned, as the canvas does.
    expect(plan.width).toBeLessThan(plan.height);
  });
});


it('neutral full-size file pixels preserve RGB codes and own their memory', () => {
  const src = new Uint16Array([0, 1, 65535, 0, 32767, 32768, 128, 7]);
  const out = filePixels(src, { width: 2, height: 1 }, GEOMETRY_DEFAULT, ADJUSTMENTS_DEFAULT, { width: 2, height: 1 }, SRGB_MID_GREY);
  expect(Array.from(out)).toEqual([0, 1, 65535, 65535, 32767, 32768, 128, 65535]);
  out[0] = 123;
  expect(src[0]).toBe(0);
});
