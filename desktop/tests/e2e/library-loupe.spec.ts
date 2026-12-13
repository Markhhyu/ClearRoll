import { expect, test } from '@playwright/test';

test('Loupe reviews the selected original preview and returns to the same library selection', async ({ page }) => {
  await page.goto('/');
  await page.getByRole('button', { name: 'Import folder…', exact: true }).click();
  await page.getByTestId('library-import-start').click();
  const cards = page.getByTestId('library-cell');
  await expect(cards).toHaveCount(8, { timeout: 20_000 });
  await cards.first().click();
  const first = await cards.first().locator('.library-cell-name').innerText();
  const second = await cards.nth(1).locator('.library-cell-name').innerText();

  const search = page.getByTestId('library-search');
  await search.press('e');
  await expect(search).toHaveValue('e');
  await expect(page.getByTestId('library-loupe')).toHaveCount(0);
  await search.fill('');
  await cards.first().click();
  await page.keyboard.press('e');
  const loupe = page.getByTestId('library-loupe');
  await expect(loupe).toBeVisible();
  await expect(loupe.getByRole('heading')).toHaveText(first);
  const preview = loupe.getByTestId('library-review-preview');
  await expect(preview).toHaveAttribute('data-quality', 'preview', { timeout: 15_000 });
  const sample = () => preview.locator('canvas').evaluate((canvas: HTMLCanvasElement) => {
    const ctx = canvas.getContext('2d')!;
    return {
      width: canvas.width,
      rgba: [0.25, 0.5, 0.75].flatMap((y) => [0.25, 0.5, 0.75].flatMap((x) =>
        Array.from(ctx.getImageData(Math.floor(canvas.width * x), Math.floor(canvas.height * y), 1, 1).data))),
    };
  });
  const firstPixels = await sample();
  expect(firstPixels.width).toBeGreaterThan(512);
  expect(firstPixels.rgba[3]).toBe(255);
  await page.keyboard.press('ArrowRight');
  await expect(loupe.getByRole('heading')).toHaveText(second);
  await expect(preview).toHaveAttribute('data-quality', 'preview', { timeout: 15_000 });
  const nextPixels = await sample();
  expect(nextPixels.rgba).not.toEqual(firstPixels.rgba);
  await page.keyboard.press('Escape');
  await expect(loupe).toHaveCount(0);
  await expect(cards.nth(1)).toHaveClass(/is-selected/);
  await expect(page.getByTestId('library')).toBeVisible();

  await search.fill(second);
  await expect(cards).toHaveCount(1);
  const open = page.getByTestId('library-open-loupe');
  await open.click();
  await expect(loupe.getByRole('heading')).toHaveText(second);
  const close = loupe.getByRole('button', { name: 'Close', exact: true });
  await expect(close).toBeInViewport({ ratio: 1 });
  // Radix disables background pointer events. Make the bar hit-testable so a
  // click cannot pass through it to a visually obscured Close button.
  await page.addStyleTag({ content: '.module-bar { pointer-events: auto; }' });
  await close.click({ timeout: 5000 });
  await expect(loupe).toHaveCount(0);
  await expect(open).toBeFocused();
  await expect(cards.first()).toHaveClass(/is-selected/);
});
