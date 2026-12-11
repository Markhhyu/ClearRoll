import { expect, test, type Page } from '@playwright/test';
import type { sessionStore } from '../../src/state/session';

function currentFrame(page: Page) {
  return page.evaluate(() => {
    const s = (window as unknown as { __spk: { sessionStore: typeof sessionStore } }).__spk.sessionStore.getState();
    return { path: s.selection, exposure: s.sidecar.adjustments.exposure, count: s.frames.length };
  });
}

test('two virtual copies keep independent recipes on the same RAW across restart', async ({ page }) => {
  // Every version switch re-opens the document and re-renders the live frame;
  // on a software raster that costs seconds per switch, so the default 60 s
  // budget is not enough for this case's switches plus the reload.
  test.setTimeout(240_000);
  await page.goto('/?open=');
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 25_000 });
  const source = await currentFrame(page);
  const dialog = page.getByTestId('history');
  const versions = dialog.getByRole('combobox', { name: 'Photo version', exact: true });
  const title = dialog.getByRole('textbox', { name: 'Copy name', exact: true });
  const add = dialog.getByRole('button', { name: 'Create virtual copy', exact: true });
  const exposure = page.getByTestId('adj-exposure').locator('input');
  const create = async (name: string) => {
    await page.keyboard.press('Control+h');
    await expect(dialog).toBeVisible();
    await expect(add).toBeVisible();
    await title.fill(name);
    await add.click();
    await expect(versions.locator('option:checked')).toHaveText(name);
    await page.keyboard.press('Escape');
  };
  const adjust = async (value: string) => {
    await exposure.fill(value);
    await exposure.press('Enter');
    await expect.poll(async () => (await currentFrame(page)).exposure, { timeout: 30_000 }).toBe(Number(value));
  };
  await create('Bright print');
  await adjust('0.5');
  await create('Dark print');
  await adjust('-0.5');

  await page.keyboard.press('Control+h');
  await expect(versions.locator('option')).toHaveText(['Original', 'Bright print', 'Dark print']);
  await versions.selectOption({ label: 'Original' });
  await expect.poll(() => currentFrame(page), { timeout: 30_000 }).toEqual(source);
  await versions.selectOption({ label: 'Bright print' });
  await expect.poll(() => currentFrame(page), { timeout: 30_000 }).toEqual({ ...source, exposure: .5 });
  await versions.selectOption({ label: 'Dark print' });
  await expect.poll(() => currentFrame(page), { timeout: 30_000 }).toEqual({ ...source, exposure: -.5 });
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 25_000 });

  await page.reload();
  await page.getByTestId('module-develop').click();
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 25_000 });
  await expect.poll(() => currentFrame(page), { timeout: 30_000 }).toEqual({ ...source, exposure: -.5 });
  await page.keyboard.press('Control+h');
  await expect(versions.locator('option:checked')).toHaveText('Dark print');
  await versions.selectOption({ label: 'Bright print' });
  await expect.poll(() => currentFrame(page), { timeout: 30_000 }).toEqual({ ...source, exposure: .5 });
});
