// Exercise the pinned product's actual debounce/flush loop and editor encoder.
// Session and notifications are test doubles. A local native adapter is optional.
import assert from 'node:assert/strict';
import { seed, versions } from './batch_fixture.mjs';
import { digest, project } from './batch_store.mjs';
import { openWriters, request } from './writer_store.mjs';
import { proposals } from './writer_trial.mjs';
import { race } from './writer_race.mjs';

const clone = structuredClone;

export async function queueTrial(api, dir, when, native, fixture = seed) {
  const encode = api.editorDocument.encodeSidecar;
  const decode = api.sidecar.decodeSidecar;
  const data = clone(fixture);
  data.B.raw = JSON.parse(JSON.stringify(encode(decode(data.B.raw))));
  if (native) {
    for (const id of 'ABC') data[id] = await native.commit(id, data[id].raw, await native.read(id));
  }
  const initial = data.B.raw;
  const output = project(api, data, versions);
  const disk = clone(data);
  const state = { selection: 'B', savedGeometry: {}, sidecar: decode(clone(initial)) };
  state.sidecar.raw._spkRevision = { stamp: disk.B.receipt };
  const io = native ?? {
    read: async id => clone(disk[id]),
    async commit(id, raw, before) {
      assert.deepEqual(before, disk[id]);
      disk[id] = { photo: before.photo, receipt: before.receipt + '*', raw: clone(raw) };
      return clone(disk[id]);
    },
  };
  let db = openWriters(dir, data);
  const publish = async req => {
    assert.equal(await db.publish(req, io), 'published');
    disk[req.id] = await io.read(req.id);
  };
  const { batch, C } = proposals(db, output);
  const queue = api.sidecarPersistence.createSidecarPersistence({
    get: () => state, set: patch => Object.assign(state, patch), canSave: () => true,
    pendingPairDecodes: new Map(), writePairDecode: () => assert.fail('pair'),
    noteError: (_key, error) => { throw error; },
  });
  const sent = [], entered = Promise.withResolvers(), release = Promise.withResolvers();
  let elapsed;
  const owner = 'viewer';
  const during = when === 'during' || when === 'missing';
  const conflict = when === 'before' || when === 'missing' || when === 'race';
  function edit(value, serial) {
    state.sidecar.adjustments = { ...state.sidecar.adjustments, exposure: value };
    const next = clone(initial);
    next.adjustments.exposure = value;
    const actor = serial === 2 && when === 'race' ? 'editor' : 'auto';
    const req = request(db.get('B'), actor, 'save-' + serial, next, { owner, serial });
    if (serial === 2 && during) {
      assert.equal(db.register(req), 'conflict');
      req.parent = digest(first);
      assert.equal(db.register({ ...req, parent: 'wrong' }), 'conflict');
      assert.equal(db.register({ ...req, owner: 'other' }), 'conflict');
    }
    assert.equal(db.register(req), 'registered');
    queue.scheduleSave();
    return req;
  }
  let second;
  api.transport.sidecarSave = async (id, raw) => {
    const index = sent.length;
    const req = index === 0 ? first : second;
    assert.equal(id, 'B');
    const body = JSON.parse(JSON.stringify(raw));
    const token = body._spkRevision;
    delete body._spkRevision;
    assert.deepEqual(body, req.next);
    assert.equal(token.stamp, disk.B.receipt);
    sent.push(body.adjustments.exposure);
    if (index === 0) {
      elapsed = performance.now() - started;
      if (when === 'before' || when === 'race') {
        entered.resolve();
        await release.promise;
        if (when === 'before') assert.equal(db.submit(req), 'superseded');
        // Real queue has no superseded-draft result. A fake success would
        // bless a write that never happened.
        throw Error('EXTERNAL_EDIT_CONFLICT');
      }
    }
    assert.equal(db.submit(req), 'committed');
    if (index === 0 && during) {
      entered.resolve();
      await release.promise;
      if (when === 'missing') {
        const lost = { read: io.read, async commit(...args) {
          disk.B = await io.commit(...args);
          throw Error('missing');
        } };
        await assert.rejects(db.publish(req, lost), /^Error: missing$/);
        throw Error('EXTERNAL_EDIT_CONFLICT');
      }
    }
    await publish(req);
    const stamp = disk.B.receipt;
    if (index === 0 && !during) {
      entered.resolve();
      await release.promise;
    }
    return { token: { stamp } };
  };
  const started = performance.now();
  const first = edit(.625, 1);
  await entered.promise;
  assert.ok(elapsed >= 450 && state.savingEdits);
  const active = queue.activeWrite;
  second = edit(.875, 2);
  assert.equal(queue.activeWrite, active);
  if (during) {
    assert.equal(db.submit(second), 'unpublished');
    const observer = openWriters(dir);
    assert.deepEqual(observer.get('B').draft.raw, second.next);
    assert.equal(observer.get('B').pending.op, first.op);
    assert.deepEqual(observer.get('B').raw, first.next);
    observer.close();
  }
  if (when === 'race') {
    // Hold the actual first flush open. Its serialized input has been checked
    // above. Dispatch that request, the newer edit and the original group.
    const outcomes = await race(dir, 'owner', { auto: first, editor: second, batch, C }, null, db);
    assert.ok(['superseded', 'stale'].includes(outcomes.auto.result));
    assert.ok(['preserve', 'stale'].includes(outcomes.batch.result));
    assert.equal(outcomes.editor.result, 'committed');
    assert.equal(outcomes.batch.second, 'committed');
    assert.equal(queue.activeWrite, active);
    await publish(second);
    console.log('Overlap', outcomes.auto.result, outcomes.editor.result, outcomes.batch.result, outcomes.batch.second);
  } else {
    assert.equal(db.submit(batch), when === 'before' ? 'preserve' : 'stale');
    assert.equal(db.submit(C), 'committed');
  }
  await publish(C);
  release.resolve();
  assert.equal(await active, !conflict);
  assert.equal(state.sidecar.adjustments.exposure, .875);
  assert.equal(!!state.externalEditConflict, conflict);
  assert.equal(queue.hasPendingWrites, conflict);
  db.close();
  if (native) {
    await native.reopen();
    for (const id of 'ABC') {
      const current = await io.read(id);
      assert.deepEqual(current.raw, disk[id].raw);
      assert.equal(current.receipt, disk[id].receipt);
    }
  }
  db = openWriters(dir);
  db.check();
  const b = db.get('B');
  assert.equal(digest(b.raw), digest(disk.B.raw));
  assert.deepEqual(disk.C.raw, output.C);
  assert.deepEqual(disk.A.raw, data.A.raw);
  if (when === 'race') {
    assert.deepEqual(sent, [.625]);
    assert.equal(b.rev, 1);
    assert.deepEqual(db.history('B').map(e => e.actor), ['editor']);
    assert.deepEqual(b.raw, second.next);
    assert.equal(b.pending, null);
    assert.equal(b.draft, null);
    assert.notEqual(state.sidecar.raw._spkRevision.stamp, disk.B.receipt);
  } else if (when === 'missing') {
    assert.deepEqual(sent, [.625]);
    assert.deepEqual(b.raw, first.next);
    assert.equal(b.pending.op, first.op);
    assert.deepEqual(b.draft.raw, second.next);
    assert.equal(await db.publish(first, io), 'review');
    assert.equal(db.submit(second), 'unpublished');
    assert.equal(b.rev, 1);
  } else if (when === 'before') {
    assert.deepEqual(sent, [.625]);
    assert.deepEqual(b.raw, initial);
    assert.deepEqual(b.draft.raw, second.next);
    assert.equal(b.rev, 0);
  } else {
    assert.deepEqual(sent, [.625, .875]);
    assert.deepEqual(b.raw, second.next);
    assert.equal(b.draft, null);
    assert.equal(b.rev, 2);
    assert.equal(state.sidecar.raw._spkRevision.stamp, disk.B.receipt);
  }
  db.close();
  console.log('Pinned queue', when, Math.round(elapsed), 'ms, sends', sent.length,
    'durable revisions', b.rev, 'draft retained', !!b.draft, 'queue conflict', conflict);
}
