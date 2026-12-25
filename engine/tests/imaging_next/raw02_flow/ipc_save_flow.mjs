#!/usr/bin/env node
// RAW-02 true Tauri IPC save-flow probe.
//
// Launches a locally built ClearRoll desktop binary with a brand-new isolated
// data directory and WebView2 profile, then drives sidecar_load / sidecar_save /
// sidecar_path / portrait_swap through the real Tauri IPC boundary on synthetic
// placeholder images. It never opens a photograph, starts the engine host, or
// touches real user data. The output directory must be new and under the
// dedicated TEMP/cr-raw02-d root; child stdio is written only under that
// directory; WebView2 is restricted to loopback CDP and offline page traffic;
// launch, connect, close, reopen and total run time all have bounded timeouts;
// every failure path reaps the process tree.
import { spawn, spawnSync } from 'node:child_process';
import { closeSync, existsSync, mkdirSync, openSync, readFileSync, writeFileSync } from 'node:fs';
import net from 'node:net';
import os from 'node:os';
import { dirname, isAbsolute, join, relative, resolve, sep } from 'node:path';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const repoRoot = resolve(here, '../../../..');
const desktopDir = join(repoRoot, 'desktop');
const require = createRequire(join(desktopDir, 'package.json'));
const { chromium } = require('@playwright/test');

const args = process.argv.slice(2);
const opt = (name, fallback = null) => {
  const index = args.indexOf(name);
  return index >= 0 && index + 1 < args.length ? args[index + 1] : fallback;
};
const numberOption = (name, fallback, max) => {
  const raw = opt(name, String(fallback));
  const value = Number(raw);
  if (!Number.isFinite(value) || value < 1000 || value > max) {
    throw new Error(`${name} must be between 1000 and ${max} ms`);
  }
  return Math.floor(value);
};
const timeoutMs = numberOption('--timeout-ms', 45_000, 120_000);
const totalTimeoutMs = numberOption('--total-timeout-ms', 180_000, 600_000);
const exe = resolve(opt('--exe', join(desktopDir, 'src-tauri/target/x86_64-pc-windows-gnu/release/clearroll.exe')));
if (!existsSync(exe)) throw new Error(`Desktop executable not found: ${exe}`);
if (!existsSync(join(desktopDir, 'node_modules/@playwright/test'))) {
  throw new Error('Desktop node_modules with @playwright/test is required to drive WebView2 CDP');
}

const tempRoot = resolve(os.tmpdir(), 'cr-raw02-d');
const stamp = new Date().toISOString().replace(/[:.]/g, '-');
const outDir = resolve(opt('--out', join(tempRoot, `ipc-${stamp}`)));
const rel = relative(tempRoot, outDir);
if (!rel || rel.startsWith('..') || isAbsolute(rel)) {
  throw new Error(`Output directory must be a new child of ${tempRoot}: ${outDir}`);
}
if (existsSync(outDir)) throw new Error(`Refusing to reuse an existing output directory: ${outDir}`);
mkdirSync(tempRoot, { recursive: true });
mkdirSync(outDir);
const workDir = join(outDir, 'profile');
const logsDir = join(outDir, 'logs');
for (const dir of ['app', 'webview2', 'appdata', 'localappdata', 'photos']) {
  mkdirSync(join(workDir, dir), { recursive: true });
}
mkdirSync(logsDir);

// Minimal valid 1x1 PNG; only the path is used by the sidecar store.
const PNG_1X1 = Buffer.from(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Wl6nS8AAAAASUVORK5CYII=',
  'base64',
);
const photo = join(workDir, 'photos', 'synthetic.png');
const oldBPhoto = join(workDir, 'photos', 'old-b.png');
const sameWriterPhoto = join(workDir, 'photos', 'same-writer.png');
const thumbPhoto = join(workDir, 'photos', 'thumbnail-read.png');
const portrait = join(workDir, 'photos', 'portrait.png');
for (const path of [photo, oldBPhoto, sameWriterPhoto, thumbPhoto, portrait]) writeFileSync(path, PNG_1X1);

const activeApps = new Set();
let currentApp = null;

function killTree(proc) {
  if (!proc || proc.exitCode !== null || proc.signalCode !== null) return;
  if (process.platform === 'win32') {
    spawnSync('taskkill', ['/PID', String(proc.pid), '/T', '/F'], { stdio: 'ignore', timeout: 10_000 });
  } else {
    try { proc.kill('SIGKILL'); } catch { /* already gone */ }
  }
}

