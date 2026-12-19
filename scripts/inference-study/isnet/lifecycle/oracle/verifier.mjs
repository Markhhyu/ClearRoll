// Independent pre-registered oracle & verifier for CR-65F-DML-AB-80D7.
// Pure Node.js built-ins only; zero compilation, GPU, model, or harness dependencies.

import { createHash } from 'node:crypto';

export const TASK_ID = 'CR-65F-DML-AB-80D7';
export const BASELINE_COMMIT = 'd109058bbf72c97c4bca133df71a0d79977114a3';
export const HORIZONS = Object.freeze([1, 2, 4, 8]);

export const PINNED_RUNTIME = Object.freeze({
  ortVersion: '1.24.4',
  ortApiVersion: 24,
  ortDllSha256: 'e7eedec6a6f26dc39dc948276a75ef6d2bee3fff944d874ceed0bbd3b97bff40',
  dmlVersion: '1.15.4',
  dmlDllSha256: '9c9e6d822561c6c41b90e6994b3e8857cf1d66dbfb1e0c4c799c7c89b4e92da1',
  isnetFp32Bytes: 178648008,
  defaultOptLevel: 'ORT_ENABLE_BASIC',
  defaultInterOpThreads: 1,
  defaultOmpThreads: 4,
  defaultIdleTimeoutSecs: 90,
});

export const BOOTSTRAP_CONFIG = Object.freeze({
  primarySeed: 650807,
  independentSeed: 65087,
  replicates: 10000,
  alpha: 0.05,
});

export const OVERHEAD_BUDGETS = Object.freeze({
  minPollIntervalMs: 100,
  maxTelemetrySystemCpuPct: 2.0,
  maxTelemetryArmCpuPct: 5.0,
  maxMedianRelPct: 3.0,
  maxMedianAbsMs: 15.0,
  hardMedianRelPctForLongBaseline: 5.0,
  longBaselineFloorMs: 500.0,
  maxP95RelPct: 5.0,
  maxP95AbsMs: 30.0,
  maxAsymmetryPct: 2.0,
  maxAsymmetryMs: 10.0,
  minOverheadPairs: 4,
});

export const STOP_RULES = Object.freeze({
  maxProcessOuterMs: 240000,
  maxHostWsMiB: 6144,
  maxLayerWallMs: 3600000,
  externalCpuInterferencePct: 40.0,
  maxRestartsForInterference: 1,
  maxCancelAckMs: 5000,
});

export const MEMORY_BUDGETS = Object.freeze({
  maxHostWsMiB: 6144,
  maxCombinedDedicatedVramMiB: 6144,
  maxAdapterVramFraction: 0.85,
  minFreeVramMiB: 1024,
  maxIsnetResidentFootprintMiB: 2048,
  maxPeakSharedGpuMiB: 2048,
  maxSharedSpillDeltaMiB: 512,
  maxWarmVramDriftMiB: 64,
  maxWarmWsDriftMiB: 64,
  maxPostUnloadVramResidualMiB: 128,
  minMultiRounds: 3,
  maxMultiRoundVramRatchetMiB: 64,
  maxMultiRoundPeakDriftMiB: 64,
  maxMultiRoundWsRatchetMiB: 64,
});

export const VULKAN_INTERFERENCE_BUDGETS = Object.freeze({
  minCycles: 3,
  maxMedianRelPct: 10.0,
  maxMedianAbsMs: 30.0,
  hardMedianRelPct: 15.0,
  maxP95RelPct: 15.0,
  maxP95AbsMs: 50.0,
  hardP95RelPct: 25.0,
  maxWorstRelPct: 30.0,
  maxWorstAbsMs: 150.0,
  hardWorstRelPct: 50.0,
});

export const LIFECYCLE_BUDGETS = Object.freeze({
  maxIdleGraceSecs: 5.0,
  maxShortArmBracketGapMs: 5000.0,
  minWarmPrepareDropRatio: 0.1,
  warmPrepareAbsFloorMs: 50.0,
  dmlMinStallMs: 250.0,
  stallMultiplier: 2.0,
  ledgerComponentSlackMs: 1.0,
  ledgerMaxUnaccountedAbsMs: 500.0,
  ledgerMaxUnaccountedFrac: 0.15,
});

export const STEP_C_THRESHOLDS = Object.freeze({
  minConfirmatoryPairs: 8,
  minExploratoryPairs: 4,
  firstImageMaxRelUpperPct: 5.0,
  firstImageMaxAbsUpperMs: 50.0,
  firstImageMaxP95AbsDeltaMs: 50.0,
  maxBreakEvenHorizonForWorthC: 2,
  maxBreakEvenHorizonHardCutoff: 4,
  multiImageMinGainUpperPct: -5.0,
  horizon4MinAbsSavingsMs: 500.0,
  multiImageP95UpperPct: 0.0,
  multiImageP95UpperAbsMs: 0.0,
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
    farFieldBandPx: 6.0,
    farFieldConfidentProbTol: 0.02,
  }),
});

export const SAME_BACKEND_TOLERANCES = Object.freeze({
  probMaxAbsDiff: 1.0e-4,
  probMeanAbsDiff: 1.0e-5,
  probFlipRate: 1.0e-5,
  maskIoU: 0.999,
  sdfMaxPx: 0.5,
  crossInputBleedProbTol: 1.0e-3,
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

export function sha256Bytes(arr) {
  const u8 = arr instanceof Uint8Array ? arr : Uint8Array.from(arr);
  return createHash('sha256').update(u8).digest('hex');
}

// ---------------------------------------------------------------------------
// 0. Frozen #357 Three-Way State Classifier (Exact Port of state/tools/group.py)
// ---------------------------------------------------------------------------

const STATE357_NORMAL_MIN = 100.0;
const STATE357_ABNORMAL_MAX = 85.0;
const STATE357_MIN_VALID = 5;
const STATE357_MIN_SPAN_MS = 2000.0;
const STATE357_MAX_CONSEC_MISSING = 2;
const STATE357_MAX_GAP_MS = 2000.0;
const STATE357_MIN_ABNORMAL_TAIL = 4;
const STATE357_MIN_ABNORMAL_SPAN_MS = 1500.0;

function median3(a, b, c) {
  let x = a;
  let y = b;
  let z = c;
  if (x > y) [x, y] = [y, x];
  if (y > z) [y, z] = [z, y];
  if (x > y) [x, y] = [y, x];
  return y;
}

function despike3(values) {
  const m = values.length;
  const out = new Array(m);
  out[0] = median3(values[0], values[1], values[2]);
  for (let i = 1; i < m - 1; i += 1) {
    out[i] = median3(values[i - 1], values[i], values[i + 1]);
  }
  out[m - 1] = median3(values[m - 3], values[m - 2], values[m - 1]);
  return out;
}

export function classifyState357(samples) {
  if (!Array.isArray(samples) || samples.length === 0) return 'uncertain';
  const valid = [];
  let prevT = null;
  let missingRun = 0;
  let longestMissingRun = 0;

  for (const row of samples) {
    if (!Array.isArray(row) || row.length !== 2) return 'uncertain';
    const [rawT, rawV] = row;
    if (!isFiniteNumber(rawT) || rawT < 0) return 'uncertain';
    if (prevT !== null && rawT <= prevT) return 'uncertain';
    prevT = rawT;

    if (rawV === null) {
      missingRun += 1;
      if (missingRun > longestMissingRun) longestMissingRun = missingRun;
      continue;
    }
    if (!isFiniteNumber(rawV) || rawV < 0) return 'uncertain';
    missingRun = 0;
    valid.push([rawT, rawV]);
  }

  const total = samples.length;
  const count = valid.length;
  if (count < STATE357_MIN_VALID) return 'uncertain';
  if (longestMissingRun > STATE357_MAX_CONSEC_MISSING) return 'uncertain';
  if (4 * count < 3 * total) return 'uncertain'; // exact 3/4 ratio
  if (valid[count - 1][0] - valid[0][0] < STATE357_MIN_SPAN_MS) return 'uncertain';
  for (let i = 1; i < count; i += 1) {
    if (valid[i][0] - valid[i - 1][0] > STATE357_MAX_GAP_MS) return 'uncertain';
  }

  const values = valid.map((p) => p[1]);
  const smoothed = despike3(values);

  if (smoothed.every((v) => v >= STATE357_NORMAL_MIN)) {
    const below = values.filter((v) => v < STATE357_NORMAL_MIN).length;
    if (5 * below <= count) return 'normal'; // exact 1/5 ratio
  }

  let start = count;
  while (start > 0 && smoothed[start - 1] <= STATE357_ABNORMAL_MAX) {
    start -= 1;
  }
  const tailLen = count - start;
  if (
    tailLen >= STATE357_MIN_ABNORMAL_TAIL &&
    valid[count - 1][0] - valid[start][0] >= STATE357_MIN_ABNORMAL_SPAN_MS &&
    smoothed.slice(0, start).every((v) => v > STATE357_ABNORMAL_MAX)
  ) {
    const above = values.slice(start).filter((v) => v > STATE357_ABNORMAL_MAX).length;
    if (5 * above <= tailLen) return 'abnormal';
  }

  return 'uncertain';
}

// ---------------------------------------------------------------------------
// 1. Single-Variable A/B Contract, Isolation, Real Idle & 6.5B RAW Guard
// ---------------------------------------------------------------------------

export function validateStudyContractAndIsolation(contract) {
  const failures = [];
  if (!contract || typeof contract !== 'object') {
    return { ok: false, failures: [fail('MISSING_STUDY_CONTRACT', 'study contract object required')] };
  }

  if (contract.launch_c === true || contract.launch_7a === true) {
    failures.push(fail('UNAUTHORIZED_STEP_LAUNCH', 'this study only evaluates A/B; launching C or 7A is forbidden'));
  }

  const a = contract.arm_a;
  const b = contract.arm_b;
  if (!a || !b || typeof a !== 'object' || typeof b !== 'object') {
    return { ok: false, failures: [...failures, fail('MISSING_ARM_CONTRACT', 'both arm_a and arm_b required')] };
  }

  // Same production host binary, resources, model, and DLLs between A and B.
  for (const field of ['host_sha256', 'resources_sha256', 'model_sha256', 'ort_dll_sha256', 'dml_dll_sha256']) {
    const va = String(a[field] ?? '').toLowerCase();
    const vb = String(b[field] ?? '').toLowerCase();
    if (!SHA256_RE.test(va) || !SHA256_RE.test(vb) || va !== vb) {
      failures.push(fail('HOST_BINARY_OR_RESOURCE_MISMATCH', `A and B must share identical valid ${field}`));
    }
  }

  // Exact single-variable treatment: CLEARROLL_AI_KEEP_SEGMENTER=1 child-only in B, absent in A.
  if (a.keep_segmenter_env === '1' || a.keep_segmenter_env === 1 || a.keep_segmenter_env === true) {
    failures.push(fail('KEEP_SEGMENTER_LEAKED_TO_A', 'Arm A must run default release without CLEARROLL_AI_KEEP_SEGMENTER=1'));
  }
  if (b.keep_segmenter_env !== '1') {
    failures.push(
      fail(
        'KEEP_SEGMENTER_MISSING_IN_B',
        `Arm B must set child env CLEARROLL_AI_KEEP_SEGMENTER="1" (exact string), got ${JSON.stringify(b.keep_segmenter_env)}`,
      ),
    );
  }
  if (b.keep_segmenter_scope !== 'child_only' || contract.parent_or_system_keep_segmenter_set === true) {
    failures.push(
      fail(
        'KEEP_SEGMENTER_GLOBAL_ENV_POLLUTION',
        'CLEARROLL_AI_KEEP_SEGMENTER=1 must be scoped strictly to Arm B child process',
      ),
    );
  }

  // Real idle policy preserved on both A and B (never disabled with 0 or patched out).
  for (const [label, arm] of [
    ['A', a],
    ['B', b],
  ]) {
    if (
      !isFiniteNumber(arm.idle_timeout_secs) ||
      arm.idle_timeout_secs <= 0 ||
      arm.real_idle_preserved !== true
    ) {
      failures.push(
        fail(
          'IDLE_EVICTION_DISABLED',
          `Arm ${label} must preserve real idle eviction with finite idle_timeout_secs > 0`,
        ),
      );
    }
  }
  if (
    isFiniteNumber(a.idle_timeout_secs) &&
    isFiniteNumber(b.idle_timeout_secs) &&
    a.idle_timeout_secs !== b.idle_timeout_secs
  ) {
    failures.push(
      fail(
        'ENV_DRIFT_BETWEEN_A_AND_B',
        `idle_timeout_secs drifted between A (${a.idle_timeout_secs}) and B (${b.idle_timeout_secs})`,
      ),
    );
  }

  // No extra env drift between A and B; disk prediction cache must be off in both.
  for (const k of ['ep_request', 'opt_level', 'omp_threads', 'ort_threads', 'retouch_cache_dir_set']) {
    if (a[k] !== b[k]) {
      failures.push(fail('ENV_DRIFT_BETWEEN_A_AND_B', `parameter ${k} differs between A (${a[k]}) and B (${b[k]})`));
    }
  }
  if (a.retouch_cache_dir_set !== false || b.retouch_cache_dir_set !== false) {
    failures.push(fail('UNISOLATED_CACHE_ENV', 'CLEARROLL_RETOUCH_CACHE_DIR must be unset in both A and B'));
  }

  // 6.5B RAW-REOPEN guard: max 1 RAW open per host process (mandatory non-empty audit list).
  const processes = Array.isArray(contract.processes) ? contract.processes : [];
  if (processes.length === 0) {
    failures.push(fail('MISSING_PROCESS_AUDIT_LIST', 'contract.processes must list audited host processes for 6.5B RAW guard'));
  }
  for (let i = 0; i < processes.length; i += 1) {
    const p = processes[i];
    if (!Number.isInteger(p.raw_open_count) || p.raw_open_count < 0 || p.raw_open_count > 1) {
      failures.push(
        fail(
          'RAW_REOPEN_VIOLATION_65B',
          `process #${i + 1} violated 6.5B RAW-REOPEN guard: raw_open_count=${p.raw_open_count} (must be 0 or 1)`,
        ),
      );
    }
  }

  return { ok: failures.length === 0, failures };
}

// ---------------------------------------------------------------------------
// 2. Runtime Lock & Same-Device Attribution (Vulkan + DirectML LUID)
// ---------------------------------------------------------------------------

export function validateSameDeviceAndRuntime(arm) {
  const failures = [];
  if (!arm || typeof arm !== 'object') {
    return { ok: false, failures: [fail('MISSING_ARM_RECORD', 'arm record required')] };
  }

  const rt = arm.runtime;
  if (!rt || typeof rt !== 'object') {
    failures.push(fail('MISSING_RUNTIME_IDENTITY', 'runtime identity object required'));
  } else {
    if (rt.ort_version !== PINNED_RUNTIME.ortVersion) {
      failures.push(fail('ORT_VERSION_MISMATCH', `expected ${PINNED_RUNTIME.ortVersion}, got ${rt.ort_version}`));
    }
    if (rt.ort_api_version !== PINNED_RUNTIME.ortApiVersion) {
      failures.push(fail('ORT_API_VERSION_MISMATCH', `expected API 24, got ${rt.ort_api_version}`));
    }
    if (String(rt.ort_dll_sha256 ?? '').toLowerCase() !== PINNED_RUNTIME.ortDllSha256) {
      failures.push(fail('ORT_DLL_SHA_MISMATCH', 'onnxruntime.dll SHA-256 mismatch'));
    }
    if (rt.dml_version && rt.dml_version !== PINNED_RUNTIME.dmlVersion) {
      failures.push(fail('DML_VERSION_MISMATCH', `expected ${PINNED_RUNTIME.dmlVersion}, got ${rt.dml_version}`));
    }
    if (String(rt.dml_dll_sha256 ?? '').toLowerCase() !== PINNED_RUNTIME.dmlDllSha256) {
      failures.push(fail('DML_DLL_SHA_MISMATCH', 'DirectML.dll SHA-256 mismatch'));
    }
    const ortDir = normalizeDir(rt.ort_dll_dir ?? rt.ort_dll_path ?? '');
    const dmlDir = normalizeDir(rt.dml_dll_dir ?? rt.dml_dll_path ?? '');
    if (!ortDir || !dmlDir || ortDir !== dmlDir) {
      failures.push(fail('DLL_COLOCATION_MISMATCH', 'onnxruntime.dll and DirectML.dll must be colocated'));
    }
    if (isSystemLibraryDir(rt.ort_dll_path ?? '') || isSystemLibraryDir(rt.dml_dll_path ?? '')) {
      failures.push(fail('SYSTEM_DLL_FORBIDDEN', 'system directory DLL loading is forbidden'));
    }
    if (rt.module_table_verified !== true) {
      failures.push(fail('MODULE_TABLE_UNVERIFIED', 'loaded module table verification is mandatory'));
    }
    if (rt.model_bytes !== PINNED_RUNTIME.isnetFp32Bytes) {
      failures.push(fail('MODEL_SIZE_MISMATCH', `expected ${PINNED_RUNTIME.isnetFp32Bytes} bytes, got ${rt.model_bytes}`));
    }
    const obsSha = String(rt.model_sha256 ?? '').toLowerCase();
    const expSha = String(rt.expected_model_sha256 ?? '').toLowerCase();
    if (!SHA256_RE.test(obsSha) || !SHA256_RE.test(expSha) || obsSha !== expSha) {
      failures.push(fail('MODEL_SHA_MISMATCH', 'ISNet model SHA-256 missing or mismatched'));
    }
    if (rt.network_fetch_blocked !== true) {
      failures.push(fail('OFFLINE_GUARD_MISSING', 'offline/no-network guard must be confirmed'));
    }
    if (rt.opt_level !== PINNED_RUNTIME.defaultOptLevel) {
      failures.push(fail('OPT_LEVEL_DRIFT', `expected ${PINNED_RUNTIME.defaultOptLevel}, got ${rt.opt_level}`));
    }
    if (rt.inter_op_threads !== PINNED_RUNTIME.defaultInterOpThreads) {
      failures.push(fail('INTER_OP_DRIFT', `expected inter_op=1, got ${rt.inter_op_threads}`));
    }
    if (rt.dml_mem_pattern_disabled !== true || rt.dml_sequential_execution !== true) {
      failures.push(fail('DML_SESSION_OPTIONS_MISSING', 'DirectML requires DisableMemPattern + ORT_SEQUENTIAL'));
    }
  }

  // Host Vulkan native-vulkan verification & LUID equality.
  const vk = arm.vulkan;
  if (!vk || vk.api !== 'vulkan' || vk.render_core !== 'native-vulkan' || vk.available !== true || !vk.device_luid) {
    failures.push(fail('VULKAN_BACKEND_INVALID', 'production host must run native-vulkan with valid device_luid'));
  }

  const adapter = arm.dml_adapter;
  if (!adapter || typeof adapter !== 'object') {
    failures.push(fail('MISSING_ADAPTER_INFO', 'DirectML adapter readback required'));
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
        fail('WRONG_ADAPTER_CLASS', `expected ${arm.expected_adapter_class}, got ${adapter.adapter_class}`),
      );
    }
    if (vk && vk.device_luid && adapter.luid !== vk.device_luid) {
      failures.push(fail('VULKAN_DML_LUID_MISMATCH', `DML LUID ${adapter.luid} != Vulkan LUID ${vk.device_luid}`));
    }
    if (arm.peer_arm_adapter_luid && adapter.luid !== arm.peer_arm_adapter_luid) {
      failures.push(fail('ARM_AB_LUID_MISMATCH', `Arm LUID ${adapter.luid} != peer arm LUID ${arm.peer_arm_adapter_luid}`));
    }
  }

  // No silent CPU fallback across any measured call.
  if (arm.allow_cpu_fallback_in_perf_arm !== true) {
    if (arm.provider !== 'DirectML' || arm.fallback_occurred === true) {
      failures.push(fail('SILENT_FALLBACK_DETECTED', `expected DirectML without fallback, got ${arm.provider}`));
    }
    const status = String(arm.stderr_summary_flags ?? arm.session_status ?? '');
    if (/retrying on cpu|falling back|fallback/i.test(status)) {
      failures.push(fail('SILENT_FALLBACK_DETECTED', 'fallback marker detected in host status/log summary'));
    }
    const calls = Array.isArray(arm.calls) ? arm.calls : [];
    for (let i = 0; i < calls.length; i += 1) {
      if (calls[i].provider !== 'DirectML' || calls[i].fallback_occurred === true) {
        failures.push(fail('SILENT_FALLBACK_MID_SEQUENCE', `call #${i + 1} drifted to ${calls[i].provider}`));
      }
    }
  }

  // Same-process PID GPU counter attribution honesty guard.
  if (arm.claims_pid_counter_isolates_pure_dml === true) {
    failures.push(
      fail(
        'CONFLATED_HOST_GPU_COUNTER',
        'same-host per-PID GPU counters combine Vulkan and DirectML; cannot claim pure DML isolation without S1 staging',
      ),
    );
  }

  return { ok: failures.length === 0, failures };
}

