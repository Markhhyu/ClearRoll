import { expect, test, type Page } from '@playwright/test';
import type { sessionStore } from '../../src/state/session';

const paths = [1, 2, 3].map(i => '/mock/Roll 01/DSC_000' + i + '.NEF');
type Harness = {
  __CLEARROLL_TEST__: {
    setSettings(value: { language: string; interfaceScale: number }): void;
    librarySetRating(rating: number, items: string[]): Promise<void>;
    photoFlow(): { targets: string[] };
  };
  __spk: { sessionStore: typeof sessionStore };
};
const read = (page: Page) => page.evaluate(paths => {
  const s = (window as unknown as Harness).__spk.sessionStore.getState();
  return { current: s.selection, picks: s.picked, sidecar: s.sidecar, undo: s.undo, redo: s.redo,
    saved: paths.map(path => localStorage.getItem('sidecar:' + path)) };
}, paths);

async function open(page: Page, language: 'english' | 'simplifiedChinese') {
  await page.setViewportSize({ width: 1100, height: 800 });
  await page.addInitScript(paths => paths.forEach((path, i) => {
    const params = { filmStock: 'kodak_vision3_50d', printStock: i ? 'kodak_2383' : 'kodak_2393',
      printBrightnessStops: [.75, -.5, 0][i], autoExposure: false, extendedDynamicRange: false,
      exposureBaselineEV: i ? .25 : 0, exposureCompensationEV: i ? -.5 : 0 };
    localStorage.setItem('sidecar:' + path, JSON.stringify({ processVersion: 1, params,
      decode: { whiteBalance: 'Custom', temperature: i ? 6400 : 5500 },
      adjustments: { exposure: i ? 1 : 0, temperature: i ? -7 : 10 } }));
  }), paths);
  await page.goto('/?open=&allFeatures=1&testBridge=1');
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 30000 });
  await page.waitForFunction(() => !!(window as unknown as Harness).__CLEARROLL_TEST__);
  await page.evaluate(async ({ paths, language }) => {
    const app = (window as unknown as Harness).__CLEARROLL_TEST__;
    app.setSettings({ interfaceScale: 130, language });
    await app.librarySetRating(5, [paths[0]!, paths[2]!]);
  }, { paths, language });
  await page.keyboard.press('Control+a');
  await page.getByTestId('flow-pin').click();
  await page.getByTestId('filmstrip-rating-filter').selectOption('5');
  await expect.poll(() => page.evaluate(() => (window as unknown as Harness).__CLEARROLL_TEST__.photoFlow().targets))
    .toEqual([paths[2]]);
  await page.getByTestId('flow-preview').click();
  const row = page.getByTestId('flow-preview-row');
  await expect(row).toHaveAttribute('data-result', 'same');
  const before = await read(page);
  expect(before.picks).toContain(paths[1]);
  await page.getByTestId('flow-print').click();
  await expect(row).toHaveAttribute('data-result', 'print');
  return before;
}

for (const language of ['english', 'simplifiedChinese'] as const) {
  test('print comparison isolates C at 130% in ' + language, async ({ page }, info) => {
    const before = await open(page, language);
    const row = page.getByTestId('flow-preview-row');
    await expect(row).toHaveCount(1);
    await expect(row).toHaveAttribute('data-path', paths[2]!);
    await expect(row.locator('[data-changed=true]')).toHaveCount(2);
    await expect(row.locator('[data-field=paper] td')).toContainText(['kodak_2383', 'kodak_2393']);
    await expect(row.locator('[data-field=stops] td')).toHaveText(['0.00 EV', '+0.75 EV']);
    await expect(row.getByTestId('flow-print-kept')).toHaveText(/\+0\.25 EV.*-0\.50 EV.*\+1\.00 EV.*6400 K/);
    const dialog = page.getByTestId('flow-preview-dialog');
    expect(await dialog.evaluate(el => [el, ...el.querySelectorAll('.flow-list, table, th, td')]
      .filter(e => e.scrollWidth > e.clientWidth + 2).length)).toBe(0);
    await dialog.screenshot({ path: info.outputPath(language + '.png') });
    await page.getByTestId('flow-preview-close').click();
    expect(await read(page)).toEqual(before);
    await page.getByTestId('filmstrip-rating-filter').selectOption('0');
    await page.getByTestId('flow-preview').click();
    await page.getByTestId('flow-print').click();
    await expect(row).toHaveCount(1);
    await expect(row).toHaveAttribute('data-path', paths[2]!);
    await page.getByTestId('flow-preview-refresh').click();
    await expect(row).toHaveCount(before.picks.length - 1);
    await expect(page.locator('[data-print-issue=unsaved]').first()).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(dialog).toHaveCount(0);
    expect(await read(page)).toEqual(before);
  });
}

test('on focus a new process or a changed source removes the previous print result', async ({ page }) => {
  await open(page, 'english');
  const change = (i: number) => page.evaluate(image => {
    const key = 'sidecar:' + image;
    const doc = JSON.parse(localStorage.getItem(key)!);
    doc.params.scanFilm = true;
    localStorage.setItem(key, JSON.stringify(doc));
    window.dispatchEvent(new Event('focus'));
  }, paths[i]);
  await change(2);
  await expect(page.getByTestId('flow-preview-row')).toHaveAttribute('data-print-issue', 'process');
  await expect(page.getByTestId('flow-preview-dialog').locator('table')).toHaveCount(0);
  await change(0);
  await expect(page.getByTestId('flow-preview-dialog').getByRole('alert')).toBeVisible();
  await expect(page.getByTestId('flow-preview-row')).toHaveCount(0);
});
