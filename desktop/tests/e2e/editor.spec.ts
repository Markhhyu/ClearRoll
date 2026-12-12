// Layout and behaviour of the editor against the in-page mock host.

import { expect, test, type Page } from '@playwright/test';

async function openRoll(page: Page) {
  await page.goto('/?open=');
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 20_000 });
}

const state = (page: Page, expr: string) =>
  page.evaluate((e) => {
    const s = (window as unknown as { __spk: { sessionStore: { getState(): unknown } } }).__spk.sessionStore.getState();
    return new Function('s', `return ${e}`)(s);
  }, expr);

test('the window: two rails, the bar, the canvas, the filmstrip', async ({ page }) => {
  await openRoll(page);
  await expect(page.getByTestId('left-rail')).toContainText('Film and Print');
  await expect(page.getByTestId('right-rail')).toContainText('Parameters');
  await expect(page.locator('.thumb')).toHaveCount(8);
  await expect(page.getByTestId('histogram')).toBeVisible();
  await expect(page.getByTestId('navigator').locator('canvas')).toBeVisible();
});

test('the histogram stays above Parameters on all four tabs and scales with the sidebar', async ({ page }) => {
  await page.setViewportSize({ width: 1600, height: 960 });
  await openRoll(page);
  const rail = page.getByTestId('right-rail');
  const plot = rail.getByTestId('histogram');
  const card = plot.locator('..');
  const hide = page.getByTestId('histogram-hide');
  const header = rail.locator('.rail-header');
  await expect(plot).toBeVisible();
  await expect(page.getByTestId('canvas').getByTestId('histogram')).toHaveCount(0);
  await rail.getByRole('tab', { name: 'Negative', exact: true }).click();
  await expect(rail.getByTestId('latitude-plot')).toBeVisible();
  for (const name of ['Film & Print', 'Masks & Frame', 'Grade']) {
    await rail.getByRole('tab', { name, exact: true }).click();
    await expect(rail.getByTestId('latitude-plot')).toHaveCount(0);
    await expect(plot).toBeVisible();
  }
  const dimensions = async () => ({
    card: (await card.boundingBox())!,
    plot: (await plot.boundingBox())!,
    button: (await hide.boundingBox())!,
  });
  const full = await dimensions();
  for (const viewport of [{ width: 1600, height: 680 }, { width: 1100, height: 680 }]) {
    await page.setViewportSize(viewport);
    const small = await dimensions();
    const scale = small.plot.width / full.plot.width;
    expect(scale).toBeLessThan(0.95);
    expect(scale).toBeGreaterThan(0.5);
    expect(small.plot.height / full.plot.height).toBeCloseTo(scale, 2);
    expect(small.card.width / full.card.width).toBeCloseTo(scale, 2);
    expect(small.card.height / full.card.height).toBeCloseTo(scale, 2);
    expect(small.button.width / full.button.width).toBeCloseTo(scale, 2);
    expect(small.button.height / full.button.height).toBeCloseTo(scale, 2);
    const area = (await rail.boundingBox())!;
    expect(small.card.x).toBeGreaterThan(area.x);
    expect(small.card.x + small.card.width).toBeLessThan(area.x + area.width);
    expect(small.card.y + small.card.height).toBeLessThanOrEqual((await header.boundingBox())!.y);
  }

  const expandedHeader = (await header.boundingBox())!.y;
  await card.hover();
  await hide.click();
  await expect(plot).toHaveCount(0);
  expect((await header.boundingBox())!.y).toBeLessThan(expandedHeader);
  await rail.getByTestId('histogram-toggle').click();
  await expect(plot).toBeVisible();

  await hide.press('Enter');
  await expect(plot).toHaveCount(0);
  await rail.getByTestId('histogram-toggle').press('Enter');
  await expect(plot).toBeVisible();
});

