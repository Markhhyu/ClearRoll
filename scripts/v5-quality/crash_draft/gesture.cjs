// W12. One fit-view drag per new photo, never write the sidecar on a preview.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const { join } = require('node:path');
const { install } = require('./stream.cjs');
const { track, observe, validate } = require('./slide.cjs');
const near = (a,b) => Math.abs(a-b) < 1e-9;

function instrument({ enabled, gap }) {
    const s = window.__draftStudy, parent = s.ack, store = window.__spk.sessionStore;
    const op = (action, arg) => window.__TAURI_INTERNALS__.invoke('crash_draft',
        { image: s.image, action, arg: { parent, ...arg } });
    let pending, running, cancel, commit, start, active = false;
    const events = [], samples = [];
    let fault = false;
    function event(kind, tick) { events.push([kind, tick, performance.now()]); }
    async function drain() {
        running = true;
        try {
            while (pending) {
                const data = pending;
                pending = null;
                event('sent', data.tick);
                const receipt = await op('preview', data);
                if (receipt === 'stale' && !active) event('stale', data.tick);
                else if (receipt === data.tick) event('ack', data.tick);
                else throw Error('unexpected receipt');
            }
        } catch { fault = true; }
        finally { running = false; }
    }
    function history() {
        const st = store.getState();
        return [st.undo.length, st.redo.length, st.sidecar.adjustments.exposure];
    }
    const prior = history();
    const stacks = () => JSON.stringify([store.getState().undo, store.getState().redo]);
    const original = stacks();
    window.__sameHistory = () => stacks() === original;
    const frames = window.__CLEARROLL_TEST__.linearViewportState().linearDrawCount;
    window.__gestureTrace = () => ({ events, samples, prior, history: history(), active, fault,
        draws: window.__CLEARROLL_TEST__.linearViewportState().linearDrawCount - frames });
    if (!enabled) return;
    const end = reason => {
        active = false;
        if (pending) event('dropped', pending.tick);
        pending = null;
        event(reason, samples.length);
    };
    const g = window.__temporaryGesture = {
        begin(value, push, reset) {
            if (active || events.length || s.last !== parent || s.failed) throw Error('not one gesture');
            start = value;
            commit = push;
            cancel = reset;
            active = true;
        },
        preview(ev) {
            if (!active || store.getState().selection !== s.image || s.last !== parent ||
                store.getState().externalEditConflict || s.failed) throw Error('owner changed');
            const tick = samples.push([performance.now(), ev]);
            if (pending) event('replaced', pending.tick);
            pending = { tick, ev };
            if (!running) g.work = drain();
        },
        abandon(reason) {
            if (active) {
                end(reason);
                if (reason !== 'same') cancel();
                // Deterministic fault before sending the cancellation to the writer.
                if (gap) { event('paused', -1); return; }
                const discard = window.__w20?.discard;
                g.fence = (discard ? discard(() => op('discard', {})) : op('discard', {})).then(result => {
                    if (result !== -1) throw Error('discard refused');
                    event('discarded', -1);
                });
            }
            return g.fence;
        },
        finish(value) {
            if (value === start) return g.abandon('same');
            end('commit');
            commit();
        }
    };
    window.addEventListener('keydown', e => {
        if (e.key === 'Escape' && active) {
            e.preventDefault();
            e.stopImmediatePropagation();
            g.abandon('escape');
        }
    }, true);
}

function checkMotion(m, path, up) {
    if (up) return validate(m, path, true);
    assert(m.pv === 2 && m.fit && m.ready && !m.changes.length && !m.captures.length);
    assert.equal(m.events.length, path.length);
    return m.events.map(([name, stamp, t, x, id, buttons, valid], i) => {
        assert.equal(name, i ? 'pointermove' : 'pointerdown');
        assert(valid && id === m.events[0][4] && buttons === 1 && t >= stamp - 1 && Math.abs(x-path[i]) < .001);
        return 6 * (x-m.rect[0])/m.rect[1] - 3;
    });
}

