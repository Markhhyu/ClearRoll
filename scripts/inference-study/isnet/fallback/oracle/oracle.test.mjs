// Executable positive & counterexample test suite for CR-65F-AI-FALLBACK-80D7.
// Proves discriminative power with zero compilation, zero GPU, zero model, and zero user data.

import test from 'node:test';
import assert from 'node:assert/strict';

import {
  BASELINE_COMMIT,
  REQUIRED_PROBES,
  TASK_ID,
  adaptCandidateBundle,
  buildCentreEllipseMask,
  compareCoverageBytes,
  computeBinaryIoU,
  evaluateFallbackAcceptance,
  scanPrivacyLeaks,
  sha256Bytes,
  sha256Float32,
  validateActualExecutionIdentity,
  validateAutoCpuFallback,
  validateCacheProvenance,
  validateExplicitContract,
  validateFault362Suite,
  validateHeuristicAndOtherFallbacks,
  validateInferenceProvenance,
  validateIsolationAndPrivacy,
  validateLegacyAndRealConsumers,
  validateNoPollutionOnFailureOrCancel,
  validateNormalChainAndDefaultRelease,
  validateRecoveryAndSwitching,
} from './verifier.mjs';
import {
  COUNTEREXAMPLE_MUTANTS,
  PROBE_CATALOG,
  buildSyntheticOffCentreMask,
  createSimulatedHostDriver,
  executeProbes,
} from './probes.mjs';

function hasCode(res, code) {
  const list = [
    ...(res.failures ?? []),
    ...(res.functional_failures ?? []),
    ...(res.evidence_failures ?? []),
  ];
  return list.some((f) => f.code === code);
}

test('pre-registration metadata and probe catalog match frozen contract', () => {
  assert.equal(TASK_ID, 'CR-65F-AI-FALLBACK-80D7');
  assert.equal(BASELINE_COMMIT, 'ec1158db74bef2f108865641bb7262e61d704c7e');
  assert.deepEqual(
    PROBE_CATALOG.map((p) => p.id),
    [...REQUIRED_PROBES],
  );
});

test('reference 60%x76% centre ellipse detector separates off-centre synthetic subject from ellipse fallback', () => {
  const ellipse = buildCentreEllipseMask(32, 32);
  const offCentre = buildSyntheticOffCentreMask('scene_a');
  assert.equal(computeBinaryIoU(ellipse, ellipse), 1.0);
  const areaFrac = ellipse.reduce((acc, v) => acc + (v >= 128 ? 1 : 0), 0) / ellipse.length;
  assert.ok(areaFrac > 0.33 && areaFrac < 0.39, `expected ~0.358 ellipse area fraction, got ${areaFrac}`);
  const crossIoU = computeBinaryIoU(offCentre, ellipse);
  assert.ok(crossIoU < 0.15, `expected low IoU between off-centre scene and centre ellipse, got ${crossIoU}`);

  const cmpSame = compareCoverageBytes(offCentre, offCentre);
  assert.equal(cmpSame.maxByteDiff, 0);
  assert.equal(cmpSame.iou, 1.0);
  assert.equal(sha256Bytes(offCentre).length, 64);
  assert.equal(sha256Float32(Float32Array.from([0.1, 0.9])).length, 64);
});

test('POSITIVE: compliant simulated host (legacy direct miss & legacy unknown hit) both pass all 13 probes', () => {
  for (const mode of ['compliant', 'compliant_legacy_unknown_hit']) {
    const bundle = executeProbes(createSimulatedHostDriver(mode), { candidate_commit: mode });
    const res = evaluateFallbackAcceptance(bundle);
    assert.equal(res.verdict, 'accept_candidate', `${mode} failed: ${JSON.stringify(res.functional_failures)}`);
    assert.equal(res.ok, true);
    assert.equal(res.missing_probes.length, 0);
    assert.equal(res.functional_failures.length, 0);
    assert.equal(res.evidence_failures.length, 0);
  }
});

test('COUNTEREXAMPLES: baseline ec1158db and all targeted single-fault mutants are rejected with exact codes', () => {
  for (const mutant of COUNTEREXAMPLE_MUTANTS) {
    const bundle = executeProbes(createSimulatedHostDriver(mutant.mode), { candidate_commit: mutant.mode });
    const res = evaluateFallbackAcceptance(bundle);
    assert.equal(res.verdict, 'reject_candidate', `mutant ${mutant.mode} was not rejected`);
    assert.equal(res.ok, false);
    for (const expected of mutant.expectedCodes) {
      assert.ok(
        hasCode(res, expected),
        `mutant ${mutant.mode} missing expected code ${expected}; got ${res.functional_failures.map((f) => f.code).join(', ')}`,
      );
    }
  }
});

