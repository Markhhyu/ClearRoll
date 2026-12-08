import { createHash } from 'node:crypto';
import { spawn } from 'node:child_process';
import { existsSync, linkSync, statSync, mkdirSync, mkdtempSync, writeFileSync } from 'node:fs';
import net from 'node:net';
import { dirname, join, resolve } from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';
import { chromium } from '@playwright/test';

const [exeArg, reportArg, ...sizeArgs] = process.argv.slice(2);
if (process.platform !== 'win32' || !exeArg || !reportArg) {
  throw new Error('Usage on Windows: node catalog-benchmark.mjs <packaged clearroll.exe> <report.json> [10000 50000]');
}
const exe = resolve(exeArg);
const report = resolve(reportArg);
const sizes = sizeArgs.length ? sizeArgs.map(Number) : [10_000, 50_000];
if (!existsSync(exe) || sizes.some((n) => !Number.isInteger(n) || n < 100 || n > 100_000)) {
  throw new Error('Use a packaged executable and catalog sizes from 100 to 100,000.');
}
mkdirSync(dirname(report), { recursive: true });
const fixtures = process.env.CLEARROLL_CATALOG_FIXTURES;
const scratch = fixtures ? resolve(fixtures) : mkdtempSync(join(dirname(report), 'catalog-bench-'));
const marker = join(scratch, '.clearroll-catalog-benchmark');
if (fixtures && !existsSync(marker)) throw new Error('Use a fixture directory created by catalog-benchmark.mjs.');
if (!fixtures) writeFileSync(marker, '1');

async function allocatePort() {
  const socket = net.createServer();
  try {
    await new Promise((ok, fail) => socket.once('error', fail).listen(0, '127.0.0.1', ok));
    return socket.address().port;
  } finally {
    await new Promise((ok) => socket.close(ok));
  }
}

async function trial(profile, operation) {
  const port = await allocatePort();
  const started = performance.now();
  const env = {
    ...process.env,
    CLEARROLL_TEST_BRIDGE: '1',
    CLEARROLL_TEST_DATA_DIR: join(profile, 'app'),
    WEBVIEW2_USER_DATA_FOLDER: join(profile, 'webview'),
    WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS: [
      '--remote-debugging-port=' + port,
      '--disable-background-timer-throttling',
      '--disable-renderer-backgrounding',
      '--disable-backgrounding-occluded-windows',
    ].join(' '),
  };
  for (const name of ['CLEARROLL_HOST_DIR', 'SPEKTRALAB_HOST_DIR', 'CLEARROLL_MOCK_HOST', 'SPEKTRALAB_MOCK_HOST']) {
    delete env[name];
  }
  const app = spawn(exe, [], { cwd: dirname(exe), env, stdio: 'ignore' });
  let browser;
  const deadline = Date.now() + 120_000;
  try {
    const cdp = 'http://127.0.0.1:' + port;
    while (!browser && Date.now() < deadline && app.exitCode === null) {
      try {
        if ((await fetch(cdp + '/json/version')).ok) browser = await chromium.connectOverCDP(cdp, { timeout: 5000 });
      } catch {
        // CDP can accept HTTP before the WebSocket has started.
      }
      if (!browser) await delay(100);
    }
    if (!browser) throw new Error('Packaged WebView did not start.');
    let page;
    while (!page && Date.now() < deadline) {
      page = browser.contexts().flatMap((context) => context.pages())
        .find((tab) => tab.url().includes('tauri.localhost'));
      if (!page) await delay(80);
    }
    if (!page) throw new Error('Packaged WebView page did not appear.');
    await page.waitForFunction(() => !!globalThis.__CLEARROLL_TEST__, undefined, { timeout: 45_000 });
    const result = await operation(page, started);
    await page.evaluate(() => {
      void globalThis.__TAURI_INTERNALS__.invoke('plugin:window|close', { label: 'main' });
    }).catch(() => {});
    const closeDeadline = Date.now() + 15_000;
    while (app.exitCode === null && Date.now() < closeDeadline) await delay(80);
    return { ...result, normalExit: app.exitCode === 0 };
  } finally {
    if (app.exitCode === null) app.kill();
    if (browser) await browser.close().catch(() => {});
  }
}