// ---------------------------------------------------------------------------
// 3. Session Residency vs Cache Layer Separation (Real Multi-Input Runs)
// ---------------------------------------------------------------------------

export function validateSessionAndCacheLayers(arm) {
  const failures = [];
  if (!arm || typeof arm !== 'object') {
    return { ok: false, failures: [fail('MISSING_ARM_RECORD', 'arm record required')] };
  }

  const armKind = arm.arm; // 'A' (default release) or 'B' (keep resident)
  if (armKind !== 'A' && armKind !== 'B') {
    failures.push(fail('INVALID_ARM_KIND', `arm must be "A" or "B", got ${armKind}`));
  }

  // 6.5B RAW guard at arm level as well.
  if (!Number.isInteger(arm.raw_open_count) || arm.raw_open_count < 0 || arm.raw_open_count > 1) {
    failures.push(fail('RAW_REOPEN_VIOLATION_65B', `raw_open_count=${arm.raw_open_count} (must be 0 or 1)`));
  }

  // Same host process across all calls in the arm.
  if (Number(arm.host_restart_count ?? 0) !== 0 || !arm.host_pid) {
    failures.push(fail('HOST_RESTART_IN_SAME_HOST_ARM', 'multi-input arm must run inside a single host process'));
  }

  // Layer 2: Disk prediction cache disabled.
  if (arm.retouch_cache_dir_set === true) {
    failures.push(fail('UNISOLATED_CACHE_ENV', 'CLEARROLL_RETOUCH_CACHE_DIR must be unset'));
  }
  if (Number(arm.prediction_cache_hits ?? 0) !== 0) {
    failures.push(fail('PREDICTION_CACHE_HIT', `prediction_cache_hits=${arm.prediction_cache_hits} (must be 0)`));
  }

  // Layer 3: Host g_mask_cache bypassed / zero hits; every call runs real OrtApi::Run.
  if (Number(arm.mask_cache_hits ?? 0) !== 0) {
    failures.push(fail('MASK_CACHE_HIT', `mask_cache_hits=${arm.mask_cache_hits} (must be 0)`));
  }

  const calls = Array.isArray(arm.calls) ? arm.calls : [];
  const expectedN = Number(arm.expected_calls ?? calls.length);
  if (expectedN <= 0 || calls.length !== expectedN) {
    failures.push(fail('CALL_COUNT_MISMATCH', `expected ${expectedN} calls, observed ${calls.length}`));
  }
  if (Number(arm.total_ort_run_delta ?? -1) !== expectedN) {
    failures.push(fail('ORT_RUN_COUNT_MISMATCH', `total_ort_run_delta=${arm.total_ort_run_delta} != ${expectedN}`));
  }
  if (Number(arm.provider_log_count ?? -1) !== expectedN) {
    failures.push(
      fail(
        'HOST_MASK_CACHE_HIT_DETECTED',
        `provider_log_count=${arm.provider_log_count} != ${expectedN}; silent g_mask_cache hit suspected`,
      ),
    );
  }

  const distinctInputs = new Set();
  const inputByProbHash = new Map();
  for (let i = 0; i < calls.length; i += 1) {
    const c = calls[i];
    if (c.ort_run_delta !== 1) {
      failures.push(fail('ORT_RUN_COUNT_MISMATCH', `call #${i + 1} ort_run_delta=${c.ort_run_delta} (expected 1)`));
    }
    if (!SHA256_RE.test(String(c.prob_sha256 ?? '')) || !SHA256_RE.test(String(c.sdf_sha256 ?? ''))) {
      failures.push(fail('MISSING_OUTPUT_DIGEST', `call #${i + 1} missing prob_sha256 or sdf_sha256`));
    } else if (c.input_id) {
      distinctInputs.add(c.input_id);
      const prev = inputByProbHash.get(c.prob_sha256);
      if (prev && prev !== c.input_id) {
        failures.push(
          fail(
            'STALE_OUTPUT_ACROSS_DISTINCT_INPUTS',
            `distinct inputs ${prev} and ${c.input_id} returned identical prob_sha256`,
          ),
        );
      }
      inputByProbHash.set(c.prob_sha256, c.input_id);
    }
    if (c.host_pid && arm.host_pid && c.host_pid !== arm.host_pid) {
      failures.push(fail('HOST_RESTART_IN_SAME_HOST_ARM', `call #${i + 1} host_pid changed`));
    }
  }
  if (expectedN >= 2 && distinctInputs.size < 2) {
    failures.push(fail('INSUFFICIENT_INPUT_DIVERSITY', 'multi-call arm must use at least 2 distinct anonymous inputs'));
  }

  // Layer 1: ORT AiRuntime session residency behavior must match Arm A vs Arm B.
  if (armKind === 'A') {
    if (Number(arm.session_create_count ?? -1) !== expectedN) {
      failures.push(
        fail(
          'A_DEFAULT_RELEASE_NOT_OBSERVED',
          `Arm A expected session_create_count=${expectedN}, got ${arm.session_create_count}`,
        ),
      );
    }
    for (let i = 0; i < calls.length; i += 1) {
      const c = calls[i];
      if (c.session_unloaded_after_call !== true || c.ai_status_loaded_after_call !== false) {
        failures.push(fail('A_DEFAULT_RELEASE_NOT_OBSERVED', `Arm A call #${i + 1} did not unload session`));
      }
      if (!isFiniteNumber(c.release_ms) || c.release_ms <= 0) {
        failures.push(fail('A_DEFAULT_RELEASE_NOT_OBSERVED', `Arm A call #${i + 1} release_ms=${c.release_ms} <= 0`));
      }
    }
  } else if (armKind === 'B') {
    if (Number(arm.session_create_count ?? -1) !== 1) {
      failures.push(
        fail(
          'B_RESIDENT_SESSION_NOT_REUSED',
          `Arm B expected session_create_count=1 during active burst, got ${arm.session_create_count}`,
        ),
      );
    }
    const coldPrepare = calls.length > 0 ? calls[0].prepare_ms : NaN;
    for (let i = 0; i < calls.length; i += 1) {
      const c = calls[i];
      if (c.session_unloaded_after_call !== false || c.ai_status_loaded_after_call !== true) {
        failures.push(fail('B_RESIDENT_SESSION_NOT_REUSED', `Arm B call #${i + 1} lost session residency during burst`));
      }
      if (i >= 1) {
        if (c.session_reused !== true) {
          failures.push(fail('B_RESIDENT_SESSION_NOT_REUSED', `Arm B call #${i + 1} did not report session_reused=true`));
        }
        if (isFiniteNumber(coldPrepare) && coldPrepare > 0 && isFiniteNumber(c.prepare_ms)) {
          const limit = Math.max(LIFECYCLE_BUDGETS.warmPrepareAbsFloorMs, coldPrepare * LIFECYCLE_BUDGETS.minWarmPrepareDropRatio);
          if (c.prepare_ms > limit) {
            failures.push(
              fail(
                'B_WARM_PREPARE_NOT_REDUCED',
                `Arm B call #${i + 1} prepare_ms=${c.prepare_ms} exceeds warm ceiling ${limit.toFixed(1)} ms`,
              ),
            );
          }
        }
      }
    }
  }

  return { ok: failures.length === 0, failures };
}

// ---------------------------------------------------------------------------
// 4. Measurement Overhead Control (测开销不拖时)
// ---------------------------------------------------------------------------

