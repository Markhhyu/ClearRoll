import { expect, test, type Page } from '@playwright/test';
import type { sessionStore } from '../../src/state/session';

const recipe = (page: Page) => page.evaluate(() => {
  const s = (window as unknown as { __spk: { sessionStore: typeof sessionStore } }).__spk.sessionStore.getState();
  return { params: s.sidecar.params, geometry: s.sidecar.geometry, adjustments: s.sidecar.adjustments, undo: s.undo.length };
});

test('paper trials hold the film and apply only one undoable paper change', async ({ page }) => {
  await page.goto('/?open=');
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 30000 });
  await page.getByTestId('rotate-right').click();
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 30000 });
  const original = await recipe(page);
  const alternate = original.params.printStock === 'kodak_2383' ? 'kodak_endura_premier' : 'kodak_2383';
  await page.getByTestId('film-trials-trigger').click();
  const sheet = page.getByTestId('film-trials-dialog');
  const paperMode = sheet.getByRole('button', { name: 'Compare papers · lock film', exact: true });
  await expect(paperMode).toBeEnabled();
  await paperMode.click();
  await sheet.getByRole('searchbox', { name: 'Search papers' }).fill(alternate);
  await sheet.getByTestId(`film-trials-paper-${alternate}`).click();
  const apply = sheet.getByTestId('film-trials-apply');
  await expect(apply).toBeEnabled({ timeout: 30000 });
  await expect(sheet.locator('.trial-compare canvas')).toHaveCount(2);
  expect(await recipe(page)).toEqual(original);
  await apply.click();
  await expect(sheet).toHaveCount(0);
  expect(await recipe(page)).toEqual({ ...original, params: { ...original.params, printStock: alternate }, undo: original.undo + 1 });
  await page.keyboard.press('Control+z');
  await expect.poll(() => recipe(page)).toEqual(original);
});

test('a missing B surface blocks the edit even after a successful thumbnail and a previous pair', async ({ page }) => {
  await page.goto('/?open=');
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 30000 });
  const original = await recipe(page);
  const alternate = original.params.printStock === 'kodak_2383' ? 'kodak_endura_premier' : 'kodak_2383';
  await page.getByTestId('film-trials-trigger').click();
  const sheet = page.getByTestId('film-trials-dialog');
  await sheet.getByRole('button', { name: 'Compare papers · lock film', exact: true }).click();
  await sheet.getByRole('searchbox').fill(alternate);
  const tile = sheet.getByTestId('film-trials-paper-' + alternate);
  const apply = sheet.getByTestId('film-trials-apply');
  await expect(tile.locator('canvas')).toBeVisible({ timeout: 30000 });
  await expect(apply).toBeEnabled();
  await page.evaluate(() => {
    const proto = HTMLCanvasElement.prototype;
    const original = proto.getContext;
    proto.getContext = new Proxy(original, {
      apply(target, canvas: HTMLCanvasElement, args) {
        if (args[0] === '2d' && canvas.closest('.trial-compare figure:last-child')) {
          proto.getContext = original;
          return null;
        }
        return Reflect.apply(target, canvas, args);
      },
    });
  });
  await tile.click();
  await expect(sheet.locator('.trial-compare figure:last-child .trial-error')).toBeVisible();
  await expect(sheet.locator('.trial-compare canvas')).toHaveCount(1);
  await expect(apply).toBeDisabled();
  await apply.evaluate(element => (element as HTMLButtonElement).click());
  expect(await recipe(page)).toEqual(original);
  await sheet.getByTestId('film-trials-cancel').click();
  expect(await recipe(page)).toEqual(original);
});

test('the exposure strip locks both materials and links the inspection zoom', async ({ page }) => {
  await page.goto('/?open=');
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 30000 });
  const original = await recipe(page);
  await page.getByTestId('film-trials-trigger').click();
  const sheet = page.getByTestId('film-trials-dialog');
  const strip = sheet.getByRole('button', { name: 'Test strip · lock materials', exact: true });
  await expect(strip).toBeEnabled();
  await strip.click();
  const steps = sheet.locator('.trial-grid button');
  await expect(steps).toHaveCount(5);
  const value = original.params.printBrightnessStops + .5;
  await sheet.getByTestId(`film-trials-exposure-${value}`).click();
  const apply = sheet.getByTestId('film-trials-apply');
  await expect(apply).toBeEnabled({ timeout: 30000 });
  const views = sheet.locator('.trial-compare canvas');
  await expect(views).toHaveCount(2);
  const zoom = sheet.getByRole('button', { name: 'Inspect at 2×', exact: true });
  await zoom.click();
  await expect(zoom).toHaveAttribute('aria-pressed', 'true');
  await expect(views.first()).toHaveCSS('transform', 'matrix(2, 0, 0, 2, 0, 0)');
  await expect(views.last()).toHaveCSS('transform', 'matrix(2, 0, 0, 2, 0, 0)');
  const origins = () => views.evaluateAll((canvases) => canvases.map((c) => (c as HTMLCanvasElement).style.transformOrigin));
  const centered = await origins();
  await sheet.locator('.trial-compare .trial-image').first().hover({ position: { x: 60, y: 50 } });
  await expect.poll(origins).not.toEqual(centered);
  const panned = await origins();
  expect(panned[0]).toBe(panned[1]);
  await zoom.click();
  await expect(views.first()).toHaveCSS('transform', 'none');

  expect(await recipe(page)).toEqual(original);
  await apply.click();
  await expect(sheet).toHaveCount(0);
  expect(await recipe(page)).toEqual({ ...original, params: { ...original.params, printBrightnessStops: value }, undo: original.undo + 1 });
  await page.keyboard.press('Control+z');
  await expect.poll(() => recipe(page)).toEqual(original);
});
