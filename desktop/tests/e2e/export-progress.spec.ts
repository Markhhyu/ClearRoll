// The export page against the in-page mock host: the host's progress events
// drive a bar, and the finished batch is announced once the page is free.

import { expect, test } from '@playwright/test';

test('export shows the host’s progress and announces the finished batch', async ({ page }) => {
  const dialogs: string[] = [];
  page.on('dialog', (dialog) => { dialogs.push(dialog.message()); void dialog.dismiss(); });
  await page.goto('/?open=&renderDelay=300');
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 20_000 });
  await page.getByTestId('export-button').click();
  await page.getByTestId('export-run').click();
  const bar = page.getByTestId('export-progress');
  await expect(bar).toBeVisible();
  await expect.poll(async () => Number(await bar.getAttribute('aria-valuenow'))).toBeGreaterThan(0);
  await expect(bar).toHaveAttribute('aria-valuenow', '100', { timeout: 20_000 });
  await expect(page.getByTestId('export-status')).toContainText('1 of 1 processed');
  await expect(page.getByRole('status').filter({ hasText: '1 exported' })).toBeVisible();
  expect(dialogs).toEqual([]);
  // The page is usable again: the Export button is back.
  await expect(page.getByTestId('export-run')).toBeVisible();
});

test('a selected batch shows the intermediate frame count during export', async ({ page }) => {
  await page.goto('/?open=&renderDelay=350');
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 25_000 });
  await page.getByTestId('module-library').click();
  const cells = page.getByTestId('library-cell');
  await cells.nth(1).click();
  await cells.nth(3).click({ modifiers: ['Control'] });
  await page.getByTestId('module-develop').click();
  await page.getByTestId('module-export').click();
  await expect(page.getByTestId('export-run')).toHaveText('Export 2 selected');
  const status = page.getByTestId('export-status');
  await status.evaluate(el => {
    const observer = new MutationObserver(() => {
      if (el.textContent?.includes('1 of 2 processed')) el.setAttribute('data-intermediate', el.textContent);
    });
    observer.observe(el, { subtree: true, childList: true, characterData: true });
  });
  await page.getByTestId('export-run').click();
  await expect(status).toHaveText('2 of 2 processed', { timeout: 25_000 });
  await expect(status).toHaveAttribute('data-intermediate', /1 of 2 processed/);
  await expect(status).not.toHaveAttribute('data-intermediate', /done 100%/);
});

test('reselecting JPEG and exporting repeatedly leaves the recipe list unchanged', async ({ page }) => {
  await page.goto('/?open=');
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 20_000 });
  const panel = page.getByTestId('export-page');
  const rows = panel.locator('.recipe-list .stock-row');
  for (let pass = 0; pass < 2; pass++) {
    await page.getByTestId('export-button').click();
    await expect(panel.getByTestId('export-run')).toBeEnabled();
    await panel.getByRole('button', { name: 'JPEG', exact: true }).click();
    await page.getByRole('menuitem', { name: /JPEG$/ }).click();
    await panel.getByTestId('export-run').click();
    await expect(panel.getByTestId('export-status')).toContainText('1 of 1 processed');
    await expect(rows).toHaveCount(4);
    await expect(panel.locator('.recipe-list .selected')).toHaveText('JPEG — Display P3');
    await panel.getByRole('button', { name: 'Close', exact: true }).click();
  }
  expect(await page.evaluate(() => localStorage.getItem('store:Export/recipes.json'))).toBeNull();
  await page.getByTestId('export-button').click();
  await panel.getByTitle('Add a recipe').click();
  await expect(rows).toHaveCount(5);
  await expect(rows.last()).toHaveClass(/selected/);
});
