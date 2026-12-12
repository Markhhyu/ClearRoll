// A WebKit snapshot should show three equal swatches: CSS sRGB, the
// navigator's tagged P3 pixels and the explicitly converted sRGB control.
// D65 reference from src/image/colorSpace.test.ts. A missing conversion
// differs by 10 codes and a second conversion also falls outside tolerance.
import { paintOutput, resolveDisplaySpace } from '../../src/image/colorSpace.ts';
import { GLRenderer } from '../../src/canvas/glRenderer.ts';
import { GEOMETRY_DEFAULT } from '../../src/shared/geometry.ts';
import { ADJUSTMENTS_DEFAULT } from '../../src/shared/adjustments.ts';

const srgb = [190, 117, 72, 255];
const p3 = [180, 120, 80, 255];
const size = 64;

function swatch() {
  const canvas = globalThis.document.createElement('canvas');
  canvas.width = canvas.height = size;
  globalThis.document.body.append(canvas);
  return canvas;
}

function image(colorSpace, pixel) {
  const data = new Uint8Array(size * size * 4);
  for (let i = 0; i < data.length; i += 4) data.set(pixel, i);
  return { width: size, height: size, data, format: 'rgba8', colorSpace };
}

function checkRenderer(source) {
  const canvas = swatch();
  const gl = canvas.getContext('webgl2', {
    antialias: false, premultipliedAlpha: false, preserveDrawingBuffer: true,
  });
  if (!gl) {
    canvas.remove();
    return { skipped: 'WebGL2 unavailable' };
  }
  const renderer = new GLRenderer(canvas);
  renderer.setImage({ ...source, processedGeometry: GEOMETRY_DEFAULT });
  const state = {
    viewport: canvas, offset: { x: 0, y: 0 }, outSize: canvas, sourceSize: source,
    display: GEOMETRY_DEFAULT, editingCrop: null, adjustments: ADJUSTMENTS_DEFAULT,
    compare: 0, split: 0.5, surround: 0.18,
  };
  const results = [];
  const supported = renderer.supportsP3();
  for (const request of ['srgb', 'display-p3', 'srgb']) {
    const space = renderer.setDisplaySpace(resolveDisplaySpace(request, supported, false));
    const output = renderer.renderOutput(state, 1, 1);
    const expected = space === 'display-p3' ? p3 : srgb;
    if (!output || gl.getError() !== gl.NO_ERROR ||
        expected.some((value, i) => Math.abs(value - output[i]) > 2)) {
      throw new Error(`Unexpected ${space} renderer output: ${output}`);
    }
    results.push({ space, pixel: [...output] });
  }
  renderer.draw(state);
  return results;
}

try {
  const source = image('Display P3', p3);
  const tagged = swatch();
  if (!paintOutput(tagged, source) || !paintOutput(swatch(), image('sRGB', srgb))) {
    throw new Error('2D context unavailable');
  }
  const renderer = checkRenderer(source);
  const tag = tagged.getContext('2d').getContextAttributes?.().colorSpace ?? 'unknown';
  globalThis.requestAnimationFrame(() => globalThis.requestAnimationFrame(() => {
    globalThis.document.title = JSON.stringify({ renderer, tag });
  }));
} catch (error) {
  globalThis.document.title = JSON.stringify({ error: String(error) });
}
