// Both launch environments invoke this file in the same checkout. No product changes.
import assert from 'node:assert/strict';
import { readFileSync, writeFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { setTimeout as wait } from 'node:timers/promises';
import { checked, createRunner, hashes } from '../collect.mjs';
import { loadRunOutputsFromDir, verifyAbaRollback, verifyCheckModeReport } from '../oracle/run_oracle.mjs';
import { sha } from '../inputs.mjs';
import { pins } from '../replay.mjs';
import { pack, verifyArm } from './verify.mjs';

const prior = JSON.parse(readFileSync(join(import.meta.dirname, '../paired.json'), 'utf8')).rows;
const expected = prior.preflight.fingerprints.A;
assert.deepEqual(expected, prior.preflight.fingerprints.B);
assert.deepEqual(pins, prior.pins);
const order = '010101010101';
const plans = {
  fixed: ['B'],
  rollback: ['A', 'B', 'A'],
};
const save = (path, data) => writeFileSync(path, JSON.stringify(data) + '\n', { flag: 'wx' });

// Compare every array to the corresponding verified production fingerprint,
// including the successful inference after rejected inputs.
export function match(data, images) {
  const outputs = loadRunOutputsFromDir(data, images.length);
  const fingerprints = outputs.map((frame, i) => {
    const actual = ['prob', 'mask', 'sdf'].map(key => sha(frame[key]));
    assert.deepEqual(actual, expected[Number(images[i])], 'output drift at ' + (i + 1));
    return actual;
  });
  save(join(data, 'fingerprints.json'), fingerprints);
  return outputs;
}

export async function execute(exe, ort, inputs, root, plan, digest = prior.probe) {
  assert(Object.hasOwn(plans, plan) || plan === 'check');
  for (const key of ['CLEARROLL_ORT_THREADS', 'SPEKTRALAB_ORT_THREADS']) assert(!process.env[key]);
  const { run, probe, checkPins, elapsed } = createRunner(exe, ort, root, { frozenInputs: inputs });
  assert.equal(probe, digest);
  const record = { probe, plan, startedAtMs: Date.now(), runs: [] };
  if (plan === 'check') {
    const bad = run('bad', 'A', '01', 'check');
    const clean = run('clean', 'A', '01', 'reference');
    match(join(root, 'clean/data'), '01');
    bad.report.recovery.outputs = match(bad.dir, '0')[0];
    checked(verifyCheckModeReport(bad.report, clean.result.summary.representatives));
    assert.deepEqual(hashes(clean.result.summary.representatives), expected);
    record.rejected = Object.keys(bad.report.cases);
    record.recovered = true;
  } else {
    const results = [];
    for (const [i, arm] of plans[plan].entries()) {
      const before = performance.now();
      await wait(30000);
      const cooldownMs = performance.now() - before;
      assert.equal(checkPins(), probe);
      const id = 'arm-' + i;
      const { result, report } = run(id, arm, order);
      assert.equal(report.effectiveIntraThreads, arm === 'B' ? 12 : 24);
      assert.equal(report.actualRunSuccesses, 12);
      assert.deepEqual(hashes(result.summary.representatives), expected);
      match(join(root, id, 'data'), order);
      const row = pack(join(root, id, 'data'), record.startedAtMs);
      const summary = verifyArm(row, arm);
      record.runs.push({ id, arm, cooldownMs, summary });
      results.push(result);
    }
    if (plan === 'rollback') checked(verifyAbaRollback(...results));
  }
  assert.equal(checkPins(), probe);
  record.elapsedMs = elapsed();
  save(join(root, 'complete.json'), record);
}

if (import.meta.main) {
  const [exe, ort, inputs, root, plan, digest] = process.argv.slice(2);
  assert(exe && ort && inputs && root && plan);
  await execute(resolve(exe), resolve(ort), resolve(inputs), resolve(root), plan, digest);
}
