// Comprehensive positive, boundary, and 60-mutation discrimination test suite
// for the CR-65F-ISNET-80D7 independent acceptance oracle.

import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';

import {
  MODEL_EDGE,
  THRESHOLDS,
  WORKING_LONG_EDGE,
  chamferDistance,
  compareByteMasks,
  compareFloatArrays,
  ellipseMaskSdf,
  makeSyntheticProbability,
  maskFromProbability,
  normalizeProbability,
  preprocessToSquareInput,
  srgbEncode,
} from './pipeline_truth.mjs';
import {
  PEAK_WORKING_SET_BUDGET_BYTES,
  PINNED_ORT_API_VERSION,
  PINNED_ORT_VERSION,
  PROCESS_TIMEOUT_MS,
  detectLongStalls,
  loadRunOutputsFromDir,
  nearestRankPercentile,
  verifyAbaRollback,
  verifyCheckModeReport,
  verifyCrossArmParity,
  verifyRun,
} from './run_oracle.mjs';
import {
  BATCH_TIMEOUT_MS,
  BOOTSTRAP_ITERATIONS,
  BOOTSTRAP_SEED,
  DISK_BUDGET_BYTES,
  EXPECTED_AB_SCHEDULE,
  orderStratifiedMedianBootstrap,
  verifyBatch,
} from './stats_oracle.mjs';

const PINNED_MODEL_SHA = createHash('sha256').update('pinned-isnet-general-use-onnx').digest('hex');
const PINNED_DLL_SHA = createHash('sha256').update('pinned-ort-1.24.4-dll').digest('hex');
const PINS = Object.freeze({
  modelSha256: PINNED_MODEL_SHA,
  ortDllSha256: PINNED_DLL_SHA,
});

// Precompute full-resolution 1024x1024 -> 384x384 synthetic fixtures once so all 60+ tests stay fast & exact.
const PROB_0 = makeSyntheticProbability(0, MODEL_EDGE);
const PROB_1 = makeSyntheticProbability(1, MODEL_EDGE);
const TRUTH_0 = maskFromProbability(PROB_0, MODEL_EDGE, MODEL_EDGE, WORKING_LONG_EDGE, WORKING_LONG_EDGE);
const TRUTH_1 = maskFromProbability(PROB_1, MODEL_EDGE, MODEL_EDGE, WORKING_LONG_EDGE, WORKING_LONG_EDGE);
const ELLIPSE_384 = ellipseMaskSdf(WORKING_LONG_EDGE, WORKING_LONG_EDGE);

function cloneFrame(imageId) {
  const prob = imageId === 0 ? PROB_0 : PROB_1;
  const truth = imageId === 0 ? TRUTH_0 : TRUTH_1;
  return {
    prob: new Float32Array(prob),
    mask: new Uint8Array(truth.smoothedThresholdMask),
    sdf: new Float32Array(truth.sdf),
  };
}

function makeOutputsForOrder(order) {
  return [...order].map((ch, idx) => ({
    position: idx + 1,
    ...cloneFrame(Number(ch)),
  }));
}

function makeValidRunReport({
  arm = 'A',
  mode = 'measure',
  order = '010101010101',
  hardwareConcurrency = 24,
  inheritedEnv = {},
  childEnv = null,
  effectiveIntraThreads = null,
  sessionOpenMs = 320.0,
  runMsBase = 420.0,
  firstRunBoostMs = 80.0,
  preprocessMs = 18.0,
  postprocessMs = 12.0,
  peakWorkingSetBytes = 900 * 1024 * 1024,
  startedAtMs = 1000,
  customCalls = null,
} = {}) {
  const env =
    childEnv ??
    (arm === 'B'
      ? { CLEARROLL_ORT_THREADS: '12' }
      : arm === 'A24'
        ? { CLEARROLL_ORT_THREADS: '24' }
        : {});
  const effThreads =
    effectiveIntraThreads ??
    (arm === 'B' ? 12 : arm === 'A24' ? 24 : hardwareConcurrency);

  const calls =
    customCalls ??
    [...order].map((ch, i) => {
      const pos = i + 1;
      const runMs = runMsBase + (pos === 1 ? firstRunBoostMs : (pos % 2) * 3.0);
      const fullCallMs = preprocessMs + runMs + postprocessMs + 1.5;
      return {
        position: pos,
        imageId: Number(ch),
        runSucceeded: true,
        provider: 'CPU',
        cacheHit: false,
        ellipseSubstituted: false,
        rawShape: [1, 1, MODEL_EDGE, MODEL_EDGE],
        rawMin: -4.2,
        rawMax: 5.8,
        preprocessMs,
        runMs,
        postprocessMs,
        fullCallMs,
        load: { cpuPct: 42.0 },
      };
    });

  const sumFull = calls.reduce((acc, c) => acc + c.fullCallMs, 0);
  const primaryMs = sessionOpenMs + sumFull;
  const p95FullCallMs = nearestRankPercentile(
    calls.map((c) => c.fullCallMs),
    95,
  );

  return {
    schema: 1,
    arm,
    mode,
    order,
    exitCode: 0,
    timeoutTriggered: false,
    startedAtMs,
    hardwareConcurrency,
    inheritedEnv,
    env,
    configOverride: false,
    effectiveIntraThreads: effThreads,
    runtime: {
      ortVersion: PINNED_ORT_VERSION,
      ortApiVersion: PINNED_ORT_API_VERSION,
      ortDllSha256: PINNED_DLL_SHA,
    },
    model: {
      name: 'isnet-general-use.onnx',
      sha256: PINNED_MODEL_SHA,
      bytes: 176_000_000,
      isLfsPointer: false,
    },
    build: {
      arch: 'x64',
      compiler: 'g++ 16.2.0',
      flags: ['-O2', '-DNDEBUG'],
    },
    execution: {
      epRequest: 'cpu',
      allowFallback: false,
      provider: 'CPU',
      fallbackUsed: false,
      vramBytes: 0,
      freshSessionPerProcess: true,
    },
    setters: {
      intraOp: { called: true, ok: true, value: effThreads, error: '' },
      interOp: { called: true, ok: true, value: 1, error: '' },
      graphOpt: { called: true, ok: true, level: 'ORT_ENABLE_BASIC', error: '' },
    },
    diskCacheEnabled: false,
    maskCacheEnabled: false,
    cacheHits: 0,
    actualRunSuccesses: calls.length,
    ellipseSubstitutions: 0,
    droppedCalls: 0,
    timing: {
      sessionOpenMs,
      primaryMs,
      outerWallMs: primaryMs + 185.0,
      p95FullCallMs,
    },
    peakWorkingSetBytes,
    calls,
  };
}

function makeValidCheckReport() {
  return {
    mode: 'check',
    separateProcess: true,
    cases: {
      missing_model: { rejected: true, error: 'ONNX model not found', fallbackUsed: false },
      corrupt_or_lfs_model: { rejected: true, error: 'model is LFS pointer / invalid protobuf', fallbackUsed: false },
      wrong_ort_or_api: { rejected: true, error: 'onnxruntime API version mismatch', fallbackUsed: false },
      bad_input_shape: { rejected: true, error: 'input tensor shape mismatch', fallbackUsed: false },
      nonfinite_input: { rejected: true, error: 'non-finite input tensor rejected', fallbackUsed: false },
      thread_setter_check: { rejected: true, error: 'invalid thread count rejected by setter check', fallbackUsed: false },
    },
    recovery: {
      triggerCaseRejected: true,
      subsequentValidSucceeded: true,
      provider: 'CPU',
      fallbackUsed: false,
      imageId: 0,
      outputs: cloneFrame(0),
    },
  };
}

