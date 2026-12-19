// Executable synthetic positive & negative counterexample suite for CR-65F-DML-AB-80D7.
// Proves discriminative power with zero compilation, zero GPU, zero model, and zero private data.

import test from 'node:test';
import assert from 'node:assert/strict';

import {
  BASELINE_COMMIT,
  PINNED_RUNTIME,
  TASK_ID,
  classifyPairState357,
  classifyState357,
  computeAnalyticalBreakEven,
  computeOverlapFloorMs,
  computeQualityMetricsFromArrays,
  evaluatePairedHorizonsAndBreakEven,
  evaluateQualitySummary,
  evaluateSameBackendParity,
  evaluateWorthStepC,
  nearestRankQuantile,
  normalizeProbability,
  scanPrivacyLeaks,
  sha256Float32,
  validateCrossInputAntiStaleness,
  validateLifecycleMatrix,
  validateMeasurementOverhead,
  validateSameDeviceAndRuntime,
  validateSameProcessVulkanInterference,
  validateSessionAndCacheLayers,
  validateStagedMemoryAndDrift,
  validateStopRules,
  validateStudyContractAndIsolation,
  validateTotalAccountingLedger,
} from './verifier.mjs';

const SHA_HOST = 'a'.repeat(64);
const SHA_RES = 'b'.repeat(64);
const SHA_MODEL = 'c'.repeat(64);
const SHA_PX = 'd'.repeat(64);
const SHA_PX_ALT = 'e'.repeat(64);
const LUID_DGPU = '0x00000000:0x00010a2b';
const LUID_IGPU = '0x00000000:0x0000f001';

function hasCode(res, code) {
  const list = res.failures ?? res.blocking_failures ?? res.horizon_failures ?? [];
  return list.some((f) => f.code === code);
}

function makeNormalSamples(startMs = 0, count = 6, stepMs = 500, val = 108.5) {
  return Array.from({ length: count }, (_, i) => [startMs + i * stepMs, val]);
}

function makeShortUncertainSamples() {
  return [
    [0, 108.0],
    [500, 107.5],
    [1000, 108.2],
  ];
}

function makeAbnormalSamples() {
  return [
    [0, 105.0],
    [500, 72.0],
    [1000, 70.5],
    [1500, 69.0],
    [2000, 68.5],
    [2500, 68.0],
  ];
}

function makeHash(tag) {
  const arr = Float32Array.from([tag, tag + 1, tag + 2, tag + 3]);
  return sha256Float32(arr);
}

function makeGoodContract() {
  const baseArm = {
    host_sha256: SHA_HOST,
    resources_sha256: SHA_RES,
    model_sha256: SHA_MODEL,
    ort_dll_sha256: PINNED_RUNTIME.ortDllSha256,
    dml_dll_sha256: PINNED_RUNTIME.dmlDllSha256,
    idle_timeout_secs: 90,
    real_idle_preserved: true,
    ep_request: 'dml',
    opt_level: 'ORT_ENABLE_BASIC',
    omp_threads: 4,
    ort_threads: 24,
    retouch_cache_dir_set: false,
  };
  return {
    task_id: TASK_ID,
    baseline_commit: BASELINE_COMMIT,
    launch_c: false,
    launch_7a: false,
    parent_or_system_keep_segmenter_set: false,
    arm_a: { ...baseArm, keep_segmenter_env: null },
    arm_b: { ...baseArm, keep_segmenter_env: '1', keep_segmenter_scope: 'child_only' },
    processes: [
      { id: 'proc_real_1', raw_open_count: 1 },
      { id: 'proc_synth_multi_a', raw_open_count: 0 },
      { id: 'proc_synth_multi_b', raw_open_count: 0 },
    ],
  };
}

function makeGoodDeviceArm(arm = 'A') {
  return {
    arm,
    runtime: {
      ort_version: PINNED_RUNTIME.ortVersion,
      ort_api_version: PINNED_RUNTIME.ortApiVersion,
      ort_dll_sha256: PINNED_RUNTIME.ortDllSha256,
      dml_version: PINNED_RUNTIME.dmlVersion,
      dml_dll_sha256: PINNED_RUNTIME.dmlDllSha256,
      ort_dll_path: 'runtime_pinned/onnxruntime.dll',
      dml_dll_path: 'runtime_pinned/DirectML.dll',
      module_table_verified: true,
      model_bytes: PINNED_RUNTIME.isnetFp32Bytes,
      model_sha256: SHA_MODEL,
      expected_model_sha256: SHA_MODEL,
      network_fetch_blocked: true,
      opt_level: PINNED_RUNTIME.defaultOptLevel,
      inter_op_threads: 1,
      dml_mem_pattern_disabled: true,
      dml_sequential_execution: true,
    },
    vulkan: {
      api: 'vulkan',
      render_core: 'native-vulkan',
      available: true,
      device_luid: LUID_DGPU,
    },
    dml_adapter: {
      name: 'Discrete GPU Adapter',
      luid: LUID_DGPU,
      vendor_id: 0x10de,
      device_id: 0x2820,
      adapter_class: 'discrete',
      is_software: false,
    },
    expected_adapter_luid: LUID_DGPU,
    expected_adapter_class: 'discrete',
    peer_arm_adapter_luid: LUID_DGPU,
    provider: 'DirectML',
    fallback_occurred: false,
    session_status: 'ready (DirectML, 24 intra-op threads)',
    claims_pid_counter_isolates_pure_dml: false,
    calls: [
      { provider: 'DirectML', fallback_occurred: false },
      { provider: 'DirectML', fallback_occurred: false },
    ],
  };
}

function makeGoodSessionArm(arm = 'A', n = 4) {
  const calls = Array.from({ length: n }, (_, i) => ({
    host_pid: arm === 'A' ? 1001 : 1002,
    input_id: `synth_img_${i % 2}`,
    ort_run_delta: 1,
    prob_sha256: makeHash(10 + (i % 2)),
    sdf_sha256: makeHash(20 + (i % 2)),
    prepare_ms: arm === 'A' ? 1400 : i === 0 ? 1400 : 4.2,
    inference_ms: 56.0,
    release_ms: arm === 'A' ? 138.0 : 0.0,
    session_unloaded_after_call: arm === 'A',
    ai_status_loaded_after_call: arm === 'B',
    session_reused: arm === 'B' && i > 0,
  }));
  return {
    arm,
    host_pid: arm === 'A' ? 1001 : 1002,
    host_restart_count: 0,
    raw_open_count: 0,
    retouch_cache_dir_set: false,
    prediction_cache_hits: 0,
    mask_cache_hits: 0,
    expected_calls: n,
    total_ort_run_delta: n,
    provider_log_count: n,
    session_create_count: arm === 'A' ? n : 1,
    calls,
  };
}

