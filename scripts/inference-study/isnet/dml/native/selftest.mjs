// CR-65F-DML-80D7 native probe self-test.
// Runs fresh probe processes sequentially (one at a time), using only
// self-generated synthetic inputs written under the caller-supplied fresh
// out-of-repository --out directory. No product or repository file is modified.
//
// Usage:
//   node selftest.mjs --probe <probe.exe> --ort <ORT_DIR> --model <model>
//                     --out <fresh-out-of-repo-dir>
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { copyFileSync, createReadStream, existsSync, lstatSync, mkdirSync, readdirSync, readFileSync, realpathSync, statSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve, sep } from 'node:path';
import { scene } from '../../inputs.mjs';

const PINS = {
  'onnxruntime.dll': 'e7eedec6a6f26dc39dc948276a75ef6d2bee3fff944d874ceed0bbd3b97bff40',
  'DirectML.dll': '9c9e6d822561c6c41b90e6994b3e8857cf1d66dbfb1e0c4c799c7c89b4e92da1',
};
const MODEL_PIN = '60920e99c45464f2ba57bee2ad08c919a52bbf852739e96947fbb4358c0d964a';
const MODEL_BYTES = 178648008;
const WORK_LONG_EDGE = 384;
const PROBE_TIMEOUT_MS = 120_000;
const WS_BUDGET = 6 * 1024 * 1024 * 1024;

function parseArgs(argv) {
  const out = {};
  for (let i = 0; i < argv.length; ++i) {
    const k = argv[i];
    if (!['--probe', '--ort', '--model', '--out'].includes(k)) throw new Error(`unknown option ${k}`);
    if (i + 1 >= argv.length) throw new Error(`missing value for ${k}`);
    out[k.slice(2)] = argv[++i];
  }
  for (const k of ['probe', 'ort', 'model', 'out']) if (!out[k]) throw new Error(`missing --${k}`);
  return out;
}

const sha256File = (file) =>
  new Promise((res, rej) => {
    const h = createHash('sha256');
    const s = createReadStream(file);
    s.on('data', (d) => h.update(d));
    s.on('end', () => res(h.digest('hex')));
    s.on('error', rej);
  });

function inside(child, parent) {
  const rel = child.slice(parent.length);
  return child === parent || (child.startsWith(parent + sep) && rel.length > 0);
}

function lround(v) {
  return Math.floor(v + 0.5);
}

function workingGrid(w, h) {
  const scale = Math.min(1, WORK_LONG_EDGE / Math.max(w, h));
  return { mw: Math.max(1, lround(w * scale)), mh: Math.max(1, lround(h * scale)) };
}

function cleanEnv(extra = {}) {
  const env = { ...process.env };
  for (const k of Object.keys(env)) if (/^(CLEARROLL_|SPEKTRALAB_|SPK_)/i.test(k)) delete env[k];
  return { ...env, ...extra };
}

function collectStrings(value, out = []) {
  if (typeof value === 'string') out.push(value);
  else if (Array.isArray(value)) for (const v of value) collectStrings(v, out);
  else if (value && typeof value === 'object') {
    for (const [k, v] of Object.entries(value)) {
      out.push(k);
      collectStrings(v, out);
    }
  }
  return out;
}

