import { expect, test, type Page } from '@playwright/test';
import type * as Session from '../../src/state/session';
import type { settingsStore } from '../../src/state/settings';
import type * as Host from '../../src/ports/host';

type Harness = {
  __spk: { sessionStore: typeof Session.sessionStore; settingsStore: typeof settingsStore };
  releaseLatitude?: () => void;
  refreshLatitude?: () => void;
};
type Reading = 'suggestion' | 'measured' | 'failed' | 'refresh';

async function aim(page: Page, reading: Reading, narrow: boolean, chinese: boolean) {
  await page.setViewportSize(narrow ? { width: 1100, height: 680 } : { width: 1440, height: 940 });
  await page.addInitScript(({ small, zh }) => {
    localStorage.setItem('ui2.settings', JSON.stringify({
      language: zh ? 'simplifiedChinese' : 'english', interfaceScale: small ? 130 : 100, rightWidth: 280,
    }));
    localStorage.setItem('sidecar:/mock/Roll 01/DSC_0001.NEF', JSON.stringify({ params: {
      autoExposure: false, exposureBaselineEV: .25, exposureCompensationEV: -.5, printBrightnessStops: .75,
    } }));
  }, { small: narrow, zh: chinese });
  await page.goto('/');
  await page.waitForFunction(() => !!(window as unknown as Harness).__spk?.sessionStore.getState().hello);
  await page.evaluate(async (kind) => {
    const hostPath = '/src/ports/host.ts', sessionPath = '/src/state/session.ts';
    const host: typeof Host = await import(hostPath);
    const session: typeof Session = await import(sessionPath);
    const port = host.hostPort();
    const measure = port.sceneLatitude.bind(port);
    let release!: () => void;
    const pending = new Promise<void>((resolve) => { release = resolve; });
    let first = true;
    const next = new Promise<void>((resolve) => {
      if (kind === 'refresh') (window as unknown as Harness).refreshLatitude = resolve;
    });
    port.sceneLatitude = async (...args) => {
      const result = await measure(...args);
      if (kind === 'refresh' && !first) {
        await next;
        // A legal one-sided recommendation for this refreshed measurement.
        return { ...result, suggested: { valid: true, highlight_pull_back: 2.1, shadow_pull_back: 0 } };
      }
      (window as unknown as Harness).releaseLatitude = () => { first = false; release(); };
      await pending;
      if (kind === 'failed') throw new Error('no positive pixels');
      return kind === 'measured' ? { ...result, suggested: { valid: false } } : result;
    };
    await session.openPaths(['/mock/Roll 01']);
  }, reading);
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 25000 });
  await page.getByRole('button', { name: chinese ? '胶片曝光（EV）' : 'Film exposure (EV)', exact: true }).click();
  const slider = page.getByTestId('film-exposure').getByRole('slider');
  await expect(slider).toHaveAttribute('aria-valuenow', '-0.25');
  await page.waitForFunction(() => !!(window as unknown as Harness).releaseLatitude);
  await expect(page.locator('.latitude-plot-empty')).toBeAttached();
  await slider.hover();
  return slider;
}

const state = (page: Page) => page.evaluate(() => {
  const s = (window as unknown as Harness).__spk.sessionStore.getState();
  const p = s.sidecar.params;
  return { base: p.exposureBaselineEV, comp: p.exposureCompensationEV, print: p.printBrightnessStops,
    placement: p.sceneLatitude, undo: s.undo.length, redo: s.redo.length };
});

for (const kind of ['suggestion', 'measured', 'failed'] as const) {
  const sizes = kind === 'suggestion' ? [[false, false], [true, false], [true, true], [false, true]] as const : [[false, false]] as const;
  for (const [narrow, chinese] of sizes) {
    test(`first exposure click stays put as latitude arrives (${kind}, ${narrow ? 'small' : 'normal'}, ${chinese ? 'zh' : 'en'})`, async ({ page }) => {
      const slider = await aim(page, kind, narrow, chinese);
      const before = await state(page);
      const box = (await slider.boundingBox())!;
      const x = box.x + box.width / 2, y = box.y + box.height / 2;
      const note = page.getByTestId('latitude-color-note');
      const apply = page.getByTestId('apply-suggested-placement');
      const focused = await page.evaluateHandle(() => document.activeElement);
      await page.evaluate(() => (window as unknown as Harness).releaseLatitude!());
      if (kind === 'failed') {
        await expect(page.locator('[data-section="latitude"] .unsupported-note')).toBeVisible();
        await expect(note).toHaveCount(0);
      } else {
        await expect(note).toBeAttached();
        await expect(page.locator('.latitude-held strong')).toHaveText('5.70');
        await expect(page.locator('.latitude-stat-num')).toHaveText([/\d+\.\d%/, /\d+\.\d%/, /\d+\.\d%/]);
      }
      if (kind === 'suggestion') await expect(apply).toContainText('(+2.0 / +3.5 EV)');
      else await expect(apply).toHaveCount(0);
      expect(await state(page)).toEqual(before);
      expect(await focused.evaluate((el) => el === document.activeElement)).toBe(true);
      const hit = await slider.evaluate((el, point) => el.contains(document.elementFromPoint(point.x, point.y)), { x, y });
      expect({ hit, box: await slider.boundingBox() }).toEqual({ hit: true, box });
      // Keep the original cursor coordinates. A locator action would aim again.
      await page.keyboard.down('Shift');
      await page.mouse.down();
      expect((await state(page)).base).toBe(.5);
      await page.mouse.move(x + box.width / 16, y);
      await page.mouse.up();
      await page.keyboard.up('Shift');
      const changed = { ...before, base: 1.5, undo: before.undo + 1 };
      expect(await state(page)).toEqual(changed);
      await page.keyboard.press('Control+z');
      expect(await state(page)).toEqual({ ...before, redo: 1 });
      await page.keyboard.press('Control+y');
      expect(await state(page)).toEqual(changed);
      if (kind === 'suggestion') {
        for (const item of [page.locator('.latitude-stats'), note, apply]) {
          await item.scrollIntoViewIfNeeded();
          await expect(item).toBeInViewport({ ratio: .98 });
          const bounds = await item.evaluate((el) => ({
            item: el.className, w: el.clientWidth, h: el.clientHeight, textW: el.scrollWidth, textH: el.scrollHeight,
          }));
          expect(bounds.textW, JSON.stringify(bounds)).toBeLessThanOrEqual(bounds.w + 1);
          expect(bounds.textH, JSON.stringify(bounds)).toBeLessThanOrEqual(bounds.h + 1);
        }
        await apply.click({ trial: true });
      }
    });
  }
}