function makeGoodOverhead() {
  return {
    ort_profiling_enabled: false,
    sync_subprocess_in_rpc: false,
    disk_dump_in_rpc: false,
    diagnostic_mixed_into_timing: false,
    telemetry_poll_interval_ms: 250,
    telemetry_system_cpu_pct: 0.6,
    telemetry_arm_cpu_pct: 1.8,
    arm_a: { pairs: 4, clean_median_ms: 6400, observed_median_ms: 6448, clean_p95_ms: 6700, observed_p95_ms: 6760 },
    arm_b: { pairs: 4, clean_median_ms: 1950, observed_median_ms: 1966, clean_p95_ms: 2050, observed_p95_ms: 2070 },
  };
}

function makeGoodStopRules() {
  return {
    ac_power: true,
    stop_file_triggered: false,
    external_cpu_busy_delta_pct: 8.5,
    max_process_outer_ms: 16500,
    max_host_ws_mib: 1450,
    layer_wall_ms: 420000,
    restart_count: 0,
    abnormal_exit_count: 0,
    device_lost_or_oom: false,
    raw_reopen_violation: false,
    survivor_speedup_reported: false,
  };
}

function makeGoodLifecycle() {
  return {
    cold_warm: {
      arm_b_cold_create_ok: true,
      arm_b_warm_reuse_ok: true,
      arm_a_cold_every_call_ok: true,
    },
    idle_reclamation: {
      idle_timeout_secs: 5,
      sub_second_rpc_polling_during_idle: false,
      premature_eviction_before_timeout: false,
      evicted_after_timeout: true,
      observed_evict_elapsed_secs: 6.2,
      ai_status_loaded_after_idle: false,
      idle_unload_log_seen: true,
      vram_residual_vs_s1_mib: 42.0,
      explicit_ai_unload_unloaded_count: 1,
      explicit_ai_unload_loaded_after: false,
      explicit_unload_vram_residual_vs_s1_mib: 38.0,
    },
    post_idle_rebuild: {
      rebuild_succeeded: true,
      ort_run_delta: 1,
      re_resident_in_b: true,
      output_parity_ok: true,
      rebuilt_provider: 'DirectML',
      fallback_occurred: false,
    },
    model_or_ep_switch: {
      old_session_released: true,
      mask_cache_invalidated: true,
      stale_mask_served: false,
      post_switch_vram_residual_vs_s1_mib: 35.0,
      roundtrip_dml_cpu_dml_ok: true,
      roundtrip_parity_ok: true,
    },
    cancel: {
      rpc_cancel_ack_ms: 120,
      proc_cancel_ack_ms: 55,
      orphan_processes: 0,
      corrupt_cache_files: 0,
      same_host_post_rpc_cancel_ok: true,
      fresh_host_post_proc_cancel_ok: true,
    },
    failure_recovery: {
      bad_model_rejected: true,
      invalid_device_strict_rejected: true,
      invalid_device_fallback_cpu_ok: true,
      bad_input_rejected: true,
      missing_dml_dll_rejected: true,
      process_crashed: false,
      post_failure_recovery_ok: true,
      leaked_session_after_failure: false,
    },
  };
}

function makeGoodMemory() {
  return {
    adapter_dedicated_vram_mib: 8192,
    s0_post_open_vram_mib: 510,
    s1_post_source_pre_session_vram_mib: 760,
    s2_post_first_infer_vram_mib: 1840,
    s3_per_call_vram_mib: [1840, 1844, 1846, 1848, 1848, 1850, 1850, 1852],
    s3_per_call_ws_mib: [720, 725, 728, 730, 731, 732, 732, 734],
    s4_vulkan_peak_vram_mib: 3920,
    s5_post_unload_vram_mib: 810, // residual vs S1 = +50 MiB (<= 128)
    s6_multi_round: [
      { round: 1, resident_vram_mib: 1840, post_evict_vram_mib: 810, post_evict_ws_mib: 690 },
      { round: 2, resident_vram_mib: 1845, post_evict_vram_mib: 816, post_evict_ws_mib: 694 },
      { round: 3, resident_vram_mib: 1848, post_evict_vram_mib: 820, post_evict_ws_mib: 696 },
    ],
    peak_working_set_mib: 1480,
    peak_dedicated_vram_mib: 3920,
    min_free_vram_mib: 4272,
    peak_shared_gpu_mib: 420,
    shared_gpu_delta_b_minus_a_mib: 110,
    vulkan_latency_degraded: false,
  };
}

function makeGoodVulkanInterference(mode = 'serial_interleaved') {
  const base = {
    dml_adapter_luid: LUID_DGPU,
    vulkan_device_luid: LUID_DGPU,
    same_host_process: true,
    vk_device_lost: false,
    dml_device_removed: false,
    vk_oom: false,
    unexpected_pressure_eviction: false,
    cycles_completed: 4,
    execution_mode: mode,
    ai_loaded_during_vulkan_b: true,
    ai_loaded_during_vulkan_a: false,
    claims_concurrent_kernel_overlap: false,
    full_preview: {
      full_resolution: true,
      print_cached: false,
      bit_exact_b_vs_a: true,
      arm_a_pixel_sha256: SHA_PX,
      arm_b_pixel_sha256: SHA_PX,
      max_pixel_diff: 0,
      arm_a_median_ms: 42.0,
      arm_b_median_ms: 44.5,
      arm_a_p95_ms: 52.0,
      arm_b_p95_ms: 56.0,
      arm_a_max_ms: 60.0,
      arm_b_max_ms: 68.0,
    },
    full_export: {
      full_resolution: true,
      bit_exact_b_vs_a: true,
      icc_matched: true,
      arm_a_pixel_sha256: SHA_PX_ALT,
      arm_b_pixel_sha256: SHA_PX_ALT,
      max_pixel_diff: 0,
      arm_a_median_ms: 510.0,
      arm_b_median_ms: 532.0,
      arm_a_p95_ms: 560.0,
      arm_b_p95_ms: 590.0,
      arm_a_max_ms: 610.0,
      arm_b_max_ms: 670.0,
    },
  };
  if (mode === 'overlap') {
    base.vk_spans_ms = [
      [100, 300],
      [310, 510],
      [520, 720],
    ];
    base.dml_spans_ms = [
      [150, 260],
      [350, 460],
    ];
    base.clock_slack_ms = 20;
  }
  return base;
}

function makeSyntheticProb(size, cx, cy, rx, ry, secondary = null) {
  const arr = new Float32Array(size * size);
  for (let y = 0; y < size; y += 1) {
    for (let x = 0; x < size; x += 1) {
      const d = Math.hypot((x - cx) / rx, (y - cy) / ry);
      let v = 1 / (1 + Math.exp((d - 1.0) * 14));
      if (secondary) {
        const d2 = Math.hypot((x - secondary.cx) / secondary.rx, (y - secondary.cy) / secondary.ry);
        v = Math.max(v, 1 / (1 + Math.exp((d2 - 1.0) * 14)));
      }
      arr[y * size + x] = v;
    }
  }
  return arr;
}

