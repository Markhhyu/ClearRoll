import { expect, test } from '@playwright/test';

test('normal launch does not expose window.__CLEARROLL_TEST__', async ({ page }) => {
  await page.goto('/?open=');
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 20_000 });
  const exposed = await page.evaluate(
    () => typeof (window as unknown as { __CLEARROLL_TEST__?: unknown }).__CLEARROLL_TEST__ !== 'undefined',
  );
  expect(exposed).toBe(false);
});

test('opt-in ?testBridge=1 mounts bridge, exposes telemetry, and drives develop edits', async ({ page }) => {
  await page.goto('/?open=&testBridge=1');
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 20_000 });

  await page.waitForFunction(
    () => Boolean((window as unknown as { __CLEARROLL_TEST__?: unknown }).__CLEARROLL_TEST__),
  );

  const initial = await page.evaluate(async () => {
    const api = (window as unknown as {
      __CLEARROLL_TEST__: {
        waitForHostReady(): Promise<unknown>;
        waitForRender(v?: number): Promise<{ imageVersion: number; module: string; params: { filmStock: string }; settings: { theme: string; canvasSurround: string } }>;
        sampleFrameStats(): { meanLuma: number; stdDevLuma: number; checksum: number } | null;
        getTelemetry(): Promise<{ telemetry: { renderer: { backend: string } | null; renderCount: number; errorCount: number } }>;
      };
    }).__CLEARROLL_TEST__;
    await api.waitForHostReady();
    const state = await api.waitForRender(0);
    const stats = api.sampleFrameStats();
    const telem = await api.getTelemetry();
    return { state, stats, telem };
  });

  expect(initial.state.module).toBe('develop');
  expect(initial.state.settings.canvasSurround).toBe('dark-gray');
  expect(initial.stats).not.toBeNull();
  expect(initial.stats!.stdDevLuma).toBeGreaterThan(0);
  expect(initial.telem.telemetry.errorCount).toBe(0);
  expect(initial.telem.telemetry.renderer?.backend).toMatch(/^(webgpu|webgl2)$/);

  const afterExposure = await page.evaluate(async () => {
    const api = (window as unknown as {
      __CLEARROLL_TEST__: {
        getState(): { imageVersion: number };
        setExposure(ev: number): void;
        waitForRender(v?: number): Promise<{ imageVersion: number; adjustments: { exposure: number } }>;
        sampleFrameStats(): { meanLuma: number; checksum: number } | null;
        showModule(m: 'library' | 'develop' | 'export'): void;
        getTelemetry(): Promise<{ telemetry: { errorCount: number; canvasDrawCount: number } }>;
      };
    }).__CLEARROLL_TEST__;
    const v0 = api.getState().imageVersion;
    api.setExposure(1.5);
    const next = await api.waitForRender(v0);
    const stats = api.sampleFrameStats();
    api.showModule('library');
    const telem = await api.getTelemetry();
    return { next, stats, telem };
  });

  expect(afterExposure.next.adjustments.exposure).toBe(1.5);
  expect(afterExposure.stats!.meanLuma).toBeGreaterThan(initial.stats!.meanLuma);
  expect(afterExposure.telem.telemetry.errorCount).toBe(0);
  await expect(page.getByTestId('module-library')).toHaveAttribute('aria-current', 'page');
});
