// Lightweight executable positive/negative control self-tests for CR-65F-DML-80D7 oracle.
// Runs on built-in node:test with zero compilation, GPU, model loading, or external packages.

import test from 'node:test';
import assert from 'node:assert/strict';

import {
  PINNED_RUNTIME,
  computeQualityMetricsFromArrays,
  evaluatePairedPerformance,
  evaluateQualitySummary,
  nearestRankQuantile,
  normalizeProbability,
  scanPrivacyLeaks,
  sha256Float32,
  summarizeProcessRuns,
  validateAdapterAndPlacement,
  validateCacheAndRealRuns,
  validateErrorAndCancel,
  validateFallbackAndAuthenticity,
  validateMemoryAndReuse,
  validateRuntimeIdentity,
  validateStageTimingAndSync,
  validateVulkanContention,
} from './verifier.mjs';

const FAKE_SHA_A = 'a'.repeat(64);
const FAKE_SHA_B = 'b'.repeat(64);
const FAKE_SHA_C = 'c'.repeat(64);
const FAKE_SHA_D = 'd'.repeat(64);
const FAKE_MODEL_SHA = '1'.repeat(64);
const LUID_DGPU = '0x00000000:0x00012345';
const LUID_IGPU = '0x00000000:0x00009999';

function hasCode(result, code) {
  return result.failures.some((f) => f.code === code);
}

function makeValidIdentity(overrides = {}) {
  return {
    ort_version: PINNED_RUNTIME.ortVersion,
    ort_api_version: PINNED_RUNTIME.ortApiVersion,
    ort_dll_sha256: PINNED_RUNTIME.ortDllSha256,
    ort_dll_path: '<deps>/onnxruntime/win-x64/onnxruntime.dll',
    dml_version: PINNED_RUNTIME.dmlVersion,
    dml_dll_sha256: PINNED_RUNTIME.dmlDllSha256,
    dml_dll_path: '<deps>/onnxruntime/win-x64/DirectML.dll',
    module_table_verified: true,
    model_bytes: PINNED_RUNTIME.isnetFp32Bytes,
    model_sha256: FAKE_MODEL_SHA,
    expected_model_sha256: FAKE_MODEL_SHA,
    network_fetch_blocked: true,
    opt_level: PINNED_RUNTIME.defaultOptLevel,
    inter_op_threads: PINNED_RUNTIME.defaultInterOpThreads,
    arm_kind: 'dml',
    dml_mem_pattern_disabled: true,
    dml_sequential_execution: true,
    residency_mode: 'persistent-session',
    ...overrides,
  };
}

function makeValidDmlArm(overrides = {}) {
  return {
    expected_provider: 'DirectML',
    expected_adapter_luid: LUID_DGPU,
    expected_adapter_class: 'discrete',
    vulkan_device_luid: LUID_DGPU,
    adapter: {
      luid: LUID_DGPU,
      vendor_id: 0x10de,
      device_id: 0x2820,
      name: 'Discrete Test GPU',
      adapter_class: 'discrete',
      dedicated_vram_mib: 8192,
      is_software: false,
    },
    node_placement: {
      total_nodes: 250,
      dml_nodes: 242,
      total_compute_nodes: 120,
      dml_compute_nodes: 120,
      gpu_exec_ms: 28.4,
    },
    authenticity_mode: 'strict_dml',
    initial_provider: 'DirectML',
    fallback_occurred: false,
    session_status: 'ready (DirectML, device 0)',
    retouch_cache_dir_set: false,
    prediction_cache_hits: 0,
    mask_cache_hits: 0,
    expected_run_count: 4,
    ort_run_call_delta: 4,
    runs: [
      { input_id: 'synth_65087_0', ort_run_delta: 1, final_provider: 'DirectML', fallback_occurred: false, prob_sha256: FAKE_SHA_A, sdf_sha256: FAKE_SHA_C },
      { input_id: 'synth_65087_1', ort_run_delta: 1, final_provider: 'DirectML', fallback_occurred: false, prob_sha256: FAKE_SHA_B, sdf_sha256: FAKE_SHA_D },
      { input_id: 'synth_65087_0', ort_run_delta: 1, final_provider: 'DirectML', fallback_occurred: false, prob_sha256: FAKE_SHA_A, sdf_sha256: FAKE_SHA_C },
      { input_id: 'synth_65087_1', ort_run_delta: 1, final_provider: 'DirectML', fallback_occurred: false, prob_sha256: FAKE_SHA_B, sdf_sha256: FAKE_SHA_D },
    ],
    ...overrides,
  };
}