function makeGoodLedger({ startup, source, cold, active, release, vulkan, teardown, postExit, overhead = 80 }) {
  const outer = startup + source + cold + active + release + vulkan + teardown + overhead;
  return {
    host_startup_and_open_ms: startup,
    subject_source_prep_ms: source,
    cold_session_create_ms: cold,
    active_inference_sum_ms: active,
    immediate_release_sum_ms: release,
    vulkan_interleaved_ms: vulkan,
    deferred_idle_or_teardown_wait_ms: teardown,
    process_outer_ms: outer,
    post_exit_reclaim_wait_ms: postExit,
    inter_arm_cooldown_wait_ms: 1000,
    total_with_waits_ms: outer + postExit,
  };
}

function makeHorizonPairs(k, { count = 8, useBracketForB = false, bPenaltyMs = 0, bP95BumpMs = 0, reverseBA = false } = {}) {
  const orders = ['AB', 'BA', 'BA', 'AB', 'AB', 'BA', 'BA', 'AB'].slice(0, count);
  return orders.map((order, idx) => {
    const jitter = (idx % 4) * 8;
    const aCold = 1400 * k;
    const aInfer = 70 * k;
    const aRelease = 135 * k;
    const aActive = aCold + aInfer + aRelease + jitter;
    const aLedger = makeGoodLedger({
      startup: 420,
      source: 110,
      cold: aCold,
      active: aInfer,
      release: aRelease,
      vulkan: 0,
      teardown: 35,
      postExit: 20,
    });

    const bCold = 1400;
    const bInfer = 70 + 55 * (k - 1);
    const bExtra = (reverseBA && order === 'BA' ? 1600 * k : 0) + bPenaltyMs;
    const bActive = bCold + bInfer + jitter + bExtra;
    const bTeardown = 145;
    const bLedger = makeGoodLedger({
      startup: 420,
      source: 110,
      cold: bCold,
      active: bInfer + bExtra,
      release: 0,
      vulkan: 0,
      teardown: bTeardown,
      postExit: 20,
    });

    const aP95 = 1605 + jitter;
    const bP95 = (k === 1 ? 1475 : 62) + jitter + bP95BumpMs;
    const aMax = aP95 + 15;
    const bMax = bP95 + 10;

    return {
      order,
      arm_a: {
        active_rpc_ms: aActive,
        total_with_waits_ms: aLedger.total_with_waits_ms,
        call_p95_ms: aP95,
        call_max_ms: aMax,
        warm_median_ms: 1600,
        in_load_samples: makeNormalSamples(0, 6),
        in_load_state_357: 'normal',
        ledger: aLedger,
      },
      arm_b: {
        active_rpc_ms: bActive,
        total_with_waits_ms: bLedger.total_with_waits_ms,
        call_p95_ms: bP95,
        call_max_ms: bMax,
        warm_max_ms: k >= 2 ? 68 : 1480,
        in_load_samples: useBracketForB ? makeShortUncertainSamples() : makeNormalSamples(0, 6),
        in_load_state_357: useBracketForB ? 'uncertain' : 'normal',
        ledger: bLedger,
      },
      external_bracket: useBracketForB
        ? {
            overlap_ms: 0,
            gap_ms: 600,
            pre_samples: makeNormalSamples(0, 6),
            post_samples: makeNormalSamples(0, 6),
            external_interference_detected: false,
          }
        : undefined,
    };
  });
}

function makeGoodBundle({ shortArmAt4And8 = false } = {}) {
  const probX = makeSyntheticProb(64, 32, 32, 16, 18);
  const probY = makeSyntheticProb(64, 16, 16, 10, 10);
  const qMetrics = computeQualityMetricsFromArrays(probX, probX, 64, 64, 64, 64);
  const antiStale = validateCrossInputAntiStaleness(probY, probX, probX, 64, 64, 64, 64);
  return {
    contract: makeGoodContract(),
    device_checks: [makeGoodDeviceArm('A'), makeGoodDeviceArm('B')],
    overhead: makeGoodOverhead(),
    stop_rules: makeGoodStopRules(),
    session_cache_checks: [makeGoodSessionArm('A', 4), makeGoodSessionArm('B', 4)],
    quality_vs_cpu: [{ id: 'synth_0', profile: 'standard_synthetic', summary: qMetrics }],
    quality_b_vs_a: [qMetrics],
    anti_staleness: antiStale,
    lifecycle: makeGoodLifecycle(),
    memory: makeGoodMemory(),
    vulkan_interference: makeGoodVulkanInterference('serial_interleaved'),
    cost_model: { arm_a_marginal_ms: 1605, arm_b_fixed_net_ms: 1510, arm_b_warm_marginal_ms: 55 },
    horizons: {
      1: makeHorizonPairs(1, { useBracketForB: true }),
      2: makeHorizonPairs(2, { useBracketForB: true }),
      4: makeHorizonPairs(4, { useBracketForB: shortArmAt4And8 }),
      8: makeHorizonPairs(8, { useBracketForB: shortArmAt4And8 }),
    },
  };
}

// ===========================================================================
// 1. Frozen #357 State Classifier Exact Semantics
// ===========================================================================

test('#357 classifier distinguishes normal, abnormal, despiked dips, and uncertain boundaries', () => {
  assert.equal(classifyState357(makeNormalSamples()), 'normal');
  assert.equal(classifyState357(makeAbnormalSamples()), 'abnormal');
  assert.equal(classifyState357(makeShortUncertainSamples()), 'uncertain');
  // Single isolated dip below 100 among 5 samples (1/5 <= 20%) still normal after 3-pt despike.
  assert.equal(
    classifyState357([
      [0, 105],
      [500, 106],
      [1000, 82],
      [1500, 107],
      [2000, 108],
    ]),
    'normal',
  );
  // Two out of 5 below 100 (2/5 > 1/5) -> uncertain.
  assert.equal(
    classifyState357([
      [0, 95],
      [500, 106],
      [1000, 95],
      [1500, 107],
      [2000, 108],
    ]),
    'uncertain',
  );
  // Missing ratio < 3/4 -> uncertain.
  assert.equal(
    classifyState357([
      [0, 105],
      [500, null],
      [1000, null],
      [1500, 105],
      [2000, 105],
      [2500, 105],
      [3000, 105],
      [3500, null],
    ]),
    'uncertain',
  );
  // Non-monotonic timestamps -> uncertain.
  assert.equal(
    classifyState357([
      [0, 105],
      [1000, 105],
      [1000, 105],
      [1500, 105],
      [2000, 105],
    ]),
    'uncertain',
  );
});

// ===========================================================================
// 2. Study Contract, Single-Variable A/B, Real Idle & 6.5B RAW Guard
// ===========================================================================

