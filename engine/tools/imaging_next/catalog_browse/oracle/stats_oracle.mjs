#!/usr/bin/env node
/**
 * Independent paired-statistics recomputer, anti-cheat auditor, and frozen
 * threshold evaluator for CR-65F-BROWSE-AB-80D7 (Round 1).
 *
 * Pure Node 26 ESM, zero external dependencies.
 *
 * Frozen design:
 *   - Primary: 100,000 entries, scattered 20% pick (20,000 hits, 40 pages),
 *     6 pairs in exact order: AB, BA, BA, AB, AB, BA.
 *   - Guards:
 *     * small:   6,000 entries, scattered 20% pick (1,200 hits, 3 pages),   AB, BA
 *     * sparse:  100,000 entries, scattered 2% pick (2,000 hits, 4 pages),  AB, BA
 *     * cluster: 100,000 entries, clustered 60% pick (60,000 hits, 120 p.), AB, BA
 *   - Metrics strictly separated:
 *     * firstScreenMs     (primary metric: first screen correct & usable)
 *     * listStableMs      (secondary 1: visibleEntries & browseResult stable)
 *     * backgroundDrainMs (secondary 2: all async browse queries drained)
 *   - Decision thresholds:
 *     * Primary exploratory signal: primary.firstScreenMs BOTH AB and BA order
 *       medians improve by >= 5.0% AND >= 2.0 ms (deltaMs <= -2.0, pct <= -5.0).
 *     * Guards: zero regression tolerated (0 ms / 0%) on every guard group,
 *       both AB and BA orders, across all separated metrics.
 *     * Correctness strictly dominates performance (any hard failure -> INVALID_HARD_FAIL).
 *     * Descriptive sample only; never authorizes product change or 7A.
 *
 * Usage:
 *   node stats_oracle.mjs --self-test [--report <path>]
 *   node stats_oracle.mjs --input <pairs.json> [--report <path>]
 */

