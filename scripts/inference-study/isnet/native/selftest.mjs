// Self-test for the CR-65F-ISNET-80D7 probe. Required explicit arguments:
//   --probe <exe> --inputs <dir> --ort <dir> --out <fresh out-of-repo dir>
// Optional: --model <onnx> (defaults to the repository ISNet model).
// Runs fresh probe processes (measure A, measure B, reference A, check) over
// synthetic inputs, verifies report/binary invariants and sentinel preservation,
// and never deletes or overwrites any existing directory or file.
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import {
  existsSync,
  lstatSync,
  mkdirSync,
  readFileSync,
  readdirSync,
  realpathSync,
  statSync,
  writeFileSync,
} from 'node:fs';
import { dirname, join, resolve, sep } from 'node:path';

const here = import.meta.dirname;
const repo = resolve(here, '../../../..');
const args = process.argv.slice(2);
const parsed = {};
for (let i = 0; i < args.length; i += 2) {
  const key = args[i];
  const value = args[i + 1];
  if (!['--probe', '--inputs', '--ort', '--model', '--out'].includes(key) || value === undefined) {
    console.error(
      'usage: node selftest.mjs --probe <exe> --inputs <dir> --ort <dir> --out <fresh-outside-repo-dir> [--model <onnx>]',
    );
    process.exit(2);
  }
  parsed[key.slice(2)] = value;
}
if (!parsed.probe || !parsed.inputs || !parsed.ort || !parsed.out) {
  console.error('selftest.mjs requires explicit --probe --inputs --ort --out');
  process.exit(2);
}
const probe = resolve(process.cwd(), parsed.probe);
const inputs = resolve(process.cwd(), parsed.inputs);
const ortDir = resolve(process.cwd(), parsed.ort);
const model = resolve(
  process.cwd(),
  parsed.model ?? join(repo, 'engine/resources_product/segmentation/isnet-general-use.onnx'),
);
const outRoot = resolve(process.cwd(), parsed.out);

const EDGE = 1024;
const WORK = 384;
const INPUT_BYTES = EDGE * EDGE * 3 * 4;
const PROB_BYTES = EDGE * EDGE * 4;
const MASK_BYTES = WORK * WORK;
const SDF_BYTES = WORK * WORK * 4;
const LOCAL_PATH_RE =
  /(?:[A-Za-z]:[\\/]+Users[\\/]+(?!me\b|you\b|user\b|runneradmin\b|<)|\b(?:DESKTOP|LAPTOP)-[A-Z0-9]{5,}\b)/i;

for (const p of [probe, join(inputs, '0.f32'), join(inputs, '1.f32'), join(ortDir, 'onnxruntime.dll'), model]) {
  assert.ok(existsSync(p), `missing required path: ${p}`);
}

function assertFreshOutRoot(path) {
  const parent = dirname(path);
  let parentReal;
  try {
    if (!statSync(parent).isDirectory()) throw new Error('parent is not a directory');
    parentReal = realpathSync(parent);
  } catch (e) {
    throw new Error(`--out parent must already exist: ${e.message}`);
  }
  const repoReal = realpathSync(repo);
  if (parentReal === repoReal || parentReal.startsWith(repoReal + sep)) {
    throw new Error('--out parent must resolve outside the repository');
  }
  try {
    lstatSync(path);
    throw new Error('--out already exists; refusing to overwrite or clean it');
  } catch (e) {
    if (e.code !== 'ENOENT') throw e;
  }
  try {
    mkdirSync(path, { recursive: false });
  } catch (e) {
    throw new Error(`--out must be creatable as a single fresh layer: ${e.message}`);
  }
}
try {
  assertFreshOutRoot(outRoot);
} catch (e) {
  console.error(`[selftest] preflight: ${e.message}`);
  process.exit(2);
}

const cleanEnv = () => {
  const env = { ...process.env };
  for (const key of Object.keys(env)) {
    if (/^(CLEARROLL_|SPEKTRALAB_|SPK_)/i.test(key)) delete env[key];
  }
  return env;
};

