// Fixed two-target experiment. The only writers are the controlled actors in this run.
// No resumption of interrupted requests, and no claim of an OS-wide editor registry.
import assert from 'node:assert/strict';
import { digest, targets } from './batch_store.mjs';

function target(id) {
  return { photoId: id, activeVariantId: 'top', beforeGeneration: id + '-0' };
}

export function freeze(scope, outputs, batchId, now) {
  assert.deepEqual(Object.keys(scope), ['A', ...targets]);
  assert.equal(new Set(Object.values(scope).map(s => s.photo)).size, 3);
  const { photo, receipt, raw } = scope.A;
  const rows = {};
  for (const id of targets) {
    const before = scope[id];
    assert.ok(before.raw && before.receipt && before.photo && outputs[id]);
    rows[id] = {
      photo: before.photo, receipt: before.receipt, generation: id + '-0', seq: 0,
      current: digest(before.raw), pre: before.raw, seal: digest(before.raw),
      proposed: digest(outputs[id]), editor: 'clear', pending: false,
      events: [{ kind: 'not-started' }],
    };
  }
  const request = { batchId, source: { photo, receipt, content: digest(raw) },
    plan: targets.map(id => [id, rows[id].photo, rows[id].seal, rows[id].proposed]) };
  return { request, signature: digest(request), expires: now + 86400000, rows };
}

export function replay(state, request) {
  assert.equal(digest(state.request), state.signature);
  assert.equal(digest(request), state.signature, 'changed request');
  return 'existing';
}

function atHead(row, disk) {
  return row.photo === disk.photo && row.receipt === disk.receipt &&
    row.current === digest(disk.raw) && !row.pending;
}

export function preview(api, state, disk, now = Date.now()) {
  const { batchId } = state.request;
  const current = [], events = [];
  assert.deepEqual(Object.keys(state.rows), targets);
  for (const id of targets) {
    const row = state.rows[id];
    const retained = row.pre && digest(row.pre) === row.seal &&
      state.request.plan.find(item => item[0] === id)?.[2] === row.seal;
    for (const item of row.events) {
      const event = { ...target(id), batchId, ...item };
      if (event.kind === 'commit') event.preimage = retained ? target(id).beforeGeneration : null;
      events.push(event);
    }
    current.push({ photoId: id, activeVariantId: 'top', generation: row.generation,
      editor: atHead(row, disk[id]) ? row.editor : 'unknown' });
  }
  const journal = digest(state.request) === state.signature ? { expiresAtMs: state.expires, events } : null;
  return api.batchUndoPreview.previewInterruptedBatch({
    batchId, sourceId: 'A', targets: targets.map(target), current, nowMs: now, journal,
  }).rows;
}

export async function change(ctx, id, action, doc) {
  const { state, db, io, fault, api, mode } = ctx;
  assert.ok(targets.includes(id));
  const row = state.rows[id];
  const from = row.generation;
  const disk = await io.inspect();
  replay(state, state.request);
  if (Date.now() >= state.expires || !atHead(row, disk[id])) return 'blocked';
  if (action === 'write') {
    if (row.events[0]?.kind !== 'not-started' || row.events.length !== 1) return 'existing';
    assert.equal(row.proposed, digest(doc));
    assert.equal(digest(row.pre), state.request.plan.find(item => item[0] === id)[2]);
    const s = state.request.source;
    if (disk.A.photo !== s.photo || disk.A.receipt !== s.receipt ||
        digest(disk.A.raw) !== s.content || row.editor !== 'clear') return 'blocked';
    row.events = [{ kind: 'dispatch' }];
  } else if (action === 'undo') {
    const result = preview(api, state, disk).find(r => r.photoId === id);
    if (result?.status !== 'candidate') return 'blocked';
    // Recover from the verified operation record, without an external copy.
    assert.equal(doc, undefined);
    doc = structuredClone(row.pre);
    row.events.push({ kind: 'undo-dispatch', from });
  } else {
    assert.equal(id, 'B');
    assert.ok(['edit', 'follow'].includes(action));
    if (action === 'follow') {
      const consent = state.consent;
      if (!consent || consent.from !== from || consent.next !== digest(doc) ||
          consent.source !== disk.A.receipt) return 'blocked';
      delete state.consent;
    }
    row.editor = 'taken-over'; // even a return to the old value retires this undo
    row.personal = { action, from, next: digest(doc), confirmed: false };
  }
  db.save(state);
  await fault('intent', id, action);
  const advance = () => {
    row.generation = id + '-' + (++row.seq);
    row.current = digest(doc);
    if (action === 'write') row.events.push({ kind: 'commit', generation: row.generation });
    else if (action === 'undo') row.events.push({ kind: 'restored', generation: row.generation, from });
    else row.personal.confirmed = true;
  };
  // Nothing between this validation and the single-writer SQLite commit can
  // dispatch another controlled edit. Uncoordinated writers are out of scope.
  const live = await io.read(id);
  if (!atHead(row, live)) return 'blocked';
  if (mode === 'sqlite') {
    advance();
    row.pending = true;
    db.save(state, { [id]: doc }, () => fault('uncommitted', id, action));
    await fault('database', id, action);
  }
  const applied = await io.commit(id, doc, live);
  await fault('sidecar', id, action);
  assert.equal(applied.photo, row.photo);
  assert.deepEqual(applied.raw, doc);
  if (mode === 'json') advance();
  row.receipt = applied.receipt;
  row.pending = false;
  db.save(state);
  await fault('confirmed', id, action);
  return 'ok';
}

// Explicit reconciliation of a proven stale mirror only. Equal contents do
// not resolve a lost receipt. Never publish over an intervening file change.
export async function publishLag(ctx, id) {
  const { db, state, io } = ctx;
  const row = state.rows[id];
  if (ctx.mode !== 'sqlite' || !row.pending || Date.now() >= state.expires) return 'blocked';
  const disk = await io.read(id);
  if (disk.photo !== row.photo || disk.receipt !== row.receipt) return 'blocked';
  const wanted = db.document(id);
  assert.equal(digest(wanted), row.current);
  const saved = await io.commit(id, wanted, disk);
  assert.deepEqual(saved.raw, wanted);
  row.receipt = saved.receipt;
  row.pending = false;
  db.save(state);
  return 'published';
}
