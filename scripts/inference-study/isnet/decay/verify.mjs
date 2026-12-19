// The offline record has no paths, absolute timestamps, logs or pixel data.
// Require matching *observed* settings before referring to the #355 templates.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { verifyRun } from '../oracle/run_oracle.mjs';
import { pins } from '../replay.mjs';

const read = path => JSON.parse(readFileSync(path, 'utf8'));
const prior = read(join(import.meta.dirname, '../paired.json'));
export const original = prior.rows.probe;
const expected = prior.rows.preflight.fingerprints.A;
const order = '010101010101';
export const columns = [...prior.columns, 'waitMs', ...prior.telemetry];

function requireSettings(actual, template) {
  for (const [key, value] of Object.entries(template)) {
    if (value && typeof value === 'object' && !Array.isArray(value)) {
      requireSettings(actual[key], value);
    } else assert.deepEqual(actual[key], value, 'unexpected ' + key);
  }
}

export function pack(dir, epoch) {
  const report = read(join(dir, 'joined.json'));
  const { arm, timing, processCpuMs, peakWorkingSetBytes, startedAtMs } = report;
  assert(['A', 'B'].includes(arm));
  requireSettings(report, prior.common);
  requireSettings(report, prior.arms[arm]);
  assert.equal(report.order, order);
  assert.equal(report.selfChecks.ok, true);
  const calls = report.calls.map(c => {
    requireSettings(c, prior.commonCall);
    return [...prior.columns.map(k => c[k]), c.waitMs ?? 0, ...prior.telemetry.map(k => c.load[k])];
  });
  const fingerprints = read(join(dir, 'fingerprints.json'));
  assert.deepEqual(fingerprints, [...order].map(id => expected[id]));
  const { sessionOpenMs, primaryMs, p95FullCallMs, outerWallMs } = timing;
  return { arm, startMs: startedAtMs - epoch, sessionOpenMs, primaryMs, p95FullCallMs,
    outerWallMs, processCpuMs, peakWorkingSetBytes, calls, fingerprints: [...order].map(Number) };
}

const median = xs => {
  const v = xs.toSorted((a, b) => a - b);
  return (v[Math.floor((v.length - 1) / 2)] + v[Math.floor(v.length / 2)]) / 2;
};

export function verifyArm(row, arm) {
  assert.equal(row.arm, arm);
  assert.deepEqual(row.fingerprints, [...order].map(Number));
  const { sessionOpenMs, primaryMs, p95FullCallMs, outerWallMs, processCpuMs,
    peakWorkingSetBytes, startMs } = row;
  for (const x of [sessionOpenMs, primaryMs, p95FullCallMs, outerWallMs, processCpuMs,
    peakWorkingSetBytes]) assert(Number.isFinite(x) && x > 0);
  assert(Number.isSafeInteger(startMs) && startMs >= 0);
  assert.equal(row.calls.length, 12);
  let last = sessionOpenMs, waitMs = 0, cpuMs = 0;
  const calls = row.calls.map((values, i) => {
    assert.equal(values.length, columns.length);
    assert(values.every((v, j) => Number.isFinite(v) || (columns[j] === 'mhz' && v === null)));
    const c = Object.fromEntries(columns.map((k, j) => [k, values[j]]));
    assert.equal(c.waitMs, 0);
    const gap = c.elapsedMs - last - c.fullCallMs - c.waitMs;
    assert(gap >= -0.01 && gap <= 250);
    assert(c.normalizeMs >= 0 && c.maskMs >= 0);
    assert(Math.abs(c.postprocessMs - c.normalizeMs - c.maskMs) <= 0.05);
    assert(c.fullCallMs - c.preprocessMs - c.runMs - c.postprocessMs <= 250);
    assert(c.cpuMs > 0 && c.workingSetBytes > 0 && c.workingSetBytes <= peakWorkingSetBytes);
    assert(c.ac === 1 && c.t > 0 && c.t <= outerWallMs + 1);
    last = c.elapsedMs;
    waitMs += c.waitMs;
    cpuMs += c.cpuMs;
    return { ...prior.commonCall, ...c };
  });
  assert(last <= outerWallMs + 1 && cpuMs <= processCpuMs + 1);
  assert(last - primaryMs - waitMs <= 1000 && outerWallMs - primaryMs - waitMs <= 15000);
  const timing = { sessionOpenMs, primaryMs, p95FullCallMs, outerWallMs };
  const report = { ...prior.common, ...prior.arms[arm], arm, timing, calls, order,
    peakWorkingSetBytes, processCpuMs };
  const result = verifyRun(report, null, { pins, expectedArm: arm, expectedOrder: order });
  assert(result.ok, result.errors.join('\n'));
  const stalls = result.summary.stalls.map(c => c.position);
  const tail = calls.slice(4);
  return { arm, activeMs: primaryMs, waitMs, sessionWallMs: last, outerWallMs,
    processCpuMs, peakWorkingSetBytes, firstStall: stalls[0] ?? null, stalls: stalls.length,
    tailRunMs: median(tail.map(c => c.runMs)), p95FullCallMs,
    tailCpuRatio: median(tail.map(c => c.cpuMs / c.fullCallMs)) };
}
