import { readFile } from 'node:fs/promises';
import { expect, test } from '@playwright/test';

test('imports a chosen XMP sidecar and explicitly exports the selected metadata', async ({ page }) => {
  await page.goto('/');
  await page.getByRole('button', { name: 'Import folder…', exact: true }).click();
  await page.getByTestId('library-import-start').click();
  const cell = page.getByTestId('library-cell').first();
  await cell.click();
  const file = page.waitForEvent('filechooser');
  await page.getByTestId('library-xmp-import').click();
  const xmp = `<r:RDF xmlns:r="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
    xmlns:xmp="http://ns.adobe.com/xap/1.0/" xmlns:dc="http://purl.org/dc/elements/1.1/">
    <r:Description xmp:Rating="4"><dc:title><r:Alt><r:li xml:lang="x-default">人像 &amp; 光</r:li></r:Alt></dc:title>
    <dc:subject><r:Bag><r:li>portrait</r:li></r:Bag></dc:subject></r:Description></r:RDF>`;
  await (await file).setFiles({ name: 'author.xmp', mimeType: 'application/rdf+xml', buffer: Buffer.from(xmp) });
  await expect(page.getByTestId('library-meta-title')).toHaveValue('人像 & 光');
  await expect(page.getByTestId('library-meta')).toContainText('portrait');
  await expect(page.getByTestId('library-meta-rating').getByRole('button', { name: '4 star' })).toHaveAttribute('aria-pressed', 'true');
  const download = page.waitForEvent('download');
  await page.getByTestId('library-xmp-export').click();
  const item = await download;
  expect(item.suggestedFilename()).toMatch(/\.xmp$/i);
  const text = await readFile((await item.path())!, 'utf8');
  expect(text).toContain('人像 &amp; 光');
  expect(text).toContain('xmp:Rating="4"');
});
