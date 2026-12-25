#!/usr/bin/env node
// RAW-02 true Tauri IPC save-flow probe.
//
// Launches a locally built ClearRoll desktop binary with an isolated data
// directory and WebView2 profile, then drives sidecar_load / sidecar_save /
// sidecar_path / portrait_swap through the real Tauri IPC boundary on synthetic
// placeholder images. It never opens a photograph, starts the engine host, or
// touches real user data.
import { spawn } from 'node:child_process';
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import net from 'node:net';
import os from 'node:os';
import { dirname, join, resolve } from 'node:path';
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
const exe = opt('--exe', join(desktopDir, 'src-tauri/target/x86_64-pc-windows-gnu/release/clearroll.exe'));
const stamp = new Date().toISOString().replace(/[:.]/g, '-');
const outDir = resolve(opt('--out', join(os.tmpdir(), 'cr-raw02-d', `ipc-${stamp}`)));
if (!existsSync(exe)) throw new Error(`Desktop executable not found: ${exe}`);
if (!existsSync(join(desktopDir, 'node_modules/@playwright/test'))) {
  throw new Error('Desktop node_modules with @playwright/test is required to drive WebView2 CDP');
}

const workDir = join(outDir, 'profile');
for (const dir of ['app', 'webview2', 'appdata', 'localappdata', 'photos']) {
  mkdirSync(join(workDir, dir), { recursive: true });
}
// Minimal valid 1x1 PNG; only the path is used by the sidecar store.
const PNG_1X1 = Buffer.from(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Wl6nS8AAAAASUVORK5CYII=',
  'base64',
);
const photo = join(workDir, 'photos', 'synthetic.png');
const portrait = join(workDir, 'photos', 'portrait.png');
writeFileSync(photo, PNG_1X1);
writeFileSync(portrait, PNG_1X1);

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

async function connectWithRetry(url, timeoutMs = 45_000) {
  const deadline = Date.now() + timeoutMs;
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

async function waitForPage(browser, timeoutMs = 45_000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    for (const context of browser.contexts()) {
      for (const page of context.pages()) {
        try {
          const ready = await page.evaluate(() => Boolean(globalThis.__TAURI_INTERNALS__)
            && Boolean(globalThis.__CLEARROLL_TEST__?.version));
          if (ready) return page;
        } catch {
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

async function launch() {
  const port = await freePort();
  const env = { ...process.env };
  for (const key of ['CLEARROLL_MOCK_HOST', 'SPEKTRALAB_MOCK_HOST', 'CLEARROLL_HOST_DIR', 'SPEKTRALAB_HOST_DIR']) {
    delete env[key];
  }
  const extraArgs = [
    env.WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS,
    `--remote-debugging-port=${port}`,
    '--disable-background-timer-throttling',
    '--disable-renderer-backgrounding',
    '--disable-backgrounding-occluded-windows',
  ].filter(Boolean).join(' ');
  const proc = spawn(exe, [], {
    env: {
      ...env,
      CLEARROLL_TEST_BRIDGE: '1',
      CLEARROLL_TEST_DATA_DIR: join(workDir, 'app'),
      WEBVIEW2_USER_DATA_FOLDER: join(workDir, 'webview2'),
      APPDATA: join(workDir, 'appdata'),
      LOCALAPPDATA: join(workDir, 'localappdata'),
      WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS: extraArgs,
    },
    stdio: 'ignore',
  });
  const browser = await connectWithRetry(`http://127.0.0.1:${port}`);
  const page = await waitForPage(browser);
  return { proc, browser, page };
}

async function closeApp(app) {
  await app.page.evaluate(() => {
    void globalThis.__TAURI_INTERNALS__.invoke('plugin:window|close', { label: 'main' });
  }).catch(() => {});
  const deadline = Date.now() + 20_000;
  while (app.proc.exitCode === null && app.proc.signalCode === null && Date.now() < deadline) {
    await new Promise((resolveWait) => setTimeout(resolveWait, 100));
  }
  if (app.proc.exitCode === null && app.proc.signalCode === null) app.proc.kill();
  await app.browser.close().catch(() => {});
}

const steps = [];
const failures = [];
function check(name, condition, detail) {
  const entry = { name, ok: Boolean(condition), detail };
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

let app = await launch();
try {
  const { page } = app;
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
  const fresh4 = { ...fresh.value, edit: 4 };
  const save4 = await ipc(page, 'sidecar_save', { image: photo, sidecar: fresh4 });
  check('same live writer chain can save edit 4', save4.ok && disk(sidecarPath).edit === 4, save4);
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
  app = await launch();
  const reopenedPage = app.page;
  const reopened = await ipc(reopenedPage, 'sidecar_load', { image: photo });
  check('reopen reads the last saved edit 7 PV1', reopened.ok && reopened.value?.edit === 7
    && reopened.value?.processVersion === 1 && validToken(reopened.value?._spkRevision), reopened);
  const save8 = await ipc(reopenedPage, 'sidecar_save', { image: photo, sidecar: { ...reopened.value, edit: 8 } });
  check('reopened fresh snapshot saves edit 8', save8.ok && disk(sidecarPath).edit === 8, save8);
  const staleRestart = { ...preRestart.value, edit: 101 };
  const rejectRestart = await ipc(reopenedPage, 'sidecar_save', { image: photo, sidecar: staleRestart });
  check('pre-restart snapshot cannot overwrite edit 8', !rejectRestart.ok && disk(sidecarPath).edit === 8, rejectRestart);

  const portraitPathReply = await ipc(reopenedPage, 'sidecar_path', { image: portrait });
  const portraitPath = portraitPathReply.value;
  const fill = { adjustments: { local: [{ id: 'clearroll-portrait-fill' }] } };
  const applyFill = await ipc(reopenedPage, 'portrait_swap', { image: portrait, expected: 'missing', next: fill });
  check('portrait_swap applies a new fill and returns its revision', applyFill.ok
    && typeof applyFill.value === 'string' && applyFill.value.length === 64, applyFill);
  const undoFill = await ipc(reopenedPage, 'portrait_swap', { image: portrait, expected: applyFill.value, next: null });
  check('portrait_swap undo removes the new sidecar', undoFill.ok && undoFill.value === 'missing'
    && !existsSync(portraitPath), undoFill);
  const reapplyFill = await ipc(reopenedPage, 'portrait_swap', { image: portrait, expected: 'missing', next: fill });
  check('portrait_swap can reapply after undo', reapplyFill.ok && typeof reapplyFill.value === 'string', reapplyFill);
  writeFileSync(portraitPath, JSON.stringify({ other: true }, null, 2));
  const rejectUndo = await ipc(reopenedPage, 'portrait_swap', { image: portrait, expected: reapplyFill.value, next: null });
  check('portrait_swap undo refuses a real external edit', !rejectUndo.ok
    && String(rejectUndo.error).includes('EXTERNAL_EDIT_CONFLICT') && disk(portraitPath).other === true, rejectUndo);
} finally {
  await closeApp(app).catch(() => {});
}

const receipt = {
  kind: 'RAW-02-D true Tauri IPC save flow',
  exe,
  commit: process.env.RAW02_COMMIT ?? null,
  syntheticOnly: true,
  workDir,
  passed: steps.filter((step) => step.ok).length,
  failed: failures.length,
  steps,
};
writeFileSync(join(outDir, 'receipt.json'), JSON.stringify(receipt, null, 2));
console.log(JSON.stringify({ receipt: join(outDir, 'receipt.json'), passed: receipt.passed, failed: receipt.failed }));
process.exit(failures.length ? 1 : 0);
