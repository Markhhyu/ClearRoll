#!/usr/bin/env node
// live-verify.mjs — launches an installed ClearRoll binary (or Vite mock-web)
// in an isolated profile with WebView2 CDP + CLARROLL_TEST_BRIDGE=1, drives a
// real end-to-end editing and export verification suite, and writes screenshots +
// report.json + report.md without touching the user's real ClearRoll profile.

import { execFileSync, spawn } from 'node:child_process';
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import net from 'node:net';
import os from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from '@playwright/test';

const desktopDir = resolve(dirname(fileURLToPath(import.meta.url)), '..');

function parseArgs(argv) {
  const opts = { exe: null, photo: null, out: null, mockWeb: false, keepData: false, timeoutMs: 45_000 };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === '--exe') opts.exe = argv[++i];
    else if (a === '--photo') opts.photo = argv[++i];
    else if (a === '--out') opts.out = argv[++i];
    else if (a === '--mock-web') opts.mockWeb = true;
    else if (a === '--keep-data') opts.keepData = true;
    else if (a === '--timeout-ms') opts.timeoutMs = Number(argv[++i]) || 45_000;
    else if (a === '--help' || a === '-h') {
      console.log(`Usage: node scripts/live-verify.mjs [options]
  --exe <path>      Path to installed ClearRoll / spektralab.exe
  --photo <path>    Path to a real RAW/TIFF/JPEG photo (optional; generates synthetic TIFF if omitted)
  --out <dir>       Output directory for report & screenshots (default: temp dir)
  --mock-web        Run takeover check against Vite dev server (?testBridge=1) instead of native exe
  --keep-data       Preserve isolated temp AppData/WebView2 directory after exit`);
      process.exit(0);
    }
  }
  return opts;
}

function findRegistryInstallCandidates() {
  if (process.platform !== 'win32') return [];
  const keys = [
    'HKCU\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\ClearRoll',
    'HKLM\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\ClearRoll',
    'HKLM\\SOFTWARE\\WOW6432Node\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\ClearRoll',
  ];
  const out = [];
  for (const key of keys) {
    try {
      const stdout = execFileSync('reg', ['query', key, '/v', 'InstallLocation'], {
        encoding: 'utf8',
        stdio: ['ignore', 'pipe', 'ignore'],
      });
      const match = stdout.match(/InstallLocation\s+REG_\w+\s+(.+)/i);
      if (match) {
        const dir = match[1].trim().replace(/^"+|"+$/g, '');
        if (dir) {
          out.push(join(dir, 'spektralab.exe'), join(dir, 'ClearRoll.exe'));
        }
      }
    } catch {
      // Registry key may not exist under this hive.
    }
  }
  return out;
}

function findInstalledExe(explicit) {
  if (explicit) {
    if (!existsSync(explicit)) throw new Error(`Specified executable not found: ${explicit}`);
    return resolve(explicit);
  }
  const candidates = process.platform === 'win32'
    ? [
        ...findRegistryInstallCandidates(),
        join(process.env.LOCALAPPDATA ?? '', 'ClearRoll', 'spektralab.exe'),
        join(process.env.LOCALAPPDATA ?? '', 'Programs', 'ClearRoll', 'spektralab.exe'),
        'C:\\Program Files\\ClearRoll\\spektralab.exe',
        'C:\\Program Files\\ClearRoll\\ClearRoll.exe',
        join(desktopDir, 'src-tauri', 'target', 'release', 'spektralab.exe'),
        join(desktopDir, 'src-tauri', 'target', 'debug', 'spektralab.exe'),
      ]
    : [
        '/usr/bin/spektralab',
        join(desktopDir, 'src-tauri', 'target', 'release', 'spektralab'),
        join(desktopDir, 'src-tauri', 'target', 'debug', 'spektralab'),
      ];
  const hit = candidates.find((p) => p && existsSync(p));
  if (!hit) {
    throw new Error(
      `Could not locate installed ClearRoll binary. Pass --exe <path> or use --mock-web.\nChecked:\n  ${candidates.join('\n  ')}`,
    );
  }
  return hit;
}

