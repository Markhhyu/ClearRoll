// Synthetic transport and exceptions, real candidate stores and pinned desktop logic.
// No browser, native writer or device. The audit of native files is separate.
import assert from 'node:assert/strict';
import { mkdtempSync } from 'node:fs';
import { join } from 'node:path';
import { loadProduct } from './print_style.mjs';
import { openStudy, project } from './batch_store.mjs';
import { change, freeze, preview } from './batch_journal.mjs';
import { cases, sqliteOnly, trial } from './batch_trial.mjs';

const scratch = process.argv[2];
const api = await loadProduct(scratch);
const root = mkdtempSync(join(scratch, 'batch-'));
const clone = structuredClone;
const versions = [1, 2];
const seed = {};
for (const id of 'ABC') {
  const a = id === 'A', b = id === 'B', c = id === 'C';
  const raw = {
    processVersion: 1, state: { processed: {} }, decoder: 'libraw',
    params: { filmStock: 'kodak_vision3_50d', printStock: a ? 'kodak_2393' : 'kodak_2383',
      autoExposure: false, scanFilm: false, digitalIntermediate: false, extendedDynamicRange: false,
      printBrightnessStops: a ? .75 : b ? 1.25 : -.5,
      exposureBaselineEV: b ? -.5 : 0, exposureCompensationEV: b ? .5 : 0,
      yFilterShift: c ? .125 : 0, mFilterShift: c ? -.125 : 0, future: { id } },
    adjustments: { enabled: true, exposure: b ? .25 : 0,
      local: c ? [{ id, kind: 'radial', exposure: .5, cx: .4, cy: .6, radius: .25 }] : [] },
    decode: { whiteBalance: 'Custom', temperature: b ? 6400 : 5500, tint: b ? 3 : 0 },
    geometry: { quarterTurns: a ? 0 : 1 }, unknown: [id, true],
  };
  seed[id] = { versions, photo: id, receipt: id + '-initial', raw };
}

class Stop extends Error {}
function adapter(disk) {
  let writes = 0;
  return {
    inspect: async () => clone(disk), read: async id => clone(disk[id]), count: () => writes,
    async commit(id, raw, expected) {
      const prev = disk[id];
      assert.equal(prev.photo, expected.photo);
      assert.equal(prev.receipt, expected.receipt, 'stale');
      writes++;
      disk[id] = { ...prev, receipt: prev.receipt + '*', raw: clone(raw) };
      return clone(disk[id]);
    },
    async compete(id, raw, expected) {
      const now = await this.commit(id, raw, expected);
      await assert.rejects(this.commit(id, expected.raw, expected), /stale/);
      assert.deepEqual(disk[id], now);
    },
    interrupt(point) { throw new Stop(point); },
  };
}

const stops = { before: 'confirmed', dispatch: 'intent', lost: 'sidecar', undo: 'sidecar',
  transaction: 'uncommitted', lag: 'database', lagrace: 'database' };
let runs = 0, phases = 0, stopped = 0;
for (const mode of ['readonly', 'json', 'sqlite']) {
  const list = mode === 'readonly' ? ['base'] : [...cases, ...(mode === 'sqlite' ? sqliteOnly : [])];
  for (const scenario of list) {
    const disk = clone(seed);
    const dir = mkdtempSync(join(root, mode + '-' + scenario + '-'));
    const sequence = ['stage', 'recover'];
    if (scenario === 'complete') sequence.push('verify');
    for (const phase of sequence) {
      const io = adapter(disk);
      const run = trial({ api, seed: clone(seed), dir, io, mode, phase, scenario });
      if (phase === 'stage' && stops[scenario]) {
        await assert.rejects(run, e => e instanceof Stop && e.message === stops[scenario]);
        stopped++;
      } else {
        await run;
      }
      if (phase !== 'stage') {
        const changes = phase === 'verify' ? 0 : ({ complete: 2, manual: 2, lag: 1, lagrace: 1 }[scenario] ?? 0);
        assert.equal(io.count(), changes);
      }
      if (mode === 'readonly' || phase === 'verify') {
        for (const id of 'ABC') assert.deepEqual(disk[id].raw, seed[id].raw);
      }
      phases++;
    }
    runs++;
  }
}
assert.deepEqual([runs, phases, stopped], [22, 46, 11]);

// Negative controls for the frozen request and the actual undo entry.
for (const mode of ['json', 'sqlite']) {
  const dir = mkdtempSync(join(root, 'guards-'));
  assert.throws(() => openStudy(dir, mode, false), /missing history/);
  const disk = clone(seed);
  const output = project(api, seed, versions);
  assert.throws(() => freeze({ ...seed, C: seed.B }, output, 'dup', Date.now()));
  const state = freeze(seed, output, 'guards', Date.now());
  const db = openStudy(dir, mode, true);
  const io = adapter(disk);
  const ctx = { api, mode, io, db, state, fault() {} };
  try {
    db.save(state, { B: seed.B.raw, C: seed.C.raw });
    disk.A.receipt = 'new';
    assert.equal(await change(ctx, 'B', 'write', output.B), 'blocked');
    disk.A = clone(seed.A);
    assert.equal(await change(ctx, 'B', 'write', output.B), 'ok');
    const committed = clone(disk.B);
    const checks = [
      s => { s.expires = Date.now(); },
      s => { s.rows.B.pre = null; },
      s => { s.rows.B.pre.unknown = []; },
      s => { s.rows.B.events = []; },
      s => { s.rows.B.events.push(clone(s.rows.B.events[1])); },
      s => { s.rows.B.editor = 'taken-over'; },
      s => { s.rows.B.editor = 'unknown'; },
      () => { disk.B.photo = 'other'; },
      () => { disk.B.receipt = 'replaced'; },
      () => { disk.B.raw.params.printBrightnessStops = .25; },
    ];
    assert.equal(preview(api, state, disk, state.expires)[0].reason, 'expired');
    for (const mutate of checks) {
      const changed = clone(state);
      mutate(changed);
      assert.notEqual(preview(api, changed, disk)[0].status, 'candidate');
      assert.equal(await change({ ...ctx, state: changed }, 'B', 'undo'), 'blocked');
      assert.equal(io.count(), 1);
      assert.deepEqual(db.read(), state);
      disk.B = clone(committed);
    }
  } finally {
    db.close();
  }
}
console.log('Synthetic only:', runs, 'scenarios,', phases, 'phases,', stopped, 'exceptions and both guard sets passed');
