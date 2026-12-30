// Each phase runs in a new process against an isolated storage adapter.
// stage, recover and verify never share an in-memory database or session.
import assert from 'node:assert/strict';
import { existsSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { digest, openStudy, project, targets } from './batch_store.mjs';
import { change, freeze, preview, publishLag, replay } from './batch_journal.mjs';

export const cases = ['complete', 'cancel', 'before', 'dispatch', 'lost', 'same', 'manual', 'undo', 'race'];
export const sqliteOnly = ['transaction', 'lag', 'lagrace'];

function statuses(api, state, disk) {
  return preview(api, state, disk).map(r => r.outcome + '/' + r.status);
}

const expectedB = {
  manual: 'written/preserve', undo: 'written/restored', race: 'written/review',
};

function expectedC(mode, scenario) {
  const sql = mode === 'sqlite';
  switch (scenario) {
    case 'before': case 'cancel': return 'not-started/excluded';
    case 'dispatch': case 'transaction': case 'same': return 'unknown/review';
    case 'lag': case 'lagrace': return 'written/review';
    case 'lost': return sql ? 'written/review' : 'unknown/review';
    case 'undo': return sql ? 'written/restored' : 'written/review';
    default: return 'written/candidate';
  }
}

function checkDisk(data, projected, disk, scenario, phase) {
  const expected = { A: data.A.raw, B: projected.B, C: projected.C };
  if (['before', 'dispatch', 'transaction', 'cancel', 'lag', 'lagrace'].includes(scenario))
    expected.C = data.C.raw;
  if (scenario === 'undo' || (scenario === 'complete' && phase === 'verify')) {
    expected.B = data.B.raw;
    expected.C = data.C.raw;
  }
  if (scenario === 'race') {
    expected.B = structuredClone(projected.B);
    expected.B.adjustments.exposure = .625;
  }
  for (const id of 'ABC') {
    assert.deepEqual(disk[id].raw, expected[id], id + ' after ' + phase);
    assert.equal(disk[id].photo, data[id].photo);
  }
}

// The same request entry handles the first submission and all duplicates.
// An existing request never resumes an undispatched row implicitly.
async function submit(ctx, request, initial, dispatch) {
  if (ctx.db.initialized()) return replay(ctx.db.read(), request);
  assert.ok(initial && dispatch);
  replay(ctx.state, request);
  ctx.db.save(ctx.state, { B: initial.B.raw, C: initial.C.raw });
  await dispatch();
  return 'new';
}

async function recoverChecks(ctx, seed, projected, scenario, phase) {
  const { state, db, io, api, mode } = ctx;
  const disk = await io.inspect();
  checkDisk(seed, projected, disk, scenario, phase);
  assert.equal(disk.A.receipt, state.request.source.receipt);
  const before = statuses(api, state, disk);
  const expected = [expectedB[scenario] ?? 'written/candidate', expectedC(mode, scenario)];
  assert.deepEqual(before, phase === 'verify' ? ['written/restored', 'written/restored'] : expected);
  const pending = targets.filter(id => state.rows[id].pending);
  assert.deepEqual(pending, mode === 'sqlite' && ['lost', 'undo', 'lag', 'lagrace'].includes(scenario) ? ['C'] : []);
  if (mode === 'sqlite') {
    for (const id of targets) {
      let wanted = disk[id].raw;
      if (id === 'C' && ['lag', 'lagrace'].includes(scenario)) wanted = projected.C;
      if (id === 'C' && scenario === 'same') wanted = seed.C.raw;
      if (id === 'B' && scenario === 'race') wanted = projected.B;
      assert.deepEqual(db.document(id), wanted);
    }
  }
  const unchanged = digest(state);
  const count = io.count();
  for (let i = 0; i < 2; ++i) {
    assert.equal(await submit(ctx, structuredClone(state.request)), 'existing');
    assert.deepEqual(statuses(api, db.read(), await io.inspect()), before);
  }
  const different = structuredClone(state.request);
  different.plan[0][3] = 'another projection';
  await assert.rejects(submit(ctx, different), /changed request/);
  if (phase === 'verify' || scenario === 'undo') {
    for (const id of targets) assert.equal(await change(ctx, id, 'undo'), 'blocked');
  }
  assert.equal(io.count(), count);
  assert.deepEqual(await io.inspect(), disk);
  assert.equal(digest(db.read()), unchanged);
  const result = { before, pending, duplicateWrites: 0 };
  if (phase === 'verify') return result;

  if (scenario === 'complete') {
    for (const id of targets) assert.equal(await change(ctx, id, 'undo'), 'ok');
    checkDisk(seed, projected, await io.inspect(), scenario, 'verify');
  }
  if (scenario === 'manual') {
    assert.equal(state.rows.B.seq, 3);
    assert.equal(await change(ctx, 'B', 'undo'), 'blocked');
    // The first batch has been checked. A separate caller now edits the
    // source and confirms a new preview. The first request is never reused.
    const a = structuredClone(seed.A.raw);
    a.params.printBrightnessStops = .25;
    const revised = await io.commit('A', a, disk.A);
    const decode = api.sidecar.decodeSidecar;
    const src = decode(revised.raw), t = decode(disk.B.raw);
    assert.equal(api.printStyle.comparePrintStyle(src, t, seed.A.versions,
      new api.stocks.StockCatalog(api.catalogRows)).version, 1);
    const next = api.recipeProjection.previewPrintRecipe(src, t, seed.A.versions);
    const want = structuredClone(projected.B);
    want.params.printBrightnessStops = .25;
    assert.deepEqual(next, want);
    assert.equal(await change(ctx, 'B', 'follow', next), 'blocked');
    assert.deepEqual(await io.read('B'), disk.B);
    state.consent = { from: state.rows.B.generation, next: digest(next), source: revised.receipt };
    db.save(state);
    assert.equal(await change(ctx, 'B', 'follow', next), 'ok');
    assert.equal(await change(ctx, 'B', 'follow', next), 'blocked');
    assert.deepEqual((await io.read('B')).raw, want);
    assert.deepEqual(await io.read('A'), revised);
    assert.deepEqual(await io.read('C'), disk.C);
    result.explicit = true;
  }
  if (scenario === 'race') {
    assert.equal(await change(ctx, 'B', 'undo'), 'blocked');
    assert.deepEqual(await io.inspect(), disk);
  }
  if (mode === 'sqlite' && state.rows.C.pending) {
    if (scenario === 'lagrace') {
      const other = structuredClone(disk.C.raw);
      other.adjustments.exposure = -.375;
      await io.commit('C', other, disk.C);
    }
    const previous = await io.read('C');
    result.mirror = await publishLag(ctx, 'C');
    assert.equal(result.mirror, scenario === 'lag' ? 'published' : 'blocked');
    if (result.mirror === 'published') assert.deepEqual((await io.read('C')).raw, projected.C);
    else assert.deepEqual(await io.read('C'), previous);
    assert.equal(await publishLag(ctx, 'C'), 'blocked');
  }
  return result;
}

export async function trial({ api, seed, dir, io, mode, phase, scenario }) {
  const stage = phase === 'stage';
  const current = await io.inspect();
  if (stage) {
    for (const id of 'ABC') {
      assert.deepEqual(seed[id].raw, current[id].raw);
      assert.equal(seed[id].photo, current[id].photo);
    }
  }
  const inputs = Object.fromEntries([...('ABC')].map(id => [id, { ...seed[id], receipt: current[id].receipt }]));
  const outputs = project(api, inputs, seed.A.versions);
  if (mode === 'readonly') {
    assert.deepEqual(await io.inspect(), current);
    assert.equal(io.count(), 0);
    return { writes: 0, targets: Object.keys(outputs) };
  }
  const db = openStudy(dir, mode, stage);
  const state = stage ? freeze(current, outputs, scenario, Date.now()) : db.read();
  assert.equal(state.request.batchId, scenario);
  function fault(point, id, action) {
    if (scenario === 'before' && id === 'B' && point === 'confirmed') io.interrupt(point);
    if (id !== 'C') return;
    const stop = action === 'undo' ? scenario === 'undo' && point === 'sidecar' :
      (scenario === 'dispatch' && point === 'intent') ||
      (scenario === 'lost' && point === 'sidecar') ||
      (scenario === 'transaction' && point === 'uncommitted') ||
      (['lag', 'lagrace'].includes(scenario) && point === 'database');
    if (stop) io.interrupt(point);
    if (point === 'intent' && scenario === 'same') {
      // Another writer produces exactly the desired value. Check the old
      // token actually fails, while never attributing its write to this batch.
      return io.compete('C', outputs.C, current.C);
    }
  }
  const ctx = { api, db, state, mode, io, fault };
  let result;
  try {
    if (stage) {
      const run = async () => {
        assert.equal(await change(ctx, 'B', 'write', outputs.B), 'ok');
        if (scenario === 'manual') {
          const manual = structuredClone(outputs.B);
          manual.params.printBrightnessStops = 1;
          assert.equal(await change(ctx, 'B', 'edit', manual), 'ok');
          assert.equal(await change(ctx, 'B', 'edit', outputs.B), 'ok');
          assert.deepEqual((await io.read('B')).raw, outputs.B);
        }
        if (scenario !== 'cancel') {
          assert.equal(await change(ctx, 'C', 'write', outputs.C), scenario === 'same' ? 'blocked' : 'ok');
        }
        if (scenario === 'undo') {
          for (const id of targets) await change(ctx, id, 'undo');
          assert.fail('undo interrupt was not reached');
        }
        if (scenario === 'race') {
          const view = await io.inspect();
          assert.equal(statuses(api, state, view)[0], 'written/candidate');
          const edit = structuredClone(outputs.B);
          edit.adjustments.exposure = .625;
          await io.compete('B', edit, view.B);
          assert.equal(await change(ctx, 'B', 'undo'), 'blocked');
        }
        assert.deepEqual(await io.read('A'), current.A);
      };
      assert.equal(await submit(ctx, state.request, current, run), 'new');
      result = { writes: io.count() };
    } else {
      result = await recoverChecks(ctx, seed, outputs, scenario, phase);
    }
    assert.deepEqual(db.read(), state);
  } finally {
    db.close();
  }
  const files = ['', '-journal', '-wal', '-shm'].map(ext => join(dir, 'study.' + mode + ext));
  result.historyBytes = files.reduce((n, f) => n + (existsSync(f) ? statSync(f).size : 0), 0);
  return result;
}
