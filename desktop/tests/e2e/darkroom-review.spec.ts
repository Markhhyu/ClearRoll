/// <reference lib="es2025.float16" />
import { expect, test } from '@playwright/test';
import type { GpuCanvasContextLike, GpuNavigatorLike } from '../../src/canvas/webgpuTypes';

test('Lights Out cycles without moving zoom focus or changing the frame', async ({ page }) => {
  await page.goto('/?open=');
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 25_000 });
  const editor = page.getByTestId('editor');
  const canvas = page.getByTestId('canvas');
  const zoom = page.getByTestId('zoom-pill');

  for (const percentage of [100, 150, 200]) {
    const label = new RegExp(`\\b${percentage}\\s*%$`);
    await zoom.click();
    await page.getByRole('menuitem', { name: label }).click();
    await expect(zoom).toHaveText(label);
    await expect(zoom).toBeFocused();
    const bounds = await canvas.boundingBox();
    await page.keyboard.press('l');
    await expect(editor).toHaveAttribute('data-review-lights', 'dim');
    await page.keyboard.press('l');
    await expect(editor).toHaveAttribute('data-review-lights', 'off');
    expect(await canvas.boundingBox()).toEqual(bounds);
    await expect(zoom).toBeFocused();
    await expect(zoom).toHaveText(label);
    await page.keyboard.press('Escape');
    await expect(editor).toHaveAttribute('data-review-lights', 'on');
  }
});

test('clipping warnings change the presented canvas and stay out of typing', async ({ page }) => {
  await page.addInitScript(() => Object.defineProperty(navigator, 'gpu', { value: undefined }));
  await page.goto('/?open=');
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 25_000 });
  const canvas = page.locator('canvas.canvas-gl');
  const toggle = page.getByTestId('clipping-warnings');
  await page.evaluate(() => {
    const app = (window as unknown as {
      __spk: {
        sessionStore: {
          getState(): { imageVersion: number; sidecar: { geometry: unknown } };
          setState(value: { imageVersion: number; nativeSize: { width: number; height: number } }): void;
        };
        frameImages: { print: unknown };
      };
    }).__spk;
    const width = 48, height = 32;
    const pixels = new Uint8Array(width * height * 4);
    for (let y = 0; y < height; y++) {
      for (let x = 0; x < width; x++) {
        const code = x < 16 ? 0 : x < 32 ? 128 : 255;
        pixels.set([code, code, code, 255], (y * width + x) * 4);
      }
    }
    const state = app.sessionStore.getState();
    const nativeSize = { width, height };
    app.frameImages.print = { width, height, format: 'rgba8', colorSpace: 'sRGB', data: pixels,
      nativeSize, processedGeometry: state.sidecar.geometry };
    app.sessionStore.setState({ imageVersion: state.imageVersion + 1, nativeSize });
  });
  const sample = () => canvas.evaluate((el: HTMLCanvasElement) => {
    const gl = el.getContext('webgl2')!;
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    const floating = (gl as WebGL2RenderingContext & { drawingBufferFormat?: number }).drawingBufferFormat === gl.RGBA16F;
    const px = floating ? new Float32Array(4) : new Uint8Array(4);
    const width = Math.min(el.width, el.height * 1.5);
    return [1 / 6, 0.5, 5 / 6].map((x) => {
      gl.readPixels(Math.floor((el.width - width) / 2 + x * width), Math.floor(el.height / 2), 1, 1,
        gl.RGBA, floating ? gl.FLOAT : gl.UNSIGNED_BYTE, px);
      return Array.from(px.subarray(0, 3), (value) => floating ? Math.round(value * 255) : value);
    });
  });
  const normal = [[0, 0, 0], [128, 128, 128], [255, 255, 255]];
  await expect.poll(sample).toEqual(normal);
  await page.keyboard.press('j');
  await expect(toggle).toHaveAttribute('aria-pressed', 'true');
  await expect.poll(sample).toEqual([[31, 115, 255], [128, 128, 128], [255, 61, 41]]);
  await page.keyboard.press('j');
  await expect(toggle).toHaveAttribute('aria-pressed', 'false');
  await expect.poll(sample).toEqual(normal);

  await page.evaluate(() => {
    const input = document.createElement('input');
    input.id = 'review-typing-test';
    document.body.append(input);
    input.focus();
  });
  await page.keyboard.type('lj');
  await expect(page.locator('#review-typing-test')).toHaveValue('lj');
  await expect(toggle).toHaveAttribute('aria-pressed', 'false');
  await expect(page.getByTestId('editor')).toHaveAttribute('data-review-lights', 'on');
});

