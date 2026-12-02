// The Polaroid tab: instant stocks are separate from film, the paper border
// is a visible choice, and the collage opens from the same place.

import { expect, test, type Page } from '@playwright/test';

const state = (page: Page, expr: string) =>
  page.evaluate((e) => {
    const s = (window as unknown as { __spk: { sessionStore: { getState(): unknown } } }).__spk.sessionStore.getState();
    return new Function('s', `return ${e}`)(s);
  }, expr);

async function openRoll(page: Page) {
  await page.addInitScript(() => {
    localStorage.setItem('ui2.settings', JSON.stringify({ language: 'english' }));
  });
  await page.goto('/?open=');
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 20_000 });
}

test('the Polaroid tab owns instant film and its paper borders', async ({ page }) => {
  await openRoll(page);
  await expect(page.getByTestId('film-list')).toBeVisible();
  await expect(page.getByTestId('instant-film-list')).toHaveCount(0);

  await page.getByTestId('film-tab-instant').click();
  await expect(page.getByTestId('instant-film-list')).toBeVisible();
  await expect(page.getByTestId('film-list')).toHaveCount(0);
  const instant = page.getByTestId('instant-film-list');
  await expect(instant).toContainText('Polaroid 600');
  await expect(instant).toContainText('Fujifilm Instax mini');
  await expect(page.getByTestId('instant-film-list').locator('[data-stock="kodak_portra_400"]')).toHaveCount(0);

  await instant.locator('[data-stock="polaroid_600"]').click();
  expect(await state(page, 's.sidecar.params.filmStock')).toBe('polaroid_600');
  await expect(page.getByTestId('instant-card')).toBeVisible();
  const caption = page.getByTestId('instant-caption');
  await expect(caption).toBeVisible();
  await expect(caption).toContainText('Polaroid 600');
  await expect(page.getByTestId('tab-instant-fit-crop')).toBeEnabled();
  await page.getByTestId('tab-instant-fit-crop').click();
  await expect(page.getByTestId('tab-instant-fit-crop')).toBeDisabled();
  await expect(page.getByTestId('tab-instant-fit-ratio')).toContainText('1.00:1');
  await expect.poll(async () => {
    const box = await page.getByTestId('instant-card-paper').boundingBox();
    return box ? Math.abs(box.width / box.height - 88 / 107) < 0.01 : false;
  }).toBe(true);
  await expect.poll(() => page.evaluate(() => getComputedStyle(document.querySelector('.canvas-gl')!).filter))
    .toContain('blur');

  // The foot is not fixed: switch the film field off, then use a template.
  await page.getByTestId('tab-instant-caption-film').click();
  await expect(caption).not.toContainText('Polaroid 600');
  await page.getByTestId('tab-instant-caption-text').fill('{date}\n中文备注');
  await expect(caption).toContainText('中文备注');
  await expect(page.getByTestId('tab-instant-caption-preview')).toContainText('中文备注');
  await page.evaluate(async () => { await document.fonts.ready; });
  expect(await page.evaluate(() => document.fonts.check('16px "Ma Shan Zheng"'))).toBe(true);
  await page.getByTestId('tab-instant-caption-text').fill('');

  // Group filters keep a long border table navigable.
  await page.locator('.paper-groups .chip', { hasText: 'Pattern' }).click();
  await page.locator('[data-paper=checker]').click();
  await expect.poll(() => page.evaluate(() => JSON.parse(localStorage.getItem('ui2.settings') ?? '{}').instantPaper))
    .toBe('checker');
  await expect(page.locator('.instant-paper-strip').first()).toHaveCSS('background-repeat', 'no-repeat, repeat');
});

test('the collage opens from the Polaroid tab with the picked frames', async ({ page }) => {
  await openRoll(page);
  await page.getByTestId('film-tab-instant').click();
  await expect(page.getByTestId('open-instant-collage')).toBeDisabled();
  await page.evaluate(() => {
    const store = (window as unknown as {
      __spk: { sessionStore: { getState(): { frames: { path: string }[] }; setState(patch: { picked: string[] }): void } };
    }).__spk.sessionStore;
    const paths = store.getState().frames.slice(0, 3).map((frame) => frame.path);
    store.setState({ picked: paths });
  });
  await expect(page.getByTestId('open-instant-collage')).toBeEnabled();
  await page.getByTestId('open-instant-collage').click();
  await expect(page.getByTestId('collage-save')).toBeEnabled({ timeout: 60_000 });
  await expect(page.getByTestId('collage-canvas')).toHaveAttribute('data-poster', '2400x3000');
});