function newDir(path) {
  try {
    lstatSync(path);
    throw new Error(`directory already exists: ${path}`);
  } catch (e) {
    if (e.code !== 'ENOENT') throw e;
  }
  mkdirSync(path, { recursive: false });
  return path;
}

function assertEmptyDir(dir) {
  assert.ok(statSync(dir).isDirectory(), `not a directory: ${dir}`);
  assert.deepEqual(readdirSync(dir), [], `output directory must be empty before launch: ${dir}`);
}

function runProbe(env, outDir, order, mode, timeout = 240_000) {
  assertEmptyDir(outDir);
  const t0 = performance.now();
  const res = spawnSync(probe, [ortDir, model, inputs, outDir, order, mode], {
    env,
    cwd: outRoot,
    encoding: 'utf8',
    timeout,
    maxBuffer: 4 * 1024 * 1024,
    windowsHide: true,
  });
  const wallMs = performance.now() - t0;
  return {
    status: res.status,
    signal: res.signal,
    stdout: res.stdout ?? '',
    stderr: res.stderr ?? '',
    wallMs,
    outDir,
  };
}
function readReport(outDir) {
  return JSON.parse(readFileSync(join(outDir, 'report.json'), 'utf8'));
}
function readF32(path) {
  const b = new Uint8Array(readFileSync(path));
  assert.equal(b.byteLength % 4, 0, `unaligned f32 file ${path}`);
  return new Float32Array(b.buffer, 0, b.byteLength / 4);
}
function readU8(path) {
  return new Uint8Array(readFileSync(path));
}
function maxAbsFloat(a, b) {
  assert.equal(a.length, b.length);
  let m = 0;
  let flips = 0;
  for (let i = 0; i < a.length; i += 1) {
    const d = Math.abs(a[i] - b[i]);
    if (d > m) m = d;
    if ((a[i] >= 0.5) !== (b[i] >= 0.5)) flips += 1;
  }
  return { maxAbs: m, flips };
}
function maskFlips(a, b) {
  assert.equal(a.length, b.length);
  let n = 0;
  for (let i = 0; i < a.length; i += 1) if (a[i] !== b[i]) n += 1;
  return n;
}
function nearestRank(values, p) {
  const s = [...values].sort((x, y) => x - y);
  const rank = Math.ceil((p / 100) * s.length);
  return s[Math.max(0, Math.min(s.length - 1, rank - 1))];
}
// Independent recomputation of the frozen 384x384 smooth>=0.5f threshold mask.
function maskFromProbability(prob) {
  const score = new Float32Array(WORK * WORK);
  for (let y = 0; y < WORK; y += 1) {
    const fy = ((y + 0.5) * EDGE) / WORK - 0.5;
    const y0 = Math.max(0, Math.min(EDGE - 1, Math.floor(fy)));
    const y1 = Math.min(EDGE - 1, y0 + 1);
    const wy = Math.max(0, Math.min(1, fy - y0));
    for (let x = 0; x < WORK; x += 1) {
      const fx = ((x + 0.5) * EDGE) / WORK - 0.5;
      const x0 = Math.max(0, Math.min(EDGE - 1, Math.floor(fx)));
      const x1 = Math.min(EDGE - 1, x0 + 1);
      const wx = Math.max(0, Math.min(1, fx - x0));
      const at = (xx, yy) => prob[yy * EDGE + xx];
      const top = at(x0, y0) * (1 - wx) + at(x1, y0) * wx;
      const bottom = at(x0, y1) * (1 - wx) + at(x1, y1) * wx;
      score[y * WORK + x] = Math.fround(top * (1 - wy) + bottom * wy);
    }
  }
  const mask = new Uint8Array(WORK * WORK);
  for (let y = 0; y < WORK; y += 1) {
    for (let x = 0; x < WORK; x += 1) {
      let sum = 0;
      for (let dy = -1; dy <= 1; dy += 1) {
        const yy = Math.min(WORK - 1, Math.max(0, y + dy));
        for (let dx = -1; dx <= 1; dx += 1) {
          const xx = Math.min(WORK - 1, Math.max(0, x + dx));
          sum += score[yy * WORK + xx];
        }
      }
      mask[y * WORK + x] = Math.fround(sum / 9) >= 0.5 ? 1 : 0;
    }
  }
  return mask;
}
function loadFrame(dir, pos) {
  return {
    prob: readF32(join(dir, `${pos}.prob`)),
    mask: readU8(join(dir, `${pos}.mask`)),
    sdf: readF32(join(dir, `${pos}.sdf`)),
  };
}
function assertOutputFiles(dir, positions) {
  for (let pos = 1; pos <= positions; pos += 1) {
    assert.equal(readFileSync(join(dir, `${pos}.prob`)).byteLength, PROB_BYTES);
    assert.equal(readFileSync(join(dir, `${pos}.mask`)).byteLength, MASK_BYTES);
    assert.equal(readFileSync(join(dir, `${pos}.sdf`)).byteLength, SDF_BYTES);
  }
}
function validateRunReport(report, mode, order, expectedThreads) {
  const text = JSON.stringify(report);
  assert.equal(LOCAL_PATH_RE.test(text), false, 'local path leaked into report');
  // Outer coordinator fields must be absent from the probe report (no fake receipts).
  for (const key of ['arm', 'exitCode', 'startedAtMs', 'timeoutTriggered', 'inheritedEnv']) {
    assert.equal(Object.hasOwn(report, key), false, `probe report must not pre-fill outer field ${key}`);
  }
  for (const [obj, key] of [
    [report.timing, 'outerWallMs'],
    [report.runtime, 'ortDllSha256'],
    [report.model, 'sha256'],
  ]) {
    assert.equal(Object.hasOwn(obj, key), false, `probe report must not pre-fill outer field ${key}`);
  }
  assert.equal(report.schema, 1);
  assert.equal(report.mode, mode);
  assert.equal(report.order, order);
  assert.ok(Number.isInteger(report.hardwareConcurrency) && report.hardwareConcurrency > 0);
  assert.equal(report.effectiveIntraThreads, expectedThreads);
  assert.equal(report.configOverride, false);
  assert.equal(report.runtime.ortVersion, '1.24.4');
  assert.equal(report.runtime.ortApiVersion, 24);
  assert.equal(report.runtime.loadedFromOrtDir, true);
  assert.ok(String(report.model.name).toLowerCase().includes('isnet'));
  assert.equal(String(report.model.name).toLowerCase().includes('birefnet'), false);
  assert.ok(Number.isInteger(report.model.bytes) && report.model.bytes > 1024);
  assert.equal(report.model.isLfsPointer, false);
  assert.equal(report.build.arch, 'x64');
  assert.ok(/g\+\+|gcc/i.test(report.build.compiler));
  assert.ok(report.build.flags.includes('-O2') && report.build.flags.includes('-DNDEBUG'));
  assert.equal(report.execution.epRequest, 'cpu');
  assert.equal(report.execution.allowFallback, false);
  assert.equal(report.execution.provider, 'CPU');
  assert.equal(report.execution.fallbackUsed, false);
  assert.equal(report.execution.vramBytes, 0);
  assert.equal(report.execution.freshSessionPerProcess, true);
  for (const key of ['intraOp', 'interOp', 'graphOpt']) {
    assert.equal(report.setters[key].called, true);
    assert.equal(report.setters[key].ok, true);
    assert.equal(typeof report.setters[key].error, 'string');
  }
  assert.equal(report.setters.interOp.value, 1);
  assert.equal(report.setters.intraOp.value, report.effectiveIntraThreads);
  assert.equal(report.setters.graphOpt.level, 'ORT_ENABLE_BASIC');
  assert.equal(report.diskCacheEnabled, false);
  assert.equal(report.maskCacheEnabled, false);
  assert.equal(report.cacheHits, 0);
  assert.equal(report.actualRunSuccesses, order.length);
  assert.equal(report.ellipseSubstitutions, 0);
  assert.equal(report.droppedCalls, 0);
  assert.equal(report.selfChecks.ok, true);
  assert.deepEqual(report.selfChecks.failures, []);
  const t = report.timing;
  assert.ok(t.sessionOpenMs > 0);
  assert.equal(report.calls.length, order.length);
  let sum = 0;
  for (let i = 0; i < report.calls.length; i += 1) {
    const c = report.calls[i];
    assert.equal(c.position, i + 1);
    assert.equal(c.imageId, Number(order[i]));
    assert.equal(c.runSucceeded, true);
    assert.equal(c.provider, 'CPU');
    assert.equal(c.cacheHit, false);
    assert.equal(c.ellipseSubstituted, false);
    assert.deepEqual(c.rawShape, [1, 1, EDGE, EDGE]);
    assert.ok(Number.isFinite(c.rawMin) && Number.isFinite(c.rawMax));
    assert.ok(c.rawMax - c.rawMin > 1e-6);
    for (const k of [
      'preprocessMs',
      'runMs',
      'normalizeMs',
      'maskMs',
      'postprocessMs',
      'fullCallMs',
      'elapsedMs',
      'cpuMs',
    ]) {
      assert.ok(Number.isFinite(c[k]) && c[k] >= 0, `${c.position}.${k}=${c[k]}`);
    }
    assert.ok(c.runMs > 0 && c.fullCallMs > 0);
    assert.ok(Math.abs(c.postprocessMs - (c.normalizeMs + c.maskMs)) <= 2e-6);
    const parts = c.preprocessMs + c.runMs + c.postprocessMs;
    assert.ok(c.fullCallMs + 1e-3 >= parts, `call ${c.position}: full < parts`);
    assert.ok(c.fullCallMs + 1e-6 >= c.runMs);
    assert.ok(c.cpuMs > 0 && c.workingSetBytes > 0);
    assert.ok(c.elapsedMs > t.sessionOpenMs);
    if (i > 0) assert.ok(c.elapsedMs > report.calls[i - 1].elapsedMs);
    sum += c.fullCallMs;
  }
  assert.ok(Math.abs(t.primaryMs - (t.sessionOpenMs + sum)) <= 1e-2);
  assert.ok(Math.abs(t.p95FullCallMs - nearestRank(report.calls.map((c) => c.fullCallMs), 95)) <= 1e-3);
  assert.ok(report.peakWorkingSetBytes > 0 && report.peakWorkingSetBytes <= 6 * 1024 * 1024 * 1024);
  assert.ok(Number.isFinite(report.processCpuMs) && report.processCpuMs > 0);
  if (mode === 'reference') {
    assert.equal(report.referenceInfo.entry, 'predict_subject_probability');
    assert.equal(report.referenceInfo.images.length, 2);
    for (const c of report.calls) {
      assert.equal(c.preprocessMs, 0);
      assert.equal(c.normalizeMs, 0);
      assert.equal(c.postprocessMs, c.maskMs);
    }
  } else {
    assert.ok(report.calls.some((c) => c.preprocessMs > 0));
  }
}