function findBrowserExecutable() {
  if (process.env.PW_CHROMIUM && existsSync(process.env.PW_CHROMIUM)) return process.env.PW_CHROMIUM;
  try {
    const pwDefault = chromium.executablePath();
    if (pwDefault && existsSync(pwDefault)) return undefined;
  } catch {
    // Fall through to system browsers when Playwright Chromium is not installed.
  }
  const candidates = process.platform === 'win32'
    ? [
        'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
        'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe',
        'C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe',
      ]
    : ['/usr/bin/chromium', '/usr/bin/chromium-browser', '/usr/bin/google-chrome'];
  return candidates.find((p) => existsSync(p));
}

function allocatePort() {
  return new Promise((resolvePort, reject) => {
    const server = net.createServer();
    server.unref();
    server.on('error', reject);
    server.listen(0, '127.0.0.1', () => {
      const addr = server.address();
      const port = typeof addr === 'object' && addr ? addr.port : 0;
      server.close((err) => (err ? reject(err) : resolvePort(port)));
    });
  });
}

/** Deterministic 640x480 uncompressed baseline RGB TIFF with multi-tone chart + gradients. */
function writeSyntheticTiff(filePath) {
  const W = 640;
  const H = 480;
  const numTags = 9;
  const headerSize = 8;
  const ifdSize = 2 + numTags * 12 + 4;
  const bpsOffset = headerSize + ifdSize; // 6 bytes for [8, 8, 8]
  const pixelOffset = bpsOffset + 6;
  const pixelBytes = W * H * 3;
  const buf = Buffer.alloc(pixelOffset + pixelBytes);

  buf.write('II', 0, 'ascii');
  buf.writeUInt16LE(42, 2);
  buf.writeUInt32LE(headerSize, 4);

  let pos = headerSize;
  buf.writeUInt16LE(numTags, pos);
  pos += 2;
  const tag = (id, type, count, val) => {
    buf.writeUInt16LE(id, pos);
    buf.writeUInt16LE(type, pos + 2);
    buf.writeUInt32LE(count, pos + 4);
    buf.writeUInt32LE(val, pos + 8);
    pos += 12;
  };
  tag(256, 4, 1, W); // ImageWidth
  tag(257, 4, 1, H); // ImageLength
  tag(258, 3, 3, bpsOffset); // BitsPerSample
  tag(259, 3, 1, 1); // Compression = None
  tag(262, 3, 1, 2); // Photometric = RGB
  tag(273, 4, 1, pixelOffset); // StripOffsets
  tag(277, 3, 1, 3); // SamplesPerPixel
  tag(278, 4, 1, H); // RowsPerStrip
  tag(279, 4, 1, pixelBytes); // StripByteCounts
  buf.writeUInt32LE(0, pos); // Next IFD

  buf.writeUInt16LE(8, bpsOffset);
  buf.writeUInt16LE(8, bpsOffset + 2);
  buf.writeUInt16LE(8, bpsOffset + 4);

  for (let y = 0; y < H; y++) {
    for (let x = 0; x < W; x++) {
      const idx = pixelOffset + (y * W + x) * 3;
      const nx = x / (W - 1);
      const ny = y / (H - 1);
      // 4x3 colour patches in center + smooth gradient frame
      let r = Math.round(40 + 180 * nx);
      let g = Math.round(50 + 160 * ny);
      let b = Math.round(60 + 150 * (1 - nx * 0.6));
      if (nx > 0.15 && nx < 0.85 && ny > 0.15 && ny < 0.85) {
        const col = Math.floor(((nx - 0.15) / 0.7) * 4);
        const row = Math.floor(((ny - 0.15) / 0.7) * 3);
        const id = row * 4 + col;
        r = [210, 48, 44, 224, 172, 62, 218, 92, 36, 130, 195, 240][id] ?? r;
        g = [58, 178, 96, 188, 72, 175, 118, 92, 36, 130, 195, 240][id] ?? g;
        b = [52, 74, 205, 58, 188, 196, 44, 92, 36, 130, 195, 240][id] ?? b;
      }
      buf[idx] = r;
      buf[idx + 1] = g;
      buf[idx + 2] = b;
    }
  }
  writeFileSync(filePath, buf);
}