// ANGLE's SwiftShader setting covers WebGL only. Request Dawn's software
// adapter explicitly for this fixture on headless runners without a GPU.
const gpuTest = test.extend({
  launchOptions: async ({ launchOptions }, provide) => {
    const args = [...(launchOptions.args ?? []), '--enable-unsafe-webgpu', '--use-webgpu-adapter=swiftshader'];
    if (process.platform === 'linux') args.push('--enable-features=Vulkan', '--use-vulkan=swiftshader', '--disable-vulkan-surface');
    await provide({ ...launchOptions, args });
  },
});

gpuTest('WebGPU J warnings follow the packed HDR ceiling and keep SDR endpoints', async ({ page }) => {
  await page.goto('/');
  const samples = await page.evaluate(async () => {
    if (!globalThis.navigator.gpu) throw new Error('WebGPU is required');
    const load = (path: string) => import(path);
    const { WebGPURenderer } = await load('/src/canvas/webgpuRenderer.ts');
    const { GEOMETRY_DEFAULT } = await load('/src/shared/geometry.ts');
    const { ADJUSTMENTS_DEFAULT } = await load('/src/shared/adjustments.ts');
    const canvas = document.createElement('canvas');
    canvas.width = 8;
    canvas.height = 1;
    const renderer = await WebGPURenderer.create(canvas);
    if (!renderer) throw new Error('Missing WebGPU adapter');
    renderer.setHdr(true);
    if (renderer.hdrMode !== 'extended') {
      renderer.destroy();
      throw new Error('Missing extended WebGPU canvas');
    }
    const context = canvas.getContext('webgpu') as GpuCanvasContextLike | null;
    const config = context?.getConfiguration?.();
    if (!context || config?.format !== 'rgba16float') throw new Error('Missing HDR float canvas');
    const { device } = config;
    const { GPU_TEXTURE_USAGE, GPU_BUFFER_USAGE, GPU_MAP_MODE } = await load('/src/canvas/webgpuTypes.ts');
    // Read the float swapchain itself. A headless 2D canvas can return black
    // when importing an extended-range WebGPU frame on Linux.
    context.configure({ ...config, usage: GPU_TEXTURE_USAGE.RENDER_ATTACHMENT | GPU_TEXTURE_USAGE.COPY_SRC });
    const size = { width: 8, height: 1 };
    const texture = device.createTexture({
      size, format: 'rgba16uint', usage: GPU_TEXTURE_USAGE.COPY_DST | GPU_TEXTURE_USAGE.TEXTURE_BINDING,
    });
    // Inject the final draft codes to test the production sampler and warning
    // overlay independently of exposure, gamut mapping and the monitor.
    // 59794 = round(sRGB(4) * 65535 / 2). One code below must remain white.
    const codes = new Uint16Array([
      32768, 32768, 32768, 65535, 40000, 40000, 40000, 65535,
      59793, 59793, 59793, 65535, 59794, 40000, 40000, 65535,
      40000, 0, 40000, 65535, 40000, 0, 59794, 65535,
      1, 1, 1, 65535, 65535, 65535, 65535, 65535,
    ]);
    device.queue.writeTexture({ texture }, codes, { bytesPerRow: 64 }, { ...size, depthOrArrayLayers: 1 });
    const buffer = device.createBuffer({ size: 256, usage: GPU_BUFFER_USAGE.COPY_DST | GPU_BUFFER_USAGE.MAP_READ });
    const sample = async (extended: boolean, clippingWarnings: boolean) => {
      const ok = renderer.drawLinearPreview({
        viewport: size, outSize: size, sourceSize: size, offset: { x: 0, y: 0 },
        display: GEOMETRY_DEFAULT, editingCrop: null, compare: 0, split: 0.5,
        surround: 0, adjustments: ADJUSTMENTS_DEFAULT, clippingWarnings,
      }, { texture, display: 'srgb', extended, encode() {} }, ADJUSTMENTS_DEFAULT, GEOMETRY_DEFAULT);
      if (!ok) throw new Error('Draft refused');
      const encoder = device.createCommandEncoder();
      encoder.copyTextureToBuffer({ texture: context.getCurrentTexture() }, { buffer, bytesPerRow: 256 },
        { ...size, depthOrArrayLayers: 1 });
      device.queue.submit([encoder.finish()]);
      await buffer.mapAsync(GPU_MAP_MODE.READ);
      const pixels = new Float16Array(buffer.getMappedRange());
      const rgb = Array.from({ length: size.width }, (_, i) =>
        [0, 1, 2].map((channel) => Math.round(Math.min(1, pixels[4 * i + channel]!) * 255)));
      buffer.unmap();
      return rgb;
    };
    try {
      return { plain: await sample(true, false), hdr: await sample(true, true), sdr: await sample(false, true) };
    } finally {
      buffer.destroy();
      texture.destroy();
      renderer.destroy();
    }
  });
  const { plain, hdr, sdr } = samples;
  const white = [255, 255, 255], red = [255, 61, 41], blue = [31, 115, 255], magenta = [237, 56, 219];
  expect(plain[3]).toEqual(white);
  expect(hdr).toEqual([white, white, white, red, blue, magenta, [0, 0, 0], red]);
  expect(sdr[7]).toEqual(red);
  expect(sdr[4]).toEqual(blue);
  expect(sdr[3]).not.toEqual(red);
});

