// W13. Only in the isolated desktop. Keep editing synchronous. A matching
// receipt can confirm its decision, never a newer edit, drag or cancellation.
const assert = require('node:assert/strict');
const { DatabaseSync } = require('node:sqlite');
const { install } = require('./stream.cjs');
const { track } = require('./slide.cjs');

function connect({ track, point, target, isolated = false }) {
    const bridge = isolated ? window.fixture : window.__CLEARROLL_TEST__;
    const store = isolated ? bridge.store : window.__spk.sessionStore;
    const s = window.__draftStudy, rail = document.querySelector(track);
    const now = () => performance.now();
    const history = () => {
        const st = store.getState();
        return [st.undo.length, st.redo.length, st.sidecar.adjustments.exposure];
    };
    const stacks = () => JSON.stringify([store.getState().undo, store.getState().redo]);
    const box = document.createElement('output');
    box.id = 'decision-status';
    box.style.cssText = 'position:fixed;left:12px;bottom:28px;background:#111;color:#fff;z-index:2147483647;padding:8px';
    document.body.appendChild(box);
    const labels = { moving: '临时预览', pending: '登记中', saved: '可恢复', canceled: '取消已登记',
        failed: '未确认，请勿退出', plain: '未登记' };
    const events = [], moves = [], edits = [], changes = [];
    const log = (kind, n, extra=null) => events.push([kind,n,now(),extra]);
    let issued = 0, confirmed = 0, visible, active, kind, failed = false, owner, input;
    const jobs = new Map(), previews = [];
    const indicate = (state, n) => {
        const current = visible = { state, n };
        box.textContent = labels[state]+' · '+n;
        log('label',n,state);
        requestAnimationFrame(() => requestAnimationFrame(() => {
            if (current !== visible) return;
            const r = box.getBoundingClientRect();
            if (r.width && r.height && document.elementFromPoint(r.x+3, r.y+3) === box)
                log('frame',n,state);
        }));
    };
    const valid = () => store.getState().selection === s.image && !store.getState().externalEditConflict;
    const fail = n => {
        // A later matching receipt proves the earlier ordinal was consumed.
        if (confirmed >= n) return log('superseded-error',n);
        failed = true;
        log('error',n);
        indicate('failed',Math.max(n,issued));
    };
    const native = (action, arg) => isolated ? window.storage(action, arg) : window.__TAURI_INTERNALS__.invoke('crash_draft',
        { image: s.image, action, arg });
    // The first IPC may still be in transit. Retry only an explicit not-yet-
    // eligible response and only after the predecessor finishes successfully.
    const write = async (action, arg) => {
        let result = await native(action,arg);
        if (result === 'waiting') {
            log('wait',arg.change);
            await jobs.get(arg.change-1);
            if (failed || !valid()) throw Error('predecessor');
            result = await native(action,arg);
        }
        return result;
    };
    async function preview(g) {
        g.busy = true;
        try {
            while (g.next && !failed) {
                const data = g.next;
                g.next = null;
                log('sent',g.n,data.tick);
                const receipt = await write('preview',data);
                if (receipt === 'stale' && g !== active) log('obsolete',g.n,data.tick);
                else if (receipt === data.tick) log('preview',g.n,data.tick);
                else throw Error('wrong preview');
            }
        } catch { fail(g.n); }
        finally { g.busy = false; }
    }
    function decide(action, item) {
        if (failed || !valid() || !kind) throw Error('invalid decision');
        const n = ++issued, parent = s.last;
        const seq = item?.seq ?? parent;
        if (item && seq !== parent+1) throw Error('missing capture');
        const entry = { n, parent, seq, kind, t: now(), input, history: history() };
        edits.push(entry);
        const data = { ...item, change: n, parent, kind };
        kind = undefined;
        s.last = seq;
        if (point === 'plain') return indicate('plain', n);
        indicate('pending',n);
        if (point === 'send' && n === target) return log('paused',n);
        const job = (async () => {
            try {
                log('submit',n);
                const receipt = await write(action, data);
                if (!valid() || JSON.stringify(receipt) !== JSON.stringify([n,entry.kind,seq]))
                    throw Error('wrong receipt');
                confirmed = Math.max(confirmed,n);
                log('receipt',n,receipt);
                if (n === issued && !active && !failed) {
                    indicate(entry.kind === 'cancel' ? 'canceled' : 'saved',n);
                } else log('ignored',n);
            } catch { fail(n); }
        })();
        jobs.set(n,job);
    }
    s.push = (item, key, conflict) => {
        const binding = JSON.stringify([item.body._spkRevision,key]);
        owner ??= binding;
        if (!item.body._spkRevision || owner !== binding || conflict) throw Error('stale owner');
        decide('record',item);
    };
    function end(outcome) {
        const g = active;
        active = null;
        if (g.next) log('dropped',g.n,g.next.tick);
        g.next = null;
        const m = g.m;
        m.end = now();
        m.draws = isolated ? null : bridge.linearViewportState().linearDrawCount - g.base;
        m.outcome = outcome;
        m.sameHistory = stacks() === g.before;
        kind = outcome;
        return g;
    }
    window.__temporaryGesture = {
        begin(value, push, reset) {
            if (active || failed || !valid() || kind) throw Error('unexpected start');
            const state = isolated ? null : bridge.linearViewportState(), st = store.getState();
            const m = { n: issued+1, value, samples: [], missing: [], start: now(), fit: isolated ? null : st.view.fit,
                pv: st.sidecar.processVersion, ready: isolated ? null : !!state.linearPreview, history: history() };
            window.__refresh?.begin();
            moves.push(m);
            active = { n: m.n, push, reset, m, before: stacks(), base: state?.linearDrawCount };
            indicate('moving', m.n);
        },
        preview(ev) {
            const g = active, tick = g.m.samples.push([now(),ev]);
            if (point === 'plain') return;
            if (!valid() || failed) throw Error('preview owner');
            if (g.next) log('replace',g.n,g.next.tick);
            g.next = { tick, ev, change: g.n, parent: s.last };
            if (!g.busy) previews.push(preview(g));
        },
        withoutFrame(ev) {
            active.m.missing.push(active.m.samples.length+1);
            this.preview(ev);
        },
        abandon(reason) {
            if (!active) return jobs.get(issued);
            if (!['escape','same','switch','pointercancel'].includes(reason)) throw Error('unexpected abort');
            if (reason === 'switch' || reason === 'pointercancel') input = now();
            const g = end('cancel');
            if (reason !== 'same') g.reset();
            if (stacks() !== g.before) throw Error('cancel changed history');
            decide('discard');
            if (reason === 'switch') return jobs.get(issued)?.then(() => {
                if (failed) throw Error('unconfirmed switch');
            });
        },
        finish(value) {
            if (value === active.m.value) return this.abandon('same');
            const g = end('up');
            const guarded = window.__refresh?.armRelease();
            g.push();
            if (guarded) return false;
            // When no linear gesture was armed, apply the final edit once.
            return g.m.missing.length === g.m.samples.length;
        }
    };
    const pointer = [], knob = [], frames = [];
    for (const type of ['pointerdown','pointermove','pointerup','pointercancel']) {
        window.addEventListener(type, e => {
            if (!e.buttons && type !== 'pointerup') return;
            if (type === 'pointerup' && !active) return;
            pointer.push([type,e.clientX,e.timeStamp,now(),e.pointerId,e.buttons,
                e.isTrusted && e.pointerType === 'mouse' && e.isPrimary && rail.contains(e.target)
                && !e.ctrlKey && !e.shiftKey && !e.altKey && !e.metaKey]);
            if (type === 'pointerup') input = e.timeStamp;
        }, true);
    }
    window.addEventListener('keydown', e => {
        if (active && e.key === 'Escape') {
            if (!e.isTrusted) throw Error('untrusted escape');
            e.stopImmediatePropagation();
            e.preventDefault();
            input = e.timeStamp;
            window.__temporaryGesture.abandon('escape');
        }
    }, true);
    new MutationObserver(() => knob.push([now(),+rail.getAttribute('aria-valuenow')]))
        .observe(rail,{ attributes:true, attributeFilter:['aria-valuenow'] });
    store.subscribe((a,b) => {
        const v = a.sidecar.adjustments.exposure;
        if (v !== b.sidecar.adjustments.exposure) changes.push([now(),v]);
    });
    function frame() {
        frames.push(now());
        requestAnimationFrame(frame);
    }
    frame();
    window.__decisions = {
        undo() {
            kind = 'undo';
            input = now();
            window.__refresh?.undo();
            bridge.undo();
        },
        async drain() {
            await Promise.all([...jobs.values(), ...previews]);
            log('drain',issued);
        },
        snapshot: () => ({events, moves, edits, pointer, knob, frames, changes, visible,
            label: box.textContent, failed, history: history(), saving: store.getState().savingEdits})
    };
}

