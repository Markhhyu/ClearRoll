import test from 'node:test';
import assert from 'node:assert/strict';
import {
  BASE_COMMIT,
  MUTANTS,
  TASK_ID,
  buildAcceptanceScenarios,
  createReferenceAdapter,
  fingerprintReferenceSources,
  loadRealTsCatalog,
  runAcceptanceSuite,
  runSelfTest,
} from './browse_oracle.mjs';
import {
  GROUP_ORDER,
  GROUP_SPECS,
  METRICS,
  THRESHOLDS,
  runStatsSelfTest,
} from './stats_oracle.mjs';

test('loads real desktop/src/shared/catalog.ts and fingerprints all 4 reference files', async () => {
  const realMod = await loadRealTsCatalog();
  assert.equal(typeof realMod.decodeCatalog, 'function');
  assert.equal(typeof realMod.filterEntries, 'function');
  assert.equal(typeof realMod.sortEntries, 'function');
  const hashes = fingerprintReferenceSources();
  assert.equal(Object.keys(hashes).length, 4);
  for (const hex of Object.values(hashes)) {
    assert.match(hex, /^[0-9a-f]{64}$/);
  }
});

test('all 25 frozen acceptance scenarios pass on clean reference Arm A and Arm B', async () => {
  const realMod = await loadRealTsCatalog();
  const scenarios = buildAcceptanceScenarios(realMod);
  assert.equal(scenarios.length, 25);
  const res = await runAcceptanceSuite((arm, opts) => createReferenceAdapter(arm, opts));
  assert.equal(res.failed, 0, JSON.stringify(res.results.filter((r) => !r.ok), null, 2));
  assert.equal(res.passed, 25);
});

test('mutation self-verification catches 28/28 deliberate browse defects', async () => {
  const report = await runSelfTest();
  assert.equal(report.taskId, TASK_ID);
  assert.equal(report.baseCommit, BASE_COMMIT);
  assert.equal(report.positiveControl.ok, true);
  assert.equal(report.mutationProof.total, MUTANTS.length);
  assert.equal(report.mutationProof.survived, 0, JSON.stringify(report.mutationProof.results.filter((m) => !m.caught), null, 2));
  assert.equal(report.mutationProof.caught, 28);
  assert.equal(report.ok, true);
});

test('frozen paired stats spec matches pre-registration and catches 12/12 statistical & anti-cheat mutants', () => {
  assert.deepEqual([...GROUP_ORDER], ['primary', 'small', 'sparse', 'cluster']);
  assert.deepEqual([...GROUP_SPECS.primary.orders], ['AB', 'BA', 'BA', 'AB', 'AB', 'BA']);
  assert.deepEqual([...GROUP_SPECS.small.orders], ['AB', 'BA']);
  assert.deepEqual([...GROUP_SPECS.sparse.orders], ['AB', 'BA']);
  assert.deepEqual([...GROUP_SPECS.cluster.orders], ['AB', 'BA']);
  assert.deepEqual(METRICS, ['firstScreenMs', 'listStableMs', 'backgroundDrainMs']);
  assert.equal(THRESHOLDS.primaryMinRelImprovePct, 5.0);
  assert.equal(THRESHOLDS.primaryMinAbsImproveMs, 2.0);
  assert.equal(THRESHOLDS.guardMaxRegressionMs, 0.0);

  const report = runStatsSelfTest();
  assert.equal(report.failed, 0, JSON.stringify(report.checks.filter((c) => !c.ok), null, 2));
  assert.equal(report.passed, 13);
  assert.equal(report.ok, true);
});
