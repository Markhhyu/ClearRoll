import { expect, test, type Page } from '@playwright/test';
import type * as Packs from '../../src/ports/packs';
import type { sessionStore } from '../../src/state/session';

type App = { __spk: { sessionStore: typeof sessionStore } };

async function savedLook(page: Page) {
  return page.evaluate(() => {
    const data = Object.entries(localStorage).find(([key]) => key.startsWith('sidecar:'))?.[1];
    if (!data) return null;
    const doc = JSON.parse(data);
    return [doc.adjustments?.lookLut ?? null, doc.packs?.lut ?? null, doc.adjustments?.hsl?.sat];
  });
}

// The browser fixture exercises pin selection and persistence. Actual pixels
// are covered by the WebView2, Vulkan and host proof checks.
async function openWithLooks(page: Page) {
  await page.goto('/?open=');
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 25_000 });
  await page.evaluate(async () => {
    const path = '/src/ports/packs.ts';
    const url = performance.getEntriesByType('resource').find((r) => new URL(r.name).pathname === path)?.name ?? path;
    const { packPort, installPackPort } = await import(url) as typeof Packs;
    const store = (window as unknown as App).__spk.sessionStore;
    const state = store.getState();
    const installed = ['3.0.0', '2.0.0', '1.0.0'].map((version) => ({
      version, source: { kind: version === '1.0.0' ? 'local' : 'repository' },
    }));
    installPackPort({
      ...packPort(),
      list: async () => ({ root: '', packs: [{
        id: 'org.example.look', name: 'Test Look', kind: 'lut', version: '3.0.0', active: '3.0.0',
        license: null, provenance: null, description: null, path: '', installed,
      }] }),
      lut: async (pin) => ({
        ...pin, title: 'Test Look', size: 17, input: 'linear', output: 'linear',
        domainMin: [0, 0, 0], domainMax: [1, 1, 1], rgb: new Float32Array(3 * 17 ** 3),
      }),
    });
    store.setState({
      hello: state.hello ? { ...state.hello, process_versions: [1, 2] } : state.hello,
      sidecar: { ...state.sidecar, processVersion: 2 },
      settingsOpen: true,
    });
  });
  await page.evaluate(() => (window as unknown as App).__spk.sessionStore.setState({ settingsOpen: false }));
}

test('the PV2 picker clears both saved fields and Paste restores the retained look and HSL', async ({ page }) => {
  test.slow();
  await openWithLooks(page);
  const picker = page.getByTestId('look-lut-select');
  await picker.click();
  const entries = page.getByRole('menuitem');
  await expect(entries).toHaveCount(3);
  await expect(entries.filter({ hasText: '1.0.0' })).toHaveCount(0);
  await entries.filter({ hasText: '2.0.0' }).click();
  const field = page.getByTestId('look-lut-strength').locator('input');
  await field.fill('37');
  await field.press('Enter');
  const saturation = page.getByTestId('hsl-sat').locator('input');
  await page.getByTestId('hsl-band-select').and(page.locator('[data-band="green"]')).click();
  await saturation.fill('28');
  await saturation.press('Enter');
  const pin = { id: 'org.example.look', version: '2.0.0' };
  const saved = [{ ...pin, strength: 37 }, pin, [0, 0, 0, 28, 0, 0, 0, 0]];
  await expect.poll(() => savedLook(page), { timeout: 25_000 }).toEqual(saved);

  const buttons = page.locator('.clipboard-actions button');
  await buttons.nth(0).click();
  await saturation.fill('0');
  await saturation.press('Enter');
  await picker.click();
  await entries.first().click();
  await expect.poll(() => savedLook(page), { timeout: 25_000 }).toEqual([null, null, Array(8).fill(0)]);
  await buttons.nth(1).click();
  await expect.poll(() => savedLook(page), { timeout: 25_000 }).toEqual(saved);
});

test('presets keep the target LUT across process changes and restore it on PV2', async ({ page }) => {
  test.slow();
  await openWithLooks(page);
  const picker = page.getByTestId('look-lut-select');
  const presets = page.locator('[data-section=presets]');
  const toggleVersion = async () => {
    await page.locator('[data-section=film]').getByRole('button', { name: 'More', exact: true }).click();
    await page.getByTestId('linear-process-toggle').click();
  };
  const save = async (name: string) => {
    await presets.getByTestId('preset-name').fill(name);
    await presets.getByTestId('preset-save').click();
    const button = presets.getByTestId('preset-apply').filter({ hasText: name });
    await expect(button).toBeVisible();
    return button;
  };
  const choose = async (version: string) => {
    await picker.click();
    await page.getByRole('menuitem').filter({ hasText: version }).click();
    await expect(picker).toContainText(version);
  };

  await choose('2.0.0');
  const disclosure = presets.locator('.disclosure');
  if (await disclosure.getAttribute('aria-expanded') === 'false') await disclosure.click();
  const linear = await save('Linear source');
  await toggleVersion();
  await expect(picker).toBeHidden();
  const legacy = await save('Legacy source');
  await toggleVersion();
  await choose('3.0.0');
  await legacy.click();
  await expect(picker).toContainText('3.0.0');
  await toggleVersion();
  await expect(picker).toBeHidden();
  await linear.click();
  await toggleVersion();
  await expect(picker).toContainText('3.0.0');
  await linear.click();
  await expect(picker).toContainText('2.0.0');
  const pin = { id: 'org.example.look', version: '2.0.0' };
  await expect.poll(() => savedLook(page), { timeout: 25_000 }).toEqual([{ ...pin, strength: 100 }, pin, Array(8).fill(0)]);
});
