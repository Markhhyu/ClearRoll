// Positive, boundary, and 54-mutation discrimination test suite for
// CR-65F-ISNET-DECAY-80D7 independent preregistration & oracle.
// All filesystem fixtures run in isolated OS temp directories outside the repo.

import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import test from 'node:test';

import {
  MODEL_EDGE,
  WORKING_LONG_EDGE,
  ellipseMaskSdf,
  makeSyntheticProbability,
  maskFromProbability,
} from '../../oracle/pipeline_truth.mjs';
import {
  DECAY_ORDER,
  DECAY_PINS,
  LOG_BUDGET_BYTES,
  computeOutputFingerprints,
  getSelfCheckContract,
  verifyDecayRun,
  verifyDecayStudy,
  verifyInterventionRound,
  verifyRound1Crossover,
  verifyTriplet241224,
} from './decay_oracle.mjs';

const FROZEN_PROBE_SHA = createHash('sha256').update('frozen-cr65f-probe-exe').digest('hex');
const PINS = Object.freeze({
  ortDllSha256: DECAY_PINS.ortDllSha256,
  directML: DECAY_PINS.directML,
  modelSha256: DECAY_PINS.modelSha256,
  inputs: [...DECAY_PINS.inputs],
  probeSha256: FROZEN_PROBE_SHA,
});

// Precompute full-resolution 1024x1024 -> 384x384 synthetic fixtures once.
const PROB_0 = makeSyntheticProbability(0, MODEL_EDGE);
const PROB_1 = makeSyntheticProbability(1, MODEL_EDGE);
const TRUTH_0 = maskFromProbability(PROB_0, MODEL_EDGE, MODEL_EDGE, WORKING_LONG_EDGE, WORKING_LONG_EDGE);
const TRUTH_1 = maskFromProbability(PROB_1, MODEL_EDGE, MODEL_EDGE, WORKING_LONG_EDGE, WORKING_LONG_EDGE);
const ELLIPSE_384 = ellipseMaskSdf(WORKING_LONG_EDGE, WORKING_LONG_EDGE);

const REP_MAP_CLEAN = new Map([
  [0, { prob: PROB_0, mask: TRUTH_0.smoothedThresholdMask, sdf: TRUTH_0.sdf }],
  [1, { prob: PROB_1, mask: TRUTH_1.smoothedThresholdMask, sdf: TRUTH_1.sdf }],
]);
const CLEAN_FINGERPRINTS = computeOutputFingerprints(REP_MAP_CLEAN);
const ZERO_PARITY_METRICS = Object.freeze({
  image0: { maxAbsProb: 0, probThresholdFlips: 0, maskFlips: 0, maxAbsSdf: 0 },
  image1: { maxAbsProb: 0, probThresholdFlips: 0, maskFlips: 0, maxAbsSdf: 0 },
});

function cloneFrame(imageId) {
  const prob = imageId === 0 ? PROB_0 : PROB_1;
  const truth = imageId === 0 ? TRUTH_0 : TRUTH_1;
  return {
    prob: new Float32Array(prob),
    mask: new Uint8Array(truth.smoothedThresholdMask),
    sdf: new Float32Array(truth.sdf),
  };
}

function makeOutputs(order = DECAY_ORDER) {
  return [...order].map((ch, idx) => ({ position: idx + 1, ...cloneFrame(Number(ch)) }));
}

function makeSamples(count = 16, { busy = 65, own = 55, ac = 1, mhz = 2100 } = {}) {
  return Array.from({ length: count }, (_, i) => [
    (i + 1) * 500,
    busy,
    own,
    920 * 1024 * 1024,
    mhz,
    ac,
  ]);
}

function makeRun({
  arm = 'A',
  order = DECAY_ORDER,
  environmentId = 'env_a',
  probeSha256 = FROZEN_PROBE_SHA,
  effectiveIntraThreads = null,
  startedAtMs = 1_000_000,
  sessionOpenMs = 180.0,
  decayed = false,
  runMsBase = null,
  stallStartPos = 4,
  stallRunMs = 8800.0,
  preprocessMs = 100.0,
  normalizeMs = 15.0,
  maskMs = 85.0,
  inCallOverheadMs = 2.0,
  interCallGapMs = 4.0,
  outerWrapperMs = 1200.0,
  extraObserverEnabled = true,
  samples = null,
  peakWorkingSetBytes = 1240 * 1024 * 1024,
  logBytes = 8192,
  envOverride = null,
  inheritedEnv = null,
  includeFingerprints = true,
} = {}) {
  const threads = effectiveIntraThreads ?? (arm === 'B' ? 12 : 24);
  const baseRun = runMsBase ?? (threads === 12 ? 560.0 : 780.0);
  const postprocessMs = normalizeMs + maskMs;

  const calls = [];
  let elapsed = sessionOpenMs;
  let sumFull = 0;
  let sumCpu = 0;
  let maxFull = 0;

  for (let i = 0; i < order.length; i += 1) {
    const pos = i + 1;
    const isStall = decayed && pos >= stallStartPos;
    const runMs = isStall ? stallRunMs : baseRun + (pos === 1 ? 60.0 : (pos % 2) * 5.0);
    const fullCallMs = preprocessMs + runMs + postprocessMs + inCallOverheadMs;
    elapsed += interCallGapMs + fullCallMs;
    sumFull += fullCallMs;
    if (fullCallMs > maxFull) maxFull = fullCallMs;
    const cpuRatio = isStall ? 6.0 : threads * 0.92;
    const cpuMs = fullCallMs * cpuRatio;
    sumCpu += cpuMs;

    calls.push({
      position: pos,
      imageId: Number(order[i]),
      runSucceeded: true,
      provider: 'CPU',
      cacheHit: false,
      ellipseSubstituted: false,
      rawShape: [1, 1, MODEL_EDGE, MODEL_EDGE],
      rawMin: -3.2,
      rawMax: 4.5,
      preprocessMs,
      runMs,
      normalizeMs,
      maskMs,
      postprocessMs,
      fullCallMs,
      elapsedMs: elapsed,
      cpuMs,
      workingSetBytes: peakWorkingSetBytes - 1024,
      load: extraObserverEnabled
        ? { t: elapsed, busy: 72, own: 60, mhz: 2100, ac: 1 }
        : null,
    });
  }

  const primaryMs = sessionOpenMs + sumFull;
  const outerWallMs = primaryMs + outerWrapperMs;
  const env =
    envOverride ??
    (arm === 'B'
      ? { CLEARROLL_ORT_EP: 'cpu', CLEARROLL_ORT_THREADS: '12', SPEKTRALAB_ORT_THREADS: null }
      : arm === 'A24'
        ? { CLEARROLL_ORT_EP: 'cpu', CLEARROLL_ORT_THREADS: '24', SPEKTRALAB_ORT_THREADS: null }
        : { CLEARROLL_ORT_EP: 'cpu', CLEARROLL_ORT_THREADS: null, SPEKTRALAB_ORT_THREADS: null });

  const telemetry = extraObserverEnabled
    ? { samples: samples ?? makeSamples(Math.max(12, Math.ceil(outerWallMs / 500))) }
    : {
        pollingDisabledConfirmed: true,
        samples: [],
        boundaryPower: { startAc: 1, endAc: 1 },
      };

  const report = {
    mode: 'measure',
    arm,
    order,
    environmentId,
    probeSha256,
    exitCode: 0,
    timeoutTriggered: false,
    hardwareConcurrency: 24,
    inheritedEnv: inheritedEnv ?? { CLEARROLL_ORT_THREADS: null, SPEKTRALAB_ORT_THREADS: null },
    env,
    configOverride: false,
    effectiveIntraThreads: threads,
    diskCacheEnabled: false,
    maskCacheEnabled: false,
    cacheHits: 0,
    actualRunSuccesses: order.length,
    ellipseSubstitutions: 0,
    droppedCalls: 0,
    peakWorkingSetBytes,
    processCpuMs: sumCpu + 150.0,
    logBytes,
    startedAtMs,
    extraObserverEnabled,
    telemetry,
    selfChecks: { ok: true },
    runtime: {
      ortVersion: DECAY_PINS.ortVersion,
      ortApiVersion: DECAY_PINS.ortApiVersion,
      loadedFromOrtDir: true,
      ortDllSha256: DECAY_PINS.ortDllSha256,
    },
    model: {
      name: DECAY_PINS.modelName,
      bytes: DECAY_PINS.modelBytes,
      isLfsPointer: false,
      sha256: DECAY_PINS.modelSha256,
    },
    build: { arch: 'x64', compiler: 'gcc-16.2.0', flags: ['-O2', '-DNDEBUG'] },
    execution: {
      epRequest: 'cpu',
      allowFallback: false,
      provider: 'CPU',
      fallbackUsed: false,
      vramBytes: 0,
      vramMeasured: false,
      freshSessionPerProcess: true,
    },
    setters: {
      intraOp: { called: true, ok: true, value: threads },
      interOp: { called: true, ok: true, value: 1 },
      graphOpt: { called: true, ok: true, level: 'ORT_ENABLE_BASIC' },
    },
    timing: {
      sessionOpenMs,
      primaryMs,
      outerWallMs,
      p95FullCallMs: maxFull,
    },
    calls,
  };

  if (includeFingerprints) {
    report.outputFingerprints = CLEAN_FINGERPRINTS;
  }
  return report;
}

