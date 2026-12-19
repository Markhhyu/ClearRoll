// Serialize only numeric samples and verified references to the #355 settings.
import assert from 'node:assert/strict';
import { readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { sha } from '../inputs.mjs';
import { pins } from '../replay.mjs';
import { columns, original, pack, verifyArm } from './verify.mjs';

const read = path => JSON.parse(readFileSync(path, 'utf8'));
const prior = read(join(import.meta.dirname, '../paired.json'));
const truth = prior.rows.preflight.fingerprints.A;
const digest = value => sha(Buffer.from(JSON.stringify(value)));
const settings = digest([prior.common, prior.commonCall, prior.arms, truth]);
const pilots = ['lead', 'antigravity'];
const blocks = ['lead', 'antigravity', 'antigravity', 'lead'];
const expectedCheck = {
  rejected: prior.rows.preflight.negativeCases, recovered: true,
  afterFailure: digest([truth[0]]), reference: digest(truth),
};

function preflight(dir) {
  const receipt = read(join(dir, 'complete.json'));
  assert.equal(receipt.probe, original);
  assert.equal(receipt.plan, 'check');
  const bad = read(join(dir, 'bad/data/report.json'));
  assert(bad.selfChecks.ok && bad.selfChecks.recoveryOk && bad.selfChecks.allNegativeCasesRejected);
  for (const name of receipt.rejected) {
    assert.equal(bad.cases[name].rejected, true);
    assert.equal(bad.cases[name].fallbackUsed, false);
  }
  const arrays = subdir => digest(read(join(dir, subdir, 'data/fingerprints.json')));
  return { rejected: receipt.rejected, recovered: receipt.recovered,
    afterFailure: arrays('bad'), reference: arrays('clean') };
}

function residual(samples) {
  assert(samples.length >= 10);
  let peak = -Infinity;
  for (let i = 0; i < samples.length; i++) {
    const [t, busy, own, ws, , ac] = samples[i];
    assert([t, busy, own, ws].every(Number.isFinite));
    assert(t > (samples[i - 1]?.[0] ?? 0) && ws > 0 && ws <= 6 * 2 ** 30 && ac === 1);
    if (i >= 9) peak = Math.max(peak,
      samples.slice(i - 9, i + 1).reduce((sum, [, b, p]) => sum + b - p, 0) / 10);
  }
  assert(peak < 40);
  return peak;
}

export function capture(base) {
  const epoch = read(join(base, 'lead/r1-fixed/arm-0/launch.json')).startedAtMs;
  function group(owner, path) {
    const dir = join(base, owner, path);
    const receipt = read(join(dir, 'complete.json'));
    assert.equal(receipt.plan, path === 'r1-fixed' ? 'fixed' : 'rollback');
    assert.deepEqual(read(join(dir, 'pins.json')), pins);
    const rows = receipt.runs.map(({ id, arm, cooldownMs, summary }, i) => {
      assert.equal(id, 'arm-' + i);
      const root = join(dir, id);
      const row = pack(join(root, 'data'), epoch);
      assert.deepEqual(verifyArm(row, arm), summary);
      const launch = read(join(root, 'launch.json'));
      assert.equal(launch.startedAtMs, row.startMs + epoch);
      assert.equal(launch.outerWallMs, row.outerWallMs);
      assert.equal(launch.cpuMs, row.processCpuMs);
      assert.equal(launch.exitCode, 0);
      return { ...row, cooldownMs, samples: launch.samples.length,
        peakResidual: residual(launch.samples), outputs: digest(read(join(root, 'data/fingerprints.json'))) };
    });
    return { owner, probe: receipt.probe, rows };
  }
  return { schema: 1, columns, settings, pins, check: preflight(join(base, 'lead/r1-check')),
    pilots: pilots.map(owner => group(owner, 'r1-fixed')),
    blocks: blocks.map((owner, i) => group(owner, 'r1-rollback-' + (i + 1))) };
}

export function replay(data) {
  assert.equal(data.schema, 1);
  assert.deepEqual(data.columns, columns);
  assert.equal(data.settings, settings);
  assert.deepEqual(data.pins, pins);
  assert.deepEqual(data.check, expectedCheck);
  let previousEnd = 0;
  function sequence(groups, owners, arms) {
    assert.equal(groups.length, owners.length);
    return groups.map(({ owner, probe, rows }, b) => {
      assert.equal(owner, owners[b]);
      assert.equal(probe, original);
      assert.equal(rows.length, arms.length);
      const summaries = rows.map((row, i) => {
        assert.equal(row.arm, arms[i]);
        const summary = verifyArm(row, arms[i]);
        assert.equal(row.outputs, digest(row.fingerprints.map(index => truth[index])));
        assert(Number.isSafeInteger(row.samples) && row.samples >= 10);
        assert(Number.isFinite(row.peakResidual) && row.peakResidual < 40);
        assert(Number.isFinite(row.cooldownMs) && row.cooldownMs >= 29500 && row.cooldownMs <= 45000);
        const separationMs = row.startMs - previousEnd;
        if (!previousEnd) assert.equal(row.startMs, 0);
        else {
          assert(separationMs >= row.cooldownMs - 500);
          // Pilot handoffs have an open upper bound. ABA blocks are scheduled.
          if (arms === 'ABA' && (b || i)) {
            const plan = i ? 30000 : 180000;
            assert(separationMs >= plan - 500 && separationMs <= plan + 15000);
          }
        }
        previousEnd = row.startMs + row.outerWallMs;
        const earlyMs = (row.calls[1][5] + row.calls[2][5]) / 2;
        return { ...summary, separationMs, earlyMs, lateOverEarly: summary.tailRunMs / earlyMs };
      });
      return { owner, summaries };
    });
  }
  const pilot = sequence(data.pilots, pilots, 'B');
  const crossover = sequence(data.blocks, blocks, 'ABA');
  const effect = (a, b) => 100 * (b.activeMs / a.activeMs - 1);
  return { pilot, crossover,
    secondEnvironmentPct: [[0, 1], [3, 2]].map(([a, b]) =>
      crossover[a].summaries.map((row, i) => effect(row, crossover[b].summaries[i]))),
    restored24Pct: crossover.map(({ summaries: r }) => effect(r[0], r[2])) };
}

if (import.meta.main) {
  const [input, output] = process.argv.slice(2);
  const data = output ? capture(input) : read(input);
  const result = replay(data);
  if (output) writeFileSync(output, JSON.stringify(data).replaceAll('],[', '],\n[') + '\n', { flag: 'wx' });
  console.log(JSON.stringify(result, null, 2));
}
