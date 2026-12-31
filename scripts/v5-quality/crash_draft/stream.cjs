// W10, test bridge only. install and input execute in the desktop WebView.
const assert = require('node:assert/strict');
const { DatabaseSync } = require('node:sqlite');

function install({ image, policy, ack }) {
    const s = window.__draftStudy = { image, ack, failed: false, last: ack,
        tail: Promise.resolve(), events: [], depth: 0, peak: 0 };
    const pending = [];
    let running = false, key;
    const event = (kind, seq) => {
        s.events.push([kind, seq, performance.now()]);
        if (kind === 'sent') s.sent = seq;
    };
    const reject = seq => { event('failed', seq); s.failed = true; };
    async function drain() {
        while (pending.length && !s.failed) {
            const item = pending.shift();
            try {
                event('sent', item.seq);
                const done = await window.__TAURI_INTERNALS__.invoke('crash_draft',
                    { image, action: 'record', arg: item });
                if (done !== item.seq || done <= s.ack) throw Error('wrong receipt');
                s.ack = done;
                s.depth--;
                event('ack', done);
            } catch {
                reject(item.seq);
            }
        }
        running = false;
    }
    s.push = (item, owner, conflict) => {
        const { seq, body } = item;
        const stamp = JSON.stringify([owner, body._spkRevision]);
        key ??= stamp;
        if (s.failed || conflict || !body._spkRevision || stamp !== key || seq <= s.last)
            return reject(seq);
        s.last = seq;
        event('input', seq);
        // Only the unissued tail is replaceable. Never change an in-flight item.
        if (policy === 'merge' && pending.length) {
            event('replaced', pending.pop().seq);
            s.depth--;
        }
        pending.push(item);
        s.peak = Math.max(s.peak, ++s.depth);
        if (!running) {
            running = true;
            s.tail = drain();
        }
    };
}

function input(exposure) {
    const s = window.__draftStudy, b = window.__CLEARROLL_TEST__;
    const t = performance.now();
    b.setAdjustments({ exposure });
    const cost = performance.now() - t;
    const e = window.__spk.sessionStore.getState();
    return { t, cost, seq: s?.last, ack: s?.ack, sent: s?.sent, failed: s?.failed,
        live: [e.sidecar.adjustments.exposure, e.sidecar.geometry.quarterTurns, e.savingEdits] };
}

function read(dbPath) {
    const db = new DatabaseSync(dbPath, { readOnly: true });
    try {
        const row = db.prepare('SELECT seq,body,closed FROM slot WHERE id=1').get();
        return { ...row, body: JSON.parse(row.body) };
    } finally {
        db.close();
    }
}

const reset = .6875;
// A return to the same value is intentional. Equality of EV alone cannot pass.
const edits = Array.from({ length: 24 }, (_, i) => i === 5 ? 1 : .75 + i / 64);
edits[23] = 1;

async function trial({ mode, send, image, flag, finish, dbPath, latest, verify, sleep }) {
    const [policy, speed, stop] = mode.split('_');
    const now = () => performance.now();
    const held = latest().seq;
    await send(install, { image, policy, ack: held });
    if (speed === 'slow') flag('slow');
    const drain = async () => send(async () => {
        const s = window.__draftStudy;
        await s.tail;
        return { peak: s.peak, depth: s.depth, events: s.events, failed: s.failed, ack: s.ack };
    });
    // Rotation also causes a derived save. Only the complete linked state can start a stream.
    await send(() => window.__CLEARROLL_TEST__.setGeometry({ quarterTurns: 2 }));
    const turned = await drain();
    assert(!turned.failed && turned.ack > held);
    verify(latest(), (seq, ev, q) => assert.deepEqual([seq, ev, q], [turned.ack, .625, 2]));

    const metrics = { mode, turned };
    const plan = stop === '0' ? ['off', 'on', 'kill'] : ['on', 'off', 'kill'];
    for (const type of plan) {
        const off = type === 'off', kill = type === 'kill';
        const base = await send(input, reset);
        const ready = await drain();
        assert(!ready.failed && ready.depth === 0 && ready.ack === base.seq);
        verify(latest(), (seq, ev, q) => assert.deepEqual([seq, ev, q], [base.seq, reset, 2]));
        await send(async off => {
            const s = window.__draftStudy;
            s.peak = 0;
            s.events = [];
            s.frames = [];
            if (off) window.__draftStudy = undefined;
            window.__meter = s;
            const tick = () => {
                s.frames.push(performance.now());
                s.frame = requestAnimationFrame(tick);
            };
            await new Promise(resolve => requestAnimationFrame(() => { tick(); resolve(); }));
        }, off);
        const rows = [];
        let start, reply, first;
        for (const ev of edits) {
            // No waiting on a draft receipt and no burst to catch up after a late dispatch.
            if (rows.length) await sleep(Math.max(0, Math.ceil(start + 16 - now())));
            start = now();
            first ??= start;
            const result = await send(input, ev);
            reply = now();
            rows.push({ ...result, start, reply });
        }
        const last = rows.at(-1);
        const m = metrics[type] = { base: base.seq, rows };
        if (kill) {
            // Do not read SQLite, write logs or query a receipt before force termination.
            if (+stop) await sleep(+stop);
            const begin = now();
            const ending = finish(true);
            m.stopMs = [begin - reply, now() - start];
            await ending;
        } else {
            if (!off) {
                // Bound visibility on a single monotonic clock. Each read is a new connection.
                let lower = 0;
                m.busy = 0;
                for (;;) {
                    const before = now();
                    let row;
                    try {
                        row = read(dbPath);
                    } catch (e) {
                        // SQLITE_BUSY says nothing about visibility. Do not move the lower bound.
                        if ((e.errcode & 255) !== 5 || now() - start >= 4000) throw e;
                        m.busy++;
                        await sleep(4);
                        continue;
                    }
                    const after = now();
                    assert(after - start < 4000 && row.seq <= last.seq);
                    if (row.seq === last.seq) {
                        verify(row, (seq, ev, q) => assert.deepEqual([seq, ev, q], [last.seq, 1, 2]));
                        m.visibleMs = [lower, after - start];
                        m.totalMs = after - first;
                        break;
                    }
                    lower = Math.max(0, before - reply);
                    await sleep(4);
                }
                m.queue = await drain();
                m.drainedMs = now() - start;
                assert(!m.queue.failed && m.queue.depth === 0 && m.queue.ack === last.seq);
                assert.equal(m.queue.events.filter(([k]) => k === 'input').length, edits.length);
                if (policy === 'merge') assert(m.queue.peak <= 2);
            }
            m.frames = await send(async () => {
                const s = window.__meter;
                await new Promise(resolve => requestAnimationFrame(() => resolve()));
                cancelAnimationFrame(s.frame);
                window.__draftStudy = s;
                return s.frames;
            });
            assert(m.frames[0] <= rows[0].t && m.frames.at(-1) >= last.t + last.cost);
        }
        rows.forEach((row, i) => {
            assert.deepEqual(row.live, [edits[i], 2, true]);
            if (!off) assert(!row.failed && row.seq === base.seq + i + 1 && row.ack < row.seq);
        });
        if (kill) {
            const check = (seq, ev, q) => {
                const n = seq - base.seq;
                assert(n >= 0 && n <= edits.length && seq >= last.ack);
                assert.deepEqual([ev, q], [n ? edits[n - 1] : reset, 2]);
                m.lost = edits.length - n;
            };
            verify(latest(), check);
            return { check, live: last.live, metrics };
        }
    }
}
module.exports = { trial, install };