function validateMaskTruth(dir, order, report) {
  let flips = 0;
  for (let pos = 1; pos <= order.length; pos += 1) {
    const frame = loadFrame(dir, pos);
    const truth = maskFromProbability(frame.prob);
    const n = maskFlips(truth, frame.mask);
    flips += n;
    // structural frame checks
    let posCount = 0;
    let negCount = 0;
    for (let i = 0; i < frame.sdf.length; i += 1) {
      assert.ok(Number.isFinite(frame.sdf[i]));
      if (frame.sdf[i] > 0) posCount += 1;
      else if (frame.sdf[i] < 0) negCount += 1;
    }
    assert.ok(posCount > 0 && negCount > 0, `frame ${pos} missing SDF signs`);
    assert.equal(report.calls[pos - 1].ellipseSubstituted, false);
  }
  assert.equal(flips, 0, 'N.mask disagrees with independent smooth>=0.5f recomputation');
  return flips;
}

function validateRepeatAndDistinct(dir, order) {
  const reps = new Map();
  for (let pos = 1; pos <= order.length; pos += 1) {
    const imageId = Number(order[pos - 1]);
    const frame = loadFrame(dir, pos);
    const prev = reps.get(imageId);
    if (!prev) {
      reps.set(imageId, frame);
      continue;
    }
    assert.deepEqual(Buffer.from(frame.prob.buffer), Buffer.from(prev.prob.buffer), `repeat prob drift pos ${pos}`);
    assert.equal(maskFlips(frame.mask, prev.mask), 0, `repeat mask drift pos ${pos}`);
    assert.deepEqual(Buffer.from(frame.sdf.buffer), Buffer.from(prev.sdf.buffer), `repeat sdf drift pos ${pos}`);
  }
  assert.ok(reps.has(0) && reps.has(1), 'both images must be represented');
  const p = maxAbsFloat(reps.get(0).prob, reps.get(1).prob);
  const s = maxAbsFloat(reps.get(0).sdf, reps.get(1).sdf);
  const m = maskFlips(reps.get(0).mask, reps.get(1).mask);
  assert.ok(p.maxAbs >= 0.05, `between-image prob insensitive: ${p.maxAbs}`);
  assert.ok(m > 0, 'between-image mask identical');
  assert.ok(s.maxAbs >= 0.01, `between-image sdf insensitive: ${s.maxAbs}`);
  return reps;
}

