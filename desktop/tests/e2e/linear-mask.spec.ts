import { expect, test, type Page } from '@playwright/test';
import type { sessionStore } from '../../src/state/session';

type App = { __spk: { sessionStore: typeof sessionStore } };
function mask(page: Page) {
  return page.evaluate(() => {
    const state = (window as unknown as App).__spk.sessionStore.getState();
    const layer = state.sidecar.adjustments.local?.[0];
    return layer ? { x0: layer.x0, y0: layer.y0, x1: layer.x1, y1: layer.y1, undo: state.undo.length } : null;
  });
}

test('linear mask drawing and moving only commit after release and survive reopening', async ({ page }) => {
  await page.goto('/?open=');
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 25_000 });
  await page.getByTestId('right-rail').getByRole('tab', { name: 'Masks & Frame', exact: true }).click();
  await page.getByTestId('local-add-linear').click();
  const overlay = page.getByTestId('linear-mask-overlay');
  await expect(overlay).toBeVisible();
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 25_000 });
  const before = await mask(page);
  const box = (await overlay.boundingBox())!;
  const start = overlay.getByTestId('linear-mask-start');

  await page.mouse.move(box.x + box.width * .3, box.y + box.height * .25);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width * .65, box.y + box.height * .7, { steps: 10 });
  await expect.poll(async () => Number(await start.getAttribute('cx')) / box.width).toBeCloseTo(.3, 2);
  expect(await mask(page)).toEqual(before);
  await page.mouse.up();
  const placed = (await mask(page))!;
  expect(placed).toMatchObject({ undo: before!.undo + 1 });
  expect(placed.x0).toBeCloseTo(.3, 2);
  expect(placed.y0).toBeCloseTo(.25, 2);
  expect(placed.x1).toBeCloseTo(.65, 2);
  expect(placed.y1).toBeCloseTo(.7, 2);

  const move = (await overlay.getByTestId('linear-mask-move').boundingBox())!;
  const x = move.x + move.width / 2, y = move.y + move.height / 2;
  await page.mouse.move(x, y);
  await page.mouse.down();
  await page.mouse.move(x + box.width * .05, y - box.height * .07, { steps: 6 });
  expect(await mask(page)).toEqual(placed);
  await page.mouse.up();
  const translated = (await mask(page))!;
  expect(translated.x0).toBeCloseTo(placed.x0 + .05, 2);
  expect(translated.y0).toBeCloseTo(placed.y0 - .07, 2);
  expect(translated.x1 - translated.x0).toBeCloseTo(placed.x1 - placed.x0, 6);
  expect(translated.y1 - translated.y0).toBeCloseTo(placed.y1 - placed.y0, 6);
  expect(translated.undo).toBe(placed.undo + 1);
  await expect.poll(() => page.evaluate((expected) => Object.keys(localStorage).some((key) => {
    if (!key.startsWith('sidecar:')) return false;
    const layer = JSON.parse(localStorage.getItem(key)!).adjustments?.local?.[0];
    return layer?.kind === 'linear' && layer.x0 === expected.x0 && layer.y1 === expected.y1;
  }), translated)).toBe(true);

  await page.reload();
  await page.getByTestId('module-develop').click();
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 25_000 });
  await page.getByTestId('local-place').click();
  await expect(overlay).toBeVisible();
  const reopened = (await mask(page))!;
  expect(reopened.x0).toBeCloseTo(translated.x0, 5);
  expect(reopened.y1).toBeCloseTo(translated.y1, 5);
});