// ---------------------------------------------------------------------------
// 1. Runtime & Model Identity Lock
// ---------------------------------------------------------------------------

test('Runtime identity accepts pinned ORT 1.24.4 API24 + DML 1.15.4 and rejects drift', () => {
  assert.equal(validateRuntimeIdentity(makeValidIdentity()).ok, true);

  assert.equal(hasCode(validateRuntimeIdentity(makeValidIdentity({ ort_version: '1.30.1' })), 'ORT_VERSION_MISMATCH'), true);
  assert.equal(hasCode(validateRuntimeIdentity(makeValidIdentity({ ort_api_version: 17 })), 'ORT_API_VERSION_MISMATCH'), true);
  assert.equal(hasCode(validateRuntimeIdentity(makeValidIdentity({ ort_dll_sha256: FAKE_SHA_A })), 'ORT_DLL_SHA_MISMATCH'), true);
  assert.equal(hasCode(validateRuntimeIdentity(makeValidIdentity({ dml_dll_sha256: FAKE_SHA_B })), 'DML_DLL_SHA_MISMATCH'), true);
  assert.equal(
    hasCode(
      validateRuntimeIdentity(makeValidIdentity({ dml_dll_path: '<other>/DirectML.dll' })),
      'DLL_COLOCATION_MISMATCH',
    ),
    true,
  );
  assert.equal(
    hasCode(
      validateRuntimeIdentity(
        makeValidIdentity({
          ort_dll_path: 'C:/Windows/System32/onnxruntime.dll',
          dml_dll_path: 'C:/Windows/System32/DirectML.dll',
        }),
      ),
      'SYSTEM_DLL_FORBIDDEN',
    ),
    true,
  );
  assert.equal(hasCode(validateRuntimeIdentity(makeValidIdentity({ dml_mem_pattern_disabled: false })), 'DML_SESSION_OPTIONS_MISSING'), true);
  assert.equal(hasCode(validateRuntimeIdentity(makeValidIdentity({ residency_mode: '' })), 'RESIDENCY_MODE_UNDECLARED'), true);
});

// ---------------------------------------------------------------------------
// 2. Adapter Identity (Wrong GPU / WARP) & Node Placement
// ---------------------------------------------------------------------------

test('Adapter & placement accepts valid discrete GPU + >=80% DML nodes and rejects wrong GPU / CPU offload', () => {
  assert.equal(validateAdapterAndPlacement(makeValidDmlArm()).ok, true);

  // Negative 1: Microsoft Basic Render Driver / WARP software rasterizer
  const warpArm = makeValidDmlArm({
    adapter: {
      luid: LUID_DGPU,
      vendor_id: 0x1414,
      device_id: 0x008c,
      name: 'Microsoft Basic Render Driver',
      adapter_class: 'software',
      dedicated_vram_mib: 0,
      is_software: true,
    },
  });
  assert.equal(hasCode(validateAdapterAndPlacement(warpArm), 'SOFTWARE_WARP_ADAPTER'), true);

  // Negative 2: Integrated GPU picked when discrete GPU expected (wrong LUID & class)
  const igpuArm = makeValidDmlArm({
    adapter: {
      luid: LUID_IGPU,
      vendor_id: 0x8086,
      device_id: 0x46a6,
      name: 'Integrated Graphics',
      adapter_class: 'integrated',
      dedicated_vram_mib: 128,
      is_software: false,
    },
  });
  const igpuRes = validateAdapterAndPlacement(igpuArm);
  assert.equal(hasCode(igpuRes, 'WRONG_ADAPTER_LUID'), true);
  assert.equal(hasCode(igpuRes, 'WRONG_ADAPTER_CLASS'), true);
  assert.equal(hasCode(igpuRes, 'VULKAN_DML_LUID_MISMATCH'), true);

  // Negative 3: Session claims DirectML but most nodes/convs fell back to CPU
  const cpuOffloadArm = makeValidDmlArm({
    node_placement: {
      total_nodes: 250,
      dml_nodes: 40,
      total_compute_nodes: 120,
      dml_compute_nodes: 10,
      gpu_exec_ms: 0,
    },
  });
  const offloadRes = validateAdapterAndPlacement(cpuOffloadArm);
  assert.equal(hasCode(offloadRes, 'LOW_DML_NODE_PLACEMENT'), true);
  assert.equal(hasCode(offloadRes, 'LOW_DML_CONV_PLACEMENT'), true);
  assert.equal(hasCode(offloadRes, 'ZERO_GPU_EXECUTION'), true);
});