export function validateMeasurementOverhead(report) {
  const failures = [];
  if (!report || typeof report !== 'object') {
    return { ok: false, failures: [fail('MISSING_OVERHEAD_REPORT', 'measurement overhead report required')] };
  }

  if (
    report.ort_profiling_enabled === true ||
    report.sync_subprocess_in_rpc === true ||
    report.disk_dump_in_rpc === true
  ) {
    failures.push(
      fail(
        'HEAVY_INSTRUMENTATION_IN_TIMED_PATH',
        'uninstrumented A/B timing must not enable ORT profiling, sync subprocesses, or disk dumps inside RPC window',
      ),
    );
  }
  if (report.diagnostic_mixed_into_timing === true) {
    failures.push(fail('DIAGNOSTIC_MIXED_INTO_TIMING', 'diagnostic/profiling/fault runs must be isolated from main timing'));
  }

  if (
    !isFiniteNumber(report.telemetry_poll_interval_ms) ||
    report.telemetry_poll_interval_ms < OVERHEAD_BUDGETS.minPollIntervalMs
  ) {
    failures.push(
      fail(
        'TELEMETRY_POLLING_TOO_AGGRESSIVE',
        `telemetry_poll_interval_ms=${report.telemetry_poll_interval_ms} < ${OVERHEAD_BUDGETS.minPollIntervalMs}`,
      ),
    );
  }
  if (
    !isFiniteNumber(report.telemetry_system_cpu_pct) ||
    report.telemetry_system_cpu_pct > OVERHEAD_BUDGETS.maxTelemetrySystemCpuPct ||
    !isFiniteNumber(report.telemetry_arm_cpu_pct) ||
    report.telemetry_arm_cpu_pct > OVERHEAD_BUDGETS.maxTelemetryArmCpuPct
  ) {
    failures.push(
      fail(
        'TELEMETRY_POLLING_TOO_AGGRESSIVE',
        `telemetry CPU (${report.telemetry_system_cpu_pct}% sys / ${report.telemetry_arm_cpu_pct}% arm) exceeds budget`,
      ),
    );
  }

  const checkArm = (label, armData) => {
    if (!armData || typeof armData !== 'object') {
      failures.push(fail('MISSING_OVERHEAD_ARM', `missing observed-vs-clean overhead data for ${label}`));
      return null;
    }
    if (Number(armData.pairs ?? 0) < OVERHEAD_BUDGETS.minOverheadPairs) {
      failures.push(
        fail('INSUFFICIENT_OVERHEAD_PAIRS', `${label} overhead check has ${armData.pairs} pairs (< ${OVERHEAD_BUDGETS.minOverheadPairs})`),
      );
    }
    const { clean_median_ms, observed_median_ms, clean_p95_ms, observed_p95_ms } = armData;
    if (
      !isFiniteNumber(clean_median_ms) ||
      clean_median_ms <= 0 ||
      !isFiniteNumber(observed_median_ms) ||
      !isFiniteNumber(clean_p95_ms) ||
      clean_p95_ms <= 0 ||
      !isFiniteNumber(observed_p95_ms)
    ) {
      failures.push(fail('INVALID_OVERHEAD_METRICS', `${label} overhead metrics must be finite positive numbers`));
      return null;
    }
    const absMed = observed_median_ms - clean_median_ms;
    const relMed = (100 * absMed) / clean_median_ms;
    const hardHit =
      clean_median_ms >= OVERHEAD_BUDGETS.longBaselineFloorMs &&
      relMed > OVERHEAD_BUDGETS.hardMedianRelPctForLongBaseline;
    if (hardHit || (relMed > OVERHEAD_BUDGETS.maxMedianRelPct && absMed > OVERHEAD_BUDGETS.maxMedianAbsMs)) {
      failures.push(
        fail(
          'MEASUREMENT_OVERHEAD_EXCEEDED',
          `${label} median telemetry overhead +${relMed.toFixed(2)}% (+${absMed.toFixed(1)} ms) exceeds budget`,
        ),
      );
    }

    const absP95 = observed_p95_ms - clean_p95_ms;
    const relP95 = (100 * absP95) / clean_p95_ms;
    if (relP95 > OVERHEAD_BUDGETS.maxP95RelPct && absP95 > OVERHEAD_BUDGETS.maxP95AbsMs) {
      failures.push(
        fail(
          'MEASUREMENT_OVERHEAD_P95_EXCEEDED',
          `${label} P95 telemetry overhead +${relP95.toFixed(2)}% (+${absP95.toFixed(1)} ms) exceeds budget`,
        ),
      );
    }
    return { absMed, relMed, absP95, relP95 };
  };

  const ovA = checkArm('arm_a', report.arm_a);
  const ovB = checkArm('arm_b', report.arm_b);
  if (ovA && ovB) {
    const diffPct = Math.abs(ovB.relMed - ovA.relMed);
    const diffMs = Math.abs(ovB.absMed - ovA.absMed);
    if (diffPct > OVERHEAD_BUDGETS.maxAsymmetryPct && diffMs > OVERHEAD_BUDGETS.maxAsymmetryMs) {
      failures.push(
        fail(
          'ASYMMETRIC_MEASUREMENT_OVERHEAD',
          `telemetry overhead differs asymmetrically between A and B: Δ=${diffPct.toFixed(2)}% (${diffMs.toFixed(1)} ms)`,
        ),
      );
    }
  }

  return { ok: failures.length === 0, failures };
}

// ---------------------------------------------------------------------------
// 5. #359 Frozen Stop-Batch Rules (停批)
// ---------------------------------------------------------------------------

export function validateStopRules(meta) {
  const failures = [];
  if (!meta || typeof meta !== 'object') {
    return { ok: false, failures: [fail('MISSING_STOP_METADATA', 'stop-rule metadata required')] };
  }

  if (meta.ac_power === false) {
    failures.push(fail('STOP_BATCH_AC_POWER_LOST', 'AC power lost; batch must stop'));
  }
  if (meta.stop_file_triggered === true) {
    failures.push(fail('STOP_BATCH_EXTERNAL_STOP_FILE', 'STOP file triggered; batch halted'));
  }
  if (
    isFiniteNumber(meta.external_cpu_busy_delta_pct) &&
    meta.external_cpu_busy_delta_pct >= STOP_RULES.externalCpuInterferencePct
  ) {
    failures.push(
      fail(
        'STOP_BATCH_EXTERNAL_INTERFERENCE',
        `10-sample non-test CPU busy ${meta.external_cpu_busy_delta_pct}% >= ${STOP_RULES.externalCpuInterferencePct}%`,
      ),
    );
  }
  if (isFiniteNumber(meta.max_process_outer_ms) && meta.max_process_outer_ms > STOP_RULES.maxProcessOuterMs) {
    failures.push(fail('STOP_BATCH_PROCESS_TIMEOUT', `process exceeded ${STOP_RULES.maxProcessOuterMs} ms limit`));
  }
  if (isFiniteNumber(meta.max_host_ws_mib) && meta.max_host_ws_mib > STOP_RULES.maxHostWsMiB) {
    failures.push(fail('STOP_BATCH_HOST_WS_LIMIT', `working set ${meta.max_host_ws_mib} MiB > ${STOP_RULES.maxHostWsMiB}`));
  }
  if (isFiniteNumber(meta.layer_wall_ms) && meta.layer_wall_ms > STOP_RULES.maxLayerWallMs) {
    failures.push(fail('STOP_BATCH_LAYER_WALL_TIMEOUT', `layer wall ${meta.layer_wall_ms} ms > ${STOP_RULES.maxLayerWallMs}`));
  }

  const restarts = Number(meta.restart_count ?? 0);
  if (restarts > STOP_RULES.maxRestartsForInterference) {
    failures.push(fail('STOP_BATCH_EXCESS_RESTARTS', `restart_count=${restarts} > ${STOP_RULES.maxRestartsForInterference}`));
  }
  if (restarts > 0 && meta.restart_reason !== 'external_interference') {
    failures.push(fail('STOP_BATCH_ILLEGAL_RESTART_REASON', `restart only allowed for external_interference, got ${meta.restart_reason}`));
  }
  if (restarts > 0 && meta.aborted_batch_retained !== true) {
    failures.push(fail('STOP_BATCH_ABORTED_RECORD_DROPPED', 'original aborted batch must be retained when restarting'));
  }

  if (Number(meta.abnormal_exit_count ?? 0) > 0) {
    failures.push(fail('STOP_BATCH_ABNORMAL_EXIT', `abnormal_exit_count=${meta.abnormal_exit_count} (hard stop)`));
  }
  if (meta.device_lost_or_oom === true) {
    failures.push(fail('STOP_BATCH_DEVICE_LOST_OR_OOM', 'device lost or OOM observed (hard stop)'));
  }
  if (meta.raw_reopen_violation === true) {
    failures.push(fail('RAW_REOPEN_VIOLATION_65B', 'second RAW open detected (hard stop)'));
  }
  if (meta.survivor_speedup_reported === true) {
    failures.push(fail('SURVIVOR_BIAS_REPORTING_FORBIDDEN', 'cannot report speedup from survivors after hard stop'));
  }

  return { ok: failures.length === 0, failures };
}

// ---------------------------------------------------------------------------
// 6. Lifecycle State Machine Matrix (冷热回收重建切换取消失败)
// ---------------------------------------------------------------------------

export function validateLifecycleMatrix(matrix) {
  const failures = [];
  if (!matrix || typeof matrix !== 'object') {
    return { ok: false, failures: [fail('MISSING_LIFECYCLE_MATRIX', '6-state lifecycle matrix required')] };
  }

  // 1. Cold/Warm
  const cw = matrix.cold_warm;
  if (!cw || cw.arm_b_cold_create_ok !== true || cw.arm_b_warm_reuse_ok !== true || cw.arm_a_cold_every_call_ok !== true) {
    failures.push(fail('LIFECYCLE_COLD_WARM_FAILED', 'cold/warm session lifecycle check failed or incomplete'));
  }

  // 2. Real Idle Reclamation & Explicit ai_unload
  const idle = matrix.idle_reclamation;
  if (!idle || typeof idle !== 'object') {
    failures.push(fail('IDLE_EVICTION_FAILED', 'idle_reclamation record missing'));
  } else {
    if (!isFiniteNumber(idle.idle_timeout_secs) || idle.idle_timeout_secs <= 0) {
      failures.push(fail('IDLE_EVICTION_DISABLED', 'real idle test requires finite idle_timeout_secs > 0'));
    }
    if (idle.sub_second_rpc_polling_during_idle === true) {
      failures.push(
        fail(
          'IDLE_POLLING_SUPPRESSED_EVICTION',
          'sub-second RPC polling during idle wait blocks worker() 1s wait_for timeout and suppresses unload_idle()',
        ),
      );
    }
    if (idle.premature_eviction_before_timeout === true) {
      failures.push(fail('PREMATURE_IDLE_EVICTION', 'session evicted prematurely before idle_timeout_secs without memory pressure'));
    }
    if (idle.evicted_after_timeout !== true || idle.ai_status_loaded_after_idle !== false || idle.idle_unload_log_seen !== true) {
      failures.push(fail('IDLE_EVICTION_FAILED', 'session failed to auto-evict cleanly after idle_timeout_secs'));
    }
    if (
      isFiniteNumber(idle.idle_timeout_secs) &&
      isFiniteNumber(idle.observed_evict_elapsed_secs) &&
      idle.observed_evict_elapsed_secs > idle.idle_timeout_secs + LIFECYCLE_BUDGETS.maxIdleGraceSecs
    ) {
      failures.push(
        fail(
          'IDLE_EVICTION_FAILED',
          `eviction took ${idle.observed_evict_elapsed_secs}s (> timeout ${idle.idle_timeout_secs}s + ${LIFECYCLE_BUDGETS.maxIdleGraceSecs}s grace)`,
        ),
      );
    }
    if (
      !isFiniteNumber(idle.vram_residual_vs_s1_mib) ||
      idle.vram_residual_vs_s1_mib > MEMORY_BUDGETS.maxPostUnloadVramResidualMiB
    ) {
      failures.push(
        fail(
          'IDLE_VRAM_NOT_RECLAIMED',
          `post-idle VRAM residual vs S1 is ${idle.vram_residual_vs_s1_mib} MiB (> ${MEMORY_BUDGETS.maxPostUnloadVramResidualMiB})`,
        ),
      );
    }
    if (
      idle.explicit_ai_unload_unloaded_count !== 1 ||
      idle.explicit_ai_unload_loaded_after !== false ||
      !isFiniteNumber(idle.explicit_unload_vram_residual_vs_s1_mib) ||
      idle.explicit_unload_vram_residual_vs_s1_mib > MEMORY_BUDGETS.maxPostUnloadVramResidualMiB
    ) {
      failures.push(fail('EXPLICIT_UNLOAD_FAILED', 'explicit ai_unload RPC failed to unload or reclaim VRAM vs S1'));
    }
  }

  // 3. Post-Idle / Post-Unload Rebuild
  const reb = matrix.post_idle_rebuild;
  if (!reb || typeof reb !== 'object') {
    failures.push(fail('POST_IDLE_REBUILD_FAILED', 'post_idle_rebuild record missing'));
  } else {
    if (reb.rebuild_succeeded !== true || reb.ort_run_delta !== 1 || reb.re_resident_in_b !== true || reb.output_parity_ok !== true) {
      failures.push(fail('POST_IDLE_REBUILD_FAILED', 'post-idle DML session rebuild failed or drifted'));
    }
    if (reb.rebuilt_provider !== 'DirectML' || reb.fallback_occurred === true) {
      failures.push(
        fail(
          'POST_IDLE_REBUILD_SILENT_CPU_FALLBACK',
          `post-idle rebuild drifted to provider=${reb.rebuilt_provider}, fallback=${reb.fallback_occurred}`,
        ),
      );
    }
  }

  // 4. Model / EP Switch (DML -> CPU -> DML or Model Change)
  const sw = matrix.model_or_ep_switch;
  if (!sw || typeof sw !== 'object') {
    failures.push(fail('SWITCH_ROUNDTRIP_FAILED', 'model_or_ep_switch record missing'));
  } else {
    if (sw.old_session_released !== true) {
      failures.push(fail('SWITCH_SESSION_NOT_RESET', 'switching EP/model did not release previous resident session'));
    }
    if (sw.mask_cache_invalidated !== true || sw.stale_mask_served === true) {
      failures.push(fail('SWITCH_STALE_MASK_SERVED', 'switching EP/model failed to invalidate g_mask_cache or served stale mask'));
    }
    if (!isFiniteNumber(sw.post_switch_vram_residual_vs_s1_mib) || sw.post_switch_vram_residual_vs_s1_mib > MEMORY_BUDGETS.maxPostUnloadVramResidualMiB) {
      failures.push(fail('SWITCH_VRAM_LEAK', `post-switch VRAM residual ${sw.post_switch_vram_residual_vs_s1_mib} MiB > 128`));
    }
    if (sw.roundtrip_dml_cpu_dml_ok !== true || sw.roundtrip_parity_ok !== true) {
      failures.push(fail('SWITCH_ROUNDTRIP_FAILED', 'DML -> CPU -> DML switch round-trip failed parity'));
    }
  }

  // 5. Cancel (Host RPC Cancel + Process Cancel)
  const can = matrix.cancel;
  if (!can || typeof can !== 'object') {
    failures.push(fail('CANCEL_TIMEOUT', 'cancel lifecycle record missing'));
  } else {
    if (!isFiniteNumber(can.rpc_cancel_ack_ms) || can.rpc_cancel_ack_ms > STOP_RULES.maxCancelAckMs) {
      failures.push(fail('CANCEL_TIMEOUT', `rpc_cancel_ack_ms=${can.rpc_cancel_ack_ms} > ${STOP_RULES.maxCancelAckMs}`));
    }
    if (!isFiniteNumber(can.proc_cancel_ack_ms) || can.proc_cancel_ack_ms > STOP_RULES.maxCancelAckMs) {
      failures.push(fail('CANCEL_TIMEOUT', `proc_cancel_ack_ms=${can.proc_cancel_ack_ms} > ${STOP_RULES.maxCancelAckMs}`));
    }
    if (Number(can.orphan_processes ?? 1) !== 0) {
      failures.push(fail('ORPHAN_PROCESS_LEAK', `orphan_processes=${can.orphan_processes} (must be 0)`));
    }
    if (Number(can.corrupt_cache_files ?? 1) !== 0) {
      failures.push(fail('CORRUPT_CACHE_ON_CANCEL', `corrupt_cache_files=${can.corrupt_cache_files} (must be 0)`));
    }
    if (can.same_host_post_rpc_cancel_ok !== true || can.fresh_host_post_proc_cancel_ok !== true) {
      failures.push(fail('POST_CANCEL_SESSION_POISONED', 'subsequent clean request failed after cancellation'));
    }
  }

  // 6. Failure & Recovery Matrix
  const fl = matrix.failure_recovery;
  if (!fl || typeof fl !== 'object') {
    failures.push(fail('FAILURE_LEFT_POISONED_SESSION', 'failure_recovery record missing'));
  } else {
    if (
      fl.bad_model_rejected !== true ||
      fl.invalid_device_strict_rejected !== true ||
      fl.invalid_device_fallback_cpu_ok !== true ||
      fl.bad_input_rejected !== true ||
      fl.missing_dml_dll_rejected !== true
    ) {
      failures.push(fail('ERROR_SWALLOWED_AS_SUCCESS', 'one or more injected failure cases were swallowed or failed to report explicit error'));
    }
    if (fl.process_crashed === true) {
      failures.push(fail('FAILURE_PROCESS_CRASH', 'injected error caused crash or heap corruption'));
    }
    if (fl.post_failure_recovery_ok !== true || fl.leaked_session_after_failure === true) {
      failures.push(fail('FAILURE_LEFT_POISONED_SESSION', 'host failed to recover cleanly or leaked session after injected failure'));
    }
  }

  return { ok: failures.length === 0, failures };
}