async function trial(ctx) {
    const { image, mode, page, send, latest, verify, finish, flag, mark, sleep, sign, probe } = ctx;
    const [arm, stop] = mode.split('_'), temp = arm === 'temp', up = stop === 'up';
    const guard = !['move', 'up'].includes(stop), initial = stop === 'same' ? .75 : .6875;
    if (guard) flag('hold-preview');
    let trace;
    await page.exposeFunction('__releaseTrace', m => { trace = m; });
    await send(install, { image, policy: 'merge', ack: latest().seq });
    const study = fs.existsSync(join(__dirname,'switch-mode')) && require('./switch.cjs');
    if (study) await send(() => window.__CLEARROLL_TEST__.setSettings({previewLongEdge:1080}));
    await send(async ({ initial, guard }) => {
        const b = window.__CLEARROLL_TEST__, s = window.__draftStudy;
        b.setGeometry({ quarterTurns: 2 });
        await s.tail;
        b.setAdjustments({ exposure: initial });
        await s.tail;
        if (guard) {
            b.beginGesture();
            b.setAdjustments({ exposure: .875 });
            await s.tail;
            b.undo();
            await s.tail;
        }
        if (s.failed || s.depth || s.ack !== s.last) throw Error('setup');
    }, { initial, guard });
    await sleep(1100);
    const base = latest();
    verify(base, (_, ev, q) => assert.deepEqual([ev, q], [initial, 2]));
    const r = await page.locator(track).boundingBox();
    assert(r && r.width >= 32);
    const span = Math.min(48, Math.floor(r.width)-6);
    const x = Math.round(r.x+(r.width-span)/2), y = Math.floor(r.y+r.height/2);
    const path = Array.from({ length: 23 }, (_, i) => x + Math.round(i*(span-3)/22));
    path.push(x+span, stop === 'same' ? Math.round(r.x + r.width*.625) : x+span-2);
    await page.mouse.move(x, y);
    await send(instrument, {enabled: temp, gap: stop === 'gap'});
    await send(observe, { track, enabled: true, kill: up });
    if (study) await study.arm(ctx);
    const calls = [], now = () => performance.now();
    for (const [i, px] of path.entries()) {
        if (i) await sleep(Math.max(0, Math.ceil(calls.at(-1)[0]+16-now())));
        if (stop === 'same' && i === path.length-1) await page.keyboard.down('Shift');
        const t = now();
        if (i) await page.mouse.move(px, y);
        else await page.mouse.down();
        calls.push([t, now()]);
    }
    const get = () => send(() => ({ ...window.__motionTrace, photo: window.__gestureTrace() }));
    const metrics = { mode, path, calls, parent: base.seq, initial };
    if (guard) {
        await sign('old-preview');
        const m = metrics.drag = await get();
        assert(await send(() => window.__sameHistory()));
        const old = await probe('inspect');
        assert(old.state === 'preview' && old.seq === base.seq && old.tick < 6 &&
            near(m.photo.samples[old.tick-1][1], old.body.adjustments.exposure));
        assert(m.photo.prior[1] > 0 && m.photo.active && !m.changes.length && !m.captures.length);
        assert.deepEqual(m.photo.history, m.photo.prior);
        mark('delayed', { tick: old.tick, history: m.photo.prior });
        if (study) checkMotion(m,path,false);
        return protect(ctx, metrics, old, get);
    }

    // The motion case samples while held. In the up case there is no round-trip,
    // polling, or intentional delay after the pointerup reply.
    const before = now();
    if (up) await page.mouse.up();
    else trace = await get();
    const after = now();
    const ending = finish(true);
    const stopped = now();
    await ending;
    assert(trace, 'event evidence missing');
    const m = metrics.drag = trace;
    metrics.stop = [stopped-after, stopped-before];
    fs.writeFileSync(join(__dirname, 'motion.json'), JSON.stringify(metrics), { flag: 'wx' });
    const values = checkMotion(m, path, up);
    const a = m.photo;
    assert(m.ready && m.base === base.seq && a.draws > 0 && !a.fault && !!a.samples.length === temp);
    let index = -1;
    for (const [, ev] of a.samples) {
        const i = values.findIndex(v => near(ev, v));
        assert(i > index);
        index = i;
    }
    assert.equal(m.changes.length, up ? 1 : 0);
    assert.deepEqual(a.history, [a.prior[0] + Number(up || !temp), 0, up ? m.up.ev : initial]);
    const row = latest();
    const floor = Math.max(0, ...a.events.filter(e => e[0] === 'ack').map(e => e[1]));
    if (row.seq === base.seq) assert((row.tick ?? 0) >= floor);
    if (up) assert(row.seq >= m.up.ack);
    const check = (seq, ev, q) => {
        assert.equal(q, 2);
        if (row.tick) {
            assert(temp && seq === base.seq && near(ev, a.samples[row.tick-1][1]));
            assert(a.events.some(([kind, tick]) => kind === 'sent' && tick === row.tick));
        } else if (seq === base.seq) {
            assert.equal(ev, initial);
        } else {
            assert(up && seq === m.up.last && near(ev, values.at(-1)));
        }
    };
    const saved = verify(row, check);
    mark('motion', { up, samples: a.samples.length, draws: a.draws, stop: metrics.stop,
        wanted: values.at(-1), tick: row.tick, saved });
    return { metrics, check, live: [a.history[2]] };
}

