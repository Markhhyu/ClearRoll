import { expect, test } from '@playwright/test';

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
