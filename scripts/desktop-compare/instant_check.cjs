// node instant_check.cjs <product node_modules> <anonymous html> [test screenshot]
const assert = require('node:assert/strict');
const { resolve } = require('node:path');
const { pathToFileURL } = require('node:url');
const { chromium } = require(resolve(process.argv[2], 'playwright'));

async function run() {
  const browser = await chromium.launch({
    channel: 'msedge', headless: true, args: ['--disable-background-networking']
  });
  let phase = 'initial page';
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 940 }, offline: true });
    let errors = 0;
    page.on('pageerror', () => errors++);
    page.on('request', req => { if (/^https?:/i.test(req.url())) errors++; });
    const select = (id, value) => page.selectOption('#' + id, String(value));
    const count = query => page.locator(query).count();
    const table = id => page.locator('#' + id + ' tr').evaluateAll(rows =>
      rows.map(r => Array.from(r.cells).slice(1).map(c => c.textContent)));
    const clean = async () => {
      assert.equal(errors, 0);
      assert(await page.evaluate(() =>
        !/NaN|Infinity|undefined|\bnull\b|file:|data:image/i.test(document.querySelector('main').innerHTML)
        && !document.querySelector('img,video,audio,canvas,iframe,object,embed,script[src],link[href]')));
    };
    await page.goto(pathToFileURL(resolve(process.argv[3])).href);
    await clean();
    phase = 'comparison cards';
    const metrics = await page.locator('#metric option').evaluateAll(items => items.map(o => o.value));
    assert.equal(metrics.length, 16);
    for (const metric of metrics) {
      await select('metric', metric);
      assert.equal(await count('#cards button'), 3);
      assert.equal(await count('#cards .bar'), 12);
      const values = await page.locator('#cards strong').allTextContents();
      assert.equal(values.length, 12);
      assert(values.every(x => /^\d+\.\d$/.test(x)));
      assert.equal(await page.locator('#scope').isHidden(), metric.startsWith('n'));
      await clean();
    }
    await select('metric', 'early');
    for (const source of 'ABC') {
      await select('source', source);
      assert((await page.innerText('#headline')).includes(source));
      await clean();
    }
    await select('source', 'all');

    for (const arm of 'TQR') {
      await page.click('#cards [data-arm="' + arm + '"]');
      assert.equal(await page.inputValue('#arm'), arm);
      for (let b = 0; b < 6; b++) {
        await select('block', b);
        assert((await page.innerText('#caption')).endsWith('ABCCBA'[b]));
        phase = 'navigation ' + arm + b;
        for (const photo of 'BC') {
          await select('photo', photo);
          assert.equal(await count('#nav rect'), 16);
          const rows = await table('steps');
          assert.equal(rows.length, 4);
          for (const cells of rows) {
            const times = cells.map(Number);
            assert(times.every(t => Number.isFinite(t) && t >= 0));
            const [open, , , live, full, , total] = times;
            assert(open <= live && live <= full && full <= total + .1);
          }
          await clean();
        }
        for (const view of ['early', 'tail', 'all']) {
          phase = 'timeline ' + arm + b + ' ' + view;
          await select('zoom', view);
          const frames = await table('frames'), costs = await table('costs');
          assert.equal(frames.length, 4);
          assert.equal(costs.length, 4);
          const points = await page.locator('#clock .point').evaluateAll(nodes =>
            nodes.map(g => [g.dataset.policy, Number(g.dataset.i)]));
          for (const [j, policy] of [...'HPKI'].entries()) {
            const seen = points.filter(z => z[0] === policy).map(z => z[1]);
            assert(seen.every(i => Number.isInteger(i) && i >= 0 && i <= 90));
            assert(/^\d+\/91$/.test(frames[j][2]));
            if (view === 'early') {
              assert.equal(seen.length, Number(frames[j][0]));
              continue;
            }
            const terminal = seen.filter(i => i === 90).length;
            assert(terminal === 1 || ('KI'.includes(policy) && terminal === 2));
            assert.equal(seen.length, new Set(seen).size + terminal - 1);
            if (view === 'all') {
              assert.equal(new Set(seen).size, Number(frames[j][2].split('/')[0]));
              assert.equal(seen.length, costs[j].slice(2, 5).reduce((s, n) => s + Number(n), 0));
            }
          }
          await clean();
        }
      }
    }
    phase = 'hover and viewport';
    await page.locator('#clock .point circle').first().dispatchEvent('pointermove');
    assert(/输入 \d+\/91.*帧龄 .* ms/.test(await page.innerText('#tip')));
    await select('arm', 'T');
    await select('block', 0);
    await select('photo', 'B');
    await select('zoom', 'early');
    await page.evaluate(() => window.scrollTo(0, 0));
    if (process.argv[4]) await page.screenshot({ path: process.argv[4] });
    await page.setViewportSize({ width: 390, height: 840 });
    for (const mode of ['early', 'tail', 'all']) {
      await select('zoom', mode);
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      await clean();
    }
    console.log('PASS 16 metrics, 3 source filters, 54 timelines, 36 navigation charts, receipts, narrow view');
  } catch {
    throw new Error(phase);
  } finally {
    await browser.close();
  }
}
run().catch(error => {
  console.error('Offline report check failed', /^(initial page|comparison cards|navigation [TQR]\d|timeline [TQR]\d (early|tail|all)|hover and viewport)$/.test(error.message) ? error.message : 'browser startup');
  process.exitCode = 1;
});
