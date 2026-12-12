// WP-3D parametric tone sliders in the Grade rail. The four zone sliders are
// not a second pixel path: each move derives a deterministic `curves.luma.points`
// table from `curves.parametric`, which is exactly what the host, the shader
// and the exporter already read. These tests drive the panel the way a
// photographer does and check the stored table, not a screenshot.

import { expect, test, type Page } from '@playwright/test';
import type { sessionStore } from '../../src/state/session';

type App = { sessionStore: typeof sessionStore };

/** The software rasteriser in this harness takes seconds per frame. */
const SLOW = { timeout: 25_000 } as const;

const adjustments = (page: Page) => page.evaluate(() => {
  const s = (window as unknown as { __spk: App }).__spk.sessionStore.getState();
  return s.sidecar.adjustments;
});

async function open(page: Page) {
  await page.goto('/?open=');
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 25_000 });
}

const panel = (page: Page) => page.locator('[data-section=curve]');
const field = (page: Page, testId: string) => panel(page).getByTestId(testId).locator('input');
const slider = (page: Page, testId: string) => panel(page).getByTestId(testId).getByRole('slider');

async function setSlider(page: Page, testId: string, value: string) {
  const input = field(page, testId);
  await input.fill(value);
  await input.press('Enter');
}

/** The nearest row of the stored 256-row curve table. */
function sampleAt(points: readonly (readonly [number, number])[], x: number): number {
  const i = Math.min(points.length - 1, Math.round(x * (points.length - 1)));
  return points[i]![1];
}

/** The three knots the generator places for +60 highlights. */
const HIGHLIGHTS_60: readonly (readonly [number, number])[] = [[0.25, 0.259375], [0.5, 0.5375], [0.75, 0.834375]];

function expectHighlights60(points: readonly (readonly [number, number])[]) {
  expect(points).toHaveLength(256);
  expect(points[0]).toEqual([0, 0]);
  expect(points[255]).toEqual([1, 1]);
  for (const [x, expected] of HIGHLIGHTS_60) {
    expect(Math.abs(sampleAt(points, x) - expected)).toBeLessThan(0.005);
  }
}

test('the curve section defaults to Parametric: neutral sliders and an identity curve', async ({ page }) => {
  test.slow();
  await open(page);

  await expect(panel(page).getByTestId('curve-mode-parametric')).toHaveAttribute('aria-pressed', 'true');
  await expect(panel(page).getByTestId('curve-mode-points')).toHaveAttribute('aria-pressed', 'false');
  // One mode switch, four zone sliders, three guides that split the plot into
  // the four zones; the channel picker belongs to Points mode.
  for (const id of ['param-highlights', 'param-lights', 'param-darks', 'param-shadows']) {
    await expect(slider(page, id)).toHaveAttribute('aria-valuenow', '0');
  }
  await expect(panel(page).locator('[data-testid=curve-guide]')).toHaveCount(3);
  await expect(panel(page).locator('[data-testid=curve-channel]')).toHaveCount(0);

  const curves = (await adjustments(page)).curves;
  expect(curves.parametric).toEqual({ highlights: 0, lights: 0, darks: 0, shadows: 0 });
  expect(curves.luma.points).toEqual([[0, 0], [1, 1]]);

  // The drawn curve is the identity as well: every plotted sample lies on the
  // diagonal of the 200 × 200 plot, i.e. x + y = 200.
  const identity = await page.evaluate(() => {
    const d = document.querySelector('[data-testid=curve-editor] path[fill="none"]')?.getAttribute('d') ?? '';
    const samples = [...d.matchAll(/(-?[\d.]+) (-?[\d.]+)/g)].map((m) => [Number(m[1]), Number(m[2])] as const);
    return samples.length > 2 && samples.every(([x, y]) => Math.abs(x + y - 200) < 1e-6);
  });
  expect(identity).toBe(true);
});

test('a highlights slider edit records the slider and derives the luma table', async ({ page }) => {
  test.slow();
  await open(page);

  await setSlider(page, 'param-highlights', '60');
  await expect.poll(async () => (await adjustments(page)).curves.parametric.highlights, SLOW).toBe(60);

  const curves = (await adjustments(page)).curves;
  expect(curves.parametric).toEqual({ highlights: 60, lights: 0, darks: 0, shadows: 0 });
  // Not the old two-point identity any more, and the three generator knots
  // match +60 highlights.
  expect(curves.luma.points).not.toEqual([[0, 0], [1, 1]]);
  expectHighlights60(curves.luma.points);
  // The sliders only own the luma table.
  expect(curves.rgb).toEqual({ points: [[0, 0], [1, 1]] });
  await expect(slider(page, 'param-highlights')).toHaveAttribute('aria-valuenow', '60');

  // The plot follows the stored table: the middle of the curve now sits above
  // the diagonal (the +60 highlights lift), so the graph is no longer identity.
  const lifted = await page.evaluate(() => {
    const d = document.querySelector('[data-testid=curve-editor] path[fill="none"]')?.getAttribute('d') ?? '';
    const samples = [...d.matchAll(/(-?[\d.]+) (-?[\d.]+)/g)].map((m) => [Number(m[1]), Number(m[2])] as const);
    return samples.some(([x, y]) => x > 20 && x < 180 && y < 200 - x - 2);
  });
  expect(lifted).toBe(true);
});

