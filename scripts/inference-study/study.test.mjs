import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { inventory } from './assets.mjs';
import { cpuControl, match } from './compare.mjs';
import {
  sha,
  threshold,
  checkHeads,
  checkSession,
  checkWeb,
  compareHeads,
  delta,
  offlineVerdict,
  root,
  verified,
} from './checks.mjs';

const f32 = (...values) => new Float32Array(values);

test('research desktop selects the offline candidates, keeping the original pair for replay', () => {
  const { versions, files, assets } = inventory(
    process.env.STUDY_MODULES || join(import.meta.dirname, 'node_modules'),
  );
  const desktop = JSON.parse(readFileSync(join(root, 'desktop/package.json'))).dependencies;
  assert.equal(versions['mp-patch'], desktop['@mediapipe/tasks-vision']);
  assert.equal(versions['ort-next'], desktop['onnxruntime-web']);
  assert.notEqual(versions['mp-next'], desktop['@mediapipe/tasks-vision']);
  assert.equal(Object.keys(assets).length, 21);
  assert(files['ort-next'].has('/ort-wasm-simd-threaded.asyncify.wasm'));
  assert(files['ort-base'].has('/ort-wasm-simd-threaded.jsep.wasm'));
});

test('reject mismatched model bytes before starting inference', () => {
  assert.throws(() => verified(import.meta.filename, '0'.repeat(64)), /digest/);
});

test('reject an empty mask and count threshold crossings in either direction', () => {
  assert.deepEqual(threshold(f32(0.5, 0.1, 0.8), f32(0.49, 0.5, 0.9)), { foreground: 2, flipped: 2 });
  assert.throws(() => threshold(f32(0, 1), f32(0.01, 0.01)), /foreground/);
  assert.throws(() => threshold(f32(0, 1), f32(1, 1)), /background/);
});

test('signed zero, truncation and nonfinite values are visible', () => {
  assert.deepEqual(delta(f32(0, 1), f32(-0, 2)), { count: 2, changed: 2, maxAbs: 1 });
  assert.throws(() => delta(f32(0), f32()), /incomplete/);
  assert.throws(() => delta(f32(NaN), f32(0)), /nonfinite/);
  assert.throws(() => delta(f32(0), f32(Infinity)), /nonfinite/);
});

test('recovered sessions require two actual CPU runs after initial DirectML', () => {
  const cpu = { ms: 2, provider: 'CPU' };
  const row = { initial: 'DirectML', rejectedShape: true, peakWorkingSet: 10, initMs: 1, runs: [cpu, cpu] };
  checkSession('bad-shape', row);
  for (const change of [
    { initial: 'CPU' },
    { rejectedShape: false },
    { runs: [cpu] },
    { runs: [cpu, { ms: 1, provider: 'DirectML' }] },
  ])
    assert.throws(() => checkSession('bad-shape', { ...row, ...change }));
  assert.throws(() => checkSession('strict', row));
  assert.throws(() => checkSession('bad-device', row));
});

test('auto and strict requests cannot silently switch to CPU', () => {
  const cpu = { ms: 2, provider: 'CPU' };
  const row = { initial: 'CPU', rejectedShape: false, peakWorkingSet: 10, initMs: 1, runs: [cpu, cpu] };
  checkSession('bad-device', row);
  checkSession('strict', { rejected: true });
  for (const mode of ['auto', 'dml']) assert.throws(() => checkSession(mode, row));
});

