import { expect, test, type Page } from '@playwright/test';
import type { sessionStore } from '../../src/state/session';

// WP-3C mask list management: the eye hides a layer without deleting it and
// double-click renames it. Both are ordinary sidecar edits, so they undo and
// survive a reopen; the overlay must not draw a hidden mask.
type App = { __spk: { sessionStore: typeof sessionStore } };

function layers(page: Page) {
  return page.evaluate(() => {
    const state = (window as unknown as App).__spk.sessionStore.getState();
    return {
      undo: state.undo.length,
      items: (state.sidecar.adjustments.local ?? []).map((l) => ({
        id: l.id, name: l.name, enabled: l.enabled, exposure: l.exposure,
      })),
    };
  });
}

test('the eye hides a layer without deleting it, and double-click renames it', async ({ page }) => {
  await page.goto('/?open=');
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 25_000 });
  await page.getByTestId('right-rail').getByRole('tab', { name: 'Masks & Frame', exact: true }).click();
  await page.getByTestId('local-add-linear').click();
  await page.getByTestId('local-add-radial').click();
  const before = await layers(page);
  expect(before.items).toHaveLength(2);

  // Hide the first mask: the layer stays, the eye flips and it is one edit.
  const eye = page.getByTestId('local-layer-eye-0');
  await expect(eye).toHaveAttribute('aria-checked', 'true');
  await eye.click();
  await expect(eye).toHaveAttribute('aria-checked', 'false');
  const hidden = await layers(page);
  expect(hidden.items).toHaveLength(2);
  expect(hidden.items[0]).toMatchObject({ enabled: false });
  expect(hidden.items[1]!.enabled).not.toBe(false);
  expect(hidden.undo).toBe(before.undo + 1);
  await expect(page.getByTestId('local-layer-0')).toHaveAttribute('data-hidden', 'true');

  // Select the hidden one and ask for its overlay: `O` must draw nothing even
  // though the layer is still in the list.
  await page.getByTestId('local-layer-0').click();
  await page.keyboard.press('o');
  // The overlay stays mounted but never paints, so the canvas is not visible.
  await expect(page.getByTestId('mask-coverage')).toBeHidden();
  await page.keyboard.press('o');

  // Undo puts the eye back.
  await page.getByTestId('right-rail').getByRole('tab', { name: 'Masks & Frame', exact: true }).click();
  await page.keyboard.press('Control+z');
  await expect(eye).toHaveAttribute('aria-checked', 'true');
  expect((await layers(page)).undo).toBe(before.undo);

  // Rename: double-click the label, type, Enter. The chip shows the new name.
  await page.getByTestId('local-layer-0').locator('.local-chip-label').dblclick();
  const field = page.getByTestId('local-rename-0');
  await expect(field).toBeVisible();
  await field.fill('Skin glow');
  await field.press('Enter');
  await expect(page.getByTestId('local-layer-0')).toContainText('Skin glow');
  const renamed = await layers(page);
  expect(renamed.items[0]!.name).toBe('Skin glow');
  expect(renamed.undo).toBe(before.undo + 1);

  // Escape abandons an edit without touching the sidecar.
  await page.getByTestId('local-layer-0').locator('.local-chip-label').dblclick();
  await page.getByTestId('local-rename-0').fill('Discarded');
  await page.getByTestId('local-rename-0').press('Escape');
  expect((await layers(page)).items[0]!.name).toBe('Skin glow');

  // The rename survives a reopen through the sidecar, not just React state.
  await page.reload();
  await page.getByTestId('module-develop').click();
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 25_000 });
  await page.getByTestId('right-rail').getByRole('tab', { name: 'Masks & Frame', exact: true }).click();
  await expect(page.getByTestId('local-layer-0')).toContainText('Skin glow');
});