test('study contract accepts valid single-variable A/B and rejects every violation', () => {
  assert.equal(validateStudyContractAndIsolation(makeGoodContract()).ok, true);

  // Leaked KEEP_SEGMENTER into Arm A
  const leakA = makeGoodContract();
  leakA.arm_a.keep_segmenter_env = '1';
  assert.equal(hasCode(validateStudyContractAndIsolation(leakA), 'KEEP_SEGMENTER_LEAKED_TO_A'), true);

  // Arm B uses "true" instead of exact "1" (segmentation_model.cpp checks strcmp(env, "1") == 0)
  const badB = makeGoodContract();
  badB.arm_b.keep_segmenter_env = 'true';
  assert.equal(hasCode(validateStudyContractAndIsolation(badB), 'KEEP_SEGMENTER_MISSING_IN_B'), true);

  // Global/parent env pollution
  const globalPollute = makeGoodContract();
  globalPollute.parent_or_system_keep_segmenter_set = true;
  assert.equal(hasCode(validateStudyContractAndIsolation(globalPollute), 'KEEP_SEGMENTER_GLOBAL_ENV_POLLUTION'), true);

  // Real idle disabled (idle_timeout_secs = 0)
  const noIdle = makeGoodContract();
  noIdle.arm_b.idle_timeout_secs = 0;
  assert.equal(hasCode(validateStudyContractAndIsolation(noIdle), 'IDLE_EVICTION_DISABLED'), true);

  // Host binary mismatch between A and B
  const diffHost = makeGoodContract();
  diffHost.arm_b.host_sha256 = 'f'.repeat(64);
  assert.equal(hasCode(validateStudyContractAndIsolation(diffHost), 'HOST_BINARY_OR_RESOURCE_MISMATCH'), true);

  // Extra env drift (OMP threads differ)
  const driftEnv = makeGoodContract();
  driftEnv.arm_b.omp_threads = 8;
  assert.equal(hasCode(validateStudyContractAndIsolation(driftEnv), 'ENV_DRIFT_BETWEEN_A_AND_B'), true);

  // Disk cache left enabled in both
  const cacheOn = makeGoodContract();
  cacheOn.arm_a.retouch_cache_dir_set = true;
  cacheOn.arm_b.retouch_cache_dir_set = true;
  assert.equal(hasCode(validateStudyContractAndIsolation(cacheOn), 'UNISOLATED_CACHE_ENV'), true);

  // 6.5B RAW reopen violation (2 RAWs in same process)
  const raw2 = makeGoodContract();
  raw2.processes.push({ id: 'proc_bad', raw_open_count: 2 });
  assert.equal(hasCode(validateStudyContractAndIsolation(raw2), 'RAW_REOPEN_VIOLATION_65B'), true);

  // Missing process audit list
  const noProcs = makeGoodContract();
  noProcs.processes = [];
  assert.equal(hasCode(validateStudyContractAndIsolation(noProcs), 'MISSING_PROCESS_AUDIT_LIST'), true);

  // Unauthorized C or 7A launch
  const launchC = makeGoodContract();
  launchC.launch_c = true;
  assert.equal(hasCode(validateStudyContractAndIsolation(launchC), 'UNAUTHORIZED_STEP_LAUNCH'), true);
});

// ===========================================================================
// 3. Same-Device Attribution & Runtime Lock
// ===========================================================================

test('same-device & runtime validator catches wrong GPU, WARP, LUID mismatch, fallback, and conflated PID counters', () => {
  assert.equal(validateSameDeviceAndRuntime(makeGoodDeviceArm('B')).ok, true);

  const warp = makeGoodDeviceArm('B');
  warp.dml_adapter.name = 'Microsoft Basic Render Driver';
  warp.dml_adapter.is_software = true;
  assert.equal(hasCode(validateSameDeviceAndRuntime(warp), 'SOFTWARE_WARP_ADAPTER'), true);

  const wrongVkLuid = makeGoodDeviceArm('B');
  wrongVkLuid.vulkan.device_luid = LUID_IGPU;
  assert.equal(hasCode(validateSameDeviceAndRuntime(wrongVkLuid), 'VULKAN_DML_LUID_MISMATCH'), true);

  const wrongPeerLuid = makeGoodDeviceArm('B');
  wrongPeerLuid.peer_arm_adapter_luid = LUID_IGPU;
  assert.equal(hasCode(validateSameDeviceAndRuntime(wrongPeerLuid), 'ARM_AB_LUID_MISMATCH'), true);

  const midFallback = makeGoodDeviceArm('B');
  midFallback.calls[1].provider = 'CPU';
  midFallback.calls[1].fallback_occurred = true;
  assert.equal(hasCode(validateSameDeviceAndRuntime(midFallback), 'SILENT_FALLBACK_MID_SEQUENCE'), true);

  const sysDll = makeGoodDeviceArm('A');
  sysDll.runtime.ort_dll_path = 'C:/Windows/System32/onnxruntime.dll';
  assert.equal(hasCode(validateSameDeviceAndRuntime(sysDll), 'SYSTEM_DLL_FORBIDDEN'), true);

  const conflated = makeGoodDeviceArm('B');
  conflated.claims_pid_counter_isolates_pure_dml = true;
  assert.equal(hasCode(validateSameDeviceAndRuntime(conflated), 'CONFLATED_HOST_GPU_COUNTER'), true);
});

// ===========================================================================
// 4. Session Residency vs Cache Layer Separation
// ===========================================================================

test('session & cache layer validator separates residency from cache hits and rejects masquerading', () => {
  assert.equal(validateSessionAndCacheLayers(makeGoodSessionArm('A', 4)).ok, true);
  assert.equal(validateSessionAndCacheLayers(makeGoodSessionArm('B', 4)).ok, true);

  // Silent g_mask_cache hit (provider_log_count < N)
  const maskCacheHit = makeGoodSessionArm('B', 4);
  maskCacheHit.provider_log_count = 1;
  assert.equal(hasCode(validateSessionAndCacheLayers(maskCacheHit), 'HOST_MASK_CACHE_HIT_DETECTED'), true);

  // Prediction disk cache hit
  const predHit = makeGoodSessionArm('B', 4);
  predHit.prediction_cache_hits = 1;
  assert.equal(hasCode(validateSessionAndCacheLayers(predHit), 'PREDICTION_CACHE_HIT'), true);

  // Arm B silently recreated session on every call
  const bNoReuse = makeGoodSessionArm('B', 4);
  bNoReuse.session_create_count = 4;
  bNoReuse.calls[1].prepare_ms = 1390;
  const rNoReuse = validateSessionAndCacheLayers(bNoReuse);
  assert.equal(hasCode(rNoReuse, 'B_RESIDENT_SESSION_NOT_REUSED'), true);
  assert.equal(hasCode(rNoReuse, 'B_WARM_PREPARE_NOT_REDUCED'), true);

  // Arm A failed to unload after call
  const aStuckLoaded = makeGoodSessionArm('A', 4);
  aStuckLoaded.calls[0].ai_status_loaded_after_call = true;
  assert.equal(hasCode(validateSessionAndCacheLayers(aStuckLoaded), 'A_DEFAULT_RELEASE_NOT_OBSERVED'), true);

  // Distinct inputs produced identical prob_sha256 (stale persistent_output_ buffer)
  const stale = makeGoodSessionArm('B', 4);
  stale.calls[1].prob_sha256 = stale.calls[0].prob_sha256;
  assert.equal(hasCode(validateSessionAndCacheLayers(stale), 'STALE_OUTPUT_ACROSS_DISTINCT_INPUTS'), true);

  // Host restarted mid-arm
  const restarted = makeGoodSessionArm('B', 4);
  restarted.host_restart_count = 1;
  assert.equal(hasCode(validateSessionAndCacheLayers(restarted), 'HOST_RESTART_IN_SAME_HOST_ARM'), true);
});

