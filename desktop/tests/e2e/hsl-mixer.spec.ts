// The eight-band HSL mixer in the Grade rail: neutral by default, one band per
// edit, one undo step per gesture, and the same values after a reopen. The band
// order is the wire contract (`@shared/adjustments`), so green is index 3.

import { expect, test, type Page } from '@playwright/test';
import type { sessionStore } from '../../src/state/session';

type App = { sessionStore: typeof sessionStore };

const ZERO = [0, 0, 0, 0, 0, 0, 0, 0];
/**
 * The software rasteriser in this harness takes seconds per frame, and a poll
 * runs on the same main thread as the render, so the default 5 s budget is not
 * enough for the sidecar write that follows an edit.
 */
const SLOW = { timeout: 25_000 } as const;

/** The mixer as stored in the sidecar (absent for a document written before WP-3D). */
const mixer = (page: Page) => page.evaluate(() => {
  const s = (window as unknown as { __spk: App }).__spk.sessionStore.getState();
  return s.sidecar.adjustments.hsl ?? null;
});

async function open(page: Page) {
  await page.goto('/?open=');
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 25_000 });
}

const panel = (page: Page) => page.locator('[data-section=hslMixer]');
const band = (page: Page, name: string) => panel(page).locator(`[data-testid=hsl-band-select][data-band=${name}]`);
const slider = (page: Page, testId: string) => panel(page).getByTestId(testId).getByRole('slider');

async function setSlider(page: Page, testId: string, value: string) {
  const field = panel(page).getByTestId(testId).locator('input');
  await field.fill(value);
  await field.press('Enter');
}

test('HSL mixer defaults to the bypass and writes only the selected band', async ({ page }) => {
  test.slow();
  await open(page);
  await expect(panel(page).getByTestId('hsl-band-select')).toHaveCount(8);
  await expect(band(page, 'red')).toHaveAttribute('aria-pressed', 'true');
  // An old document carries no mixer; the current default stores eight zeros.
  const initial = await mixer(page);
  if (initial) {
    expect(initial.hue).toEqual(ZERO);
    expect(initial.sat).toEqual(ZERO);
    expect(initial.lum).toEqual(ZERO);
  }
  for (const id of ['hsl-hue', 'hsl-sat', 'hsl-lum']) await expect(slider(page, id)).toHaveAttribute('aria-valuenow', '0');

  await band(page, 'green').click();
  await expect(band(page, 'green')).toHaveAttribute('aria-pressed', 'true');
  await setSlider(page, 'hsl-sat', '-100');
  await expect.poll(async () => (await mixer(page))?.sat[3], SLOW).toBe(-100);
  const edited = (await mixer(page))!;
  expect(edited.sat).toEqual([0, 0, 0, -100, 0, 0, 0, 0]);
  expect(edited.hue).toEqual(ZERO);
  expect(edited.lum).toEqual(ZERO);

  // Hue and lightness are their own arrays; a band edit never leaks sideways.
  await band(page, 'blue').click();
  await setSlider(page, 'hsl-hue', '40');
  await expect.poll(async () => (await mixer(page))?.hue[5], SLOW).toBe(40);
  expect((await mixer(page))?.sat).toEqual([0, 0, 0, -100, 0, 0, 0, 0]);
  expect((await mixer(page))?.hue).toEqual([0, 0, 0, 0, 0, 40, 0, 0]);
  await setSlider(page, 'hsl-lum', '-30');
  await expect.poll(async () => (await mixer(page))?.lum[5], SLOW).toBe(-30);
  expect((await mixer(page))?.lum).toEqual([0, 0, 0, 0, 0, -30, 0, 0]);
  expect((await mixer(page))?.hue).toEqual([0, 0, 0, 0, 0, 40, 0, 0]);
  // The selector shows the selected band's own stored values.
  await band(page, 'green').click();
  await expect(slider(page, 'hsl-sat')).toHaveAttribute('aria-valuenow', '-100');
  await expect(slider(page, 'hsl-hue')).toHaveAttribute('aria-valuenow', '0');
  await expect(slider(page, 'hsl-lum')).toHaveAttribute('aria-valuenow', '0');
});

test('one mixer slider edit is one undo step', async ({ page }) => {
  test.slow();
  await open(page);
  await band(page, 'green').click();
  await setSlider(page, 'hsl-sat', '-100');
  await expect.poll(async () => (await mixer(page))?.sat[3], SLOW).toBe(-100);

  await page.keyboard.press('Control+z');
  await expect.poll(async () => (await mixer(page))?.sat[3], SLOW).toBe(0);
  expect((await mixer(page))?.sat).toEqual(ZERO);
  // The green band stays selected, so the slider itself reads the restored zero.
  await expect(band(page, 'green')).toHaveAttribute('aria-pressed', 'true');
  await expect(slider(page, 'hsl-sat')).toHaveAttribute('aria-valuenow', '0');
  await expect(slider(page, 'hsl-hue')).toHaveAttribute('aria-valuenow', '0');
  await expect(slider(page, 'hsl-lum')).toHaveAttribute('aria-valuenow', '0');
});

test('the mixer survives closing and reopening the photograph', async ({ page }) => {
  test.slow();
  await open(page);
  await band(page, 'green').click();
  await setSlider(page, 'hsl-sat', '-100');
  await expect.poll(async () => (await mixer(page))?.sat[3], SLOW).toBe(-100);

  // Wait for the debounced sidecar write itself, not just the in-memory state.
  await expect.poll(() => page.evaluate(() => Object.entries(localStorage)
    .filter(([key]) => key.startsWith('sidecar:'))
    .some(([, value]) => {
      try {
        const doc = JSON.parse(value) as { adjustments?: { hsl?: { sat?: number[] } } };
        return doc.adjustments?.hsl?.sat?.[3] === -100;
      } catch { return false; }
    })), SLOW).toBe(true);

  await page.reload();
  await page.getByTestId('module-develop').click();
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 25_000 });
  await expect(panel(page).getByTestId('hsl-band-select')).toHaveCount(8);

  expect((await mixer(page))?.sat).toEqual([0, 0, 0, -100, 0, 0, 0, 0]);
  await band(page, 'green').click();
  await expect(slider(page, 'hsl-sat')).toHaveAttribute('aria-valuenow', '-100');
});
