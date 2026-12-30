// Each actor has its own process and SQLite connection. The parent freezes
// the common read point and never retries an unconfirmed attempt.
import assert from 'node:assert/strict';
import { fork } from 'node:child_process';
import { once } from 'node:events';
import { digest, openStudy } from './batch_store.mjs';
import { openWriters } from './writer_store.mjs';

export const actors = ['auto', 'editor', 'batch'];

async function worker() {
  const alarm = setTimeout(() => process.exit(80), 20000);
  const [{ dir, policy, req, other }] = await once(process, 'message');
  const original = policy === 'replacement';
  const db = original ? openStudy(dir, 'sqlite', false, 8000) : openWriters(dir);
  try {
    const snapshot = original ? db.read() : db.get('B');
    const raw = original ? db.document('B') : snapshot.raw;
    const history = original ? snapshot.rows.B.events : db.history('B');
    assert.equal(digest(raw), req.before);
    const rev = original ? snapshot.rows.B.seq : snapshot.rev;
    assert.equal(rev, req.base);
    assert.equal(original ? snapshot.rows.B.photo : snapshot.photo, req.photo);
    process.send({ ready: digest([snapshot, history, raw]), pid: process.pid });
    const [go] = await once(process, 'message');
    assert.equal(go, 'go');
    process.send({ attempt: true });
    let result;
    if (original) {
      // Negative control: reuse #521's single-writer replacement with three
      // stale copies. No production entry or native file is called by this arm.
      const row = snapshot.rows.B;
      row.generation = 'B-' + (++row.seq);
      row.current = digest(req.next);
      row.pending = true;
      row.events = [{ kind: 'dispatch' }, { kind: 'commit', generation: row.generation }];
      row.writer = req.actor;
      db.save(snapshot, { B: req.next });
      result = 'committed';
    } else {
      result = db.submit(req, policy);
    }
    const second = other ? db.submit(other, policy) : null;
    process.send({ result, second });
  } finally {
    db.close();
    clearTimeout(alarm);
    process.disconnect();
  }
}

function launch(config) {
  const child = fork(import.meta.filename, ['--writer'], {
    stdio: ['ignore', 'ignore', 'inherit', 'ipc'], windowsHide: true, timeout: 25000,
  });
  const exit = once(child, 'exit');
  const messages = [];
  const pending = [];
  child.on('message', msg => {
    if (pending.length) pending.shift()(msg);
    else messages.push(msg);
  });
  function receive() {
    if (messages.length) return Promise.resolve(messages.shift());
    return Promise.race([
      new Promise(resolve => pending.push(resolve)),
      exit.then(() => { throw Error('missing writer receipt'); }),
    ]);
  }
  child.send(config);
  return { child, exit, receive };
}

export async function race(dir, policy, requests, order, db) {
  assert.ok(['replacement', 'revision', 'owner'].includes(policy));
  if (order) assert.deepEqual([...order].sort(), [...actors].sort());
  const jobs = {};
  const results = {};
  try {
    for (const actor of actors) {
      jobs[actor] = launch({ dir, policy, req: requests[actor],
        other: actor === 'batch' && policy === 'owner' ? requests.C : null });
    }
    const ready = await Promise.all(actors.map(actor => jobs[actor].receive()));
    assert.equal(new Set(ready.map(r => r.pid)).size, 3);
    assert.equal(new Set(ready.map(r => r.ready)).size, 1);
    assert.ok(ready.every((r, i) => r.ready && r.pid === jobs[actors[i]].child.pid));
    async function start(actor) {
      jobs[actor].child.send('go');
      assert.equal((await jobs[actor].receive()).attempt, true);
    }
    async function finish(actor) {
      results[actor] = await jobs[actor].receive();
      assert.deepEqual(await jobs[actor].exit, [0, null]);
    }
    if (order) {
      for (const actor of order) {
        await start(actor);
        await finish(actor);
      }
    } else {
      // All three clients signal their attempt before the parent releases
      // its reserved lock. This asserts overlap, not the scheduler's order.
      db.hold();
      try { await Promise.all(actors.map(start)); } finally { db.release(); }
      await Promise.all(actors.map(finish));
    }
    return results;
  } finally {
    for (const { child } of Object.values(jobs)) {
      if (child.exitCode === null && child.signalCode === null) child.kill();
    }
    await Promise.allSettled(Object.values(jobs).map(job => job.exit));
  }
}

if (process.argv[2] === '--writer' && process.send) await worker();