function validateCheckReport(report, measureReps, checkDir) {
  const text = JSON.stringify(report);
  assert.equal(LOCAL_PATH_RE.test(text), false, 'local path leaked into check report');
  assert.equal(report.mode, 'check');
  assert.equal(report.separateProcess, true);
  const names = [
    'missing_model',
    'corrupt_or_lfs_model',
    'wrong_ort_or_api',
    'bad_input_shape',
    'nonfinite_input',
    'thread_setter_check',
  ];
  for (const name of names) {
    const c = report.cases[name];
    assert.ok(c, `missing check case ${name}`);
    assert.equal(c.rejected, true, `check case ${name} not rejected`);
    assert.ok(typeof c.error === 'string' && c.error.trim().length > 0, `check case ${name} missing error`);
    assert.notEqual(c.fallbackUsed, true, `check case ${name} silently fell back`);
  }
  assert.equal(report.cases.corrupt_or_lfs_model.lfsRejected, true);
  assert.equal(report.cases.corrupt_or_lfs_model.corruptOnnxRejected, true);
  assert.equal(report.cases.nonfinite_input.validatorRejected, true);
  assert.equal(report.cases.nonfinite_input.runtimeRejected, true);
  assert.equal(report.cases.thread_setter_check.injected, true);
  assert.equal(report.cases.thread_setter_check.realOrtInvalidGraphEnumRejected, true);
  const rec = report.recovery;
  assert.equal(rec.triggerCaseRejected, true);
  assert.equal(rec.subsequentValidSucceeded, true);
  assert.equal(rec.provider, 'CPU');
  assert.equal(rec.fallbackUsed, false);
  assert.equal(rec.imageId, 0);
  assert.equal(rec.ellipseSubstituted, false);
  assert.equal(rec.selfChecksOk, true);
  assert.deepEqual(rec.rawShape, [1, 1, EDGE, EDGE]);
  assert.equal(report.positiveOpen, true);
  assert.equal(report.positiveSettersOk, true);
  assert.equal(report.selfChecks.ok, true);
  assert.equal(report.runtime.loadedFromOrtDir, true);
  assert.equal(report.runtime.ortVersion, '1.24.4');
  assert.equal(report.runtime.ortApiVersion, 24);
  const recFrame = loadFrame(checkDir, 1);
  const ref = measureReps.get(0);
  const p = maxAbsFloat(recFrame.prob, ref.prob);
  const m = maskFlips(recFrame.mask, ref.mask);
  const s = maxAbsFloat(recFrame.sdf, ref.sdf);
  assert.ok(p.maxAbs <= 1e-5, `recovery prob drift ${p.maxAbs}`);
  assert.equal(p.flips, 0, 'recovery prob threshold flips');
  assert.equal(m, 0, 'recovery mask flips');
  assert.ok(s.maxAbs <= 0.002, `recovery sdf drift ${s.maxAbs}`);
  assert.equal(maskFlips(maskFromProbability(recFrame.prob), recFrame.mask), 0, 'recovery mask truth mismatch');
  return { probMaxAbs: p.maxAbs, maskFlips: m, sdfMaxAbs: s.maxAbs };
}

