import { expect, test, type Page } from '@playwright/test';
import type { sessionStore } from '../../src/state/session';

// WP-3C: opacity, local monochrome and the luma/colour range windows are part
// of the PV2 single-source shader. The panel must write exactly those wire
// fields (the host clamps them), keep them undoable, and stay out of the way on
// an encoded (PV1) photograph, whose pixels must not change.
type App = { __spk: { sessionStore: typeof sessionStore } };

function local(page: Page) {
  return page.evaluate(() => {
    const state = (window as unknown as App).__spk.sessionStore.getState();
    const layer = state.sidecar.adjustments.local?.[0];
    return layer
      ? {
          opacity: layer.opacity, grayscale: layer.grayscale, clarity: layer.clarity,
          lumaLow: layer.lumaLow, lumaHigh: layer.lumaHigh, lumaFeather: layer.lumaFeather,
          colorHue: layer.colorHue, colorTolerance: layer.colorTolerance, colorSaturation: layer.colorSaturation,
          undo: state.undo.length,
        }
      : null;
  });
}

async function setValue(page: Page, testId: string, value: string) {
  const input = page.getByTestId(testId).locator('input');
  await input.fill(value);
  await input.press('Enter');
}

// The in-page mock host renders one encoded pipeline, so it never advertises
// process version 2 and cannot switch to it. The panel gate reads the sidecar's
// version, so the e2e flips that field directly: it is testing which controls
// the panel offers for a linear photograph, not how PV2 reaches the GPU (that
// is covered by the engine parity test).
async function setProcessVersion(page: Page, version: number) {
  await page.evaluate((v) => {
    const store = (window as unknown as App).__spk.sessionStore;
    const state = store.getState();
    // Advertise both versions so the photo is supported, then pick one.
    store.setState({
      hello: state.hello ? { ...state.hello, process_versions: [1, 2] } : state.hello,
      sidecar: { ...state.sidecar, processVersion: v },
    });
  }, version);
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 25_000 });
}

test('mask strength, monochrome and range windows land on the PV2 wire shape', async ({ page }) => {
  await page.goto('/?open=');
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 25_000 });
  await setProcessVersion(page, 2);
  await page.getByTestId('right-rail').getByRole('tab', { name: 'Masks & Frame', exact: true }).click();
  await page.getByTestId('local-add-linear').click();
  await expect(page.getByTestId('local-opacity')).toBeVisible();
  const before = await local(page);

  await setValue(page, 'local-opacity', '50');
  await setValue(page, 'local-grayscale', '70');
  await setValue(page, 'local-clarity', '45');
  await setValue(page, 'local-luma-low', '30');
  await setValue(page, 'local-luma-high', '80');
  await setValue(page, 'local-luma-feather', '10');
  await setValue(page, 'local-color-tolerance', '60');
  await setValue(page, 'local-color-hue', '120');
  await setValue(page, 'local-color-saturation', '25');

  const after = (await local(page))!;
  expect(after).toMatchObject({
    opacity: 0.5, grayscale: 70, clarity: 45,
    lumaLow: 0.3, lumaHigh: 0.8, lumaFeather: 0.1,
    colorHue: 120, colorTolerance: 60, colorSaturation: 0.25,
  });
  expect(after.undo).toBeGreaterThan(before!.undo);

  // Every slider commit is its own history entry, and Ctrl+Z inside a text
  // field is the browser's input undo, so focus leaves the slider first.
  await page.getByTestId('right-rail').getByRole('tab', { name: 'Masks & Frame', exact: true }).click();
  for (let i = 0; i < 12 && (await local(page))!.opacity !== undefined; i++) await page.keyboard.press('Control+z');
  const undone = (await local(page))!;
  expect(undone).toMatchObject({ undo: before!.undo });
  expect(undone.lumaLow).toBeUndefined();

  for (let i = 0; i < 12 && (await local(page))!.colorTolerance !== 60; i++) await page.keyboard.press('Control+Shift+z');
  expect(await local(page)).toMatchObject({ opacity: 0.5, colorTolerance: 60 });

  // The overlay still reports the geometric mask, so `O` and the sliders agree
  // on which pixels the layer covers.
  await page.keyboard.press('o');
  const overlay = page.getByTestId('mask-coverage');
  await expect(overlay).toBeVisible();
  const centre = await overlay.evaluate((node) => {
    const canvas = node as HTMLCanvasElement;
    return Array.from(canvas.getContext('2d')!.getImageData(canvas.width >> 1, canvas.height >> 1, 1, 1).data);
  });
  // The default linear mask ramps 0 -> 1 top to bottom, so the centre is half
  // coverage: 0.5 * 0.55 alpha = 70. The 50 % mask strength above does not
  // darken it, because coverage is the mask and not the grade.
  expect(centre).toEqual([255, 0, 0, 70]);
});

test('an encoded photograph does not offer the PV2 range controls', async ({ page }) => {
  await page.goto('/?open=');
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 25_000 });
  await setProcessVersion(page, 2);
  await page.getByTestId('right-rail').getByRole('tab', { name: 'Masks & Frame', exact: true }).click();
  await page.getByTestId('local-add-linear').click();
  await expect(page.getByTestId('local-opacity')).toBeVisible();

  // Back to the encoded pipeline: the layer keeps its grade sliders, the range
  // block disappears because PV1 ignores those fields.
  await setProcessVersion(page, 1);
  await expect(page.getByTestId('local-opacity')).toHaveCount(0);
  await expect(page.getByTestId('local-exposure')).toBeVisible();
});
