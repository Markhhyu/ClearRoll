// Independent pre-registered oracle & verifier for CR-65F-DML-80D7.
// Pure Node.js built-ins only; zero compilation, GPU, model, or harness dependencies.

import { createHash } from 'node:crypto';

export const BASELINE_COMMIT = '9d6ba8c437b615e9f1e30c77d38b7aedbe2ae4c9';

export const PINNED_RUNTIME = Object.freeze({
  ortVersion: '1.24.4',
  ortApiVersion: 24,
  ortDllSha256: 'e7eedec6a6f26dc39dc948276a75ef6d2bee3fff944d874ceed0bbd3b97bff40',
  dmlVersion: '1.15.4',
  dmlDllSha256: '9c9e6d822561c6c41b90e6994b3e8857cf1d66dbfb1e0c4c799c7c89b4e92da1',
  isnetFp32Bytes: 178648008,
  defaultOptLevel: 'ORT_ENABLE_BASIC',
  defaultInterOpThreads: 1,
});

export const PLACEMENT_THRESHOLDS = Object.freeze({
  minDmlNodeRatio: 0.8,
  minDmlComputeNodeRatio: 0.9,
});

export const SYNC_EPSILON_MS = Object.freeze({
  gpuVsHost: 0.5,
  stageSumVsE2e: 1.0,
});

export const PERF_BUDGETS = Object.freeze({
  minConfirmatoryPairs: 8,
  recommendedPairs: 12,
  mainGainThresholdPct: -5.0, // upper bound of 95% CI must be < -5.0%
  p95NonInferiorityUpperPct: 0.0,
  cpuMinStallMs: 1500,
  dmlMinStallMs: 250,
  stallMultiplier: 2.0,
  externalCpuInterferencePct: 40.0,
  maxHostWsMiB: 6144,
  maxDedicatedVramMiB: 4096,
  maxWarmWsDriftMiB: 64,
  maxWarmVramDriftMiB: 64,
  maxPostUnloadVramResidualMiB: 128,
  maxVulkanRelRegressionPct: 15.0,
  maxVulkanAbsRegressionMs: 50.0,
  hardVulkanRelRegressionPct: 25.0,
  maxCancelAckMs: 5000,
});

export const BOOTSTRAP_CONFIG = Object.freeze({
  seed: 65087,
  replicates: 10000,
  alpha: 0.05,
});

export const QUALITY_TOLERANCES = Object.freeze({
  standard_synthetic: Object.freeze({
    probMaxAbsDiff: 5.0e-4,
    probP99AbsDiff: 5.0e-5,
    probMeanAbsDiff: 1.0e-5,
    probFlipRate: 1.0e-5,
    preMorphFlipRate: 1.0e-4,
    confidentMargin: 0.05,
    maskIoUStandard: 0.998,
    maskIoUSmall: 0.990,
    areaRelDiffStandard: 0.002,
    areaRelDiffSmall: 0.010,
    sdfMaxPx: 1.5,
    sdfP99Px: 0.5,
    sdfMeanPx: 0.05,
    sdfSignFlipRate: 5.0e-4,
    bandProbMaxAbsDiff: 1.0e-3,
    bandProbP95AbsDiff: 2.0e-4,
    bandProbMeanAbsDiff: 5.0e-5,
    bandFlipRate: 0.005,
    boundaryIoU: 0.980,
    boundarySdfP95Px: 1.0,
    boundarySdfMaxPx: 1.5,
    farFieldBandPx: 6.0,
    farFieldConfidentProbTol: 0.02,
  }),
  complex_or_real: Object.freeze({
    probMaxAbsDiff: 2.0e-3,
    probP99AbsDiff: 2.0e-4,
    probMeanAbsDiff: 5.0e-5,
    probFlipRate: 5.0e-4,
    preMorphFlipRate: 1.0e-3,
    confidentMargin: 0.05,
    maskIoUStandard: 0.995,
    maskIoUSmall: 0.985,
    areaRelDiffStandard: 0.005,
    areaRelDiffSmall: 0.015,
    sdfMaxPx: 2.5,
    sdfP99Px: 1.0,
    sdfMeanPx: 0.15,
    sdfSignFlipRate: 2.0e-3,
    bandProbMaxAbsDiff: 5.0e-3,
    bandProbP95AbsDiff: 1.0e-3,
    bandProbMeanAbsDiff: 3.0e-4,
    bandFlipRate: 0.015,
    boundaryIoU: 0.960,
    boundarySdfP95Px: 1.5,
    boundarySdfMaxPx: 2.5,
    farFieldBandPx: 6.0,
    farFieldConfidentProbTol: 0.02,
  }),
});

const SHA256_RE = /^[0-9a-f]{64}$/i;

function fail(code, detail) {
  return { code, detail };
}

function isFiniteNumber(v) {
  return typeof v === 'number' && Number.isFinite(v);
}

function normalizeDir(p) {
  if (typeof p !== 'string') return '';
  const norm = p.replace(/\\/g, '/');
  const idx = norm.lastIndexOf('/');
  return idx >= 0 ? norm.slice(0, idx).toLowerCase() : '';
}

function isSystemLibraryDir(p) {
  if (typeof p !== 'string') return true;
  const norm = p.replace(/\\/g, '/').toLowerCase();
  return (
    norm.includes('/windows/system32/') ||
    norm.includes('/windows/syswow64/') ||
    norm.includes('/windows/winsxs/') ||
    norm === 'onnxruntime.dll' ||
    norm === 'directml.dll'
  );
}

export function sha256Float32(arr) {
  const f32 = arr instanceof Float32Array ? arr : Float32Array.from(arr);
  const bytes = new Uint8Array(f32.buffer, f32.byteOffset, f32.byteLength);
  return createHash('sha256').update(bytes).digest('hex');
}

// ---------------------------------------------------------------------------
// 1. Runtime & Model Identity Lock
// ---------------------------------------------------------------------------

export function validateRuntimeIdentity(identity) {
  const failures = [];
  if (!identity || typeof identity !== 'object') {
    return { ok: false, failures: [fail('MISSING_RUNTIME_IDENTITY', 'identity object required')] };
  }

  if (identity.ort_version !== PINNED_RUNTIME.ortVersion) {
    failures.push(fail('ORT_VERSION_MISMATCH', `expected ${PINNED_RUNTIME.ortVersion}, got ${identity.ort_version}`));
  }
  if (identity.ort_api_version !== PINNED_RUNTIME.ortApiVersion) {
    failures.push(
      fail('ORT_API_VERSION_MISMATCH', `expected API ${PINNED_RUNTIME.ortApiVersion}, got ${identity.ort_api_version}`),
    );
  }
  if (String(identity.ort_dll_sha256 ?? '').toLowerCase() !== PINNED_RUNTIME.ortDllSha256) {
    failures.push(fail('ORT_DLL_SHA_MISMATCH', 'loaded onnxruntime.dll SHA-256 does not match pinned 1.24.4'));
  }
  if (String(identity.dml_dll_sha256 ?? '').toLowerCase() !== PINNED_RUNTIME.dmlDllSha256) {
    failures.push(fail('DML_DLL_SHA_MISMATCH', 'loaded DirectML.dll SHA-256 does not match pinned 1.15.4'));
  }
  if (identity.dml_version && identity.dml_version !== PINNED_RUNTIME.dmlVersion) {
    failures.push(fail('DML_VERSION_MISMATCH', `expected ${PINNED_RUNTIME.dmlVersion}, got ${identity.dml_version}`));
  }

  const ortDir = normalizeDir(identity.ort_dll_dir ?? identity.ort_dll_path ?? '');
  const dmlDir = normalizeDir(identity.dml_dll_dir ?? identity.dml_dll_path ?? '');
  if (!ortDir || !dmlDir || ortDir !== dmlDir) {
    failures.push(fail('DLL_COLOCATION_MISMATCH', 'onnxruntime.dll and DirectML.dll must reside in the same explicit dir'));
  }
  if (isSystemLibraryDir(identity.ort_dll_path ?? '') || isSystemLibraryDir(identity.dml_dll_path ?? '')) {
    failures.push(fail('SYSTEM_DLL_FORBIDDEN', 'must not load system-wide onnxruntime.dll or DirectML.dll'));
  }
  if (identity.module_table_verified !== true) {
    failures.push(fail('MODULE_TABLE_UNVERIFIED', 'loaded module table verification is mandatory'));
  }

  if (identity.model_bytes !== PINNED_RUNTIME.isnetFp32Bytes) {
    failures.push(
      fail('MODEL_SIZE_MISMATCH', `expected ${PINNED_RUNTIME.isnetFp32Bytes} bytes, got ${identity.model_bytes}`),
    );
  }
  const obsModelSha = String(identity.model_sha256 ?? '').toLowerCase();
  const expModelSha = String(identity.expected_model_sha256 ?? '').toLowerCase();
  if (!SHA256_RE.test(obsModelSha) || !SHA256_RE.test(expModelSha) || obsModelSha !== expModelSha) {
    failures.push(fail('MODEL_SHA_MISMATCH', 'ISNet model SHA-256 missing or mismatched against pinned LFS OID'));
  }
  if (identity.network_fetch_blocked !== true) {
    failures.push(fail('OFFLINE_GUARD_MISSING', 'offline/no-network-fetch guard must be confirmed'));
  }

  if (identity.opt_level !== PINNED_RUNTIME.defaultOptLevel) {
    failures.push(fail('OPT_LEVEL_DRIFT', `expected ${PINNED_RUNTIME.defaultOptLevel}, got ${identity.opt_level}`));
  }
  if (identity.inter_op_threads !== PINNED_RUNTIME.defaultInterOpThreads) {
    failures.push(fail('INTER_OP_DRIFT', `expected inter_op=1, got ${identity.inter_op_threads}`));
  }
  if (identity.arm_kind === 'dml' || identity.arm_kind === 'auto') {
    if (identity.dml_mem_pattern_disabled !== true || identity.dml_sequential_execution !== true) {
      failures.push(
        fail('DML_SESSION_OPTIONS_MISSING', 'DirectML requires DisableMemPattern and ORT_SEQUENTIAL execution'),
      );
    }
  }
  if (identity.residency_mode !== 'single-shot-unload' && identity.residency_mode !== 'persistent-session') {
    failures.push(fail('RESIDENCY_MODE_UNDECLARED', 'must explicitly declare single-shot-unload or persistent-session'));
  }

  return { ok: failures.length === 0, failures };
}

