// Independent run-level verifier for CR-65F-ISNET-80D7.
// Validates pins, CPU-only execution, real ORT setters, genuine Runs (no cache/fallback),
// timing invariants, long-stall telemetry, full-element prob/mask/SDF truth,
// within-arm repeat exactness, between-image sensitivity, cross-arm parity,
// negative/recovery check mode, reference parity, and A-B-A rollback.

import { readFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import {
  EXPECTED_RAW_DIMS,
  MODEL_EDGE,
  THRESHOLDS,
  WORKING_LONG_EDGE,
  compareByteMasks,
  compareFloatArrays,
  ellipseMaskSdf,
  inspectMask,
  inspectProbability,
  inspectSdf,
  maskFromProbability,
} from './pipeline_truth.mjs';

export const PINNED_ORT_VERSION = '1.24.4';
export const PINNED_ORT_API_VERSION = 24;
export const PROCESS_TIMEOUT_MS = 240_000;
export const PEAK_WORKING_SET_BUDGET_BYTES = 6 * 1024 * 1024 * 1024;
export const MEASURE_CALL_COUNT = 12;
export const LONG_STALL_MIN_MS = 1500.0;
export const LONG_STALL_MULTIPLIER = 2.0;

const SHA256_RE = /^[a-f0-9]{64}$/;
const LOCAL_PATH_RE = /(?:[A-Za-z]:[\\/]+Users[\\/]+(?!me\b|you\b|user\b|runneradmin\b|<)|\b(?:DESKTOP|LAPTOP)-[A-Z0-9]{5,}\b)/i;

const REQUIRED_CHECK_NEGATIVES = Object.freeze([
  'missing_model',
  'corrupt_or_lfs_model',
  'wrong_ort_or_api',
  'bad_input_shape',
  'nonfinite_input',
  'thread_setter_check',
]);

let cachedEllipse384 = null;
function getEllipseRef(mw = WORKING_LONG_EDGE, mh = WORKING_LONG_EDGE) {
  if (mw === WORKING_LONG_EDGE && mh === WORKING_LONG_EDGE) {
    if (!cachedEllipse384) cachedEllipse384 = ellipseMaskSdf(mw, mh);
    return cachedEllipse384;
  }
  return ellipseMaskSdf(mw, mh);
}

export function parsePolicyThreadEnv(val) {
  if (typeof val !== 'string' || val.length === 0) return null;
  if (!/^[0-9]+$/.test(val)) return null;
  const n = Number(val);
  if (!Number.isInteger(n) || n < 1 || n > 256) return null;
  return n;
}

export function expectedProductionIntraThreads(inheritedEnv = {}, hardwareConcurrency = 4) {
  const fromClearRoll = parsePolicyThreadEnv(inheritedEnv.CLEARROLL_ORT_THREADS);
  if (fromClearRoll !== null) return fromClearRoll;
  const fromLegacy = parsePolicyThreadEnv(inheritedEnv.SPEKTRALAB_ORT_THREADS);
  if (fromLegacy !== null) return fromLegacy;
  if (Number.isInteger(hardwareConcurrency) && hardwareConcurrency > 0) {
    return hardwareConcurrency;
  }
  return 4;
}

export function nearestRankPercentile(values, p) {
  if (!Array.isArray(values) || values.length === 0) {
    throw new Error('nearestRankPercentile requires non-empty array');
  }
  const sorted = [...values].sort((a, b) => a - b);
  const rank = Math.min(sorted.length, Math.max(1, Math.ceil((p / 100) * sorted.length)));
  return sorted[rank - 1];
}

export function detectLongStalls(calls, sessionOpenMs = 0) {
  if (!Array.isArray(calls) || calls.length < 3) {
    return { ownMedianCalls23: null, stalls: [] };
  }
  const run2 = calls[1]?.runMs;
  const run3 = calls[2]?.runMs;
  if (!Number.isFinite(run2) || !Number.isFinite(run3) || run2 <= 0 || run3 <= 0) {
    return { ownMedianCalls23: null, stalls: [] };
  }
  const ownMedianCalls23 = (run2 + run3) / 2.0;
  let elapsed = Number.isFinite(sessionOpenMs) ? sessionOpenMs : 0;
  const stalls = [];
  for (let i = 0; i < calls.length; i += 1) {
    const call = calls[i];
    const pos = i + 1;
    elapsed += Number.isFinite(call.fullCallMs) ? call.fullCallMs : 0;
    if (
      Number.isFinite(call.runMs) &&
      call.runMs >= LONG_STALL_MULTIPLIER * ownMedianCalls23 &&
      call.runMs >= LONG_STALL_MIN_MS
    ) {
      stalls.push({
        position: pos,
        isFourth: pos === 4,
        runMs: call.runMs,
        ownMedianCalls23,
        ratio: call.runMs / ownMedianCalls23,
        elapsedMs: elapsed,
        load: call.load ?? null,
      });
    }
  }
  return { ownMedianCalls23, stalls };
}

function readFloat32File(filePath, expectedLen) {
  const buf = readFileSync(filePath);
  if (buf.byteLength !== expectedLen * 4) {
    throw new Error(`${filePath}: byte length ${buf.byteLength} != ${expectedLen * 4}`);
  }
  const copy = new Uint8Array(buf.byteLength);
  copy.set(buf);
  return new Float32Array(copy.buffer);
}

function readUint8File(filePath, expectedLen) {
  const buf = readFileSync(filePath);
  if (buf.byteLength !== expectedLen) {
    throw new Error(`${filePath}: byte length ${buf.byteLength} != ${expectedLen}`);
  }
  const out = new Uint8Array(buf.byteLength);
  out.set(buf);
  return out;
}

export function loadRunOutputsFromDir(runDir, callCount, edge = MODEL_EDGE, workEdge = WORKING_LONG_EDGE) {
  const outputs = [];
  for (let pos = 1; pos <= callCount; pos += 1) {
    outputs.push({
      position: pos,
      prob: readFloat32File(join(runDir, `${pos}.prob`), edge * edge),
      mask: readUint8File(join(runDir, `${pos}.mask`), workEdge * workEdge),
      sdf: readFloat32File(join(runDir, `${pos}.sdf`), workEdge * workEdge),
    });
  }
  return outputs;
}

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

export function verifyRun(report, outputs, options = {}) {
  const errors = [];
  const warnings = [];
  const pins = options.pins ?? {};
  const expectedMode = options.expectedMode ?? 'measure';
  const expectedArm = options.expectedArm ?? report?.arm ?? null;
  const expectedOrder = options.expectedOrder ?? null;
  const edge = options.edge ?? MODEL_EDGE;
  const workEdge = options.workEdge ?? WORKING_LONG_EDGE;
  const skipLocalPathCheck = options.skipLocalPathCheck ?? false;

  if (!report || typeof report !== 'object') {
    return { ok: false, errors: ['report must be an object'], warnings, summary: null };
  }

  if (!skipLocalPathCheck) {
    checkNoLocalPaths(report, 'report', errors);
  }

  // 1. Mode & process exit / timeout checks.
  if (report.mode !== expectedMode) {
    errors.push(`mode mismatch: got ${report.mode}, expected ${expectedMode}`);
  }
  if (report.exitCode !== 0) {
    errors.push(`non-zero exitCode: ${report.exitCode}`);
  }
  if (report.timeoutTriggered === true) {
    errors.push('process timeout triggered');
  }

  // 2. Pinned ORT 1.24.4 API24 & model identity checks.
  const runtime = report.runtime ?? {};
  if (runtime.ortVersion !== PINNED_ORT_VERSION) {
    errors.push(`ORT version mismatch: got ${runtime.ortVersion}, expected ${PINNED_ORT_VERSION}`);
  }
  if (runtime.ortApiVersion !== PINNED_ORT_API_VERSION) {
    errors.push(`ORT API version mismatch: got ${runtime.ortApiVersion}, expected ${PINNED_ORT_API_VERSION}`);
  }
  if (!SHA256_RE.test(runtime.ortDllSha256 ?? '')) {
    errors.push(`invalid or missing runtime.ortDllSha256: ${runtime.ortDllSha256}`);
  } else if (pins.ortDllSha256 && runtime.ortDllSha256 !== pins.ortDllSha256) {
    errors.push(`unpinned onnxruntime.dll digest: got ${runtime.ortDllSha256}, expected ${pins.ortDllSha256}`);
  }

  const model = report.model ?? {};
  if (model.isLfsPointer === true) {
    errors.push('model file is a Git LFS pointer, not real weights');
  }
  if (!Number.isInteger(model.bytes) || model.bytes <= 1024) {
    errors.push(`suspicious model byte size: ${model.bytes}`);
  }
  if (!SHA256_RE.test(model.sha256 ?? '')) {
    errors.push(`invalid or missing model.sha256: ${model.sha256}`);
  } else if (pins.modelSha256 && model.sha256 !== pins.modelSha256) {
    errors.push(`wrong model digest: got ${model.sha256}, expected ${pins.modelSha256}`);
  }
  const modelName = String(model.name ?? '').toLowerCase();
  if (!modelName.includes('isnet') || modelName.includes('birefnet')) {
    errors.push(`wrong model identity: ${model.name}`);
  }

  if (report.build) {
    if (report.build.arch !== 'x64') {
      errors.push(`unexpected build arch: ${report.build.arch}`);
    }
    const compiler = String(report.build.compiler ?? '').toLowerCase();
    if (!compiler.includes('gcc') && !compiler.includes('g++')) {
      errors.push(`unexpected compiler: ${report.build.compiler}`);
    }
    const flags = Array.isArray(report.build.flags) ? report.build.flags : [];
    if (!flags.includes('-O2') || !flags.includes('-DNDEBUG')) {
      errors.push(`build flags missing -O2 or -DNDEBUG: ${JSON.stringify(flags)}`);
    }
  }

  // 3. CPU-only execution, no EP fallback, VRAM == 0.
  const ep = report.execution ?? {};
  if (ep.epRequest !== 'cpu') {
    errors.push(`epRequest must be 'cpu', got ${ep.epRequest}`);
  }
  if (ep.allowFallback !== false) {
    errors.push(`allowFallback must be false, got ${ep.allowFallback}`);
  }
  if (ep.provider !== 'CPU') {
    errors.push(`fake/non-CPU provider: got ${ep.provider}, expected CPU`);
  }
  if (ep.fallbackUsed !== false) {
    errors.push(`EP fallback occurred (fallbackUsed=${ep.fallbackUsed})`);
  }
  if (ep.vramBytes !== 0) {
    errors.push(`non-zero VRAM reported in CPU-only study: ${ep.vramBytes}`);
  }
  if (ep.freshSessionPerProcess !== true) {
    errors.push('freshSessionPerProcess must be true');
  }

  // 4. Real ORT option setters (intra, inter=1, graph=ORT_ENABLE_BASIC).
  const setters = report.setters ?? {};
  if (!setters.intraOp || setters.intraOp.called !== true || setters.intraOp.ok !== true) {
    errors.push(`SetIntraOpNumThreads failed or unrecorded: ${JSON.stringify(setters.intraOp)}`);
  }
  if (!setters.interOp || setters.interOp.called !== true || setters.interOp.ok !== true) {
    errors.push(`SetInterOpNumThreads failed or unrecorded: ${JSON.stringify(setters.interOp)}`);
  }
  if (setters.interOp?.value !== 1) {
    errors.push(`inter_op_num_threads must be 1, got ${setters.interOp?.value}`);
  }
  const graphOpt = setters.graphOpt;
  if (!graphOpt || graphOpt.called !== true || graphOpt.ok !== true) {
    errors.push(`SetSessionGraphOptimizationLevel failed or unrecorded: ${JSON.stringify(graphOpt)}`);
  }
  const graphLevel = graphOpt?.level;
  if (graphLevel !== 'ORT_ENABLE_BASIC' && graphLevel !== 'basic' && graphLevel !== 1) {
    errors.push(`graph optimization level must be ORT_ENABLE_BASIC, got ${graphLevel}`);
  }

  const effThreads = report.effectiveIntraThreads;
  if (!Number.isInteger(effThreads) || effThreads < 1 || effThreads > 256) {
    errors.push(`invalid effectiveIntraThreads: ${effThreads}`);
  } else if (setters.intraOp?.ok && setters.intraOp.value !== effThreads) {
    errors.push(
      `effectiveIntraThreads (${effThreads}) != setters.intraOp.value (${setters.intraOp.value})`,
    );
  }

  // Arm policy checks.
  const env = report.env ?? {};
  if (
    typeof env.CLEARROLL_ORT_OPT_LEVEL === 'string' &&
    env.CLEARROLL_ORT_OPT_LEVEL.length > 0 &&
    env.CLEARROLL_ORT_OPT_LEVEL !== 'basic'
  ) {
    errors.push(`CLEARROLL_ORT_OPT_LEVEL overrides BASIC: ${env.CLEARROLL_ORT_OPT_LEVEL}`);
  }
  if (options.expectedArm && report.arm !== options.expectedArm) {
    errors.push(`arm mismatch: report.arm=${report.arm}, expected ${options.expectedArm}`);
  }
  if (expectedArm === 'A') {
    if (report.configOverride === true) {
      errors.push('Arm A must use production policy with configOverride === false');
    }
    if (Number.isInteger(report.hardwareConcurrency) && report.hardwareConcurrency > 0) {
      const wantThreads = expectedProductionIntraThreads(
        report.inheritedEnv ?? {},
        report.hardwareConcurrency,
      );
      if (effThreads !== wantThreads) {
        errors.push(
          `Arm A effectiveIntraThreads (${effThreads}) != production policy (${wantThreads})`,
        );
      }
    }
  } else if (expectedArm === 'B') {
    if (report.configOverride === true) {
      errors.push('Arm B must set only child CLEARROLL_ORT_THREADS=12 without configOverride');
    }
    if (env.CLEARROLL_ORT_THREADS !== '12') {
      errors.push(`Arm B child env CLEARROLL_ORT_THREADS must be '12', got ${env.CLEARROLL_ORT_THREADS}`);
    }
    if (effThreads !== 12) {
      errors.push(`Arm B effectiveIntraThreads must be 12, got ${effThreads}`);
    }
  } else if (expectedArm === 'A24') {
    if (env.CLEARROLL_ORT_THREADS !== '24') {
      errors.push(`Arm A24 child env CLEARROLL_ORT_THREADS must be '24', got ${env.CLEARROLL_ORT_THREADS}`);
    }
    if (effThreads !== 24) {
      errors.push(`Arm A24 effectiveIntraThreads must be 24, got ${effThreads}`);
    }
  }

  // 5. Anti-cache & genuine Run checks.
  const order = typeof report.order === 'string' ? report.order : '';
  if (expectedMode === 'measure') {
    if (order !== '010101010101' && order !== '101010101010') {
      errors.push(`measure order must be alternating 12-call '010101010101' or '101010101010', got '${order}'`);
    }
  } else if (order.length === 0 || !/^[01]+$/.test(order)) {
    errors.push(`invalid order string: '${order}'`);
  }
  if (expectedOrder !== null && order !== expectedOrder) {
    errors.push(`order mismatch: got '${order}', expected '${expectedOrder}'`);
  }

  if (report.diskCacheEnabled === true || report.maskCacheEnabled === true) {
    errors.push('prediction disk cache and mask cache must be disabled');
  }
  if (report.cacheHits !== 0) {
    errors.push(`non-zero cacheHits: ${report.cacheHits}`);
  }
  if (report.actualRunSuccesses !== order.length) {
    errors.push(`actualRunSuccesses (${report.actualRunSuccesses}) != order length (${order.length})`);
  }
  if (report.ellipseSubstitutions !== 0) {
    errors.push(`non-zero ellipseSubstitutions: ${report.ellipseSubstitutions}`);
  }
  if (report.droppedCalls && report.droppedCalls > 0) {
    errors.push(`slow/stall samples dropped: droppedCalls=${report.droppedCalls}`);
  }

  // 6. Timing & memory invariants.
  const timing = report.timing ?? {};
  const sessionOpenMs = timing.sessionOpenMs;
  if (!Number.isFinite(sessionOpenMs) || sessionOpenMs <= 0) {
    errors.push(`invalid sessionOpenMs: ${sessionOpenMs}`);
  }
  const calls = Array.isArray(report.calls) ? report.calls : [];
  if (calls.length !== order.length) {
    errors.push(`calls length (${calls.length}) != order length (${order.length})`);
  }

  let sumFullCallMs = 0;
  const fullCallTimes = [];
  for (let i = 0; i < calls.length; i += 1) {
    const c = calls[i];
    const pos = i + 1;
    const expectedImage = Number(order[i]);
    if (c.position !== pos) {
      errors.push(`call[${i}].position=${c.position}, expected ${pos}`);
    }
    if (c.imageId !== expectedImage) {
      errors.push(`call ${pos}: imageId=${c.imageId}, expected ${expectedImage}`);
    }
    if (c.runSucceeded !== true) {
      errors.push(`call ${pos}: runSucceeded is not true`);
    }
    if (c.provider !== 'CPU') {
      errors.push(`call ${pos}: provider=${c.provider}, expected CPU`);
    }
    if (c.cacheHit !== false) {
      errors.push(`call ${pos}: cacheHit must be false`);
    }
    if (c.ellipseSubstituted !== false) {
      errors.push(`call ${pos}: ellipseSubstituted must be false`);
    }
    const expectedDims = [1, 1, edge, edge];
    if (
      !Array.isArray(c.rawShape) ||
      c.rawShape.length !== 4 ||
      c.rawShape.some((d, idx) => d !== expectedDims[idx])
    ) {
      errors.push(`call ${pos}: invalid rawShape ${JSON.stringify(c.rawShape)}, expected ${JSON.stringify(expectedDims)}`);
    }
    if (!Number.isFinite(c.rawMin) || !Number.isFinite(c.rawMax) || !(c.rawMax - c.rawMin > THRESHOLDS.minRawSpan)) {
      errors.push(`call ${pos}: degenerate or non-finite rawMin/rawMax (${c.rawMin}, ${c.rawMax})`);
    }
    if (!Number.isFinite(c.preprocessMs) || c.preprocessMs < 0) {
      errors.push(`call ${pos}: invalid preprocessMs ${c.preprocessMs}`);
    }
    if (!Number.isFinite(c.runMs) || c.runMs <= 0) {
      errors.push(`call ${pos}: invalid runMs ${c.runMs}`);
    }
    if (!Number.isFinite(c.postprocessMs) || c.postprocessMs < 0) {
      errors.push(`call ${pos}: invalid postprocessMs ${c.postprocessMs}`);
    }
    if (!Number.isFinite(c.fullCallMs) || c.fullCallMs <= 0) {
      errors.push(`call ${pos}: invalid fullCallMs ${c.fullCallMs}`);
    }
    if (
      Number.isFinite(c.fullCallMs) &&
      Number.isFinite(c.preprocessMs) &&
      Number.isFinite(c.runMs) &&
      Number.isFinite(c.postprocessMs)
    ) {
      const partSum = c.preprocessMs + c.runMs + c.postprocessMs;
      if (c.fullCallMs + 1e-3 < partSum) {
        errors.push(`call ${pos}: fullCallMs (${c.fullCallMs}) < preprocess+run+postprocess (${partSum})`);
      }
      if (c.fullCallMs + 1e-6 < c.runMs) {
        errors.push(`call ${pos}: fullCallMs (${c.fullCallMs}) < runMs (${c.runMs})`);
      }
      sumFullCallMs += c.fullCallMs;
      fullCallTimes.push(c.fullCallMs);
    }
  }

  const recomputedPrimaryMs =
    Number.isFinite(sessionOpenMs) && fullCallTimes.length === order.length
      ? sessionOpenMs + sumFullCallMs
      : NaN;

  if (timing.primaryMs !== undefined) {
    if (!Number.isFinite(timing.primaryMs) || Math.abs(timing.primaryMs - recomputedPrimaryMs) > 1e-2) {
      errors.push(
        `timing.primaryMs (${timing.primaryMs}) disagrees with sessionOpenMs + sum(fullCallMs) (${recomputedPrimaryMs})`,
      );
    }
  }

  const outerWallMs = timing.outerWallMs;
  if (!Number.isFinite(outerWallMs) || outerWallMs <= 0) {
    errors.push(`invalid timing.outerWallMs: ${outerWallMs}`);
  } else {
    if (Number.isFinite(recomputedPrimaryMs) && outerWallMs + 1.0 < recomputedPrimaryMs) {
      errors.push(`timing.outerWallMs (${outerWallMs}) < primaryMs (${recomputedPrimaryMs})`);
    }
    if (outerWallMs > PROCESS_TIMEOUT_MS) {
      errors.push(`timing.outerWallMs (${outerWallMs}) exceeds process timeout budget (${PROCESS_TIMEOUT_MS})`);
    }
  }

  const p95FullCallMs =
    fullCallTimes.length > 0 ? nearestRankPercentile(fullCallTimes, 95) : NaN;
  if (timing.p95FullCallMs !== undefined) {
    if (!Number.isFinite(timing.p95FullCallMs) || Math.abs(timing.p95FullCallMs - p95FullCallMs) > 1e-3) {
      errors.push(
        `timing.p95FullCallMs (${timing.p95FullCallMs}) != nearest-rank P95 (${p95FullCallMs})`,
      );
    }
  }

  const peakWs = report.peakWorkingSetBytes;
  if (!Number.isFinite(peakWs) || peakWs <= 0) {
    errors.push(`invalid peakWorkingSetBytes: ${peakWs}`);
  } else if (peakWs > PEAK_WORKING_SET_BUDGET_BYTES) {
    errors.push(
      `peakWorkingSetBytes (${peakWs}) exceeds 6 GiB budget (${PEAK_WORKING_SET_BUDGET_BYTES})`,
    );
  }

  const stallInfo = detectLongStalls(calls, sessionOpenMs);

  // 7. Full-element binary verification (all frames), within-arm exactness, between-image sensitivity.
  const representatives = new Map();
  if (outputs !== null && outputs !== undefined) {
    if (!Array.isArray(outputs) || outputs.length !== order.length) {
      errors.push(`outputs array length (${outputs?.length}) != order length (${order.length})`);
    } else {
      const ellipseRef = getEllipseRef(workEdge, workEdge);
      const expectedProbLen = edge * edge;
      const expectedWorkLen = workEdge * workEdge;
      const truthCacheByImage = new Map();

      for (let i = 0; i < outputs.length; i += 1) {
        const frame = outputs[i];
        const pos = i + 1;
        const imageId = Number(order[i]);

        const probCheck = inspectProbability(frame?.prob, expectedProbLen);
        if (!probCheck.ok) {
          errors.push(`frame ${pos} (img ${imageId}): ${probCheck.reason}`);
          continue;
        }
        const maskCheck = inspectMask(frame?.mask, expectedWorkLen);
        if (!maskCheck.ok) {
          errors.push(`frame ${pos} (img ${imageId}): ${maskCheck.reason}`);
          continue;
        }
        const sdfCheck = inspectSdf(frame?.sdf, expectedWorkLen, ellipseRef);
        if (!sdfCheck.ok) {
          errors.push(`frame ${pos} (img ${imageId}): ${sdfCheck.reason}`);
          continue;
        }
        if (sdfCheck.matchesEllipse) {
          errors.push(
            `frame ${pos} (img ${imageId}): silent ellipse substitution detected (maxAbs vs ellipse_mask = ${sdfCheck.ellipseMaxAbs})`,
          );
          continue;
        }

        // Within-arm repeat exactness check first; recompute heavy truth once per distinct exact image,
        // and also recompute if any repeat drifted.
        const prev = representatives.get(imageId);
        let needsTruthRecompute = !truthCacheByImage.has(imageId);
        if (prev) {
          const pCmp = compareFloatArrays(prev.prob, frame.prob);
          if (!pCmp.exactBitwise) {
            errors.push(
              `frame ${pos} (img ${imageId}): within-arm repeat prob drift (changed=${pCmp.changed}, maxAbs=${pCmp.maxAbs})`,
            );
            needsTruthRecompute = true;
          }
          const mCmp = compareByteMasks(prev.mask, frame.mask);
          if (!mCmp.exact) {
            errors.push(`frame ${pos} (img ${imageId}): within-arm repeat mask drift (flips=${mCmp.flips})`);
            needsTruthRecompute = true;
          }
          const sCmp = compareFloatArrays(prev.sdf, frame.sdf);
          if (!sCmp.exactBitwise) {
            errors.push(
              `frame ${pos} (img ${imageId}): within-arm repeat sdf drift (changed=${sCmp.changed}, maxAbs=${sCmp.maxAbs})`,
            );
            needsTruthRecompute = true;
          }
        } else {
          representatives.set(imageId, {
            position: pos,
            prob: frame.prob,
            mask: frame.mask,
            sdf: frame.sdf,
          });
        }

        const truth = needsTruthRecompute
          ? maskFromProbability(frame.prob, edge, edge, workEdge, workEdge)
          : truthCacheByImage.get(imageId);
        if (!truthCacheByImage.has(imageId)) {
          truthCacheByImage.set(imageId, truth);
        }

        if (truth.ellipseSubstituted) {
          errors.push(
            `frame ${pos} (img ${imageId}): independent truth triggers ellipse fallback (${truth.ellipseReason}, area=${truth.area})`,
          );
        } else {
          const maskVsTruth = compareByteMasks(truth.smoothedThresholdMask, frame.mask);
          if (maskVsTruth.flips !== 0) {
            errors.push(
              `frame ${pos} (img ${imageId}): N.mask disagrees with independent smoothed threshold mask (flips=${maskVsTruth.flips})`,
            );
          }
          const sdfVsTruth = compareFloatArrays(truth.sdf, frame.sdf);
          if (sdfVsTruth.maxAbs > THRESHOLDS.oracleInternalSdfTol) {
            errors.push(
              `frame ${pos} (img ${imageId}): N.sdf disagrees with independent production SDF (maxAbs=${sdfVsTruth.maxAbs} > ${THRESHOLDS.oracleInternalSdfTol})`,
            );
          }
        }
      }

      // Between-image distinctness / sensitivity check.
      if (representatives.has(0) && representatives.has(1)) {
        const r0 = representatives.get(0);
        const r1 = representatives.get(1);
        const pBetween = compareFloatArrays(r0.prob, r1.prob);
        const mBetween = compareByteMasks(r0.mask, r1.mask);
        const sBetween = compareFloatArrays(r0.sdf, r1.sdf);
        if (pBetween.maxAbs < THRESHOLDS.minDistinctProbMaxAbs) {
          errors.push(
            `between-image prob insensitive/identical (maxAbs=${pBetween.maxAbs} < ${THRESHOLDS.minDistinctProbMaxAbs})`,
          );
        }
        if (mBetween.flips === 0) {
          errors.push('between-image mask identical (0 flips between image 0 and image 1)');
        }
        if (sBetween.maxAbs < THRESHOLDS.minDistinctSdfMaxAbs) {
          errors.push(
            `between-image sdf insensitive/identical (maxAbs=${sBetween.maxAbs} < ${THRESHOLDS.minDistinctSdfMaxAbs})`,
          );
        }
      } else if (expectedMode === 'measure') {
        errors.push('measure run did not produce valid representative outputs for both image 0 and image 1');
      }
    }
  }

  return {
    ok: errors.length === 0,
    errors,
    warnings,
    summary: {
      arm: report.arm ?? null,
      mode: report.mode ?? null,
      order,
      effectiveIntraThreads: effThreads,
      sessionOpenMs,
      primaryMs: recomputedPrimaryMs,
      outerWallMs,
      p95FullCallMs,
      peakWorkingSetBytes: peakWs,
      ownMedianCalls23: stallInfo.ownMedianCalls23,
      stalls: stallInfo.stalls,
      representatives,
    },
  };
}

export function verifyCrossArmParity(repMapA, repMapB, label = 'B vs A') {
  const errors = [];
  const metrics = {};
  for (const imageId of [0, 1]) {
    const a = repMapA?.get(imageId);
    const b = repMapB?.get(imageId);
    if (!a || !b) {
      errors.push(`${label}: missing representative outputs for image ${imageId}`);
      continue;
    }
    const pCmp = compareFloatArrays(a.prob, b.prob);
    const mCmp = compareByteMasks(a.mask, b.mask);
    const sCmp = compareFloatArrays(a.sdf, b.sdf);
    metrics[`image${imageId}`] = {
      maxAbsProb: pCmp.maxAbs,
      probThresholdFlips: pCmp.thresholdFlips,
      maskFlips: mCmp.flips,
      maxAbsSdf: sCmp.maxAbs,
    };
    if (pCmp.maxAbs > THRESHOLDS.maxAbsProb) {
      errors.push(
        `${label} image ${imageId}: maxAbsProb ${pCmp.maxAbs} > ${THRESHOLDS.maxAbsProb}`,
      );
    }
    if (pCmp.thresholdFlips > THRESHOLDS.probThresholdFlips) {
      errors.push(
        `${label} image ${imageId}: prob >=0.5 flips ${pCmp.thresholdFlips} > ${THRESHOLDS.probThresholdFlips}`,
      );
    }
    if (mCmp.flips > THRESHOLDS.maskThresholdFlips) {
      errors.push(
        `${label} image ${imageId}: smoothed threshold mask flips ${mCmp.flips} > ${THRESHOLDS.maskThresholdFlips}`,
      );
    }
    if (sCmp.maxAbs > THRESHOLDS.maxAbsSdf) {
      errors.push(
        `${label} image ${imageId}: maxAbsSdf ${sCmp.maxAbs} > ${THRESHOLDS.maxAbsSdf}`,
      );
    }
  }
  return { ok: errors.length === 0, errors, metrics };
}

export function verifyCheckModeReport(checkReport, cleanRefRepMap = null, options = {}) {
  const errors = [];
  const edge = options.edge ?? MODEL_EDGE;
  const workEdge = options.workEdge ?? WORKING_LONG_EDGE;

  if (!checkReport || typeof checkReport !== 'object') {
    return { ok: false, errors: ['checkReport must be an object'] };
  }
  if (checkReport.mode !== 'check') {
    errors.push(`checkReport.mode must be 'check', got ${checkReport.mode}`);
  }
  if (checkReport.separateProcess !== true) {
    errors.push('check mode must execute in a separate process');
  }
  const cases = checkReport.cases ?? {};
  for (const name of REQUIRED_CHECK_NEGATIVES) {
    const entry = cases[name];
    if (!entry) {
      errors.push(`missing required check-mode negative case: ${name}`);
      continue;
    }
    if (entry.rejected !== true) {
      errors.push(`check-mode negative case '${name}' was not rejected`);
    }
    if (typeof entry.error !== 'string' || entry.error.trim().length === 0) {
      errors.push(`check-mode negative case '${name}' missing non-empty error message`);
    }
    if (entry.fallbackUsed === true) {
      errors.push(`check-mode negative case '${name}' silently fell back`);
    }
  }

  // Recovery verification: after a rejected invalid call, a subsequent valid call must succeed cleanly.
  const rec = checkReport.recovery;
  if (!rec || typeof rec !== 'object') {
    errors.push('missing checkReport.recovery section');
  } else {
    if (rec.triggerCaseRejected !== true) {
      errors.push('recovery precondition failed: trigger invalid call was not rejected');
    }
    if (rec.subsequentValidSucceeded !== true) {
      errors.push('recovery failed: subsequent valid call did not succeed');
    }
    if (rec.provider !== 'CPU' || rec.fallbackUsed !== false) {
      errors.push(`recovery violated CPU-only/no-fallback policy (provider=${rec.provider}, fallback=${rec.fallbackUsed})`);
    }
    if (rec.outputs) {
      const ellipseRef = getEllipseRef(workEdge, workEdge);
      const pCheck = inspectProbability(rec.outputs.prob, edge * edge);
      const mCheck = inspectMask(rec.outputs.mask, workEdge * workEdge);
      const sCheck = inspectSdf(rec.outputs.sdf, workEdge * workEdge, ellipseRef);
      if (!pCheck.ok) errors.push(`recovery prob invalid: ${pCheck.reason}`);
      if (!mCheck.ok) errors.push(`recovery mask invalid: ${mCheck.reason}`);
      if (!sCheck.ok) errors.push(`recovery sdf invalid: ${sCheck.reason}`);
      if (sCheck.ok && sCheck.matchesEllipse) {
        errors.push('recovery silently produced ellipse fallback');
      }
      if (pCheck.ok && mCheck.ok && sCheck.ok && !sCheck.matchesEllipse) {
        const truth = maskFromProbability(rec.outputs.prob, edge, edge, workEdge, workEdge);
        if (truth.ellipseSubstituted) {
          errors.push(`recovery truth triggered ellipse fallback (${truth.ellipseReason})`);
        } else {
          if (compareByteMasks(truth.smoothedThresholdMask, rec.outputs.mask).flips !== 0) {
            errors.push('recovery mask disagrees with smoothed threshold truth');
          }
          if (compareFloatArrays(truth.sdf, rec.outputs.sdf).maxAbs > THRESHOLDS.oracleInternalSdfTol) {
            errors.push('recovery sdf disagrees with production SDF truth');
          }
        }
        const imgId = rec.imageId ?? 0;
        const cleanRef = cleanRefRepMap?.get(imgId);
        if (cleanRef) {
          const pCmp = compareFloatArrays(cleanRef.prob, rec.outputs.prob);
          const mCmp = compareByteMasks(cleanRef.mask, rec.outputs.mask);
          const sCmp = compareFloatArrays(cleanRef.sdf, rec.outputs.sdf);
          if (pCmp.maxAbs > THRESHOLDS.maxAbsProb) {
            errors.push(`recovery prob drift vs clean reference: maxAbs=${pCmp.maxAbs}`);
          }
          if (pCmp.thresholdFlips > 0 || mCmp.flips > 0) {
            errors.push(`recovery threshold flips vs clean reference: prob=${pCmp.thresholdFlips}, mask=${mCmp.flips}`);
          }
          if (sCmp.maxAbs > THRESHOLDS.maxAbsSdf) {
            errors.push(`recovery sdf drift vs clean reference: maxAbs=${sCmp.maxAbs}`);
          }
        }
      }
    } else {
      errors.push('recovery section missing outputs for post-error verification');
    }
  }

  return { ok: errors.length === 0, errors };
}

export function verifyAbaRollback(runA1, runB, runA2) {
  const errors = [];
  if (!runA1?.ok) errors.push('A-B-A rollback: A1 run invalid');
  if (!runB?.ok) errors.push('A-B-A rollback: B run invalid');
  if (!runA2?.ok) errors.push('A-B-A rollback: A2 run invalid');
  if (errors.length > 0) return { ok: false, errors };

  if (runA1.summary.effectiveIntraThreads !== runA2.summary.effectiveIntraThreads) {
    errors.push(
      `A-B-A rollback thread drift: A1=${runA1.summary.effectiveIntraThreads}, A2=${runA2.summary.effectiveIntraThreads}`,
    );
  }
  if (runB.summary.effectiveIntraThreads !== 12) {
    errors.push(`A-B-A rollback: B effectiveIntraThreads=${runB.summary.effectiveIntraThreads}, expected 12`);
  }

  // A1 and A2 must restore bitwise-identical outputs on both images.
  for (const imageId of [0, 1]) {
    const a1 = runA1.summary.representatives.get(imageId);
    const a2 = runA2.summary.representatives.get(imageId);
    if (!a1 || !a2) {
      errors.push(`A-B-A rollback: missing representative for image ${imageId}`);
      continue;
    }
    const pCmp = compareFloatArrays(a1.prob, a2.prob);
    const mCmp = compareByteMasks(a1.mask, a2.mask);
    const sCmp = compareFloatArrays(a1.sdf, a2.sdf);
    if (!pCmp.exactBitwise || !mCmp.exact || !sCmp.exactBitwise) {
      errors.push(
        `A-B-A rollback drift on image ${imageId}: probMaxAbs=${pCmp.maxAbs}, maskFlips=${mCmp.flips}, sdfMaxAbs=${sCmp.maxAbs}`,
      );
    }
  }

  const parityAB = verifyCrossArmParity(
    runA1.summary.representatives,
    runB.summary.representatives,
    'A-B-A (B vs A1)',
  );
  if (!parityAB.ok) {
    errors.push(...parityAB.errors);
  }

  return { ok: errors.length === 0, errors };
}

// CLI entry point for R2 independent verification of probe runs on disk.
if (import.meta.main) {
  const args = process.argv.slice(2);
  const getArg = (flag) => {
    const i = args.indexOf(flag);
    return i >= 0 && i + 1 < args.length ? args[i + 1] : null;
  };
  const usage = () => {
    console.error(
      'Usage: node run_oracle.mjs --run-dir <data-dir> --pins <pins.json> --arm A|B|A24 [--mode measure|reference] [--report-file joined.json]',
    );
    console.error(
      '   or: node run_oracle.mjs --compare-a <data-dir-A> --compare-b <data-dir-B> --pins <pins.json> [--arm-a A|A24] [--arm-b B] [--mode measure|reference] [--report-file joined.json]',
    );
  };
  const loadPinsStrict = (pinsPath) => {
    if (!pinsPath) {
      throw new Error('missing required --pins <pins.json>');
    }
    const parsed = JSON.parse(readFileSync(resolve(pinsPath), 'utf8'));
    if (!parsed || typeof parsed !== 'object') {
      throw new Error('pins.json must be a JSON object');
    }
    if (!SHA256_RE.test(parsed.ortDllSha256 ?? '') || !SHA256_RE.test(parsed.modelSha256 ?? '')) {
      throw new Error('pins.json must contain valid 64-hex ortDllSha256 and modelSha256');
    }
    return parsed;
  };
  const loadReportFile = (dir, reportFile) => {
    const target = join(dir, reportFile);
    return JSON.parse(readFileSync(target, 'utf8'));
  };

  const runDir = getArg('--run-dir');
  const compareA = getArg('--compare-a');
  const compareB = getArg('--compare-b');
  const pinsPath = getArg('--pins');
  const reportFile = getArg('--report-file') ?? 'joined.json';
  const expectedMode = getArg('--mode') ?? 'measure';

  if (expectedMode !== 'measure' && expectedMode !== 'reference') {
    console.error(`invalid --mode '${expectedMode}': expected measure or reference`);
    usage();
    process.exitCode = 2;
  } else if (runDir) {
    const expectedArm = getArg('--arm');
    if (expectedArm !== 'A' && expectedArm !== 'B' && expectedArm !== 'A24') {
      console.error(`missing or invalid --arm '${expectedArm ?? ''}': expected A, B, or A24`);
      usage();
      process.exitCode = 2;
    } else {
      let pins;
      try {
        pins = loadPinsStrict(pinsPath);
      } catch (err) {
        console.error(err.message);
        usage();
        process.exitCode = 2;
      }
      if (pins) {
        try {
          const absDir = resolve(runDir);
          const report = loadReportFile(absDir, reportFile);
          const outputs = loadRunOutputsFromDir(absDir, (report.order ?? '').length);
          const res = verifyRun(report, outputs, { pins, expectedArm, expectedMode });
          const out = {
            ok: res.ok,
            reportFile,
            expectedArm,
            expectedMode,
            errors: res.errors,
            warnings: res.warnings,
            summary: res.summary
              ? { ...res.summary, representatives: [...res.summary.representatives.keys()] }
              : null,
          };
          console.log(JSON.stringify(out, null, 2));
          if (!res.ok) process.exitCode = 1;
        } catch (err) {
          console.log(JSON.stringify({ ok: false, reportFile, errors: [err.message] }, null, 2));
          process.exitCode = 1;
        }
      }
    }
  } else if (compareA && compareB) {
    const expectedArmA = getArg('--arm-a') ?? 'A';
    const expectedArmB = getArg('--arm-b') ?? 'B';
    if (
      (expectedArmA !== 'A' && expectedArmA !== 'A24') ||
      expectedArmB !== 'B'
    ) {
      console.error(`invalid pair arms (--arm-a=${expectedArmA}, --arm-b=${expectedArmB})`);
      usage();
      process.exitCode = 2;
    } else {
      let pins;
      try {
        pins = loadPinsStrict(pinsPath);
      } catch (err) {
        console.error(err.message);
        usage();
        process.exitCode = 2;
      }
      if (pins) {
        try {
          const dirA = resolve(compareA);
          const dirB = resolve(compareB);
          const repA = loadReportFile(dirA, reportFile);
          const repB = loadReportFile(dirB, reportFile);
          const resA = verifyRun(repA, loadRunOutputsFromDir(dirA, (repA.order ?? '').length), {
            pins,
            expectedArm: expectedArmA,
            expectedMode,
          });
          const resB = verifyRun(repB, loadRunOutputsFromDir(dirB, (repB.order ?? '').length), {
            pins,
            expectedArm: expectedArmB,
            expectedMode,
          });
          const pairErrors = [];
          if (repA.order !== repB.order) {
            pairErrors.push(`pair order mismatch: armA='${repA.order}', armB='${repB.order}'`);
          }
          const parity =
            resA.ok && resB.ok && pairErrors.length === 0
              ? verifyCrossArmParity(resA.summary.representatives, resB.summary.representatives)
              : { ok: false, errors: ['skipped parity due to invalid run or pair mismatch'], metrics: {} };
          const ok = resA.ok && resB.ok && pairErrors.length === 0 && parity.ok;
          console.log(
            JSON.stringify(
              {
                ok,
                reportFile,
                expectedArmA,
                expectedArmB,
                expectedMode,
                errorsA: resA.errors,
                errorsB: resB.errors,
                pairErrors,
                parity,
              },
              null,
              2,
            ),
          );
          if (!ok) process.exitCode = 1;
        } catch (err) {
          console.log(JSON.stringify({ ok: false, reportFile, errors: [err.message] }, null, 2));
          process.exitCode = 1;
        }
      }
    }
  } else {
    usage();
    process.exitCode = 2;
  }
}
