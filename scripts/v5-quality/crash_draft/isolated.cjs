// GPU-free supplement: pinned ScrubSlider + W13 status + real Rust child.
// The parent state/history adapter is synthetic. There is no image or canvas.
const assert = require('node:assert/strict');
const fs = require('node:fs'), path = require('node:path'), {spawn} = require('node:child_process');
const { createInterface } = require('node:readline');
const { connect } = require('./decision.cjs');
const { track } = require('./slide.cjs');
const [lab, seedFile, chart] = process.argv.slice(2).map(p => fs.realpathSync(p));
const desktop = path.join(lab,'product/desktop');
const { chromium } = require(path.join(desktop,'node_modules/playwright'));
const esbuild = require(path.join(desktop,'node_modules/esbuild'));
const delay = ms => new Promise(resolve => setTimeout(resolve,ms));

function bundle() {
    const source = fs.readFileSync(path.join(desktop,'src/controls/controls.tsx'),'utf8');
    const start = source.indexOf('export interface ScrubSliderProps');
    const end = source.indexOf('export const signed',start);
    const control = source.slice(start,end);
    assert(start > 0 && end > start && control.includes('__temporaryGesture'));
    return esbuild.buildSync({ stdin: { loader:'tsx', resolveDir:desktop, contents:
        `import React, {useEffect,useState,useRef} from 'react';
         import {createRoot} from 'react-dom/client';
         import {clamp} from './src/shared/params';
         ${control}
         window.openFixture = (doc,image) => {
            let state = { engineSession:'fixture', selection:image, undo:[], redo:[], sidecar:doc, savingEdits:false };
            const subs = [];
            const stream = window.__draftStudy = { image,last:4 };
            function beginGesture() {
                state = {...state,undo:[...state.undo,state.sidecar],redo:[]};
            }
            let paint, rev=4;
            function apply(next) {
                const old = state;
                state = next;
                for (const fn of subs) fn(next,old);
                paint(next.sidecar.adjustments.exposure);
                stream.push({seq:++rev,body:next.sidecar},1,false);
            }
            window.fixture = {
                store: {getState:()=>state,subscribe:f=>subs.push(f)},
                undo() {
                    window.simulatedHost?.schedule();
                    apply({...state,sidecar:state.undo.at(-1),undo:state.undo.slice(0,-1),
                        redo:[...state.redo,state.sidecar]});
                }
            };
            function Rail() {
                const [v,update] = useState(doc.adjustments.exposure);
                paint = update;
                return <ScrubSlider label="Exposure" range={[-3,3]} snap={.25} value={v}
                    testId="adj-exposure" onBeginGesture={beginGesture} onPreview={v=>window.simulatedHost?.draw(v) ?? true}
                    onChange={()=>{throw Error("unexpected fallback")}}
                    onCommit={exposure=>{
                        if (window.simulatedHost && !window.simulatedHost.release()) return;
                        if (exposure === state.sidecar.adjustments.exposure) return;
                        const d = state.sidecar;
                        apply({...state,sidecar:{...d,adjustments:{...d.adjustments,exposure}}});
                    }} />;
            }
            createRoot(document.getElementById("rail")).render(<Rail/>);
         };` }, bundle:true,write:false,platform:'browser',minify:true,
        define:{'process.env.NODE_ENV':'"production"'} }).outputFiles[0].text;
}

function writer(home) {
    const env = { ...process.env, CLEARROLL_TEST_BRIDGE:'1', CLEARROLL_TEST_DATA_DIR:path.join(home,'app'),
        APPDATA:path.join(home,'roaming'), LOCALAPPDATA:path.join(home,'local'), TEMP:path.join(home,'tmp'),
        TMP:path.join(home,'tmp'), PATH:path.join(lab,'rust/debug')+path.delimiter+process.env.PATH };
    const err = fs.openSync(path.join(home,'native.log'),'a');
    const p = spawn(path.join(lab,'storage.exe'),['--exact','draft_probe::storage_child','--ignored','--nocapture'],
        { cwd:home,env,stdio:['pipe','pipe',err],windowsHide:true,timeout:25000 });
    fs.closeSync(err);
    const pending = [];
    const stopped = new Promise(resolve => p.once('exit', code => {
        for (const item of pending) item.reject(Error('writer exited'));
        resolve([code,p.signalCode]);
    }));
    createInterface({input:p.stdout}).on('line', line => {
        const i = line.indexOf('W13 ');
        if (i < 0) return;
        const reply = JSON.parse(line.slice(i+4));
        const next = pending.shift();
        clearTimeout(next.timer);
        if ('Ok' in reply) next.resolve(reply.Ok);
        else next.reject(Error(reply.Err));
    });
    return {
        call: (action,arg={}) => new Promise((resolve,reject) => {
            pending.push({resolve,reject,timer:setTimeout(()=>reject(Error('writer timeout')),5000)});
            p.stdin.write(JSON.stringify({action,arg})+'\n');
        }),
        async stop(kill) {
            if (kill) assert(p.kill());
            else p.stdin.end();
            const [code,signal] = await stopped;
            assert(kill ? signal || code !== 0 : code === 0);
        },
        abort() { if (p.exitCode === null && !p.signalCode) p.kill(); }
    };
}