function makeTriplet({
  id = 'T0',
  environmentId = 'env_a',
  startTimeMs = 1_000_000,
  gapMs = 0,
  decayedFlags = [false, false, false],
  runBases = [780, 560, 780],
  withOutputs = false,
  extraObserverEnabled = true,
} = {}) {
  const r0 = makeRun({
    arm: 'A',
    environmentId,
    startedAtMs: startTimeMs,
    decayed: decayedFlags[0],
    runMsBase: runBases[0],
    extraObserverEnabled,
  });
  const t1 = r0.startedAtMs + r0.timing.outerWallMs + gapMs + 250;
  const r1 = makeRun({
    arm: 'B',
    environmentId,
    startedAtMs: t1,
    decayed: decayedFlags[1],
    runMsBase: runBases[1],
    stallStartPos: 5,
    stallRunMs: 7400.0,
    extraObserverEnabled,
  });
  const t2 = r1.startedAtMs + r1.timing.outerWallMs + gapMs + 250;
  const r2 = makeRun({
    arm: 'A',
    environmentId,
    startedAtMs: t2,
    decayed: decayedFlags[2],
    runMsBase: runBases[2],
    extraObserverEnabled,
  });
  return {
    id,
    environmentId,
    arm24: 'A',
    plannedInterRunGapMs: gapMs,
    extraObserverEnabled,
    runs: [r0, r1, r2],
    outputs: withOutputs ? [makeOutputs(), makeOutputs(), makeOutputs()] : undefined,
    parityMetrics12vs24: ZERO_PARITY_METRICS,
  };
}

function makeRound1({
  scenario = 'env_locked', // 'env_locked' | 'order_load' | 'null'
  startTimeMs = 1_000_000,
} = {}) {
  let configs;
  if (scenario === 'env_locked') {
    // E1 always decayed (~90s/60s/90s), E2 always non-decayed (~10s/7s/10s) in both orders.
    configs = [
      { id: 'R1-P1-E1', env: 'env_coord', decayed: [true, true, true], bases: [780, 560, 780] },
      { id: 'R1-P1-E2', env: 'env_direct', decayed: [false, false, false], bases: [780, 560, 780] },
      { id: 'R1-P2-E2', env: 'env_direct', decayed: [false, false, false], bases: [780, 560, 780] },
      { id: 'R1-P2-E1', env: 'env_coord', decayed: [true, true, true], bases: [780, 560, 780] },
    ];
  } else if (scenario === 'order_load') {
    // First slot of each period fast, second slot slow regardless of environment (order/load driven).
    configs = [
      { id: 'R1-P1-E1', env: 'env_coord', decayed: [false, false, false], bases: [780, 560, 780] },
      { id: 'R1-P1-E2', env: 'env_direct', decayed: [true, true, true], bases: [780, 560, 780] },
      { id: 'R1-P2-E2', env: 'env_direct', decayed: [false, false, false], bases: [780, 560, 780] },
      { id: 'R1-P2-E1', env: 'env_coord', decayed: [true, true, true], bases: [780, 560, 780] },
    ];
  } else {
    // Null: both environments fast across both orders.
    configs = [
      { id: 'R1-P1-E1', env: 'env_coord', decayed: [false, false, false], bases: [780, 560, 780] },
      { id: 'R1-P1-E2', env: 'env_direct', decayed: [false, false, false], bases: [790, 565, 785] },
      { id: 'R1-P2-E2', env: 'env_direct', decayed: [false, false, false], bases: [795, 570, 790] },
      { id: 'R1-P2-E1', env: 'env_coord', decayed: [false, false, false], bases: [785, 562, 782] },
    ];
  }

  const triplets = [];
  let cursor = startTimeMs;
  for (const cfg of configs) {
    const tr = makeTriplet({
      id: cfg.id,
      environmentId: cfg.env,
      startTimeMs: cursor,
      decayedFlags: cfg.decayed,
      runBases: cfg.bases,
    });
    triplets.push(tr);
    const last = tr.runs[2];
    cursor = last.startedAtMs + last.timing.outerWallMs + 500;
  }

  return {
    roundNumber: 1,
    kind: 'round1_env_crossover',
    extraObserverEnabled: true,
    plannedInterTripletGapMs: 0,
    environments: [
      { id: 'env_coord', description: 'launch context 1 (sanitized)' },
      { id: 'env_direct', description: 'launch context 2 (sanitized)' },
    ],
    triplets,
  };
}

