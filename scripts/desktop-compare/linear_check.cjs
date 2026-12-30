// node linear_check.cjs <product node_modules> <chart.html> [screenshot]
const assert = require('node:assert/strict');
const {resolve} = require('node:path');
const {pathToFileURL} = require('node:url');
const {chromium} = require(resolve(process.argv[2],'playwright'));

async function run() {
  const browser = await chromium.launch({channel:'msedge',headless:true,args:['--disable-background-networking']});
  try {
    const page=await browser.newPage({viewport:{width:1280,height:890},offline:true});
    let errors=0, views=0;
    page.on('pageerror',()=>errors++);
    page.on('request',r=>{if(/^https?:/.test(r.url())) errors++});
    await page.goto(pathToFileURL(resolve(process.argv[3])).href);
    if(process.argv[4]) await page.screenshot({path:process.argv[4]});
    for (const mode of ['nav','drag']) {
      await page.click('#'+mode);
      const options=await page.locator('#metric option').evaluateAll(xs=>xs.map(o=>o.value));
      assert.equal(options.length, mode==='nav'?6:9);
      for (const key of options) {
        await page.selectOption('#metric',key);
        for(const k of mode==='nav'?'BC':'A'){
          if(mode==='nav') await page.selectOption('#photo',k);
          for(const [i,a] of [...'TQR'].entries()) {
            await page.selectOption('#arm',a);
            assert.equal(await page.locator('.track em').count(),72);
            const rows=await page.locator('tbody tr').evaluateAll(xs=>xs.map(x=>[...x.cells].map(c=>c.innerText)));
            const bars=await page.locator('article').nth(i).locator('.num').allTextContents();
            assert.equal(rows.length,4);
            for(const [j,r] of rows.entries()) {
              assert.equal(bars[j],r[7]);
              const t=r.slice(1,7).map(Number).sort((x,y)=>x-y);
              assert(Math.abs(Number(r[7])-(t[2]+t[3])/2)<.101);
              assert.equal(Number(r[8]),key==='inputs'?t[0]:t[5]);
            }
            assert(!/NaN|Infinity|undefined|file:|data:image/.test(await page.locator('main').innerHTML()));
            views++;
          }
        }
      }
    }
    await page.setViewportSize({width:390,height:840});
    for(const id of ['nav','drag']){
      await page.click('#'+id);
      assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    }
    assert.equal(errors,0);
    console.log('PASS',views,'views, local only, medians, worst, mobile');
  } finally {await browser.close()}
}
run().catch(e=>{ console.error(e.name,e.message.slice(0,140)); process.exitCode=1 });
