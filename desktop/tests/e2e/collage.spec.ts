import { expect, test } from '@playwright/test';

test('instant collage lays the picked frames out as one poster', async ({ page }) => {
  await page.goto('/?open=');
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 30_000 });
  // The Library's picks are the collage's source, exactly as they are for a
  // batch export. Set them through the store so the test does not depend on
  // the grid's hit areas.
  await page.evaluate(() => {
    const store = (window as unknown as {
      __spk: { sessionStore: { getState(): { frames: { path: string }[] }; setState(patch: { picked: string[] }): void } };
    }).__spk.sessionStore;
    const paths = store.getState().frames.slice(0, 4).map((frame) => frame.path);
    store.setState({ picked: paths });
  });
  await page.getByTestId('export-button').click();
  await expect(page.getByTestId('export-page')).toBeVisible();
  await expect(page.getByTestId('open-collage')).toBeEnabled();
  await page.getByTestId('open-collage').click();
  await expect(page.getByTestId('collage-save')).toBeEnabled({ timeout: 60_000 });
  const canvas = page.getByTestId('collage-canvas');
  await expect(canvas).toHaveAttribute('data-poster', '2400x3000');
  const box = await canvas.boundingBox();
  if (!box) throw new Error('collage canvas is missing');
  const start = { x: box.x + box.width * 0.27, y: box.y + box.height * 0.27 };
  const end = { x: box.x + box.width * 0.34, y: box.y + box.height * 0.33 };
  await page.mouse.move(start.x, start.y);
  await page.mouse.down();
  await page.mouse.move(end.x, end.y, { steps: 6 });
  await page.mouse.up();
  await expect(canvas).toHaveAttribute('data-selected', '0');
  const moved = JSON.parse((await canvas.getAttribute('data-transform'))!);
  expect(moved.x).toBeGreaterThan(0.28);
  const beforeScale = moved.scale;
  await page.mouse.move(end.x, end.y);
  await page.mouse.wheel(0, -400);
  await expect.poll(async () => JSON.parse((await canvas.getAttribute('data-transform'))!).scale)
    .toBeGreaterThan(beforeScale);
  const download = page.waitForEvent('download');
  await page.getByTestId('collage-save').click();
  expect((await download).suggestedFilename()).toMatch(/instant-collage.*\.jpg$/i);
  await page.getByTestId('collage-scrapbook').click();
  await expect(page.getByTestId('collage-save')).toBeEnabled({ timeout: 60_000 });
  await expect(canvas).toBeVisible();
});
