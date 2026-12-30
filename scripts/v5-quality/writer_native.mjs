// Called by writer_native.py with a new, private directory of synthetic images.
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { mkdirSync, readFileSync, statSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { createInterface } from 'node:readline';
import { loadProduct } from './print_style.mjs';
import { seed, versions } from './batch_fixture.mjs';
import { digest, project } from './batch_store.mjs';
import { compete, exposure } from './writer_trial.mjs';
import { openWriters } from './writer_store.mjs';
import { queueTrial } from './writer_queue.mjs';

const base = process.argv[2];
const api = await loadProduct(base, { persistence: true });
const exe = join(base, 'target/debug/workspace-check' + (process.platform === 'win32' ? '.exe' : ''));

function client(dir) {
  const proc = spawn(exe, [], { cwd: dir, timeout: 32000, windowsHide: true, stdio: ['pipe', 'pipe', 'inherit'] });
  const exit = once(proc, 'exit');
  const lines = createInterface({ input: proc.stdout, crlfDelay: Infinity })[Symbol.asyncIterator]();
  async function answer() {
    const line = await lines.next();
    assert.ok(!line.done);
    return JSON.parse(line.value);
  }
  const ready = answer().then(r => assert.ok(r.ready));
  async function call(op, id, raw) {
    await ready;
    proc.stdin.write(JSON.stringify({ op, id, raw }) + '\n');
    const reply = await answer();
    if (reply.error) throw Error(reply.error);
    return reply.ok;
  }
  function snapshot(id, { raw, token }) {
    const photo = digest([String(statSync(join(dir, id + '.png'), { bigint: true }).ino), id]);
    if (!raw) return { raw, photo, receipt: 'missing', token };
    const stat = statSync(token.key, { bigint: true });
    const receipt = digest([String(stat.ino), String(stat.mtimeNs), digest(raw)]);
    assert.deepEqual(raw, JSON.parse(readFileSync(token.key, 'utf8')));
    return { raw, photo, receipt, token };
  }
  return {
    call, read: async id => snapshot(id, await call('read', id)),
    commit: async (id, raw, prior) => snapshot(id, await call('write', id, { ...raw, _spkRevision: prior.token })),
    async close() { proc.stdin.end(); assert.deepEqual(await exit, [0, null]); },
  };
}

async function competition(dir, test, io, rival) {
  const initial = {};
  for (const id of 'ABC') initial[id] = await io.commit(id, seed[id].raw, await io.read(id));
  const output = project(api, initial, versions);
  const { req } = await compete(dir, initial, output, 'owner', null);
  const earlier = await rival.read('B');
  const held = await io.read('B');
  assert.equal(earlier.receipt, held.receipt);
  const external = test === 'same' ? initial.B.raw : exposure(initial.B.raw, -.375);
  const injected = {
    read: io.read,
    async commit(id, raw, prior) {
      if (test === 'changed' || test === 'same') await rival.commit(id, external, earlier);
      if (test === 'lease') {
        await io.call('take', id);
        await assert.rejects(rival.commit(id, external, earlier), /^Error: busy$/);
      }
      const saved = await io.commit(id, raw, prior);
      if (test === 'lease') await io.call('release', id);
      if (test === 'lost') throw Error('missing');
      return saved;
    },
  };
  const review = ['changed', 'same', 'lost'].includes(test);
  let db = openWriters(dir);
  try {
    if (review) {
      await assert.rejects(db.publish(req.editor, injected), test === 'lost' ? /^Error: missing$/ : /^Error: stale$/);
    } else assert.equal(await db.publish(req.editor, injected), 'published');
    assert.equal(await db.publish(req.C, io), 'published');
    await assert.rejects(rival.commit('B', output.B, earlier), /^Error: stale$/);
    const end = await io.read('B');
    const expected = ['changed', 'same'].includes(test) ? external : req.editor.next;
    assert.deepEqual(end.raw, expected);
    assert.notEqual(end.receipt, held.receipt);
    db.check();
    await io.reopen();
    db.close();
    db = openWriters(dir);
    db.check();
    assert.deepEqual(db.get('B').raw, req.editor.next);
    assert.equal(!!db.get('B').pending, review);
    assert.equal(await db.publish(req.editor, io), review ? 'review' : 'obsolete');
    assert.equal(await db.publish(req.C, io), 'obsolete');
    assert.equal((await io.read('B')).receipt, end.receipt);
    assert.deepEqual((await io.read('B')).raw, expected);
    assert.deepEqual((await io.read('C')).raw, output.C);
    assert.deepEqual((await io.read('A')).raw, initial.A.raw);
    assert.equal((await io.read('A')).receipt, initial.A.receipt);
    console.log('Native', test, review ? 'review' : 'published', 'verified');
  } finally {
    db.close();
  }
}

const deadline = setTimeout(() => process.exit(82), 100000);
const queueCases = ['before', 'during', 'missing', 'after', 'race'];
for (const test of [...queueCases, 'normal', 'same', 'changed', 'lease', 'lost']) {
  const dir = join(base, test);
  mkdirSync(dir);
  mkdirSync(join(dir, 'Sidecars'));
  writeFileSync(join(dir, 'private-test'), '1');
  for (const id of 'ABC') {
    writeFileSync(join(dir, id + '.png'), readFileSync(join(base, id + '.png')), { flag: 'wx' });
  }
  let active = client(dir);
  const rival = client(dir);
  const io = {
    read: id => active.read(id), commit: (...args) => active.commit(...args),
    call: (...args) => active.call(...args),
    async reopen() { await active.close(); active = client(dir); },
  };
  try {
    if (queueCases.includes(test)) await queueTrial(api, dir, test, io);
    else await competition(dir, test, io, rival);
  } finally {
    await Promise.all([active.close(), rival.close()]);
  }
}
clearTimeout(deadline);
