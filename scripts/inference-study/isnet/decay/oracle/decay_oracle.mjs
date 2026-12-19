// Independent verifier, interference screener, hidden-wait detector, and
// non-presumptive crossover attribution engine for CR-65F-ISNET-DECAY-80D7.
// Pure JavaScript (Node built-ins + frozen #355 oracle imports only).

import { createHash } from 'node:crypto';
import { readFileSync, writeFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import {
  MODEL_EDGE,
  THRESHOLDS,
  WORKING_LONG_EDGE,
  compareByteMasks,
  compareFloatArrays,
} from '../../oracle/pipeline_truth.mjs';
import {
  LONG_STALL_MIN_MS,
  LONG_STALL_MULTIPLIER,
  MEASURE_CALL_COUNT,
  PEAK_WORKING_SET_BUDGET_BYTES,
  PINNED_ORT_API_VERSION,
  PINNED_ORT_VERSION,
  PROCESS_TIMEOUT_MS,
  detectLongStalls,
  loadRunOutputsFromDir,
  verifyCheckModeReport,
  verifyCrossArmParity,
  verifyRun,
} from '../../oracle/run_oracle.mjs';
import {
  BATCH_TIMEOUT_MS,
  DISK_BUDGET_BYTES,
  median,
} from '../../oracle/stats_oracle.mjs';
import { pins as FROZEN_ISNET_PINS } from '../../replay.mjs';

export const DECAY_PINS = Object.freeze({
  ortVersion: PINNED_ORT_VERSION,
  ortApiVersion: PINNED_ORT_API_VERSION,
  ortDllSha256: FROZEN_ISNET_PINS.ortDllSha256,
  directML: FROZEN_ISNET_PINS.directML,
  modelName: 'isnet-general-use.onnx',
  modelBytes: 178_648_008,
  modelSha256: FROZEN_ISNET_PINS.modelSha256,
  inputs: Object.freeze([...FROZEN_ISNET_PINS.inputs]),
});

export const DECAY_ORDER = '010101010101';
export const MAX_ROUNDS = 3;
export const TRIPLET_THREADS = Object.freeze([24, 12, 24]);
export const FOREGROUND_MIN_FRACTION = 0.05;
export const FOREGROUND_MAX_FRACTION = 0.80;
export const LOG_BUDGET_BYTES = 2 * 1024 * 1024;
export const RESIDUAL_WINDOW_SIZE = 10;
export const RESIDUAL_MEAN_LIMIT_PP = 40.0;
export const MAX_INTERFERENCE_RERUNS = 1;

// Four-layer hidden-wait bounds (calibrated against #355 real probe behavior).
export const MAX_IN_CALL_OVERHEAD_MS = 250.0;
export const MAX_POSTPROCESS_SPLIT_DIFF_MS = 0.05;
export const MAX_INTRA_RUN_GAP_MS = 250.0;
export const MAX_INTRA_RUN_TOTAL_GAP_MS = 1000.0;
export const MAX_OUTER_WRAPPER_OVERHEAD_MS = 15_000.0;
export const INTER_RUN_GAP_OVER_TOL_MS = 15_000.0;
export const INTER_RUN_GAP_UNDER_TOL_MS = 500.0;
export const MAX_OVERLAP_TOL_MS = 50.0;

// Descriptive decay-regime and crossover separation thresholds (non-presumptive).
export const DECAY_LATE_RUN_THRESHOLD_MS = 3000.0;
export const NON_DECAY_LATE_RUN_MAX_MS = 1500.0;
export const EFFECT_SEPARATION_PCT = 20.0;
export const REVERSIBILITY_RESTORE_TOL_PCT = 20.0;

export const ALLOWED_INTERVENTION_FACTORS = Object.freeze([
  'launch_env_factor',
  'cold_warm',
  'rest_interval',
  'extra_observer_switch',
]);

const SHA256_RE = /^[a-f0-9]{64}$/;
const LOCAL_PATH_RE =
  /(?:[A-Za-z]:[\\/]+Users[\\/]+(?!me\b|you\b|user\b|runneradmin\b|<)|\b(?:DESKTOP|LAPTOP)-[A-Z0-9]{5,}\b|\/Users\/[^/\s]+|\/home\/[^/\s]+)/i;

function checkNoLocalPaths(value, pathPrefix, errors) {
  if (typeof value === 'string') {
    if (LOCAL_PATH_RE.test(value)) {
      errors.push(`local path or hostname leaked in ${pathPrefix}`);
    }
    return;
  }
  if (Array.isArray(value)) {
    for (let i = 0; i < value.length; i += 1) {
      checkNoLocalPaths(value[i], `${pathPrefix}[${i}]`, errors);
    }
    return;
  }
  if (value && typeof value === 'object') {
    for (const [k, v] of Object.entries(value)) {
      checkNoLocalPaths(v, pathPrefix ? `${pathPrefix}.${k}` : k, errors);
    }
  }
}

function checkPolicyGuards(obj, label, errors) {
  if (!obj || typeof obj !== 'object') return;
  if (obj.authorizesDefaultChange === true || obj.recommendsDefaultChange === true) {
    errors.push(`${label}: exploratory decay study must never authorize or recommend default changes`);
  }
  if (obj.presetsCausality === true) {
    errors.push(`${label}: presetsCausality=true violates non-presumption policy`);
  }
  if (obj.claimsProductGain === true) {
    errors.push(`${label}: claimsProductGain=true violates non-presumption policy`);
  }
  if (obj.claimsCpuRatioAsThreadCount === true || obj.equatesCpuRatioToThreads === true) {
    errors.push(`${label}: CPU time / wall ratio is a utilization diagnostic, never worker thread count`);
  }
  if (obj.systemSettingsMutated === true) {
    errors.push(`${label}: system settings mutation is forbidden`);
  }
}

function sha256Buffer(view) {
  return createHash('sha256')
    .update(Buffer.from(view.buffer, view.byteOffset, view.byteLength))
    .digest('hex');
}

export function computeOutputFingerprints(repMap) {
  return [0, 1].map((id) => {
    const rep = repMap.get(id);
    if (!rep) return null;
    return [sha256Buffer(rep.prob), sha256Buffer(rep.mask), sha256Buffer(rep.sdf)];
  });
}

function verifyFrozenPinsObject(pins, errors, requireFrozenIsnetPins = true) {
  if (!pins || typeof pins !== 'object') {
    errors.push('pins object is required');
    return;
  }
  if (!SHA256_RE.test(pins.ortDllSha256 ?? '')) {
    errors.push(`invalid pins.ortDllSha256: ${pins.ortDllSha256}`);
  } else if (requireFrozenIsnetPins && pins.ortDllSha256 !== DECAY_PINS.ortDllSha256) {
    errors.push(`pins.ortDllSha256 disagrees with frozen #355 ORT 1.24.4 digest`);
  }
  if (!SHA256_RE.test(pins.modelSha256 ?? '')) {
    errors.push(`invalid pins.modelSha256: ${pins.modelSha256}`);
  } else if (requireFrozenIsnetPins && pins.modelSha256 !== DECAY_PINS.modelSha256) {
    errors.push(`pins.modelSha256 disagrees with frozen #355 ISNet model digest`);
  }
  if (pins.directML !== undefined) {
    if (!SHA256_RE.test(pins.directML)) {
      errors.push(`invalid pins.directML: ${pins.directML}`);
    } else if (requireFrozenIsnetPins && pins.directML !== DECAY_PINS.directML) {
      errors.push(`pins.directML disagrees with frozen #355 DirectML digest`);
    }
  } else if (requireFrozenIsnetPins) {
    errors.push('missing pins.directML digest');
  }
  if (pins.inputs !== undefined) {
    if (!Array.isArray(pins.inputs) || pins.inputs.length !== 2) {
      errors.push('pins.inputs must contain exactly 2 SHA-256 digests');
    } else {
      for (const i of [0, 1]) {
        if (!SHA256_RE.test(pins.inputs[i] ?? '')) {
          errors.push(`invalid pins.inputs[${i}]`);
        } else if (requireFrozenIsnetPins && pins.inputs[i] !== DECAY_PINS.inputs[i]) {
          errors.push(`pins.inputs[${i}] disagrees with frozen seed-65080 input digest`);
        }
      }
    }
  } else if (requireFrozenIsnetPins) {
    errors.push('missing pins.inputs digests');
  }
  if (pins.probeSha256 !== undefined && !SHA256_RE.test(pins.probeSha256)) {
    errors.push(`invalid pins.probeSha256: ${pins.probeSha256}`);
  }
}

export function screenTelemetry(report, options = {}) {
  const hardErrors = [];
  const interferenceErrors = [];
  const extraObserverEnabled =
    options.expectedExtraObserver ?? report.extraObserverEnabled ?? true;

  if (
    options.expectedExtraObserver !== undefined &&
    report.extraObserverEnabled !== undefined &&
    report.extraObserverEnabled !== options.expectedExtraObserver
  ) {
    hardErrors.push(
      `extraObserverEnabled mismatch: got ${report.extraObserverEnabled}, expected ${options.expectedExtraObserver}`,
    );
  }

  const telemetry = report.telemetry ?? {};
  const samples = Array.isArray(telemetry.samples)
    ? telemetry.samples
    : Array.isArray(report.samples)
      ? report.samples
      : [];

  let maxResidualWindowMean = null;
  let maxResidualWindowEndIndex = null;
  let minAc = null;

  if (extraObserverEnabled === false) {
    if (telemetry.pollingDisabledConfirmed !== true) {
      hardErrors.push(
        'extraObserverEnabled=false requires telemetry.pollingDisabledConfirmed === true',
      );
    }
    if (samples.length !== 0) {
      hardErrors.push(
        `extraObserverEnabled=false must not carry continuous polling samples (got ${samples.length})`,
      );
    }
    const bp = telemetry.boundaryPower;
    if (!bp || typeof bp !== 'object') {
      hardErrors.push('extraObserverEnabled=false requires telemetry.boundaryPower {startAc, endAc}');
    } else {
      if (!Number.isInteger(bp.startAc) || !Number.isInteger(bp.endAc)) {
        hardErrors.push('telemetry.boundaryPower startAc/endAc must be integers');
      } else if (bp.startAc === 0 || bp.endAc === 0) {
        hardErrors.push(`AC power lost at boundary (startAc=${bp.startAc}, endAc=${bp.endAc})`);
      }
      minAc = Math.min(bp.startAc ?? 0, bp.endAc ?? 0);
    }
  } else {
    if (samples.length === 0) {
      hardErrors.push('extraObserverEnabled=true requires non-empty OS telemetry samples');
    } else {
      const residuals = [];
      for (let i = 0; i < samples.length; i += 1) {
        const s = samples[i];
        if (!Array.isArray(s) || s.length < 6) {
          hardErrors.push(`telemetry sample[${i}] malformed (expected 6-element row [t,busy,own,ws,mhz,ac])`);
          continue;
        }
        const [t, busy, own, ws, , ac] = s;
        if (!Number.isFinite(t) || !Number.isFinite(busy) || !Number.isFinite(own) || !Number.isFinite(ws)) {
          hardErrors.push(`telemetry sample[${i}] contains non-finite numbers`);
          continue;
        }
        if (ac === 0) {
          hardErrors.push(`AC power lost at telemetry sample[${i}] (t=${t} ms)`);
        }
        if (minAc === null || ac < minAc) minAc = ac;
        residuals.push(busy - own);
      }

      if (residuals.length >= RESIDUAL_WINDOW_SIZE) {
        for (let end = RESIDUAL_WINDOW_SIZE - 1; end < residuals.length; end += 1) {
          let sum = 0;
          for (let k = end - RESIDUAL_WINDOW_SIZE + 1; k <= end; k += 1) {
            sum += residuals[k];
          }
          const mean = sum / RESIDUAL_WINDOW_SIZE;
          if (maxResidualWindowMean === null || mean > maxResidualWindowMean) {
            maxResidualWindowMean = mean;
            maxResidualWindowEndIndex = end;
          }
        }
        if (maxResidualWindowMean !== null && maxResidualWindowMean >= RESIDUAL_MEAN_LIMIT_PP) {
          interferenceErrors.push(
            `external competing load detected: 10-sample residual mean ${maxResidualWindowMean.toFixed(2)} pp >= ${RESIDUAL_MEAN_LIMIT_PP} pp (window ending at sample ${maxResidualWindowEndIndex})`,
          );
        }
      }
    }

    // Check per-call load snapshots if attached.
    const calls = Array.isArray(report.calls) ? report.calls : [];
    for (let i = 0; i < calls.length; i += 1) {
      const ld = calls[i]?.load;
      if (ld !== undefined && ld !== null) {
        if (!Number.isFinite(ld.busy) || !Number.isFinite(ld.own)) {
          hardErrors.push(`call ${i + 1}: non-finite load.busy/own`);
        }
        if (ld.ac === 0) {
          hardErrors.push(`call ${i + 1}: AC power lost in call.load`);
        }
      }
    }
  }

  if (report.acPowerLost === true || telemetry.acPowerLost === true) {
    hardErrors.push('AC power loss flag is true');
  }
  if (report.competingHeavyJob === true || telemetry.competingHeavyJob === true) {
    interferenceErrors.push('external competingHeavyJob flag is true');
  }

  return {
    ok: hardErrors.length === 0 && interferenceErrors.length === 0,
    extraObserverEnabled,
    hardErrors,
    interferenceErrors,
    sampleCount: samples.length,
    maxResidualWindowMean,
    maxResidualWindowEndIndex,
    minAc,
  };
}

export function checkHiddenWaitsInRun(report, options = {}) {
  const errors = [];
  const maxInCallOverheadMs = options.maxInCallOverheadMs ?? MAX_IN_CALL_OVERHEAD_MS;
  const maxIntraRunGapMs = options.maxIntraRunGapMs ?? MAX_INTRA_RUN_GAP_MS;
  const maxIntraRunTotalGapMs = options.maxIntraRunTotalGapMs ?? MAX_INTRA_RUN_TOTAL_GAP_MS;
  const maxOuterWrapperOverheadMs =
    options.maxOuterWrapperOverheadMs ?? MAX_OUTER_WRAPPER_OVERHEAD_MS;

  const timing = report?.timing ?? {};
  const sessionOpenMs = timing.sessionOpenMs;
  const outerWallMs = timing.outerWallMs;
  const calls = Array.isArray(report?.calls) ? report.calls : [];

  let maxInCallOverhead = 0;
  let maxIntraGap = 0;
  let totalIntraGap = null;
  let outerWrapperOverhead = null;

  if (Number.isFinite(sessionOpenMs) && calls.length > 0) {
    let prevElapsed = sessionOpenMs;
    let sumFullCall = 0;

    for (let i = 0; i < calls.length; i += 1) {
      const c = calls[i];
      const pos = i + 1;

      if (
        Number.isFinite(c.preprocessMs) &&
        Number.isFinite(c.runMs) &&
        Number.isFinite(c.postprocessMs) &&
        Number.isFinite(c.fullCallMs)
      ) {
        const partSum = c.preprocessMs + c.runMs + c.postprocessMs;
        const overhead = c.fullCallMs - partSum;
        if (overhead > maxInCallOverhead) maxInCallOverhead = overhead;
        if (overhead > maxInCallOverheadMs) {
          errors.push(
            `hidden wait (L1 in-call) at call ${pos}: fullCallMs - (preprocess+run+postprocess) = ${overhead.toFixed(2)} ms > ${maxInCallOverheadMs} ms`,
          );
        }
        sumFullCall += c.fullCallMs;
      }

      if (c.normalizeMs !== undefined || c.maskMs !== undefined) {
        if (!Number.isFinite(c.normalizeMs) || c.normalizeMs <= 0) {
          errors.push(`call ${pos}: invalid normalizeMs ${c.normalizeMs}`);
        }
        if (!Number.isFinite(c.maskMs) || c.maskMs <= 0) {
          errors.push(`call ${pos}: invalid maskMs ${c.maskMs}`);
        }
        if (
          Number.isFinite(c.normalizeMs) &&
          Number.isFinite(c.maskMs) &&
          Number.isFinite(c.postprocessMs) &&
          Math.abs(c.postprocessMs - (c.normalizeMs + c.maskMs)) > MAX_POSTPROCESS_SPLIT_DIFF_MS
        ) {
          errors.push(
            `hidden wait / timing split mismatch at call ${pos}: postprocessMs (${c.postprocessMs}) != normalizeMs + maskMs (${c.normalizeMs + c.maskMs})`,
          );
        }
      }

      if (!Number.isFinite(c.elapsedMs)) {
        errors.push(`call ${pos}: missing finite elapsedMs required for hidden-wait verification`);
      } else if (Number.isFinite(c.fullCallMs)) {
        const gap = c.elapsedMs - (prevElapsed + c.fullCallMs);
        if (gap < -0.5) {
          errors.push(
            `call ${pos}: non-monotonic elapsedMs rewind (gap=${gap.toFixed(2)} ms)`,
          );
        }
        if (gap > maxIntraGap) maxIntraGap = gap;
        if (gap > maxIntraRunGapMs) {
          errors.push(
            `hidden wait (L2 intra-run) before/around call ${pos}: unaccounted inter-call gap ${gap.toFixed(2)} ms > ${maxIntraRunGapMs} ms`,
          );
        }
        if (Number.isFinite(outerWallMs) && c.elapsedMs > outerWallMs + 1.0) {
          errors.push(
            `call ${pos}: elapsedMs (${c.elapsedMs}) exceeds outerWallMs (${outerWallMs})`,
          );
        }
        prevElapsed = c.elapsedMs;
      }
    }

    const lastElapsed = calls[calls.length - 1]?.elapsedMs;
    const primaryMs = sessionOpenMs + sumFullCall;
    if (Number.isFinite(lastElapsed) && Number.isFinite(primaryMs)) {
      totalIntraGap = lastElapsed - primaryMs;
      if (totalIntraGap < -1.0) {
        errors.push(`cumulative elapsedMs (${lastElapsed}) < primaryMs (${primaryMs})`);
      } else if (totalIntraGap > maxIntraRunTotalGapMs) {
        errors.push(
          `hidden wait (L2 cumulative intra-run): calls[last].elapsedMs - primaryMs = ${totalIntraGap.toFixed(2)} ms > ${maxIntraRunTotalGapMs} ms`,
        );
      }
    }

    if (Number.isFinite(outerWallMs) && Number.isFinite(primaryMs)) {
      outerWrapperOverhead = outerWallMs - primaryMs;
      if (outerWrapperOverhead > maxOuterWrapperOverheadMs) {
        errors.push(
          `hidden wait (L3 outer wrapper): outerWallMs - primaryMs = ${outerWrapperOverhead.toFixed(2)} ms > ${maxOuterWrapperOverheadMs} ms`,
        );
      }
    }
  }

  return {
    ok: errors.length === 0,
    errors,
    metrics: {
      maxInCallOverheadMs: maxInCallOverhead,
      maxIntraRunGapMs: maxIntraGap,
      totalIntraRunGapMs: totalIntraGap,
      outerWrapperOverheadMs: outerWrapperOverhead,
    },
  };
}

export function checkInterRunGap(prevRun, nextRun, plannedGapMs = 0, label = 'inter-run', options = {}) {
  const errors = [];
  const overTol = options.overTolMs ?? INTER_RUN_GAP_OVER_TOL_MS;
  const underTol = options.underTolMs ?? INTER_RUN_GAP_UNDER_TOL_MS;
  const overlapTol = options.overlapTolMs ?? MAX_OVERLAP_TOL_MS;

  const prevStart = prevRun?.startedAtMs;
  const prevWall = prevRun?.timing?.outerWallMs;
  const nextStart = nextRun?.startedAtMs;
  if (!Number.isFinite(prevStart) || !Number.isFinite(prevWall) || !Number.isFinite(nextStart)) {
    errors.push(`${label}: missing finite startedAtMs/outerWallMs for inter-run gap audit`);
    return { ok: false, errors, actualGapMs: null, plannedGapMs };
  }
  if (!Number.isFinite(plannedGapMs) || plannedGapMs < 0) {
    errors.push(`${label}: invalid plannedGapMs (${plannedGapMs})`);
    return { ok: false, errors, actualGapMs: null, plannedGapMs };
  }

  const actualGapMs = nextStart - (prevStart + prevWall);
  if (actualGapMs < -overlapTol) {
    errors.push(
      `${label}: overlapping or out-of-order execution (actualGapMs=${actualGapMs.toFixed(2)} ms < -${overlapTol} ms)`,
    );
  } else if (plannedGapMs > 0 && actualGapMs < plannedGapMs - underTol) {
    errors.push(
      `${label}: planned rest interval cut short (actualGapMs=${actualGapMs.toFixed(2)} ms < planned ${plannedGapMs} - ${underTol} ms)`,
    );
  }
  if (actualGapMs > plannedGapMs + overTol) {
    errors.push(
      `${label}: hidden wait (L4 inter-run) detected (actualGapMs=${actualGapMs.toFixed(2)} ms > planned ${plannedGapMs} + ${overTol} ms)`,
    );
  }

  return { ok: errors.length === 0, errors, actualGapMs, plannedGapMs };
}

export function classifyDecayRun(summary, calls, processCpuMs = null) {
  const runMsList = calls.map((c) => c.runMs);
  const earlyRunMedianMs =
    runMsList.length >= 3 ? (runMsList[1] + runMsList[2]) / 2.0 : null;
  const call4RunMs = runMsList.length >= 4 ? runMsList[3] : null;
  const lateRunMedianMs =
    runMsList.length >= 12 ? median(runMsList.slice(4, 12)) : null;
  const lateToEarlyRunRatio =
    Number.isFinite(earlyRunMedianMs) && earlyRunMedianMs > 0 && Number.isFinite(lateRunMedianMs)
      ? lateRunMedianMs / earlyRunMedianMs
      : null;

  const stallCount = summary.stalls.length;
  const firstStallPosition = stallCount > 0 ? summary.stalls[0].position : null;

  let regime = 'intermediate';
  if (
    stallCount >= 1 ||
    (Number.isFinite(lateRunMedianMs) && lateRunMedianMs >= DECAY_LATE_RUN_THRESHOLD_MS)
  ) {
    regime = 'decayed';
  } else if (
    stallCount === 0 &&
    Number.isFinite(lateRunMedianMs) &&
    lateRunMedianMs < NON_DECAY_LATE_RUN_MAX_MS
  ) {
    regime = 'non_decayed';
  }

  const perCallCpuRatios = calls
    .filter((c) => Number.isFinite(c.cpuMs) && Number.isFinite(c.fullCallMs) && c.fullCallMs > 0)
    .map((c) => c.cpuMs / c.fullCallMs);

  const cpuToWallCall1 = perCallCpuRatios.length >= 1 ? perCallCpuRatios[0] : null;
  const cpuToWallEarly =
    perCallCpuRatios.length >= 3
      ? (perCallCpuRatios[1] + perCallCpuRatios[2]) / 2.0
      : null;
  const cpuToWallLate =
    perCallCpuRatios.length >= 12 ? median(perCallCpuRatios.slice(4, 12)) : null;
  const cpuToWallProcess =
    Number.isFinite(processCpuMs) && Number.isFinite(summary.outerWallMs) && summary.outerWallMs > 0
      ? processCpuMs / summary.outerWallMs
      : null;

  return {
    regime,
    stallCount,
    firstStallPosition,
    ownMedianCalls23: summary.ownMedianCalls23,
    earlyRunMedianMs,
    call4RunMs,
    lateRunMedianMs,
    lateToEarlyRunRatio,
    cpuUtilizationRatioDiagnostic: {
      isThreadCount: false,
      note: 'CPU time / wall time reflects utilization only; never worker thread count.',
      process: cpuToWallProcess,
      call1: cpuToWallCall1,
      calls2to3: cpuToWallEarly,
      calls5to12: cpuToWallLate,
    },
  };
}

export function verifyDecayRun(report, outputs = null, options = {}) {
  const hardErrors = [];
  const interferenceErrors = [];
  const warnings = [];
  const pins = options.pins ?? {};
  const requireFrozenIsnetPins = options.requireFrozenIsnetPins ?? true;
  const expectedMode = options.expectedMode ?? 'measure';
  const expectedOrder =
    options.expectedOrder ?? (expectedMode === 'measure' ? DECAY_ORDER : null);
  const expectedArm = options.expectedArm ?? report?.arm ?? null;
  const edge = options.edge ?? MODEL_EDGE;
  const workEdge = options.workEdge ?? WORKING_LONG_EDGE;

  if (!report || typeof report !== 'object') {
    return {
      ok: false,
      stopAction: 'STOP_HARD_FAIL',
      errors: ['report must be an object'],
      interferenceErrors: [],
      warnings,
      summary: null,
    };
  }

  checkPolicyGuards(report, 'run', hardErrors);
  if (!options.skipLocalPathCheck) {
    checkNoLocalPaths(report, 'report', hardErrors);
  }
  verifyFrozenPinsObject(pins, hardErrors, requireFrozenIsnetPins);

  // Run frozen #355 baseline run verifier first (pins, CPU-only, setters, cache, timing, outputs).
  const base = verifyRun(report, outputs, {
    pins,
    expectedMode,
    expectedArm,
    expectedOrder,
    edge,
    workEdge,
    skipLocalPathCheck: true,
  });
  hardErrors.push(...base.errors);
  warnings.push(...base.warnings);

  // Additional CR-65F-ISNET-DECAY-80D7 frozen invariants.
  if (expectedMode === 'measure' && report.order !== DECAY_ORDER) {
    hardErrors.push(`decay study requires fixed order '${DECAY_ORDER}', got '${report.order}'`);
  }

  // Probe binary pin (same frozen #355 probe.exe across all runs/rounds).
  const probeSha = report.probeSha256;
  if (!SHA256_RE.test(probeSha ?? '')) {
    hardErrors.push(`missing or invalid report.probeSha256: ${probeSha}`);
  } else if (pins.probeSha256 && probeSha !== pins.probeSha256) {
    hardErrors.push(
      `swapped/unpinned probe binary: got ${probeSha}, expected ${pins.probeSha256}`,
    );
  }

  if (report.runtime?.loadedFromOrtDir !== true) {
    hardErrors.push('runtime.loadedFromOrtDir must be true');
  }
  if (report.env?.CLEARROLL_ORT_EP !== 'cpu') {
    hardErrors.push(`env.CLEARROLL_ORT_EP must be 'cpu', got ${report.env?.CLEARROLL_ORT_EP}`);
  }
  if (report.model?.bytes !== DECAY_PINS.modelBytes) {
    hardErrors.push(
      `model.bytes mismatch: got ${report.model?.bytes}, expected ${DECAY_PINS.modelBytes}`,
    );
  }
  if (report.model?.name !== DECAY_PINS.modelName) {
    hardErrors.push(
      `model.name mismatch: got ${report.model?.name}, expected ${DECAY_PINS.modelName}`,
    );
  }
  if (report.selfChecks !== undefined && report.selfChecks?.ok !== true) {
    hardErrors.push('report.selfChecks.ok must be true');
  }

  if (
    options.expectedThreads !== undefined &&
    report.effectiveIntraThreads !== options.expectedThreads
  ) {
    hardErrors.push(
      `thread mismatch: effectiveIntraThreads=${report.effectiveIntraThreads}, expected ${options.expectedThreads}`,
    );
  }

  // Log size budget (<= 2 MiB).
  if (report.logBytes !== undefined) {
    if (!Number.isFinite(report.logBytes) || report.logBytes < 0) {
      hardErrors.push(`invalid logBytes: ${report.logBytes}`);
    } else if (report.logBytes > LOG_BUDGET_BYTES) {
      hardErrors.push(
        `logBytes (${report.logBytes}) exceeds 2 MiB budget (${LOG_BUDGET_BYTES})`,
      );
    }
  }

  // CPU time accounting (must be positive and consistent; never conflated with threads).
  const calls = Array.isArray(report.calls) ? report.calls : [];
  if (!Number.isFinite(report.processCpuMs) || report.processCpuMs <= 0) {
    hardErrors.push(`invalid processCpuMs: ${report.processCpuMs}`);
  } else {
    let callCpuSum = 0;
    for (let i = 0; i < calls.length; i += 1) {
      const c = calls[i];
      if (!Number.isFinite(c.cpuMs) || c.cpuMs <= 0) {
        hardErrors.push(`call ${i + 1}: invalid cpuMs ${c.cpuMs}`);
      } else {
        callCpuSum += c.cpuMs;
      }
      if (
        c.workingSetBytes !== undefined &&
        (!Number.isFinite(c.workingSetBytes) ||
          c.workingSetBytes <= 0 ||
          (Number.isFinite(report.peakWorkingSetBytes) &&
            c.workingSetBytes > report.peakWorkingSetBytes))
      ) {
        hardErrors.push(`call ${i + 1}: workingSetBytes inconsistent with peakWorkingSetBytes`);
      }
    }
    if (callCpuSum > report.processCpuMs + 1.0) {
      hardErrors.push(
        `sum(calls.cpuMs) (${callCpuSum.toFixed(2)}) exceeds processCpuMs (${report.processCpuMs})`,
      );
    }
  }

  // Tampered #355 long-stall report check (if candidate reports stalls/thresholds).
  const recomputedStalls = detectLongStalls(calls, report.timing?.sessionOpenMs ?? 0);
  if (report.reportedStallDefinition) {
    const def = report.reportedStallDefinition;
    if (def.multiplier !== LONG_STALL_MULTIPLIER || def.minMs !== LONG_STALL_MIN_MS) {
      hardErrors.push(
        `tampered #355 long-stall definition: got (${def.multiplier}x, ${def.minMs}ms), expected (${LONG_STALL_MULTIPLIER}x, ${LONG_STALL_MIN_MS}ms)`,
      );
    }
  }
  if (Array.isArray(report.reportedStallPositions)) {
    const expectedPos = recomputedStalls.stalls.map((s) => s.position);
    if (
      report.reportedStallPositions.length !== expectedPos.length ||
      report.reportedStallPositions.some((v, idx) => v !== expectedPos[idx])
    ) {
      hardErrors.push(
        `reportedStallPositions ${JSON.stringify(report.reportedStallPositions)} != #355 recomputed ${JSON.stringify(expectedPos)}`,
      );
    }
  }

  // Foreground salience bounds on verified binary masks.
  let foregroundFractions = null;
  if (outputs && base.summary?.representatives?.has(0) && base.summary?.representatives?.has(1)) {
    foregroundFractions = [0, 1].map((id) => {
      const m = base.summary.representatives.get(id).mask;
      let fg = 0;
      for (let i = 0; i < m.length; i += 1) fg += m[i];
      return fg / m.length;
    });
    for (const id of [0, 1]) {
      const f = foregroundFractions[id];
      if (f < FOREGROUND_MIN_FRACTION || f > FOREGROUND_MAX_FRACTION) {
        hardErrors.push(
          `image ${id} foreground fraction ${f.toFixed(4)} outside [${FOREGROUND_MIN_FRACTION}, ${FOREGROUND_MAX_FRACTION}]`,
        );
      }
    }
  }

  // Layers 1-3 hidden-wait checks.
  const hw = checkHiddenWaitsInRun(report, options.hiddenWaitOptions);
  hardErrors.push(...hw.errors);

  // Telemetry & external resource interference check.
  const tel = screenTelemetry(report, {
    expectedExtraObserver: options.expectedExtraObserver,
  });
  hardErrors.push(...tel.hardErrors);
  interferenceErrors.push(...tel.interferenceErrors);

  const decayDiagnostics =
    base.summary && calls.length > 0
      ? classifyDecayRun(base.summary, calls, report.processCpuMs)
      : null;

  let stopAction = 'NONE';
  if (hardErrors.length > 0) {
    stopAction = 'STOP_HARD_FAIL';
  } else if (interferenceErrors.length > 0) {
    stopAction = 'STOP_INTERFERENCE_INVALIDATE';
  }

  const allErrors = [...hardErrors, ...interferenceErrors];
  return {
    ok: allErrors.length === 0,
    stopAction,
    errors: allErrors,
    hardErrors,
    interferenceErrors,
    warnings,
    summary: base.summary
      ? {
          ...base.summary,
          probeSha256: probeSha ?? null,
          environmentId: report.environmentId ?? null,
          extraObserverEnabled: tel.extraObserverEnabled,
          foregroundFractions,
          fingerprints:
            outputs && base.summary.representatives.size === 2
              ? computeOutputFingerprints(base.summary.representatives)
              : report.outputFingerprints ?? null,
          hiddenWaitMetrics: hw.metrics,
          telemetry: {
            sampleCount: tel.sampleCount,
            maxResidualWindowMean: tel.maxResidualWindowMean,
            minAc: tel.minAc,
          },
          decay: decayDiagnostics,
        }
      : null,
  };
}

function checkBitwiseRestore(repFirst, repRestore, fpFirst, fpRestore, label, errors) {
  if (repFirst && repRestore) {
    for (const id of [0, 1]) {
      const a = repFirst.get(id);
      const b = repRestore.get(id);
      if (!a || !b) {
        errors.push(`${label}: missing representative output for image ${id}`);
        continue;
      }
      const pCmp = compareFloatArrays(a.prob, b.prob);
      const mCmp = compareByteMasks(a.mask, b.mask);
      const sCmp = compareFloatArrays(a.sdf, b.sdf);
      if (!pCmp.exactBitwise || !mCmp.exact || !sCmp.exactBitwise) {
        errors.push(
          `${label}: fake/drifted restoration on image ${id} (probMaxAbs=${pCmp.maxAbs}, maskFlips=${mCmp.flips}, sdfMaxAbs=${sCmp.maxAbs})`,
        );
      }
    }
    return;
  }
  if (fpFirst && fpRestore) {
    if (JSON.stringify(fpFirst) !== JSON.stringify(fpRestore)) {
      errors.push(`${label}: restored output fingerprints disagree with initial baseline`);
    }
  } else {
    errors.push(`${label}: missing binary outputs or verified outputFingerprints to prove restoration`);
  }
}

function checkParityOrMetrics(repA, repB, parityMetrics, label, errors) {
  if (repA && repB) {
    const parity = verifyCrossArmParity(repA, repB, label);
    if (!parity.ok) errors.push(...parity.errors);
    return parity.metrics;
  }
  if (parityMetrics && typeof parityMetrics === 'object') {
    for (const id of [0, 1]) {
      const m = parityMetrics[`image${id}`];
      if (!m || typeof m !== 'object') {
        errors.push(`${label}: missing parityMetrics.image${id}`);
        continue;
      }
      if (!Number.isFinite(m.maxAbsProb) || m.maxAbsProb < 0 || m.maxAbsProb > THRESHOLDS.maxAbsProb) {
        errors.push(`${label} image ${id}: maxAbsProb ${m.maxAbsProb} > ${THRESHOLDS.maxAbsProb}`);
      }
      if (m.probThresholdFlips !== 0) {
        errors.push(`${label} image ${id}: prob >=0.5 flips ${m.probThresholdFlips} != 0`);
      }
      if (m.maskFlips !== 0) {
        errors.push(`${label} image ${id}: mask flips ${m.maskFlips} != 0`);
      }
      if (!Number.isFinite(m.maxAbsSdf) || m.maxAbsSdf < 0 || m.maxAbsSdf > THRESHOLDS.maxAbsSdf) {
        errors.push(`${label} image ${id}: maxAbsSdf ${m.maxAbsSdf} > ${THRESHOLDS.maxAbsSdf}`);
      }
    }
    return parityMetrics;
  }
  errors.push(`${label}: missing binary outputs or parityMetrics for cross-arm verification`);
  return null;
}

export function verifyTriplet241224(triplet, options = {}) {
  const hardErrors = [];
  const interferenceErrors = [];
  const warnings = [];
  const label = options.label ?? triplet?.id ?? 'triplet';

  if (!triplet || typeof triplet !== 'object') {
    return { ok: false, stopAction: 'STOP_HARD_FAIL', errors: [`${label}: must be an object`], hardErrors: [`${label}: must be an object`], interferenceErrors: [], warnings, summary: null };
  }
  checkPolicyGuards(triplet, label, hardErrors);

  const runs = triplet.runs;
  if (!Array.isArray(runs) || runs.length !== 3) {
    hardErrors.push(`${label}: 24/12/24 triplet must contain exactly 3 runs, got ${runs?.length}`);
    return { ok: false, stopAction: 'STOP_HARD_FAIL', errors: hardErrors, hardErrors, interferenceErrors, warnings, summary: null };
  }

  const arm24 = triplet.arm24 ?? runs[0]?.arm ?? 'A';
  if (arm24 !== 'A' && arm24 !== 'A24') {
    hardErrors.push(`${label}: invalid 24-thread arm '${arm24}' (expected A or A24)`);
  }
  const expectedArms = [arm24, 'B', arm24];
  const expectedEnv = triplet.environmentId ?? null;
  const expectedObserver = options.expectedExtraObserver ?? triplet.extraObserverEnabled ?? true;
  const outputsList = Array.isArray(triplet.outputs) ? triplet.outputs : [null, null, null];

  const results = [];
  for (let i = 0; i < 3; i += 1) {
    const r = runs[i];
    const res = verifyDecayRun(r, outputsList[i] ?? null, {
      ...options,
      expectedMode: 'measure',
      expectedOrder: DECAY_ORDER,
      expectedArm: expectedArms[i],
      expectedThreads: TRIPLET_THREADS[i],
      expectedExtraObserver: expectedObserver,
    });
    results.push(res);
    for (const e of res.hardErrors) hardErrors.push(`${label}.run[${i}](${TRIPLET_THREADS[i]}t): ${e}`);
    for (const e of res.interferenceErrors) interferenceErrors.push(`${label}.run[${i}](${TRIPLET_THREADS[i]}t): ${e}`);
    warnings.push(...res.warnings);

    if (expectedEnv && r?.environmentId !== expectedEnv) {
      hardErrors.push(`${label}.run[${i}]: environmentId '${r?.environmentId}' != triplet '${expectedEnv}'`);
    }
  }

  // Verify constant probe binary across triplet.
  const probeShas = new Set(runs.map((r) => r?.probeSha256).filter(Boolean));
  if (probeShas.size > 1) {
    hardErrors.push(`${label}: probeSha256 changed mid-triplet (${[...probeShas].join(', ')})`);
  }

  // Verify inter-run gaps (run0 -> run1, run1 -> run2).
  const plannedGaps = Array.isArray(triplet.plannedGapsMs)
    ? triplet.plannedGapsMs
    : [triplet.plannedInterRunGapMs ?? 0, triplet.plannedInterRunGapMs ?? 0];
  const gaps = [];
  for (let i = 0; i < 2; i += 1) {
    const g = checkInterRunGap(runs[i], runs[i + 1], plannedGaps[i] ?? 0, `${label}.gap[${i}->${i + 1}]`);
    gaps.push(g);
    hardErrors.push(...g.errors);
  }

  // Verify reversible thread/env restoration (run2 restores run0 cleanly).
  if (runs[0]?.env?.CLEARROLL_ORT_THREADS !== runs[2]?.env?.CLEARROLL_ORT_THREADS) {
    hardErrors.push(
      `${label}: fake 24->12->24 env restoration (run0 CLEARROLL_ORT_THREADS=${runs[0]?.env?.CLEARROLL_ORT_THREADS}, run2=${runs[2]?.env?.CLEARROLL_ORT_THREADS})`,
    );
  }

  // Verify cross-arm parity (12 vs 24) and bitwise restoration (restore-24 vs first-24).
  const rep0 = results[0].summary?.representatives?.size === 2 ? results[0].summary.representatives : null;
  const rep1 = results[1].summary?.representatives?.size === 2 ? results[1].summary.representatives : null;
  const rep2 = results[2].summary?.representatives?.size === 2 ? results[2].summary.representatives : null;

  const parity12vs24 = checkParityOrMetrics(
    rep0,
    rep1,
    triplet.parityMetrics12vs24,
    `${label} (12t vs 24t)`,
    hardErrors,
  );
  checkBitwiseRestore(
    rep0,
    rep2,
    results[0].summary?.fingerprints,
    results[2].summary?.fingerprints,
    `${label} (restore-24 vs first-24)`,
    hardErrors,
  );

  const stopAction =
    hardErrors.length > 0
      ? 'STOP_HARD_FAIL'
      : interferenceErrors.length > 0
        ? 'STOP_INTERFERENCE_INVALIDATE'
        : 'NONE';

  const p0 = results[0].summary?.primaryMs;
  const p1 = results[1].summary?.primaryMs;
  const p2 = results[2].summary?.primaryMs;
  const restoreVsFirst24Pct =
    Number.isFinite(p0) && p0 > 0 && Number.isFinite(p2) ? (100.0 * (p2 - p0)) / p0 : null;

  return {
    ok: hardErrors.length === 0 && interferenceErrors.length === 0,
    stopAction,
    errors: [...hardErrors, ...interferenceErrors],
    hardErrors,
    interferenceErrors,
    warnings,
    summary: {
      id: label,
      environmentId: expectedEnv,
      probeSha256: runs[0]?.probeSha256 ?? null,
      primaryMs: [p0 ?? null, p1 ?? null, p2 ?? null],
      median24PrimaryMs: Number.isFinite(p0) && Number.isFinite(p2) ? (p0 + p2) / 2.0 : null,
      restoreVsFirst24Pct,
      regimes: results.map((x) => x.summary?.decay?.regime ?? null),
      stalls: results.map((x) => x.summary?.decay?.stallCount ?? null),
      firstStallPositions: results.map((x) => x.summary?.decay?.firstStallPosition ?? null),
      gaps: gaps.map((g) => ({ plannedGapMs: g.plannedGapMs, actualGapMs: g.actualGapMs })),
      parity12vs24,
      representatives24: rep0,
      fingerprints24: results[0].summary?.fingerprints ?? null,
      runs: results.map((x) => x.summary),
    },
  };
}

function pctDiff(base, target) {
  if (!Number.isFinite(base) || !Number.isFinite(target) || base <= 0) return null;
  return (100.0 * (target - base)) / base;
}

export function verifyRound1Crossover(round, options = {}) {
  const hardErrors = [];
  const interferenceErrors = [];
  const warnings = [];

  if (!round || typeof round !== 'object') {
    return { ok: false, stopAction: 'STOP_HARD_FAIL', errors: ['round1 must be an object'], hardErrors: ['round1 must be an object'], interferenceErrors: [], warnings, attribution: null };
  }
  checkPolicyGuards(round, 'round1', hardErrors);
  if (!options.skipLocalPathCheck) checkNoLocalPaths(round, 'round1', hardErrors);

  if (round.roundNumber !== 1) {
    hardErrors.push(`round1.roundNumber must be 1, got ${round.roundNumber}`);
  }
  if (round.kind && round.kind !== 'round1_env_crossover') {
    hardErrors.push(`round1.kind must be 'round1_env_crossover', got ${round.kind}`);
  }

  const envs = round.environments;
  if (!Array.isArray(envs) || envs.length !== 2) {
    hardErrors.push('round1.environments must list exactly 2 distinct launch environments [env1, env2]');
    return { ok: false, stopAction: 'STOP_HARD_FAIL', errors: hardErrors, hardErrors, interferenceErrors, warnings, attribution: null };
  }
  const env1 = envs[0]?.id;
  const env2 = envs[1]?.id;
  if (!env1 || !env2 || env1 === env2) {
    hardErrors.push(`round1.environments must have 2 distinct non-empty ids, got ['${env1}', '${env2}']`);
  }

  const triplets = round.triplets;
  if (!Array.isArray(triplets) || triplets.length !== 4) {
    hardErrors.push(`round1 must contain exactly 4 triplets (E1->E2 then E2->E1), got ${triplets?.length}`);
    return { ok: false, stopAction: 'STOP_HARD_FAIL', errors: hardErrors, hardErrors, interferenceErrors, warnings, attribution: null };
  }

  // Enforce ABBA crossover: [env1, env2, env2, env1].
  const expectedSchedule = [
    { idx: 0, env: env1, period: 1, order: '12' },
    { idx: 1, env: env2, period: 1, order: '12' },
    { idx: 2, env: env2, period: 2, order: '21' },
    { idx: 3, env: env1, period: 2, order: '21' },
  ];

  const tripletResults = [];
  for (const slot of expectedSchedule) {
    const t = triplets[slot.idx];
    if (t?.environmentId !== slot.env) {
      hardErrors.push(
        `round1.triplets[${slot.idx}]: crossover order mismatch (got environmentId='${t?.environmentId}', expected '${slot.env}' for E1->E2 / E2->E1)`,
      );
    }
    const res = verifyTriplet241224(t, {
      ...options,
      label: `round1.triplet[${slot.idx}](${slot.env})`,
      expectedExtraObserver: round.extraObserverEnabled ?? true,
    });
    tripletResults.push(res);
    hardErrors.push(...res.hardErrors);
    interferenceErrors.push(...res.interferenceErrors);
    warnings.push(...res.warnings);
  }

  // Check constant probe binary across all 4 triplets.
  const allProbes = new Set(tripletResults.map((r) => r.summary?.probeSha256).filter(Boolean));
  if (allProbes.size > 1) {
    hardErrors.push(`round1: probeSha256 changed between triplets (${[...allProbes].join(', ')})`);
  }

  // Check inter-triplet gaps (no overlap, no hidden cool-down between environment blocks).
  const plannedBlockGaps = Array.isArray(round.plannedInterTripletGapsMs)
    ? round.plannedInterTripletGapsMs
    : [
        round.plannedInterTripletGapMs ?? 0,
        round.plannedInterTripletGapMs ?? 0,
        round.plannedInterTripletGapMs ?? 0,
      ];
  const interTripletGaps = [];
  for (let i = 0; i < 3; i += 1) {
    const prevRun = triplets[i]?.runs?.[2];
    const nextRun = triplets[i + 1]?.runs?.[0];
    const g = checkInterRunGap(
      prevRun,
      nextRun,
      plannedBlockGaps[i] ?? 0,
      `round1.interTripletGap[${i}->${i + 1}]`,
    );
    interTripletGaps.push(g);
    hardErrors.push(...g.errors);
  }

  // Cross-environment output parity across all 4 triplets.
  const baseRep = tripletResults[0]?.summary?.representatives24;
  const baseFp = tripletResults[0]?.summary?.fingerprints24;
  for (let i = 1; i < 4; i += 1) {
    const otherRep = tripletResults[i]?.summary?.representatives24;
    const otherFp = tripletResults[i]?.summary?.fingerprints24;
    if (baseRep && otherRep) {
      const p = verifyCrossArmParity(baseRep, otherRep, `round1 triplet[${i}] vs triplet[0]`);
      if (!p.ok) hardErrors.push(...p.errors);
    } else if (baseFp && otherFp) {
      if (JSON.stringify(baseFp) !== JSON.stringify(otherFp)) {
        const pm = round.crossTripletParityMetrics?.[i - 1];
        checkParityOrMetrics(null, null, pm, `round1 triplet[${i}] vs triplet[0]`, hardErrors);
      }
    }
  }

  const stopAction =
    hardErrors.length > 0
      ? 'STOP_HARD_FAIL'
      : interferenceErrors.length > 0
        ? 'STOP_INTERFERENCE_INVALIDATE'
        : 'NONE';

  // Non-presumptive Environment vs Order/Load Attribution.
  let attribution = null;
  if (tripletResults.every((r) => r.summary)) {
    const [t0E1, t1E2, t2E2, t3E1] = tripletResults.map((r) => r.summary);
    const p1EnvDiff24Pct = pctDiff(t0E1.median24PrimaryMs, t1E2.median24PrimaryMs);
    const p2EnvDiff24Pct = pctDiff(t3E1.median24PrimaryMs, t2E2.median24PrimaryMs);
    const p1EnvDiff12Pct = pctDiff(t0E1.primaryMs[1], t1E2.primaryMs[1]);
    const p2EnvDiff12Pct = pctDiff(t3E1.primaryMs[1], t2E2.primaryMs[1]);

    // Order shift (second exposure vs first exposure for each env).
    const e1OrderShift24Pct = pctDiff(t0E1.median24PrimaryMs, t3E1.median24PrimaryMs);
    const e2OrderShift24Pct = pctDiff(t1E2.median24PrimaryMs, t2E2.median24PrimaryMs);
    // Position effect (second slot of each period vs first slot of each period).
    const period1SlotShift24Pct = pctDiff(t0E1.median24PrimaryMs, t1E2.median24PrimaryMs);
    const period2SlotShift24Pct = pctDiff(t2E2.median24PrimaryMs, t3E1.median24PrimaryMs);

    const envSameSign24 =
      p1EnvDiff24Pct !== null &&
      p2EnvDiff24Pct !== null &&
      Math.sign(p1EnvDiff24Pct) !== 0 &&
      Math.sign(p1EnvDiff24Pct) === Math.sign(p2EnvDiff24Pct);
    const envLargeBothPeriods =
      envSameSign24 &&
      Math.abs(p1EnvDiff24Pct) >= EFFECT_SEPARATION_PCT &&
      Math.abs(p2EnvDiff24Pct) >= EFFECT_SEPARATION_PCT;

    const e1Regimes = [...t0E1.regimes, ...t3E1.regimes];
    const e2Regimes = [...t1E2.regimes, ...t2E2.regimes];
    const envRegimeSeparated =
      (e1Regimes.every((r) => r === 'decayed') && e2Regimes.every((r) => r === 'non_decayed')) ||
      (e2Regimes.every((r) => r === 'decayed') && e1Regimes.every((r) => r === 'non_decayed'));

    const maxEnvAbs = Math.max(Math.abs(p1EnvDiff24Pct ?? 0), Math.abs(p2EnvDiff24Pct ?? 0));
    const maxOrderAbs = Math.max(
      Math.abs(e1OrderShift24Pct ?? 0),
      Math.abs(e2OrderShift24Pct ?? 0),
      Math.abs(t0E1.restoreVsFirst24Pct ?? 0),
      Math.abs(t1E2.restoreVsFirst24Pct ?? 0),
      Math.abs(t2E2.restoreVsFirst24Pct ?? 0),
      Math.abs(t3E1.restoreVsFirst24Pct ?? 0),
    );
    const orderFlipSign =
      p1EnvDiff24Pct !== null &&
      p2EnvDiff24Pct !== null &&
      Math.sign(p1EnvDiff24Pct) !== Math.sign(p2EnvDiff24Pct) &&
      maxEnvAbs >= EFFECT_SEPARATION_PCT;
    const slotSameSign =
      period1SlotShift24Pct !== null &&
      period2SlotShift24Pct !== null &&
      Math.sign(period1SlotShift24Pct) === Math.sign(period2SlotShift24Pct) &&
      Math.abs(period1SlotShift24Pct) >= EFFECT_SEPARATION_PCT &&
      Math.abs(period2SlotShift24Pct) >= EFFECT_SEPARATION_PCT;

    let classification;
    if ((envLargeBothPeriods || envRegimeSeparated) && maxOrderAbs < Math.min(Math.abs(p1EnvDiff24Pct ?? 0), Math.abs(p2EnvDiff24Pct ?? 0))) {
      classification = 'ENV_LOCKED_SIGNAL';
    } else if (orderFlipSign || slotSameSign || (maxOrderAbs >= EFFECT_SEPARATION_PCT && !envLargeBothPeriods && !envRegimeSeparated)) {
      classification = 'ORDER_OR_LOAD_DOMINATED';
    } else if ((envLargeBothPeriods || envRegimeSeparated) && maxOrderAbs >= EFFECT_SEPARATION_PCT) {
      classification = 'MIXED_INTERACTION';
    } else {
      classification = 'NO_REPRODUCIBLE_SEPARATION';
    }

    attribution = {
      classification,
      environments: [env1, env2],
      period1_E2vsE1_24Pct: p1EnvDiff24Pct,
      period2_E2vsE1_24Pct: p2EnvDiff24Pct,
      period1_E2vsE1_12Pct: p1EnvDiff12Pct,
      period2_E2vsE1_12Pct: p2EnvDiff12Pct,
      e1SecondVsFirst24Pct: e1OrderShift24Pct,
      e2SecondVsFirst24Pct: e2OrderShift24Pct,
      withinTripletRestoreDrift24Pct: [
        t0E1.restoreVsFirst24Pct,
        t1E2.restoreVsFirst24Pct,
        t2E2.restoreVsFirst24Pct,
        t3E1.restoreVsFirst24Pct,
      ],
      envRegimeSeparated,
      triplets: tripletResults.map((r) => ({
        id: r.summary.id,
        environmentId: r.summary.environmentId,
        primaryMs: r.summary.primaryMs,
        regimes: r.summary.regimes,
        stalls: r.summary.stalls,
        firstStallPositions: r.summary.firstStallPositions,
      })),
      interTripletGaps: interTripletGaps.map((g) => ({
        plannedGapMs: g.plannedGapMs,
        actualGapMs: g.actualGapMs,
      })),
    };
  }

  return {
    ok: hardErrors.length === 0 && interferenceErrors.length === 0,
    stopAction,
    errors: [...hardErrors, ...interferenceErrors],
    hardErrors,
    interferenceErrors,
    warnings,
    attribution,
  };
}

export function verifyInterventionRound(round, options = {}) {
  const hardErrors = [];
  const interferenceErrors = [];
  const warnings = [];

  if (!round || typeof round !== 'object') {
    return { ok: false, stopAction: 'STOP_HARD_FAIL', errors: ['round must be an object'], hardErrors: ['round must be an object'], interferenceErrors: [], warnings, attribution: null };
  }
  const tag = `round${round.roundNumber ?? '?'}`;
  checkPolicyGuards(round, tag, hardErrors);
  if (!options.skipLocalPathCheck) checkNoLocalPaths(round, tag, hardErrors);

  if (round.roundNumber !== 2 && round.roundNumber !== 3) {
    hardErrors.push(`${tag}: intervention roundNumber must be 2 or 3, got ${round.roundNumber}`);
  }
  if (round.kind && round.kind !== 'single_factor_crossover') {
    hardErrors.push(`${tag}: kind must be 'single_factor_crossover', got ${round.kind}`);
  }

  // Strictly ONE manipulated variable per round.
  const vars = round.manipulatedVariables;
  if (!Array.isArray(vars) || vars.length !== 1) {
    hardErrors.push(
      `${tag}: must manipulate exactly 1 variable per round (got ${JSON.stringify(vars)})`,
    );
    return { ok: false, stopAction: 'STOP_HARD_FAIL', errors: hardErrors, hardErrors, interferenceErrors, warnings, attribution: null };
  }
  const factor = vars[0];
  if (!ALLOWED_INTERVENTION_FACTORS.includes(factor)) {
    hardErrors.push(
      `${tag}: manipulated variable '${factor}' not in preregistered set [${ALLOWED_INTERVENTION_FACTORS.join(', ')}]`,
    );
  }

  const levels = round.factorLevels ?? {};
  if (levels.control === undefined || levels.treatment === undefined || levels.control === levels.treatment) {
    hardErrors.push(`${tag}: factorLevels must define two distinct values {control, treatment}`);
  }

  const fixedControls = round.fixedControls;
  if (!fixedControls || typeof fixedControls !== 'object') {
    hardErrors.push(`${tag}: fixedControls object is required to verify non-manipulated invariance`);
  }

  const sequences = round.sequences;
  if (!Array.isArray(sequences) || sequences.length < 2) {
    hardErrors.push(`${tag}: repeated crossover requires at least 2 sequences`);
    return { ok: false, stopAction: 'STOP_HARD_FAIL', errors: hardErrors, hardErrors, interferenceErrors, warnings, attribution: null };
  }

  let hasForwardOrder = false; // control -> treatment
  let hasReverseOrder = false; // treatment -> control
  let hasReversibleCycle = false; // control -> treatment -> restore(control)
  const forwardDeltas = [];
  const reverseDeltas = [];
  const restoreDeltas = [];
  const controlRegimes = [];
  const treatmentRegimes = [];
  const restoreRegimes = [];
  const allProbeShas = new Set();
  let prevStepRunGlobal = null;
  let baselineControlRep = null;
  let baselineControlFp = null;

  for (let sIdx = 0; sIdx < sequences.length; sIdx += 1) {
    const seq = sequences[sIdx];
    const seqTag = `${tag}.seq[${sIdx}]`;
    const steps = seq?.steps;
    if (!Array.isArray(steps) || steps.length < 2) {
      hardErrors.push(`${seqTag}: must contain at least 2 steps`);
      continue;
    }

    const roles = steps.map((st) => st?.role);
    for (let k = 0; k + 1 < roles.length; k += 1) {
      if (roles[k] === 'control' && roles[k + 1] === 'treatment') hasForwardOrder = true;
      if (roles[k] === 'treatment' && roles[k + 1] === 'control') hasReverseOrder = true;
    }
    const ctrlIdx = roles.indexOf('control');
    const treatIdx = roles.indexOf('treatment');
    const restIdx = roles.indexOf('restore');
    if (ctrlIdx >= 0 && treatIdx > ctrlIdx && restIdx > treatIdx) {
      hasReversibleCycle = true;
    }

    const stepResults = [];
    let seqControlStep = null;
    let seqTreatmentStep = null;

    for (let k = 0; k < steps.length; k += 1) {
      const st = steps[k];
      const stTag = `${seqTag}.step[${k}](${st?.role})`;
      if (!['control', 'treatment', 'restore'].includes(st?.role)) {
        hardErrors.push(`${stTag}: invalid role '${st?.role}'`);
      }

      // Factor level must match role (catches fake intervention reversal!).
      const expectedLevel = st?.role === 'treatment' ? levels.treatment : levels.control;
      if (st?.factorLevel !== expectedLevel) {
        hardErrors.push(
          `${stTag}: factorLevel '${st?.factorLevel}' != expected '${expectedLevel}' (fake intervention or fake restoration)`,
        );
      }

      // Verify non-manipulated controls stayed identical across all steps.
      if (fixedControls && st?.controlSnapshot && typeof st.controlSnapshot === 'object') {
        for (const [ck, cv] of Object.entries(fixedControls)) {
          if (ck === factor) continue;
          if (JSON.stringify(st.controlSnapshot[ck]) !== JSON.stringify(cv)) {
            hardErrors.push(
              `${stTag}: non-manipulated control '${ck}' changed from ${JSON.stringify(cv)} to ${JSON.stringify(st.controlSnapshot[ck])} (multi-variable contamination)`,
            );
          }
        }
      } else if (fixedControls) {
        hardErrors.push(`${stTag}: missing controlSnapshot to verify single-variable invariance`);
      }

      // Determine expected observer switch state.
      let expectedObserver = fixedControls?.extraObserverEnabled ?? true;
      if (factor === 'extra_observer_switch') {
        expectedObserver = Boolean(st?.factorLevel);
      }

      // Verify inter-run gap vs plannedGapBeforeMs.
      if (prevStepRunGlobal) {
        const plannedGap = st?.plannedGapBeforeMs ?? 0;
        if (factor === 'rest_interval' && k > 0) {
          // When rest_interval is the manipulated variable, verify step gap matches factorLevel (in ms).
          if (Number.isFinite(st?.factorLevel) && plannedGap !== st.factorLevel) {
            hardErrors.push(
              `${stTag}: rest_interval plannedGapBeforeMs (${plannedGap}) != factorLevel (${st.factorLevel})`,
            );
          }
        }
        const g = checkInterRunGap(prevStepRunGlobal, st?.run, plannedGap, `${stTag}.gapBefore`);
        hardErrors.push(...g.errors);
      }

      const expectedArm = fixedControls?.arm ?? st?.run?.arm ?? 'A';
      const expectedThreads = fixedControls?.threads ?? (expectedArm === 'B' ? 12 : 24);
      const res = verifyDecayRun(st?.run, st?.outputs ?? null, {
        ...options,
        expectedMode: 'measure',
        expectedOrder: DECAY_ORDER,
        expectedArm,
        expectedThreads,
        expectedExtraObserver: expectedObserver,
      });
      for (const e of res.hardErrors) hardErrors.push(`${stTag}: ${e}`);
      for (const e of res.interferenceErrors) interferenceErrors.push(`${stTag}: ${e}`);
      warnings.push(...res.warnings);

      if (res.summary?.probeSha256) allProbeShas.add(res.summary.probeSha256);
      prevStepRunGlobal = st?.run ?? prevStepRunGlobal;

      const rep = res.summary?.representatives?.size === 2 ? res.summary.representatives : null;
      const fp = res.summary?.fingerprints ?? null;

      if (st?.role === 'control') {
        if (!baselineControlRep && rep) baselineControlRep = rep;
        if (!baselineControlFp && fp) baselineControlFp = fp;
        if (!seqControlStep) seqControlStep = { step: st, res, rep, fp };
        if (res.summary?.decay?.regime) controlRegimes.push(res.summary.decay.regime);
        if (seqTreatmentStep && !seqTreatmentStep.parityChecked) {
          checkParityOrMetrics(
            rep,
            seqTreatmentStep.rep,
            seqTreatmentStep.step?.parityMetricsVsControl,
            `${seqTag}.step[treatment] vs control`,
            hardErrors,
          );
          seqTreatmentStep.parityChecked = true;
        }
      } else if (st?.role === 'treatment') {
        const entry = { step: st, res, rep, fp, parityChecked: false };
        if (!seqTreatmentStep) seqTreatmentStep = entry;
        if (res.summary?.decay?.regime) treatmentRegimes.push(res.summary.decay.regime);
        if (baselineControlRep || baselineControlFp) {
          checkParityOrMetrics(
            baselineControlRep,
            rep,
            st?.parityMetricsVsControl,
            `${stTag} vs control`,
            hardErrors,
          );
          entry.parityChecked = true;
        }
      } else if (st?.role === 'restore') {
        if (res.summary?.decay?.regime) restoreRegimes.push(res.summary.decay.regime);
        checkBitwiseRestore(
          baselineControlRep,
          rep,
          baselineControlFp,
          fp,
          `${stTag} reversible restoration`,
          hardErrors,
        );
        if (seqControlStep?.res?.summary && res.summary) {
          const rd = pctDiff(seqControlStep.res.summary.primaryMs, res.summary.primaryMs);
          if (rd !== null) restoreDeltas.push(rd);
        }
      }

      stepResults.push({ step: st, res });
    }

    if (seqControlStep?.res?.summary && seqTreatmentStep?.res?.summary) {
      const d = pctDiff(
        seqControlStep.res.summary.primaryMs,
        seqTreatmentStep.res.summary.primaryMs,
      );
      if (d !== null) {
        if (roles.indexOf('control') < roles.indexOf('treatment')) {
          forwardDeltas.push(d);
        } else {
          reverseDeltas.push(d);
        }
      }
    }
  }

  if (!hasForwardOrder || !hasReverseOrder) {
    hardErrors.push(
      `${tag}: crossover incomplete (hasForwardOrder=${hasForwardOrder}, hasReverseOrder=${hasReverseOrder}; both control->treatment and treatment->control are required)`,
    );
  }
  if (!hasReversibleCycle) {
    hardErrors.push(
      `${tag}: reversible intervention cycle (control -> treatment -> restore) is required`,
    );
  }
  if (allProbeShas.size > 1) {
    hardErrors.push(`${tag}: probeSha256 changed mid-round (${[...allProbeShas].join(', ')})`);
  }

  const stopAction =
    hardErrors.length > 0
      ? 'STOP_HARD_FAIL'
      : interferenceErrors.length > 0
        ? 'STOP_INTERFERENCE_INVALIDATE'
        : 'NONE';

  let attribution = null;
  if (forwardDeltas.length > 0 && reverseDeltas.length > 0) {
    const fwdMed = median(forwardDeltas);
    const revMed = median(reverseDeltas);
    const restoreMed = restoreDeltas.length > 0 ? median(restoreDeltas) : null;
    const sameSign =
      Math.sign(fwdMed) !== 0 && Math.sign(fwdMed) === Math.sign(revMed);
    const largeBothOrders =
      sameSign &&
      Math.abs(fwdMed) >= EFFECT_SEPARATION_PCT &&
      Math.abs(revMed) >= EFFECT_SEPARATION_PCT;
    const regimeSwitched =
      controlRegimes.length > 0 &&
      treatmentRegimes.length > 0 &&
      controlRegimes.every((r) => r === controlRegimes[0]) &&
      treatmentRegimes.every((r) => r === treatmentRegimes[0]) &&
      controlRegimes[0] !== treatmentRegimes[0];

    const timingReversed =
      restoreMed !== null &&
      Math.abs(restoreMed) <= REVERSIBILITY_RESTORE_TOL_PCT &&
      (restoreRegimes.length === 0 ||
        restoreRegimes.every((r) => r === controlRegimes[0]));

    const orderConfounded =
      Math.sign(fwdMed) !== Math.sign(revMed) &&
      Math.max(Math.abs(fwdMed), Math.abs(revMed)) >= EFFECT_SEPARATION_PCT;

    let classification;
    if (orderConfounded) {
      classification = 'COUNTER_EVIDENCE_ORDER_CONFOUNDED';
    } else if (largeBothOrders || regimeSwitched) {
      classification = timingReversed
        ? 'FACTOR_REVERSIBLE_CROSSOVER_SIGNAL'
        : 'COUNTER_EVIDENCE_HYSTERESIS_NOT_REVERSIBLE';
    } else if (
      Math.abs(fwdMed) < EFFECT_SEPARATION_PCT &&
      Math.abs(revMed) < EFFECT_SEPARATION_PCT &&
      !regimeSwitched
    ) {
      classification = 'FACTOR_FALSIFIED_NULL';
    } else {
      classification = 'INCONCLUSIVE_MIXED';
    }

    attribution = {
      factor,
      factorLevels: levels,
      classification,
      forwardMedianPct: fwdMed,
      reverseMedianPct: revMed,
      restoreVsControlMedianPct: restoreMed,
      timingReversed,
      controlRegimes,
      treatmentRegimes,
      restoreRegimes,
    };
  }

  return {
    ok: hardErrors.length === 0 && interferenceErrors.length === 0,
    stopAction,
    errors: [...hardErrors, ...interferenceErrors],
    hardErrors,
    interferenceErrors,
    warnings,
    attribution,
  };
}

export function verifyDecayStudy(study, options = {}) {
  const hardErrors = [];
  const interferenceErrors = [];
  const warnings = [];
  const pins = options.pins ?? study?.pins ?? {};
  const requireFrozenIsnetPins = options.requireFrozenIsnetPins ?? true;

  if (!study || typeof study !== 'object') {
    return {
      ok: false,
      verdict: 'INVALID_HARD_FAIL',
      stopAction: 'STOP_HARD_FAIL',
      errors: ['study must be an object'],
      warnings,
      authorizesDefaultChange: false,
      presetsCausality: false,
      claimsProductGain: false,
    };
  }

  checkPolicyGuards(study, 'study', hardErrors);
  if (!options.skipLocalPathCheck) checkNoLocalPaths(study, 'study', hardErrors);
  verifyFrozenPinsObject(pins, hardErrors, requireFrozenIsnetPins);

  // Study status, budgets, rerun cap, and stop-batch enforcement.
  const st = study.batchStatus ?? {};
  if (st.acPowerLost === true) hardErrors.push('batch invalidated: AC power lost');
  if (st.competingHeavyJob === true) interferenceErrors.push('batch invalidated: external competingHeavyJob');
  if (st.hardFailures && st.hardFailures > 0) hardErrors.push(`non-zero hardFailures: ${st.hardFailures}`);
  if (st.timeouts && st.timeouts > 0) hardErrors.push(`non-zero timeouts: ${st.timeouts}`);
  if (st.correctnessFailures && st.correctnessFailures > 0) {
    hardErrors.push(`non-zero correctnessFailures: ${st.correctnessFailures}`);
  }
  if (st.recoveryFailures && st.recoveryFailures > 0) {
    hardErrors.push(`non-zero recoveryFailures: ${st.recoveryFailures}`);
  }
  if (st.droppedRuns && st.droppedRuns > 0) {
    hardErrors.push(`cherry-picking / dropped runs forbidden: droppedRuns=${st.droppedRuns}`);
  }
  if (st.droppedBlocks && st.droppedBlocks > 0) {
    hardErrors.push(`cherry-picking / dropped blocks forbidden: droppedBlocks=${st.droppedBlocks}`);
  }
  if (st.cherryPicked === true) {
    hardErrors.push('cherryPicked=true is forbidden');
  }
  if (st.stoppedImmediately === false) {
    hardErrors.push('batch failed to stop immediately upon anomaly (stoppedImmediately=false)');
  }
  if (st.rerunCount !== undefined) {
    if (!Number.isInteger(st.rerunCount) || st.rerunCount < 0) {
      hardErrors.push(`invalid rerunCount: ${st.rerunCount}`);
    } else if (st.rerunCount > MAX_INTERFERENCE_RERUNS) {
      hardErrors.push(
        `rerunCount (${st.rerunCount}) exceeds max interference rerun limit (${MAX_INTERFERENCE_RERUNS})`,
      );
    }
  }
  if (!Number.isFinite(st.batchElapsedMs) || st.batchElapsedMs <= 0) {
    hardErrors.push(`invalid batchElapsedMs: ${st.batchElapsedMs}`);
  } else if (st.batchElapsedMs > BATCH_TIMEOUT_MS) {
    hardErrors.push(`batchElapsedMs (${st.batchElapsedMs}) exceeds 3600s budget (${BATCH_TIMEOUT_MS})`);
  }
  if (!Number.isFinite(st.diskUsedBytes) || st.diskUsedBytes < 0) {
    hardErrors.push(`invalid diskUsedBytes: ${st.diskUsedBytes}`);
  } else if (st.diskUsedBytes > DISK_BUDGET_BYTES) {
    hardErrors.push(`diskUsedBytes (${st.diskUsedBytes}) exceeds 16 GiB budget (${DISK_BUDGET_BYTES})`);
  }

  // Preflight check & reference parity & rollback.
  const pre = study.preflight ?? {};
  if (pre.checkReport) {
    const chk = verifyCheckModeReport(pre.checkReport, pre.cleanReferenceReps ?? null, options);
    if (!chk.ok) for (const e of chk.errors) hardErrors.push(`preflight.checkReport: ${e}`);
  } else if (pre.checkPassed !== true) {
    hardErrors.push('preflight check (6 negatives + recovery) did not pass');
  }
  if (pre.referenceParityPassed !== true) {
    hardErrors.push('preflight production reference parity did not pass');
  }
  if (pre.rollbackVerified !== true) {
    hardErrors.push('preflight/teardown rollback verification did not pass');
  }

  // Round budget: 1 <= rounds.length <= 3.
  const rounds = study.rounds;
  if (!Array.isArray(rounds) || rounds.length === 0) {
    hardErrors.push('study.rounds must contain at least Round 1');
  } else if (rounds.length > MAX_ROUNDS) {
    hardErrors.push(`study.rounds length (${rounds.length}) exceeds max allowed rounds (${MAX_ROUNDS})`);
  } else {
    const roundSummaries = [];
    for (let i = 0; i < rounds.length; i += 1) {
      const rd = rounds[i];
      const expectedNum = i + 1;
      if (rd?.roundNumber !== expectedNum) {
        hardErrors.push(`rounds[${i}].roundNumber=${rd?.roundNumber}, expected ${expectedNum}`);
      }
      const res =
        expectedNum === 1
          ? verifyRound1Crossover(rd, { ...options, pins, requireFrozenIsnetPins, skipLocalPathCheck: true })
          : verifyInterventionRound(rd, { ...options, pins, requireFrozenIsnetPins, skipLocalPathCheck: true });
      hardErrors.push(...res.hardErrors);
      interferenceErrors.push(...res.interferenceErrors);
      warnings.push(...res.warnings);
      roundSummaries.push({
        roundNumber: expectedNum,
        ok: res.ok,
        stopAction: res.stopAction,
        attribution: res.attribution,
      });
    }

    const stopAction =
      hardErrors.length > 0
        ? 'STOP_HARD_FAIL'
        : interferenceErrors.length > 0
          ? 'STOP_INTERFERENCE_INVALIDATE'
          : 'NONE';

    let verdict;
    if (hardErrors.length > 0) {
      verdict = 'INVALID_HARD_FAIL';
    } else if (interferenceErrors.length > 0) {
      verdict = 'INVALID_INTERFERENCE_DIAGNOSTIC';
    } else {
      verdict = 'VALID_ATTRIBUTION_COMPLETE';
    }

    return {
      ok: hardErrors.length === 0 && interferenceErrors.length === 0,
      verdict,
      stopAction,
      errors: [...hardErrors, ...interferenceErrors],
      hardErrors,
      interferenceErrors,
      warnings,
      roundCount: rounds.length,
      rounds: roundSummaries,
      exploratorySingleDevice: true,
      authorizesDefaultChange: false,
      presetsCausality: false,
      claimsProductGain: false,
    };
  }

  return {
    ok: false,
    verdict: hardErrors.length > 0 ? 'INVALID_HARD_FAIL' : 'INVALID_INTERFERENCE_DIAGNOSTIC',
    stopAction: hardErrors.length > 0 ? 'STOP_HARD_FAIL' : 'STOP_INTERFERENCE_INVALIDATE',
    errors: [...hardErrors, ...interferenceErrors],
    hardErrors,
    interferenceErrors,
    warnings,
    exploratorySingleDevice: true,
    authorizesDefaultChange: false,
    presetsCausality: false,
    claimsProductGain: false,
  };
}

export function getSelfCheckContract() {
  return {
    studyId: 'CR-65F-ISNET-DECAY-80D7',
    baselineCommit: '8cbf229a3f3bc0a3f01221e63bf3aaf819c734d2',
    pins: DECAY_PINS,
    order: DECAY_ORDER,
    callCount: MEASURE_CALL_COUNT,
    maxRounds: MAX_ROUNDS,
    tripletThreads: TRIPLET_THREADS,
    allowedInterventionFactors: ALLOWED_INTERVENTION_FACTORS,
    longStall: { multiplier: LONG_STALL_MULTIPLIER, minMs: LONG_STALL_MIN_MS },
    budgets: {
      processTimeoutMs: PROCESS_TIMEOUT_MS,
      peakWorkingSetBytes: PEAK_WORKING_SET_BUDGET_BYTES,
      logBudgetBytes: LOG_BUDGET_BYTES,
      batchTimeoutMs: BATCH_TIMEOUT_MS,
      diskBudgetBytes: DISK_BUDGET_BYTES,
      maxInterferenceReruns: MAX_INTERFERENCE_RERUNS,
    },
    interferenceScreen: {
      windowSamples: RESIDUAL_WINDOW_SIZE,
      residualMeanLimitPp: RESIDUAL_MEAN_LIMIT_PP,
    },
    hiddenWaitLimitsMs: {
      inCallOverhead: MAX_IN_CALL_OVERHEAD_MS,
      postprocessSplitDiff: MAX_POSTPROCESS_SPLIT_DIFF_MS,
      intraRunGap: MAX_INTRA_RUN_GAP_MS,
      intraRunTotalGap: MAX_INTRA_RUN_TOTAL_GAP_MS,
      outerWrapperOverhead: MAX_OUTER_WRAPPER_OVERHEAD_MS,
      interRunOverTol: INTER_RUN_GAP_OVER_TOL_MS,
      interRunUnderTol: INTER_RUN_GAP_UNDER_TOL_MS,
      overlapTol: MAX_OVERLAP_TOL_MS,
    },
    thresholds: THRESHOLDS,
    authorizesDefaultChange: false,
    presetsCausality: false,
    claimsProductGain: false,
  };
}

// CLI entry point for independent verification & replay.
if (import.meta.main) {
  const args = process.argv.slice(2);
  const getArg = (flag) => {
    const i = args.indexOf(flag);
    return i >= 0 && i + 1 < args.length ? args[i + 1] : null;
  };
  const hasFlag = (flag) => args.includes(flag);

  const loadJson = (p) => JSON.parse(readFileSync(resolve(p), 'utf8'));
  const emit = (obj, outPath, exitCode) => {
    const text = JSON.stringify(obj, null, 2) + '\n';
    if (outPath) writeFileSync(resolve(outPath), text);
    console.log(text);
    if (exitCode) process.exitCode = exitCode;
  };

  if (hasFlag('--self-check')) {
    emit(getSelfCheckContract(), getArg('--out'), 0);
  } else {
    const runDir = getArg('--run-dir');
    const studyPath = getArg('--study');
    const round1Path = getArg('--round1');
    const roundPath = getArg('--round');
    const tripletPath = getArg('--triplet');
    const pinsPath = getArg('--pins');
    const outPath = getArg('--out');

    try {
      const pins = pinsPath ? loadJson(pinsPath) : undefined;
      if (runDir) {
        const arm = getArg('--arm');
        if (!['A', 'B', 'A24'].includes(arm)) {
          throw new Error('--run-dir requires --arm A|B|A24');
        }
        if (!pins) throw new Error('--run-dir requires --pins <pins.json>');
        const obsArg = getArg('--extra-observer') ?? 'on';
        if (obsArg !== 'on' && obsArg !== 'off') {
          throw new Error('--extra-observer must be on or off');
        }
        const reportFile = getArg('--report-file') ?? 'joined.json';
        const absDir = resolve(runDir);
        const report = loadJson(join(absDir, reportFile));
        const outputs = loadRunOutputsFromDir(absDir, (report.order ?? '').length);
        const res = verifyDecayRun(report, outputs, {
          pins,
          expectedArm: arm,
          expectedExtraObserver: obsArg === 'on',
        });
        const clean = {
          ...res,
          summary: res.summary
            ? { ...res.summary, representatives: [...res.summary.representatives.keys()] }
            : null,
        };
        emit(clean, outPath, res.ok ? 0 : 1);
      } else if (studyPath) {
        const study = loadJson(studyPath);
        const res = verifyDecayStudy(study, pins ? { pins } : {});
        emit(res, outPath, res.ok ? 0 : 1);
      } else if (round1Path) {
        const r1 = loadJson(round1Path);
        const res = verifyRound1Crossover(r1, pins ? { pins } : {});
        emit(res, outPath, res.ok ? 0 : 1);
      } else if (roundPath) {
        const rd = loadJson(roundPath);
        const res = verifyInterventionRound(rd, pins ? { pins } : {});
        emit(res, outPath, res.ok ? 0 : 1);
      } else if (tripletPath) {
        const tr = loadJson(tripletPath);
        const res = verifyTriplet241224(tr, pins ? { pins } : {});
        emit(res, outPath, res.ok ? 0 : 1);
      } else {
        console.error(
          'Usage: node decay_oracle.mjs [--self-check] | [--run-dir <dir> --pins <pins.json> --arm A|B|A24 [--extra-observer on|off]] | [--study <study.json> [--pins <pins.json>]] | [--round1 <r1.json>] | [--round <r23.json>] | [--triplet <triplet.json>] [--out <file.json>]',
        );
        process.exitCode = 2;
      }
    } catch (err) {
      emit({ ok: false, stopAction: 'STOP_HARD_FAIL', errors: [err.message] }, outPath, 1);
    }
  }
}