test('one Ctrl+Z restores the neutral curve after a slider edit', async ({ page }) => {
  test.slow();
  await open(page);
  await setSlider(page, 'param-highlights', '60');
  await expect.poll(async () => (await adjustments(page)).curves.parametric.highlights, SLOW).toBe(60);

  await page.keyboard.press('Control+z');
  await expect.poll(async () => {
    const curves = (await adjustments(page)).curves;
    return curves.parametric.highlights === 0 && curves.luma.points.length === 2;
  }, SLOW).toBe(true);
  const curves = (await adjustments(page)).curves;
  expect(curves.parametric).toEqual({ highlights: 0, lights: 0, darks: 0, shadows: 0 });
  expect(curves.luma.points).toEqual([[0, 0], [1, 1]]);
  await expect(slider(page, 'param-highlights')).toHaveAttribute('aria-valuenow', '0');
});

test('a manual point edit in Points mode clears the slider record but keeps the points', async ({ page }) => {
  test.slow();
  await open(page);
  await setSlider(page, 'param-highlights', '60');
  await expect.poll(async () => (await adjustments(page)).curves.parametric.highlights, SLOW).toBe(60);

  // Switching modes is view state: the 256-point shape stays on screen.
  await panel(page).getByTestId('curve-mode-points').click();
  await expect(panel(page).getByTestId('curve-mode-points')).toHaveAttribute('aria-pressed', 'true');
  await expect(panel(page).locator('[data-testid=curve-channel]')).toHaveCount(5);
  await expect(panel(page).locator('[data-channel=luma]')).toHaveAttribute('aria-pressed', 'true');
  await expect(panel(page).locator('[data-testid=curve-guide]')).toHaveCount(0);
  expect((await adjustments(page)).curves.luma.points).toHaveLength(256);

  const editor = panel(page).getByTestId('curve-editor');
  await editor.scrollIntoViewIfNeeded();
  const box = (await editor.boundingBox())!;
  // Click well off the drawn curve, then drag the new point: this is a manual
  // luma edit, so the slider record can no longer describe the curve.
  await page.mouse.move(box.x + box.width * 0.6, box.y + box.height * 0.15);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width * 0.62, box.y + box.height * 0.3, { steps: 8 });
  await page.mouse.up();

  await expect.poll(async () => {
    const curves = (await adjustments(page)).curves;
    return curves.parametric.highlights === 0 && curves.parametric.lights === 0 &&
      curves.parametric.darks === 0 && curves.parametric.shadows === 0;
  }, SLOW).toBe(true);
  const curves = (await adjustments(page)).curves;
  expect(curves.luma.points.length).toBeGreaterThanOrEqual(256);
  // The manual shape is kept: the record was cleared, the points were not.
  expect(curves.luma.points).not.toEqual([[0, 0], [1, 1]]);
  // Back in Parametric the sliders honestly show neutral: they no longer
  // describe this manual curve, and moving one would start a new shape.
  await panel(page).getByTestId('curve-mode-parametric').click();
  await expect(slider(page, 'param-highlights')).toHaveAttribute('aria-valuenow', '0');
  await expect(panel(page).locator('[data-testid=curve-guide]')).toHaveCount(3);
});

test('the slider position and its curve survive closing and reopening', async ({ page }) => {
  test.slow();
  await open(page);
  await setSlider(page, 'param-highlights', '60');
  await expect.poll(async () => (await adjustments(page)).curves.parametric.highlights, SLOW).toBe(60);

  // Wait for the debounced sidecar write itself, not just the in-memory state.
  await expect.poll(() => page.evaluate(() => Object.entries(localStorage)
    .filter(([key]) => key.startsWith('sidecar:'))
    .some(([, value]) => {
      try {
        const doc = JSON.parse(value) as { adjustments?: { curves?: { parametric?: { highlights?: number } } } };
        return doc.adjustments?.curves?.parametric?.highlights === 60;
      } catch { return false; }
    })), SLOW).toBe(true);

  await page.reload();
  await page.getByTestId('module-develop').click();
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 25_000 });

  // Parametric is the default view, so the stored record shows up in the
  // sliders and the derived table comes back with it.
  await expect(slider(page, 'param-highlights')).toHaveAttribute('aria-valuenow', '60', SLOW);
  const curves = (await adjustments(page)).curves;
  expect(curves.parametric.highlights).toBe(60);
  expectHighlights60(curves.luma.points);
});
