#!/usr/bin/env node
// live-verify.mjs — launches an installed ClearRoll binary (or Vite mock-web)
// in an isolated profile with WebView2 CDP + CLEARROLL_TEST_BRIDGE=1, drives a
// modular end-to-end editing, geometry, mask, batch, and performance verification
// suite, and writes screenshots + report.json + report.md + acceptance-measurements.json
// without touching the user's real ClearRoll profile.

import { execFileSync, spawn } from 'node:child_process';
import { copyFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import net from 'node:net';
import os from 'node:os';
import { basename, dirname, extname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from '@playwright/test';
import { engineStageFields, renderPhaseFields, timingGroups, timingStats } from './render-timing.mjs';

const desktopDir = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const repoRoot = resolve(desktopDir, '..');
const ALL_SUITES = ['smoke', 'film', 'geometry', 'lens', 'masks', 'batch', 'library', 'presets', 'creative', 'system', 'perf'];

function summarizeRenderTiming({ telemetry, memoryReport }, mockWeb) {
  const rendered = telemetry.recentRenders ?? [];
  const phases = Object.fromEntries(['live', 'full'].map(tier => {
    const displayed = rendered.filter(event => event.tier === tier && event.status === 'presented');
    const totals = Object.fromEntries(renderPhaseFields.map(key => [key, timingStats(displayed.map(event => event[key]))]));
    const stages = Object.fromEntries(engineStageFields.map(key =>
      [key, timingStats(displayed.map(event => event.engine_stages_ms?.[key]))]));
    return [tier, { ...totals, engine_stages: stages }];
  }));
  return {
    ...phases,
    decode: timingStats(mockWeb ? [] : (telemetry.decodeMs ?? [])),
    staleDrops: telemetry.staleDrops ?? null,
    peak_vram_bytes: memoryReport?.peak_vram_bytes ?? null,
    peak_host_rss_bytes: memoryReport?.process_peak_rss_bytes ?? null,
  };
}

function renderTimingMarkdown(timing) {
  if (!timing) return [];
  const cell = metric => metric.samples ? `${metric.p95_ms.toFixed(2)} ms (n=${metric.samples})` : '—';
  return [
    '## Render timing (P95)',
    '',
    '| Phase | Live | Full |',
    '| :--- | ---: | ---: |',
    ...renderPhaseFields.map(key => `| ${key} | ${cell(timing.live[key])} | ${cell(timing.full[key])} |`),
    ...engineStageFields.map(key =>
      `| T2 / ${key} | ${cell(timing.live.engine_stages[key])} | ${cell(timing.full.engine_stages[key])} |`),
    '',
    `- Source decode: ${cell(timing.decode)}`,
    `- Superseded frames returned by host: ${timing.staleDrops ?? 'unavailable'}`,
    `- Peak device-local Vulkan allocations: ${timing.peak_vram_bytes ?? 'unavailable'} bytes`,
    `- Peak host RSS: ${timing.peak_host_rss_bytes ?? 'unavailable'} bytes`,
    '',
  ];
}

function scenarioTimingMarkdown(scenarios) {
  if (!scenarios.length) return [];
  const cell = stats => stats.p95_ms === null ? '—' : stats.p95_ms.toFixed(2);
  return [
    '## Render scenarios',
    '',
    '| Scenario | Tier and pixels | Print cache | n | Total P50 ms | Total P95 ms | T2 P95 ms | T3 P95 ms |',
    '| --- | --- | --- | ---: | ---: | ---: | ---: | ---: |',
    ...scenarios.flatMap(({ name, groups }) => groups.length ? groups.map(g =>
      `| ${name} | ${g.tier} ${g.width}×${g.height} ${g.format} | ${g.printCache} | ${g.presented} | ${g.total.p50_ms?.toFixed(2) ?? '—'} | ${cell(g.total)} | ${cell(g.timings.engine_ms)} | ${cell(g.timings.transport_ms)} |`)
      : [`| ${name} | — | — | 0 | — | — | — | — |`]),
    '',
    'Each total is the percentile of complete per-frame traces. A resident pan may submit no host frame.',
    '',
  ];
}

function parseSuites(raw) {
  if (!raw || raw === 'smoke') return new Set(['smoke']);
  if (raw === 'all') return new Set(ALL_SUITES);
  const chosen = new Set();
  for (const part of String(raw).split(',').map((s) => s.trim().toLowerCase()).filter(Boolean)) {
    if (part === 'all') return new Set(ALL_SUITES);
    if (!ALL_SUITES.includes(part)) {
      throw new Error(`Unknown --suite entry '${part}'. Valid: ${ALL_SUITES.join(', ')}, all`);
    }
    chosen.add(part);
  }
  return chosen.size ? chosen : new Set(['smoke']);
}

function parseArgs(argv) {
  const opts = {
    exe: null,
    photo: null,
    out: null,
    mockWeb: false,
    keepData: false,
    timeoutMs: 45_000,
    suiteRaw: 'smoke',
    auditCommit: null,
    layer2SpikeHost: null,
    layer2SpikeDir: null,
  };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === '--exe') opts.exe = argv[++i];
    else if (a === '--raw-dir') opts.rawDir = argv[++i];
    else if (a === '--photo') opts.photo = argv[++i];
    else if (a === '--out') opts.out = argv[++i];
    else if (a === '--mock-web') opts.mockWeb = true;
    else if (a === '--keep-data') opts.keepData = true;
    else if (a === '--timeout-ms') opts.timeoutMs = Number(argv[++i]) || 45_000;
    else if (a === '--suite') opts.suiteRaw = argv[++i] ?? 'smoke';
    else if (a === '--audit-commit') opts.auditCommit = argv[++i] ?? null;
    else if (a === '--layer2-spike-host') opts.layer2SpikeHost = argv[++i];
    else if (a === '--layer2-spike-dir') opts.layer2SpikeDir = argv[++i];
    else if (a === '--help' || a === '-h') {
      console.log(`Usage: node scripts/live-verify.mjs [options]
  --exe <path>         Path to installed clearroll.exe / spektralab.exe
  --photo <path>       Path to a real RAW/TIFF/JPEG photo (optional; generates synthetic TIFF if omitted)
  --out <dir>          Output directory for report, measurements & screenshots (default: temp dir)
  --suite <csv|all>    Comma-separated suites: ${ALL_SUITES.join(',')},all (default: smoke)
  --suite installed   Windows package acceptance; requires --exe and --photo <RAW>
  --suite pv2         Native photo process selection; requires --exe and --photo <RAW>
  --suite retouch-clone / retouch-heal
                      Native retouch brush; requires --exe and --photo <RAW>
  --suite linear-view / linear-view-masked
                      Native WebGPU drag and pixel parity; requires --exe and --photo <45 MP RAW>
  --suite linear-view-hdr Native experimental WebGPU highlights; requires --exe and --photo <bright RAW>
  --suite embedded-profile Native DNG camera profile, requires --exe and --photo <embedded.dng>
  --suite display-profile Native Windows display ICC and proof isolation; requires --exe
  --suite projects     Project, grade, export and restart using an isolated photo copy (--exe and --photo)
  --suite full-view-transport Native 100% zoom and desktop RAM; requires --exe and --photo <33 MP RAW>
  --suite raw-navigation Native keyboard, reverse and 100% draws; --exe and --raw-dir <20 RAW copies>
  --suite lens           Manual lens pick / independent sub-switches / DNG opcodes on the native host
                         (requires --exe and a real RAW/DNG; not available with --mock-web)
  --suite layer2-spike   Windows WebView2/Vulkan shader probe; requires --exe,
                        --layer2-spike-host <test host> and --layer2-spike-dir <build output>
  --suite perf-scenes    Native render baseline for grade, film, print, zoom, pan and switching RAW frames
  --audit-commit <sha> Git commit SHA recorded in acceptance-measurements.json
  --mock-web           Run against Vite mock-web (?testBridge=1) instead of native exe
  --keep-data          Preserve isolated temp AppData/WebView2 directory after exit`);
      process.exit(0);
    }
  }
  if (opts.suiteRaw === 'installed') {
    if (opts.mockWeb || !opts.exe || !opts.photo || process.platform !== 'win32') {
      throw new Error('The installed suite requires Windows, --exe and --photo <RAW>.');
    }
    opts.suites = new Set(['installed']);
  } else if (opts.suiteRaw === 'projects') {
    if (opts.mockWeb || !opts.exe || !opts.photo) throw new Error('The projects suite needs --exe and --photo.');
    opts.suites = new Set(['projects']);
  } else if (opts.suiteRaw === 'pv2') {
    if (opts.mockWeb || !opts.exe || !opts.photo || process.platform !== 'win32') {
      throw new Error('The pv2 suite requires Windows, --exe and --photo <RAW>.');
    }
    opts.suites = new Set(['pv2']);
  } else if (opts.suiteRaw === 'retouch-clone' || opts.suiteRaw === 'retouch-heal') {
    if (opts.mockWeb || !opts.exe || !opts.photo || process.platform !== 'win32') {
      throw new Error('The retouch suites require Windows, --exe and --photo <RAW>.');
    }
    opts.suites = new Set([opts.suiteRaw]);
  } else if (opts.suiteRaw === 'linear-view' || opts.suiteRaw === 'linear-view-masked' || opts.suiteRaw === 'linear-view-hdr') {
    if (opts.mockWeb || !opts.exe || !opts.photo || process.platform !== 'win32') {
      throw new Error('The linear-view suites require Windows, --exe and --photo <RAW>.');
    }
    opts.suites = new Set([opts.suiteRaw]);
  } else if (opts.suiteRaw === 'embedded-profile') {
    if (opts.mockWeb || !opts.exe || process.platform !== 'win32' || !/\.dng$/i.test(opts.photo ?? '')) {
      throw new Error('The embedded-profile suite requires Windows, --exe and --photo <embedded.dng>.');
    }
    opts.suites = new Set([opts.suiteRaw]);
  } else if (opts.suiteRaw === 'display-profile') {
    if (opts.mockWeb || !opts.exe || process.platform !== 'win32') {
      throw new Error('The display-profile suite requires Windows and --exe.');
    }
    opts.suites = new Set(['display-profile']);
  } else if (opts.suiteRaw === 'raw-navigation') {
    if (opts.mockWeb || !opts.exe || !opts.rawDir || process.platform !== 'win32') {
      throw new Error('The raw-navigation suite requires Windows, --exe and --raw-dir.');
    }
    opts.suites = new Set([opts.suiteRaw]);
  } else if (opts.suiteRaw === 'full-view-transport') {
    if (opts.mockWeb || !opts.exe || !opts.photo || process.platform !== 'win32') {
      throw new Error('The full-view-transport suite requires Windows, --exe and --photo <33 MP RAW>.');
    }
    opts.suites = new Set([opts.suiteRaw]);
  } else if (opts.suiteRaw === 'layer2-spike') {
    if (opts.mockWeb || !opts.exe || !opts.layer2SpikeHost || !opts.layer2SpikeDir || process.platform !== 'win32') {
      throw new Error('The layer2-spike suite requires Windows and explicit --exe, --layer2-spike-host and --layer2-spike-dir.');
    }
    opts.suites = new Set(['layer2-spike']);
  } else if (opts.suiteRaw === 'perf-scenes') {
    if (opts.mockWeb || !opts.exe || !opts.photo) {
      throw new Error('The perf-scenes suite requires an explicit native --exe and --photo <RAW>.');
    }
    opts.suites = new Set(['perf', 'perf-scenes']);
  } else {
    opts.suites = parseSuites(opts.suiteRaw);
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
          out.push(join(dir, 'clearroll.exe'), join(dir, 'ClearRoll.exe'), join(dir, 'spektralab.exe'));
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
        join(process.env.LOCALAPPDATA ?? '', 'ClearRoll', 'clearroll.exe'),
        join(process.env.LOCALAPPDATA ?? '', 'Programs', 'ClearRoll', 'clearroll.exe'),
        'C:\\Program Files\\ClearRoll\\clearroll.exe',
        join(process.env.LOCALAPPDATA ?? '', 'ClearRoll', 'spektralab.exe'),
        join(process.env.LOCALAPPDATA ?? '', 'Programs', 'ClearRoll', 'spektralab.exe'),
        'C:\\Program Files\\ClearRoll\\spektralab.exe',
        'C:\\Program Files\\ClearRoll\\ClearRoll.exe',
        join(desktopDir, 'src-tauri', 'target', 'release', 'clearroll.exe'),
        join(desktopDir, 'src-tauri', 'target', 'debug', 'clearroll.exe'),
        join(desktopDir, 'src-tauri', 'target', 'release', 'spektralab.exe'),
        join(desktopDir, 'src-tauri', 'target', 'debug', 'spektralab.exe'),
      ]
    : [
        '/usr/bin/clearroll',
        '/usr/bin/spektralab',
        join(desktopDir, 'src-tauri', 'target', 'release', 'clearroll'),
        join(desktopDir, 'src-tauri', 'target', 'debug', 'clearroll'),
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

function resolveGitCommit(explicit) {
  if (explicit && /^[a-fA-F0-9]{40}$/.test(explicit)) return explicit;
  try {
    return execFileSync('git', ['-C', repoRoot, 'rev-parse', 'HEAD'], {
      encoding: 'utf8',
      stdio: ['ignore', 'pipe', 'ignore'],
    }).trim();
  } catch {
    return '0000000000000000000000000000000000000000';
  }
}

/** Deterministic 640x480 uncompressed TIFF with asymmetric corners + greyscale wedge + 4x3 colour patches. */
function writeSyntheticTiff(filePath, variant = 0) {
  const W = 640;
  const H = 480;
  const numTags = 9;
  const headerSize = 8;
  const ifdSize = 2 + numTags * 12 + 4;
  const bpsOffset = headerSize + ifdSize;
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
  tag(256, 4, 1, W);
  tag(257, 4, 1, H);
  tag(258, 3, 3, bpsOffset);
  tag(259, 3, 1, 1);
  tag(262, 3, 1, 2);
  tag(273, 4, 1, pixelOffset);
  tag(277, 3, 1, 3);
  tag(278, 4, 1, H);
  tag(279, 4, 1, pixelBytes);
  buf.writeUInt32LE(0, pos);

  buf.writeUInt16LE(8, bpsOffset);
  buf.writeUInt16LE(8, bpsOffset + 2);
  buf.writeUInt16LE(8, bpsOffset + 4);

  const shift = (variant * 23) % 45;
  for (let y = 0; y < H; y++) {
    for (let x = 0; x < W; x++) {
      const idx = pixelOffset + (y * W + x) * 3;
      const nx = x / (W - 1);
      const ny = y / (H - 1);
      let r = Math.min(255, Math.round(32 + 190 * nx + shift * 0.4));
      let g = Math.min(255, Math.round(40 + 165 * ny));
      let b = Math.min(255, Math.round(50 + 155 * (1 - nx * 0.6)));
      // Asymmetric markers for orientation & crop/rotation validation:
      if (nx < 0.22 && ny < 0.22) {
        r = 245; g = 180; b = 60; // Bright warm top-left anchor
      } else if (nx > 0.78 && ny > 0.78) {
        r = 18; g = 32; b = 78; // Dark cool bottom-right anchor
      } else if (ny > 0.86) {
        const gStep = Math.round(255 * Math.floor(nx * 11) / 10);
        r = gStep; g = gStep; b = gStep;
      } else if (nx > 0.15 && nx < 0.85 && ny > 0.15 && ny < 0.82) {
        const col = Math.floor(((nx - 0.15) / 0.7) * 4);
        const row = Math.floor(((ny - 0.15) / 0.67) * 3);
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
  const minBytes = format === 'zip' ? 22 : 4096;
  if (data.length < minBytes) throw new Error(`Exported ${format} file unexpectedly small (${data.length} B): ${filePath}`);
  if (format === 'jpeg') {
    if (data[0] !== 0xff || data[1] !== 0xd8 || data[2] !== 0xff) {
      throw new Error(`Invalid JPEG signature in ${filePath}`);
    }
  } else if (format === 'png') {
    if (data[0] !== 0x89 || data[1] !== 0x50 || data[2] !== 0x4e || data[3] !== 0x47) {
      throw new Error(`Invalid PNG signature in ${filePath}`);
    }
  } else if (format === 'tiff') {
    const le = data[0] === 0x49 && data[1] === 0x49 && data[2] === 0x2a && data[3] === 0x00;
    const be = data[0] === 0x4d && data[1] === 0x4d && data[2] === 0x00 && data[3] === 0x2a;
    if (!le && !be) throw new Error(`Invalid TIFF signature in ${filePath}`);
  } else if (format === 'zip') {
    if (data[0] !== 0x50 || data[1] !== 0x4b || data[2] !== 0x03 || data[3] !== 0x04) {
      throw new Error(`Invalid ZIP signature in ${filePath}`);
    }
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

async function waitForIdleRender(page, timeoutMs, quietMs = 550) {
  const started = Date.now();
  let lastVersion = -1;
  let stableSince = Date.now();
  while (Date.now() - started < timeoutMs) {
    const st = await page.evaluate(() => {
      const s = globalThis.__CLEARROLL_TEST__.getState();
      return {
        imageVersion: s.imageVersion,
        developing: s.developing,
        redecoding: s.redecoding,
        batchExporting: s.batchExporting,
      };
    });
    if (st.developing || st.redecoding || st.batchExporting) {
      lastVersion = st.imageVersion;
      stableSince = Date.now();
    } else if (st.imageVersion !== lastVersion) {
      lastVersion = st.imageVersion;
      stableSince = Date.now();
    } else if (Date.now() - stableSince >= quietMs) {
      return st.imageVersion;
    }
    await new Promise((r) => setTimeout(r, 120));
  }
  return lastVersion;
}

async function main() {
  const opts = parseArgs(process.argv.slice(2));
  const installedCheck = opts.suites.has('installed');
  const outDir = opts.out ? resolve(opts.out) : mkdtempSync(join(os.tmpdir(), 'clearroll-live-verify-'));
  mkdirSync(outDir, { recursive: true });
  const profileDir = mkdtempSync(join(os.tmpdir(), 'clearroll-test-profile-'));
  const exportDir = join(outDir, 'exports');
  mkdirSync(exportDir, { recursive: true });

  const steps = [];
  const perfMetrics = {};
  const renderScenarios = [];
  let postExposureTelemetry = null;
  const record = async (name, suite, fn) => {
    const t0 = Date.now();
    try {
      const detail = await fn();
      if (detail?.skipReason) {
        steps.push({ name, suite, status: 'SKIP', ms: Date.now() - t0, detail });
        console.log(`[SKIP] [${suite}] ${name}: ${detail.skipReason}`);
        return;
      }
      steps.push({ name, suite, status: 'PASS', ms: Date.now() - t0, detail });
      console.log(`[PASS] [${suite}] ${name} (${Date.now() - t0} ms)`);
    } catch (e) {
      const message = e instanceof Error ? e.message : String(e);
      steps.push({ name, suite, status: 'FAIL', ms: Date.now() - t0, error: message });
      console.error(`[FAIL] [${suite}] ${name}: ${message}`);
      throw e;
    }
  };
  const skipStep = (name, suite, detail) => {
    steps.push({ name, suite, status: 'SKIP', ms: 0, detail });
    console.log(`[SKIP] [${suite}] ${name}: ${detail}`);
  };

  let appProc = null;
  let browser = null;
  let page = null;
  let targetExe = opts.mockWeb ? 'vite:mock-web' : null;
  const pageErrors = [];
  let finalTelemetry = null;
  const launchDesktop = async () => {
    targetExe = findInstalledExe(opts.exe);
    const port = await allocatePort();
    const env = { ...process.env };
    if (installedCheck) {
      for (const key of ['CLEARROLL_MOCK_HOST', 'SPEKTRALAB_MOCK_HOST', 'CLEARROLL_HOST_DIR', 'SPEKTRALAB_HOST_DIR']) {
        delete env[key];
      }
    }
    const extraArgs = [
      env.WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS,
      `--remote-debugging-port=${port}`,
      '--disable-background-timer-throttling',
      '--disable-renderer-backgrounding',
      '--disable-backgrounding-occluded-windows',
    ].filter(Boolean).join(' ');
    appProc = spawn(targetExe, [], {
      ...(installedCheck ? { cwd: dirname(targetExe) } : {}),
      env: {
        ...env,
        CLEARROLL_TEST_BRIDGE: '1',
        ...(opts.suites.has('raw-navigation') ? {
          APPDATA: join(profileDir, 'roaming'), LOCALAPPDATA: join(profileDir, 'local'),
        } : {}),
        CLEARROLL_TEST_DATA_DIR: join(profileDir, 'app'),
        WEBVIEW2_USER_DATA_FOLDER: join(profileDir, 'webview2'),
        WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS: extraArgs,
      },
      stdio: 'ignore',
    });
    browser = await connectCdpWithRetry(`http://127.0.0.1:${port}`, opts.timeoutMs);
    page = await waitForBridgePage(browser, opts.timeoutMs);
    page.on('pageerror', (e) => pageErrors.push(e.message));
    if (installedCheck && new URL(page.url()).hostname !== 'tauri.localhost') {
      throw new Error(`Expected the packaged WebView, received ${page.url()}`);
    }
  };
  const closeDesktop = async () => {
    await page.evaluate(() => {
      void globalThis.__TAURI_INTERNALS__.invoke('plugin:window|close', { label: 'main' });
    }).catch(() => {});
    const deadline = Date.now() + opts.timeoutMs;
    while (appProc.exitCode === null && appProc.signalCode === null && Date.now() < deadline) {
      await new Promise((resolve) => setTimeout(resolve, 100));
    }
    if (appProc.exitCode !== 0) throw new Error('The packaged application did not close normally.');
    await browser.close().catch(() => {});
  };
  const sourceRevision = { commit: resolveGitCommit(opts.auditCommit) };
  if (!opts.auditCommit && sourceRevision.commit) {
    sourceRevision.workingTreeDirty = execFileSync('git', ['-C', repoRoot, 'status', '--porcelain'], {
      encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'],
    }).trim().length > 0;
  }
  let reportWritten = false;
  const reportPath = join(outDir, 'report.json');
  const writeReports = () => {
    if (!steps.length) return;
    const report = {
      generatedAt: new Date().toISOString(),
      source: sourceRevision,
      mode: opts.mockWeb ? 'mock-web' : 'live-desktop',
      suites: [...opts.suites],
      executable: targetExe,
      outDir,
      steps,
      perfMetrics,
      telemetry: finalTelemetry,
    };
    writeFileSync(reportPath, JSON.stringify(report, null, 2));

    const lines = [
      '# ClearRoll Live Verification Report',
      '',
      `- **Mode**: \`${report.mode}\``,
      `- **Suites**: \`${report.suites.join(', ')}\``,
      `- **Executable**: \`${targetExe}\``,
      `- **Renderer**: \`${finalTelemetry?.telemetry?.renderer?.backend ?? 'unknown'}\` (${finalTelemetry?.telemetry?.renderer?.displayPrecision ?? 'unknown'}, maxTexture=${finalTelemetry?.telemetry?.renderer?.maxTexture ?? 'n/a'})`,
      `- **Total Renders**: ${finalTelemetry?.telemetry?.renderCount ?? 0} (GPU histogram hits: ${finalTelemetry?.telemetry?.gpuHistogramCount ?? 0})`,
      `- **Runtime Errors**: ${finalTelemetry?.telemetry?.errorCount ?? 0}`,
      '',
      ...renderTimingMarkdown(perfMetrics.render_timing),
      ...scenarioTimingMarkdown(renderScenarios),
      '## Checks',
      '| Suite | Step | Status | Duration |',
      '| :--- | :--- | :---: | ---: |',
      ...steps.map((s) => `| ${s.suite} | ${s.name} | **${s.status}** | ${s.ms} ms |`),
      '',
      `Artifacts saved in: \`${outDir}\``,
    ];
    writeFileSync(join(outDir, 'report.md'), lines.join('\n'));
    reportWritten = true;
  };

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
      await launchDesktop();
    }

    if (opts.suites.has('layer2-spike')) {
      const { runLayer2Spike } = await import('./layer2-spike.mjs');
      await record('Compare Layer 2 in Vulkan 1.0, Vulkan 1.2 and WebView2', 'layer2-spike', () =>
        runLayer2Spike(page, opts.layer2SpikeHost, opts.layer2SpikeDir, opts.timeoutMs));
      const { runLinearLayer2Probe } = await import('./layer2-linear-probe.mjs');
      await record('Compare linear grade and four masks on three GPU paths', 'layer2-spike', () =>
        runLinearLayer2Probe(page, opts.layer2SpikeHost, opts.layer2SpikeDir, opts.timeoutMs));
      writeReports();
      console.log(`\nVerification complete: ${outDir}`);
      return;
    }

    if (opts.suites.has('raw-navigation')) {
      const { verifyRawNavigation } = await import('./raw-navigation.mjs');
      await record('Verify 20 RAW destinations, reversal and native detail', opts.suiteRaw, async () => {
        const result = await verifyRawNavigation(page, opts.rawDir, profileDir, opts.timeoutMs);
        if (pageErrors.length) throw new Error(`WebView reported ${pageErrors.length} error(s)`);
        return result;
      });
      writeReports();
      return;
    }

    if (opts.suites.has('full-view-transport')) {
      const photo = join(profileDir, `full-view${extname(opts.photo)}`);
      copyFileSync(resolve(opts.photo), photo);
      const { measureFullViewTransport } = await import('./full-view-transport.mjs');
      await record('Measure cached 100% zoom and desktop memory', opts.suiteRaw, () =>
        measureFullViewTransport(page, photo, appProc.pid, opts.timeoutMs, waitForIdleRender));
      writeReports();
      console.log(`\nVerification complete: ${outDir}`);
      return;
    }

    if (opts.suites.has('embedded-profile')) {
      const photo = join(profileDir, 'embedded.dng');
      copyFileSync(resolve(opts.photo), photo);
      const { verifyEmbeddedProfile } = await import('./embedded-profile.mjs');
      await record('Apply embedded DNG tables, reload and restore default pixels', opts.suiteRaw, () =>
        verifyEmbeddedProfile(page, photo, opts.timeoutMs, waitForIdleRender));
      writeReports();
      return;
    }

    if (opts.suites.has('display-profile')) {
      const photo = join(profileDir, opts.photo ? `display-profile${extname(opts.photo)}` : 'display-profile.tiff');
      if (opts.photo) copyFileSync(resolve(opts.photo), photo);
      else writeSyntheticTiff(photo, 0);
      const folders = [join(exportDir, 'srgb-view'), join(exportDir, 'p3-view')];
      for (const folder of folders) mkdirSync(folder, { recursive: true });
      const { verifyDisplayProfile, verifyDisplayRoundTrip } = await import('./display-profile.mjs');
      await record('Read Windows WCS and verify isolated proof and export bytes', 'display-profile', () =>
        verifyDisplayProfile(page, photo, folders, opts.timeoutMs));
      await record('Verify A → B → A redraws and fixed output across distinct ICCs', 'display-profile', () =>
        verifyDisplayRoundTrip(page, exportDir, opts.timeoutMs));
      writeReports();
      console.log(`\nVerification complete: ${outDir}`);
      return;
    }

    if (opts.suites.has('linear-view-hdr')) {
      const photo = join(profileDir, 'hdr-view' + extname(opts.photo));
      copyFileSync(resolve(opts.photo), photo);
      const { runLinearView, verifyHdrRestart } = await import('./linear-view.mjs');
      await record('Measure PV2 HDR highlights after exposure settles', opts.suiteRaw, () =>
        runLinearView(page, photo, opts.timeoutMs, { hdr: true }));
      await record('Keep SDR preference and image edits after restarting the desktop', opts.suiteRaw, () =>
        verifyHdrRestart(page, photo, opts.timeoutMs, async () => {
          await closeDesktop();
          await launchDesktop();
          return page;
        }));
      writeReports();
      return;
    }

    if (opts.suites.has('linear-view') || opts.suites.has('linear-view-masked')) {
      const photo = join(profileDir, `linear-view${extname(opts.photo)}`);
      copyFileSync(resolve(opts.photo), photo);
      const { runLinearView, runLinearViewFallback, verifyStaleLinearFrame } = await import('./linear-view.mjs');
      await record('Drag PV2 exposure for three seconds and compare against Vulkan', opts.suiteRaw, () =>
        runLinearView(page, photo, opts.timeoutMs, { masked: opts.suites.has('linear-view-masked') }));
      if (opts.suites.has('linear-view')) {
        await record('Discard a superseded native frame before presenting the newest grade', opts.suiteRaw, () =>
          verifyStaleLinearFrame(page, opts.timeoutMs));
        await record('Use native PV2 renders in WebGL2 when WebGPU is unavailable', opts.suiteRaw, () =>
          runLinearViewFallback(page, photo, opts.timeoutMs));
      }
      writeReports();
      console.log(`\nVerification complete: ${outDir}`);
      return;
    }

    if (opts.suites.has('retouch-clone') || opts.suites.has('retouch-heal')) {
      const mode = opts.suites.has('retouch-heal') ? 'heal' : 'clone';
      const photo = join(profileDir, 'sampled-retouch' + extname(opts.photo));
      copyFileSync(resolve(opts.photo), photo);
      await record('Pick a donor, paint, save and disable a native ' + mode + ' brush', opts.suiteRaw, async () => {
        await page.evaluate(async ({ photo, timeout }) => {
          const bridge = globalThis.__CLEARROLL_TEST__;
          await bridge.waitForHostReady(timeout);
          const version = bridge.getState().imageVersion;
          await bridge.openPaths([photo]);
          const state = await bridge.waitForRender(version, timeout);
          if (state.hello?.api !== 'vulkan' || state.frameKind !== 'raw') {
            throw new Error('Retouch acceptance requires a native Vulkan RAW frame');
          }
        }, { photo, timeout: opts.timeoutMs });
        await waitForIdleRender(page, opts.timeoutMs);
        await page.screenshot({ path: join(outDir, 'open.png') });
        const panel = page.getByTestId('right-rail');
        await panel.locator('#darkroom-preDev').click();
        const disclosure = panel.locator('[data-section="retouch"] .disclosure');
        if (await disclosure.getAttribute('aria-expanded') === 'false') await disclosure.click();
        await panel.getByTestId('retouch-mode-' + mode).click();
        const version = await page.evaluate(() => globalThis.__CLEARROLL_TEST__.getState().imageVersion);
        await panel.getByTestId('retouch-pick-source').click();
        const overlay = page.getByTestId('retouch-overlay');
        await overlay.waitFor();
        // The initial RAW preview can still show the film simulation or a half-size decode.
        const waitForFull = (version) => page.waitForFunction((previous) => {
          const state = globalThis.__CLEARROLL_TEST__.getState();
          return state.imageVersion > previous && !state.redecoding && !state.developing && state.print?.tier === 'full';
        }, version, { timeout: opts.timeoutMs });
        await waitForFull(version);
        const sample = () => page.evaluate(() => globalThis.__CLEARROLL_TEST__.sampleFrameStats());
        const before = await sample();
        if (!before) throw new Error('Expected native pixels before applying the brush');
        if (mode === 'heal') {
          const spots = panel.getByTestId('retouch-spot-preview');
          const picture = page.locator('.canvas-gl');
          const normal = await picture.screenshot({ path: join(outDir, 'retouch-normal.png') });
          await spots.click();
          await page.waitForFunction(() =>
            globalThis.getComputedStyle(globalThis.document.querySelector('.canvas-gl')).filter.includes('retouch-spots-'));
          const enhanced = await picture.screenshot({ path: join(outDir, 'retouch-spots.png') });
          if (normal.equals(enhanced)) throw new Error('Spot visualization did not change the canvas display');
          if ((await sample())?.checksum !== before.checksum) {
            throw new Error('Spot visualization altered native preview pixels');
          }
          await spots.click();
          await page.waitForFunction(() =>
            !globalThis.getComputedStyle(globalThis.document.querySelector('.canvas-gl')).filter.includes('retouch-spots-'));
        }
        const box = await overlay.boundingBox();
        if (!box) throw new Error('Expected a visible brush overlay');
        await overlay.click({ position: { x: box.width * 0.48, y: box.height * 0.25 } });
        await page.getByTestId('retouch-source-anchor').waitFor();
        await overlay.click({ position: { x: box.width * 0.60, y: box.height * 0.6 } });
        const paintedVersion = await page.evaluate(() => globalThis.__CLEARROLL_TEST__.getState().imageVersion);
        await panel.getByTestId('retouch-apply').click();
        await panel.getByTestId('retouch-op-0').waitFor({ timeout: opts.timeoutMs });
        const saveDeadline = Date.now() + opts.timeoutMs;
        let op;
        for (;;) {
          op = await page.evaluate(async (image) => {
            const sidecar = await globalThis.__TAURI_INTERNALS__.invoke('sidecar_load', { image });
            return sidecar?.retouch?.[0];
          }, photo);
          if (op?.mode === mode && op.enabled && op.source?.length === 2 && typeof op.id === 'string') break;
          if (Date.now() >= saveDeadline) throw new Error('The painted brush did not reach the saved recipe');
          await new Promise((resolve) => setTimeout(resolve, 100));
        }
        await waitForFull(paintedVersion);
        const after = await sample();
        if (!after || after.checksum === before.checksum) throw new Error('The brush did not change the idle preview');
        await page.getByTestId('canvas').screenshot({ path: join(outDir, 'retouch-applied.png') });
        const exported = await page.evaluate(
          (dir) => globalThis.__CLEARROLL_TEST__.exportCurrent({ dir, format: 'tiff', bitDepth: 16 }), exportDir,
        );
        if (exported.kind !== 'written') throw new Error('Retouched TIFF export failed: ' + JSON.stringify(exported));
        const appliedVersion = await page.evaluate(() => globalThis.__CLEARROLL_TEST__.getState().imageVersion);
        await panel.getByTestId('retouch-op-toggle-' + op.id).click();
        await waitForFull(appliedVersion);
        const restored = await sample();
        if (!restored || restored.width !== before.width || restored.height !== before.height ||
            restored.checksum !== before.checksum) {
          throw new Error('Disabling the brush did not restore the full preview ' +
            JSON.stringify([before, after, restored].map((f) => [f?.width, f?.height, f?.checksum, f?.meanRgb])));
        }
        return { source: op.source, before: before.checksum, after: after?.checksum,
          width: exported.width, height: exported.height, bytes: checkImageMagic(exported.path, 'tiff') };
      });
      writeReports();
      console.log('\nVerification complete: ' + outDir);
      return;
    }

    if (opts.suites.has('pv2')) {
      const photo = join(profileDir, `pv2-selection${extname(opts.photo)}`);
      copyFileSync(resolve(opts.photo), photo);
      await record('Choose PV2, save and export a RAW', 'pv2', async () => {
        await page.evaluate(async ({ photo, timeout }) => {
          const bridge = globalThis.__CLEARROLL_TEST__;
          await bridge.waitForHostReady(timeout);
          const beforeOpen = bridge.getState().imageVersion;
          await bridge.openPaths([photo]);
          await bridge.waitForRender(beforeOpen, timeout);
        }, { photo, timeout: opts.timeoutMs });
        await waitForIdleRender(page, opts.timeoutMs);
        const picked = await page.evaluate(async (timeout) => {
          const bridge = globalThis.__CLEARROLL_TEST__;
          const before = bridge.getState();
          if (before.frameKind !== 'raw' || before.sidecarVersion.processVersion !== 1) throw new Error('Expected an unedited RAW');
          const pixelsBefore = bridge.sampleFrameStats();
          if (!pixelsBefore) throw new Error('Expected native pixels before selecting PV2');
          bridge.setProcessVersion(2);
          const deadline = Date.now() + timeout;
          let imageVersion = before.imageVersion;

          // Selecting the process version can advance imageVersion with the
          // old print before the native RAW source has finished updating.
          while (Date.now() < deadline) {
            const after = await bridge.waitForRender(imageVersion, Math.max(1, deadline - Date.now()));
            imageVersion = after.imageVersion;
            const pixelsAfter = bridge.sampleFrameStats();
            const changed = pixelsAfter && pixelsAfter.meanRgb.some((value, i) => value !== pixelsBefore.meanRgb[i]);
            if (after.sidecarVersion.processVersion === 2 && after.sidecarVersion.processVersionSupported && changed) {
              return { before: pixelsBefore.meanLuma, after: pixelsAfter.meanLuma };
            }
          }
          throw new Error('Selecting PV2 did not present different native pixels');
        }, opts.timeoutMs);
        await page.waitForFunction(async (image) => {
          const sidecar = await globalThis.__TAURI_INTERNALS__.invoke('sidecar_load', { image });
          return sidecar?.processVersion === 2;
        }, photo, { timeout: opts.timeoutMs });
        const result = await page.evaluate(
          (dir) => globalThis.__CLEARROLL_TEST__.exportCurrent({ dir, format: 'tiff', bitDepth: 16 }), exportDir,
        );
        if (result.kind !== 'written') throw new Error(`PV2 TIFF export failed: ${JSON.stringify(result)}`);
        return { ...picked, width: result.width, height: result.height, bytes: checkImageMagic(result.path, 'tiff') };
      });
      await record('Export the PV2 RAW as 16-bit PNG', 'pv2', async () => {
        const result = await page.evaluate(
          (dir) => globalThis.__CLEARROLL_TEST__.exportCurrent({ dir, format: 'png', bitDepth: 16, colorSpace: 'prophoto' }), exportDir,
        );
        if (result.kind !== 'written') throw new Error(`PNG16 export failed: ${JSON.stringify(result)}`);
        const bytes = checkImageMagic(result.path, 'png');
        const png = readFileSync(result.path);
        if (png[24] !== 16 || png[25] !== 2) throw new Error(`Expected RGB16 PNG, got ${png[24]} bit / type ${png[25]}`);
        return { width: result.width, height: result.height, bytes };
      });
      writeReports();
      console.log(`\nVerification complete: ${outDir}`);
      return;
    }

    if (installedCheck) {
      const photo = join(profileDir, `acceptance${extname(opts.photo)}`);
      copyFileSync(resolve(opts.photo), photo);
      const openRaw = async () => {
        const state = await page.evaluate(async ({ photo, timeout }) => {
          const bridge = globalThis.__CLEARROLL_TEST__;
          await bridge.waitForHostReady(timeout);
          const version = bridge.getState().imageVersion;
          await bridge.openPaths([photo]);
          return bridge.waitForRender(version, timeout);
        }, { photo, timeout: opts.timeoutMs });
        if (state.hello?.api !== 'vulkan' || state.frameKind !== 'raw') {
          throw new Error(`Expected Vulkan and a RAW decode, got ${state.hello?.api} / ${state.frameKind}`);
        }
        return { device: state.hello.device, size: state.nativeSize };
      };
      await record('Packaged Vulkan host opens RAW', 'installed', openRaw);
      const exposure = 0.75;
      await record('Exposure changes pixels and writes TIFF', 'installed', async () => {
        await waitForIdleRender(page, opts.timeoutMs);
        const { before, version } = await page.evaluate((ev) => {
          const bridge = globalThis.__CLEARROLL_TEST__;
          const before = bridge.sampleFrameStats();
          const version = bridge.getState().imageVersion;
          bridge.setExposure(ev);
          return { before, version };
        }, exposure);
        if (!before) throw new Error('The RAW had no pixels before editing.');
        // A deferred detail frame can advance imageVersion while the edited
        // preview is still queued. Wait for the actual exposure change.
        const landed = await page.waitForFunction(({ version, meanLuma }) => {
          const bridge = globalThis.__CLEARROLL_TEST__;
          if (bridge.getState().imageVersion <= version) return false;
          const pixels = bridge.sampleFrameStats();
          return pixels && pixels.meanLuma > meanLuma + 0.001 ? pixels : false;
        }, { version, meanLuma: before.meanLuma }, { timeout: opts.timeoutMs });
        const after = await landed.jsonValue();
        await landed.dispose();
        const result = await page.evaluate(
          (dir) => globalThis.__CLEARROLL_TEST__.exportCurrent({ dir, format: 'tiff', bitDepth: 16 }), exportDir,
        );
        if (result.kind !== 'written') throw new Error(`TIFF export failed: ${JSON.stringify(result)}`);
        return { before, after, width: result.width, height: result.height, bytes: checkImageMagic(result.path, 'tiff') };
      });
      await record('Close and reopen the packaged application', 'installed', async () => {
        const sidecarPath = await page.evaluate(
          (image) => globalThis.__TAURI_INTERNALS__.invoke('sidecar_path', { image }), photo,
        );
        const saveDeadline = Date.now() + opts.timeoutMs;
        for (;;) {
          const saved = await page.evaluate(
            (image) => globalThis.__TAURI_INTERNALS__.invoke('sidecar_load', { image }), photo,
          );
          if (saved?.adjustments?.exposure === exposure) break;
          if (Date.now() >= saveDeadline) throw new Error('The exposure edit did not reach disk.');
          await new Promise((resolve) => setTimeout(resolve, 100));
        }
        await closeDesktop();
        const afterClose = JSON.parse(readFileSync(sidecarPath, 'utf8')).adjustments?.exposure;
        if (afterClose !== exposure) throw new Error(`Expected ${exposure} EV at process exit, got ${afterClose}`);
        await launchDesktop();
        await openRaw();
        const reopened = await page.evaluate(async (photo) => {
          const bridge = globalThis.__CLEARROLL_TEST__;
          const disk = await globalThis.__TAURI_INTERNALS__.invoke('sidecar_load', { image: photo });
          return { editor: bridge.getFullSidecar().adjustments.exposure, disk: disk?.adjustments?.exposure,
            selection: bridge.getState().selection };
        }, photo);
        if (reopened.editor !== exposure || reopened.disk !== exposure) {
          throw new Error(`Expected ${exposure} EV after restart, got ${JSON.stringify(reopened)} (fixture ${photo})`);
        }
        if (pageErrors.length) throw new Error(`WebView errors: ${pageErrors.join('; ')}`);
        return { exposure: reopened.editor };
      });
      writeReports();
      console.log(`\nInstalled verification complete: ${outDir}`);
      return;
    }

    let photoPath = '/mock/Roll 01/L1000001.DNG';
    let batchPaths = ['/mock/Roll 01/L1000001.DNG', '/mock/Roll 01/DSC_0002.NEF', '/mock/Roll 01/DSC_0004.ARW'];
    if (!opts.mockWeb) {
      photoPath = opts.photo ? resolve(opts.photo) : join(profileDir, 'synthetic-chart-0.tif');
      if (opts.suites.has('projects')) {
        photoPath = join(profileDir, 'project-source' + extname(opts.photo));
        copyFileSync(opts.photo, photoPath);
      }
      if (!opts.photo) writeSyntheticTiff(photoPath, 0);
      const sameSizeBatch = opts.photo && (opts.suites.has('perf-scenes') || opts.suites.has('batch') && opts.suites.has('perf'));
      const suffix = sameSizeBatch ? extname(photoPath) : '.tif';
      const p1 = join(profileDir, `benchmark-frame-1${suffix}`);
      const p2 = join(profileDir, `benchmark-frame-2${suffix}`);
      if (sameSizeBatch) {
        copyFileSync(photoPath, p1);
        copyFileSync(photoPath, p2);
      } else {
        writeSyntheticTiff(p1, 1);
        writeSyntheticTiff(p2, 2);
      }
      batchPaths = [photoPath, p1, p2];
    } else if (opts.photo) {
      photoPath = opts.photo;
    }

    let initialStats = null;
    await record('Attach & Host Ready', 'smoke', async () => {
      const state = await page.evaluate(
        (t) => globalThis.__CLEARROLL_TEST__.waitForHostReady(t),
        opts.timeoutMs,
      );
      return {
        exe: targetExe,
        bridgeVersion: await page.evaluate(() => globalThis.__CLEARROLL_TEST__.version),
        hostVersion: state.hello?.hostVersion ?? 'unknown',
        device: state.hello?.device ?? 'mock',
        catalogStocks: state.catalogSummary.totalStocks,
      };
    });

    await record('Open Photograph & First Render', 'smoke', async () => {
      const tOpen = Date.now();
      const beforeVer = await page.evaluate(() => globalThis.__CLEARROLL_TEST__.getState().imageVersion);
      await page.evaluate((p) => globalThis.__CLEARROLL_TEST__.openPaths([p]), photoPath);
      const state = await page.evaluate(
        ([v, t]) => globalThis.__CLEARROLL_TEST__.waitForRender(v, t),
        [beforeVer, opts.timeoutMs],
      );
      if (opts.suites.has('perf-scenes') && state.frameKind !== 'raw') {
        throw new Error(`Expected a RAW for perf-scenes; decoded ${state.frameKind}.`);
      }
      perfMetrics.open_to_live_ms = Date.now() - tOpen;
      if (state.print?.ms != null) perfMetrics.live_render_ms = state.print.ms;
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

    if (opts.suites.has('projects')) {
      await record('Project shot, virtual copy, batch export and restart', 'projects', async () => {
        await waitForIdleRender(page, opts.timeoutMs);
        await page.evaluate(() => globalThis.__CLEARROLL_TEST__.showModule('library'));
        await page.getByTestId('project-open').click();
        await page.getByTestId('project-name').fill('After class');
        await page.getByTestId('project-brief').fill('Window light');
        await page.getByTestId('project-shot').fill('Last row');
        await page.getByTestId('project-save').click();
        await page.getByTestId('project-link').waitFor();
        await page.getByTestId('project-close').click();
        await page.evaluate(async (paths) => {
          const api = globalThis.__CLEARROLL_TEST__;
          const [c] = api.getProjects();
          await api.libraryImport(paths, 'all', { projectId: c.id, shotId: c.project.shots[0].id });
          if (api.getProjects()[0].paths.length !== 2) throw new Error('Import failed to associate both sources');
        }, batchPaths.slice(0, 2));
        await page.getByTestId('project-open').click();
        await page.getByTestId('project-source').filter({ hasText: basename(photoPath) }).click();
        await page.getByTestId('project-edit').click();
        await page.waitForFunction((p) => {
          const s = globalThis.__CLEARROLL_TEST__.getState();
          return s.selection === p && s.module === 'develop';
        }, photoPath);
        await waitForIdleRender(page, opts.timeoutMs);
        const grade = await page.evaluate(() => {
          const api = globalThis.__CLEARROLL_TEST__;
          api.createPhotoVariant('Warm light');
          api.setExposure(0.6);
          api.savePhotoSnapshot('First pass');
          return api.getFullSidecar().document?.activeVariantId;
        });
        if (!grade || grade === 'original') throw new Error('No active virtual copy');
        await waitForIdleRender(page, opts.timeoutMs);
        const first = await page.evaluate((dir) => globalThis.__CLEARROLL_TEST__.exportCurrent({
          dir, format: 'jpeg', longEdge: 900,
        }), exportDir);
        if (first.kind !== 'written' || !existsSync(first.path)) throw new Error(JSON.stringify(first));
        const batch = await page.evaluate(([dir, paths]) => globalThis.__CLEARROLL_TEST__.exportBatch({
          dir, paths, format: 'jpeg', longEdge: 800, existing: 'skip',
        }), [exportDir, batchPaths.slice(0, 2)]);
        if (batch.items[0]?.outcome.kind !== 'skipped' || batch.items[1]?.outcome.kind !== 'written') {
          throw new Error(JSON.stringify(batch));
        }
        await closeDesktop();
        await launchDesktop();
        await page.evaluate(() => globalThis.__CLEARROLL_TEST__.waitForHostReady(60000));
        await page.waitForFunction(() => globalThis.__CLEARROLL_TEST__.getProjects().length === 1);
        const [project] = await page.evaluate(() => globalThis.__CLEARROLL_TEST__.getProjects());
        const outputs = project.project.outputs;
        const output = outputs.find((o) => o.path === first.path);
        if (project.project.brief !== 'Window light' || project.project.shots[0].paths.length !== 2 ||
            outputs.length !== 2 || output?.grade.id !== grade || output.source !== photoPath.toLowerCase() ||
            outputs.some((o) => !existsSync(o.path))) throw new Error('Broken links after restart');
        await page.evaluate(() => globalThis.__CLEARROLL_TEST__.showModule('library'));
        await page.getByTestId('project-open').click();
        await page.getByTestId('project-desk').getByRole('searchbox').fill(basename(first.path));
        await page.getByTestId('project-grade').filter({ hasText: 'Warm light' }).waitFor();
        await page.getByTestId('project-output').filter({ hasText: basename(first.path) }).waitFor();
        await page.screenshot({ path: join(outDir, 'project.png') });
        await page.getByTestId('post-open').click();
        await page.getByTestId('post-preview').waitFor();
        await page.getByTestId('post-add').click();
        await page.getByTestId('post-add').click();
        await page.getByTestId('post-item').nth(1).getByText('↑', { exact: true }).click();
        await page.getByTestId('post-tile').nth(1).waitFor();
        const painted = await page.getByTestId('post-tile').evaluateAll((tiles) => tiles.every((tile) => {
          const pixels = tile.getContext('2d').getImageData(0, 0, tile.width, tile.height).data;
          return pixels.some((value, i) => i % 4 !== 3 && value > 0);
        }));
        if (!painted) throw new Error('Blank export preview in the draft grid');
        await page.getByTestId('post-detail').fill('A glance over a book.');
        await page.getByTestId('post-generate').click();
        await page.getByTestId('post-channel').selectOption('douyin');
        await page.getByTestId('post-mood').selectOption('fun');
        await page.getByTestId('post-music').waitFor();
        await page.getByTestId('post-body').fill('Off script');
        await page.getByTestId('post-channel').selectOption('rednote');
        await page.getByTestId('post-save').click();
        await page.locator('[data-testid=post-desk]:enabled').waitFor();
        await page.waitForFunction(() => !!globalThis.__CLEARROLL_TEST__.getProjects()[0].project.drafts?.douyin);
        const readPosts = () => page.evaluate(() => globalThis.__CLEARROLL_TEST__.getProjects()[0].project.outputs.map((o) => o.publishedOn ?? []));
        if ((await readPosts()).flat().length) throw new Error('Draft marked an output published');
        const mark = async (testId) => {
          await page.getByTestId(testId).click();
          await page.locator('[data-testid=post-desk]:enabled').waitFor();
        };
        await mark('post-mark-all');
        await page.getByTestId('post-channel').selectOption('douyin');
        await mark('post-mark');
        const marked = await readPosts();
        if (!marked.every((channels) => channels.includes('rednote')) || marked.flat().filter((ch) => ch === 'douyin').length !== 1)
          throw new Error('Single and batch publication records incorrect');
        await mark('post-mark');
        if ((await readPosts()).flat().join() !== 'rednote,rednote') throw new Error('Undo affected the wrong channel');
        await page.getByTestId('post-channel').selectOption('rednote');
        await page.getByTestId('post-preview').waitFor();
        await page.getByTestId('post-tile').nth(1).waitFor();
        await page.screenshot({ path: join(outDir, 'post.png') });
        await page.getByTestId('post-open').click();
        await page.getByTestId('project-publication-filter').selectOption('unpublished');
        if (await page.getByTestId('project-output').count()) throw new Error('Published item appeared in unpublished list');
        await page.getByTestId('project-publication-filter').selectOption('rednote');
        await page.getByTestId('project-publication').first().waitFor();
        await page.screenshot({ path: join(outDir, 'published.png') });
        await closeDesktop();
        await launchDesktop();
        await page.waitForFunction(() => globalThis.__CLEARROLL_TEST__.getProjects().length === 1);
        if ((await readPosts()).flat().join() !== 'rednote,rednote') throw new Error('Publication flags lost after restart');
        const drafts = await page.evaluate(() => globalThis.__CLEARROLL_TEST__.getProjects()[0].project.drafts);
        if (drafts?.douyin?.body !== 'Off script' || drafts.douyin.mood !== 'fun'
          || !drafts.rednote?.body.includes('A glance over a book.')
          || drafts.rednote.media[0]?.path !== outputs[1].path || drafts.rednote.media[1]?.path !== outputs[0].path) {
          throw new Error('Drafts or cover order did not survive restart');
        }
        // Exercise a separate native process while the GUI still owns a loaded catalogue.
        await page.evaluate(() => globalThis.__CLEARROLL_TEST__.setAgentAccess(true));
        const command = (name, args) => JSON.parse(execFileSync(targetExe,
          ['--agent-native', name, '--json', '-'], {
            input: JSON.stringify(args), encoding: 'utf8', windowsHide: true, timeout: 30000,
            env: { ...process.env, CLEARROLL_TEST_BRIDGE: '1', CLEARROLL_TEST_DATA_DIR: join(profileDir, 'app'),
              APPDATA: profileDir, LOCALAPPDATA: profileDir, XDG_DATA_HOME: profileDir },
          }));
        try {
          const projectId = project.id;
          const { revision } = command('project', { projectId });
          const { items } = command('project-media', { projectId, kind: 'outputs' });
          if (items.length !== 2 || items.find((o) => o.path === first.path)?.grade.id !== grade)
            throw new Error('CLI did not read the desktop export grade');
          const music = '106 BPM · 4 beats';
          if (!items.every((o) => o.publishedOn.join() === 'rednote')) throw new Error('CLI did not read desktop publication flags');
          const result = command('post-status', { projectId, revision, channel: 'douyin', status: 'published',
            media: [{ path: items[0].path, exportedAt: items[0].exportedAt }] });
          command('post-save', { projectId, revision: result.revision, channel: 'douyin', draft: { music } });
          await page.waitForFunction(() => globalThis.__CLEARROLL_TEST__.getProjects()[0].project.outputs[0].publishedOn.includes('douyin'));
          await page.waitForFunction((value) => globalThis.__CLEARROLL_TEST__.getProjects()[0]?.project.drafts?.douyin?.music === value, music);
          const updated = await page.evaluate(() => globalThis.__CLEARROLL_TEST__.getProjects()[0].project.drafts);
          if (updated.douyin.body !== 'Off script' || updated.rednote.media[0]?.path !== outputs[1].path)
            throw new Error('Agent draft patch lost desktop copy or cover');
        } finally {
          await page.evaluate(() => globalThis.__CLEARROLL_TEST__.setAgentAccess(false));
        }
        if (pageErrors.length) throw new Error(pageErrors.join(', '));
        return { sources: project.paths.length, outputs: outputs.length, variant: output.grade.name };
      });
      writeReports();
      return;
    }

    if (opts.suites.has('smoke')) {
      await record('Switch Film Stock', 'smoke', async () => {
        await waitForIdleRender(page, opts.timeoutMs);
        const { curVer, nextFilm } = await page.evaluate(() => {
          const cur = globalThis.__CLEARROLL_TEST__.getState();
          const pick = cur.catalogSummary.filmStocks.find((id) => id !== cur.params.filmStock);
          if (!pick) throw new Error('No alternate film stock found in catalog');
          globalThis.__CLEARROLL_TEST__.selectFilmStock(pick);
          return { curVer: cur.imageVersion, nextFilm: pick };
        });
        const after = await page.evaluate(
          ([v, t]) => globalThis.__CLEARROLL_TEST__.waitForRender(v, t),
          [curVer, opts.timeoutMs],
        );
        await waitForIdleRender(page, opts.timeoutMs);
        const stats = await page.evaluate(() => globalThis.__CLEARROLL_TEST__.sampleFrameStats());
        if (!stats || stats.checksum === initialStats.checksum) {
          throw new Error(`Switching film stock (${nextFilm}) produced identical pixels.`);
        }
        await page.screenshot({ path: join(outDir, '02-film-switch.png') });
        return { filmStock: after.params.filmStock, stats };
      });

      await record('Interactive Exposure Drag & Preview Tier', 'smoke', async () => {
        await waitForIdleRender(page, opts.timeoutMs);
        const before = await page.evaluate(() => globalThis.__CLEARROLL_TEST__.sampleFrameStats());
        let lastVersion = await page.evaluate(() => globalThis.__CLEARROLL_TEST__.getState().imageVersion);
        await page.evaluate(() => globalThis.__CLEARROLL_TEST__.beginGesture());
        const tSlide0 = Date.now();
        for (const ev of [0.5, 1.0, 1.5]) {
          await page.evaluate((val) => globalThis.__CLEARROLL_TEST__.setExposure(val), ev);
          const nextState = await page.evaluate(
            ([v, t]) => globalThis.__CLEARROLL_TEST__.waitForRender(v, t),
            [lastVersion, opts.timeoutMs],
          );
          lastVersion = nextState.imageVersion;
        }
        perfMetrics.slider_fit_ms = Math.round((Date.now() - tSlide0) / 3);
        const after = await page.evaluate(() => globalThis.__CLEARROLL_TEST__.sampleFrameStats());
        if (!after || after.meanLuma <= before.meanLuma) {
          throw new Error(`Exposure +1.5 EV did not brighten image (before=${before?.meanLuma}, after=${after?.meanLuma})`);
        }
        await page.screenshot({ path: join(outDir, '03-exposure-drag.png') });
        return { beforeMeanLuma: before.meanLuma, afterMeanLuma: after.meanLuma };
      });

      await record('UI Module Switch (Library <-> Edit)', 'smoke', async () => {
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
        skipStep('Real File Export (JPEG & TIFF)', 'smoke', 'Skipped disk file verification in --mock-web mode');
      } else {
        await record('Real File Export (JPEG & TIFF)', 'smoke', async () => {
          const jpegOut = await page.evaluate(
            (dir) => globalThis.__CLEARROLL_TEST__.exportCurrent({ dir, format: 'jpeg', quality: 92 }),
            exportDir,
          );
          if (jpegOut.kind !== 'written') throw new Error(`JPEG export failed: ${JSON.stringify(jpegOut)}`);
          const jpegBytes = checkImageMagic(jpegOut.path, 'jpeg');

          const tTiff = Date.now();
          const tiffOut = await page.evaluate(
            (dir) => globalThis.__CLEARROLL_TEST__.exportCurrent({ dir, format: 'tiff' }),
            exportDir,
          );
          if (tiffOut.kind !== 'written') throw new Error(`TIFF export failed: ${JSON.stringify(tiffOut)}`);
          perfMetrics.tiff16_export_ms = Date.now() - tTiff;
          const tiffBytes = checkImageMagic(tiffOut.path, 'tiff');

          return {
            jpeg: { path: jpegOut.path, width: jpegOut.width, height: jpegOut.height, bytes: jpegBytes },
            tiff: { path: tiffOut.path, width: tiffOut.width, height: tiffOut.height, bytes: tiffBytes },
          };
        });
      }
    }

    if (opts.suites.has('film')) {
      await record('B&W, Slide & Phase 1 Physics Controls', 'film', async () => {
        await waitForIdleRender(page, opts.timeoutMs);
        const verBw = await page.evaluate(() => {
          const v = globalThis.__CLEARROLL_TEST__.getState().imageVersion;
          globalThis.__CLEARROLL_TEST__.resetAdjustments();
          globalThis.__CLEARROLL_TEST__.resetParams();
          globalThis.__CLEARROLL_TEST__.selectFilmStock('ilford_hp5_plus_400');
          globalThis.__CLEARROLL_TEST__.setParams({
            cameraFilter: 'w25',
            development: { active: true, pushStops: 1.5 },
          });
          return v;
        });
        await page.evaluate(
          ([v, t]) => globalThis.__CLEARROLL_TEST__.waitForRender(v, t),
          [verBw, opts.timeoutMs],
        );
        await waitForIdleRender(page, opts.timeoutMs);
        const bwCheck = await page.evaluate(() => ({
          state: globalThis.__CLEARROLL_TEST__.getState(),
          stats: globalThis.__CLEARROLL_TEST__.sampleFrameStats(),
        }));
        const bwStats = bwCheck.stats;
        if (bwCheck.state.params.filmStock !== 'ilford_hp5_plus_400') {
          throw new Error(`Expected ilford_hp5_plus_400, got ${bwCheck.state.params.filmStock}`);
        }
        if (!bwStats) throw new Error('Missing frame stats for B&W render');
        if (!opts.mockWeb && bwStats.maxChannelSpread > 0.05) {
          throw new Error(`B&W HP5+ render is not neutral: maxChannelSpread=${bwStats.maxChannelSpread}`);
        }

        const verPortra = await page.evaluate(() => {
          const v = globalThis.__CLEARROLL_TEST__.getState().imageVersion;
          globalThis.__CLEARROLL_TEST__.selectFilmStock('kodak_portra_400');
          globalThis.__CLEARROLL_TEST__.setParams({
            enlargerLensBlur: 2.5,
            enlargerDichroics: 'durst_digital_light',
            paperSurface: 'glossy',
            glareActive: true,
            glareModel: 'veiling_psf',
            printGrainAmount: 1.0,
            halationBaseMaterial: 'pet',
            exposureTimeS: 0,
          });
          return v;
        });
        await page.evaluate(
          ([v, t]) => globalThis.__CLEARROLL_TEST__.waitForRender(v, t),
          [verPortra, opts.timeoutMs],
        );
        await waitForIdleRender(page, opts.timeoutMs);
        const portraCheck = await page.evaluate(() => ({
          state: globalThis.__CLEARROLL_TEST__.getState(),
          stats: globalThis.__CLEARROLL_TEST__.sampleFrameStats(),
        }));
        const portraStats = portraCheck.stats;
        if (portraCheck.state.params.filmStock !== 'kodak_portra_400') {
          throw new Error(`Expected kodak_portra_400, got ${portraCheck.state.params.filmStock}`);
        }
        if (
          portraCheck.state.params.paperSurface !== 'glossy' ||
          portraCheck.state.params.glareModel !== 'veiling_psf' ||
          portraCheck.state.params.printGrainAmount !== 1.0 ||
          portraCheck.state.params.halationBaseMaterial !== 'pet'
        ) {
          throw new Error('Phase 2 parameters did not commit in live session');
        }
        if (!portraStats || portraStats.checksum === bwStats.checksum) {
          throw new Error('Portra 400 + Phase 2 optics did not change frame output');
        }

        // Phase 2 Saunderson matte surface + 30s long-exposure reciprocity failure
        const verPhase2Matte = await page.evaluate(() => {
          const v = globalThis.__CLEARROLL_TEST__.getState().imageVersion;
          globalThis.__CLEARROLL_TEST__.setParams({
            paperSurface: 'matte',
            exposureTimeS: 30,
          });
          return v;
        });
        await page.evaluate(
          ([v, t]) => globalThis.__CLEARROLL_TEST__.waitForRender(v, t),
          [verPhase2Matte, opts.timeoutMs],
        );
        await waitForIdleRender(page, opts.timeoutMs);
        const matteStats = await page.evaluate(() => globalThis.__CLEARROLL_TEST__.sampleFrameStats());
        if (!matteStats || (!opts.mockWeb && matteStats.checksum === portraStats.checksum)) {
          throw new Error('Phase 2 matte surface + 30s reciprocity did not move rendered pixels');
        }

        // Phase 3: Camera SSF calibration + Fujifilm 4th cyan layer + Boolean random-disc grain
        const verPhase3Film = await page.evaluate(() => {
          const v = globalThis.__CLEARROLL_TEST__.getState().imageVersion;
          globalThis.__CLEARROLL_TEST__.setParams({
            exposureTimeS: 0,
            paperSurface: 'off',
            cameraSsfProfile: 'sony_a7m4',
            fujiFourthLayer: 'on',
            grainModel: 'boolean_disc',
          });
          return v;
        });
        const phase3FilmState = await page.evaluate(
          ([v, t]) => globalThis.__CLEARROLL_TEST__.waitForRender(v, t),
          [verPhase3Film, opts.timeoutMs],
        );
        await waitForIdleRender(page, opts.timeoutMs);
        if (
          phase3FilmState.params.cameraSsfProfile !== 'sony_a7m4' ||
          phase3FilmState.params.fujiFourthLayer !== 'on' ||
          phase3FilmState.params.grainModel !== 'boolean_disc'
        ) {
          throw new Error('Phase 3 film parameters did not commit in live session');
        }

        // Phase 3: B&W Callier Q-factor + warm chlorobromide silver absorption spectra
        const verPhase3Bw = await page.evaluate(() => {
          const v = globalThis.__CLEARROLL_TEST__.getState().imageVersion;
          globalThis.__CLEARROLL_TEST__.selectFilmStock('kodak_tri_x_400');
          globalThis.__CLEARROLL_TEST__.setParams({
            grainModel: 'physical_layers',
            cameraSsfProfile: 'off',
            fujiFourthLayer: 'auto',
            enlargerCallierQ: 1.35,
            bwSilverTone: 'warm_chlorobromide',
          });
          return v;
        });
        const phase3BwState = await page.evaluate(
          ([v, t]) => globalThis.__CLEARROLL_TEST__.waitForRender(v, t),
          [verPhase3Bw, opts.timeoutMs],
        );
        await waitForIdleRender(page, opts.timeoutMs);
        if (
          phase3BwState.params.enlargerCallierQ !== 1.35 ||
          phase3BwState.params.bwSilverTone !== 'warm_chlorobromide'
        ) {
          throw new Error('Phase 3 B&W Callier Q / silver tone did not commit in live session');
        }

        const verSlide = await page.evaluate(() => {
          const v = globalThis.__CLEARROLL_TEST__.getState().imageVersion;
          globalThis.__CLEARROLL_TEST__.selectFilmStock('kodak_ektachrome_100');
          return v;
        });
        const slideState = await page.evaluate(
          ([v, t]) => globalThis.__CLEARROLL_TEST__.waitForRender(v, t),
          [verSlide, opts.timeoutMs],
        );
        await waitForIdleRender(page, opts.timeoutMs);
        if (!slideState.params.scanFilm) {
          throw new Error('kodak_ektachrome_100 did not set scanFilm=true');
        }
        const verReset = await page.evaluate(() => {
          const v = globalThis.__CLEARROLL_TEST__.getState().imageVersion;
          globalThis.__CLEARROLL_TEST__.resetParams();
          globalThis.__CLEARROLL_TEST__.resetAdjustments();
          return v;
        });
        await page.evaluate(
          ([v, t]) => globalThis.__CLEARROLL_TEST__.waitForRender(v, t),
          [verReset, opts.timeoutMs],
        );
        await waitForIdleRender(page, opts.timeoutMs);
        return {
          bwMaxSpread: bwStats.maxChannelSpread,
          portraChecksum: portraStats.checksum,
          slideScanFilm: slideState.params.scanFilm,
        };
      });
    }

    if (opts.suites.has('geometry')) {
      await record('Crop, 90deg Rotation & Surface Output Check', 'geometry', async () => {
        await waitForIdleRender(page, opts.timeoutMs);
        const before = await page.evaluate(() => {
          const ver = globalThis.__CLEARROLL_TEST__.getState().imageVersion;
          const frame = globalThis.__CLEARROLL_TEST__.sampleFrameStats();
          globalThis.__CLEARROLL_TEST__.setGeometry({
            crop: { x: 0.1, y: 0.1, width: 0.7, height: 0.6 },
            quarterTurns: 1,
          });
          globalThis.__CLEARROLL_TEST__.applyCrop();
          return { ver, frame };
        });
        const afterState = await page.evaluate(
          ([v, t]) => globalThis.__CLEARROLL_TEST__.waitForRender(v, t),
          [before.ver, opts.timeoutMs],
        );
        await waitForIdleRender(page, opts.timeoutMs);
        const afterData = await page.evaluate(() => ({
          frame: globalThis.__CLEARROLL_TEST__.sampleFrameStats(),
          output: globalThis.__CLEARROLL_TEST__.sampleOutputStats(),
          hist: globalThis.__CLEARROLL_TEST__.getHistogramStats(),
        }));
        if (!afterData.frame || afterData.frame.checksum === before.frame.checksum) {
          throw new Error('Crop + quarterTurns=1 did not change rendered frame');
        }
        if (!afterData.hist || afterData.hist.total === 0) {
          throw new Error('Histogram stats empty after geometry change');
        }
        const verReset = await page.evaluate(() => {
          const v = globalThis.__CLEARROLL_TEST__.getState().imageVersion;
          globalThis.__CLEARROLL_TEST__.resetCrop();
          return v;
        });
        await page.evaluate(
          ([v, t]) => globalThis.__CLEARROLL_TEST__.waitForRender(v, t),
          [verReset, opts.timeoutMs],
        );
        await waitForIdleRender(page, opts.timeoutMs);
        return {
          quarterTurns: afterState.geometry.quarterTurns,
          croppedChecksum: afterData.frame.checksum,
          outputPresent: Boolean(afterData.output),
          histogramSource: afterData.hist.source,
        };
      });
    }

    // WP-3I §6: the manual lens pick, the three independent Lensfun switches
    // and the DNG opcode switch, through the real host. The mock transport has
    // no Lensfun database, so this suite refuses `--mock-web` instead of
    // pretending a synthetic reply is pixel evidence (AGENTS.md §3.5).
    if (opts.suites.has('lens')) {
      await record('Manual Lens Pick, Independent Lens Switches & DNG Opcodes', 'lens', async () => {
        await waitForIdleRender(page, opts.timeoutMs);
        const initial = await page.evaluate(() => {
          const s = globalThis.__CLEARROLL_TEST__.getState();
          const sidecar = globalThis.__CLEARROLL_TEST__.getFullSidecar();
          const metadata = globalThis.__spk?.sessionStore?.getState?.().metadata ?? null;
          return { selection: s.selection, hello: s.hello, decode: s.decode, sidecar, metadata };
        });
        if (!initial.selection) {
          throw new Error('lens suite needs an open photograph; pass --photo <RAW or DNG>');
        }
        if (initial.hello?.device === 'Mock GPU' || initial.hello?.api === 'mock' ||
            !initial.metadata?.lens_correction) {
          throw new Error('lens suite needs the native clearroll-host with its Lensfun database '
            + '(no --mock-web; rebuild/point CLEARROLL_HOST_DIR at the host build)');
        }
        if (initial.sidecar.decode.lensEffects !== undefined ||
            initial.sidecar.decode.lensSelection !== undefined ||
            initial.sidecar.decode.lensOpcodes !== undefined) {
          throw new Error('default sidecar already carries a WP-3I lens key');
        }

        const beforeVersion = await page.evaluate(
          () => globalThis.__CLEARROLL_TEST__.getState().imageVersion);
        await page.evaluate(() => {
          globalThis.__CLEARROLL_TEST__.setLensCorrection(true);
          globalThis.__CLEARROLL_TEST__.setLensEffects({ tca: false });
        });
        await page.evaluate(
          ([v, t]) => globalThis.__CLEARROLL_TEST__.waitForRender(v, t),
          [beforeVersion, opts.timeoutMs],
        );
        await waitForIdleRender(page, opts.timeoutMs);
        const on = await page.evaluate(() => {
          const sidecar = globalThis.__CLEARROLL_TEST__.getFullSidecar();
          const metadata = globalThis.__spk?.sessionStore?.getState?.().metadata ?? null;
          return { sidecar, lens: metadata?.lens_correction ?? null,
            opcodes: metadata?.lens_opcodes ?? null, state: globalThis.__CLEARROLL_TEST__.getState() };
        });
        if (on.sidecar.decode.lensCorrection !== true ||
            on.sidecar.decode.lensEffects?.tca !== false) {
          throw new Error('the sidecar did not persist lensCorrection/lensEffects.tca');
        }
        if (!on.lens || !('available' in on.lens) || !('applied' in on.lens) ||
            on.lens.tca !== false) {
          throw new Error('metadata.lens_correction did not echo the request');
        }
        if (on.lens.available !== true && !on.lens.reason) {
          throw new Error('an unavailable lens profile must report a reason');
        }

        // A manual name the database does not contain is a refusal, not a
        // silent fall-through to automatic matching (§6.2-3).
        const refusalVersion = await page.evaluate(() => {
          const v = globalThis.__CLEARROLL_TEST__.getState().imageVersion;
          globalThis.__CLEARROLL_TEST__.setLensSelection({ lens: '__t5_manual_probe__' });
          return v;
        });
        await page.evaluate(
          ([v, t]) => globalThis.__CLEARROLL_TEST__.waitForRender(v, t),
          [refusalVersion, opts.timeoutMs],
        );
        await waitForIdleRender(page, opts.timeoutMs);
        const refused = await page.evaluate(() => {
          const metadata = globalThis.__spk?.sessionStore?.getState?.().metadata ?? null;
          return { lens: metadata?.lens_correction ?? null,
            sidecar: globalThis.__CLEARROLL_TEST__.getFullSidecar() };
        });
        if (refused.sidecar.decode.lensSelection?.lens !== '__t5_manual_probe__') {
          throw new Error('the manual selection was not persisted');
        }
        if (refused.lens?.available !== false ||
            !String(refused.lens.reason ?? '').includes('not in the lens database')) {
          throw new Error('a manual lens outside the database must be explicitly unavailable: '
            + JSON.stringify(refused.lens));
        }

        // DNG opcodes: on a non-DNG the host must say present:false; on a DNG
        // it must list what it applied or why it applied nothing.
        const opcodeVersion = await page.evaluate(() => {
          const v = globalThis.__CLEARROLL_TEST__.getState().imageVersion;
          globalThis.__CLEARROLL_TEST__.setLensSelection(null);
          globalThis.__CLEARROLL_TEST__.setLensCorrection(false);
          globalThis.__CLEARROLL_TEST__.setLensOpcodes('apply');
          return v;
        });
        await page.evaluate(
          ([v, t]) => globalThis.__CLEARROLL_TEST__.waitForRender(v, t),
          [opcodeVersion, opts.timeoutMs],
        );
        await waitForIdleRender(page, opts.timeoutMs);
        const opcodes = await page.evaluate(() => {
          const metadata = globalThis.__spk?.sessionStore?.getState?.().metadata ?? null;
          return { opcodes: metadata?.lens_opcodes ?? null,
            sidecar: globalThis.__CLEARROLL_TEST__.getFullSidecar() };
        });
        if (opcodes.sidecar.decode.lensOpcodes !== 'apply' || !opcodes.opcodes ||
            opcodes.opcodes.requested !== 'apply' || typeof opcodes.opcodes.present !== 'boolean') {
          throw new Error('metadata.lens_opcodes did not echo requested=apply');
        }
        if (!opcodes.opcodes.present && !opcodes.opcodes.reason) {
          throw new Error('a file without opcode lists must report a reason');
        }
        if (opcodes.opcodes.present && opcodes.opcodes.applied &&
            !(opcodes.opcodes.applied_ids ?? []).length) {
          throw new Error('applied opcodes must list their ids');
        }

        // Restore the pre-suite decode so the next suite sees the same pixels.
        await page.evaluate(() => {
          globalThis.__CLEARROLL_TEST__.setLensOpcodes('ignore');
          globalThis.__CLEARROLL_TEST__.setLensEffects({ distortion: true, tca: true, vignetting: true });
        });
        await waitForIdleRender(page, opts.timeoutMs);
        const restored = await page.evaluate(
          () => globalThis.__CLEARROLL_TEST__.getFullSidecar());
        if (restored.decode.lensEffects !== undefined ||
            restored.decode.lensSelection !== undefined ||
            restored.decode.lensOpcodes !== undefined) {
          throw new Error('the WP-3I lens keys were not removed again');
        }
        return {
          profile: on.lens.profile ?? '',
          available: on.lens.available,
          selection: on.lens.selection,
          opcode_present: opcodes.opcodes.present,
          applied_ids: opcodes.opcodes.applied_ids ?? [],
          manual_refusal: refused.lens.reason,
          checksum_changed: beforeVersion !== opcodeVersion,
        };
      });
    }

    if (opts.suites.has('masks')) {
      await record('Local Masks (Radial / Linear / Brush) & Subject Check', 'masks', async () => {
        await waitForIdleRender(page, opts.timeoutMs);
        const { ver: verMasks, center: beforeCenter, r, l } = await page.evaluate(() => {
          const ver = globalThis.__CLEARROLL_TEST__.getState().imageVersion;
          const center = globalThis.__CLEARROLL_TEST__.sampleFrameStats({ x: 0.4, y: 0.4, width: 0.2, height: 0.2 });
          const r = globalThis.__CLEARROLL_TEST__.addLocalMask('radial', {
            cx: 0.5, cy: 0.5, radius: 0.25, radiusY: 0.25, exposure: 1.5,
          });
          const l = globalThis.__CLEARROLL_TEST__.addLocalMask('linear', {
            x0: 0, y0: 0, x1: 0, y1: 1, contrast: 15,
          });
          return { ver, center, r, l };
        });
        const maskIds = { r, l };
        const maskedState = await page.evaluate(
          ([v, t]) => globalThis.__CLEARROLL_TEST__.waitForRender(v, t),
          [verMasks, opts.timeoutMs],
        );
        await waitForIdleRender(page, opts.timeoutMs);
        const afterCenter = await page.evaluate(() =>
          globalThis.__CLEARROLL_TEST__.sampleFrameStats({ x: 0.4, y: 0.4, width: 0.2, height: 0.2 }),
        );
        if (!afterCenter || !beforeCenter || afterCenter.checksum === beforeCenter.checksum) {
          if (!opts.mockWeb) {
            throw new Error('Local radial/linear masks did not change center ROI pixels on native host');
          }
        }
        const verResetBrush = await page.evaluate(() => {
          const v = globalThis.__CLEARROLL_TEST__.getState().imageVersion;
          globalThis.__CLEARROLL_TEST__.clearLocalMasks();
          return v;
        });
        await page.evaluate(
          ([v, t]) => globalThis.__CLEARROLL_TEST__.waitForRender(v, t),
          [verResetBrush, opts.timeoutMs],
        );
        await waitForIdleRender(page, opts.timeoutMs);
        const { ver: verBrush, beforeBrush, brushId } = await page.evaluate(() => {
          const ver = globalThis.__CLEARROLL_TEST__.getState().imageVersion;
          const beforeBrush = globalThis.__CLEARROLL_TEST__.sampleFrameStats({ x: 0.4, y: 0.4, width: 0.2, height: 0.2 });
          const brushId = globalThis.__CLEARROLL_TEST__.addLocalMask('brush', {
            strokes: [{ points: [[0.42, 0.45], [0.58, 0.55]], radius: 0.14, feather: 0.35 }],
            exposure: 1.5,
          });
          return { ver, beforeBrush, brushId };
        });
        const brushState = await page.evaluate(
          ([v, t]) => globalThis.__CLEARROLL_TEST__.waitForRender(v, t),
          [verBrush, opts.timeoutMs],
        );
        await waitForIdleRender(page, opts.timeoutMs);
        const afterBrush = await page.evaluate(() =>
          globalThis.__CLEARROLL_TEST__.sampleFrameStats({ x: 0.4, y: 0.4, width: 0.2, height: 0.2 }),
        );
        if (!afterBrush || !beforeBrush || afterBrush.checksum === beforeBrush.checksum) {
          if (!opts.mockWeb) {
            throw new Error('Local brush mask did not change center ROI pixels on native host');
          }
        }
        if (brushState.localMaskCount !== 1) {
          throw new Error(`Expected localMaskCount === 1 for brush mask, got ${brushState.localMaskCount}`);
        }
        let subjectLogFound = false;
        let subjectProvider = opts.mockWeb ? 'mock_web_skipped' : 'model_pack_not_installed';
        if (!opts.mockWeb) {
          const verS = await page.evaluate(() => {
            const v = globalThis.__CLEARROLL_TEST__.getState().imageVersion;
            globalThis.__CLEARROLL_TEST__.addLocalMask('subject', { exposure: 0.5 });
            return v;
          });
          await page.evaluate(
            ([v, t]) => globalThis.__CLEARROLL_TEST__.waitForRender(v, t),
            [verS, opts.timeoutMs],
          );
          await waitForIdleRender(page, opts.timeoutMs);
          const logs = await page.evaluate(() => globalThis.__CLEARROLL_TEST__.readLogs(250));
          const segLine = logs.lines.find((line) => line.includes('subject segmenter:'));
          if (segLine) {
            subjectLogFound = true;
            subjectProvider = segLine;
          }
        }
        const verClear = await page.evaluate(() => {
          const v = globalThis.__CLEARROLL_TEST__.getState().imageVersion;
          globalThis.__CLEARROLL_TEST__.clearLocalMasks();
          return v;
        });
        await page.evaluate(
          ([v, t]) => globalThis.__CLEARROLL_TEST__.waitForRender(v, t),
          [verClear, opts.timeoutMs],
        );
        await waitForIdleRender(page, opts.timeoutMs);
        return {
          maskIds: { ...maskIds, brushId },
          localMaskCountAfterAdd: maskedState.localMaskCount,
          brushChangedCenterRoi: afterBrush.checksum !== beforeBrush.checksum,
          subjectLogFound,
          subjectProvider,
        };
      });
    }

    if (opts.suites.has('library')) {
      await record('Library Import, Curation, Filters, Collections & Sync', 'library', async () => {
        await page.evaluate((paths) => globalThis.__CLEARROLL_TEST__.libraryImport(paths), batchPaths);
        const imported = await page.evaluate(() => globalThis.__CLEARROLL_TEST__.libraryGetEntries());
        if (imported.total < batchPaths.length) {
          throw new Error(`Expected >= ${batchPaths.length} catalog entries, got ${imported.total}`);
        }
        const p0 = batchPaths[0];
        const p1 = batchPaths[1];
        const p2 = batchPaths[2];
        const shooting = imported.visible.find((entry) => entry.path === p0)?.shooting;
        if (!shooting?.fileFormat || shooting.fileFormat !== extname(p0).slice(1).toUpperCase()) {
          throw new Error(`Library indexed source format mismatch: ${JSON.stringify(shooting)}`);
        }
        if (shooting.lens && shooting.iso) {
          await page.evaluate(({ lens, iso }) => globalThis.__CLEARROLL_TEST__.librarySetFilters({ lens, iso }), shooting);
          const lensAndIso = await page.evaluate(() => globalThis.__CLEARROLL_TEST__.libraryGetEntries().visible);
          if (!lensAndIso.some((entry) => entry.path === p0) || !lensAndIso.every((entry) =>
            entry.shooting?.lens === shooting.lens && entry.shooting?.iso === shooting.iso)) {
            throw new Error(`Library lens and ISO filter mismatch: ${JSON.stringify(lensAndIso)}`);
          }
          await page.evaluate(() => globalThis.__CLEARROLL_TEST__.librarySetFilters({ lens: undefined, iso: undefined }));
        }
        const previousModule = await page.evaluate((path) => {
          const api = globalThis.__CLEARROLL_TEST__;
          const previous = api.getState().module;
          api.showModule('library');
          api.librarySelect([path]);
          return previous;
        }, p0);
        const libraryPhoto = page.getByTestId('library-cell').filter({ hasText: basename(p0) }).first();
        await libraryPhoto.hover();
        const thumbnail = libraryPhoto.locator('img');
        await thumbnail.waitFor({ timeout: opts.timeoutMs });
        const complete = await thumbnail.evaluate(async (img) => {
          await img.decode();
          const style = globalThis.getComputedStyle(img);
          return style.objectFit === 'contain' && style.transform === 'none';
        });
        if (!complete) throw new Error('Library thumbnail crops the photograph');
        const size = page.getByTestId('library-thumb-size');
        const initialWidth = (await libraryPhoto.boundingBox()).width;
        const initialSize = Number(await size.inputValue());
        await page.keyboard.down('Control');
        try {
          await page.mouse.wheel(0, -100);
          await page.waitForFunction((s) => Number(globalThis.document.querySelector('[data-testid=library-thumb-size]').value) > s, initialSize);
          if ((await libraryPhoto.boundingBox()).width <= initialWidth) throw new Error('Wheel did not enlarge the card');
          await page.screenshot({ path: join(outDir, 'library-zoom.png') });
          await libraryPhoto.hover();
          const enlargedSize = Number(await size.inputValue());
          await page.mouse.wheel(0, 100);
          await page.waitForFunction((s) => Number(globalThis.document.querySelector('[data-testid=library-thumb-size]').value) < s, enlargedSize);
          const restoredWidth = (await libraryPhoto.boundingBox()).width;
          if (Math.abs(restoredWidth - initialWidth) > 0.01) {
            throw new Error(`Ctrl+wheel failed to restore the original card width: ${initialWidth} -> ${restoredWidth}`);
          }
        } finally { await page.keyboard.up('Control'); }
        const previewStarted = performance.now();
        await page.getByTestId('library-open-loupe').click();
        const loupe = page.getByTestId('library-loupe');
        const loupePixels = loupe.locator('[data-testid="library-review-preview"][data-quality="preview"] canvas');
        await loupePixels.waitFor({ state: 'visible', timeout: opts.timeoutMs });
        const loupePreview = await loupePixels.evaluate((canvas) => ({
          width: canvas.width, height: canvas.height,
          alpha: canvas.getContext('2d').getImageData(canvas.width >> 1, canvas.height >> 1, 1, 1).data[3],
        }));
        loupePreview.ms = Math.round(performance.now() - previewStarted);
        if (loupePreview.width <= 0 || loupePreview.height <= 0 || loupePreview.alpha !== 255) {
          throw new Error(`Library Loupe has no visible preview: ${JSON.stringify(loupePreview)}`);
        }
        await page.keyboard.press('Escape');
        await loupe.waitFor({ state: 'hidden', timeout: opts.timeoutMs });
        const afterLoupe = await page.evaluate(() => globalThis.__CLEARROLL_TEST__.libraryGetEntries());
        if (afterLoupe.selection[0] !== p0) throw new Error('Leaving the Loupe changed the library selection');
        await page.evaluate((paths) => {
          const api = globalThis.__CLEARROLL_TEST__;
          api.librarySetFilters({ folder: null });
          api.librarySelect(paths);
        }, [p0, p1]);
        await page.keyboard.press('c');
        const compare = page.getByTestId('library-compare');
        const comparePanels = compare.locator('[data-testid="library-review-preview"][data-quality="preview"] canvas');
        await comparePanels.nth(1).waitFor({ state: 'visible', timeout: opts.timeoutMs });
        const comparison = await comparePanels.evaluateAll((canvases) => canvases.map((canvas) => ({
          width: canvas.width, height: canvas.height,
          rgba: Array.from(canvas.getContext('2d').getImageData(canvas.width >> 1, Math.floor(canvas.height / 10), 1, 1).data),
        })));
        if (comparison.length !== 2 || comparison.some((image) => image.rgba[3] !== 255)
            || JSON.stringify(comparison[0]) === JSON.stringify(comparison[1])) {
          throw new Error(`Library Compare did not show two distinct photographs: ${JSON.stringify(comparison)}`);
        }
        await page.keyboard.press('Escape');
        await compare.waitFor({ state: 'hidden', timeout: opts.timeoutMs });
        await page.evaluate((paths) => globalThis.__CLEARROLL_TEST__.librarySelect(paths), batchPaths);
        await page.keyboard.press('n');
        const survey = page.getByTestId('library-survey');
        await survey.waitFor({ state: 'visible', timeout: opts.timeoutMs });
        const count = await survey.getByTestId('library-review-caption').count();
        if (count !== batchPaths.length) throw new Error(`Library Survey expected ${batchPaths.length} previews, got ${count}`);
        await page.keyboard.press('Escape');
        await survey.waitFor({ state: 'hidden', timeout: opts.timeoutMs });
        await page.evaluate((path) => globalThis.__CLEARROLL_TEST__.librarySelect([path]), p0);
        await page.getByTestId('library-review-menu').click();
        await page.getByTestId('library-review-pin').click();
        const candidates = (await page.evaluate(() => globalThis.__CLEARROLL_TEST__.libraryGetEntries())).visible
          .filter((entry) => entry.path === p1 || entry.path === p2);
        await page.evaluate((path) => globalThis.__CLEARROLL_TEST__.librarySelect([path]), candidates[0].path);
        await page.getByTestId('library-review-menu').click();
        await page.getByTestId('library-reference-open').click();
        const reference = page.getByTestId('library-reference');
        const captions = reference.getByTestId('library-review-caption');
        const namesBefore = await captions.allTextContents();
        await page.keyboard.press('ArrowRight');
        const namesAfter = await captions.allTextContents();
        if (namesBefore[0] !== basename(p0) || namesAfter[0] !== basename(p0)
            || namesBefore[1] !== candidates[0].name || namesAfter[1] !== candidates[1].name) {
          throw new Error(`Library reference moved with the candidate: ${JSON.stringify({namesBefore, namesAfter})}`);
        }
        await page.keyboard.press('Escape');
        await reference.waitFor({ state: 'hidden', timeout: opts.timeoutMs });
        await page.evaluate((module) => globalThis.__CLEARROLL_TEST__.showModule(module), previousModule);
        await page.evaluate(async (target) => {
          const api = globalThis.__CLEARROLL_TEST__;
          await api.librarySetRating(5, [target]);
          await api.librarySetFlag('pick', [target]);
          await api.librarySetColorLabel('red', [target]);
          await api.libraryToggleKeyword('agent-tag', [target]);
        }, p0);

        await page.evaluate(() => {
          globalThis.__CLEARROLL_TEST__.librarySetFilters({ ratingMin: 5, flag: 'pick' });
        });
        const filtered = await page.evaluate(() => globalThis.__CLEARROLL_TEST__.libraryGetEntries());
        if (filtered.visible.length !== 1 || filtered.visible[0].path !== p0) {
          throw new Error(`Library filter mismatch: ${JSON.stringify(filtered.visible)}`);
        }

        const smartId = await page.evaluate(() =>
          globalThis.__CLEARROLL_TEST__.libraryCreateSmartCollection('Agent Smart'),
        );
        if (!smartId) throw new Error('Failed to create smart collection');

        await page.evaluate(() => {
          globalThis.__CLEARROLL_TEST__.librarySetFilters({
            ratingMin: 0,
            flag: 'all',
            label: 'all',
            keyword: null,
            search: '',
            collectionId: null,
            smartId: null,
          });
        });
        const colId = await page.evaluate(
          ([name, paths]) => globalThis.__CLEARROLL_TEST__.libraryCreateCollection(name, paths),
          ['Agent Col', [p0, p1]],
        );
        if (!colId) throw new Error('Failed to create user collection');

        await page.evaluate((paths) => globalThis.__CLEARROLL_TEST__.librarySyncDevelop(paths), [p0, p1]);
        await page.evaluate((target) => globalThis.__CLEARROLL_TEST__.libraryRemove([target]), p2);
        const afterOps = await page.evaluate(() => globalThis.__CLEARROLL_TEST__.libraryGetEntries());
        if (afterOps.total !== imported.total - 1) {
          throw new Error(`Expected total=${imported.total - 1} after remove, got ${afterOps.total}`);
        }
        if (!opts.mockWeb && !existsSync(p2)) {
          throw new Error(`libraryRemove touched original file on disk: ${p2}`);
        }
        await page.evaluate(async ([cid, sid]) => {
          await globalThis.__CLEARROLL_TEST__.libraryDeleteCollection(cid);
          await globalThis.__CLEARROLL_TEST__.libraryDeleteSmartCollection(sid);
        }, [colId, smartId]);

        return {
          importedTotal: imported.total,
          indexedSource: shooting,
          loupePreview,
          review: { comparison, surveyCount: count, reference: namesBefore[0] },
          filteredCount: filtered.visible.length,
          collectionCreated: colId,
          smartCollectionCreated: smartId,
          afterRemoveTotal: afterOps.total,
        };
      });
      if (!opts.mockWeb) await record('Library Folder Tree', 'library', async () => {
        const root = join(profileDir, 'folders-fixture');
        const island = 'Folder tree island';
        const paths = [
          join(root, island, 'Day 1', 'one.tif'),
          join(root, island, 'Day 2', 'two.tif'),
          join(root, island + ' Annex', 'three.tif'),
        ];
        for (const [i, path] of paths.entries()) {
          mkdirSync(dirname(path), { recursive: true });
          writeSyntheticTiff(path, i);
        }
        const previousModule = await page.evaluate(async (photos) => {
          const api = globalThis.__CLEARROLL_TEST__;
          const previous = api.getState().module;
          api.showModule('library');
          await api.libraryImport(photos);
          return previous;
        }, paths);
        const tree = page.getByTestId('library-folder-tree');
        const parent = tree.getByTestId('library-folder').filter({ hasText: /^Folder tree island\s+2$/ });
        await parent.click();
        const subtree = (await page.evaluate(() => globalThis.__CLEARROLL_TEST__.libraryGetEntries())).visible.map((entry) => entry.path);
        if (subtree.length !== 2 || !paths.slice(0, 2).every((path) => subtree.includes(path))) {
          throw new Error(`Library folder tree leaked an adjacent directory: ${JSON.stringify(subtree)}`);
        }
        const child = tree.getByTestId('library-folder').filter({ hasText: /^Day 2/ });
        await child.click();
        const leaf = (await page.evaluate(() => globalThis.__CLEARROLL_TEST__.libraryGetEntries())).visible.map((entry) => entry.path);
        if (leaf.length !== 1 || leaf[0] !== paths[1]) throw new Error(`Wrong Library folder leaf: ${JSON.stringify(leaf)}`);
        await page.evaluate(async ({ photos, module }) => {
          const api = globalThis.__CLEARROLL_TEST__;
          await api.libraryRemove(photos);
          api.librarySetFilters({ folder: null });
          api.showModule(module);
        }, { photos: paths, module: previousModule });
        if (!paths.every((path) => existsSync(path))) throw new Error('Removing test catalogue entries altered source files');
        return { parentCount: subtree.length, leafCount: leaf.length, sourcesKept: true };
      });
      if (!opts.mockWeb) await record('Library film stock from saved recipe', 'library', async () => {
        const expected = 'kodak_gold_200';
        const beforeRender = await page.evaluate(async ({ path, film }) => {
          const api = globalThis.__CLEARROLL_TEST__;
          await api.openPaths([path]);
          const version = api.getState().imageVersion;
          api.selectFilmStock(film);
          return version;
        }, { path: batchPaths[0], film: expected });
        await page.evaluate(([v, t]) => globalThis.__CLEARROLL_TEST__.waitForRender(v, t), [beforeRender, opts.timeoutMs]);
        await page.waitForFunction(({ path, film }) => globalThis.__CLEARROLL_TEST__.libraryGetEntries().visible
          .some((entry) => entry.path === path && entry.filmStock === film), { path: batchPaths[0], film: expected }, { timeout: opts.timeoutMs });
        await page.evaluate(() => globalThis.__CLEARROLL_TEST__.showModule('library'));
        const filter = page.getByTestId('library-film-stock-filter');
        await filter.selectOption(expected);
        const matched = await page.evaluate(() => globalThis.__CLEARROLL_TEST__.libraryGetEntries().visible);
        if (matched.length !== 1 || matched[0].path !== batchPaths[0]) {
          throw new Error(`Saved film stock filter returned ${JSON.stringify(matched)}`);
        }
        await filter.selectOption('');
        await page.evaluate(() => globalThis.__CLEARROLL_TEST__.showModule('develop'));
        return { indexedFilm: expected, matched: matched.length };
      });
      if (!opts.mockWeb) await record('Library XMP interchange', 'library', async () => {
        const source = join(profileDir, 'import.xmp');
        const target = join(profileDir, 'export.xmp');
        writeFileSync(source, '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" ' +
          'xmlns:xmp="http://ns.adobe.com/xap/1.0/" xmlns:dc="http://purl.org/dc/elements/1.1/">' +
          '<rdf:Description xmp:Rating="4"><dc:title><rdf:Alt><rdf:li xml:lang="x-default">人像 &amp; 光</rdf:li></rdf:Alt></dc:title>' +
          '<dc:description><rdf:Alt><rdf:li xml:lang="x-default">Caption from XMP</rdf:li></rdf:Alt></dc:description>' +
          '<dc:subject><rdf:Bag><rdf:li>portrait</rdf:li></rdf:Bag></dc:subject></rdf:Description></rdf:RDF>', 'utf8');
        const result = await page.evaluate(async ({ photo, from, to }) => {
          const api = globalThis.__CLEARROLL_TEST__;
          const imported = await api.libraryImportXmp(photo, from);
          const entry = api.libraryGetEntries().visible.find((item) => item.path === photo);
          const exported = await api.libraryExportXmp(photo, to);
          const overwrite = await api.libraryExportXmp(photo, to);
          return { imported, exported, overwrite, rating: entry?.rating, hasKeyword: entry?.keywords.includes('portrait') };
        }, { photo: batchPaths[0], from: source, to: target });
        const output = readFileSync(target, 'utf8');
        if (!result.imported || !result.exported || result.overwrite || result.rating !== 4 || !result.hasKeyword
            || !output.includes('人像 &amp; 光') || !output.includes('Caption from XMP')) {
          throw new Error(`Library XMP round trip failed: ${JSON.stringify(result)}`);
        }
        return result;
      });
    }

    if (opts.suites.has('presets')) {
      await record('Presets Save/Apply/Builtin/Delete & Clipboard Copy/Paste', 'presets', async () => {
        await waitForIdleRender(page, opts.timeoutMs);
        const verSave = await page.evaluate(() => {
          const v = globalThis.__CLEARROLL_TEST__.getState().imageVersion;
          globalThis.__CLEARROLL_TEST__.selectFilmStock('kodak_gold_200');
          globalThis.__CLEARROLL_TEST__.setExposure(0.8);
          return v;
        });
        await page.evaluate(([v, t]) => globalThis.__CLEARROLL_TEST__.waitForRender(v, t), [verSave, opts.timeoutMs]);
        await waitForIdleRender(page, opts.timeoutMs);
        const presetId = await page.evaluate(() => globalThis.__CLEARROLL_TEST__.savePreset('Agent Verify Look'));
        if (!presetId) throw new Error('savePreset returned null');

        const verReset = await page.evaluate(() => {
          const v = globalThis.__CLEARROLL_TEST__.getState().imageVersion;
          globalThis.__CLEARROLL_TEST__.resetParams();
          globalThis.__CLEARROLL_TEST__.resetAdjustments();
          return v;
        });
        await page.evaluate(([v, t]) => globalThis.__CLEARROLL_TEST__.waitForRender(v, t), [verReset, opts.timeoutMs]);
        await waitForIdleRender(page, opts.timeoutMs);

        const verApply = await page.evaluate((id) => {
          const v = globalThis.__CLEARROLL_TEST__.getState().imageVersion;
          const applied = globalThis.__CLEARROLL_TEST__.applyPreset(id);
          if (!applied) throw new Error(`applyPreset(${id}) returned false`);
          return v;
        }, presetId);
        const appliedState = await page.evaluate(
          ([v, t]) => globalThis.__CLEARROLL_TEST__.waitForRender(v, t),
          [verApply, opts.timeoutMs],
        );
        await waitForIdleRender(page, opts.timeoutMs);
        if (appliedState.params.filmStock !== 'kodak_gold_200' || Math.abs(appliedState.adjustments.exposure - 0.8) > 1e-4) {
          throw new Error(`Preset did not restore expected edit: ${JSON.stringify(appliedState.params)}`);
        }

        const builtinId = await page.evaluate(() => {
          const list = globalThis.__CLEARROLL_TEST__.listPresets();
          if (!list.builtin.length) throw new Error('No built-in presets available');
          const id = 'builtin:fuji-sp3000-airy';
          if (!globalThis.__CLEARROLL_TEST__.applyBuiltinPreset(id)) {
            throw new Error(`applyBuiltinPreset(${id}) returned false`);
          }
          const look = globalThis.__CLEARROLL_TEST__.getFullSidecar();
          if (look.adjustments.exposure !== 0 || look.params.scannerModel !== 'frontier_sp3000') {
            throw new Error('Curated look did not replace the previous grade');
          }
          return id;
        });
        await waitForIdleRender(page, opts.timeoutMs);
        await page.evaluate((id) => globalThis.__CLEARROLL_TEST__.deletePreset(id), presetId);
        const userAfterDelete = await page.evaluate(
          (id) => globalThis.__CLEARROLL_TEST__.listPresets().user.some((p) => p.id === id),
          presetId,
        );
        if (userAfterDelete) throw new Error(`Deleted preset ${presetId} still present`);

        // Clipboard copy -> paste physical groups onto second frame
        const verPrepClip = await page.evaluate(() => {
          const v = globalThis.__CLEARROLL_TEST__.getState().imageVersion;
          globalThis.__CLEARROLL_TEST__.setExposure(0.6);
          globalThis.__CLEARROLL_TEST__.selectFilmStock('ilford_hp5_plus_400');
          const plain = globalThis.__CLEARROLL_TEST__.getFullSidecar();
          if (plain.adjustments.exposure !== 0 || plain.params.scannerModel !== 'off' ||
              plain.params.printBrightnessStops !== 0 || plain.params.diffusionFilter.active) {
            throw new Error('Leaving a curated look retained its settings or manual edits');
          }
          globalThis.__CLEARROLL_TEST__.setFilmExposure(0.75);
          return v;
        });
        await page.evaluate(([v, t]) => globalThis.__CLEARROLL_TEST__.waitForRender(v, t), [verPrepClip, opts.timeoutMs]);
        await waitForIdleRender(page, opts.timeoutMs);
        // Copy freezes the source's draft status. Wait for a saved source in
        // this flow so paste does not require accepting an unsaved version.
        await page.waitForFunction(() => {
          const state = globalThis.__CLEARROLL_TEST__.getState();
          return !!state.selection && state.clipboard.sourcePending === false;
        }, null, { timeout: opts.timeoutMs });
        await page.evaluate(() => globalThis.__CLEARROLL_TEST__.copySettings());
        const hasCopied = await page.evaluate(() => globalThis.__CLEARROLL_TEST__.getState().clipboard.hasCopied);
        if (!hasCopied) throw new Error('copySettings did not populate clipboard');

        const curOpen = await page.evaluate(() => globalThis.__CLEARROLL_TEST__.getState().imageVersion);
        await page.evaluate((paths) => globalThis.__CLEARROLL_TEST__.openPaths(paths), batchPaths);
        await page.evaluate(([v, t]) => globalThis.__CLEARROLL_TEST__.waitForRender(v, t), [curOpen, opts.timeoutMs]);
        const curSel = await page.evaluate(() => globalThis.__CLEARROLL_TEST__.getState().imageVersion);
        await page.evaluate((p) => globalThis.__CLEARROLL_TEST__.selectFrame(p), batchPaths[1]);
        await page.evaluate(([v, t]) => globalThis.__CLEARROLL_TEST__.waitForRender(v, t), [curSel, opts.timeoutMs]);
        await waitForIdleRender(page, opts.timeoutMs);
        await page.evaluate(() => globalThis.__CLEARROLL_TEST__.pasteSettings());
        await waitForIdleRender(page, opts.timeoutMs);
        const pastedSidecar = await page.evaluate(() => globalThis.__CLEARROLL_TEST__.getFullSidecar());
        if (
          pastedSidecar.params.filmStock !== 'ilford_hp5_plus_400'
          || Math.abs(pastedSidecar.params.exposureCompensationEV - 0.75) > 1e-4
        ) {
          throw new Error(
            `Expected pasted filmStock=ilford_hp5_plus_400 & exposureCompensationEV=0.75, got ${JSON.stringify(pastedSidecar.params)}`,
          );
        }

        const vRestore = await page.evaluate(() => globalThis.__CLEARROLL_TEST__.getState().imageVersion);
        await page.evaluate((p) => globalThis.__CLEARROLL_TEST__.selectFrame(p), photoPath);
        await page.evaluate(([v, t]) => globalThis.__CLEARROLL_TEST__.waitForRender(v, t), [vRestore, opts.timeoutMs]);
        const vResetEnd = await page.evaluate(() => {
          const v = globalThis.__CLEARROLL_TEST__.getState().imageVersion;
          globalThis.__CLEARROLL_TEST__.resetParams();
          globalThis.__CLEARROLL_TEST__.resetAdjustments();
          return v;
        });
        await page.evaluate(([v, t]) => globalThis.__CLEARROLL_TEST__.waitForRender(v, t), [vResetEnd, opts.timeoutMs]);
        await waitForIdleRender(page, opts.timeoutMs);

        return {
          presetId,
          builtinId,
          pastedFilmStock: pastedSidecar.params.filmStock,
          pastedExposureEv: pastedSidecar.params.exposureCompensationEV,
        };
      });
    }

    if (opts.suites.has('creative')) {
      await record('Instant Card, Half-Frame Pair, FilmTrials, Collage & Export Variants', 'creative', async () => {
        await waitForIdleRender(page, opts.timeoutMs);
        const { instantStock, vInst } = await page.evaluate(() => {
          const s = globalThis.__CLEARROLL_TEST__.getState();
          const stock = s.catalogSummary.filmStocks.find((id) => /polaroid|instax/i.test(id));
          if (!stock) throw new Error('No Polaroid/Instax film stock found in catalog');
          const v = s.imageVersion;
          globalThis.__CLEARROLL_TEST__.selectFilmStock(stock);
          globalThis.__CLEARROLL_TEST__.setFrameBorder('black');
          globalThis.__CLEARROLL_TEST__.setSettings({ instantCaption: true, instantCaptionText: 'Agent Test' });
          return { instantStock: stock, vInst: v };
        });
        const instantState = await page.evaluate(([v, t]) => globalThis.__CLEARROLL_TEST__.waitForRender(v, t), [vInst, opts.timeoutMs]);
        await waitForIdleRender(page, opts.timeoutMs);
        if (instantState.border !== 'black') {
          throw new Error(`Expected border='black', got '${instantState.border}'`);
        }
        let instantExportBytes = null;
        if (!opts.mockWeb) {
          const instDir = join(exportDir, 'creative-instant');
          mkdirSync(instDir, { recursive: true });
          const instOut = await page.evaluate(
            (dir) => globalThis.__CLEARROLL_TEST__.exportCurrent({ dir, format: 'jpeg', quality: 90, instantFrame: true }),
            instDir,
          );
          if (instOut.kind !== 'written') throw new Error(`Instant JPEG export failed: ${JSON.stringify(instOut)}`);
          instantExportBytes = checkImageMagic(instOut.path, 'jpeg');
        }
        const vRestoreFilm = await page.evaluate(() => {
          const v = globalThis.__CLEARROLL_TEST__.getState().imageVersion;
          globalThis.__CLEARROLL_TEST__.setSettings({ instantCaption: false, instantCaptionText: '' });
          globalThis.__CLEARROLL_TEST__.setFrameBorder('auto');
          globalThis.__CLEARROLL_TEST__.selectFilmStock('kodak_portra_400');
          return v;
        });
        await page.evaluate(([v, t]) => globalThis.__CLEARROLL_TEST__.waitForRender(v, t), [vRestoreFilm, opts.timeoutMs]);
        await waitForIdleRender(page, opts.timeoutMs);

        // FilmTrials dialog render + cancel
        await page.getByTestId('film-trials-trigger').waitFor({ state: 'visible', timeout: opts.timeoutMs });
        await page.waitForFunction(
          () => {
            const btn = globalThis.document.querySelector('[data-testid="film-trials-trigger"]');
            return Boolean(btn && !btn.hasAttribute('disabled'));
          },
          undefined,
          { timeout: opts.timeoutMs },
        );
        await page.getByTestId('film-trials-trigger').click();
        await page.getByTestId('film-trials-dialog').waitFor({ state: 'visible', timeout: opts.timeoutMs });
        await page.waitForFunction(
          () => globalThis.document.querySelectorAll('[data-testid="film-trials-dialog"] canvas').length > 0,
          undefined,
          { timeout: opts.timeoutMs },
        );
        const trialCanvases = await page.locator('[data-testid="film-trials-dialog"] canvas').count();
        await page.getByTestId('film-trials-cancel').click();
        await page.getByTestId('film-trials-dialog').waitFor({ state: 'hidden', timeout: opts.timeoutMs });

        // Half-frame Pair
        const curBeforeBatchOpen = await page.evaluate(() => globalThis.__CLEARROLL_TEST__.getState().imageVersion);
        await page.evaluate((paths) => globalThis.__CLEARROLL_TEST__.openPaths(paths), batchPaths);
        await page.evaluate(([v, t]) => globalThis.__CLEARROLL_TEST__.waitForRender(v, t), [curBeforeBatchOpen, opts.timeoutMs]);
        await waitForIdleRender(page, opts.timeoutMs);
        await page.evaluate(() => globalThis.__CLEARROLL_TEST__.makePair());
        await page.waitForFunction(
          () => globalThis.__CLEARROLL_TEST__.getState().pair.active === true,
          undefined,
          { timeout: opts.timeoutMs },
        );
        const vPairRight = await page.evaluate(() => globalThis.__CLEARROLL_TEST__.getState().imageVersion);
        await page.evaluate((rightPath) => globalThis.__CLEARROLL_TEST__.updatePair({ rightPath }), batchPaths[1]);
        const pairState = await page.evaluate(
          ([v, t]) => globalThis.__CLEARROLL_TEST__.waitForRender(v, t),
          [vPairRight, opts.timeoutMs],
        );
        await waitForIdleRender(page, opts.timeoutMs);
        const pairStats = await page.evaluate(() => globalThis.__CLEARROLL_TEST__.sampleFrameStats());
        if (!pairState.pair.complete || !pairStats || pairStats.nonZeroPixels === 0) {
          throw new Error(`Half-frame pair did not render completely: ${JSON.stringify({ pair: pairState.pair, pairStats })}`);
        }
        const vReturnSingle = await page.evaluate(() => globalThis.__CLEARROLL_TEST__.getState().imageVersion);
        await page.evaluate((p) => globalThis.__CLEARROLL_TEST__.selectFrame(p), photoPath);
        await page.evaluate(([v, t]) => globalThis.__CLEARROLL_TEST__.waitForRender(v, t), [vReturnSingle, opts.timeoutMs]);
        await waitForIdleRender(page, opts.timeoutMs);

        // Collage composition
        const collageOutPath = opts.mockWeb ? undefined : join(exportDir, 'collage-grid.jpg');
        const collageRes = await page.evaluate(
          ([paths, outputPath]) =>
            globalThis.__CLEARROLL_TEST__.composeCollage({
              paths,
              style: 'grid',
              title: 'Agent Collage',
              outputPath,
            }),
          [batchPaths.slice(0, 2), collageOutPath],
        );
        if (!collageRes || collageRes.nonZeroPixels === 0) {
          throw new Error(`Collage composition blank: ${JSON.stringify(collageRes)}`);
        }
        const collageBytes = collageOutPath ? checkImageMagic(collageOutPath, 'jpeg') : null;

        // Export variants (PNG, Cineon DI, Watermarked JPEG) on native desktop
        const variantExports = {};
        if (!opts.mockWeb) {
          const varDir = join(exportDir, 'creative-variants');
          mkdirSync(varDir, { recursive: true });
          const pngOut = await page.evaluate(
            (dir) => globalThis.__CLEARROLL_TEST__.exportCurrent({ dir, format: 'png', longEdge: 800 }),
            varDir,
          );
          if (pngOut.kind !== 'written') throw new Error(`PNG export failed: ${JSON.stringify(pngOut)}`);
          variantExports.pngBytes = checkImageMagic(pngOut.path, 'png');

          const diOut = await page.evaluate(
            (dir) => globalThis.__CLEARROLL_TEST__.exportCurrent({ dir, format: 'di' }),
            varDir,
          );
          if (diOut.kind !== 'written') throw new Error(`Cineon DI export failed: ${JSON.stringify(diOut)}`);
          variantExports.diBytes = checkImageMagic(diOut.path, 'tiff');

          const wmOut = await page.evaluate(
            (dir) =>
              globalThis.__CLEARROLL_TEST__.exportCurrent({
                dir,
                format: 'jpeg',
                quality: 90,
                longEdge: 800,
                watermark: { text: 'ClearRoll Test', position: 'bottom-right', opacity: 0.7, size: 0.05 },
              }),
            varDir,
          );
          if (wmOut.kind !== 'written') throw new Error(`Watermarked JPEG export failed: ${JSON.stringify(wmOut)}`);
          variantExports.watermarkedJpegBytes = checkImageMagic(wmOut.path, 'jpeg');
        }

        return {
          instantStock,
          instantExportBytes,
          trialCanvases,
          pairComplete: pairState.pair.complete,
          collagePixels: collageRes.nonZeroPixels,
          collageBytes,
          variantExports,
        };
      });
    }

    if (opts.suites.has('system')) {
      await record('Packs, Agent Access Toggle & Diagnostic Bundle', 'system', async () => {
        const packs = await page.evaluate(() => globalThis.__CLEARROLL_TEST__.getPacks());
        if (!packs || !Array.isArray(packs.packs)) {
          throw new Error(`Invalid getPacks result: ${JSON.stringify(packs)}`);
        }
        if (opts.mockWeb) {
          const blockedMsg = await page.evaluate(async () => {
            try {
              await globalThis.__CLEARROLL_TEST__.getAgentAccess();
              return null;
            } catch (e) {
              return e instanceof Error ? e.message : String(e);
            }
          });
          if (!blockedMsg || !/desktop app/i.test(blockedMsg)) {
            throw new Error(`Expected browser capability guard on getAgentAccess, got: ${blockedMsg}`);
          }
          return { packCount: packs.packs.length, browserCapabilityGuard: blockedMsg };
        }
        const accessStates = await page.evaluate(async () => {
          await globalThis.__CLEARROLL_TEST__.setAgentAccess(true);
          const enabled = await globalThis.__CLEARROLL_TEST__.getAgentAccess();
          await globalThis.__CLEARROLL_TEST__.setAgentAccess(false);
          const disabled = await globalThis.__CLEARROLL_TEST__.getAgentAccess();
          return { enabled, disabled };
        });
        if (!accessStates.enabled?.enabled || accessStates.disabled?.enabled !== false) {
          throw new Error(`Agent access toggle mismatch: ${JSON.stringify(accessStates)}`);
        }
        const zipOut = join(outDir, 'diagnostic-bundle.zip');
        rmSync(zipOut, { force: true });
        const writtenZip = await page.evaluate(
          (p) => globalThis.__CLEARROLL_TEST__.saveDiagnosticBundle(p, false),
          zipOut,
        );
        const zipBytes = checkImageMagic(writtenZip, 'zip');
        return { packCount: packs.packs.length, zipBytes };
      });
    }

    if (opts.suites.has('batch')) {
      if (opts.mockWeb) {
        skipStep('Multi-Frame Batch Export (TIFF16)', 'batch', 'Skipped multi-frame pool batch export in --mock-web mode');
      } else {
        await record('Multi-Frame Batch Export (TIFF16)', 'batch', async () => {
          const batchDir = join(exportDir, 'batch');
          mkdirSync(batchDir, { recursive: true });
          const curVer = await page.evaluate(() => globalThis.__CLEARROLL_TEST__.getState().imageVersion);
          await page.evaluate((paths) => globalThis.__CLEARROLL_TEST__.openPaths(paths), batchPaths);
          await page.evaluate(
            ([v, t]) => globalThis.__CLEARROLL_TEST__.waitForRender(v, t),
            [curVer, opts.timeoutMs],
          );
          const res = await page.evaluate(
            ([paths, dir]) => globalThis.__CLEARROLL_TEST__.exportBatch({ paths, dir, format: 'tiff', workers: 2 }),
            [batchPaths, batchDir],
          );
          if (res.items.length !== 3) throw new Error(`Expected 3 batch items, got ${res.items.length}`);
          const bytes = [];
          for (const item of res.items) {
            if (item.outcome.kind !== 'written') {
              throw new Error(`Batch item failed: ${JSON.stringify(item)}`);
            }
            bytes.push(checkImageMagic(item.outcome.path, 'tiff'));
          }
          perfMetrics.batch_three_tiff_ms = res.totalMs;
          return { workers: res.workers, totalMs: res.totalMs, bytes };
        });
      }
    }

    if (opts.suites.has('perf')) {
      const snapshot = () => page.evaluate(() => globalThis.__CLEARROLL_TEST__.getTelemetry());
      const measure = async (name, run) => record(name, 'perf', async () => {
        await waitForIdleRender(page, opts.timeoutMs);
        const before = await snapshot();
        const detail = await run();
        await waitForIdleRender(page, opts.timeoutMs);
        const after = await snapshot();
        const delta = timingGroups(before.telemetry.recentRenders, after.telemetry.recentRenders);
        const scenario = {
          name, ...delta,
          drawCount: after.telemetry.canvasDrawCount - before.telemetry.canvasDrawCount,
          discarded: after.telemetry.staleDrops - before.telemetry.staleDrops,
          ...detail,
        };
        const livePresented = delta.groups.filter(group => group.tier === 'live')
          .reduce((frames, group) => frames + group.presented, 0);
        if (detail?.edits && livePresented < 15) {
          throw new Error(`${name} presented only ${livePresented} live frames for ${detail.edits} edits.`);
        }
        if (!scenario.drawCount) throw new Error(`${name} did not submit a canvas draw.`);
        renderScenarios.push(scenario);
        perfMetrics.render_scenarios = renderScenarios;
        if (name === 'Post-develop exposure') postExposureTelemetry = after;
        return { ...detail, hostFrames: delta.frames.length, drawCount: scenario.drawCount };
      });
      await page.evaluate(() => {
        globalThis.__CLEARROLL_TEST__.showModule('develop');
        globalThis.__CLEARROLL_TEST__.zoomToFit();
      });
      const adjust = async (name, edit) => measure(name, async () => {
        let version = await page.evaluate(() => globalThis.__CLEARROLL_TEST__.getState().imageVersion);
        const started = Date.now();
        for (let sample = 0; sample < 20; sample += 1) {
          version = await page.evaluate(async ({ previous, ev, timeout, edit }) => {
            const bridge = globalThis.__CLEARROLL_TEST__;
            if (edit === 'film') bridge.setFilmExposure(ev);
            else if (edit === 'print') bridge.setParams({ printBrightnessStops: ev });
            else bridge.setExposure(ev);
            return (await bridge.waitForRender(previous, timeout)).imageVersion;
          }, { previous: version, ev: sample % 2 ? -0.25 : 0.25, timeout: opts.timeoutMs, edit });
        }
        const actionMs = (Date.now() - started) / 20;
        if (edit === 'grade') perfMetrics.slider_fit_ms = actionMs;
        return { edits: 20, lastImageVersion: version, meanActionMs: actionMs };
      });
      await adjust('Post-develop exposure', 'grade');

      if (opts.suites.has('perf-scenes')) {
        await adjust('Film exposure', 'film');
        await adjust('Print exposure', 'print');
        await measure('Zoom to 100%', async () => {
          await page.getByTestId('canvas').hover();
          await page.keyboard.press('.');
          await page.waitForFunction(() => {
            const { view } = globalThis.__CLEARROLL_TEST__.getState();
            return !view.fit && view.zoom === 1;
          }, undefined, { timeout: opts.timeoutMs });
        });
        await measure('Pan at 100%', async () => {
          const canvas = await page.getByTestId('canvas').boundingBox();
          if (!canvas || canvas.width < 150) throw new Error('Develop canvas unavailable for pan sampling.');
          const x = canvas.x + canvas.width / 2;
          const y = canvas.y + canvas.height / 2;
          await page.mouse.move(x, y);
          await page.mouse.down();
          try {
            await page.mouse.move(x + 50, y + 25, { steps: 8 });
            await page.mouse.move(x - 50, y - 25, { steps: 8 });
          } finally {
            await page.mouse.up();
          }
        });
        await measure('Open and switch RAW', async () => {
          await page.evaluate(() => globalThis.__CLEARROLL_TEST__.zoomToFit());
          for (const path of batchPaths.slice(1)) {
            await page.evaluate(async ({ path, timeout }) => {
              const bridge = globalThis.__CLEARROLL_TEST__;
              const previous = bridge.getState().imageVersion;
              await bridge.openPaths([path]);
              await bridge.waitForRender(previous, timeout);
            }, { path, timeout: opts.timeoutMs });
            await waitForIdleRender(page, opts.timeoutMs);
          }
          return { opens: batchPaths.length - 1 };
        });
      }
    }

    await record('Runtime Errors & Telemetry Health', 'smoke', async () => {
      const state = await page.evaluate(() => globalThis.__CLEARROLL_TEST__.getState());
      finalTelemetry = await page.evaluate(() => globalThis.__CLEARROLL_TEST__.getTelemetry());
      if (state.hostState?.phase !== 'ready') {
        throw new Error(`Host unhealthy at end of test: ${JSON.stringify(state.hostState)}`);
      }
      if (pageErrors.length > 0 || finalTelemetry.telemetry.errorCount > 0) {
        throw new Error(`Runtime errors observed: ${JSON.stringify({ pageErrors, recent: finalTelemetry.telemetry.recentErrors })}`);
      }
      const gpuMem = finalTelemetry.memoryReport?.peak_vram_bytes;
      if (typeof gpuMem === 'number' && Number.isFinite(gpuMem)) perfMetrics.peak_vram_bytes = gpuMem;
      perfMetrics.idle_queued_render_count = (state.developing || state.redecoding || state.batchExporting) ? 1 : 0;
      return finalTelemetry;
    });

    if (opts.suites.has('perf')) {
      await record('Emit Performance Budget Measurements', 'perf', async () => {
        const state = await page.evaluate(() => globalThis.__CLEARROLL_TEST__.getState());
        const scope = opts.mockWeb ? 'mock-web' : 'installed-ui';
        const actualVulkan = state.hostState?.hello?.capabilities?.backend?.vulkan_api_version ?? null;
        if (opts.suites.has('perf-scenes') && !['1.0', '1.2'].includes(actualVulkan)) {
          throw new Error('The native performance scenarios require a host with observable Vulkan negotiation.');
        }
        perfMetrics.vulkan_api_version = actualVulkan;
        const timing = summarizeRenderTiming(postExposureTelemetry ?? finalTelemetry, opts.mockWeb);
        perfMetrics.render_timing = timing;
        const required = opts.mockWeb ? ['schedule_ms', 'present_ms'] : renderPhaseFields;
        if (required.some((phase) => timing.live[phase].samples < 15)) {
          throw new Error(`Too few displayed live render samples: ${JSON.stringify(timing.live)}`);
        }
        if (!opts.mockWeb && (timing.peak_vram_bytes == null || timing.peak_host_rss_bytes == null)) {
          throw new Error('Native Vulkan or host RSS high-water mark is unavailable');
        }
        const measurements = {};
        const addMetric = (key, value, metricScope = scope) => {
          if (typeof value === 'number' && Number.isFinite(value) && value >= 0) {
            measurements[key] = { value, scope: metricScope, evidence: reportPath };
          }
        };
        addMetric('open_to_live_ms', perfMetrics.open_to_live_ms);
        addMetric('live_render_ms', perfMetrics.live_render_ms);
        addMetric('slider_fit_ms', perfMetrics.slider_fit_ms);
        addMetric('tiff16_export_ms', perfMetrics.tiff16_export_ms);
        addMetric('batch_three_tiff_ms', perfMetrics.batch_three_tiff_ms);
        addMetric('peak_vram_bytes', perfMetrics.peak_vram_bytes, 'installed-ui-device-peak');
        addMetric('idle_queued_render_count', perfMetrics.idle_queued_render_count, 'installed-ui-idle');
        addMetric('peak_host_rss_bytes', timing.peak_host_rss_bytes);
        addMetric('stale_drops', timing.staleDrops);
        for (const tier of ['live', 'full']) {
          for (const phase of renderPhaseFields) addMetric(`${tier}_${phase}_p95`, timing[tier][phase].p95_ms);
        }

        const acceptanceDoc = {
          source: sourceRevision,
          system: {
            os: `${os.type()} ${os.release()}`,
            gpu: state.hello?.device ?? 'mock',
            vulkan_api_version: actualVulkan,
            width: state.nativeSize?.width ?? 640,
            height: state.nativeSize?.height ?? 480,
            source_format: opts.photo ? opts.photo.split('.').pop()?.toLowerCase() ?? 'unknown' : 'tif',
          },
          measurements,
        };
        const outJson = join(outDir, 'acceptance-measurements.json');
        writeFileSync(outJson, JSON.stringify(acceptanceDoc, null, 2));
        return { acceptanceFile: outJson, keys: Object.keys(measurements) };
      });
    }

    writeReports();
    console.log(`\nVerification complete: ${outDir}`);
  } finally {
    if (!reportWritten && steps.length > 0) {
      if (!finalTelemetry && page) {
        finalTelemetry = await page.evaluate(() => globalThis.__CLEARROLL_TEST__.getTelemetry()).catch(() => null);
      }
      writeReports();
    }
    if (browser) await browser.close().catch(() => {});
    if (appProc && !appProc.killed && appProc.exitCode === null && appProc.signalCode === null) {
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