// ---------------------------------------------------------------------------
// 7. Multi-Round Staged Memory & VRAM Peak / Drift / Budget (S0..S6)
// ---------------------------------------------------------------------------

export function validateStagedMemoryAndDrift(mem) {
  const failures = [];
  if (!mem || typeof mem !== 'object') {
    return { ok: false, failures: [fail('MISSING_MEMORY_RECORD', 'staged memory record required')] };
  }

  // Mandatory S1_post_source_pre_session baseline (fixes #359 Vulkan source confound).
  if (!isFiniteNumber(mem.s1_post_source_pre_session_vram_mib) || mem.s1_post_source_pre_session_vram_mib < 0) {
    failures.push(
      fail(
        'MISSING_POST_SOURCE_VRAM_BASELINE',
        'S1_post_source_pre_session VRAM baseline is mandatory to isolate DML from Vulkan subject-source prep',
      ),
    );
  }
  if (!isFiniteNumber(mem.adapter_dedicated_vram_mib) || mem.adapter_dedicated_vram_mib <= 0) {
    failures.push(fail('MISSING_ADAPTER_VRAM_CAPACITY', 'adapter_dedicated_vram_mib required for headroom budget'));
  }

  if (!isFiniteNumber(mem.peak_working_set_mib) || mem.peak_working_set_mib > MEMORY_BUDGETS.maxHostWsMiB) {
    failures.push(fail('HOST_WS_BUDGET_EXCEEDED', `peak_working_set_mib=${mem.peak_working_set_mib} > ${MEMORY_BUDGETS.maxHostWsMiB}`));
  }

  if (
    !isFiniteNumber(mem.peak_dedicated_vram_mib) ||
    mem.peak_dedicated_vram_mib > MEMORY_BUDGETS.maxCombinedDedicatedVramMiB
  ) {
    failures.push(
      fail(
        'COMBINED_VRAM_HARD_BUDGET_EXCEEDED',
        `peak_dedicated_vram_mib=${mem.peak_dedicated_vram_mib} > ${MEMORY_BUDGETS.maxCombinedDedicatedVramMiB}`,
      ),
    );
  }

  if (isFiniteNumber(mem.adapter_dedicated_vram_mib) && isFiniteNumber(mem.peak_dedicated_vram_mib)) {
    const capLim = mem.adapter_dedicated_vram_mib * MEMORY_BUDGETS.maxAdapterVramFraction;
    const minFree = isFiniteNumber(mem.min_free_vram_mib)
      ? mem.min_free_vram_mib
      : mem.adapter_dedicated_vram_mib - mem.peak_dedicated_vram_mib;
    if (mem.peak_dedicated_vram_mib > capLim || minFree < MEMORY_BUDGETS.minFreeVramMiB) {
      failures.push(
        fail(
          'VRAM_HEADROOM_EXCEEDED',
          `peak ${mem.peak_dedicated_vram_mib} MiB exceeds 85% (${capLim.toFixed(0)} MiB) or free ${minFree.toFixed(0)} MiB < ${MEMORY_BUDGETS.minFreeVramMiB} MiB`,
        ),
      );
    }
  }

  // ISNet FP32 resident footprint (S2 - S1).
  if (isFiniteNumber(mem.s2_post_first_infer_vram_mib) && isFiniteNumber(mem.s1_post_source_pre_session_vram_mib)) {
    const footprint = mem.s2_post_first_infer_vram_mib - mem.s1_post_source_pre_session_vram_mib;
    if (footprint > MEMORY_BUDGETS.maxIsnetResidentFootprintMiB) {
      failures.push(
        fail(
          'DML_RESIDENT_FOOTPRINT_EXCESSIVE',
          `ISNet resident VRAM delta S2-S1=${footprint.toFixed(1)} MiB > ${MEMORY_BUDGETS.maxIsnetResidentFootprintMiB} MiB`,
        ),
      );
    }
  }

  // Shared GPU memory spill guard.
  if (isFiniteNumber(mem.peak_shared_gpu_mib) && mem.peak_shared_gpu_mib > MEMORY_BUDGETS.maxPeakSharedGpuMiB) {
    failures.push(
      fail(
        'SHARED_GPU_SPILL_PRESSURE',
        `peak_shared_gpu_mib=${mem.peak_shared_gpu_mib} > ${MEMORY_BUDGETS.maxPeakSharedGpuMiB}`,
      ),
    );
  }
  if (
    isFiniteNumber(mem.shared_gpu_delta_b_minus_a_mib) &&
    mem.shared_gpu_delta_b_minus_a_mib > MEMORY_BUDGETS.maxSharedSpillDeltaMiB &&
    mem.vulkan_latency_degraded === true
  ) {
    failures.push(
      fail(
        'SHARED_GPU_SPILL_PRESSURE',
        `B shared GPU spill +${mem.shared_gpu_delta_b_minus_a_mib} MiB (> 512) with Vulkan degradation`,
      ),
    );
  }

  // Aligned per-call warm drift (S3_per_call_k, calls 3..N).
  const vramSeries = Array.isArray(mem.s3_per_call_vram_mib) ? mem.s3_per_call_vram_mib : [];
  const wsSeries = Array.isArray(mem.s3_per_call_ws_mib) ? mem.s3_per_call_ws_mib : [];
  if (vramSeries.length < 4 || wsSeries.length < 4) {
    failures.push(
      fail(
        'MISSING_PER_CALL_MEMORY_SERIES',
        `per-call aligned S3 VRAM/WS series require >= 4 calls, got ${vramSeries.length}/${wsSeries.length}`,
      ),
    );
  } else {
    const warmVramDrift = vramSeries[vramSeries.length - 1] - vramSeries[2];
    const warmWsDrift = wsSeries[wsSeries.length - 1] - wsSeries[2];
    if (!isFiniteNumber(warmVramDrift) || warmVramDrift > MEMORY_BUDGETS.maxWarmVramDriftMiB) {
      failures.push(fail('WARM_VRAM_LEAK', `warm VRAM drift (call N - call 3) = +${warmVramDrift} MiB > +64 MiB`));
    }
    if (!isFiniteNumber(warmWsDrift) || warmWsDrift > MEMORY_BUDGETS.maxWarmWsDriftMiB) {
      failures.push(fail('WARM_WS_LEAK', `warm WS drift (call N - call 3) = +${warmWsDrift} MiB > +64 MiB`));
    }
  }

  // Post-unload / post-idle residual vs S1 (S5 - S1).
  if (isFiniteNumber(mem.s5_post_unload_vram_mib) && isFiniteNumber(mem.s1_post_source_pre_session_vram_mib)) {
    const residual = mem.s5_post_unload_vram_mib - mem.s1_post_source_pre_session_vram_mib;
    if (residual > MEMORY_BUDGETS.maxPostUnloadVramResidualMiB) {
      failures.push(
        fail(
          'UNLOAD_VRAM_NOT_RECLAIMED',
          `post-unload/idle residual S5-S1=${residual.toFixed(1)} MiB > ${MEMORY_BUDGETS.maxPostUnloadVramResidualMiB} MiB`,
        ),
      );
    }
  } else {
    failures.push(fail('MISSING_POST_UNLOAD_VRAM', 's5_post_unload_vram_mib required'));
  }

  // Multi-round ratchet drift (S6, R >= 3 create->infer->evict cycles).
  const rounds = Array.isArray(mem.s6_multi_round) ? mem.s6_multi_round : [];
  if (rounds.length < MEMORY_BUDGETS.minMultiRounds) {
    failures.push(
      fail(
        'INSUFFICIENT_MEMORY_ROUNDS',
        `multi-round memory drift requires >= ${MEMORY_BUDGETS.minMultiRounds} rounds, got ${rounds.length}`,
      ),
    );
  } else {
    const r0 = rounds[0];
    const rLast = rounds[rounds.length - 1];
    const residualDrift = rLast.post_evict_vram_mib - r0.post_evict_vram_mib;
    const peakDrift = rLast.resident_vram_mib - r0.resident_vram_mib;
    const wsDrift = rLast.post_evict_ws_mib - r0.post_evict_ws_mib;
    if (!isFiniteNumber(residualDrift) || residualDrift > MEMORY_BUDGETS.maxMultiRoundVramRatchetMiB) {
      failures.push(
        fail(
          'MULTI_ROUND_VRAM_RATCHET_LEAK',
          `multi-round post-evict VRAM drift +${residualDrift} MiB > +${MEMORY_BUDGETS.maxMultiRoundVramRatchetMiB} MiB`,
        ),
      );
    }
    if (!isFiniteNumber(peakDrift) || peakDrift > MEMORY_BUDGETS.maxMultiRoundPeakDriftMiB) {
      failures.push(
        fail(
          'MULTI_ROUND_PEAK_DRIFT',
          `multi-round resident peak VRAM drift +${peakDrift} MiB > +${MEMORY_BUDGETS.maxMultiRoundPeakDriftMiB} MiB`,
        ),
      );
    }
    if (!isFiniteNumber(wsDrift) || wsDrift > MEMORY_BUDGETS.maxMultiRoundWsRatchetMiB) {
      failures.push(
        fail(
          'MULTI_ROUND_WS_RATCHET_LEAK',
          `multi-round WS drift +${wsDrift} MiB > +${MEMORY_BUDGETS.maxMultiRoundWsRatchetMiB} MiB`,
        ),
      );
    }
  }

  return { ok: failures.length === 0, failures };
}

// ---------------------------------------------------------------------------
// 8. Same-Process Vulkan Full-Res Preview & Export Interference (Overlap vs Serial)
// ---------------------------------------------------------------------------

// Exact port of #359 piecewise-linear minimum overlap floor over unknown shift in [0, slack].
export function computeOverlapFloorMs(frames, windows, slack) {
  if (!isFiniteNumber(slack) || slack < 0 || !Array.isArray(frames) || !Array.isArray(windows) || !frames.length || !windows.length) {
    throw new Error('invalid overlap inputs');
  }
  for (const spans of [frames, windows]) {
    let last = -1;
    for (const pair of spans) {
      if (!Array.isArray(pair) || pair.length !== 2) throw new Error('bad span');
      const [a, b] = pair;
      if (!isFiniteNumber(a) || !isFiniteNumber(b) || a < 0 || !(a < b) || last > a + 0.001001) {
        throw new Error('unsorted or invalid span');
      }
      last = b;
    }
  }
  const shrunken = windows.filter(([a, b]) => b - a > 0.002).map(([a, b]) => [a + 0.001, b - 0.001]);
  if (shrunken.length === 0) return 0;

  const shifts = new Set([0, slack]);
  for (const [fa, fb] of frames) {
    for (const [wa, wb] of shrunken) {
      for (const x of [fa, fb]) {
        for (const y of [wa, wb]) {
          const d = x - y;
          if (d > 0 && d < slack) shifts.add(d);
        }
      }
    }
  }
  let best = Infinity;
  for (const s of shifts) {
    let total = 0;
    for (const [fa, fb] of frames) {
      for (const [wa, wb] of shrunken) {
        const ov = Math.min(fb, wb + s) - Math.max(fa, wa + s);
        if (ov > 0) total += ov;
      }
    }
    if (total < best) best = total;
  }
  return best === Infinity ? 0 : best;
}

