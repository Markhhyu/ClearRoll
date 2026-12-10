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
