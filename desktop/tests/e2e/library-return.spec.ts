import { expect, test } from '@playwright/test';

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => {
    const entries = Array.from({ length: 500 }, (_, index) => {
      const name = `photo-${String(index).padStart(3, '0')}.jpg`;
      return { name, folder: '/fixtures', path: `/fixtures/${name}`, size: 100, mtimeMs: index, importedAt: 1,
        rating: 0, flag: 'none', keywords: [], edited: false, thumb: false, label: 'none', title: '', caption: '' };
    });
    localStorage.setItem('store:Catalog/catalog.json', JSON.stringify({ version: 1, entries, folders: [],
      collections: [], smartCollections: [], lastView: 'library', lastSelection: null, updatedAt: 1 }));
  });
  await page.goto('/');
  await page.getByTestId('library-sort').selectOption('name:asc');
  const grid = page.getByTestId('library-grid');
  const photo = grid.locator('[data-index="199"]');
  await expect(page.getByTestId('library-cell').first()).toBeVisible();
  await grid.evaluate((el) => { el.scrollTop = el.scrollHeight * 0.39; });
  await photo.evaluate((el) => el.scrollIntoView({ block: 'center' }));
  await expect(photo).toBeInViewport({ ratio: 0.99 });
});

test('the library returns to the edited photo at the same viewport position', async ({ page }) => {
  const grid = page.getByTestId('library-grid');
  const photo = grid.locator('[data-index="199"]');
  const top = () => grid.evaluate((el) => el.scrollTop);
  const before = await top();
  expect(before).toBeGreaterThan(1000);
  await photo.dblclick();
  await expect(grid).not.toBeAttached();
  await page.getByTestId('module-library').click();
  await expect.poll(top).toBe(before);
  await expect(photo).toHaveAttribute('data-path', '/fixtures/photo-199.jpg');
  await expect(photo).toHaveClass(/is-selected/);
  await expect(photo).toBeInViewport({ ratio: 0.99 });

  await page.getByTestId('module-develop').click();
  await expect(grid).not.toBeAttached();
  await page.setViewportSize({ width: 1280, height: 860 });
  await page.getByTestId('module-library').click();
  await expect(photo).toBeInViewport({ ratio: 0.99 });
  await expect(photo).toHaveClass(/is-selected/);
  await page.getByTestId('library-search').fill('photo');
  await expect.poll(top).toBe(0);
});

test('return follows a filmstrip change and a new sort still starts at the top', async ({ page }) => {
  const grid = page.getByTestId('library-grid');
  await grid.locator('[data-index="199"]').dblclick();
  const strip = page.getByTestId('filmstrip');
  await expect(strip.locator('.thumb.open')).toHaveAttribute('data-path', '/fixtures/photo-199.jpg');
  await strip.getByRole('button', { name: 'Next', exact: true }).click();
  await expect(strip.locator('.thumb.open')).toHaveAttribute('data-path', '/fixtures/photo-200.jpg');
  await page.getByTestId('module-library').click();
  const active = grid.locator('.is-selected[data-index="200"]');
  await expect(active).toBeInViewport({ ratio: 0.99 });
  await page.getByTestId('library-sort').selectOption('name:desc');
  await expect.poll(() => grid.evaluate((el) => el.scrollTop)).toBe(0);
});
