import { expect, test, type Dialog, type Page } from '@playwright/test';

// WP-3E print-side optical dodge/burn in the real interface (the in-page mock
// host stands in for the engine): the masks page creates a layer, the canvas
// draws the O coverage overlay, delete/undo round-trips, PV1 hides the section
// without touching the sidecar, and the opt-in clipboard group carries only the
// dodge/burn list.
//
// A dodge/burn change re-prints the frame, and in the harness that print runs on
// the page's main thread. Every state read that follows a change therefore waits
// for the scheduled render first (`settle`), so a poll never races the renderer.

type Bridge = {
  waitForHostReady(): Promise<unknown>;
  waitForRender(minImageVersion?: number, timeoutMs?: number): Promise<{ imageVersion: number }>;
  getState(): {
    imageVersion: number;
    dodgeBurn: {
      count: number;
      layers: { id: string; kind: string; name: string | null; enabled: boolean; invert: boolean; ev: number }[];
    };
  };
  getFullSidecar(): { adjustments: Record<string, unknown>; processVersion?: number };
  setProcessVersion(version: number): void;
  setAdjustments(patch: Record<string, unknown>): void;
  setPages(patch: Record<string, unknown>): void;
  copySettings(): void;
  pasteSettings(): Promise<void>;
};

type App = { __CLEARROLL_TEST__: Bridge };

const POLL = { timeout: 20_000 };
// Each dodge/burn change re-prints the frame, and the harness renders on the
// page's main thread; the default 60 s budget is not enough for a whole flow.
const TEST_TIMEOUT = 120_000;

async function ready(page: Page) {
  await page.goto('/?open=&testBridge=1');
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 25_000 });
  await page.waitForFunction(() => Boolean((window as unknown as App).__CLEARROLL_TEST__));
  await page.evaluate(async () => {
    const api = (window as unknown as App).__CLEARROLL_TEST__;
    await api.waitForHostReady();
    await api.waitForRender(0);
  });
}

const imageVersion = (page: Page) =>
  page.evaluate(() => (window as unknown as App).__CLEARROLL_TEST__.getState().imageVersion);

/** Wait for the print a change scheduled; a change that prints nothing just times out. */
async function settle(page: Page, from: number) {
  await page.evaluate(async (min) => {
    try {
      await (window as unknown as App).__CLEARROLL_TEST__.waitForRender(min, 8_000);
    } catch {
      // No render was scheduled for this change.
    }
  }, from);
}

/** The mock host advertises PV1 and PV2; switch the frame with the real action. */
async function useLinearProcess(page: Page) {
  const from = await imageVersion(page);
  await page.evaluate(() => (window as unknown as App).__CLEARROLL_TEST__.setProcessVersion(2));
  await expect.poll(
    async () => page.evaluate(() => (window as unknown as App).__CLEARROLL_TEST__.getFullSidecar().processVersion),
    POLL,
  ).toBe(2);
  await settle(page, from);
}

// Autosave may still be pending at copy time. Only authorize the prompt
// for this copied version. Playwright otherwise silently declines it.
async function pasteCopiedVersion(page: Page) {
  const unexpected: string[] = [];
  const confirm = async (dialog: Dialog) => {
    if (dialog.type() === 'confirm' && /^Confirm the source version\s+Use the unsaved settings copied from .+\?$/.test(dialog.message())) {
      await dialog.accept();
    } else {
      unexpected.push(dialog.message());
      await dialog.dismiss();
    }
  };
  page.on('dialog', confirm);
  try {
    await page.evaluate(async () => (window as unknown as App).__CLEARROLL_TEST__.pasteSettings());
  } finally {
    page.off('dialog', confirm);
  }
  expect(unexpected).toEqual([]);
}

const dodgeBurn = (page: Page) =>
  page.evaluate(() => (window as unknown as App).__CLEARROLL_TEST__.getState().dodgeBurn);
const adjustments = (page: Page) =>
  page.evaluate(() => (window as unknown as App).__CLEARROLL_TEST__.getFullSidecar().adjustments);

