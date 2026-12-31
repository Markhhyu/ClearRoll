// W11. Only the two setup edits and the reset between gestures use the bridge.
// Every measured adjustment is made with the real Grade rail pointer handlers.
const assert = require('node:assert/strict');
const { install } = require('./stream.cjs');
const track = '[data-testid="adj-exposure"] .scrub[role=slider]';
const near = (a, b) => Math.abs(a-b) < 1e-9;

async function prepare(page, mode) {
    await page.getByTestId('right-rail').getByRole('tab', { name: 'Grade' }).click({ timeout: 5000 });
    await page.locator(track).scrollIntoViewIfNeeded({ timeout: 5000 });
    await page.evaluate(fit => {
        const b = window.__CLEARROLL_TEST__;
        if (fit) b.zoomToFit();
        else b.zoomTo(2);
    }, mode.includes('_fit_'));
}

// Runs in the WebView. The up marker travels out during the same event. Never
// issue a post-release read before killing the app, even if that marker is lost.
function observe({ track, enabled, kill }) {
    const el = document.querySelector(track), store = window.__spk.sessionStore;
    const b = window.__CLEARROLL_TEST__, s = window.__draftStudy;
    const now = () => performance.now();
    const state = store.getState();
    const initial = b.linearViewportState();
    const r = el.getBoundingClientRect();
    if (!enabled) window.__draftStudy = undefined;
    s.events = [];
    s.peak = 0;
    const m = { enabled, epoch: Date.now() - now(), base: s.ack, rect: [r.left, r.width, r.top, r.height],
        start: state.sidecar.adjustments.exposure, fit: state.view.fit, zoom: state.view.zoom,
        ready: !!initial.linearPreview, pv: state.sidecar.processVersion, events: [], changes: [],
        captures: [], knob: [], frames: [], images: [] };
    let active = false, frame;
    const tick = () => {
        m.frames.push(now());
        frame = requestAnimationFrame(tick);
    };
    const unwatch = store.subscribe((next, prev) => {
        if (next.imageVersion !== prev.imageVersion) m.images.push(now());
        const ev = next.sidecar.adjustments.exposure;
        if (ev !== prev.sidecar.adjustments.exposure) m.changes.push([now(), ev]);
    });
    const push = s.push;
    s.push = (item, ...rest) => {
        m.captures.push([item.seq, item.body.adjustments.exposure, now()]);
        push(item, ...rest);
    };
    const knob = new MutationObserver(() => m.knob.push([now(), +el.getAttribute('aria-valuenow')]));
    knob.observe(el, { attributes: true, attributeFilter: ['aria-valuenow'] });
    const listen = e => {
        if (e.type === 'pointerdown') active = true;
        if (!active) return;
        const valid = e.isTrusted && e.pointerType === 'mouse' && e.isPrimary &&
            el.contains(e.target) && !e.shiftKey && !e.altKey && !e.ctrlKey && !e.metaKey;
        m.events.push([e.type, e.timeStamp, now(), e.clientX, e.pointerId, e.buttons, valid]);
    };
    const types = ['pointerdown', 'pointermove', 'pointerup', 'pointercancel', 'lostpointercapture'];
    for (const type of types) window.addEventListener(type, listen, true);
    if (window.__gestureTrace) window.__motionTrace = m;
    const release = () => {
        active = false;
        const current = store.getState();
        m.up = { t: now(), ev: current.sidecar.adjustments.exposure, held: current.savingEdits,
            ack: s.ack, last: s.last, failed: s.failed, peak: s.peak };
        if (kill) {
            // Send only the identity trace needed for postmortem checks.
            const { frames, images, knob, ...evidence } = m;
            const photo = window.__gestureTrace?.();
            window.__releaseTrace({ ...evidence, queue: s.events, photo });
        }
    };
    window.addEventListener('pointerup', release, { once: true });
    window.__endSlide = async () => {
        await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
        cancelAnimationFrame(frame);
        for (const type of types) window.removeEventListener(type, listen, true);
        knob.disconnect();
        window.__draftStudy = s;
        s.push = push;
        const end = b.linearViewportState();
        const draws = end.linearDrawCount - initial.linearDrawCount;
        m.linear = draws ? end.recentLinearDraws.slice(-draws) : [];
        if (m.linear.length !== draws) throw Error('linear telemetry truncated');
        await s.tail;
        m.queue = { events: s.events, ack: s.ack, failed: s.failed, peak: s.peak, depth: s.depth };
        // Observe the trailing host frame only on the two non-kill gestures.
        await new Promise(resolve => setTimeout(resolve, 700));
        unwatch();
        const { telemetry } = await b.getTelemetry();
        const recent = telemetry.recentRenders.filter(x => x.at - m.epoch >= m.events[0][1]);
        if (recent.length >= 30) throw Error('host telemetry truncated');
        m.host = recent.filter(x => x.status === 'presented').map(x => x.at - m.epoch + x.present_ms);
        m.stale = recent.filter(x => x.status === 'stale').length;
        m.requests = end.renderRequests - initial.renderRequests;
        m.end = now();
        return m;
    };
    return new Promise(resolve => requestAnimationFrame(() => { tick(); resolve(); }));
}