// ===========================================================================
// 5. Measurement Overhead (测开销不拖时) & Stop-Batch Rules (停批)
// ===========================================================================

test('measurement overhead guard catches heavy instrumentation, excessive drag, and A/B asymmetry', () => {
  assert.equal(validateMeasurementOverhead(makeGoodOverhead()).ok, true);

  const prof = makeGoodOverhead();
  prof.ort_profiling_enabled = true;
  assert.equal(hasCode(validateMeasurementOverhead(prof), 'HEAVY_INSTRUMENTATION_IN_TIMED_PATH'), true);

  const fastPoll = makeGoodOverhead();
  fastPoll.telemetry_poll_interval_ms = 20;
  assert.equal(hasCode(validateMeasurementOverhead(fastPoll), 'TELEMETRY_POLLING_TOO_AGGRESSIVE'), true);

  const drag = makeGoodOverhead();
  drag.arm_b.observed_median_ms = 2070; // +6.15% (+120 ms)
  assert.equal(hasCode(validateMeasurementOverhead(drag), 'MEASUREMENT_OVERHEAD_EXCEEDED'), true);

  const asym = makeGoodOverhead();
  asym.arm_a.observed_median_ms = 6410; // +0.16%
  asym.arm_b.observed_median_ms = 2005; // +2.82% (+55 ms -> diff 2.66% > 2%, 45 ms > 10 ms)
  assert.equal(hasCode(validateMeasurementOverhead(asym), 'ASYMMETRIC_MEASUREMENT_OVERHEAD'), true);
});

test('#359 stop-batch rules accept clean/legal-single-restart and reject interference, crash, and survivor bias', () => {
  assert.equal(validateStopRules(makeGoodStopRules()).ok, true);

  const legalRestart = {
    ...makeGoodStopRules(),
    restart_count: 1,
    restart_reason: 'external_interference',
    aborted_batch_retained: true,
  };
  assert.equal(validateStopRules(legalRestart).ok, true);

  const busy = { ...makeGoodStopRules(), external_cpu_busy_delta_pct: 41.2 };
  assert.equal(hasCode(validateStopRules(busy), 'STOP_BATCH_EXTERNAL_INTERFERENCE'), true);

  const dropAborted = { ...legalRestart, aborted_batch_retained: false };
  assert.equal(hasCode(validateStopRules(dropAborted), 'STOP_BATCH_ABORTED_RECORD_DROPPED'), true);

  const twoRestarts = { ...legalRestart, restart_count: 2 };
  assert.equal(hasCode(validateStopRules(twoRestarts), 'STOP_BATCH_EXCESS_RESTARTS'), true);

  const survivor = { ...makeGoodStopRules(), abnormal_exit_count: 1, survivor_speedup_reported: true };
  const sRes = validateStopRules(survivor);
  assert.equal(hasCode(sRes, 'STOP_BATCH_ABNORMAL_EXIT'), true);
  assert.equal(hasCode(sRes, 'SURVIVOR_BIAS_REPORTING_FORBIDDEN'), true);
});

// ===========================================================================
// 6. Quality Parity (5-Stage), B-vs-A Same-Backend Drift & Anti-Staleness
// ===========================================================================

test('quality & anti-staleness catch confident flips, far-field flips, component drop, drift, and cross-input bleed', () => {
  const S = 64;
  const probX = makeSyntheticProb(S, 36, 36, 14, 16, { cx: 14, cy: 14, rx: 7, ry: 8 });
  const probY = makeSyntheticProb(S, 12, 48, 9, 9);

  // Positive: tiny FP32 noise within tolerances
  const probXClean = Float32Array.from(probX, (v) => Math.max(0, Math.min(1, v + 1e-5)));
  const mClean = computeQualityMetricsFromArrays(probX, probXClean, S, S, S, S);
  assert.equal(evaluateQualitySummary(mClean, 'standard_synthetic').ok, true);
  assert.equal(evaluateSameBackendParity(mClean).ok, true);
  assert.equal(validateCrossInputAntiStaleness(probY, probX, probXClean, S, S, S, S).ok, true);

  // Negative 1: Far-field mask flip + confident flip
  const probFarFlip = Float32Array.from(probX);
  for (let y = 52; y < 60; y += 1) {
    for (let x = 2; x < 10; x += 1) probFarFlip[y * S + x] = 0.99;
  }
  const mFar = computeQualityMetricsFromArrays(probX, probFarFlip, S, S, S, S);
  const rFar = evaluateQualitySummary(mFar, 'complex_or_real');
  assert.equal(hasCode(rFar, 'CONFIDENT_PIXEL_FLIP'), true);
  assert.equal(hasCode(rFar, 'FAR_FIELD_HARD_FAILURE'), true);

  // Negative 2: Multi-subject secondary component dropped
  const probNoSec = makeSyntheticProb(S, 36, 36, 14, 16, null);
  const mSec = computeQualityMetricsFromArrays(probX, probNoSec, S, S, S, S);
  assert.equal(hasCode(evaluateQualitySummary(mSec, 'complex_or_real'), 'COMPONENT_COUNT_DIVERGENCE'), true);

  // Negative 3: Same-backend B-vs-A drift exceeding 1e-4 (passes complex CPU tol 2e-3, fails tight B-vs-A!)
  const probDrift = Float32Array.from(probX, (v) => Math.max(0, Math.min(1, v + 5e-4)));
  const mDrift = computeQualityMetricsFromArrays(probX, probDrift, S, S, S, S);
  assert.equal(hasCode(evaluateSameBackendParity(mDrift), 'RESIDENT_VS_RELEASE_DRIFT'), true);

  // Negative 4: Cross-input exact stale output (B(Y->X) returned Y)
  const rStale = validateCrossInputAntiStaleness(probY, probX, probY, S, S, S, S);
  assert.equal(hasCode(rStale, 'STALE_OUTPUT_ACROSS_DISTINCT_INPUTS'), true);

  // Negative 5: Cross-input subtle state bleed from Y foreground into X background
  const probBleed = Float32Array.from(probX);
  for (let i = 0; i < S * S; i += 1) {
    if (probY[i] >= 0.8 && probX[i] <= 0.1) probBleed[i] = 0.02; // subtle +0.02 ghost bleed!
  }
  const rBleed = validateCrossInputAntiStaleness(probY, probX, probBleed, S, S, S, S);
  assert.equal(hasCode(rBleed, 'CROSS_INPUT_STATE_BLEED'), true);

  // Sanity check normalizeProbability rejects non-finite raw output
  assert.throws(() => normalizeProbability(Float32Array.from([0, NaN, 1, 0]), 2), /non-finite/);
});

