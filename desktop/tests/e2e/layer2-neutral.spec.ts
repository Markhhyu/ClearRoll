// Layer 2's white-balance eyedropper, end to end in the layout harness: the
// Grade rail button arms a canvas tool, a canvas click samples the (mock) PV2
// linear print, `solveLayer2Neutral` inverts the grade's first step and the two
// sliders land in the sidecar as one undoable write. The mock answers one fixed
// cool grey, [0.5, 0.6, 0.7]; the model's own hand check
// (`src/shared/neutralPicker.ts`) resolves that to temperature 93 / tint 23, so
// the expected numbers are named constants, not a re-derivation in the test.
import { expect, test, type Page } from '@playwright/test';
import type { sessionStore } from '../../src/state/session';
import type { settingsStore } from '../../src/state/settings';

type App = { __spk: { sessionStore: typeof sessionStore; settingsStore: typeof settingsStore } };

/** The software rasteriser in this harness takes seconds per frame. */
const SLOW = { timeout: 25_000 } as const;

/** `solveLayer2Neutral([0.5, 0.6, 0.7])`: temperature 92.6 → 93, tint 23.1 → 23. */
const EXPECTED_TEMPERATURE = 93;
const EXPECTED_TINT = 23;

const state = (page: Page) => page.evaluate(() => {
  const s = (window as unknown as App).__spk.sessionStore.getState();
  return {
    tool: s.tool,
    temperature: s.sidecar.adjustments.temperature,
    tint: s.sidecar.adjustments.tint,
    status: s.status,
    undo: s.undo.length,
  };
});

const pick = (page: Page) => page.getByTestId('layer2-neutral-pick');

async function openGrade(page: Page) {
  await page.goto('/?open=');
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 25_000 });
  await page.getByTestId('right-rail').getByRole('tab', { name: 'Grade', exact: true }).click();
}

// The in-page mock host renders one encoded pipeline and never advertises a
// process version, so the e2e flips the document version directly (as
// mask-range.spec.ts does): what is under test is the picker's PV2 gate and the
// sample round trip, not how PV2 reaches the GPU.
async function setProcessVersion(page: Page, version: number) {
  await page.evaluate((v) => {
    const store = (window as unknown as App).__spk.sessionStore;
    const s = store.getState();
    store.setState({
      hello: s.hello ? { ...s.hello, process_versions: [1, 2] } : s.hello,
      sidecar: { ...s.sidecar, processVersion: v },
    });
  }, version);
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 25_000 });
}

test('the Grade rail offers the eyedropper on a linear frame and arms it', async ({ page }) => {
  test.slow();
  await openGrade(page);
  await setProcessVersion(page, 2);

  await expect(pick(page)).toBeEnabled();
  await expect(pick(page)).toHaveAttribute('aria-pressed', 'false');
  await expect(pick(page)).toHaveText('Pick a neutral colour');

  await pick(page).click();
  await expect(pick(page)).toHaveAttribute('aria-pressed', 'true');
  await expect(pick(page)).toHaveText('Cancel neutral picker');
  expect((await state(page)).tool).toBe('layer2-neutral');
  await expect(page.getByTestId('status')).toContainText('Click a neutral area');

  // Escape is the same way out as the RAW picker's.
  await page.keyboard.press('Escape');
  await expect(pick(page)).toHaveAttribute('aria-pressed', 'false');
  expect((await state(page)).tool).toBe('select');
});

test('one canvas click writes the solved white balance and one undo removes it', async ({ page }) => {
  test.slow();
  await openGrade(page);
  await setProcessVersion(page, 2);
  const before = await state(page);

  await pick(page).click();
  const canvas = page.getByTestId('canvas');
  const box = (await canvas.boundingBox())!;
  await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2);

  await expect.poll(async () => (await state(page)).temperature, SLOW).toBe(EXPECTED_TEMPERATURE);
  const after = await state(page);
  expect(after.tint).toBe(EXPECTED_TINT);
  // The tool disarms after a successful pick and the result is one edit.
  expect(after.tool).toBe('select');
  expect(after.undo).toBe(before.undo + 1);
  // The status line is the immediate answer but the frame render clears it, so
  // the result is also kept under the button; that is the stable assertion.
  const note = page.getByTestId('layer2-neutral-note');
  await expect(note).toContainText(`temperature ${EXPECTED_TEMPERATURE}`);
  await expect(note).toContainText(`tint ${EXPECTED_TINT}`);

  await page.keyboard.press('Control+z');
  await expect.poll(async () => (await state(page)).temperature, SLOW).toBe(0);
  expect((await state(page)).tint).toBe(0);
});

test('a process version 1 photograph disables the picker and names the reason', async ({ page }) => {
  test.slow();
  await openGrade(page);
  await setProcessVersion(page, 1);

  await expect(pick(page)).toBeDisabled();
  await expect(pick(page)).toHaveAttribute('title', /process version 2/);
  expect((await state(page)).tool).toBe('select');
});

test('the picker speaks Simplified Chinese without leaking a message key', async ({ page }) => {
  test.slow();
  await openGrade(page);
  await setProcessVersion(page, 2);
  await page.evaluate(() => {
    (window as unknown as App).__spk.settingsStore.setState({ language: 'simplifiedChinese' });
  });

  await expect(pick(page)).toHaveText('吸取中性灰');
  expect(await pick(page).textContent()).not.toContain('gradeTab.');
  await pick(page).click();
  await expect(pick(page)).toHaveText('取消中性灰取样');
  await page.keyboard.press('Escape');
});