function emergencyCleanup() {
  if (currentApp) killTree(currentApp.proc);
  for (const app of activeApps) killTree(app.proc);
}

function freePort() {
  return new Promise((resolvePort, reject) => {
    const server = net.createServer();
    server.once('error', reject);
    server.listen(0, '127.0.0.1', () => {
      const port = server.address().port;
      server.close(() => resolvePort(port));
    });
  });
}

async function connectWithRetry(url, limitMs) {
  const deadline = Date.now() + limitMs;
  let lastError = null;
  while (Date.now() < deadline) {
    try {
      return await chromium.connectOverCDP(url);
    } catch (error) {
      lastError = error;
      await new Promise((resolveWait) => setTimeout(resolveWait, 300));
    }
  }
  throw new Error(`Timed out waiting for WebView2 CDP at ${url}: ${lastError?.message ?? lastError}`);
}

async function waitForPage(browser, limitMs) {
  const deadline = Date.now() + limitMs;
  while (Date.now() < deadline) {
    for (const context of browser.contexts()) {
      for (const page of context.pages()) {
        try {
          const ready = await page.evaluate(() => Boolean(globalThis.__TAURI_INTERNALS__)
            && Boolean(globalThis.__CLEARROLL_TEST__?.version));
          if (ready) {
            const url = page.url();
            let hostname = '';
            try { hostname = new URL(url).hostname; } catch { /* rejected below */ }
            if (hostname !== 'tauri.localhost') {
              throw new Error(`Unexpected WebView page URL: ${url}`);
            }
            return page;
          }
        } catch (error) {
          if (String(error).includes('Unexpected WebView page URL')) throw error;
          // The page is still navigating.
        }
      }
    }
    await new Promise((resolveWait) => setTimeout(resolveWait, 200));
  }
  const urls = [];
  for (const context of browser.contexts()) for (const page of context.pages()) urls.push(page.url());
  throw new Error(`Timed out waiting for the ClearRoll page (${urls.join(', ')})`);
}

async function waitForExit(proc, limitMs) {
  const deadline = Date.now() + limitMs;
  while (proc.exitCode === null && proc.signalCode === null && Date.now() < deadline) {
    await new Promise((resolveWait) => setTimeout(resolveWait, 100));
  }
  return proc.exitCode !== null || proc.signalCode !== null;
}

async function closeApp(app) {
  if (!app) return;
  if (app.page) {
    await app.page.evaluate(() => {
      void globalThis.__TAURI_INTERNALS__.invoke('plugin:window|close', { label: 'main' });
    }).catch(() => {});
  }
  let exited = await waitForExit(app.proc, Math.min(20_000, timeoutMs));
  if (!exited) {
    killTree(app.proc);
    exited = await waitForExit(app.proc, 5_000);
  }
  if (app.browser) {
    await Promise.race([
      app.browser.close().catch(() => {}),
      new Promise((resolveWait) => setTimeout(resolveWait, 5_000)),
    ]);
  }
  if (!exited) throw new Error(`Desktop process ${app.proc.pid} did not exit after close`);
  activeApps.delete(app);
  if (currentApp === app) currentApp = null;
}

