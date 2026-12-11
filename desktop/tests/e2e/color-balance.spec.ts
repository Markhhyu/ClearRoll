// WP-3D three-way colour balance in the Grade rail: shadows / midtones /
// highlights share one row, a zone drag edits only its own zone, a double-click
// resets hue and saturation in one undo step, and the balance scalar survives a
// reopen. `balance` is settings[56] on the host; here it only has to reach the
// sidecar and come back.

import { expect, test, type Page } from '@playwright/test';
import type { sessionStore } from '../../src/state/session';

type App = { sessionStore: typeof sessionStore };

/** The software rasteriser in this harness takes seconds per frame. */
const SLOW = { timeout: 25_000 } as const;

const balance = (page: Page) => page.evaluate(() => {
  const s = (window as unknown as { __spk: App }).__spk.sessionStore.getState();
  return s.sidecar.adjustments.colorBalance;
});

async function open(page: Page) {
  await page.goto('/?open=');
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 25_000 });
}

const panel = (page: Page) => page.locator('[data-section=colorbalance]');
const wheel = (page: Page, zone: string) => panel(page).getByTestId(`wheel-${zone}`);
const track = (page: Page, testId: string) => panel(page).getByTestId(testId).locator('.scrub');
const slider = (page: Page, testId: string) => panel(page).getByTestId(testId).getByRole('slider');
const field = (page: Page, testId: string) => panel(page).getByTestId(testId).locator('input');

async function setSlider(page: Page, testId: string, value: string) {
  await field(page, testId).fill(value);
  await field(page, testId).press('Enter');
}

async function drag(page: Page, box: { x: number; y: number; width: number; height: number }, from: number, to: number) {
  await page.mouse.move(box.x + box.width * from, box.y + box.height / 2);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width * to, box.y + box.height / 2, { steps: 8 });
  await page.mouse.up();
}

test('the three tonal wheels share one row and a shadows drag edits only shadows', async ({ page }) => {
  test.slow();
  await open(page);
  for (const zone of ['shadows', 'midtones', 'highlights']) await expect(wheel(page, zone)).toBeVisible();
  // Same row: all three tops line up (they would only wrap under a rail too
  // narrow for the three 78 px wheels).
  const boxes = await Promise.all(['shadows', 'midtones', 'highlights'].map((zone) => wheel(page, zone).boundingBox()));
  expect(boxes.every(Boolean)).toBe(true);
  expect(Math.abs(boxes[0]!.y - boxes[1]!.y)).toBeLessThan(3);
  expect(Math.abs(boxes[1]!.y - boxes[2]!.y)).toBeLessThan(3);

  // Drag the shadows saturation slider left-to-right: it is the only field
  // that may move.
  const sliderTrack = track(page, 'wheel-shadows-saturation');
  await sliderTrack.scrollIntoViewIfNeeded();
  await drag(page, (await sliderTrack.boundingBox())!, 0.2, 0.6);
  await expect.poll(async () => (await balance(page)).shadows.saturation, SLOW).toBeGreaterThan(0);
  await expect(slider(page, 'wheel-shadows-saturation')).toHaveAttribute('aria-valuenow', /^0\.[5-9]/, SLOW);
  expect((await balance(page)).shadows.hue).toBe(0);
  expect((await balance(page)).shadows.luminance).toBe(0);
  expect((await balance(page)).midtones).toEqual({ hue: 0, saturation: 0, luminance: 0 });
  expect((await balance(page)).highlights).toEqual({ hue: 0, saturation: 0, luminance: 0 });
  expect((await balance(page)).balance).toBe(0);

});

test('double-clicking a wheel resets its zone and one undo brings the values back', async ({ page }) => {
  test.slow();
  await open(page);
  const wheelLocator = wheel(page, 'shadows');
  await wheelLocator.scrollIntoViewIfNeeded();
  let area = (await wheelLocator.boundingBox())!;
  // Drag to the left edge for hue 180 at half saturation.
  await page.mouse.move(area.x + area.width / 2, area.y + area.height / 2);
  await page.mouse.down();
  await page.mouse.move(area.x + area.width / 2 - 18, area.y + area.height / 2, { steps: 6 });
  await page.mouse.up();
  await expect.poll(async () => Math.round((await balance(page)).shadows.hue), SLOW).toBe(180);
  expect((await balance(page)).shadows.saturation).toBeCloseTo(0.5, 1);

  // Give saturation a distinct value so the reset and its undo are both visible.
  await setSlider(page, 'wheel-shadows-saturation', '0.6');
  await expect.poll(async () => (await balance(page)).shadows.saturation, SLOW).toBeCloseTo(0.6, 2);

  // Double-click pins a new hue/saturation with the first click, then resets:
  // one undo boundary, so Ctrl+Z returns the pre-double-click hue + saturation.
  await wheelLocator.scrollIntoViewIfNeeded();
  area = (await wheelLocator.boundingBox())!;
  await page.mouse.dblclick(area.x + area.width / 2 + 12, area.y + area.height / 2);
  await expect.poll(async () => {
    const cb = await balance(page);
    return cb.shadows.hue === 0 && cb.shadows.saturation === 0;
  }, SLOW).toBe(true);

  await page.keyboard.press('Control+z');
  await expect.poll(async () => {
    const cb = await balance(page);
    return Math.round(cb.shadows.hue) === 180 && Math.abs(cb.shadows.saturation - 0.6) < 0.01;
  }, SLOW).toBe(true);
});

test('the balance slider reaches the sidecar and survives closing and reopening', async ({ page }) => {
  test.slow();
  await open(page);
  await setSlider(page, 'wheel-balance', '40');
  await expect.poll(async () => (await balance(page)).balance, SLOW).toBe(40);
  expect((await balance(page)).shadows).toEqual({ hue: 0, saturation: 0, luminance: 0 });
  expect((await balance(page)).master).toEqual({ hue: 0, saturation: 0, luminance: 0 });

  // Wait for the debounced sidecar write itself, not just the in-memory state.
  await expect.poll(() => page.evaluate(() => Object.entries(localStorage)
    .filter(([key]) => key.startsWith('sidecar:'))
    .some(([, value]) => {
      try {
        const doc = JSON.parse(value) as { adjustments?: { colorBalance?: { balance?: number } } };
        return doc.adjustments?.colorBalance?.balance === 40;
      } catch { return false; }
    })), SLOW).toBe(true);

  await page.reload();
  await page.getByTestId('module-develop').click();
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 25_000 });
  await expect(slider(page, 'wheel-balance')).toHaveAttribute('aria-valuenow', '40', SLOW);
  expect((await balance(page)).balance).toBe(40);
  await expect(wheel(page, 'shadows')).toBeVisible();
});
