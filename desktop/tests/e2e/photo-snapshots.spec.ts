import { expect, test, type Page } from '@playwright/test';
import type { sessionStore } from '../../src/state/session';

function current(page: Page) {
  return page.evaluate(() => {
    const s = (window as unknown as { __spk: { sessionStore: typeof sessionStore } }).__spk.sessionStore.getState();
    return { path: s.selection, exposure: s.sidecar.adjustments.exposure, turns: s.sidecar.geometry.quarterTurns };
  });
}

test('a named snapshot restores the saved recipe and version after restart', async ({ page }) => {
  // Every version switch re-opens the document and re-renders the live frame;
  // on a software raster that costs seconds per switch, so the default 60 s
  // budget is not enough for the six switches this case performs.
  test.setTimeout(240_000);
  await page.goto('/?open=');
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 25_000 });
  const before = await current(page);
  const history = page.getByTestId('history');
  const versions = history.getByRole('combobox', { name: 'Photo version', exact: true });
  const saved = history.getByRole('combobox', { name: 'Saved snapshots', exact: true });
  const changeExposure = async (value: string) => {
    const exposure = page.getByTestId('adj-exposure').locator('input');
    await exposure.fill(value);
    await exposure.press('Enter');
    await expect.poll(async () => (await current(page)).exposure, { timeout: 30_000 }).toBe(Number(value));
  };
  await page.keyboard.press('Control+h');
  await expect(history.getByRole('button', { name: 'Save snapshot', exact: true })).toBeVisible();
  await history.getByRole('textbox', { name: 'Copy name', exact: true }).fill('Paper proof');
  await history.getByRole('button', { name: 'Create virtual copy', exact: true }).click();
  await page.keyboard.press('Escape');
  await changeExposure('0.5');
  await page.getByTestId('rotate-right').click();
  const reference = await current(page);

  await page.keyboard.press('Control+h');
  await history.getByRole('textbox', { name: 'Snapshot name', exact: true }).fill('Approved look');
  await history.getByRole('button', { name: 'Save snapshot', exact: true }).click();
  await expect(saved.locator('option:checked')).toHaveText('Approved look');
  await page.keyboard.press('Escape');
  await changeExposure('-0.5');
  await page.getByTestId('rotate-right').click();
  expect(await current(page)).not.toEqual(reference);

  await page.keyboard.press('Control+h');
  await versions.selectOption({ label: 'Original' });
  await expect.poll(() => current(page), { timeout: 30_000 }).toEqual(before);
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 25_000 });
  await page.reload();
  await page.getByTestId('module-develop').click();
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 25_000 });
  await page.keyboard.press('Control+h');
  await expect(versions.locator('option:checked')).toHaveText('Original');
  await expect(saved.locator('option:checked')).toHaveText('Approved look');
  await history.getByRole('button', { name: 'Restore snapshot', exact: true }).click();
  await expect(versions.locator('option:checked')).toHaveText('Paper proof');
  await expect.poll(() => current(page), { timeout: 30_000 }).toEqual(reference);
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 25_000 });
  await versions.selectOption({ label: 'Original' });
  await expect.poll(() => current(page), { timeout: 30_000 }).toEqual(before);
});

test('editing the working photo keeps inactive and frozen recipes through restart', async ({ page }) => {
  test.slow();
  const key = 'sidecar:/mock/Roll 01/DSC_0001.NEF';
  const lut = { id: 'org.example.print', version: '2.0.0' };
  const recipe = {
    processVersion: 2,
    adjustments: { local: [{ kind: 'future-mask', weights: [1, 2] }], lookLut: { ...lut, strength: 37 } },
    packs: { lut, custom: { note: 'retain' } },
  };
  const inactive = { id: 'dark', name: 'Dark', recipe };
  const snapshots = [null, { id: 'proof', name: 'Proof', variantId: 'dark', createdAt: '2026-12-10T00:00:00Z', recipe }];
  const original = {
    activeVariantId: 'work',
    variants: [inactive, null, { id: 'work', name: 'Work', recipe: {} }],
    snapshots,
  };
  await page.addInitScript(({ key, original }) => {
    if (!localStorage.getItem(key)) localStorage.setItem(key, JSON.stringify(original));
  }, { key, original });
  await page.goto('/?open=');
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 25_000 });
  const exposure = page.getByTestId('adj-exposure').locator('input');
  await exposure.fill('0.75');
  await exposure.press('Enter');
  const read = () => page.evaluate((key) => JSON.parse(localStorage.getItem(key) ?? '{}'), key);
  await expect.poll(async () => (await read()).adjustments?.exposure, { timeout: 20_000 }).toBe(0.75);
  await page.reload();
  await page.getByTestId('module-develop').click();
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 25_000 });
  expect((await current(page)).exposure).toBe(0.75);
  const saved = await read();
  expect(saved.variants[0]).toEqual(inactive);
  expect(saved.variants[1]).toBeNull();
  expect(saved.variants[2].recipe.adjustments.exposure).toBe(0.75);
  expect(saved.snapshots).toEqual(snapshots);
});