test('Camera and Latitude remember ordinary folds independently of Solo and the exposure shortcut', async ({ page }) => {
  await page.goto('/?open=');
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 25000 });
  const rail = page.getByTestId('right-rail');
  const camera = rail.locator('[data-section="camera"]');
  const latitude = rail.locator('[data-section="latitude"]');
  const shortcut = page.getByRole('button', { name: 'Film exposure (EV)', exact: true });
  const solo = rail.getByRole('button', { name: 'Solo', exact: true });
  await shortcut.click();
  await camera.locator('.disclosure').click();
  await expect(camera.locator('.section-body')).toHaveCount(0);
  await solo.click();
  await expect(rail.locator('.section-body')).toHaveCount(1);
  await expect(latitude.locator('.section-body')).toBeVisible();
  await shortcut.click();
  await expect(rail.locator('.section-body')).toHaveCount(1);
  await expect(camera.getByTestId('film-exposure')).toBeVisible();
  await solo.click();
  await expect(camera.locator('.section-body')).toHaveCount(0);
  await latitude.locator('.disclosure').click();
  await shortcut.click();
  await expect(camera.getByTestId('film-exposure')).toBeVisible();
  await expect(latitude.locator('.section-body')).toHaveCount(0);
  await solo.click();
  await expect(rail.locator('.section-body')).toHaveCount(1);
  await expect(camera.getByTestId('film-exposure')).toBeVisible();
  await latitude.locator('.disclosure').click();
  await expect(latitude.getByTestId('latitude-color-note')).toBeVisible();
  await solo.click();
  await expect(latitude.locator('.section-body')).toHaveCount(0);
  await expect(camera.getByTestId('film-exposure')).toBeVisible();
});

test('a previous exposure cannot offer an actionable suggestion while measuring again', async ({ page }) => {
  const slider = await aim(page, 'refresh', true, false);
  const apply = page.getByTestId('apply-suggested-placement');
  await page.evaluate(() => (window as unknown as Harness).releaseLatitude!());
  await expect(apply).toBeEnabled();
  await expect(apply).toContainText('(+2.0 / +3.5 EV)');
  await slider.click({ modifiers: ['Shift'] });
  await expect(apply).toBeDisabled();
  const changed = await state(page);
  expect(changed.base).toBe(.5);
  await apply.evaluate((el) => (el as HTMLButtonElement).click());
  expect(await state(page)).toEqual(changed);
  await page.evaluate(() => (window as unknown as Harness).refreshLatitude!());
  await expect(apply).toContainText('(+2.1 / +0.0 EV)');
  await expect(apply).toBeEnabled();
  await apply.click();
  const applied = await state(page);
  expect(applied.placement.highlightPullBack).toBe(2.1);
  expect(applied.placement.shadowPullBack).toBe(0);
  expect(applied.base).toBe(.5);
});

test('a white balance edit invalidates the suggestion before decoding starts', async ({ page }) => {
  await aim(page, 'refresh', false, false);
  const apply = page.getByTestId('apply-suggested-placement');
  await page.evaluate(() => (window as unknown as Harness).releaseLatitude!());
  await expect(apply).toBeEnabled();
  await page.evaluate(() => (window as unknown as Harness).__spk.settingsStore.getState().set('language', 'simplifiedChinese'));
  await expect(apply).toContainText('应用建议置位');
  const pending = await page.evaluate(async () => {
    const path = '/src/state/session.ts';
    const session: typeof Session = await import(path);
    session.setDecode((d) => ({ ...d, whiteBalance: 'Custom', temperature: 4200 }));
    // Observe the store change before the scheduled decode runs.
    await Promise.resolve();
    const button = document.querySelector<HTMLButtonElement>('[data-testid="apply-suggested-placement"]')!;
    return { disabled: button.disabled, decoding: session.sessionStore.getState().redecoding };
  });
  expect(pending).toEqual({ disabled: true, decoding: false });
  await expect(apply).toHaveAttribute('title', /宽容度测量/);
  await expect(page.locator('.latitude-stat-num')).toHaveCount(3);
  await page.evaluate(() => (window as unknown as Harness).refreshLatitude!());
  await expect(apply).toContainText('(+2.1 / +0.0 EV)');
  await expect(apply).toBeEnabled();
  await expect(apply).not.toHaveAttribute('title');
});
