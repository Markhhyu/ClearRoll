import { expect, test, type Page } from '@playwright/test';
import type { sessionStore } from '../../src/state/session';
import type { settingsStore } from '../../src/state/settings';

const snapshot = (page: Page) => page.evaluate(() => {
  const s = (window as unknown as { __spk: { sessionStore: typeof sessionStore } }).__spk.sessionStore.getState();
  return { sidecar: s.sidecar, focus: s.selection, picks: s.picked, undo: s.undo, redo: s.redo, session: s.engineSession };
});

async function start(page: Page) {
  await page.goto('/?open=');
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 30000 });
  const before = await snapshot(page);
  await page.getByTestId('trial-matrix-trigger').click();
  await expect(page.getByTestId('trial-matrix')).toBeVisible();
  return before;
}

const pixels = (page: Page) => page.locator('.matrix-row canvas').evaluateAll(nodes =>
  nodes.map(node => {
    const canvas = node as HTMLCanvasElement;
    const rgba = canvas.getContext('2d')!.getImageData(0, 0, canvas.width, canvas.height).data;
    let checksum = 0;
    for (let i = 0; i < rgba.length; i += 37) checksum = Math.imul(16777619, checksum ^ rgba[i]!);
    return [canvas.width, canvas.height, checksum];
  }));

test('three by two, row inspection and material review never apply or change picks', async ({ page }, info) => {
  const original = await start(page);
  const sheet = page.getByTestId('trial-matrix'), review = sheet.getByTestId('matrix-review-1');
  await expect(review).toBeEnabled({ timeout: 30000 });
  await expect(sheet.locator('.matrix-row canvas')).toHaveCount(6);
  await expect(sheet.getByTestId('matrix-scope')).toContainText('Allowed to edit 0');
  const raw = await pixels(page);
  expect(raw.every(([w, h]) => w! > 1 && h! > 1)).toBe(true);
  await page.screenshot({ path: info.outputPath('original.png') });
  await sheet.getByTestId('matrix-match').click();
  await expect(sheet.getByTestId('matrix-offset-2')).toContainText('EV');
  await sheet.getByTestId('matrix-inspect-1').click();
  await expect(sheet.locator('.trial-compare canvas')).toHaveCount(2);
  await expect(sheet.getByTestId('film-trials-detail')).toHaveCount(0);
  await sheet.getByRole('button', { name: 'Inspect at 2×' }).click();
  await expect(sheet.getByTestId('film-trials-quality')).toContainText('2×');
  await expect(sheet.getByTestId('film-trials-quality')).not.toContainText('100%');
  await sheet.getByTestId('matrix-focus-2').click();
  await sheet.getByTestId('matrix-back').click();
  await sheet.getByTestId('matrix-original').click();
  expect(await pixels(page)).toEqual(raw);
  await review.click();
  await expect(sheet.getByTestId('matrix-differences')).toContainText('2393');
  await expect(sheet.getByTestId('film-trials-apply')).toHaveCount(0);
  await expect(sheet.getByTestId('matrix-differences')).toContainText('rating');
  await sheet.getByTestId('matrix-close').click();
  await expect(sheet).toHaveCount(0);
  expect(await snapshot(page)).toEqual(original);
  await page.getByTestId('film-trials-trigger').click();
  await expect(page.getByTestId('film-trials-apply')).toBeEnabled({ timeout: 30000 });
  await page.getByTestId('film-trials-cancel').click();
  expect(await snapshot(page)).toEqual(original);
});

test('a lost sixth canvas revokes the displayed comparison and changing the source starts a new round', async ({ page }) => {
  const before = await start(page);
  const review = page.getByTestId('matrix-review-0');
  await expect(review).toBeEnabled({ timeout: 30000 });
  await review.click();
  await expect(page.getByTestId('matrix-differences')).toBeVisible();
  await page.getByTestId('matrix-cell-2-1').locator('canvas').evaluate(canvas => {
    (canvas as HTMLCanvasElement).width = 0;
    canvas.dispatchEvent(new Event('contextlost'));
  });
  await expect(page.locator('.matrix-row canvas')).toHaveCount(5);
  await expect(review).toBeDisabled();
  await expect(page.getByTestId('matrix-differences')).toHaveCount(0);
  const first = await page.getByTestId('matrix-select-0').inputValue();
  const third = await page.getByTestId('matrix-select-2').inputValue();
  await page.getByTestId('matrix-select-0').selectOption(third);
  await expect(page.getByTestId('matrix-select-2')).toHaveValue(first);
  await expect(review).toBeEnabled({ timeout: 30000 });
  await page.keyboard.press('Escape');
  await expect(page.getByTestId('trial-matrix')).toHaveCount(0);
  expect(await snapshot(page)).toEqual(before);
});

test('the three rows stay accessible in Chinese at larger UI scale', async ({ page }, info) => {
  await page.setViewportSize({ width: 1100, height: 740 });
  await page.goto('/?open=');
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 30000 });
  await page.evaluate(() => {
    const settings = (window as unknown as { __spk: { settingsStore: typeof settingsStore } }).__spk.settingsStore.getState();
    settings.set('interfaceScale', 130);
    settings.set('theme', 'light');
    settings.set('language', 'simplifiedChinese');
  });
  await page.getByTestId('trial-matrix-trigger').click();
  const dialog = page.getByTestId('trial-matrix');
  await expect(dialog.getByTestId('matrix-review-1')).toBeEnabled({ timeout: 30000 });
  await expect(dialog.getByTestId('matrix-scope')).toContainText('获准写入 0');
  await dialog.getByTestId('matrix-match').click();
  await expect(dialog.getByTestId('matrix-offset-0')).toBeVisible();
  await page.screenshot({ path: info.outputPath('matched.png') });
  expect(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
  await dialog.getByTestId('matrix-review-1').click();
  await expect(dialog.getByTestId('matrix-differences')).toBeVisible();
  await dialog.getByTestId('matrix-close').click();
});