// ---------------------------------------------------------------------------
// 3. Silent Fallback Intercept & Explicit Fallback Matrix
// ---------------------------------------------------------------------------

test('Fallback gate catches initial & mid-sequence silent fallback and validates explicit fallback cases', () => {
  assert.equal(validateFallbackAndAuthenticity(makeValidDmlArm()).ok, true);

  // Negative 1: Initial silent fallback to CPU
  const initFallback = makeValidDmlArm({ initial_provider: 'CPU', fallback_occurred: true });
  const initRes = validateFallbackAndAuthenticity(initFallback);
  assert.equal(hasCode(initRes, 'SILENT_FALLBACK_INITIAL'), true);
  assert.equal(hasCode(initRes, 'SILENT_FALLBACK_FLAGGED'), true);

  // Negative 2: Mid-sequence fallback (Run 1 on DML, Run 2..4 silently rebuilt on CPU)
  const midFallback = makeValidDmlArm();
  midFallback.runs[2] = { ...midFallback.runs[2], final_provider: 'CPU', fallback_occurred: true };
  assert.equal(hasCode(validateFallbackAndAuthenticity(midFallback), 'SILENT_FALLBACK_MID_SEQUENCE'), true);

  // Negative 3: Suspicious status log text
  const statusFallback = makeValidDmlArm({
    session_status: 'ready (CPU, 24 intra-op threads); DirectML inference failed',
  });
  assert.equal(hasCode(validateFallbackAndAuthenticity(statusFallback), 'FALLBACK_STATUS_MISMATCH'), true);

  // Explicit fallback positive & negative checks
  assert.equal(
    validateFallbackAndAuthenticity({
      authenticity_mode: 'strict_invalid_device_reject',
      open_succeeded: false,
      initial_provider: '',
    }).ok,
    true,
  );
  assert.equal(
    hasCode(
      validateFallbackAndAuthenticity({
        authenticity_mode: 'strict_invalid_device_reject',
        open_succeeded: true,
        initial_provider: 'CPU',
      }),
      'STRICT_ERROR_SWALLOWED',
    ),
    true,
  );
  assert.equal(
    validateFallbackAndAuthenticity({
      authenticity_mode: 'runtime_bad_input_recovery',
      bad_input_returned_error: true,
      subsequent_valid_provider: 'CPU',
      subsequent_valid_succeeded: true,
      cpu_parity_ok: true,
    }).ok,
    true,
  );
  assert.equal(
    hasCode(
      validateFallbackAndAuthenticity({
        authenticity_mode: 'runtime_bad_input_recovery',
        bad_input_returned_error: false,
        subsequent_valid_provider: 'CPU',
        subsequent_valid_succeeded: true,
        cpu_parity_ok: true,
      }),
      'STRICT_ERROR_SWALLOWED',
    ),
    true,
  );
});

// ---------------------------------------------------------------------------
// 4. De-cached Real Run Verification
// ---------------------------------------------------------------------------

test('Cache verifier accepts real uncached alternating runs and rejects cache hits or stale buffers', () => {
  assert.equal(validateCacheAndRealRuns(makeValidDmlArm()).ok, true);

  assert.equal(hasCode(validateCacheAndRealRuns(makeValidDmlArm({ retouch_cache_dir_set: true })), 'UNISOLATED_CACHE_ENV'), true);
  assert.equal(hasCode(validateCacheAndRealRuns(makeValidDmlArm({ prediction_cache_hits: 1 })), 'PREDICTION_CACHE_HIT'), true);
  assert.equal(hasCode(validateCacheAndRealRuns(makeValidDmlArm({ mask_cache_hits: 2 })), 'MASK_CACHE_HIT'), true);
  assert.equal(hasCode(validateCacheAndRealRuns(makeValidDmlArm({ ort_run_call_delta: 2 })), 'ORT_RUN_COUNT_MISMATCH'), true);

  // Stale output buffer: distinct synthetic input 1 returns identical hash to input 0
  const staleArm = makeValidDmlArm();
  staleArm.runs[1] = { ...staleArm.runs[1], prob_sha256: FAKE_SHA_A };
  assert.equal(hasCode(validateCacheAndRealRuns(staleArm), 'STALE_OUTPUT_ACROSS_DISTINCT_INPUTS'), true);
});