test('read-only Round 2 field adapter translates candidate field names/enums and blocks forgery', () => {
  const compliant = executeProbes(createSimulatedHostDriver('compliant'));
  // Rename provenance fields inside an observation to simulate a candidate's custom schema.
  const renamedObs = {
    id: 'adapted_obs',
    ok: true,
    mask_source: 'onnx_run',
    did_infer: true,
    used_fallback: false,
    cache_hit: false,
    ort_run_delta: 1,
    provider_log_seen: true,
  };
  const fieldMap = {
    fields: {
      execution_kind: 'mask_source',
      real_inference: 'did_infer',
      fallback_occurred: 'used_fallback',
    },
    enumAliases: {
      execution_kind: { onnx_run: 'neural_inference' },
    },
  };
  const adapted = adaptCandidateBundle({ ...compliant, inference_provenance: [renamedObs] }, fieldMap);
  const res = evaluateFallbackAcceptance(adapted);
  assert.equal(res.verdict, 'accept_candidate');

  // Forgery attempts (defaults / overrides / skipChecks) must throw immediately.
  assert.throws(() => adaptCandidateBundle(compliant, { defaults: { ok: true } }), /ADAPTER_FORGERY_FORBIDDEN/);
  assert.throws(() => adaptCandidateBundle(compliant, { overrides: { fallback_occurred: false } }), /ADAPTER_FORGERY_FORBIDDEN/);
  assert.throws(() => adaptCandidateBundle(compliant, { skipChecks: ['fault_362'] }), /ADAPTER_FORGERY_FORBIDDEN/);
});

test('unit counterexamples: G1 #362 wrong error code, crash, and PV2 claiming GPU on fallback', () => {
  const base = executeProbes(createSimulatedHostDriver('compliant')).fault_362;
  const wrongCode = structuredClone(base);
  wrongCode.invalid_device_65535.error_code = 'engine_error';
  assert.ok(hasCode(validateFault362Suite(wrongCode), 'INVALID_CONFIG_WRONG_ERROR_CODE'));

  const crashed = structuredClone(base);
  crashed.corrupt_model.pv1_mask_preview.process_crashed = true;
  assert.ok(hasCode(validateFault362Suite(crashed), 'FAULT_362_PROCESS_CRASH'));

  const fakeGpuOnPv2 = structuredClone(base);
  fakeGpuOnPv2.missing_model.pv2_mask_preview.actual_provider = 'DirectML';
  fakeGpuOnPv2.missing_model.pv2_mask_preview.actual_device_id = 0;
  assert.ok(hasCode(validateFault362Suite(fakeGpuOnPv2), 'FAULT_362_PV2_FALLBACK_UNDISCLOSED'));
});

test('unit counterexamples: G2 success vs real inference contradictions', () => {
  const noRun = validateInferenceProvenance([
    { id: 'c1', ok: true, execution_kind: 'neural_inference', real_inference: true, fallback_occurred: false, cache_hit: false, ort_run_delta: 0, provider_log_seen: false },
  ]);
  assert.ok(hasCode(noRun, 'REAL_INFERENCE_WITHOUT_ORT_RUN'));

  const heurMatch = validateInferenceProvenance([
    { id: 'c2', ok: true, execution_kind: 'neural_inference', real_inference: true, fallback_occurred: false, cache_hit: false, ort_run_delta: 1, provider_log_seen: true, matches_heuristic_only: true },
  ]);
  assert.ok(hasCode(heurMatch, 'DISGUISED_FALLBACK_AS_NEURAL'));

  const failClaimsInfer = validateInferenceProvenance([
    { id: 'c3', ok: false, execution_kind: 'error', real_inference: true, fallback_occurred: false },
  ]);
  assert.ok(hasCode(failClaimsInfer, 'SUCCESS_CONFLATED_WITH_INFERENCE'));
});

test('unit counterexamples: G3 GPU device index mismatch, CPU with GPU index, and no LUID required', () => {
  // Positive: GPU requires only integer device_id (no LUID field at all!).
  const pos = validateActualExecutionIdentity([
    { id: 'gpu_no_luid', real_inference: true, actual_model: 'isnet.onnx', actual_backend: 'onnx', actual_provider: 'DirectML', actual_device_id: 1, expected_ep_device_id: 1, observed_log_provider: 'DirectML' },
    { id: 'cpu_null_dev', real_inference: true, actual_model: 'isnet.onnx', actual_backend: 'onnx', actual_provider: 'CPU', actual_device_id: null, observed_log_provider: 'CPU' },
  ]);
  assert.equal(pos.ok, true);

  // Negative: wrong EP device_id.
  const wrongIdx = validateActualExecutionIdentity([
    { id: 'gpu_wrong_idx', real_inference: true, actual_model: 'isnet.onnx', actual_backend: 'onnx', actual_provider: 'DirectML', actual_device_id: 0, expected_ep_device_id: 1 },
  ]);
  assert.ok(hasCode(wrongIdx, 'ACTUAL_IDENTITY_CONTRADICTS_RUNTIME_EVIDENCE'));

  // Negative: CPU reports GPU device_id=0.
  const cpuHasGpuIdx = validateActualExecutionIdentity([
    { id: 'cpu_bad_dev', real_inference: true, actual_model: 'isnet.onnx', actual_backend: 'onnx', actual_provider: 'CPU', actual_device_id: 0 },
  ]);
  assert.ok(hasCode(cpuHasGpuIdx, 'CPU_REPORTED_GPU_DEVICE_ID'));
});

