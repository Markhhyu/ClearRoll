// W21. Record only transitions, frame dimensions and trusted event times.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const {join} = require('node:path');
const {track} = require('./slide.cjs');
const mode = fs.readFileSync(join(__dirname,'return-mode'),'ascii');

async function observe({send}) {
    await send(mode=>{
        const b=window.__CLEARROLL_TEST__, store=window.__spk.sessionStore;
        const source=store.getState(), base=window.__gapMark;
        const now=()=>performance.now(), epoch=Date.now()-now();
        const frame=()=>{
            const f=b.getState().print;
            return f && [f.tier,f.width,f.height];
        };
        const d=window.__follow={mode,epoch,at:now(),before:frame(),status:[],moves:[],attempts:[],
            knobs:[],owners:true,history:[source.undo.length,source.redo.length]};
        window.__w20.remaining=mode.startsWith('remaining-');
        if (window.__w20.remaining && !window.__w21Mounted) throw Error('missing W21 mount');
        store.subscribe((s,p)=>{
            if(s.selection!==source.selection || s.engineSession!==source.engineSession || s.externalEditConflict)
                d.owners=false;
            if(s.savingEdits!==p.savingEdits || s.imageVersion!==p.imageVersion)
                d.status.push([now(),s.savingEdits,s.imageVersion]);
        });
        window.__gapMark=(tag,a,b)=>{
            base(tag,a,b);
            if (tag==='outcome') {
                d.outcome=now();
                d.error=!!store.getState().lastError;
            }
            if (tag==='published') d.print=frame();
            if (tag==='delay') d.delay=[now(),a,b];
            if (tag.startsWith('attempt.')) d.attempts.push([now(),tag.slice(8)]);
        };
    },mode);
}

async function edit({send,page,sleep},m) {
    const xs=m.path.slice().reverse(), y=Math.floor(m.drag.rect[2]+m.drag.rect[3]/2);
    await page.mouse.move(xs[0],y);
    // End the single-gesture temporary recorder. This is a fresh ordinary
    // product rail gesture with W19's pending-timer pause on accepted input.
    await send(async track=>{
        const d=window.__follow, rail=document.querySelector(track);
        if(!rail || !d.outcome) throw Error('not at original rail');
        window.__temporaryGesture=undefined;
        window.__draftStudy=undefined;
        const now=()=>performance.now();
        let release;
        const listener=e=>{
            const valid=e.isTrusted && e.pointerType==='mouse' && e.isPrimary && rail.contains(e.target);
            d.moves.push([e.type,e.timeStamp,now(),e.clientX,e.pointerId,e.buttons,valid]);
            if(e.type==='pointerdown' && valid) {
                release=window.__w19Pause();
                d.held=!!release;
            }
            if(e.type==='pointerup' && release) queueMicrotask(release);
        };
        for(const k of ['pointerdown','pointermove','pointerup','pointercancel'])
            window.addEventListener(k,listener,true);
        new MutationObserver(()=>d.knobs.push([now(),Number(rail.getAttribute('aria-valuenow'))]))
            .observe(rail,{attributes:true,attributeFilter:['aria-valuenow']});
        await new Promise(r=>setTimeout(r,Math.max(0,d.outcome+450-now())));
    },track);
    let when;
    for (const [i,x] of xs.entries()) {
        if (i) await sleep(Math.max(0,Math.ceil(when+16-performance.now())));
        when=performance.now();
        if(i) await page.mouse.move(x,y);
        else await page.mouse.down();
    }
    await page.mouse.up();
    const actual=await send(()=>window.__follow.moves);
    assert.equal(actual.length,xs.length+1);
    for (const [i,[name,, ,x,id,buttons,valid]] of actual.entries()) {
        const up=i===xs.length;
        assert.equal(name,up?'pointerup':i?'pointermove':'pointerdown');
        assert(valid && id===actual[0][4] && buttons===Number(!up));
        assert(Math.abs(x-xs[Math.min(i,xs.length-1)])<.001);
    }
    const end=6*(xs.at(-1)-m.drag.rect[0])/m.drag.rect[1]-3;
    assert(Math.abs(end-m.initial)>.01);
    return end;
}

async function after(ctx,m) {
    const {send,wait,shape,sleep}=ctx;
    const input=mode.endsWith('edit');
    const expected=input ? await edit(ctx,m) : m.initial;
    await wait(()=>send(()=>{
        const {moves,outcome}=window.__follow;
        const since=moves.at(-1)?.[2] ?? outcome;
        return window.__w20.events.some(([k,t])=>k==='fullOff' && t>since) &&
            !window.__spk.sessionStore.getState().savingEdits;
    }));
    await sleep(650);
    const trace=await send(async()=>{
        const d=window.__follow, b=window.__CLEARROLL_TEST__, s=window.__spk.sessionStore.getState();
        const {telemetry}=await b.getTelemetry();
        d.frames=telemetry.recentRenders.filter(x=>x.at-d.epoch>=d.at-2)
            .map(x=>[x.tier,x.width,x.height,x.status,x.at-d.epoch,x.present_ms??null]);
        d.linear=b.linearViewportState().recentLinearDraws
            .filter(x=>x.submitAt>=d.at).map(x=>[x.submitAt,x.inputMs]);
        d.final=s.sidecar.adjustments.exposure;
        d.endHistory=[s.undo.length,s.redo.length];
        d.extra=s.undo.slice(d.history[0]).map(h=>h.adjustments.exposure);
        d.settled=performance.now();
        return {follow:d,events:window.__w20.events};
    });
    fs.writeFileSync(join(__dirname,'follow.json'),JSON.stringify(trace),{flag:'wx'});
    const d=trace.follow;
    assert(d.owners && Math.abs(d.final-expected)<1e-9);
    assert.deepEqual(await shape(),[d.final,2,false]);
    // A split is a failed history endpoint. Finish the independent cold
    // file check even when the top entry describes an intermediate value.
    if(input) {
        assert(d.extra.length && d.extra[0]===m.initial && d.endHistory[1]===0);
        if (d.extra.length!==1) ctx.mark('split',{count:d.extra.length});
    } else assert.deepEqual(d.endHistory,d.history);
    assert(d.frames.some(x=>x[0]==='full' && x[3]==='presented'));
    return d;
}
module.exports={observe,after};