async function seed(size) {
  const profile = join(scratch, String(size));
  const folder = join(profile, 'Synthetic photos');
  const catalogDir = join(profile, 'app', 'data', 'Catalog');
  const thumbs = join(catalogDir, 'thumbs');
  if (!fixtures) {
    mkdirSync(thumbs, { recursive: true });
    const entries = Array.from({ length: size }, (_, i) => {
      const name = 'CR_' + String(i).padStart(6, '0') + '.DNG';
      return { path: join(folder, name), folder, name, size: 1, mtimeMs: 1,
        thumb: true, rating: i % 6, importedAt: i + 1 };
    });
    // Generate one real JPEG and hard-link the same bytes under each cache key.
    // This keeps the benchmark focused on catalog/IPC/DOM work, with a warm disk.
    const fixture = await trial(profile, async (page) => {
      await page.evaluate(async (folder) => {
        await globalThis.__TAURI_INTERNALS__.invoke('catalog_db_save', { catalog: {
          version: 1, folders: [{ path: folder, addedAt: 1 }], entries: [], collections: [],
          smartCollections: [], lastView: 'library', lastSelection: null, updatedAt: 1,
        } });
      }, folder);
      for (let offset = 0; offset < entries.length; offset += 1000) {
        await page.evaluate((rows) => globalThis.__TAURI_INTERNALS__.invoke(
          'catalog_db_upsert_entries', { entries: rows, updatedAt: 1 },
        ), entries.slice(offset, offset + 1000));
      }
      return page.evaluate(() => {
        const canvas = globalThis.document.createElement('canvas');
        canvas.width = 384;
        canvas.height = 256;
        const context = canvas.getContext('2d');
        const image = context.createImageData(canvas.width, canvas.height);
        for (let i = 0; i < image.data.length; i += 4) {
          image.data[i] = ((i >>> 2) % 384) & 255;
          image.data[i + 1] = (Math.floor(i / 1536) * 3) & 255;
          image.data[i + 2] = ((i * 11) ^ (i >>> 11)) & 255;
          image.data[i + 3] = 255;
        }
        context.putImageData(image, 0, 0);
        return { jpeg: canvas.toDataURL('image/jpeg', 0.78).split(',')[1] };
      });
    });
    const pixels = Buffer.from(fixture.jpeg, 'base64');
    for (const [index, entry] of entries.entries()) {
      const picture = join(profile, 'thumbnail-' + Math.floor(index / 1000) + '.jpg');
      if (index % 1000 === 0) writeFileSync(picture, pixels);
      const key = createHash('sha256').update(entry.path).digest('hex');
      linkSync(picture, join(thumbs, key + '.jpg'));
    }
    if (!fixture.normalExit) throw new Error('Could not close the app after seeding the benchmark.');
  }
  const waitForGrid = async (page, started) => {
    await page.waitForFunction((want) => {
      const count = globalThis.document.querySelector('[data-testid=library-count]');
      return count?.textContent?.endsWith(String(want)) && globalThis.document.querySelector('[data-testid=library-grid] .library-cell');
    }, size, { timeout: 45_000 });
    const firstGridMs = Math.round(performance.now() - started);
    await page.waitForFunction(() => {
      const image = globalThis.document.querySelector('[data-testid=library-grid] .library-cell img');
      return image?.complete && image.naturalWidth > 0;
    }, undefined, { timeout: 45_000 });
    return { firstGridMs, firstThumbnailMs: Math.round(performance.now() - started) };
  };
  if (!existsSync(join(catalogDir, 'catalog.sqlite'))) throw new Error('SQLite catalog was not created.');
  return { profile, size, waitForGrid, thumbnailBytes: statSync(join(profile, 'thumbnail-0.jpg')).size };
}

const datasets = [];
for (const size of sizes) datasets.push(await seed(size));
const runs = [];
for (const sequence of [datasets, [...datasets].reverse()]) {
  for (const data of sequence) {
    const runStarted = performance.now();
    const result = await trial(data.profile, async (page, started) => {
      const opening = await data.waitForGrid(page, started);
      const cdp = await page.context().newCDPSession(page);
      const heap = await cdp.send('Runtime.getHeapUsage');
      const frames = await page.evaluate(async () => {
        const grid = globalThis.document.querySelector('[data-testid=library-grid]');
        const maxScroll = grid.scrollHeight - grid.clientHeight;
        const frame = () => new Promise(globalThis.requestAnimationFrame);
        const times = [];
        let last = await frame();
        for (let i = 1; i <= 24; i += 1) {
          grid.scrollTop = maxScroll * i / 24;
          const now = await frame();
          times.push(now - last);
          last = now;
        }
        return times;
      });
      frames.sort((a, b) => a - b);
      return { ...opening, heapBytes: heap.usedSize, scrollP95Ms: frames[Math.ceil(frames.length * 0.95) - 1] };
    }).catch((error) => ({
      failedAfterMs: Math.round(performance.now() - runStarted),
      error: error instanceof Error ? error.message : String(error),
    }));
    const row = { entries: data.size, thumbnailBytes: data.thumbnailBytes, ...result };
    runs.push(row);
    console.log(JSON.stringify(row));
    writeFileSync(report, JSON.stringify({ exe, scratch, runs }, null, 2) + '\n');
  }
}