// An independent reader sees the WAL before killing the desktop, including when
// the writer is parked inside its transaction. Never infer visibility from a label.
function read(dbPath, verify) {
    const db = new DatabaseSync(dbPath,{readOnly:true});
    try {
        db.exec('BEGIN');
        const row = db.prepare('SELECT * FROM slot').get();
        const {n,kind} = db.prepare('SELECT * FROM decision').get();
        const temp = db.prepare('SELECT * FROM gesture').get();
        const {ev} = verify({...row,body:JSON.parse(row.body)}, (_,v,q) => assert.equal(q,2));
        if (temp) assert.equal(temp.parent,row.seq);
        return { n,kind,seq:row.seq,ev,tick:temp?.tick ?? 0 };
    } finally { db.close(); }
}

async function trial(ctx) {
    let { page } = ctx;
    const { mode, send, image, flag, sign, latest, verify, sleep, mark, wait, finish, dbPath, probe } = ctx;
    const [study, arm, test] = mode.split('_');
    const refresh = study === 'refresh';
    const [action, point] = refresh ? ['run','live'] : [arm,test];
    const invalidate = refresh && test === 'zoom';
    const lost = invalidate && arm === 'base';
    const endDecision = lost ? 2 : refresh && test !== 'cancel' ? 3 : 4;
    const target = action === 'undo' ? 2 : 1, run = action === 'run';
    const again = ['next','locked'].includes(point);
    const fault = !run && !again;
    const get = () => send(() => window.__decisions.snapshot());
    const label = async (n, state) => {
        await page.waitForFunction(([n,state]) => {
            const a = window.__decisions.snapshot();
            return a.visible.n === n && a.visible.state === state &&
                a.events.some(e => e[0] === 'frame' && e[1] === n && e[3] === state);
        }, [n,state], {timeout:2500});
        assert(await page.locator('#decision-status').isVisible());
    };
    await send(install,{ image, policy:'merge', ack:latest().seq });
    const raceFile = require('node:path').join(__dirname,'race');
    const race = require('node:fs').existsSync(raceFile) && require('node:fs').readFileSync(raceFile,'ascii');
    if (race) await send(() => window.__CLEARROLL_TEST__.setSettings({previewLongEdge:1080}));
    await send(async () => {
        const b = window.__CLEARROLL_TEST__, s = window.__draftStudy;
        b.setGeometry({quarterTurns:2});
        await s.tail;
        b.setAdjustments({exposure:.6875});
        await s.tail;
        if (s.failed || s.depth || s.ack !== 4 || s.last !== 4) throw Error('setup');
    });
    await sleep(1100);
    verify(latest(),(seq,ev,q) => assert.deepEqual([seq,ev,q],[4,.6875,2]));
    flag('decision');
    flag('at-'+target);
    if (fault) flag('hold-preview');
    if (point === 'commit' || point === 'locked') flag('stop-commit');
    if (point === 'reply' || point === 'next') flag('stop-reply');
    if (point === 'fail') flag('reject-write');

    const rect = await page.locator(track).boundingBox();
    assert(rect && rect.width >= 32);
    const span = Math.min(48,Math.floor(rect.width)-6), x = Math.round(rect.x+(rect.width-span)/2);
    const y = Math.floor(rect.y+rect.height/2);
    const path = Array.from({length:23}, (_,i) => x+Math.round(i*(span-3)/22));
    path.push(x+span, x+span-2);
    const metrics = { mode, rect, calls:[] };
    if (refresh) await send(require('./refresh.cjs').installRefresh,{arm,test});
    const gap = refresh && require('node:fs').existsSync(require('node:path').join(__dirname,'gap-mode'));
    if (gap) {
        const policy = require('node:fs').readFileSync(require('node:path').join(__dirname,'gap-mode'),'ascii');
        const before = performance.now();
        const pageTime = await send(require('./gap.cjs').install,policy);
        metrics.clocks = [[before,pageTime,performance.now()]];
        if (race) await send(require('./register.cjs').install,race);
    }
    await send(connect, { track, point, target });
    const config = require('node:path').join(__dirname,'drag');
    const policy = require('node:fs').existsSync(config) && require('node:fs').readFileSync(config,'ascii');
    if (policy) await send(require('./drag.cjs').observe,{track,policy});
    const paired = policy === 'plain' || policy === 'hold';
    if (paired) await send(require('./hold.cjs').install,policy);
    let old;
    async function drag(reverse, cancel) {
        const xs = reverse ? path.map(pos => 2*x+span-pos) : path;
        await page.mouse.move(xs[0], y);
        const calls = [];
        metrics.calls.push(calls);
        for (const [i,px] of xs.entries()) {
            if (i) await sleep(Math.max(0, Math.ceil(calls.at(-1)[0]+16-performance.now())));
            const t = performance.now();
            if (i) await page.mouse.move(px,y);
            else await page.mouse.down();
            calls.push([t,performance.now()]);
            if (!reverse && i === 8 && policy === 'loss') {
                await send(async () => {
                    await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
                    window.__w19.drop();
                });
            }
            if (invalidate && reverse && i === 19) {
                metrics.zoom = await send(() => {
                    const b = window.__CLEARROLL_TEST__, state = () => window.__spk.sessionStore.getState();
                    const m = window.__decisions.snapshot().moves[1];
                    const before = [state().view.fit,m.samples.length,m.missing.length];
                    b.zoomTo(2);
                    return { before, after:[state().view.fit,state().view.zoom], t:performance.now() };
                });
                assert.equal(metrics.zoom.before[0],true);
                assert(metrics.zoom.before[1] > metrics.zoom.before[2]);
                assert.deepEqual(metrics.zoom.after,[false,2]);
            }
        }
        if (reverse && again && action === 'cancel') {
            // No intervening record: both gestures share parent 4. A compare
            // on the parent alone would wrongly accept these old messages.
            await wait(() => latest().tick > 0);
            const a = read(dbPath,verify);
            assert(a.n === 1 && a.seq === 4 && a.kind === 'cancel' && a.tick > 0);
            const stale = await probe('inspect');
            assert(stale.state === 'preview' && stale.seq === 4);
            for (const [op,arg] of [['preview',{tick:99,ev:1}],['discard',{kind:'cancel'}]])
                assert.equal(await probe(op,{...arg,parent:4,change:1}),'stale');
            const b = read(dbPath,verify);
            assert(b.seq === 4 && b.tick >= a.tick && b.tick <= 25 && b.n === 1);
            metrics.shared = [a.tick,b.tick];
        }
        if (fault) {
            // Hold preview 6 before either lock. The last preview cannot be
            // mistaken for the released value, even if the exposure matches.
            await sign('old-preview');
            old = await probe('inspect');
            assert(old.state === 'preview' && old.seq === 4 && old.tick > 0 && old.tick < 6);
        }
        if (cancel) {
            await page.keyboard.press('Escape');
            await page.mouse.up();
        } else await page.mouse.up();
    }
    const undo = () => send(() => window.__decisions.undo());
    await drag(false,action === 'cancel');
    if (run) {
        if (ctx.windowDrag) {
            assert(gap && test === 'time');
            const result = await ctx.windowDrag({xs:path.map(pos => 2*x+span-pos),y});
            page = result.page;
            metrics.window = result.record;
        } else {
            // The same cadence in both arms. No receipt/queue checks between edits.
            await sleep(200);
            await undo();
            // Reproduce the first build's 250 ms transition without waiting for a receipt.
            await sleep(250);
            if (!refresh || test === 'cancel') {
                await drag(false,true);
                await sleep(200);
            }
            await drag(true,false);
            await send(() => window.__decisions.drain());
        }
        if (!lost) await label(endDecision,point === 'plain' ? 'plain' : 'saved');
        if (refresh) {
            // Only the post-release oracle gets extra time on a large RAW.
            if (paired && test === 'time') await send(() => window.__w19.waitFull());
            // Never wait for a ready frame before the next input or in ABBA.
            if (test === 'pixels') {
                metrics.settleMs = process.argv[2].startsWith('raw-') ? 4000 : 1350;
                await sleep(metrics.settleMs);
            }
            metrics.refresh = await send(() => window.__refresh.result());
            if (policy) metrics.capture = await send(() => window.__w19.events);
            if (gap) {
                const before = performance.now();
                metrics.gap = await send(() => window.__gapResult());
                metrics.clocks.push([before,metrics.gap.at,performance.now()]);
            }
        }
    } else {
        if (action === 'undo') {
            await label(1,'saved');
            const first = latest();
            assert(!first.tick && first.seq === 5);
            verify(first, (_,ev,q) => assert(ev > 1 && q === 2));
            old = await probe('inspect');
            assert(old.state === 'available' && old.seq === 5);
            await undo();
        }
        if (['commit','locked'].includes(point)) await sign('deciding');
        if (['reply','next'].includes(point)) await sign('decided');
        const status = point === 'ack' ? action === 'cancel' ? 'canceled' : 'saved'
                     : point === 'fail' ? 'failed' : 'pending';
        await label(target,status);
        if (again) {
            const blocked = metrics.blocked = read(dbPath,verify);
            assert.equal(blocked.n,point === 'next' ? target : target-1);
            if (action !== 'cancel' && point === 'next') await sleep(1100);
            await drag(true,false);
            const during = await get();
            assert(during.edits.length === target+1 && !during.events.some(e => e[0] === 'receipt' && e[1] === target));
            assert.equal(during.moves[1].outcome,'up');
            if (point === 'next') {
                await label(target+1,'saved');
                const row = read(dbPath,verify);
                assert(row.n === target+1 && row.kind === 'up');
            }
            metrics.cut = await send(() => performance.now());
            flag(point === 'next' ? 'release-decided' : 'release-deciding');
            await send(() => window.__decisions.drain());
            await label(target+1,'saved');
            // The completed second decision must also fence older messages.
            for (const [op, arg] of [['discard',{kind:'cancel'}],['preview',{ev:1,tick:99}]]) {
                const reply = await probe(op,{...arg,change:target,parent:4});
                assert.equal(reply,'stale');
            }
            mark('overlap',{ target, released: point });
        }
    }
    const m = metrics.web = await get();
    require('node:fs').writeFileSync(require('node:path').join(__dirname,'trace.json'),
        JSON.stringify(m), { flag:'wx' });
    const last = m.edits.at(-1);
    assert(m.saving && m.failed === (point === 'fail'));
    assert.equal(last.n,run ? endDecision : target+Number(again));
    for (const move of m.moves) {
        assert(move.fit && move.pv === 2 && move.sameHistory && move.samples.length > 0 &&
            move.draws + move.missing.length === move.samples.length,
            JSON.stringify([move.n,move.fit,move.ready,move.sameHistory,move.draws,move.samples.length]));
    }
    const durable = metrics.disk = read(dbPath,verify);
    const row = latest();
    const committed = ['ack','reply','next','locked','live'].includes(point);
    const n = point === 'plain' ? 0 : committed ? last.n : target-1;
    const seq = n ? m.edits[n-1].seq : 4;
    const ev = n ? m.edits[n-1].history[2] : .6875;
    const tick = lost ? row.tick : fault && action !== 'undo' && !committed ? old.tick : 0;
    if (invalidate) {
        const g = m.moves[1];
        assert(g.draws > 0 && g.missing.includes(g.samples.length));
        if (lost) assert(tick > 0 && m.visible.state === 'moving' && m.history[2] === .6875);
        else assert.equal(metrics.refresh.repairs.length,1);
    }
    assert.deepEqual(durable,{ n, kind:n ? m.edits[n-1].kind : 'setup', seq,ev,tick });
    assert.equal(row.tick ?? 0,tick);
    if (old && committed && point === 'ack') {
        await assert.rejects(probe('restore',old.choice),/invalid or stale choice/);
        assert.deepEqual(latest(),row);
    }
    const check = (id,v,q) => {
        const wanted = tick ? m.moves[lost ? 1 : 0].samples[tick-1][1] : ev;
        assert(id === seq && Math.abs(v-wanted)<1e-9 && q === 2);
    };
    const candidate = verify(row,check);
    mark('decision',{point,action,status:m.visible,durable,candidate,live:m.history[2]});
    await finish(true);
    assert.deepEqual(latest(),row);
    assert.deepEqual(read(dbPath,verify),durable);
    return {metrics,check,live:[m.history[2]]};
}

module.exports = { trial, connect };