function scanPrivate(text, ctx, where) {
  if (typeof text !== 'string') return;
  assert(!/[A-Za-z]:[\\/]/.test(text), `${where}: drive path leaked`);
  assert(!/\\\\[^\s]/.test(text), `${where}: UNC path leaked`);
  assert(!/\b[0-9a-f]{64}\b/i.test(text), `${where}: 64-hex digest leaked`);
  assert(!/\b(?:DESKTOP|LAPTOP|WIN)-[A-Z0-9]{3,}\b/i.test(text), `${where}: hostname leaked`);
  assert(!/\.(?:ARW|CR2|CR3|NEF|RAF|DNG|ORF|RW2)\b/i.test(text), `${where}: RAW extension leaked`);
  assert(!/\b(?:DSC0\d{4}|IMG_\d{4,})\b/i.test(text), `${where}: RAW filename leaked`);
  assert(!/file:\/\//i.test(text), `${where}: file URI leaked`);
  assert(!/AGENTS\.local\.md/i.test(text), `${where}: local config filename leaked`);
  for (const token of ctx.forbidden) {
    if (token && token.length >= 4) assert(!text.includes(token), `${where}: private path/value leaked`);
  }
}

function scanReport(report, ctx, where) {
  const strings = collectStrings(report);
  for (const s of strings) scanPrivate(s, ctx, where);
  // Report must not carry raw logs or input contents.
  assert(!('inputsContent' in report), `${where}: input content field`);
  assert(!('rawLog' in report), `${where}: raw log field`);
  const keys = [];
  const walkKeys = (v) => {
    if (Array.isArray(v)) v.forEach(walkKeys);
    else if (v && typeof v === 'object')
      for (const [k, x] of Object.entries(v)) {
        keys.push(k);
        walkKeys(x);
      }
  };
  walkKeys(report);
  for (const k of keys) assert(!/path|filename|filepath|hash|digest/i.test(k), `${where}: forbidden key ${k}`);
}

function runProbe(ctx, name, {
  order,
  ep,
  mode,
  ort = ctx.ort,
  model = ctx.model,
  inputs = ctx.inputs,
  env = {},
  timeoutMs = PROBE_TIMEOUT_MS,
}) {
  const dir = join(ctx.runs, name);
  mkdirSync(dir);
  const res = spawnSync(
    ctx.probe,
    [ort, model, inputs, dir, order, ep, mode],
    {
      cwd: dir,
      env: cleanEnv(env),
      encoding: 'utf8',
      timeout: timeoutMs,
      windowsHide: true,
      maxBuffer: 32 * 1024 * 1024,
    },
  );
  assert(!res.error, `${name}: spawn error ${res.error?.message}`);
  assert(!res.signal, `${name}: killed by signal ${res.signal}`);
  const reportPath = join(dir, 'report.json');
  let report = null;
  if (existsSync(reportPath)) report = JSON.parse(readFileSync(reportPath, 'utf8'));
  return { name, dir, exitCode: res.status, stdout: res.stdout ?? '', stderr: res.stderr ?? '', report };
}

function checkSuccessRun(run, ctx, expect) {
  const { name, report, stdout, stderr, exitCode } = run;
  assert.equal(exitCode, 0, `${name}: exit ${exitCode} stderr=${stderr}`);
  assert(report, `${name}: missing report.json`);
  assert.equal(report.schema, 'dml-native-probe/1', `${name}: schema`);
  assert.equal(report.status, 'ok', `${name}: status ${report.status} failures=${report.selfChecks?.failures}`);
  assert.equal(report.mode, expect.mode, `${name}: mode`);
  assert.equal(report.ep, expect.ep, `${name}: ep`);
  assert.equal(report.order, expect.order, `${name}: order`);
  assert.equal(report.residency, 'persistent-session', `${name}: residency`);
  assert.equal(report.singleShotUnload, false, `${name}: singleShotUnload`);
  assert.equal(report.selfChecks.ok, true, `${name}: selfChecks ${JSON.stringify(report.selfChecks.failures)}`);
  assert(Array.isArray(report.selfChecks.failures) && report.selfChecks.failures.length === 0, `${name}: failures`);
  assert.equal(report.error, '', `${name}: error`);
  assert(report.processId > 0, `${name}: pid`);
  assert(report.hardwareConcurrency > 0, `${name}: hardwareConcurrency`);
  scanReport(report, ctx, name);
  scanPrivate(stdout, ctx, `${name}:stdout`);
  scanPrivate(stderr, ctx, `${name}:stderr`);
  assert.equal(stdout.trim(), '', `${name}: stdout not empty`);
  assert.equal(stderr.trim(), '', `${name}: stderr not empty`);
  // Runtime identity
  assert.equal(report.runtime.ortVersion, '1.24.4', `${name}: ortVersion`);
  assert.equal(report.runtime.ortApiVersion, 24, `${name}: ortApiVersion`);
  assert.equal(report.runtime.ortApiRequested, 24, `${name}: ortApiRequested`);
  assert.equal(report.runtime.loadedFromOrtDir, true, `${name}: loadedFromOrtDir`);
  assert.equal(report.runtime.ortModuleVerified, true, `${name}: ortModuleVerified`);
  assert.equal(report.runtime.directmlDllBytes, 18527776, `${name}: DirectML.dll bytes`);
  assert.equal(report.runtime.ortDllBytes, 17328152, `${name}: onnxruntime.dll bytes`);
  assert.match(report.runtime.directmlVersion, /^1\.15\.4(\.\d+)?$/, `${name}: DirectML version`);
  assert.equal(report.model.kind, 'isnet', `${name}: model kind`);
  assert.equal(report.model.bytes, MODEL_BYTES, `${name}: model bytes`);
  assert.equal(report.model.isLfsPointer, false, `${name}: model pointer`);
  assert(report.build.compiler.startsWith('g++ 16.2.0'), `${name}: compiler`);
  assert.deepEqual(report.build.flags, ['-O2', '-DNDEBUG'], `${name}: flags`);
  assert.equal(report.env.threadsEnvSet, false, `${name}: threadsEnvSet`);
  assert.equal(report.env.epEnvSet, false, `${name}: epEnvSet`);
  assert.equal(report.env.deviceEnvSet, false, `${name}: deviceEnvSet`);
  assert.equal(report.env.retouchCacheDirSet, false, `${name}: retouchCacheDirSet`);
  assert.equal(report.env.optLevelEnvSet, false, `${name}: optLevelEnvSet`);
  assert.equal(report.session.opened, true, `${name}: opened`);
  assert.equal(report.session.openSuccesses, 1, `${name}: openSuccesses`);
  const creates = report.session.sessionCreates;
  assert(Array.isArray(creates) && creates.length >= 1, `${name}: sessionCreates empty`);
  for (const c of creates) {
    assert(typeof c.provider === 'string' && c.provider.length > 0, `${name}: CreateSession provider`);
    assert(typeof c.ok === 'boolean', `${name}: CreateSession ok type`);
    if (c.ok) assert.equal(c.error, '', `${name}: successful CreateSession carries error`);
    else assert(typeof c.error === 'string' && c.error.length > 0,
      `${name}: failed CreateSession must carry error`);
  }
  const okCreates = creates.filter((c) => c.ok);
  assert.equal(okCreates.length, 1, `${name}: expected exactly one successful CreateSession`);
  assert.equal(okCreates[0].provider, report.session.provider,
    `${name}: successful CreateSession provider mismatch`);
  assert.equal(report.session.allowFallback, expect.allowFallback, `${name}: allowFallback`);
  const s = report.session.setters;
  assert.equal(s.intraOp.called && s.intraOp.ok && s.intraOp.value === report.hardwareConcurrency, true,
    `${name}: intraOp setter`);
  assert.equal(s.interOp.called && s.interOp.ok && s.interOp.value === 1, true, `${name}: interOp setter`);
  assert.equal(s.graphOpt.called && s.graphOpt.ok && s.graphOpt.value === 1, true, `${name}: graph setter`);
  assert.equal(report.session.effectiveIntraThreads, report.hardwareConcurrency, `${name}: threads default`);
  assert.equal(report.dxgi.ok, true, `${name}: dxgi ok`);
  assert(report.dxgi.adapters.length > 0, `${name}: adapters`);
  for (const a of report.dxgi.adapters) {
    assert(a.luid && typeof a.luidLow === 'number' && typeof a.luidHigh === 'number', `${name}: luid`);
    assert(typeof a.isSoftware === 'boolean' && a.adapterClass, `${name}: adapter class`);
    assert(typeof a.dedicatedVideoMemoryBytes === 'number', `${name}: dedicated vram type`);
    assert(typeof a.sharedSystemMemoryBytes === 'number', `${name}: shared memory type`);
  }
  // Inputs metadata
  const referenced = [...new Set([...expect.order].map((c) => Number(c)))].sort((a, b) => a - b);
  assert.equal(report.inputs.length, referenced.length, `${name}: referenced input count`);
  for (const inp of report.inputs) {
    assert(referenced.includes(inp.id), `${name}: unreferenced input`);
    const g = workingGrid(inp.width, inp.height);
    assert.equal(inp.workingWidth, g.mw, `${name}: input ${inp.id} workingWidth`);
    assert.equal(inp.workingHeight, g.mh, `${name}: input ${inp.id} workingHeight`);
  }
  // Calls and outputs
  assert.equal(report.calls.length, expect.order.length, `${name}: call count`);
  assert.equal(report.summary.callCount, expect.order.length, `${name}: summary callCount`);
  assert.equal(report.summary.actualRunSuccesses, expect.order.length, `${name}: run successes`);
  assert.equal(report.summary.actualRunAttempts, expect.order.length, `${name}: run attempts`);
  assert.equal(report.summary.fallbackAttempts, 0, `${name}: fallbackAttempts`);
  if (expect.ep !== 'auto' && expect.mode !== 'invalid') {
    assert.equal(report.summary.ellipseFallbacks, 0, `${name}: ellipse fallbacks`);
  }
  if (report.session.provider === 'DirectML') {
    assert.equal(report.runtime.directmlLoaded, true, `${name}: DirectML.dll loaded for DirectML provider`);
    assert.equal(report.runtime.directmlFromOrtDir, true, `${name}: DirectML.dll from ORT_DIR`);
    assert.match(report.runtime.directmlVersion, /^1\.15\.4/, `${name}: DirectML version for DirectML provider`);
  }
  assert(report.peakWorkingSetBytesBeforeAnalysis > 0, `${name}: peak WS`);
  assert(report.peakWorkingSetBytes <= WS_BUDGET, `${name}: WS budget`);
  assert(report.summary.processPeakWorkingSetBytes <= WS_BUDGET, `${name}: summary WS budget`);
  assert(report.summary.processCpuMs > 0, `${name}: process CPU`);
  const fulls = report.calls.map((c) => c.timing.fullCallMs);
  const sumFull = fulls.reduce((a, b) => a + b, 0);
  assert(Math.abs(report.summary.totalActiveMs - (report.session.openMs + sumFull)) < 1e-3, `${name}: totalActiveMs`);
  assert(Math.abs(report.summary.firstCallMs - fulls[0]) < 1e-6, `${name}: firstCallMs`);
  assert(Math.abs(report.summary.coldSessionCreateMs - report.session.openMs) < 1e-6, `${name}: coldSessionCreateMs`);
  assert(Math.abs(report.summary.coldPlusFirstMs - (report.session.openMs + fulls[0])) < 1e-3, `${name}: coldPlusFirst`);
  // Warm/all median and nearest-rank P95
  const warm = fulls.slice(1);
  const med = (arr) => {
    if (!arr.length) return null;
    const s = [...arr].sort((a, b) => a - b);
    return s.length % 2 ? s[(s.length - 1) / 2] : 0.5 * (s[s.length / 2 - 1] + s[s.length / 2]);
  };
  const p95 = (arr) => {
    if (!arr.length) return null;
    const s = [...arr].sort((a, b) => a - b);
    return s[Math.max(0, Math.ceil(0.95 * s.length) - 1)];
  };
  assert.equal(report.summary.warmCallCount, warm.length, `${name}: warmCallCount`);
  if (warm.length) {
    assert(Math.abs(report.summary.warmMedianMs - med(warm)) < 1e-3, `${name}: warmMedian`);
    assert(Math.abs(report.summary.warmP95Ms - p95(warm)) < 1e-3, `${name}: warmP95`);
  }
  assert(Math.abs(report.summary.allP95Ms - p95(fulls)) < 1e-3, `${name}: allP95`);
  assert(Math.abs(report.summary.maxCallMs - Math.max(...fulls)) < 1e-3, `${name}: maxCall`);
  for (let i = 0; i < report.calls.length; ++i) {
    const c = report.calls[i];
    const tag = `${name}:call${i}`;
    assert.equal(c.position, i, `${tag}: position`);
    assert.equal(c.imageId, Number(expect.order[i]), `${tag}: imageId`);
    assert.equal(c.runSucceeded, true, `${tag}: runSucceeded`);
    assert.equal(c.runAttemptsDelta, 1, `${tag}: runAttemptsDelta`);
    assert.equal(c.runSuccessesDelta, 1, `${tag}: runSuccessesDelta`);
    assert.equal(c.actualRunSuccessesTotal, i + 1, `${tag}: runSuccessTotal`);
    assert.equal(c.fallbackAttemptsDelta, 0, `${tag}: fallbackDelta`);
    assert.equal(c.midRunFallbackOccurred, false, `${tag}: midRunFallback`);
    assert.equal(c.bufferReused, i > 0, `${tag}: bufferReused`);
    assert.equal(c.runAttempts.length, 1, `${tag}: runAttempts`);
    assert.equal(c.runAttempts[0].success, true, `${tag}: runAttempt success`);
    assert.equal(c.runAttempts[0].bufferReused, i > 0, `${tag}: runAttempt reuse`);
    if (expect.ep !== 'auto' && expect.mode !== 'invalid')
      assert.equal(c.ellipseSubstituted, false, `${tag}: ellipseSubstituted`);
    assert.deepEqual(c.rawShape, [1, 1, 1024, 1024], `${tag}: rawShape`);
    assert(Number.isFinite(c.rawMin) && Number.isFinite(c.rawMax) && c.rawMax > c.rawMin, `${tag}: raw span`);
    assert.deepEqual(c.probShape, [1024, 1024], `${tag}: probShape`);
    assert(c.probMin >= 0 && c.probMax <= 1 && c.probMax > c.probMin, `${tag}: prob bounds`);
    assert(c.probForegroundFraction > 0 && c.probForegroundFraction < 1, `${tag}: prob split`);
    const input = report.inputs.find((x) => x.id === c.imageId);
    assert.deepEqual(c.maskShape, [input.workingHeight, input.workingWidth], `${tag}: maskShape`);
    assert.deepEqual(c.sdfShape, [input.workingHeight, input.workingWidth], `${tag}: sdfShape`);
    assert(c.maskForegroundPixels > 0 && c.maskForegroundPixels < input.workingWidth * input.workingHeight,
      `${tag}: mask split`);
    assert.equal(c.maskSource, 'product smooth>=0.5f threshold before morphology', `${tag}: maskSource`);
    assert(c.sdfPositivePixels > 0 && c.sdfNegativePixels > 0, `${tag}: sdf signs`);
    assert.equal(c.sdfPositivePixels + c.sdfNegativePixels, input.workingWidth * input.workingHeight,
      `${tag}: sdf sign coverage`);
    assert.equal(c.finalMaskFromSdfSign, true, `${tag}: finalMaskFromSdfSign`);
    assert.deepEqual(c.outputs.prob.shape, [1024, 1024], `${tag}: outputs.prob shape`);
    assert.deepEqual(c.outputs.mask.shape, [input.workingHeight, input.workingWidth], `${tag}: outputs.mask shape`);
    assert.deepEqual(c.outputs.sdf.shape, [input.workingHeight, input.workingWidth], `${tag}: outputs.sdf shape`);
    const t = c.timing;
    assert(t.preprocessMs >= 0 && t.runSyncMs > 0 && t.normalizeMs >= 0 && t.maskSdfMs >= 0, `${tag}: timing positive`);
    assert(t.fullCallMs > 0 && t.fullCallMs >= t.stageSumMs - 1e-6, `${tag}: fullCall >= stageSum`);
    assert(Math.abs(t.stageSumMs - (t.preprocessMs + t.runSyncMs + t.normalizeMs + t.maskSdfMs)) < 1e-4,
      `${tag}: stageSum formula`);
    assert(t.elapsedSinceSessionOpenMs > t.fullCallMs, `${tag}: elapsed`);
    // Binary outputs after timing: explicit names i.prob/i.mask/i.sdf
    const probBuf = readFileSync(join(run.dir, `${i}.prob`));
    const maskBuf = readFileSync(join(run.dir, `${i}.mask`));
    const sdfBuf = readFileSync(join(run.dir, `${i}.sdf`));
    assert.equal(probBuf.length, 1024 * 1024 * 4, `${tag}: prob bytes`);
    assert.equal(maskBuf.length, input.workingWidth * input.workingHeight, `${tag}: mask bytes`);
    assert.equal(sdfBuf.length, input.workingWidth * input.workingHeight * 4, `${tag}: sdf bytes`);
    const prob = new Float32Array(probBuf.buffer, probBuf.byteOffset, probBuf.length / 4);
    const sdf = new Float32Array(sdfBuf.buffer, sdfBuf.byteOffset, sdfBuf.length / 4);
    let fgProb = 0;
    for (let k = 0; k < prob.length; ++k) {
      assert(Number.isFinite(prob[k]) && prob[k] >= 0 && prob[k] <= 1, `${tag}: prob finite range`);
      if (prob[k] >= 0.5) ++fgProb;
    }
    assert(Math.abs(fgProb / prob.length - c.probForegroundFraction) < 1e-6, `${tag}: prob fg frac`);
    let fgMask = 0;
    for (let k = 0; k < maskBuf.length; ++k) {
      assert(maskBuf[k] === 0 || maskBuf[k] === 1, `${tag}: mask binary`);
      fgMask += maskBuf[k];
    }
    assert.equal(fgMask, c.maskForegroundPixels, `${tag}: mask fg pixels`);
    let pos = 0, neg = 0;
    for (let k = 0; k < sdf.length; ++k) {
      assert(Number.isFinite(sdf[k]), `${tag}: sdf finite`);
      if (sdf[k] > 0) ++pos;
      else if (sdf[k] < 0) ++neg;
    }
    assert.equal(pos, c.sdfPositivePixels, `${tag}: sdf pos`);
    assert.equal(neg, c.sdfNegativePixels, `${tag}: sdf neg`);
  }
}

function loadOutputs(run, report, imageId) {
  const pos = report.calls.findIndex((c) => c.imageId === imageId);
  const input = report.inputs.find((x) => x.id === imageId);
  const n = input.workingWidth * input.workingHeight;
  const probBuf = readFileSync(join(run.dir, `${pos}.prob`));
  const maskBuf = readFileSync(join(run.dir, `${pos}.mask`));
  const sdfBuf = readFileSync(join(run.dir, `${pos}.sdf`));
  return {
    pos,
    mw: input.workingWidth,
    mh: input.workingHeight,
    prob: new Float32Array(probBuf.buffer, probBuf.byteOffset, probBuf.length / 4),
    mask: maskBuf,
    sdf: new Float32Array(sdfBuf.buffer, sdfBuf.byteOffset, sdfBuf.length / 4),
  };
}

function compareOutputs(runA, reportA, runB, reportB, imageId, { exact = false } = {}) {
  const a = loadOutputs(runA, reportA, imageId);
  const b = loadOutputs(runB, reportB, imageId);
  assert.equal(a.mw, b.mw, `compare image${imageId}: mw`);
  assert.equal(a.mh, b.mh, `compare image${imageId}: mh`);
  const nProb = a.prob.length;
  let maxProb = 0, sumProb = 0, flips = 0, highConfFlips = 0;
  const absDiffs = new Float64Array(nProb);
  for (let i = 0; i < nProb; ++i) {
    const d = Math.abs(a.prob[i] - b.prob[i]);
    absDiffs[i] = d;
    if (d > maxProb) maxProb = d;
    sumProb += d;
    const flip = (a.prob[i] >= 0.5) !== (b.prob[i] >= 0.5);
    if (flip) {
      ++flips;
      if (Math.abs(a.prob[i] - 0.5) > 0.05) ++highConfFlips;
    }
  }
  const meanProb = sumProb / nProb;
  absDiffs.sort();
  const p99Prob = absDiffs[Math.min(nProb - 1, Math.ceil(0.99 * nProb) - 1)];
  let preFlips = 0, inter = 0, uni = 0;
  for (let i = 0; i < a.mask.length; ++i) {
    if (a.mask[i] !== b.mask[i]) ++preFlips;
    const ma = a.sdf[i] > 0, mb = b.sdf[i] > 0;
    if (ma && mb) ++inter;
    if (ma || mb) ++uni;
  }
  const S = Math.min(a.mw, a.mh);
  const nSdf = a.sdf.length;
  let maxSdf = 0, sumSdf = 0, signFlips = 0;
  const sdfDiffs = new Float64Array(nSdf);
  for (let i = 0; i < nSdf; ++i) {
    const d = Math.abs(a.sdf[i] - b.sdf[i]);
    sdfDiffs[i] = d;
    if (d > maxSdf) maxSdf = d;
    sumSdf += d;
    if ((a.sdf[i] > 0) !== (b.sdf[i] > 0)) ++signFlips;
  }
  const meanSdf = sumSdf / nSdf;
  sdfDiffs.sort();
  const p99Sdf = sdfDiffs[Math.min(nSdf - 1, Math.ceil(0.99 * nSdf) - 1)];
  const iou = uni > 0 ? inter / uni : 1;
  // Area uses the final binary mask defined by SDF sign (sdf > 0), not the
  // pre-morphology threshold mask stored in i.mask.
  let areaA = 0, areaB = 0;
  for (let i = 0; i < nSdf; ++i) {
    if (a.sdf[i] > 0) ++areaA;
    if (b.sdf[i] > 0) ++areaB;
  }
  const areaRel = Math.abs(areaA - areaB) / Math.max(1, areaA);
  if (exact) {
    assert.equal(maxProb, 0, `image${imageId}: exact prob diff ${maxProb}`);
    assert.equal(preFlips, 0, `image${imageId}: exact pre-morph mask diff ${preFlips}`);
    assert.equal(maxSdf, 0, `image${imageId}: exact sdf diff ${maxSdf}`);
  } else {
    // Frozen synthetic-standard-geometry tolerances from the independent preregistration.
    assert(maxProb <= 5e-4, `image${imageId}: prob_max_abs_diff ${maxProb}`);
    assert(p99Prob <= 5e-5, `image${imageId}: prob_p99_abs_diff ${p99Prob}`);
    assert(meanProb <= 1e-5, `image${imageId}: prob_mean_abs_diff ${meanProb}`);
    assert(flips / nProb <= 1e-5, `image${imageId}: prob_flip_rate ${flips / nProb}`);
    assert.equal(highConfFlips, 0, `image${imageId}: high-confidence flips ${highConfFlips}`);
    assert(preFlips / (a.mw * a.mh) <= 1e-4, `image${imageId}: pre_morph_flip_rate ${preFlips / (a.mw * a.mh)}`);
    assert(iou >= 0.998, `image${imageId}: mask_iou ${iou}`);
    assert(areaRel <= 0.002, `image${imageId}: area_rel_diff ${areaRel}`);
    assert(maxSdf <= 1.5 / S, `image${imageId}: sdf_max_abs_diff ${maxSdf}`);
    assert(p99Sdf <= 0.5 / S, `image${imageId}: sdf_p99_abs_diff ${p99Sdf}`);
    assert(meanSdf <= 0.05 / S, `image${imageId}: sdf_mean_abs_diff ${meanSdf}`);
    assert(signFlips / nSdf <= 5e-4, `image${imageId}: sdf_sign_flip_rate ${signFlips / nSdf}`);
  }
  return { maxProb, meanProb, p99Prob, flips, highConfFlips, preFlips, iou, areaRel, maxSdf, meanSdf, p99Sdf, signFlips };
}

function checkFailurePreflight(run, ctx, { expectReport = true, expectError } = {}) {
  const { name, report, stdout, stderr, exitCode } = run;
  assert.equal(exitCode, 2, `${name}: expected exit 2, got ${exitCode} stderr=${stderr}`);
  assert.equal(stdout.trim(), '', `${name}: stdout not empty`);
  scanPrivate(stdout, ctx, `${name}:stdout`);
  scanPrivate(stderr, ctx, `${name}:stderr`);
  assert(stderr.trim().length > 0, `${name}: expected sanitized stderr`);
  if (expectReport) {
    assert(report, `${name}: missing failure report.json`);
    assert.equal(report.schema, 'dml-native-probe/1', `${name}: schema`);
    assert.equal(report.status, 'failed', `${name}: status`);
    assert.equal(report.selfChecks.ok, false, `${name}: selfChecks.ok`);
    assert(report.error.length > 0, `${name}: error`);
    assert(report.calls.length === 0, `${name}: calls on failed preflight`);
    assert.equal(report.session.opened, false, `${name}: failed preflight opened a session`);
    assert.deepEqual(report.session.sessionCreates, [],
      `${name}: failed preflight recorded a CreateSession`);
    scanReport(report, ctx, name);
    if (expectError) assert(report.error.includes(expectError), `${name}: error ${report.error}`);
  }
}

function writeSyntheticInput(dir, id, w, h, encoded, fn, opts = {}) {
  mkdirSync(dir, { recursive: true });
  const px = new Float32Array(w * h * 3);
  let i = 0;
  for (let y = 0; y < h; ++y) {
    for (let x = 0; x < w; ++x) {
      const v = fn(x, y, w, h);
      px[i++] = v[0];
      px[i++] = v[1];
      px[i++] = v[2];
    }
  }
  if (opts.nanAt !== undefined) px[opts.nanAt] = Number.NaN;
  writeFileSync(join(dir, `${id}.f32`), Buffer.from(px.buffer));
  if (!opts.noSidecar) writeFileSync(join(dir, `${id}.txt`), opts.sidecar ?? `${w} ${h} ${encoded}`);
}

async function main() {
  const cli = parseArgs(process.argv.slice(2));
  const here = import.meta.dirname;
  const repo = realpathSync(resolve(here, '../../../../..'));
  const probe = realpathSync(join(cli.probe));
  const ort = realpathSync(join(cli.ort));
  const model = realpathSync(join(cli.model));
  const out = resolve(cli.out);
  const parent = dirname(out);
  let parentReal;
  try {
    assert(statSync(parent).isDirectory(), 'parent not directory');
    parentReal = realpathSync(parent);
  } catch (e) {
    throw new Error(`--out parent must already exist: ${e.message}`);
  }
  assert(!inside(parentReal, repo), '--out parent must resolve outside the repository');
  try {
    lstatSync(out);
    throw new Error('--out already exists; refuse to overwrite');
  } catch (e) {
    if (e.code !== 'ENOENT') throw e;
  }
  mkdirSync(out, { recursive: false });
  const ctx = {
    probe,
    ort,
    model,
    inputs: join(out, 'inputs'),
    runs: join(out, 'runs'),
    out,
    forbidden: [repo, out, ort, model, join(out, 'inputs'), join(out, 'runs')],
  };
  mkdirSync(ctx.runs);

  // Pinned dependency and model identity (same locks as scripts/inference-study/native.mjs).
  assert.equal(await sha256File(join(ort, 'onnxruntime.dll')), PINS['onnxruntime.dll'], 'onnxruntime.dll pin');
  assert.equal(await sha256File(join(ort, 'DirectML.dll')), PINS['DirectML.dll'], 'DirectML.dll pin');
  assert.equal(await sha256File(model), MODEL_PIN, 'ISNet model pin');
  assert.equal(statSync(model).size, MODEL_BYTES, 'ISNet model bytes');
  assert.equal(statSync(join(ort, 'onnxruntime.dll')).size, 17328152, 'onnxruntime.dll bytes');
  assert.equal(statSync(join(ort, 'DirectML.dll')).size, 18527776, 'DirectML.dll bytes');

  // Synthetic inputs: #355 scenes 0/1 plus non-square linear and native-sRGB inputs.
  mkdirSync(ctx.inputs);
  writeFileSync(join(ctx.inputs, '0.f32'), scene(0));
  writeFileSync(join(ctx.inputs, '1.f32'), scene(1));
  writeSyntheticInput(ctx.inputs, 2, 640, 360, 0, (x, y, w, h) => {
    const dx = (x - 220) / 150, dy = (y - 170) / 120, r = dx * dx + dy * dy;
    const sky = 0.04 + 0.2 * x / w, g = 0.03 + 0.1 * y / h;
    return r < 1 ? [0.9 * Math.max(0.2, 1 - 0.5 * r), 0.22, 0.05] : [sky, g, sky * 0.8 + 0.04];
  });
  writeSyntheticInput(ctx.inputs, 3, 512, 320, 1, (x, y, w, h) => {
    const dx = (x - 340) / 110, dy = (y - 160) / 130, r = dx * dx + dy * dy;
    const sky = 0.55 + 0.15 * x / w, g = 0.52 + 0.1 * y / h;
    return r < 1 ? [0.1, 0.77, 0.98] : [sky, g, 0.6 + 0.1 * y / h];
  });
  // Small non-square frame stays on the unscaled working grid (scale=1).
  writeSyntheticInput(ctx.inputs, 4, 256, 192, 0, (x, y, w, h) => {
    const dx = (x - 110) / 60, dy = (y - 96) / 55, r = dx * dx + dy * dy;
    const bg = 0.05 + 0.1 * y / h;
    return r < 1 ? [0.85, 0.35, 0.1] : [bg, bg + 0.03, bg + 0.06];
  });
  writeSyntheticInput(ctx.inputs, 7, 128, 96, 0, (x, y, w, h) => {
    const dx = (x - 86) / 26, dy = (y - 44) / 30, r = dx * dx + dy * dy;
    const bg = 0.12 + 0.08 * x / w;
    return r < 1 ? [0.18, 0.72, 0.3] : [bg, bg + 0.05, bg + 0.1];
  });

  // Negative fixtures
  const negInputs = join(out, 'neg-inputs');
  writeSyntheticInput(join(negInputs, 'shortsize'), 5, 64, 64, 0, () => [0, 0, 0], { noSidecar: true });
  writeFileSync(join(negInputs, 'shortsize', '5.f32'), Buffer.alloc(64));
  writeSyntheticInput(join(negInputs, 'nonfinite'), 5, 1024, 1024, 0,
    (x, y) => [0.1 + 0.2 * x / 1024, 0.2, 0.3], { nanAt: 1234 });
  for (const [sub, sidecar] of [
    ['bad-sidecar-width', '7 100 0'],
    ['bad-sidecar-encoded', '64 64 2'],
    ['bad-sidecar-extra', '64 64 0 extra'],
  ]) {
    const d = join(negInputs, sub);
    mkdirSync(d, { recursive: true });
    writeFileSync(join(d, '5.f32'), Buffer.alloc(64 * 64 * 3 * 4));
    writeFileSync(join(d, '5.txt'), sidecar);
  }
  mkdirSync(join(negInputs, 'missing'));
  const badModel = join(out, 'bad-model');
  mkdirSync(badModel);
  writeFileSync(join(badModel, 'isnet-pointer.onnx'),
    'version https://git-lfs.github.com/spec/v1\noid sha256:' + '0'.repeat(64) + '\nsize 178648008\n');
  mkdirSync(join(out, 'bad-ort'));
  // Synthetic privacy counterexample fixtures: space paths with hostname/RAW-like names.
  const syntheticHost = ['DESKTOP', 'ABC123'].join('-');
  const sensitiveInputDir = join(negInputs, `Album Photos ${syntheticHost} IMG_0001.CR3`);
  mkdirSync(sensitiveInputDir, { recursive: true });
  const sensitiveOrtDir = join(out, `synth ort ${syntheticHost} IMG_0002.CR3`);
  mkdirSync(sensitiveOrtDir);
  copyFileSync(join(ctx.ort, 'onnxruntime.dll'), join(sensitiveOrtDir, 'onnxruntime.dll'));
  copyFileSync(join(ctx.ort, 'DirectML.dll'), join(sensitiveOrtDir, 'DirectML.dll'));
  ctx.forbidden.push(sensitiveInputDir, sensitiveOrtDir, 'Album Photos', 'synth ort',
    syntheticHost, 'IMG_0001.CR3', 'IMG_0002.CR3');

  const results = [];
  const record = async (name, fn) => {
    try {
      await fn();
      results.push([name, true]);
      console.log(`ok   ${name}`);
    } catch (e) {
      results.push([name, false]);
      console.log(`FAIL ${name}: ${e.message}`);
    }
  };

  let cpu0101, dml0101, cpu23, dml23;

  await record('measure_cpu_0101', () => {
    const run = runProbe(ctx, 'measure_cpu_0101', { order: '0101', ep: 'cpu', mode: 'measure' });
    checkSuccessRun(run, ctx, { order: '0101', ep: 'cpu', mode: 'measure', allowFallback: false });
    const rep = run.report;
    assert.equal(rep.session.provider, 'CPU');
    assert.deepEqual(rep.session.sessionCreates, [{ provider: 'CPU', ok: true, error: '' }]);
    assert.equal(rep.runtime.directmlLoaded, false);
    assert.equal(rep.timing.profilingEnabled, false);
    assert.equal(rep.timing.validForPerformance, true);
    assert.equal(rep.profile.enabled, false);
    assert.equal(rep.profile.rawFileWritten, false);
    assert(existsSync(join(run.dir, 'profile')) === false, 'measure created profile dir');
    assert.equal(rep.session.sessionFallbackOccurred, false);
    assert.equal(rep.session.autoCpuSelected, false);
    assert.equal(rep.session.strict.armed, false);
    // CPU determinism for repeated images (position 0 vs 2, 1 vs 3).
    for (const [a, b] of [[0, 2], [1, 3]]) {
      for (const ext of ['prob', 'mask', 'sdf']) {
        assert(Buffer.compare(readFileSync(join(run.dir, `${a}.${ext}`)),
          readFileSync(join(run.dir, `${b}.${ext}`))) === 0, `cpu repeat ${a}/${b} ${ext}`);
      }
    }
    // Distinct images must produce distinct outputs.
    const o0 = loadOutputs(run, rep, 0);
    const o1 = loadOutputs(run, rep, 1);
    let maxD = 0;
    for (let i = 0; i < o0.prob.length; ++i) maxD = Math.max(maxD, Math.abs(o0.prob[i] - o1.prob[i]));
    assert(maxD > 0.01, `distinct image prob diff ${maxD}`);
    cpu0101 = run;
  });

  await record('measure_dml_0101', () => {
    const run = runProbe(ctx, 'measure_dml_0101', { order: '0101', ep: 'dml', mode: 'measure' });
    checkSuccessRun(run, ctx, { order: '0101', ep: 'dml', mode: 'measure', allowFallback: false });
    const rep = run.report;
    assert.equal(rep.session.provider, 'DirectML');
    assert.equal(rep.session.sessionFallbackOccurred, false);
    assert.equal(rep.session.autoCpuSelected, false);
    assert.equal(rep.runtime.directmlLoaded, true);
    assert.equal(rep.runtime.directmlFromOrtDir, true);
    assert.equal(rep.session.dmlOptions.disableMemPattern.called, true);
    assert.equal(rep.session.dmlOptions.disableMemPattern.ok, true);
    assert.equal(rep.session.dmlOptions.executionSequential.called, true);
    assert.equal(rep.session.dmlOptions.executionSequential.ok, true);
    assert.equal(rep.session.dmlOptions.appendDml.called, true);
    assert.equal(rep.session.dmlOptions.appendDml.ok, true);
    assert.equal(rep.session.providerAttempts.length, 1);
    assert.deepEqual(rep.session.providerAttempts[0], { name: 'dml', ok: true, detail: 'DirectML' });
    assert.deepEqual(rep.session.sessionCreates, [{ provider: 'DirectML', ok: true, error: '' }]);
    assert.equal(rep.session.requestedDeviceId, 0);
    assert.equal(rep.dxgi.requestedAdapterLuid, rep.dxgi.adapters[0].luid);
    assert.equal(rep.session.strict.armed, false);
    assert.equal(rep.timing.profilingEnabled, false);
    assert.equal(rep.timing.validForPerformance, true);
    assert.equal(rep.profile.enabled, false);
    assert(existsSync(join(run.dir, 'profile')) === false, 'measure dml created profile dir');
    dml0101 = run;
  });

  await record('measure_dml_matches_cpu_0101', () => {
    assert(cpu0101 && dml0101, 'missing prior case');
    for (const imageId of [0, 1]) compareOutputs(cpu0101, cpu0101.report, dml0101, dml0101.report, imageId);
    // DML repeated same-input stability within frozen tolerances.
    for (const imageId of [0, 1]) {
      const positions = dml0101.report.calls.filter((c) => c.imageId === imageId).map((c) => c.position);
      assert.equal(positions.length, 2, 'dml repeat count');
      const p0 = positions[0], p1 = positions[1];
      const pa = readFileSync(join(dml0101.dir, `${p0}.prob`));
      const pb = readFileSync(join(dml0101.dir, `${p1}.prob`));
      const fa = new Float32Array(pa.buffer, pa.byteOffset, pa.length / 4);
      const fb = new Float32Array(pb.buffer, pb.byteOffset, pb.length / 4);
      let mx = 0;
      for (let i = 0; i < fa.length; ++i) mx = Math.max(mx, Math.abs(fa[i] - fb[i]));
      assert(mx <= 5e-4, `dml repeat prob jitter ${mx}`);
    }
  });

  await record('measure_auto_01', () => {
    const run = runProbe(ctx, 'measure_auto_01', { order: '01', ep: 'auto', mode: 'measure' });
    checkSuccessRun(run, ctx, { order: '01', ep: 'auto', mode: 'measure', allowFallback: true });
    const rep = run.report;
    assert(rep.session.wantEpResolved === 'auto', `wantEpResolved ${rep.session.wantEpResolved}`);
    assert(['DirectML', 'CPU'].includes(rep.session.provider), `auto provider ${rep.session.provider}`);
    assert.equal(rep.session.autoCpuSelected, rep.session.provider === 'CPU');
    assert.equal(rep.session.sessionFallbackOccurred, false);
    assert.equal(rep.session.epRequestConfig, '');
    assert.equal(rep.session.deviceDefault, true);
    assert.equal(rep.session.requestedDeviceId, 0);
    assert(rep.session.sessionCreates.every((c) => c.provider === 'CPU' || c.provider === 'DirectML'),
      'auto CreateSession provider');
    assert(rep.session.sessionCreates.some((c) => c.ok && c.provider === rep.session.provider),
      'auto successful CreateSession provider mismatch');
    if (rep.session.provider === 'DirectML') {
      assert.equal(rep.runtime.directmlLoaded, true);
      assert.equal(rep.runtime.directmlFromOrtDir, true);
    }
    if (dml0101) {
      for (const imageId of [0, 1]) {
        if (rep.session.provider === 'DirectML')
          compareOutputs(dml0101, dml0101.report, run, rep, imageId);
        else compareOutputs(cpu0101, cpu0101.report, run, rep, imageId, { exact: true });
      }
    }
  });

  await record('measure_cpu_23', () => {
    const run = runProbe(ctx, 'measure_cpu_23', { order: '23', ep: 'cpu', mode: 'measure' });
    checkSuccessRun(run, ctx, { order: '23', ep: 'cpu', mode: 'measure', allowFallback: false });
    const rep = run.report;
    assert.deepEqual(rep.session.sessionCreates, [{ provider: 'CPU', ok: true, error: '' }]);
    const in2 = rep.inputs.find((x) => x.id === 2);
    const in3 = rep.inputs.find((x) => x.id === 3);
    assert.deepEqual([in2.width, in2.height, in2.encoded, in2.workingWidth, in2.workingHeight], [640, 360, 0, 384, 216]);
    assert.deepEqual([in3.width, in3.height, in3.encoded, in3.workingWidth, in3.workingHeight], [512, 320, 1, 384, 240]);
    assert.deepEqual(rep.calls[0].maskShape, [216, 384]);
    assert.deepEqual(rep.calls[1].maskShape, [240, 384]);
    assert.equal(readFileSync(join(run.dir, '0.mask')).length, 216 * 384);
    assert.equal(readFileSync(join(run.dir, '1.mask')).length, 240 * 384);
    assert.equal(readFileSync(join(run.dir, '0.sdf')).length, 216 * 384 * 4);
    assert.equal(readFileSync(join(run.dir, '1.sdf')).length, 240 * 384 * 4);
    cpu23 = run;
  });

  await record('measure_dml_23_non_square_encoded', () => {
    const run = runProbe(ctx, 'measure_dml_23', { order: '23', ep: 'dml', mode: 'measure' });
    checkSuccessRun(run, ctx, { order: '23', ep: 'dml', mode: 'measure', allowFallback: false });
    assert.equal(run.report.session.provider, 'DirectML');
    assert.deepEqual(run.report.session.sessionCreates, [{ provider: 'DirectML', ok: true, error: '' }]);
    assert(cpu23, 'missing cpu23');
    for (const imageId of [2, 3]) compareOutputs(cpu23, cpu23.report, run, run.report, imageId);
    dml23 = run;
  });

  let cpuSmall, dmlSmall;
  await record('measure_cpu_small_ids47', () => {
    const run = runProbe(ctx, 'measure_cpu_small_ids47', { order: '47', ep: 'cpu', mode: 'measure' });
    checkSuccessRun(run, ctx, { order: '47', ep: 'cpu', mode: 'measure', allowFallback: false });
    const rep = run.report;
    assert.deepEqual(rep.session.sessionCreates, [{ provider: 'CPU', ok: true, error: '' }]);
    const in4 = rep.inputs.find((x) => x.id === 4);
    const in7 = rep.inputs.find((x) => x.id === 7);
    assert.deepEqual([in4.width, in4.height, in4.encoded, in4.workingWidth, in4.workingHeight], [256, 192, 0, 256, 192]);
    assert.deepEqual([in7.width, in7.height, in7.encoded, in7.workingWidth, in7.workingHeight], [128, 96, 0, 128, 96]);
    assert.deepEqual(rep.calls[0].maskShape, [192, 256]);
    assert.deepEqual(rep.calls[1].maskShape, [96, 128]);
    assert.equal(readFileSync(join(run.dir, '0.mask')).length, 256 * 192);
    assert.equal(readFileSync(join(run.dir, '1.sdf')).length, 128 * 96 * 4);
    cpuSmall = run;
  });

  await record('measure_dml_small_ids47', () => {
    const run = runProbe(ctx, 'measure_dml_small_ids47', { order: '47', ep: 'dml', mode: 'measure' });
    checkSuccessRun(run, ctx, { order: '47', ep: 'dml', mode: 'measure', allowFallback: false });
    assert.equal(run.report.session.provider, 'DirectML');
    assert.deepEqual(run.report.session.sessionCreates, [{ provider: 'DirectML', ok: true, error: '' }]);
    assert(cpuSmall, 'missing cpuSmall');
    for (const imageId of [4, 7]) compareOutputs(cpuSmall, cpuSmall.report, run, run.report, imageId);
    dmlSmall = run;
  });

  await record('profile_dml_01', () => {
    const run = runProbe(ctx, 'profile_dml_01', { order: '01', ep: 'dml', mode: 'profile' });
    checkSuccessRun(run, ctx, { order: '01', ep: 'dml', mode: 'profile', allowFallback: false });
    const rep = run.report;
    assert.equal(rep.session.provider, 'DirectML');
    assert.deepEqual(rep.session.sessionCreates, [{ provider: 'DirectML', ok: true, error: '' }]);
    assert.equal(rep.timing.profilingEnabled, true);
    assert.equal(rep.timing.validForPerformance, false);
    assert.equal(rep.profile.enabled, true);
    assert.equal(rep.profile.rawFileWritten, true);
    assert.equal(rep.profile.rawFileInsideOutputDir, true);
    assert(rep.profile.rawFileBytes > 0, 'raw profile bytes');
    assert.equal(rep.profile.parseOk, true, `parseError ${rep.profile.parseError}`);
    assert(rep.profile.eventCount > 0 && rep.profile.nodeEventCount >= 2, 'profile events');
    assert(rep.profile.totalNodes > 0 && rep.profile.dmlNodes > 0, 'profile nodes');
    assert(rep.profile.dmlNodeRatio >= 0.8, `dmlNodeRatio ${rep.profile.dmlNodeRatio}`);
    assert.equal(rep.profile.nodePlacementGate.threshold, 0.8);
    assert.equal(rep.profile.nodePlacementGate.status, 'passed');
    assert.equal(new Set(rep.profile.nodes.map((n) => n.name)).size, rep.profile.nodes.length,
      'unique node keys');
    assert.equal(rep.profile.literalComputeOpNodes, rep.profile.computeNodes, 'observable compute alias');
    assert.equal(rep.profile.fusedCoreOpsUnobservable, rep.profile.fusedNodes > 0);
    if (rep.profile.computeNodes > 0) {
      assert(rep.profile.dmlComputeRatio >= 0.9, `dmlComputeRatio ${rep.profile.dmlComputeRatio}`);
      assert.equal(rep.profile.computePlacementGate.threshold, 0.9);
      assert.equal(rep.profile.computePlacementGate.status, 'passed');
    } else {
      assert(rep.profile.fusedNodes > 0, 'no observable compute nodes without fused evidence');
      assert.equal(rep.profile.computeObservation, 'unknown_fused');
      assert.equal(rep.profile.fusedCorePlacement, 'unknown');
      assert.equal(rep.profile.dmlComputeRatio, null);
      assert.equal(rep.profile.computePlacementGate.threshold, 0.9);
      assert.equal(rep.profile.computePlacementGate.status, 'unknown_fused');
    }
    assert(rep.profile.dmlNodeEvents > 0, 'dml node events');
    assert(rep.profile.dmlNodeDurUs > 0, 'dml node duration');
    assert(rep.profile.callRunSyncSumMs > 0, 'profile call runSync sum');
    assert(rep.profile.callRunSyncSumMs + 0.5 >= rep.profile.dmlNodeDurMs, 'async profile undercount');
    assert.equal(rep.profile.dmlExecutionObserved, true, 'dml execution observed');
    assert((rep.profile.providerCounts.DmlExecutionProvider ?? 0) >= 1, 'dml provider counts');
    assert.equal(rep.profile.mixedProviderNodes.length, 0, 'mixed nodes');
    assert(rep.profile.nodes.length === rep.profile.totalNodes, 'node list count');
    assert(rep.profile.nodes.some((n) => n.provider.includes('Dml')), 'dml provider evidence');
    const profFiles = readdirSync(join(run.dir, 'profile')).filter((x) => x.endsWith('.json'));
    assert(profFiles.length >= 1, 'raw profile file in profile dir');
    if (cpu0101) {
      for (const imageId of [0, 1]) compareOutputs(cpu0101, cpu0101.report, run, rep, imageId);
    }
  });

  await record('profile_cpu_0', () => {
    const run = runProbe(ctx, 'profile_cpu_0', { order: '0', ep: 'cpu', mode: 'profile' });
    checkSuccessRun(run, ctx, { order: '0', ep: 'cpu', mode: 'profile', allowFallback: false });
    const rep = run.report;
    assert.equal(rep.session.provider, 'CPU');
    assert.deepEqual(rep.session.sessionCreates, [{ provider: 'CPU', ok: true, error: '' }]);
    assert.equal(rep.timing.profilingEnabled, true);
    assert.equal(rep.timing.validForPerformance, false);
    assert.equal(rep.profile.enabled, true);
    assert.equal(rep.profile.parseOk, true, `parseError ${rep.profile.parseError}`);
    assert(rep.profile.totalNodes > 0 && rep.profile.cpuNodes > 0, 'cpu nodes');
    assert.equal(rep.profile.dmlNodes, 0, 'cpu profile dml nodes');
    assert(rep.profile.literalComputeOpNodes > 0, 'cpu literal compute nodes');
    assert.equal(rep.profile.computeNodes, rep.profile.literalComputeOpNodes, 'cpu compute count');
    assert.equal(rep.profile.computeObservation, 'observable');
    assert.equal(rep.profile.dmlComputeRatio, 0);
    assert.equal(rep.profile.nodePlacementGate.status, 'not_applicable');
    assert.equal(rep.profile.computePlacementGate.status, 'not_applicable');
    assert(rep.profile.nodeEventCount >= rep.profile.totalNodes, 'cpu node events');
    assert.equal(rep.profile.dmlExecutionObserved, false, 'cpu profile dml execution');
    assert((rep.profile.providerCounts.CPUExecutionProvider ?? 0) > 0, 'cpu provider counts');
    assert(readdirSync(join(run.dir, 'profile')).some((x) => x.endsWith('.json')), 'cpu raw profile');
  });

  await record('strict_dml_01', () => {
    const run = runProbe(ctx, 'strict_dml_01', { order: '01', ep: 'dml', mode: 'strict' });
    checkSuccessRun(run, ctx, { order: '01', ep: 'dml', mode: 'strict', allowFallback: false });
    const rep = run.report;
    assert.equal(rep.session.provider, 'DirectML');
    assert.deepEqual(rep.session.sessionCreates, [{ provider: 'DirectML', ok: true, error: '' }]);
    assert.equal(rep.session.allowFallback, false);
    assert.equal(rep.session.strict.armed, true);
    assert.equal(rep.session.strict.configSetAttempted, true);
    assert.equal(rep.session.strict.configSetOk, true);
    assert.equal(rep.session.strict.configReadbackAttempted, true);
    assert.equal(rep.session.strict.configReadbackOk, true);
    assert.equal(rep.session.strict.configReadback, '1');
    assert.equal(rep.session.strict.nodeCpuFallbackDisabled, true);
    assert.equal(rep.profile.enabled, true);
    assert.equal(rep.profile.parseOk, true, `parseError ${rep.profile.parseError}`);
    assert.equal(rep.profile.cpuNodes, 0, `strict cpu nodes ${rep.profile.cpuNodes}`);
    assert.equal(rep.profile.otherNodes, 0, `strict other nodes ${rep.profile.otherNodes}`);
    assert.equal(rep.profile.dmlNodes, rep.profile.totalNodes, 'strict all dml nodes');
    assert(rep.profile.dmlNodes > 0, 'strict dml nodes');
    assert(rep.profile.dmlNodeRatio >= 0.8, `strict dmlNodeRatio ${rep.profile.dmlNodeRatio}`);
    assert.equal(rep.profile.nodePlacementGate.status, 'passed');
    if (rep.profile.computeNodes > 0) {
      assert.equal(rep.profile.computePlacementGate.status, 'passed');
    } else {
      assert(rep.profile.fusedNodes > 0, 'strict no observable compute nodes without fused evidence');
      assert.equal(rep.profile.computePlacementGate.status, 'unknown_fused');
      assert.equal(rep.profile.fusedCorePlacement, 'unknown');
    }
    if (cpu0101) {
      for (const imageId of [0, 1]) compareOutputs(cpu0101, cpu0101.report, run, rep, imageId);
    }
  });

  await record('invalid_dml_device15_01', () => {
    const run = runProbe(ctx, 'invalid_dml_device15_01', { order: '01', ep: 'dml', mode: 'invalid' });
    checkSuccessRun(run, ctx, { order: '01', ep: 'dml', mode: 'invalid', allowFallback: true });
    const rep = run.report;
    assert.equal(rep.session.allowFallback, true);
    assert.equal(rep.session.requestedDeviceId, 15);
    assert.equal(rep.session.deviceDefault, false);
    assert.equal(rep.session.provider, 'CPU');
    assert.deepEqual(rep.session.sessionCreates, [{ provider: 'CPU', ok: true, error: '' }]);
    assert.equal(rep.session.sessionFallbackOccurred, true);
    assert.equal(rep.session.autoCpuSelected, false);
    assert.equal(rep.session.dmlOptions.disableMemPattern.called, true);
    assert.equal(rep.session.dmlOptions.executionSequential.called, true);
    assert.equal(rep.session.dmlOptions.appendDml.called, true);
    assert.equal(rep.session.dmlOptions.appendDml.ok, false);
    assert.equal(rep.session.dmlOptions.appendDml.error, 'option call failed');
    assert.equal(rep.session.providerAttempts.length, 1);
    assert.equal(rep.session.providerAttempts[0].name, 'dml');
    assert.equal(rep.session.providerAttempts[0].ok, false);
    assert.equal(rep.session.providerAttempts[0].detail, 'provider append failed');
    assert.equal(rep.session.status, 'ready (CPU)');
    assert.equal(rep.timing.profilingEnabled, false);
    assert.equal(rep.timing.validForPerformance, true);
    assert.equal(rep.profile.enabled, false);
    if (cpu0101) {
      for (const imageId of [0, 1]) compareOutputs(cpu0101, cpu0101.report, run, rep, imageId, { exact: true });
    }
  });

  await record('invalid_dml_space_raw_ort_error_redaction', () => {
    const run = runProbe(ctx, 'invalid_dml_space_raw_ort_error_redaction', {
      order: '0', ep: 'dml', mode: 'invalid', ort: sensitiveOrtDir,
    });
    checkSuccessRun(run, ctx, { order: '0', ep: 'dml', mode: 'invalid', allowFallback: true });
    const rep = run.report;
    assert.equal(rep.session.provider, 'CPU');
    assert.equal(rep.session.requestedDeviceId, 15);
    assert.equal(rep.session.sessionFallbackOccurred, true);
    assert.equal(rep.session.dmlOptions.appendDml.called, true);
    assert.equal(rep.session.dmlOptions.appendDml.ok, false);
    assert.equal(rep.session.dmlOptions.appendDml.error, 'option call failed');
    assert.equal(rep.session.providerAttempts.length, 1);
    assert.equal(rep.session.providerAttempts[0].detail, 'provider append failed');
    assert.equal(rep.session.status, 'ready (CPU)');
    assert.deepEqual(rep.session.sessionCreates, [{ provider: 'CPU', ok: true, error: '' }]);
    assert.equal(rep.runtime.loadedFromOrtDir, true);
    assert.equal(rep.runtime.ortModuleVerified, true);
    if (cpu0101) compareOutputs(cpu0101, cpu0101.report, run, rep, 0, { exact: true });
  });

  // Preflight / CLI negatives.
  await record('neg_cli_arg_count', () => {
    const res = spawnSync(ctx.probe, ['only', 'two'], {
      cwd: out, env: cleanEnv(), encoding: 'utf8', timeout: 30_000, windowsHide: true,
    });
    assert.equal(res.status, 2, `status ${res.status}`);
    assert.equal(res.stdout.trim(), '', 'stdout');
    assert(res.stderr.includes('usage:'), 'usage');
    scanPrivate(res.stdout, ctx, 'neg_cli_arg_count:stdout');
    scanPrivate(res.stderr, ctx, 'neg_cli_arg_count:stderr');
  });
  for (const [name, opts, errFrag] of [
    ['neg_order_digit8', { order: '08', ep: 'cpu', mode: 'measure' }, 'ORDER'],
    ['neg_order_empty', { order: '', ep: 'cpu', mode: 'measure' }, 'ORDER'],
    ['neg_ep_cuda', { order: '0', ep: 'cuda', mode: 'measure' }, 'EP'],
    ['neg_mode_bogus', { order: '0', ep: 'cpu', mode: 'bench' }, 'MODE'],
    ['neg_invalid_requires_dml', { order: '0', ep: 'cpu', mode: 'invalid' }, 'EP=dml'],
    ['neg_strict_requires_dml', { order: '0', ep: 'cpu', mode: 'strict' }, 'EP=dml'],
    ['neg_bad_sidecar_width', { order: '5', ep: 'cpu', mode: 'measure', inputs: join(negInputs, 'bad-sidecar-width') }, 'N.txt width'],
    ['neg_bad_sidecar_encoded', { order: '5', ep: 'cpu', mode: 'measure', inputs: join(negInputs, 'bad-sidecar-encoded') }, 'encoded'],
    ['neg_bad_sidecar_extra', { order: '5', ep: 'cpu', mode: 'measure', inputs: join(negInputs, 'bad-sidecar-extra') }, 'N.txt'],
    ['neg_wrong_file_size', { order: '5', ep: 'cpu', mode: 'measure', inputs: join(negInputs, 'shortsize') }, 'size'],
    ['neg_nonfinite', { order: '5', ep: 'cpu', mode: 'measure', inputs: join(negInputs, 'nonfinite') }, 'non-finite'],
    ['neg_missing_input', { order: '5', ep: 'cpu', mode: 'measure', inputs: join(negInputs, 'missing') }, 'missing'],
    ['neg_missing_model', { order: '0', ep: 'cpu', mode: 'measure', model: join(badModel, 'missing-isnet.onnx') }, 'model'],
    ['neg_lfs_pointer_model', { order: '0', ep: 'cpu', mode: 'measure', model: join(badModel, 'isnet-pointer.onnx') }, 'LFS'],
    ['neg_missing_ort_dll', { order: '0', ep: 'cpu', mode: 'measure', ort: join(out, 'bad-ort') }, 'onnxruntime.dll'],
    ['neg_env_threads_set', { order: '0', ep: 'cpu', mode: 'measure', env: { CLEARROLL_ORT_THREADS: '12' } }, 'thread'],
    ['neg_env_cache_set', { order: '0', ep: 'cpu', mode: 'measure', env: { CLEARROLL_RETOUCH_CACHE_DIR: 'x' } }, 'CLEARROLL_RETOUCH_CACHE_DIR'],
    ['neg_sensitive_space_input_preflight', { order: '5', ep: 'cpu', mode: 'measure', inputs: sensitiveInputDir }, 'missing'],
  ]) {
    await record(name, () => {
      const run = runProbe(ctx, name, opts);
      checkFailurePreflight(run, ctx, { expectError: errFrag });
    });
  }
  await record('neg_output_not_empty', () => {
    const dir = join(ctx.runs, 'neg_output_not_empty');
    mkdirSync(dir);
    writeFileSync(join(dir, 'keep.txt'), 'sentinel');
    const res = spawnSync(ctx.probe, [ctx.ort, ctx.model, ctx.inputs, dir, '0', 'cpu', 'measure'], {
      cwd: ctx.out, env: cleanEnv(), encoding: 'utf8', timeout: 30_000, windowsHide: true,
    });
    assert.equal(res.status, 2, `status ${res.status}`);
    assert.equal(readFileSync(join(dir, 'keep.txt'), 'utf8'), 'sentinel', 'sentinel overwritten');
    assert(!existsSync(join(dir, 'report.json')), 'wrote report into non-empty dir');
    scanPrivate(res.stdout + res.stderr, ctx, 'neg_output_not_empty');
  });
  await record('neg_output_missing', () => {
    const dir = join(ctx.runs, 'neg_output_missing');
    const res = spawnSync(ctx.probe, [ctx.ort, ctx.model, ctx.inputs, dir, '0', 'cpu', 'measure'], {
      cwd: ctx.out, env: cleanEnv(), encoding: 'utf8', timeout: 30_000, windowsHide: true,
    });
    assert.equal(res.status, 2, `status ${res.status}`);
    assert(!existsSync(dir), 'probe created missing output dir');
    scanPrivate(res.stdout + res.stderr, ctx, 'neg_output_missing');
  });

  const failed = results.filter(([, ok]) => !ok);
  console.log(`summary: ${results.length - failed.length}/${results.length} passed; out=${out}`);
  if (failed.length) {
    console.error('failed cases: ' + failed.map(([n]) => n).join(', '));
    process.exit(1);
  }
  process.exit(0);
}

main().catch((e) => {
  console.error('selftest fatal: ' + (e?.stack ?? e));
  process.exit(1);
});
