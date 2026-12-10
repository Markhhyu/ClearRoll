import { execFileSync } from 'node:child_process';

function desktopMemory(pid) {
  const output = execFileSync('powershell.exe', [
    '-NoProfile', '-Command',
    `Get-Process -Id ${Number(pid)} | Select-Object WorkingSet64,PeakWorkingSet64 | ConvertTo-Json -Compress`,
  ], { encoding: 'utf8', timeout: 5000, windowsHide: true });
  return JSON.parse(output);
}

export async function measureFullViewTransport(page, photo, pid, timeout, waitForIdle) {
  await page.evaluate(async ({ photo, timeout }) => {
    const bridge = globalThis.__CLEARROLL_TEST__;
    await bridge.waitForHostReady(timeout);
    await bridge.openPaths([photo]);
    bridge.showModule('develop');
    await bridge.waitForRender(0, timeout);
  }, { photo, timeout });
  await page.waitForFunction(() => {
    const state = globalThis.__CLEARROLL_TEST__.getState();
    return state.nativeSize && state.nativeSize.width * state.nativeSize.height >= 32e6 && !state.redecoding;
  }, null, { timeout });
  await waitForIdle(page, timeout);
  const samples = [];
  const baselineMemory = desktopMemory(pid);
  for (let i = 0; i < 5; i++) {
    const before = await page.evaluate(() => globalThis.__CLEARROLL_TEST__.getState().imageVersion);
    await page.getByTestId('canvas').hover();
    await page.keyboard.press('.');
    await page.waitForFunction((before) => {
      const { imageVersion, view, print, nativeSize } = globalThis.__CLEARROLL_TEST__.getState();
      return imageVersion > before && !view.fit && view.zoom === 1 && print?.width === nativeSize?.width &&
        print?.height === nativeSize?.height;
    }, before, { timeout });
    const snapshot = await page.evaluate(async () => {
      const bridge = globalThis.__CLEARROLL_TEST__;
      const { telemetry } = await bridge.getTelemetry();
      const size = bridge.getState().nativeSize;
      const trace = telemetry.recentRenders.findLast((event) =>
        event.tier === 'full' && event.width === size.width && event.height === size.height && event.status === 'presented');
      return { trace, pixels: bridge.sampleFrameStats() };
    });
    if (!snapshot.trace?.reprinted || !snapshot.pixels) throw new Error('Full zoom did not reuse the rendered print');
    if (i && JSON.stringify(snapshot.pixels) !== JSON.stringify(samples[0].pixels)) {
      throw new Error('Full-frame sampling changed between zooms');
    }
    samples.push({ ...snapshot, memory: desktopMemory(pid) });
    await page.evaluate(() => globalThis.__CLEARROLL_TEST__.zoomToFit());
    await waitForIdle(page, timeout);
  }
  return {
    samples: samples.length,
    originalSize: [samples[0].trace.width, samples[0].trace.height],
    format: samples[0].trace.format,
    transferP95Ms: Math.max(...samples.map(({ trace }) => trace.transport_ms)),
    renderRequestP95Ms: Math.max(...samples.map(({ trace }) => trace.requestMs)),
    appWorkingSetPeakBytes: Math.max(...samples.map(({ memory }) => memory.PeakWorkingSet64)),
    appWorkingSetBeforeBytes: baselineMemory.WorkingSet64,
    pixels: samples[0].pixels,
  };
}