async function protect(ctx, metrics, old, get) {
    const { page, send, sign, flag, mark, latest, verify, probe, finish, wait } = ctx;
    const { initial, path, parent, drag } = metrics;
    const action = metrics.mode.split('_')[1], [u, r] = drag.photo.prior;
    const revert = ['escape','cancel','same','switch'].includes(action);
    const goal = 6 * (drag.events.at(-1)[3]-drag.rect[0])/drag.rect[1] - 3;
    const history = metrics.history = [];
    const settled = async (ev, undo, redo) => {
        const state = await send(async () => {
            const s = window.__draftStudy;
            await window.__temporaryGesture.fence;
            await s.tail;
            if (s.failed || s.depth || s.ack !== s.last) throw Error('unfinished record');
            return window.__gestureTrace().history;
        });
        history.push(state);
        assert.deepEqual(state.slice(0,2), [undo,redo]);
        assert(near(state[2],ev));
        const row = latest();
        assert(!row.tick);
        verify(row, (seq,v,q) => assert(near(v,ev) && q === 2 && (revert ? seq === parent : seq > parent)));
    };
    const { image, invoke, before, expected, close, start, open, snapshot, shape } = ctx;
    const other = join(__dirname,'other.png');
    let b, switching;
    if (action === 'gap' || action === 'rival') {
        if (action === 'gap') {
            await page.keyboard.press('Escape');
            const m = metrics.ended = await get();
            assert.deepEqual(m.photo.history, drag.photo.prior);
            assert(!m.photo.active && !m.changes.length && !m.captures.length);
            assert.equal(m.photo.events.at(-1)[0], 'paused');
        }
        const fixed = latest();
        assert.equal(fixed.tick, old.tick);
        await finish(true);
        assert.deepEqual(latest(), fixed);
        mark('interrupted', { action, tick: old.tick });
        return { metrics, check: (seq, ev, q) => assert(seq === parent && near(ev,old.body.adjustments.exposure)
            && q === 2), live: [initial] };
    }
    if (action === 'switch') {
        assert(image.endsWith('.png'));
        fs.copyFileSync(image, other, fs.constants.COPYFILE_EXCL);
        const empty = await invoke('sidecar_load', { image: other, snapshot: true });
        assert(!empty.raw);
        const doc = structuredClone(before.raw);
        delete doc.source;
        doc.adjustments.exposure = .125;
        await invoke('sidecar_save', { image: other, sidecar: { ...doc, _spkRevision: empty.token }, receipt: true });
        b = await invoke('sidecar_load', { image: other, snapshot: true });
        const {source, ...recipe} = b.raw;
        assert.equal(source.path, other);
        assert(source.windowsFileID && source.windowsFileID !== before.raw.source.windowsFileID);
        assert.deepEqual(recipe, doc);
        if (fs.existsSync(join(__dirname,'switch-mode')))
            return require('./switch.cjs').depart(ctx, {other,b,old,get,metrics,settled});
        switching = send(other => window.__CLEARROLL_TEST__.selectFrame(other), other);
        await wait(() => send(() => window.__gestureTrace().events.some(e => e[0] === 'discarded')));
    } else if (action === 'escape') await page.keyboard.press('Escape');
    else if (action === 'cancel' || action === 'lost') {
        await send(({ track, action }) => {
            const el = document.querySelector(track), id = window.__motionTrace.events[0][4];
            if (!el.hasPointerCapture(id)) throw Error('missing capture');
            if (action === 'lost') el.releasePointerCapture(id);
            else el.dispatchEvent(new PointerEvent('pointercancel',
                { pointerId: id, pointerType: 'mouse', isPrimary: true, bubbles: true }));
        }, { track, action });
        await page.mouse.move(path.at(-1)+1, Math.floor(drag.rect[2]+drag.rect[3]/2));
    }
    if (action !== 'switch') await page.mouse.up();
    if (action === 'same') await page.keyboard.up('Shift');
    await settled(revert ? initial : goal, revert ? u : u+1, revert ? r : 0);
    if (revert) {
        metrics.sameHistory = await send(() => window.__sameHistory());
        assert(metrics.sameHistory);
    }
    if (action === 'undo') {
        for (const method of ['undo','redo','undo']) {
            await send(method => window.__CLEARROLL_TEST__[method](), method);
            if (method === 'undo') await settled(initial, u, 1);
            else await settled(goal, u+1, 0);
        }
    }
    await assert.rejects(probe('restore', old.choice), /invalid or stale choice/);
    const fixed = latest();
    if (switching) {
        flag('release-held');
        await switching;
        assert.deepEqual(await shape(), [.125, 0, false]);
        await page.mouse.move(path[0], Math.floor(drag.rect[2]+drag.rect[3]/2));
        await page.mouse.up();
    }
    flag('release-old-preview');
    await send(() => window.__temporaryGesture.work);
    const m = metrics.ended = await get();
    const events = m.photo.events;
    assert(!m.photo.fault && !m.photo.active && events.at(-1)[0] === 'stale');
    assert(events.some(e => e[0] === (revert ? 'discarded' : 'commit')));
    assert.deepEqual(latest(), fixed);
    if (action === 'lost') assert(m.events.some(e => e[0] === 'lostpointercapture' && e[6]));
    if (action === 'cancel') assert(m.events.some(e => e[0] === 'pointercancel' && !e[6]));
    mark('fenced', { action, history, rejected: events.at(-1)[1], parent, seq: fixed.seq });
    if (switching) {
        const a = expected(before.raw, initial, 2);
        const otherStamp = () => fs.statSync(b.token.key, { bigint: true }).mtimeNs;
        const stamp = otherStamp();
        assert.deepEqual(await shape(), [.125,0,false]);
        assert.deepEqual(await invoke('sidecar_load', { image: other, snapshot: true }), b);
        await send(image => window.__CLEARROLL_TEST__.selectFrame(image), image);
        assert.deepEqual(await shape(), [initial,2,false]);
        assert.deepEqual((await snapshot()).raw, a);
        assert.equal((await probe('restore', old.choice)).state, 'review');
        await close();
        await start();
        await open();
        assert.deepEqual((await snapshot()).raw, a);
        assert.deepEqual(await shape(), [initial,2,false]);
        assert.equal((await probe('inspect')).state, 'review');
        await send(other => window.__CLEARROLL_TEST__.selectFrame(other), other);
        assert.deepEqual(await shape(), [.125,0,false]);
        assert.deepEqual((await invoke('sidecar_load', { image: other, snapshot: true })).raw, b.raw);
        await close();
        assert.equal(otherStamp(), stamp);
        assert.deepEqual(latest(), fixed);
        mark('revisit', { a: initial, b: b.raw.adjustments.exposure, state: 'review' });
        return { metrics, switched: true, live: [initial] };
    }
    const last = history.at(-1)[2];
    await finish(true);
    assert.deepEqual(latest(), fixed);
    return { metrics, check: (seq, ev, q) => assert(seq === fixed.seq && near(ev,last) && q === 2), live: [last] };
}

module.exports = { trial };