test('the histogram shows neutral RGB overlap and muted color across themes', async ({ page }) => {
  await openRoll(page);
  const plot = page.getByTestId('histogram');
  for (const theme of ['dark', 'light', 'paper'] as const) {
    await page.evaluate((value) => {
      const app = (window as unknown as { __spk: { settingsStore: { getState(): { set(key: string, value: string): void } } } }).__spk;
      app.settingsStore.getState().set('theme', value);
    }, theme);
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme);
    const shot = await plot.screenshot();
    const counts = await page.evaluate(async ({ png, theme }) => {
      const image = new Image();
      image.src = `data:image/png;base64,${png}`;
      await image.decode();
      const canvas = document.createElement('canvas');
      canvas.width = image.width;
      canvas.height = image.height;
      const ctx = canvas.getContext('2d')!;
      ctx.drawImage(image, 0, 0);
      const pixels = ctx.getImageData(0, 0, canvas.width, canvas.height).data;
      let neutralOverlap = 0;
      let mutedColor = 0;
      let harshColor = 0;
      for (let i = 0; i < pixels.length; i += 4) {
        const rgb = pixels.subarray(i, i + 3);
        const low = Math.min(...rgb);
        const high = Math.max(...rgb);
        const chroma = high - low;
        if (chroma <= 15 && (theme === 'dark' ? low > 125 && high < 195 : low > 65 && high < 140)) neutralOverlap++;
        if (chroma >= 20 && chroma <= 80) mutedColor++;
        if (chroma > 95 || (theme === 'dark' && low > 215)) harshColor++;
      }
      const total = pixels.length / 4;
      return { neutralOverlap: neutralOverlap / total, mutedColor: mutedColor / total, harshColor: harshColor / total };
    }, { png: shot.toString('base64'), theme });
    expect(counts.neutralOverlap, theme).toBeGreaterThan(0.01);
    expect(counts.mutedColor, theme).toBeGreaterThan(0.015);
    expect(counts.harshColor, theme).toBeLessThan(0.005);
  }
});

test('filmstrip wheel browses horizontally without selecting; clicking still opens a frame', async ({ page }) => {
  await openRoll(page);
  const strip = page.locator('.filmstrip-cells');
  const selected = await state(page, 's.selection');
  const picked = await state(page, 's.picked');
  await strip.hover();
  await page.mouse.wheel(0, 320);
  await expect.poll(() => strip.evaluate((el) => el.scrollLeft)).toBeGreaterThan(0);
  expect(await state(page, 's.selection')).toBe(selected);
  expect(await state(page, 's.picked')).toEqual(picked);
  await page.mouse.wheel(0, -1000);
  await expect.poll(() => strip.evaluate((el) => el.scrollLeft)).toBe(0);
  await page.mouse.wheel(240, 0);
  await expect.poll(() => strip.evaluate((el) => el.scrollLeft)).toBeGreaterThan(0);
  expect(await state(page, 's.selection')).toBe(selected);
  const target = page.locator('.thumb').nth(2);
  const path = await target.getAttribute('data-path');
  await target.click();
  await expect.poll(() => state(page, 's.selection')).toBe(path);
});

test('reopening one file after restart does not bring the previous roll back', async ({ page }) => {
  await openRoll(page);
  await expect(page.locator('.thumb')).toHaveCount(8);
  await page.evaluate(() => {
    const app = (window as unknown as { __spk: { settingsStore: { getState(): { set(k: string, v: string): void } } } }).__spk;
    app.settingsStore.getState().set('lastFolder', '/mock/Roll 01');
  });
  await page.goto('/');
  await expect.poll(() => state(page, 's.hostState.phase')).toBe('ready');
  await expect(page.locator('.thumb')).toHaveCount(0);
  await page.evaluate(() => {
    (window as unknown as { __spkOpenPaths(p: string[]): void }).__spkOpenPaths(['/mock/Roll 01/new.ARW']);
  });
  await expect(page.locator('.thumb')).toHaveCount(1);
  await expect(page.locator('.thumb')).toContainText('new.ARW');
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 20_000 });
  expect(await state(page, 's.frames.map(f => f.path)')).toEqual(['/mock/Roll 01/new.ARW']);
});

test('a film edit reaches the sidecar and the engine', async ({ page }) => {
  await openRoll(page);
  await page.locator('[data-stock="kodak_gold_200"]').click();
  expect(await state(page, 's.sidecar.params.filmStock')).toBe('kodak_gold_200');
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 20_000 });
  await page.keyboard.press('Control+z');
  expect(await state(page, 's.sidecar.params.filmStock')).toBe('kodak_portra_400');
});

