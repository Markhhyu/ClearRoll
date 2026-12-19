// One block per invocation. Same Job, AC and load watchdogs with the meter on or off.
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { existsSync, mkdirSync, readFileSync, realpathSync, statfsSync, writeFileSync } from 'node:fs';
import { dirname, join, relative, resolve, sep } from 'node:path';
import { setTimeout as sleep } from 'node:timers/promises';
import { createRunner } from '../collect.mjs';
import { match } from '../decay/run.mjs';
import { original, pack, verifyArm } from '../decay/verify.mjs';

const read = path => JSON.parse(readFileSync(path, 'utf8'));
const save = (path, value) => writeFileSync(path, JSON.stringify(value) + '\n', { flag: 'wx' });
const launcher = join(import.meta.dirname, 'track.py');
const order = '010101010101';

export function schedule(reverse) {
  const rows = [];
  for (const workers of [1, 12]) {
    const add = (role, seconds, meter = true) =>
      rows.push({ role, workers: seconds ? workers : 0, seconds, meter });
    add('anchor', 10);
    if (workers === 12) {
      add('probe', 0);
      add('probe', 0, false);
    }
    for (const n of [1, 2, 3, 5, 10, 30, 60]) {
      add('scan', n);
      if (workers === 12 && n === 10) add('cost', n, false);
    }
    if (workers === 12) add('probe', 0);
    add('anchor', 10);
  }
  return reverse ? rows.reverse() : rows;
}

function check(dir, plan, elapsed) {
  const track = read(join(dir, 'track.json'));
  const cpu = plan.workers !== 0;
  const log = read(join(dir, cpu ? 'cpu_control.json' : 'env.json'));
  assert.equal(track.enabled, plan.meter);
  assert.equal(log.status, 'ok');
  assert(log.jobs.inner.killOnJobClose && log.jobs.inner.nonInheritable);
  const rows = log.backgroundLoad.samples;
  assert(rows.length && rows.every(r => r[5] === 1 && r[3] <= 6 * 2 ** 30));
  assert((log.backgroundLoad.residualSustained10MaxPp ?? 0) < 40);
  if (cpu) {
    assert.equal(log.params.seconds, plan.seconds);
    assert.equal(log.workers.length, plan.workers);
    assert(log.result.allWorkersExitedCleanly && log.outerWallMs <= log.bounds.hardWallMs);
    for (const [i, w] of log.workers.entries()) {
      const r = w.result;
      assert(w.index === i && r.index === i && w.exitCode === 0 && w.innerJobMember);
      assert(r.containedInOwnKillOnCloseJob && r.status === 'ok' && !w.killedByLauncher);
      assert(r.startPerfNs >= track.begin * 1e9 && r.elapsedMs >= plan.seconds * 1000 - 1);
      assert(r.iterations > 0 && r.processCpuMs > 0 && r.buckets.at(-1)[4] === r.iterations);
    }
  } else {
    assert.equal(log.launcher.outerWallMs, elapsed);
    assert.equal(log.launcher.exitCode, 0);
    assert(log.jobs.childMembership.inInnerJob);
    assert.equal(log.interventions.executionSpeedThrottleDisable.requested, false);
  }
  return { begin: track.begin, wall: cpu ? log.outerWallMs : elapsed };
}

async function series(exe, ort, inputs, root, direction) {
  assert(['forward', 'reverse'].includes(direction));
  const repo = resolve(import.meta.dirname, '../../../..');
  assert(relative(repo, realpathSync(dirname(root))).startsWith('..' + sep));
  for (const key of ['CLEARROLL_ORT_THREADS', 'SPEKTRALAB_ORT_THREADS']) assert(!process.env[key]);
  const start = performance.now();
  const stop = join(dirname(root), 'STOP');
  const runs = [];
  mkdirSync(root);
  for (const [i, plan] of schedule(direction === 'reverse').entries()) {
    const dir = join(root, String(i)), arm = join(dir, 'arm');
    const disk = statfsSync(root);
    assert(disk.bavail * disk.bsize >= 2 ** 30);
    const env = { ...process.env, STUDY_STOP: stop, STUDY_METER: plan.meter ? 'on' : 'off' };
    const rest = performance.now();
    await sleep(5000);
    const wait = performance.now() - rest;
    assert(!existsSync(stop) && wait >= 4500 && wait <= 20000);
    assert(performance.now() - start < 3300000);
    const launch = performance.now();
    let probe = null;
    if (plan.workers) {
      mkdirSync(dir);
      const result = spawnSync('python', ['-B', launcher, '--out', arm,
        '--seconds', String(plan.seconds), '--workers', String(plan.workers)],
      { env, windowsHide: true, stdio: 'inherit', timeout: (plan.seconds + 15) * 1000 });
      assert.equal(result.status, 0, 'CPU control failed');
    } else {
      const runner = createRunner(exe, ort, dir, { frozenInputs: inputs, launcher });
      assert.equal(runner.probe, original);
      const { report } = runner.run('arm', 'B', order, 'measure', env);
      assert.equal(report.effectiveIntraThreads, 12);
      const data = join(arm, 'data');
      match(data, order);
      probe = pack(data, report.startedAtMs);
      verifyArm(probe, 'B');
      assert.equal(runner.checkPins(), original);
    }
    const { begin, wall } = check(arm, plan, probe?.outerWallMs);
    const last = runs.at(-1);
    const gap = last ? (begin - last.begin) * 1000 - last.wall : launch - start;
    const total = performance.now() - launch;
    assert(gap >= 4500 && gap <= 20000 && total >= wall - 1 && total <= wall + 15000);
    runs.push({ ...plan, begin, gap, wait, total, wall, probe });
    console.log(i, plan.role, plan.workers, plan.seconds, Math.round(wall));
    save(join(dir, 'checked.json'), runs.at(-1));
  }
  const elapsed = performance.now() - start;
  assert(elapsed <= 3600000);
  save(join(root, 'complete.json'), { direction, elapsed, runs });
}

if (import.meta.main) {
  const [exe, ort, inputs, root, direction] = process.argv.slice(2);
  await series(...[exe, ort, inputs, root].map(p => resolve(p)), direction);
}