gpuTest('HDR meter matches the CPU reference across partial workgroups', async ({ page }) => {
  await page.goto('/');
  const results = await page.evaluate(async () => {
    const load = (path: string) => import(path);
    const { readHdrHighlights } = await load('/src/canvas/hdrHighlights.ts');
    const { draftHighlights } = await load('/src/canvas/linearPreview.ts');
    const { GPU_TEXTURE_USAGE } = await load('/src/canvas/webgpuTypes.ts');
    const adapter = await (navigator.gpu as GpuNavigatorLike).requestAdapter();
    if (!adapter) throw new Error('Missing software adapter');
    const device = await adapter.requestDevice();
    const size = { width: 35, height: 17, depthOrArrayLayers: 1 };
    const texture = device.createTexture({
      size, format: 'rgba16uint', usage: GPU_TEXTURE_USAGE.COPY_DST | GPU_TEXTURE_USAGE.TEXTURE_BINDING,
    });
    const codes = new Uint16Array(size.width * size.height * 4);
    for (let i = 3; i < codes.length; i += 4) codes[i] = 65535;
    const sample = async () => {
      device.queue.writeTexture({ texture }, codes, { bytesPerRow: size.width * 8 }, size);
      const expected = draftHighlights(new Uint8Array(codes.buffer));
      return { expected, measured: await readHdrHighlights(device, texture) };
    };
    try {
      const black = await sample();
      const edge = Math.floor((1.055 * 1.01 ** (1 / 2.4) - 0.055) * 65535 / 2);
      codes.set([edge, edge, edge, 65535, edge + 1, 0, 0, 65535]);
      codes.set([edge + 1, 59794, edge + 1, 65535], codes.length - 4);
      const mixed = await sample();
      codes.fill(40000);
      return [black, mixed, await sample()];
    } finally {
      texture.destroy();
      device.destroy();
    }
  });
  for (const { expected, measured } of results) {
    expect(measured).toEqual({ ...expected, pixels: 595 });
  }
  expect(results[1]!.measured).toMatchObject({ aboveWhite: 2, allAboveWhite: 1 });
});
