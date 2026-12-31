// W20. Share W12's held save, actual rail, old preview reply and two sidecars.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const {join} = require('node:path');
const [policy,route] = fs.readFileSync(join(__dirname,'switch-mode'),'ascii').split('-');

async function arm({send}) {
    await send(({policy,route}) => {
        const store = window.__spk.sessionStore, source = store.getState();
        const events = [];
        const mark = window.__gapMark = (tag,gen,serial) => {
            if (!/^(held|queued|rearm|retired|downHold|park|transfer|resume|drop|fullOn|fullOff|published|outcome|active|read|receipt|cancel|go|back|select|done)$/.test(tag)) return;
            const s = store.getState();
            events.push([tag,performance.now(),gen ?? null,serial ?? null,
                s.selection === source.selection ? 'A' : s.selection === window.__target ? 'B' : '?',
                !s.engineSession ? '-' : s.engineSession === source.engineSession ? 'initial' : 'other']);
        };
        store.subscribe((s,p) => { if (s.selection !== p.selection) mark('select'); });
        window.__w19 = {};
        // W19's eager registration in both arms. The stock 450 ms delay
        // starts after a reprint and misses the 400 ms timer by design.
        window.__refresh = {delay:()=>0, registered(){}, encoded(){}, takeRelease(){}};
        window.__w20 = {
            events, fence:policy==='fence', rejectRead:route==='fail',
            async discard(write) {
                mark('cancel');
                // Keep the old preview durable during this injected cancellation wait.
                await new Promise(resolve => setTimeout(resolve,550));
                const result = await write();
                mark('receipt');
                return result;
            },
            async read() {
                mark('read');
                if (route==='readback') await new Promise(resolve => { window.__resumeRead = resolve; });
            }
        };
    },{policy,route});
    await send(require('./hold.cjs').install,'hold');
    // A fresh ordinary render provides the pending timer, without changing X.
    await send(async () => {
        await window.__w20Print();
        const start = performance.now();
        while (!window.__w20.events.some(e=>e[0]==='active') ||
               !window.__CLEARROLL_TEST__.linearViewportState().linearPreview) {
            if (performance.now()-start>350) throw Error('no viewport before deadline');
            await new Promise(r=>setTimeout(r,4));
        }
    });
}

async function depart(ctx, {other,b,old,get,metrics,settled}) {
    const {image,send,flag,probe,latest,invoke,expected,before,shape,wait,
        finish,start,open,close,snapshot,mark,page,sleep} = ctx;
    const {initial,parent,drag} = metrics;
    const [u,r] = drag.photo.prior;
    const targetB = route==='next' || (route==='back' && policy==='prior');
    const state = targetB ? [.125,0,false] : [initial,2,false];
    const a = expected(before.raw,initial,2);
    const stamp = () => fs.statSync(b.token.key,{bigint:true}).mtimeNs;
    const original = stamp(), bytes = fs.readFileSync(b.token.key);
    const readB = () => invoke('sidecar_load',{image:other,snapshot:true});
    const trace = () => send(()=>window.__w20.events);
    const has = tag => wait(async () => (await trace()).some(e=>e[0]===tag));
    const back = () => send(image => {
        window.__gapMark('back');
        window.__back = window.__CLEARROLL_TEST__.selectFrame(image);
    },image);
    await send(other => {
        window.__target = other;
        window.__gapMark('go');
        window.__leaving = window.__CLEARROLL_TEST__.selectFrame(other);
    },other);
    await has('cancel');
    if (route==='back') await back();
    await settled(initial,u,r);
    assert(await send(() => window.__sameHistory()));
    await assert.rejects(probe('restore', old.choice), /invalid or stale choice/);
    const fixed = latest();
    assert(!fixed.tick && fixed.seq===parent);
    flag('release-held');
    if (route==='readback') {
        await has('read');
        await back();
        await send(async () => { await window.__back; window.__resumeRead(); });
    }
    await send(async () => {
        await Promise.all([window.__leaving,window.__back]);
        window.__gapMark('done');
    });
    await page.mouse.move(metrics.path[0],Math.floor(drag.rect[2]+drag.rect[3]/2));
    await page.mouse.up();
    flag('release-old-preview');
    await send(() => window.__temporaryGesture.work);
    await wait(async () => !(await shape())[2]);
    await sleep(1200);
    metrics.switch = {policy,route,events:await trace(), end:await send(() => {
        const s = window.__spk.sessionStore.getState();
        return {hasEngine:!!s.engineSession, full:s.badge==='full', error:!!s.lastError,
            conflict:s.externalEditConflict, same:window.__sameHistory()};
    })};
    fs.writeFileSync(join(__dirname,'navigation.json'),JSON.stringify(metrics.switch),{flag:'wx'});
    const m = metrics.ended = await get(), g = m.photo;
    assert(!g.fault && !g.active && g.events.at(-1)[0]==='stale');
    assert.equal(g.events.filter(e=>e[0]==='discarded').length,1);
    assert.deepEqual(latest(),fixed);
    assert.deepEqual(await shape(),state);
    assert.deepEqual((await snapshot()).raw,a);
    assert.deepEqual(await readB(),b);
    if (!targetB) assert(metrics.switch.end.same);
    mark('drained',{parent,initial,stale:g.events.at(-1)[1]});
    // Force only this job's own process after the confirmed save. No close flush.
    await finish(true);
    assert.deepEqual(latest(),fixed);
    await sleep(800);
    await start();
    await open();
    assert.deepEqual((await snapshot()).raw,a);
    assert.deepEqual(await shape(),[initial,2,false]);
    assert.equal((await probe('inspect')).state,'review');
    assert.equal((await probe('restore',old.choice)).state,'review');
    await send(other => window.__CLEARROLL_TEST__.selectFrame(other),other);
    assert.deepEqual(await shape(),[.125,0,false]);
    // workspace.rs salts revision stamps per session. Across processes compare
    // the physical sidecar, source identity and whole document instead.
    const reopened = await readB();
    assert.equal(reopened.token.key,b.token.key);
    assert.deepEqual(reopened.raw,b.raw);
    await close();
    assert.equal(stamp(),original);
    assert.deepEqual(fs.readFileSync(b.token.key),bytes);
    assert.deepEqual(latest(),fixed);
    mark('cold',{a:initial,q:2,b:.125,review:true});
    return {metrics,switched:true,live:[initial]};
}
module.exports = {arm,depart};
