// One sequence at a time. Timers and the probe binary are identical in all arms.
// Both wrappers retain the #355 safety sampler. Only observe.py adds telemetry.
import assert from 'node:assert/strict';
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { setTimeout as wait } from 'node:timers/promises';
import { createRunner } from '../collect.mjs';
import { match } from './run.mjs';
import { original, pack, verifyArm } from './verify.mjs';

const read = path => JSON.parse(readFileSync(path, 'utf8'));
const order = '010101010101';
const observe = join(import.meta.dirname, 'diagnostics/observe.py');
const plans = {
  // Inverse orders across launch contexts. Each comparison stays within one.
  extra: [[30, false], [30, true], [30, false]],
  inverse: [[30, true], [30, false], [30, true]],
  // "Hot" means no deliberate rest after a previous validated 12-call arm.
  // Follow the first triplet immediately with its inverse (no handoff).
  interval: [[60, true], [0, true], [60, true], [0, true], [60, true], [0, true]],
};

function verifyObservation(dir, row, observed, epoch) {
  const path = join(dir, 'arm/env.json');
  assert.equal(existsSync(path), observed);
  if (!observed) return;
  const env = read(path);
  assert.equal(env.status, 'ok');
  assert.equal(env.launcher.startedAtMs, row.startMs + epoch);
  assert.equal(env.launcher.exitCode, 0);
  assert.equal(env.jobs.childMembership.inInnerJob, true);
  assert.equal(env.interventions.executionSpeedThrottleDisable.requested, false);
  assert.equal(env.launcher.budget.acLostDetected, false);
  assert.equal(env.launcher.budget.budgetExceeded, false);
}

export async function contrast(exe, ort, inputs, root, plan) {
  assert(Object.hasOwn(plans, plan));
  for (const key of ['CLEARROLL_ORT_THREADS', 'SPEKTRALAB_ORT_THREADS']) assert(!process.env[key]);
  const epoch = Date.now();
  const start = performance.now();
  const rows = [];
  mkdirSync(root);
  for (const [index, [delay, observed]] of plans[plan].entries()) {
    const dir = join(root, String(index));
    const { run, probe, checkPins } = createRunner(exe, ort, dir, {
      frozenInputs: inputs, launcher: observed ? observe : undefined,
    });
    assert.equal(probe, original);
    const before = performance.now();
    if (delay) await wait(1000 * delay);
    const waitMs = delay ? performance.now() - before : 0;
    const { report } = run('arm', 'B', order);
    assert.equal(report.effectiveIntraThreads, 12);
    const data = join(dir, 'arm/data');
    match(data, order);
    const row = pack(data, epoch);
    const summary = verifyArm(row, 'B');
    assert.equal(checkPins(), original);
    verifyObservation(dir, row, observed, epoch);
    const last = rows.at(-1);
    const gap = row.startMs - (last ? last.startMs + last.summary.outerWallMs : 0);
    assert(gap >= delay * 1000 - 500 && gap <= delay * 1000 + 15000, 'unplanned gap');
    rows.push({ observed, delay, waitMs, gap, startMs: row.startMs, summary });
  }
  const elapsedMs = performance.now() - start;
  assert(elapsedMs <= 3600000);
  writeFileSync(join(root, 'complete.json'), JSON.stringify({ plan, epoch, rows, elapsedMs }) + '\n',
    { flag: 'wx' });
}

if (import.meta.main) {
  const [exe, ort, inputs, root, plan] = process.argv.slice(2);
  assert(exe && ort && inputs && root && plan);
  await contrast(resolve(exe), resolve(ort), resolve(inputs), resolve(root), plan);
}
