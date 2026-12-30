// Research only. One isolated workspace, trusted requests and a cooperative
// publisher. Never use an old editor snapshot as the next operation log.
import assert from 'node:assert/strict';
import { DatabaseSync } from 'node:sqlite';
import { existsSync } from 'node:fs';
import { join } from 'node:path';
import { digest } from './batch_store.mjs';

export function openWriters(dir, initial) {
  const file = join(dir, 'writers.sqlite');
  assert.equal(existsSync(file), !initial, 'no implicit history recreation');
  const sql = new DatabaseSync(file);
  sql.exec('PRAGMA busy_timeout=8000; PRAGMA synchronous=FULL;');
  const get = id => {
    const row = sql.prepare('SELECT value FROM head WHERE id=?').get(id);
    assert.ok(row);
    return JSON.parse(row.value);
  };
  const put = (id, row) => sql.prepare('INSERT OR REPLACE INTO head VALUES (?, ?)').run(id, JSON.stringify(row));
  const begin = () => sql.exec('BEGIN IMMEDIATE');
  const end = () => sql.exec('COMMIT');
  const abort = () => sql.exec('ROLLBACK');
  function transaction(fn) {
    begin();
    try {
      const result = fn();
      end();
      return result;
    } catch (error) {
      abort();
      throw error;
    }
  }
  if (initial) {
    sql.exec(`PRAGMA journal_mode=DELETE;
      CREATE TABLE head(id TEXT PRIMARY KEY, value TEXT NOT NULL);
      CREATE TABLE history(op TEXT PRIMARY KEY, id TEXT NOT NULL,
        rev INTEGER NOT NULL, value TEXT NOT NULL, UNIQUE(id, rev));`);
    transaction(() => {
      assert.equal(new Set(['A', 'B', 'C'].map(id => initial[id].photo)).size, 3);
      for (const id of ['A', 'B', 'C']) {
        const { photo, receipt, raw } = initial[id];
        assert.ok(photo && receipt && raw);
        put(id, { photo, receipt, raw, rev: 0, serial: 0, draft: null, protected: false, pending: null });
      }
    });
  }
  function history(id) {
    return sql.prepare('SELECT op, rev, value FROM history WHERE id=? ORDER BY rev').all(id).map(x => {
      const event = JSON.parse(x.value);
      assert.equal(event.op, x.op);
      assert.equal(event.rev, x.rev);
      return event;
    });
  }
  // Registration happens on edit, before the debounce interval. The serial
  // expresses edit order, not timestamp, completion order or content identity.
  function register(req) {
    return transaction(() => {
      const row = get(req.id);
      assert.ok(req.actor === 'auto' || req.actor === 'editor');
      if (!['B', 'C'].includes(req.id) || !req.owner || !matches(row, req) || req.serial !== row.serial + 1 ||
          (row.draft && row.draft.owner !== req.owner)) return 'conflict';
      // Accept a draft during publication only if it continues the very
      // same editor's committed operation. It cannot advance the head yet.
      if (row.pending) {
        const previous = history(req.id).at(-1);
        if (!previous || !['auto', 'editor'].includes(previous.actor) ||
            previous.owner !== req.owner || previous.request !== req.parent ||
            previous.op !== row.pending.op || previous.rev !== row.rev ||
            row.pending.rev !== row.rev || previous.after !== req.before) return 'conflict';
      }
      row.serial = req.serial;
      row.protected = true;
      // Keep the exact request field order for the existing JSON digest.
      row.draft = { owner: req.owner, request: digest(req), raw: req.next, header: { ...req, next: null } };
      put(req.id, row);
      return 'registered';
    });
  }
  function matches(row, req) {
    return req.photo === row.photo && req.base === row.rev && req.before === digest(row.raw);
  }
  function submit(req, policy = 'owner', expectedHead) {
    assert.ok(['owner', 'revision'].includes(policy) && ['B', 'C'].includes(req.id));
    assert.ok(['auto', 'editor', 'batch', 'undo'].includes(req.actor));
    return transaction(() => {
      const known = sql.prepare('SELECT value FROM history WHERE op=?').get(req.op);
      if (known) return JSON.parse(known.value).request === digest(req) ? 'duplicate' : 'changed';
      const row = get(req.id);
      if (expectedHead && expectedHead !== digest([row, history(req.id)])) return 'stale';
      if (!matches(row, req)) return 'stale';
      if (row.pending) return 'unpublished';
      if (req.actor === 'batch' && req.source !== digest(get('A'))) return 'source';
      if (policy === 'owner') {
        if (req.actor === 'editor' || req.actor === 'auto') {
          if (!row.draft || row.draft.owner !== req.owner || row.serial !== req.serial ||
              row.draft.request !== digest(req) || digest(row.draft.raw) !== digest(req.next)) return 'superseded';
        } else {
          if (row.protected || row.draft) return 'preserve';
          if (req.actor === 'undo') {
            const last = history(req.id).at(-1);
            if (!last || last.actor !== 'batch' || last.op !== req.undoOf ||
                last.rev !== row.rev || digest(last.pre) !== digest(req.next)) return 'wrong-undo';
          }
        }
      }
      const event = { actor: req.actor, op: req.op, owner: req.owner, request: digest(req), pre: row.raw,
        header: { ...req, next: null },
        rev: row.rev + 1, after: digest(req.next) };
      row.raw = req.next;
      row.rev = event.rev;
      row.pending = { op: req.op, rev: row.rev };
      row.draft = null;
      sql.prepare('INSERT INTO history VALUES (?,?,?,?)').run(req.op, req.id, row.rev, JSON.stringify(event));
      put(req.id, row);
      return 'committed';
    });
  }
  // Keep competing publishers out from validation to acknowledgment. The
  // adapter must also compare the native snapshot under the workspace lease.
  async function publish(req, io, expectedHead) {
    begin();
    try {
      const row = get(req.id);
      const last = history(req.id).at(-1);
      let result = 'obsolete';
      if ((!expectedHead || expectedHead === digest([row, history(req.id)])) &&
          row.pending?.op === req.op && row.pending.rev === row.rev &&
          last?.request === digest(req) && row.rev === req.base + 1 &&
          last.after === digest(row.raw)) {
        const disk = await io.read(req.id);
        result = 'review';
        if (disk.photo === row.photo && disk.receipt === row.receipt &&
            digest(disk.raw) === req.before) {
          const saved = await io.commit(req.id, row.raw, disk);
          const check = await io.read(req.id);
          if (saved.photo === row.photo && saved.receipt !== row.receipt &&
              saved.receipt === check.receipt && row.photo === check.photo &&
              digest(saved.raw) === last.after && digest(check.raw) === last.after) {
            row.receipt = check.receipt;
            row.pending = null;
            put(req.id, row);
            result = 'published';
          }
        }
      }
      end();
      return result;
    } catch (error) {
      abort();
      throw error;
    }
  }
  // Alternative for the exit study. The native lease spans all file I/O.
  // The existing pending operation fences commits while editors can still
  // register drafts. Never write back the stale row read before the await.
  async function publishLeased(req, io) {
    assert.equal(req.id, 'B');
    const eligible = row => row.photo === req.photo && row.pending?.op === req.op &&
      row.pending.rev === row.rev && row.rev === req.base + 1 &&
      history(req.id).at(-1)?.request === digest(req) && digest(row.raw) === digest(req.next);
    await io.call('take', req.id);
    try {
      const prior = transaction(() => {
        const row = get(req.id);
        return eligible(row) ? row : null;
      });
      if (!prior) return 'obsolete';
      const disk = await io.read(req.id);
      if (disk.photo !== prior.photo || disk.receipt !== prior.receipt ||
          digest(disk.raw) !== req.before) return 'review';
      const saved = await io.commit(req.id, prior.raw, disk);
      const observed = await io.read(req.id);
      if (saved.photo !== prior.photo || observed.photo !== prior.photo ||
          saved.receipt === prior.receipt || saved.receipt !== observed.receipt ||
          digest(saved.raw) !== digest(prior.raw) || digest(observed.raw) !== digest(prior.raw)) return 'review';
      return transaction(() => {
        const current = get(req.id);
        if (!eligible(current) || current.receipt !== prior.receipt) return 'review';
        put(req.id, { ...current, pending: null, receipt: saved.receipt });
        return 'published';
      });
    } finally {
      await io.call('release', req.id);
    }
  }
  function check() {
    assert.equal(sql.prepare('PRAGMA integrity_check').get().integrity_check, 'ok');
    for (const id of ['A', 'B', 'C']) {
      const row = get(id), events = history(id);
      assert.equal(events.length, row.rev);
      for (const [index, event] of events.entries()) {
        assert.equal(event.rev, index + 1);
        assert.equal(event.after, digest(events[index + 1]?.pre ?? row.raw));
      }
      if (row.pending) assert.deepEqual(row.pending, { rev: row.rev, op: events.at(-1).op });
    }
  }
  return { get, history, register, submit, publish, publishLeased, check,
    hold: begin, release: abort, close: () => sql.close() };
}

export function request(row, actor, op, next, fields = {}) {
  return { id: 'B', actor, op, photo: row.photo, base: row.rev, before: digest(row.raw),
    next: structuredClone(next), ...fields };
}
