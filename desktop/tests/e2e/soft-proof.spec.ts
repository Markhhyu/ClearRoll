import { expect, test } from '@playwright/test';

type SoftProofBridge = {
  __CLEARROLL_TEST__: {
    waitForHostReady(): Promise<unknown>;
    waitForRender(v?: number): Promise<{
      imageVersion: number;
      softProof: { enabled: boolean; targetColorSpace: string; stats: { pixels: number; outside_fraction: number; clipped_fraction: number } | null };
    }>;
    getState(): {
      imageVersion: number;
      softProof: { enabled: boolean; targetColorSpace: string; stats: { pixels: number; outside_fraction: number; clipped_fraction: number } | null };
    };
    getFullSidecar(): unknown;
    setSoftProof(patch: { enabled?: boolean; targetColorSpace?: string }): { enabled: boolean; targetColorSpace: string };
  };
};

test('live Develop soft-proofing toggles cleanly, updates badge & target space, and never mutates Sidecar', async ({ page }) => {
  await page.goto('/?open=&testBridge=1');
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 20_000 });
  await page.waitForFunction(() => Boolean((window as unknown as Partial<SoftProofBridge>).__CLEARROLL_TEST__));

  const before = await page.evaluate(async () => {
    const api = (window as unknown as SoftProofBridge).__CLEARROLL_TEST__;
    await api.waitForHostReady();
    const state = await api.waitForRender(0);
    return { state, sidecarJson: JSON.stringify(api.getFullSidecar()) };
  });

  expect(before.state.softProof.enabled).toBe(false);
  expect(before.state.softProof.targetColorSpace).toBe('sRGB');
  await expect(page.getByTestId('soft-proof-badge')).toHaveCount(0);

  // Toggle soft-proof ON via TopBar button
  const vBeforeOn = before.state.imageVersion;
  await page.getByTestId('soft-proof-toggle').click();
  await expect(page.getByTestId('soft-proof-toggle')).toHaveAttribute('aria-pressed', 'true');
  await expect(page.getByTestId('soft-proof-badge')).toBeVisible();
  await expect(page.getByTestId('soft-proof-badge')).toContainText('sRGB');

  const afterOn = await page.evaluate(async (v0) => {
    const api = (window as unknown as SoftProofBridge).__CLEARROLL_TEST__;
    const state = await api.waitForRender(v0);
    return { state, sidecarJson: JSON.stringify(api.getFullSidecar()) };
  }, vBeforeOn);

  expect(afterOn.state.softProof.enabled).toBe(true);
  expect(afterOn.state.softProof.targetColorSpace).toBe('sRGB');
  expect(afterOn.state.softProof.stats).not.toBeNull();
  expect(afterOn.sidecarJson).toBe(before.sidecarJson);

  // Switch target space via TopBar dropdown menu
  await page.getByTestId('soft-proof-space').click();
  await page.getByTestId('soft-proof-space-adobe-rgb').click();
  await expect(page.getByTestId('soft-proof-badge')).toContainText('Adobe RGB');

  const afterSpace = await page.evaluate(async (v0) => {
    const api = (window as unknown as SoftProofBridge).__CLEARROLL_TEST__;
    const state = await api.waitForRender(v0);
    return { state, sidecarJson: JSON.stringify(api.getFullSidecar()) };
  }, afterOn.state.imageVersion);

  expect(afterSpace.state.softProof.enabled).toBe(true);
  expect(afterSpace.state.softProof.targetColorSpace).toBe('adobe-rgb');
  expect(afterSpace.sidecarJson).toBe(before.sidecarJson);

  // Switch via testBridge.setSoftProof and toggle OFF
  const afterOff = await page.evaluate(async (v0) => {
    const api = (window as unknown as SoftProofBridge).__CLEARROLL_TEST__;
    api.setSoftProof({ enabled: false });
    const state = await api.waitForRender(v0);
    return { state, sidecarJson: JSON.stringify(api.getFullSidecar()) };
  }, afterSpace.state.imageVersion);

  expect(afterOff.state.softProof.enabled).toBe(false);
  expect(afterOff.state.softProof.stats).toBeNull();
  expect(afterOff.sidecarJson).toBe(before.sidecarJson);
  await expect(page.getByTestId('soft-proof-badge')).toHaveCount(0);
});
