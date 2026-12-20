// Statistical replay needs no model, GPU, Windows installation or dependencies.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { verifyBatch } from './oracle/stats_oracle.mjs';

export const pins = {
  ortDllSha256: 'e7eedec6a6f26dc39dc948276a75ef6d2bee3fff944d874ceed0bbd3b97bff40',
  directML: '9c9e6d822561c6c41b90e6994b3e8857cf1d66dbfb1e0c4c799c7c89b4e92da1',
  modelSha256: '60920e99c45464f2ba57bee2ad08c919a52bbf852739e96947fbb4358c0d964a',
  inputs: [
    '05ae48e357167a71d24e29c0331c0179fc6abb31f7313d1387f00d1363fcf3c5',
    'bc85fb0d1aeabf97a640feaf32bf1417b1c4ab0e40f3b12fae7b9eefce1fcb55',
  ],
};

const sorted = xs => xs.toSorted((a, b) => a - b);
const median = xs => {
  const v = sorted(xs);
  return (v[Math.floor((v.length - 1) / 2)] + v[Math.floor(v.length / 2)]) / 2;
};
const p95 = xs => sorted(xs)[Math.ceil(xs.length * 0.95) - 1];
const total = xs => xs.reduce((x, y) => x + y, 0);
const change = (a, b) => 100 * (b - a) / a;
const round = x => Math.round(x * 10000) / 10000;

// Generate complete-pair indices once, retaining six draws within each execution order.
function resamples(pairs) {
  const strata = ['AB', 'BA'].map(order => pairs.flatMap((p, i) => p.order === order ? [i] : []));
  const u64 = x => BigInt.asUintN(64, x);
  let state = 65080n;
  function index(group) {
    state = u64(state + 0x9e3779b97f4a7c15n);
    const x = u64((state ^ (state >> 30n)) * 0xbf58476d1ce4e5b9n);
    const y = u64((x ^ (x >> 27n)) * 0x94d049bb133111ebn);
    return group[Number((y ^ (y >> 31n)) % 6n)];
  }
  return Array.from({ length: 10000 }, () => strata.flatMap(g => g.map(() => index(g))));
}

function interval(samples, values) {
  const v = sorted(samples.map(draw => median(draw.map(i => values[i]))));
  return [0.025, 0.975].map(q => {
    const x = q * (v.length - 1);
    const i = Math.floor(x);
    return v[i] + (v[i + 1] - v[i]) * (x - i);
  });
}

function primary(r) {
  return r.timing.sessionOpenMs + total(r.calls.map(c => c.fullCallMs));
}

function describe(pairs, draws, value) {
  const a = pairs.map(p => value(p.armA));
  const b = pairs.map(p => value(p.armB));
  assert([...a, ...b].every(x => Number.isFinite(x) && x > 0));
  const delta = a.map((x, i) => b[i] - x);
  const pct = a.map((x, i) => change(x, b[i]));
  const by = order => median(pct.filter((_, i) => pairs[i].order === order));
  const arm = xs => ({ p50: median(xs), p95: p95(xs), min: Math.min(...xs), max: Math.max(...xs) });
  return {
    A: arm(a), B: arm(b), delta: median(delta), deltaCI: interval(draws, delta),
    pct: median(pct), pctCI: interval(draws, pct), improved: delta.filter(x => x < 0).length,
    AB: by('AB'), BA: by('BA'), worstPct: Math.max(...pct),
  };
}

function analyze(pairs) {
  const draws = resamples(pairs);
  const metrics = {
    primary, cold: r => r.timing.sessionOpenMs, outer: r => r.timing.outerWallMs,
    peakMiB: r => r.peakWorkingSetBytes / 2 ** 20,
    callP95: r => p95(r.calls.map(c => c.fullCallMs)),
    callP50: r => median(r.calls.map(c => c.fullCallMs)),
    first: r => r.calls[0].fullCallMs,
    secondThird: r => median(r.calls.slice(1, 3).map(c => c.fullCallMs)),
    fourth: r => r.calls[3].fullCallMs,
    steady: r => median(r.calls.slice(4).map(c => c.fullCallMs)),
    cpu: r => r.processCpuMs,
  };
  for (const key of ['preprocessMs', 'runMs', 'normalizeMs', 'maskMs']) {
    metrics[key] = r => total(r.calls.map(c => c[key]));
  }
  for (let i = 0; i < 12; i++) metrics['run' + (i + 1)] = r => r.calls[i].runMs;
  return Object.fromEntries(Object.entries(metrics).map(([name, fn]) => [name, describe(pairs, draws, fn)]));
}

