import { expect, test } from '@playwright/test';

test('10,000 synthetic catalogue entries retain counts, filtering and keyboard navigation', async ({ page }) => {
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
  const cells = page.getByTestId('library-cell');
  await expect(count).toHaveText('10000 / 10000');
  await expect(cells).toHaveCount(240);
  await page.getByTestId('library-sort').selectOption('name:asc');
  const lastOnPage = cells.nth(239);
  await lastOnPage.click();
  await page.keyboard.press('ArrowRight');
  await expect(cells).toHaveCount(480);
  await expect(cells.nth(240)).toHaveClass(/is-selected/);
  await expect(cells.nth(240)).toHaveAttribute('data-path', '/fixtures/even/photo-00240.ARW');
  const more = page.getByTestId('library-show-more');
  await more.focus();
  await page.keyboard.press('Enter');
  await expect(cells).toHaveCount(720);
  await page.keyboard.press('Control+a');
  await expect(page.getByTestId('library-meta')).toContainText('10000 photographs selected');
  await page.getByTestId('library-rating-filter').selectOption('5');
  await expect(count).toHaveText('100 / 10000');
  await expect(cells).toHaveCount(100);
  await page.getByTestId('library-folder').filter({ hasText: 'odd' }).click();
  await expect(count).toHaveText('0 / 10000');
  await expect(cells).toHaveCount(0);
});
