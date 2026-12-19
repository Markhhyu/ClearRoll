// Independent statistical replay, pairing/sequence validator, and verdict engine
// for CR-65F-ISNET-80D7.
// Pure JavaScript (Node built-ins only), deterministic 64-bit SplitMix64 PRNG.

import { readFileSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import {
  PEAK_WORKING_SET_BUDGET_BYTES,
  PROCESS_TIMEOUT_MS,
  verifyCrossArmParity,
  verifyRun,
} from './run_oracle.mjs';

export const BOOTSTRAP_SEED = 65080;
export const BOOTSTRAP_ITERATIONS = 10_000;
export const PRIMARY_UPPER_THRESHOLD_PCT = -5.0;
export const GUARD_UPPER_THRESHOLD_PCT = 0.0;
export const BATCH_TIMEOUT_MS = 3_600_000;
export const DISK_BUDGET_BYTES = 16 * 1024 * 1024 * 1024;
export const EXPECTED_AA_PAIR_COUNT = 2;
export const EXPECTED_AB_PAIR_COUNT = 12;

export const EXPECTED_AB_SCHEDULE = Object.freeze([
  { pairIndex: 1, order: 'AB', start: 0 },
  { pairIndex: 2, order: 'BA', start: 1 },
  { pairIndex: 3, order: 'BA', start: 0 },
  { pairIndex: 4, order: 'AB', start: 1 },
  { pairIndex: 5, order: 'AB', start: 0 },
  { pairIndex: 6, order: 'BA', start: 1 },
  { pairIndex: 7, order: 'BA', start: 0 },
  { pairIndex: 8, order: 'AB', start: 1 },
  { pairIndex: 9, order: 'AB', start: 0 },
  { pairIndex: 10, order: 'BA', start: 1 },
  { pairIndex: 11, order: 'BA', start: 0 },
  { pairIndex: 12, order: 'AB', start: 1 },
]);

const MASK64 = (1n << 64n) - 1n;

// Deterministic SplitMix64 PRNG (platform-independent BigInt arithmetic).
export function createSplitMix64(seed) {
  let state = BigInt(seed) & MASK64;
  return function nextU64() {
    state = (state + 0x9e3779b97f4a7c15n) & MASK64;
    let z = state;
    z = ((z ^ (z >> 30n)) * 0xbf58476d1ce4e5b9n) & MASK64;
    z = ((z ^ (z >> 27n)) * 0x94d049bb133111ebn) & MASK64;
    return (z ^ (z >> 31n)) & MASK64;
  };
}

export function median(values) {
  if (!Array.isArray(values) || values.length === 0) {
    throw new Error('median requires non-empty array');
  }
  const sorted = [...values].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  return sorted.length % 2 === 1 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2.0;
}

// Linear interpolation quantile (R type 7): index = p * (n - 1).
export function quantileType7(sorted, p) {
  const n = sorted.length;
  if (n === 0) throw new Error('quantileType7 requires non-empty sorted array');
  if (p <= 0) return sorted[0];
  if (p >= 1) return sorted[n - 1];
  const idx = p * (n - 1);
  const lo = Math.floor(idx);
  const hi = Math.ceil(idx);
  const frac = idx - lo;
  return sorted[lo] * (1 - frac) + sorted[hi] * frac;
}

export function quantileNearestRank(sorted, p) {
  const n = sorted.length;
  const rank = Math.min(n, Math.max(1, Math.ceil(p * n)));
  return sorted[rank - 1];
}

export function pairedRelativePercent(aVal, bVal) {
  if (!Number.isFinite(aVal) || !Number.isFinite(bVal) || aVal <= 0 || bVal <= 0) {
    throw new Error(`invalid paired positive values: A=${aVal}, B=${bVal}`);
  }
  return (100.0 * (bVal - aVal)) / aVal;
}

export function orderStratifiedMedianBootstrap(
  abValues,
  baValues,
  iterations = BOOTSTRAP_ITERATIONS,
  seed = BOOTSTRAP_SEED,
) {
  if (!Array.isArray(abValues) || abValues.length === 0) {
    throw new Error('abValues must be non-empty');
  }
  if (!Array.isArray(baValues) || baValues.length === 0) {
    throw new Error('baValues must be non-empty');
  }
  const nAB = abValues.length;
  const nBA = baValues.length;
  const total = nAB + nBA;
  const nABBig = BigInt(nAB);
  const nBABig = BigInt(nBA);
  const nextU64 = createSplitMix64(seed);
  const draws = new Float64Array(iterations);
  const sample = new Array(total);

  for (let iter = 0; iter < iterations; iter += 1) {
    for (let i = 0; i < nAB; i += 1) {
      sample[i] = abValues[Number(nextU64() % nABBig)];
    }
    for (let j = 0; j < nBA; j += 1) {
      sample[nAB + j] = baValues[Number(nextU64() % nBABig)];
    }
    sample.sort((a, b) => a - b);
    const mid = total >> 1;
    draws[iter] = total % 2 === 1 ? sample[mid] : (sample[mid - 1] + sample[mid]) / 2.0;
  }

  draws.sort();
  return {
    iterations,
    seed,
    lower: quantileType7(draws, 0.025),
    upper: quantileType7(draws, 0.975),
    nearestRankLower: quantileNearestRank(draws, 0.025),
    nearestRankUpper: quantileNearestRank(draws, 0.975),
  };
}

function expectedOrderString(start) {
  if (start === 0) return '010101010101';
  if (start === 1) return '101010101010';
  return null;
}

function evaluatePairedMetric(pairs, getter, seed = BOOTSTRAP_SEED, iterations = BOOTSTRAP_ITERATIONS) {
  const allPct = [];
  const abPct = [];
  const baPct = [];
  const start0Pct = [];
  const start1Pct = [];
  const perPair = [];

  for (const p of pairs) {
    const aVal = getter(p.recomputedA);
    const bVal = getter(p.recomputedB);
    const pct = pairedRelativePercent(aVal, bVal);
    allPct.push(pct);
    if (p.order === 'AB') abPct.push(pct);
    else baPct.push(pct);
    if (p.start === 0) start0Pct.push(pct);
    else start1Pct.push(pct);
    perPair.push({
      pairIndex: p.pairIndex,
      order: p.order,
      start: p.start,
      a: aVal,
      b: bVal,
      delta: bVal - aVal,
      pct,
    });
  }

  const ci95 = orderStratifiedMedianBootstrap(abPct, baPct, iterations, seed);
  return {
    medianPct: median(allPct),
    medianAB: median(abPct),
    medianBA: median(baPct),
    medianStart0: start0Pct.length ? median(start0Pct) : null,
    medianStart1: start1Pct.length ? median(start1Pct) : null,
    improvedPairs: allPct.filter((x) => x < 0).length,
    totalPairs: allPct.length,
    minPct: Math.min(...allPct),
    maxPct: Math.max(...allPct),
    ci95,
    perPair,
  };
}

function verifyPairBlock(pairs, options = {}) {
  const errors = [];
  const validated = [];
  const pins = options.pins ?? {};
  const expectedArmA = options.expectedArmA ?? 'A';
  const expectedArmB = options.expectedArmB ?? 'B';
  const blockLabel = options.blockLabel ?? 'abPairs';

  if (!Array.isArray(pairs) || pairs.length !== EXPECTED_AB_PAIR_COUNT) {
    errors.push(
      `${blockLabel}: expected exactly ${EXPECTED_AB_PAIR_COUNT} complete pairs, got ${pairs?.length}`,
    );
    return { ok: false, errors, validated };
  }

  const seenIndices = new Set();
  const aThreadsSet = new Set();
  const bThreadsSet = new Set();

  for (let i = 0; i < EXPECTED_AB_PAIR_COUNT; i += 1) {
    const pair = pairs[i];
    const exp = EXPECTED_AB_SCHEDULE[i];
    const tag = `${blockLabel}[${i + 1}]`;

    if (!pair || typeof pair !== 'object') {
      errors.push(`${tag}: pair must be an object`);
      continue;
    }
    if (pair.kind && pair.kind !== 'AB' && pair.kind !== 'A24B') {
      errors.push(`${tag}: unexpected pair kind '${pair.kind}' mixed into A/B block`);
    }
    if (pair.pairIndex !== exp.pairIndex) {
      errors.push(`${tag}: pairIndex=${pair.pairIndex}, expected ${exp.pairIndex}`);
    }
    if (seenIndices.has(pair.pairIndex)) {
      errors.push(`${tag}: duplicate pairIndex ${pair.pairIndex}`);
    }
    seenIndices.add(pair.pairIndex);

    if (pair.order !== exp.order) {
      errors.push(`${tag}: order='${pair.order}', expected '${exp.order}'`);
    }
    if (pair.start !== exp.start) {
      errors.push(`${tag}: start=${pair.start}, expected ${exp.start}`);
    }

    const wantOrderStr = expectedOrderString(exp.start);
    if (!pair.armA || !pair.armB) {
      errors.push(`${tag}: missing armA or armB run report`);
      continue;
    }

    // Verify execution timestamp ordering if provided (AB: A before B; BA: B before A).
    if (
      Number.isFinite(pair.armA.startedAtMs) &&
      Number.isFinite(pair.armB.startedAtMs)
    ) {
      if (exp.order === 'AB' && pair.armA.startedAtMs > pair.armB.startedAtMs) {
        errors.push(`${tag}: AB pair executed armB before armA`);
      }
      if (exp.order === 'BA' && pair.armB.startedAtMs > pair.armA.startedAtMs) {
        errors.push(`${tag}: BA pair executed armA before armB`);
      }
    }

    const resA = verifyRun(pair.armA, pair.outputsA ?? null, {
      pins,
      expectedMode: 'measure',
      expectedArm: expectedArmA,
      expectedOrder: wantOrderStr,
      edge: options.edge,
      workEdge: options.workEdge,
      skipLocalPathCheck: options.skipLocalPathCheck,
    });
    const resB = verifyRun(pair.armB, pair.outputsB ?? null, {
      pins,
      expectedMode: 'measure',
      expectedArm: expectedArmB,
      expectedOrder: wantOrderStr,
      edge: options.edge,
      workEdge: options.workEdge,
      skipLocalPathCheck: options.skipLocalPathCheck,
    });

    if (!resA.ok) {
      for (const e of resA.errors) errors.push(`${tag}.armA: ${e}`);
    }
    if (!resB.ok) {
      for (const e of resB.errors) errors.push(`${tag}.armB: ${e}`);
    }

    if (resA.ok && resB.ok && pair.outputsA && pair.outputsB) {
      const parity = verifyCrossArmParity(
        resA.summary.representatives,
        resB.summary.representatives,
        `${tag} B vs A`,
      );
      if (!parity.ok) {
        for (const e of parity.errors) errors.push(e);
      }
    }

    if (resA.summary) aThreadsSet.add(resA.summary.effectiveIntraThreads);
    if (resB.summary) bThreadsSet.add(resB.summary.effectiveIntraThreads);

    if (resA.ok && resB.ok) {
      validated.push({
        pairIndex: exp.pairIndex,
        order: exp.order,
        start: exp.start,
        recomputedA: resA.summary,
        recomputedB: resB.summary,
      });
    }
  }

  if (aThreadsSet.size > 1) {
    errors.push(`${blockLabel}: inconsistent armA effectiveIntraThreads across pairs: ${[...aThreadsSet].join(',')}`);
  }
  if (bThreadsSet.size > 1) {
    errors.push(`${blockLabel}: inconsistent armB effectiveIntraThreads across pairs: ${[...bThreadsSet].join(',')}`);
  }

  const aThreads = aThreadsSet.size === 1 ? [...aThreadsSet][0] : null;
  const bThreads = bThreadsSet.size === 1 ? [...bThreadsSet][0] : null;

  return {
    ok: errors.length === 0 && validated.length === EXPECTED_AB_PAIR_COUNT,
    errors,
    validated,
    aThreads,
    bThreads,
  };
}

export function verifyBatch(batch, options = {}) {
  const errors = [];
  const warnings = [];
  const pins = options.pins ?? batch?.pins ?? {};
  const requireSupplementWhenANot24 = options.requireSupplementWhenANot24 ?? true;

  if (!batch || typeof batch !== 'object') {
    return {
      ok: false,
      verdict: 'INVALID_HARD_FAIL',
      errors: ['batch must be an object'],
      warnings,
      exploratorySingleDevice: true,
      authorizesDefaultChange: false,
    };
  }

  // 1. Policy guard: never recommend default changes in this exploratory single-device study.
  if (batch.authorizesDefaultChange === true || batch.recommendsDefaultChange === true) {
    errors.push('exploratory single-device study must NEVER authorize or recommend default changes');
  }

  // 2. Batch invalidation, budgets, hard failures & timeouts.
  const env = batch.batchStatus ?? {};
  if (env.competingHeavyJob === true) {
    errors.push('batch invalidated: external competing heavy job detected');
  }
  if (env.acPowerLost === true) {
    errors.push('batch invalidated: AC power loss detected');
  }
  if (env.batchInvalidated === true) {
    errors.push('batch invalidated flag is true');
  }
  if (env.hardFailures && env.hardFailures > 0) {
    errors.push(`non-zero hardFailures: ${env.hardFailures}`);
  }
  if (env.timeouts && env.timeouts > 0) {
    errors.push(`non-zero timeouts: ${env.timeouts}`);
  }
  if (env.correctnessFailures && env.correctnessFailures > 0) {
    errors.push(`non-zero correctnessFailures: ${env.correctnessFailures}`);
  }
  if (env.recoveryFailures && env.recoveryFailures > 0) {
    errors.push(`non-zero recoveryFailures: ${env.recoveryFailures}`);
  }
  if (!Number.isFinite(env.batchElapsedMs) || env.batchElapsedMs <= 0) {
    errors.push(`invalid batchElapsedMs: ${env.batchElapsedMs}`);
  } else if (env.batchElapsedMs > BATCH_TIMEOUT_MS) {
    errors.push(`batchElapsedMs (${env.batchElapsedMs}) exceeds 3600s batch budget (${BATCH_TIMEOUT_MS})`);
  }
  if (!Number.isFinite(env.diskUsedBytes) || env.diskUsedBytes < 0) {
    errors.push(`invalid diskUsedBytes: ${env.diskUsedBytes}`);
  } else if (env.diskUsedBytes > DISK_BUDGET_BYTES) {
    errors.push(`diskUsedBytes (${env.diskUsedBytes}) exceeds 16 GiB disk budget (${DISK_BUDGET_BYTES})`);
  }
  if (env.droppedPairs && env.droppedPairs > 0) {
    errors.push(`slow/failed pairs dropped: droppedPairs=${env.droppedPairs}`);
  }

  // 3. Preflight gates & 2 A/A calibration pairs.
  const preflight = batch.preflight ?? {};
  if (preflight.checkPassed !== true) {
    errors.push('preflight check (invalid+positive+recovery) did not pass');
  }
  if (preflight.referenceParityPassed !== true) {
    errors.push('preflight production reference parity did not pass');
  }
  if (preflight.abaRollbackPassed !== true) {
    errors.push('preflight A-B-A rebuild rollback did not pass');
  }

  const aaPairs = batch.aaPairs;
  const aaSummary = [];
  if (!Array.isArray(aaPairs) || aaPairs.length !== EXPECTED_AA_PAIR_COUNT) {
    errors.push(`expected ${EXPECTED_AA_PAIR_COUNT} A/A pairs before A/B, got ${aaPairs?.length}`);
  } else {
    for (let i = 0; i < aaPairs.length; i += 1) {
      const p = aaPairs[i];
      const tag = `aaPairs[${i + 1}]`;
      if (!p || !p.armA1 || !p.armA2) {
        errors.push(`${tag}: missing armA1 or armA2`);
        continue;
      }
      const wantOrder = expectedOrderString(p.start ?? i);
      const r1 = verifyRun(p.armA1, p.outputsA1 ?? null, {
        pins,
        expectedMode: 'measure',
        expectedArm: 'A',
        expectedOrder: wantOrder,
        edge: options.edge,
        workEdge: options.workEdge,
        skipLocalPathCheck: options.skipLocalPathCheck,
      });
      const r2 = verifyRun(p.armA2, p.outputsA2 ?? null, {
        pins,
        expectedMode: 'measure',
        expectedArm: 'A',
        expectedOrder: wantOrder,
        edge: options.edge,
        workEdge: options.workEdge,
        skipLocalPathCheck: options.skipLocalPathCheck,
      });
      if (!r1.ok) for (const e of r1.errors) errors.push(`${tag}.armA1: ${e}`);
      if (!r2.ok) for (const e of r2.errors) errors.push(`${tag}.armA2: ${e}`);
      if (r1.ok && r2.ok) {
        aaSummary.push({
          pairIndex: i + 1,
          start: p.start ?? i,
          primaryPct: pairedRelativePercent(r1.summary.primaryMs, r2.summary.primaryMs),
          p95Pct: pairedRelativePercent(r1.summary.p95FullCallMs, r2.summary.p95FullCallMs),
          wsPct: pairedRelativePercent(
            r1.summary.peakWorkingSetBytes,
            r2.summary.peakWorkingSetBytes,
          ),
        });
      }
    }
  }

  // 4. Primary 12 A/B pairs verification & raw recomputation.
  const abCheck = verifyPairBlock(batch.abPairs, {
    pins,
    expectedArmA: 'A',
    expectedArmB: 'B',
    blockLabel: 'abPairs',
    edge: options.edge,
    workEdge: options.workEdge,
    skipLocalPathCheck: options.skipLocalPathCheck,
  });
  errors.push(...abCheck.errors);

  // Check if A != 24 requires additional 24 vs 12 supplement.
  const requires24vs12 = abCheck.aThreads !== null && abCheck.aThreads !== 24;
  if (abCheck.aThreads !== null && abCheck.bThreads !== null && abCheck.aThreads === abCheck.bThreads) {
    warnings.push(
      `Arm A effectiveIntraThreads (${abCheck.aThreads}) equals Arm B (${abCheck.bThreads}); primary A/B is a same-thread null comparison`,
    );
  }
  let supplementResult = null;
  if (requires24vs12) {
    if (!batch.supplement24vs12) {
      if (requireSupplementWhenANot24) {
        errors.push(
          `Arm A effectiveIntraThreads=${abCheck.aThreads} != 24, so additional 24 vs 12 comparison is required`,
        );
      } else {
        warnings.push('Arm A != 24; additional 24 vs 12 comparison not yet provided');
      }
    } else {
      const supCheck = verifyPairBlock(batch.supplement24vs12, {
        pins,
        expectedArmA: 'A24',
        expectedArmB: 'B',
        blockLabel: 'supplement24vs12',
        edge: options.edge,
        workEdge: options.workEdge,
        skipLocalPathCheck: options.skipLocalPathCheck,
      });
      errors.push(...supCheck.errors);
      if (supCheck.ok) {
        supplementResult = {
          primary: evaluatePairedMetric(supCheck.validated, (r) => r.primaryMs),
          p95FullCall: evaluatePairedMetric(supCheck.validated, (r) => r.p95FullCallMs),
          peakWorkingSet: evaluatePairedMetric(supCheck.validated, (r) => r.peakWorkingSetBytes),
        };
      }
    }
  }

  if (errors.length > 0 || !abCheck.ok) {
    return {
      ok: false,
      verdict: 'INVALID_HARD_FAIL',
      errors,
      warnings,
      aThreads: abCheck.aThreads,
      bThreads: abCheck.bThreads,
      requires24vs12,
      aaSummary,
      exploratorySingleDevice: true,
      authorizesDefaultChange: false,
    };
  }

  // 5. Independent bootstrap & guard evaluation on the 12 validated pairs.
  const primary = evaluatePairedMetric(abCheck.validated, (r) => r.primaryMs);
  const outerWall = evaluatePairedMetric(abCheck.validated, (r) => r.outerWallMs);
  const p95FullCall = evaluatePairedMetric(abCheck.validated, (r) => r.p95FullCallMs);
  const peakWorkingSet = evaluatePairedMetric(abCheck.validated, (r) => r.peakWorkingSetBytes);

  // Collect long-stall diagnostics across all 24 runs (never removed!).
  const longStalls = [];
  for (const p of abCheck.validated) {
    for (const [armLabel, sum] of [
      ['A', p.recomputedA],
      ['B', p.recomputedB],
    ]) {
      for (const s of sum.stalls) {
        longStalls.push({
          pairIndex: p.pairIndex,
          order: p.order,
          start: p.start,
          arm: armLabel,
          ...s,
        });
      }
    }
  }

  // 6. Cross-check against batch.reportedSummary if provided (catch tampered stats/seed/CI).
  if (batch.reportedSummary && typeof batch.reportedSummary === 'object') {
    const rep = batch.reportedSummary;
    const tol = 1e-4;
    if (rep.bootstrapSeed !== undefined && rep.bootstrapSeed !== BOOTSTRAP_SEED) {
      errors.push(`reported bootstrapSeed (${rep.bootstrapSeed}) != frozen ${BOOTSTRAP_SEED}`);
    }
    if (rep.bootstrapIterations !== undefined && rep.bootstrapIterations !== BOOTSTRAP_ITERATIONS) {
      errors.push(
        `reported bootstrapIterations (${rep.bootstrapIterations}) != frozen ${BOOTSTRAP_ITERATIONS}`,
      );
    }
    const checkNum = (name, got, want) => {
      if (got !== undefined) {
        if (!Number.isFinite(got) || Math.abs(got - want) > tol) {
          errors.push(`recomputation mismatch on ${name}: reported=${got}, recomputed=${want}`);
        }
      }
    };
    checkNum('primary.medianPct', rep.primary?.medianPct, primary.medianPct);
    checkNum('primary.medianAB', rep.primary?.medianAB, primary.medianAB);
    checkNum('primary.medianBA', rep.primary?.medianBA, primary.medianBA);
    checkNum('primary.ci95.lower', rep.primary?.ci95?.lower, primary.ci95.lower);
    checkNum('primary.ci95.upper', rep.primary?.ci95?.upper, primary.ci95.upper);
    checkNum('p95FullCall.ci95.upper', rep.p95FullCall?.ci95?.upper, p95FullCall.ci95.upper);
    checkNum(
      'peakWorkingSet.ci95.upper',
      rep.peakWorkingSet?.ci95?.upper,
      peakWorkingSet.ci95.upper,
    );
  }

  if (errors.length > 0) {
    return {
      ok: false,
      verdict: 'INVALID_HARD_FAIL',
      errors,
      warnings,
      aThreads: abCheck.aThreads,
      bThreads: abCheck.bThreads,
      requires24vs12,
      aaSummary,
      primary,
      outerWall,
      p95FullCall,
      peakWorkingSet,
      longStalls,
      supplementResult,
      exploratorySingleDevice: true,
      authorizesDefaultChange: false,
    };
  }

  // 7. Frozen decision rules.
  const primaryUpperPass = primary.ci95.upper < PRIMARY_UPPER_THRESHOLD_PCT;
  const bothOrderMediansNegative = primary.medianAB < 0 && primary.medianBA < 0;
  const primarySignal = primaryUpperPass && bothOrderMediansNegative;
  const guardP95Pass = p95FullCall.ci95.upper <= GUARD_UPPER_THRESHOLD_PCT;
  const guardWsPass = peakWorkingSet.ci95.upper <= GUARD_UPPER_THRESHOLD_PCT;
  const guardsPass = guardP95Pass && guardWsPass;

  let verdict;
  if (!guardsPass) {
    verdict = 'VALID_GUARD_FAILED';
  } else if (primarySignal) {
    verdict = 'VALID_EXPLORATORY_SIGNAL';
  } else {
    verdict = 'VALID_NO_SIGNAL';
  }

  return {
    ok: true,
    verdict,
    errors: [],
    warnings,
    aThreads: abCheck.aThreads,
    bThreads: abCheck.bThreads,
    requires24vs12,
    aaSummary,
    decisions: {
      primaryUpperPass,
      bothOrderMediansNegative,
      primarySignal,
      guardP95Pass,
      guardWsPass,
      guardsPass,
    },
    primary,
    outerWall,
    p95FullCall,
    peakWorkingSet,
    longStalls,
    supplementResult,
    exploratorySingleDevice: true,
    authorizesDefaultChange: false,
  };
}

// CLI entry point for R2 independent statistical replay.
if (import.meta.main) {
  const args = process.argv.slice(2);
  const getArg = (flag) => {
    const i = args.indexOf(flag);
    return i >= 0 && i + 1 < args.length ? args[i + 1] : null;
  };
  const inputPath = getArg('--input');
  const reportPath = getArg('--report');
  if (!inputPath) {
    console.error('Usage: node stats_oracle.mjs --input <batch.json> [--report <out.json>]');
    process.exitCode = 2;
  } else {
    const batch = JSON.parse(readFileSync(resolve(inputPath), 'utf8'));
    const res = verifyBatch(batch);
    const json = JSON.stringify(res, null, 2) + '\n';
    if (reportPath) {
      writeFileSync(resolve(reportPath), json);
    }
    console.log(json);
    if (!res.ok) process.exitCode = 1;
  }
}
