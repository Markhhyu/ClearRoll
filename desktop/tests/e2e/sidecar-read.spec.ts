import { expect, test } from '@playwright/test';
import type { sessionStore } from '../../src/state/session';

type App = { __spk: { sessionStore: typeof sessionStore } };

test('a failed sidecar read keeps the visible photo selected and permits retry', async ({ page }) => {
  test.slow();
  await page.goto('/?open=');
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 25_000 });
  const editor = () => page.evaluate(() => {
    const { selection, picked, engineSession, lastError } = (window as unknown as App).__spk.sessionStore.getState();
    return { selection, picked, engineSession, lastError };
  });
  const original = await editor();
  const target = page.locator('.thumb').nth(2);
  const path = await target.getAttribute('data-path');
  expect(path).toBeTruthy();
  expect(path).not.toBe(original.selection);
  const key = 'sidecar:' + path;
  await page.evaluate((k) => localStorage.setItem(k, '{'), key);
  await target.click();
  await expect.poll(async () => (await editor()).lastError).toBeTruthy();
  expect(await editor()).toMatchObject({
    selection: original.selection, picked: [original.selection], engineSession: original.engineSession,
  });
  expect(await page.evaluate((k) => localStorage.getItem(k), key)).toBe('{');
  await page.evaluate((k) => localStorage.setItem(k, '{}'), key);
  await target.click();
  await expect.poll(editor, { timeout: 25_000 }).toMatchObject({ selection: path, picked: [path], lastError: null });
});
