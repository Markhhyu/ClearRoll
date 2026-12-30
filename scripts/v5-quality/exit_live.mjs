// Real pinned save queue, close handler and native files. The selection,
// close event, UI input, warning dialog and transport timing are controlled.
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { DatabaseSync } from 'node:sqlite';
import { join } from 'node:path';
import { digest } from './batch_store.mjs';
import { openWriters, request } from './writer_store.mjs';
import { isCurrent, resolveOwn } from './recovery_record.mjs';

export const cases = [
  'wait', 'ramBefore', 'ramAfter', 'split', 'splitBefore', 'splitAfter',
  'early', 'missing', 'rival', 'late', 'guard',
];
const stopping = new Set(['ramBefore', 'ramAfter', 'splitBefore', 'splitAfter', 'early']);
const conflict = new Set(['missing', 'rival']);

function probeSql(dir, split) {
  const sql = new DatabaseSync(join(dir, 'writers.sqlite'));
  try {
    sql.exec('PRAGMA busy_timeout=0');
    if (split) sql.exec('BEGIN IMMEDIATE; ROLLBACK');
    else assert.throws(() => sql.exec('BEGIN IMMEDIATE'), e => e.errcode === 5);
  } finally { sql.close(); }
}

export async function trial(api, dir, test, data, io, peer) {
  const split = !['wait', 'ramBefore', 'ramAfter'].includes(test);
  const after = ['ramAfter', 'splitAfter', 'missing'].includes(test);
  const boundary = test === 'guard' || test === 'late';
  const db = openWriters(dir, data);
  const owner = randomUUID(), issued = new Map(), sends = [], warnings = [];
  const held = Promise.withResolvers(), resume = Promise.withResolvers();
  const state = { selection: 'B', savedGeometry: {}, sidecar: api.sidecar.decodeSidecar(structuredClone(data.B.raw)) };
  state.sidecar.raw._spkRevision = data.B.token;
  let editNumber = 0, handler, latest, inject = false, first;
  let lease = false, transaction = false;
  async function protect() {
    if (lease) return;
    await io.call('take', 'B');
    lease = true;
    db.hold();
    transaction = true;
  }
  function endObservation() {
    if (transaction) db.release();
    transaction = false;
  }
  async function unlock() {
    endObservation();
    if (lease) await io.call('release', 'B');
    lease = false;
  }
  const get = () => ({ ...state });
  const queue = api.sidecarPersistence.createSidecarPersistence({
    get, set(patch) {
      // Queue bookkeeping has consumed the receipt. A synchronous listener
      // can now register a new edit without nesting BEGIN on this connection.
      if (patch.savingEdits === false) endObservation();
      Object.assign(state, patch);
      if (patch.savingEdits === false && inject) {
        inject = false;
        edit(1.125, 2);
      }
    },
    canSave: () => true, pendingPairDecodes: new Map(),
    writePairDecode: () => assert.fail('pair'), noteError: (_k, e) => { throw e; },
  });
  queue.adoptSavedSelection('B', data.B.raw, null);
  api.transport.message = async (...args) => { warnings.push(args); };
  api.transport.log = (_level, message) => assert.fail('close exception: ' + message);
  await api.close.attach({
    get, sidecarPersistence: queue, cancelSolve() {}, applyCrop: () => assert.fail('crop'),
    platform: () => api.transport, t: k => k,
    getCurrentWindow: () => ({ onCloseRequested: fn => { handler = fn; } }),
  });
  async function close() {
    let prevented = false;
    await handler({ preventDefault() { prevented = true; } });
    return !prevented;
  }
  function edit(ev, turns, memoryOnly = false) {
    const revision = ++editNumber;
    state.sidecar = { ...state.sidecar,
      adjustments: { ...state.sidecar.adjustments, exposure: ev },
      geometry: { ...state.sidecar.geometry, quarterTurns: turns } };
    const next = structuredClone(data.B.raw);
    next.adjustments.exposure = ev;
    next.geometry.quarterTurns = turns;
    const row = db.get('B'), parent = db.history('B').at(-1);
    latest = request(row, 'auto', randomUUID(), next, {
      owner, serial: row.serial + 1, edit: revision, ...(parent ? { parent: parent.request } : {}),
    });
    issued.set(revision, { req: latest, token: state.sidecar.raw._spkRevision });
    if (!memoryOnly) assert.equal(db.register(latest), 'registered');
    queue.scheduleSave();
    return latest;
  }

  let probes = 0;
  api.transport.isCurrent = async (...args) => {
    const probe = test === 'split' && sends.length === 2;
    const rival = probe && await peer.read('B');
    await protect();
    const valid = await isCurrent(db, io, issued, ...args);
    if (probe) {
      assert.ok(valid);
      await assert.rejects(peer.commit('B', rival.raw, rival), /^Error: busy$/);
      probes++;
    }
    return valid;
  };
  api.transport.resolveSave = async (...args) => {
    await protect();
    return resolveOwn(db, io, issued, ...args);
  };
  api.transport.sidecarSave = async (id, raw) => {
    await unlock();
    const doc = JSON.parse(JSON.stringify(raw));
    const req = sends.length === 0 ? first : latest;
    assert.equal(id, 'B');
    assert.deepEqual(doc._spkRevision, (await io.read(id)).token);
    issued.get(req.edit).token = doc._spkRevision;
    delete doc._spkRevision;
    assert.deepEqual(doc, req.next);
    sends.push(doc.adjustments.exposure);
    if (!split && req !== first) assert.equal(db.register(req), 'registered');
    assert.equal(db.submit(req), 'committed');
    let saved;
    const gated = { ...io, async commit(...args) {
      if (req === first && !after) { held.resolve(); await resume.promise; }
      saved = await io.commit(...args);
      if (req === first && after) {
        held.resolve();
        await resume.promise;
        if (test === 'missing') throw Error('EXTERNAL_EDIT_CONFLICT');
      }
      return saved;
    } };
    if (split) assert.equal(await db.publishLeased(req, gated), 'published');
    else {
      await io.call('take', id);
      try { assert.equal(await db.publish(req, gated), 'published'); }
      finally { await io.call('release', id); }
    }
    if (test === 'rival' && req === first) await peer.commit(id, saved.raw, await peer.read(id));
    return { token: saved.token, request: digest(req) };
  };
  first = edit(.625, data.B.raw.geometry.quarterTurns);
  const saving = queue.flushSave();
  await Promise.race([held.promise, saving.then(() => assert.fail('publication not reached'))]);
  assert.ok(state.savingEdits);
  probeSql(dir, split);
  await assert.rejects(peer.read('B'), /^Error: busy$/);
  assert.equal((await io.read('B')).raw.adjustments.exposure, after ? .625 : .25);
  const start = performance.now();
  edit(.875, 1, !split);
  if (!split) assert.throws(() => db.register(latest), /within a transaction/);
  edit(1, 2, !split || test === 'early');
  const delay = performance.now() - start;
  assert.ok(delay < 500);
  let settled = false;
  const closing = close().then(ok => { settled = true; return ok; });
  assert.equal(queue.activeWrite, saving);
  assert.equal(await close(), false);
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(settled, false);
  assert.equal(state.sidecar.adjustments.exposure, 1);
  assert.equal(state.sidecar.geometry.quarterTurns, 2);
  const observer = openWriters(dir);
  const frozen = observer.get('B');
  assert.equal(frozen.pending.op, first.op);
  assert.equal(frozen.draft?.raw.adjustments.exposure, split ? (test === 'early' ? .875 : 1) : undefined);
  if (split) {
    assert.equal(frozen.draft.request, digest(issued.get(test === 'early' ? 2 : 3).req));
    if (test !== 'early') assert.equal(observer.submit(latest), 'unpublished');
    assert.equal(observer.register({ ...latest, op: randomUUID(), serial: frozen.serial + 1,
      owner: randomUUID() }), 'conflict');
    assert.deepEqual(observer.get('B'), frozen);
  }
  observer.close();
  console.log('HELD', test, 'edits_ms', delay.toFixed(2), 'durable', frozen.draft?.raw.adjustments.exposure ?? 'none');
  if (stopping.has(test)) {
    process.send({ barrier: test, pids: [io.pid, peer.pid] });
    await new Promise(() => {});
  }
  inject = boundary;
  resume.resolve();
  let allowed;
  try { allowed = await closing; } finally { await unlock(); }
  assert.equal(allowed, !conflict.has(test) && test !== 'guard');
  assert.equal(!!warnings.length, conflict.has(test));
  assert.equal(!!state.externalEditConflict, conflict.has(test));
  assert.equal(queue.hasPendingWrites, conflict.has(test) || boundary);
  if (boundary) {
    assert.equal(state.sidecar.adjustments.exposure, 1.125);
    assert.equal(db.get('B').draft.raw.adjustments.exposure, 1.125);
    assert.equal((await io.read('B')).raw.adjustments.exposure, 1);
    if (test === 'guard') {
      try { assert.ok(await close()); } finally { await unlock(); }
    }
  }
  if (conflict.has(test)) {
    assert.equal(state.sidecar.adjustments.exposure, 1);
    assert.deepEqual(db.get('B').draft.raw, latest.next);
    assert.deepEqual(sends, [.625]);
  } else {
    assert.deepEqual(sends, test === 'guard' ? [.625, 1, 1.125] : [.625, 1]);
    const disk = await io.read('B');
    assert.deepEqual(disk.token, state.sidecar.raw._spkRevision);
    assert.deepEqual(disk.raw, db.get('B').raw);
    assert.equal(db.get('B').pending, null);
    if (test !== 'late') {
      assert.ok(!queue.hasPendingWrites);
      assert.deepEqual(disk.raw, latest.next);
      assert.equal(db.get('B').draft, null);
    }
  }
  // For denied close, end the fixture only after recording the refusal.
  queue.discardPendingWrites();
  assert.equal(probes, test === 'split' ? 1 : 0);
  db.check();
  db.close();
  console.log('CLOSE', test, 'initial', allowed, 'sends', sends.length);
}