export function validateSameProcessVulkanInterference(report) {
  const failures = [];
  if (!report || typeof report !== 'object') {
    return { ok: false, failures: [fail('MISSING_VULKAN_REPORT', 'Vulkan interference report required')] };
  }

  if (!report.dml_adapter_luid || report.dml_adapter_luid !== report.vulkan_device_luid) {
    failures.push(fail('VULKAN_DML_LUID_MISMATCH', `DML LUID ${report.dml_adapter_luid} != Vulkan LUID ${report.vulkan_device_luid}`));
  }
  if (report.same_host_process !== true) {
    failures.push(fail('NOT_SAME_HOST_PROCESS', 'Vulkan interference must be evaluated inside the same production host process'));
  }
  if (report.vk_device_lost === true) failures.push(fail('VULKAN_DEVICE_LOST', 'VK_ERROR_DEVICE_LOST observed'));
  if (report.dml_device_removed === true) failures.push(fail('DML_DEVICE_REMOVED', 'DXGI/DML device removed observed'));
  if (report.vk_oom === true) failures.push(fail('VULKAN_OOM', 'VK_ERROR_OUT_OF_DEVICE_MEMORY observed'));
  if (report.unexpected_pressure_eviction === true) {
    failures.push(
      fail(
        'MEMORY_PRESSURE_EVICTION_DURING_VULKAN',
        'Arm B residency triggered host memory_pressure() eviction during full-res Vulkan workload',
      ),
    );
  }
  if (Number(report.cycles_completed ?? 0) < VULKAN_INTERFERENCE_BUDGETS.minCycles) {
    failures.push(
      fail('INSUFFICIENT_CONTENTION_CYCLES', `expected >= ${VULKAN_INTERFERENCE_BUDGETS.minCycles} cycles, got ${report.cycles_completed}`),
    );
  }

  // Explicit overlap vs serial_interleaved attribution.
  const mode = report.execution_mode;
  let computedOverlapFloorMs = 0;
  if (mode === 'overlap') {
    if (Array.isArray(report.vk_spans_ms) && Array.isArray(report.dml_spans_ms) && isFiniteNumber(report.clock_slack_ms)) {
      try {
        computedOverlapFloorMs = computeOverlapFloorMs(report.vk_spans_ms, report.dml_spans_ms, report.clock_slack_ms);
      } catch (e) {
        failures.push(fail('INVALID_OVERLAP_SPANS', e.message));
      }
    } else if (isFiniteNumber(report.overlap_floor_ms)) {
      computedOverlapFloorMs = report.overlap_floor_ms;
    }
    if (!(computedOverlapFloorMs > 0)) {
      failures.push(fail('CLAIMED_OVERLAP_ZERO_FLOOR', 'execution_mode="overlap" requires proven overlap_floor_ms > 0'));
    }
  } else if (mode === 'serial_interleaved') {
    if (report.ai_loaded_during_vulkan_b !== true || report.ai_loaded_during_vulkan_a !== false) {
      failures.push(
        fail(
          'SERIAL_RESIDENCY_STATE_MISMATCH',
          'serial_interleaved must prove DML remained loaded during Vulkan in B and unloaded in A',
        ),
      );
    }
    if (report.claims_concurrent_kernel_overlap === true) {
      failures.push(fail('CLAIMED_OVERLAP_ZERO_FLOOR', 'serial_interleaved must not claim concurrent kernel overlap'));
    }
  } else {
    failures.push(fail('INVALID_EXECUTION_MODE', `execution_mode must be "overlap" or "serial_interleaved", got ${mode}`));
  }

  const checkWorkload = (label, wl) => {
    if (!wl || typeof wl !== 'object') {
      failures.push(fail('MISSING_VULKAN_WORKLOAD', `missing required same-process workload: ${label}`));
      return;
    }
    if (wl.full_resolution !== true) {
      failures.push(fail('NON_FULL_RESOLUTION_VULKAN', `${label} must run at full resolution`));
    }
    if (label === 'full_preview' && wl.print_cached !== false) {
      failures.push(fail('VULKAN_CACHE_CONFOUND', 'full_preview must verify print_cached === false'));
    }
    if (
      wl.bit_exact_b_vs_a !== true ||
      !SHA256_RE.test(String(wl.arm_a_pixel_sha256 ?? '')) ||
      wl.arm_a_pixel_sha256 !== wl.arm_b_pixel_sha256 ||
      Number(wl.max_pixel_diff ?? 1) !== 0
    ) {
      failures.push(fail('VULKAN_PIXEL_DIVERGENCE', `${label} pixels differed between Arm A and Arm B`));
    }
    if (label === 'full_export' && wl.icc_matched !== true) {
      failures.push(fail('VULKAN_PIXEL_DIVERGENCE', 'full_export ICC profile mismatch between Arm A and Arm B'));
    }

    const checkMetric = (metricName, aVal, bVal, maxRel, maxAbs, hardRel, code) => {
      if (!isFiniteNumber(aVal) || aVal <= 0 || !isFiniteNumber(bVal) || bVal <= 0) {
        failures.push(fail('MISSING_VULKAN_TIMING', `${label}.${metricName} invalid timing`));
        return;
      }
      const absDelta = bVal - aVal;
      const relPct = (100 * absDelta) / aVal;
      if (relPct > hardRel || (relPct > maxRel && absDelta > maxAbs)) {
        failures.push(
          fail(
            code,
            `${label} ${metricName} regressed +${relPct.toFixed(1)}% (+${absDelta.toFixed(1)} ms)`,
          ),
        );
      }
    };

    checkMetric(
      'median',
      wl.arm_a_median_ms,
      wl.arm_b_median_ms,
      VULKAN_INTERFERENCE_BUDGETS.maxMedianRelPct,
      VULKAN_INTERFERENCE_BUDGETS.maxMedianAbsMs,
      VULKAN_INTERFERENCE_BUDGETS.hardMedianRelPct,
      'VULKAN_SAME_PROC_MEDIAN_REGRESSION',
    );
    checkMetric(
      'p95',
      wl.arm_a_p95_ms,
      wl.arm_b_p95_ms,
      VULKAN_INTERFERENCE_BUDGETS.maxP95RelPct,
      VULKAN_INTERFERENCE_BUDGETS.maxP95AbsMs,
      VULKAN_INTERFERENCE_BUDGETS.hardP95RelPct,
      'VULKAN_SAME_PROC_P95_REGRESSION',
    );
    checkMetric(
      'max',
      wl.arm_a_max_ms,
      wl.arm_b_max_ms,
      VULKAN_INTERFERENCE_BUDGETS.maxWorstRelPct,
      VULKAN_INTERFERENCE_BUDGETS.maxWorstAbsMs,
      VULKAN_INTERFERENCE_BUDGETS.hardWorstRelPct,
      'VULKAN_SAME_PROC_TAIL_SPIKE',
    );
  };

  checkWorkload('full_preview', report.full_preview);
  checkWorkload('full_export', report.full_export);

  return { ok: failures.length === 0, computedOverlapFloorMs, failures };
}

// ---------------------------------------------------------------------------
// 9. Total Accounting Ledger With Waits (含等待总账)
// ---------------------------------------------------------------------------

export function validateTotalAccountingLedger(ledger) {
  const failures = [];
  if (!ledger || typeof ledger !== 'object') {
    return { ok: false, failures: [fail('MISSING_TOTAL_LEDGER', 'total accounting ledger required')] };
  }

  const innerKeys = [
    'host_startup_and_open_ms',
    'subject_source_prep_ms',
    'cold_session_create_ms',
    'active_inference_sum_ms',
    'immediate_release_sum_ms',
    'vulkan_interleaved_ms',
    'deferred_idle_or_teardown_wait_ms',
  ];

  let innerSum = 0;
  for (const k of innerKeys) {
    const v = ledger[k] ?? 0;
    if (!isFiniteNumber(v) || v < 0) {
      failures.push(fail('INVALID_LEDGER_COMPONENT', `${k} must be finite >= 0, got ${ledger[k]}`));
    } else {
      innerSum += v;
    }
  }

  const outer = ledger.process_outer_ms;
  const postExit = ledger.post_exit_reclaim_wait_ms ?? 0;
  const cooldown = ledger.inter_arm_cooldown_wait_ms ?? 0;
  if (!isFiniteNumber(outer) || outer <= 0) {
    failures.push(fail('INVALID_LEDGER_COMPONENT', `process_outer_ms must be > 0, got ${outer}`));
  }
  if (!isFiniteNumber(postExit) || postExit < 0) {
    failures.push(fail('INVALID_LEDGER_COMPONENT', `post_exit_reclaim_wait_ms must be >= 0, got ${postExit}`));
  }
  if (!isFiniteNumber(cooldown) || cooldown < 0) {
    failures.push(fail('INVALID_LEDGER_COMPONENT', `inter_arm_cooldown_wait_ms must be >= 0, got ${cooldown}`));
  }

  let unaccounted = NaN;
  if (isFiniteNumber(outer) && outer > 0) {
    if (innerSum > outer + LIFECYCLE_BUDGETS.ledgerComponentSlackMs) {
      failures.push(
        fail(
          'LEDGER_COMPONENTS_EXCEED_OUTER',
          `ledger inner component sum (${innerSum.toFixed(1)} ms) > process_outer_ms (${outer.toFixed(1)} ms)`,
        ),
      );
    }
    unaccounted = outer - innerSum;
    const maxUnaccounted = Math.max(
      LIFECYCLE_BUDGETS.ledgerMaxUnaccountedAbsMs,
      outer * LIFECYCLE_BUDGETS.ledgerMaxUnaccountedFrac,
    );
    if (unaccounted > maxUnaccounted) {
      failures.push(
        fail(
          'LEDGER_UNACCOUNTED_WAIT_EXCESSIVE',
          `unaccounted overhead ${unaccounted.toFixed(1)} ms exceeds ${maxUnaccounted.toFixed(1)} ms`,
        ),
      );
    }
  }

  const expectedTotalWithWaits = isFiniteNumber(outer) && isFiniteNumber(postExit) ? outer + postExit : NaN;
  if (
    isFiniteNumber(ledger.total_with_waits_ms) &&
    isFiniteNumber(expectedTotalWithWaits) &&
    Math.abs(ledger.total_with_waits_ms - expectedTotalWithWaits) > LIFECYCLE_BUDGETS.ledgerComponentSlackMs
  ) {
    failures.push(
      fail(
        'LEDGER_TOTAL_MISMATCH',
        `total_with_waits_ms (${ledger.total_with_waits_ms}) != process_outer_ms + post_exit_reclaim_wait_ms (${expectedTotalWithWaits})`,
      ),
    );
  }

  return {
    ok: failures.length === 0,
    inner_component_sum_ms: innerSum,
    unaccounted_overhead_ms: unaccounted,
    total_with_waits_ms: expectedTotalWithWaits,
    failures,
  };
}

// ---------------------------------------------------------------------------
// 10. Quantiles, Dual-Seed Order-Stratified Bootstrap, Horizons (1/2/4/8) & Break-Even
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
  const seed = options.seed ?? BOOTSTRAP_CONFIG.independentSeed;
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
    for (let i = 0; i < nAb; i += 1) sample[i] = abValues[Math.floor(rng() * nAb)];
    for (let j = 0; j < nBa; j += 1) sample[nAb + j] = baValues[Math.floor(rng() * nBa)];
    boot[r] = median(sample);
  }
  return {
    pointMedian,
    abMedian,
    baMedian,
    ciLow: linearPercentile(boot, alpha / 2),
    ciHigh: linearPercentile(boot, 1 - alpha / 2),
  };
}

export function dualSeedBootstrapCI(abValues, baValues, replicates = BOOTSTRAP_CONFIG.replicates) {
  const primary = orderStratifiedBootstrapCI(abValues, baValues, {
    seed: BOOTSTRAP_CONFIG.primarySeed,
    replicates,
  });
  const independent = orderStratifiedBootstrapCI(abValues, baValues, {
    seed: BOOTSTRAP_CONFIG.independentSeed,
    replicates,
  });
  return {
    pointMedian: primary.pointMedian,
    abMedian: primary.abMedian,
    baMedian: primary.baMedian,
    primaryCI: [primary.ciLow, primary.ciHigh],
    independentCI: [independent.ciLow, independent.ciHigh],
    conservativeUpper: Math.max(primary.ciHigh, independent.ciHigh),
    conservativeLower: Math.min(primary.ciLow, independent.ciLow),
  };
}

export function classifyPairState357(pair) {
  const failures = [];
  const resolveArmInLoad = (arm, label) => {
    const declared = arm?.in_load_state_357;
    if (Array.isArray(arm?.in_load_samples)) {
      const computed = classifyState357(arm.in_load_samples);
      if (declared && declared !== computed) {
        failures.push(
          fail(
            'STATE_357_UNKNOWN_COERCED',
            `${label} declared in_load_state_357=${declared} disagrees with frozen #357 classifier (${computed})`,
          ),
        );
      }
      return computed;
    }
    return declared ?? 'uncertain';
  };

  const stateA = resolveArmInLoad(pair.arm_a, 'arm_a');
  const stateB = resolveArmInLoad(pair.arm_b, 'arm_b');

  // If external bracket sampling is present, enforce zero overlap & bounded gap.
  const ext = pair.external_bracket;
  let bracketValidNormal = false;
  if (ext && typeof ext === 'object') {
    if (!isFiniteNumber(ext.overlap_ms) || ext.overlap_ms > 0) {
      failures.push(fail('SHORT_ARM_EXTERNAL_OVERLAP', `external bracket overlap_ms=${ext.overlap_ms} must be 0`));
    }
    if (!isFiniteNumber(ext.gap_ms) || ext.gap_ms > LIFECYCLE_BUDGETS.maxShortArmBracketGapMs) {
      failures.push(
        fail('SHORT_ARM_EXTERNAL_GAP_TOO_LARGE', `external bracket gap_ms=${ext.gap_ms} > ${LIFECYCLE_BUDGETS.maxShortArmBracketGapMs}`),
      );
    }
    const preState = Array.isArray(ext.pre_samples) ? classifyState357(ext.pre_samples) : ext.pre_state ?? 'uncertain';
    const postState = Array.isArray(ext.post_samples) ? classifyState357(ext.post_samples) : ext.post_state ?? 'uncertain';
    if (preState !== postState && (preState === 'normal' || postState === 'normal') && (preState === 'abnormal' || postState === 'abnormal')) {
      return { stratum: 'mixed_external_bracket', stateA, stateB, failures };
    }
    if (
      preState === 'normal' &&
      postState === 'normal' &&
      ext.external_interference_detected !== true &&
      failures.length === 0
    ) {
      bracketValidNormal = true;
    }
  }

  if (stateA === 'normal' && stateB === 'normal') {
    return { stratum: 'in_load_normal', stateA, stateB, failures };
  }
  if (stateA === 'abnormal' && stateB === 'abnormal') {
    return { stratum: 'in_load_abnormal', stateA, stateB, failures };
  }
  if ((stateA === 'normal' && stateB === 'abnormal') || (stateA === 'abnormal' && stateB === 'normal')) {
    failures.push(fail('REGIME_357_MIXED_PAIR', `mixed #357 regimes between A (${stateA}) and B (${stateB})`));
    return { stratum: 'mixed', stateA, stateB, failures };
  }
  // At least one arm is 'uncertain' (e.g. short arm < 2000 ms).
  if (
    (stateA === 'normal' || stateA === 'uncertain') &&
    (stateB === 'normal' || stateB === 'uncertain') &&
    bracketValidNormal
  ) {
    return { stratum: 'bracketed_short_arm', stateA, stateB, failures };
  }
  return { stratum: 'unknown', stateA, stateB, failures };
}