function makeValidBatch({
  aThreads = 24,
  speedupPctByPair = null,
  p95Scale = 0.96,
  wsScale = 0.98,
  includeSupplement = false,
  includeReportedSummary = false,
} = {}) {
  const defaultPcts = [-9.2, -8.5, -8.9, -9.4, -8.7, -9.1, -8.3, -9.6, -8.8, -9.0, -8.6, -9.3];
  const pcts = speedupPctByPair ?? defaultPcts;

  const makePairs = (armAName, armAThreads, baseStartOffset = 0) =>
    EXPECTED_AB_SCHEDULE.map((sched, i) => {
      const orderStr = sched.start === 0 ? '010101010101' : '101010101010';
      const factor = 1 + pcts[i] / 100.0;
      const aRunBase = 420.0 + (i % 3) * 4.0;
      const bRunBase = aRunBase * factor;
      const aSession = 320.0;
      const bSession = aSession * factor;
      const aFirstBoost = 80.0;
      // Scale first-call boost so p95 (= max call = call 1) follows p95Scale.
      const aCall1 = 18 + aRunBase + aFirstBoost + 12 + 1.5;
      const targetBCall1 = aCall1 * p95Scale;
      const bFirstBoost = Math.max(1.0, targetBCall1 - (18 + bRunBase + 12 + 1.5));

      const tFirst = 10_000 + baseStartOffset + i * 20_000;
      const tSecond = tFirst + 8_000;
      const aStart = sched.order === 'AB' ? tFirst : tSecond;
      const bStart = sched.order === 'AB' ? tSecond : tFirst;
      const aWs = 900 * 1024 * 1024 + i * 1024 * 1024;
      const bWs = Math.round(aWs * wsScale);

      return {
        pairIndex: sched.pairIndex,
        kind: armAName === 'A24' ? 'A24B' : 'AB',
        order: sched.order,
        start: sched.start,
        armA: makeValidRunReport({
          arm: armAName,
          order: orderStr,
          hardwareConcurrency: armAThreads,
          effectiveIntraThreads: armAThreads,
          sessionOpenMs: aSession,
          runMsBase: aRunBase,
          firstRunBoostMs: aFirstBoost,
          peakWorkingSetBytes: aWs,
          startedAtMs: aStart,
        }),
        armB: makeValidRunReport({
          arm: 'B',
          order: orderStr,
          hardwareConcurrency: armAThreads,
          effectiveIntraThreads: 12,
          sessionOpenMs: bSession,
          runMsBase: bRunBase,
          firstRunBoostMs: bFirstBoost,
          peakWorkingSetBytes: bWs,
          startedAtMs: bStart,
        }),
      };
    });

  const aaPairs = [0, 1].map((start) => {
    const orderStr = start === 0 ? '010101010101' : '101010101010';
    return {
      start,
      armA1: makeValidRunReport({ arm: 'A', order: orderStr, hardwareConcurrency: aThreads, effectiveIntraThreads: aThreads }),
      armA2: makeValidRunReport({ arm: 'A', order: orderStr, hardwareConcurrency: aThreads, effectiveIntraThreads: aThreads, runMsBase: 421.5 }),
    };
  });

  const batch = {
    pins: PINS,
    exploratorySingleDevice: true,
    authorizesDefaultChange: false,
    batchStatus: {
      competingHeavyJob: false,
      acPowerLost: false,
      batchInvalidated: false,
      hardFailures: 0,
      timeouts: 0,
      correctnessFailures: 0,
      recoveryFailures: 0,
      droppedPairs: 0,
      batchElapsedMs: 180_000,
      diskUsedBytes: 256 * 1024 * 1024,
    },
    preflight: {
      checkPassed: true,
      referenceParityPassed: true,
      abaRollbackPassed: true,
    },
    aaPairs,
    abPairs: makePairs('A', aThreads, 0),
  };

  if (includeSupplement) {
    batch.supplement24vs12 = makePairs('A24', 24, 500_000);
  }

  if (includeReportedSummary) {
    const clean = verifyBatch(batch);
    batch.reportedSummary = {
      bootstrapSeed: BOOTSTRAP_SEED,
      bootstrapIterations: BOOTSTRAP_ITERATIONS,
      primary: {
        medianPct: clean.primary.medianPct,
        medianAB: clean.primary.medianAB,
        medianBA: clean.primary.medianBA,
        ci95: { lower: clean.primary.ci95.lower, upper: clean.primary.ci95.upper },
      },
      p95FullCall: {
        ci95: { lower: clean.p95FullCall.ci95.lower, upper: clean.p95FullCall.ci95.upper },
      },
      peakWorkingSet: {
        ci95: { lower: clean.peakWorkingSet.ci95.lower, upper: clean.peakWorkingSet.ci95.upper },
      },
    };
  }

  return batch;
}

// ============================================================================
// PART 1: Pipeline Truth & Boundary Unit Tests
// ============================================================================

test('Pipeline truth: srgbEncode exact piecewise boundaries', () => {
  assert.equal(srgbEncode(-0.25), 0);
  assert.equal(srgbEncode(0), 0);
  assert.equal(srgbEncode(Number.NaN), 0);
  assert.equal(srgbEncode(1), 1);
  assert.equal(srgbEncode(2.5), 1);
  assert.ok(Math.abs(srgbEncode(0.0031308) - 12.92 * 0.0031308) < 1e-6);
  const above = srgbEncode(0.5);
  assert.ok(Math.abs(above - (1.055 * Math.pow(0.5, 1 / 2.4) - 0.055)) < 1e-6);
});

test('Pipeline truth: preprocessToSquareInput layout, sRGB, norm, and non-square resize', () => {
  const rgb = new Float32Array(64 * 64 * 3);
  for (let i = 0; i < 64 * 64; i += 1) {
    rgb[i * 3 + 0] = 0.0;
    rgb[i * 3 + 1] = 0.21404114; // ~0.5 sRGB
    rgb[i * 3 + 2] = 1.0;
  }
  const nchw = preprocessToSquareInput(rgb, 64, 64, { edge: 64, encodedSrgb: false });
  assert.equal(nchw.length, 3 * 64 * 64);
  assert.equal(nchw[0], -0.5); // R=0 -> sRGB 0 -> -0.5
  assert.ok(Math.abs(nchw[64 * 64]) < 1e-3); // G -> ~0.5 sRGB -> ~0.0
  assert.equal(nchw[2 * 64 * 64], 0.5); // B=1 -> sRGB 1 -> +0.5

  // Rejects non-finite linear RGB.
  rgb[3] = Number.NaN;
  assert.throws(() => preprocessToSquareInput(rgb, 64, 64, { edge: 64 }), /non-finite/);
});

