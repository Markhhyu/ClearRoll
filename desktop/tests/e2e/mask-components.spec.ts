import { expect, test, type Page } from '@playwright/test';
import type { sessionStore } from '../../src/state/session';

// WP-3C boolean masks: extra shapes fold into the selected mask, so one grade
// covers "the gradient minus the circle". The panel writes them to the sidecar,
// `O` previews the combined coverage, and they undo per action.
type App = { __spk: { sessionStore: typeof sessionStore } };

function layer(page: Page) {
  return page.evaluate(() => {
    const state = (window as unknown as App).__spk.sessionStore.getState();
    const first = state.sidecar.adjustments.local?.[0];
    return first
      ? { undo: state.undo.length, components: (first.components ?? []).map((c) => ({ op: c.op, kind: c.kind, radius: c.radius })) }
      : null;
  });
}

async function useLinearProcess(page: Page) {
  await page.evaluate(() => {
    const store = (window as unknown as App).__spk.sessionStore;
    const state = store.getState();
    store.setState({
      hello: state.hello ? { ...state.hello, process_versions: [1, 2] } : state.hello,
      sidecar: { ...state.sidecar, processVersion: 2 },
    });
  });
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 25_000 });
}

test('boolean shapes fold into one mask and undo per action', async ({ page }) => {
  await page.goto('/?open=');
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 25_000 });
  await useLinearProcess(page);
  await page.getByTestId('right-rail').getByRole('tab', { name: 'Masks & Frame', exact: true }).click();
  await page.getByTestId('local-add-linear').click();
  const before = await layer(page);
  await expect(page.getByTestId('local-component-add-subtract')).toBeVisible();

  // The default linear mask ramps 0 -> 1 top to bottom, so the bottom edge is
  // fully covered. A subtract ellipse in the bottom centre must clear it.
  await page.keyboard.press('o');
  const overlay = page.getByTestId('mask-coverage');
  await expect(overlay).toBeVisible();
  const alphaAt = (x: number, y: number) => overlay.evaluate((node, point) => {
    const canvas = node as HTMLCanvasElement;
    return canvas.getContext('2d')!.getImageData(Math.floor(point.x * canvas.width), Math.floor(point.y * canvas.height), 1, 1).data[3];
  }, { x, y });
  await expect.poll(() => alphaAt(0.5, 0.9)).toBe(140);

  await page.getByTestId('local-component-add-subtract').click();
  const added = await layer(page);
  expect(added!.components).toEqual([{ op: 'subtract', kind: 'radial', radius: 0.3 }]);
  expect(added!.undo).toBe(before!.undo + 1);
  // Move it onto the bottom edge and grow it: the coverage there goes away.
  await page.getByTestId('local-component-cy-0').locator('input').fill('0.8');
  await page.getByTestId('local-component-cy-0').locator('input').press('Enter');
  await page.getByTestId('local-component-radius-0').locator('input').fill('0.3');
  await page.getByTestId('local-component-radius-0').locator('input').press('Enter');
  await expect.poll(() => alphaAt(0.5, 0.8)).toBe(0);
  // Away from the ellipse the gradient is untouched.
  expect(await alphaAt(0.03, 0.9)).toBeGreaterThan(100);

  // Switch the operator to union: the shape now adds coverage instead of
  // carving it out, so the ellipse's own area is fully covered again.
  await page.getByTestId('local-component-op-0').click();
  await page.getByRole('menuitem', { name: 'Union', exact: true }).click();
  await expect.poll(async () => (await layer(page))!.components[0]!.op).toBe('union');
  await expect.poll(() => alphaAt(0.5, 0.8)).toBe(140);

  // Removing the shape restores the plain gradient in one undo step.
  await page.getByTestId('local-component-remove-0').click();
  await expect.poll(async () => (await layer(page))!.components).toEqual([]);
  await expect.poll(() => alphaAt(0.5, 0.9)).toBe(140);
});
