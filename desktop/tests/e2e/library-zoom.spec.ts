import { expect, test } from '@playwright/test';

test('Ctrl+wheel fits the full frame and keeps a photo visible across virtual rows', async ({ page }) => {
  await page.goto('/');
  await page.getByRole('button', { name: 'Import folder…', exact: true }).click();
  await page.getByTestId('library-import-start').click();
  const cells = page.getByTestId('library-cell');
  await expect(cells.locator('img')).toHaveCount(8, { timeout: 20_000 });
  await cells.first().hover();
  const image = cells.first().locator('img');
  await expect(image).toHaveCSS('object-fit', 'contain');
  await expect(image).toHaveCSS('transform', 'none');

  await page.evaluate(() => {
    const key = 'store:Catalog/catalog.json';
    const catalog = JSON.parse(localStorage.getItem(key)!);
    const base = catalog.entries[0];
    catalog.entries = Array.from({ length: 500 }, (_, i) => {
      const name = `frame-${i}.jpg`;
      return { ...base, name, path: base.folder + '/' + name };
    });
    localStorage.setItem(key, JSON.stringify(catalog));
  });
  await page.reload();
  const grid = page.getByTestId('library-grid');
  const slider = page.getByTestId('library-thumb-size');
  await expect(cells.first()).toBeVisible();
  await grid.evaluate((el) => { el.scrollTop = el.scrollHeight / 2; });
  await expect.poll(() => cells.first().getAttribute('data-index')).not.toBe('0');
  const target = await grid.evaluate((el) => {
    const box = el.getBoundingClientRect();
    const candidates = [...el.querySelectorAll<HTMLElement>('.library-cell')];
    return candidates.find((item) => {
      const r = item.getBoundingClientRect();
      return r.top > box.top + box.height / 4 && r.bottom < box.bottom;
    })!.dataset.path!;
  });
  const photo = grid.locator(`[data-path="${target}"]`);
  await photo.click();
  const zoom = (deltaY: number) => photo.evaluate((el, deltaY) => {
    const box = el.getBoundingClientRect();
    return el.dispatchEvent(new WheelEvent('wheel', {
      bubbles: true, cancelable: true, ctrlKey: true, deltaY,
      clientX: box.left + box.width / 2, clientY: box.top + box.height / 2,
    }));
  }, deltaY);
  const width = async () => (await photo.boundingBox())!.width;
  const before = await width();
  const size = Number(await slider.inputValue());
  expect(await zoom(-100)).toBe(false);
  await expect.poll(width).toBeGreaterThan(before);
  expect(Number(await slider.inputValue())).toBeGreaterThan(size);
  await expect(photo).toBeInViewport({ ratio: 0.99 });
  await expect(photo).toHaveClass(/is-selected/);
  expect(await zoom(100)).toBe(false);
  await expect.poll(width).toBe(before);
  await expect(photo).toBeInViewport();
  expect(await grid.evaluate((el) => el.dispatchEvent(new WheelEvent('wheel', {
    bubbles: true, cancelable: true, deltaY: 100,
  })))).toBe(true);
  await page.setViewportSize({ width: 1400, height: 720 });
  await slider.focus();
  await page.keyboard.press('End');
  await expect(slider).toHaveValue('512');
  // End changes the virtual rows. Read both heights in one layout snapshot
  // so the first card cannot be detached between locating and measuring it.
  await expect.poll(() => grid.evaluate(el => {
    const height = el.querySelector('[data-testid="library-cell"]')?.getBoundingClientRect().height;
    return height !== undefined && height > 0 && height <= el.getBoundingClientRect().height;
  })).toBe(true);
  await page.reload();
  await expect(slider).toHaveValue('512');
  await expect(cells.first()).toBeVisible();
  await grid.hover();
  await page.keyboard.down('Control');
  try {
    await page.mouse.wheel(0, 100);
    await expect.poll(async () => Number(await slider.inputValue())).toBeLessThan(512);
  } finally { await page.keyboard.up('Control'); }
});
