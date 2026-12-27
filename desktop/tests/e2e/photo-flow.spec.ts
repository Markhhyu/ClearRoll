import { expect, test } from '@playwright/test';
import type { settingsStore } from '../../src/state/settings';

test('source, comparison and review controls share one unobstructed row with quick export', async ({ page }) => {
  await page.goto('/?open=');
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 30_000 });
  const modules = page.getByTestId('module-bar');
  const height = await modules.evaluate(el => el.getBoundingClientRect().height);
  await page.keyboard.press('Control+a');
  await page.getByTestId('flow-pin').click();
  await page.getByTestId('flow-reference').click();
  await expect(page.getByTestId('flow-follow')).toBeVisible();
  for (const language of ['english', 'simplifiedChinese'] as const) {
    await page.evaluate(language => {
      const app = window as unknown as { __spk: { settingsStore: typeof settingsStore } };
      app.__spk.settingsStore.getState().set('language', language);
      app.__spk.settingsStore.getState().set('theme', 'light');
      app.__spk.settingsStore.getState().set('canvasSurround', language === 'english' ? 'dark-gray' : 'mid-gray');
      app.__spk.settingsStore.getState().set('interfaceScale', 130);
    }, language);
    for (const width of [1100, 1440, 1920]) {
      await page.setViewportSize({ width, height: 800 });
      await expect.poll(() => modules.evaluate(el => el.getBoundingClientRect().height)).toBe(height);
      for (const id of ['module-library', 'module-develop', 'module-export', 'theme-switcher', 'flow-pin',
        'flow-reference', 'flow-follow', 'flow-compare', 'flow-preview', 'flow-end', 'quick-current']) {
        const control = page.getByTestId(id);
        await expect(control).toBeInViewport({ ratio: 0.99 });
        // A floating sibling can pass visibility and rectangle checks yet intercept pointer events.
        await control.click({ trial: true, timeout: 4_000 });
      }
      await page.getByTestId('flow-compare').click();
      await expect(page.getByTestId('flow-compare')).toHaveAttribute('aria-pressed', 'true');
      const surround = await page.locator('.canvas-wrap').evaluate(el => getComputedStyle(el).backgroundColor);
      await expect(page.getByTestId('flow-reference-pane')).toHaveCSS('background-color', surround);
      await page.getByTestId('flow-compare').click();
      await page.getByTestId('flow-preview').click();
      await expect(page.getByTestId('flow-preview-dialog')).toBeVisible();
      await page.getByTestId('flow-preview-close').click();
    }
  }
  await page.getByTestId('quick-current').click();
  await expect(page.getByTestId('export-page')).toBeVisible();
});
