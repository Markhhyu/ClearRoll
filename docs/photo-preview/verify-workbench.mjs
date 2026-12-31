// Test the actual standalone HTML, including its CSP, offline asset and histogram.
import { strict as assert } from 'node:assert';
import { createRequire } from 'node:module';
import { mkdtempSync, writeFileSync, unlinkSync, rmdirSync } from 'node:fs';
import { join } from 'node:path';
import { tmpdir } from 'node:os';
import { pathToFileURL } from 'node:url';
import { workbench } from './build-workbench.mjs';

const { chromium } = createRequire(new URL('../../desktop/package.json',import.meta.url))('@playwright/test');
const browser=await chromium.launch({executablePath:process.env.PW_CHROMIUM,args:['--disable-gpu']});
const folder=mkdtempSync(join(tmpdir(),'p22-'));
const file=join(folder,'workbench.html');
const url=pathToFileURL(file).href;
try {
  writeFileSync(file,workbench(),{flag:'wx'});
  const p=await browser.newPage({viewport:{width:1440,height:900}});
  const errors=[];
  p.setDefaultTimeout(4000);
  p.on('request',r=>{if(r.url()!==url) errors.push(r.url().slice(0,60));});
  p.on('pageerror',e=>errors.push(e.message));
  p.on('console',m=>{if(m.type()==='error') errors.push(m.text().slice(0,200));});
  const loc=s=>p.locator(s);
  const hit=s=>loc(s).click();
  const key=k=>p.keyboard.press(k);
  const tick=()=>p.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(()=>done()))));
  const start=async()=>{
    await p.goto(url);
    await loc('#plot').waitFor();
    await tick();
  };
  const thumb=id=>'#strip [data-id="'+id+'"]';
  const field=k=>loc('#value-'+k);
  const slider=k=>loc('[data-key="'+k+'"] input[type=range]');
  const read=async(k,value)=>assert.equal(await field(k).inputValue(),value,k);
  const number=async(k,value)=>{
    await field(k).fill(value);
    await key('Enter');
    await read(k,value);
  };
  const pressed=async(id,v=true)=>assert.equal(await loc(id).getAttribute('aria-pressed'),String(v),id);
  const selected=async id=>{
    assert.equal(await loc('#strip [aria-current=true]').getAttribute('data-id'),String(id));
    assert.equal(await loc('#name').textContent(),'DSC_00'+String(id).padStart(2,'0')+'.ARW');
  };
  const focus=async s=>assert(await loc(s).evaluate(n=>n===document.activeElement),s+' should have focus');
  const undo=()=>key('Control+z');
  const plot=()=>loc('#plot').evaluate(n=>n.toDataURL());
  const filter=sel=>loc(sel).evaluate(n=>n.style.filter);

  await start();
  assert.equal(await loc('#groups input[type=range]').count(),9);
  assert(await loc('#plot').evaluate(n=>{
    const data=n.getContext('2d').getImageData(0,0,n.width,n.height).data;
    return data.some((v,i)=>i%4===3 && v>80);
  }),'histogram must contain data, not just grid lines');
  const initialPlot=await plot();
  await number('temp','5730');
  await number('output','0.33');
  await tick();
  assert((await plot())!==initialPlot);
  await field('temp').fill('9900');
  await key('Enter');
  assert.equal(await field('temp').getAttribute('aria-invalid'),'true');
  await key('Escape');
  await read('temp','5730');
  await undo();
  await read('output','0.00');
  await hit('#compare');
  const pinned=await filter('#stage .photo[data-frame="7"]');
  await hit('[data-stock="250D"]');
  await hit('#paper2393');
  await hit('#paper2393');
  await pressed('#paper2393');
  await undo();
  await pressed('#paper2383');
  await pressed('[data-stock="250D"]');
  await undo();
  await pressed('[data-stock="50D"]');
  await key('Control+Shift+z');
  await pressed('[data-stock="250D"]');
  assert.equal(await filter('#stage .photo[data-frame="7"]'),pinned);
  await hit(thumb(7));
  await number('output','0.40');
  assert.equal(await filter('#stage .pane:first-child .photo'),pinned);
  assert.equal(await loc('#refresh').isEnabled(),true);
  await hit('#refresh');
  assert((await filter('#stage .pane:first-child .photo'))!==pinned);
  await hit(thumb(5));
  await read('temp','5730');
  await read('output','0.00');
  await key('r');
  await hit('#process summary');
  await tick();
  assert(await field('print').evaluate(n=>{
    const r=n.getBoundingClientRect();
    return document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)===n;
  }),'opening a group should reveal its controls');
  await number('print','0.75');
  await hit(thumb(6));
  await read('print','0.00');
  await hit(thumb(5));
  await read('print','0.75');
  await undo();
  await read('print','0.00');
  await hit('#process summary');

  // Inspect at a point, pan without triggering a click, and retain the camera per frame.
  await start();
  const view=loc('.view').last();
  const bounds=async()=>{await tick();return view.locator('.photo').boundingBox();};
  const clickView=async()=>view.click();
  const close=(a,b,tolerance=1)=>assert(Math.abs(a-b)<tolerance,a+' vs '+b);
  const fit=await bounds();
  await clickView();
  const zoomed=await bounds();
  close(zoomed.height,fit.height*2.5);
  const x=zoomed.x+zoomed.width/2+35, y=zoomed.y+zoomed.height/2+22;
  await p.mouse.move(x,y);
  await p.mouse.wheel(0,-130);
  await p.waitForFunction(h=>document.querySelector('.view .photo').getBoundingClientRect().height>h+10,zoomed.height);
  const enlarged=await bounds();
  for(const [axis,size,pixel] of [['x','width',x],['y','height',y]]) {
    close(enlarged[axis]+(pixel-zoomed[axis])*enlarged[size]/zoomed[size],pixel,2);
  }
  await p.mouse.down();
  await p.mouse.move(x+43,y-36,{steps:4});
  await p.mouse.up();
  const panned=await bounds();
  close(panned.height,enlarged.height);
  close(panned.x,enlarged.x+43);
  close(panned.y,enlarged.y-36);
  await key('y');
  await tick();
  const before=await loc('.view').first().locator('.photo').boundingBox();
  const after=await bounds();
  close(before.y,after.y);
  close(before.height,after.height);
  await key('y');
  await hit(thumb(6));
  close((await bounds()).height,fit.height);
  await hit(thumb(5));
  assert.deepEqual(await bounds(),panned);
  await key('Control+b');
  assert(await loc('#left').isHidden());
  await key('Escape');
  assert.deepEqual(await bounds(),panned);

  // Proofs isolate the pending paper. Exposure edits remain on both previews and in history.
  await slider('output').focus();
  await key('t');
  await key('ArrowLeft');
  await pressed('#paper2383');
  await key('ArrowRight');
  await pressed('#paper2393');
  await focus('#paper2393');
  const pair=()=>loc('.view .photo').evaluateAll(nodes=>nodes.map(n=>n.style.filter));
  const unedited=await pair();
  await number('output','0.45');
  const edited=await pair();
  assert.equal(edited.length,2);
  assert(edited.every((v,i)=>v!==unedited[i]));
  await clickView();
  await key('Escape');
  await pressed('#paper2383');
  await read('output','0.45');
  await focus('[data-key=output] input[type=range]');
  assert.deepEqual(await bounds(),panned);
  await undo();
  await read('output','0.00');
  await hit('#pick');
  await pressed('#pick',false);
  await key('t');
  await number('output','0.35');
  await clickView();
  await p.keyboard.down('Enter');
  await p.keyboard.down('Enter');
  await p.keyboard.up('Enter');
  await pressed('#pick',false);
  await selected(5);
  await pressed('#paper2393');
  await undo();
  await pressed('#paper2383');
  await read('output','0.35');
  await undo();
  await read('output','0.00');
  await key('t');
  await hit(thumb(6));
  assert(await loc('#proofBar').isHidden());
  await hit(thumb(5));
  await pressed('#paper2383');
  await key('0');
  assert.deepEqual(await bounds(),fit);
  await hit('[data-stock="250D"]');
  await number('output','0.55');
  await key('t');
  await hit('#undo');
  await key('ArrowLeft');
  await key('ArrowRight');
  await focus('#paper2393');
  await key('Enter');
  await pressed('#paper2393');
  await pressed('[data-stock="250D"]');
  await read('output','0.00');
  assert(await loc('#proofBar').isHidden());

  await start();
  await hit('#picked');
  const r=await slider('output').boundingBox();
  const dragStart=async()=>{
    await p.mouse.move(r.x+r.width*.5,r.y+12);
    await p.mouse.down();
    await p.mouse.move(r.x+r.width*.76,r.y+12,{steps:4});
  };
  await dragStart();
  for(const k of ['u','ArrowRight','t','Escape']) await key(k);
  await p.mouse.up();
  await selected(5);
  await read('output','0.00');
  assert(await loc('#undo').isDisabled());
  await dragStart();
  for(const k of ['u','ArrowRight','t']) await key(k);
  await p.mouse.up();
  await selected(5);
  await pressed('#pick');
  assert(Number(await field('output').inputValue())>1);
  await undo();
  await read('output','0.00');
  assert(await loc('#undo').isDisabled());
  await hit(thumb(7));
  await read('output','0.00');
  await hit(thumb(5));
  const temp=await slider('temp').boundingBox();
  const tx=Math.round(temp.x+temp.width/2+9),ty=temp.y+12;
  await p.mouse.move(tx,ty);
  await p.mouse.down();
  await p.keyboard.down('Shift');
  await p.mouse.move(tx+30,ty,{steps:6});
  await read('temp','5730');
  await p.keyboard.up('Shift');
  await p.mouse.move(tx+31,ty);
  const coarse=Number(await field('temp').inputValue());
  assert(coarse>5745 && coarse<5760);
  await p.keyboard.down('Shift');
  await p.mouse.move(tx+32,ty);
  await p.mouse.up();
  await p.keyboard.up('Shift');
  await read('temp',String(coarse+1));
  await undo();
  await read('temp','5700');
  await p.mouse.dblclick(tx+62,ty);
  await read('temp','5500');
  await undo();
  await read('temp','5700');
  assert(await loc('#undo').isDisabled());
  await key('u');
  await selected(7);
  await key('u');
  await selected(2);
  await key('u');
  await pressed('#all');
  assert.equal(await loc('#strip .thumb').count(),9);
  assert(await loc('#picked').isDisabled());

  // Keyboard focus, edit action and delivery preview must identify the same frame.
  await start();
  for(const action of ['Enter','button']) {
    await hit(thumb(5));
    await hit('#library');
    for(let i=0;i<3;i++) await key('Tab');
    await focus('#stage [data-id="8"]');
    await selected(8);
    if (action==='Enter') await key('Enter');
    else await hit('#edit');
    await selected(8);
    assert(await loc('#left').isVisible());
  }
  await hit('#deliver');
  await hit('#many');
  assert.match(await loc('#scope').textContent(),/08/);
  assert.deepEqual(await loc('#manifest .photo').evaluateAll(a=>a.map(n=>n.dataset.frame)),['2','5','7']);
  await key('Escape');
  await hit(thumb(9));
  await p.setViewportSize({width:1100,height:680});
  await tick();
  await selected(9);
  assert(await loc(thumb(9)).evaluate(n=>{
    const r=n.getBoundingClientRect(),b=n.parentElement.getBoundingClientRect();
    return r.right<=b.right && r.left>=b.left;
  }));
  console.log('Interaction regressions passed.');

  // 4 viewports, 2 languages, 3 UI sizes and 2 themes. Test both candidate and current.
  await start();
  await p.selectOption('#ref','2');
  await hit('#compare');
  let combinations=0;
  for(const [width,height] of [[1100,680],[1280,720],[1440,900],[1920,1080]]) {
    await p.setViewportSize({width,height});
    for(const lang of ['zh-CN','en']) for(const size of ['100%','115%','130%']) for(const light of [false,true]) {
      const context=[width,height,lang,size,light].join('/');
      await hit('#settings');
      await p.selectOption('#language',lang);
      await p.selectOption('#scale',size);
      await loc('#light').setChecked(light);
      await key('Escape');
      await tick();
      const failures=await p.evaluate(()=>{
        const fail=[];
        const $=s=>document.querySelector(s);
        const box=s=>$(s).getBoundingClientRect();
        for(const s of ['body','#bar','#strip','#left .scroller','#tools','#left .railhead','#right .railhead']) {
          if ($(s).scrollWidth>$(s).clientWidth+1) fail.push('overflow '+s);
        }
        if (document.documentElement.scrollHeight>innerHeight) fail.push('page overflow');
        if (box('#left').right>box('main').left+1 || box('main').right>box('#right').left+1) fail.push('rails');
        for(const s of ['.identity','.compareButtons','.filter','#next','.brand','.album','nav']) {
          if (box(s).right>$(s).nextElementSibling.getBoundingClientRect().left+1) fail.push('overlap '+s);
        }
        for(const s of ['#trial','#stocks button[aria-pressed=true]','#paper2383','#paper2393','#value-output',
          '#value-temp','[data-key=temp] input[type=range]','#before','#compare','#focus','#fine','#plot','#strip [data-id="9"]']) {
          const r=box(s);
          if ($(s).closest('#tools') && r.bottom>box('#tools').bottom+1) fail.push('partial '+s);
          if (r.width<23.9 || r.height<23.9 || !$(s).contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))) fail.push('occluded '+s);
        }
        const flag=box('#strip [data-id="2"] .flag'),badge=box('#strip [data-id="2"] .badge');
        if (badge.right>flag.left) fail.push('badges');
        return fail;
      });
      assert.deepEqual(failures,[],context);
      const inspect=async(count,ratio)=>{
        await tick();
        const dims=await loc('#stage .photo').evaluateAll(images=>images.map(n=>{
          const b=n.getBoundingClientRect(),v=n.parentNode.getBoundingClientRect();
          return [b.width,b.height,b.x>=v.x-1 && b.y>=v.y-1 && b.right<=v.right+1 && b.bottom<=v.bottom+1];
        }));
        assert.equal(dims.length,count,context);
        for(const [w,h,inside] of dims) {
          assert(inside && w>200 && h>200,context+' clipped or tiny '+dims);
          close(w/h,ratio,.001);
        }
        return dims.map(([w,h])=>Math.round(w)+'x'+Math.round(h)).join('/');
      };
      const portrait=await inspect(1,2/3);
      await key('r');
      const comparison=await inspect(2,2/3);
      await key('t');
      await inspect(2,2/3);
      assert(await loc('#apply').isEnabled());
      await key('Escape');
      await key('r');
      await key('ArrowLeft');
      const landscape=await inspect(1,1.5);
      await key('ArrowRight');
      if(lang==='zh-CN' && size==='115%' && !light) console.log(width,height,portrait,landscape,comparison);
      combinations++;
    }
  }
  assert.equal(combinations,48);
  assert.deepEqual(errors,[]);
  console.log('48 workbench display combinations passed, standalone offline.');
} finally {
  await browser.close();
  unlinkSync(file);
  rmdirSync(folder);
}
