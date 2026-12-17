import { copyFileSync, mkdirSync, readdirSync } from 'node:fs';
import { extname, join } from 'node:path';

// Exercise the real key handlers. Deliberately separate stops from continuous
// sweeps: a superseded navigation has no latency sample for a detail draw.
export async function verifyRawNavigation(page, rawDir, profile, timeout) {
  const files = readdirSync(rawDir, { withFileTypes: true })
    .filter((entry) => entry.isFile() && /\.(arw|cr[23]|nef|orf|rw2|raf|dng)$/i.test(entry.name))
    .map((entry) => entry.name).sort();
  if (files.length !== 20) throw new Error('Provide exactly 20 approved RAW copies');
  const folder = join(profile, 'roll');
  mkdirSync(folder);
  const paths = files.map((name, i) => {
    const path = join(folder, String(i + 1).padStart(2, '0') + extname(name));
    copyFileSync(join(rawDir, name), path);
    return path;
  });
  const host = await page.evaluate(async ({ paths, timeout }) => {
    const bridge = globalThis.__CLEARROLL_TEST__;
    await bridge.waitForHostReady(timeout);
    const { hello } = bridge.getState();
    if (hello?.api !== 'vulkan') throw new Error('Native Vulkan host required');
    await bridge.openPaths(paths);
    bridge.showModule('develop');
    if (bridge.getState().frameCount !== 20) throw new Error('Expected a 20-frame roll');
    return { version: hello.hostVersion, api: hello.api };
  }, { paths, timeout });
  const trace = () => page.evaluate(() => globalThis.__CLEARROLL_TEST__.getNavigationTrace());
  const settle = async (index) => {
    await page.keyboard.press('.');
    await page.waitForFunction((index) => {
      const bridge = globalThis.__CLEARROLL_TEST__;
      const { active, pending, displayed, fullSource, entries } = bridge.getNavigationTrace();
      const entry = entries.find((e) => e.generation === active);
      return !pending && fullSource && displayed?.generation === active && displayed.source === 'engine'
        && entry?.index === index && entry.detailDrawMs !== undefined;
    }, index, { timeout }).catch(async () => {
      const entry = (await trace()).entries.at(-1);
      throw new Error(`Missing 1:1 submission at frame ${index + 1}, last trace ${JSON.stringify(entry)}`);
    });
    const pixels = await page.evaluate((path) => {
      const bridge = globalThis.__CLEARROLL_TEST__;
      const s = bridge.getState();
      if (s.selection !== path || s.frameKind !== 'raw' || !s.engineSession || s.lastError ||
          s.view.fit || s.view.zoom !== 1) return null;
      const tile = bridge.viewportDetail?.();
      if (tile) {
        const { x, y, width, height } = tile.region;
        if (x > s.nativeSize.width / 2 || y > s.nativeSize.height / 2 ||
            x + width <= s.nativeSize.width / 2 || y + height <= s.nativeSize.height / 2 ||
            width * height >= s.nativeSize.width * s.nativeSize.height) return null;
        return tile;
      }
      if (s.print?.width !== s.nativeSize?.width || s.print?.height !== s.nativeSize?.height) return null;
      return bridge.sampleFrameStats({ x: 0.45, y: 0.45, width: 0.1, height: 0.1 });
    }, paths[index]);
    if (!pixels) throw new Error(`Wrong destination or incomplete pixels at frame ${index + 1}`);
    return pixels;
  };
  const reference = [await settle(0)];
  for (let i = 1; i < 20; i++) {
    await page.keyboard.press('ArrowRight');
    reference.push(await settle(i));
  }
  const stops = (await trace()).entries;
  // Cross the overscan boundary, then demand the exact initial region and pixels.
  if (reference.at(-1).region) {
    for (const cx of [0.75, 0.25, 0.5]) {
      await page.evaluate(x => globalThis.__CLEARROLL_TEST__.panTo(x, 0.5), cx);
      await page.waitForFunction(cx => {
        const bridge = globalThis.__CLEARROLL_TEST__;
        const tile = bridge.viewportDetail()?.region;
        return tile && Math.abs(tile.x + tile.width / 2 - bridge.getState().nativeSize.width * cx) <= 1;
      }, cx, { timeout });
    }
    const restored = await page.evaluate(() => globalThis.__CLEARROLL_TEST__.viewportDetail());
    if (JSON.stringify(reference.at(-1)) !== JSON.stringify(restored)) throw new Error('Changed pixels after pan');
  }
  if (stops.length !== 20 || stops.some((e, i) => e.index !== i || e.drawMs === undefined ||
      e.engineDrawMs === undefined || e.detailDrawMs === undefined)) throw new Error('Incomplete stop records');
  const repeat = async (key, count) => {
    try {
      for (let i = 0; i < count; i++) await page.keyboard.down(key);
    } finally {
      await page.keyboard.up(key);
    }
  };
  // Revisit the boundary, a middle frame and the end under key repeat.
  await repeat('ArrowLeft', 19);
  await page.keyboard.press('ArrowRight');
  await page.keyboard.press('ArrowLeft');
  const checkReturn = async (index) => {
    if (JSON.stringify(reference[index]) !== JSON.stringify(await settle(index)))
      throw new Error(`Changed center statistics on return to frame ${index + 1}`);
  };
  await checkReturn(0);
  await repeat('ArrowRight', 9);
  await page.keyboard.press('ArrowRight');
  await page.keyboard.press('ArrowLeft');
  await checkReturn(9);
  await repeat('ArrowRight', 10);
  await checkReturn(19);
  const { entries, dropped } = await trace();
  const sweep = entries.slice(stops.length);
  const expected = [...Array.from({ length: 19 }, (_, i) => 18 - i), 1, 0,
    ...Array.from({ length: 9 }, (_, i) => i + 1), 10, 9, ...Array.from({ length: 10 }, (_, i) => i + 10)];
  if (dropped || sweep.length !== expected.length || sweep.some((e, i) => e.index !== expected[i]))
    throw new Error('Dropped or misdirected repeat/reverse input');
  const { errorCount, staleDrops, prefetch, memory } = await page.evaluate(async () => {
    const { telemetry, memoryReport } = await globalThis.__CLEARROLL_TEST__.getTelemetry();
    return { errorCount: telemetry.errorCount, staleDrops: telemetry.staleDrops, prefetch: memoryReport?.prefetch,
      memory: { hostPeakRssBytes: memoryReport?.process_peak_rss_bytes, peakVramBytes: memoryReport?.peak_vram_bytes } };
  });
  if (errorCount) throw new Error(`Runtime errors during navigation: ${errorCount}`);
  const slowest = (field) => {
    const worst = stops.reduce((a, b) => a[field] >= b[field] ? a : b);
    return { frame: worst.index + 1, ms: worst[field] };
  };
  return { host, stops, sweep, errorCount, staleDrops, prefetch, memory,
    slowestPreview: slowest('drawMs'), slowestPrint: slowest('engineDrawMs'), slowestDetail: slowest('detailDrawMs') };
}
