import { expect, test } from '@playwright/test';
import type { sessionStore } from '../../src/state/session';
import type { DisplaySpace } from '../../src/shared/protocol';

test('the open export proof follows sRGB → Display P3 → sRGB without keeping the old 2D buffer', async ({ page }) => {
  await page.goto('/?open=&allFeatures=1');
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 20_000 });
  // Model the display changes reported by the editor independently of the
  // physical screen attached to the test runner.
  const changeDisplay = (space: DisplaySpace) => page.evaluate((displaySpace) => {
    const app = (window as unknown as { __spk: { sessionStore: typeof sessionStore } }).__spk;
    app.sessionStore.setState({ displaySpace });
  }, space);
  const proof = page.getByTestId('export-proof');
  const bufferSpace = () => proof.evaluate((canvas: HTMLCanvasElement) =>
    canvas.getContext('2d')?.getContextAttributes().colorSpace);

  await changeDisplay('srgb');
  await page.getByTestId('export-button').click();
  await expect(proof).toBeVisible({ timeout: 20_000 });
  expect(await bufferSpace()).toBe('srgb');
  for (const space of ['display-p3', 'srgb'] as const) {
    await changeDisplay(space);
    await expect.poll(bufferSpace, { timeout: 10_000 }).toBe(space);
  }
});
