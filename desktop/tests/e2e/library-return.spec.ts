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

test('independent panels reflow the grid around the selected photo and remember the layout', async ({ page }) => {
  const grid = page.getByTestId('library-grid');
  const photo = grid.locator('[data-index="199"]');
  const left = page.getByTestId('library-toggle-navigation');
  const right = page.getByTestId('library-toggle-info');
  const columns = () => grid.evaluate((el) => getComputedStyle(el).gridTemplateColumns.split(' ').length);
  const initial = await columns();
  await photo.click();
  const keyword = page.getByTestId('library-meta-keyword');
  await keyword.fill('unfinished');
  await right.click();
  await expect(right).toHaveAttribute('aria-expanded', 'false');
  await expect(page.getByTestId('library-meta')).toBeHidden();
  await expect(page.getByTestId('library-all')).toBeVisible();
  await expect.poll(columns).toBeGreaterThan(initial);
  await expect(photo).toBeInViewport({ ratio: 0.99 });
  const onePanel = await columns();
  await left.press('Enter');
  await expect(page.getByTestId('library-all')).toBeHidden();
  await expect.poll(columns).toBeGreaterThan(onePanel);
  await expect(photo).toBeInViewport({ ratio: 0.99 });
  await expect(photo).toHaveClass(/is-selected/);
  await right.click();
  await expect(keyword).toHaveValue('unfinished');
  await expect(page.getByTestId('library-all')).toBeHidden();
  await expect(photo).toBeInViewport({ ratio: 0.99 });

  await photo.dblclick();
  await expect(grid).not.toBeAttached();
  await expect(left).not.toBeAttached();
  await page.getByTestId('module-library').click();
  await expect(left).toHaveAttribute('aria-expanded', 'false');
  await expect(photo).toBeInViewport({ ratio: 0.99 });
  await page.reload();
  await expect(page.getByTestId('library-meta')).toBeVisible();
  await expect(left).toHaveAttribute('aria-expanded', 'false');
  await left.click();
  await expect(page.getByTestId('library-all')).toBeVisible();
  await expect.poll(columns).toBe(initial);
});

test('both controls remain reachable at minimum window size and layout reset reopens both panels', async ({ page }) => {
  const grid = page.getByTestId('library-grid');
  const columns = () => grid.evaluate((el) => getComputedStyle(el).gridTemplateColumns.split(' ').length);
  const wide = await columns();
  await page.setViewportSize({ width: 1100, height: 680 });
  // The virtual grid updates its row count in ResizeObserver, after the viewport changes.
  await expect.poll(columns).toBeLessThan(wide);
  const last = grid.locator('[data-index="499"]');
  await grid.evaluate((el) => { el.scrollTop = el.scrollHeight; });
  await last.click();
  for (const side of ['navigation', 'info']) {
    const toggle = page.getByTestId('library-toggle-' + side);
    await expect(toggle).toBeInViewport({ ratio: 0.99 });
    await toggle.click();
    await expect(toggle).toHaveAttribute('aria-expanded', 'false');
    await expect(last).toBeInViewport({ ratio: 0.99 });
  }
  await expect.poll(() => grid.evaluate((el) => el.getBoundingClientRect().width)).toBe(1100);
  await page.keyboard.press('Control+,');
  await page.getByRole('button', { name: 'Reset All Layout', exact: true }).click();
  await page.keyboard.press('Escape');
  await expect(page.getByTestId('library-all')).toBeVisible();
  await expect(page.getByTestId('library-meta')).toBeVisible();
  await expect(last).toBeInViewport({ ratio: 0.99 });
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