async function launch(label) {
  const port = await freePort();
  const env = { ...process.env };
  for (const key of ['CLEARROLL_MOCK_HOST', 'SPEKTRALAB_MOCK_HOST', 'CLEARROLL_HOST_DIR', 'SPEKTRALAB_HOST_DIR']) {
    delete env[key];
  }
  const extraArgs = [
    env.WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS,
    `--remote-debugging-port=${port}`,
    '--remote-debugging-address=127.0.0.1',
    '--disable-background-networking',
    '--disable-component-update',
    '--disable-sync',
    '--disable-domain-reliability',
    '--disable-client-side-phishing-detection',
    '--metrics-recording-only',
    '--no-pings',
    '--disable-default-apps',
    '--no-first-run',
    '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1, EXCLUDE localhost',
    '--disable-features=Translate,OptimizationHints,MediaRouter,InterestFeedContentSuggestions,msEdgeUpdate',
    '--disable-background-timer-throttling',
    '--disable-renderer-backgrounding',
    '--disable-backgrounding-occluded-windows',
  ].filter(Boolean).join(' ');
  const stdoutFd = openSync(join(logsDir, `${label}.stdout.log`), 'wx');
  const stderrFd = openSync(join(logsDir, `${label}.stderr.log`), 'wx');
  let proc;
  try {
    proc = spawn(exe, [], {
      env: {
        ...env,
        CLEARROLL_TEST_BRIDGE: '1',
        CLEARROLL_TEST_DATA_DIR: join(workDir, 'app'),
        WEBVIEW2_USER_DATA_FOLDER: join(workDir, 'webview2'),
        APPDATA: join(workDir, 'appdata'),
        LOCALAPPDATA: join(workDir, 'localappdata'),
        WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS: extraArgs,
      },
      stdio: ['ignore', stdoutFd, stderrFd],
    });
  } finally {
    closeSync(stdoutFd);
    closeSync(stderrFd);
  }
  const app = { proc, browser: null, page: null, port, label };
  activeApps.add(app);
  currentApp = app;
  try {
    const browser = await connectWithRetry(`http://127.0.0.1:${port}`, timeoutMs);
    app.browser = browser;
    app.page = await waitForPage(browser, timeoutMs);
    app.pageUrl = app.page.url();
    return app;
  } catch (error) {
    await closeApp(app).catch(() => { killTree(proc); });
    throw error;
  }
}

process.on('exit', emergencyCleanup);
process.on('SIGINT', () => { emergencyCleanup(); process.exit(130); });
process.on('SIGTERM', () => { emergencyCleanup(); process.exit(143); });
process.on('uncaughtException', (error) => {
  console.error(error?.stack ?? String(error));
  emergencyCleanup();
  process.exit(1);
});
process.on('unhandledRejection', (error) => {
  console.error(error?.stack ?? String(error));
  emergencyCleanup();
  process.exit(1);
});
const watchdog = setTimeout(async () => {
  console.error(`RAW-02 IPC probe timed out after ${totalTimeoutMs} ms`);
  if (currentApp) await closeApp(currentApp).catch(() => {});
  emergencyCleanup();
  process.exit(124);
}, totalTimeoutMs);

const steps = [];
const failures = [];
const limitations = [];
function check(name, condition, detail, limitation = null) {
  const entry = { name, ok: Boolean(condition), detail };
  if (limitation) entry.limitation = limitation;
  steps.push(entry);
  if (!condition) failures.push(entry);
  console.log(`${condition ? 'PASS' : 'FAIL'} ${name}${detail === undefined ? '' : ` ${JSON.stringify(detail)}`}`);
}
function ipc(page, command, payload) {
  return page.evaluate(async ([cmd, args]) => {
    try {
      return { ok: true, value: await globalThis.__TAURI_INTERNALS__.invoke(cmd, args) };
    } catch (error) {
      return { ok: false, error: typeof error === 'string' ? error : (error?.message ?? String(error)) };
    }
  }, [command, payload]);
}
const disk = (path) => JSON.parse(readFileSync(path, 'utf8'));
const validToken = (value) => value && typeof value === 'object'
  && typeof value.key === 'string' && typeof value.base === 'string' && value.base.length === 64
  && Number.isSafeInteger(value.reader) && value.reader > 0;

