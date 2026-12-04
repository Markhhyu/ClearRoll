import { expect, test } from '@playwright/test';

test('10,000 synthetic catalogue entries retain counts, virtual scrolling, filtering and keyboard navigation', async ({ page }) => {
  await page.addInitScript(() => {
    const entries = Array.from({ length: 10_000 }, (_, index) => {
      const name = `photo-${String(index).padStart(5, '0')}.ARW`;
      const folder = index % 2 ? '/fixtures/odd' : '/fixtures/even';
      return { name, folder, path: `${folder}/${name}`, size: 100, mtimeMs: index, importedAt: 1, rating: index % 100 === 0 ? 5 : 0,
        flag: 'none', keywords: [], edited: true, thumb: false, label: 'none', title: '', caption: '' };
    });
    localStorage.setItem('store:Catalog/catalog.json', JSON.stringify({ version: 1, entries, folders: [],
      collections: [], smartCollections: [], lastView: 'library', lastSelection: null, updatedAt: 1 }));
  });
  await page.goto('/');
  const count = page.getByTestId('library-count');
  const grid = page.getByTestId('library-grid');
  const cells = page.getByTestId('library-cell');
  await expect(count).toHaveText('10000 / 10000');

  const initialCount = await cells.count();
  expect(initialCount).toBeGreaterThan(0);
  expect(initialCount).toBeLessThan(150);

  await page.getByTestId('library-sort').selectOption('name:asc');
  await cells.first().click();
  await expect(cells.first()).toHaveAttribute('data-path', '/fixtures/even/photo-00000.ARW');
  await page.keyboard.press('ArrowRight');
  await expect(cells.nth(1)).toHaveClass(/is-selected/);
  await expect(cells.nth(1)).toHaveAttribute('data-path', '/fixtures/odd/photo-00001.ARW');
  await page.keyboard.press('ArrowDown');
  await expect(grid.locator('.library-cell.is-selected')).toBeVisible();

  await grid.evaluate((el) => { el.scrollTop = Math.floor(el.scrollHeight / 2); });
  await expect(cells.first()).not.toHaveAttribute('data-path', '/fixtures/even/photo-00000.ARW');
  const midCount = await cells.count();
  expect(midCount).toBeGreaterThan(0);
  expect(midCount).toBeLessThan(150);

  await page.keyboard.press('Control+a');
  await expect(page.getByTestId('library-meta')).toContainText('10000 photographs selected');
  await page.getByTestId('library-rating-filter').selectOption('5');
  await expect(count).toHaveText('100 / 10000');
  const filteredCount = await cells.count();
  expect(filteredCount).toBeGreaterThan(0);
  expect(filteredCount).toBeLessThanOrEqual(100);
  await page.getByTestId('library-folder').filter({ hasText: 'odd' }).click();
  await expect(count).toHaveText('0 / 10000');
  await expect(cells).toHaveCount(0);
});