async function connectCdpWithRetry(cdpUrl, timeoutMs) {
  const deadline = Date.now() + timeoutMs;
  let lastError = null;
  while (Date.now() < deadline) {
    try {
      const browser = await chromium.connectOverCDP(cdpUrl);
      return browser;
    } catch (e) {
      lastError = e;
      await new Promise((r) => setTimeout(r, 300));
    }
  }
  throw new Error(`Timed out waiting for WebView2 CDP at ${cdpUrl}: ${lastError?.message ?? lastError}`);
}

async function waitForBridgePage(browser, timeoutMs) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    for (const ctx of browser.contexts()) {
      for (const page of ctx.pages()) {
        try {
          const ok = await page.evaluate(
            () => Boolean(globalThis.__CLEARROLL_TEST__?.version),
          );
          if (ok) return page;
        } catch {
          // Page might still be navigating/hydrating.
        }
      }
    }
    await new Promise((r) => setTimeout(r, 250));
  }
  throw new Error(`Timed out waiting for window.__CLEARROLL_TEST__ after ${timeoutMs} ms`);
}

function checkImageMagic(filePath, format) {
  const data = readFileSync(filePath);
  if (data.length < 4096) throw new Error(`Exported ${format} file unexpectedly small (${data.length} B): ${filePath}`);
  if (format === 'jpeg') {
    if (data[0] !== 0xff || data[1] !== 0xd8 || data[2] !== 0xff) {
      throw new Error(`Invalid JPEG signature in ${filePath}`);
    }
  } else if (format === 'tiff') {
    const le = data[0] === 0x49 && data[1] === 0x49 && data[2] === 0x2a && data[3] === 0x00;
    const be = data[0] === 0x4d && data[1] === 0x4d && data[2] === 0x00 && data[3] === 0x2a;
    if (!le && !be) throw new Error(`Invalid TIFF signature in ${filePath}`);
  }
  return data.length;
}

async function waitForMockWebReady(url, timeoutMs) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const res = await fetch(url);
      if (res.ok) return;
    } catch {
      // Server still booting.
    }
    await new Promise((r) => setTimeout(r, 250));
  }
  throw new Error(`Vite dev server did not become ready at ${url}`);
}

