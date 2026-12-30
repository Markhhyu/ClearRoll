import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { digest, project } from './batch_store.mjs';
import { request } from './writer_store.mjs';
import { proposals, exposure } from './writer_trial.mjs';
import { race } from './writer_race.mjs';
import { isCurrent, publishExact, resolveOwn } from './recovery_record.mjs';

export const liveCases = ['prior', 'own', 'reply', 'unknown', 'same', 'changed',
  'other', 'operation', 'third', 'switch', 'untyped', 'latePrior', 'late', 'lateSame', 'normal', 'single', 'singleSame',
  'normalSame', 'normalChanged'];

export async function live(api, dir, test, initial, versions, db, io, peer) {
  const { createSidecarPersistence, sidecarContent } = api.sidecarPersistence;
  const { encodeSidecar } = api.editorDocument;
  const start = initial.B, owner = randomUUID();
  const state = { selection: 'B', savedGeometry: {}, sidecar: api.sidecar.decodeSidecar(structuredClone(start.raw)) };
  state.sidecar.raw._spkRevision = start.token;
  const queue = createSidecarPersistence({
    get: () => ({ ...state }), set: patch => Object.assign(state, patch), canSave: () => true,
    pendingPairDecodes: new Map(), writePairDecode: () => assert.fail('unexpected pair'),
    noteError: (_key, e) => { throw e; },
  });
  queue.adoptSavedSelection('B', start.raw, null);
  const issued = new Map(), sent = [], notices = [];
  const entered = Promise.withResolvers(), release = Promise.withResolvers();
  const single = test === 'single' || test === 'singleSame';
  const one = single || test === 'reply' || test === 'unknown';
  const intrusion = test === 'normalSame' || test === 'normalChanged';
  const delayed = test.startsWith('late') || test.startsWith('normal');
  const obsolete = test === 'latePrior';
  const normal = test.startsWith('normal');
  const accept = ['own', 'reply', 'normal', 'late', 'single'].includes(test);
  let checked = 0, locked = false, newer, newestPin, earlier, successes = 0;
  function edit(value, serial, link, register = true) {
    const next = exposure(start.raw, value);
    if (serial >= 2) next.geometry.quarterTurns = 2;
    state.sidecar = { ...state.sidecar, adjustments: { ...state.sidecar.adjustments, exposure: value },
      geometry: { ...state.sidecar.geometry, quarterTurns: next.geometry.quarterTurns } };
    const req = request(db.get('B'), serial === 2 ? 'editor' : 'auto', randomUUID(), next,
      { owner, serial, ...link });
    const doc = JSON.parse(JSON.stringify(encodeSidecar(state.sidecar)));
    const token = doc._spkRevision;
    delete doc._spkRevision;
    assert.deepEqual(doc, next);
    issued.set(serial, { req, token });
    if (register) assert.equal(db.register(req), 'registered');
    queue.scheduleSave();
    return req;
  }
  api.transport.notify = (id, s) => {
    assert.equal(id, 'B');
    notices.push([s.adjustments.exposure, s.geometry.quarterTurns]);
  };
  // The harness retains both guards through observation and synchronous
  // queue bookkeeping. Release before a new send, or when the task ends.
  async function lock() {
    if (locked) return;
    await io.call('take', 'B');
    db.hold();
    locked = true;
  }
  async function unlock() {
    if (!locked) return;
    db.release();
    await io.call('release', 'B');
    locked = false;
  }
  api.transport.sidecarSave = async (id, raw) => {
    await unlock();
    const body = JSON.parse(JSON.stringify(raw));
    assert.equal(id, 'B');
    const baseline = body._spkRevision;
    delete body._spkRevision;
    sent.push(body.adjustments.exposure);
    if (sent.length === 2 && obsolete) {
      assert.deepEqual(body, second.next);
      assert.deepEqual(baseline, earlier.token);
      await assert.rejects(io.commit(id, body, earlier), /^Error: stale$/);
      throw Error('EXTERNAL_EDIT_CONFLICT');
    }
    assert.deepEqual(baseline, (await io.read(id)).token);
    if (sent.length === 1) {
      assert.deepEqual(body, first.next);
      entered.resolve();
      await release.promise;
      if (delayed || single) return { token: earlier.token, request: earlier.request };
      const error = Error('EXTERNAL_EDIT_CONFLICT');
      if (test !== 'untyped') error.code = 'RECHECK';
      throw error;
    }
    const req = follow ?? second;
    assert.deepEqual(body, req.next);
    // A queued second send can use a baseline advanced since registration.
    issued.get(req.serial).token = baseline;
    assert.equal(db.submit(req), 'committed');
    const saved = await publishExact(db, io, req);
    if (intrusion) {
      const next = test === 'normalSame' ? req.next : exposure(req.next, -.375);
      const rival = request(db.get('B'), 'editor', randomUUID(), next,
        { owner: randomUUID(), serial: 3, parent: digest(req) });
      assert.equal(db.register(rival), 'registered');
      assert.equal(db.submit(rival), 'committed');
      assert.equal(await db.publish(rival, peer), 'published');
    }
    return { token: saved.token, request: saved.request };
  };
  api.transport.isCurrent = async (...args) => {
    successes++;
    await lock();
    return isCurrent(db, io, issued, ...args);
  };
  api.transport.resolveSave = async (...args) => {
    checked++;
    await lock();
    const proof = await resolveOwn(db, io, issued, ...args);
    if (test === 'third' || test === 'switch') {
      assert.ok(proof);
      if (test === 'switch') {
        queue.adoptSavedSelection('C', initial.C.raw, null);
        queue.adoptSavedSelection('B', start.raw, null);
      }
      // A further UI edit can occur while the storage lock is held.
      newer = edit(1, 3, { parent: digest(second) }, false);
      newestPin = queue.observePendingSave();
    }
    return proof;
  };

  const first = edit(.625, 1);
  const oldPin = queue.observePendingSave();
  let second, follow;
  const active = ['prior', 'own'].includes(test) ? null : queue.flushSave();
  await entered.promise;
  const running = queue.activeWrite;
  assert.ok(running && state.savingEdits && oldPin);
  if (active) assert.equal(active, running);
  if (one) {
    assert.equal(db.submit(first), 'committed');
    if (test === 'unknown') await io.commit('B', first.next, start);
    else earlier = await publishExact(db, io, first);
    if (single) {
      if (test === 'singleSame') {
        await peer.commit('B', first.next, await peer.read('B'));
        assert.notEqual((await io.read('B')).receipt, db.get('B').receipt);
      }
    }
  } else {
    if (delayed) {
      assert.equal(db.submit(first), 'committed');
      earlier = await publishExact(db, io, first);
    }
    const link = delayed ? { parent: digest(first) } : {};
    second = edit(.875, 2, { replaces: digest(first), ...link }, test !== 'operation');
    const actual = test === 'operation' ? { ...second, op: randomUUID() } : second;
    if (actual !== second) assert.equal(db.register(actual), 'registered');
    if (delayed) {
      if (!normal) {
        assert.equal(db.submit(second), 'committed');
        assert.equal(await db.publish(second, io), 'published');
      }
    } else {
      const output = project(api, initial, versions);
      const { batch, C } = proposals(db, output);
      const r = await race(dir, 'owner', { auto: first, editor: actual, batch, C }, null, db);
      assert.ok(['superseded', 'stale'].includes(r.auto.result));
      assert.ok(['preserve', 'stale'].includes(r.batch.result));
      assert.equal(r.editor.result, 'committed');
      assert.equal(r.batch.second, 'committed');
      assert.equal(await db.publish(C, io), 'published');
      assert.deepEqual((await io.read('C')).raw, output.C);
      assert.equal(await db.publish(actual, io), 'published');
    }
    if (test === 'other') {
      const rival = request(db.get('B'), 'editor', randomUUID(), second.next,
        { owner: randomUUID(), serial: 3, parent: digest(second) });
      assert.equal(db.register(rival), 'registered');
      assert.equal(db.submit(rival), 'committed');
      assert.equal(await db.publish(rival, peer), 'published');
    }
    if (['same', 'changed', 'lateSame'].includes(test)) {
      const raw = test === 'changed' ? exposure(second.next, -.375) : second.next;
      await peer.commit('B', raw, await peer.read('B'));
      assert.notEqual((await io.read('B')).receipt, db.get('B').receipt);
    }
  }
  const pin = queue.observePendingSave();
  assert.ok(pin && (one === (pin === oldPin)));
  const before = await io.read('B');
  assert.deepEqual(before.raw, test === 'changed' ? exposure(second.next, -.375) : (normal ? first : second ?? first).next);
  assert.equal(queue.activeWrite, running);
  release.resolve();
  try {
    assert.equal(await running, accept);
  } finally {
    await unlock();
  }
  if (newer) {
    assert.equal(db.register(newer), 'registered');
    assert.deepEqual(db.get('B').draft.raw, newer.next);
    assert.ok(newestPin && !newestPin.stamp);
  }
  assert.equal(successes, normal ? 2 : single || (delayed && !obsolete) ? 1 : 0);
  assert.equal(checked, ['prior', 'untyped', 'latePrior', 'normal', 'single'].includes(test) ? 0 : 1);
  const disk = await io.read('B');
  if (normal) assert.deepEqual(disk.raw, test === 'normalChanged' ? exposure(second.next, -.375) : second.next);
  else assert.deepEqual(disk, before);
  const rev = intrusion ? 3 : test === 'other' || delayed ? 2 : 1;
  assert.equal(db.get('B').rev, rev);
  assert.equal(!!db.get('B').pending, test === 'unknown');
  assert.equal(!!state.externalEditConflict, !accept && test !== 'switch');
  assert.equal(queue.hasPendingWrites, !accept);
  assert.equal(state.savingEdits, false);
  assert.equal(!!state.lastSavedAt, accept);
  const calls = normal || obsolete ? [.625, .875] : [.625];
  assert.deepEqual(sent, calls);
  assert.equal(state.sidecar.adjustments.exposure, (newer ?? second ?? first).next.adjustments.exposure);
  const saved = accept ? disk : obsolete || intrusion ? earlier : start;
  assert.equal(queue.documentContent('B'), sidecarContent(saved.raw));
  assert.deepEqual(state.sidecar.raw._spkRevision, saved.token);
  if (!one) assert.equal(oldPin.stamp, undefined);
  if (accept) assert.ok(disk.token.stamp);
  assert.equal(pin.stamp, accept ? disk.token.stamp : undefined);
  const expected = normal || obsolete ? [[.625, start.raw.geometry.quarterTurns]] : [];
  if (accept) expected.push([disk.raw.adjustments.exposure, disk.raw.geometry.quarterTurns]);
  assert.deepEqual(notices, expected);
  if (obsolete || intrusion) assert.equal(state.savedGeometry.B.quarterTurns, start.raw.geometry.quarterTurns);
  else assert.deepEqual(state.savedGeometry, accept ? { B: state.sidecar.geometry } : {});
  if (accept) {
    assert.ok(await queue.flushSave());
    assert.deepEqual(await io.read('B'), disk);
    assert.equal(sent.length, calls.length);
    follow = edit(1, one ? 2 : 3, { parent: digest(second ?? first) });
    const count = successes;
    try { assert.ok(await queue.flushSave()); } finally { await unlock(); }
    assert.equal(successes, count + 1);
    assert.deepEqual(sent, [...calls, 1]);
    assert.equal(notices.length, expected.length + 1);
    assert.deepEqual((await io.read('B')).raw, follow.next);
    assert.equal(db.get('B').rev, rev + 1);
    assert.equal(db.get('B').pending, null);
    assert.ok(!queue.hasPendingWrites);
  }
  queue.discardPendingWrites();
  db.check();
  assert.deepEqual((await io.read('A')).raw, initial.A.raw);
  console.log('PASS live', test, 'adopt', accept, 'sends', sent.length, 'rev', db.get('B').rev);
}