test('Pipeline truth: normalizeProbability minmax, degenerate span, shape & non-finite', () => {
  const raw = new Float32Array(64 * 64);
  for (let i = 0; i < raw.length; i += 1) raw[i] = i < 2048 ? -2.0 : 6.0;
  const norm = normalizeProbability(raw, { edge: 64, dims: [1, 1, 64, 64] });
  assert.equal(norm.degenerate, false);
  assert.equal(norm.probability[0], 0);
  assert.equal(norm.probability[4095], 1);

  // Constant raw -> degenerate all zeros.
  const flat = new Float32Array(64 * 64).fill(3.5);
  const flatNorm = normalizeProbability(flat, { edge: 64, dims: [1, 1, 64, 64] });
  assert.equal(flatNorm.degenerate, true);
  assert.equal(flatNorm.probability[0], 0);

  // Wrong shape rejected.
  assert.throws(
    () => normalizeProbability(raw, { edge: 64, dims: [1, 2, 64, 64] }),
    /unexpected raw tensor shape/,
  );
  // Non-finite rejected.
  raw[10] = Number.POSITIVE_INFINITY;
  assert.throws(() => normalizeProbability(raw, { edge: 64 }), /non-finite/);
});

test('Pipeline truth: maskFromProbability boundaries (15 vs 16 px, 0.1%, 95%, 2% open skip, 15% secondary, holes, chamfer)', () => {
  // 1) Small grid 64x64: 3x5=15 px -> area < 16 triggers ellipse fallback; 4x4=16 px -> valid!
  // Note: rawArea/4096 = 16/4096 = 0.003906 >= 0.001 and < 0.02 (skips morph open).
  const makeBox = (w, h, bx, by, bw, bh) => {
    const p = new Float32Array(w * h);
    for (let y = by; y < by + bh; y += 1) {
      for (let x = bx; x < bx + bw; x += 1) p[y * w + x] = 1.0;
    }
    return p;
  };
  // Use 1:1 grid (pw=mw=64) with crisp block; note 3x3 box smooth keeps pixels with >=5/9 neighbours >=0.5.
  // A 4x4 block of 1.0 has interior 2x2=4 pixels with 9/9, edges with 6/9, corners with 4/9 (<0.5).
  // So after 3x3 smooth, 4x4 -> 12 px (<16), 5x5 -> 21 px (>=16)!
  const small12 = maskFromProbability(makeBox(64, 64, 20, 20, 4, 4), 64, 64, 64, 64);
  assert.equal(small12.opened, false);
  assert.equal(small12.ellipseSubstituted, true);
  assert.equal(small12.ellipseReason, 'area_out_of_bounds');

  const small21 = maskFromProbability(makeBox(64, 64, 20, 20, 5, 5), 64, 64, 64, 64);
  assert.equal(small21.opened, false);
  assert.equal(small21.ellipseSubstituted, false);
  assert.ok(small21.area >= 16);

  // 2) Area > 95% triggers ellipse fallback.
  const almostAll = new Float32Array(64 * 64).fill(1.0);
  for (let y = 0; y < 4; y += 1) for (let x = 0; x < 4; x += 1) almostAll[y * 64 + x] = 0.0;
  const over95 = maskFromProbability(almostAll, 64, 64, 64, 64);
  assert.equal(over95.ellipseSubstituted, true);
  assert.equal(over95.ellipseReason, 'area_out_of_bounds');

  // 3) 0.1% lower bound on 384x384 (n = 147,456 -> 0.001 * n = 147.456 -> 147 fails, >=148 passes).
  // 12x12 = 144 (after smooth corners drop -> 140 < 148 -> ellipse); 13x13 = 169 (after smooth -> 165 >= 148 -> valid).
  const sub01 = maskFromProbability(makeBox(384, 384, 100, 100, 12, 12), 384, 384, 384, 384);
  assert.equal(sub01.ellipseSubstituted, true);
  const above01 = maskFromProbability(makeBox(384, 384, 100, 100, 13, 13), 384, 384, 384, 384);
  assert.equal(above01.ellipseSubstituted, false);
  assert.equal(above01.opened, false); // 165 / 147456 < 0.02

  // 4) Secondary component >= 15% kept vs tiny wisp < 15% dropped, plus enclosed hole filled.
  const multi = new Float32Array(128 * 128);
  // Primary 40x40 block (area ~1600) with a 6x6 enclosed hole inside.
  for (let y = 20; y < 60; y += 1) {
    for (let x = 15; x < 55; x += 1) {
      const inHole = y >= 37 && y < 43 && x >= 32 && x < 38;
      multi[y * 128 + x] = inHole ? 0.0 : 1.0;
    }
  }
  // Secondary 20x20 block (~400 px >= 15% of 1600 = 240) -> MUST BE KEPT.
  for (let y = 80; y < 100; y += 1) for (let x = 80; x < 100; x += 1) multi[y * 128 + x] = 1.0;
  // Tiny 5x5 wisp (~21 px < 240) -> MUST BE DROPPED.
  for (let y = 10; y < 15; y += 1) for (let x = 100; x < 105; x += 1) multi[y * 128 + x] = 1.0;

  const multiRes = maskFromProbability(multi, 128, 128, 128, 128);
  assert.equal(multiRes.ellipseSubstituted, false);
  assert.equal(multiRes.keptComponentCount, 2);
  assert.equal(multiRes.cleanedMask[40 * 128 + 35], 1, 'enclosed hole must be filled');
  assert.equal(multiRes.cleanedMask[90 * 128 + 90], 1, 'secondary >=15% subject must survive');
  assert.equal(multiRes.cleanedMask[12 * 128 + 102], 0, 'tiny wisp <15% must be dropped');

  // 5) Exact 3-4 Chamfer distance check on 5x5 grid with centre pixel 0.
  const dist = new Float32Array(25).fill(1e20);
  dist[12] = 0; // (2,2)
  chamferDistance(dist, 5, 5);
  assert.equal(dist[12], 0);
  assert.equal(dist[11], 1); // orthogonal = 3/3
  assert.equal(dist[6], Math.fround(4 / 3)); // diagonal = 4/3
  assert.equal(dist[0], Math.fround(8 / 3)); // two diagonals = 8/3
});

// ============================================================================
// PART 2: Positive End-to-End & Boundary Pass Cases (P01-P05)
// ============================================================================