test('reject mislabeled WASM output, missing YuNet head, wrong shape or size', () => {
  const all = {};
  for (const stride of [8, 16, 32])
    for (const [k, c] of Object.entries({ cls: 1, obj: 1, bbox: 4, kps: 10 })) {
      const n = (640 / stride) ** 2;
      all[k + '_' + stride] = {
        type: 'float32',
        location: 'cpu',
        dims: [1, n, c],
        bytes: Buffer.alloc(4 * n * c).toString('base64'),
      };
    }
  const x = checkHeads(all, 'wasm');
  assert.equal(Object.keys(compareHeads(x, x)).length, 12);
  assert.throws(() => checkHeads(all, 'webgpu'));
  const original = all.cls_8;
  for (const change of [{ bytes: '' }, { type: 'float16' }, { dims: [1, 1, 6400] }])
    assert.throws(() => checkHeads({ ...all, cls_8: { ...original, ...change } }, 'wasm'));
  delete all.kps_32;
  assert.throws(() => checkHeads(all, 'wasm'));
});

test('require WebGPU compute on a non-fallback adapter', () => {
  const step = { ms: 1, dispatches: 12 };
  const row = { ep: 'webgpu', devices: [{ fallback: false }], initMs: 1, runs: [step, step] };
  checkWeb(row, 'webgpu', false, []);
  for (const change of [
    { devices: [] },
    { devices: [{ fallback: true }] },
    { runs: [step, { ms: 5, dispatches: 0 }] },
    { ep: 'wasm' },
  ])
    assert.throws(() => checkWeb({ ...row, ...change }, 'webgpu', false, []));
  assert.throws(() => checkWeb(row, 'webgpu', true, []));
  checkWeb({ ...row, ep: 'wasm' }, 'webgpu', true, []);
});

test('blocked telemetry remains a failed offline gate even when inference completes', () => {
  assert.throws(() => offlineVerdict([]));
  assert.equal(offlineVerdict([{ blocked: [] }]), 'no-attempt-observed');
  assert.equal(offlineVerdict([{ blocked: [] }, { blocked: ['metrics'] }]), 'rejected');
  assert.throws(() => offlineVerdict([{ blocked: ['unexpected'] }]));
});

test('negative control requires zero faces on both calls', () => {
  const row = {
    ep: 'vision',
    initMs: 1,
    runs: [
      { ms: 1, faces: 0 },
      { ms: 2, faces: 0 },
    ],
  };
  checkWeb(row, 'vision', false, []);
  row.runs[1].faces = 1;
  assert.throws(() => checkWeb(row, 'vision', false, []));
});

test('cross-run comparisons reject changed inputs, locks and runtime identities', () => {
  const ref = { model: 'one', input: 'a', lock: 'b', runtimes: { ort: 'c' } };
  match(ref, { ...ref });
  for (const key of Object.keys(ref)) assert.throws(() => match(ref, { ...ref, [key]: 'different' }));
});

test('CPU control verifies both halves and the four ordered sessions', () => {
  const values = new Float32Array(1024 ** 2);
  values[1] = 1;
  const data = Buffer.concat([Buffer.from(values.buffer), Buffer.from(values.buffer)]);
  const hash = sha(values);
  const run = { provider: 'CPU', ms: 1 };
  const rows = ['ort', 'winml', 'ort', 'winml'].map((name) => ({
    name,
    hash,
    mode: 'cpu',
    version: name === 'ort' ? '1.24.4' : '1.30.1',
    initial: 'CPU',
    rejectedShape: false,
    peakWorkingSet: 1,
    initMs: 1,
    runs: [run, run],
    vsOriginalCPU: delta(values, values),
    threshold: threshold(values, values),
  }));
  const report = {
    schema: 1,
    study: 'isnet',
    scope: 'cpu-only',
    status: 'measured',
    rows,
    model: hash,
    input: hash,
    lock: hash,
  };
  assert.equal(cpuControl(report, data)[1], 1);
  assert.throws(() => cpuControl({ ...report, status: 'incomplete' }, data));
  assert.throws(() => cpuControl({ ...report, rows: rows.slice(1) }, data));
  assert.throws(() => cpuControl(report, data.subarray(4)), /two CPU masks/);
  data[0] = 1;
  assert.throws(() => cpuControl(report, data), /unequal repeat/);
  data[data.length / 2] = 1;
  assert.throws(() => cpuControl(report, data), /digest mismatch/);
});
