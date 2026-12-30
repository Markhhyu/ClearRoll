import { expect, test, type Page } from '@playwright/test';
import type { sessionStore } from '../../src/state/session';

type Harness = { __spk: { sessionStore: typeof sessionStore } };
const read = (page: Page) => page.evaluate(() => {
  const s = (window as unknown as Harness).__spk.sessionStore.getState();
  const { exposureBaselineEV: base, exposureCompensationEV: comp, printBrightnessStops: print } = s.sidecar.params;
  return { path: s.selection, base, comp, print, shutter: s.sidecar.params.exposureTimeS, undo: s.undo.length, redo: s.redo.length };
});

async function open(page: Page) {
  await page.addInitScript(() => {
    const params = { cameraSsfProfile: 'sony_a7m4', autoExposure: false, exposureBaselineEV: .25, exposureCompensationEV: -.5, printBrightnessStops: .75 };
    localStorage.setItem('sidecar:/mock/Roll 01/DSC_0001.NEF', JSON.stringify({ params }));
  });
  await page.goto('/?open=');
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 25000 });
  await page.getByRole('button', { name: 'Film exposure (EV)', exact: true }).click();
  const slider = page.getByTestId('film-exposure').getByRole('slider');
  await expect(slider).toHaveAttribute('aria-valuenow', '-0.25');
  // The latitude readout above Camera expands separately from the image.
  // Start the gesture only once its measurements occupy their final space.
  await expect(page.getByTestId('latitude-color-note')).toBeAttached({ timeout: 25000 });
  return async (ev: number) => {
    if (ev === 0) return slider.hover();
    const box = (await slider.boundingBox())!;
    const lo = Number(await slider.getAttribute('aria-valuemin')), hi = Number(await slider.getAttribute('aria-valuemax'));
    await page.mouse.move(box.x + box.width * (ev - lo) / (hi - lo), box.y + box.height / 2);
  };
}

test('a slow exposure drag is one undo, and a click at the current value preserves redo', async ({ page }) => {
  const move = await open(page);
  const before = await read(page);
  await page.keyboard.down('Shift');
  await move(0); await page.mouse.down();
  expect((await read(page)).base).toBe(.5);
  // Hold the same pointer across two ordinary 500 ms history windows.
  await page.waitForTimeout(610);
  await move(1 / 3);
  await expect.poll(async () => (await read(page)).base).toBeCloseTo(.5 + 1 / 3);
  await page.waitForTimeout(610);
  await move(1); await page.mouse.up();
  await page.keyboard.up('Shift');
  const after = { ...before, base: 1.5, undo: before.undo + 1 };
  expect(await read(page)).toEqual(after);
  await page.keyboard.press('Control+z');
  expect(await read(page)).toEqual({ ...before, redo: 1 });
  await page.keyboard.press('Control+y');
  expect(await read(page)).toEqual(after);

  const slider = page.getByTestId('film-exposure').getByRole('slider');
  await slider.click({ modifiers: ['Shift'] });
  expect(await read(page)).toEqual({ ...after, base: .5, undo: after.undo + 1 });
  await page.keyboard.press('Control+z');
  const box = (await slider.boundingBox())!;
  await slider.click({ modifiers: ['Shift'], position: { x: box.width * 9 / 16, y: box.height / 2 } });
  expect(await read(page)).toEqual({ ...after, redo: 1 });
  await page.keyboard.press('Control+y');
  expect(await read(page)).toEqual({ ...after, base: .5, undo: after.undo + 1 });
});

test('typing and dragging without pressing Enter commits both changes in order', async ({ page }) => {
  const move = await open(page);
  const field = page.getByTestId('film-exposure').locator('input');
  const before = await read(page);
  await field.fill('0.4');
  await page.keyboard.down('Shift');
  await move(0); await page.mouse.down();
  await move(1); await page.mouse.up();
  await page.keyboard.up('Shift');
  expect(await read(page)).toEqual({ ...before, base: 1.5, undo: 2 });
  await page.keyboard.press('Control+z');
  expect(await read(page)).toEqual({ ...before, base: .9, undo: 1, redo: 1 });
  await page.keyboard.press('Control+z');
  expect(await read(page)).toEqual({ ...before, redo: 2 });
  await field.fill('2'); await field.press('Escape');
  expect(await read(page)).toEqual({ ...before, redo: 2 });
});

test('a pending shutter edit stays separate from dragging film exposure', async ({ page }) => {
  const move = await open(page);
  const before = await read(page);
  await page.getByTestId('exposure-time').locator('input').fill('0.125');
  await page.keyboard.down('Shift');
  await move(0); await page.mouse.down();
  await move(1); await page.mouse.up();
  await page.keyboard.up('Shift');
  expect(await read(page)).toEqual({ ...before, shutter: .125, base: 1.5, undo: 2 });
  await page.keyboard.press('Control+z');
  expect(await read(page)).toEqual({ ...before, shutter: .125, undo: 1, redo: 1 });
  await page.keyboard.press('Control+z');
  expect(await read(page)).toEqual({ ...before, redo: 2 });
});

test('resetting the Camera section after dragging reverts exposure and profile together', async ({ page }) => {
  const move = await open(page);
  const profile = () => page.evaluate(() =>
    (window as unknown as Harness).__spk.sessionStore.getState().sidecar.params.cameraSsfProfile);
  const before = await read(page);
  expect(await profile()).toBe('sony_a7m4');
  await page.keyboard.down('Shift');
  await move(0); await page.mouse.down();
  await move(1); await page.mouse.up();
  await page.keyboard.up('Shift');
  await page.locator('[data-section="camera"]').getByTitle('Reset film exposure', { exact: true }).click();
  expect(await read(page)).toEqual({ ...before, base: 0, comp: 0, undo: 2 });
  expect(await profile()).toBe('off');
  await page.keyboard.press('Control+z');
  expect(await read(page)).toEqual({ ...before, base: 1.5, undo: 1, redo: 1 });
  expect(await profile()).toBe('sony_a7m4');
  await page.keyboard.press('Control+z');
  expect(await read(page)).toEqual({ ...before, redo: 2 });
});
