// node exact_check.cjs <product node_modules> <report.html> [test-screenshot.png]
const { resolve } = require('node:path');
const { pathToFileURL } = require('node:url');
const assert = require('node:assert/strict');
const { chromium } = require(resolve(process.argv[2], 'playwright'));

async function run() {
  const browser = await chromium.launch({ channel: 'msedge', headless: true,
    args: ['--disable-background-networking'] });
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 920 }, offline: true });
    const errors = [];
    page.on('pageerror', e => errors.push(e.message));
    page.on('request', req => {
      if (/^https?:/i.test(req.url())) errors.push('unexpected external request');
    });
    await page.goto(pathToFileURL(resolve(process.argv[3])).href);
    const select = (id, value) => page.selectOption('#' + id, String(value));
    const count = selector => page.locator(selector).count();
    const clean = async () => {
      assert.doesNotMatch(await page.locator('main').innerHTML(), /NaN|Infinity|undefined|\bnull\b/);
      assert.deepEqual(errors, []);
    };

    const metrics = await page.locator('#metric option').evaluateAll(opts => opts.map(o => o.value));
    assert.equal(metrics.length, 11);
    for (const metric of metrics) {
      await select('metric', metric);
      assert.equal(await count('#cards .card'), 3);
      assert.equal(await count('#cards .bar'), metric.startsWith('n') ? 9 : 12);
      for (const value of await page.locator('#cards strong').allTextContents()) {
        assert.match(value, /^\d+\.\d$/);
      }
      await clean();
    }
    await select('metric', 'release');
    for (const arm of 'TQR') {
      await page.click('#cards [data-arm="' + arm + '"]');
      assert.equal(await page.inputValue('#arm'), arm);
      for (let block = 0; block < 6; block++) {
        await select('block', block);
        for (const photo of 'BC') {
          await select('photo', photo);
          assert.equal(await count('#steps tr'), 3);
          assert.equal(await count('#nav rect'), 14);
          const stages = await page.locator('#steps tr').evaluateAll(rows =>
            rows.map(r => Array.from(r.cells).slice(1).map(c => Number(c.textContent))));
          for (const [i, times] of stages.entries()) {
            const [open, decode, first, upgrade, live, full, solve, total] = times;
            assert(times.every(Number.isFinite) && decode >= 0 && open <= first);
            assert(i === 2 ? upgrade > 0 && first < live : upgrade === 0 && first === live);
            assert(live < full && full <= total && solve >= 0);
          }
          await clean();
        }
        let fullCount;
        for (const mode of ['all', 'tail']) {
          await select('zoom', mode);
          assert.equal(await count('#frames tr'), 4);
          assert.equal(await count('#drag rect'), 4);
          const receipts = await page.locator('#drag [data-tip]').evaluateAll(points =>
            points.map(g => g.dataset.tip));
          assert.equal(await count('#drag circle'), receipts.length + (mode === 'all' ? 8 : 4));
          const cells = await page.locator('#frames td:nth-child(2)').allTextContents();
          for (const [i, policy] of [...'HLXK'].entries()) {
            assert.match(cells[i], /^\d+\/91$/);
            const shown = receipts.filter(t => t.startsWith(policy));
            const ids = shown.map(t => Number(t.match(/输入 (\d+)\/91/)[1]));
            assert(ids.length && ids.every(x => x >= 1 && x <= 91));
            assert.equal(ids.filter(x => x === 91).length, policy === 'K' ? 2 : 1);
            const unique = new Set(ids).size;
            assert.equal(ids.length, unique + (policy === 'K' ? 1 : 0));
            if (mode === 'all') assert.equal(unique, Number(cells[i].split('/')[0]));
          }
          if (mode === 'all') fullCount = receipts.length;
          else assert(receipts.length < fullCount);
          await clean();
        }
      }
    }
    await page.locator('#drag [data-tip] circle').first().dispatchEvent('pointermove');
    assert.match(await page.innerText('#tip'), /输入 \d+\/91.*帧龄 .* ms/);
    await select('arm', 'T');
    await select('block', 0);
    await select('photo', 'B');
    await page.evaluate(() => window.scrollTo(0, 0));
    if (process.argv[4]) await page.screenshot({ path: process.argv[4] });
    await page.setViewportSize({ width: 390, height: 840 });
    for (const mode of ['tail', 'all']) {
      await select('zoom', mode);
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      await clean();
    }
    if (process.argv[5]) {
      await page.setViewportSize({ width: 1280, height: 900 });
      await page.goto(pathToFileURL(resolve(process.argv[5])).href);
      for (const arm of ['T', 'Q', 'R']) {
        await page.selectOption('#arm', arm);
        for (const key of ['22', '67', '89', '90', 'B', 'C']) {
          await page.selectOption('#sample', key);
          for (const mode of ['sync', 'diff']) {
            await page.selectOption('#mode', mode);
            const tiles = page.locator('#tiles canvas');
            assert.equal(await tiles.count(), 3);
            assert.equal(await page.locator('#tiles output').count(), 3);
            await tiles.first().hover();
            assert(await tiles.evaluateAll(nodes => nodes.every(c => c.width === 320 && c.height === 240)));
          }
        }
      }
      assert.deepEqual(errors, []);
      console.log('PASS 36 readback comparisons');
    }
    console.log('PASS 11 metrics, 36 timelines, 36 navigation charts, receipt counts, tooltips, narrow view');
  } finally {
    await browser.close();
  }
}

run().catch(e => { console.error(e); process.exitCode = 1; });
