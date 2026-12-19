// Recompute contrasts from a small allowlist. No process names, paths, PIDs,
// absolute clock epochs, raw PDH status strings, logs or binary arrays.
import assert from 'node:assert/strict';
import { readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { sha } from '../inputs.mjs';
import { pins } from '../replay.mjs';
import { original, pack, verifyArm } from './verify.mjs';

const read = path => JSON.parse(readFileSync(path, 'utf8'));
const prior = read(join(import.meta.dirname, '../paired.json'));
const digest = x => sha(Buffer.from(JSON.stringify(x)));
const arrays = digest([...'010101010101'].map(id => prior.rows.preflight.fingerprints.A[id]));
const median = xs => {
  const s = xs.toSorted((a, b) => a - b);
  return s.length ? (s[Math.floor((s.length - 1) / 2)] + s[Math.floor(s.length / 2)]) / 2 : null;
};

function perf(source) {
  const rows = source.effectiveFrequency.samples.rows;
  const valid = rows.filter(([, pct]) => Number.isFinite(pct));
  function window(start, end) {
    const values = valid.filter(([t]) => t >= start && t < end);
    return median(values.map(([, pct]) => pct));
  }
  return [valid.length, window(0, 2000), window(5000, rows.at(-1)?.[0] - 1000)];
}

function telemetry(env) {
  assert.equal(env.status, 'ok');
  assert.equal(env.jobs.childMembership.inInnerJob, true);
  assert.equal(env.interventions.executionSpeedThrottleDisable.requested, false);
  const { affinity, priorityClass, powerThrottling } = env.child.start;
  const inherited = env.jobs.inherited;
  return { inJob: inherited.membership?.inAnyJob ?? null,
    limits: inherited.limits?.limitFlags ?? null,
    cpuControl: inherited.cpuRateControl?.controlFlags ?? null,
    affinityCount: affinity?.processorCount ?? null, priority: priorityClass?.value ?? null,
    qosControl: powerThrottling?.controlMask ?? null, qosState: powerThrottling?.stateMask ?? null,
    pdh: perf(env) };
}

function cpuControl(dir, count, epoch) {
  const control = read(join(dir, 'cpu_control.json'));
  assert.equal(control.status, 'ok');
  assert.equal(control.result.allWorkersExitedCleanly, true);
  assert.equal(control.params.workers, count);
  assert.equal(control.params.seconds, 15);
  assert.equal(control.backgroundLoad.acLostObserved, false);
  const workers = control.workers.map(({ index, exitCode, result }, i) => {
    assert.equal(index, i);
    assert.equal(exitCode, 0);
    assert.equal(result.index, i);
    assert.equal(result.status, 'ok');
    return result.buckets.map(([, , time, cpu, count]) => [time, cpu, count]);
  });
  return { workers, startMs: control.startedAtMs - epoch, elapsedMs: control.outerWallMs, pdh: perf(control),
    limits: control.jobs.inherited.limits?.limitFlags ?? null,
    cpuControl: control.jobs.inherited.cpuRateControl?.controlFlags ?? null,
    peakResidual: control.backgroundLoad.residualSustained10MaxPp };
}

export function capture(base) {
  const epoch = read(join(base, 'lead/r1-fixed/arm-0/launch.json')).startedAtMs;
  function sequence(owner, name) {
    const dir = join(base, owner, name);
    const result = read(join(dir, 'complete.json'));
    assert.equal(result.plan, name);
    const runs = result.rows.map(({ observed, waitMs, summary, delay }, i) => {
      const root = join(dir, String(i));
      assert.deepEqual(read(join(root, 'pins.json')), pins);
      const data = join(root, 'arm/data');
      const row = pack(data, epoch);
      assert.deepEqual(verifyArm(row, 'B'), summary);
      const launch = read(join(root, 'arm/launch.json'));
      assert.equal(launch.startedAtMs, row.startMs + epoch);
      assert.equal(launch.exitCode, 0);
      assert.equal(launch.outerWallMs, row.outerWallMs);
      const residual = launch.samples.map(([, busy, own, , , ac]) => {
        assert.equal(ac, 1);
        return busy - own;
      });
      const max = Math.max(...residual.slice(9).map((_, k) =>
        residual.slice(k, k + 10).reduce((a, b) => a + b) / 10));
      return { ...row, outputs: digest(read(join(data, 'fingerprints.json'))),
        observed, waitMs, delay, peakResidual: max,
        env: observed ? telemetry(read(join(root, 'arm/env.json'))) : null };
    });
    return { owner, name, runs, elapsedMs: result.elapsedMs, startMs: result.epoch - epoch };
  }
  return { schema: 1, pins, probe: original,
    r2: [sequence('antigravity', 'inverse'), sequence('lead', 'extra')],
    controls: ['antigravity', 'lead'].map(owner => ({
      owner, runs: ['cpu', 'low', 'repeat'].map((name, i) =>
        cpuControl(join(base, owner, name), i === 1 ? 1 : 12, epoch)),
    })),
    r3: sequence('lead', 'interval') };
}

function checkPerf(values) {
  assert.equal(values.length, 3);
  assert(Number.isSafeInteger(values[0]) && values[0] >= 0);
  assert(values.slice(1).every(v => v === null || Number.isFinite(v) && v >= 0));
}

function checkCpu(control, expectedCount) {
  assert.equal(control.workers.length, expectedCount);
  assert(Number.isSafeInteger(control.startMs));
  assert(control.elapsedMs >= 15000 && control.elapsedMs <= 20000);
  assert(Number.isFinite(control.peakResidual) && control.peakResidual < 40);
  checkPerf(control.pdh);
  // Use observed times, not target bucket numbers. Exclude bins that straddle
  // the split, and report iteration throughput separately from CPU occupancy.
  const groups = [[], []];
  for (const worker of control.workers) {
    let t = 0, cpu = 0, n = 0;
    const before = groups.map(group => group.length);
    for (const [end, totalCpu, count] of worker) {
      assert([end, totalCpu, count].every(Number.isFinite));
      assert(end > t && totalCpu >= cpu && totalCpu <= end + 50 && Number.isSafeInteger(count) && count >= n);
      const group = end <= 2200 ? groups[0] : t >= 4900 ? groups[1] : null;
      if (group) group.push([end - t, totalCpu - cpu, count - n]);
      [t, cpu, n] = [end, totalCpu, count];
    }
    assert(groups.every((bins, i) => bins.length > before[i]));
    assert(t >= 14995 && t <= control.elapsedMs + 1 && cpu > 0 && n > 0);
  }
  const rates = groups.map(bins => {
    assert(bins.length);
    const sum = col => bins.reduce((s, b) => s + b[col], 0);
    assert(sum(1) > 0 && sum(2) > 0);
    return { bins: bins.length, iterationsPerSecond: sum(2) * 1000 / sum(0),
      iterationsPerCpuSecond: sum(2) * 1000 / sum(1), cpuFraction: sum(1) / sum(0) };
  });
  return { rates, changePct: 100 * (rates[1].iterationsPerSecond / rates[0].iterationsPerSecond - 1),
    pdh: control.pdh };
}

export function replay(data) {
  assert.equal(data.schema, 1);
  assert.deepEqual(data.pins, pins);
  assert.equal(data.probe, original);
  assert.equal(data.r2.length, 2);
  assert.equal(data.controls.length, 2);
  const [a, b] = data.controls.map(group => group.runs);
  // The first synthetic control followed each context's wrapper crossover.
  // Only after seeing the decline did we schedule the 1 and 12 worker returns.
  const windows = [data.r2[0], a[0], data.r2[1], ...b, ...a.slice(1), data.r3];
  for (let i = 1; i < windows.length; i++) {
    const prev = windows[i - 1];
    assert(windows[i].startMs >= prev.startMs + prev.elapsedMs, 'overlapping controls');
  }
  let end = 0;
  function check(group, name, owner, extras, delays) {
    assert.equal(group.owner, owner);
    assert.equal(group.name, name);
    assert.equal(group.runs.length, extras.length);
    assert(Number.isSafeInteger(group.startMs) && group.startMs >= end);
    end = group.startMs;
    const rows = group.runs.map((row, i) => {
      assert.equal(row.delay, delays[i]);
      assert.equal(row.observed, Boolean(extras[i]));
      assert.equal(row.outputs, arrays);
      assert(Number.isFinite(row.peakResidual) && row.peakResidual < 40);
      if (row.observed) {
        checkPerf(row.env.pdh);
        for (const key of ['limits', 'cpuControl', 'affinityCount', 'priority', 'qosControl', 'qosState']) {
          assert(row.env[key] === null || Number.isSafeInteger(row.env[key]));
        }
      } else assert.equal(row.env, null);
      const stats = verifyArm(row, 'B');
      const gap = row.startMs - end;
      assert(Number.isFinite(row.waitMs) && row.waitMs >= 0);
      if (!row.delay) assert.equal(row.waitMs, 0);
      assert(row.waitMs >= row.delay * 1000 - 500 && gap >= row.waitMs - 1 && gap <= row.delay * 1000 + 15000);
      end = row.startMs + row.outerWallMs;
      return { ...stats, waitMs: row.waitMs, gapMs: gap, elapsedMs: gap + row.outerWallMs,
        pdh: row.env?.pdh ?? null };
    });
    assert(Number.isFinite(group.elapsedMs) && group.elapsedMs <= 3600000);
    assert(group.startMs + group.elapsedMs >= end - 1 && group.startMs + group.elapsedMs <= end + 15000);
    return rows;
  }
  return {
    inverse: check(data.r2[0], 'inverse', 'antigravity', [1, 0, 1], [30, 30, 30]),
    extra: check(data.r2[1], 'extra', 'lead', [0, 1, 0], [30, 30, 30]),
    controls: data.controls.map(({ owner, runs }, k) => {
      assert.equal(owner, ['antigravity', 'lead'][k]);
      assert.equal(runs.length, 3);
      return runs.map((control, i) => checkCpu(control, i === 1 ? 1 : 12));
    }),
    interval: check(data.r3, 'interval', 'lead', [1, 1, 1, 1, 1, 1], [60, 0, 60, 0, 60, 0]),
  };
}

if (import.meta.main) {
  const [input, output] = process.argv.slice(2);
  const data = output ? capture(input) : read(input);
  const summary = replay(data);
  if (output) writeFileSync(output, JSON.stringify(data).replaceAll('],[', '],\n[') + '\n', { flag: 'wx' });
  console.log(JSON.stringify(summary, null, 2));
}
