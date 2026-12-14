import { expect, test } from '@playwright/test';
import type * as PackModule from '../../src/ports/packs';

test('settings distinguish browser-only capability gaps and never check updates on opening', async ({ page }) => {
  let updateRequests = 0;
  await page.route('https://api.github.com/**', async (route) => { updateRequests++; await route.abort(); });
  await page.goto('/?open=');
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 25_000 });
  await page.keyboard.press('Control+,');
  const dialog = page.getByTestId('settings');
  await expect(dialog).toBeVisible();
  await expect(dialog.getByRole('button', { name: 'Check for ClearRoll updates' })).toBeDisabled();
  expect(updateRequests).toBe(0);
  await dialog.getByRole('button', { name: 'Memory', exact: true }).click();
  await expect(dialog.getByTestId('memory-ledger')).toBeVisible();
  await expect(dialog.getByText('Available in the desktop application.')).toBeVisible();
  await dialog.getByRole('button', { name: 'Agents', exact: true }).click();
  await expect(dialog.getByText('Available in the desktop application.')).toBeVisible();
  await dialog.getByRole('button', { name: 'Diagnostics', exact: true }).click();
  await expect(dialog.getByRole('button', { name: 'Copy diagnostics' })).toBeVisible();
  await expect(dialog.getByText('Available in the desktop application.')).toBeVisible();
  await expect(dialog.getByRole('button', { name: 'Save diagnostic bundle…' })).toBeDisabled();
  expect(updateRequests).toBe(0);
});

test('content packs show their purpose first and keep management inside each card', async ({ page }) => {
  await page.setViewportSize({ width: 1100, height: 680 });
  await page.goto('/?open=');
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 25_000 });
  await page.evaluate(async () => {
    const path = '/src/ports/packs.ts';
    const loaded = performance.getEntriesByType('resource').find((entry) => new URL(entry.name).pathname === path)?.name ?? path;
    const { packPort, installPackPort } = await import(loaded) as typeof PackModule;
    const app = (window as unknown as { __spk: { settingsStore: { getState(): { set(key: string, value: unknown): void } } } }).__spk;
    const settings = app.settingsStore.getState();
    settings.set('language', 'simplifiedChinese');
    settings.set('interfaceScale', 130);
    const packs = [
      { id: 'app.clearroll.model.big-lama-fp16', name: 'Big-LaMa Fast Object Removal (FP16)', modelTask: 'inpaint-fast' },
      { id: 'app.clearroll.model.birefnet-lite', name: 'BiRefNet Lite Subject Segmentation (FP16)', modelTask: 'subject-segmentation' },
      { id: 'app.clearroll.model.sd15-inpaint-q8', name: 'Smart Object Removal (SD 1.5 Inpaint Q8)', modelTask: 'inpaint-smart' },
    ].map((pack) => ({ ...pack, kind: 'model', version: '1.0.0', active: '1.0.0', provenance: 'measured', license: null, description: null, path: '' }));
    installPackPort({ ...packPort(), list: async () => ({ root: '', packs }) });
  });
  await page.keyboard.press('Control+,');
  const dialog = page.getByTestId('settings');
  await dialog.getByRole('button', { name: '内容包', exact: true }).click();
  await expect(dialog.getByRole('heading', { name: '已安装' })).toBeVisible();
  const cards = dialog.getByTestId('pack-card');
  await expect(cards.getByRole('heading')).toHaveText(['快速移除', 'AI 主体分割', '智能移除']);
  await expect(cards.nth(1)).toContainText('创建主体蒙版');
  await expect(dialog.getByRole('button', { name: '卸载…' })).toHaveCount(0);
  expect(await cards.evaluateAll((items) => items.every((card) => card.scrollWidth <= card.clientWidth))).toBe(true);

  await cards.first().locator('summary').click();
  await expect(cards.first().getByRole('button', { name: '卸载…' })).toBeVisible();
  await expect(dialog.getByRole('button', { name: '卸载…' })).toHaveCount(1);
  await expect(cards.first().getByText('实测', { exact: true })).toBeVisible();
  await expect(dialog.getByRole('button', { name: '完成' })).toBeInViewport();
});