// ---------------------------------------------------------------------------
const errors = [];
const lines = [];
function step(name, fn) {
  try {
    const msg = fn();
    lines.push(`[selftest] ${name}: ok${msg ? ' ' + msg : ''}`);
  } catch (e) {
    errors.push(`${name}: ${e.message}`);
    lines.push(`[selftest] ${name}: FAIL ${e.message}`);
  }
}

const clean = cleanEnv();
let measureRep = null;
let measureReps = null;

step('measure A (010101010101)', () => {
  const dir = newDir(join(outRoot, 'measure-A'));
  const res = runProbe(clean, dir, '010101010101', 'measure');
  assert.equal(res.signal, null, `probe killed: ${res.signal}`);
  assert.equal(res.status, 0, `exit=${res.status} stderr=${res.stderr.slice(-800)}`);
  const rep = readReport(dir);
  const threads = rep.hardwareConcurrency;
  validateRunReport(rep, 'measure', '010101010101', threads);
  assertOutputFiles(dir, 12);
  const flips = validateMaskTruth(dir, '010101010101', rep);
  const reps = validateRepeatAndDistinct(dir, '010101010101');
  assert.equal(LOCAL_PATH_RE.test(JSON.stringify(rep)), false);
  measureRep = rep;
  measureReps = reps;
  return `exit=0 wall=${res.wallMs.toFixed(0)}ms open=${rep.timing.sessionOpenMs.toFixed(1)}ms primary=${rep.timing.primaryMs.toFixed(1)}ms threads=${threads} peakWS=${rep.peakWorkingSetBytes} maskTruthFlips=${flips}`;
});

