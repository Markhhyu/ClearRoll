import { expect, test } from '@playwright/test';
import type { sessionStore } from '../../src/state/session';

type App = { __spk: { sessionStore: typeof sessionStore } };

test('O previews coverage for the selected mask without editing the photo', async ({ page }) => {
  await page.goto('/?open=');
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 25_000 });
  await page.getByRole('tab', { name: 'Masks & Frame', exact: true }).click();
  await page.getByTestId('local-add-linear').click();
  await page.getByTestId('local-add-radial').click();
  const snapshot = () => page.evaluate(() => {
    const s = (window as unknown as App).__spk.sessionStore.getState();
    return { adjustments: s.sidecar.adjustments, undo: s.undo.length };
  });
  const before = await snapshot();
  const overlay = page.getByTestId('mask-coverage');
  const pixel = (x: number, y: number) => overlay.evaluate((node, point) => {
    const c = node as HTMLCanvasElement;
    return Array.from(c.getContext('2d')!.getImageData(Math.floor(point.x * c.width), Math.floor(point.y * c.height), 1, 1).data);
  }, { x, y });

  await page.keyboard.press('o');
  await expect(overlay).toBeVisible();
  await expect.poll(() => pixel(.5, .5)).toEqual([255, 0, 0, 140]);
  await expect.poll(() => pixel(.1, .9)).toEqual([0, 0, 0, 0]);
  await page.getByTestId('local-layer-0').click();
  await expect.poll(() => pixel(.1, .9)).toEqual([255, 0, 0, 140]);
  await expect.poll(() => pixel(.5, .1)).toEqual([0, 0, 0, 0]);
  await page.getByTestId('local-mask-overlay-mode').click();
  await page.getByRole('menuitem', { name: 'Alpha', exact: true }).click();
  await expect.poll(() => pixel(.9, .9)).toEqual([255, 255, 255, 255]);
  await expect.poll(() => pixel(.5, .1)).toEqual([0, 0, 0, 255]);

  const textField = page.getByTestId('local-exposure').locator('input');
  await textField.focus();
  await page.keyboard.press('o');
  await expect(overlay).toBeVisible();
  await textField.blur();
  await page.keyboard.press('y');
  await expect(overlay).toHaveCount(0);
  await page.keyboard.press('y');
  await expect(overlay).toBeVisible();
  await page.keyboard.press('o');
  await expect(overlay).toHaveCount(0);
  expect(await snapshot()).toEqual(before);
});
