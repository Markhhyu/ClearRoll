import { expect, test } from '@playwright/test';

test('compares, surveys and pins a reference without moving originals out of the catalogue', async ({ page }) => {
  await page.goto('/');
  await page.getByRole('button', { name: 'Import folder…', exact: true }).click();
  await page.getByTestId('library-import-start').click();
  const cards = page.getByTestId('library-cell');
  await expect(cards).toHaveCount(8, { timeout: 20_000 });
  const names = await cards.locator('.library-cell-name').allTextContents();

  await cards.first().click();
  await cards.nth(2).click({ modifiers: ['Shift'] });
  await page.keyboard.press('c');
  const compare = page.getByTestId('library-compare');
  await expect(compare.getByTestId('library-review-caption')).toHaveText(names.slice(0, 2));
  await compare.getByRole('button', { name: 'Close', exact: true }).click();
  await expect(compare).toHaveCount(0);
  await expect(cards.and(page.locator('.is-selected'))).toHaveCount(3);

  await page.keyboard.press('n');
  const survey = page.getByTestId('library-survey');
  await expect(survey.getByTestId('library-review-caption')).toHaveText(names.slice(0, 3));
  await survey.getByRole('button', { name: `Exclude ${names[2]}`, exact: true }).click();
  await expect(survey.getByTestId('library-review-caption')).toHaveText(names.slice(0, 2));
  await page.keyboard.press('Escape');
  await expect(cards).toHaveCount(8);
  await expect(cards.and(page.locator('.is-selected'))).toHaveCount(2);

  await cards.first().click();
  const review = page.getByTestId('library-review-menu');
  await review.click();
  await page.getByRole('menuitem', { name: 'Set as reference', exact: true }).click();
  await cards.nth(1).click();
  await review.click();
  await page.getByRole('menuitem', { name: 'Reference view', exact: true }).click();
  const reference = page.getByTestId('library-reference');
  await expect(reference.getByTestId('library-review-caption')).toHaveText(names.slice(0, 2));
  await page.keyboard.press('ArrowRight');
  await expect(reference.getByTestId('library-review-caption')).toHaveText([names[0]!, names[2]!]);
  await page.keyboard.press('Escape');
  await expect(cards.nth(2)).toHaveClass(/is-selected/);

  await page.keyboard.press('ControlOrMeta+a');
  await page.keyboard.press('n');
  await expect(survey.getByTestId('library-review-caption')).toHaveText(names.slice(0, 6));
  await survey.getByRole('button', { name: 'Next page' }).click();
  await expect(survey.getByTestId('library-review-caption')).toHaveText(names.slice(6));
  await page.keyboard.press('Escape');
  await expect(cards.and(page.locator('.is-selected'))).toHaveCount(8);
});