// ---------------------------------------------------------------------------
// 5. Async GPU Timing & Synchronization
// ---------------------------------------------------------------------------

test('Stage timing verifier catches async under-counting and missing host readback sync', () => {
  const validRun = {
    preprocess_ms: 8.2,
    ort_run_sync_ms: 34.5,
    gpu_exec_ms: 29.1,
    normalize_ms: 2.1,
    mask_sdf_ms: 14.3,
    e2e_call_ms: 59.8,
    host_readback_verified: true,
    prob_sha256: FAKE_SHA_A,
  };
  assert.equal(validateStageTimingAndSync(validRun).ok, true);

  // Negative 1: Host Run stopped at async submit (4 ms) while GPU executed for 29 ms
  const asyncBug = { ...validRun, ort_run_sync_ms: 4.0, gpu_exec_ms: 29.1 };
  assert.equal(hasCode(validateStageTimingAndSync(asyncBug), 'ASYNC_UNDERCOUNT_GPU_GT_HOST'), true);

  // Negative 2: Stage sum exceeds e2e wall clock (overlapping unawaited stages)
  const overlapBug = { ...validRun, e2e_call_ms: 40.0 };
  assert.equal(hasCode(validateStageTimingAndSync(overlapBug), 'STAGE_SUM_EXCEEDS_E2E'), true);

  // Negative 3: Missing host readback sync verification
  const noReadback = { ...validRun, host_readback_verified: false };
  assert.equal(hasCode(validateStageTimingAndSync(noReadback), 'MISSING_HOST_READBACK_SYNC'), true);

  // Negative 4: Single-shot unload mode missing release_unload_ms
  assert.equal(
    hasCode(validateStageTimingAndSync(validRun, 'single-shot-unload'), 'NON_POSITIVE_TIMING'),
    true,
  );
});

// ---------------------------------------------------------------------------
// 6. Nearest-Rank P95, Stalls, Paired Bootstrap & #357 Regime Gate
// ---------------------------------------------------------------------------

test('Process summary computes exact nearest-rank P95 and backend-specific stall detection', () => {
  // 12 runs: exact nearest-rank P95 for N=12 is index 12 (max).
  const dmlRuns = [65, 58, 59, 60, 57, 61, 310, 59, 58, 60, 59, 62].map((ms) => ({
    e2e_call_ms: ms,
    ort_run_sync_ms: ms - 20,
  }));
  const summary = summarizeProcessRuns({
    provider: 'DirectML',
    cold_session_create_ms: 420,
    process_outer_ms: 1500,
    runs: dmlRuns,
  });
  assert.equal(summary.all_calls_p95_ms, 310);
  assert.equal(summary.warm_p95_ms, 310);
  assert.equal(summary.cold_plus_first_ms, 485);
  assert.equal(summary.stall_count, 1); // 290 ms >= max(2*38.5, 250)
  assert.equal(summary.first_stall_index, 7);
  assert.equal(nearestRankQuantile([10, 20, 30, 40, 50], 0.95), 50);
});