test('a slide selection enables direct scanning, retains the paper and undoes as one edit', async ({ page }) => {
  await openRoll(page);
  const paper = await state(page, 's.sidecar.params.printStock');
  const version = await state(page, 's.imageVersion');
  await page.locator('[data-stock="fujifilm_provia_100f"]').click();
  expect(await state(page, 's.sidecar.params.scanFilm')).toBe(true);
  expect(await state(page, 's.sidecar.params.printStock')).toBe(paper);
  await expect.poll(() => state(page, 's.imageVersion')).toBeGreaterThan(version as number);
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 20_000 });
  await page.keyboard.press('Control+z');
  expect(await state(page, 's.sidecar.params.filmStock')).toBe('kodak_portra_400');
  expect(await state(page, 's.sidecar.params.scanFilm')).toBe(false);
  expect(await state(page, 's.sidecar.params.printStock')).toBe(paper);
});

test('returning from a slide selects the negative target paper and restores the print stage', async ({ page }) => {
  await openRoll(page);
  const paper = await state(page, 's.sidecar.params.printStock');
  await page.locator('[data-stock="fujifilm_provia_100f"]').click();
  expect(await state(page, 's.sidecar.params.scanFilm')).toBe(true);
  await page.locator('[data-stock="kodak_ektar_100"]').click();
  expect(await state(page, 's.sidecar.params.scanFilm')).toBe(false);
  expect(await state(page, 's.sidecar.params.printStock')).toBe('kodak_portra_endura');
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 25_000 });
  await page.keyboard.press('Control+z');
  expect(await state(page, 's.sidecar.params.filmStock')).toBe('fujifilm_provia_100f');
  expect(await state(page, 's.sidecar.params.scanFilm')).toBe(true);
  expect(await state(page, 's.sidecar.params.printStock')).toBe(paper);
});

test('trap 32: an arrow typed in a field does not change the frame', async ({ page }) => {
  await openRoll(page);
  const first = await state(page, 's.selection');
  await page.getByRole('button', { name: 'Film exposure (EV)', exact: true }).click();
  const field = page.getByRole('textbox', { name: 'Film Exposure value' });
  await field.click();
  await page.keyboard.press('ArrowLeft');
  await page.keyboard.press('ArrowRight');
  expect(await state(page, 's.selection')).toBe(first);
  await page.keyboard.press('Escape');
  await page.getByTestId('canvas').click();
  await page.keyboard.press('ArrowRight');
  await expect.poll(() => state(page, 's.selection')).not.toBe(first);
});

test('Escape cancels a slider draft without adding history; Enter and blur commit', async ({ page }) => {
  await openRoll(page);
  await page.getByRole('button', { name: 'Film exposure (EV)', exact: true }).click();
  const field = page.getByRole('textbox', { name: 'Film Exposure value', exact: true });
  const before = await state(page, 's.sidecar.params.exposureCompensationEV');
  const history = await state(page, 's.undo.length');
  await field.fill('2');
  await field.press('Escape');
  expect(await state(page, 's.sidecar.params.exposureCompensationEV')).toBe(before);
  expect(await state(page, 's.undo.length')).toBe(history);
  await expect(field).not.toBeFocused();
  await field.fill('1');
  await field.press('Enter');
  await expect.poll(() => state(page, 's.sidecar.params.exposureBaselineEV + s.sidecar.params.exposureCompensationEV')).toBeCloseTo(1);
  await field.fill('3');
  await field.press('Tab');
  await expect.poll(() => state(page, 's.sidecar.params.exposureBaselineEV + s.sidecar.params.exposureCompensationEV')).toBeCloseTo(3);
});

test('Escape cancels a unit draft without adding history; Enter and blur commit', async ({ page }) => {
  await openRoll(page);
  await page.getByTestId('right-rail').getByRole('tab', { name: 'Film & Print', exact: true }).click();
  const section = page.locator('[data-section="filmFormat"]');
  await section.getByRole('button', { name: '135', exact: true }).click();
  await page.getByRole('menuitem', { name: 'Custom', exact: true }).click();
  const field = section.locator('.unit-field');
  const before = await state(page, 's.sidecar.params.sideLengthMM');
  const history = await state(page, 's.undo.length');
  await field.fill('50');
  await field.press('Escape');
  expect(await state(page, 's.sidecar.params.sideLengthMM')).toBe(before);
  expect(await state(page, 's.undo.length')).toBe(history);
  await expect(field).not.toBeFocused();
  await field.fill('36');
  await field.press('Enter');
  await expect.poll(() => state(page, 's.sidecar.params.sideLengthMM')).toBe(36);
  await field.fill('40');
  await field.press('Tab');
  await expect.poll(() => state(page, 's.sidecar.params.sideLengthMM')).toBe(40);
});

