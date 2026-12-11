import { expect, test } from '@playwright/test';

test('browses nested folders and restores a virtual folder after restart', async ({ page }) => {
  await page.addInitScript(() => {
    const key = 'store:Catalog/catalog.json';
    if (localStorage.getItem(key)) return;
    const entries = ['/Trips', '/Trips/Island/Day 1', '/Trips/Island/Day 2', '/Trips/Island Annex']
      .map((folder, i) => ({ folder, name: `${i}.ARW`, path: `${folder}/${i}.ARW`, importedAt: 1, edited: true }));
    localStorage.setItem(key, JSON.stringify({ version: 1, entries, folders: [] }));
  });
  await page.goto('/');
  const tree = page.getByTestId('library-folder-tree');
  const trips = tree.getByTestId('library-folder').filter({ hasText: /^Trips/ });
  const island = tree.getByTestId('library-folder').filter({ hasText: /^Island\s+2$/ });
  const day2 = tree.getByTestId('library-folder').filter({ hasText: /^Day 2/ });
  await expect(trips).toContainText('4');
  await expect(island).toBeVisible();
  await expect(day2).toHaveCount(0);
  await island.click();
  await expect(page.getByTestId('library-count')).toHaveText('2 / 4');
  await expect(day2).toBeVisible();
  await day2.click();
  await expect(page.getByTestId('library-count')).toHaveText('1 / 4');
  await expect(page.getByTestId('library-cell')).toHaveAttribute('data-path', '/Trips/Island/Day 2/2.ARW');
  await expect.poll(() => page.evaluate(() => Object.values(localStorage).some((value) =>
    value.includes('folder:/Trips/Island/Day 2')))).toBe(true);
  await page.reload();
  await expect(day2).toHaveAttribute('aria-current', 'true');
  await expect(page.getByTestId('library-count')).toHaveText('1 / 4');
});
