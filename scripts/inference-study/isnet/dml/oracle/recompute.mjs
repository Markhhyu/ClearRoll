// Independent oracle recomputation & audit for CR-65F-DML-80D7 paired.json and metrics.json.
// Pure Node.js built-ins only; zero GPU, model, or external dependencies.

import { readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

import {
  evaluateQualitySummary,
  median,
  orderStratifiedBootstrapCI,
  scanPrivacyLeaks,
} from './verifier.mjs';

const HERE = dirname(fileURLToPath(import.meta.url));
const DML_DIR = resolve(HERE, '..');

export const PAIRED_KEYS = ['warm', 'coldFirst', 'active', 'tail', 'outer'];

function approxEq(a, b, eps = 1e-6) {
  return Number.isFinite(a) && Number.isFinite(b) && Math.abs(a - b) <= eps;
}

export function recomputePairedLayer(arms, real) {
  const expectedArms = real ? 10 : 18;
  if (!Array.isArray(arms) || arms.length !== expectedArms) {
    throw new Error(`expected ${expectedArms} arms, got ${arms?.length}`);
  }
  const inner = arms.slice(1, -1);
  const out = {};
  for (const key of PAIRED_KEYS) {
    const ab = [];
    const ba = [];
    const diffs = [];
    const states = {};
    for (let i = 0; i < inner.length; i += 2) {
      let a = inner[i];
      let b = inner[i + 1];
      const reverse = a.ep === 'dml';
      if (reverse) [a, b] = [b, a];
      if (a.ep !== 'cpu' || b.ep !== 'dml') throw new Error(`bad pair at ${i}`);
      const d = b[key] - a[key];
      const pct = (100 * d) / a[key];
      diffs.push(d);
      (reverse ? ba : ab).push(pct);
      const st = `${a.state}/${b.state}`;
      states[st] = (states[st] ?? 0) + 1;
    }
    if (ab.length !== ba.length) throw new Error(`unbalanced AB/BA for ${key}`);
    const ci = orderStratifiedBootstrapCI(ab, ba, { seed: 65087, replicates: 10000 });
    out[key] = {
      ms: median(diffs),
      pct: median([...ab, ...ba]),
      order: [ci.abMedian, ci.baMedian],
      oracleCI_65087: [ci.ciLow, ci.ciHigh],
      worst: Math.max(...ab, ...ba),
      underLine: [...ab, ...ba].filter((v) => v < -5).length,
      states,
    };
  }
  return out;
}

export function adaptMetricsQualityToOracle(qWorst, mw, mh, cpuAreaFrac) {
  const S = Math.min(mw, mh);
  return {
    mw,
    mh,
    non_finite: false,
    out_of_range: false,
    prob_max_abs_diff: qWorst.max,
    prob_p99_abs_diff: qWorst.p99,
    prob_mean_abs_diff: qWorst.mean,
    prob_flip_rate: qWorst.flip,
    confident_pixel_flips: qWorst.confident,
    pre_morph_flip_rate: qWorst.pre,
    cpu_area_fraction: cpuAreaFrac,
    mask_iou: qWorst.iou,
    area_rel_diff: qWorst.area,
    fallback_ellipse_cpu: false,
    fallback_ellipse_dml: false,
    significant_secondary_cpu: 0,
    significant_secondary_dml: qWorst.lost ? 1 : 0,
    sdf_max_abs_diff: qWorst.sdfMaxPx / S,
    sdf_p99_abs_diff: qWorst.sdf99Px / S,
    sdf_mean_abs_diff: qWorst.sdfMeanPx / S,
    sdf_sign_flip_rate: qWorst.sign,
    band_prob_max_abs_diff: qWorst.bandMax,
    band_prob_p95_abs_diff: qWorst.band95,
    band_prob_mean_abs_diff: qWorst.bandMean,
    band_flip_rate: qWorst.bandFlip,
    boundary_iou: qWorst.boundaryIoU,
    boundary_sdf_p95_abs_diff: qWorst.boundary95Px / S,
    far_field_mask_flips: qWorst.far,
    far_field_prob_violations: qWorst.farProb,
  };
}

export function verifyPublishedArtifacts(paired, metrics) {
  const issues = [];
  const observations = [];

  const pPriv = scanPrivacyLeaks(paired);
  const mPriv = scanPrivacyLeaks(metrics);
  if (!pPriv.ok) issues.push({ code: 'PRIVACY_PAIRED', detail: pPriv.failures });
  if (!mPriv.ok) issues.push({ code: 'PRIVACY_METRICS', detail: mPriv.failures });

  const layers = {};
  for (const label of ['synthetic', 'real']) {
    const real = label === 'real';
    const rec = recomputePairedLayer(paired[label], real);
    const refSum = metrics[label].summary;

    for (const key of PAIRED_KEYS) {
      const a = rec[key];
      const b = refSum[key];
      if (!approxEq(a.ms, b.ms) || !approxEq(a.pct, b.pct)) {
        issues.push({ code: 'RECOMPUTE_MISMATCH', detail: `${label}.${key} ms/pct mismatch` });
      }
      if (!approxEq(a.order[0], b.order[0]) || !approxEq(a.order[1], b.order[1])) {
        issues.push({ code: 'RECOMPUTE_ORDER_MISMATCH', detail: `${label}.${key} order mismatch` });
      }
      if (JSON.stringify(a.states) !== JSON.stringify(b.states)) {
        issues.push({ code: 'RECOMPUTE_STATES_MISMATCH', detail: `${label}.${key} states mismatch` });
      }
      if (a.worst > b.worst + 1e-6 || a.worst < b.worst - 1e-6 || a.underLine !== b.underLine) {
        issues.push({ code: 'RECOMPUTE_TAIL_MISMATCH', detail: `${label}.${key} worst/underLine mismatch` });
      }
      // On this frozen dataset (8 synthetic / 4 real pairs), independent JS
      // Mulberry32 (seed 65087) hits the exact same discrete quantile atoms as
      // both published Python bootstrap columns (primary seed 650807 and
      // independentSeed seed 65087); JS does not share Python's RNG.
      for (const col of ['primary', 'independentSeed']) {
        const refCi = b[col];
        if (
          !Array.isArray(refCi) ||
          refCi.length !== 2 ||
          !approxEq(a.oracleCI_65087[0], refCi[0]) ||
          !approxEq(a.oracleCI_65087[1], refCi[1])
        ) {
          issues.push({
            code: 'RECOMPUTE_CI_MISMATCH',
            detail: `${label}.${key}.${col} endpoint mismatch against independent JS 65087`,
          });
        }
      }
    }

    if (refSum.diagnosticOnly !== true) {
      issues.push({ code: 'MISSING_DIAGNOSTIC_ONLY_FLAG', detail: `${label} must be diagnosticOnly=true` });
    }
    if (rec.coldFirst.ms > 0) {
      observations.push(`${label}.coldFirst regressed by +${rec.coldFirst.ms.toFixed(1)} ms (+${rec.coldFirst.pct.toFixed(1)}%)`);
    }

    const profile = real ? 'complex_or_real' : 'standard_synthetic';
    for (const arm of ['auto', 'dml']) {
      const q = metrics[label].quality[arm];
      if (q.failedImages !== 0 || Object.keys(q.failures).length !== 0) {
        issues.push({ code: 'QUALITY_FAILURE_RECORDED', detail: `${label}.${arm} failedImages=${q.failedImages}` });
      }
      const adapted = adaptMetricsQualityToOracle(q.worst, 384, 384, 0.15);
      const qRes = evaluateQualitySummary(adapted, profile);
      if (!qRes.ok) {
        issues.push({ code: 'ORACLE_QUALITY_REJECT', detail: `${label}.${arm}: ${qRes.failures.map((f) => f.code).join(',')}` });
      }
    }
    layers[label] = { recomputed: rec, limitations: refSum.limitations, diagnosticOnly: refSum.diagnosticOnly };
  }

  // Record non-silent observed findings computed strictly from metrics (no hardcoded constants).
  const residualWarn = metrics.realHost?.singles?.warnings?.residualAboveLimit;
  if (residualWarn) {
    const rhStats = metrics.realHost?.singles?.stats;
    const fmtShift = (arm) => {
      const bef = rhStats?.[arm]?.[7]?.[1];
      const aft = rhStats?.[arm]?.[8]?.[1];
      return Number.isFinite(bef) && Number.isFinite(aft) ? `${(aft - bef).toFixed(2)} MiB` : 'n/a';
    };
    observations.push(
      `realHost.singles.warnings.residualAboveLimit=${residualWarn} (median after-before: dml=${fmtShift('dml')}, cpu=${fmtShift('cpu')}; source/reclamation unconfirmed)`,
    );
  }
  if (metrics.competition?.provenOverlap === false) {
    observations.push('competition (16-frame) provenOverlap=false; only extended (128-frame) proved overlap');
  }
  const postRegRows = (metrics.extended?.rows ?? [])
    .map((r, idx) => ({ idx, r }))
    .filter(({ r }) => r.postRegression);
  if (postRegRows.length > 0) {
    const details = postRegRows
      .map(({ idx, r }) => {
        const bef = Number.isFinite(r.before?.[1]) ? r.before[1].toFixed(2) : 'n/a';
        const aft = Number.isFinite(r.after?.[1]) ? r.after[1].toFixed(2) : 'n/a';
        return `row ${idx} (together=${r.together}: ${bef} -> ${aft} ms)`;
      })
      .join(', ');
    observations.push(`extended has ${postRegRows.length} row(s) with postRegression=true: ${details}`);
  }
  if (metrics.diagnostics?.dml?.nodes?.dmlFusedNodes === 1 && metrics.diagnostics?.dml?.nodes?.computeNodes === 0) {
    observations.push('diagnostics.dml fused entire graph into 1 DmlFusedNode; internal op execution inside fusion is unobservable');
  }

  return { ok: issues.length === 0, issues, observations, layers };
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const paired = JSON.parse(readFileSync(resolve(DML_DIR, 'paired.json'), 'utf8'));
  const metrics = JSON.parse(readFileSync(resolve(DML_DIR, 'metrics.json'), 'utf8'));
  const res = verifyPublishedArtifacts(paired, metrics);
  console.log(JSON.stringify({ ok: res.ok, issues: res.issues, observations: res.observations }, null, 2));
  if (!res.ok) process.exitCode = 1;
}