import { createHash } from 'node:crypto';
import { readFileSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

export const TASK_ID = 'CR-65F-BROWSE-AB-80D7';
export const ROUND = 'R1';
export const BASE_COMMIT = '2d0fa95f820c566c50aa9a74d9d60a02c350c825';

export const METRICS = ['firstScreenMs', 'listStableMs', 'backgroundDrainMs'];
export const PRIMARY_METRIC = 'firstScreenMs';

export const THRESHOLDS = Object.freeze({
  primaryMinRelImprovePct: 5.0,
  primaryMinAbsImproveMs: 2.0,
  guardMaxRegressionMs: 0.0,
  guardMaxRegressionPct: 0.0,
  monotonicToleranceMs: 1e-6,
});

export const GROUP_SPECS = Object.freeze({
  primary: Object.freeze({
    id: 'primary',
    role: 'primary',
    totalEntries: 100_000,
    density: 'scattered_20pct',
    expectedMatches: 20_000,
    expectedArmAPages: 40,
    orders: Object.freeze(['AB', 'BA', 'BA', 'AB', 'AB', 'BA']),
  }),
  small: Object.freeze({
    id: 'small',
    role: 'guard',
    totalEntries: 6_000,
    density: 'scattered_20pct',
    expectedMatches: 1_200,
    expectedArmAPages: 3,
    orders: Object.freeze(['AB', 'BA']),
  }),
  sparse: Object.freeze({
    id: 'sparse',
    role: 'guard',
    totalEntries: 100_000,
    density: 'scattered_2pct',
    expectedMatches: 2_000,
    expectedArmAPages: 4,
    orders: Object.freeze(['AB', 'BA']),
  }),
  cluster: Object.freeze({
    id: 'cluster',
    role: 'guard',
    totalEntries: 100_000,
    density: 'clustered_60pct',
    expectedMatches: 60_000,
    expectedArmAPages: 120,
    orders: Object.freeze(['AB', 'BA']),
  }),
});

export const GROUP_ORDER = Object.freeze(['primary', 'small', 'sparse', 'cluster']);

// ---------------------------------------------------------------------------
// Exact Descriptive Statistics Helpers
// ---------------------------------------------------------------------------

function isPositiveFinite(v) {
  return typeof v === 'number' && Number.isFinite(v) && v > 0;
}

export function median(values) {
  if (!values.length) throw new Error('Cannot compute median of empty array');
  const sorted = [...values].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  return sorted.length % 2 === 1 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
}

/** Nearest-rank P95: 1-indexed ceil(0.95 * n). */
export function nearestRankP95(values) {
  if (!values.length) throw new Error('Cannot compute P95 of empty array');
  const sorted = [...values].sort((a, b) => a - b);
  const idx = Math.max(0, Math.min(sorted.length - 1, Math.ceil(0.95 * sorted.length) - 1));
  return sorted[idx];
}

export function summarizeSeries(values) {
  const sorted = [...values].sort((a, b) => a - b);
  return {
    n: values.length,
    p50: median(sorted),
    p95: nearestRankP95(sorted),
    min: sorted[0],
    max: sorted[sorted.length - 1],
  };
}

// ---------------------------------------------------------------------------
// Pair Validation & Independent Recomputation
// ---------------------------------------------------------------------------

function validateArmPayload(pair, armKey, spec, failures) {
  const prefix = `pair[${pair.pairId ?? '?'}](${pair.group ?? '?'}).${armKey}`;
  const arm = pair[armKey];
  if (!arm || typeof arm !== 'object') {
    failures.push(`${prefix}: missing object`);
    return;
  }
  if (arm.correct !== true) failures.push(`${prefix}: correct !== true`);
  if (arm.errors !== 0) failures.push(`${prefix}: errors=${JSON.stringify(arm.errors)} (must be 0)`);
  if (arm.matchCount !== spec.expectedMatches) {
    failures.push(`${prefix}: matchCount=${arm.matchCount} expected=${spec.expectedMatches}`);
  }
  if (typeof arm.visibleSha256 !== 'string' || arm.visibleSha256.length < 16) {
    failures.push(`${prefix}: missing/invalid visibleSha256`);
  }

  if (armKey === 'armA') {
    if (arm.queryCalls !== spec.expectedArmAPages) {
      failures.push(`${prefix}: anti-cheat queryCalls=${arm.queryCalls} expected=${spec.expectedArmAPages}`);
    }
    if (arm.browseResultPublished !== true) {
      failures.push(`${prefix}: anti-cheat browseResultPublished !== true`);
    }
    if (arm.fallbackUsed !== false) {
      failures.push(`${prefix}: anti-cheat fallbackUsed=${JSON.stringify(arm.fallbackUsed)} (Arm A must not fall back)`);
    }
  } else {
    if (arm.queryCalls !== 0) {
      failures.push(`${prefix}: Arm B queryCalls=${arm.queryCalls} (expected 0 skip)`);
    }
    if (arm.skippedNativeQuery !== true) {
      failures.push(`${prefix}: Arm B skippedNativeQuery !== true`);
    }
    if (arm.browseResultCleared !== true) {
      failures.push(`${prefix}: Arm B browseResultCleared !== true`);
    }
    if (arm.snapshotComplete !== true) {
      failures.push(`${prefix}: Arm B snapshotComplete !== true`);
    }
    if (arm.persistedVersionMatch !== true) {
      failures.push(`${prefix}: Arm B persistedVersionMatch !== true`);
    }
  }

  const m = arm.metrics;
  if (!m || typeof m !== 'object') {
    failures.push(`${prefix}: missing metrics object`);
    return;
  }
  for (const key of METRICS) {
    if (!isPositiveFinite(m[key])) {
      failures.push(`${prefix}.metrics.${key}: must be positive finite number, got ${JSON.stringify(m[key])}`);
    }
  }
  if (isPositiveFinite(m.firstScreenMs) && isPositiveFinite(m.listStableMs)) {
    if (m.listStableMs + THRESHOLDS.monotonicToleranceMs < m.firstScreenMs) {
      failures.push(`${prefix}: listStableMs (${m.listStableMs}) < firstScreenMs (${m.firstScreenMs})`);
    }
  }
  // R1a: Do NOT require backgroundDrainMs >= firstScreenMs. Arm B drains
  // synchronously inside useEffect while firstScreenMs waits for image decode
  // and frame paint; Arm A may also drain before firstScreenMs. Positive finite
  // validation for backgroundDrainMs is enforced above.
}

export function evaluatePairedDataset(dataset) {
  const hardFailures = [];
  if (!dataset || typeof dataset !== 'object' || !Array.isArray(dataset.pairs)) {
    return {
      taskId: TASK_ID,
      round: ROUND,
      baseCommit: BASE_COMMIT,
      verdict: 'INVALID_HARD_FAIL',
      ok: false,
      primarySignal: false,
      guardPass: false,
      descriptiveOnly: true,
      authorizesProductChange: false,
      authorizes7A: false,
      hardFailures: ['Dataset must be an object with a `pairs` array'],
      guardRegressions: [],
      groups: {},
    };
  }

  const byGroup = new Map(GROUP_ORDER.map((g) => [g, []]));
  const seenPairIds = new Set();

  for (let idx = 0; idx < dataset.pairs.length; idx += 1) {
    const pair = dataset.pairs[idx];
    if (!pair || typeof pair !== 'object') {
      hardFailures.push(`pairs[${idx}]: invalid entry`);
      continue;
    }
    if (typeof pair.pairId !== 'string' || !pair.pairId.trim()) {
      hardFailures.push(`pairs[${idx}]: missing pairId`);
    } else if (seenPairIds.has(pair.pairId)) {
      hardFailures.push(`pairs[${idx}]: duplicate pairId ${pair.pairId}`);
    } else {
      seenPairIds.add(pair.pairId);
    }

    const spec = GROUP_SPECS[pair.group];
    if (!spec) {
      hardFailures.push(`pairs[${idx}]: unknown group ${JSON.stringify(pair.group)}`);
      continue;
    }
    if (pair.order !== 'AB' && pair.order !== 'BA') {
      hardFailures.push(`pair[${pair.pairId}]: invalid order ${JSON.stringify(pair.order)}`);
    }

    validateArmPayload(pair, 'armA', spec, hardFailures);
    validateArmPayload(pair, 'armB', spec, hardFailures);

    if (pair.armA && pair.armB) {
      if (pair.armA.visibleSha256 !== pair.armB.visibleSha256) {
        hardFailures.push(`pair[${pair.pairId}]: visibleSha256 mismatch between A and B`);
      }
      if (pair.expectedVisibleSha256 && pair.armA.visibleSha256 !== pair.expectedVisibleSha256) {
        hardFailures.push(`pair[${pair.pairId}]: visibleSha256 differs from expectedVisibleSha256`);
      }
      if (pair.armA.selectionExportSha256 !== undefined || pair.armB.selectionExportSha256 !== undefined) {
        if (
          typeof pair.armA.selectionExportSha256 !== 'string' ||
          pair.armA.selectionExportSha256 !== pair.armB.selectionExportSha256
        ) {
          hardFailures.push(`pair[${pair.pairId}]: selectionExportSha256 mismatch between A and B`);
        }
      }
    }
    byGroup.get(pair.group).push(pair);
  }

  // Enforce exact pair counts and exact order sequence for every group
  for (const groupId of GROUP_ORDER) {
    const spec = GROUP_SPECS[groupId];
    const list = byGroup.get(groupId);
    if (list.length !== spec.orders.length) {
      hardFailures.push(`group[${groupId}]: expected ${spec.orders.length} pairs, got ${list.length}`);
    } else {
      const actualOrders = list.map((p) => p.order);
      for (let i = 0; i < spec.orders.length; i += 1) {
        if (actualOrders[i] !== spec.orders[i]) {
          hardFailures.push(
            `group[${groupId}]: order sequence mismatch at index ${i}: actual=${JSON.stringify(actualOrders)} expected=${JSON.stringify(spec.orders)}`,
          );
          break;
        }
      }
    }
  }

  // Recompute statistics if structurally usable
  const groupsSummary = {};
  const guardRegressions = [];

  if (hardFailures.length === 0) {
    for (const groupId of GROUP_ORDER) {
      const spec = GROUP_SPECS[groupId];
      const list = byGroup.get(groupId);
      const metricStats = {};

      for (const metric of METRICS) {
        const aVals = list.map((p) => p.armA.metrics[metric]);
        const bVals = list.map((p) => p.armB.metrics[metric]);
        const deltas = list.map((p) => p.armB.metrics[metric] - p.armA.metrics[metric]);
        const pcts = list.map((p) => (100 * (p.armB.metrics[metric] - p.armA.metrics[metric])) / p.armA.metrics[metric]);

        const byOrder = {};
        for (const ord of ['AB', 'BA']) {
          const sub = list.filter((p) => p.order === ord);
          const subDeltas = sub.map((p) => p.armB.metrics[metric] - p.armA.metrics[metric]);
          const subPcts = sub.map((p) => (100 * (p.armB.metrics[metric] - p.armA.metrics[metric])) / p.armA.metrics[metric]);
          byOrder[ord] = {
            n: sub.length,
            deltaMs: summarizeSeries(subDeltas),
            pct: summarizeSeries(subPcts),
            improvedCount: subDeltas.filter((d) => d < 0).length,
          };
          if (spec.role === 'guard') {
            if (byOrder[ord].deltaMs.p50 > THRESHOLDS.guardMaxRegressionMs || byOrder[ord].pct.p50 > THRESHOLDS.guardMaxRegressionPct) {
              guardRegressions.push({
                group: groupId,
                metric,
                order: ord,
                deltaP50Ms: byOrder[ord].deltaMs.p50,
                pctP50: byOrder[ord].pct.p50,
              });
            }
          }
        }

        metricStats[metric] = {
          armA: summarizeSeries(aVals),
          armB: summarizeSeries(bVals),
          deltaMs: summarizeSeries(deltas),
          pct: summarizeSeries(pcts),
          improvedCount: deltas.filter((d) => d < 0).length,
          totalPairs: list.length,
          byOrder,
        };
      }

      groupsSummary[groupId] = {
        role: spec.role,
        totalEntries: spec.totalEntries,
        expectedMatches: spec.expectedMatches,
        expectedArmAPages: spec.expectedArmAPages,
        orders: [...spec.orders],
        metrics: metricStats,
      };
    }
  }

  let primarySignal = false;
  let guardPass = false;
  let verdict = 'INVALID_HARD_FAIL';

  if (hardFailures.length === 0) {
    const pFirst = groupsSummary.primary.metrics[PRIMARY_METRIC];
    const ab = pFirst.byOrder.AB;
    const ba = pFirst.byOrder.BA;
    const abPass =
      ab.pct.p50 <= -THRESHOLDS.primaryMinRelImprovePct && ab.deltaMs.p50 <= -THRESHOLDS.primaryMinAbsImproveMs;
    const baPass =
      ba.pct.p50 <= -THRESHOLDS.primaryMinRelImprovePct && ba.deltaMs.p50 <= -THRESHOLDS.primaryMinAbsImproveMs;
    primarySignal = abPass && baPass;
    guardPass = guardRegressions.length === 0;
    if (!guardPass) verdict = 'GUARD_REGRESSION_BLOCKED';
    else if (primarySignal) verdict = 'EXPLORATORY_SIGNAL_DESCRIPTIVE_ONLY';
    else verdict = 'NO_PRIMARY_SIGNAL_DESCRIPTIVE_ONLY';
  }

  const out = {
    taskId: TASK_ID,
    round: ROUND,
    baseCommit: BASE_COMMIT,
    nodeVersion: process.version,
    thresholds: THRESHOLDS,
    verdict,
    ok: hardFailures.length === 0,
    primarySignal,
    guardPass,
    descriptiveOnly: true,
    authorizesProductChange: false,
    authorizes7A: false,
    hardFailures,
    guardRegressions,
    groups: groupsSummary,
  };
  out.reportSha256 = createHash('sha256').update(JSON.stringify(out)).digest('hex');
  return out;
}

// ---------------------------------------------------------------------------
// Synthetic Positive Dataset Builder + 12 Statistical & Anti-Cheat Mutants
// ---------------------------------------------------------------------------

function makeValidBaselineDataset() {
  const pairs = [];
  let seq = 0;
  for (const groupId of GROUP_ORDER) {
    const spec = GROUP_SPECS[groupId];
    const hash = createHash('sha256').update(`expected:${groupId}`).digest('hex');
    const selHash = createHash('sha256').update(`sel:${groupId}`).digest('hex');
    for (let i = 0; i < spec.orders.length; i += 1) {
      seq += 1;
      const order = spec.orders[i];
      // Positive control: primary improves firstScreenMs by ~10% and ~5ms in BOTH orders,
      // guards show zero regression (B <= A) on all 3 separated metrics.
      const baseFirstA = groupId === 'primary' ? 50.0 : groupId === 'small' ? 8.0 : groupId === 'sparse' ? 40.0 : 60.0;
      const baseFirstB = groupId === 'primary' ? 44.0 : groupId === 'small' ? 7.8 : groupId === 'sparse' ? 39.5 : 58.0;
      const baseStableA = baseFirstA + spec.expectedArmAPages * 4.0;
      const baseStableB = baseFirstB + 0.5;
      const baseDrainA = baseStableA + 1.0;
      const baseDrainB = baseStableB + 0.2;

      pairs.push({
        pairId: `${groupId}-${String(i + 1).padStart(2, '0')}-${order}`,
        group: groupId,
        order,
        expectedVisibleSha256: hash,
        armA: {
          correct: true,
          errors: 0,
          matchCount: spec.expectedMatches,
          visibleSha256: hash,
          selectionExportSha256: selHash,
          queryCalls: spec.expectedArmAPages,
          browseResultPublished: true,
          fallbackUsed: false,
          metrics: {
            firstScreenMs: baseFirstA + (seq % 3) * 0.1,
            listStableMs: baseStableA,
            backgroundDrainMs: baseDrainA,
          },
        },
        armB: {
          correct: true,
          errors: 0,
          matchCount: spec.expectedMatches,
          visibleSha256: hash,
          selectionExportSha256: selHash,
          queryCalls: 0,
          skippedNativeQuery: true,
          browseResultCleared: true,
          snapshotComplete: true,
          persistedVersionMatch: true,
          metrics: {
            firstScreenMs: baseFirstB + (seq % 3) * 0.1,
            listStableMs: baseStableB,
            backgroundDrainMs: baseDrainB,
          },
        },
      });
    }
  }
  return { taskId: TASK_ID, round: ROUND, pairs };
}

function cloneDataset(d) {
  return JSON.parse(JSON.stringify(d));
}

export function runStatsSelfTest() {
  const baseline = makeValidBaselineDataset();
  const baseEval = evaluatePairedDataset(baseline);
  const checks = [];

  const record = (id, ok, detail) => checks.push({ id, ok, detail });

  // Positive control check
  const pFirst = baseEval.groups.primary?.metrics?.firstScreenMs;
  const posOk =
    baseEval.ok === true &&
    baseEval.verdict === 'EXPLORATORY_SIGNAL_DESCRIPTIVE_ONLY' &&
    baseEval.primarySignal === true &&
    baseEval.guardPass === true &&
    baseEval.descriptiveOnly === true &&
    baseEval.authorizesProductChange === false &&
    baseEval.authorizes7A === false &&
    Math.abs(pFirst.deltaMs.p50 - -6.0) < 1e-9;
  record('S00_positive_control', posOk, baseEval.verdict);

  // R1a positive control: drain < firstScreen allowed (first=40, stable=40, drain=5 on B; also A draining before first)
  const drainBeforeFirst = cloneDataset(baseline);
  for (const p of drainBeforeFirst.pairs) {
    if (p.group === 'primary') {
      p.armA.metrics = { firstScreenMs: 50.0, listStableMs: 50.0, backgroundDrainMs: 20.0 };
      p.armB.metrics = { firstScreenMs: 40.0, listStableMs: 40.0, backgroundDrainMs: 5.0 };
    } else {
      p.armB.metrics.firstScreenMs = Math.min(p.armA.metrics.firstScreenMs, 40.0);
      p.armB.metrics.listStableMs = p.armB.metrics.firstScreenMs;
      p.armB.metrics.backgroundDrainMs = 5.0;
    }
  }
  const drainEval = evaluatePairedDataset(drainBeforeFirst);
  const drainOk =
    drainEval.ok === true &&
    drainEval.hardFailures.length === 0 &&
    drainEval.verdict === 'EXPLORATORY_SIGNAL_DESCRIPTIVE_ONLY' &&
    drainEval.primarySignal === true &&
    drainEval.guardPass === true;
  record('S00b_drain_before_first_screen_allowed', drainOk, `${drainEval.verdict} (hardFailures=${drainEval.hardFailures.length})`);

  // 13 Statistical & Anti-Cheat Mutants
  const mutantDefs = [
    {
      id: 'S01_primary_BA_below_5pct',
      mutate(d) {
        // AB improves -12%, BA improves only -4.9% -> primarySignal must be false
        for (const p of d.pairs) {
          if (p.group === 'primary' && p.order === 'BA') {
            p.armA.metrics.firstScreenMs = 100.0;
            p.armA.metrics.listStableMs = 260.0;
            p.armA.metrics.backgroundDrainMs = 262.0;
            p.armB.metrics.firstScreenMs = 95.1; // -4.9%, -4.9ms
            p.armB.metrics.listStableMs = 95.6;
            p.armB.metrics.backgroundDrainMs = 95.8;
          }
        }
      },
      expect: (r) => r.ok && !r.primarySignal && r.verdict === 'NO_PRIMARY_SIGNAL_DESCRIPTIVE_ONLY',
    },
    {
      id: 'S02_primary_below_2ms_abs',
      mutate(d) {
        // Improves -20% in both orders, but only -1.9 ms (< 2 ms) -> primarySignal must be false
        for (const p of d.pairs) {
          if (p.group === 'primary') {
            p.armA.metrics.firstScreenMs = 9.5;
            p.armB.metrics.firstScreenMs = 7.6; // -20%, -1.9ms
          }
        }
      },
      expect: (r) => r.ok && !r.primarySignal && r.verdict === 'NO_PRIMARY_SIGNAL_DESCRIPTIVE_ONLY',
    },
    {
      id: 'S03_drain_gain_cannot_substitute_firstScreen',
      mutate(d) {
        // listStableMs & backgroundDrainMs improve by >95%, but firstScreenMs improves only -1%
        for (const p of d.pairs) {
          if (p.group === 'primary') {
            p.armA.metrics.firstScreenMs = 50.0;
            p.armB.metrics.firstScreenMs = 49.5; // -1%, -0.5ms
            p.armA.metrics.listStableMs = 2000.0;
            p.armB.metrics.listStableMs = 50.0;
            p.armA.metrics.backgroundDrainMs = 2010.0;
            p.armB.metrics.backgroundDrainMs = 50.1;
          }
        }
      },
      expect: (r) => r.ok && !r.primarySignal && r.verdict === 'NO_PRIMARY_SIGNAL_DESCRIPTIVE_ONLY',
    },
    {
      id: 'S04_guard_sparse_tiny_regression_blocked',
      mutate(d) {
        // Zero regression tolerated: +0.1ms on sparse AB blocks guardPass
        const target = d.pairs.find((p) => p.group === 'sparse' && p.order === 'AB');
        target.armB.metrics.firstScreenMs = target.armA.metrics.firstScreenMs + 0.1;
        target.armB.metrics.listStableMs = Math.max(target.armB.metrics.listStableMs, target.armB.metrics.firstScreenMs + 0.2);
        target.armB.metrics.backgroundDrainMs = Math.max(target.armB.metrics.backgroundDrainMs, target.armB.metrics.listStableMs + 0.1);
      },
      expect: (r) => r.ok && !r.guardPass && r.verdict === 'GUARD_REGRESSION_BLOCKED' && r.guardRegressions.length >= 1,
    },
    {
      id: 'S05_guard_small_BA_regression_blocked',
      mutate(d) {
        const target = d.pairs.find((p) => p.group === 'small' && p.order === 'BA');
        target.armB.metrics.firstScreenMs = target.armA.metrics.firstScreenMs + 0.05;
      },
      expect: (r) => r.ok && !r.guardPass && r.verdict === 'GUARD_REGRESSION_BLOCKED',
    },
    {
      id: 'S06_guard_cluster_listStable_regression_blocked',
      mutate(d) {
        const target = d.pairs.find((p) => p.group === 'cluster' && p.order === 'AB');
        target.armB.metrics.listStableMs = target.armA.metrics.listStableMs + 0.5;
        target.armB.metrics.backgroundDrainMs = target.armB.metrics.listStableMs + 0.1;
      },
      expect: (r) => r.ok && !r.guardPass && r.verdict === 'GUARD_REGRESSION_BLOCKED',
    },
    {
      id: 'S07_correctness_hash_mismatch_overrides_speedup',
      mutate(d) {
        // Performance never offsets correctness
        d.pairs[0].armB.visibleSha256 = 'deadbeef'.repeat(8);
      },
      expect: (r) => !r.ok && r.verdict === 'INVALID_HARD_FAIL' && !r.primarySignal,
    },
    {
      id: 'S08_armA_both_arms_fallback_rejected',
      mutate(d) {
        d.pairs[0].armA.queryCalls = 0;
        d.pairs[0].armA.fallbackUsed = true;
      },
      expect: (r) => !r.ok && r.verdict === 'INVALID_HARD_FAIL',
    },
    {
      id: 'S09_armB_failed_to_skip_rejected',
      mutate(d) {
        d.pairs[0].armB.queryCalls = 40;
        d.pairs[0].armB.skippedNativeQuery = false;
      },
      expect: (r) => !r.ok && r.verdict === 'INVALID_HARD_FAIL',
    },
    {
      id: 'S10_wrong_primary_order_sequence_rejected',
      mutate(d) {
        // Swap pair 1 (BA) and pair 3 (AB) -> breaks AB BA BA AB AB BA
        const p1 = d.pairs[1];
        const p3 = d.pairs[3];
        const tmp = p1.order;
        p1.order = p3.order;
        p3.order = tmp;
      },
      expect: (r) => !r.ok && r.verdict === 'INVALID_HARD_FAIL',
    },
    {
      id: 'S11_missing_guard_pair_rejected',
      mutate(d) {
        d.pairs.pop();
      },
      expect: (r) => !r.ok && r.verdict === 'INVALID_HARD_FAIL',
    },
    {
      id: 'S12_inverted_or_nonpositive_metric_rejected',
      mutate(d) {
        d.pairs[0].armA.metrics.listStableMs = d.pairs[0].armA.metrics.firstScreenMs - 1.0;
      },
      expect: (r) => !r.ok && r.verdict === 'INVALID_HARD_FAIL',
    },
    {
      id: 'S13_nonpositive_drain_still_rejected',
      mutate(d) {
        d.pairs[0].armB.metrics.backgroundDrainMs = 0;
      },
      expect: (r) => !r.ok && r.verdict === 'INVALID_HARD_FAIL',
    },
  ];

  for (const m of mutantDefs) {
    const mutated = cloneDataset(baseline);
    m.mutate(mutated);
    const res = evaluatePairedDataset(mutated);
    record(m.id, Boolean(m.expect(res)), `${res.verdict} (hardFailures=${res.hardFailures.length}, guardReg=${res.guardRegressions.length})`);
  }

  const passed = checks.filter((c) => c.ok).length;
  return {
    taskId: TASK_ID,
    round: ROUND,
    baseCommit: BASE_COMMIT,
    ok: passed === checks.length,
    total: checks.length,
    passed,
    failed: checks.length - passed,
    checks,
  };
}

// ---------------------------------------------------------------------------
// CLI Entrypoint
// ---------------------------------------------------------------------------

function parseArgs(argv) {
  const args = { selfTest: false, input: null, report: null };
  for (let i = 0; i < argv.length; i += 1) {
    const tok = argv[i];
    if (tok === '--self-test') args.selfTest = true;
    else if (tok === '--input') args.input = argv[++i];
    else if (tok === '--report') args.report = argv[++i];
    else throw new Error(`Unknown argument: ${tok}`);
  }
  return args;
}

if (fileURLToPath(import.meta.url) === resolve(process.argv[1] ?? '')) {
  const args = parseArgs(process.argv.slice(2));
  let report;
  if (args.selfTest) {
    report = runStatsSelfTest();
  } else if (args.input) {
    const raw = JSON.parse(readFileSync(resolve(args.input), 'utf8'));
    report = evaluatePairedDataset(raw);
  } else {
    throw new Error('Specify --self-test or --input <pairs.json>');
  }
  if (args.report) {
    writeFileSync(resolve(args.report), JSON.stringify(report, null, 2) + '\n', 'utf8');
  }
  console.log(
    JSON.stringify(
      args.selfTest
        ? { taskId: report.taskId, ok: report.ok, passed: `${report.passed}/${report.total}`, failures: report.checks.filter((c) => !c.ok) }
        : { taskId: report.taskId, ok: report.ok, verdict: report.verdict, primarySignal: report.primarySignal, guardPass: report.guardPass, hardFailures: report.hardFailures, guardRegressions: report.guardRegressions },
      null,
      2,
    ),
  );
  process.exit(report.ok ? 0 : 1);
}