test('a radial burn layer is created, previewed, removed and undone, then hidden by PV1', async ({ page }) => {
  test.setTimeout(TEST_TIMEOUT);
  await ready(page);
  await useLinearProcess(page);
  await page.getByTestId('right-rail').getByRole('tab', { name: 'Masks & Frame', exact: true }).click();

  // 1. A new radial layer shows up in the read-only bridge state.
  await page.getByTestId('dodge-burn-add-radial').click();
  const created = await dodgeBurn(page);
  expect(created.count).toBe(1);
  expect(created.layers[0]).toMatchObject({ kind: 'radial', enabled: true, invert: false, ev: 0 });
  await expect(page.getByTestId('dodge-burn-ev-0')).toHaveText('0.00');

  // 2. O previews the layer's own coverage. The mock host refuses a request that
  // is not exactly one layer, so a drawn overlay proves the single-layer call.
  await page.keyboard.press('o');
  const overlay = page.getByTestId('mask-coverage');
  await expect(overlay).toBeVisible();
  const alphaAt = (x: number, y: number) => overlay.evaluate((node, point) => {
    const canvas = node as HTMLCanvasElement;
    return canvas.getContext('2d')!.getImageData(Math.floor(point.x * canvas.width), Math.floor(point.y * canvas.height), 1, 1).data[3];
  }, { x, y });
  await expect.poll(() => alphaAt(0.5, 0.5)).toBe(140);
  await expect.poll(() => alphaAt(0.02, 0.98)).toBe(0);
  await page.keyboard.press('o');
  await expect(overlay).toHaveCount(0);

  // 3. Delete, then one undo restores the same layer.
  const beforeRemove = await imageVersion(page);
  await page.getByTestId('dodge-burn-remove-0').click();
  await settle(page, beforeRemove);
  await expect.poll(async () => (await dodgeBurn(page)).count, POLL).toBe(0);
  const beforeUndo = await imageVersion(page);
  await page.keyboard.press('Control+z');
  await settle(page, beforeUndo);
  await expect.poll(async () => (await dodgeBurn(page)).count, POLL).toBe(1);

  // 4. PV1 has no print stage: the section disappears and the sidecar keeps the
  // layer untouched.
  const beforePv1 = await adjustments(page);
  const beforeSwitch = await imageVersion(page);
  await page.evaluate(() => (window as unknown as App).__CLEARROLL_TEST__.setProcessVersion(1));
  await settle(page, beforeSwitch);
  await expect(page.getByTestId('dodge-burn-add-radial')).toHaveCount(0);
  await expect(page.getByTestId('dodge-burn-list')).toHaveCount(0);
  expect(await adjustments(page)).toEqual(beforePv1);
  expect((beforePv1.dodgeBurn as unknown[]).length).toBe(1);
});

test('the print-side dodge/burn clipboard group travels on its own', async ({ page }) => {
  test.setTimeout(TEST_TIMEOUT);
  await ready(page);
  await useLinearProcess(page);
  await page.getByTestId('right-rail').getByRole('tab', { name: 'Masks & Frame', exact: true }).click();
  await page.getByTestId('dodge-burn-add-radial').click();
  const ev = page.getByTestId('dodge-burn-ev').locator('input');
  await ev.fill('2');
  const beforeFirstEv = await imageVersion(page);
  await ev.press('Enter');
  await settle(page, beforeFirstEv);
  await expect.poll(async () => (await dodgeBurn(page)).layers[0]?.ev, POLL).toBe(2);

  // The opt-in group appears in the settings clipboard and is the only one on.
  await expect(page.getByTestId('clipboard-group-printDodgeBurn')).toContainText('Optical dodge');
  await page.evaluate(() => (window as unknown as App).__CLEARROLL_TEST__.setPages({ clipboardGroups: ['printDodgeBurn'] }));
  await page.evaluate(() => (window as unknown as App).__CLEARROLL_TEST__.copySettings());

  // Move both a copied and an uncopied setting, then paste: only the copied
  // group comes back.
  await ev.fill('-1');
  const beforeSecondEv = await imageVersion(page);
  await ev.press('Enter');
  await settle(page, beforeSecondEv);
  await expect.poll(async () => (await dodgeBurn(page)).layers[0]?.ev, POLL).toBe(-1);
  // The layer 2 exposure is not part of the dodge/burn group, so it must survive
  // the paste.
  await page.evaluate(() => (window as unknown as App).__CLEARROLL_TEST__.setAdjustments({ exposure: 0.5 }));
  const beforePaste = await imageVersion(page);
  await pasteCopiedVersion(page);
  await settle(page, beforePaste);
  await expect.poll(async () => (await dodgeBurn(page)).layers[0]?.ev, POLL).toBe(2);
  const pasted = await adjustments(page);
  expect(pasted.exposure).toBe(0.5);

  // An empty dodge/burn list pasted alone leaves every other group alone.
  const beforeRemove = await imageVersion(page);
  await page.getByTestId('dodge-burn-remove-0').click();
  await settle(page, beforeRemove);
  await expect.poll(async () => (await dodgeBurn(page)).count, POLL).toBe(0);
  await page.evaluate(() => (window as unknown as App).__CLEARROLL_TEST__.copySettings());
  const before = await adjustments(page);
  const beforeEmptyPaste = await imageVersion(page);
  await pasteCopiedVersion(page);
  await settle(page, beforeEmptyPaste);
  const after = await adjustments(page);
  expect(after.exposure).toBe(before.exposure);
  expect(after.local).toEqual(before.local);
  expect(after.dodgeBurn ?? []).toEqual([]);
});