// ---------------------------------------------------------------------------
// 2. Adapter Identity & Node Placement (Anti-Wrong-GPU & Anti-CPU-Offload)
// ---------------------------------------------------------------------------

export function validateAdapterAndPlacement(arm) {
  const failures = [];
  if (!arm || typeof arm !== 'object') {
    return { ok: false, failures: [fail('MISSING_ARM_RECORD', 'arm record required')] };
  }
  if (arm.expected_provider === 'CPU') {
    return { ok: true, failures };
  }

  const adapter = arm.adapter;
  if (!adapter || typeof adapter !== 'object') {
    failures.push(fail('MISSING_ADAPTER_INFO', 'DirectML arm requires DXGI adapter readback'));
  } else {
    const name = String(adapter.name ?? '');
    const isWarp =
      adapter.is_software === true ||
      (adapter.vendor_id === 0x1414 && adapter.device_id === 0x008c) ||
      /microsoft basic render driver|\bwarp\b/i.test(name);
    if (isWarp) {
      failures.push(fail('SOFTWARE_WARP_ADAPTER', `DirectML resolved to software/WARP adapter: ${name}`));
    }
    if (!adapter.luid || !arm.expected_adapter_luid || adapter.luid !== arm.expected_adapter_luid) {
      failures.push(
        fail(
          'WRONG_ADAPTER_LUID',
          `expected LUID ${arm.expected_adapter_luid ?? '<unset>'}, got ${adapter.luid ?? '<unset>'}`,
        ),
      );
    }
    if (arm.expected_adapter_class && adapter.adapter_class !== arm.expected_adapter_class) {
      failures.push(
        fail(
          'WRONG_ADAPTER_CLASS',
          `expected ${arm.expected_adapter_class}, got ${adapter.adapter_class ?? '<unset>'}`,
        ),
      );
    }
    if (arm.vulkan_device_luid && adapter.luid !== arm.vulkan_device_luid) {
      failures.push(
        fail('VULKAN_DML_LUID_MISMATCH', `DML LUID ${adapter.luid} != Vulkan LUID ${arm.vulkan_device_luid}`),
      );
    }
  }

  const placement = arm.node_placement;
  if (!placement || typeof placement !== 'object') {
    failures.push(fail('MISSING_NODE_PLACEMENT', 'DirectML arm requires node placement summary'));
  } else {
    const total = Number(placement.total_nodes ?? 0);
    const dml = Number(placement.dml_nodes ?? 0);
    const totalCompute = Number(placement.total_compute_nodes ?? 0);
    const dmlCompute = Number(placement.dml_compute_nodes ?? 0);
    if (total <= 0 || dml <= 0 || dml / total < PLACEMENT_THRESHOLDS.minDmlNodeRatio) {
      failures.push(
        fail(
          'LOW_DML_NODE_PLACEMENT',
          `DML placed ${dml}/${total} nodes (${total > 0 ? ((100 * dml) / total).toFixed(1) : '0.0'}% < 80%)`,
        ),
      );
    }
    if (
      totalCompute <= 0 ||
      dmlCompute / totalCompute < PLACEMENT_THRESHOLDS.minDmlComputeNodeRatio
    ) {
      failures.push(
        fail(
          'LOW_DML_CONV_PLACEMENT',
          `DML placed ${dmlCompute}/${totalCompute} Conv/MatMul/Gemm nodes (< 90%)`,
        ),
      );
    }
    if (!isFiniteNumber(placement.gpu_exec_ms) || placement.gpu_exec_ms <= 0) {
      failures.push(fail('ZERO_GPU_EXECUTION', 'DML arm must demonstrate non-zero GPU kernel execution time'));
    }
  }

  return { ok: failures.length === 0, failures };
}

// ---------------------------------------------------------------------------
// 3. Silent Fallback Intercept & Explicit Fallback Matrix
// ---------------------------------------------------------------------------

