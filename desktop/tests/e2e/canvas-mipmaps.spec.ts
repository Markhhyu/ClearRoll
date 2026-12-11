import { expect, test } from '@playwright/test';

test('keeps 4× canvas minification stable across stripe phases and compare modes', async ({ page }) => {
  await page.goto('/');
  const measured = await page.evaluate(async () => {
    const rendererPath = '/src/canvas/glRenderer.ts';
    const geometryPath = '/src/shared/geometry.ts';
    const adjustmentsPath = '/src/shared/adjustments.ts';
    const { GLRenderer } = await import(rendererPath);
    const { GEOMETRY_DEFAULT } = await import(geometryPath);
    const { ADJUSTMENTS_DEFAULT } = await import(adjustmentsPath);

    const canvas = document.createElement('canvas');
    canvas.width = 32;
    canvas.height = 8;
    const gl = canvas.getContext('webgl2', { preserveDrawingBuffer: true })!;
    Object.defineProperty(gl, 'drawingBufferStorage', { value: undefined });
    const renderer = new GLRenderer(canvas);
    const sample = (width: number, height: number, compare: 0 | 2 = 0) => {
      renderer.draw({
        viewport: { width: 32, height: 8 }, offset: { x: 0, y: 0 },
        outSize: { width: 32, height: 8 }, sourceSize: { width, height },
        display: GEOMETRY_DEFAULT, editingCrop: null, adjustments: ADJUSTMENTS_DEFAULT,
        compare, split: 0.5, surround: 0.18,
      });
      const out = new Uint8Array(32 * 4);
      gl.readPixels(0, 4, 32, 1, gl.RGBA, gl.UNSIGNED_BYTE, out);
      return Array.from(out.filter((_, i) => i % 4 === 0));
    };
    const strips = (width: number, height: number, phase: number, wide: boolean) => {
      const data = wide ? new Uint16Array(width * height * 4) : new Uint8Array(width * height * 4);
      const white = wide ? 65535 : 255;
      for (let i = 0; i < width * height; i++) {
        const index = i * 4;
        data[index] = data[index + 1] = data[index + 2] = (i % width + phase) % 4 === 0 ? white : 0;
        data[index + 3] = white;
      }
      return { width, height, data: new Uint8Array(data.buffer), format: wide ? 'rgba16' as const : 'rgba8' as const,
        colorSpace: 'sRGB' as const, processedGeometry: GEOMETRY_DEFAULT };
    };
    const fit8: number[][] = [], fit16: number[][] = [];
    for (let phase = 0; phase < 4; phase++) {
      renderer.setImage(strips(128, 32, phase, false));
      renderer.setOriginal(strips(128, 32, phase, true));
      fit8.push(sample(128, 32));
      fit16.push(sample(128, 32, 2));
    }
    renderer.setImage(strips(32, 8, 0, true));
    const native = sample(32, 8);
    const error = gl.getError();
    renderer.destroy();
    return { fit8, fit16, native, error };
  });

  expect(measured.error).toBe(0);
  for (const value of [...measured.fit8, ...measured.fit16].flat()) expect(Math.abs(value - 64)).toBeLessThanOrEqual(1);
  expect(measured.native).toEqual(Array.from({ length: 32 }, (_, x) => x % 4 === 0 ? 255 : 0));
});