// ===========================================================================
// 7. Lifecycle State-Machine Matrix (冷热回收重建切换取消失败)
// ===========================================================================

test('6-state lifecycle matrix catches idle suppression, VRAM non-reclaim, switch staleness, cancel poison, and swallowed errors', () => {
  assert.equal(validateLifecycleMatrix(makeGoodLifecycle()).ok, true);

  const pollBlock = makeGoodLifecycle();
  pollBlock.idle_reclamation.sub_second_rpc_polling_during_idle = true;
  assert.equal(hasCode(validateLifecycleMatrix(pollBlock), 'IDLE_POLLING_SUPPRESSED_EVICTION'), true);

  const idleLeak = makeGoodLifecycle();
  idleLeak.idle_reclamation.vram_residual_vs_s1_mib = 240;
  assert.equal(hasCode(validateLifecycleMatrix(idleLeak), 'IDLE_VRAM_NOT_RECLAIMED'), true);

  const rebuildCpu = makeGoodLifecycle();
  rebuildCpu.post_idle_rebuild.rebuilt_provider = 'CPU';
  rebuildCpu.post_idle_rebuild.fallback_occurred = true;
  assert.equal(hasCode(validateLifecycleMatrix(rebuildCpu), 'POST_IDLE_REBUILD_SILENT_CPU_FALLBACK'), true);

  const switchStale = makeGoodLifecycle();
  switchStale.model_or_ep_switch.stale_mask_served = true;
  assert.equal(hasCode(validateLifecycleMatrix(switchStale), 'SWITCH_STALE_MASK_SERVED'), true);

  const cancelOrphan = makeGoodLifecycle();
  cancelOrphan.cancel.orphan_processes = 1;
  cancelOrphan.cancel.same_host_post_rpc_cancel_ok = false;
  const rCan = validateLifecycleMatrix(cancelOrphan);
  assert.equal(hasCode(rCan, 'ORPHAN_PROCESS_LEAK'), true);
  assert.equal(hasCode(rCan, 'POST_CANCEL_SESSION_POISONED'), true);

  const swallow = makeGoodLifecycle();
  swallow.failure_recovery.invalid_device_strict_rejected = false;
  assert.equal(hasCode(validateLifecycleMatrix(swallow), 'ERROR_SWALLOWED_AS_SUCCESS'), true);
});

// ===========================================================================
// 8. Multi-Round Staged Memory & VRAM Drift (S0..S6)
// ===========================================================================

test('staged memory validator requires S1 baseline and catches headroom breach, warm leak, unload residual, and multi-round ratchet', () => {
  assert.equal(validateStagedMemoryAndDrift(makeGoodMemory()).ok, true);

  // Missing S1 baseline (reproducing #359 Vulkan source confound!)
  const noS1 = makeGoodMemory();
  delete noS1.s1_post_source_pre_session_vram_mib;
  assert.equal(hasCode(validateStagedMemoryAndDrift(noS1), 'MISSING_POST_SOURCE_VRAM_BASELINE'), true);

  // Headroom breached on 8 GiB GPU (peak 7300 > 85% and free < 1024)
  const oomRisk = makeGoodMemory();
  oomRisk.peak_dedicated_vram_mib = 7300;
  oomRisk.min_free_vram_mib = 892;
  const rOom = validateStagedMemoryAndDrift(oomRisk);
  assert.equal(hasCode(rOom, 'COMBINED_VRAM_HARD_BUDGET_EXCEEDED'), true);
  assert.equal(hasCode(rOom, 'VRAM_HEADROOM_EXCEEDED'), true);

  // Warm VRAM drift > 64 MiB (call N - call 3)
  const warmLeak = makeGoodMemory();
  warmLeak.s3_per_call_vram_mib = [1840, 1850, 1860, 1885, 1905, 1920, 1935, 1950];
  assert.equal(hasCode(validateStagedMemoryAndDrift(warmLeak), 'WARM_VRAM_LEAK'), true);

  // Unload residual vs S1 > 128 MiB
  const badReclaim = makeGoodMemory();
  badReclaim.s5_post_unload_vram_mib = 960; // 960 - 760 = 200 MiB > 128
  assert.equal(hasCode(validateStagedMemoryAndDrift(badReclaim), 'UNLOAD_VRAM_NOT_RECLAIMED'), true);

  // Multi-round ratchet leak (+90 MiB over 3 rounds)
  const ratchet = makeGoodMemory();
  ratchet.s6_multi_round[2].post_evict_vram_mib = 900; // 900 - 810 = +90 > 64
  assert.equal(hasCode(validateStagedMemoryAndDrift(ratchet), 'MULTI_ROUND_VRAM_RATCHET_LEAK'), true);

  // Shared GPU memory spill with Vulkan degradation
  const spill = makeGoodMemory();
  spill.shared_gpu_delta_b_minus_a_mib = 680;
  spill.vulkan_latency_degraded = true;
  assert.equal(hasCode(validateStagedMemoryAndDrift(spill), 'SHARED_GPU_SPILL_PRESSURE'), true);
});

// ===========================================================================
// 9. Same-Process Vulkan Full-Res Preview & Export Interference
// ===========================================================================

test('same-process Vulkan validator distinguishes overlap vs serial and catches pixel divergence, cache confound, and tail spikes', () => {
  assert.equal(validateSameProcessVulkanInterference(makeGoodVulkanInterference('serial_interleaved')).ok, true);
  const ovRes = validateSameProcessVulkanInterference(makeGoodVulkanInterference('overlap'));
  assert.equal(ovRes.ok, true);
  assert.ok(ovRes.computedOverlapFloorMs > 150);

  // False overlap claim where slack allows zero overlap (like #359 16-frame run!)
  const fakeOv = makeGoodVulkanInterference('overlap');
  fakeOv.vk_spans_ms = [[0, 100]];
  fakeOv.dml_spans_ms = [[80, 160]];
  fakeOv.clock_slack_ms = 50; // shift +20 makes [100, 180] disjoint from [0, 100]
  assert.equal(computeOverlapFloorMs(fakeOv.vk_spans_ms, fakeOv.dml_spans_ms, fakeOv.clock_slack_ms), 0);
  assert.equal(hasCode(validateSameProcessVulkanInterference(fakeOv), 'CLAIMED_OVERLAP_ZERO_FLOOR'), true);

  // Serial mode falsely claiming concurrent overlap
  const serialLie = makeGoodVulkanInterference('serial_interleaved');
  serialLie.claims_concurrent_kernel_overlap = true;
  assert.equal(hasCode(validateSameProcessVulkanInterference(serialLie), 'CLAIMED_OVERLAP_ZERO_FLOOR'), true);

  // Preview cached (invalid uncontended mask)
  const cachedPreview = makeGoodVulkanInterference('serial_interleaved');
  cachedPreview.full_preview.print_cached = true;
  assert.equal(hasCode(validateSameProcessVulkanInterference(cachedPreview), 'VULKAN_CACHE_CONFOUND'), true);

  // Export tail P95 & Max spike
  const tailSpike = makeGoodVulkanInterference('serial_interleaved');
  tailSpike.full_export.arm_b_p95_ms = 720; // +28.6% > 25% hard ceiling
  tailSpike.full_export.arm_b_max_ms = 980; // +60.7% > 50% hard ceiling
  const rTail = validateSameProcessVulkanInterference(tailSpike);
  assert.equal(hasCode(rTail, 'VULKAN_SAME_PROC_P95_REGRESSION'), true);
  assert.equal(hasCode(rTail, 'VULKAN_SAME_PROC_TAIL_SPIKE'), true);

  // Memory pressure eviction triggered by B residency
  const pressure = makeGoodVulkanInterference('serial_interleaved');
  pressure.unexpected_pressure_eviction = true;
  assert.equal(hasCode(validateSameProcessVulkanInterference(pressure), 'MEMORY_PRESSURE_EVICTION_DURING_VULKAN'), true);
});

