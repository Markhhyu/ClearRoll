// Smoke test the self-contained report off-line. Takes local product node_modules.
const { resolve } = require('node:path');
const { pathToFileURL } = require('node:url');
const assert = require('node:assert/strict');
const { chromium } = require(resolve(process.argv[2], 'playwright'));

async function run() {
  const browser = await chromium.launch({ channel:'msedge', headless:true,
    args:['--disable-background-networking'] });
  try {
    const page = await browser.newPage({ viewport:{width:1280,height:920}, offline:true });
    const errors = [];
    page.on('pageerror', e=>errors.push(e.message));
    await page.goto(pathToFileURL(resolve(process.argv[3])).href);
    for (const a of ['T','Q','R']) {
      await page.click('#arms button[data-id="'+a+'"]');
      assert.equal(await page.locator('article').count(),3);
      for (const t of ['nav','motion','product']) {
        assert.equal(await page.locator('#'+t+' tbody tr').count(),3);
        assert(!/undefined|NaN/.test(await page.locator('#'+t).innerText()));
      }
      for (const mode of ['frame','all']) {
        await page.selectOption('#metric',mode);
        for (let b=0;b<6;b++) {
          await page.selectOption('#block',String(b));
          const count=await page.locator('#plot circle').count();
          assert.equal(await page.locator('polyline').count(),3);
          assert(mode==='all'?count===273:count>90&&count<=273);
        }
      }
    }
    await page.locator('circle').first().dispatchEvent('click');
    assert.match(await page.innerText('#detail'),/ms/);
    for (const m of ['delta','motion','normal']) {
      await page.click('#modes button[data-id="'+m+'"]');
      await page.locator('#photo').evaluate(im=>im.decode());
      assert.equal(await page.locator('#photo').evaluate(im=>im.naturalWidth),960);
    }
    await page.selectOption('#block','0');
    await page.click('#arms button[data-id="T"]');
    await page.evaluate(()=>window.scrollTo(0,0));
    if (process.argv[4]) await page.screenshot({path:process.argv[4]});
    await page.setViewportSize({width:390,height:840});
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=390));
    assert.deepEqual(errors,[]);
    console.log('PASS 36 plots, 3 raster modes, details, tables, narrow viewport');
  } finally { await browser.close(); }
}
run().catch(e=>{ console.error(e); process.exitCode=1; });