step('measure B (101010101010, CLEARROLL_ORT_THREADS=12)', () => {
  assert.ok(measureReps, 'measure prerequisite failed');
  const env = { ...clean, CLEARROLL_ORT_THREADS: '12' };
  const dir = newDir(join(outRoot, 'measure-B'));
  const order = '101010101010';
  const res = runProbe(env, dir, order, 'measure');
  assert.equal(res.signal, null, `probe killed: ${res.signal}`);
  assert.equal(res.status, 0, `exit=${res.status} stderr=${res.stderr.slice(-800)}`);
  const rep = readReport(dir);
  validateRunReport(rep, 'measure', order, 12);
  assert.equal(rep.env.CLEARROLL_ORT_THREADS, '12');
  assert.equal(rep.setters.intraOp.value, 12);
  assert.equal(rep.effectiveIntraThreads, 12);
  assertOutputFiles(dir, 12);
  validateMaskTruth(dir, order, rep);
  const reps = validateRepeatAndDistinct(dir, order);
  let worstP = 0;
  let worstS = 0;
  let flips = 0;
  let mflips = 0;
  for (const imageId of [0, 1]) {
    const a = measureReps.get(imageId);
    const b = reps.get(imageId);
    const p = maxAbsFloat(a.prob, b.prob);
    const s = maxAbsFloat(a.sdf, b.sdf);
    const m = maskFlips(a.mask, b.mask);
    worstP = Math.max(worstP, p.maxAbs);
    worstS = Math.max(worstS, s.maxAbs);
    flips += p.flips;
    mflips += m;
  }
  assert.ok(worstP <= 1e-5, `B arms parity prob ${worstP}`);
  assert.equal(flips, 0);
  assert.equal(mflips, 0);
  assert.ok(worstS <= 0.002, `B arms parity sdf ${worstS}`);
  return `exit=0 threads=12 parity prob=${worstP} probFlips=${flips} maskFlips=${mflips} sdf=${worstS}`;
});

