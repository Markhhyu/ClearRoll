// W14 diagnostic only. No physical adapter, Tauri, native preview or photo.
// Real slider, canvas shaders and separate native draft process. Model host
// readiness with a timer over an already prepared small synthetic texture.
const assert = require('node:assert/strict');
const fs = require('node:fs'), path = require('node:path');
const { bundle,writer } = require('./isolated.cjs');
const { installRefresh } = require('./refresh.cjs');
const { connect } = require('./decision.cjs');
const { track } = require('./slide.cjs');
const [lab,seed,chart] = process.argv.slice(2).map(v=>fs.realpathSync(v));
const desktop = path.join(lab,'product/desktop');
const { chromium } = require(path.join(desktop,'node_modules/playwright'));
const esbuild = require(path.join(desktop,'node_modules/esbuild'));
const delay = ms => new Promise(resolve=>setTimeout(resolve,ms));
const hold = process.env.W14_DELAY_PREVIEW === '1';

async function compile() {
    const source = fs.readFileSync(path.join(desktop,'src/state/session.ts'),'utf8');
    const start = source.indexOf('export function commitLinearAdjustment(');
    const end = source.indexOf('/** Compare a proposed grade', start);
    const release = source.slice(start,end).replace('export function','function');
    assert(start > 0 && end > start && release.includes('takeRelease'));
    const result = await esbuild.build({stdin:{loader:'ts',resolveDir:desktop,contents:`
        import { WebGPURenderer } from './src/canvas/webgpuRenderer';
        import { ADJUSTMENTS_DEFAULT } from './src/shared/adjustments';
        import { GEOMETRY_DEFAULT } from './src/shared/geometry';
        window.software = async () => {
            const canvas = document.querySelector('canvas');
            const adapter = await navigator.gpu?.requestAdapter({forceFallbackAdapter:true});
            if (!adapter || !/swiftshader/i.test(JSON.stringify([
                adapter.info?.description,adapter.info?.architecture,adapter.info?.device])))
                throw Error('SwiftShader required');
            const renderer = await WebGPURenderer.create(canvas,{
                requestAdapter:async()=>adapter,
                getPreferredCanvasFormat:()=>navigator.gpu.getPreferredCanvasFormat()
            });
            if (!renderer) throw Error('renderer unavailable');
            const width = canvas.width, height = canvas.height;
            const rgb = Float32Array.from({length:width*height*3},(_,i)=>.02+.14*(Math.floor(i/3)%width)/width);
            const unit = [1,0,0,0,1,0,0,0,1];
            // Non-photometric stress input for the shader, no film or profile claims.
            const draft = await renderer.prepareLinearPreview({
                width,height,geometry:[],pixels:new Uint8Array(rgb.buffer),
                target:{display:'srgb',lightness:false,matrix:unit,toXyz:unit,toRgb:unit,
                    rows:2,columns:2,cmax:new Uint8Array(new Float32Array(4).fill(100).buffer),
                    constants:[1,1,1,1,2,40,.69,1,0,100,0,360,.8,1,1,1,1,1,100,1,1,1]}
            });
            const state = {viewport:{width,height},offset:{x:0,y:0},outSize:{width,height},
                display:GEOMETRY_DEFAULT,editingCrop:null,sourceSize:{width,height},
                adjustments:ADJUSTMENTS_DEFAULT,compare:0,split:.5,surround:.09};
            // Exercise the mounted release function itself, with a mock
            // viewport and an adapter for setAdjustments. History is simulated.
            let ready = true, linearGesture, sampleOnLinearCommit, applied = 0;
            function setAdjustments() { applied++; }
            function commitAdjustments() {}
            function resumePreviewsWhenIdle() {}
            ${release}

            const draw = ev => ready && renderer.drawLinearPreview(state,draft,
                {...ADJUSTMENTS_DEFAULT,enabled:true,exposure:ev},GEOMETRY_DEFAULT);
            window.__referenceDraw = draw;
            window.simulatedHost = {
                schedule() {
                    ready = false;
                    setTimeout(()=>{ ready = true; window.__refresh.registered(); },window.__refresh.delay());
                },
                draw(ev) {
                    if (!draw(ev)) return false;
                    linearGesture = {request:{current:()=>ready,options:{long_edge:96}}};
                    return true;
                },
                invalidate(){ready=false;},
                release(){
                    applied = 0;
                    commitLinearAdjustment(a=>a);
                    if (applied > 1) throw Error('duplicate release');
                    return applied === 1;
                }
            };
            draw(.6875);
            await draft.readPixels();
        };`}, bundle:true,write:false,platform:'browser',minify:true,
        alias:{'@shared':path.join(desktop,'src/shared')},plugins:[{name:'shader',setup(build) {
            build.onResolve({filter:/\.wgsl\?raw$/},a=>({path:path.resolve(a.resolveDir,a.path.split('?')[0])}));
        }}],loader:{'.wgsl':'text'}});
    return result.outputFiles[0].text;
}