export function validateFallbackAndAuthenticity(arm) {
  const failures = [];
  if (!arm || typeof arm !== 'object') {
    return { ok: false, failures: [fail('MISSING_ARM_RECORD', 'arm record required')] };
  }

  const mode = arm.authenticity_mode ?? 'strict_dml';
  if (mode === 'strict_dml' || mode === 'auto_expect_dml') {
    if (arm.initial_provider !== 'DirectML') {
      failures.push(fail('SILENT_FALLBACK_INITIAL', `expected DirectML initial provider, got ${arm.initial_provider}`));
    }
    if (arm.fallback_occurred === true) {
      failures.push(fail('SILENT_FALLBACK_FLAGGED', 'fallback_occurred=true in DML-expected arm'));
    }
    const status = String(arm.session_status ?? '');
    if (/retrying on cpu|fallback|failed|\(cpu\b/i.test(status)) {
      failures.push(fail('FALLBACK_STATUS_MISMATCH', `suspicious fallback text in session_status: ${status}`));
    }
    const runs = Array.isArray(arm.runs) ? arm.runs : [];
    if (runs.length === 0) {
      failures.push(fail('EMPTY_RUN_LIST', 'at least one measured run required'));
    }
    for (let i = 0; i < runs.length; i += 1) {
      const r = runs[i];
      if (r.final_provider !== 'DirectML' || r.fallback_occurred === true) {
        failures.push(
          fail(
            'SILENT_FALLBACK_MID_SEQUENCE',
            `run #${i + 1} drifted to provider=${r.final_provider}, fallback=${r.fallback_occurred}`,
          ),
        );
      }
    }
  } else if (mode === 'strict_invalid_device_reject') {
    if (arm.open_succeeded !== false || arm.initial_provider === 'CPU') {
      failures.push(
        fail('STRICT_ERROR_SWALLOWED', 'invalid device_id with allow_fallback=false must fail without CPU session'),
      );
    }
  } else if (mode === 'fallback_invalid_device_cpu') {
    if (arm.open_succeeded !== true || arm.initial_provider !== 'CPU' || arm.fallback_occurred !== true) {
      failures.push(fail('EXPECTED_CPU_FALLBACK_FAILED', 'invalid device_id with allow_fallback=true must fallback to CPU'));
    }
    if (arm.cpu_parity_ok !== true) {
      failures.push(fail('FALLBACK_OUTPUT_MISMATCH', 'fallback CPU output must match CPU reference'));
    }
  } else if (mode === 'runtime_bad_input_recovery') {
    if (arm.bad_input_returned_error !== true) {
      failures.push(fail('STRICT_ERROR_SWALLOWED', 'bad input (e.g. 2-ch) must still return error after CPU retry'));
    }
    if (arm.subsequent_valid_provider !== 'CPU' || arm.subsequent_valid_succeeded !== true || arm.cpu_parity_ok !== true) {
      failures.push(fail('POST_ERROR_RECOVERY_FAILED', 'subsequent valid input must succeed on rebuilt CPU session'));
    }
  } else if (mode === 'strict_cpu') {
    if (arm.initial_provider !== 'CPU' || arm.fallback_occurred === true) {
      failures.push(fail('CPU_ARM_PROVIDER_DRIFT', `CPU arm expected CPU without fallback, got ${arm.initial_provider}`));
    }
  }

  return { ok: failures.length === 0, failures };
}

// ---------------------------------------------------------------------------
// 4. De-cached Real Run Verification
// ---------------------------------------------------------------------------

export function validateCacheAndRealRuns(arm) {
  const failures = [];
  if (!arm || typeof arm !== 'object') {
    return { ok: false, failures: [fail('MISSING_ARM_RECORD', 'arm record required')] };
  }

  if (arm.retouch_cache_dir_set === true) {
    failures.push(fail('UNISOLATED_CACHE_ENV', 'CLEARROLL_RETOUCH_CACHE_DIR must be unset/disabled during uncached study'));
  }
  if (Number(arm.prediction_cache_hits ?? 0) !== 0) {
    failures.push(fail('PREDICTION_CACHE_HIT', `prediction_cache_hits=${arm.prediction_cache_hits} (must be 0)`));
  }
  if (Number(arm.mask_cache_hits ?? 0) !== 0) {
    failures.push(fail('MASK_CACHE_HIT', `mask_cache_hits=${arm.mask_cache_hits} (must be 0)`));
  }

  const runs = Array.isArray(arm.runs) ? arm.runs : [];
  const expectedRuns = Number(arm.expected_run_count ?? runs.length);
  if (expectedRuns <= 0 || runs.length !== expectedRuns) {
    failures.push(fail('RUN_COUNT_MISMATCH', `expected ${expectedRuns} runs, observed ${runs.length}`));
  }
  if (Number(arm.ort_run_call_delta ?? -1) !== expectedRuns) {
    failures.push(
      fail(
        'ORT_RUN_COUNT_MISMATCH',
        `real OrtApi::Run delta=${arm.ort_run_call_delta} does not equal expected ${expectedRuns}`,
      ),
    );
  }

  const hashByInput = new Map();
  const inputByHash = new Map();
  for (let i = 0; i < runs.length; i += 1) {
    const r = runs[i];
    if (r.ort_run_delta !== 1) {
      failures.push(fail('ORT_RUN_COUNT_MISMATCH', `run #${i + 1} ort_run_delta=${r.ort_run_delta} (expected 1)`));
    }
    if (!r.prob_sha256 || !SHA256_RE.test(r.prob_sha256) || !r.sdf_sha256 || !SHA256_RE.test(r.sdf_sha256)) {
      failures.push(fail('MISSING_OUTPUT_DIGEST', `run #${i + 1} missing valid prob_sha256 or sdf_sha256`));
      continue;
    }
    if (r.input_id) {
      const prevInput = inputByHash.get(r.prob_sha256);
      if (prevInput && prevInput !== r.input_id) {
        failures.push(
          fail(
            'STALE_OUTPUT_ACROSS_DISTINCT_INPUTS',
            `distinct inputs ${prevInput} and ${r.input_id} produced identical prob_sha256`,
          ),
        );
      }
      inputByHash.set(r.prob_sha256, r.input_id);
      if (!hashByInput.has(r.input_id)) hashByInput.set(r.input_id, r.prob_sha256);
    }
  }
  if (arm.require_distinct_inputs !== false && hashByInput.size < 2 && runs.length >= 2) {
    failures.push(fail('INSUFFICIENT_INPUT_DIVERSITY', 'multi-run uncached test must alternate at least 2 distinct inputs'));
  }

  return { ok: failures.length === 0, failures };
}

// ---------------------------------------------------------------------------
// 5. Stage Breakdown & Async Synchronization Guard
// ---------------------------------------------------------------------------

export function validateStageTimingAndSync(run, residencyMode = 'persistent-session') {
  const failures = [];
  if (!run || typeof run !== 'object') {
    return { ok: false, failures: [fail('MISSING_RUN_TIMING', 'run timing object required')] };
  }

  const reqPositive = ['ort_run_sync_ms', 'e2e_call_ms'];
  const reqNonNegative = ['preprocess_ms', 'normalize_ms', 'mask_sdf_ms'];
  if (residencyMode === 'single-shot-unload') {
    reqNonNegative.push('release_unload_ms');
  }

  for (const k of reqPositive) {
    if (!isFiniteNumber(run[k]) || run[k] <= 0) {
      failures.push(fail('NON_POSITIVE_TIMING', `${k} must be > 0, got ${run[k]}`));
    }
  }
  for (const k of reqNonNegative) {
    if (!isFiniteNumber(run[k]) || run[k] < 0) {
      failures.push(fail('NON_POSITIVE_TIMING', `${k} must be >= 0, got ${run[k]}`));
    }
  }

  if (run.host_readback_verified !== true || !SHA256_RE.test(String(run.prob_sha256 ?? ''))) {
    failures.push(
      fail('MISSING_HOST_READBACK_SYNC', 'host readback verification & host-side prob_sha256 before stop-clock required'),
    );
  }

  if (isFiniteNumber(run.gpu_exec_ms)) {
    if (run.gpu_exec_ms < 0) {
      failures.push(fail('NON_POSITIVE_TIMING', `gpu_exec_ms must be >= 0, got ${run.gpu_exec_ms}`));
    } else if (isFiniteNumber(run.ort_run_sync_ms) && run.ort_run_sync_ms < run.gpu_exec_ms - SYNC_EPSILON_MS.gpuVsHost) {
      failures.push(
        fail(
          'ASYNC_UNDERCOUNT_GPU_GT_HOST',
          `ort_run_sync_ms (${run.ort_run_sync_ms}) < gpu_exec_ms (${run.gpu_exec_ms}) - ${SYNC_EPSILON_MS.gpuVsHost}`,
        ),
      );
    }
  }

  if (
    isFiniteNumber(run.preprocess_ms) &&
    isFiniteNumber(run.ort_run_sync_ms) &&
    isFiniteNumber(run.normalize_ms) &&
    isFiniteNumber(run.mask_sdf_ms) &&
    isFiniteNumber(run.e2e_call_ms)
  ) {
    const unload = residencyMode === 'single-shot-unload' && isFiniteNumber(run.release_unload_ms) ? run.release_unload_ms : 0;
    const sumStages = run.preprocess_ms + run.ort_run_sync_ms + run.normalize_ms + run.mask_sdf_ms + unload;
    if (sumStages > run.e2e_call_ms + SYNC_EPSILON_MS.stageSumVsE2e) {
      failures.push(
        fail(
          'STAGE_SUM_EXCEEDS_E2E',
          `sum of stages (${sumStages.toFixed(2)} ms) exceeds e2e_call_ms (${run.e2e_call_ms.toFixed(2)} ms)`,
        ),
      );
    }
  }

  return { ok: failures.length === 0, failures };
}

// ---------------------------------------------------------------------------
// 6. Exact Nearest-Rank P50/P95, Stalls, #357 State & Order-Stratified Bootstrap
// ---------------------------------------------------------------------------

export function median(values) {
  if (!Array.isArray(values) || values.length === 0) return NaN;
  const sorted = [...values].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  return sorted.length % 2 === 1 ? sorted[mid] : 0.5 * (sorted[mid - 1] + sorted[mid]);
}

export function nearestRankQuantile(values, p) {
  if (!Array.isArray(values) || values.length === 0) return NaN;
  const sorted = [...values].sort((a, b) => a - b);
  const idx = Math.min(sorted.length - 1, Math.max(0, Math.ceil(p * sorted.length) - 1));
  return sorted[idx];
}

export function linearPercentile(values, p) {
  if (!Array.isArray(values) || values.length === 0) return NaN;
  const sorted = [...values].sort((a, b) => a - b);
  if (sorted.length === 1) return sorted[0];
  const pos = p * (sorted.length - 1);
  const lo = Math.floor(pos);
  const hi = Math.ceil(pos);
  if (lo === hi) return sorted[lo];
  return sorted[lo] + (pos - lo) * (sorted[hi] - sorted[lo]);
}

// Deterministic Mulberry32 PRNG for reproducible order-stratified bootstrap.
function makeRng(seed) {
  let a = seed >>> 0;
  return function next() {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

export function orderStratifiedBootstrapCI(abValues, baValues, options = {}) {
  const seed = options.seed ?? BOOTSTRAP_CONFIG.seed;
  const replicates = options.replicates ?? BOOTSTRAP_CONFIG.replicates;
  const alpha = options.alpha ?? BOOTSTRAP_CONFIG.alpha;
  const rng = makeRng(seed);
  const all = [...abValues, ...baValues];
  const pointMedian = median(all);
  const abMedian = median(abValues);
  const baMedian = median(baValues);
  const boot = new Array(replicates);
  const nAb = abValues.length;
  const nBa = baValues.length;
  const sample = new Array(nAb + nBa);

  for (let r = 0; r < replicates; r += 1) {
    for (let i = 0; i < nAb; i += 1) {
      sample[i] = abValues[Math.floor(rng() * nAb)];
    }
    for (let j = 0; j < nBa; j += 1) {
      sample[nAb + j] = baValues[Math.floor(rng() * nBa)];
    }
    boot[r] = median(sample);
  }
  const ciLow = linearPercentile(boot, alpha / 2);
  const ciHigh = linearPercentile(boot, 1 - alpha / 2);
  return { pointMedian, abMedian, baMedian, ciLow, ciHigh };
}

export function summarizeProcessRuns(proc) {
  const calls = Array.isArray(proc.runs) ? proc.runs : [];
  const e2e = calls.map((r) => r.e2e_call_ms);
  const runSync = calls.map((r) => r.ort_run_sync_ms);
  const cold = Number(proc.cold_session_create_ms ?? 0);
  const firstCall = e2e.length > 0 ? e2e[0] : NaN;
  const warmE2e = e2e.slice(1);
  const refWindow = runSync.length >= 3 ? runSync.slice(1, 3) : runSync.slice(0, 1);
  const refMed = median(refWindow);
  const minStall = proc.provider === 'DirectML' ? PERF_BUDGETS.dmlMinStallMs : PERF_BUDGETS.cpuMinStallMs;
  const stallThreshold = Math.max(PERF_BUDGETS.stallMultiplier * refMed, minStall);
  const stallIndices = [];
  for (let i = 0; i < runSync.length; i += 1) {
    if (runSync[i] >= stallThreshold) stallIndices.push(i + 1);
  }
  const totalActiveMs = cold + e2e.reduce((s, v) => s + v, 0);
  return {
    cold_session_create_ms: cold,
    first_call_e2e_ms: firstCall,
    cold_plus_first_ms: cold + firstCall,
    warm_p50_ms: warmE2e.length > 0 ? median(warmE2e) : NaN,
    warm_p95_ms: warmE2e.length > 0 ? nearestRankQuantile(warmE2e, 0.95) : NaN,
    all_calls_p50_ms: median(e2e),
    all_calls_p95_ms: nearestRankQuantile(e2e, 0.95),
    total_active_ms: totalActiveMs,
    process_outer_ms: Number(proc.process_outer_ms ?? NaN),
    stall_threshold_ms: stallThreshold,
    stall_count: stallIndices.length,
    first_stall_index: stallIndices.length > 0 ? stallIndices[0] : null,
  };
}

export function evaluatePairedPerformance(batch, options = {}) {
  const failures = [];
  if (!batch || !Array.isArray(batch.pairs) || batch.pairs.length === 0) {
    return { ok: false, verdict: 'invalid', failures: [fail('EMPTY_PAIR_BATCH', 'non-empty pairs array required')] };
  }

  if (batch.ac_power === false) {
    failures.push(fail('AC_POWER_DISCONNECTED', 'batch ran without AC power; invalidated'));
  }
  if (
    isFiniteNumber(batch.external_cpu_busy_delta_pct) &&
    batch.external_cpu_busy_delta_pct >= PERF_BUDGETS.externalCpuInterferencePct
  ) {
    failures.push(
      fail(
        'EXTERNAL_CPU_INTERFERENCE',
        `external CPU busy delta ${batch.external_cpu_busy_delta_pct}% >= ${PERF_BUDGETS.externalCpuInterferencePct}%`,
      ),
    );
  }

  const abRelMain = [];
  const baRelMain = [];
  const abRelP95 = [];
  const baRelP95 = [];
  const regimes = new Set();

  for (let i = 0; i < batch.pairs.length; i += 1) {
    const p = batch.pairs[i];
    const reg = p.state_357_regime ?? 'unknown';
    regimes.add(reg);
    if (reg === 'mixed') {
      failures.push(fail('REGIME_357_MIXED_PAIR', `pair #${i + 1} mixed #357 CPU performance regimes between A and B`));
      continue;
    }
    if (reg === 'unknown') {
      failures.push(fail('REGIME_357_UNKNOWN', `pair #${i + 1} missing #357 CPU state regime classification`));
      continue;
    }
    const MAX_FINITE_MS = 1e12;
    if (
      !isFiniteNumber(p.baseline_total_ms) ||
      p.baseline_total_ms <= 0 ||
      p.baseline_total_ms > MAX_FINITE_MS ||
      !isFiniteNumber(p.candidate_total_ms) ||
      p.candidate_total_ms < 0 ||
      p.candidate_total_ms > MAX_FINITE_MS
    ) {
      failures.push(fail('INVALID_PAIR_METRIC', `pair #${i + 1} has invalid or out-of-range total_ms`));
      continue;
    }
    const relMain = (100 * (p.candidate_total_ms - p.baseline_total_ms)) / p.baseline_total_ms;
    if (!Number.isFinite(relMain)) {
      failures.push(fail('INVALID_PAIR_METRIC', `pair #${i + 1} produced non-finite relative delta`));
      continue;
    }
    const relP95 =
      isFiniteNumber(p.baseline_p95_ms) && p.baseline_p95_ms > 0 && isFiniteNumber(p.candidate_p95_ms)
        ? (100 * (p.candidate_p95_ms - p.baseline_p95_ms)) / p.baseline_p95_ms
        : NaN;
    if (p.order === 'AB') {
      abRelMain.push(relMain);
      if (isFiniteNumber(relP95)) abRelP95.push(relP95);
    } else if (p.order === 'BA') {
      baRelMain.push(relMain);
      if (isFiniteNumber(relP95)) baRelP95.push(relP95);
    } else {
      failures.push(fail('INVALID_PAIR_ORDER', `pair #${i + 1} order must be AB or BA, got ${p.order}`));
    }
  }

  if (abRelMain.length !== baRelMain.length) {
    failures.push(fail('UNBALANCED_PAIR_ORDER', `AB count (${abRelMain.length}) != BA count (${baRelMain.length})`));
  }
  const validPairs = abRelMain.length + baRelMain.length;
  const minPairs = options.minConfirmatoryPairs ?? PERF_BUDGETS.minConfirmatoryPairs;
  if (validPairs < minPairs) {
    failures.push(fail('INSUFFICIENT_CONFIRMATORY_PAIRS', `only ${validPairs} valid pairs (< ${minPairs})`));
  }
  if (regimes.size > 1 && !(regimes.has('mixed') || regimes.has('unknown'))) {
    failures.push(fail('REGIME_357_UNSTRATIFIED_BATCH', 'fast and slow #357 regimes must be stratified, not pooled'));
  }
  if (batch.require_fast_regime !== false && !regimes.has('fast')) {
    failures.push(fail('NO_FAST_REGIME_CONFIRMATION', 'confirmatory DML-vs-CPU speedup requires fast-regime CPU pairs'));
  }

  let mainStats = null;
  let p95Stats = null;
  if (abRelMain.length > 0 && baRelMain.length > 0) {
    mainStats = orderStratifiedBootstrapCI(abRelMain, baRelMain, options);
    if (!(mainStats.abMedian < 0 && mainStats.baMedian < 0)) {
      failures.push(
        fail(
          'DIRECTION_DISAGREEMENT',
          `order strata do not agree on improvement: AB=${mainStats.abMedian.toFixed(2)}%, BA=${mainStats.baMedian.toFixed(2)}%`,
        ),
      );
    }
    if (!(mainStats.ciHigh < PERF_BUDGETS.mainGainThresholdPct)) {
      failures.push(
        fail(
          'CI_CROSSES_THRESHOLD',
          `main 95% CI upper bound ${mainStats.ciHigh.toFixed(2)}% is not < ${PERF_BUDGETS.mainGainThresholdPct}%`,
        ),
      );
    }
  }
  if (abRelP95.length > 0 && baRelP95.length > 0 && abRelP95.length === baRelP95.length) {
    p95Stats = orderStratifiedBootstrapCI(abRelP95, baRelP95, options);
    if (p95Stats.ciHigh > PERF_BUDGETS.p95NonInferiorityUpperPct) {
      failures.push(
        fail(
          'P95_TAIL_REGRESSION',
          `P95 95% CI upper bound ${p95Stats.ciHigh.toFixed(2)}% exceeds ${PERF_BUDGETS.p95NonInferiorityUpperPct}%`,
        ),
      );
    }
  }

  return {
    ok: failures.length === 0,
    verdict: failures.length === 0 ? 'confirmed' : 'rejected_or_inconclusive',
    mainStats,
    p95Stats,
    failures,
  };
}

// ---------------------------------------------------------------------------
// 7. Memory Peak & Reuse Guard
// ---------------------------------------------------------------------------

export function validateMemoryAndReuse(mem) {
  const failures = [];
  if (!mem || typeof mem !== 'object') {
    return { ok: false, failures: [fail('MISSING_MEMORY_RECORD', 'memory record required')] };
  }
  if (!isFiniteNumber(mem.peak_working_set_mib) || mem.peak_working_set_mib > PERF_BUDGETS.maxHostWsMiB) {
    failures.push(
      fail('HOST_WS_BUDGET_EXCEEDED', `peak_working_set_mib=${mem.peak_working_set_mib} > ${PERF_BUDGETS.maxHostWsMiB}`),
    );
  }
  if (mem.is_gpu_arm !== false) {
    if (!isFiniteNumber(mem.peak_dedicated_vram_mib) || mem.peak_dedicated_vram_mib > PERF_BUDGETS.maxDedicatedVramMiB) {
      failures.push(
        fail(
          'VRAM_BUDGET_EXCEEDED',
          `peak_dedicated_vram_mib=${mem.peak_dedicated_vram_mib} > ${PERF_BUDGETS.maxDedicatedVramMiB}`,
        ),
      );
    }
  }
  if (mem.residency_mode === 'persistent-session') {
    if (isFiniteNumber(mem.warm_ws_drift_mib) && mem.warm_ws_drift_mib > PERF_BUDGETS.maxWarmWsDriftMiB) {
      failures.push(
        fail('WARM_WS_LEAK', `warm working set drift +${mem.warm_ws_drift_mib} MiB > +${PERF_BUDGETS.maxWarmWsDriftMiB}`),
      );
    }
    if (
      mem.is_gpu_arm !== false &&
      isFiniteNumber(mem.warm_vram_drift_mib) &&
      mem.warm_vram_drift_mib > PERF_BUDGETS.maxWarmVramDriftMiB
    ) {
      failures.push(
        fail(
          'WARM_VRAM_LEAK',
          `warm dedicated VRAM drift +${mem.warm_vram_drift_mib} MiB > +${PERF_BUDGETS.maxWarmVramDriftMiB}`,
        ),
      );
    }
  }
  if (mem.residency_mode === 'single-shot-unload' && mem.is_gpu_arm !== false) {
    if (
      !isFiniteNumber(mem.post_unload_vram_residual_mib) ||
      mem.post_unload_vram_residual_mib > PERF_BUDGETS.maxPostUnloadVramResidualMiB
    ) {
      failures.push(
        fail(
          'UNLOAD_VRAM_NOT_RECLAIMED',
          `post-unload VRAM residual ${mem.post_unload_vram_residual_mib} MiB > ${PERF_BUDGETS.maxPostUnloadVramResidualMiB}`,
        ),
      );
    }
  }
  return { ok: failures.length === 0, failures };
}

// ---------------------------------------------------------------------------
// 8. Vulkan Serial Contention & Error / Cancellation
// ---------------------------------------------------------------------------

export function validateVulkanContention(report) {
  const failures = [];
  if (!report || typeof report !== 'object') {
    return { ok: false, failures: [fail('MISSING_VULKAN_REPORT', 'Vulkan contention report required')] };
  }
  if (!report.dml_adapter_luid || report.dml_adapter_luid !== report.vulkan_device_luid) {
    failures.push(
      fail(
        'VULKAN_DML_LUID_MISMATCH',
        `DML LUID ${report.dml_adapter_luid} != Vulkan LUID ${report.vulkan_device_luid}`,
      ),
    );
  }
  if (report.vk_device_lost === true) failures.push(fail('VULKAN_DEVICE_LOST', 'VK_ERROR_DEVICE_LOST observed'));
  if (report.dml_device_removed === true) failures.push(fail('DML_DEVICE_REMOVED', 'DXGI/DML device removed observed'));
  if (report.vk_oom === true) failures.push(fail('VULKAN_OOM', 'VK_ERROR_OUT_OF_DEVICE_MEMORY observed'));
  if (Number(report.cycles_completed ?? 0) < 3) {
    failures.push(fail('INSUFFICIENT_CONTENTION_CYCLES', `expected >= 3 cycles, got ${report.cycles_completed}`));
  }
  if (!report.vk_pre_sha256 || report.vk_pre_sha256 !== report.vk_post_sha256 || Number(report.vk_max_pixel_diff ?? 1) !== 0) {
    failures.push(fail('VULKAN_PIXEL_DIVERGENCE', 'Vulkan render before/after DML was not bit-exact'));
  }
  if (isFiniteNumber(report.vk_baseline_median_ms) && report.vk_baseline_median_ms > 0 && isFiniteNumber(report.vk_post_median_ms)) {
    const absDelta = report.vk_post_median_ms - report.vk_baseline_median_ms;
    const relPct = (100 * absDelta) / report.vk_baseline_median_ms;
    if (
      relPct > PERF_BUDGETS.hardVulkanRelRegressionPct ||
      (relPct > PERF_BUDGETS.maxVulkanRelRegressionPct && absDelta > PERF_BUDGETS.maxVulkanAbsRegressionMs)
    ) {
      failures.push(
        fail(
          'VULKAN_LATENCY_REGRESSION',
          `Vulkan median regressed by +${relPct.toFixed(1)}% (+${absDelta.toFixed(1)} ms)`,
        ),
      );
    }
  } else {
    failures.push(fail('MISSING_VULKAN_TIMING', 'vk_baseline_median_ms and vk_post_median_ms required'));
  }
  return { ok: failures.length === 0, failures };
}

export function validateErrorAndCancel(report) {
  const failures = [];
  if (!report || typeof report !== 'object') {
    return { ok: false, failures: [fail('MISSING_CANCEL_REPORT', 'error/cancel report required')] };
  }
  if (!isFiniteNumber(report.cancel_ack_ms) || report.cancel_ack_ms > PERF_BUDGETS.maxCancelAckMs) {
    failures.push(fail('CANCEL_TIMEOUT', `cancel_ack_ms=${report.cancel_ack_ms} > ${PERF_BUDGETS.maxCancelAckMs}`));
  }
  if (Number(report.orphan_processes ?? 1) !== 0) {
    failures.push(fail('ORPHAN_PROCESS_LEAK', `orphan_processes=${report.orphan_processes} (must be 0)`));
  }
  if (Number(report.corrupt_cache_files ?? 1) !== 0) {
    failures.push(fail('CORRUPT_CACHE_ON_CANCEL', `corrupt_cache_files=${report.corrupt_cache_files} (must be 0)`));
  }
  if (report.post_cancel_recovery_ok !== true) {
    failures.push(fail('POST_ERROR_RECOVERY_FAILED', 'fresh DML run after cancel/error did not succeed cleanly'));
  }
  return { ok: failures.length === 0, failures };
}

// ---------------------------------------------------------------------------
// 9. Reference ISNet Post-Processing (Probability -> Mask -> Chamfer SDF) & Quality Parity
// Mirrors engine/host/segmentation_model.cpp & engine/host/subject_mask.cpp
// ---------------------------------------------------------------------------

export function normalizeProbability(raw, edge, useSigmoid = false) {
  const pixels = edge * edge;
  if (!raw || raw.length < pixels) throw new Error('unexpected tensor size');
  let low = raw[0];
  let high = raw[0];
  for (let i = 0; i < pixels; i += 1) {
    const v = raw[i];
    if (!Number.isFinite(v)) throw new Error('non-finite raw output');
    if (v < low) low = v;
    if (v > high) high = v;
  }
  const prob = new Float32Array(pixels);
  if (useSigmoid) {
    const isLogits = low < -0.05 || high > 1.05;
    for (let i = 0; i < pixels; i += 1) {
      if (isLogits) {
        const x = Math.max(-40, Math.min(40, raw[i]));
        prob[i] = 1 / (1 + Math.exp(-x));
      } else {
        prob[i] = Math.max(0, Math.min(1, raw[i]));
      }
    }
    return prob;
  }
  const span = high - low;
  if (span > 1e-6) {
    const inv = 1 / span;
    for (let i = 0; i < pixels; i += 1) {
      prob[i] = Math.max(0, Math.min(1, (raw[i] - low) * inv));
    }
  }
  return prob;
}

function ellipseMask(w, h) {
  const n = w * h;
  const sdf = new Float32Array(n);
  const mask = new Uint8Array(n);
  const ax = 0.3 * w;
  const ay = 0.38 * h;
  const minAxis = Math.min(ax, ay);
  const norm = 1 / Math.min(w, h);
  for (let y = 0; y < h; y += 1) {
    for (let x = 0; x < w; x += 1) {
      const nx = (x + 0.5) / w;
      const ny = (y + 0.5) / h;
      const qx = ((nx - 0.5) * w) / ax;
      const qy = ((ny - 0.5) * h) / ay;
      const r = Math.hypot(qx, qy);
      const val = (1 - r) * minAxis * norm;
      const idx = y * w + x;
      sdf[idx] = val;
      mask[idx] = val >= 0 ? 1 : 0;
    }
  }
  return {
    w,
    h,
    preMorphMask: mask,
    mask,
    sdf,
    fallbackEllipse: true,
    retainedComponents: 1,
    significantSecondaryComponents: 0,
  };
}

function morph3x3(src, w, h, dilate) {
  const dst = new Uint8Array(src.length);
  for (let y = 0; y < h; y += 1) {
    for (let x = 0; x < w; x += 1) {
      let val = dilate ? 0 : 1;
      for (let dy = -1; dy <= 1; dy += 1) {
        const yy = Math.min(h - 1, Math.max(0, y + dy));
        for (let dx = -1; dx <= 1; dx += 1) {
          const xx = Math.min(w - 1, Math.max(0, x + dx));
          const v = src[yy * w + xx];
          val = dilate ? (v > val ? v : val) : (v < val ? v : val);
        }
      }
      dst[y * w + x] = val;
    }
  }
  return dst;
}

function chamfer34(dist, w, h) {
  const orth = 3.0;
  const diag = 4.0;
  for (let y = 0; y < h; y += 1) {
    for (let x = 0; x < w; x += 1) {
      const i = y * w + x;
      let d = dist[i];
      if (x > 0 && dist[i - 1] + orth < d) d = dist[i - 1] + orth;
      if (y > 0) {
        if (dist[i - w] + orth < d) d = dist[i - w] + orth;
        if (x > 0 && dist[i - w - 1] + diag < d) d = dist[i - w - 1] + diag;
        if (x + 1 < w && dist[i - w + 1] + diag < d) d = dist[i - w + 1] + diag;
      }
      dist[i] = d;
    }
  }
  for (let y = h - 1; y >= 0; y -= 1) {
    for (let x = w - 1; x >= 0; x -= 1) {
      const i = y * w + x;
      let d = dist[i];
      if (x + 1 < w && dist[i + 1] + orth < d) d = dist[i + 1] + orth;
      if (y + 1 < h) {
        if (dist[i + w] + orth < d) d = dist[i + w] + orth;
        if (x > 0 && dist[i + w - 1] + diag < d) d = dist[i + w - 1] + diag;
        if (x + 1 < w && dist[i + w + 1] + diag < d) d = dist[i + w + 1] + diag;
      }
      dist[i] = d;
    }
  }
  for (let i = 0; i < dist.length; i += 1) dist[i] /= 3.0;
}

export function maskFromProbability(probability, pw, ph, mw, mh) {
  const n = mw * mh;
  if (pw <= 0 || ph <= 0 || !probability || probability.length < pw * ph || mw < 8 || mh < 8) {
    return ellipseMask(mw, mh);
  }

  // Bilinear resample onto working grid.
  const score = new Float32Array(n);
  for (let y = 0; y < mh; y += 1) {
    const fy = ((y + 0.5) * ph) / mh - 0.5;
    const y0 = Math.max(0, Math.min(ph - 1, Math.floor(fy)));
    const y1 = Math.min(ph - 1, y0 + 1);
    const wy = Math.max(0, Math.min(1, fy - y0));
    for (let x = 0; x < mw; x += 1) {
      const fx = ((x + 0.5) * pw) / mw - 0.5;
      const x0 = Math.max(0, Math.min(pw - 1, Math.floor(fx)));
      const x1 = Math.min(pw - 1, x0 + 1);
      const wx = Math.max(0, Math.min(1, fx - x0));
      const top = probability[y0 * pw + x0] * (1 - wx) + probability[y0 * pw + x1] * wx;
      const bot = probability[y1 * pw + x0] * (1 - wx) + probability[y1 * pw + x1] * wx;
      score[y * mw + x] = top * (1 - wy) + bot * wy;
    }
  }

  // 3x3 box smooth + 0.5 threshold (pre-morphology mask).
  const preMorphMask = new Uint8Array(n);
  let rawArea = 0;
  for (let y = 0; y < mh; y += 1) {
    for (let x = 0; x < mw; x += 1) {
      let sum = 0;
      for (let dy = -1; dy <= 1; dy += 1) {
        const yy = Math.min(mh - 1, Math.max(0, y + dy));
        for (let dx = -1; dx <= 1; dx += 1) {
          const xx = Math.min(mw - 1, Math.max(0, x + dx));
          sum += score[yy * mw + xx];
        }
      }
      const bit = sum / 9 >= 0.5 ? 1 : 0;
      preMorphMask[y * mw + x] = bit;
      rawArea += bit;
    }
  }

  // 3x3 open (skip for small subjects < 2%) + 3x3 close.
  let mask = new Uint8Array(preMorphMask);
  if (rawArea >= 0.02 * n) {
    mask = morph3x3(morph3x3(mask, mw, mh, false), mw, mh, true);
  }
  mask = morph3x3(morph3x3(mask, mw, mh, true), mw, mh, false);

  // 8-connected components + secondary retention (>= max(16, round(0.15 * largest))).
  const labels = new Int32Array(n).fill(-1);
  const compAreas = [];
  const stack = [];
  let largest = -1;
  let largestArea = 0;
  let nextLabel = 0;
  for (let start = 0; start < n; start += 1) {
    if (!mask[start] || labels[start] >= 0) continue;
    let area = 0;
    labels[start] = nextLabel;
    stack.push(start);
    while (stack.length > 0) {
      const p = stack.pop();
      area += 1;
      const px = p % mw;
      const py = (p - px) / mw;
      for (let dy = -1; dy <= 1; dy += 1) {
        for (let dx = -1; dx <= 1; dx += 1) {
          if (dx === 0 && dy === 0) continue;
          const qx = px + dx;
          const qy = py + dy;
          if (qx < 0 || qy < 0 || qx >= mw || qy >= mh) continue;
          const q = qy * mw + qx;
          if (mask[q] && labels[q] < 0) {
            labels[q] = nextLabel;
            stack.push(q);
          }
        }
      }
    }
    compAreas.push(area);
    if (area > largestArea) {
      largestArea = area;
      largest = nextLabel;
    }
    nextLabel += 1;
  }
  if (largest < 0) return ellipseMask(mw, mh);

  const minKeepArea = Math.max(16, Math.round(largestArea * 0.15));
  const significantThreshold = Math.max(16, Math.round(largestArea * 0.2));
  let retainedComponents = 0;
  let significantSecondaryComponents = 0;
  for (let c = 0; c < compAreas.length; c += 1) {
    if (c === largest || compAreas[c] >= minKeepArea) retainedComponents += 1;
    if (c !== largest && compAreas[c] >= significantThreshold) significantSecondaryComponents += 1;
  }
  for (let i = 0; i < n; i += 1) {
    const lbl = labels[i];
    mask[i] = lbl >= 0 && (lbl === largest || compAreas[lbl] >= minKeepArea) ? 1 : 0;
  }

  // 4-connected hole fill from border.
  const outside = new Uint8Array(n);
  stack.length = 0;
  for (let x = 0; x < mw; x += 1) {
    for (const i of [x, (mh - 1) * mw + x]) {
      if (!mask[i] && !outside[i]) {
        outside[i] = 1;
        stack.push(i);
      }
    }
  }
  for (let y = 0; y < mh; y += 1) {
    for (const i of [y * mw, y * mw + (mw - 1)]) {
      if (!mask[i] && !outside[i]) {
        outside[i] = 1;
        stack.push(i);
      }
    }
  }
  const dirs = [
    [-1, 0],
    [1, 0],
    [0, -1],
    [0, 1],
  ];
  while (stack.length > 0) {
    const p = stack.pop();
    const px = p % mw;
    const py = (p - px) / mw;
    for (const [dx, dy] of dirs) {
      const qx = px + dx;
      const qy = py + dy;
      if (qx < 0 || qy < 0 || qx >= mw || qy >= mh) continue;
      const q = qy * mw + qx;
      if (!mask[q] && !outside[q]) {
        outside[q] = 1;
        stack.push(q);
      }
    }
  }
  for (let i = 0; i < n; i += 1) {
    if (!mask[i] && !outside[i]) mask[i] = 1;
  }

  let area = 0;
  for (let i = 0; i < n; i += 1) area += mask[i];
  const areaFraction = area / n;
  if (area < 16 || areaFraction < 0.001 || areaFraction > 0.95) {
    return ellipseMask(mw, mh);
  }

  // Two-pass 3-4 Chamfer SDF normalized by 1 / min(mw, mh).
  const INF = 1e20;
  const toBg = new Float32Array(n).fill(INF);
  const toFg = new Float32Array(n).fill(INF);
  for (let i = 0; i < n; i += 1) {
    if (mask[i]) toFg[i] = 0;
    else toBg[i] = 0;
  }
  chamfer34(toBg, mw, mh);
  chamfer34(toFg, mw, mh);
  const sdf = new Float32Array(n);
  const norm = 1 / Math.min(mw, mh);
  for (let i = 0; i < n; i += 1) {
    const d = mask[i] ? toBg[i] : -toFg[i];
    if (!Number.isFinite(d)) return ellipseMask(mw, mh);
    sdf[i] = d * norm;
  }

  return {
    w: mw,
    h: mh,
    preMorphMask,
    mask,
    sdf,
    fallbackEllipse: false,
    retainedComponents,
    significantSecondaryComponents,
  };
}

export function computeQualityMetricsFromArrays(cpuProb, dmlProb, pw, ph, mw, mh) {
  const pLen = pw * ph;
  let nonFinite = false;
  let outOfRange = false;
  let probMaxAbsDiff = 0;
  let probSumDiff = 0;
  let probFlips = 0;
  let confidentFlips = 0;
  let farFieldProbViolations = 0;
  const probDiffs = new Float32Array(pLen);
  const bandProbDiffs = [];
  let bandFlips = 0;

  for (let y = 0; y < ph; y += 1) {
    for (let x = 0; x < pw; x += 1) {
      const i = y * pw + x;
      const c = cpuProb[i];
      const d = dmlProb[i];
      if (!Number.isFinite(c) || !Number.isFinite(d)) {
        nonFinite = true;
        continue;
      }
      if (c < 0 || c > 1 || d < 0 || d > 1) outOfRange = true;
      const diff = Math.abs(d - c);
      probDiffs[i] = diff;
      if (diff > probMaxAbsDiff) probMaxAbsDiff = diff;
      probSumDiff += diff;

      const cBit = c >= 0.5;
      const dBit = d >= 0.5;
      if (cBit !== dBit) {
        probFlips += 1;
        if (Math.abs(c - 0.5) > 0.05) confidentFlips += 1;
      }
      if ((c <= 0.02 || c >= 0.98) && diff > 0.02) {
        farFieldProbViolations += 1;
      }

      // Deterministic hair/complex-edge uncertainty band from CPU reference.
      const xm = x > 0 ? cpuProb[i - 1] : c;
      const xp = x + 1 < pw ? cpuProb[i + 1] : c;
      const ym = y > 0 ? cpuProb[i - pw] : c;
      const yp = y + 1 < ph ? cpuProb[i + pw] : c;
      const grad = Math.max(Math.abs(xp - xm) * 0.5, Math.abs(yp - ym) * 0.5);
      const inBand = (c > 0.05 && c < 0.95) || grad >= 0.1;
      if (inBand) {
        bandProbDiffs.push(diff);
        if (cBit !== dBit) bandFlips += 1;
      }
    }
  }

  const cpuRes = maskFromProbability(cpuProb, pw, ph, mw, mh);
  const dmlRes = maskFromProbability(dmlProb, pw, ph, mw, mh);
  const mLen = mw * mh;
  const minSide = Math.min(mw, mh);
  const boundaryThresh = 4.0 / minSide;
  const farFieldThresh = 6.0 / minSide;

  let preMorphFlips = 0;
  let inter = 0;
  let uni = 0;
  let cpuArea = 0;
  let dmlArea = 0;
  let sdfMaxAbsDiff = 0;
  let sdfSumDiff = 0;
  let sdfSignFlips = 0;
  let bInter = 0;
  let bUni = 0;
  let farFieldMaskFlips = 0;
  const sdfDiffs = new Float32Array(mLen);
  const boundarySdfDiffs = [];

  for (let i = 0; i < mLen; i += 1) {
    if (cpuRes.preMorphMask[i] !== dmlRes.preMorphMask[i]) preMorphFlips += 1;
    const cm = cpuRes.mask[i];
    const dm = dmlRes.mask[i];
    cpuArea += cm;
    dmlArea += dm;
    if (cm && dm) inter += 1;
    if (cm || dm) uni += 1;

    const cs = cpuRes.sdf[i];
    const ds = dmlRes.sdf[i];
    if (!Number.isFinite(cs) || !Number.isFinite(ds)) {
      nonFinite = true;
      continue;
    }
    const sd = Math.abs(ds - cs);
    sdfDiffs[i] = sd;
    if (sd > sdfMaxAbsDiff) sdfMaxAbsDiff = sd;
    sdfSumDiff += sd;
    if ((cs >= 0) !== (ds >= 0)) sdfSignFlips += 1;

    if (Math.abs(cs) <= boundaryThresh) {
      if (cm && dm) bInter += 1;
      if (cm || dm) bUni += 1;
      boundarySdfDiffs.push(sd);
    } else if (Math.abs(cs) > farFieldThresh && cm !== dm) {
      farFieldMaskFlips += 1;
    }
  }

  const sortedProb = Float32Array.from(probDiffs).sort();
  const sortedSdf = Float32Array.from(sdfDiffs).sort();
  const sortedBandProb = [...bandProbDiffs].sort((a, b) => a - b);
  const sortedBandSdf = [...boundarySdfDiffs].sort((a, b) => a - b);

  const q = (sortedArr, p) => {
    if (sortedArr.length === 0) return 0;
    const idx = Math.min(sortedArr.length - 1, Math.max(0, Math.ceil(p * sortedArr.length) - 1));
    return sortedArr[idx];
  };

  return {
    pw,
    ph,
    mw,
    mh,
    non_finite: nonFinite,
    out_of_range: outOfRange,
    prob_max_abs_diff: probMaxAbsDiff,
    prob_p99_abs_diff: q(sortedProb, 0.99),
    prob_mean_abs_diff: probSumDiff / pLen,
    prob_flip_rate: probFlips / pLen,
    confident_pixel_flips: confidentFlips,
    pre_morph_flip_rate: preMorphFlips / mLen,
    cpu_area_fraction: cpuArea / mLen,
    mask_iou: uni > 0 ? inter / uni : 1,
    area_rel_diff: Math.abs(dmlArea - cpuArea) / Math.max(1, cpuArea),
    fallback_ellipse_cpu: cpuRes.fallbackEllipse,
    fallback_ellipse_dml: dmlRes.fallbackEllipse,
    significant_secondary_cpu: cpuRes.significantSecondaryComponents,
    significant_secondary_dml: dmlRes.significantSecondaryComponents,
    sdf_max_abs_diff: sdfMaxAbsDiff,
    sdf_p99_abs_diff: q(sortedSdf, 0.99),
    sdf_mean_abs_diff: sdfSumDiff / mLen,
    sdf_sign_flip_rate: sdfSignFlips / mLen,
    band_pixel_count: bandProbDiffs.length,
    band_prob_max_abs_diff: sortedBandProb.length > 0 ? sortedBandProb[sortedBandProb.length - 1] : 0,
    band_prob_p95_abs_diff: q(sortedBandProb, 0.95),
    band_prob_mean_abs_diff:
      bandProbDiffs.length > 0 ? bandProbDiffs.reduce((s, v) => s + v, 0) / bandProbDiffs.length : 0,
    band_flip_rate: bandProbDiffs.length > 0 ? bandFlips / bandProbDiffs.length : 0,
    boundary_iou: bUni > 0 ? bInter / bUni : 1,
    boundary_sdf_p95_abs_diff: q(sortedBandSdf, 0.95),
    boundary_sdf_max_abs_diff: sortedBandSdf.length > 0 ? sortedBandSdf[sortedBandSdf.length - 1] : 0,
    far_field_mask_flips: farFieldMaskFlips,
    far_field_prob_violations: farFieldProbViolations,
  };
}

export function evaluateQualitySummary(m, profileName = 'complex_or_real') {
  const tol = QUALITY_TOLERANCES[profileName];
  if (!tol) {
    return { ok: false, failures: [fail('UNKNOWN_QUALITY_PROFILE', `unknown profile ${profileName}`)] };
  }
  const failures = [];
  if (!m || typeof m !== 'object') {
    return { ok: false, failures: [fail('MISSING_QUALITY_SUMMARY', 'quality summary required')] };
  }

  const requiredNums = [
    'mw',
    'mh',
    'prob_max_abs_diff',
    'prob_p99_abs_diff',
    'prob_mean_abs_diff',
    'prob_flip_rate',
    'confident_pixel_flips',
    'pre_morph_flip_rate',
    'cpu_area_fraction',
    'mask_iou',
    'area_rel_diff',
    'sdf_max_abs_diff',
    'sdf_p99_abs_diff',
    'sdf_mean_abs_diff',
    'sdf_sign_flip_rate',
    'band_prob_max_abs_diff',
    'band_prob_p95_abs_diff',
    'band_prob_mean_abs_diff',
    'band_flip_rate',
    'boundary_iou',
    'boundary_sdf_p95_abs_diff',
    'far_field_mask_flips',
    'far_field_prob_violations',
  ];
  for (const k of requiredNums) {
    if (!isFiniteNumber(m[k])) {
      failures.push(fail('MISSING_QUALITY_FIELD', `missing or non-finite required quality metric ${k}`));
    }
  }
  if (failures.length > 0) return { ok: false, failures };

  if (m.non_finite === true || m.out_of_range === true) {
    failures.push(fail('NON_FINITE_OUTPUT', 'non-finite or out-of-range [0,1] probability/SDF detected'));
  }

  // Stage 1: Probability map
  if (m.prob_max_abs_diff > tol.probMaxAbsDiff) {
    failures.push(fail('PROB_MAX_DIFF_EXCEEDED', `${m.prob_max_abs_diff} > ${tol.probMaxAbsDiff}`));
  }
  if (m.prob_p99_abs_diff > tol.probP99AbsDiff) {
    failures.push(fail('PROB_P99_DIFF_EXCEEDED', `${m.prob_p99_abs_diff} > ${tol.probP99AbsDiff}`));
  }
  if (m.prob_mean_abs_diff > tol.probMeanAbsDiff) {
    failures.push(fail('PROB_MEAN_DIFF_EXCEEDED', `${m.prob_mean_abs_diff} > ${tol.probMeanAbsDiff}`));
  }

  // Stage 2: Threshold flips
  if (m.prob_flip_rate > tol.probFlipRate) {
    failures.push(fail('PROB_FLIP_RATE_EXCEEDED', `${m.prob_flip_rate} > ${tol.probFlipRate}`));
  }
  if (m.confident_pixel_flips > 0) {
    failures.push(fail('CONFIDENT_PIXEL_FLIP', `${m.confident_pixel_flips} flips with |prob_cpu - 0.5| > 0.05`));
  }
  if (m.pre_morph_flip_rate > tol.preMorphFlipRate) {
    failures.push(fail('PRE_MORPH_FLIP_RATE_EXCEEDED', `${m.pre_morph_flip_rate} > ${tol.preMorphFlipRate}`));
  }

  // Stage 3: Final binary mask
  if (Boolean(m.fallback_ellipse_dml) !== Boolean(m.fallback_ellipse_cpu)) {
    failures.push(
      fail(
        'FALLBACK_ELLIPSE_DIVERGENCE',
        `ellipse fallback diverged: cpu=${m.fallback_ellipse_cpu}, dml=${m.fallback_ellipse_dml}`,
      ),
    );
  }
  if (
    isFiniteNumber(m.significant_secondary_cpu) &&
    isFiniteNumber(m.significant_secondary_dml) &&
    m.significant_secondary_cpu !== m.significant_secondary_dml
  ) {
    failures.push(
      fail(
        'COMPONENT_COUNT_DIVERGENCE',
        `significant secondary subjects diverged: cpu=${m.significant_secondary_cpu}, dml=${m.significant_secondary_dml}`,
      ),
    );
  }
  const isSmall = m.cpu_area_fraction < 0.02;
  const minIoU = isSmall ? tol.maskIoUSmall : tol.maskIoUStandard;
  const maxAreaRel = isSmall ? tol.areaRelDiffSmall : tol.areaRelDiffStandard;
  if (m.mask_iou < minIoU) {
    failures.push(fail('MASK_IOU_BELOW_FLOOR', `mask_iou ${m.mask_iou} < ${minIoU} (small=${isSmall})`));
  }
  if (m.area_rel_diff > maxAreaRel) {
    failures.push(fail('AREA_REL_DIFF_EXCEEDED', `area_rel_diff ${m.area_rel_diff} > ${maxAreaRel}`));
  }

  // Stage 4: Chamfer SDF
  const minSide = Math.min(m.mw, m.mh);
  const sdfMaxLim = tol.sdfMaxPx / minSide;
  const sdfP99Lim = tol.sdfP99Px / minSide;
  const sdfMeanLim = tol.sdfMeanPx / minSide;
  if (m.sdf_max_abs_diff > sdfMaxLim) {
    failures.push(fail('SDF_MAX_DIFF_EXCEEDED', `${m.sdf_max_abs_diff} > ${sdfMaxLim}`));
  }
  if (m.sdf_p99_abs_diff > sdfP99Lim) {
    failures.push(fail('SDF_P99_DIFF_EXCEEDED', `${m.sdf_p99_abs_diff} > ${sdfP99Lim}`));
  }
  if (m.sdf_mean_abs_diff > sdfMeanLim) {
    failures.push(fail('SDF_MEAN_DIFF_EXCEEDED', `${m.sdf_mean_abs_diff} > ${sdfMeanLim}`));
  }
  if (m.sdf_sign_flip_rate > tol.sdfSignFlipRate) {
    failures.push(fail('SDF_SIGN_FLIP_EXCEEDED', `${m.sdf_sign_flip_rate} > ${tol.sdfSignFlipRate}`));
  }

  // Stage 5: Hair / complex-edge band & far-field hard failure
  if (m.band_prob_max_abs_diff > tol.bandProbMaxAbsDiff) {
    failures.push(fail('HAIR_BAND_PROB_EXCEEDED', `band max ${m.band_prob_max_abs_diff} > ${tol.bandProbMaxAbsDiff}`));
  }
  if (m.band_prob_p95_abs_diff > tol.bandProbP95AbsDiff) {
    failures.push(fail('HAIR_BAND_PROB_EXCEEDED', `band p95 ${m.band_prob_p95_abs_diff} > ${tol.bandProbP95AbsDiff}`));
  }
  if (m.band_prob_mean_abs_diff > tol.bandProbMeanAbsDiff) {
    failures.push(fail('HAIR_BAND_PROB_EXCEEDED', `band mean ${m.band_prob_mean_abs_diff} > ${tol.bandProbMeanAbsDiff}`));
  }
  if (m.band_flip_rate > tol.bandFlipRate) {
    failures.push(fail('HAIR_BAND_FLIP_EXCEEDED', `band flip rate ${m.band_flip_rate} > ${tol.bandFlipRate}`));
  }
  if (m.boundary_iou < tol.boundaryIoU) {
    failures.push(fail('BOUNDARY_IOU_BELOW_FLOOR', `boundary_iou ${m.boundary_iou} < ${tol.boundaryIoU}`));
  }
  if (m.boundary_sdf_p95_abs_diff > tol.boundarySdfP95Px / minSide) {
    failures.push(
      fail(
        'BOUNDARY_SDF_EXCEEDED',
        `boundary sdf p95 ${m.boundary_sdf_p95_abs_diff} > ${tol.boundarySdfP95Px / minSide}`,
      ),
    );
  }
  if (m.far_field_mask_flips > 0 || m.far_field_prob_violations > 0) {
    failures.push(
      fail(
        'FAR_FIELD_HARD_FAILURE',
        `far_field_mask_flips=${m.far_field_mask_flips}, far_field_prob_violations=${m.far_field_prob_violations}`,
      ),
    );
  }

  return { ok: failures.length === 0, failures };
}

// ---------------------------------------------------------------------------
// 10. Privacy & Sanitization Negative-Control Scanner
// ---------------------------------------------------------------------------

const PROXY_PORT_RE = new RegExp(`127\\.0\\.0\\.1:(?:${['17890', '7890', '10809'].join('|')})\\b`);

const PRIVACY_KEY_RE =
  /^(?:gps_lat|gps_lon|latitude|longitude|camera_serial|lens_serial|serial_number|exif_raw|owner|person_name|subject_name|real_name|user_home|machine_name|hostname)$/i;

const POINTER_KEY_RE = /^(?:raw_path|photo_path|source_path|file_path|input_path|image_path|orig_filename)$/i;
const ANON_ID_RE = /^(?:anon|synth)_[a-z0-9_-]{2,64}$/i;

const PRIVACY_VALUE_RULES = [
  {
    code: 'PRIVACY_LOCAL_PATH',
    re: /(?:\b[A-Za-z]:[\\/]+[^\s"'<>]+|\\\\[A-Za-z0-9._-]+[\\/][A-Za-z0-9._-]+|\/(?:Users|home)\/[A-Za-z0-9._-]+|file:\/\/\/)/i,
  },
  {
    code: 'PRIVACY_HOSTNAME',
    re: /\b(?:DESKTOP|LAPTOP|WIN)-[A-Z0-9]{5,}\b|\b(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}\b/i,
  },
  {
    code: 'PRIVACY_RAW_FILENAME',
    re: /\b(?:DSC|IMG|_MG|P10|DSCF|R00)[0-9_]{3,}\.[A-Za-z0-9]{2,5}\b|\.[ ]?(?:arw|cr2|cr3|nef|raf|dng|orf|rw2|pef|srw)\b/i,
  },
  {
    code: 'PRIVACY_EXIF_OR_GPS',
    re: /\b(?:GPSLatitude|GPSLongitude|BodySerialNumber|LensSerialNumber|SerialNumber\s*[:=])\b/i,
  },
  {
    code: 'PRIVACY_IMAGE_BLOB',
    re: /data:image\/[a-z0-9+.-]+;base64,|[A-Za-z0-9+/]{512,}={0,2}/i,
  },
  {
    code: 'PRIVACY_SECRET_OR_EMAIL',
    re: /\b(?:ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16}|sk-[A-Za-z0-9]{24,})\b|-----BEGIN [A-Z ]*PRIVATE KEY-----|\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b/,
  },
  {
    code: 'PRIVACY_PROXY_OR_LOCAL_CONFIG',
    re: new RegExp(`AGENTS\\.local\\.md|${PROXY_PORT_RE.source}`, 'i'),
  },
];

export function scanPrivacyLeaks(payload) {
  const failures = [];
  const seen = new Set();

  function walk(node, path) {
    if (node === null || node === undefined) return;
    if (typeof node === 'string') {
      for (const rule of PRIVACY_VALUE_RULES) {
        if (rule.re.test(node)) {
          failures.push(fail(rule.code, `matched ${rule.code} at ${path}`));
        }
      }
      return;
    }
    if (typeof node !== 'object') return;
    if (seen.has(node)) return;
    seen.add(node);

    if (Array.isArray(node)) {
      for (let i = 0; i < node.length; i += 1) {
        walk(node[i], `${path}[${i}]`);
      }
      return;
    }

    for (const [k, v] of Object.entries(node)) {
      const childPath = path ? `${path}.${k}` : k;
      if (PRIVACY_KEY_RE.test(k)) {
        failures.push(fail('PRIVACY_EXIF_OR_GPS', `forbidden metadata key ${childPath}`));
      }
      if (POINTER_KEY_RE.test(k)) {
        if (typeof v !== 'string' || !ANON_ID_RE.test(v)) {
          failures.push(
            fail(
              'PRIVACY_FORBIDDEN_POINTER_FIELD',
              `pointer field ${childPath} must be an opaque anon_*/synth_* ID`,
            ),
          );
        }
      }
      walk(v, childPath);
    }
  }

  walk(payload, '$');
  return { ok: failures.length === 0, failures };
}
