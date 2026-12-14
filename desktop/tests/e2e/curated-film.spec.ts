import { expect, test } from '@playwright/test';
import type { sessionStore } from '../../src/state/session';

test('leaving a curated look matches picking the same ordinary film directly', async ({ page }) => {
  await page.addInitScript(() => {
    localStorage.setItem('ui2.settings', JSON.stringify({ language: 'english' }));
  });
  await page.goto('/?open=');
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 25_000 });
  const section = page.locator('[data-section=presets]');
  const disclosure = section.locator('.disclosure');
  if (await disclosure.getAttribute('aria-expanded') === 'false') await disclosure.click();
  const airy = section.getByTestId('builtin-preset-apply').filter({ hasText: 'Fuji SP3000' });
  const recipe = () => page.evaluate(() => {
    const { sidecar } = (window as unknown as { __spk: { sessionStore: typeof sessionStore } }).__spk.sessionStore.getState();
    return { params: sidecar.params, adjustments: sidecar.adjustments };
  });
  for (const id of ['fujifilm_provia_100f', 'kodak_ektar_100', 'fujifilm_pro_400h']) {
    const stock = page.getByTestId('film-list').locator('[data-stock="' + id + '"]');
    await stock.click();
    const direct = await recipe();
    expect(direct.params.filmStock).toBe(id);
    await airy.click();
    expect((await recipe()).params.scannerModel).toBe('frontier_sp3000');
    await stock.click();
    await expect.poll(recipe).toEqual(direct);
  }
});
