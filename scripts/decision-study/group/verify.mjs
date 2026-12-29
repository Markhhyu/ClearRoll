import assert from 'node:assert/strict';
import { constants, copyFileSync, existsSync, lstatSync, mkdirSync, mkdtempSync, writeFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { join, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { parseArgs } from 'node:util';
import { verifySync } from './sync.mjs';

const { values } = parseArgs({ options: {
  desktop: { type: 'string' }, assets: { type: 'string' }, out: { type: 'string' }, synthetic: { type: 'boolean' },
} });
assert.ok(values.out && values.desktop && !!values.assets !== !!values.synthetic,
  'Pass --desktop DIR --out FRESH_DIR and either --synthetic or --assets JPG_DIR');
const desktop = resolve(values.desktop);
const out = resolve(values.out);
const requireDesktop = createRequire(join(desktop, 'package.json'));
const { chromium } = requireDesktop('playwright');
const esbuild = requireDesktop('esbuild');
const photos = ['A', 'B', 'C'];
const papers = ['2383', '2393'];
const choices = { A: '2383', B: '2383', C: '2393' };
const files = photos.flatMap(id => papers.map(p => id.toLowerCase() + '-' + p + '.jpg'));
mkdirSync(out, { recursive: true });
for (const name of ['index.html', 'study.js', 'report.json']) assert.ok(!existsSync(join(out, name)), 'Use a fresh output directory');
if (values.assets) {
  for (const name of files) {
    const from = resolve(values.assets, name);
    assert.ok(lstatSync(from).isFile(), 'Each input must be a regular JPEG file');
    if (from !== join(out, name)) copyFileSync(from, join(out, name), constants.COPYFILE_EXCL);
  }
}
for (const name of ['index.html', 'study.js']) copyFileSync(join(import.meta.dirname, name), join(out, name), constants.COPYFILE_EXCL);
const tmp = mkdtempSync(join(out, 'runtime-'));
const env = { ...process.env };
for (const key of ['APPDATA', 'LOCALAPPDATA', 'CLEARROLL_TEST_DATA_DIR', 'WEBVIEW2_USER_DATA_FOLDER', 'TEMP', 'TMP']) {
  env[key] = join(tmp, key);
  mkdirSync(env[key]);
}

// Resolve the product code from the explicit checkout, including its real
// decoder and encoder. Bundle into this run's scratch directory only.
const bundle = join(tmp, 'projection.cjs');
esbuild.buildSync({
  stdin: {
    contents: "export { project, previewStyle } from './recipeProjection.ts'; export { newSidecar, encodeSidecar, decodeSidecar } from './sidecar.ts';",
    resolveDir: join(desktop, 'src', 'shared'),
  },
  bundle: true, format: 'cjs', platform: 'node', outfile: bundle,
});
const sync = verifySync(requireDesktop(bundle));

async function synthetic(page) {
  for (const [i, name] of files.entries()) {
    const jpeg = await page.evaluate(i => {
      const c = document.createElement('canvas');
      const n = Math.floor(i / 2);
      c.width = n === 1 ? 480 : 720;
      c.height = n === 1 ? 720 : 480;
      const ctx = c.getContext('2d');
      const g = ctx.createLinearGradient(0, 0, 0, c.height);
      g.addColorStop(0, i % 2 ? '#306477' : '#6596a6');
      g.addColorStop(1, i % 2 ? '#e8a47b' : '#f7d4a0');
      ctx.fillStyle = g;
      ctx.fillRect(0, 0, c.width, c.height);
      ctx.fillStyle = '#ffe7bf';
      ctx.beginPath();
      ctx.arc(c.width * (0.25 + 0.2 * n), c.height * 0.38, 68, 0, 2 * Math.PI);
      ctx.fill();
      ctx.fillStyle = i % 2 ? '#142936' : '#344b56';
      ctx.fillRect(0, c.height * (0.56 + n * 0.07), c.width, c.height);
      return c.toDataURL('image/jpeg').split(',')[1];
    }, i);
    writeFileSync(join(out, name), Buffer.from(jpeg, 'base64'), { flag: 'wx' });
  }
}

const browser = await chromium.launch({
  channel: existsSync(chromium.executablePath()) ? undefined : 'chrome',
  headless: true, timeout: 20000, env,
  args: ['--disable-gpu', '--disable-background-networking', '--disable-component-update',
    '--disable-sync', '--host-resolver-rules=MAP * ~NOTFOUND'],
});
try {
  const context = await browser.newContext({ offline: true, serviceWorkers: 'block', viewport: { width: 1440, height: 900 } });
  await context.route(/^https?:/i, route => route.abort('internetdisconnected'));
  const page = await context.newPage();
  page.setDefaultTimeout(4000);
  const errors = [];
  page.on('pageerror', error => errors.push(error.name));
  page.on('request', req => { if (!req.url().startsWith('file:')) errors.push('network'); });
  if (values.synthetic) await synthetic(page);
  const url = pathToFileURL(join(out, 'index.html')).href;
  const click = id => page.locator('#' + id).click();
  const phase = () => page.locator('main').getAttribute('data-phase');
  const visible = () => page.locator('main img').evaluateAll(async imgs => {
    await Promise.all(imgs.map(img => img.decode()));
    return imgs.map(img => img.getAttribute('src'));
  });
  async function start(mode) {
    await page.goto(url);
    await click(mode);
    assert.equal(await phase(), 'pick');
    assert.ok(await page.locator(mode === 'group' ? '#review' : '#next').isDisabled());
    assert.equal(await page.locator('#confirm').count(), 0);
  }

  async function path(mode, correct) {
    await start(mode);
    const steps = [];
    const seen = new Set();
    const act = async id => { await click(id); steps.push(id); };
    const serial = mode !== 'group';
    const area = [];
    for (const id of photos) {
      const images = await visible();
      images.forEach(name => seen.add(name));
      const pin = mode === 'pin' && id !== 'A';
      assert.equal(images.length, serial ? (pin ? 3 : 2) : 6);
      assert.equal(await page.locator('main button').count(), serial ? 2 : 6);
      if (pin) assert.equal(images[0], 'a-2383.jpg');
      if (!serial && id === 'A') assert.deepEqual(images, [files[0], files[2], files[4], files[1], files[3], files[5]]);
      // At the fixed viewport, measure the photo itself without letterboxing.
      // Each pair has already been checked for equal dimensions on load.
      for (const paper of papers) {
        const pixels = await page.locator('#' + id + '-' + paper + ' img').evaluate(img => {
          const r = img.getBoundingClientRect();
          if (getComputedStyle(img).objectFit !== 'contain' || r.left < 0 || r.top < 0 ||
              r.right > innerWidth || r.bottom > innerHeight || !img.naturalWidth) return 0;
          const scale = Math.min(r.width / img.naturalWidth, r.height / img.naturalHeight);
          return Math.round(img.naturalWidth * img.naturalHeight * scale ** 2);
        });
        assert.ok(pixels > 0);
        area.push(pixels);
      }
      await act(id + '-' + (correct && id === 'B' ? '2393' : choices[id]));
      if (serial && id !== 'C') await act('next');
    }
    assert.deepEqual(seen, new Set(files));
    await act('review');
    if (correct) {
      assert.deepEqual(await visible(), ['a-2383.jpg', 'b-2393.jpg', 'c-2393.jpg']);
      assert.ok(await page.locator('#confirm').isEnabled()); // a valid but unintended choice
      await act('back');
      if (serial) await act('prev');
      await act('B-2383');
      if (serial) await act('next');
      await act('review');
    }
    const expected = ['a-2383.jpg', 'b-2383.jpg', 'c-2393.jpg'];
    assert.equal(await phase(), 'review');
    assert.deepEqual(await visible(), expected);
    await act('confirm');
    assert.equal(await phase(), 'done');
    assert.equal(await page.locator('#confirm').count(), 0);
    assert.deepEqual(await visible(), expected);
    const readback = await page.locator('#summary').textContent();
    assert.equal(readback, 'A · 2383　　B · 2383　　C · 2393（例外）');
    await click('undo');
    assert.equal(await phase(), 'review');
    await click('cancel');
    assert.equal(await phase(), 'pick');
    assert.equal(await page.locator('.sample[aria-pressed=true]').count(), 0);
    assert.ok((await page.locator('#summary').textContent()).match(/待选/g)?.length === 3);
    return { mode, injectedWrongChoice: correct, steps, clicks: steps.length, readback, area };
  }

  const paths = [];
  for (const mode of ['single', 'pin', 'group']) {
    for (const correct of [false, true]) paths.push(await path(mode, correct));
  }
  const relativeArea = {};
  for (const { mode, area } of paths) {
    const pct = area.map((n, i) => 100 * n / paths[0].area[i]);
    const range = { min: Math.round(Math.min(...pct)), max: Math.round(Math.max(...pct)) };
    if (relativeArea[mode]) assert.deepEqual(range, relativeArea[mode]);
    relativeArea[mode] = range;
  }
  for (const path of paths) delete path.area;
  // Inject an unexpected row, an unknown stock, or a changed legal choice
  // between review and confirmation. No item may be silently dropped.
  const rejected = [];
  for (const extra of [{ D: '2383' }, { A: '9999' }, { B: '2393' }]) {
    await start('group');
    for (const id of photos) await click(id + '-' + choices[id]);
    await click('review');
    await page.evaluate(extra => {
      if (extra.D) Object.defineProperty(draft, 'D', { value: extra.D, enumerable: false });
      else Object.assign(draft, extra);
    }, extra);
    await click('confirm');
    assert.equal(await phase(), 'pick');
    assert.ok(await page.evaluate(() => receipt === null));
    rejected.push(extra);
  }
  if (values.synthetic) await page.screenshot({ path: join(tmp, 'group.png') });
  assert.deepEqual(errors, []);
  const report = {
    assets: values.synthetic ? 'synthetic' : 'operator-supplied', chromium: browser.version(),
    paths, relativeArea, rejected, sync,
  };
  await context.close();
  writeFileSync(join(out, 'report.json'), JSON.stringify(report, null, 2) + '\n', { flag: 'wx' });
  console.log(JSON.stringify({
    assets: report.assets, chromium: report.chromium, clicks: paths.map(p => p.clicks), relativeArea, rejected: rejected.length,
    overwritten: sync.cases.map(c => c.manualOverwrites), repeatWrites: sync.cases.map(c => c.repeatWrites),
  }));
} finally {
  await browser.close();
}