test('Paired performance gate confirms clean fast-regime speedup and rejects #357 confounding / tail regressions', () => {
  const makePairs = (overrides = {}) =>
    Array.from({ length: 8 }, (_, idx) => ({
      order: idx % 2 === 0 ? 'AB' : 'BA',
      state_357_regime: 'fast',
      baseline_total_ms: 8200 + idx * 40,
      candidate_total_ms: 1250 + idx * 10,
      baseline_p95_ms: 780 + idx * 5,
      candidate_p95_ms: 95 + idx * 2,
      ...overrides,
    }));

  const okRes = evaluatePairedPerformance({
    ac_power: true,
    external_cpu_busy_delta_pct: 6.5,
    pairs: makePairs(),
  });
  assert.equal(okRes.ok, true);
  assert.equal(okRes.verdict, 'confirmed');
  assert.equal(okRes.mainStats.ciHigh < -5, true);

  // Negative 1: #357 regime flipped mid-pair
  const mixedPairs = makePairs();
  mixedPairs[3].state_357_regime = 'mixed';
  assert.equal(
    hasCode(evaluatePairedPerformance({ ac_power: true, external_cpu_busy_delta_pct: 5, pairs: mixedPairs }), 'REGIME_357_MIXED_PAIR'),
    true,
  );

  // Negative 2: Missing #357 regime classification
  assert.equal(
    hasCode(
      evaluatePairedPerformance({ ac_power: true, external_cpu_busy_delta_pct: 5, pairs: makePairs({ state_357_regime: 'unknown' }) }),
      'REGIME_357_UNKNOWN',
    ),
    true,
  );

  // Negative 3: Only slow-regime CPU pairs (cannot confirm DML speedup against throttled 20W CPU alone)
  assert.equal(
    hasCode(
      evaluatePairedPerformance({ ac_power: true, external_cpu_busy_delta_pct: 5, pairs: makePairs({ state_357_regime: 'slow' }) }),
      'NO_FAST_REGIME_CONFIRMATION',
    ),
    true,
  );

  // Negative 4: External CPU busy interference >= 40% & AC disconnect
  const interfRes = evaluatePairedPerformance({ ac_power: false, external_cpu_busy_delta_pct: 45, pairs: makePairs() });
  assert.equal(hasCode(interfRes, 'AC_POWER_DISCONNECTED'), true);
  assert.equal(hasCode(interfRes, 'EXTERNAL_CPU_INTERFERENCE'), true);

  // Negative 5: P95 tail regressed despite faster total
  const tailBad = makePairs({ baseline_p95_ms: 700, candidate_p95_ms: 950 });
  assert.equal(
    hasCode(evaluatePairedPerformance({ ac_power: true, external_cpu_busy_delta_pct: 5, pairs: tailBad }), 'P95_TAIL_REGRESSION'),
    true,
  );

  // Negative 6: Order disagreement (AB faster, BA slower)
  const dirBad = makePairs().map((p) =>
    p.order === 'BA' ? { ...p, candidate_total_ms: p.baseline_total_ms * 1.08 } : p,
  );
  assert.equal(
    hasCode(evaluatePairedPerformance({ ac_power: true, external_cpu_busy_delta_pct: 5, pairs: dirBad }), 'DIRECTION_DISAGREEMENT'),
    true,
  );

  // Negative 7: Absurd/overflowing numeric timing rejected
  const hugeBad = makePairs();
  hugeBad[0].candidate_total_ms = 1e308;
  assert.equal(
    hasCode(evaluatePairedPerformance({ ac_power: true, external_cpu_busy_delta_pct: 5, pairs: hugeBad }), 'INVALID_PAIR_METRIC'),
    true,
  );
});

// ---------------------------------------------------------------------------
// 7. Memory Peak, Reuse & Vulkan Contention + Error/Cancel
// ---------------------------------------------------------------------------