export function evaluatePairedHorizon(horizonK, pairs, options = {}) {
  const failures = [];
  if (!Array.isArray(pairs) || pairs.length === 0) {
    return { ok: false, horizon: horizonK, failures: [fail('EMPTY_PAIR_BATCH', `horizon k=${horizonK} has no pairs`)] };
  }

  const strataCounts = {
    in_load_normal: 0,
    in_load_abnormal: 0,
    mixed: 0,
    mixed_external_bracket: 0,
    bracketed_short_arm: 0,
    unknown: 0,
  };

  const abActivePct = [];
  const baActivePct = [];
  const abActiveMs = [];
  const baActiveMs = [];
  const abTotalPct = [];
  const baTotalPct = [];
  const abTotalMs = [];
  const baTotalMs = [];
  const abP95Pct = [];
  const baP95Pct = [];
  const abP95Ms = [];
  const baP95Ms = [];
  const abMaxMs = [];
  const baMaxMs = [];
  let maxWarmBSingleCall = -Infinity;
  let minWarmAMedianCall = Infinity;

  for (let i = 0; i < pairs.length; i += 1) {
    const p = pairs[i];
    if (p.order !== 'AB' && p.order !== 'BA') {
      failures.push(fail('INVALID_PAIR_ORDER', `k=${horizonK} pair #${i + 1} invalid order ${p.order}`));
      continue;
    }

    // Reconcile ledgers if provided.
    if (p.arm_a?.ledger) {
      const lA = validateTotalAccountingLedger(p.arm_a.ledger);
      if (!lA.ok) failures.push(...lA.failures.map((f) => fail(f.code, `k=${horizonK} pair #${i + 1} A: ${f.detail}`)));
    }
    if (p.arm_b?.ledger) {
      const lB = validateTotalAccountingLedger(p.arm_b.ledger);
      if (!lB.ok) failures.push(...lB.failures.map((f) => fail(f.code, `k=${horizonK} pair #${i + 1} B: ${f.detail}`)));
    }

    const st = classifyPairState357(p);
    strataCounts[st.stratum] = (strataCounts[st.stratum] ?? 0) + 1;
    failures.push(...st.failures);

    const aActive = p.arm_a?.active_rpc_ms;
    const bActive = p.arm_b?.active_rpc_ms;
    const aTotal = p.arm_a?.total_with_waits_ms;
    const bTotal = p.arm_b?.total_with_waits_ms;
    const aP95 = p.arm_a?.call_p95_ms;
    const bP95 = p.arm_b?.call_p95_ms;
    const aMax = p.arm_a?.call_max_ms;
    const bMax = p.arm_b?.call_max_ms;

    if (
      !isFiniteNumber(aActive) || aActive <= 0 ||
      !isFiniteNumber(bActive) || bActive <= 0 ||
      !isFiniteNumber(aTotal) || aTotal <= 0 ||
      !isFiniteNumber(bTotal) || bTotal <= 0 ||
      !isFiniteNumber(aP95) || aP95 <= 0 ||
      !isFiniteNumber(bP95) || bP95 <= 0 ||
      !isFiniteNumber(aMax) || aMax <= 0 ||
      !isFiniteNumber(bMax) || bMax <= 0
    ) {
      failures.push(fail('INVALID_PAIR_METRIC', `k=${horizonK} pair #${i + 1} missing positive timing metrics`));
      continue;
    }

    if (isFiniteNumber(p.arm_b?.warm_max_ms)) maxWarmBSingleCall = Math.max(maxWarmBSingleCall, p.arm_b.warm_max_ms);
    if (isFiniteNumber(p.arm_a?.warm_median_ms)) minWarmAMedianCall = Math.min(minWarmAMedianCall, p.arm_a.warm_median_ms);

    const dActiveMs = bActive - aActive;
    const dActivePct = (100 * dActiveMs) / aActive;
    const dTotalMs = bTotal - aTotal;
    const dTotalPct = (100 * dTotalMs) / aTotal;
    const dP95Ms = bP95 - aP95;
    const dP95Pct = (100 * dP95Ms) / aP95;
    const dMaxMs = bMax - aMax;

    if (p.order === 'AB') {
      abActiveMs.push(dActiveMs);
      abActivePct.push(dActivePct);
      abTotalMs.push(dTotalMs);
      abTotalPct.push(dTotalPct);
      abP95Ms.push(dP95Ms);
      abP95Pct.push(dP95Pct);
      abMaxMs.push(dMaxMs);
    } else {
      baActiveMs.push(dActiveMs);
      baActivePct.push(dActivePct);
      baTotalMs.push(dTotalMs);
      baTotalPct.push(dTotalPct);
      baP95Ms.push(dP95Ms);
      baP95Pct.push(dP95Pct);
      baMaxMs.push(dMaxMs);
    }
  }

  if (abActivePct.length !== baActivePct.length) {
    failures.push(fail('UNBALANCED_PAIR_ORDER', `k=${horizonK} AB (${abActivePct.length}) != BA (${baActivePct.length})`));
  }
  const minPairs = options.minPairs ?? STEP_C_THRESHOLDS.minConfirmatoryPairs;
  const validPairs = abActivePct.length + baActivePct.length;
  if (validPairs < minPairs) {
    failures.push(fail('INSUFFICIENT_CONFIRMATORY_PAIRS', `k=${horizonK} valid pairs ${validPairs} < ${minPairs}`));
  }

  // Enforce #357 separation: cannot silently pool mixed/unknown/abnormal into normal.
  const activeStrata = Object.entries(strataCounts)
    .filter(([, count]) => count > 0)
    .map(([k]) => k);
  let stateQualification = 'unknown';
  if (strataCounts.mixed > 0 || strataCounts.mixed_external_bracket > 0) {
    stateQualification = 'mixed';
    failures.push(fail('REGIME_357_MIXED_PAIR', `k=${horizonK} contains mixed #357 pairs`));
  } else if (strataCounts.unknown > 0) {
    stateQualification = 'unknown';
    failures.push(fail('REGIME_357_UNKNOWN_SEPARATED', `k=${horizonK} has ${strataCounts.unknown} unbracketed #357 unknown pairs`));
  } else if (strataCounts.in_load_abnormal > 0 && strataCounts.in_load_normal > 0) {
    stateQualification = 'unstratified';
    failures.push(fail('REGIME_357_UNSTRATIFIED_BATCH', `k=${horizonK} pooled normal and abnormal #357 regimes`));
  } else if (strataCounts.in_load_abnormal === validPairs && validPairs > 0) {
    stateQualification = 'in_load_abnormal';
    failures.push(fail('NO_NORMAL_REGIME_CONFIRMATION', `k=${horizonK} only observed abnormal #357 regime`));
  } else if (strataCounts.in_load_normal === validPairs && validPairs > 0) {
    stateQualification = 'in_load_normal';
  } else if (strataCounts.in_load_normal + strataCounts.bracketed_short_arm === validPairs && validPairs > 0) {
    stateQualification = 'bracketed_short_arm';
  }

  const replicates = options.replicates ?? BOOTSTRAP_CONFIG.replicates;
  let activeStats = null;
  let totalStats = null;
  let p95Stats = null;
  let maxStats = null;

  if (abActivePct.length > 0 && baActivePct.length > 0) {
    const actPct = dualSeedBootstrapCI(abActivePct, baActivePct, replicates);
    const actMs = dualSeedBootstrapCI(abActiveMs, baActiveMs, replicates);
    const totPct = dualSeedBootstrapCI(abTotalPct, baTotalPct, replicates);
    const totMs = dualSeedBootstrapCI(abTotalMs, baTotalMs, replicates);
    const p95Pct = dualSeedBootstrapCI(abP95Pct, baP95Pct, replicates);
    const p95Ms = dualSeedBootstrapCI(abP95Ms, baP95Ms, replicates);
    const maxMs = dualSeedBootstrapCI(abMaxMs, baMaxMs, replicates);

    activeStats = {
      median_ms: actMs.pointMedian,
      median_pct: actPct.pointMedian,
      ab_median_ms: actMs.abMedian,
      ba_median_ms: actMs.baMedian,
      ab_median_pct: actPct.abMedian,
      ba_median_pct: actPct.baMedian,
      primary_ci_pct: actPct.primaryCI,
      independent_ci_pct: actPct.independentCI,
      conservative_upper_pct: actPct.conservativeUpper,
      conservative_upper_ms: actMs.conservativeUpper,
      worst_pair_pct: Math.max(...abActivePct, ...baActivePct),
    };
    totalStats = {
      median_ms: totMs.pointMedian,
      median_pct: totPct.pointMedian,
      ab_median_ms: totMs.abMedian,
      ba_median_ms: totMs.baMedian,
      ab_median_pct: totPct.abMedian,
      ba_median_pct: totPct.baMedian,
      primary_ci_pct: totPct.primaryCI,
      independent_ci_pct: totPct.independentCI,
      conservative_upper_pct: totPct.conservativeUpper,
      conservative_upper_ms: totMs.conservativeUpper,
      worst_pair_pct: Math.max(...abTotalPct, ...baTotalPct),
    };
    p95Stats = {
      median_ms: p95Ms.pointMedian,
      median_pct: p95Pct.pointMedian,
      ab_median_ms: p95Ms.abMedian,
      ba_median_ms: p95Ms.baMedian,
      primary_ci_pct: p95Pct.primaryCI,
      independent_ci_pct: p95Pct.independentCI,
      conservative_upper_pct: p95Pct.conservativeUpper,
      conservative_upper_ms: p95Ms.conservativeUpper,
    };
    maxStats = {
      median_ms: maxMs.pointMedian,
      ab_median_ms: maxMs.abMedian,
      ba_median_ms: maxMs.baMedian,
      worst_diff_ms: Math.max(...abMaxMs, ...baMaxMs),
    };

    // Inner-gain masked by deferred wait/teardown check.
    if (activeStats.conservative_upper_pct < STEP_C_THRESHOLDS.multiImageMinGainUpperPct && totalStats.median_ms >= 0) {
      failures.push(
        fail(
          'INNER_GAIN_MASKED_BY_TOTAL_WAIT',
          `k=${horizonK} active RPC improved (${activeStats.median_pct.toFixed(1)}%) but total_with_waits_ms did not (${totalStats.median_ms.toFixed(1)} ms)`,
        ),
      );
    }

    // Warm single-call absolute tail spike in B (for k >= 2).
    if (horizonK >= 2 && Number.isFinite(maxWarmBSingleCall) && Number.isFinite(minWarmAMedianCall)) {
      if (maxWarmBSingleCall >= minWarmAMedianCall) {
        failures.push(
          fail(
            'ABS_TAIL_SPIKE_IN_B',
            `k=${horizonK} Arm B worst warm call (${maxWarmBSingleCall.toFixed(1)} ms) >= Arm A warm median (${minWarmAMedianCall.toFixed(1)} ms)`,
          ),
        );
      }
    }
  }

  return {
    ok: failures.length === 0,
    horizon: horizonK,
    validPairs,
    strataCounts,
    activeStrata,
    stateQualification,
    activeStats,
    totalStats,
    p95Stats,
    maxStats,
    failures,
  };
}

export function computeAnalyticalBreakEven(costModel) {
  if (!costModel || typeof costModel !== 'object') return { k_star: null, valid: false };
  const { arm_a_marginal_ms: mA, arm_b_fixed_net_ms: fB, arm_b_warm_marginal_ms: wB } = costModel;
  if (!isFiniteNumber(mA) || !isFiniteNumber(fB) || !isFiniteNumber(wB) || mA <= 0 || wB < 0) {
    return { k_star: null, valid: false };
  }
  if (mA <= wB) return { k_star: Infinity, integer_k: null, valid: true, never_breaks_even: true };
  const kStar = fB <= 0 ? 1.0 : fB / (mA - wB);
  return {
    k_star: kStar,
    integer_k: Math.max(1, Math.ceil(kStar)),
    valid: true,
    never_breaks_even: false,
  };
}

export function evaluatePairedHorizonsAndBreakEven(horizonsMap, options = {}) {
  const failures = [];
  const results = {};

  for (const k of HORIZONS) {
    const key = String(k);
    const pairs = horizonsMap?.[key] ?? horizonsMap?.[k];
    if (!Array.isArray(pairs) || pairs.length === 0) {
      failures.push(fail('MISSING_HORIZON', `required horizon k=${k} missing`));
      continue;
    }
    results[k] = evaluatePairedHorizon(k, pairs, options);
  }

  // Empirical discrete break-even across k in {1, 2, 4, 8}.
  const findBreakEven = (statField) => {
    for (const k of HORIZONS) {
      const r = results[k];
      const s = r?.[statField];
      if (!s) continue;
      if (s.median_ms < 0 && s.ab_median_ms < 0 && s.ba_median_ms < 0 && s.conservative_upper_ms < 0) {
        return k;
      }
    }
    return null;
  };

  const kBreakEvenActive = findBreakEven('activeStats');
  const kBreakEvenTotal = findBreakEven('totalStats');

  // Check k = 1 first-image non-regression.
  const r1 = results[1];
  if (r1?.activeStats && r1?.totalStats && r1?.p95Stats) {
    for (const [tag, st] of [
      ['active', r1.activeStats],
      ['total_with_waits', r1.totalStats],
    ]) {
      if (
        st.conservative_upper_pct > STEP_C_THRESHOLDS.firstImageMaxRelUpperPct &&
        st.conservative_upper_ms > STEP_C_THRESHOLDS.firstImageMaxAbsUpperMs
      ) {
        failures.push(
          fail(
            'FIRST_IMAGE_REGRESSION',
            `k=1 ${tag} regressed: CI upper +${st.conservative_upper_pct.toFixed(1)}% (+${st.conservative_upper_ms.toFixed(1)} ms)`,
          ),
        );
      }
    }
    if (
      r1.p95Stats.ab_median_ms > STEP_C_THRESHOLDS.firstImageMaxP95AbsDeltaMs ||
      r1.p95Stats.ba_median_ms > STEP_C_THRESHOLDS.firstImageMaxP95AbsDeltaMs
    ) {
      failures.push(
        fail(
          'ORDER_STRATUM_ABS_TAIL_REGRESSION',
          `k=1 P95 absolute delta exceeded +${STEP_C_THRESHOLDS.firstImageMaxP95AbsDeltaMs} ms in AB (${r1.p95Stats.ab_median_ms.toFixed(1)}) or BA (${r1.p95Stats.ba_median_ms.toFixed(1)})`,
        ),
      );
    }
  }

  // Check multi-image payoff on k = 4 and k = 8 (both active & total_with_waits) and break-even <= 2.
  if (kBreakEvenActive === null || kBreakEvenActive > STEP_C_THRESHOLDS.maxBreakEvenHorizonForWorthC) {
    failures.push(
      fail(
        'BREAK_EVEN_TOO_LATE',
        `empirical active break-even k=${kBreakEvenActive ?? 'never'} exceeds <= ${STEP_C_THRESHOLDS.maxBreakEvenHorizonForWorthC}`,
      ),
    );
  }

  for (const k of [4, 8]) {
    const rk = results[k];
    if (!rk?.activeStats || !rk?.totalStats || !rk?.p95Stats) continue;
    for (const [tag, st] of [
      ['active', rk.activeStats],
      ['total_with_waits', rk.totalStats],
    ]) {
      if (!(st.ab_median_pct < 0 && st.ba_median_pct < 0)) {
        failures.push(
          fail(
            'DIRECTION_DISAGREEMENT',
            `k=${k} ${tag} AB (${st.ab_median_pct.toFixed(2)}%) and BA (${st.ba_median_pct.toFixed(2)}%) disagree`,
          ),
        );
      }
      if (!(st.conservative_upper_pct < STEP_C_THRESHOLDS.multiImageMinGainUpperPct)) {
        failures.push(
          fail(
            'CI_CROSSES_THRESHOLD',
            `k=${k} ${tag} conservative 95% CI upper ${st.conservative_upper_pct.toFixed(2)}% not < ${STEP_C_THRESHOLDS.multiImageMinGainUpperPct}%`,
          ),
        );
      }
    }
    if (k === 4 && -rk.totalStats.median_ms < STEP_C_THRESHOLDS.horizon4MinAbsSavingsMs) {
      failures.push(
        fail(
          'INSUFFICIENT_ABSOLUTE_SAVINGS',
          `k=4 total_with_waits savings ${(-rk.totalStats.median_ms).toFixed(1)} ms < ${STEP_C_THRESHOLDS.horizon4MinAbsSavingsMs} ms`,
        ),
      );
    }
    if (
      rk.p95Stats.conservative_upper_pct > STEP_C_THRESHOLDS.multiImageP95UpperPct ||
      rk.p95Stats.ab_median_ms > STEP_C_THRESHOLDS.multiImageP95UpperAbsMs ||
      rk.p95Stats.ba_median_ms > STEP_C_THRESHOLDS.multiImageP95UpperAbsMs
    ) {
      failures.push(
        fail(
          'ORDER_STRATUM_ABS_TAIL_REGRESSION',
          `k=${k} P95 tail regressed (CI upper ${rk.p95Stats.conservative_upper_pct.toFixed(1)}%, AB ${rk.p95Stats.ab_median_ms.toFixed(1)} ms, BA ${rk.p95Stats.ba_median_ms.toFixed(1)} ms)`,
        ),
      );
    }
  }

  return {
    ok: failures.length === 0 && Object.values(results).every((r) => r.ok),
    results,
    k_break_even_active: kBreakEvenActive,
    k_break_even_total: kBreakEvenTotal,
    analytical_break_even: options.costModel ? computeAnalyticalBreakEven(options.costModel) : null,
    horizon_failures: failures,
  };
}