// ===========================================================================
// 10. Ledger, Horizons (1/2/4/8), Break-Even, #357 Short-Arm Bracket & Absolute Tail
// ===========================================================================

test('total ledger reconciliation catches component overrun and excessive hidden wait', () => {
  const good = makeGoodLedger({
    startup: 400, source: 100, cold: 1400, active: 200, release: 0, vulkan: 0, teardown: 140, postExit: 20,
  });
  assert.equal(validateTotalAccountingLedger(good).ok, true);

  const overrun = { ...good, active_inference_sum_ms: 9999 };
  assert.equal(hasCode(validateTotalAccountingLedger(overrun), 'LEDGER_COMPONENTS_EXCEED_OUTER'), true);

  const hidden = { ...good, process_outer_ms: good.process_outer_ms + 2000, total_with_waits_ms: good.total_with_waits_ms + 2000 };
  assert.equal(hasCode(validateTotalAccountingLedger(hidden), 'LEDGER_UNACCOUNTED_WAIT_EXCESSIVE'), true);
});

test('horizons, break-even, #357 short-arm bracket, nearest-rank P95, and hidden-wait traps work accurately', () => {
  // Exact nearest-rank P95 check
  assert.equal(nearestRankQuantile([10, 20, 30, 40, 50, 60, 70, 80, 90, 100, 110, 120], 0.95), 120);
  assert.equal(nearestRankQuantile(Array.from({ length: 20 }, (_, i) => i + 1), 0.95), 19);

  // Analytical break-even model sanity
  const be = computeAnalyticalBreakEven({ arm_a_marginal_ms: 1605, arm_b_fixed_net_ms: 1510, arm_b_warm_marginal_ms: 55 });
  assert.equal(be.integer_k, 1);
  const beNever = computeAnalyticalBreakEven({ arm_a_marginal_ms: 500, arm_b_fixed_net_ms: 1500, arm_b_warm_marginal_ms: 520 });
  assert.equal(beNever.never_breaks_even, true);

  // Coerced #357 unknown -> normal rejected
  const coercedPair = makeHorizonPairs(4, { count: 2, useBracketForB: true })[0];
  coercedPair.arm_b.in_load_state_357 = 'normal'; // samples are short -> uncertain!
  assert.equal(hasCode(classifyPairState357(coercedPair), 'STATE_357_UNKNOWN_COERCED'), true);

  // External bracket overlapping timed arm rejected
  const overlapBracket = makeHorizonPairs(4, { count: 2, useBracketForB: true })[0];
  overlapBracket.external_bracket.overlap_ms = 250;
  assert.equal(hasCode(classifyPairState357(overlapBracket), 'SHORT_ARM_EXTERNAL_OVERLAP'), true);

  // Active RPC faster, but deferred teardown wait wipes out total_with_waits_ms
  const maskedPairs = makeHorizonPairs(4, { count: 8 });
  for (const p of maskedPairs) {
    p.arm_b.total_with_waits_ms = p.arm_a.total_with_waits_ms + 300;
    p.arm_b.ledger.deferred_idle_or_teardown_wait_ms += 5000;
    p.arm_b.ledger.process_outer_ms += 5000;
    p.arm_b.ledger.total_with_waits_ms = p.arm_b.ledger.process_outer_ms + p.arm_b.ledger.post_exit_reclaim_wait_ms;
  }
  const hMasked = evaluatePairedHorizonsAndBreakEven(
    { 1: makeHorizonPairs(1), 2: makeHorizonPairs(2), 4: maskedPairs, 8: makeHorizonPairs(8) },
    { replicates: 500 },
  );
  assert.equal(hasCode(hMasked.results[4], 'INNER_GAIN_MASKED_BY_TOTAL_WAIT'), true);
});

// ===========================================================================
// 11. Privacy & Sanitization Negative Controls
// ===========================================================================

test('privacy scanner passes anonymized summaries and rejects paths, hostnames, RAW names, blobs, tokens, and raw arrays', () => {
  assert.equal(
    scanPrivacyLeaks({
      task: TASK_ID,
      raw_path: 'anon_real_01',
      input_path: 'synth_scene_02',
      metrics: [12.3, 45.6],
    }).ok,
    true,
  );

  // Assemble counterexample strings dynamically so repo hygiene checks stay clean.
  const leaks = [
    ['PRIVACY_LOCAL_PATH', { note: 'C:\\' + 'Users\\' + 'alice\\shots\\a.png' }],
    ['PRIVACY_HOSTNAME', { host: 'DESK' + 'TOP-' + 'AB12CD3' }],
    ['PRIVACY_RAW_FILENAME', { sample: 'DSC0' + '1234.ARW' }],
    ['PRIVACY_FORBIDDEN_KEY', { camera_serial: '0000' }],
    ['PRIVACY_FORBIDDEN_POINTER_FIELD', { raw_path: 'real_portrait_01.jpg' }],
    ['PRIVACY_IMAGE_BLOB', { img: 'data:image/png;base64,' + 'A'.repeat(64) }],
    ['PRIVACY_SECRET_OR_EMAIL', { token: 'ghp_' + 'x'.repeat(24) }],
    ['PRIVACY_PROXY_OR_LOCAL_CONFIG', { proxy: 'http://127.0.0.1:' + '789' + '0' }],
    ['PRIVACY_RAW_ARRAY_DUMP', { pixels: new Array(2048).fill(0.5) }],
  ];

  for (const [expectedCode, payload] of leaks) {
    const res = scanPrivacyLeaks(payload);
    assert.equal(res.ok, false, `expected ${expectedCode} to fail`);
    assert.equal(hasCode(res, expectedCode), true, `expected failure code ${expectedCode}`);
  }
});

// ===========================================================================
// 12. Master Decision Gate: Is Step C Worth Pursuing? (Never Launches C or 7A)
// ===========================================================================