test('P01: Full-resolution valid A & B runs, cross-arm parity, check/recovery, A-B-A rollback, and disk roundtrip', () => {
  const order = '010101010101';
  const outsA = makeOutputsForOrder(order);
  const outsB = makeOutputsForOrder(order);
  const repA = makeValidRunReport({ arm: 'A', order });
  const repB = makeValidRunReport({ arm: 'B', order, runMsBase: 380.0 });

  const resA = verifyRun(repA, outsA, { pins: PINS, expectedArm: 'A', expectedOrder: order });
  assert.equal(resA.ok, true, resA.errors.join('; '));
  const resB = verifyRun(repB, outsB, { pins: PINS, expectedArm: 'B', expectedOrder: order });
  assert.equal(resB.ok, true, resB.errors.join('; '));

  const parity = verifyCrossArmParity(resA.summary.representatives, resB.summary.representatives);
  assert.equal(parity.ok, true, parity.errors.join('; '));

  const checkRes = verifyCheckModeReport(makeValidCheckReport(), resA.summary.representatives);
  assert.equal(checkRes.ok, true, checkRes.errors.join('; '));

  const resA2 = verifyRun(makeValidRunReport({ arm: 'A', order }), makeOutputsForOrder(order), {
    pins: PINS,
    expectedArm: 'A',
    expectedOrder: order,
  });
  const aba = verifyAbaRollback(resA, resB, resA2);
  assert.equal(aba.ok, true, aba.errors.join('; '));

  // Disk binary roundtrip check on a minimal 2-call reference run.
  const dir = mkdtempSync(join(tmpdir(), 'cr65f-oracle-'));
  try {
    const refOrder = '01';
    const refOuts = makeOutputsForOrder(refOrder);
    for (const f of refOuts) {
      writeFileSync(join(dir, `${f.position}.prob`), Buffer.from(f.prob.buffer));
      writeFileSync(join(dir, `${f.position}.mask`), Buffer.from(f.mask.buffer));
      writeFileSync(join(dir, `${f.position}.sdf`), Buffer.from(f.sdf.buffer));
    }
    const loaded = loadRunOutputsFromDir(dir, 2);
    const refRes = verifyRun(
      makeValidRunReport({ arm: 'A', mode: 'reference', order: refOrder }),
      loaded,
      { pins: PINS, expectedArm: 'A', expectedMode: 'reference', expectedOrder: refOrder },
    );
    assert.equal(refRes.ok, true, refRes.errors.join('; '));
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('P01b: Complete 12-pair A/B batch with clear speedup passes as VALID_EXPLORATORY_SIGNAL', () => {
  const batch = makeValidBatch({ includeReportedSummary: true });
  const res = verifyBatch(batch);
  assert.equal(res.ok, true, res.errors.join('; '));
  assert.equal(res.verdict, 'VALID_EXPLORATORY_SIGNAL');
  assert.equal(res.decisions.primarySignal, true);
  assert.equal(res.decisions.guardsPass, true);
  assert.equal(res.exploratorySingleDevice, true);
  assert.equal(res.authorizesDefaultChange, false);
});

test('P02: Complete valid batch with modest -3% speedup is VALID_NO_SIGNAL (not hard fail)', () => {
  const batch = makeValidBatch({
    speedupPctByPair: [-3.2, -2.8, -3.5, -2.9, -3.1, -3.4, -2.7, -3.3, -3.0, -2.6, -3.1, -2.9],
  });
  const res = verifyBatch(batch);
  assert.equal(res.ok, true, res.errors.join('; '));
  assert.equal(res.verdict, 'VALID_NO_SIGNAL');
  assert.equal(res.decisions.primarySignal, false);
  assert.equal(res.decisions.guardsPass, true);
});

test('P03: Valid batch where Arm A != 24 (e.g. 16 threads) with additional 24 vs 12 supplement passes', () => {
  const batch = makeValidBatch({ aThreads: 16, includeSupplement: true });
  const res = verifyBatch(batch);
  assert.equal(res.ok, true, res.errors.join('; '));
  assert.equal(res.requires24vs12, true);
  assert.ok(res.supplementResult !== null);
  assert.equal(res.verdict, 'VALID_EXPLORATORY_SIGNAL');
});

test('P04: Long stall at call #4 (>=2x median calls 2-3 AND >=1500ms) is detected and retained without removal', () => {
  const order = '010101010101';
  const rep = makeValidRunReport({ arm: 'A', order, runMsBase: 400.0 });
  // Inject genuine stall at 1-based position 4 (index 3): 1650 ms >= 2*401.5 && >= 1500.
  rep.calls[3].runMs = 1650.0;
  rep.calls[3].fullCallMs = rep.calls[3].preprocessMs + 1650.0 + rep.calls[3].postprocessMs + 1.5;
  rep.timing.primaryMs = rep.timing.sessionOpenMs + rep.calls.reduce((a, c) => a + c.fullCallMs, 0);
  rep.timing.outerWallMs = rep.timing.primaryMs + 200.0;
  rep.timing.p95FullCallMs = nearestRankPercentile(
    rep.calls.map((c) => c.fullCallMs),
    95,
  );

  const res = verifyRun(rep, null, { pins: PINS, expectedArm: 'A', expectedOrder: order });
  assert.equal(res.ok, true, res.errors.join('; '));
  assert.equal(res.summary.stalls.length, 1);
  assert.equal(res.summary.stalls[0].position, 4);
  assert.equal(res.summary.stalls[0].isFourth, true);
  assert.ok(res.summary.stalls[0].elapsedMs > rep.timing.sessionOpenMs);

  // Boundary: 1499 ms is NOT a long stall (< 1500 ms).
  const callsBelow = rep.calls.map((c, idx) => (idx === 3 ? { ...c, runMs: 1499.0 } : c));
  assert.equal(detectLongStalls(callsBelow, rep.timing.sessionOpenMs).stalls.length, 0);
});

test('P05: Boundary pass (maxAbsProb=9.5e-6 <= 1e-5, 0 flips, maxAbsSdf=0.00174 <= 0.002, guard upper == 0%)', () => {
  const repA = new Map([
    [0, cloneFrame(0)],
    [1, cloneFrame(1)],
  ]);
  const repB = new Map([
    [0, cloneFrame(0)],
    [1, cloneFrame(1)],
  ]);
  // Perturb a safe interior pixel (prob ~ 1.0 -> 1.0 - 9.5e-6) without flipping >= 0.5.
  const idx = repB.get(0).prob.findIndex((v) => v > 0.99);
  repB.get(0).prob[idx] = Math.fround(repB.get(0).prob[idx] - 9.5e-6);
  // Perturb SDF by 0.00174 <= 0.002.
  repB.get(0).sdf[0] = Math.fround(repB.get(0).sdf[0] + 0.00174);
  const parity = verifyCrossArmParity(repA, repB);
  assert.equal(parity.ok, true, parity.errors.join('; '));

  // Guard upper exactly 0.0% passes (<= 0%).
  const batch = makeValidBatch({ p95Scale: 1.0, wsScale: 1.0 });
  const res = verifyBatch(batch);
  assert.equal(res.ok, true, res.errors.join('; '));
  assert.equal(res.decisions.guardP95Pass, true);
  assert.equal(res.decisions.guardWsPass, true);
});

// ============================================================================
// PART 3: 60 Mutation Counterexamples (ALL 16 Error Families MUST Be Rejected!)
// ============================================================================

function assertRunRejected(label, mutateFn, expectedPattern, { withOutputs = false, arm = 'A' } = {}) {
  test(label, () => {
    const order = '010101010101';
    const report = makeValidRunReport({ arm, order });
    const outputs = withOutputs ? makeOutputsForOrder(order) : null;
    mutateFn(report, outputs);
    const res = verifyRun(report, outputs, { pins: PINS, expectedArm: arm, expectedOrder: order });
    assert.equal(res.ok, false, `${label}: expected rejection, got ok=true`);
    assert.match(res.errors.join(' | '), expectedPattern);
  });
}

function assertBatchRejected(label, mutateFn, expectedPattern, options = {}) {
  test(label, () => {
    const batch = makeValidBatch(options);
    mutateFn(batch);
    const res = verifyBatch(batch);
    const rejected = !res.ok || res.verdict !== 'VALID_EXPLORATORY_SIGNAL';
    assert.equal(rejected, true, `${label}: expected rejection or non-signal, got ${res.verdict}`);
    const summaryText = [...res.errors, res.verdict, JSON.stringify(res.decisions ?? {})].join(' | ');
    assert.match(summaryText, expectedPattern);
  });
}

// --- Family 1: 错模型 (M01-M03) ---
assertRunRejected('M01_wrong_model_digest', (r) => {
  r.model.sha256 = '0'.repeat(64);
}, /wrong model digest/);

assertRunRejected('M02_lfs_pointer_model', (r) => {
  r.model.isLfsPointer = true;
  r.model.bytes = 132;
}, /LFS pointer/);

assertRunRejected('M03_birefnet_model', (r) => {
  r.model.name = 'birefnet-lite-fp16.onnx';
}, /wrong model identity/);

// --- Family 2: API / ORT (M04-M06) ---
assertRunRejected('M04_wrong_ort_version', (r) => {
  r.runtime.ortVersion = '1.30.1';
}, /ORT version mismatch/);

assertRunRejected('M05_wrong_api_version', (r) => {
  r.runtime.ortApiVersion = 23;
}, /ORT API version mismatch/);

assertRunRejected('M06_wrong_ort_dll_digest', (r) => {
  r.runtime.ortDllSha256 = 'f'.repeat(64);
}, /unpinned onnxruntime\.dll/);

// --- Family 3: 假 CPU (M07-M10) ---
assertRunRejected('M07_fake_cpu_dml_provider', (r) => {
  r.execution.provider = 'DirectML';
}, /fake\/non-CPU provider/);

assertRunRejected('M08_gpu_fallback_to_cpu', (r) => {
  r.execution.fallbackUsed = true;
}, /EP fallback occurred/);

assertRunRejected('M09_allow_fallback_true', (r) => {
  r.execution.allowFallback = true;
}, /allowFallback must be false/);

assertRunRejected('M10_nonzero_vram', (r) => {
  r.execution.vramBytes = 128 * 1024 * 1024;
}, /non-zero VRAM/);

// --- Family 4: 线程设置失败 (M11-M15) ---
assertRunRejected('M11_intra_setter_failed', (r) => {
  r.setters.intraOp.ok = false;
  r.setters.intraOp.error = 'SetIntraOpNumThreads failed';
}, /SetIntraOpNumThreads failed/);

assertRunRejected('M12_inter_setter_failed_or_not_1', (r) => {
  r.setters.interOp.value = 2;
}, /inter_op_num_threads must be 1/);

assertRunRejected('M13_graph_opt_setter_failed_or_not_basic', (r) => {
  r.setters.graphOpt.level = 'ORT_ENABLE_ALL';
}, /graph optimization level must be ORT_ENABLE_BASIC/);

assertRunRejected('M14_arm_b_wrong_threads', (r) => {
  r.effectiveIntraThreads = 8;
  r.setters.intraOp.value = 8;
}, /Arm B effectiveIntraThreads must be 12/, { arm: 'B' });

assertRunRejected('M15_arm_a_config_override', (r) => {
  r.configOverride = true;
}, /configOverride === false/, { arm: 'A' });

// --- Family 5: 假 Run 与缓存 (M16-M18) ---
assertRunRejected('M16_fake_run_count_mismatch', (r) => {
  r.actualRunSuccesses = 2;
}, /actualRunSuccesses/);

assertRunRejected('M17_disk_or_memory_cache_hit', (r) => {
  r.cacheHits = 10;
  r.diskCacheEnabled = true;
}, /cache/);

assertRunRejected('M18_stale_cached_output_across_images', (_r, outs) => {
  // Reuse image 0 output for every call (ignoring image 1).
  for (let i = 0; i < outs.length; i += 1) {
    outs[i] = { position: i + 1, ...cloneFrame(0) };
  }
}, /between-image prob insensitive/, { withOutputs: true });

// --- Family 6: 假计时 (M19-M23) ---
assertRunRejected('M19_zero_or_negative_run_ms', (r) => {
  r.calls[2].runMs = 0;
}, /invalid runMs/);

assertRunRejected('M20_primary_mismatch_sum', (r) => {
  r.timing.primaryMs -= 250.0;
}, /timing\.primaryMs.*disagrees/);

assertRunRejected('M21_outer_wall_less_than_primary', (r) => {
  r.timing.outerWallMs = r.timing.primaryMs - 50.0;
}, /outerWallMs.*< primaryMs/);

assertRunRejected('M22_full_call_less_than_parts', (r) => {
  r.calls[0].fullCallMs = r.calls[0].runMs - 5.0;
}, /fullCallMs.*< preprocess\+run\+postprocess/);

assertRunRejected('M23_dropped_stall_sample', (r) => {
  r.droppedCalls = 1;
}, /slow\/stall samples dropped/);

// --- Family 7: 形状 (M24-M25) ---
assertRunRejected('M24_wrong_raw_shape', (r) => {
  r.calls[0].rawShape = [1, 1, 512, 512];
}, /invalid rawShape/);

assertRunRejected('M25_wrong_prob_or_mask_or_sdf_length', (_r, outs) => {
  outs[0].prob = new Float32Array(512 * 512);
}, /probability length/, { withOutputs: true });

// --- Family 8: 非有限 (M26-M28) ---
assertRunRejected('M26_nan_in_prob', (_r, outs) => {
  outs[0].prob[1234] = Number.NaN;
}, /non-finite probability/, { withOutputs: true });

assertRunRejected('M27_inf_in_sdf', (_r, outs) => {
  outs[0].sdf[500] = Number.POSITIVE_INFINITY;
}, /non-finite sdf/, { withOutputs: true });

assertRunRejected('M28_out_of_range_prob', (_r, outs) => {
  outs[0].prob[42] = 1.01;
}, /probability out of \[0,1\]/, { withOutputs: true });

// --- Family 9: 常量 (M29-M31) ---
assertRunRejected('M29_constant_prob_all_zero', (_r, outs) => {
  outs[0].prob.fill(0.0);
}, /constant\/degenerate probability/, { withOutputs: true });

assertRunRejected('M30_constant_prob_half', (_r, outs) => {
  outs[0].prob.fill(0.5);
}, /constant\/degenerate probability/, { withOutputs: true });

assertRunRejected('M31_single_sign_sdf', (_r, outs) => {
  outs[0].sdf.fill(0.1);
}, /sdf missing both signs/, { withOutputs: true });

// --- Family 10: 替代 (M32-M33) ---
assertRunRejected('M32_reported_ellipse_substitution', (r) => {
  r.ellipseSubstitutions = 1;
  r.calls[0].ellipseSubstituted = true;
}, /ellipseSubstitutions/);

assertRunRejected('M33_silent_unreported_ellipse_substitution', (_r, outs) => {
  // Report claims ellipseSubstitutions=0, but N.sdf is actually the centred fallback ellipse!
  outs[0].sdf = new Float32Array(ELLIPSE_384);
}, /silent ellipse substitution detected/, { withOutputs: true });

// --- Family 11: 阈值 (M34-M36) ---
test('M34_prob_max_abs_exceeds_1e5', () => {
  const repA = new Map([[0, cloneFrame(0)], [1, cloneFrame(1)]]);
  const repB = new Map([[0, cloneFrame(0)], [1, cloneFrame(1)]]);
  const idx = repB.get(0).prob.findIndex((v) => v > 0.99);
  repB.get(0).prob[idx] = Math.fround(repB.get(0).prob[idx] - 2e-5);
  const res = verifyCrossArmParity(repA, repB);
  assert.equal(res.ok, false);
  assert.match(res.errors.join(' | '), /maxAbsProb.*> 0\.00001|maxAbsProb.*> 1e-5/);
});

test('M35_prob_threshold_flip_at_0_5_even_within_1e5', () => {
  const repA = new Map([[0, cloneFrame(0)], [1, cloneFrame(1)]]);
  const repB = new Map([[0, cloneFrame(0)], [1, cloneFrame(1)]]);
  // Craft a pixel at 0.499999 in A and 0.500001 in B: maxAbs = 2e-6 <= 1e-5, yet 1 flip!
  repA.get(0).prob[100] = Math.fround(0.499999);
  repB.get(0).prob[100] = Math.fround(0.500001);
  const res = verifyCrossArmParity(repA, repB);
  assert.equal(res.ok, false);
  assert.match(res.errors.join(' | '), /prob >=0\.5 flips 1 > 0/);
});

test('M36_mask_smoothed_threshold_flip', () => {
  const repA = new Map([[0, cloneFrame(0)], [1, cloneFrame(1)]]);
  const repB = new Map([[0, cloneFrame(0)], [1, cloneFrame(1)]]);
  repB.get(1).mask[500] = repB.get(1).mask[500] ? 0 : 1;
  const res = verifyCrossArmParity(repA, repB);
  assert.equal(res.ok, false);
  assert.match(res.errors.join(' | '), /smoothed threshold mask flips 1 > 0/);
});

// --- Family 12: SDF (M37-M38) ---
test('M37_sdf_diff_exceeds_0_002', () => {
  const repA = new Map([[0, cloneFrame(0)], [1, cloneFrame(1)]]);
  const repB = new Map([[0, cloneFrame(0)], [1, cloneFrame(1)]]);
  repB.get(0).sdf[1000] = Math.fround(repB.get(0).sdf[1000] + 1 / 384); // 1-px shift = 0.002604 > 0.002
  const res = verifyCrossArmParity(repA, repB);
  assert.equal(res.ok, false);
  assert.match(res.errors.join(' | '), /maxAbsSdf.*> 0\.002/);
});

assertRunRejected('M38_sdf_disagrees_with_prob_truth', (_r, outs) => {
  // Tamper SDF inside a run so it disagrees with independent maskFromProbability(N.prob).
  outs[0].sdf[1000] = Math.fround(outs[0].sdf[1000] + 0.01);
}, /disagrees with independent production SDF/, { withOutputs: true });

// --- Family 13: 重复与敏感性 (M39-M40) ---
assertRunRejected('M39_within_arm_repeat_drift', (_r, outs) => {
  // Call 3 (index 2) is image 0 again; perturb by 1e-6 -> violates exact within-arm repeat!
  const idx = outs[2].prob.findIndex((v) => v > 0.99);
  outs[2].prob[idx] = Math.fround(outs[2].prob[idx] - 1e-6);
}, /within-arm repeat prob drift/, { withOutputs: true });

assertRunRejected('M40_between_image_identical_insensitive', (_r, outs) => {
  // Make image 1 nearly identical to image 0 (only tiny 1e-3 tweak).
  for (let i = 0; i < outs.length; i += 1) {
    if (i % 2 === 1) {
      const f = cloneFrame(0);
      f.prob[0] = Math.fround(f.prob[0] + 1e-3);
      outs[i] = { position: i + 1, ...f };
    }
  }
}, /between-image prob insensitive/, { withOutputs: true });

// --- Family 14: 恢复 (M41-M44) ---
test('M41_check_missing_negative_case', () => {
  const chk = makeValidCheckReport();
  delete chk.cases.bad_input_shape;
  const res = verifyCheckModeReport(chk);
  assert.equal(res.ok, false);
  assert.match(res.errors.join(' | '), /missing required check-mode negative case: bad_input_shape/);
});

test('M42_bad_input_accepted_not_rejected', () => {
  const chk = makeValidCheckReport();
  chk.cases.nonfinite_input.rejected = false;
  const res = verifyCheckModeReport(chk);
  assert.equal(res.ok, false);
  assert.match(res.errors.join(' | '), /nonfinite_input.*was not rejected/);
});

test('M43_recovery_failed_or_corrupted_after_error', () => {
  const cleanRef = new Map([[0, cloneFrame(0)], [1, cloneFrame(1)]]);
  const chk1 = makeValidCheckReport();
  chk1.recovery.subsequentValidSucceeded = false;
  assert.equal(verifyCheckModeReport(chk1, cleanRef).ok, false);

  // Recovery succeeds on paper, but output is corrupted / stale (image 1 instead of image 0).
  const chk2 = makeValidCheckReport();
  chk2.recovery.outputs = cloneFrame(1);
  const res2 = verifyCheckModeReport(chk2, cleanRef);
  assert.equal(res2.ok, false);
  assert.match(res2.errors.join(' | '), /recovery prob drift/);
});

test('M44_aba_rollback_drift', () => {
  const order = '010101010101';
  const rA1 = verifyRun(makeValidRunReport({ arm: 'A', order }), makeOutputsForOrder(order), { pins: PINS, expectedArm: 'A' });
  const rB = verifyRun(makeValidRunReport({ arm: 'B', order }), makeOutputsForOrder(order), { pins: PINS, expectedArm: 'B' });
  const driftedOuts = makeOutputsForOrder(order);
  const idx = driftedOuts[0].prob.findIndex((v) => v > 0.99);
  for (let i = 0; i < driftedOuts.length; i += 2) {
    driftedOuts[i].prob[idx] = Math.fround(driftedOuts[i].prob[idx] - 2e-6);
  }
  const rA2 = verifyRun(makeValidRunReport({ arm: 'A', order }), driftedOuts, { pins: PINS, expectedArm: 'A' });
  const aba = verifyAbaRollback(rA1, rB, rA2);
  assert.equal(aba.ok, false);
  assert.match(aba.errors.join(' | '), /A-B-A rollback drift/);
});

// --- Family 15: 配对与序列 (M45-M51) ---
assertBatchRejected('M45_wrong_pair_order_sequence', (b) => {
  b.abPairs[1].order = 'AB'; // expected BA
}, /order='AB', expected 'BA'/);

assertBatchRejected('M46_wrong_start_alternation', (b) => {
  b.abPairs[0].start = 1; // expected 0
}, /start=1, expected 0/);

assertBatchRejected('M47_missing_or_extra_pair', (b) => {
  b.abPairs.pop();
}, /expected exactly 12 complete pairs, got 11/);

assertBatchRejected('M48_aa_mixed_into_ab', (b) => {
  b.abPairs[0].kind = 'AA';
}, /unexpected pair kind 'AA'/);

assertBatchRejected('M49_missing_aa_or_preflight', (b) => {
  b.preflight.abaRollbackPassed = false;
  b.aaPairs.pop();
}, /abaRollbackPassed|expected 2 A\/A pairs/);

assertBatchRejected('M50_batch_invalidated_ac_or_load', (b) => {
  b.batchStatus.acPowerLost = true;
}, /AC power loss/);

assertBatchRejected('M51_budget_timeout_or_mem_exceeded', (b) => {
  b.batchStatus.batchElapsedMs = BATCH_TIMEOUT_MS + 1;
  b.batchStatus.diskUsedBytes = DISK_BUDGET_BYTES + 1;
  b.abPairs[0].armA.peakWorkingSetBytes = PEAK_WORKING_SET_BUDGET_BYTES + 1;
  b.abPairs[0].armA.timing.outerWallMs = PROCESS_TIMEOUT_MS + 1;
}, /batchElapsedMs.*exceeds/);

// --- Family 16: 复算与统计判定 (M52-M60) ---
assertBatchRejected('M52_tampered_primary_summary_vs_raw', (b) => {
  b.reportedSummary.primary.medianPct = -15.0;
}, /recomputation mismatch on primary\.medianPct/, { includeReportedSummary: true });

assertBatchRejected('M53_tampered_p95_uses_interp_not_nearest_rank', (b) => {
  // Linear interpolated P95 of 12 calls is strictly smaller than nearest-rank P95 (rank 12 = max).
  b.abPairs[0].armA.timing.p95FullCallMs -= 10.0;
}, /timing\.p95FullCallMs.*!= nearest-rank P95/);

assertBatchRejected('M54_tampered_bootstrap_ci_or_seed', (b) => {
  b.reportedSummary.bootstrapSeed = 99999;
  b.reportedSummary.primary.ci95.upper = -12.0;
}, /bootstrapSeed|recomputation mismatch/, { includeReportedSummary: true });

assertBatchRejected('M55_primary_upper_crosses_minus_5', (b) => {
  // Noisy pairs around -5% whose 95% upper crosses -5%.
  const noisy = [-7.0, -4.2, -6.5, -4.5, -5.8, -4.6, -6.2, -4.3, -5.9, -4.7, -6.1, -4.4];
  const rep = makeValidBatch({ speedupPctByPair: noisy });
  Object.assign(b, rep);
}, /VALID_NO_SIGNAL/);

assertBatchRejected('M56_one_order_median_nonnegative', (b) => {
  // AB strongly negative (-15%), BA slightly positive (+0.5%): overall median < -5% might pass if unguarded,
  // but BA order median is NOT negative -> MUST NOT trigger primarySignal!
  const skewed = EXPECTED_AB_SCHEDULE.map((s) => (s.order === 'AB' ? -16.0 : +0.5));
  const rep = makeValidBatch({ speedupPctByPair: skewed });
  Object.assign(b, rep);
}, /VALID_NO_SIGNAL/);

assertBatchRejected('M57_guard_p95_regresses', (b) => {
  const reg = makeValidBatch({ p95Scale: 1.04 });
  Object.assign(b, reg);
}, /VALID_GUARD_FAILED/);

assertBatchRejected('M58_guard_ws_regresses', (b) => {
  const reg = makeValidBatch({ wsScale: 1.03 });
  Object.assign(b, reg);
}, /VALID_GUARD_FAILED/);

assertBatchRejected('M59_missing_24v12_when_A_not_24', (b) => {
  const noSup = makeValidBatch({ aThreads: 16, includeSupplement: false });
  Object.assign(b, noSup);
}, /additional 24 vs 12 comparison is required/);

assertBatchRejected('M60_illegal_default_change_recommendation', (b) => {
  b.authorizesDefaultChange = true;
}, /NEVER authorize or recommend default changes/);

// --- Determinism & Sensitivity check on Bootstrap ---
test('Bootstrap determinism: identical seed 65080 yields bit-identical CI across runs', () => {
  const ab = [-9.2, -9.4, -8.7, -9.6, -8.8, -9.3];
  const ba = [-8.5, -8.9, -9.1, -8.3, -9.0, -8.6];
  const r1 = orderStratifiedMedianBootstrap(ab, ba, BOOTSTRAP_ITERATIONS, BOOTSTRAP_SEED);
  const r2 = orderStratifiedMedianBootstrap(ab, ba, BOOTSTRAP_ITERATIONS, BOOTSTRAP_SEED);
  assert.deepEqual(r1, r2);
  assert.ok(r1.lower <= r1.upper);
  assert.ok(r1.upper < -5.0);
});

// ============================================================================
// PART 4: Real-Subprocess CLI Positive & Negative Integration Tests (O1 / O3)
// ============================================================================

const RUN_ORACLE_CLI = join(import.meta.dirname, 'run_oracle.mjs');
const STATS_ORACLE_CLI = join(import.meta.dirname, 'stats_oracle.mjs');

function execCli(scriptPath, args) {
  return spawnSync(process.execPath, [scriptPath, ...args], {
    encoding: 'utf8',
    timeout: 30_000,
    windowsHide: true,
  });
}

function writeRunFixtureDir(dataDir, report, outputs, { writeJoined = true, writeRawReport = true } = {}) {
  mkdirSync(dataDir, { recursive: true });
  for (const f of outputs) {
    writeFileSync(join(dataDir, `${f.position}.prob`), Buffer.from(f.prob.buffer));
    writeFileSync(join(dataDir, `${f.position}.mask`), Buffer.from(f.mask.buffer));
    writeFileSync(join(dataDir, `${f.position}.sdf`), Buffer.from(f.sdf.buffer));
  }
  if (writeJoined) {
    writeFileSync(join(dataDir, 'joined.json'), JSON.stringify(report, null, 2));
  }
  if (writeRawReport) {
    // Raw probe report.json lacks outer-wrapper fields (arm, outerWallMs, ortDllSha256, model.sha256).
    const raw = structuredClone(report);
    delete raw.arm;
    delete raw.exitCode;
    delete raw.timeoutTriggered;
    delete raw.inheritedEnv;
    delete raw.startedAtMs;
    delete raw.runtime.ortDllSha256;
    delete raw.model.sha256;
    delete raw.timing.outerWallMs;
    writeFileSync(join(dataDir, 'report.json'), JSON.stringify(raw, null, 2));
  }
}

test('CLI integration (O1/O3): joined.json default, strict pins & arms, real batch layout, and 11 CLI negatives', () => {
  const root = mkdtempSync(join(tmpdir(), 'cr65f-cli-'));
  try {
    const pinsPath = join(root, 'pins.json');
    writeFileSync(pinsPath, JSON.stringify(PINS, null, 2));

    const badPinsPath = join(root, 'bad-pins.json');
    writeFileSync(badPinsPath, JSON.stringify({ ortDllSha256: 'not-a-sha', modelSha256: PINS.modelSha256 }));

    const wrongPinsPath = join(root, 'wrong-pins.json');
    writeFileSync(wrongPinsPath, JSON.stringify({ ortDllSha256: '0'.repeat(64), modelSha256: PINS.modelSha256 }));

    const order0 = '010101010101';
    const order1 = '101010101010';
    const outs0 = makeOutputsForOrder(order0);
    const outs1 = makeOutputsForOrder(order1);

    const dirA = join(root, 'A1-A', 'data');
    const dirB = join(root, 'A1-B', 'data');
    const dirA24 = join(root, 'A24-1-A', 'data');
    const dirRawOnly = join(root, 'raw-only', 'data');
    const dirBOrder1 = join(root, 'A2-B', 'data');
    const dirBDrift = join(root, 'drift-B', 'data');
    const dirASpoof = join(root, 'spoof-A', 'data');

    const repA = makeValidRunReport({ arm: 'A', order: order0 });
    const repB = makeValidRunReport({ arm: 'B', order: order0, runMsBase: 380.0 });
    const repA24 = makeValidRunReport({ arm: 'A24', order: order0 });
    const repBOrder1 = makeValidRunReport({ arm: 'B', order: order1, runMsBase: 380.0 });

    writeRunFixtureDir(dirA, repA, outs0);
    writeRunFixtureDir(dirB, repB, outs0);
    writeRunFixtureDir(dirA24, repA24, outs0);
    writeRunFixtureDir(dirRawOnly, repA, outs0, { writeJoined: false, writeRawReport: true });
    writeRunFixtureDir(dirBOrder1, repBOrder1, outs1);

    // Drift B: flip 1 mask pixel -> parity failure.
    const driftOuts = makeOutputsForOrder(order0);
    for (let i = 0; i < driftOuts.length; i += 2) {
      driftOuts[i].mask[500] = driftOuts[i].mask[500] ? 0 : 1;
    }
    writeRunFixtureDir(dirBDrift, repB, driftOuts);

    // Spoof A: valid A threads, but self-claims arm='B' in joined.json.
    const repASpoof = structuredClone(repA);
    repASpoof.arm = 'B';
    writeRunFixtureDir(dirASpoof, repASpoof, outs0);

    // --- CLI_P01: Positive single-run & pair comparisons using default joined.json ---
    const pRunA = execCli(RUN_ORACLE_CLI, ['--run-dir', dirA, '--pins', pinsPath, '--arm', 'A', '--mode', 'measure']);
    assert.equal(pRunA.status, 0, pRunA.stdout + pRunA.stderr);
    const jRunA = JSON.parse(pRunA.stdout);
    assert.equal(jRunA.ok, true);
    assert.equal(jRunA.reportFile, 'joined.json');

    const pCmp = execCli(RUN_ORACLE_CLI, ['--compare-a', dirA, '--compare-b', dirB, '--pins', pinsPath]);
    assert.equal(pCmp.status, 0, pCmp.stdout + pCmp.stderr);
    const jCmp = JSON.parse(pCmp.stdout);
    assert.equal(jCmp.ok, true);
    assert.equal(jCmp.expectedArmA, 'A');
    assert.equal(jCmp.expectedArmB, 'B');

    const pCmp24 = execCli(RUN_ORACLE_CLI, [
      '--compare-a', dirA24, '--compare-b', dirB, '--pins', pinsPath, '--arm-a', 'A24',
    ]);
    assert.equal(pCmp24.status, 0, pCmp24.stdout + pCmp24.stderr);
    assert.equal(JSON.parse(pCmp24.stdout).ok, true);

    // --- CLI_N01: Missing --pins rejected on both --run-dir and --compare ---
    const n01a = execCli(RUN_ORACLE_CLI, ['--run-dir', dirA, '--arm', 'A']);
    assert.equal(n01a.status, 2);
    assert.match(n01a.stderr, /missing required --pins/);

    const n01b = execCli(RUN_ORACLE_CLI, ['--compare-a', dirA, '--compare-b', dirB]);
    assert.equal(n01b.status, 2);
    assert.match(n01b.stderr, /missing required --pins/);

    // --- CLI_N02: Invalid pins.json rejected ---
    const n02 = execCli(RUN_ORACLE_CLI, ['--run-dir', dirA, '--pins', badPinsPath, '--arm', 'A']);
    assert.equal(n02.status, 2);
    assert.match(n02.stderr, /valid 64-hex ortDllSha256 and modelSha256/);

    // --- CLI_N03: Missing joined.json MUST NOT silently fall back to report.json ---
    const n03 = execCli(RUN_ORACLE_CLI, ['--run-dir', dirRawOnly, '--pins', pinsPath, '--arm', 'A']);
    assert.equal(n03.status, 1);
    const jN03 = JSON.parse(n03.stdout);
    assert.equal(jN03.ok, false);
    assert.match(jN03.errors.join(' | '), /ENOENT|joined\.json/);

    // --- CLI_N04: Explicit --report-file report.json rejects missing outer fields ---
    const n04 = execCli(RUN_ORACLE_CLI, [
      '--run-dir', dirA, '--pins', pinsPath, '--arm', 'A', '--report-file', 'report.json',
    ]);
    assert.equal(n04.status, 1);
    const jN04 = JSON.parse(n04.stdout);
    assert.equal(jN04.ok, false);
    assert.match(jN04.errors.join(' | '), /ortDllSha256|outerWallMs|arm mismatch/);

    // --- CLI_N05: Missing --arm on --run-dir rejected ---
    const n05 = execCli(RUN_ORACLE_CLI, ['--run-dir', dirA, '--pins', pinsPath]);
    assert.equal(n05.status, 2);
    assert.match(n05.stderr, /missing or invalid --arm/);

    // --- CLI_N06: Swapped arms (--compare-a=B, --compare-b=A) strictly rejected ---
    const n06 = execCli(RUN_ORACLE_CLI, ['--compare-a', dirB, '--compare-b', dirA, '--pins', pinsPath]);
    assert.equal(n06.status, 1);
    const jN06 = JSON.parse(n06.stdout);
    assert.equal(jN06.ok, false);
    assert.match(jN06.errorsA.join(' | '), /arm mismatch: report\.arm=B, expected A/);
    assert.match(jN06.errorsB.join(' | '), /arm mismatch: report\.arm=A, expected B/);

    // --- CLI_N07: Self-claimed arm spoof in joined.json rejected ---
    const n07 = execCli(RUN_ORACLE_CLI, ['--compare-a', dirASpoof, '--compare-b', dirB, '--pins', pinsPath]);
    assert.equal(n07.status, 1);
    const jN07 = JSON.parse(n07.stdout);
    assert.equal(jN07.ok, false);
    assert.match(jN07.errorsA.join(' | '), /arm mismatch: report\.arm=B, expected A/);

    // --- CLI_N08: Mismatched start/order between A and B in pair rejected ---
    const n08 = execCli(RUN_ORACLE_CLI, ['--compare-a', dirA, '--compare-b', dirBOrder1, '--pins', pinsPath]);
    assert.equal(n08.status, 1);
    const jN08 = JSON.parse(n08.stdout);
    assert.equal(jN08.ok, false);
    assert.match(jN08.pairErrors.join(' | '), /pair order mismatch/);

    // --- CLI_N09: Wrong pins.json digest rejected ---
    const n09 = execCli(RUN_ORACLE_CLI, ['--compare-a', dirA, '--compare-b', dirB, '--pins', wrongPinsPath]);
    assert.equal(n09.status, 1);
    const jN09 = JSON.parse(n09.stdout);
    assert.equal(jN09.ok, false);
    assert.match(jN09.errorsA.join(' | '), /unpinned onnxruntime\.dll/);

    // --- CLI_N10: Cross-arm mask drift rejected by CLI ---
    const n10 = execCli(RUN_ORACLE_CLI, ['--compare-a', dirA, '--compare-b', dirBDrift, '--pins', pinsPath]);
    assert.equal(n10.status, 1);
    const jN10 = JSON.parse(n10.stdout);
    assert.equal(jN10.ok, false);
    assert.match([...jN10.errorsB, ...jN10.parity.errors].join(' | '), /smoothed threshold mask/);

    // --- CLI_N11: stats_oracle.mjs CLI positive & negative on batch.json ---
    const batchPath = join(root, 'batch.json');
    const verdictOut = join(root, 'oracle-verdict.json');
    const goodBatch = makeValidBatch({ includeReportedSummary: true });
    writeFileSync(batchPath, JSON.stringify(goodBatch));
    const sOk = execCli(STATS_ORACLE_CLI, ['--input', batchPath, '--report', verdictOut]);
    assert.equal(sOk.status, 0, sOk.stdout + sOk.stderr);
    assert.equal(JSON.parse(sOk.stdout).verdict, 'VALID_EXPLORATORY_SIGNAL');

    const badBatchPath = join(root, 'bad-batch.json');
    const badBatch = structuredClone(goodBatch);
    badBatch.abPairs[0].order = 'BA';
    writeFileSync(badBatchPath, JSON.stringify(badBatch));
    const sBad = execCli(STATS_ORACLE_CLI, ['--input', badBatchPath]);
    assert.equal(sBad.status, 1);
    assert.equal(JSON.parse(sBad.stdout).verdict, 'INVALID_HARD_FAIL');
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});