function makeInterventionRound({
  roundNumber = 2,
  factor = 'rest_interval',
  control = 0,
  treatment = 60_000,
  startTimeMs = 2_000_000,
  outcome = 'reversible', // 'reversible' | 'hysteresis' | 'null' | 'order_confounded'
} = {}) {
  const fixedControls = {
    environmentId: 'env_coord',
    arm: 'A',
    threads: 24,
    coldWarmState: 'warm',
    interRunGapMs: 0,
    extraObserverEnabled: true,
  };
  delete fixedControls[factor];

  let cursor = startTimeMs;
  function makeStep(role, factorLevel, plannedGap, decayed, runMsBase = 780) {
    const obs =
      factor === 'extra_observer_switch'
        ? Boolean(factorLevel)
        : fixedControls.extraObserverEnabled ?? true;
    const run = makeRun({
      arm: 'A',
      environmentId: 'env_coord',
      startedAtMs: cursor,
      decayed,
      runMsBase,
      extraObserverEnabled: obs,
    });
    cursor = run.startedAtMs + run.timing.outerWallMs;
    return {
      role,
      factorLevel,
      plannedGapBeforeMs: plannedGap,
      controlSnapshot: { ...fixedControls },
      run,
      parityMetricsVsControl: ZERO_PARITY_METRICS,
    };
  }

  const gapFor = (level) => (factor === 'rest_interval' ? level : 0);

  let s1CtrlDecayed = true;
  let s1TreatDecayed = false;
  let s1RestDecayed = true;
  let s2TreatDecayed = false;
  let s2CtrlDecayed = true;

  if (outcome === 'hysteresis') {
    s1CtrlDecayed = false;
    s1TreatDecayed = true;
    s1RestDecayed = true; // fails to revert timing even though factor reverted!
    s2TreatDecayed = true;
    s2CtrlDecayed = false;
  } else if (outcome === 'null') {
    s1CtrlDecayed = true;
    s1TreatDecayed = true;
    s1RestDecayed = true;
    s2TreatDecayed = true;
    s2CtrlDecayed = true;
  } else if (outcome === 'order_confounded') {
    // Second step always slow regardless of factor level!
    s1CtrlDecayed = false;
    s1TreatDecayed = true;
    s1RestDecayed = false;
    s2TreatDecayed = false;
    s2CtrlDecayed = true;
  }

  // Sequence 1: control -> treatment -> restore
  const step1a = makeStep('control', control, 0, s1CtrlDecayed);
  const g1b = gapFor(treatment);
  cursor += g1b + 300;
  const step1b = makeStep('treatment', treatment, g1b, s1TreatDecayed);
  const g1c = gapFor(control);
  cursor += g1c + 300;
  const step1c = makeStep('restore', control, g1c, s1RestDecayed);

  // Sequence 2 (reverse crossover): treatment -> control
  const g2a = gapFor(treatment);
  cursor += g2a + 300;
  const step2a = makeStep('treatment', treatment, g2a, s2TreatDecayed);
  const g2b = gapFor(control);
  cursor += g2b + 300;
  const step2b = makeStep('control', control, g2b, s2CtrlDecayed);

  return {
    roundNumber,
    kind: 'single_factor_crossover',
    manipulatedVariables: [factor],
    factorLevels: { control, treatment },
    fixedControls,
    sequences: [
      { id: `R${roundNumber}-S1-CTR`, steps: [step1a, step1b, step1c] },
      { id: `R${roundNumber}-S2-TC`, steps: [step2a, step2b] },
    ],
  };
}

