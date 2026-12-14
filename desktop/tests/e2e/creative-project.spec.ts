import { expect, test } from '@playwright/test';

test('plan before import, select a shot and review its original in the project', async ({ page }) => {
  await page.goto('/');
  await page.getByTestId('module-library').click();
  await page.getByTestId('project-open').click();
  await page.getByTestId('project-name').fill('Library after school');
  await page.getByTestId('project-brief').fill('A quiet afternoon');
  await page.getByTestId('project-shot').fill('Window seat');
  await page.getByTestId('project-save').click();
  await expect(page.getByTestId('project-link')).toBeDisabled();
  await page.getByTestId('project-close').click();
  await page.getByTestId('library-import').click();
  await page.getByRole('radio', { name: 'Individual photographs' }).check();
  await page.getByTestId('library-import-format').selectOption('jpeg');
  await page.getByTestId('project-import').selectOption({ index: 1 });
  await page.getByTestId('library-import-start').click();
  await expect(page.getByTestId('library-cell')).toHaveCount(1);
  await page.getByTestId('project-open').click();
  await expect(page.getByTestId('project-source')).toContainText('scan_0008.jpg');
  await expect(page.getByTestId('project-grade')).toHaveCount(1);
  await page.getByTestId('project-desk').getByRole('searchbox').fill('not-found');
  await expect(page.getByTestId('project-source')).toHaveCount(0);
  await page.getByTestId('post-open').click();
  await page.getByTestId('post-detail').fill('A glance over a book.');
  await page.getByTestId('post-generate').click();
  const channel = page.getByTestId('post-channel');
  for (const name of ['douyin', 'instagram', 'wechat', 'zhihu']) {
    await channel.selectOption(name);
    await expect(page.getByTestId('post-body')).toHaveValue('');
    await page.getByTestId('post-generate').click();
    await expect(page.getByTestId('post-body')).not.toHaveValue('');
    if (name === 'douyin') {
      await page.getByTestId('post-music-notes').fill('Guitar');
      await expect(page.getByTestId('post-music')).toContainText('BPM');
    }
  }
  await channel.selectOption('rednote');
  await expect(page.getByTestId('post-body')).toHaveValue(/A glance over a book/);
  await page.getByTestId('post-save').click();
  await expect(page.getByTestId('post-desk').getByRole('status')).toHaveText('Saved in this project');
  await page.keyboard.press('Escape');
  await expect(page.getByTestId('project-desk')).toHaveCount(0);
  await expect(page.getByTestId('library-cell')).toHaveCount(1);
});