test('unit counterexamples: G4 auto CPU missing reason and quality divergence', () => {
  const base = executeProbes(createSimulatedHostDriver('compliant')).auto_cpu;
  const bad = structuredClone(base);
  bad.cpu_fallback_cases[0].fallback_reason = '';
  bad.cpu_fallback_cases[0].cpu_reference_iou = 0.72;
  const res = validateAutoCpuFallback(bad);
  assert.ok(hasCode(res, 'AUTO_CPU_MISSING_REASON'));
  assert.ok(hasCode(res, 'AUTO_CPU_QUALITY_DIVERGENCE'));
});

test('unit counterexamples: G5/G6/G7/G8/G9/G10/G11 targeted edge failures', () => {
  const good = executeProbes(createSimulatedHostDriver('compliant'));

  // G5: capability mismatch
  const g5 = structuredClone(good.explicit_contract);
  g5.capability_check.hello_matches_behavior = false;
  assert.ok(hasCode(validateExplicitContract(g5), 'CAPABILITY_ADVERTISEMENT_MISMATCH'));

  // G6: heuristic disguised as neural
  const g6 = structuredClone(good.heuristic_and_other_fallbacks);
  g6.cases[0].real_inference = true;
  assert.ok(hasCode(validateHeuristicAndOtherFallbacks(g6), 'HEURISTIC_DISGUISED_AS_NEURAL'));

  // G7: legacy cache hit missing legacy_unknown status
  const g7 = structuredClone(good.cache_provenance);
  g7.legacy_disk_entry = { ok: true, cache_hit: true, real_inference: false, ort_run_delta: 0, provenance_status: 'verified', actual_provider: null, actual_device_id: null };
  assert.ok(hasCode(validateCacheProvenance(g7), 'UNKNOWN_CACHE_ORIGIN_UNDISCLOSED'));

  // G8: model switch stale identity
  const g8 = structuredClone(good.recovery_and_switching);
  g8.model_switch_roundtrip.model_b_actual_model = g8.model_switch_roundtrip.model_a_actual_model;
  assert.ok(hasCode(validateRecoveryAndSwitching(g8), 'MODEL_SWITCH_IDENTITY_STALE'));

  // G9: retouch cache polluted & existing valid cache corrupted
  const g9 = structuredClone(good.no_pollution_on_failure_or_cancel);
  g9.scenarios[0].retouch_subject_cache_polluted = true;
  g9.scenarios[0].existing_valid_disk_cache_intact = false;
  const r9 = validateNoPollutionOnFailureOrCancel(g9);
  assert.ok(hasCode(r9, 'RETOUCH_SUBJECT_CACHE_POLLUTED'));
  assert.ok(hasCode(r9, 'EXISTING_VALID_CACHE_CORRUPTED'));

  // G10: protocol sync drift
  const g10 = structuredClone(good.legacy_and_real_consumers);
  g10.real_consumers.protocol_docs_and_types_synced = false;
  assert.ok(hasCode(validateLegacyAndRealConsumers(g10), 'PROTOCOL_SYNC_DRIFT'));

  // G11: opt-in resident unload broken
  const g11 = structuredClone(good.normal_chain_and_default_release);
  g11.opt_in_resident.explicit_unload_count = 0;
  assert.ok(hasCode(validateNormalChainAndDefaultRelease(g11), 'OPT_IN_RESIDENT_OR_UNLOAD_BROKEN'));
});

test('G12 isolation, privacy scanner, and incomplete evidence verdict', () => {
  const good = executeProbes(createSimulatedHostDriver('compliant'));

  // Missing probe -> incomplete_or_invalid_evidence (never accept_candidate!).
  const partial = structuredClone(good);
  partial.probes_executed = partial.probes_executed.slice(0, 5);
  const resPartial = evaluateFallbackAcceptance(partial);
  assert.equal(resPartial.verdict, 'incomplete_or_invalid_evidence');
  assert.ok(hasCode(resPartial, 'MISSING_REQUIRED_PROBES'));

  // Privacy leak detection (user path, RAW filename, proxy port).
  const leaky = structuredClone(good);
  leaky.candidate_commit = 'C:\\Users\\Alice\\Desktop\\IMG_1234.CR3';
  const leaks = scanPrivacyLeaks(leaky);
  assert.ok(leaks.length >= 2);
  const resLeaky = evaluateFallbackAcceptance(leaky);
  assert.equal(resLeaky.verdict, 'incomplete_or_invalid_evidence');
  assert.ok(hasCode(resLeaky, 'PRIVACY_LEAK'));

  // Isolation violation.
  const unisolated = structuredClone(good);
  unisolated.isolation.user_data_untouched = false;
  assert.ok(hasCode(validateIsolationAndPrivacy(unisolated), 'ISOLATION_VIOLATION'));
});
