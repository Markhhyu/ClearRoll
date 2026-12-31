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
  const choose = layout => select('layouts',layout);
  const input = key => p.locator('[data-key='+key+'] input[type=number]');
  const contrast = (a,b) => {
    const luminance = color => color.match(/[0-9a-f]{2}/gi).map(n=>parseInt(n,16)/255)
      .map(v=>v<=.04045 ? v/12.92 : ((v+.055)/1.055)**2.4)
      .reduce((sum,c,i)=>sum+c*[.2126,.7152,.0722][i],0);
    const x=luminance(a), y=luminance(b);
    return (Math.max(x,y)+.05)/(Math.min(x,y)+.05);
  };
  const checkGeometry = async (context, docked, frames) => {
    const result = await p.evaluate(() => {
      const box = selector => document.querySelector(selector).getBoundingClientRect();
      const invalid = [];
      for (const s of ['body','#roles','#pair','#controls','#tabs','.toolbar','header','#left','#strip']) {
        const el = document.querySelector(s);
        if (el.scrollWidth>el.clientWidth+1) invalid.push(s);
      }
      if (box('#focus').right>box('aside').left || box('#next').right>box('aside').left) invalid.push('right edge');
      if (Math.max(box('#pin').right,box('#layouts').right)>box('nav').left ||
          box('nav').right>box('#undo').left) invalid.push('navigation');
      const docked = box('#left').width>0;
      if (docked) {
        for (const s of ['#stocks [aria-pressed=true]','#try','#proof2383','#proof2393']) {
          const r=box(s), panel=box('#left');
          if (!document.querySelector('#left '+s) || r.width<24 || r.height<24 ||
              r.left<panel.left || r.top<panel.top || r.right>panel.right || r.bottom>panel.bottom ||
              !document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)?.closest(s)) invalid.push(s);
        }
        if (document.querySelector('#left .param')) invalid.push('parameters on left');
      }
      if (document.querySelectorAll('#right .param').length!==9) invalid.push('parameter count');
      for (const k of ['output','temp']) for (const type of ['number','range']) {
        const field = document.querySelector('[data-key='+k+'] input[type='+type+']');
        const r = field.getBoundingClientRect(), tools = box('#tools');
        if (r.width<24 || r.height<24 || r.top<tools.top || r.bottom>tools.bottom ||
            r.left<tools.left || r.right>tools.right ||
            document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)!==field) invalid.push(k+' '+type);
      }
      const frame = box('#frames [aria-current=true]');
      if (frame.right>box('#frames').right+1 || frame.left<box('#frames').left-1) invalid.push('current');
      const sizes = Array.from(document.querySelectorAll('#stage .photo'),node=>{
        const b = node.getBoundingClientRect(), stage = box('#stage');
        if (b.width<=0 || b.height<=0 || b.left<stage.left || b.right>stage.right ||
            b.top<stage.top || b.bottom>stage.bottom) invalid.push('crop');
        if (document.elementFromPoint(b.x+b.width/2,b.y+b.height/2)!==node) invalid.push('obscured');
        return [Math.round(b.width),Math.round(b.height)];
      });
      return {
        invalid, sizes, docked:box('#left').width>0,
        ids:Array.from(document.querySelectorAll('#stage .photo'),n=>Number(n.dataset.frame)),
        fixed:['header','#strip','.toolbar'].map(s=>box(s).height).concat(box('aside').width),
      };
    });
    assert.deepEqual(result.invalid,[],context+' '+result.invalid);
    assert.equal(result.docked,docked,context);
    assert.deepEqual(result.ids,frames,context);
    result.sizes.forEach(([w,h],i)=>assert(Math.abs(w-h*(frames[i]===4 ? 1.5 : 2/3))<1.3,context));
    if (frames.length===2) assert.deepEqual(result.sizes[0],result.sizes[1]);
    return result;
  };
  let cases = 0;
  const screens = [[1100,680],[1280,720],[1440,900],[1920,1080]];
  for (const [width,height] of screens) {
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
        if (width===1100 && language==='zh-CN' && scale==='100%') {
          const [bar,track,quiet] = await p.evaluate(()=>['--bar','--track','--quiet']
            .map(s=>getComputedStyle(document.documentElement).getPropertyValue(s).trim()));
          console.log(theme,'track and secondary text on panel',contrast(bar,track),contrast(bar,quiet));
          assert(contrast(bar,track)>=3 && contrast(bar,quiet)>=4.5);
        }
        let fixed;
        for (const layout of ['A','B','C']) {
          const context = [width,height,language,scale,theme,layout].join(' ');
          const dock = layout==='A' || (layout==='C' && width>=1320);
          await choose(layout);
          const portrait = await checkGeometry(context,dock,[5]);
          await hit('compare');
          const pair = await checkGeometry(context+' compare',layout==='A',[7,5]);
          await hit('compare');
          await hit('frames [data-id="4"]');
          const landscape = await checkGeometry(context+' landscape',dock,[4]);
          const [w,h] = landscape.sizes[0];
          assert(w>h && w>400);
          fixed ??= portrait.fixed;
          for (const r of [portrait,pair,landscape]) assert.deepEqual(r.fixed,fixed);
          if (language==='zh-CN' && scale==='115%' && theme==='dark') {
            console.log(width,layout,...[portrait,landscape,pair].map(r=>r.sizes[0].join('x')));
          }
          await hit('frames [data-id="5"]');
          ++cases;
        }
      }
    }
  }
  console.log(cases,'display combinations with portrait, comparison and landscape');
  await p.setViewportSize({width:1440,height:900});
  await p.reload();
  assert.equal(await p.inputValue('#layouts'),'A');
  const focused = locator => locator.evaluate(n=>n===document.activeElement);
  const negative = input('negative');
  await negative.fill('0.75');
  await hit('frames [data-id="8"]');
  assert.equal(await read('name'),'DSC_0008.ARW');
  await hit('frames [data-id="5"]');
  assert.equal(await negative.inputValue(),'0.75');
  await negative.fill('0.30');
  await p.setViewportSize({width:1220,height:850});
  assert(await p.isVisible('#left #lab'));
  assert(await focused(negative));
  assert.equal(await negative.inputValue(),'0.30');
  await key('Escape');
  assert.equal(await negative.inputValue(),'0.75');
  await p.setViewportSize({width:1440,height:900});
  await choose('C');
  await negative.fill('0.30');
  await p.setViewportSize({width:1220,height:850});
  await p.waitForSelector('#compact #pair');
  assert(await focused(negative));
  assert.equal(await negative.inputValue(),'0.30');
  await key('Escape');
  assert.equal(await negative.inputValue(),'0.75');
  await p.setViewportSize({width:1440,height:900});
  await p.waitForSelector('#left #lab');
  const rail = p.locator('[data-key=negative] input[type=range]');
  await rail.focus();
  await key('Control+b');
  await rail.waitFor({state:'hidden'});
  await key('Control+b');
  await rail.waitFor({state:'visible'});
  assert(await focused(rail));
  await key('ArrowRight');
  assert.equal(await negative.inputValue(),'0.76');
  await hit('library');
  await key('ArrowRight');
  await key('Enter');
  assert.equal(await read('name'),'DSC_0006.ARW');
  assert(await p.isVisible('#tools'));
  await p.focus('#frames [data-id="7"]');
  await key('Tab');
  await key('p');
  assert.equal(await read('name'),'DSC_0008.ARW');
  assert.match(await p.getAttribute('#frames [data-id="8"]','aria-label'),/已入选/);
  await p.reload();
  await choose('A');
  await select('filter','picked');
  for (const cancel of [true,false]) {
    const r = await rail.boundingBox();
    const move = ratio => p.mouse.move(r.x+r.width*ratio,r.y+12,{steps:5});
    await move(.54);
    await p.mouse.down();
    await move(.76);
    await key('u');
    await key('y');
    if (cancel) await key('Escape');
    await move(.80);
    await p.mouse.up();
    assert.equal(await read('name'),'DSC_0005.ARW');
    assert.equal(await p.locator('.pane').count(),1);
    assert.equal(await p.locator('#frames .thumb').count(),3);
    if (cancel) assert.equal(await negative.inputValue(),'0.15');
    else {
      assert(Number(await negative.inputValue())>1);
      await hit('undo');
      assert.equal(await negative.inputValue(),'0.15');
    }
    assert(await p.isDisabled('#undo'));
    await hit('next');
    assert.equal(await read('name'),'DSC_0007.ARW');
    assert.equal(await negative.inputValue(),'0.00');
    assert(await p.isDisabled('#undo'));
    await hit('previous');
  }
  const enter = async (field,value) => {
    await input(field).fill(value);
    await key('Enter');
    assert.equal(await input(field).inputValue(),value);
  };
  const liveStyle = () => p.locator('[data-live] .photo').evaluate(n=>n.style.filter);
  // Film choice, proofing, and edits stay on one photo. Trial never edits parameters.
  for (const [width,height] of [[1100,680],[1440,900]]) {
    await p.setViewportSize({width,height});
    await p.reload();
    assert.equal(await p.inputValue('#layouts'),'A');
    const stock = () => p.getAttribute('#stocks [aria-pressed=true]','data-stock');
    const anchors = async () => Promise.all(['#right #value-temp','#right #value-print','#left #try']
      .map(s=>p.locator(s).boundingBox()));
    const start = await anchors();
    await enter('temp','5730');
    await hit('compare');
    const frozen = await image.evaluate(n=>n.style.filter);
    const initial = await liveStyle();
    await hit('left [data-stock="250D"]');
    assert.equal(await stock(),'250D');
    assert.notEqual(await liveStyle(),initial);
    assert.equal(await image.evaluate(n=>n.style.filter),frozen);
    assert.deepEqual(await anchors(),start);
    await p.focus('#proof2393');
    await key('Enter');
    assert(await focused(p.locator('#paper2393')));
    assert(await p.isVisible('#left #info .primary'));
    assert(await p.locator('#tools').evaluate(n=>n.inert));
    assert(await p.isDisabled('#layouts'));
    assert.equal(await p.locator('#right #value-temp:visible').count(),1);
    assert.match(await read('stage'),/250D.*2383.*250D.*2393/);
    await key('Escape');
    assert(await focused(p.locator('#proof2393')));
    assert.match(await read('print'),/2383/);
    assert.deepEqual(await anchors(),start);
    await hit('left #try');
    await hit('left #paper2393');
    await hit('left #info .primary');
    assert(await focused(p.locator('#try')));
    assert.deepEqual(await anchors(),start);
    assert.equal(await input('temp').inputValue(),'5730');
    await enter('print','0.75');
    await hit('next');
    assert.equal(await stock(),'50D');
    assert.match(await read('print'),/2383/);
    assert.equal(await input('print').inputValue(),'0.00');
    await hit('previous');
    assert.equal(await stock(),'250D');
    assert.match(await read('print'),/2393/);
    assert.equal(await input('print').inputValue(),'0.75');
    assert.equal(await image.evaluate(n=>n.style.filter),frozen);
    await hit('deliver');
    assert.match(await read('info .manifest'),/250D.*2393/);
    await key('Escape');
    await hit('undo');
    assert.equal(await input('print').inputValue(),'0.00');
    await hit('undo');
    assert.match(await read('print'),/2383/);
    assert.equal(await stock(),'250D');
    await hit('undo');
    assert.equal(await stock(),'50D');
    assert.equal(await liveStyle(),initial);
    await hit('undo');
    assert(await p.isDisabled('#undo'));
    await input('temp').focus();
    await key('t');
    assert.equal(await p.getAttribute('body','data-mode'),'edit');
    await key('Escape');
    await rail.focus();
    await key('t');
    assert(await focused(p.locator('#paper2383')));
    await key('ArrowRight');
    assert(await focused(p.locator('#paper2393')));
    await key('u');
    await key('Control+z');
    assert.equal(await read('name'),'DSC_0005.ARW');
    assert.equal(await p.getAttribute('#pick','aria-pressed'),'true');
    await key('Escape');
    assert(await focused(rail));
    assert(await p.isDisabled('#undo'));
    await key('t');
    await key('ArrowRight');
    await key('Enter');
    assert.match(await read('print'),/2393/);
    assert(await focused(rail));
    await key('Control+z');
    assert.match(await read('print'),/2383/);
    assert(await p.isDisabled('#undo'));
  }
  for (const layout of ['A','B','C']) {
    await p.reload();
    await choose(layout);
    await p.focus('#before');
    await key('y');
    await image.click({position:{x:126,y:144}});
    const before = await image.evaluate(n=>n.style.cssText);
    const knob = p.locator('[data-key=negative] input[type=range]');
    const r = await knob.boundingBox();
    await p.mouse.move(r.x+.54*r.width,r.y+12);
    await p.mouse.down();
    await p.mouse.move(r.x+.68*r.width,r.y+12,{steps:10});
    await p.mouse.up();
    const dragged = await input('negative').inputValue();
    assert(Number(dragged)>.65 && Number(dragged)<.85);
    await enter('negative','0.50');
    await key('Control+z');
    assert.equal(await input('negative').inputValue(),dragged);
    assert.equal(await p.locator('#stage .detail').count(),2);
    assert.equal(await image.evaluate(n=>n.style.cssText),before);
    await key('Control+z');
    assert.equal(await input('negative').inputValue(),'0.15');
    assert(await p.isDisabled('#undo'));
    await input('negative').fill('3');
    await key('Enter');
    assert.equal(await input('negative').getAttribute('aria-invalid'),'true');
    assert(await p.isVisible('[data-key=negative] [role=alert]'));
    await key('Escape');
    assert.equal(await input('negative').inputValue(),'0.15');
    await input('negative').fill('0.333');
    await key('Tab');
    assert.match(await read('notice'),/未更新/);
    assert(await p.isDisabled('#undo'));
    await enter('negative','0.33');
    await enter('temp','5730');
    const adjusted = await liveStyle();
    await hit('next');
    assert.equal(await p.locator('#stage .detail').count(),0);
    await hit('previous');
    assert.equal(await image.evaluate(n=>n.style.cssText),before);
    assert.equal(await liveStyle(),adjusted);
    await hit('compare');
    await hit('gray');
    await hit('focus');
    await key('Escape');
    await choose('B');
    await hit('tabs [data-group=color]');
    await hit('processTab');
    await choose('C');
    await hit('pin');
    assert(await p.isVisible('#left'));
    assert.equal(await p.getAttribute('[data-group=color]','aria-pressed'),'true');
    await hit('tabs [data-group=basic]');
    assert.equal(await input('negative').inputValue(),'0.33');
    assert.equal(await input('temp').inputValue(),'5730');
    assert.equal(await p.inputValue('#source'),'2');
    assert.equal(await p.inputValue('#ref'),'7');
    assert.equal(await read('name'),'DSC_0005.ARW');
    assert.equal(await liveStyle(),adjusted);
    await hit('proof2393');
    assert.equal(await p.getAttribute('#paper2393','aria-pressed'),'true');
    await key('Escape');
    assert.match(await read('print'),/2383/);
    await key('Control+z');
    assert.equal(await input('temp').inputValue(),'5700');
    await key('Control+z');
    assert(await p.isDisabled('#undo'));
  }
  // Measure one fixed pointer route. Synthetic input and center distances are not user timing.
  for (const [width,height] of screens) {
    await p.setViewportSize({width,height});
    const runs = new Map();
    for (const layout of ['A','B','C','C','B','A']) {
      await p.reload();
      await choose(layout);
      let x=width/2, y=height/2, clicks=0, distance=0, scroll=0;
      const go = async selector => {
        const target = p.locator(selector);
        const top = () => p.evaluate(()=>['tools','left','info'].map(id=>document.getElementById(id).scrollTop));
        const old = await top();
        await target.scrollIntoViewIfNeeded();
        (await top()).forEach((n,i)=>{scroll+=Math.abs(n-old[i]);});
        const r = await target.boundingBox();
        const cx=r.x+r.width/2, cy=r.y+r.height/2;
        distance+=Math.hypot(cx-x,cy-y);
        x=cx; y=cy;
        await p.mouse.click(x,y);
        clicks++;
      };
      const type = async (field,value) => {
        await go('[data-key='+field+'] input[type=number]');
        await key('Control+a');
        await p.keyboard.type(value);
        await key('Enter');
        assert.equal(await input(field).inputValue(),value);
      };
      await type('temp','5730');
      await go('#try');
      await go('#paper2393');
      await go('#info .primary');
      assert.equal(await p.getAttribute('[data-group=basic]','aria-pressed'),'true');
      await type('print','0.75');
      await go('#compare');
      assert.equal(await p.locator('.pane').count(),2);
      const rect = await p.locator('#compare').boundingBox();
      assert(Math.abs(x-rect.x-rect.width/2)<1,'reference button moved under the pointer');
      await go('#compare');
      assert.equal(await p.locator('.pane').count(),1);
      assert.match(await read('print'),/2393/);
      assert.equal(await input('temp').inputValue(),'5730');
      assert.equal(await input('print').inputValue(),'0.75');
      // Run the same task again. Only the trial and apply steps change to keyboard input.
      await p.reload();
      await choose(layout);
      x=width/2; y=height/2;
      const result = {clicks,px:Math.round(distance),scroll};
      clicks=distance=scroll=0;
      await type('temp','5730');
      await key('t');
      await key('ArrowRight');
      await key('Enter');
      await type('print','0.75');
      await go('#compare');
      assert.equal(await p.locator('.pane').count(),2);
      await go('#compare');
      assert.equal(await p.locator('.pane').count(),1);
      assert.equal(await read('name'),'DSC_0005.ARW');
      assert.match(await read('print'),/2393/);
      assert.equal(await input('temp').inputValue(),'5730');
      assert.equal(await input('print').inputValue(),'0.75');
      assert.equal(clicks,4);
      result.keyboard = {clicks,px:Math.round(distance),scroll};
      if (runs.has(layout)) assert.deepEqual(result,runs.get(layout));
      else runs.set(layout,result);
    }
    console.log(width,'pointer route',JSON.stringify(Object.fromEntries(runs)));
  }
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
  assert.equal(await read('name'),'DSC_0008.ARW');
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
  const bar = p.locator('[data-key=negative] input[type=range]');
  await bar.scrollIntoViewIfNeeded();
  const slider = await bar.boundingBox();
  const y = slider.y+slider.height/2;
  await p.mouse.move(slider.x+slider.width/2,y);
  await p.mouse.down();
  await p.mouse.move(slider.x+slider.width*.8,y,{steps:10});
  await p.mouse.up();
  assert(Number(await ev.inputValue())>1);
  await key('Control+z');
  assert.equal(await ev.inputValue(),'0.00');
  await key('u');
  await key('u');
  assert.equal(await p.inputValue('#filter'),'all');
  assert.match(await read('notice'),/入选已清空/);
  assert.equal(await p.locator('#frames .thumb').count(),9);
  await p.reload();
  assert.equal(await read('name'),'DSC_0005.ARW');
  assert.match(await read('print'),/2383/);
  assert.deepEqual(errors,[]);
  console.log('Passed offline UI checks. No desktop host, RAW processing or export.');
} finally {
  await browser.close();
}