test('Memory, Vulkan contention, and cancel verifiers distinguish clean runs from leaks/device-lost/orphans', () => {
  assert.equal(
    validateMemoryAndReuse({
      residency_mode: 'persistent-session',
      is_gpu_arm: true,
      peak_working_set_mib: 620,
      peak_dedicated_vram_mib: 1180,
      warm_ws_drift_mib: 8,
      warm_vram_drift_mib: 4,
    }).ok,
    true,
  );
  assert.equal(
    hasCode(
      validateMemoryAndReuse({
        residency_mode: 'persistent-session',
        is_gpu_arm: true,
        peak_working_set_mib: 620,
        peak_dedicated_vram_mib: 4500,
        warm_ws_drift_mib: 90,
        warm_vram_drift_mib: 120,
      }),
      'VRAM_BUDGET_EXCEEDED',
    ),
    true,
  );
  assert.equal(
    hasCode(
      validateMemoryAndReuse({
        residency_mode: 'single-shot-unload',
        is_gpu_arm: true,
        peak_working_set_mib: 600,
        peak_dedicated_vram_mib: 1200,
        post_unload_vram_residual_mib: 512,
      }),
      'UNLOAD_VRAM_NOT_RECLAIMED',
    ),
    true,
  );

  const okVk = {
    dml_adapter_luid: LUID_DGPU,
    vulkan_device_luid: LUID_DGPU,
    vk_device_lost: false,
    dml_device_removed: false,
    vk_oom: false,
    cycles_completed: 3,
    vk_pre_sha256: FAKE_SHA_A,
    vk_post_sha256: FAKE_SHA_A,
    vk_max_pixel_diff: 0,
    vk_baseline_median_ms: 140,
    vk_post_median_ms: 148,
  };
  assert.equal(validateVulkanContention(okVk).ok, true);
  assert.equal(hasCode(validateVulkanContention({ ...okVk, vk_device_lost: true }), 'VULKAN_DEVICE_LOST'), true);
  assert.equal(
    hasCode(validateVulkanContention({ ...okVk, vk_post_sha256: FAKE_SHA_B, vk_max_pixel_diff: 4 }), 'VULKAN_PIXEL_DIVERGENCE'),
    true,
  );
  assert.equal(
    hasCode(validateVulkanContention({ ...okVk, vk_post_median_ms: 210 }), 'VULKAN_LATENCY_REGRESSION'),
    true,
  );

  const okCancel = {
    cancel_ack_ms: 420,
    orphan_processes: 0,
    corrupt_cache_files: 0,
    post_cancel_recovery_ok: true,
  };
  assert.equal(validateErrorAndCancel(okCancel).ok, true);
  assert.equal(hasCode(validateErrorAndCancel({ ...okCancel, cancel_ack_ms: 6200 }), 'CANCEL_TIMEOUT'), true);
  assert.equal(hasCode(validateErrorAndCancel({ ...okCancel, orphan_processes: 1 }), 'ORPHAN_PROCESS_LEAK'), true);
  assert.equal(hasCode(validateErrorAndCancel({ ...okCancel, corrupt_cache_files: 1 }), 'CORRUPT_CACHE_ON_CANCEL'), true);
});

// ---------------------------------------------------------------------------
// 8. Quality Parity (Real Synthetic Arrays: Prob / Flip / Mask / SDF / Hair-Edge)
// ---------------------------------------------------------------------------

function makeSyntheticHairPortrait(edge = 128) {
  const prob = new Float32Array(edge * edge);
  const cx = edge * 0.5;
  const cy = edge * 0.52;
  const rx = edge * 0.24;
  const ry = edge * 0.30;
  for (let y = 0; y < edge; y += 1) {
    for (let x = 0; x < edge; x += 1) {
      const dx = (x - cx) / rx;
      const dy = (y - cy) / ry;
      const angle = Math.atan2(dy, dx);
      // High-frequency hair-like radial wisps on upper hemisphere
      const strand = y < cy ? 0.12 * Math.sin(angle * 22) : 0.0;
      const r = Math.hypot(dx, dy) - strand;
      const val = 1 / (1 + Math.exp((r - 1.0) * 14.0));
      prob[y * edge + x] = val;
    }
  }
  return prob;
}

function makeSyntheticMultiSubject(edge = 128) {
  const prob = new Float32Array(edge * edge);
  for (let y = 0; y < edge; y += 1) {
    for (let x = 0; x < edge; x += 1) {
      const r1 = Math.hypot((x - edge * 0.34) / (edge * 0.16), (y - edge * 0.5) / (edge * 0.22));
      const r2 = Math.hypot((x - edge * 0.72) / (edge * 0.10), (y - edge * 0.52) / (edge * 0.14));
      const p1 = 1 / (1 + Math.exp((r1 - 1.0) * 18.0));
      const p2 = 1 / (1 + Math.exp((r2 - 1.0) * 18.0));
      prob[y * edge + x] = Math.max(p1, p2);
    }
  }
  return prob;
}

