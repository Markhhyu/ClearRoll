import { expect, test } from '@playwright/test';

test('filmstrip context menus handle keyboard choices and dismissal', async ({ page }) => {
  await page.goto('/?open=');
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 25_000 });
  const current = page.locator('.thumb.open');
  const path = await current.getAttribute('data-path');
  await current.click({ button: 'right' });
  const menu = page.getByTestId('filmstrip-menu');
  await expect(menu).toBeVisible();
  await menu.press('Home');
  await expect(menu.getByRole('menuitem', { name: '1 star', exact: true })).toBeFocused();
  await page.keyboard.press('ArrowDown');
  await expect(menu.getByRole('menuitem', { name: '2 stars', exact: true })).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(menu).toHaveCount(0);
  await expect(current).toHaveAttribute('data-path', path!);
  await expect(current.locator('.thumb-badge-stars')).toHaveText('★★');

  await current.click({ button: 'right' });
  await expect(menu).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(menu).toHaveCount(0);
  await expect(current).toHaveAttribute('data-path', path!);
});

test('half-frame menus route keyboard actions to the clicked hole', async ({ page }) => {
  await page.goto('/?open=');
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 25_000 });
  await page.getByTestId('make-pair').click();
  const overlay = page.getByTestId('pair-overlay');
  await expect(overlay).toBeVisible();
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 25_000 });
  const gate = (side: number) => overlay.locator('rect').nth(side);
  const menu = page.getByTestId('pair-context-menu');
  const open = async (side: number) => {
    const box = await gate(side).boundingBox();
    expect(box).not.toBeNull();
    await page.mouse.click(box!.x + box!.width / 2, box!.y + box!.height / 2, { button: 'right' });
    await expect(menu).toBeVisible();
  };
  await open(1);
  await expect(menu.getByRole('menuitem')).toHaveCount(1);
  await page.keyboard.press('Escape');
  await expect(menu).toHaveCount(0);

  await open(0);
  await menu.press('Home');
  await page.keyboard.press('ArrowDown');
  await expect(menu.getByRole('menuitem', { name: 'Crop this frame' })).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(menu).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Done', exact: true })).toBeVisible();
});
