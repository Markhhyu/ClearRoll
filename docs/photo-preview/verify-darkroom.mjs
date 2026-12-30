// Run from a checkout with the desktop Playwright dependency and Chromium installed.
import { strict as assert } from 'node:assert';
import { createRequire } from 'node:module';
const { chromium } = createRequire(new URL('../../desktop/package.json',import.meta.url))('@playwright/test');
const browser = await chromium.launch({ executablePath:process.env.PW_CHROMIUM, args:['--disable-gpu'] });
try {
  const p = await browser.newPage();
  p.setDefaultTimeout(4000);
  const errors = [];
  p.on('pageerror', e => errors.push(e.message));
  p.on('request', r => { if (!r.url().startsWith('file:')) errors.push(r.url()); });
  await p.goto(new URL('./darkroom.html',import.meta.url).href);
  await p.evaluate(async () => {
    const image = new Image();
    image.src='sea.jpg';
    await image.decode();
  });
  const hit = id => p.locator('#'+id).click();
  const read = id => p.locator('#'+id).textContent();
  const select = (id, value) => p.selectOption('#'+id, value);
  const key = k => p.keyboard.press(k);
  const image = p.locator('#stage .photo').first();
  const dimensions = async () => {
    const {width,height} = await image.boundingBox();
    return [Math.round(width),Math.round(height)];
  };
  let cases = 0;
  for (const [width,height] of [[1100,680],[1280,720],[1440,900],[1920,1080]]) {
    await p.setViewportSize({width,height});
    for (const language of ['zh-CN','en']) for (const scale of ['100%','115%','130%']) {
      await hit('settings');
      await select('language',language);
      await select('scale',scale);
      await key('Escape');
      for (const theme of ['dark','light']) {
        await hit('settings');
        await p.locator('#light').setChecked(theme==='light');
        await key('Escape');
        const size = await dimensions();
        if (language==='zh-CN' && scale==='115%' && theme==='dark') console.log(width,height,'portrait',size);
        await hit('compare');
        const overlap = await p.evaluate(() => {
          const box = selector => document.querySelector(selector).getBoundingClientRect();
          const invalid = ['.toolbar','#strip','#stage','#focus','#next'].filter(s=>box(s).right>box('aside').left+.5);
          for (const s of ['body','#roles','#pair','#controls','#tabs','.toolbar','header']) {
            const el = document.querySelector(s);
            if (el.scrollWidth>el.clientWidth+1) invalid.push(s);
          }
          if (box('[data-key=temp] input[type=range]').bottom>box('#note').top) invalid.push('temperature');
          return invalid;
        });
        assert.deepEqual(overlap,[],[width,height,language,scale,theme,overlap].join(' '));
        await hit('compare');
        await hit('frames [data-id="4"]');
        const [w,h] = await dimensions();
        assert(w>h && w>400);
        await hit('frames [data-id="5"]');
        ++cases;
      }
    }
  }
  console.log(cases,'display combinations with portrait, comparison and landscape');
  await p.reload();
  await p.setViewportSize({width:1100,height:680});
  await hit('library');
  await p.focus('#stage [data-id="8"]');
  await key('p');
  assert.match(await read('info'),/02.*05.*07.*08/);
  await key('u');
  await hit('stage [data-id="5"]');
  await p.focus('#stage [data-id="8"]');
  await key('ArrowRight');
  await key('Enter');
  assert.equal(await read('name'),'DSC_0009.ARW');
  await hit('library');
  await p.focus('#stage [data-id="8"]');
  await key('Enter');
  assert.equal(await read('name'),'DSC_0008.ARW');
  await hit('deliver');
  await hit('many');
  assert.match(await read('info .warning'),/08/);
  assert.deepEqual(await p.locator('.manifest .photo').evaluateAll(nodes=>nodes.map(n=>n.dataset.frame)),['2','5','7']);
  await key('Escape');
  await select('filter','picked');
  await hit('next');
  assert.equal(await read('name'),'DSC_0005.ARW');
  await p.keyboard.down('u');
  await p.keyboard.down('u');
  await p.keyboard.up('u');
  assert.equal(await p.locator('#frames .thumb').count(),2);
  assert.equal(await read('name'),'DSC_0007.ARW');
  await select('source','1');
  await select('ref','5');
  await p.focus('#hold');
  await p.keyboard.down('Space');
  assert.equal(await p.locator('.pane:visible').count(),1);
  await p.keyboard.up('Space');
  assert.equal(await p.locator('.pane:visible').count(),2);
  await hit('focus');
  await key('Escape');
  assert.equal(await p.inputValue('#source'),'1');
  assert.equal(await p.inputValue('#ref'),'5');
  assert.equal(await read('name'),'DSC_0007.ARW');
  await hit('compare');
  await hit('try');
  await hit('paper2393');
  await key('ArrowLeft');
  await key('Escape');
  assert.equal(await read('name'),'DSC_0007.ARW');
  assert.match(await read('print'),/2383/);
  assert(await p.isDisabled('#undo'));
  await hit('try');
  await hit('paper2393');
  await hit('info .primary');
  assert.match(await read('print'),/2393/);
  await hit('undo');
  assert.match(await read('print'),/2383/);
  await hit('redo');
  await hit('previous');
  assert.match(await read('print'),/2383/);
  await hit('next');
  assert.match(await read('print'),/2393/);
  await select('ref','7');
  const style = () => image.evaluate(node=>node.style.filter);
  const refStyle = await style();
  const ev = p.locator('[data-key=negative] input[type=number]');
  await ev.fill('0.75');
  await key('ArrowLeft');
  await key('Enter');
  assert.equal(await read('name'),'DSC_0007.ARW');
  assert.equal(await ev.inputValue(),'0.75');
  assert.equal(await style(),refStyle);
  assert.notEqual(await p.locator('[data-live] .photo').evaluate(n=>n.style.filter),refStyle);
  await hit('undo');
  assert.equal(await ev.inputValue(),'0.00');
  const slider = await p.locator('[data-key=negative] input[type=range]').boundingBox();
  const y = slider.y+slider.height/2;
  await p.mouse.move(slider.x+slider.width/2,y);
  await p.mouse.down();
  await p.mouse.move(slider.x+slider.width*.8,y,{steps:10});
  await p.mouse.up();
  assert(Number(await ev.inputValue())>1);
  await key('Control+z');
  assert.equal(await ev.inputValue(),'0.00');
  await p.reload();
  assert.equal(await read('name'),'DSC_0005.ARW');
  assert.match(await read('print'),/2383/);
  assert.deepEqual(errors,[]);
  console.log('Passed offline UI checks. No desktop host, RAW processing or export.');
} finally {
  await browser.close();
}