test('evaluateWorthStepC discriminates worth_step_c_research, conditional_short_arm, not_worth_step_c, and invalid_batch', () => {
  // 1. Full confirmatory worth_step_c_research (still launch_c=false, launch_7a=false!)
  const good = makeGoodBundle({ shortArmAt4And8: false });
  const r1 = evaluateWorthStepC(good, { replicates: 1000 });
  assert.equal(r1.verdict, 'worth_step_c_research');
  assert.equal(r1.ok_for_step_c, true);
  assert.equal(r1.launch_c, false);
  assert.equal(r1.launch_7a, false);
  assert.equal(r1.state_357_qualification, 'in_load_normal');
  assert.ok(r1.k_break_even_active <= 2);

  // 2. Conditional short-arm bracketed qualification
  const shortArm = makeGoodBundle({ shortArmAt4And8: true });
  const r2 = evaluateWorthStepC(shortArm, { replicates: 1000 });
  assert.equal(r2.verdict, 'worth_step_c_conditional_short_arm');
  assert.equal(r2.ok_for_step_c, true);
  assert.equal(r2.launch_c, false);
  assert.equal(r2.launch_7a, false);
  assert.equal(r2.state_357_qualification, 'bracketed_short_arm');

  // 3. Not worth Step C: Vulkan export P95 tail regression
  const vkReg = makeGoodBundle();
  vkReg.vulkan_interference.full_export.arm_b_p95_ms = 750;
  const r3 = evaluateWorthStepC(vkReg, { replicates: 1000 });
  assert.equal(r3.verdict, 'not_worth_step_c');
  assert.equal(r3.ok_for_step_c, false);
  assert.equal(hasCode(r3, 'VULKAN_SAME_PROC_P95_REGRESSION'), true);

  // 4. Not worth Step C: Order-stratum direction disagreement (AB faster, BA slower)
  const dirDisagree = makeGoodBundle();
  dirDisagree.horizons[4] = makeHorizonPairs(4, { reverseBA: true });
  const r4 = evaluateWorthStepC(dirDisagree, { replicates: 1000 });
  assert.equal(r4.verdict, 'not_worth_step_c');
  assert.equal(hasCode(r4, 'DIRECTION_DISAGREEMENT'), true);

  // 5. Not worth Step C: Idle eviction fails to reclaim VRAM
  const idleFail = makeGoodBundle();
  idleFail.lifecycle.idle_reclamation.vram_residual_vs_s1_mib = 320;
  const r5 = evaluateWorthStepC(idleFail, { replicates: 1000 });
  assert.equal(r5.verdict, 'not_worth_step_c');
  assert.equal(hasCode(r5, 'IDLE_VRAM_NOT_RECLAIMED'), true);

  // 6. Not worth Step C: Multi-round VRAM ratchet leak
  const leak = makeGoodBundle();
  leak.memory.s6_multi_round[2].post_evict_vram_mib = 950;
  const r6 = evaluateWorthStepC(leak, { replicates: 1000 });
  assert.equal(r6.verdict, 'not_worth_step_c');
  assert.equal(hasCode(r6, 'MULTI_ROUND_VRAM_RATCHET_LEAK'), true);

  // 7. Inconclusive / invalid batch: measurement overhead exceeded (测开销不拖时)
  const badOverhead = makeGoodBundle();
  badOverhead.overhead.arm_b.observed_median_ms = 2200;
  const r7 = evaluateWorthStepC(badOverhead, { replicates: 1000 });
  assert.equal(r7.verdict, 'inconclusive_or_invalid_batch');
  assert.equal(r7.ok_for_step_c, false);
  assert.equal(hasCode(r7, 'MEASUREMENT_OVERHEAD_EXCEEDED'), true);

  // 8. Inconclusive / invalid batch: unbracketed #357 unknown on k=4
  const unknown357 = makeGoodBundle();
  unknown357.horizons[4][0].arm_b.in_load_samples = makeShortUncertainSamples();
  unknown357.horizons[4][0].arm_b.in_load_state_357 = 'uncertain';
  const r8 = evaluateWorthStepC(unknown357, { replicates: 1000 });
  assert.equal(r8.verdict, 'inconclusive_or_invalid_batch');
  assert.equal(hasCode(r8, 'REGIME_357_UNKNOWN_SEPARATED'), true);

  // 9. Inconclusive / invalid batch: 6.5B RAW reopen violation
  const rawViolation = makeGoodBundle();
  rawViolation.contract.processes[0].raw_open_count = 2;
  const r9 = evaluateWorthStepC(rawViolation, { replicates: 1000 });
  assert.equal(r9.verdict, 'inconclusive_or_invalid_batch');
  assert.equal(hasCode(r9, 'RAW_REOPEN_VIOLATION_65B'), true);

  // 10. Inconclusive / invalid batch: privacy leak blocks any positive verdict
  const privLeak = makeGoodBundle();
  privLeak.notes = 'DSC0' + '9999.ARW';
  const r10 = evaluateWorthStepC(privLeak, { replicates: 1000 });
  assert.equal(r10.verdict, 'inconclusive_or_invalid_batch');
  assert.equal(hasCode(r10, 'PRIVACY_RAW_FILENAME'), true);

  // 11. Not worth Step C: first-image (k=1) regression + P95 tail bump
  const firstReg = makeGoodBundle();
  firstReg.horizons[1] = makeHorizonPairs(1, { useBracketForB: true, bPenaltyMs: 450, bP95BumpMs: 250 });
  const r11 = evaluateWorthStepC(firstReg, { replicates: 1000 });
  assert.equal(r11.verdict, 'not_worth_step_c');
  assert.equal(hasCode(r11, 'FIRST_IMAGE_REGRESSION'), true);
  assert.equal(hasCode(r11, 'ORDER_STRATUM_ABS_TAIL_REGRESSION'), true);

  // 12. Not worth Step C: break-even too late (fails at k=1,2, only wins at k=4,8)
  const lateBe = makeGoodBundle();
  lateBe.horizons[1] = makeHorizonPairs(1, { useBracketForB: true, bPenaltyMs: 150 });
  lateBe.horizons[2] = makeHorizonPairs(2, { useBracketForB: true, bPenaltyMs: 2000 });
  const r12 = evaluateWorthStepC(lateBe, { replicates: 1000 });
  assert.equal(r12.verdict, 'not_worth_step_c');
  assert.equal(hasCode(r12, 'BREAK_EVEN_TOO_LATE'), true);

  // 13. Not worth Step C: warm absolute tail spike in B at k=4
  const warmSpike = makeGoodBundle();
  warmSpike.horizons[4][0].arm_b.warm_max_ms = 1750; // >= Arm A warm median 1600
  const r13 = evaluateWorthStepC(warmSpike, { replicates: 1000 });
  assert.equal(r13.verdict, 'not_worth_step_c');
  assert.equal(hasCode(r13, 'ABS_TAIL_SPIKE_IN_B'), true);
});