test('Quality parity passes benign DML FP jitter on hair-edge & multi-subject and catches all failure modes', () => {
  const edge = 128;
  const mw = 64;
  const mh = 64;

  // Verify normalizeProbability helper
  const raw = new Float32Array([2.0, 6.0, 10.0, 4.0]);
  const norm = normalizeProbability(raw, 2, false);
  assert.equal(norm[0], 0);
  assert.equal(norm[2], 1);
  assert.equal(sha256Float32(norm).length, 64);

  // Positive 1: Complex hair portrait with realistic tiny DML FP32 jitter (<= 2e-5)
  const cpuHair = makeSyntheticHairPortrait(edge);
  const dmlHairGood = Float32Array.from(cpuHair, (v, i) =>
    Math.max(0, Math.min(1, v + ((i % 7) - 3) * 5e-6)),
  );
  const mGood = computeQualityMetricsFromArrays(cpuHair, dmlHairGood, edge, edge, mw, mh);
  assert.equal(mGood.band_pixel_count > 100, true);
  assert.equal(evaluateQualitySummary(mGood, 'complex_or_real').ok, true);

  // Negative 1: Hair-edge localized degradation (0.08 perturbation inside transition band only)
  const dmlHairBad = Float32Array.from(cpuHair, (v) =>
    v > 0.05 && v < 0.95 ? Math.max(0, Math.min(1, v - 0.08)) : v,
  );
  const mHairBad = computeQualityMetricsFromArrays(cpuHair, dmlHairBad, edge, edge, mw, mh);
  const rHairBad = evaluateQualitySummary(mHairBad, 'complex_or_real');
  assert.equal(rHairBad.ok, false);
  assert.equal(hasCode(rHairBad, 'HAIR_BAND_PROB_EXCEEDED'), true);
  assert.equal(hasCode(rHairBad, 'HAIR_BAND_FLIP_EXCEEDED'), true);

  // Negative 2: Far-field hard failure (hallucinated patch in far-field corner, like #354)
  const dmlFarField = Float32Array.from(cpuHair);
  for (let y = 2; y < 14; y += 1) {
    for (let x = 2; x < 14; x += 1) {
      dmlFarField[y * edge + x] = 0.95;
    }
  }
  const mFar = computeQualityMetricsFromArrays(cpuHair, dmlFarField, edge, edge, mw, mh);
  const rFar = evaluateQualitySummary(mFar, 'complex_or_real');
  assert.equal(hasCode(rFar, 'FAR_FIELD_HARD_FAILURE'), true);
  assert.equal(hasCode(rFar, 'CONFIDENT_PIXEL_FLIP'), true);

  // Negative 3: Ellipse fallback divergence (DML returns collapsed flat map -> falls back to centre ellipse)
  const dmlCollapsed = new Float32Array(edge * edge).fill(0.01);
  const mCollapse = computeQualityMetricsFromArrays(cpuHair, dmlCollapsed, edge, edge, mw, mh);
  assert.equal(hasCode(evaluateQualitySummary(mCollapse, 'complex_or_real'), 'FALLBACK_ELLIPSE_DIVERGENCE'), true);

  // Positive 2 & Negative 4: Multi-subject secondary component retention vs loss
  const cpuMulti = makeSyntheticMultiSubject(edge);
  const dmlMultiOk = Float32Array.from(cpuMulti, (v) => Math.max(0, Math.min(1, v + 1e-5)));
  const mMultiOk = computeQualityMetricsFromArrays(cpuMulti, dmlMultiOk, edge, edge, mw, mh);
  assert.equal(mMultiOk.significant_secondary_cpu >= 1, true);
  assert.equal(evaluateQualitySummary(mMultiOk, 'complex_or_real').ok, true);

  const dmlDropSecond = Float32Array.from(cpuMulti);
  for (let y = 0; y < edge; y += 1) {
    for (let x = Math.floor(edge * 0.55); x < edge; x += 1) {
      dmlDropSecond[y * edge + x] = 0.0;
    }
  }
  const mDrop = computeQualityMetricsFromArrays(cpuMulti, dmlDropSecond, edge, edge, mw, mh);
  assert.equal(hasCode(evaluateQualitySummary(mDrop, 'complex_or_real'), 'COMPONENT_COUNT_DIVERGENCE'), true);

  // Positive 3: Small distant subject (~1.2% area) preserved without ellipse fallback
  const cpuSmall = new Float32Array(edge * edge);
  for (let y = 0; y < edge; y += 1) {
    for (let x = 0; x < edge; x += 1) {
      const r = Math.hypot((x - edge * 0.5) / (edge * 0.062), (y - edge * 0.5) / (edge * 0.062));
      cpuSmall[y * edge + x] = 1 / (1 + Math.exp((r - 1.0) * 18.0));
    }
  }
  const dmlSmallOk = Float32Array.from(cpuSmall, (v) => Math.max(0, Math.min(1, v + 1e-5)));
  const mSmallOk = computeQualityMetricsFromArrays(cpuSmall, dmlSmallOk, edge, edge, mw, mh);
  assert.equal(mSmallOk.cpu_area_fraction > 0.005 && mSmallOk.cpu_area_fraction < 0.02, true);
  assert.equal(mSmallOk.fallback_ellipse_cpu, false);
  assert.equal(evaluateQualitySummary(mSmallOk, 'complex_or_real').ok, true);

  // Negative 5: Non-finite NaN output
  const dmlNan = Float32Array.from(cpuHair);
  dmlNan[100] = Number.NaN;
  const mNan = computeQualityMetricsFromArrays(cpuHair, dmlNan, edge, edge, mw, mh);
  assert.equal(hasCode(evaluateQualitySummary(mNan, 'complex_or_real'), 'NON_FINITE_OUTPUT'), true);

  // Negative 6: Incomplete anonymized real-photo summary (missing required fields)
  assert.equal(hasCode(evaluateQualitySummary({ mw: 384, mh: 384, mask_iou: 0.999 }, 'complex_or_real'), 'MISSING_QUALITY_FIELD'), true);
});

