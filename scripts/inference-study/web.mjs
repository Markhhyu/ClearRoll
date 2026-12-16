import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { join, resolve } from 'node:path';
import { checkHeads, checkWeb, compareHeads, offlineVerdict, sha, start, verified } from './checks.mjs';
import { inventory } from './assets.mjs';
import { evaluate } from './page.mjs';

assert.equal(process.argv.length, 5, 'provide study directory, new output and chromium executable');
const home = resolve(process.argv[2]);
const { report, save } = start(process.argv[3], 'portrait');
const modules = join(home, 'web/node_modules');
const { chromium } = createRequire(join(home, 'web/package.json'))('playwright-core');
const pins = {
  detector: '8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4',
  vision: '64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff',
};
const weights = {
  detector: verified(join(home, 'weights/yunet.onnx'), pins.detector),
  vision: verified(join(home, 'weights/face_landmarker.task'), pins.vision),
};
const origin = 'https://localhost';
const { versions, files, assets } = inventory(modules);

const browser = await chromium.launch({
  executablePath: resolve(process.argv[4]),
  headless: true,
  timeout: 30000,
  args: ['--disable-background-networking', '--disable-component-update', '--no-first-run'],
});
Object.assign(report, { browser: browser.version(), versions, assets, weights: pins });
const refs = {},
  hashes = {};
async function run(lib, kind, disableGPU) {
  const context = await browser.newContext({ serviceWorkers: 'block', offline: true });
  const blocked = [],
    served = new Set(),
    pending = new Set();
  const table = files[lib];
  const page = await context.newPage();
  page.on('pageerror', (error) => console.error(error.message.slice(0, 320)));
  page.on('request', (req) => {
    if (new URL(req.url()).origin !== origin) pending.add(req);
  });
  await context.route('**/*', (route) => {
    const u = new URL(route.request().url());
    const name = u.pathname;
    const body =
      name === '/'
        ? '<!DOCTYPE html><link rel="icon" href="data:,">'
        : name === '/weights'
          ? weights[kind === 'vision' ? 'vision' : 'detector']
          : table.get(name);
    if (u.origin !== origin || !body || u.search || route.request().method() !== 'GET') {
      const known =
        lib.startsWith('mp-') &&
        route.request().method() === 'POST' &&
        u.origin === 'https://odml.pa.googleapis.com' &&
        name === '/v1/log';
      blocked.push(known ? 'metrics' : 'unexpected');
      pending.delete(route.request());
      console.error('blocked outbound request', lib, blocked.at(-1));
      return route.abort();
    }
    served.add(name);
    const contentType =
      name === '/'
        ? 'text/html'
        : name === '/weights'
          ? 'application/octet-stream'
          : name.endsWith('.wasm')
            ? 'application/wasm'
            : 'text/javascript';
    return route.fulfill({ body, contentType });
  });
  try {
    await page.goto(origin, { timeout: 15000 });
    const result = await page.evaluate(evaluate, { kind, disableGPU });
    await page.waitForTimeout(300); // Include asynchronous requests triggered by FaceLandmarker.close().
    assert.equal(pending.size, 0, 'unaccounted network request');
    checkWeb(result, kind, disableGPU, blocked);
    assert(served.has('/weights') && Array.from(served).some((s) => s.endsWith('.wasm')));
    if (result.ep !== 'vision') assert(served.has('/ort.' + result.ep + '.min.mjs'));
    const row = { lib, kind, disableGPU, blocked, served: [...served].sort(), ...result };
    if (kind !== 'vision') {
      for (const run of row.runs) {
        const heads = checkHeads(run.heads, result.ep);
        delete run.heads;
        refs[lib] ??= heads;
        run.vsWasm = compareHeads(refs[lib], heads);
        run.vsBaseline = compareHeads(refs['ort-base'], heads);
        run.hash = sha(
          Buffer.concat(Object.values(heads).map((a) => Buffer.from(a.buffer, a.byteOffset, a.byteLength))),
        );
        const key = lib + '/' + result.ep;
        assert.equal((hashes[key] ??= run.hash), run.hash, 'unstable heads or fallback drift');
      }
    }
    report.rows.push(row);
    save();
    console.log(
      lib,
      kind,
      disableGPU,
      row.ep,
      row.initMs,
      row.runs.map((r) => r.ms),
    );
  } finally {
    await context.close();
  }
}

try {
  save();
  for (const [kind, disable] of [
    ['wasm', false],
    ['webgpu', true],
    ['vision', false],
    ['webgpu', false],
  ]) {
    const cycle = kind === 'vision' ? ['base', 'patch', 'next'] : ['base', 'next'];
    for (const suffix of [...cycle, ...cycle]) {
      const lib = (kind === 'vision' ? 'mp-' : 'ort-') + suffix;
      const timer = setTimeout(() => {
        console.error('browser study timed out');
        void browser.close();
      }, 60000);
      try {
        await run(lib, kind, disable);
      } finally {
        clearTimeout(timer);
      }
    }
  }
  assert.equal(report.rows.length, 18);
  report.offline = offlineVerdict(report.rows);
  report.status = 'measured';
  if (report.offline === 'rejected') process.exitCode = 2;
  save();
} finally {
  await browser.close();
}
