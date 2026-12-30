// Cooperative, single-photo research protocol. No trusted identifier can be
// inferred from content alone. A restart never imports a previous native token.
import assert from 'node:assert/strict';
import { isDeepStrictEqual } from 'node:util';
import { digest } from './batch_store.mjs';

function reconstruct(holder, next, photo, rev, prior, before) {
  const r = { ...holder.header, next };
  assert.ok(r.id === 'B' && r.op && r.owner && r.owner === holder.owner);
  assert.ok(['editor', 'auto'].includes(r.actor) && r.photo === photo);
  assert.ok(r.base === rev && r.before === digest(before) && holder.header.next === null);
  assert.ok(Number.isSafeInteger(r.serial) && r.serial > (prior?.serial ?? 0));
  assert.equal(r.parent, prior && digest(prior));
  assert.equal(holder.request, digest(r));
  return r;
}

function validate(db) {
  db.check();
  const row = db.get('B'), events = db.history('B');
  let last;
  for (const [i, event] of events.entries()) {
    last = reconstruct(event, events[i + 1]?.pre ?? row.raw, row.photo, i, last, event.pre);
    assert.equal(last.op, event.op);
    assert.equal(last.actor, event.actor);
  }
  const draft = row.draft ? reconstruct(row.draft, row.draft.raw, row.photo, row.rev, last, row.raw) : undefined;
  assert.equal(row.serial, draft?.serial ?? last?.serial ?? 0);
  assert.equal(row.protected, !!(last || draft));
  if (draft && row.pending) assert.equal(draft.owner, last.owner);
  return { row, last, draft, head: digest([row, events]) };
}

export async function inspect(db, io) {
  let record;
  try {
    record = validate(db);
  } catch (e) {
    if (e.code !== 'ERR_ASSERTION' && !(e instanceof SyntaxError || e instanceof TypeError)) throw e;
    return { kind: 'review' };
  }
  const { row, last, draft, head } = record;
  const disk = await io.read('B');
  const before = row.pending ? last.before : digest(row.raw);
  if (disk.photo !== row.photo) return { kind: 'review' };
  if (disk.receipt !== row.receipt || digest(disk.raw) !== before) {
    // Detached comparison only. No native token or decision to write.
    return { kind: 'review', preview: draft?.next };
  }
  const kind = row.pending ? 'publish' : draft ? 'restore' : 'clean';
  const ticket = kind === 'clean' ? undefined : digest([kind, head, disk.photo, disk.receipt]);
  return { ...record, disk, kind, ticket };
}

// One fresh decision per step. Check head again inside each SQLite write
// transaction. Never make a newer draft part of a mirror-only repair.
export async function confirm(db, io, ticket) {
  if (!ticket) return 'review';
  await io.call('take', 'B');
  try {
    const v = await inspect(db, io);
    if (ticket !== v.ticket) return 'review';
    // Await inside the lease. Returning a promise would run finally early.
    if (v.kind === 'publish') return await db.publish(v.last, io, v.head);
    if (v.kind !== 'restore' || db.submit(v.draft, 'owner', v.head) !== 'committed') return 'review';
    const next = await inspect(db, io);
    if (next.kind !== 'publish' || digest(next.last) !== digest(v.draft)) return 'review';
    return await db.publish(next.last, io, next.head);
  } finally {
    await io.call('release', 'B');
  }
}

function matches(entry, doc) {
  if (!entry) return false;
  const body = JSON.parse(JSON.stringify(doc));
  const token = body._spkRevision;
  delete body._spkRevision;
  return isDeepStrictEqual(token, entry.token) && isDeepStrictEqual(body, entry.req.next);
}

// Return this commit's own snapshot, never a fresh read after publication.
export async function publishExact(db, io, req) {
  let saved;
  const capture = { read: io.read, async commit(...args) {
    saved = await io.commit(...args);
    return saved;
  } };
  assert.equal(await db.publish(req, capture), 'published');
  assert.ok(saved.token && saved.photo === req.photo);
  assert.deepEqual(saved.raw, req.next);
  return { ...saved, request: digest(req) };
}

export async function isCurrent(db, io, issued, id, saved, sent, revision) {
  const entry = issued.get(revision);
  if (id !== 'B' || !matches(entry, sent) || saved.request !== digest(entry.req)) return false;
  const v = await inspect(db, io);
  return ['clean', 'restore'].includes(v.kind) && !!v.last &&
    digest(v.last) === saved.request && isDeepStrictEqual(saved.token, v.disk.token);
}

// The adapter owns issued, scoped to this live editor generation. The
// caller holds both leases until the queue has consumed the observation.
export async function resolveOwn(db, io, issued, id, sent, from, live, to) {
  const a = issued.get(from), b = issued.get(to);
  if (id !== 'B' || to < from || !matches(a, sent) || !matches(b, live) ||
      a.req.owner !== b.req.owner || a.req.photo !== b.req.photo ||
      (to !== from && b.req.replaces !== digest(a.req))) return null;
  const v = await inspect(db, io);
  if (v.kind !== 'clean' || !v.last || digest(v.last) !== digest(b.req)) return null;
  return { token: v.disk.token };
}
