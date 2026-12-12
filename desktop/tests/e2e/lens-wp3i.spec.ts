import { expect, test, type Page } from '@playwright/test';

// WP-3I §6: the lens group in `dev:mock` (the Playwright harness uses the same
// in-page MockHost the Tauri mock does). These tests click the real panel
// controls and then read back both the persisted sidecar and the host's
// `metadata.lens_correction` / `metadata.lens_opcodes`, so a control that only
// sets local state (or a mock that rejects the new wire keys) fails here.
//
// The mock deliberately keeps its *default* reply byte-identical to a pre-WP-3I
// host (no lens blocks), so the master switch cannot be clicked from a cold
// frame; the test enables it through the documented test bridge and then uses
// the panel for every WP-3I control. The real host always reports
// `lens_correction`, so this quirk is mock-only.

type Sidecar = { decode: Record<string, unknown> };
type LensCorrection = {
  available: boolean;
  applied: boolean;
  selection: 'auto' | 'manual';
  requested?: { lens?: string };
  distortion: boolean;
  tca: boolean;
  vignetting: boolean;
  reason?: string;
};
type LensOpcodes = {
  requested: 'ignore' | 'apply';
  present: boolean;
  applied: boolean;
  lists: Record<string, number>;
  applied_ids: number[];
  reason?: string;
};
type State = {
  selection: string | null;
  sidecar: Sidecar;
  metadata: {
    lens_correction?: LensCorrection;
    lens_opcodes?: LensOpcodes;
  };
  hello?: { methods?: string[] };
};

const state = (page: Page) => page.evaluate(() => {
  const s = (window as unknown as { __spk: { sessionStore: { getState(): State } } })
    .__spk.sessionStore.getState();
  return { selection: s.selection, sidecar: s.sidecar, metadata: s.metadata,
    methods: s.hello?.methods };
});

const fullSidecar = (page: Page) => page.evaluate(() => (
  window as unknown as { __CLEARROLL_TEST__: { getFullSidecar(): Sidecar } }
).__CLEARROLL_TEST__.getFullSidecar());

async function openPhoto(page: Page, path: string) {
  await page.evaluate((p) => (
    window as unknown as { __spkOpenPaths(paths: string[]): void }
  ).__spkOpenPaths([p]), path);
  await expect.poll(async () => (await state(page)).selection, { timeout: 25_000 }).toBe(path);
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 25_000 });
}

async function openLensPanel(page: Page) {
  const rail = page.getByTestId('right-rail');
  await rail.getByRole('tab', { name: 'Negative' }).click();
  await expect(rail.locator('[data-section="takingLens"]')).toBeVisible();
  for (const id of ['lens-correction', 'lens-effect-distortion', 'lens-effect-tca',
    'lens-effect-vignetting', 'lens-manual-profile', 'lens-manual-camera', 'lens-opcodes',
    'lens-profile']) {
    await expect(page.getByTestId(id)).toBeVisible();
  }
}

const markerText = (page: Page) => page.getByTestId('lens-profile').innerText();

