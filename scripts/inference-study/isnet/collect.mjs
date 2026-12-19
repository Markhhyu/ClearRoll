// Windows only. Binary outputs, OS samples and original probe reports stay outside Git.
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { existsSync, mkdirSync, readFileSync, readdirSync, statfsSync, statSync, writeFileSync } from 'node:fs';
import { join, relative, resolve, sep } from 'node:path';
import { generate, sha } from './inputs.mjs';
import {
  loadRunOutputsFromDir, verifyAbaRollback, verifyCheckModeReport,
  verifyCrossArmParity, verifyRun,
} from './oracle/run_oracle.mjs';
import { EXPECTED_AB_SCHEDULE, verifyBatch } from './oracle/stats_oracle.mjs';
import { pins, summarize } from './replay.mjs';

const here = import.meta.dirname;
const repo = resolve(here, '../../..');
const model = join(repo, 'engine/resources_product/segmentation/isnet-general-use.onnx');
const read = file => JSON.parse(readFileSync(file, 'utf8'));
const write = (file, obj) => writeFileSync(file, JSON.stringify(obj) + '\n', { flag: 'wx' });
const hash = file => sha(readFileSync(file));
const bytes = dir => readdirSync(dir, { withFileTypes: true }).reduce((total, entry) => {
  assert(!entry.isSymbolicLink());
  const file = join(dir, entry.name);
  return total + (entry.isDirectory() ? bytes(file) : statSync(file).size);
}, 0);

export function checked(result) {
  assert(result.ok, result.errors.join('\n'));
  return result;
}

export function hashes(map) {
  return [0, 1].map(id => ['prob', 'mask', 'sdf'].map(key =>
    sha(Buffer.from(map.get(id)[key].buffer, map.get(id)[key].byteOffset, map.get(id)[key].byteLength))));
}

// About half-second samples. Residual includes other processes and OS accounting noise.
// Reject sustained heavy external activity, never a long inference by itself.
function diagnose(samples) {
  assert(samples.length && samples.every(s => s[5] !== 0), 'missing telemetry or AC lost');
  const residual = samples.map(([, busy, own]) => busy - own);
  for (let i = 9; i < residual.length; i++) {
    const window = residual.slice(i - 9, i + 1);
    assert(window.reduce((a, b) => a + b) / 10 < 40, 'competing load, discard batch');
  }
}

function preflight(run) {
  const bad = run('check', 'A', '01', 'check');
  const ref = run('ref', 'A', '01', 'reference');
  bad.report.recovery.outputs = loadRunOutputsFromDir(bad.dir, 1)[0];
  checked(verifyCheckModeReport(bad.report, ref.result.summary.representatives));
  const aba = ['A', 'B', 'A'].map((arm, i) => run('restore' + i, arm, '010101010101'));
  checked(verifyAbaRollback(...aba.map(x => x.result)));
  const baseline = aba[0].result.summary.representatives;
  assert.deepEqual(hashes(ref.result.summary.representatives), hashes(baseline), 'production parity');
  const metrics = checked(verifyCrossArmParity(baseline, aba[1].result.summary.representatives)).metrics;
  const fingerprints = Object.fromEntries(aba.slice(0, 2).map(x =>
    [x.report.arm, hashes(x.result.summary.representatives)]));
  const foreground = [0, 1].map(i => baseline.get(i).mask.reduce((a, b) => a + b, 0) / (384 * 384));
  assert(foreground.every(f => f >= 0.05 && f <= 0.80), 'insufficient synthetic salience');
  return {
    checkPassed: true, referenceParityPassed: true, abaRollbackPassed: true,
    negativeCases: Object.keys(bad.report.cases), fingerprints, metrics,
    threads: aba.map(x => x.report.effectiveIntraThreads),
    foreground,
  };
}