test('closing the format menu leaves an immediately edited custom length focused', async ({ page }) => {
  await openRoll(page);
  await page.getByTestId('right-rail').getByRole('tab', { name: 'Film & Print', exact: true }).click();
  const format = page.getByTestId('film-format-size');
  const field = page.locator('[data-section="filmFormat"] .unit-field');
  await format.click();
  const before = await state(page, 's.sidecar.params.sideLengthMM');
  // Start editing in the first microtask after the field becomes available,
  // before the menu's deferred focus restoration can run.
  await field.evaluate((element: HTMLInputElement) => {
    const observer = new MutationObserver(() => {
      if (element.disabled) return;
      observer.disconnect();
      element.focus();
      // Use the native setter so React receives the same input event as a keystroke.
      const setValue = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!;
      setValue.call(element, '50');
      element.dispatchEvent(new Event('input', { bubbles: true }));
    });
    observer.observe(element, { attributes: true, attributeFilter: ['disabled'] });
  });
  await page.getByRole('menuitem', { name: 'Custom', exact: true }).click();
  await expect(field).toBeFocused();
  await expect(field).toHaveValue('50');
  await page.keyboard.press('Escape');
  expect(await state(page, 's.sidecar.params.sideLengthMM')).toBe(before);
  await format.click();
  await page.keyboard.press('Escape');
  await expect(format).toBeFocused();
});

test('a quarter turn swaps the output size readout', async ({ page }) => {
  await openRoll(page);
  const before = await page.getByTestId('crop-size').textContent();
  await page.getByTestId('rotate-right').click();
  const after = await page.getByTestId('crop-size').textContent();
  const [w, h] = before!.split(' · ')[0]!.split(' × ');
  expect(after!.startsWith(`${h} × ${w}`)).toBe(true);
});

for (const turns of [1, 3]) {
  test(`crop direction follows the output after ${turns * 90}°`, async ({ page }) => {
    await openRoll(page);
    for (let turn = 0; turn < turns; turn++) await page.getByTestId('rotate-right').click();
    await page.getByTestId('crop-tool').click();
    const portrait = page.getByTestId('crop-toolbar-portrait');
    const readRatio = async () => {
      const dimensions = (await page.getByTestId('crop-size').innerText()).match(/(\d+)\s*×\s*(\d+)/);
      return Number(dimensions?.[1]) / Number(dimensions?.[2]);
    };
    const pick = async (menu: string, label: string) => {
      await page.getByTestId(menu).click();
      await page.getByRole('menuitem', { name: label, exact: true }).click();
    };

    await pick('crop-toolbar-aspect', '16:9');
    await expect(portrait).toHaveAttribute('aria-pressed', 'true');
    expect(await readRatio()).toBeCloseTo(9 / 16, 2);
    await portrait.click();
    await expect(portrait).toHaveAttribute('aria-pressed', 'false');
    expect(await readRatio()).toBeCloseTo(16 / 9, 2);

    await pick('crop-aspect', '3:2');
    await expect(portrait).toHaveAttribute('aria-pressed', 'false');
    expect(await readRatio()).toBeCloseTo(3 / 2, 2);
    await portrait.click();
    await expect(portrait).toHaveAttribute('aria-pressed', 'true');
    expect(await readRatio()).toBeCloseTo(2 / 3, 2);
  });
}

test('the language switch renames the rails', async ({ page }) => {
  await openRoll(page);
  await page.evaluate(() => (window as unknown as { __spk: { settingsStore: { getState(): { set(k: string, v: string): void } } } }).__spk.settingsStore.getState().set('language', 'simplifiedChinese'));
  await expect(page.getByTestId('left-rail')).toContainText('胶片与相纸');
  await page.evaluate(() => (window as unknown as { __spk: { settingsStore: { getState(): { set(k: string, v: string): void } } } }).__spk.settingsStore.getState().set('language', 'english'));
  await expect(page.getByTestId('left-rail')).toContainText('Film and Print');
});

test('the export page names the file and holds the frame while it runs', async ({ page }) => {
  await openRoll(page);
  await page.getByTestId('export-button').click();
  await expect(page.getByTestId('export-page')).toBeVisible();
  await expect(page.getByTestId('export-sample')).toContainText('DSC_0001_Portra_400');
  await page.getByTestId('export-run').click();
  await expect.poll(() => state(page, 's.batchExporting')).toBe(false);
  await expect(page.getByTestId('export-page')).toContainText('DSC_0001');
});


