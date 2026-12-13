import { expect, test } from '@playwright/test';
import type { settingsStore } from '../../src/state/settings';
import type { Catalog } from '../../src/shared/catalog';

// A full import waits for every queued thumbnail. Match the Library review
// and Loupe tests without extending the timeout for unrelated assertions.
const thumbnailBatch = { timeout: 20_000 };

for (const [format, count] of [['raw', 6], ['all', 8]] as const) {
  test(`folder import with ${format} filter`, async ({ page }) => {
    await page.goto('/');
    await page.getByRole('button', { name: 'Import folder…', exact: true }).click();
    await page.getByTestId('library-import-format').selectOption(format);
    await page.getByTestId('library-import-start').click();
    const cells = page.getByTestId('library-cell');
    await expect(cells.locator('img')).toHaveCount(count, thumbnailBatch);
    const rasters = cells.locator('img[alt$=".jpg"], img[alt$=".tif"]');
    await expect(rasters).toHaveCount(format === 'all' ? 2 : 0);
  });
}

test('JPEG import, small card marks and recovery of an older catalog preview', async ({ page }) => {
  await page.goto('/');
  await page.getByRole('button', { name: 'Import folder…', exact: true }).click();
  await page.getByRole('radio', { name: 'Individual photographs' }).check();
  await page.getByTestId('library-import-format').selectOption('jpeg');
  await page.getByTestId('library-import-start').click();
  const cell = page.getByTestId('library-cell');
  await expect(cell).toHaveCount(1);
  const photo = cell.getByRole('img', { name: 'scan_0008.jpg' });
  await expect.poll(() => photo.evaluate((el: HTMLImageElement) => el.naturalWidth)).toBeGreaterThan(0);
  await page.evaluate(() => {
    const settings = (window as unknown as { __spk: { settingsStore: typeof settingsStore } }).__spk.settingsStore.getState();
    settings.set('libraryThumbSize', 96);
    settings.set('interfaceScale', 130);
    settings.set('language', 'simplifiedChinese');
  });
  await cell.click();
  await cell.hover();
  const star = cell.getByRole('button', { name: '5 星', exact: true });
  await star.click();
  await expect(star).toHaveAttribute('aria-pressed', 'true');
  const marks = cell.getByRole('button', { name: '标记 scan_0008.jpg' });
  await marks.click();
  await page.getByRole('menuitemradio', { name: '留用' }).click();
  await marks.click();
  await page.getByRole('menuitemradio', { name: '红', exact: true }).click();
  await marks.click();
  await expect(page.getByRole('menuitemradio', { name: /红/ })).toHaveAttribute('aria-checked', 'true');
  await expect(page.getByRole('menuitemradio', { name: /留用/ })).toHaveAttribute('aria-checked', 'true');
  await page.keyboard.press('Escape');
  await expect(page.getByRole('menu')).toHaveCount(0);
  await expect(cell).toHaveClass(/is-selected/);
  expect(await cell.evaluate((el) => {
    const card = el.getBoundingClientRect();
    const thumb = el.querySelector('.library-thumb')!.getBoundingClientRect();
    const more = el.querySelector('.library-more')!.getBoundingClientRect();
    return more.right <= card.right && more.top >= thumb.bottom && [...el.querySelectorAll('.mark-star')].every((btn) => {
      const star = btn.getBoundingClientRect();
      return star.left >= thumb.left && star.right <= thumb.right && star.bottom <= thumb.bottom;
    });
  })).toBe(true);
  await page.screenshot({ path: test.info().outputPath('library-marks.png') });
  await page.evaluate(() => {
    const key = 'store:Catalog/catalog.json';
    const catalog = JSON.parse(localStorage.getItem(key)!);
    catalog.entries[0].thumb = false;
    localStorage.setItem(key, JSON.stringify(catalog));
  });
  await page.reload();
  await expect.poll(() => photo.evaluate((el: HTMLImageElement) => el.naturalWidth)).toBeGreaterThan(0);
  await expect(cell.locator('.mark-star.is-on')).toHaveCount(5);
  await expect(cell.locator('.library-dot')).toHaveAttribute('data-label', 'red');
  await expect(cell.locator('.library-flag-pick')).toBeVisible();
});

test('library thumbnail progress never occupies the edit canvas', async ({ page }) => {
  await page.goto('/?open=');
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 25_000 });
  await page.evaluate(async () => {
    const path = '/src/state/session.ts';
    const { importPreviews } = await import(path);
    importPreviews.setPaused(true);
    importPreviews.replace([{ path: '/sample/unprocessed.ARW', key: 'test:v1' }]);
  });
  await expect(page.getByTestId('preview-build-status')).toHaveCount(0);
  await page.getByRole('navigation', { name: 'Modules' }).getByRole('button', { name: 'Library' }).click();
  await expect(page.getByTestId('preview-build-status')).toContainText('Library thumbnails paused');
  // The mock host has no disk cache. Supply a fully cached plan and verify
  // the mounted Library removes the old progress even when paused.
  await page.evaluate(async () => {
    const path = '/src/state/session.ts';
    const { importPreviews } = await import(path);
    await new Promise<void>((resolve) => {
      importPreviews.planWhenIdle(async () => { resolve(); return []; }, null);
    });
    await importPreviews.whenIdle();
  });
  await expect(page.getByTestId('preview-build-status')).toHaveCount(0);
});

test('imports shooting metadata and filters by lens and ISO after restart', async ({ page }) => {
  await page.goto('/');
  await page.getByRole('button', { name: 'Import folder…', exact: true }).click();
  await page.getByTestId('library-import-start').click();
  await expect(page.getByTestId('library-cell').locator('img')).toHaveCount(8, thumbnailBatch);
  const readCatalog = () => page.evaluate((): Catalog | null => {
    const text = localStorage.getItem('store:Catalog/catalog.json');
    return text ? JSON.parse(text) as Catalog : null;
  });
  await expect.poll(async () => (await readCatalog())?.entries.filter((entry) => entry.shooting?.iso).length).toBe(8);
  const catalog = (await readCatalog())!;
  const { lens, iso } = catalog.entries[0]!.shooting!;
  const expected = catalog.entries.filter((entry) => entry.shooting?.lens === lens && entry.shooting?.iso === iso);
  expect(expected.length).toBeGreaterThan(0);
  expect(expected.length).toBeLessThan(catalog.entries.length);
  await page.reload();
  await page.getByTestId('library-lens-filter').selectOption(lens!);
  await page.getByTestId('library-iso-filter').selectOption(String(iso));
  await expect(page.getByTestId('library-count')).toHaveText(`${expected.length} / 8`);
  const cell = page.getByTestId('library-cell').first();
  await cell.click();
  await expect(page.getByTestId('library-meta')).toContainText(lens!);
  await expect(page.getByTestId('library-meta')).toContainText(String(iso));
});