// ---------------------------------------------------------------------------
// 11. Reference ISNet Post-Processing, 5-Stage Quality Parity & Anti-Staleness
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

  let mask = new Uint8Array(preMorphMask);
  if (rawArea >= 0.02 * n) {
    mask = morph3x3(morph3x3(mask, mw, mh, false), mw, mh, true);
  }
  mask = morph3x3(morph3x3(mask, mw, mh, true), mw, mh, false);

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

export function computeQualityMetricsFromArrays(refProb, candProb, pw, ph, mw, mh) {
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
      const c = refProb[i];
      const d = candProb[i];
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
      if ((c <= 0.02 || c >= 0.98) && diff > 0.02) farFieldProbViolations += 1;

      const xm = x > 0 ? refProb[i - 1] : c;
      const xp = x + 1 < pw ? refProb[i + 1] : c;
      const ym = y > 0 ? refProb[i - pw] : c;
      const yp = y + 1 < ph ? refProb[i + pw] : c;
      const grad = Math.max(Math.abs(xp - xm) * 0.5, Math.abs(yp - ym) * 0.5);
      if ((c > 0.05 && c < 0.95) || grad >= 0.1) {
        bandProbDiffs.push(diff);
        if (cBit !== dBit) bandFlips += 1;
      }
    }
  }

  const refRes = maskFromProbability(refProb, pw, ph, mw, mh);
  const candRes = maskFromProbability(candProb, pw, ph, mw, mh);
  const mLen = mw * mh;
  const minSide = Math.min(mw, mh);
  const boundaryThresh = 4.0 / minSide;
  const farFieldThresh = 6.0 / minSide;

  let preMorphFlips = 0;
  let inter = 0;
  let uni = 0;
  let refArea = 0;
  let candArea = 0;
  let sdfMaxAbsDiff = 0;
  let sdfSumDiff = 0;
  let sdfSignFlips = 0;
  let bInter = 0;
  let bUni = 0;
  let farFieldMaskFlips = 0;
  const sdfDiffs = new Float32Array(mLen);
  const boundarySdfDiffs = [];

  for (let i = 0; i < mLen; i += 1) {
    if (refRes.preMorphMask[i] !== candRes.preMorphMask[i]) preMorphFlips += 1;
    const cm = refRes.mask[i];
    const dm = candRes.mask[i];
    refArea += cm;
    candArea += dm;
    if (cm && dm) inter += 1;
    if (cm || dm) uni += 1;

    const cs = refRes.sdf[i];
    const ds = candRes.sdf[i];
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
    cpu_area_fraction: refArea / mLen,
    mask_iou: uni > 0 ? inter / uni : 1,
    area_rel_diff: Math.abs(candArea - refArea) / Math.max(1, refArea),
    fallback_ellipse_cpu: refRes.fallbackEllipse,
    fallback_ellipse_dml: candRes.fallbackEllipse,
    significant_secondary_cpu: refRes.significantSecondaryComponents,
    significant_secondary_dml: candRes.significantSecondaryComponents,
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
    far_field_mask_flips: farFieldMaskFlips,
    far_field_prob_violations: farFieldProbViolations,
  };
}

export function evaluateQualitySummary(m, profileName = 'complex_or_real') {
  const tol = QUALITY_TOLERANCES[profileName];
  if (!tol) return { ok: false, failures: [fail('UNKNOWN_QUALITY_PROFILE', `unknown profile ${profileName}`)] };
  const failures = [];
  if (!m || typeof m !== 'object') {
    return { ok: false, failures: [fail('MISSING_QUALITY_SUMMARY', 'quality summary required')] };
  }

  const requiredNums = [
    'mw', 'mh', 'prob_max_abs_diff', 'prob_p99_abs_diff', 'prob_mean_abs_diff',
    'prob_flip_rate', 'confident_pixel_flips', 'pre_morph_flip_rate',
    'cpu_area_fraction', 'mask_iou', 'area_rel_diff',
    'sdf_max_abs_diff', 'sdf_p99_abs_diff', 'sdf_mean_abs_diff', 'sdf_sign_flip_rate',
    'band_prob_max_abs_diff', 'band_prob_p95_abs_diff', 'band_prob_mean_abs_diff',
    'band_flip_rate', 'boundary_iou', 'boundary_sdf_p95_abs_diff',
    'far_field_mask_flips', 'far_field_prob_violations',
  ];
  for (const k of requiredNums) {
    if (!isFiniteNumber(m[k])) failures.push(fail('MISSING_QUALITY_FIELD', `missing ${k}`));
  }
  if (failures.length > 0) return { ok: false, failures };

  if (m.non_finite === true || m.out_of_range === true) {
    failures.push(fail('NON_FINITE_OUTPUT', 'non-finite or out-of-range [0,1] output'));
  }
  if (m.prob_max_abs_diff > tol.probMaxAbsDiff) failures.push(fail('PROB_MAX_DIFF_EXCEEDED', `${m.prob_max_abs_diff}`));
  if (m.prob_p99_abs_diff > tol.probP99AbsDiff) failures.push(fail('PROB_P99_DIFF_EXCEEDED', `${m.prob_p99_abs_diff}`));
  if (m.prob_mean_abs_diff > tol.probMeanAbsDiff) failures.push(fail('PROB_MEAN_DIFF_EXCEEDED', `${m.prob_mean_abs_diff}`));
  if (m.prob_flip_rate > tol.probFlipRate) failures.push(fail('PROB_FLIP_RATE_EXCEEDED', `${m.prob_flip_rate}`));
  if (m.confident_pixel_flips > 0) failures.push(fail('CONFIDENT_PIXEL_FLIP', `${m.confident_pixel_flips} flips`));
  if (m.pre_morph_flip_rate > tol.preMorphFlipRate) failures.push(fail('PRE_MORPH_FLIP_RATE_EXCEEDED', `${m.pre_morph_flip_rate}`));
  if (Boolean(m.fallback_ellipse_dml) !== Boolean(m.fallback_ellipse_cpu)) {
    failures.push(fail('FALLBACK_ELLIPSE_DIVERGENCE', 'ellipse fallback diverged'));
  }
  if (
    isFiniteNumber(m.significant_secondary_cpu) &&
    isFiniteNumber(m.significant_secondary_dml) &&
    m.significant_secondary_cpu !== m.significant_secondary_dml
  ) {
    failures.push(fail('COMPONENT_COUNT_DIVERGENCE', 'significant secondary component count diverged'));
  }

  const isSmall = m.cpu_area_fraction < 0.02;
  const minIoU = isSmall ? tol.maskIoUSmall : tol.maskIoUStandard;
  const maxAreaRel = isSmall ? tol.areaRelDiffSmall : tol.areaRelDiffStandard;
  if (m.mask_iou < minIoU) failures.push(fail('MASK_IOU_BELOW_FLOOR', `${m.mask_iou} < ${minIoU}`));
  if (m.area_rel_diff > maxAreaRel) failures.push(fail('AREA_REL_DIFF_EXCEEDED', `${m.area_rel_diff} > ${maxAreaRel}`));

  const minSide = Math.min(m.mw, m.mh);
  if (m.sdf_max_abs_diff > tol.sdfMaxPx / minSide) failures.push(fail('SDF_MAX_DIFF_EXCEEDED', `${m.sdf_max_abs_diff}`));
  if (m.sdf_p99_abs_diff > tol.sdfP99Px / minSide) failures.push(fail('SDF_P99_DIFF_EXCEEDED', `${m.sdf_p99_abs_diff}`));
  if (m.sdf_mean_abs_diff > tol.sdfMeanPx / minSide) failures.push(fail('SDF_MEAN_DIFF_EXCEEDED', `${m.sdf_mean_abs_diff}`));
  if (m.sdf_sign_flip_rate > tol.sdfSignFlipRate) failures.push(fail('SDF_SIGN_FLIP_EXCEEDED', `${m.sdf_sign_flip_rate}`));

  if (m.band_prob_max_abs_diff > tol.bandProbMaxAbsDiff) failures.push(fail('HAIR_BAND_PROB_EXCEEDED', `${m.band_prob_max_abs_diff}`));
  if (m.band_prob_p95_abs_diff > tol.bandProbP95AbsDiff) failures.push(fail('HAIR_BAND_PROB_EXCEEDED', `${m.band_prob_p95_abs_diff}`));
  if (m.band_prob_mean_abs_diff > tol.bandProbMeanAbsDiff) failures.push(fail('HAIR_BAND_PROB_EXCEEDED', `${m.band_prob_mean_abs_diff}`));
  if (m.band_flip_rate > tol.bandFlipRate) failures.push(fail('HAIR_BAND_FLIP_EXCEEDED', `${m.band_flip_rate}`));
  if (m.boundary_iou < tol.boundaryIoU) failures.push(fail('BOUNDARY_IOU_BELOW_FLOOR', `${m.boundary_iou}`));
  if (m.boundary_sdf_p95_abs_diff > tol.boundarySdfP95Px / minSide) {
    failures.push(fail('BOUNDARY_SDF_EXCEEDED', `${m.boundary_sdf_p95_abs_diff}`));
  }
  if (m.far_field_mask_flips > 0 || m.far_field_prob_violations > 0) {
    failures.push(fail('FAR_FIELD_HARD_FAILURE', `mask=${m.far_field_mask_flips}, prob=${m.far_field_prob_violations}`));
  }

  return { ok: failures.length === 0, failures };
}

export function evaluateSameBackendParity(m) {
  const failures = [];
  if (!m || typeof m !== 'object') {
    return { ok: false, failures: [fail('MISSING_SAME_BACKEND_PARITY', 'B-vs-A same-backend parity metrics required')] };
  }
  const minSide = Math.min(m.mw ?? 0, m.mh ?? 0);
  if (minSide <= 0) return { ok: false, failures: [fail('MISSING_QUALITY_FIELD', 'invalid mw/mh')] };

  if (
    m.non_finite === true ||
    m.out_of_range === true ||
    m.prob_max_abs_diff > SAME_BACKEND_TOLERANCES.probMaxAbsDiff ||
    m.prob_mean_abs_diff > SAME_BACKEND_TOLERANCES.probMeanAbsDiff ||
    m.prob_flip_rate > SAME_BACKEND_TOLERANCES.probFlipRate ||
    m.confident_pixel_flips > 0 ||
    m.mask_iou < SAME_BACKEND_TOLERANCES.maskIoU ||
    m.sdf_max_abs_diff > SAME_BACKEND_TOLERANCES.sdfMaxPx / minSide ||
    m.far_field_mask_flips > 0 ||
    Boolean(m.fallback_ellipse_dml) !== Boolean(m.fallback_ellipse_cpu) ||
    m.significant_secondary_cpu !== m.significant_secondary_dml
  ) {
    failures.push(
      fail(
        'RESIDENT_VS_RELEASE_DRIFT',
        `Arm B resident output drifted from Arm A default-release on same DML backend (maxProb=${m.prob_max_abs_diff}, IoU=${m.mask_iou})`,
      ),
    );
  }
  return { ok: failures.length === 0, failures };
}

export function validateCrossInputAntiStaleness(prevYProb, freshXProb, afterYXProb, pw, ph, mw, mh) {
  const failures = [];
  const parity = computeQualityMetricsFromArrays(freshXProb, afterYXProb, pw, ph, mw, mh);
  const sameCheck = evaluateSameBackendParity(parity);
  if (!sameCheck.ok) failures.push(...sameCheck.failures);

  const freshXHash = sha256Float32(freshXProb);
  const prevYHash = sha256Float32(prevYProb);
  const afterYXHash = sha256Float32(afterYXProb);
  if (prevYHash !== freshXHash && afterYXHash === prevYHash) {
    failures.push(fail('STALE_OUTPUT_ACROSS_DISTINCT_INPUTS', 'B(Y->X) returned exact stale output of previous input Y'));
  }

  // Check bleed specifically inside (Y foreground ∩ X background) region.
  let bleedProbMax = 0;
  let bleedFlips = 0;
  for (let i = 0; i < pw * ph; i += 1) {
    if (prevYProb[i] >= 0.8 && freshXProb[i] <= 0.1) {
      const diff = Math.abs(afterYXProb[i] - freshXProb[i]);
      if (diff > bleedProbMax) bleedProbMax = diff;
      if (afterYXProb[i] >= 0.5) bleedFlips += 1;
    }
  }
  if (bleedFlips > 0 || bleedProbMax > SAME_BACKEND_TOLERANCES.crossInputBleedProbTol) {
    failures.push(
      fail(
        'CROSS_INPUT_STATE_BLEED',
        `previous input Y bled into X background: bleedMax=${bleedProbMax.toExponential(2)}, bleedFlips=${bleedFlips}`,
      ),
    );
  }

  return { ok: failures.length === 0, bleedProbMax, bleedFlips, parity, failures };
}

// ---------------------------------------------------------------------------
// 12. Privacy & Sanitization Negative-Control Scanner
// ---------------------------------------------------------------------------

const PROXY_PORT_RE = new RegExp(`127\\.0\\.0\\.1:(?:${['17890', '7890', '10809'].join('|')})\\b`);
const PRIVACY_KEY_RE =
  /^(?:gps_lat|gps_lon|latitude|longitude|camera_serial|lens_serial|serial_number|exif_raw|owner|person_name|subject_name|real_name|user_home|machine_name|hostname|raw_log|stderr_raw|pixel_array|prob_array)$/i;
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
        if (rule.re.test(node)) failures.push(fail(rule.code, `matched ${rule.code} at ${path}`));
      }
      return;
    }
    if (typeof node !== 'object') return;
    if (seen.has(node)) return;
    seen.add(node);

    if (Array.isArray(node)) {
      if (node.length >= 2048 && typeof node[0] === 'number') {
        failures.push(fail('PRIVACY_RAW_ARRAY_DUMP', `numeric array length ${node.length} at ${path} exceeds summary bound`));
        return;
      }
      for (let i = 0; i < node.length; i += 1) walk(node[i], `${path}[${i}]`);
      return;
    }

    for (const [k, v] of Object.entries(node)) {
      const childPath = path ? `${path}.${k}` : k;
      if (PRIVACY_KEY_RE.test(k)) {
        failures.push(fail('PRIVACY_FORBIDDEN_KEY', `forbidden metadata/raw key ${childPath}`));
      }
      if (POINTER_KEY_RE.test(k)) {
        if (typeof v !== 'string' || !ANON_ID_RE.test(v)) {
          failures.push(fail('PRIVACY_FORBIDDEN_POINTER_FIELD', `pointer ${childPath} must be opaque anon_*/synth_* ID`));
        }
      }
      walk(v, childPath);
    }
  }

  walk(payload, '$');
  return { ok: failures.length === 0, failures };
}

