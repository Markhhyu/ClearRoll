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
// every failure path reaps the process tree. The receipt binds the real HEAD.
import { execFileSync, spawn, spawnSync } from 'node:child_process';
import { closeSync, existsSync, lstatSync, mkdirSync, openSync, readFileSync, writeFileSync } from 'node:fs';
import net from 'node:net';
import os from 'node:os';
import { dirname, isAbsolute, join, relative, resolve } from 'node:path';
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

const git = (gitArgs) => execFileSync('git', ['-C', repoRoot, ...gitArgs], { encoding: 'utf8' }).trim();
const commit = git(['rev-parse', 'HEAD']);
if (!/^[0-9a-f]{40}$/.test(commit)) throw new Error(`Invalid git HEAD: ${commit}`);
const workingTreeDirty = git(['status', '--porcelain']).length > 0;
if (workingTreeDirty) throw new Error('Refusing to bind a receipt to a dirty working tree; commit first.');

function pathExistsNoFollow(path) {
  try {
    lstatSync(path);
    return true;
  } catch (error) {
    if (error?.code === 'ENOENT') return false;
    throw error;
  }
}

const tempRoot = resolve(os.tmpdir(), 'cr-raw02-d');
const stamp = new Date().toISOString().replace(/[:.]/g, '-');
const outDir = resolve(opt('--out', join(tempRoot, `ipc-${stamp}`)));
const rel = relative(tempRoot, outDir);
if (!rel || rel.startsWith('..') || isAbsolute(rel)) {
  throw new Error(`Output directory must be a new child of ${tempRoot}: ${outDir}`);
}
if (pathExistsNoFollow(tempRoot)) {
  const stat = lstatSync(tempRoot);
  if (!stat.isDirectory() || stat.isSymbolicLink()) throw new Error(`Temporary root must be a real directory: ${tempRoot}`);
} else {
  mkdirSync(tempRoot);
}
if (pathExistsNoFollow(outDir)) throw new Error(`Refusing to reuse an existing output directory: ${outDir}`);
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
const instancePhoto = join(workDir, 'photos', 'instance-collision.png');
const tokenlessPhoto = join(workDir, 'photos', 'tokenless-create.png');
const legacyPhoto = join(workDir, 'photos', 'legacy-result.png');
const portrait = join(workDir, 'photos', 'portrait.png');
for (const path of [photo, oldBPhoto, sameWriterPhoto, thumbPhoto, instancePhoto, tokenlessPhoto, legacyPhoto, portrait]) {
  writeFileSync(path, PNG_1X1);
}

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
            if (hostname !== 'tauri.localhost') throw new Error(`Unexpected WebView page URL: ${url}`);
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
function must(name, reply, transform = null) {
  check(name, Boolean(reply && reply.ok), reply);
  if (!reply || !reply.ok) throw new Error(`${name} failed: ${JSON.stringify(reply)}`);
  return transform ? transform(reply.value) : reply.value;
}
function ipc(page, command, payload) {
  return page.evaluate(async ([cmd, args]) => {
    try {
      return { ok: true, value: await globalThis.__TAURI_INTERNALS__.invoke(cmd, args) };
    } catch (error) {
      return { ok: false, error: typeof error === 'string' ? error : (error?.message ?? String(error)) };
    }
  }, [command, command === 'sidecar_save' && payload && !('withToken' in payload)
    ? { ...payload, withToken: true }
    : payload]);
}
const disk = (path) => JSON.parse(readFileSync(path, 'utf8'));
const validToken = (value) => value && typeof value === 'object'
  && typeof value.key === 'string'
  && typeof value.base === 'string' && value.base.length === 64
  && Number.isSafeInteger(value.reader) && value.reader > 0
  && typeof value.instance === 'string' && /^[0-9a-f]{32}$/.test(value.instance);
const tokenFromSave = (saved) => saved && typeof saved === 'object' ? saved.token : null;