// ---------------------------------------------------------------------------
// 9. Privacy & Sanitization Negative Controls
// ---------------------------------------------------------------------------

test('Privacy scanner passes anonymized summaries and rejects paths, hostnames, RAW names, EXIF/GPS, blobs, tokens', () => {
  const cleanSummary = {
    task_id: 'CR-65F-DML-80D7',
    samples: [
      {
        sample_id: 'anon_real_01',
        source_path: 'anon_real_01',
        category: 'backlit_hair',
        prob_sha256: FAKE_SHA_A,
        mask_iou: 0.9987,
      },
      {
        sample_id: 'synth_65087_00',
        input_path: 'synth_65087_00',
        category: 'standard_synthetic',
        prob_sha256: FAKE_SHA_B,
        mask_iou: 0.9999,
      },
    ],
    runtime_dir_label: '<deps>/onnxruntime/win-x64',
  };
  assert.equal(scanPrivacyLeaks(cleanSummary).ok, true);

  // Build all synthetic negative-control strings dynamically so zero real paths/tokens appear in source.
  const winPath = ['C:', 'Users', 'alice_private', 'Pictures', 'shoot'].join('\\');
  assert.equal(hasCode(scanPrivacyLeaks({ note: winPath }), 'PRIVACY_LOCAL_PATH'), true);

  const drivePath = ['D:', 'client_shoot', 'frame01'].join('\\');
  assert.equal(hasCode(scanPrivacyLeaks({ note: drivePath }), 'PRIVACY_LOCAL_PATH'), true);

  const posixPath = ['', 'Users', 'bob_private', 'Desktop', 'batch'].join('/');
  assert.equal(hasCode(scanPrivacyLeaks({ note: posixPath }), 'PRIVACY_LOCAL_PATH'), true);

  const fakeHost = ['LAPTOP', '9XYZ12'].join('-');
  assert.equal(hasCode(scanPrivacyLeaks({ machine: fakeHost }), 'PRIVACY_HOSTNAME'), true);

  const rawFile = ['DSC', '04821.', 'ARW'].join('');
  assert.equal(hasCode(scanPrivacyLeaks({ label: rawFile }), 'PRIVACY_RAW_FILENAME'), true);

  assert.equal(hasCode(scanPrivacyLeaks({ gps_lat: 31.23, camera_serial: '001122' }), 'PRIVACY_EXIF_OR_GPS'), true);

  const imgBlob = ['data:image/png', ';base64,', 'AAAA'].join('');
  assert.equal(hasCode(scanPrivacyLeaks({ preview: imgBlob }), 'PRIVACY_IMAGE_BLOB'), true);

  const fakeEmail = ['owner', 'example.org'].join('@');
  assert.equal(hasCode(scanPrivacyLeaks({ contact: fakeEmail }), 'PRIVACY_SECRET_OR_EMAIL'), true);

  assert.equal(
    hasCode(scanPrivacyLeaks({ raw_path: 'real_portrait_01.dng' }), 'PRIVACY_FORBIDDEN_POINTER_FIELD'),
    true,
  );

  const fakeProxy = ['127.0.0.1', '7890'].join(':');
  assert.equal(hasCode(scanPrivacyLeaks({ proxy: fakeProxy }), 'PRIVACY_PROXY_OR_LOCAL_CONFIG'), true);
  assert.equal(hasCode(scanPrivacyLeaks({ ref: 'AGENTS.local.md' }), 'PRIVACY_PROXY_OR_LOCAL_CONFIG'), true);
});