let app = null;
try {
  app = await launch('desktop-1');
  let page = app.page;
  const pathReply = await ipc(page, 'sidecar_path', { image: photo });
  check('sidecar_path resolves synthetic placeholder', pathReply.ok && typeof pathReply.value === 'string', pathReply);
  if (!pathReply.ok || typeof pathReply.value !== 'string') throw new Error(`sidecar_path failed: ${JSON.stringify(pathReply)}`);
  const sidecarPath = pathReply.value;

  const missing = await ipc(page, 'sidecar_load', { image: photo });
  check('missing sidecar loads as null', missing.ok && missing.value === null, missing);

  const save1 = await ipc(page, 'sidecar_save', { image: photo, sidecar: { edit: 1, processVersion: 1 } });
  check('first save writes PV1 edit 1', save1.ok, save1);
  const a = await ipc(page, 'sidecar_load', { image: photo });
  check('load returns reader token', a.ok && validToken(a.value?._spkRevision)
    && a.value.edit === 1 && a.value.processVersion === 1, a.ok ? a.value : a);

  const bDraft = { ...a.value, edit: 2, processVersion: 2 };
  const saveB = await ipc(page, 'sidecar_save', { image: photo, sidecar: bDraft });
  check('A to B PV2 save succeeds', saveB.ok, saveB);
  const b = await ipc(page, 'sidecar_load', { image: photo });
  check('B load reads PV2 edit 2 with a newer token', b.ok && b.value?.edit === 2 && b.value?.processVersion === 2
    && validToken(b.value?._spkRevision) && b.value._spkRevision.reader > a.value._spkRevision.reader,
  b.ok ? b.value : b);

  const backDraft = { ...b.value, edit: 1, processVersion: 1 };
  const saveBack = await ipc(page, 'sidecar_save', { image: photo, sidecar: backDraft });
  check('B to A PV1 save returns to the first content', saveBack.ok, saveBack);
  const fresh = await ipc(page, 'sidecar_load', { image: photo });
  check('fresh read after A-B-A has same content and a new reader', fresh.ok && fresh.value?.edit === 1
    && fresh.value?.processVersion === 1 && validToken(fresh.value?._spkRevision)
    && fresh.value._spkRevision.reader > b.value._spkRevision.reader
    && fresh.value._spkRevision.base === a.value._spkRevision.base,
  fresh.ok ? fresh.value : fresh);

  const staleA = { ...a.value, edit: 999 };
  const rejectA = await ipc(page, 'sidecar_save', { image: photo, sidecar: staleA });
  check('old snapshot A is rejected after fresh read', !rejectA.ok
    && String(rejectA.error).includes('EXTERNAL_EDIT_CONFLICT'), rejectA);
  check('rejected old snapshot leaves disk at edit 1 PV1', disk(sidecarPath).edit === 1
    && disk(sidecarPath).processVersion === 1 && !('_spkRevision' in disk(sidecarPath)), disk(sidecarPath));

  const rival = await ipc(page, 'sidecar_load', { image: photo });
  check('competing reader snapshot loads before the next save', rival.ok && validToken(rival.value?._spkRevision)
    && rival.value._spkRevision.reader > fresh.value._spkRevision.reader, rival);
  const fresh3 = { ...fresh.value, edit: 3 };
  const save3 = await ipc(page, 'sidecar_save', { image: photo, sidecar: fresh3 });
  check('fresh snapshot saves edit 3', save3.ok && disk(sidecarPath).edit === 3, save3);
  const staleRival = { ...rival.value, edit: 998 };
  const rejectRival = await ipc(page, 'sidecar_save', { image: photo, sidecar: staleRival });
  check('competing snapshot loaded before that save is rejected', !rejectRival.ok
    && String(rejectRival.error).includes('EXTERNAL_EDIT_CONFLICT'), rejectRival);
  check('rejected rival leaves disk at edit 3', disk(sidecarPath).edit === 3, disk(sidecarPath));
  const thumbnailRead = await ipc(page, 'sidecar_load', { image: photo });
  check('thumbnail-style background read gets a newer token without saving', thumbnailRead.ok
    && thumbnailRead.value?.edit === 3 && validToken(thumbnailRead.value?._spkRevision)
    && thumbnailRead.value._spkRevision.reader > fresh.value._spkRevision.reader, thumbnailRead);
  const fresh4 = { ...fresh.value, edit: 4 };
  const save4 = await ipc(page, 'sidecar_save', { image: photo, sidecar: fresh4 });
  check('reading a thumbnail does not interrupt the current writer', save4.ok
    && disk(sidecarPath).edit === 4, save4);
  const beforeExternal = await ipc(page, 'sidecar_load', { image: photo });
  check('load before external edit returns edit 4 token', beforeExternal.ok && beforeExternal.value?.edit === 4
    && validToken(beforeExternal.value?._spkRevision), beforeExternal);

  const external = { ...disk(sidecarPath), edit: 5, processVersion: 1 };
  writeFileSync(sidecarPath, JSON.stringify(external, null, 2));
  const unsavedDraft = { ...beforeExternal.value, edit: 6 };
  const rejectExternal = await ipc(page, 'sidecar_save', { image: photo, sidecar: unsavedDraft });
  check('real external file edit rejects unsaved snapshot', !rejectExternal.ok
    && String(rejectExternal.error).includes('EXTERNAL_EDIT_CONFLICT'), rejectExternal);
  check('unsaved draft is still held by caller and disk stays at edit 5',
    unsavedDraft.edit === 6 && disk(sidecarPath).edit === 5, { draftEdit: unsavedDraft.edit, disk: disk(sidecarPath) });
  const afterExternal = await ipc(page, 'sidecar_load', { image: photo });
  const save7 = await ipc(page, 'sidecar_save', { image: photo, sidecar: { ...afterExternal.value, edit: 7 } });
  check('fresh snapshot after external edit saves edit 7', save7.ok && disk(sidecarPath).edit === 7, save7);

  const afterSave7 = await ipc(page, 'sidecar_load', { image: photo });
  const invalidToken = { ...afterSave7.value, edit: 100,
    _spkRevision: { key: afterSave7.value._spkRevision.key, base: afterSave7.value._spkRevision.base } };
  const rejectToken = await ipc(page, 'sidecar_save', { image: photo, sidecar: invalidToken });
  check('legacy token without reader is rejected without overwrite', !rejectToken.ok
    && String(rejectToken.error).includes('Invalid sidecar revision') && disk(sidecarPath).edit === 7, rejectToken);

  const preRestart = await ipc(page, 'sidecar_load', { image: photo });
  check('load before restart returns edit 7 token', preRestart.ok && preRestart.value?.edit === 7
    && validToken(preRestart.value?._spkRevision), preRestart);
  await closeApp(app);
  app = await launch('desktop-reopen');
  page = app.page;
  const reopened = await ipc(page, 'sidecar_load', { image: photo });
  check('reopen reads the last saved edit 7 PV1', reopened.ok && reopened.value?.edit === 7
    && reopened.value?.processVersion === 1 && validToken(reopened.value?._spkRevision), reopened);
  const save8 = await ipc(page, 'sidecar_save', { image: photo, sidecar: { ...reopened.value, edit: 8 } });
  check('reopened fresh snapshot saves edit 8', save8.ok && disk(sidecarPath).edit === 8, save8);
  const staleRestart = { ...preRestart.value, edit: 101 };
  const rejectRestart = await ipc(page, 'sidecar_save', { image: photo, sidecar: staleRestart });
  check('pre-restart snapshot cannot overwrite edit 8', !rejectRestart.ok && disk(sidecarPath).edit === 8, rejectRestart);

  // Independent old-B counterexample across A-B-A plus an intervening save.
  const oldBPath = (await ipc(page, 'sidecar_path', { image: oldBPhoto })).value;
  await ipc(page, 'sidecar_save', { image: oldBPhoto, sidecar: { edit: 1, processVersion: 1 } });
  const oldBa = await ipc(page, 'sidecar_load', { image: oldBPhoto });
  await ipc(page, 'sidecar_save', { image: oldBPhoto, sidecar: { ...oldBa.value, edit: 2, processVersion: 2 } });
  const oldBb = await ipc(page, 'sidecar_load', { image: oldBPhoto });
  await ipc(page, 'sidecar_save', { image: oldBPhoto, sidecar: { ...oldBb.value, edit: 1, processVersion: 1 } });
  const oldBfresh = await ipc(page, 'sidecar_load', { image: oldBPhoto });
  const oldBsave3 = await ipc(page, 'sidecar_save', { image: oldBPhoto, sidecar: { ...oldBfresh.value, edit: 3 } });
  const oldBstale = await ipc(page, 'sidecar_save', { image: oldBPhoto, sidecar: { ...oldBb.value, edit: 998 } });
  check('independent old B across A-B-A is rejected after an intervening save', oldBsave3.ok
    && !oldBstale.ok && String(oldBstale.error).includes('EXTERNAL_EDIT_CONFLICT'), { oldBsave3, oldBstale });
  check('readback after rejected old B shows the intervening edit 3', disk(oldBPath).edit === 3
    && disk(oldBPath).processVersion === 1, disk(oldBPath));

  // Same live-writer token with old content: retained as a documented limitation.
  const sameWriterPath = (await ipc(page, 'sidecar_path', { image: sameWriterPhoto })).value;
  await ipc(page, 'sidecar_save', { image: sameWriterPhoto, sidecar: { edit: 1, processVersion: 1 } });
  const swA = await ipc(page, 'sidecar_load', { image: sameWriterPhoto });
  await ipc(page, 'sidecar_save', { image: sameWriterPhoto, sidecar: { ...swA.value, edit: 2, processVersion: 2 } });
  const swB = await ipc(page, 'sidecar_load', { image: sameWriterPhoto });
  await ipc(page, 'sidecar_save', { image: sameWriterPhoto, sidecar: { ...swB.value, edit: 1, processVersion: 1 } });
  const swCommit = await ipc(page, 'sidecar_save', { image: sameWriterPhoto, sidecar: { ...swB.value, edit: 777 } });
  const swLimitation = 'Same live writer token can recommit old content over A-B-A; data-safety coverage for this case is not provided and the protocol is not extended.';
  limitations.push(swLimitation);
  check('same live writer token recommits old content (documented limitation)', swCommit.ok
    && disk(sameWriterPath).edit === 777, { accepted: swCommit.ok, disk: disk(sameWriterPath) }, swLimitation);

  // A thumbnail-style read after a save must not retire the live writer.
  const thumbPath = (await ipc(page, 'sidecar_path', { image: thumbPhoto })).value;
  await ipc(page, 'sidecar_save', { image: thumbPhoto, sidecar: { edit: 1, processVersion: 1 } });
  const thOwner = await ipc(page, 'sidecar_load', { image: thumbPhoto });
  const thSaveB = await ipc(page, 'sidecar_save', { image: thumbPhoto, sidecar: { ...thOwner.value, edit: 2 } });
  const thBackground = await ipc(page, 'sidecar_load', { image: thumbPhoto });
  const thSaveC = await ipc(page, 'sidecar_save', { image: thumbPhoto, sidecar: { ...thOwner.value, edit: 3 } });
  check('thumbnail read after a save does not retire the current writer', thSaveB.ok && thBackground.ok
    && thSaveC.ok && disk(thumbPath).edit === 3, { thSaveB, thBackground, thSaveC, disk: disk(thumbPath) });

  const portraitPathReply = await ipc(page, 'sidecar_path', { image: portrait });
  const portraitPath = portraitPathReply.value;
  const fill = { adjustments: { local: [{ id: 'clearroll-portrait-fill' }] } };
  const applyFill = await ipc(page, 'portrait_swap', { image: portrait, expected: 'missing', next: fill });
  check('portrait_swap applies a new fill and returns its revision', applyFill.ok
    && typeof applyFill.value === 'string' && applyFill.value.length === 64, applyFill);
  const undoFill = await ipc(page, 'portrait_swap', { image: portrait, expected: applyFill.value, next: null });
  check('portrait_swap undo removes the new sidecar', undoFill.ok && undoFill.value === 'missing'
    && !existsSync(portraitPath), undoFill);
  const reapplyFill = await ipc(page, 'portrait_swap', { image: portrait, expected: 'missing', next: fill });
  check('portrait_swap can reapply after undo', reapplyFill.ok && typeof reapplyFill.value === 'string', reapplyFill);
  writeFileSync(portraitPath, JSON.stringify({ other: true }, null, 2));
  const rejectUndo = await ipc(page, 'portrait_swap', { image: portrait, expected: reapplyFill.value, next: null });
  check('portrait_swap undo refuses a real external edit', !rejectUndo.ok
    && String(rejectUndo.error).includes('EXTERNAL_EDIT_CONFLICT') && disk(portraitPath).other === true, rejectUndo);
} catch (error) {
  check('probe completes without an uncaught exception', false, String(error?.stack ?? error));
} finally {
  if (app) await closeApp(app).catch(() => { if (app) killTree(app.proc); });
  emergencyCleanup();
  clearTimeout(watchdog);
}

const receipt = {
  kind: 'RAW-02-D true Tauri IPC save flow',
  exe,
  commit: process.env.RAW02_COMMIT ?? null,
  syntheticOnly: true,
  outDir,
  workDir,
  pageUrl: app?.pageUrl ?? null,
  timeoutsMs: { operation: timeoutMs, total: totalTimeoutMs },
  passed: steps.filter((step) => step.ok).length,
  failed: failures.length,
  limitations,
  steps,
};
writeFileSync(join(outDir, 'receipt.json'), JSON.stringify(receipt, null, 2));
console.log(JSON.stringify({ receipt: join(outDir, 'receipt.json'), passed: receipt.passed, failed: receipt.failed }));
process.exit(failures.length ? 1 : 0);
