import { expect, test } from '@playwright/test';

test('instant captions, finish, and card visibility follow each saved photograph', async ({ page }) => {
  await page.goto('/?open=');
  const first = page.locator('.thumb[data-path$="DSC_0001.NEF"]');
  const second = page.locator('.thumb[data-path$="DSC_0002.NEF"]');
  const rail = page.getByTestId('right-rail');
  const canvas = page.getByTestId('canvas');
  const edit = page.getByTestId('module-develop');
  const caption = rail.getByTestId('instant-caption-text');
  const gloss = rail.getByTestId('instant-gloss').locator('input');
  const paper = rail.getByTestId('instant-paper');
  const setGloss = async (percent: string) => {
    await gloss.fill(percent);
    await gloss.press('Enter');
    await expect(canvas.getByTestId('instant-gloss')).toHaveCSS('opacity', String(Number(percent) / 100));
  };
  const toInstant = async () => {
    await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 25_000 });
    await page.getByTestId('film-tab-instant').click();
    await page.getByTestId('instant-film-list').locator('[data-stock="polaroid_600"]').click();
    await expect(canvas.getByTestId('instant-card')).toBeVisible();
  };

  await toInstant();
  await rail.getByRole('tab', { name: 'Masks & Frame', exact: true }).click();
  await caption.fill('第一张独立配文');
  await expect(canvas.getByTestId('instant-caption')).toHaveText('第一张独立配文');
  await setGloss('68');
  await paper.click();
  await page.getByRole('menuitem', { name: 'Obsidian', exact: true }).click();
  await expect(paper).toContainText('Obsidian');

  await second.click();
  await expect(second).toHaveClass(/\bopen\b/);
  await toInstant();
  await expect(caption).toHaveValue('');
  await expect(gloss).toHaveValue('35%');
  await expect(paper).toContainText('Stock White');
  await caption.fill('第二张独立配文');
  await setGloss('16');
  const card = rail.getByTestId('instant-card-toggle');
  await card.click();
  await expect(card).toHaveAttribute('aria-checked', 'false');
  await expect(canvas.getByTestId('instant-card')).toHaveCount(0);

  await first.click();
  await expect(card).toHaveAttribute('aria-checked', 'true');
  await expect(caption).toHaveValue('第一张独立配文');
  await expect(gloss).toHaveValue('68%');
  await expect(paper).toContainText('Obsidian');

  await page.reload();
  await edit.click();
  await first.click();
  await expect(canvas.getByTestId('instant-caption')).toHaveText('第一张独立配文');
  await expect(gloss).toHaveValue('68%');
  await second.click();
  await expect(card).toHaveAttribute('aria-checked', 'false');
  await expect(caption).toHaveValue('第二张独立配文');
  await expect(gloss).toHaveValue('16%');
});