export function createRunner(exe, ort, root, { frozenInputs, launcher = join(here, 'launch.py') } = {}) {
  assert(process.platform === 'win32' && process.arch === 'x64');
  assert(relative(repo, root).startsWith('..' + sep) || /^[A-Z]:/i.test(relative(repo, root)));
  assert(!existsSync(root), 'use a fresh external directory');
  const start = performance.now();
  const checkPins = () => {
    assert.equal(hash(join(ort, 'onnxruntime.dll')), pins.ortDllSha256);
    assert.equal(hash(join(ort, 'DirectML.dll')), pins.directML);
    assert.equal(statSync(model).size, 178648008);
    assert.equal(hash(model), pins.modelSha256);
    return hash(exe);
  };
  const probe = checkPins();
  mkdirSync(root);
  write(join(root, 'pins.json'), pins);
  const inputs = frozenInputs ?? join(root, 'inputs');
  if (!frozenInputs) assert.deepEqual(generate(inputs), pins.inputs);
  const inheritedEnv = Object.fromEntries(['CLEARROLL_ORT_THREADS', 'SPEKTRALAB_ORT_THREADS']
    .map(k => [k, process.env[k] ?? null]));
  const elapsed = () => performance.now() - start;

  function run(id, arm, order, mode = 'measure', env = process.env) {
    assert(/^[a-zA-Z0-9-]+$/.test(id));
    const dir = join(root, id);
    const stats = statfsSync(root);
    const reserve = 512 * 2 ** 20;
    assert(stats.bavail * stats.bsize > reserve && bytes(root) + reserve < 16 * 2 ** 30);
    assert.equal(hash(exe), probe);
    for (const i of [0, 1]) assert.equal(hash(join(inputs, i + '.f32')), pins.inputs[i]);
    mkdirSync(dir);
    const timeout = Math.min(245000, Math.floor(3600000 - elapsed()));
    assert(timeout > 0);
    const child = spawnSync('python', ['-B', launcher, exe, ort, model,
      inputs, dir, order, mode, arm], { timeout, stdio: 'inherit', windowsHide: true, env });
    assert.equal(child.status, 0, id + ' failed ' + (child.error ?? ''));
    const os = read(join(dir, 'launch.json'));
    diagnose(os.samples);
    assert(os.outerWallMs <= 240000 && os.exitCode === 0 && os.cpuMs > 0);
    const data = join(dir, 'data');
    const report = read(join(data, 'report.json'));
    assert.equal(report.mode, mode);
    assert.equal(report.env.CLEARROLL_ORT_EP, 'cpu');
    assert.equal(report.runtime.loadedFromOrtDir, true);
    if (mode === 'check') {
      assert(report.positiveOpen && report.positiveSettersOk && report.selfChecks.ok);
      assert(report.cases.thread_setter_check.injected);
      assert(report.cases.thread_setter_check.realOrtInvalidGraphEnumRejected);
      return { dir: data, report };
    }
    const { runtime, timing, calls } = report;
    assert.equal(report.selfChecks.ok, true);
    assert(report.processCpuMs > 0 && report.processCpuMs <= os.cpuMs + 1);
    assert.equal(report.model.bytes, 178648008);
    assert.equal(report.model.name, 'isnet-general-use.onnx');
    Object.assign(report, { arm, inheritedEnv, startedAtMs: os.startedAtMs,
      exitCode: os.exitCode, timeoutTriggered: false, processCpuMs: os.cpuMs });
    runtime.ortDllSha256 = pins.ortDllSha256;
    report.model.sha256 = pins.modelSha256;
    timing.outerWallMs = os.outerWallMs;
    for (const c of calls) {
      const nearest = os.samples.find(row => row[0] >= c.elapsedMs) ?? os.samples.at(-1);
      const [t, busy, own, , mhz, ac] = nearest;
      c.load = { t, busy, own, mhz, ac };
    }
    write(join(data, 'joined.json'), report);
    const frames = loadRunOutputsFromDir(data, order.length);
    const result = checked(verifyRun(report, frames, {
      pins, expectedMode: mode, expectedArm: arm, expectedOrder: order,
    }));
    console.log(id, arm, order, report.effectiveIntraThreads, Math.round(result.summary.primaryMs),
      result.summary.stalls.map(x => x.position));
    return { report, result };
  }

  return { run, probe, checkPins, elapsed };
}

function collect(exe, ort, root, smoke) {
  const { run, probe, checkPins, elapsed } = createRunner(exe, ort, root);
  const pre = preflight(run);
  write(join(root, 'preflight.json'), pre);
  if (smoke) return;
  const batch = { pins, probe, preflight: pre, aaPairs: [], abPairs: [] };
  function measure(id, arm, first) {
    const { report, result } = run(id, arm, first ? '101010101010' : '010101010101');
    const actual = hashes(result.summary.representatives);
    if (arm === 'A24' && !pre.fingerprints.A24) pre.fingerprints.A24 = actual;
    assert.deepEqual(actual, pre.fingerprints[arm], 'cross-process drift');
    return { report, result };
  }
  for (const start of [0, 1]) {
    const a = measure('aa' + start + '-1', 'A', start);
    const b = measure('aa' + start + '-2', 'A', start);
    batch.aaPairs.push({ start, armA1: a.report, armA2: b.report });
  }
  function block(pairs, control) {
    for (const plan of EXPECTED_AB_SCHEDULE) {
      const p = {};
      for (const key of plan.order) {
        const arm = key === 'A' ? control : 'B';
        p[key] = measure(control + plan.pairIndex + '-' + key, arm, plan.start);
      }
      const parity = checked(verifyCrossArmParity(p.A.result.summary.representatives,
        p.B.result.summary.representatives));
      pairs.push({ ...plan, armA: p.A.report, armB: p.B.report, metrics: parity.metrics });
    }
  }
  block(batch.abPairs, 'A');
  if (pre.threads[0] !== 24) {
    batch.supplement24vs12 = [];
    block(batch.supplement24vs12, 'A24');
  }
  assert.equal(checkPins(), probe);
  batch.batchStatus = { batchElapsedMs: elapsed(), diskUsedBytes: bytes(root),
    competingHeavyJob: false, acPowerLost: false, hardFailures: 0, timeouts: 0, droppedPairs: 0 };
  write(join(root, 'batch.json'), batch);
  const verdict = checked(verifyBatch(batch, { pins }));
  write(join(root, 'oracle.json'), verdict);
  write(join(root, 'summary.json'), summarize(batch));
  console.log(verdict.verdict);
}

if (import.meta.main) {
  const [exe, ort, dir, flag] = process.argv.slice(2);
  assert(exe && ort && dir && (!flag || flag === '--preflight'));
  collect(resolve(exe), resolve(ort), resolve(dir), Boolean(flag));
}