// ---------------------------------------------------------------------------
// 13. Master Go / No-Go Decision Gate: Is Step C Worth Pursuing? (Never Launches C or 7A)
// ---------------------------------------------------------------------------

const INVALID_OR_INCONCLUSIVE_CODES = new Set([
  'MISSING_STUDY_CONTRACT', 'MISSING_ARM_CONTRACT', 'HOST_BINARY_OR_RESOURCE_MISMATCH',
  'KEEP_SEGMENTER_LEAKED_TO_A', 'KEEP_SEGMENTER_MISSING_IN_B', 'KEEP_SEGMENTER_GLOBAL_ENV_POLLUTION',
  'IDLE_EVICTION_DISABLED', 'ENV_DRIFT_BETWEEN_A_AND_B', 'UNAUTHORIZED_STEP_LAUNCH',
  'MISSING_PROCESS_AUDIT_LIST', 'RAW_REOPEN_VIOLATION_65B', 'MISSING_RUNTIME_IDENTITY', 'ORT_VERSION_MISMATCH',
  'ORT_API_VERSION_MISMATCH', 'ORT_DLL_SHA_MISMATCH', 'DML_VERSION_MISMATCH', 'DML_DLL_SHA_MISMATCH',
  'DLL_COLOCATION_MISMATCH', 'SYSTEM_DLL_FORBIDDEN', 'MODULE_TABLE_UNVERIFIED',
  'MODEL_SIZE_MISMATCH', 'MODEL_SHA_MISMATCH', 'OFFLINE_GUARD_MISSING', 'OPT_LEVEL_DRIFT',
  'INTER_OP_DRIFT', 'DML_SESSION_OPTIONS_MISSING', 'VULKAN_BACKEND_INVALID',
  'MISSING_ADAPTER_INFO', 'SOFTWARE_WARP_ADAPTER', 'WRONG_ADAPTER_LUID', 'WRONG_ADAPTER_CLASS',
  'VULKAN_DML_LUID_MISMATCH', 'ARM_AB_LUID_MISMATCH', 'CONFLATED_HOST_GPU_COUNTER',
  'HOST_RESTART_IN_SAME_HOST_ARM', 'UNISOLATED_CACHE_ENV', 'PREDICTION_CACHE_HIT',
  'MASK_CACHE_HIT', 'CALL_COUNT_MISMATCH', 'ORT_RUN_COUNT_MISMATCH', 'HOST_MASK_CACHE_HIT_DETECTED',
  'MISSING_OUTPUT_DIGEST', 'INSUFFICIENT_INPUT_DIVERSITY', 'A_DEFAULT_RELEASE_NOT_OBSERVED',
  'B_RESIDENT_SESSION_NOT_REUSED', 'B_WARM_PREPARE_NOT_REDUCED',
  'MISSING_OVERHEAD_REPORT', 'HEAVY_INSTRUMENTATION_IN_TIMED_PATH', 'DIAGNOSTIC_MIXED_INTO_TIMING',
  'TELEMETRY_POLLING_TOO_AGGRESSIVE', 'MISSING_OVERHEAD_ARM', 'INSUFFICIENT_OVERHEAD_PAIRS',
  'INVALID_OVERHEAD_METRICS', 'MEASUREMENT_OVERHEAD_EXCEEDED', 'MEASUREMENT_OVERHEAD_P95_EXCEEDED',
  'ASYMMETRIC_MEASUREMENT_OVERHEAD',
  'MISSING_STOP_METADATA', 'STOP_BATCH_AC_POWER_LOST', 'STOP_BATCH_EXTERNAL_STOP_FILE',
  'STOP_BATCH_EXTERNAL_INTERFERENCE', 'STOP_BATCH_PROCESS_TIMEOUT', 'STOP_BATCH_HOST_WS_LIMIT',
  'STOP_BATCH_LAYER_WALL_TIMEOUT', 'STOP_BATCH_EXCESS_RESTARTS', 'STOP_BATCH_ILLEGAL_RESTART_REASON',
  'STOP_BATCH_ABORTED_RECORD_DROPPED', 'SURVIVOR_BIAS_REPORTING_FORBIDDEN',
  'MISSING_POST_SOURCE_VRAM_BASELINE', 'MISSING_ADAPTER_VRAM_CAPACITY',
  'MISSING_PER_CALL_MEMORY_SERIES', 'MISSING_POST_UNLOAD_VRAM', 'INSUFFICIENT_MEMORY_ROUNDS',
  'MISSING_VULKAN_REPORT', 'NOT_SAME_HOST_PROCESS', 'INSUFFICIENT_CONTENTION_CYCLES',
  'INVALID_OVERLAP_SPANS', 'CLAIMED_OVERLAP_ZERO_FLOOR', 'SERIAL_RESIDENCY_STATE_MISMATCH',
  'INVALID_EXECUTION_MODE', 'MISSING_VULKAN_WORKLOAD', 'NON_FULL_RESOLUTION_VULKAN',
  'VULKAN_CACHE_CONFOUND', 'MISSING_VULKAN_TIMING',
  'MISSING_TOTAL_LEDGER', 'INVALID_LEDGER_COMPONENT', 'LEDGER_COMPONENTS_EXCEED_OUTER',
  'LEDGER_UNACCOUNTED_WAIT_EXCESSIVE', 'LEDGER_TOTAL_MISMATCH',
  'EMPTY_PAIR_BATCH', 'INVALID_PAIR_ORDER', 'INVALID_PAIR_METRIC', 'UNBALANCED_PAIR_ORDER',
  'INSUFFICIENT_CONFIRMATORY_PAIRS', 'MISSING_HORIZON',
  'STATE_357_UNKNOWN_COERCED', 'SHORT_ARM_EXTERNAL_OVERLAP', 'SHORT_ARM_EXTERNAL_GAP_TOO_LARGE',
  'REGIME_357_MIXED_PAIR', 'REGIME_357_UNKNOWN_SEPARATED', 'REGIME_357_UNSTRATIFIED_BATCH',
  'NO_NORMAL_REGIME_CONFIRMATION', 'IDLE_POLLING_SUPPRESSED_EVICTION',
  'PRIVACY_LOCAL_PATH', 'PRIVACY_HOSTNAME', 'PRIVACY_RAW_FILENAME', 'PRIVACY_EXIF_OR_GPS',
  'PRIVACY_IMAGE_BLOB', 'PRIVACY_SECRET_OR_EMAIL', 'PRIVACY_PROXY_OR_LOCAL_CONFIG',
  'PRIVACY_FORBIDDEN_KEY', 'PRIVACY_FORBIDDEN_POINTER_FIELD', 'PRIVACY_RAW_ARRAY_DUMP',
]);

export function evaluateWorthStepC(bundle, options = {}) {
  const blockingFailures = [];
  const warnings = [];

  if (!bundle || typeof bundle !== 'object') {
    return {
      verdict: 'inconclusive_or_invalid_batch',
      ok_for_step_c: false,
      launch_c: false,
      launch_7a: false,
      state_357_qualification: 'unknown',
      blocking_failures: [fail('MISSING_STUDY_BUNDLE', 'study evaluation bundle required')],
      warnings,
    };
  }

  // Gate 0: Privacy scan first.
  const priv = scanPrivacyLeaks(bundle);
  if (!priv.ok) blockingFailures.push(...priv.failures);

  // Gate 1: Study contract, isolation, real idle, 6.5B RAW guard, runtime/device, overhead, stop rules.
  const contractRes = validateStudyContractAndIsolation(bundle.contract);
  if (!contractRes.ok) blockingFailures.push(...contractRes.failures);

  const deviceArms = Array.isArray(bundle.device_checks) ? bundle.device_checks : [];
  if (deviceArms.length < 2) {
    blockingFailures.push(fail('MISSING_ARM_RECORD', 'device_checks must include at least Arm A and Arm B'));
  }
  for (const arm of deviceArms) {
    const r = validateSameDeviceAndRuntime(arm);
    if (!r.ok) blockingFailures.push(...r.failures);
  }

  const overheadRes = validateMeasurementOverhead(bundle.overhead);
  if (!overheadRes.ok) blockingFailures.push(...overheadRes.failures);

  const stopRes = validateStopRules(bundle.stop_rules);
  if (!stopRes.ok) blockingFailures.push(...stopRes.failures);

  // Gate 2: Session residency & cache separation for Arm A and Arm B.
  const sessionArms = Array.isArray(bundle.session_cache_checks) ? bundle.session_cache_checks : [];
  if (sessionArms.length < 2) {
    blockingFailures.push(fail('MISSING_ARM_RECORD', 'session_cache_checks must include Arm A and Arm B'));
  }
  for (const arm of sessionArms) {
    const r = validateSessionAndCacheLayers(arm);
    if (!r.ok) blockingFailures.push(...r.failures);
  }

  // Gate 3: Quality parity (vs CPU ref + B-vs-A same-backend + anti-staleness).
  const qCpu = Array.isArray(bundle.quality_vs_cpu) ? bundle.quality_vs_cpu : [];
  if (qCpu.length === 0) {
    blockingFailures.push(fail('MISSING_QUALITY_SUMMARY', 'at least one quality_vs_cpu sample required'));
  }
  for (const item of qCpu) {
    const r = evaluateQualitySummary(item.summary ?? item, item.profile ?? 'complex_or_real');
    if (!r.ok) blockingFailures.push(...r.failures);
  }
  const qSame = Array.isArray(bundle.quality_b_vs_a) ? bundle.quality_b_vs_a : [];
  if (qSame.length === 0) {
    blockingFailures.push(fail('MISSING_SAME_BACKEND_PARITY', 'at least one quality_b_vs_a sample required'));
  }
  for (const item of qSame) {
    const r = evaluateSameBackendParity(item);
    if (!r.ok) blockingFailures.push(...r.failures);
  }
  if (bundle.anti_staleness?.ok !== true) {
    blockingFailures.push(
      ...(Array.isArray(bundle.anti_staleness?.failures) && bundle.anti_staleness.failures.length > 0
        ? bundle.anti_staleness.failures
        : [fail('CROSS_INPUT_STATE_BLEED', 'cross-input anti-staleness verification missing or failed')]),
    );
  }

  // Gate 4: 6-state lifecycle matrix.
  const lcRes = validateLifecycleMatrix(bundle.lifecycle);
  if (!lcRes.ok) blockingFailures.push(...lcRes.failures);

  // Gate 5: Staged memory (S0..S6) & same-process Vulkan full-res preview/export interference.
  const memRes = validateStagedMemoryAndDrift(bundle.memory);
  if (!memRes.ok) blockingFailures.push(...memRes.failures);

  const vkRes = validateSameProcessVulkanInterference(bundle.vulkan_interference);
  if (!vkRes.ok) blockingFailures.push(...vkRes.failures);

  // Gate 6: Paired horizons (1, 2, 4, 8), break-even, #357 stratification, absolute tail, ledger.
  const horizonRes = evaluatePairedHorizonsAndBreakEven(bundle.horizons, {
    replicates: options.replicates ?? BOOTSTRAP_CONFIG.replicates,
    minPairs: options.minPairs ?? STEP_C_THRESHOLDS.minConfirmatoryPairs,
    costModel: bundle.cost_model,
  });
  for (const k of HORIZONS) {
    const rk = horizonRes.results[k];
    if (rk && !rk.ok) blockingFailures.push(...rk.failures);
  }
  if (horizonRes.horizon_failures.length > 0) blockingFailures.push(...horizonRes.horizon_failures);

  // Determine #357 qualification across confirmatory multi-image horizons (k=4, 8).
  const q1 = horizonRes.results[1]?.stateQualification ?? 'unknown';
  const q2 = horizonRes.results[2]?.stateQualification ?? 'unknown';
  const q4 = horizonRes.results[4]?.stateQualification ?? 'unknown';
  const q8 = horizonRes.results[8]?.stateQualification ?? 'unknown';
  let stateQualification = 'unknown';
  if (q4 === 'in_load_normal' && q8 === 'in_load_normal') {
    stateQualification = 'in_load_normal';
    if (q1 === 'bracketed_short_arm' || q2 === 'bracketed_short_arm') {
      warnings.push('Short horizons k=1/2 used non-overlapping external bracket sampling; k=4/8 achieved full in-load normal.');
    }
  } else if (
    (q4 === 'in_load_normal' || q4 === 'bracketed_short_arm') &&
    (q8 === 'in_load_normal' || q8 === 'bracketed_short_arm')
  ) {
    stateQualification = 'bracketed_short_arm';
    warnings.push('Short-arm #357 state confirmed via non-overlapping external bracket; not full in-load #357 confirmation.');
  }

  let verdict;
  if (blockingFailures.length === 0) {
    verdict =
      stateQualification === 'in_load_normal'
        ? 'worth_step_c_research'
        : 'worth_step_c_conditional_short_arm';
  } else {
    const hasDefinitiveProductDisqualifier = blockingFailures.some(
      (f) => !INVALID_OR_INCONCLUSIVE_CODES.has(f.code),
    );
    const hasInvalidityBlocker = blockingFailures.some((f) => INVALID_OR_INCONCLUSIVE_CODES.has(f.code));
    // Definitive safety/quality/lifecycle/memory/Vulkan/payoff failures -> not_worth_step_c,
    // EXCEPT when privacy/identity/6.5B/interference/overhead invalidity tainted the batch,
    // unless a hard physical/safety/crash/quality disqualifier already proved failure.
    if (hasInvalidityBlocker && !hasDefinitiveProductDisqualifier) {
      verdict = 'inconclusive_or_invalid_batch';
    } else if (hasDefinitiveProductDisqualifier) {
      verdict = 'not_worth_step_c';
    } else {
      verdict = 'inconclusive_or_invalid_batch';
    }
  }

  return {
    verdict,
    ok_for_step_c: verdict === 'worth_step_c_research' || verdict === 'worth_step_c_conditional_short_arm',
    launch_c: false,
    launch_7a: false,
    state_357_qualification: stateQualification,
    k_break_even_active: horizonRes.k_break_even_active,
    k_break_even_total: horizonRes.k_break_even_total,
    analytical_break_even: horizonRes.analytical_break_even,
    horizon_summary: Object.fromEntries(
      HORIZONS.map((k) => [
        k,
        horizonRes.results[k]
          ? {
              stateQualification: horizonRes.results[k].stateQualification,
              activeStats: horizonRes.results[k].activeStats,
              totalStats: horizonRes.results[k].totalStats,
              p95Stats: horizonRes.results[k].p95Stats,
              maxStats: horizonRes.results[k].maxStats,
            }
          : null,
      ]),
    ),
    blocking_failures: blockingFailures,
    warnings,
  };
}