function makeCheckReportValid() {
  const mk = (msg) => ({ rejected: true, error: msg, fallbackUsed: false });
  return {
    mode: 'check',
    separateProcess: true,
    cases: {
      missing_model: mk('model file missing'),
      corrupt_or_lfs_model: mk('LFS pointer rejected'),
      wrong_ort_or_api: mk('wrong ORT API'),
      bad_input_shape: mk('bad tensor shape'),
      nonfinite_input: mk('non-finite pixel'),
      thread_setter_check: mk('setter rejected'),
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

function makeValidStudy({ rounds = null } = {}) {
  const r1 = makeRound1({ scenario: 'env_locked', startTimeMs: 1_000_000 });
  const r2 = makeInterventionRound({
    roundNumber: 2,
    factor: 'launch_env_factor',
    control: 'job_off',
    treatment: 'job_on',
    startTimeMs: 2_500_000,
    outcome: 'reversible',
  });
  const r3 = makeInterventionRound({
    roundNumber: 3,
    factor: 'extra_observer_switch',
    control: true,
    treatment: false,
    startTimeMs: 3_500_000,
    outcome: 'null',
  });
  return {
    studyId: 'CR-65F-ISNET-DECAY-80D7',
    pins: { ...PINS },
    preflight: {
      checkPassed: true,
      checkReport: makeCheckReportValid(),
      cleanReferenceReps: REP_MAP_CLEAN,
      referenceParityPassed: true,
      rollbackVerified: true,
    },
    batchStatus: {
      batchElapsedMs: 1_200_000,
      diskUsedBytes: 512 * 1024 * 1024,
      competingHeavyJob: false,
      acPowerLost: false,
      hardFailures: 0,
      timeouts: 0,
      correctnessFailures: 0,
      recoveryFailures: 0,
      droppedRuns: 0,
      droppedBlocks: 0,
      cherryPicked: false,
      stoppedImmediately: true,
      rerunCount: 0,
    },
    rounds: rounds ?? [r1, r2, r3],
  };
}

// ===========================================================================
// POSITIVE SUITES (P01 - P08)
// ===========================================================================

test('P01: baseline normal 12-call 24-thread run passes (both non-decayed and decayed regimes)', () => {
  const fastRun = makeRun({ arm: 'A', decayed: false });
  const resFast = verifyDecayRun(fastRun, makeOutputs(), { pins: PINS, expectedArm: 'A' });
  assert.equal(resFast.ok, true, resFast.errors.join('\n'));
  assert.equal(resFast.stopAction, 'NONE');
  assert.equal(resFast.summary.decay.regime, 'non_decayed');
  assert.equal(resFast.summary.decay.stallCount, 0);
  assert.equal(resFast.summary.decay.cpuUtilizationRatioDiagnostic.isThreadCount, false);

  const slowRun = makeRun({ arm: 'A', decayed: true });
  const resSlow = verifyDecayRun(slowRun, makeOutputs(), { pins: PINS, expectedArm: 'A' });
  assert.equal(resSlow.ok, true, resSlow.errors.join('\n'));
  assert.equal(resSlow.summary.decay.regime, 'decayed');
  assert.equal(resSlow.summary.decay.firstStallPosition, 4);
  assert.equal(resSlow.summary.decay.stallCount, 9);
});

test('P02: baseline normal 12-call 12-thread run (Arm B) passes with full outputs', () => {
  const runB = makeRun({ arm: 'B', decayed: false });
  const res = verifyDecayRun(runB, makeOutputs(), { pins: PINS, expectedArm: 'B' });
  assert.equal(res.ok, true, res.errors.join('\n'));
  assert.equal(res.summary.effectiveIntraThreads, 12);
});

test('P03: 24/12/24 triplet with full binary outputs passes and verifies bitwise restoration', () => {
  const tr = makeTriplet({ withOutputs: true });
  const res = verifyTriplet241224(tr, { pins: PINS });
  assert.equal(res.ok, true, res.errors.join('\n'));
  assert.equal(res.summary.regimes.length, 3);
});

test('P04: Round 1 E1->E2 / E2->E1 (each 24/12/24) classifies env-locked, order/load, and null cleanly', () => {
  const rEnv = verifyRound1Crossover(makeRound1({ scenario: 'env_locked' }), { pins: PINS });
  assert.equal(rEnv.ok, true, rEnv.errors.join('\n'));
  assert.equal(rEnv.attribution.classification, 'ENV_LOCKED_SIGNAL');

  const rLoad = verifyRound1Crossover(makeRound1({ scenario: 'order_load' }), { pins: PINS });
  assert.equal(rLoad.ok, true, rLoad.errors.join('\n'));
  assert.equal(rLoad.attribution.classification, 'ORDER_OR_LOAD_DOMINATED');

  const rNull = verifyRound1Crossover(makeRound1({ scenario: 'null' }), { pins: PINS });
  assert.equal(rNull.ok, true, rNull.errors.join('\n'));
  assert.equal(rNull.attribution.classification, 'NO_REPRODUCIBLE_SEPARATION');
});

test('P05: Round 2 rest_interval single-factor crossover detects both reversible signal and hysteresis counter-evidence', () => {
  const rev = verifyInterventionRound(
    makeInterventionRound({ roundNumber: 2, factor: 'rest_interval', control: 0, treatment: 60_000, outcome: 'reversible' }),
    { pins: PINS },
  );
  assert.equal(rev.ok, true, rev.errors.join('\n'));
  assert.equal(rev.attribution.classification, 'FACTOR_REVERSIBLE_CROSSOVER_SIGNAL');

  const hyst = verifyInterventionRound(
    makeInterventionRound({ roundNumber: 2, factor: 'rest_interval', control: 0, treatment: 60_000, outcome: 'hysteresis' }),
    { pins: PINS },
  );
  assert.equal(hyst.ok, true, hyst.errors.join('\n'));
  assert.equal(hyst.attribution.classification, 'COUNTER_EVIDENCE_HYSTERESIS_NOT_REVERSIBLE');
});

test('P06: Round 3 extra_observer_switch (ON vs OFF with boundary-only power check) passes and falsifies observer artifact', () => {
  const rd = makeInterventionRound({
    roundNumber: 3,
    factor: 'extra_observer_switch',
    control: true,
    treatment: false,
    outcome: 'null',
  });
  const res = verifyInterventionRound(rd, { pins: PINS });
  assert.equal(res.ok, true, res.errors.join('\n'));
  assert.equal(res.attribution.classification, 'FACTOR_FALSIFIED_NULL');
});

test('P07: Round 2 cold_warm order-confounded crossover registers COUNTER_EVIDENCE_ORDER_CONFOUNDED', () => {
  const rd = makeInterventionRound({
    roundNumber: 2,
    factor: 'cold_warm',
    control: 'cold',
    treatment: 'warm',
    outcome: 'order_confounded',
  });
  const res = verifyInterventionRound(rd, { pins: PINS });
  assert.equal(res.ok, true, res.errors.join('\n'));
  assert.equal(res.attribution.classification, 'COUNTER_EVIDENCE_ORDER_CONFOUNDED');
});

test('P08: full 3-round study and CLI end-to-end verification in isolated external temp dir', () => {
  const study = makeValidStudy();
  const res = verifyDecayStudy(study);
  assert.equal(res.ok, true, res.errors.join('\n'));
  assert.equal(res.verdict, 'VALID_ATTRIBUTION_COMPLETE');
  assert.equal(res.authorizesDefaultChange, false);
  assert.equal(res.presetsCausality, false);

  const workDir = mkdtempSync(join(tmpdir(), 'cr65f-decay-oracle-'));
  try {
    const runDir = join(workDir, 'runA', 'data');
    mkdirSync(runDir, { recursive: true });
    const pinsPath = join(workDir, 'pins.json');
    const studyPath = join(workDir, 'study.json');
    const outPath = join(workDir, 'verdict.json');
    writeFileSync(pinsPath, JSON.stringify(PINS));
    // Omit raw TypedArray outputs in study.json for JSON serialization; keep checkPassed flag.
    const jsonStudy = makeValidStudy();
    delete jsonStudy.preflight.checkReport;
    delete jsonStudy.preflight.cleanReferenceReps;
    writeFileSync(studyPath, JSON.stringify(jsonStudy));

    const run = makeRun({ arm: 'A', decayed: false });
    writeFileSync(join(runDir, 'joined.json'), JSON.stringify(run));
    const outs = makeOutputs();
    for (const f of outs) {
      writeFileSync(join(runDir, `${f.position}.prob`), Buffer.from(f.prob.buffer));
      writeFileSync(join(runDir, `${f.position}.mask`), Buffer.from(f.mask.buffer));
      writeFileSync(join(runDir, `${f.position}.sdf`), Buffer.from(f.sdf.buffer));
    }

    const cli = resolve(import.meta.dirname, 'decay_oracle.mjs');
    const c1 = spawnSync(process.execPath, [cli, '--self-check'], { encoding: 'utf8' });
    assert.equal(c1.status, 0, c1.stderr);
    assert.equal(JSON.parse(c1.stdout).studyId, getSelfCheckContract().studyId);

    const c2 = spawnSync(
      process.execPath,
      [cli, '--run-dir', runDir, '--pins', pinsPath, '--arm', 'A', '--extra-observer', 'on'],
      { encoding: 'utf8' },
    );
    assert.equal(c2.status, 0, c2.stdout + c2.stderr);
    assert.equal(JSON.parse(c2.stdout).ok, true);

    const c3 = spawnSync(
      process.execPath,
      [cli, '--study', studyPath, '--pins', pinsPath, '--out', outPath],
      { encoding: 'utf8' },
    );
    assert.equal(c3.status, 0, c3.stdout + c3.stderr);
    assert.equal(JSON.parse(c3.stdout).verdict, 'VALID_ATTRIBUTION_COMPLETE');
  } finally {
    rmSync(workDir, { recursive: true, force: true });
  }
});

// ===========================================================================
// NEGATIVE / MUTATION DISCRIMINATION SUITE (D01 - D54)
// ===========================================================================

// --- 1. 删一帧 (Drop frame: D01 - D03) ---
test('D01 (drop frame): 11 calls in report instead of 12 is rejected', () => {
  const r = makeRun({ order: '01010101010' });
  const res = verifyDecayRun(r, makeOutputs('01010101010'), { pins: PINS, expectedArm: 'A' });
  assert.equal(res.ok, false);
  assert.equal(res.stopAction, 'STOP_HARD_FAIL');
});

test('D02 (drop frame): only 11 binary output frames provided for 12-call report is rejected', () => {
  const r = makeRun();
  const outs = makeOutputs().slice(0, 11);
  const res = verifyDecayRun(r, outs, { pins: PINS, expectedArm: 'A' });
  assert.equal(res.ok, false);
  assert.match(res.errors.join('\n'), /outputs array length/i);
});

test('D03 (drop frame): droppedCalls=1 or actualRunSuccesses=11 is rejected', () => {
  const r = makeRun();
  r.droppedCalls = 1;
  r.actualRunSuccesses = 11;
  const res = verifyDecayRun(r, null, { pins: PINS, expectedArm: 'A' });
  assert.equal(res.ok, false);
  assert.match(res.errors.join('\n'), /dropped|actualRunSuccesses/i);
});

// --- 2. 换库 / 换探针 / 换模型 (Swap lib/probe/model: D04 - D09) ---
test('D04 (swap lib): swapped onnxruntime.dll SHA-256 is rejected', () => {
  const r = makeRun();
  r.runtime.ortDllSha256 = 'a'.repeat(64);
  const res = verifyDecayRun(r, null, { pins: PINS, expectedArm: 'A' });
  assert.equal(res.ok, false);
  assert.match(res.errors.join('\n'), /unpinned onnxruntime\.dll/i);
});

test('D05 (swap lib): wrong ORT version (1.23.0 != 1.24.4) is rejected', () => {
  const r = makeRun();
  r.runtime.ortVersion = '1.23.0';
  const res = verifyDecayRun(r, null, { pins: PINS, expectedArm: 'A' });
  assert.equal(res.ok, false);
  assert.match(res.errors.join('\n'), /ORT version/i);
});

test('D06 (swap lib): wrong ORT API version (23 != 24) is rejected', () => {
  const r = makeRun();
  r.runtime.ortApiVersion = 23;
  const res = verifyDecayRun(r, null, { pins: PINS, expectedArm: 'A' });
  assert.equal(res.ok, false);
  assert.match(res.errors.join('\n'), /ORT API/i);
});

test('D07 (swap lib): loadedFromOrtDir=false (system DLL hijack) is rejected', () => {
  const r = makeRun();
  r.runtime.loadedFromOrtDir = false;
  const res = verifyDecayRun(r, null, { pins: PINS, expectedArm: 'A' });
  assert.equal(res.ok, false);
  assert.match(res.errors.join('\n'), /loadedFromOrtDir/i);
});

test('D08 (swap probe): unpinned/rebuilt probeSha256 is rejected', () => {
  const r = makeRun({ probeSha256: 'b'.repeat(64) });
  const res = verifyDecayRun(r, null, { pins: PINS, expectedArm: 'A' });
  assert.equal(res.ok, false);
  assert.match(res.errors.join('\n'), /swapped\/unpinned probe/i);
});

test('D09 (swap model/pins): tampered model/DirectML/inputs pins are rejected even if self-consistent', () => {
  const badPins = { ...PINS, modelSha256: 'c'.repeat(64), directML: 'd'.repeat(64) };
  const r = makeRun();
  r.model.sha256 = 'c'.repeat(64);
  const res = verifyDecayRun(r, null, { pins: badPins, expectedArm: 'A' });
  assert.equal(res.ok, false);
  assert.match(res.errors.join('\n'), /frozen #355/i);
});

// --- 3. 换线程与选项 (Swap threads: D10 - D14) ---
test('D10 (swap threads): Arm A (24t) silently executing 12 threads is rejected', () => {
  const r = makeRun({ arm: 'A', effectiveIntraThreads: 12 });
  const res = verifyDecayRun(r, null, { pins: PINS, expectedArm: 'A', expectedThreads: 24 });
  assert.equal(res.ok, false);
  assert.match(res.errors.join('\n'), /effectiveIntraThreads|thread mismatch/i);
});

test('D11 (swap threads): Arm B (12t) silently executing 24 threads is rejected', () => {
  const r = makeRun({ arm: 'B', effectiveIntraThreads: 24 });
  const res = verifyDecayRun(r, null, { pins: PINS, expectedArm: 'B', expectedThreads: 12 });
  assert.equal(res.ok, false);
  assert.match(res.errors.join('\n'), /effectiveIntraThreads|thread mismatch/i);
});

test('D12 (swap threads): SetIntraOpNumThreads setter failure is rejected', () => {
  const r = makeRun();
  r.setters.intraOp.ok = false;
  const res = verifyDecayRun(r, null, { pins: PINS, expectedArm: 'A' });
  assert.equal(res.ok, false);
  assert.match(res.errors.join('\n'), /SetIntraOpNumThreads/i);
});

test('D13 (swap options): interOp != 1 or graphOpt != ORT_ENABLE_BASIC is rejected', () => {
  const r = makeRun();
  r.setters.interOp.value = 2;
  r.setters.graphOpt.level = 'ORT_ENABLE_ALL';
  const res = verifyDecayRun(r, null, { pins: PINS, expectedArm: 'A' });
  assert.equal(res.ok, false);
  assert.match(res.errors.join('\n'), /inter_op|ORT_ENABLE_BASIC/i);
});

test('D14 (swap threads): 24/12/24 triplet with [24, 24, 24] or [24, 12, 12] is rejected', () => {
  const tr = makeTriplet();
  tr.runs[1] = makeRun({ arm: 'A', startedAtMs: tr.runs[1].startedAtMs });
  const res = verifyTriplet241224(tr, { pins: PINS });
  assert.equal(res.ok, false);
  assert.match(res.errors.join('\n'), /arm mismatch|thread mismatch/i);
});

// --- 4. 错顺序 (Wrong sequence: D15 - D19) ---
test('D15 (wrong order): inverted image order 101010101010 is rejected in decay study', () => {
  const r = makeRun({ order: '101010101010' });
  const res = verifyDecayRun(r, makeOutputs('101010101010'), { pins: PINS, expectedArm: 'A' });
  assert.equal(res.ok, false);
  assert.match(res.errors.join('\n'), /010101010101/);
});

test('D16 (wrong order): grouped image order 000000111111 is rejected', () => {
  const r = makeRun({ order: '000000111111' });
  const res = verifyDecayRun(r, null, { pins: PINS, expectedArm: 'A' });
  assert.equal(res.ok, false);
  assert.match(res.errors.join('\n'), /order/i);
});

test('D17 (wrong order): Round 1 without reversal (E1->E2 / E1->E2) is rejected', () => {
  const r1 = makeRound1({ scenario: 'env_locked' });
  r1.triplets[2].environmentId = 'env_coord';
  r1.triplets[3].environmentId = 'env_direct';
  const res = verifyRound1Crossover(r1, { pins: PINS });
  assert.equal(res.ok, false);
  assert.match(res.errors.join('\n'), /crossover order mismatch/i);
});

test('D18 (wrong order): Round 1 with identical environment ids is rejected', () => {
  const r1 = makeRound1({ scenario: 'null' });
  r1.environments[1].id = r1.environments[0].id;
  const res = verifyRound1Crossover(r1, { pins: PINS });
  assert.equal(res.ok, false);
  assert.match(res.errors.join('\n'), /distinct/i);
});

test('D19 (wrong order): overlapping/reordered process timestamps are rejected', () => {
  const tr = makeTriplet();
  tr.runs[1].startedAtMs = tr.runs[0].startedAtMs + 100; // starts before run0 finishes!
  const res = verifyTriplet241224(tr, { pins: PINS });
  assert.equal(res.ok, false);
  assert.match(res.errors.join('\n'), /overlapping/i);
});

// --- 5. 错阈值 (Wrong threshold: D20 - D24) ---
test('D20 (wrong threshold): cross-arm maxAbsProb = 2e-5 > 1e-5 is rejected', () => {
  const tr = makeTriplet({ withOutputs: true });
  tr.outputs[1][0].prob[100] = Math.min(1, tr.outputs[1][0].prob[100] + 2e-5);
  // Keep repeat consistency across img0 calls in run1 so cross-arm threshold specifically triggers.
  for (let i = 0; i < 12; i += 2) {
    tr.outputs[1][i].prob[100] = tr.outputs[1][0].prob[100];
  }
  const res = verifyTriplet241224(tr, { pins: PINS });
  assert.equal(res.ok, false);
  assert.match(res.errors.join('\n'), /maxAbsProb/i);
});

test('D21 (wrong threshold): prob crossing 0.5 within 1e-5 triggers probThresholdFlips rejection', () => {
  const tr = makeTriplet();
  tr.parityMetrics12vs24 = {
    image0: { maxAbsProb: 1e-6, probThresholdFlips: 1, maskFlips: 0, maxAbsSdf: 0 },
    image1: { maxAbsProb: 0, probThresholdFlips: 0, maskFlips: 0, maxAbsSdf: 0 },
  };
  const res = verifyTriplet241224(tr, { pins: PINS });
  assert.equal(res.ok, false);
  assert.match(res.errors.join('\n'), /prob >=0\.5 flips/i);
});

test('D22 (wrong threshold): cross-arm maxAbsSdf = 1/384 > 0.002 is rejected', () => {
  const tr = makeTriplet();
  tr.parityMetrics12vs24 = {
    image0: { maxAbsProb: 0, probThresholdFlips: 0, maskFlips: 0, maxAbsSdf: 1 / 384 },
    image1: { maxAbsProb: 0, probThresholdFlips: 0, maskFlips: 0, maxAbsSdf: 0 },
  };
  const res = verifyTriplet241224(tr, { pins: PINS });
  assert.equal(res.ok, false);
  assert.match(res.errors.join('\n'), /maxAbsSdf/i);
});

test('D23 (wrong threshold): foreground salience outside [5%, 80%] is rejected', () => {
  const tinyProb = new Float32Array(MODEL_EDGE * MODEL_EDGE);
  // Tiny 32x32 square (~0.1% area -> passes ellipse min 0.1%? Make 96x96 -> ~0.88% < 5%).
  for (let y = 400; y < 500; y += 1) {
    for (let x = 400; x < 500; x += 1) tinyProb[y * MODEL_EDGE + x] = 1.0;
  }
  const tinyTruth = maskFromProbability(tinyProb, MODEL_EDGE, MODEL_EDGE, WORKING_LONG_EDGE, WORKING_LONG_EDGE);
  assert.equal(tinyTruth.ellipseSubstituted, false);
  const outs = makeOutputs();
  for (let i = 0; i < 12; i += 2) {
    outs[i].prob = new Float32Array(tinyProb);
    outs[i].mask = new Uint8Array(tinyTruth.smoothedThresholdMask);
    outs[i].sdf = new Float32Array(tinyTruth.sdf);
  }
  const r = makeRun();
  const res = verifyDecayRun(r, outs, { pins: PINS, expectedArm: 'A' });
  assert.equal(res.ok, false);
  assert.match(res.errors.join('\n'), /foreground fraction/i);
});

test('D24 (wrong threshold): tampered #355 long-stall threshold or omitted stall position is rejected', () => {
  const r = makeRun({ decayed: true });
  r.reportedStallDefinition = { multiplier: 3.0, minMs: 2500 };
  r.reportedStallPositions = [];
  const res = verifyDecayRun(r, null, { pins: PINS, expectedArm: 'A' });
  assert.equal(res.ok, false);
  assert.match(res.errors.join('\n'), /long-stall|reportedStallPositions/i);
});

// --- 6. 翻转mask (Flipped mask: D25 - D27) ---
test('D25 (flipped mask): single-pixel flip in 384x384 N.mask is rejected', () => {
  const outs = makeOutputs();
  const flipIdx = 50 * WORKING_LONG_EDGE + 50;
  for (let i = 0; i < 12; i += 2) {
    outs[i].mask[flipIdx] ^= 1;
  }
  const r = makeRun();
  const res = verifyDecayRun(r, outs, { pins: PINS, expectedArm: 'A' });
  assert.equal(res.ok, false);
  assert.match(res.errors.join('\n'), /N\.mask disagrees/i);
});

test('D26 (flipped mask): fully inverted mask (1 - mask) is rejected', () => {
  const outs = makeOutputs();
  for (let i = 0; i < 12; i += 2) {
    for (let k = 0; k < outs[i].mask.length; k += 1) outs[i].mask[k] ^= 1;
  }
  const r = makeRun();
  const res = verifyDecayRun(r, outs, { pins: PINS, expectedArm: 'A' });
  assert.equal(res.ok, false);
  assert.match(res.errors.join('\n'), /N\.mask disagrees/i);
});

test('D27 (flipped mask / silent substitution): silent ellipse fallback SDF is rejected', () => {
  const outs = makeOutputs();
  for (let i = 0; i < 12; i += 2) {
    outs[i].sdf = new Float32Array(ELLIPSE_384);
  }
  const r = makeRun();
  const res = verifyDecayRun(r, outs, { pins: PINS, expectedArm: 'A' });
  assert.equal(res.ok, false);
  assert.match(res.errors.join('\n'), /silent ellipse substitution/i);
});

// --- 7. 伪恢复 (Fake recovery: D28 - D32) ---
test('D28 (fake recovery): check-mode recovery with drifted output is rejected', () => {
  const study = makeValidStudy();
  study.preflight.checkReport.recovery.outputs.prob[0] = 0.99;
  const res = verifyDecayStudy(study);
  assert.equal(res.ok, false);
  assert.match(res.errors.join('\n'), /recovery/i);
});

test('D29 (fake recovery): 24/12/24 restore-24 run with output drift vs first-24 is rejected', () => {
  const tr = makeTriplet({ withOutputs: true });
  // Mutate a single pixel in run2 (restore-24) prob by 1e-6 (below 1e-5, still fails bitwise restore!)
  for (let i = 0; i < 12; i += 2) {
    tr.outputs[2][i].prob[0] = Math.fround(tr.outputs[2][i].prob[0] + 1e-6);
  }
  const res = verifyTriplet241224(tr, { pins: PINS });
  assert.equal(res.ok, false);
  assert.match(res.errors.join('\n'), /fake\/drifted restoration/i);
});

test('D30 (fake recovery): 24/12/24 restore-24 leaks CLEARROLL_ORT_THREADS=12 is rejected', () => {
  const tr = makeTriplet();
  tr.runs[2].env.CLEARROLL_ORT_THREADS = '12';
  const res = verifyTriplet241224(tr, { pins: PINS });
  assert.equal(res.ok, false);
  assert.match(res.errors.join('\n'), /fake 24->12->24 env restoration/i);
});

test('D31 (fake recovery): R2 reversible intervention restore step keeps treatment factorLevel is rejected', () => {
  const r2 = makeInterventionRound({
    roundNumber: 2,
    factor: 'launch_env_factor',
    control: 'job_off',
    treatment: 'job_on',
  });
  r2.sequences[0].steps[2].factorLevel = 'job_on'; // did not revert!
  const res = verifyInterventionRound(r2, { pins: PINS });
  assert.equal(res.ok, false);
  assert.match(res.errors.join('\n'), /fake restoration/i);
});

test('D32 (fake recovery): R2 restore step mutates system settings or drifts fingerprint is rejected', () => {
  const r2 = makeInterventionRound({ roundNumber: 2, factor: 'cold_warm', control: 'cold', treatment: 'warm' });
  r2.sequences[0].steps[2].run.systemSettingsMutated = true;
  r2.sequences[0].steps[2].run.outputFingerprints = [['0'.repeat(64), '0'.repeat(64), '0'.repeat(64)], CLEAN_FINGERPRINTS[1]];
  const res = verifyInterventionRound(r2, { pins: PINS });
  assert.equal(res.ok, false);
  assert.match(res.errors.join('\n'), /system settings mutation|fingerprints disagree/i);
});

// --- 8. 超预算 (Budget exceeded: D33 - D38) ---
test('D33 (budget): single-process outerWallMs > 240s is rejected', () => {
  const r = makeRun({ decayed: true, stallRunMs: 28_000.0 });
  const res = verifyDecayRun(r, null, { pins: PINS, expectedArm: 'A' });
  assert.equal(res.ok, false);
  assert.match(res.errors.join('\n'), /timeout budget/i);
});

test('D34 (budget): single-process peakWorkingSetBytes > 6 GiB is rejected', () => {
  const r = makeRun({ peakWorkingSetBytes: 7 * 1024 * 1024 * 1024 });
  const res = verifyDecayRun(r, null, { pins: PINS, expectedArm: 'A' });
  assert.equal(res.ok, false);
  assert.match(res.errors.join('\n'), /6 GiB/i);
});

test('D35 (budget): per-run logBytes > 2 MiB is rejected', () => {
  const r = makeRun({ logBytes: LOG_BUDGET_BYTES + 1 });
  const res = verifyDecayRun(r, null, { pins: PINS, expectedArm: 'A' });
  assert.equal(res.ok, false);
  assert.match(res.errors.join('\n'), /2 MiB/i);
});

test('D36 (budget): batchElapsedMs > 3600s is rejected', () => {
  const study = makeValidStudy();
  study.batchStatus.batchElapsedMs = 3_600_001;
  const res = verifyDecayStudy(study);
  assert.equal(res.ok, false);
  assert.match(res.errors.join('\n'), /3600s/i);
});

test('D37 (budget): diskUsedBytes > 16 GiB is rejected', () => {
  const study = makeValidStudy();
  study.batchStatus.diskUsedBytes = 17 * 1024 * 1024 * 1024;
  const res = verifyDecayStudy(study);
  assert.equal(res.ok, false);
  assert.match(res.errors.join('\n'), /16 GiB/i);
});

test('D38 (budget): more than 3 rounds (4 rounds) is rejected', () => {
  const study = makeValidStudy();
  const r4 = makeInterventionRound({ roundNumber: 4, factor: 'cold_warm', control: 'cold', treatment: 'warm' });
  study.rounds.push(r4);
  const res = verifyDecayStudy(study);
  assert.equal(res.ok, false);
  assert.match(res.errors.join('\n'), /max allowed rounds/i);
});

// --- 9. 隐藏等待 (Hidden wait: D39 - D43) ---
test('D39 (hidden wait L1): in-call unexplained overhead > 250 ms is rejected', () => {
  const r = makeRun({ inCallOverheadMs: 600.0 });
  const res = verifyDecayRun(r, null, { pins: PINS, expectedArm: 'A' });
  assert.equal(res.ok, false);
  assert.match(res.errors.join('\n'), /hidden wait \(L1 in-call\)/i);
});

test('D40 (hidden wait L2): intra-run hidden pause between call 3 and call 4 is rejected', () => {
  const r = makeRun();
  // Inject a 3-second hidden sleep before call 4 (elapsedMs shifts by +3000ms from call 4 onward).
  for (let i = 3; i < r.calls.length; i += 1) {
    r.calls[i].elapsedMs += 3000.0;
  }
  r.timing.outerWallMs += 3000.0;
  const res = verifyDecayRun(r, null, { pins: PINS, expectedArm: 'A' });
  assert.equal(res.ok, false);
  assert.match(res.errors.join('\n'), /hidden wait \(L2/i);
});

test('D41 (hidden wait L3): outer wrapper hidden sleep (outerWallMs - primaryMs > 15s) is rejected', () => {
  const r = makeRun({ outerWrapperMs: 25_000.0 });
  const res = verifyDecayRun(r, null, { pins: PINS, expectedArm: 'A' });
  assert.equal(res.ok, false);
  assert.match(res.errors.join('\n'), /hidden wait \(L3 outer wrapper\)/i);
});

test('D42 (hidden wait L4): undeclared 45s cool-down gap between consecutive runs is rejected', () => {
  const tr = makeTriplet({ gapMs: 0 });
  tr.runs[1].startedAtMs += 45_000;
  tr.runs[2].startedAtMs += 45_000;
  const res = verifyTriplet241224(tr, { pins: PINS });
  assert.equal(res.ok, false);
  assert.match(res.errors.join('\n'), /hidden wait \(L4 inter-run\)/i);
});

test('D43 (hidden wait / protocol gap L4b): planned 60s rest interval cut short to 10s is rejected', () => {
  const r2 = makeInterventionRound({
    roundNumber: 2,
    factor: 'rest_interval',
    control: 0,
    treatment: 60_000,
  });
  // Cut short the gap before step1b (planned 60s) to 10s.
  const prev = r2.sequences[0].steps[0].run;
  r2.sequences[0].steps[1].run.startedAtMs = prev.startedAtMs + prev.timing.outerWallMs + 10_000;
  const res = verifyInterventionRound(r2, { pins: PINS });
  assert.equal(res.ok, false);
  assert.match(res.errors.join('\n'), /cut short/i);
});

// --- 10. 资源干扰与停批策略 (Interference & stop-batch: D44 - D48) ---
test('D44 (interference): 10-sample residual mean >= 40 pp triggers STOP_INTERFERENCE_INVALIDATE', () => {
  const hotSamples = makeSamples(14, { busy: 95, own: 50, ac: 1 }); // residual = 45 pp >= 40
  const r = makeRun({ samples: hotSamples });
  const res = verifyDecayRun(r, null, { pins: PINS, expectedArm: 'A' });
  assert.equal(res.ok, false);
  assert.equal(res.stopAction, 'STOP_INTERFERENCE_INVALIDATE');
  assert.match(res.interferenceErrors.join('\n'), /45\.00 pp >= 40 pp/);
});

test('D45 (interference / power): AC power loss (ac=0) triggers STOP_HARD_FAIL', () => {
  const acLostSamples = makeSamples(12, { busy: 60, own: 50, ac: 1 });
  acLostSamples[5][5] = 0;
  const r = makeRun({ samples: acLostSamples });
  const res = verifyDecayRun(r, null, { pins: PINS, expectedArm: 'A' });
  assert.equal(res.ok, false);
  assert.equal(res.stopAction, 'STOP_HARD_FAIL');
  assert.match(res.hardErrors.join('\n'), /AC power lost/i);
});

test('D46 (stop-batch): interference rerunCount > 1 is rejected', () => {
  const study = makeValidStudy();
  study.batchStatus.rerunCount = 2;
  const res = verifyDecayStudy(study);
  assert.equal(res.ok, false);
  assert.match(res.errors.join('\n'), /rerunCount/i);
});

test('D47 (stop-batch): cherry-picking / continuing after anomaly is rejected', () => {
  const study = makeValidStudy();
  study.batchStatus.droppedRuns = 1;
  study.batchStatus.stoppedImmediately = false;
  const res = verifyDecayStudy(study);
  assert.equal(res.ok, false);
  assert.match(res.errors.join('\n'), /droppedRuns|stoppedImmediately/i);
});

test('D48 (observer switch): extraObserverEnabled=false carrying polling samples or missing boundary power is rejected', () => {
  const r = makeRun({ extraObserverEnabled: false });
  r.telemetry.samples = makeSamples(5);
  delete r.telemetry.boundaryPower;
  const res = verifyDecayRun(r, null, {
    pins: PINS,
    expectedArm: 'A',
    expectedExtraObserver: false,
  });
  assert.equal(res.ok, false);
  assert.match(res.errors.join('\n'), /must not carry continuous polling|boundaryPower/i);
});

// --- 11. 单变量、反证、非预设与脱敏保护 (Design & Policy Guards: D49 - D54) ---
test('D49 (single variable): manipulating 2 variables in one round is rejected', () => {
  const r2 = makeInterventionRound({ roundNumber: 2, factor: 'rest_interval' });
  r2.manipulatedVariables = ['rest_interval', 'extra_observer_switch'];
  const res = verifyInterventionRound(r2, { pins: PINS });
  assert.equal(res.ok, false);
  assert.match(res.errors.join('\n'), /exactly 1 variable/i);
});

test('D50 (single variable): stealth change to a fixed non-manipulated control is rejected', () => {
  const r2 = makeInterventionRound({ roundNumber: 2, factor: 'rest_interval' });
  r2.sequences[0].steps[1].controlSnapshot.coldWarmState = 'cold'; // silently changed!
  const res = verifyInterventionRound(r2, { pins: PINS });
  assert.equal(res.ok, false);
  assert.match(res.errors.join('\n'), /multi-variable contamination/i);
});

test('D51 (crossover): R2 without reverse order (only control->treatment) is rejected', () => {
  const r2 = makeInterventionRound({ roundNumber: 2, factor: 'launch_env_factor', control: 'a', treatment: 'b' });
  r2.sequences[1] = r2.sequences[0]; // duplicate forward order, no reverse crossover!
  const res = verifyInterventionRound(r2, { pins: PINS });
  assert.equal(res.ok, false);
  assert.match(res.errors.join('\n'), /crossover incomplete/i);
});

test('D52 (CPU ratio != threads): equating CPU/wall ratio with thread count is rejected', () => {
  const study = makeValidStudy();
  study.claimsCpuRatioAsThreadCount = true;
  const res = verifyDecayStudy(study);
  assert.equal(res.ok, false);
  assert.match(res.errors.join('\n'), /never worker thread count/i);
});

test('D53 (non-presumption): presetting causality, claiming product gain, or authorizing default change is rejected', () => {
  const study = makeValidStudy();
  study.presetsCausality = true;
  study.claimsProductGain = true;
  study.authorizesDefaultChange = true;
  const res = verifyDecayStudy(study);
  assert.equal(res.ok, false);
  assert.match(res.errors.join('\n'), /presetsCausality|claimsProductGain|default changes/i);
});

test('D54 (sanitization): local user path or machine hostname leaked in report is rejected', () => {
  const r = makeRun();
  const fakeUserPath = ['C:', 'Users', 'SyntheticUser', 'probe.log'].join('\\');
  const fakeHost = ['LAP', 'TOP-SYN1234'].join('');
  r.notes = `saved under ${fakeUserPath} on ${fakeHost}`;
  const res = verifyDecayRun(r, null, { pins: PINS, expectedArm: 'A' });
  assert.equal(res.ok, false);
  assert.match(res.errors.join('\n'), /local path or hostname leaked/i);
});
