const fs = require('node:fs'), { spawn } = require('node:child_process'), { join } = require('node:path'), net = require('node:net'), assert = require('node:assert/strict');
const d = require('node:path').dirname(__dirname), { chromium } = require(join(d, 'product/desktop/node_modules/@playwright/test')), run = __dirname;
const option = name => fs.existsSync(join(run,name)) ? fs.readFileSync(join(run,name),'ascii') : null;
const profile = option('profile'), windowMode = option('window-mode');
assert(!profile || ['debug','release'].includes(profile));
const exe = join(d, process.argv[2].endsWith('control') ? 'control/clearroll.exe' : 'rust/'+(profile || 'debug')+'/clearroll.exe');
const binary = () => require('node:crypto').createHash('sha256').update(fs.readFileSync(exe)).digest('hex');
const identity = profile && binary();
const scenario = process.argv[2], [source, mode] = scenario.split('-'), raw = source === 'raw', control = mode === 'control';
const stream = /^(each|merge)_(normal|slow)_(0|100)$/.test(mode);
const decision = /^(decision|refresh)_/.test(mode);
const gesture = decision || /^(base|temp)_/.test(mode);
const slide = /^slide_(fit|zoom|paced)_(ab|ba)$/.test(mode);
assert(['raw', 'win'].includes(source) && (stream || slide || gesture || ['control', 'instant', 'before', 'after', 'ack', 'published', 'rival', 'restore', 'source', 'newer'].includes(mode)));
const { DatabaseSync } = require('node:sqlite');
assert(!(mode === 'source' && raw), 'Only replace the disposable synthetic chart');
const image = join(run, raw ? 'target.arw' : 'reference.png'), work = run, root = join(run, 'app'), sleep = n => new Promise(r => setTimeout(r, n));
for (const name of ['app/data', 'roaming', 'local', 'wv'])
    fs.mkdirSync(join(work, name), { recursive: true });