function validate(m, path, fit) {
    const events = m.events;
    assert.equal(m.pv, 2);
    assert.equal(m.fit, fit);
    assert(m.start === .6875 && m.up.held && !m.up.failed);
    assert.equal(events.length, path.length + 1);
    const [left, width] = m.rect;
    const expected = events.slice(0, -1).map(e => 6 * ((e[3]-left)/width) - 3);
    for (const [i, [type, stamp, receipt, x, id, buttons, valid]] of events.entries()) {
        const up = i === path.length;
        assert.equal(type, up ? 'pointerup' : i === 0 ? 'pointerdown' : 'pointermove');
        assert(valid && id === events[0][4] && buttons === (up ? 0 : 1));
        // Device scale introduces subpixel rounding. Use actual event coordinates for EV.
        assert(Math.abs(x - path[up ? i-1 : i]) < .001);
        assert(receipt >= stamp - 1 && (!i || receipt >= events[i-1][2]));
    }
    assert(new Set(path).size === path.length && path.at(-1) < path.at(-2));
    assert(near(m.up.ev, expected.at(-1)));
    let last = -1;
    for (const [time, value] of m.changes) {
        const i = expected.findIndex(x => near(x, value));
        assert(i > last && time >= events[i][2] && time <= m.up.t);
        last = i;
    }
    assert.equal(last, expected.length - 1);
    if (m.enabled) {
        assert.equal(m.changes.length, m.captures.length);
        m.captures.forEach(([seq, ev], i) => {
            assert(seq === m.base + i + 1 && near(m.changes[i][1], ev));
        });
        assert.equal(m.up.last, m.base + m.changes.length);
        assert(m.up.peak <= 2);
    } else {
        assert.deepEqual(m.captures, []);
        assert.equal(m.up.last, m.base);
    }
    return expected;
}

async function trial({ page, send, mode, image, finish, mark, sleep, latest, verify }) {
    const [, view, order] = mode.split('_'), fit = view === 'fit';
    const interval = view === 'paced' ? 80 : 16;
    const metrics = { mode, interval };
    let trace;
    await page.exposeFunction('__releaseTrace', m => { trace = m; });
    await send(install, { image, policy: 'merge', ack: latest().seq });
    await send(() => window.__CLEARROLL_TEST__.setGeometry({ quarterTurns: 2 }));
    await send(() => window.__draftStudy.tail);
    verify(latest(), (_, ev, q) => assert.deepEqual([ev, q], [.625, 2]));
    for (const step of [...order, 'kill']) {
        const kill = step === 'kill', enabled = step !== 'a';
        await send(async () => {
            window.__CLEARROLL_TEST__.setAdjustments({ exposure: .6875 });
            const s = window.__draftStudy;
            await s.tail;
            if (s.failed || s.depth || s.ack !== s.last) throw Error('setup');
        });
        await sleep(1100);
        const base = latest();
        verify(base, (_, ev, q) => assert.deepEqual([ev, q], [.6875, 2]));
        const el = page.locator(track);
        const r = await el.boundingBox();
        assert(r && r.width >= 32, JSON.stringify(r));
        const span = Math.min(48, Math.floor(r.width)-6);
        const x = Math.round(r.x + (r.width-span)/2), y = Math.floor(r.y + r.height/2);
        const path = Array.from({ length: 23 }, (_, i) => x + Math.round(i*(span-3)/22));
        path.push(x + span, x + span - 2);
        await page.mouse.move(x, y);
        await send(observe, { track, enabled, kill });
        const now = () => performance.now();
        const calls = [];
        for (const [i, px] of path.entries()) {
            if (i) await sleep(Math.max(0, Math.ceil(calls.at(-1)[0]+interval-now())));
            const t = now();
            if (i) await page.mouse.move(px, y);
            else await page.mouse.down();
            calls.push([t, now()]);
        }
        const before = now();
        await page.mouse.up();
        const after = now();
        if (kill) {
            const begin = now();
            const ending = finish(true);
            const stopped = now();
            await ending;
            assert(trace, 'missing release marker');
            const m = metrics.kill = trace;
            m.stop = [begin-after, stopped-before];
            m.invoke = stopped-after;
            m.motion = [before-calls.at(-1)[1], after-calls.at(-1)[0]];
            m.calls = calls;
            mark('release', { stop: m.stop, count: m.events.length, changes: m.changes.length,
                commit: m.up.last, ack: m.up.ack, lag: m.up.t - m.changes.at(-1)?.[0] });
            const expected = validate(m, path, fit);
            assert.equal(m.base, base.seq);
            const check = (seq, ev, q) => {
                assert(seq >= m.up.ack && seq <= m.up.last && seq >= base.seq);
                const saved = seq === base.seq ? .6875 : m.captures[seq-base.seq-1][1];
                assert(near(ev, saved) && q === 2);
                m.lost = m.up.last - seq;
                assert.equal(m.lost === 0, near(ev, expected.at(-1)));
            };
            verify(latest(), check);
            return { check, live: [m.up.ev, 2, true], metrics };
        }
        const m = metrics[step] = await send(() => window.__endSlide());
        m.calls = calls;
        mark(step, { rect: m.rect, count: m.events.length, first: m.events[0], last: m.events.at(-1),
            changes: m.changes.length, captures: m.captures.length, up: m.up, knob: m.knob.length,
            linear: m.linear.length, host: m.host.length, images: m.images.length, ready: m.ready });
        validate(m, path, fit);
        assert(Math.abs(r.x - m.rect[0]) < .01 && Math.abs(r.width - m.rect[1]) < .01);
        assert.equal(base.seq, m.base);
        assert(m.knob.length && near(m.knob.at(-1)[1], m.up.ev));
        assert(!m.queue.failed && !m.queue.depth && m.queue.ack === m.up.last);
        if (enabled) {
            verify(latest(), (seq, ev, q) => assert(seq === m.up.last && near(ev, m.up.ev) && q === 2));
        } else {
            assert.deepEqual(latest(), base);
        }
    }
}

module.exports = { prepare, trial, validate, observe, track };
