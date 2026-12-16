// Compare the first CPU control from two studies. This does not certify image quality.
import assert from 'node:assert/strict';
import { readFileSync, realpathSync } from 'node:fs';
import { join } from 'node:path';
import { checkSession, delta, sha, threshold } from './checks.mjs';

export function cpuControl(report, data) {
  assert.equal(report.schema, 1);
  assert.equal(report.study, 'isnet');
  assert.equal(report.status, 'measured');
  assert(['windows', 'cpu-only'].includes(report.scope));
  assert.equal(report.rows.length, report.scope === 'windows' ? 16 : 4);
  for (const key of ['model', 'input', 'lock']) assert.match(report[key], /^[a-f0-9]{64}$/);
  const first = report.rows[0];
  for (const [i, name] of ['ort', 'winml', 'ort', 'winml'].entries()) {
    const row = report.rows[i];
    assert.equal(row.mode, 'cpu');
    assert.equal(row.name, name);
    assert.equal(row.version, name === 'ort' ? '1.24.4' : '1.30.1');
    assert.equal(row.hash, first.hash, 'within-machine CPU drift');
    checkSession('cpu', row);
  }
  const count = 1024 ** 2;
  assert.equal(data.length, count * 8, 'expected two CPU masks');
  const head = data.subarray(0, count * 4);
  assert(head.equals(data.subarray(head.length)), 'unequal repeat');
  assert.equal(sha(head), first.hash, 'output digest mismatch');
  const values = new Float32Array(head.buffer, head.byteOffset, count);
  assert.deepEqual(delta(values, values), first.vsOriginalCPU);
  assert.deepEqual(threshold(values, values), first.threshold);
  return values;
}

export function match(a, b) {
  for (const key of ['model', 'input', 'lock', 'runtimes']) {
    assert(a[key] && b[key], 'missing identity');
    assert.deepEqual(a[key], b[key], 'incompatible ' + key);
  }
}

if (import.meta.main) {
  assert.equal(process.argv.length, 4, 'provide local and second study directories');
  const dirs = process.argv.slice(2).map((p) => realpathSync(p));
  assert.notEqual(dirs[0], dirs[1], 'same study directory');
  const reports = dirs.map((dir) => JSON.parse(readFileSync(join(dir, 'report.json'))));
  match(...reports);
  const masks = dirs.map((dir, i) => cpuControl(reports[i], readFileSync(join(dir, '0.f32'))));
  const diff = delta(...masks);
  console.log(
    JSON.stringify({
      checkouts: reports.map((r) => r.checkout),
      ...diff,
      ...threshold(...masks),
    }),
  );
  if (diff.changed) process.exitCode = 2;
}