step('reference A (01, production entry)', () => {
  assert.ok(measureRep, 'measure prerequisite failed');
  const env = { ...clean, CLEARROLL_ORT_EP: 'cpu' };
  const dir = newDir(join(outRoot, 'reference-A'));
  const res = runProbe(env, dir, '01', 'reference');
  assert.equal(res.signal, null, `probe killed: ${res.signal}`);
  assert.equal(res.status, 0, `exit=${res.status} stderr=${res.stderr.slice(-800)}`);
  const rep = readReport(dir);
  validateRunReport(rep, 'reference', '01', measureRep.hardwareConcurrency);
  assertOutputFiles(dir, 2);
  validateMaskTruth(dir, '01', rep);
  const reps = new Map();
  for (const imageId of [0, 1]) {
    reps.set(imageId, loadFrame(dir, imageId + 1));
  }
  let worstP = 0;
  let worstS = 0;
  let flips = 0;
  let mflips = 0;
  for (const imageId of [0, 1]) {
    const a = measureReps.get(imageId);
    const b = reps.get(imageId);
    const p = maxAbsFloat(a.prob, b.prob);
    const s = maxAbsFloat(a.sdf, b.sdf);
    const m = maskFlips(a.mask, b.mask);
    worstP = Math.max(worstP, p.maxAbs);
    worstS = Math.max(worstS, s.maxAbs);
    flips += p.flips;
    mflips += m;
    // raw min/max observed in reference must match measure for the same image.
    const mCall = measureRep.calls.find((c) => c.imageId === imageId);
    const rCall = rep.calls.find((c) => c.imageId === imageId);
    assert.equal(rCall.rawMin, mCall.rawMin);
    assert.equal(rCall.rawMax, mCall.rawMax);
  }
  assert.ok(worstP <= 1e-5, `reference parity prob ${worstP}`);
  assert.equal(flips, 0);
  assert.equal(mflips, 0);
  assert.ok(worstS <= 0.002, `reference parity sdf ${worstS}`);
  return `exit=0 parity prob=${worstP} probFlips=${flips} maskFlips=${mflips} sdf=${worstS}`;
});

step('check mode (six negatives + recovery)', () => {
  assert.ok(measureReps, 'measure prerequisite failed');
  const dir = newDir(join(outRoot, 'check'));
  const res = runProbe(clean, dir, '0', 'check');
  assert.equal(res.signal, null, `probe killed: ${res.signal}`);
  assert.equal(res.status, 0, `exit=${res.status} stderr=${res.stderr.slice(-800)}`);
  const rep = readReport(dir);
  const diff = validateCheckReport(rep, measureReps, dir);
  const tmp = join(dir, 'check-tmp');
  assert.ok(existsSync(tmp) && statSync(tmp).isDirectory(), 'check-tmp evidence must be preserved');
  for (const f of ['lfs.onnx', 'isnet-corrupt.onnx', 'bad-ort/onnxruntime.dll']) {
    assert.ok(existsSync(join(tmp, f)), `check-tmp evidence missing: ${f}`);
  }
  return `exit=0 sixRejected=true recovery parity prob=${diff.probMaxAbs} maskFlips=${diff.maskFlips} sdf=${diff.sdfMaxAbs}`;
});

step('CLI/invalid input rejection', () => {
  const badArgs = spawnSync(probe, [], { env: clean, encoding: 'utf8', timeout: 30_000 });
  assert.equal(badArgs.status, 2);
  const dir = newDir(join(outRoot, 'cli-bad'));
  const badOrder = spawnSync(probe, [ortDir, model, inputs, dir, '02', 'measure'], {
    env: clean,
    encoding: 'utf8',
    timeout: 30_000,
  });
  assert.equal(badOrder.status, 2);
  const badMode = spawnSync(probe, [ortDir, model, inputs, dir, '0', 'bogus'], {
    env: clean,
    encoding: 'utf8',
    timeout: 30_000,
  });
  assert.equal(badMode.status, 2);
  const badInputs = newDir(join(outRoot, 'bad-inputs'));
  const f = Buffer.from(readFileSync(join(inputs, '0.f32')));
  f.writeFloatLE(Number.NaN, 0);
  writeFileSync(join(badInputs, '0.f32'), f);
  const badOut = newDir(join(badInputs, 'out'));
  const nanRes = spawnSync(probe, [ortDir, model, badInputs, badOut, '0', 'measure'], {
    env: clean,
    encoding: 'utf8',
    timeout: 30_000,
  });
  assert.equal(nanRes.status, 2, `non-finite input exit=${nanRes.status}`);
  assert.match(nanRes.stderr, /non-finite/);
  return 'exit=2 for bad argc/ORDER/MODE/non-finite input';
});

