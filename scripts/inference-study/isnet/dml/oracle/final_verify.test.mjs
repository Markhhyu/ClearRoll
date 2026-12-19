// Final positive/negative verification tests against snapshot a067786 (CR-65F-DML-80D7).
// Zero compilation, zero GPU, zero model loading, zero private data access.

import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { spawnSync } from 'node:child_process';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

import { verifyPublishedArtifacts } from './recompute.mjs';

const HERE = dirname(fileURLToPath(import.meta.url));
const DML_DIR = resolve(HERE, '..');

function runPy(code) {
  const r = spawnSync('python', ['-B', '-c', code], {
    cwd: DML_DIR,
    encoding: 'utf8',
    timeout: 15000,
  });
  return r;
}

test('F-01..F-07 remediation positive & negative controls on snapshot a067786', () => {
  // F-01: build.mjs hooks all 6 CreateSession sites (4 CPU + 2 provider)
  const buildJs = readFileSync(resolve(DML_DIR, 'native/build.mjs'), 'utf8');
  assert.equal((buildJs.match(/probe_obs::record_session_create\(/g) ?? []).length >= 6, true);

  // F-02: trial.adapter() accepts discrete GPU and rejects integrated GPU
  const f02 = runPy(`
import trial
base = dict(dxgi=dict(ok=True, requestedAdapterLuid='0x0-0x1', adapters=[dict(
    index=0, luid='0x0-0x1', luidHigh=0, luidLow=1, vendorId=0x10de, deviceId=0x2820,
    description='Discrete GPU', adapterClass='discrete', isSoftware=False)]))
assert trial.adapter(base) == 1
igpu = dict(dxgi=dict(ok=True, requestedAdapterLuid='0x0-0x1', adapters=[dict(
    index=0, luid='0x0-0x1', luidHigh=0, luidLow=1, vendorId=0x8086, deviceId=0x46a6,
    description='Integrated GPU', adapterClass='integrated', isSoftware=False)]))
try:
    trial.adapter(igpu)
    raise SystemExit('igpu-should-fail')
except ValueError:
    pass
`);
  assert.equal(f02.status, 0, f02.stderr);

  // F-03: probe.cpp uses node_index+op_name in node_key & sets fusedCoreOpsUnobservable; trial.py enforces 80%/90% & sync bound
  const probeCpp = readFileSync(resolve(DML_DIR, 'native/probe.cpp'), 'utf8');
  assert.equal(probeCpp.includes('node_key += "#" + node_index'), true);
  assert.equal(probeCpp.includes('fusedCoreOpsUnobservable'), true);
  const trialPy = readFileSync(resolve(DML_DIR, 'trial.py'), 'utf8');
  assert.equal(trialPy.includes('p["dmlNodes"] >= .8 * p["totalNodes"]'), true);
  assert.equal(trialPy.includes('p["dmlNodeDurMs"] <= sum(c["timing"]["runSyncMs"]'), true);

  // F-04 & F-05: replay.py flags limitations (memory, warm drift, ticks>run, mixed/uncertain states),
  // provides coldFirst/active, and tolerates 0.001ms rounding in overlap_floor
  const f0405 = runPy(`
import replay
got = replay.overlap_floor([[0.0, 200.0]], [[50.0, 100.0], [99.999, 150.0]], slack=5.0)
assert abs(got - 99.997) < 1e-6, f'unexpected overlap_floor: {got}'
bad_row = dict(n=6, local=5000.0, working=[600, 600, 600, 700, 750, 800], ticks=500.0, calls=[[5, 10, 1, 3, 20]] * 6)
lims = set(replay.limitations(bad_row))
assert {'dedicated-memory', 'warm-working-set', 'engine-time-exceeds-run'}.issubset(lims)
assert replay.regression(100.0, 126.0) is True
assert replay.regression(100.0, 110.0) is False
`);
  assert.equal(f0405.status, 0, f0405.stderr);

  // F-06: probe.cpp checks directmlLoaded on provider=="DirectML" (incl. auto) and fixes epArg != "auto"
  assert.equal(probeCpp.includes('rep.provider == "DirectML" && !rep.directmlLoaded'), true);
  assert.equal(probeCpp.includes('c.midRunFallbackOccurred && epArg != "auto"'), true);

  // F-07: privacy.mjs accepts clean JSON and rejects dynamic synthetic leak
  const cleanRes = spawnSync('node', [resolve(DML_DIR, 'privacy.mjs')], {
    input: JSON.stringify({ id: 'anon_real_01', value: 1.23 }),
    encoding: 'utf8',
  });
  assert.equal(cleanRes.status, 0);
  const leakPath = ['C:', 'Users', 'alice_private', 'Photos', ['DSC', '01234.', 'ARW'].join('')].join('\\');
  const dirtyRes = spawnSync('node', [resolve(DML_DIR, 'privacy.mjs')], {
    input: JSON.stringify({ note: leakPath }),
    encoding: 'utf8',
  });
  assert.notEqual(dirtyRes.status, 0);
});

test('Independent recomputation of paired.json matches metrics.json and rejects tampering', () => {
  const paired = JSON.parse(readFileSync(resolve(DML_DIR, 'paired.json'), 'utf8'));
  const metrics = JSON.parse(readFileSync(resolve(DML_DIR, 'metrics.json'), 'utf8'));

  const ok = verifyPublishedArtifacts(paired, metrics);
  assert.equal(ok.ok, true, JSON.stringify(ok.issues));
  assert.equal(ok.layers.synthetic.diagnosticOnly, true);
  assert.equal(ok.layers.real.diagnosticOnly, true);

  // Negative control 1: tampered paired metric is caught
  const tamperedMetrics = structuredClone(metrics);
  tamperedMetrics.synthetic.summary.warm.ms += 10.0;
  const bad1 = verifyPublishedArtifacts(paired, tamperedMetrics);
  assert.equal(bad1.ok, false);
  assert.equal(bad1.issues.some((i) => i.code === 'RECOMPUTE_MISMATCH'), true);

  // Negative control 2: dropping diagnosticOnly flag is caught
  const noDiag = structuredClone(metrics);
  noDiag.real.summary.diagnosticOnly = false;
  const bad2 = verifyPublishedArtifacts(paired, noDiag);
  assert.equal(bad2.ok, false);
  assert.equal(bad2.issues.some((i) => i.code === 'MISSING_DIAGNOSTIC_ONLY_FLAG'), true);

  // Negative control 3: tampered CI endpoints on both primary (650807) and independentSeed (65087)
  const badCiPrimary = structuredClone(metrics);
  badCiPrimary.synthetic.summary.warm.primary[0] -= 0.5;
  const bad3a = verifyPublishedArtifacts(paired, badCiPrimary);
  assert.equal(bad3a.ok, false);
  assert.equal(bad3a.issues.some((i) => i.code === 'RECOMPUTE_CI_MISMATCH'), true);

  const badCiInd = structuredClone(metrics);
  badCiInd.real.summary.active.independentSeed[1] += 0.5;
  const bad3b = verifyPublishedArtifacts(paired, badCiInd);
  assert.equal(bad3b.ok, false);
  assert.equal(bad3b.issues.some((i) => i.code === 'RECOMPUTE_CI_MISMATCH'), true);

  // Negative control 4: privacy leak injected into metrics is caught
  const leaky = structuredClone(metrics);
  leaky.note = ['LAPTOP', '9XYZ12'].join('-');
  const bad4 = verifyPublishedArtifacts(paired, leaky);
  assert.equal(bad4.ok, false);
  assert.equal(bad4.issues.some((i) => i.code === 'PRIVACY_METRICS'), true);
});
