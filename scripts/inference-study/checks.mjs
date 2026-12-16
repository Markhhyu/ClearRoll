import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { execFileSync } from 'node:child_process';
import { mkdirSync, readFileSync, realpathSync, writeFileSync } from 'node:fs';
import { join, relative, resolve, sep } from 'node:path';

export const root = resolve(import.meta.dirname, '../..');
export const sha = (bytes) => createHash('sha256').update(bytes).digest('hex');

export function verified(path, expected) {
  const data = readFileSync(path);
  assert.equal(sha(data), expected, 'asset digest mismatch');
  return data;
}

export function start(path, study) {
  // Caller supplies an existing external parent and a new leaf for each run.
  const out = resolve(path);
  const parent = realpathSync(resolve(out, '..'));
  const rel = relative(realpathSync(root), parent);
  assert(rel === '..' || rel.startsWith('..' + sep) || /^[a-z]:/i.test(rel), 'external output required');
  mkdirSync(out);
  const report = {
    schema: 1,
    study,
    status: 'incomplete',
    checkout: execFileSync('git', ['rev-parse', 'HEAD'], {
      cwd: root,
      encoding: 'utf8',
      timeout: 15000,
    }).trim(),
    node: process.version,
    lock: sha(readFileSync(join(import.meta.dirname, 'package-lock.json'))),
    rows: [],
  };
  const save = () => writeFileSync(join(out, 'report.json'), JSON.stringify(report, null, 2) + '\n');
  save();
  for (const key of [
    'APPDATA',
    'LOCALAPPDATA',
    'CLEARROLL_TEST_DATA_DIR',
    'WEBVIEW2_USER_DATA_FOLDER',
    'TEMP',
    'TMP',
    'TMPDIR',
    'XDG_CACHE_HOME',
  ]) {
    process.env[key] = join(out, key);
    mkdirSync(process.env[key]);
  }
  return { out, report, save };
}

export function delta(base, actual) {
  assert(base instanceof Float32Array && actual instanceof Float32Array && base.length > 0);
  assert.equal(actual.length, base.length, 'incomplete tensor');
  let changed = 0,
    maxAbs = 0;
  for (let i = 0; i < actual.length; ++i) {
    const x = actual[i],
      y = base[i];
    if (!Number.isFinite(x) || !Number.isFinite(y)) throw new Error('nonfinite tensor');
    if (!Object.is(x, y)) changed++;
    maxAbs = Math.max(maxAbs, Math.abs(x - y));
  }
  return { count: actual.length, changed, maxAbs };
}

export function threshold(base, actual) {
  assert.equal(base.length, actual.length);
  let foreground = 0,
    flipped = 0;
  for (let i = 0; i < actual.length; ++i) {
    const on = actual[i] >= 0.5;
    if (on) foreground++;
    if (on !== base[i] >= 0.5) flipped++;
  }
  assert(foreground && foreground < actual.length, 'missing foreground or background');
  return { foreground, flipped };
}

export function checkSession(mode, result) {
  if (mode === 'strict') {
    assert.deepEqual(result, { rejected: true });
    return;
  }
  const [before, after] = {
    cpu: ['CPU', 'CPU'],
    dml: ['DirectML', 'DirectML'],
    auto: ['DirectML', 'DirectML'],
    'bad-device': ['CPU', 'CPU'],
    'bad-shape': ['DirectML', 'CPU'],
  }[mode];
  assert.equal(result.initial, before);
  assert.equal(result.rejectedShape, mode === 'bad-shape');
  assert.equal(result.runs.length, 2);
  assert(result.peakWorkingSet > 0 && result.initMs > 0);
  for (const run of result.runs) {
    assert.equal(run.provider, after);
    assert(Number.isFinite(run.ms) && run.ms > 0);
  }
}

export function checkWeb(result, kind, disableGPU, blocked) {
  assert(!blocked.includes('unexpected'), 'unexpected request');
  assert.equal(result.ep, disableGPU ? 'wasm' : kind, 'requested provider unavailable');
  assert.equal(result.runs.length, 2);
  assert(Number.isFinite(result.initMs) && result.initMs > 0);
  for (const run of result.runs) assert(Number.isFinite(run.ms) && run.ms > 0);
  if (result.ep === 'webgpu') {
    assert(
      result.devices.length && result.devices.every((d) => d.fallback === false),
      'software or unknown adapter',
    );
    for (const run of result.runs) assert(run.dispatches > 0, 'no GPU compute dispatch');
  }
  if (kind === 'vision')
    for (const run of result.runs) assert.equal(run.faces, 0, 'false face on synthetic negative');
}

export function offlineVerdict(rows) {
  assert(rows.length > 0);
  for (const row of rows)
    assert(
      row.blocked.every((x) => x === 'metrics'),
      'unexpected request',
    );
  return rows.some((row) => row.blocked.length) ? 'rejected' : 'no-attempt-observed';
}

export function checkHeads(outputs, ep) {
  const heads = {};
  for (const stride of [8, 16, 32]) {
    for (const [prefix, channels] of Object.entries({ cls: 1, obj: 1, bbox: 4, kps: 10 })) {
      const key = prefix + '_' + stride;
      const { dims, type, location, bytes } = outputs[key];
      const rows = (640 / stride) ** 2;
      assert.deepEqual(dims, [1, rows, channels]);
      assert.equal(type, 'float32');
      assert.equal(location, ep === 'webgpu' ? 'gpu-buffer' : 'cpu');
      const buffer = Buffer.from(bytes, 'base64');
      assert.equal(buffer.length, rows * channels * 4);
      heads[key] = new Float32Array(buffer.buffer, buffer.byteOffset, rows * channels);
    }
  }
  assert.equal(Object.keys(outputs).length, 12);
  return heads;
}

export function compareHeads(base, actual) {
  const byHead = {};
  for (const key of Object.keys(base)) byHead[key] = delta(base[key], actual[key]);
  assert.equal(Object.keys(byHead).length, 12);
  return byHead;
}