async function scenario(browser, script, name, batch) {
    const [verb,point] = name.split('_'), plain = point === 'plain', run = verb === 'run';
    const home = fs.mkdtempSync(path.join(batch,name+'-'));
    const root = path.join(home,'app'), image = path.join(home,'reference.png');
    fs.copyFileSync(chart,image);
    for (const dir of ['app/data/Sidecars','local','roaming','tmp'])
        fs.mkdirSync(path.join(home,dir),{recursive:true});
    const flag = f => fs.writeFileSync(path.join(root,f),'1',{flag:'wx'});
    flag('storage-only');
    flag('study');
    const context = await browser.newContext({ viewport:{width:700,height:400} });
    await context.route('**/*', route => route.abort());
    const page = await context.newPage();
    page.setDefaultTimeout(5000);
    const errors = [];
    page.on('pageerror', e => errors.push(String(e)));
    let child = writer(home);
    try {
        const doc = JSON.parse(fs.readFileSync(seedFile,'utf8').replace(/^\uFEFF/,'')).A.raw;
        delete doc.source;
        doc.adjustments.exposure = .25;
        doc.geometry.quarterTurns = 0;
        doc.processVersion = 2;
        const init = await child.call('init',doc);
        const original = structuredClone(init.raw);
        const body = {...init.raw,_spkRevision:init.token};
        body.adjustments.exposure = verb === 'same' ? .75 : .6875;
        assert.equal(await child.call('start'),'ready');
        assert.equal(await child.call('record',{seq:4,body}),4);
        flag('decision');
        const target = verb === 'undo' ? 2 : 1;
        let unlock, waiting = false;
        const pause = new Promise(resolve => {unlock=resolve;});
        flag('at-'+target);
        if (point === 'locked') flag('stop-commit');
        if (point === 'fail') flag('reject-write');
        await page.exposeFunction('storage',async (action,arg) => {
            const reply = await child.call(action,arg);
            if (['next','late'].includes(point) && arg.change === target && Array.isArray(reply)) {
                waiting = true;
                await pause;
                if (point === 'late') throw Error('injected transport loss');
            }
            return reply;
        });
        await page.setContent('<style>.scrub{position:relative;margin:10px;width:64px;height:22px;background:#ddd}.knob{position:absolute;background:#123;height:22px;width:2px}</style><main id="rail"></main>');
        await page.addScriptTag({content:script});
        await page.evaluate(([body,image])=>window.openFixture(body,image),[body,image]);
        const rail = page.locator(track);
        await rail.waitFor();
        const r = await rail.boundingBox();
        await page.evaluate(connect,{track,point,target,isolated:true});
        const get = () => page.evaluate(()=>window.__decisions.snapshot());
        const seen = (n,state) => page.waitForFunction(([n,state])=>window.__decisions.snapshot()
            .events.some(e=>e[0]==='frame' && e[1]===n && e[3]===state),[n,state]);
        const undo = () => page.evaluate(()=>window.__decisions.undo());
        const calls = [];
        async function drag(reverse,cancel) {
            let last = 0;
            const pathX = Array.from({length:23},(_,i)=>8+Math.round(45*i/22));
            pathX.push(56,verb === 'same' && !reverse ? 40 : 54);
            const points = pathX.map(x => r.x+(reverse?64-x:x)), y = r.y+10;
            await page.mouse.move(points[0],y);
            for (const [i,x] of points.entries()) {
                if (i) await delay(Math.max(0,Math.ceil(last+16-performance.now())));
                last = performance.now();
                if (!i) await page.mouse.down();
                else await page.mouse.move(x,y);
            }
            if (reverse && ['same','cancel'].includes(verb) && point === 'next') {
                const live = await child.call('inspect');
                assert(live.state === 'preview' && live.seq === 4);
                assert.equal(await child.call('discard',{parent:4,change:1,kind:'cancel'}),'stale');
                assert.equal(await child.call('preview',{parent:4,change:1,tick:99,ev:1}),'stale');
                const current = await child.call('inspect');
                assert(current.state === 'preview' && current.seq === 4 && current.tick >= live.tick);
            }
            const t = performance.now();
            if (cancel) await page.keyboard.press('Escape');
            await page.mouse.up();
            calls.push(performance.now()-t);
        }
        const cut = {};
        await drag(false,verb === 'cancel');
        if (verb === 'same') {
            const after = await get();
            console.log('return to start',after.history,after.visible,after.edits.length);
            assert.deepEqual(after.history,[0,0,.75]);
            assert.equal(after.edits[0]?.kind,'cancel');
        }
        if (run) {
            await delay(100);
            await undo();
            await delay(100);
            await drag(false,true);
            await delay(100);
            await drag(true,false);
        } else {
            if (verb === 'undo') { await seen(1,'saved'); await undo(); }
            if (point === 'fail') await seen(target,'failed');
            else {
                await seen(target,'pending');
                for (let i=0;i<80 && !waiting && !fs.existsSync(path.join(root,'deciding'));i++) await delay(10);
                assert(point === 'locked' ? fs.existsSync(path.join(root,'deciding')) : waiting);
                await drag(true,false);
                if (point === 'next' || point === 'late') await seen(target+1,'saved');
                cut.t = await page.evaluate(()=>performance.now());
                if (point === 'locked') flag('release-deciding');
                else unlock();
            }
        }
        await page.evaluate(()=>window.__decisions.drain());
        const n = run ? 4 : target + Number(point !== 'fail');
        await seen(n,plain?'plain':point === 'fail'?'failed':'saved');
        const m = await get();
        const proof = {name,cut,calls,r,web:m};
        fs.writeFileSync(path.join(home,'trace.json'),JSON.stringify(proof));
        assert.deepEqual(errors,[]);
        assert.equal(m.failed,point === 'fail');
        assert.equal(m.edits.length,n);
        assert.deepEqual((await child.call('snapshot')).raw,original);
        await child.stop(true);
        child = writer(home);
        const cold = await child.call('inspect');
        assert.deepEqual((await child.call('snapshot')).raw,original);
        const expected = structuredClone(original);
        const last = point === 'fail' ? verb === 'undo' ? 1 : 0 : plain ? 0 : n;
        if (!last && !plain && cold.state === 'preview') {
            expected.adjustments.exposure = m.moves[0].samples[cold.tick-1][1];
        } else {
            expected.adjustments.exposure = last ? m.edits[last-1].history[2] : .6875;
        }
        assert.deepEqual(cold.body,expected);
        assert.equal(cold.seq,last ? m.edits[last-1].seq : 4);
        assert.deepEqual(await child.call('restore',cold.choice),{state:'restored',seq:cold.seq});
        assert.deepEqual((await child.call('snapshot')).raw,expected);
        assert.deepEqual(await child.call('restore',cold.choice),{state:'empty'});
        await child.stop(false);
        const result = {name,seq:cold.seq,ev:expected.adjustments.exposure,state:cold.state};
        fs.writeFileSync(path.join(home,'verified.json'),JSON.stringify(result));
        console.log(JSON.stringify(result));
    } finally {
        child.abort();
        await context.close();
    }
}

async function run() {
    assert(chart.endsWith('.png') && !fs.existsSync(path.join(lab,'.git')));
    const batch = fs.mkdtempSync(path.join(lab,'rail-'));
    console.log(path.basename(batch));
    const script = bundle();
    const browser = await chromium.launch({channel:'msedge',headless:true,
        args:['--disable-gpu','--disable-background-networking','--disable-extensions']});
    try {
        const order = ['same_next','up_late','up_next','cancel_next','undo_next','up_locked','up_fail','cancel_fail','undo_fail',
            'run_plain','run_live','run_live','run_plain'];
        for (const name of order) await scenario(browser,script,name,batch);
        fs.writeFileSync(path.join(batch,'complete.json'),JSON.stringify(order));
    } finally { await browser.close(); }
}
module.exports = { bundle, writer };
if (require.main === module) run().catch(e=>{console.error(e);process.exitCode=1;});