const env = { ...process.env, CLEARROLL_HOST_DIR: join(d, 'host'), CLEARROLL_TEST_BRIDGE: '1', CLEARROLL_TEST_DATA_DIR: root, APPDATA: join(work, 'roaming'), LOCALAPPDATA: join(work, 'local'), WEBVIEW2_USER_DATA_FOLDER: join(work, 'wv'), OMP_NUM_THREADS: '2', RAYON_NUM_THREADS: '3' };
delete env.CLEARROLL_MOCK_HOST;
delete env.SPEKTRALAB_MOCK_HOST;
let app, br, page, port;
const rep = { errors: [] }, send = (fn, arg) => page.evaluate(fn, arg);
const invoke = (name, args) => send(([n, a]) => window.__TAURI_INTERNALS__.invoke(n, a), [name, args]);
async function start() {
    const srv = net.createServer();
    await new Promise(r => srv.listen(0, '127.0.0.1', r));
    port = srv.address().port;
    await new Promise(r => srv.close(r));
    env.WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS = '--remote-debugging-port=' + port + ' --disable-background-timer-throttling --disable-renderer-backgrounding --disable-backgrounding-occluded-windows';
    const fd = fs.openSync(join(work, 'app.log'), 'a');
    app = spawn(exe, [], { env, stdio: ['ignore', fd, fd], windowsHide: true });
    fs.closeSync(fd);
    assert(app.pid && !pids.has(app.pid));
    if (profile) {
        assert.equal(app.spawnfile,exe);
        assert.equal(binary(),identity);
        fs.appendFileSync(join(run,'launches'),JSON.stringify({profile,identity,pid:app.pid})+'\n');
    }
    pids.add(app.pid);
    for (let i = 0; i < 95; i++) {
        if (app.exitCode != null)
            throw Error('exit ' + app.exitCode);
        try {
            br = await chromium.connectOverCDP('http://127.0.0.1:' + port, { timeout: 1000 });
            break;
        }
        catch {
            await sleep(250);
        }
    }
    assert(br, 'app startup');
    page = br.contexts()[0].pages()[0] || await br.contexts()[0].waitForEvent('page');
    await page.waitForFunction(() => !!window.__CLEARROLL_TEST__?.waitForHostReady);
    const hello = await send(async () => (await window.__CLEARROLL_TEST__.waitForHostReady()).hello);
    assert.equal(hello.api.toLowerCase(), 'vulkan');
    page.on('pageerror', e => rep.errors.push(String(e)));
}
const pids = new Set();
const mark = (n, details = {}) => { fs.appendFileSync(join(run, 'steps.jsonl'), JSON.stringify({ n, ...details }) + '\n'); };
const wait = async (f) => {
    for (let n = 0; n < 300; n++) {
        if (await f())
            return;
        await sleep(50);
    }
    throw Error('barrier timeout');
};
const snapshot = () => invoke('sidecar_load', { image, snapshot: true });
async function open() {
    await send(async (image) => { const b = window.__CLEARROLL_TEST__; b.setSettings({ previewGamut: 'srgb', language: 'english' }); b.showModule('develop'); await b.openPaths([image]); await b.waitForRender(0, 60000); }, image);
    await page.waitForFunction(image => {
        const b = window.__CLEARROLL_TEST__, s = b.getState(), e = window.__spk.sessionStore.getState();
        return e.selection === image && !s.batchExporting && !s.redecoding && !s.developing && !e.nativeSizePending && !!s.engineSession && !!s.print && !e.savingEdits;
    }, image, { timeout: 60000, polling: 120 });
    await sleep(700);
}
async function finish(force = false) {
    if (force)
        assert(app.kill());
    await wait(() => app.exitCode !== null || app.signalCode !== null);
    if (force)
        assert(app.signalCode || app.exitCode !== 0);
    else
        assert.equal(app.exitCode, 0);
    await br.close().catch(() => { });
    app = br = page = null;
}
const shape = async () => send(() => { const b = window.__CLEARROLL_TEST__, e = window.__spk.sessionStore.getState(), s = b.getFullSidecar(); return [s.adjustments.exposure, s.geometry.quarterTurns, !!e.savingEdits]; });
const flag = name => fs.writeFileSync(join(root, name), '1', { flag: 'wx' });
const sign = name => wait(() => fs.existsSync(join(root, name)));
const probe = (action, arg = {}) => invoke('crash_draft', { image, action, arg });
const close = async () => {
    await invoke('plugin:window|close', { label: 'main' }).catch(() => { });
    await finish();
};
const dbPath = join(root, 'draft.sqlite');
function latest() {
    const db = new DatabaseSync(dbPath, { readOnly: true });
    try {
        assert.equal(db.prepare("PRAGMA quick_check").get().quick_check, 'ok');
        const r = db.prepare("SELECT seq,body,closed FROM slot WHERE id=1").get();
        if (gesture) {
            const temp = db.prepare("SELECT * FROM gesture WHERE id=1").get();
            if (temp) {
                assert.equal(temp.parent, r.seq);
                assert.equal(r.closed, 0);
                if (temp.tick > 0)
                    return { seq: r.seq, body: JSON.parse(temp.body), tick: temp.tick, closed: 0 };
                assert.deepEqual([temp.tick, temp.body], [-1, null]);
            }
        }
        return { seq: r.seq, body: JSON.parse(r.body), closed: r.closed };
    }
    finally {
        db.close();
    }
}
function expected(initial, ev, q) {
    const full = structuredClone(initial);
    full.adjustments.exposure = ev;
    full.geometry.quarterTurns = q;
    if (q === 2)
        full.params.filmEdge.framing = full.params.dateBack.framing = '0.000000,0.000000,1.000000,1.000000,0.0000,2,0,0';
    return full;
}
function verifyDraft(initial, row, check = null) {
    assert.equal(row.closed, 0);
    const doc = structuredClone(row.body);
    assert(doc._spkRevision);
    delete doc._spkRevision;
    const ev = doc.adjustments.exposure, q = doc.geometry.quarterTurns;
    assert.deepEqual(doc, expected(initial, ev, q));
    if (check) check(row.seq, ev, q);
    else assert([[.625, 0], [.875, 0], [.875, 2], [1, 2]].some(([x, y]) => x === ev && y === q));
    return { ev, q, seq: row.seq };
}
async function stopAtBarrier(before, disk, stamp, baseStamp) {
    const live = await send(() => {
        const b = window.__CLEARROLL_TEST__, s = window.__spk.sessionStore;
        b.setAdjustments({ exposure: .875 });
        b.setGeometry({ quarterTurns: 2 });
        b.setAdjustments({ exposure: 1 });
        const e = s.getState();
        return [e.sidecar.adjustments.exposure, e.sidecar.geometry.quarterTurns, e.savingEdits];
    });
    assert.deepEqual(live, [1, 2, true]);
    let visible = null;
    if (!control && mode !== 'instant') {
        if (mode === 'before' || mode === 'after')
            await sign(mode === 'before' ? 'uncommitted' : 'committed');
        else
            await send(() => window.__draftStudy.tail);
        const ack = await send(() => [window.__draftStudy.ack, window.__draftStudy.failed]);
        assert.equal(ack[1], false);
        visible = latest();
        const v = verifyDraft(before.raw, visible);
        assert.equal(v.ev, mode === 'before' ? .875 : 1);
        assert.equal(v.q, 2);
        if (mode === 'after')
            assert(ack[0] < v.seq);
        else
            assert.equal(ack[0], v.seq);
        assert.deepEqual(disk(), before.raw);
        assert.deepEqual(stamp(), baseStamp);
        mark('visible', { ...v, ack: ack[0] });
        if (mode === 'published') {
            flag('release-held');
            await sign('replaced');
            assert.deepEqual(disk(), expected(before.raw, .625, 0));
        }
        assert.deepEqual(await shape(), live);
    }
    // No file read, sleep or acknowledgement between the edit reply and the immediate kill.
    await finish(true);
    return { live, visible };
}
async function runTrial() {
    flag('study');
    await start();
    mark('host-ready');
    const seed = JSON.parse(fs.readFileSync(join(run, 'seed.json'), 'utf8').replace(/^\uFEFF/, ''));
    const init = seed[raw ? 'B' : 'A'].raw;
    delete init.source;
    init.adjustments.exposure = .25;
    init.geometry.quarterTurns = 0;
    if (gesture || slide) init.processVersion = 2;
    const prior = await snapshot();
    assert(!prior.raw);
    await invoke('sidecar_save', { image, sidecar: { ...init, _spkRevision: prior.token }, receipt: true });
    await open();
    const before = await snapshot();
    assert.deepEqual(await shape(), [.25, 0, false]);
    mark('open');
    if (gesture || slide) await require('./slide.cjs').prepare(page, gesture ? 'slide_fit_ab' : mode);
    const record = before.token.key;
    const disk = () => JSON.parse(fs.readFileSync(record, 'utf8'));
    const stamp = () => { const st = fs.statSync(record, { bigint: true }); return [st.ino, st.mtimeNs, st.ctimeNs]; };
    const baseStamp = stamp();
    if (!control) {
        assert.equal(await probe('start'), 'ready');
        await send(image => { window.__draftStudy = { image, tail: Promise.resolve(), ack: 0, failed: false }; }, image);
    }
    flag(mode);
    flag('arm');
    await send(() => window.__CLEARROLL_TEST__.setAdjustments({ exposure: .625 }));
    await sign('held');
    assert.deepEqual(await shape(), [.625, 0, true]);
    assert.deepEqual(disk(), before.raw);
    if (!control) {
        await wait(() => send(() => window.__draftStudy.ack > 0));
        assert.equal(verifyDraft(before.raw, latest()).ev, .625);
    }
    const earlier = mode === 'newer' ? await probe('inspect') : null;
    mark('held');
    let visible = null, check = null, live;
    if (stream || slide || gesture) {
        const driver = decision ? require('./decision.cjs') : gesture ? require('./gesture.cjs') : slide ? require('./slide.cjs') : require('./stream.cjs');
        const windowDrag = windowMode && (async args => {
            const result = await require('./window.cjs').drag({
                ...args, mode:windowMode, pid:app.pid, br, send, sleep, chromium, port
            });
            if (result.br !== br) {
                br = result.br;
                page = result.page;
                page.on('pageerror', e => rep.errors.push(String(e)));
            }
            return {page, record:result.record};
        });
        const result = await driver.trial({ mode, page, send, image, flag, finish, mark, windowDrag,
            sign, probe, invoke, before, expected, close, start, open, snapshot, shape, wait,
            dbPath, latest, verify: (row, check) => verifyDraft(before.raw, row, check), sleep });
        check = result.check;
        live = result.live;
        fs.writeFileSync(join(run, 'metrics.json'), JSON.stringify(result.metrics), { flag: 'wx' });
        if (result.switched) { mark('pass', { state: 'switched', saved: live[0] }); return; }
    } else {
        ({ live, visible } = await stopAtBarrier(before, disk, stamp, baseStamp));
    }
    const saved = mode === 'published' ? .625 : .25, priorFile = expected(before.raw, saved, 0);
    assert.deepEqual(disk(), priorFile);
    if (mode !== 'published')
        assert.deepEqual(stamp(), baseStamp);
    const kept = stamp();
    let row = null, v = null;
    if (control)
        assert(!fs.existsSync(dbPath));
    else {
        row = latest();
        if (visible)
            assert.deepEqual(row, visible);
        v = verifyDraft(before.raw, row, check);
        if (row.tick) v.tick = row.tick;
    }
    mark('killed', { live: live[0], saved, draft: v });
    await sleep(800);
    await start();
    await open();
    assert.deepEqual(await shape(), [saved, 0, false]);
    assert.deepEqual((await snapshot()).raw, priorFile);
    assert.deepEqual(stamp(), kept);
    if (control) {
        await close();
        assert.deepEqual(stamp(), kept);
        assert.deepEqual(disk(), before.raw);
        mark('pass', { state: 'baseline', saved });
        return;
    }
    const offer = await probe('inspect');
    const preview = structuredClone(row.body);
    delete preview._spkRevision;
    assert.deepEqual(offer.body, preview);
    assert.equal(offer.seq, row.seq);
    assert.equal(offer.state, mode === 'published' ? 'review' : row.tick ? 'preview' : 'available');
    assert.equal(offer.tick, row.tick);
    await sleep(700);
    assert.deepEqual(await probe('inspect'), offer);
    assert.deepEqual(stamp(), kept);
    assert.deepEqual(latest(), row);
    assert.deepEqual(await shape(), [saved, 0, false]);
    mark('offer', { state: offer.state, ev: v.ev, q: v.q });
    if (['rival', 'source', 'published', 'temp_rival'].includes(mode)) {
        if (mode !== 'published') {
            // A separate process atomically replaces the file with byte-identical content.
            const target = mode === 'source' ? image : record;
            const other = require('node:child_process').spawnSync(process.execPath, ['-e',
                "const fs=require('node:fs'),p=process.argv[1],q=p+'.copy';fs.copyFileSync(p,q,fs.constants.COPYFILE_EXCL);fs.renameSync(q,p)", target], { windowsHide: true, timeout: 5000 });
            assert.equal(other.status, 0);
            if (mode === 'rival' || mode === 'temp_rival')
                assert.notDeepEqual(stamp(), kept);
        }
        const theirs = stamp();
        const refused = await probe('restore', offer.choice ?? {});
        const checked = await probe('inspect');
        if (mode === 'temp_rival') {
            assert(row.tick && offer.state === 'preview');
            const prior = expected(before.raw, .6875, 2);
            assert.deepEqual(checked, {state: 'review', body: prior, seq: row.seq});
            assert.deepEqual(refused, checked);
            assert.deepEqual(latest(), row);
            await close();
            assert.deepEqual(disk(), priorFile);
            assert.deepEqual(stamp(), theirs);
            mark('pass', {state: 'review', saved});
            return;
        }
        const review = mode === 'source' ? { state: 'review' }
            : { state: 'review', body: preview, seq: row.seq };
        assert.deepEqual(refused, review);
        assert.deepEqual(checked, review);
        mark('blocked', {body: Boolean(checked.body), choice: Boolean(checked.choice)});
        await close();
        assert.deepEqual(disk(), priorFile);
        assert.deepEqual(stamp(), theirs);
        assert.deepEqual(latest(), row);
        mark('pass', { state: 'review', saved });
        return;
    }
    if (earlier) {
        assert(earlier.seq < row.seq);
        assert.equal(earlier.body.adjustments.exposure, .625);
        await assert.rejects(probe('restore', earlier.choice), /invalid or stale choice/);
        assert.deepEqual(stamp(), kept);
        assert.deepEqual(latest(), row);
        mark('newer', {old: earlier.seq, current: row.seq});
    }
    const stale = structuredClone(offer.choice);
    stale[0]--;
    await assert.rejects(probe('restore', stale), /invalid or stale choice/);
    assert.deepEqual(stamp(), kept);
    assert.deepEqual(latest(), row);
    if (mode === 'restore') {
        flag('interrupt-restore');
        const requested = probe('restore', offer.choice).catch(() => { });
        await sign('restoring');
        await finish(true);
        await requested;
        assert.deepEqual(latest(), row);
    }
    else {
        assert.deepEqual(await probe('restore', offer.choice), { state: 'restored', seq: row.seq });
        const confirmed = stamp();
        assert.equal((await probe('restore', offer.choice)).state, 'empty');
        assert.deepEqual(latest(), { seq: row.seq, body: null, closed: 1 });
        await close();
        assert.deepEqual(stamp(), confirmed);
    }
    const applied = expected(before.raw, v.ev, v.q), finalStamp = stamp();
    assert.deepEqual(disk(), applied);
    await sleep(800);
    await start();
    await open();
    assert.deepEqual((await snapshot()).raw, applied);
    assert.deepEqual(await shape(), [v.ev, v.q, false]);
    const status = mode === 'restore' ? 'review' : 'empty';
    assert.equal((await probe('inspect')).state, status);
    assert.equal((await probe('restore', offer.choice)).state, status);
    await close();
    assert.deepEqual(disk(), applied);
    assert.deepEqual(stamp(), finalStamp);
    if (mode === 'restore')
        assert.deepEqual(latest(), row);
    mark('pass', { state: status, saved: v.ev, q: v.q });
}
process.stdin.once('data', data => {
    assert.equal(data.toString().trim(), 'go');
    runTrial().then(() => {
        assert.deepEqual(rep.errors, []);
        process.exit(0);
    }).catch(e => { console.error(e); process.exit(1); });
});