async function main() {
  const opts = parseArgs(process.argv.slice(2));
  const outDir = opts.out ? resolve(opts.out) : mkdtempSync(join(os.tmpdir(), 'clearroll-live-verify-'));
  mkdirSync(outDir, { recursive: true });
  const profileDir = mkdtempSync(join(os.tmpdir(), 'clearroll-test-profile-'));
  const exportDir = join(outDir, 'exports');
  mkdirSync(exportDir, { recursive: true });

  const steps = [];
  const record = async (name, fn) => {
    const t0 = Date.now();
    try {
      const detail = await fn();
      steps.push({ name, status: 'PASS', ms: Date.now() - t0, detail });
      console.log(`[PASS] ${name} (${Date.now() - t0} ms)`);
    } catch (e) {
      const message = e instanceof Error ? e.message : String(e);
      steps.push({ name, status: 'FAIL', ms: Date.now() - t0, error: message });
      console.error(`[FAIL] ${name}: ${message}`);
      throw e;
    }
  };

  let appProc = null;
  let browser = null;
  let page = null;
  let targetExe = opts.mockWeb ? 'vite:mock-web' : null;
  const pageErrors = [];

  try {
    if (opts.mockWeb) {
      execFileSync(process.execPath, [join(desktopDir, 'scripts', 'copy-assets.mjs')], {
        cwd: desktopDir,
        stdio: 'ignore',
      });
      execFileSync(
        process.execPath,
        [join(desktopDir, 'node_modules', 'vite', 'bin', 'vite.js'), 'build'],
        { cwd: desktopDir, stdio: 'ignore' },
      );
      const webPort = await allocatePort();
      const baseUrl = `http://127.0.0.1:${webPort}`;
      appProc = spawn(
        process.execPath,
        [
          join(desktopDir, 'node_modules', 'vite', 'bin', 'vite.js'),
          'preview',
          '--port',
          String(webPort),
          '--strictPort',
          '--host',
          '127.0.0.1',
        ],
        { cwd: desktopDir, stdio: 'ignore' },
      );
      await waitForMockWebReady(baseUrl, opts.timeoutMs);
      const executablePath = findBrowserExecutable();
      browser = await chromium.launch({
        executablePath,
        headless: true,
        args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader'],
      });
      const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
      page = await context.newPage();
      page.on('pageerror', (e) => pageErrors.push(e.message));
      await page.goto(`${baseUrl}/?testBridge=1`);
      await waitForBridgePage(browser, opts.timeoutMs);
    } else {
      targetExe = findInstalledExe(opts.exe);
      const port = await allocatePort();
      const extraArgs = [process.env.WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS, `--remote-debugging-port=${port}`]
        .filter(Boolean)
        .join(' ');
      appProc = spawn(targetExe, [], {
        env: {
          ...process.env,
          CLEARROLL_TEST_BRIDGE: '1',
          CLEARROLL_TEST_DATA_DIR: join(profileDir, 'app'),
          WEBVIEW2_USER_DATA_FOLDER: join(profileDir, 'webview2'),
          WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS: extraArgs,
        },
        stdio: 'ignore',
      });
      browser = await connectCdpWithRetry(`http://127.0.0.1:${port}`, opts.timeoutMs);
      page = await waitForBridgePage(browser, opts.timeoutMs);
      page.on('pageerror', (e) => pageErrors.push(e.message));
    }

    let photoPath = '/mock/Roll 01/L1000001.DNG';
    if (!opts.mockWeb) {
      photoPath = opts.photo ? resolve(opts.photo) : join(profileDir, 'synthetic-chart.tif');
      if (!opts.photo) writeSyntheticTiff(photoPath);
    } else if (opts.photo) {
      photoPath = opts.photo;
    }

    let initialStats = null;
    await record('1. Attach & Host Ready', async () => {
      const state = await page.evaluate(
        (t) => globalThis.__CLEARROLL_TEST__.waitForHostReady(t),
        opts.timeoutMs,
      );
      return {
        exe: targetExe,
        hostVersion: state.hello?.hostVersion ?? 'unknown',
        device: state.hello?.device ?? 'mock',
        catalogStocks: state.catalogSummary.totalStocks,
      };
    });

    await record('2. Open Photograph & First Render', async () => {
      const beforeVer = await page.evaluate(() => globalThis.__CLEARROLL_TEST__.getState().imageVersion);
      await page.evaluate((p) => globalThis.__CLEARROLL_TEST__.openPaths([p]), photoPath);
      const state = await page.evaluate(
        ([v, t]) => globalThis.__CLEARROLL_TEST__.waitForRender(v, t),
        [beforeVer, opts.timeoutMs],
      );
      initialStats = await page.evaluate(() => globalThis.__CLEARROLL_TEST__.sampleFrameStats());
      if (!initialStats || initialStats.nonZeroPixels === 0 || initialStats.stdDevLuma <= 0.001) {
        throw new Error(`Rendered image looks blank or flat: ${JSON.stringify(initialStats)}`);
      }
      await page.screenshot({ path: join(outDir, '01-initial-render.png') });
      return {
        selection: state.selection,
        frameKind: state.frameKind,
        nativeSize: state.nativeSize,
        print: state.print,
        stats: initialStats,
      };
    });

    await record('3. Switch Film Stock', async () => {
      const cur = await page.evaluate(() => globalThis.__CLEARROLL_TEST__.getState());
      const nextFilm = cur.catalogSummary.filmStocks.find((id) => id !== cur.params.filmStock);
      if (!nextFilm) throw new Error('No alternate film stock found in catalog');
      await page.evaluate((stock) => {
        globalThis.__CLEARROLL_TEST__.selectFilmStock(stock);
      }, nextFilm);
      const after = await page.evaluate(
        ([v, t]) => globalThis.__CLEARROLL_TEST__.waitForRender(v, t),
        [cur.imageVersion, opts.timeoutMs],
      );
      const stats = await page.evaluate(() => globalThis.__CLEARROLL_TEST__.sampleFrameStats());
      if (!stats || stats.checksum === initialStats.checksum) {
        throw new Error(`Switching film stock (${nextFilm}) produced identical pixels.`);
      }
      await page.screenshot({ path: join(outDir, '02-film-switch.png') });
      return { filmStock: after.params.filmStock, stats };
    });

    await record('4. Interactive Exposure Drag & Preview Tier', async () => {
      const before = await page.evaluate(() => globalThis.__CLEARROLL_TEST__.sampleFrameStats());
      let lastVersion = await page.evaluate(() => globalThis.__CLEARROLL_TEST__.getState().imageVersion);
      await page.evaluate(() => globalThis.__CLEARROLL_TEST__.beginGesture());
      for (const ev of [0.5, 1.0, 1.5]) {
        await page.evaluate((val) => globalThis.__CLEARROLL_TEST__.setExposure(val), ev);
        const nextState = await page.evaluate(
          ([v, t]) => globalThis.__CLEARROLL_TEST__.waitForRender(v, t),
          [lastVersion, opts.timeoutMs],
        );
        lastVersion = nextState.imageVersion;
      }
      const after = await page.evaluate(() => globalThis.__CLEARROLL_TEST__.sampleFrameStats());
      if (!after || after.meanLuma <= before.meanLuma) {
        throw new Error(`Exposure +1.5 EV did not brighten image (before=${before?.meanLuma}, after=${after?.meanLuma})`);
      }
      await page.screenshot({ path: join(outDir, '03-exposure-drag.png') });
      return { beforeMeanLuma: before.meanLuma, afterMeanLuma: after.meanLuma };
    });

    await record('5. UI Module Switch (Library <-> Edit)', async () => {
      await page.locator('[data-testid="module-library"]').click();
      await page.waitForFunction(() => globalThis.__CLEARROLL_TEST__.getState().module === 'library');
      await page.screenshot({ path: join(outDir, '04-library-view.png') });
      await page.locator('[data-testid="module-develop"]').click();
      await page.waitForFunction(
        () => {
          const s = globalThis.__CLEARROLL_TEST__.getState();
          return s.module === 'develop' && Boolean(s.engineSession) && !s.developing && !s.redecoding;
        },
        undefined,
        { timeout: opts.timeoutMs },
      );
      return { ok: true };
    });

    if (opts.mockWeb) {
      steps.push({
        name: '6. Real File Export (JPEG & TIFF)',
        status: 'SKIP',
        ms: 0,
        detail: 'Skipped disk file verification in --mock-web mode',
      });
    } else {
      await record('6. Real File Export (JPEG & TIFF)', async () => {
        const jpegOut = await page.evaluate(
          (dir) => globalThis.__CLEARROLL_TEST__.exportCurrent({ dir, format: 'jpeg', quality: 92 }),
          exportDir,
        );
        if (jpegOut.kind !== 'written') throw new Error(`JPEG export failed: ${JSON.stringify(jpegOut)}`);
        const jpegBytes = checkImageMagic(jpegOut.path, 'jpeg');

        const tiffOut = await page.evaluate(
          (dir) => globalThis.__CLEARROLL_TEST__.exportCurrent({ dir, format: 'tiff' }),
          exportDir,
        );
        if (tiffOut.kind !== 'written') throw new Error(`TIFF export failed: ${JSON.stringify(tiffOut)}`);
        const tiffBytes = checkImageMagic(tiffOut.path, 'tiff');

        return {
          jpeg: { path: jpegOut.path, width: jpegOut.width, height: jpegOut.height, bytes: jpegBytes },
          tiff: { path: tiffOut.path, width: tiffOut.width, height: tiffOut.height, bytes: tiffBytes },
        };
      });
    }

    let finalTelemetry = null;
    await record('7. Runtime Errors & Telemetry Health', async () => {
      const state = await page.evaluate(() => globalThis.__CLEARROLL_TEST__.getState());
      finalTelemetry = await page.evaluate(() => globalThis.__CLEARROLL_TEST__.getTelemetry());
      if (state.hostState?.phase !== 'ready') {
        throw new Error(`Host unhealthy at end of test: ${JSON.stringify(state.hostState)}`);
      }
      if (pageErrors.length > 0 || finalTelemetry.telemetry.errorCount > 0) {
        throw new Error(`Runtime errors observed: ${JSON.stringify({ pageErrors, recent: finalTelemetry.telemetry.recentErrors })}`);
      }
      return finalTelemetry;
    });

    const report = {
      generatedAt: new Date().toISOString(),
      mode: opts.mockWeb ? 'mock-web' : 'live-desktop',
      executable: targetExe,
      outDir,
      steps,
      telemetry: finalTelemetry,
    };
    writeFileSync(join(outDir, 'report.json'), JSON.stringify(report, null, 2));

    const lines = [
      '# ClearRoll Live Verification Report',
      '',
      `- **Mode**: \`${report.mode}\``,
      `- **Executable**: \`${targetExe}\``,
      `- **Renderer**: \`${finalTelemetry?.telemetry?.renderer?.backend ?? 'unknown'}\` (${finalTelemetry?.telemetry?.renderer?.displayPrecision ?? 'unknown'}, maxTexture=${finalTelemetry?.telemetry?.renderer?.maxTexture ?? 'n/a'})`,
      `- **Total Renders**: ${finalTelemetry?.telemetry?.renderCount ?? 0} (GPU histogram hits: ${finalTelemetry?.telemetry?.gpuHistogramCount ?? 0})`,
      `- **Runtime Errors**: ${finalTelemetry?.telemetry?.errorCount ?? 0}`,
      '',
      '## Checks',
      '| Step | Status | Duration |',
      '| :--- | :---: | ---: |',
      ...steps.map((s) => `| ${s.name} | **${s.status}** | ${s.ms} ms |`),
      '',
      `Artifacts saved in: \`${outDir}\``,
    ];
    writeFileSync(join(outDir, 'report.md'), lines.join('\n'));
    console.log(`\nVerification complete: ${outDir}`);
  } finally {
    if (browser) await browser.close().catch(() => {});
    if (appProc && !appProc.killed) {
      if (process.platform === 'win32' && appProc.pid) {
        try {
          execFileSync('taskkill', ['/PID', String(appProc.pid), '/T', '/F'], { stdio: 'ignore' });
        } catch {
          appProc.kill();
        }
      } else {
        appProc.kill();
      }
    }
    if (!opts.keepData) {
      try {
        rmSync(profileDir, { recursive: true, force: true, maxRetries: 8, retryDelay: 250 });
      } catch (err) {
        console.warn(
          `[warn] Could not remove temp profile ${profileDir}: ${err instanceof Error ? err.message : String(err)}`,
        );
      }
    }
  }
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