async function run(browser,script,arm,interrupt,batch) {
    const home = fs.mkdtempSync(path.join(batch,arm+(interrupt?'-cut-':'-fit-')));
    const root = path.join(home,'app'), image = path.join(home,'reference.png');
    for (const sub of ['app/data/Sidecars','local','roaming','tmp']) fs.mkdirSync(path.join(home,sub),{recursive:true});
    fs.copyFileSync(chart,image);
    const flag = name=>fs.writeFileSync(path.join(root,name),'1',{flag:'wx'});
    flag('study');flag('storage-only');
    const context = await browser.newContext({viewport:{width:700,height:420}});
    const page = await context.newPage();
    page.setDefaultTimeout(6000);
    const errors = [];
    page.on('pageerror',e=>{errors.push(String(e));console.error(String(e));});
    let child;
    try {
        // In-memory secure origin, no network requests or user content.
        await context.route('**/*',r=>r.request().url()==='https://fixture.invalid/' ?
            r.fulfill({contentType:'text/html',body:'<style>.scrub{position:relative;margin:10px;width:64px;height:22px}</style><main id="rail"></main><canvas width="96" height="48"></canvas>'}) : r.abort());
        await page.goto('https://fixture.invalid/');
        await page.addScriptTag({content:script});
        await page.evaluate(()=>window.software());
        child = writer(home);
        const doc = JSON.parse(fs.readFileSync(seed,'utf8').replace(/^\uFEFF/,'')).A.raw;
        delete doc.source;
        doc.adjustments.exposure=.25;
        doc.geometry.quarterTurns=0;
        doc.processVersion=2;
        const init = await child.call('init',doc);
        const body = {...structuredClone(init.raw),_spkRevision:init.token};
        body.adjustments.exposure=.6875;
        assert.equal(await child.call('start'),'ready');
        assert.equal(await child.call('record',{seq:4,body}),4);
        flag('decision');
        // Hold the receipt for preview 20 so unsent moves cannot mask
        // a missing final decision by providing an equal preview.
        let release, held = false;
        const pause = new Promise(resolve=>{ release=resolve; });
        await page.exposeFunction('storage',async (action,arg)=>{
            const result = await child.call(action,arg);
            if (hold && action==='preview' && arg.change===3 && arg.tick===20) {
                assert.equal(result,20);
                held = true;
                await pause;
            }
            return result;
        });
        await page.evaluate(([d,p])=>{window.openFixture(d,p);window.__spk={sessionStore:window.fixture.store};},[body,image]);
        const rail = page.locator(track);
        await rail.waitFor();
        const r = await rail.boundingBox();
        await page.evaluate(installRefresh,{arm,test:interrupt?'zoom':'pixels'});
        await page.evaluate(connect,{track,point:'live',target:1,isolated:true});
        const drag = async reverse=>{
            const xs = Array.from({length:23},(_,i)=>8+Math.round(45*i/22));
            xs.push(56,54);
            let t = 0;
            for (const [i,x] of xs.entries()) {
                if (i) await delay(Math.max(0,Math.ceil(t+16-performance.now())));
                t = performance.now();
                await page.mouse.move(r.x+(reverse?64-x:x),r.y+10);
                if (!i) await page.mouse.down();
                if (reverse && interrupt && i===19) {
                    if (hold) {
                        for(let j=0; j<100 && !held; j++) await delay(5);
                        assert(held);
                    }
                    await page.evaluate(()=>window.simulatedHost.invalidate());
                }
            }
            await page.mouse.up();
        };
        await drag(false);
        await delay(200);
        await page.evaluate(()=>window.__decisions.undo());
        await delay(250);
        await drag(true);
        release();
        await page.evaluate(()=>window.__decisions.drain());
        const lost = interrupt && arm === 'base';
        if (!lost) await page.waitForFunction(()=>window.__decisions.snapshot().events.some(
            e=>e[0]==='frame' && e[1]===3 && e[3]==='saved'));
        const web = await page.evaluate(()=>window.__decisions.snapshot());
        const info = await page.evaluate(()=>window.__refresh.result());
        fs.writeFileSync(path.join(home,'trace.json'),JSON.stringify({r,web,info}),{flag:'wx'});
        assert.deepEqual(errors,[]);
        assert.deepEqual(web.history,[1,0,lost ? .6875 : -2.0625]);
        const edits = [['up',5],['undo',6]];
        if (!lost) edits.push(['up',7]);
        assert.deepEqual(web.edits.map(e=>[e.kind,e.seq]),edits);
        assert.equal(info.repairs.length,+(interrupt && !lost));
        if (hold) {
            assert(web.events.some(([k,n,t,v])=>k==='dropped' && n===3 && v===25));
            assert(web.events.some(([k,n,t,v])=>k==='preview' && n===3 && v===20 && t>=web.moves[1].end));
            assert(!web.events.some(([k,n,t,v])=>k==='sent' && n===3 && v>20));
        }
        const seq = lost ? 6 : 7;
        assert.deepEqual((await child.call('snapshot')).raw,init.raw);
        await child.stop(true);
        child = writer(home);
        const cold = await child.call('inspect');
        const expected = structuredClone(init.raw);
        assert.equal(cold.state,lost ? 'preview' : 'available');
        if (lost) assert(cold.tick > 0 && cold.tick <= 25 && web.visible.state === 'moving');
        if (lost && hold) assert.equal(cold.tick,20);
        expected.adjustments.exposure=lost ? web.moves[1].samples[cold.tick-1][1] : -2.0625;
        assert.deepEqual(cold.body,expected);
        assert.deepEqual((await child.call('snapshot')).raw,init.raw);
        assert.deepEqual(await child.call('restore',cold.choice),{state:'restored',seq});
        assert.deepEqual((await child.call('snapshot')).raw,expected);
        assert.deepEqual(await child.call('restore',cold.choice),{state:'empty'});
        await child.stop(false);
        child = writer(home);
        assert.deepEqual((await child.call('snapshot')).raw,expected);
        assert.deepEqual(await child.call('inspect'),{state:'empty'});
        await child.stop(false);
        const record = {arm,interrupt,hold,seq,state:cold.state,tick:cold.tick,ev:cold.body.adjustments.exposure,
            missed:web.moves[1].missing.length,draws:info.draws.filter(d=>!d.reference).length};
        fs.writeFileSync(path.join(home,'verified.json'),JSON.stringify(record),{flag:'wx'});
        console.log(JSON.stringify(record));
    } finally {child?.abort();await context.close();}
}

async function main() {
    assert(chart.endsWith('.png') && !fs.existsSync(path.join(lab,'.git')));
    const batch = fs.mkdtempSync(path.join(lab,hold?'delayed-':'software-'));
    console.log(path.basename(batch));
    const script = bundle()+';'+await compile();
    const browser = await chromium.launch({channel:'msedge',headless:true,
        args:['--use-angle=swiftshader','--enable-unsafe-webgpu','--disable-background-networking','--disable-extensions']});
    try {
        if (hold) {
            await run(browser,script,'base',true,batch);
            await run(browser,script,'eager',true,batch);
            fs.writeFileSync(path.join(batch,'complete.json'),'["base","eager"]',{flag:'wx'});
            return;
        }
        await run(browser,script,'base',false,batch);
        await run(browser,script,'eager',false,batch);
        await run(browser,script,'eager',true,batch);
        await run(browser,script,'base',true,batch);
        fs.writeFileSync(path.join(batch,'complete.json'),'[1,2,3,4]',{flag:'wx'});
    } finally { await browser.close(); }
}
main().catch(e=>{console.error(e);process.exitCode=1;});