test('dev:mock accepts the WP-3I lens keys, shows manual/opcode markers and keeps the default sidecar shape', async ({ page }) => {
  test.slow();
  await page.goto('/?open=&testBridge=1');
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 25_000 });
  await openPhoto(page, '/mock/WP3I/daylight.DNG');
  await openLensPanel(page);

  // HEAD shape: no WP-3I key is written and no lens block is reported.
  const initial = await state(page);
  expect(initial.sidecar.decode).not.toHaveProperty('lensEffects');
  expect(initial.sidecar.decode).not.toHaveProperty('lensSelection');
  expect(initial.sidecar.decode).not.toHaveProperty('lensOpcodes');
  expect(initial.metadata.lens_correction).toBeUndefined();
  expect(initial.metadata.lens_opcodes).toBeUndefined();
  const stored = await fullSidecar(page);
  expect(stored.decode).not.toHaveProperty('lensEffects');
  expect(stored.decode).not.toHaveProperty('lensSelection');
  expect(stored.decode).not.toHaveProperty('lensOpcodes');
  expect(await markerText(page)).not.toContain('manual');
  expect(await markerText(page)).not.toContain('embedded opcodes');

  // Turn the master switch on through the bridge (the mock's default reply has
  // no lens block, so the panel keeps it disabled on a cold frame).
  await page.evaluate(() => (
    window as unknown as { __CLEARROLL_TEST__: { setLensCorrection(v: boolean): void } }
  ).__CLEARROLL_TEST__.setLensCorrection(true));
  await expect.poll(async () => (await state(page)).metadata.lens_correction?.available,
    { timeout: 25_000 }).toBe(true);
  await expect(page.getByTestId('lens-correction')).toHaveAttribute('aria-checked', 'true');
  expect((await state(page)).metadata.lens_correction?.selection).toBe('auto');

  // The three sub-switches subtract independently.
  await page.getByTestId('lens-effect-distortion').click();
  await expect.poll(async () => (await state(page)).sidecar.decode.lensEffects)
    .toEqual({ distortion: false });
  await page.getByTestId('lens-effect-tca').click();
  await page.getByTestId('lens-effect-vignetting').click();
  await expect.poll(async () => (await state(page)).metadata.lens_correction?.applied)
    .toBe(false);
  expect((await state(page)).sidecar.decode.lensEffects)
    .toEqual({ distortion: false, tca: false, vignetting: false });
  for (const id of ['lens-effect-distortion', 'lens-effect-tca', 'lens-effect-vignetting']) {
    await page.getByTestId(id).click();
  }
  await expect.poll(async () => (await state(page)).metadata.lens_correction?.applied)
    .toBe(true);

  // Manual selection: the mock matches its synthetic profile name.
  await page.getByTestId('lens-manual-profile').fill('Mock Lens 50mm f/1.8');
  await page.getByTestId('lens-manual-profile').press('Enter');
  await expect.poll(async () => (await state(page)).sidecar.decode.lensSelection)
    .toEqual({ lens: 'Mock Lens 50mm f/1.8' });
  await expect.poll(async () => (await state(page)).metadata.lens_correction?.selection)
    .toBe('manual');
  await expect(page.getByTestId('lens-manual-profile-field')
    .locator('.stock-chip.selected')).toContainText('Mock Lens 50mm f/1.8');
  expect(await markerText(page)).toContain('manual');

  // A name the mock's Lensfun stand-in does not know is an explicit refusal,
  // not a silent fallback to automatic matching.
  await page.getByTestId('lens-manual-profile').fill('No Such Lens 12mm');
  await page.getByTestId('lens-manual-profile').press('Enter');
  await expect.poll(async () => (await state(page)).metadata.lens_correction?.available)
    .toBe(false);
  await expect(page.getByTestId('lens-profile'))
    .toContainText('manually selected lens is not in the lens database');
  await page.getByTestId('lens-manual-profile-clear').click();
  await expect.poll(async () => (await state(page)).sidecar.decode.lensSelection)
    .toBeUndefined();

  // DNG opcodes: the DNG advertises one OpcodeList3 entry, so apply flips both
  // the sidecar and the host report; the two corrections are mutually exclusive.
  await page.evaluate(() => {
    const api = (window as unknown as { __CLEARROLL_TEST__: {
      setLensCorrection(v: boolean): void;
      setLensEffects(patch: Record<string, boolean>): void;
    } }).__CLEARROLL_TEST__;
    api.setLensCorrection(false);
    api.setLensEffects({ distortion: true, tca: true, vignetting: true });
  });
  await expect.poll(async () => (await state(page)).sidecar.decode.lensEffects)
    .toBeUndefined();
  await expect(page.getByTestId('lens-opcodes')).toHaveAttribute('aria-checked', 'false');
  await page.getByTestId('lens-opcodes').click();
  await expect.poll(async () => (await state(page)).sidecar.decode.lensOpcodes).toBe('apply');
  await expect.poll(async () => (await state(page)).metadata.lens_opcodes?.applied,
    { timeout: 25_000 }).toBe(true);
  const opcodes = (await state(page)).metadata.lens_opcodes;
  expect(opcodes).toMatchObject({ requested: 'apply', present: true, applied: true,
    lists: { '1': 0, '2': 0, '3': 1 }, applied_ids: [3] });
  expect(await markerText(page)).toContain('embedded opcodes');
  await expect(page.getByTestId('lens-correction')).toHaveAttribute('aria-disabled', 'true');
  await expect(page.getByTestId('lens-correction'))
    .toHaveAttribute('title', /cannot both be on/);

  // A non-DNG must say "present: false" instead of pretending it corrected.
  await openPhoto(page, '/mock/WP3I/daylight.ARW');
  await page.evaluate(() => (
    window as unknown as { __CLEARROLL_TEST__: { setLensOpcodes(mode: string): void } }
  ).__CLEARROLL_TEST__.setLensOpcodes('apply'));
  await expect.poll(async () => (await state(page)).metadata.lens_opcodes?.present)
    .toBe(false);
  const arw = (await state(page)).metadata.lens_opcodes;
  expect(arw?.applied).toBe(false);
  expect(arw?.reason).toBe('this file is not a DNG; no embedded opcode lists');
});

test('embedded camera profile tracks the decode and clears on a different source', async ({ page }) => {
  test.slow();
  await page.goto('/?open=&testBridge=1');
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 25_000 });
  const embedded = page.getByTestId('camera-profile-embedded');
  const report = () => page.evaluate(() => (
    window as unknown as { __CLEARROLL_TEST__: { getState(): { cameraProfileReport: unknown } } }
  ).__CLEARROLL_TEST__.getState().cameraProfileReport);
  await openPhoto(page, '/mock/WP3I/embedded.DNG');
  await openLensPanel(page);
  await expect.poll(report).toMatchObject({ present: true, requested: false, applied: false });
  await embedded.click();
  await expect.poll(report, { timeout: 25_000 })
    .toMatchObject({ source: 'embedded', requested: true, applied: true });
  await expect(page.getByTestId('camera-profile-path')).toContainText('applied');
  expect((await fullSidecar(page)).decode.cameraProfile).toEqual({ source: 'embedded' });
  await openPhoto(page, '/mock/WP3I/no-tables.ARW');
  await expect(embedded).toHaveAttribute('aria-disabled', 'true');
  await expect.poll(report).toMatchObject({ present: false, requested: false, applied: false });
  expect((await fullSidecar(page)).decode).not.toHaveProperty('cameraProfile');
  await openPhoto(page, '/mock/WP3I/embedded.DNG');
  await expect.poll(report, { timeout: 25_000 }).toMatchObject({ requested: true, applied: true });
  await page.getByTestId('camera-profile-clear').click();
  await expect.poll(report, { timeout: 25_000 }).toMatchObject({ requested: false, applied: false });
  expect((await fullSidecar(page)).decode).not.toHaveProperty('cameraProfile');
});