step('sentinel originals preserved (non-empty output, check-tmp, existing out root)', () => {
  // 1) Existing non-empty OUTPUT_DIR: reject without changing any byte or entry.
  const dir1 = newDir(join(outRoot, 'sentinel-nonempty'));
  writeFileSync(join(dir1, 'keep.txt'), 'sentinel-original-1\n');
  writeFileSync(join(dir1, 'native.log'), 'native log sentinel\n');
  const res1 = spawnSync(probe, [ortDir, model, inputs, dir1, '0', 'measure'], {
    env: clean,
    cwd: outRoot,
    encoding: 'utf8',
    timeout: 30_000,
  });
  assert.equal(res1.status, 2);
  assert.match(res1.stderr, /empty/);
  assert.deepEqual(readdirSync(dir1).sort(), ['keep.txt', 'native.log']);
  assert.equal(readFileSync(join(dir1, 'keep.txt'), 'utf8'), 'sentinel-original-1\n');
  assert.equal(readFileSync(join(dir1, 'native.log'), 'utf8'), 'native log sentinel\n');

  // 2) Pre-existing check-tmp with sentinel: rejected and preserved.
  const dir2 = newDir(join(outRoot, 'sentinel-check-tmp'));
  newDir(join(dir2, 'check-tmp'));
  writeFileSync(join(dir2, 'check-tmp', 'evidence.bin'), 'check-tmp-original\n');
  const res2 = spawnSync(probe, [ortDir, model, inputs, dir2, '0', 'check'], {
    env: clean,
    cwd: outRoot,
    encoding: 'utf8',
    timeout: 30_000,
  });
  assert.equal(res2.status, 2);
  assert.match(res2.stderr, /empty|check-tmp/);
  assert.deepEqual(readdirSync(dir2), ['check-tmp']);
  assert.equal(readFileSync(join(dir2, 'check-tmp', 'evidence.bin'), 'utf8'), 'check-tmp-original\n');

  // 3) Missing OUTPUT_DIR: rejected without creating it.
  const dir3 = join(outRoot, 'nonexistent-output');
  const res3 = spawnSync(probe, [ortDir, model, inputs, dir3, '0', 'measure'], {
    env: clean,
    cwd: outRoot,
    encoding: 'utf8',
    timeout: 30_000,
  });
  assert.equal(res3.status, 2);
  assert.equal(existsSync(dir3), false);

  // 4) Existing --out sentinel: selftest itself refuses and leaves it untouched.
  const dir4 = newDir(join(outRoot, 'sentinel-selftest-out'));
  writeFileSync(join(dir4, 'keep.txt'), 'selftest-out-sentinel\n');
  const res4 = spawnSync(
    process.execPath,
    [join(here, 'selftest.mjs'), '--probe', probe, '--inputs', inputs, '--ort', ortDir, '--out', dir4],
    { env: clean, cwd: outRoot, encoding: 'utf8', timeout: 30_000 },
  );
  assert.equal(res4.status, 2);
  assert.deepEqual(readdirSync(dir4), ['keep.txt']);
  assert.equal(readFileSync(join(dir4, 'keep.txt'), 'utf8'), 'selftest-out-sentinel\n');
  return 'non-empty output/check-tmp/missing dir/existing selftest --out rejected; sentinels unchanged';
});

if (measureRep) {
  lines.push(
    `[selftest] measure timings: open=${measureRep.timing.sessionOpenMs} primary=${measureRep.timing.primaryMs} p95=${measureRep.timing.p95FullCallMs} peakWS=${measureRep.peakWorkingSetBytes}`,
  );
}
console.log(lines.join('\n'));
if (errors.length) {
  console.error(`[selftest] FAILED (${errors.length}):\n` + errors.join('\n'));
  process.exitCode = 1;
} else {
  console.log('[selftest] PASS');
}