let app = null;
try {
  app = await launch('desktop-1');
  let page = app.page;

  // Prepare the instance-collision photo in the first Workspace instance.
  const instancePath = must('prep instance path', await ipc(page, 'sidecar_path', { image: instancePhoto }));
  mkdirSync(dirname(instancePath), { recursive: true });
  writeFileSync(instancePath, JSON.stringify({ edit: 1, processVersion: 1 }, null, 2));
  const oldInstanceSnap = must('prep instance old load', await ipc(page, 'sidecar_load', { image: instancePhoto }));
  const oldInstanceToken = oldInstanceSnap._spkRevision;
  check('prep instance old token is bound to reader 1', validToken(oldInstanceToken) && oldInstanceToken.reader === 1, oldInstanceToken);

  const pathReply = await ipc(page, 'sidecar_path', { image: photo });
  check('sidecar_path resolves synthetic placeholder', pathReply.ok && typeof pathReply.value === 'string', pathReply);
  if (!pathReply.ok || typeof pathReply.value !== 'string') throw new Error(`sidecar_path failed: ${JSON.stringify(pathReply)}`);
  const sidecarPath = pathReply.value;

  const missing = await ipc(page, 'sidecar_load', { image: photo });
  check('missing sidecar loads as null', missing.ok && missing.value === null, missing);

  const save1 = await ipc(page, 'sidecar_save', { image: photo, sidecar: { edit: 1, processVersion: 1 } });
  check('first save writes PV1 edit 1', save1.ok, save1);
  const a = must('load returns reader token', await ipc(page, 'sidecar_load', { image: photo }),
    (value) => {
      if (!validToken(value?._spkRevision) || value.edit !== 1 || value.processVersion !== 1) {
        throw new Error('load did not return the expected token');
      }
      return value;
    });

  const saveB = await ipc(page, 'sidecar_save', { image: photo, sidecar: { ...a, edit: 2, processVersion: 2 } });
  check('A to B PV2 save succeeds', saveB.ok, saveB);
  const b = must('B load reads PV2 edit 2 with a newer token', await ipc(page, 'sidecar_load', { image: photo }),
    (value) => {
      if (value?.edit !== 2 || value?.processVersion !== 2 || !validToken(value?._spkRevision)
        || value._spkRevision.reader <= a._spkRevision.reader) throw new Error('B load mismatch');
      return value;
    });

  const saveBack = await ipc(page, 'sidecar_save', { image: photo, sidecar: { ...b, edit: 1, processVersion: 1 } });
  check('B to A PV1 save returns to the first content', saveBack.ok, saveBack);
  const fresh = must('fresh read after A-B-A has same content and a new reader', await ipc(page, 'sidecar_load', { image: photo }),
    (value) => {
      if (value?.edit !== 1 || value?.processVersion !== 1 || !validToken(value?._spkRevision)
        || value._spkRevision.reader <= b._spkRevision.reader
        || value._spkRevision.base !== a._spkRevision.base) throw new Error('fresh read mismatch');
      return value;
    });

  const rejectA = await ipc(page, 'sidecar_save', { image: photo, sidecar: { ...a, edit: 999 } });
  check('old snapshot A is rejected after fresh read', !rejectA.ok
    && String(rejectA.error).includes('EXTERNAL_EDIT_CONFLICT'), rejectA);
  check('rejected old snapshot leaves disk at edit 1 PV1', disk(sidecarPath).edit === 1
    && disk(sidecarPath).processVersion === 1 && !('_spkRevision' in disk(sidecarPath)), disk(sidecarPath));

  const rival = must('competing reader snapshot loads before the next save', await ipc(page, 'sidecar_load', { image: photo }),
    (value) => {
      if (!validToken(value?._spkRevision) || value._spkRevision.reader <= fresh._spkRevision.reader) {
        throw new Error('rival token mismatch');
      }
      return value;
    });
  const save3 = await ipc(page, 'sidecar_save', { image: photo, sidecar: { ...fresh, edit: 3 } });
  check('fresh snapshot saves edit 3', save3.ok && disk(sidecarPath).edit === 3, save3);
  const rejectRival = await ipc(page, 'sidecar_save', { image: photo, sidecar: { ...rival, edit: 998 } });
  check('competing snapshot loaded before that save is rejected', !rejectRival.ok
    && String(rejectRival.error).includes('EXTERNAL_EDIT_CONFLICT'), rejectRival);
  check('rejected rival leaves disk at edit 3', disk(sidecarPath).edit === 3, disk(sidecarPath));
  const thumbnailRead = must('thumbnail-style background read gets a newer token without saving',
    await ipc(page, 'sidecar_load', { image: photo }),
    (value) => {
      if (value?.edit !== 3 || !validToken(value?._spkRevision)
        || value._spkRevision.reader <= fresh._spkRevision.reader) throw new Error('thumbnail read mismatch');
      return value;
    });
  const save4 = await ipc(page, 'sidecar_save', { image: photo, sidecar: { ...fresh, edit: 4 } });
  check('reading a thumbnail does not interrupt the current writer', save4.ok
    && disk(sidecarPath).edit === 4, save4);
  const beforeExternal = must('load before external edit returns edit 4 token', await ipc(page, 'sidecar_load', { image: photo }),
    (value) => {
      if (value?.edit !== 4 || !validToken(value?._spkRevision)) throw new Error('pre-external token mismatch');
      return value;
    });

  const external = { ...disk(sidecarPath), edit: 5, processVersion: 1 };
  writeFileSync(sidecarPath, JSON.stringify(external, null, 2));
  const unsavedDraft = { ...beforeExternal, edit: 6, recovered: true };
  const rejectExternal = await ipc(page, 'sidecar_save', { image: photo, sidecar: unsavedDraft });
  check('real external file edit rejects unsaved snapshot', !rejectExternal.ok
    && String(rejectExternal.error).includes('EXTERNAL_EDIT_CONFLICT'), rejectExternal);
  check('unsaved draft is still held by caller and disk stays at edit 5',
    unsavedDraft.edit === 6 && disk(sidecarPath).edit === 5, { draftEdit: unsavedDraft.edit, disk: disk(sidecarPath) });
  const afterExternal = must('fresh load after external edit returns edit 5 token', await ipc(page, 'sidecar_load', { image: photo }),
    (value) => {
      if (value?.edit !== 5 || !validToken(value?._spkRevision)) throw new Error('post-external token mismatch');
      return value;
    });
  const recoveredDraft = {
    ...afterExternal, edit: unsavedDraft.edit, processVersion: unsavedDraft.processVersion,
    recovered: unsavedDraft.recovered,
  };
  const saveRecovered = await ipc(page, 'sidecar_save', { image: photo, sidecar: recoveredDraft });
  check('retained unsaved draft is merged onto the fresh token and written back', saveRecovered.ok
    && disk(sidecarPath).edit === 6 && disk(sidecarPath).recovered === true, saveRecovered);
  const afterRecovery = must('load after recovered write returns edit 6 token', await ipc(page, 'sidecar_load', { image: photo }),
    (value) => {
      if (value?.edit !== 6 || value?.recovered !== true || !validToken(value?._spkRevision)) {
        throw new Error('recovered token mismatch');
      }
      return value;
    });
  const save7 = await ipc(page, 'sidecar_save', { image: photo, sidecar: { ...afterRecovery, edit: 7 } });
  check('fresh snapshot after external edit saves edit 7', save7.ok && disk(sidecarPath).edit === 7, save7);

  const afterSave7 = must('load after edit 7 returns token', await ipc(page, 'sidecar_load', { image: photo }),
    (value) => {
      if (value?.edit !== 7 || !validToken(value?._spkRevision)) throw new Error('edit 7 token mismatch');
      return value;
    });
  const invalidToken = { ...afterSave7, edit: 100,
    _spkRevision: { key: afterSave7._spkRevision.key, base: afterSave7._spkRevision.base } };
  const rejectToken = await ipc(page, 'sidecar_save', { image: photo, sidecar: invalidToken });
  check('legacy token without reader or instance is rejected without overwrite', !rejectToken.ok
    && String(rejectToken.error).includes('Invalid sidecar revision') && disk(sidecarPath).edit === 7, rejectToken);

  const preRestart = must('load before restart returns edit 7 token', await ipc(page, 'sidecar_load', { image: photo }),
    (value) => {
      if (value?.edit !== 7 || !validToken(value?._spkRevision)) throw new Error('pre-restart token mismatch');
      return value;
    });
  await closeApp(app);
  app = await launch('desktop-reopen');
  page = app.page;

  // D-F01: same reader number in the new Workspace instance must reject the old instance token.
  // This must be the new instance's first load so its reader number is also 1.
  const newInstanceSnap = must('prep instance new load', await ipc(page, 'sidecar_load', { image: instancePhoto }),
    (value) => {
      if (!validToken(value?._spkRevision)) throw new Error('new instance token invalid');
      return value;
    });
  const newInstanceToken = newInstanceSnap._spkRevision;
  check('same reader number collides across instances with different instance ids',
    oldInstanceToken.reader === newInstanceToken.reader && oldInstanceToken.instance !== newInstanceToken.instance,
    { old: oldInstanceToken, new: newInstanceToken });
  const oldBeforeNewSave = await ipc(page, 'sidecar_save', { image: instancePhoto, sidecar: { ...oldInstanceSnap, edit: 9 } });
  check('old instance token is rejected before the new instance saves', !oldBeforeNewSave.ok
    && String(oldBeforeNewSave.error).includes('Invalid sidecar revision')
    && disk(instancePath).edit === 1, oldBeforeNewSave);
  const newInstanceSave = await ipc(page, 'sidecar_save', { image: instancePhoto, sidecar: { ...newInstanceSnap, edit: 8 } });
  check('new instance token saves edit 8', newInstanceSave.ok && disk(instancePath).edit === 8, newInstanceSave);
  const oldAfterNewSave = await ipc(page, 'sidecar_save', { image: instancePhoto, sidecar: { ...oldInstanceSnap, edit: 9 } });
  check('old instance token is rejected after the new instance saves', !oldAfterNewSave.ok
    && String(oldAfterNewSave.error).includes('Invalid sidecar revision')
    && disk(instancePath).edit === 8, oldAfterNewSave);
  const newInstanceNext = await ipc(page, 'sidecar_save', { image: instancePhoto, sidecar: { ...newInstanceSnap, edit: 9 } });
  check('same-instance continuous autosave still works', newInstanceNext.ok && disk(instancePath).edit === 9, newInstanceNext);

  const reopened = must('reopen reads the last saved edit 7 PV1', await ipc(page, 'sidecar_load', { image: photo }),
    (value) => {
      if (value?.edit !== 7 || value?.processVersion !== 1 || !validToken(value?._spkRevision)) {
        throw new Error('reopened token mismatch');
      }
      return value;
    });
  const save8 = await ipc(page, 'sidecar_save', { image: photo, sidecar: { ...reopened, edit: 8 } });
  check('reopened fresh snapshot saves edit 8', save8.ok && disk(sidecarPath).edit === 8, save8);
  const rejectRestart = await ipc(page, 'sidecar_save', { image: photo, sidecar: { ...preRestart, edit: 101 } });
  check('pre-restart snapshot cannot overwrite edit 8', !rejectRestart.ok
    && String(rejectRestart.error).includes('Invalid sidecar revision') && disk(sidecarPath).edit === 8, rejectRestart);

  // D-F02: independent tokenless calls may only create; the returned token continues the chain.
  const tokenlessPath = must('prep tokenless path', await ipc(page, 'sidecar_path', { image: tokenlessPhoto }));
  const createdReply = await ipc(page, 'sidecar_save', { image: tokenlessPhoto, sidecar: { edit: 1, processVersion: 1 } });
  const creationToken = tokenFromSave(createdReply.value);
  check('tokenless creation returns a writer token', createdReply.ok && validToken(creationToken)
    && disk(tokenlessPath).edit === 1, createdReply);
  const tokenlessLoaded = must('prep tokenless load after creation', await ipc(page, 'sidecar_load', { image: tokenlessPhoto }));
  check('creation token base preserves the written content identity',
    creationToken.base === tokenlessLoaded._spkRevision?.base
    && creationToken.base.length === 64
    && tokenlessLoaded._spkRevision.reader > creationToken.reader,
    { creation: creationToken, loaded: tokenlessLoaded._spkRevision });
  const secondTokenless = await ipc(page, 'sidecar_save', { image: tokenlessPhoto, sidecar: { edit: 2, processVersion: 1 } });
  check('second independent tokenless call cannot overwrite', !secondTokenless.ok
    && String(secondTokenless.error).includes('EXTERNAL_EDIT_CONFLICT')
    && disk(tokenlessPath).edit === 1, secondTokenless);
  const tokenChain = await ipc(page, 'sidecar_save', {
    image: tokenlessPhoto, sidecar: { edit: 2, processVersion: 1, _spkRevision: creationToken },
  });
  check('returned creation token continues the same chain', tokenChain.ok && disk(tokenlessPath).edit === 2, tokenChain);
  const tokenChain2 = await ipc(page, 'sidecar_save', {
    image: tokenlessPhoto, sidecar: { edit: 3, processVersion: 1, _spkRevision: creationToken },
  });
  check('same creation token saves again continuously', tokenChain2.ok && disk(tokenlessPath).edit === 3, tokenChain2);
  const thirdTokenless = await ipc(page, 'sidecar_save', { image: tokenlessPhoto, sidecar: { edit: 4, processVersion: 1 } });
  check('later independent tokenless call still cannot overwrite', !thirdTokenless.ok
    && String(thirdTokenless.error).includes('EXTERNAL_EDIT_CONFLICT')
    && disk(tokenlessPath).edit === 3, thirdTokenless);

  // Legacy path-string result stays compatible for callers that do not request the token.
  const legacyPath = must('prep legacy path', await ipc(page, 'sidecar_path', { image: legacyPhoto }));
  const legacyCreate = await ipc(page, 'sidecar_save', {
    image: legacyPhoto, sidecar: { edit: 1, processVersion: 1 }, withToken: false,
  });
  check('old path-string sidecar_save result remains compatible',
    legacyCreate.ok && legacyCreate.value === legacyPath && disk(legacyPath).edit === 1, legacyCreate);
  const legacyLoaded = must('prep legacy load', await ipc(page, 'sidecar_load', { image: legacyPhoto }));
  const legacyNext = await ipc(page, 'sidecar_save', {
    image: legacyPhoto, sidecar: { ...legacyLoaded, edit: 2 }, withToken: false,
  });
  check('old caller can continue after loading the reader token',
    legacyNext.ok && legacyNext.value === legacyPath && disk(legacyPath).edit === 2, legacyNext);

  // Independent old-B counterexample across A-B-A plus an intervening save.
  const oldBPath = must('prep old-B path', await ipc(page, 'sidecar_path', { image: oldBPhoto }));
  must('prep old-B save A', await ipc(page, 'sidecar_save', { image: oldBPhoto, sidecar: { edit: 1, processVersion: 1 } }));
  const oldBa = must('prep old-B load A', await ipc(page, 'sidecar_load', { image: oldBPhoto }));
  must('prep old-B save B', await ipc(page, 'sidecar_save', { image: oldBPhoto, sidecar: { ...oldBa, edit: 2, processVersion: 2 } }));
  const oldBb = must('prep old-B load B', await ipc(page, 'sidecar_load', { image: oldBPhoto }));
  must('prep old-B save back A', await ipc(page, 'sidecar_save', { image: oldBPhoto, sidecar: { ...oldBb, edit: 1, processVersion: 1 } }));
  const oldBfresh = must('prep old-B fresh load', await ipc(page, 'sidecar_load', { image: oldBPhoto }));
  must('prep old-B intervening save 3', await ipc(page, 'sidecar_save', { image: oldBPhoto, sidecar: { ...oldBfresh, edit: 3 } }));
  const oldBstale = await ipc(page, 'sidecar_save', { image: oldBPhoto, sidecar: { ...oldBb, edit: 998 } });
  check('independent old B across A-B-A is rejected after an intervening save',
    !oldBstale.ok && String(oldBstale.error).includes('EXTERNAL_EDIT_CONFLICT'), oldBstale);
  check('readback after rejected old B shows the intervening edit 3', disk(oldBPath).edit === 3
    && disk(oldBPath).processVersion === 1, disk(oldBPath));

  // Same live-writer token with old content: retained as a documented limitation.
  const sameWriterPath = must('prep same-writer path', await ipc(page, 'sidecar_path', { image: sameWriterPhoto }));
  must('prep same-writer save A', await ipc(page, 'sidecar_save', { image: sameWriterPhoto, sidecar: { edit: 1, processVersion: 1 } }));
  const swA = must('prep same-writer load A', await ipc(page, 'sidecar_load', { image: sameWriterPhoto }));
  must('prep same-writer save B', await ipc(page, 'sidecar_save', { image: sameWriterPhoto, sidecar: { ...swA, edit: 2, processVersion: 2 } }));
  const swB = must('prep same-writer load B', await ipc(page, 'sidecar_load', { image: sameWriterPhoto }));
  must('prep same-writer save back A', await ipc(page, 'sidecar_save', { image: sameWriterPhoto, sidecar: { ...swB, edit: 1, processVersion: 1 } }));
  const swCommit = await ipc(page, 'sidecar_save', { image: sameWriterPhoto, sidecar: { ...swB, edit: 777 } });
  const swLimitation = 'Same live writer token can recommit old content over A-B-A; data-safety coverage for this case is not provided and the protocol is not extended.';
  limitations.push(swLimitation);
  check('same live writer token recommits old content (documented limitation)', swCommit.ok
    && disk(sameWriterPath).edit === 777, { accepted: swCommit.ok, disk: disk(sameWriterPath) }, swLimitation);

  // A thumbnail-style read after a save must not retire the live writer.
  const thumbPath = must('prep thumbnail path', await ipc(page, 'sidecar_path', { image: thumbPhoto }));
  must('prep thumbnail save A', await ipc(page, 'sidecar_save', { image: thumbPhoto, sidecar: { edit: 1, processVersion: 1 } }));
  const thOwner = must('prep thumbnail load owner', await ipc(page, 'sidecar_load', { image: thumbPhoto }));
  must('prep thumbnail save B', await ipc(page, 'sidecar_save', { image: thumbPhoto, sidecar: { ...thOwner, edit: 2 } }));
  const thBackground = must('prep thumbnail background load', await ipc(page, 'sidecar_load', { image: thumbPhoto }));
  const thSaveC = await ipc(page, 'sidecar_save', { image: thumbPhoto, sidecar: { ...thOwner, edit: 3 } });
  check('thumbnail read after a save does not retire the current writer', thSaveC.ok
    && disk(thumbPath).edit === 3, { thBackground, thSaveC, disk: disk(thumbPath) });

  const portraitPathReply = await ipc(page, 'sidecar_path', { image: portrait });
  check('prep portrait path', portraitPathReply.ok && typeof portraitPathReply.value === 'string', portraitPathReply);
  if (!portraitPathReply.ok || typeof portraitPathReply.value !== 'string') throw new Error('portrait path failed');
  const portraitPath = portraitPathReply.value;
  const fill = { adjustments: { local: [{ id: 'clearroll-portrait-fill' }] } };
  const applyFill = await ipc(page, 'portrait_swap', { image: portrait, expected: 'missing', next: fill });
  check('portrait_swap applies a new fill and returns its revision', applyFill.ok
    && typeof applyFill.value === 'string' && applyFill.value.length === 64, applyFill);
  if (!applyFill.ok) throw new Error('portrait fill failed');
  const undoFill = await ipc(page, 'portrait_swap', { image: portrait, expected: applyFill.value, next: null });
  check('portrait_swap undo removes the new sidecar', undoFill.ok && undoFill.value === 'missing'
    && !existsSync(portraitPath), undoFill);
  const reapplyFill = await ipc(page, 'portrait_swap', { image: portrait, expected: 'missing', next: fill });
  check('portrait_swap can reapply after undo', reapplyFill.ok && typeof reapplyFill.value === 'string', reapplyFill);
  if (!reapplyFill.ok) throw new Error('portrait reapply failed');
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
  commit,
  workingTreeDirty,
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
