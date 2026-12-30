import { expect, test, type Page } from '@playwright/test';
import type * as Session from '../../src/state/session';

const reviewed = (page: Page) => page.evaluate(async () => {
  const path = '/src/state/session.ts';
  const session: typeof Session = await import(path);
  return session.canQuickExportCurrent();
});

async function openEditor(page: Page) {
  await page.addInitScript(() => {
    localStorage.setItem('store:Export/last-used.json', JSON.stringify('jpeg-p3'));
  });
  await page.goto('/?open=&renderDelay=180');
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 30000 });
  await expect.poll(() => reviewed(page)).toBe(true);
}

test('undo before the new draw declines quick export and requires a new click', async ({ page }) => {
  await openEditor(page);
  await page.getByTestId('rotate-right').click();
  await expect.poll(() => reviewed(page), { timeout: 20000 }).toBe(true);
  const click = await page.evaluate(async () => {
    const path = '/src/state/session.ts';
    const session: typeof Session = await import(path);
    const state = session.sessionStore.getState;
    const image = state().imageVersion;
    session.undo();
    document.querySelector<HTMLButtonElement>('[data-testid=quick-current]')!.click();
    return { oldFrame: image === state().imageVersion, rotation: state().sidecar.geometry.quarterTurns,
      started: state().batchExporting };
  });
  expect(click).toEqual({ oldFrame: true, rotation: 0, started: false });
  const status = page.locator('.export-notice');
  await expect(status).toContainText('No file was created');
  await expect.poll(() => reviewed(page), { timeout: 20000 }).toBe(true);
  await expect(status).toContainText('No file was created');
  await page.getByTestId('quick-current').click();
  await expect(status).toContainText('1 exported');
});

test('a lost WebGL canvas cannot confirm even a full image until restoration and redraw', async ({ page }) => {
  await page.addInitScript(() => Object.defineProperty(navigator, 'gpu', { value: undefined }));
  await openEditor(page);
  const canvas = page.locator('[data-testid="canvas"] > canvas').first();
  await canvas.evaluate(async (el: HTMLCanvasElement) => {
    const gl = el.getContext('webgl2')!;
    const ext = gl.getExtension('WEBGL_lose_context')!;
    const lost = new Promise(resolve => el.addEventListener('webglcontextlost', resolve, { once: true }));
    ext.loseContext();
    await lost;
    Object.assign(el, { restoreForTest: () => ext.restoreContext() });
  });
  expect(await reviewed(page)).toBe(false);
  await page.getByTestId('quick-current').click();
  await expect(page.locator('.export-notice')).toContainText('No file was created');
  await canvas.evaluate(el => (el as HTMLCanvasElement & { restoreForTest(): void }).restoreForTest());
  await expect.poll(() => reviewed(page), { timeout: 15000 }).toBe(true);
  await page.getByTestId('quick-current').click();
  await expect(page.locator('.export-notice')).toContainText('1 exported');
});
