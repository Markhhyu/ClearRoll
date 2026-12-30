// Real SQLite and three OS processes; synthetic photos and file transport.
import assert from 'node:assert/strict';
import { mkdtempSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { loadProduct } from './print_style.mjs';
import { seed, versions } from './batch_fixture.mjs';
import { digest, project } from './batch_store.mjs';
import { openWriters, request } from './writer_store.mjs';
import { compete, exposure, proposals } from './writer_trial.mjs';

const scratch = process.argv[2];
const api = await loadProduct(scratch);
const output = project(api, seed, versions);
const root = mkdtempSync(join(scratch, 'writers-'));
const allocate = () => mkdtempSync(join(root, 'case-'));
const orders = [
  ['auto', 'editor', 'batch'], ['auto', 'batch', 'editor'],
  ['editor', 'auto', 'batch'], ['editor', 'batch', 'auto'],
  ['batch', 'auto', 'editor'], ['batch', 'editor', 'auto'],
  null, null, null, null,
];
const results = [];
for (const policy of ['replacement', 'revision', 'owner']) {
  for (const order of orders) {
    const dir = allocate();
    const { report } = await compete(dir, seed, output, policy, order);
    results.push(report);
    writeFileSync(join(dir, 'result.json'), JSON.stringify(report), { flag: 'wx' });
    if (policy === 'owner') {
      const db = openWriters(dir);
      db.check();
      assert.deepEqual(db.get('B').raw, exposure(seed.B.raw, .875));
      assert.deepEqual(db.get('C').raw, output.C);
      assert.deepEqual(db.get('A').raw, seed.A.raw);
      db.close();
    }
  }
  const rows = results.filter(r => r.policy === policy);
  const wins = subset => subset.filter(r => r.winner === 'editor').length;
  console.log(policy, 'ordered latest', wins(rows.slice(0, 6)), '/6, together latest',
    wins(rows.slice(6)), '/4, commits', rows.reduce((n, r) => n + r.accepted, 0));
}

function mirror() {
  const disk = structuredClone(seed);
  let writes = 0;
  return {
    disk, count: () => writes,
    read: async id => structuredClone(disk[id]),
    async commit(id, raw, before) {
      assert.deepEqual(before, disk[id], 'conditional write');
      disk[id] = { ...before, raw: structuredClone(raw), receipt: id + '-' + (++writes) };
      return structuredClone(disk[id]);
    },
  };
}
async function publish(db, req, io) {
  assert.equal(await db.publish(req, io), 'published');
  assert.equal(await db.publish(req, io), 'obsolete');
  assert.equal(db.get(req.id).pending, null);
  assert.deepEqual(io.disk[req.id].raw, req.next);
}

// Same content after hand editing and closing the database. A fresh
// proposal must respect ownership, even on the selected style field.
for (const field of ['grade', 'print']) {
  const dir = allocate(), io = mirror();
  let db = openWriters(dir, seed);
  const first = proposals(db, output).batch;
  assert.equal(db.submit(first), 'committed');
  await publish(db, first, io);
  let prior = first;
  for (const serial of [1, 2]) {
    const row = db.get('B');
    const next = structuredClone(output.B);
    if (serial === 1) {
      if (field === 'grade') next.adjustments.exposure = 1;
      else next.params.printBrightnessStops = 1;
    }
    const edit = request(row, 'editor', 'manual-' + serial, next, { owner: 'x', serial });
    assert.equal(db.register(edit), 'registered');
    assert.equal(db.submit(edit), 'committed');
    assert.equal(await db.publish(prior, io), 'obsolete');
    assert.equal(db.get('B').pending.op, edit.op);
    await publish(db, edit, io);
    prior = edit;
  }
  db.close();
  db = openWriters(dir);
  const row = db.get('B');
  assert.deepEqual(row.raw, output.B);
  assert.equal(row.draft, null);
  const follow = structuredClone(output.B);
  follow.params.printBrightnessStops = .25;
  assert.equal(db.submit(request(row, 'batch', 'new', follow, { source: digest(db.get('A')) })), 'preserve');
  assert.equal(db.submit(request(row, 'undo', 'restore', seed.B.raw, { undoOf: first.op })), 'preserve');
  assert.equal(io.count(), 3);
  db.check();
  db.close();
}

// A legitimate group and its conditional undo. An older publication must
// never acknowledge a newer pending operation.
{
  const dir = allocate(), io = mirror();
  const db = openWriters(dir, seed);
  const first = proposals(db, output).batch;
  assert.equal(db.submit({ ...first, source: 'stale' }), 'source');
  assert.equal(db.submit(first), 'committed');
  assert.equal(db.submit(request(db.get('B'), 'batch', 'early', output.B, { source: first.source })), 'unpublished');
  await publish(db, first, io);
  const undo = request(db.get('B'), 'undo', 'restore', seed.B.raw, { undoOf: first.op });
  assert.equal(db.submit({ ...undo, undoOf: 'another' }), 'wrong-undo');
  assert.equal(db.submit(undo), 'committed');
  assert.equal(await db.publish(first, io), 'obsolete');
  assert.equal(db.get('B').pending.op, undo.op);
  await publish(db, undo, io);
  assert.equal(db.submit(undo), 'duplicate');
  assert.equal(io.count(), 2);
  db.check();
  db.close();
}

for (const fault of ['different', 'same', 'lost', 'after-read', 'wrong-receipt']) {
  const dir = allocate(), io = mirror();
  let db = openWriters(dir, seed);
  const { batch } = proposals(db, output);
  assert.equal(db.submit(batch), 'committed');
  const external = exposure(seed.B.raw, -.375);
  if (fault === 'different' || fault === 'same') {
    await io.commit('B', fault === 'same' ? seed.B.raw : external, await io.read('B'));
    assert.equal(await db.publish(batch, io), 'review');
  } else {
    const injected = { ...io, async commit(id, raw, before) {
      if (fault === 'after-read') await io.commit(id, external, before);
      const saved = await io.commit(id, raw, before);
      if (fault === 'lost') throw Error('lost response');
      return { ...saved, receipt: 'wrong' };
    } };
    if (fault === 'wrong-receipt') assert.equal(await db.publish(batch, injected), 'review');
    else await assert.rejects(db.publish(batch, injected), /conditional write|lost response/);
  }
  db.close();
  db = openWriters(dir);
  assert.equal(await db.publish(batch, io), 'review');
  assert.equal(db.get('B').pending.op, batch.op);
  assert.equal(io.count(), 1);
  assert.deepEqual(io.disk.B.raw, fault === 'same' ? seed.B.raw :
    ['different', 'after-read'].includes(fault) ? external : output.B);
  db.check();
  db.close();
}
console.log('30 three-process trials and 8 recovery controls passed');