for (const scale of [100, 115, 130]) {
  test(`feedback: Chinese clipboard and filmstrip fit at ${scale}%`, async ({ page }) => {
    await openRoll(page);
    await page.evaluate((scale) => {
      const spk = (window as unknown as { __spk: { settingsStore: { getState(): { set(k: string, v: unknown): void } } } }).__spk;
      spk.settingsStore.getState().set('interfaceScale', scale);
      spk.settingsStore.getState().set('language', 'simplifiedChinese');
    }, scale);
    await page.getByTestId('canvas').click();
    await page.keyboard.press('Control+a');
    expect(await state(page, 's.picked.length')).toBe(8);
    const buttons = page.locator('.clipboard-actions button');
    await expect(buttons).toHaveCount(3);
    for (const b of await buttons.all()) {
      expect(await b.evaluate((el) => el.scrollWidth <= el.clientWidth && el.scrollHeight <= el.clientHeight)).toBe(true);
    }
    const fits = await page.locator('.thumb-name').evaluateAll((names) => names.every((el) => {
      const a = el.getBoundingClientRect();
      const strip = el.closest('.filmstrip-cells')!;
      const b = strip.getBoundingClientRect();
      return a.bottom <= b.top + strip.clientHeight && a.top >= b.top;
    }));
    expect(fits).toBe(true);
    await page.screenshot({ path: test.info().outputPath(`layout-${scale}.png`) });
  });
}

test('feedback: built-in export recipes remain reusable after custom edits', async ({ page }) => {
  await openRoll(page);
  await page.getByTestId('export-button').click();
  await page.getByTestId('export-page').getByRole('button', { name: 'JPEG', exact: true }).click();
  await page.getByRole('menuitem', { name: 'PNG', exact: true }).click();
  await expect(page.getByTestId('recipe-summary')).toContainText('PNG');
  await page.locator('.recipe-list .stock-row').first().click();
  await expect(page.getByTestId('recipe-summary')).toHaveText('JPEG · 8 bit · Display P3');
  await page.locator('.recipe-list .stock-row').last().click();
  await expect(page.getByTestId('recipe-summary')).toContainText('PNG');
});

test('feedback: reset layout restores visibility, scale and sections', async ({ page }) => {
  await openRoll(page);
  await page.evaluate(() => {
    const spk = (window as unknown as { __spk: { settingsStore: { getState(): { set(k: string, v: unknown): void } } } }).__spk;
    for (const [k,v] of Object.entries({ interfaceScale: 130, leftCollapsed: true, filmstripCollapsed: true, collapsedSections: { film: true } })) spk.settingsStore.getState().set(k,v);
  });
  await page.keyboard.press('Control+,');
  await page.getByRole('button', { name: 'Reset All Layout', exact: true }).click();
  await page.keyboard.press('Escape');
  await expect(page.getByTestId('left-rail')).toBeVisible();
  await expect(page.getByTestId('filmstrip')).toBeVisible();
  await expect(page.locator('[data-stock="kodak_gold_200"]')).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.style.getPropertyValue('--ui-scale'))).toBe('1.15');
});

test('locked neutral gray canvas surround stays constant across light, paper, and dark themes', async ({ page }) => {
  await openRoll(page);
  await page.keyboard.press('Control+,');
  const select = page.getByTestId('canvas-surround-select');
  await expect(select).toBeVisible();
  await select.click();
  await page.getByRole('menuitem', { name: 'Mid Neutral Gray (18%)' }).click();
  await page.keyboard.press('Escape');

  const wrap = page.locator('.canvas-wrap');
  for (const theme of ['light', 'paper', 'dark'] as const) {
    await page.evaluate((value) => {
      const app = (window as unknown as { __spk: { settingsStore: { getState(): { set(key: string, value: string): void } } } }).__spk;
      app.settingsStore.getState().set('theme', value);
    }, theme);
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme);
    await expect(wrap).toHaveAttribute('data-canvas-surround', 'mid-gray');
    const bg = await wrap.evaluate((el) => getComputedStyle(el).backgroundColor);
    expect(bg, theme).toBe('rgb(118, 118, 118)');
  }
});