// Per-position distributions each include one call from each independent pair.
// Within-process CPU/wall is a utilization diagnostic, not the pool size.
function positions(pairs, arm) {
  const runs = pairs.map(p => p['arm' + arm]);
  return runs[0].calls.map((_, i) => {
    const rows = runs.map(r => r.calls[i]);
    const stalls = runs.filter(({ calls }) =>
      calls[i].runMs >= Math.max(1500, calls[1].runMs + calls[2].runMs));
    const mhz = rows.map(c => c.load.mhz).filter(Number.isFinite);
    return {
      position: i + 1, stalls: stalls.length,
      p50Run: median(rows.map(c => c.runMs)), p95Run: p95(rows.map(c => c.runMs)),
      p50Full: median(rows.map(c => c.fullCallMs)), p95Full: p95(rows.map(c => c.fullCallMs)),
      elapsedAtStart: median(rows.map(c => c.elapsedMs - c.fullCallMs)),
      cpuMs: median(rows.map(c => c.cpuMs)),
      cpuPerWall: median(rows.map(c => c.cpuMs / c.fullCallMs)),
      peakObservedMiB: Math.max(...rows.map(c => c.workingSetBytes)) / 2 ** 20,
      busyPct: median(rows.map(c => c.load.busy)),
      residualPct: median(rows.map(c => c.load.busy - c.load.own)),
      reportedMHz: mhz.length ? median(mhz) : null,
    };
  });
}

