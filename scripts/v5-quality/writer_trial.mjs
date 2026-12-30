import assert from 'node:assert/strict';
import { DatabaseSync } from 'node:sqlite';
import { join } from 'node:path';
import { digest, openStudy } from './batch_store.mjs';
import { freeze } from './batch_journal.mjs';
import { openWriters, request } from './writer_store.mjs';
import { actors, race } from './writer_race.mjs';

export function exposure(raw, value) {
  const copy = structuredClone(raw);
  copy.adjustments.exposure = value;
  return copy;
}

export function proposals(db, output) {
  const b = db.get('B'), c = db.get('C');
  const source = digest(db.get('A'));
  return {
    auto: request(b, 'auto', 'draft-1', exposure(b.raw, .625), { owner: 'viewer', serial: 1 }),
    editor: request(b, 'editor', 'draft-2', exposure(b.raw, .875), { owner: 'viewer', serial: 2 }),
    batch: request(b, 'batch', 'group-B', output.B, { source }),
    C: request(c, 'batch', 'group-C', output.C, { id: 'C', source }),
  };
}

export async function compete(dir, initial, output, policy, order) {
  const db = openWriters(dir, initial);
  const req = proposals(db, output);
  let lock;
  try {
    // The batch was frozen before either draft was registered. Both drafts
    // refer to the same saved version; only the editor knows which is newer.
    assert.equal(db.register(req.auto), 'registered');
    assert.equal(db.register(req.editor), 'registered');
    if (policy === 'replacement') {
      const old = openStudy(dir, 'sqlite', true);
      old.save(freeze(initial, output, 'race', Date.now()), { B: initial.B.raw, C: initial.C.raw });
      old.close();
      lock = new DatabaseSync(join(dir, 'study.sqlite'));
    }
    const results = await race(dir, policy, req, order,
      lock ? { hold: () => lock.exec('BEGIN IMMEDIATE'), release: () => lock.exec('ROLLBACK') } : db);
    const accepted = actors.filter(a => results[a].result === 'committed');
    let winner;
    if (policy === 'replacement') {
      assert.equal(accepted.length, 3);
      const old = openStudy(dir, 'sqlite', false);
      const row = old.read().rows.B;
      winner = row.writer;
      assert.equal(row.seq, 1);
      assert.deepEqual(old.document('B'), req[winner].next);
      assert.deepEqual(old.document('C'), initial.C.raw);
      if (order) assert.equal(winner, order.at(-1));
      old.close();
    } else {
      assert.equal(accepted.length, 1);
      winner = accepted[0];
      assert.equal(db.get('B').rev, 1);
      assert.deepEqual(db.get('B').raw, req[winner].next);
      assert.deepEqual(db.history('B').map(e => e.actor), [winner]);
      if (policy === 'revision') {
        if (order) assert.equal(winner, order[0]);
        for (const a of actors) if (a !== winner) assert.equal(results[a].result, 'stale');
      } else {
        assert.equal(winner, 'editor');
        assert.equal(results.batch.second, 'committed');
        assert.ok(['preserve', 'stale'].includes(results.batch.result));
        assert.ok(['superseded', 'stale'].includes(results.auto.result));
        assert.deepEqual(db.get('C').raw, output.C);
        assert.deepEqual(db.history('C').map(e => e.actor), ['batch']);
        assert.equal(db.submit(req.editor), 'duplicate');
        assert.equal(db.submit({ ...req.editor, next: output.B }), 'changed');
      }
    }
    db.check();
    return { req, report: { policy, order: order?.join('-') ?? 'together', winner,
      accepted: accepted.length, outcomes: actors.map(a => results[a].result), second: results.batch.second } };
  } finally {
    lock?.close();
    db.close();
  }
}
