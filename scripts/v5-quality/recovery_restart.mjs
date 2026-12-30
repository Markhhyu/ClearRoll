// Test driver only. Expected outcomes are kept separate from the protocol.
// No request, token, editor state or seeded document is passed to recovery.
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { constants, copyFileSync, existsSync, readFileSync, renameSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import { digest } from './batch_store.mjs';
import { openWriters, request } from './writer_store.mjs';
import { exposure } from './writer_trial.mjs';
import { inspect, confirm } from './recovery_record.mjs';

export const coldCases = ['draft', 'lag', 'lost', 'mixed', 'mixedLost', 'done',
  'same', 'changed', 'photo', 'advanced', 'broken', 'parent', 'history', 'absent'];
const meter = async (dir, io) => {
  const path = join(dir, 'writers.sqlite');
  const files = [];
  for (const id of 'ABC') {
    const { receipt, photo, raw } = await io.read(id);
    files.push([receipt, photo, digest(raw)]);
  }
  return digest([existsSync(path) && readFileSync(path).toString('base64'), files]);
};

export async function stage(dir, test, db, io) {
  const owner = randomUUID();
  const edit = (value, serial, link = {}) => {
    const row = db.get('B');
    const req = request(row, serial === 1 ? 'auto' : 'editor', randomUUID(),
      exposure(row.raw, value), { owner, serial, ...link });
    assert.equal(db.register(req), 'registered');
    return req;
  };
  if (['lag', 'lost', 'mixed', 'mixedLost', 'done', 'parent', 'history'].includes(test)) {
    const first = edit(.625, 1);
    assert.equal(db.submit(first), 'committed');
    if (['mixed', 'mixedLost', 'parent'].includes(test)) edit(.875, 2, { parent: digest(first) });
    if (test === 'done') assert.equal(await db.publish(first, io), 'published');
    if (test === 'lost' || test === 'mixedLost') await io.commit('B', first.next, await io.read('B'));
  } else edit(.875, 1);
  db.check();
  db.close();

  // Faults only in these fresh test copies. Preserve the detached original.
  const path = join(dir, 'writers.sqlite');
  if (test === 'absent') renameSync(path, path + '.detached');
  if (['broken', 'parent', 'history'].includes(test)) {
    const sql = new DatabaseSync(path);
    if (test === 'history') sql.exec("DELETE FROM history WHERE id='B'");
    else {
      const row = JSON.parse(sql.prepare("SELECT value FROM head WHERE id='B'").get().value);
      if (test === 'broken') delete row.draft.header;
      else {
        row.draft.header.parent = 'other';
        row.draft.request = digest({ ...row.draft.header, next: row.draft.raw });
      }
      sql.prepare("UPDATE head SET value=? WHERE id='B'").run(JSON.stringify(row));
    }
    sql.close();
  }
}

function checkEditor(api, raw) {
  const sidecar = api.sidecar.decodeSidecar(structuredClone(raw));
  assert.deepEqual(JSON.parse(JSON.stringify(api.editorDocument.encodeSidecar(sidecar))), raw);
  assert.ok(!('_spkRevision' in raw));
}

async function guarded(db, io, peer, ticket) {
  let attempts = 0;
  const rival = await peer.read('B');
  const probe = {
    ...io,
    async commit(id, raw, current) {
      await assert.rejects(peer.commit(id, rival.raw, rival), /^Error: busy$/);
      attempts++;
      return io.commit(id, raw, current);
    },
  };
  const result = await confirm(db, probe, ticket);
  assert.equal(attempts, result === 'published' ? 1 : 0);
  return result;
}

export async function restart(api, dir, phase, test, io, peer) {
  const before = await meter(dir, io);
  const path = join(dir, 'writers.sqlite');
  if (test === 'absent') {
    assert.throws(() => openWriters(dir), /no implicit history/);
    assert.equal(existsSync(path), false);
    assert.equal(await meter(dir, io), before);
    return;
  }
  const db = openWriters(dir);
  try {
    const read = () => inspect(db, io);
    const file = join(dir, 'decision');
    const view = await read();
    if (phase === 'preview') {
      const action = ['lag', 'mixed'].includes(test) ? 'publish'
        : ['draft', 'same', 'changed', 'photo', 'advanced'].includes(test) ? 'restore'
        : test === 'done' ? 'clean' : 'review';
      assert.equal(view.kind, action);
      if (action === 'restore' || test === 'mixed') {
        assert.equal(view.draft.next.adjustments.exposure, .875);
        checkEditor(api, view.draft.next);
      }
      if (action === 'publish') assert.equal(view.last.next.adjustments.exposure, .625);
      if (test === 'mixedLost') {
        assert.equal(db.get('B').draft.raw.adjustments.exposure, .875);
        assert.equal(db.get('B').pending.rev, 1);
        assert.equal(view.preview.adjustments.exposure, .875);
        checkEditor(api, view.preview);
      }
      assert.equal(!!view.ticket, ['publish', 'restore'].includes(action));
      assert.equal(await meter(dir, io), before);
      // Simulated user decision, outside both the database and the sidecars.
      writeFileSync(file, view.ticket ?? '', { flag: 'wx' });
      console.log('PASS preview', test, view.kind);
      return;
    }
    const ticket = readFileSync(file, 'utf8');
    if (phase === 'apply') {
      if (test === 'same' || test === 'changed') {
        const old = await peer.read('B');
        await peer.commit('B', test === 'same' ? old.raw : exposure(old.raw, -.375), old);
      } else if (test === 'photo') {
        const image = join(dir, 'B.png');
        renameSync(image, image + '.detached');
        copyFileSync(image + '.detached', image, constants.COPYFILE_EXCL);
      } else if (test === 'advanced') {
        const req = request(view.row, 'editor', randomUUID(), exposure(view.row.raw, 1),
          { serial: 2, owner: view.draft.owner, replaces: digest(view.draft) });
        assert.equal(db.register(req), 'registered');
      }
      const authorized = ['draft', 'lag', 'mixed'].includes(test);
      const boundary = await meter(dir, io);
      assert.equal(await guarded(db, io, peer, ticket), authorized ? 'published' : 'review');
      if (!authorized) assert.equal(await meter(dir, io), boundary);
      const after = await meter(dir, io);
      assert.equal(await confirm(db, io, ticket), 'review');
      assert.equal(await meter(dir, io), after);
      if (test === 'mixed') {
        const v = await read();
        assert.equal(v.kind, 'restore');
        assert.equal(v.row.rev, 1);
        assert.equal(v.disk.raw.adjustments.exposure, .625);
        assert.deepEqual(v.draft, view.draft);
      }
      return;
    }
    if (phase === 'second') {
      assert.equal(test, 'mixed');
      assert.equal(view.kind, 'restore');
      assert.equal(view.draft.next.adjustments.exposure, .875);
      checkEditor(api, view.draft.next);
      assert.equal(await confirm(db, io, ticket), 'review');
      assert.equal(await meter(dir, io), before);
      assert.ok(view.ticket && view.ticket !== ticket);
      assert.equal(await guarded(db, io, peer, view.ticket), 'published');
      assert.equal(await confirm(db, io, view.ticket), 'review');
      return;
    }
    assert.equal(phase, 'verify');
    const row = db.get('B'), disk = await io.read('B');
    const clean = ['draft', 'lag', 'mixed', 'done'].includes(test);
    assert.equal(view.kind, clean ? 'clean' : test === 'advanced' ? 'restore' : 'review');
    if (['mixedLost', 'same', 'changed'].includes(test)) {
      assert.deepEqual(view.preview, row.draft.raw);
      checkEditor(api, view.preview);
    } else assert.equal(view.preview, undefined);
    assert.equal(row.rev, test === 'mixed' ? 2 :
      ['draft', 'lag', 'lost', 'mixedLost', 'done', 'parent', 'history'].includes(test) ? 1 : 0);
    assert.equal(!!row.pending, ['lost', 'mixedLost', 'history', 'parent'].includes(test));
    assert.equal(!!row.draft, !clean && !['lost', 'history'].includes(test));
    if (row.draft) assert.equal(row.draft.raw.adjustments.exposure, test === 'advanced' ? 1 : .875);
    const expected = ['draft', 'mixed'].includes(test) ? .875
      : ['lag', 'lost', 'mixedLost', 'done'].includes(test) ? .625 : test === 'changed' ? -.375 : .25;
    assert.equal(disk.raw.adjustments.exposure, expected);
    if (clean) {
      checkEditor(api, row.raw);
      assert.deepEqual(row.raw, disk.raw);
    }
    assert.equal(await confirm(db, io, ticket), 'review');
    assert.equal(await meter(dir, io), before);
    console.log('PASS verify', test, view.kind, 'rev', row.rev, 'pending', !!row.pending, 'draft', !!row.draft);
  } finally {
    db.close();
  }
}