function validateEvidence(batch) {
  assert.deepEqual(batch.pins, pins);
  assert.match(batch.probe, /^[a-f0-9]{64}$/);
  const pre = batch.preflight;
  assert.deepEqual(pre.threads, [batch.abPairs[0].armA.effectiveIntraThreads, 12,
    batch.abPairs[0].armA.effectiveIntraThreads]);
  assert.equal(pre.foreground.length, 2);
  assert(pre.foreground.every(x => x >= 0.05 && x <= 0.8));
  for (const name of ['missing_model', 'corrupt_or_lfs_model', 'wrong_ort_or_api',
    'bad_input_shape', 'nonfinite_input', 'thread_setter_check']) assert(pre.negativeCases.includes(name));
  for (const arm of ['A', 'B', ...(pre.threads[0] === 24 ? [] : ['A24'])]) {
    const images = pre.fingerprints[arm];
    assert.equal(images.length, 2);
    for (const f of images) {
      assert.equal(f.length, 3);
      for (const digest of f) assert.match(digest, /^[a-f0-9]{64}$/);
    }
    for (const i of [0, 1, 2]) assert.notEqual(images[0][i], images[1][i]);
  }
  let end = -Infinity;
  function check(r, expected) {
    assert.equal(r.arm, expected);
    assert(Number.isFinite(r.startedAtMs) && r.startedAtMs >= end - 2, 'overlap or reordered');
    end = r.startedAtMs + r.timing.outerWallMs;
    assert.equal(r.runtime.loadedFromOrtDir, true);
    assert.equal(r.env.CLEARROLL_ORT_EP, 'cpu');
    assert.equal(r.execution.vramMeasured, false);
    assert.equal(r.env.SPEKTRALAB_ORT_THREADS, r.inheritedEnv.SPEKTRALAB_ORT_THREADS);
    if (expected === 'A') {
      assert.equal(r.env.CLEARROLL_ORT_THREADS, r.inheritedEnv.CLEARROLL_ORT_THREADS);
      assert.equal(r.effectiveIntraThreads, pre.threads[0]);
    }
    assert.equal(r.configOverride, false);
    assert.equal(r.model.bytes, 178648008);
    assert.equal(r.model.name, 'isnet-general-use.onnx');
    assert(r.hardwareConcurrency > 0 && r.processCpuMs > 0);
    assert.equal(r.maskCacheEnabled, false);
    assert.equal(r.diskCacheEnabled, false);
    assert.equal(r.timeoutTriggered, false);
    assert.equal(r.droppedCalls, 0);
    let elapsed = r.timing.sessionOpenMs;
    for (const c of r.calls) {
      assert(c.cpuMs > 0 && c.workingSetBytes > 0 && c.workingSetBytes <= r.peakWorkingSetBytes);
      assert(c.normalizeMs > 0 && c.maskMs > 0 && c.preprocessMs > 0);
      assert(Math.abs(c.postprocessMs - c.normalizeMs - c.maskMs) < 0.01);
      assert(c.elapsedMs >= elapsed + c.fullCallMs - 0.02 && c.elapsedMs <= r.timing.outerWallMs + 1);
      assert(c.load.ac !== 0 && Number.isFinite(c.load.busy) && Number.isFinite(c.load.own));
      elapsed = c.elapsedMs;
    }
    assert(total(r.calls.map(c => c.cpuMs)) <= r.processCpuMs + 1);
  }
  batch.aaPairs.forEach((pair, i) => {
    assert.equal(pair.start, i);
    check(pair.armA1, 'A');
    check(pair.armA2, 'A');
  });
  for (const pairs of [batch.abPairs, batch.supplement24vs12 ?? []]) {
    for (const pair of pairs) {
      for (const key of pair.order) check(pair['arm' + key],
        key === 'B' ? 'B' : pairs === batch.abPairs ? 'A' : 'A24');
      for (const image of ['image0', 'image1']) {
        const m = pair.metrics[image];
        assert(m.maxAbsProb >= 0 && m.maxAbsProb <= 1e-5 && m.maxAbsSdf >= 0 && m.maxAbsSdf <= 0.002);
        assert.equal(m.maskFlips, 0);
        assert.equal(m.probThresholdFlips, 0);
      }
      if (pairs === batch.abPairs) assert.deepEqual(pair.metrics, pre.metrics);
    }
  }
}

export function summarize(batch) {
  const independent = verifyBatch(batch, { pins });
  assert(independent.ok, independent.errors.join('\n'));
  validateEvidence(batch);
  const result = analyze(batch.abPairs);
  for (const [ours, theirs] of [['primary', 'primary'], ['outer', 'outerWall'],
    ['callP95', 'p95FullCall'], ['peakMiB', 'peakWorkingSet']]) {
    const row = result[ours];
    const oracle = independent[theirs];
    assert.equal(row.improved, oracle.improvedPairs);
    assert(Math.abs(row.pct - oracle.medianPct) < 1e-8);
    assert(Math.abs(row.pctCI[0] - oracle.ci95.lower) < 1e-8);
    assert(Math.abs(row.pctCI[1] - oracle.ci95.upper) < 1e-8);
  }
  const { primary: p, callP95, peakMiB } = result;
  const signal = p.pctCI[1] < -5 && p.AB < 0 && p.BA < 0;
  const protectedMetrics = callP95.pctCI[1] <= 0 && peakMiB.pctCI[1] <= 0;
  assert.equal(independent.decisions.primarySignal, signal);
  assert.equal(independent.decisions.guardsPass, protectedMetrics);
  const summary = {
    verdict: independent.verdict, signal, protectedMetrics,
    aa: independent.aaSummary, metrics: result, stalls: independent.longStalls,
    positions: { A: positions(batch.abPairs, 'A'), B: positions(batch.abPairs, 'B') },
    supplement: batch.supplement24vs12 ? analyze(batch.supplement24vs12) : null,
  };
  return JSON.parse(JSON.stringify(summary, (_, v) => typeof v === 'number' ? round(v) : v));
}

if (import.meta.main) {
  console.log(JSON.stringify(summarize(JSON.parse(readFileSync(process.argv[2], 'utf8'))), null, 2));
}
