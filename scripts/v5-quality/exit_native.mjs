// Each case has a separate Node editor, SQLite database and Rust clients.
// The parent forces only its own test child out at an acknowledged barrier.
import assert from 'node:assert/strict';
import { fork } from 'node:child_process';
import { once } from 'node:events';
import { constants, copyFileSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { setTimeout as sleep } from 'node:timers/promises';
import { loadProduct } from './print_style.mjs';
import { client } from './writer_client.mjs';
import { openWriters } from './writer_store.mjs';
import { inspect, confirm } from './recovery_record.mjs';
import { cases, trial } from './exit_live.mjs';

const [base, phase, name] = process.argv.slice(2);
const workspace = test => join(base, 'exit-' + test);

async function run(step, test = '') {
  const stop = ['ramBefore', 'ramAfter', 'splitBefore', 'splitAfter', 'early'].includes(test);
  const child = fork(import.meta.filename, [base, step, test], {
    stdio: ['ignore', 'inherit', 'inherit', 'ipc'], timeout: 35000, windowsHide: true,
  });
  const exit = once(child, 'exit');
  let barrier;
  child.once('message', msg => {
    assert.ok(stop && msg.barrier === test && msg.pids.length === 2);
    barrier = msg;
    assert.ok(child.kill('SIGKILL'));
  });
  const [code, signal] = await exit;
  if (!stop) return assert.equal(code, 0, step + ' ' + test);
  assert.ok(barrier && (signal === 'SIGKILL' || (code !== null && code !== 0)));
  // The native children exit on stdin EOF. No old process may service reopens.
  for (const pid of barrier.pids) {
    const gone = () => {
      try { process.kill(pid, 0); return false; }
      catch (e) { if (e.code === 'ESRCH') return true; throw e; }
    };
    for (let i = 0; i < 100 && !gone(); ++i) await sleep(20);
    assert.ok(gone());
  }
  console.log('STOP', test, 'editor and native clients exited');
}

async function start(api) {
  assert.ok(cases.includes(name));
  const { seed } = await import('./batch_fixture.mjs');
  const dir = workspace(name);
  mkdirSync(dir);
  mkdirSync(join(dir, 'Sidecars'));
  writeFileSync(join(dir, 'private-test'), '1', { flag: 'wx' });
  for (const id of 'ABC') {
    const file = id + '.png';
    copyFileSync(join(base, file), join(dir, file), constants.COPYFILE_EXCL);
  }
  const io = client(dir), peer = client(dir);
  try {
    const initial = structuredClone(seed);
    initial.B.raw = JSON.parse(JSON.stringify(api.editorDocument.encodeSidecar(api.sidecar.decodeSidecar(initial.B.raw))));
    for (const id of 'ABC') initial[id] = await io.commit(id, initial[id].raw, await io.read(id));
    await trial(api, dir, name, initial, io, peer);
  } finally { await Promise.all([io.close(), peer.close()]); }
}

async function reopen(api, test) {
  const dir = workspace(test), io = client(dir);
  const file = join(dir, 'writers.sqlite');
  const output = join(dir, 'choice');
  const before = readFileSync(file);
  const db = openWriters(dir);
  try {
    const disk = await io.read('B');
    const row = db.get('B');
    const v = await inspect(db, io);
    const repaired = phase === 'verify' && test === 'splitBefore';
    const review = ['ramAfter', 'splitAfter', 'missing', 'rival'].includes(test);
    const lag = ['ramBefore', 'splitBefore', 'early'].includes(test) && !repaired;
    const late = test === 'late';
    const newer = ['splitBefore', 'splitAfter', 'missing', 'rival'].includes(test) && !repaired;
    const draft = late ? 1.125 : test === 'early' ? .875 : newer ? 1 : null;
    assert.equal(v.kind, review ? 'review' : lag ? 'publish' : late ? 'restore' : 'clean');
    assert.equal(!!row.pending, lag || (review && test !== 'rival'));
    assert.equal(row.rev, lag || review ? 1 : test === 'guard' ? 3 : 2);
    assert.equal(row.draft?.raw.adjustments.exposure ?? null, draft);
    const first = db.history('B')[0].pre;
    const expected = (ev, turns) => {
      const raw = structuredClone(first);
      raw.adjustments.exposure = ev;
      if (turns) raw.geometry.quarterTurns = turns;
      return raw;
    };
    const ev = lag ? .25 : review ? .625 : test === 'guard' ? 1.125 : 1;
    assert.deepEqual(disk.raw, expected(ev, ev >= 1 ? 2 : 0));
    assert.deepEqual(row.raw, lag ? expected(.625, 0) : disk.raw);
    if (draft) {
      const next = expected(draft, draft === .875 ? 1 : 2);
      assert.deepEqual(row.draft.raw, next);
      const preview = review ? v.preview : v.draft.next;
      assert.deepEqual(preview, next);
      const edit = api.sidecar.decodeSidecar(structuredClone(preview));
      assert.deepEqual(JSON.parse(JSON.stringify(api.editorDocument.encodeSidecar(edit))), next);
    }
    for (const id of 'AC') {
      assert.equal(db.get(id).rev, 0);
      assert.deepEqual((await io.read(id)).raw, db.get(id).raw);
    }
    assert.deepEqual(await io.read('B'), disk);
    assert.deepEqual(readFileSync(file), before);
    if (phase === 'preview' && test === 'splitBefore') {
      assert.ok(v.ticket);
      writeFileSync(output, v.ticket, { flag: 'wx' });
    }
    if (phase === 'recover') {
      const choice = readFileSync(output, 'utf8');
      assert.equal(await confirm(db, io, choice), 'published');
      assert.equal(await confirm(db, io, choice), 'review');
      const next = await inspect(db, io);
      assert.equal(next.kind, 'restore');
      assert.deepEqual(next.draft, v.draft);
      assert.equal(next.disk.raw.adjustments.exposure, .625);
      assert.equal(await confirm(db, io, next.ticket), 'published');
      assert.equal(await confirm(db, io, next.ticket), 'review');
      console.log('RECOVER two separate confirmations');
    } else {
      if (review) {
        assert.equal(v.ticket, undefined);
        assert.equal(await confirm(db, io, 'invalid'), 'review');
      }
      assert.deepEqual(readFileSync(file), before);
      assert.deepEqual(await io.read('B'), disk);
      console.log('PASS', phase, test, v.kind, 'disk', ev, 'draft', draft, 'rev', row.rev);
    }
  } finally { db.close(); await io.close(); }
}

if (!phase) {
  for (const test of cases) await run('live', test);
  for (const step of ['preview', 'recover', 'verify']) await run(step);
  console.log('TOTAL', cases.length, 'cases including 5 forced exits');
} else {
  const live = phase === 'live';
  const api = await loadProduct(base, {
    persistence: true, queueCandidate: true, closing: name === 'guard' ? 'guard' : live,
  });
  if (live) await start(api);
  else {
    assert.ok(['preview', 'recover', 'verify'].includes(phase));
    for (const test of phase === 'recover' ? ['splitBefore'] : cases) await reopen(api, test);
  }
}
