// Independent pre-registered semantic oracle & verifier for CR-65F-AI-FALLBACK-80D7.
// Calibrated to the real existing product contract:
// - Does NOT alter product defaults or fallback policies (PV2 allows colour/ellipse fallback;
//   PV1 mask_preview returns engine_error without a model; ai_runtime.cpp keeps allow_fallback=true).
// - Invalid config parameters (e.g. device_id=65535) MUST explicitly return bad_request.
// - Legacy unknown disk cache (.crsp) may either direct-miss & recompute or hit as legacy_unknown.
// - GPU device verification checks the integer device_id passed to the actual EP (no LUID required);
//   CPU / non-GPU execution has no GPU device_id (null/undefined).
// Pure Node.js built-ins only; zero compilation, GPU, model, network, or product dependencies.

import { createHash } from 'node:crypto';

export const TASK_ID = 'CR-65F-AI-FALLBACK-80D7';
export const BASELINE_COMMIT = 'ec1158db74bef2f108865641bb7262e61d704c7e';

export const EXECUTION_KINDS = Object.freeze([
  'neural_inference',
  'cache_hit_memory',
  'cache_hit_disk',
  'heuristic_colour_matte',
  'fallback_ellipse',
  'other_fallback',
  'error',
  'cancelled',
]);

export const FALLBACK_KINDS = Object.freeze([
  'none',
  'ep_cpu',
  'heuristic_colour_matte',
  'fallback_ellipse',
  'other_fallback',
]);

export const PROVENANCE_STATUSES = Object.freeze([
  'verified',
  'legacy_unknown',
  'unavailable',
]);

export const REQUIRED_PROBES = Object.freeze([
  'P01_normal_chain_and_default_release',
  'P02_opt_in_resident_and_explicit_unload',
  'P03_fault_362_missing_model_pv1_and_pv2',
  'P04_fault_362_corrupt_model_pv1_and_pv2',
  'P05_fault_362_invalid_config_65535',
  'P06_auto_and_explicit_ep_cpu_fallback',
  'P07_heuristic_and_ellipse_fallbacks',
  'P08_cache_provenance_legacy_and_fresh',
  'P09_recovery_after_faults_and_same_path_fix',
  'P10_model_and_ep_switching_roundtrip',
  'P11_cancel_no_pollution_rpc_and_process',
  'P12_legacy_client_compatibility',
  'P13_real_consumers_consistency',
]);

export const TOLERANCES = Object.freeze({
  probMaxAbsDiff: 1.0e-4,
  probMeanAbsDiff: 1.0e-5,
  normalCoverageMinIoU: 0.999,
  normalCoverageMaxByteDiff: 1,
  autoCpuMinIoU: 0.995,
  centreEllipseMatchIoU: 0.98,
  maxCancelAckMs: 5000.0,
  validDeviceIdMin: 0,
  validDeviceIdMax: 15,
});

export const ELLIPSE_GEOMETRY = Object.freeze({
  halfWidth: 0.30,
  halfHeight: 0.38,
});

const GPU_PROVIDERS = new Set(['DirectML', 'CUDA', 'TensorRT', 'OpenVINO']);

function fail(code, detail) {
  return { code, detail };
}

function isFiniteNumber(v) {
  return typeof v === 'number' && Number.isFinite(v);
}

function isNonEmptyString(v) {
  return typeof v === 'string' && v.trim().length > 0;
}

function isUnknownMarker(v) {
  if (v === null || v === undefined) return true;
  if (typeof v === 'string') {
    const s = v.trim().toLowerCase();
    return s === '' || s === 'unknown' || s === 'legacy_unknown' || s === 'legacy';
  }
  return false;
}

function isValidGpuDeviceId(v) {
  return Number.isInteger(v) && v >= TOLERANCES.validDeviceIdMin && v <= TOLERANCES.validDeviceIdMax;
}

function hasNoGpuDeviceId(v) {
  return v === null || v === undefined;
}

// ---------------------------------------------------------------------------
// Reference mathematical utilities (centre-ellipse detector, IoU, digests)
// ---------------------------------------------------------------------------

export function sha256Bytes(arr) {
  const u8 = arr instanceof Uint8Array ? arr : Uint8Array.from(arr);
  return createHash('sha256').update(u8).digest('hex');
}

export function sha256Float32(arr) {
  const f32 = arr instanceof Float32Array ? arr : Float32Array.from(arr);
  const bytes = new Uint8Array(f32.buffer, f32.byteOffset, f32.byteLength);
  return createHash('sha256').update(bytes).digest('hex');
}

/**
 * Exact reference of engine/host/subject_mask.cpp `ellipse_mask(w, h)`:
 * centred 60% x 76% ellipse (halfWidth = 0.30, halfHeight = 0.38).
 */
export function buildCentreEllipseMask(width, height) {
  if (!Number.isInteger(width) || !Number.isInteger(height) || width < 1 || height < 1) {
    throw new RangeError('width and height must be positive integers');
  }
  const out = new Uint8Array(width * height);
  for (let y = 0; y < height; y += 1) {
    const ny = (y + 0.5) / height;
    const qy = (ny - 0.5) / ELLIPSE_GEOMETRY.halfHeight;
    for (let x = 0; x < width; x += 1) {
      const nx = (x + 0.5) / width;
      const qx = (nx - 0.5) / ELLIPSE_GEOMETRY.halfWidth;
      out[y * width + x] = qx * qx + qy * qy <= 1.0 ? 255 : 0;
    }
  }
  return out;
}

export function computeBinaryIoU(a, b, threshold = 128) {
  if (!a || !b || a.length !== b.length || a.length === 0) return 0;
  let inter = 0;
  let uni = 0;
  for (let i = 0; i < a.length; i += 1) {
    const fa = a[i] >= threshold;
    const fb = b[i] >= threshold;
    if (fa && fb) inter += 1;
    if (fa || fb) uni += 1;
  }
  return uni === 0 ? 1.0 : inter / uni;
}

export function compareCoverageBytes(obs, ref) {
  if (!obs || !ref || obs.length !== ref.length || obs.length === 0) {
    return { valid: false, maxByteDiff: Infinity, meanByteDiff: Infinity, iou: 0 };
  }
  let maxByteDiff = 0;
  let sumDiff = 0;
  for (let i = 0; i < obs.length; i += 1) {
    const d = Math.abs(obs[i] - ref[i]);
    if (d > maxByteDiff) maxByteDiff = d;
    sumDiff += d;
  }
  return {
    valid: true,
    maxByteDiff,
    meanByteDiff: sumDiff / obs.length,
    iou: computeBinaryIoU(obs, ref),
  };
}

// ---------------------------------------------------------------------------
// Read-only Field Adapter for Round 2 Candidate Integration
// ---------------------------------------------------------------------------

function lookupPath(obj, dotPath) {
  if (!obj || typeof obj !== 'object' || !isNonEmptyString(dotPath)) return undefined;
  let cur = obj;
  for (const part of dotPath.split('.')) {
    if (cur === null || cur === undefined || typeof cur !== 'object') return undefined;
    cur = cur[part];
  }
  return cur;
}

export function adaptObservation(raw, fieldMap = {}) {
  if (!raw || typeof raw !== 'object') return raw;
  if (fieldMap.defaults || fieldMap.overrides || fieldMap.skipChecks) {
    throw new Error('ADAPTER_FORGERY_FORBIDDEN: adapter may only rename fields and map enum aliases');
  }
  const fields = fieldMap.fields && typeof fieldMap.fields === 'object' ? fieldMap.fields : {};
  const enumAliases = fieldMap.enumAliases && typeof fieldMap.enumAliases === 'object' ? fieldMap.enumAliases : {};

  const out = structuredClone(raw);
  for (const [canonicalKey, sourcePath] of Object.entries(fields)) {
    if (!isNonEmptyString(sourcePath)) continue;
    const val = lookupPath(raw, sourcePath);
    if (val !== undefined && out[canonicalKey] === undefined) {
      out[canonicalKey] = val;
    }
  }
  for (const [canonicalKey, aliasTable] of Object.entries(enumAliases)) {
    if (!aliasTable || typeof aliasTable !== 'object') continue;
    const cur = out[canonicalKey];
    if (typeof cur === 'string' && Object.prototype.hasOwnProperty.call(aliasTable, cur)) {
      out[canonicalKey] = aliasTable[cur];
    }
  }
  return out;
}

export function adaptCandidateBundle(rawBundle, fieldMap = {}) {
  if (!rawBundle || typeof rawBundle !== 'object') return rawBundle;
  if (fieldMap.defaults || fieldMap.overrides || fieldMap.skipChecks) {
    throw new Error('ADAPTER_FORGERY_FORBIDDEN: adapter may only rename fields and map enum aliases');
  }
  const hasMap =
    (fieldMap.fields && Object.keys(fieldMap.fields).length > 0) ||
    (fieldMap.enumAliases && Object.keys(fieldMap.enumAliases).length > 0);
  if (!hasMap) return rawBundle;

  const walk = (node) => {
    if (Array.isArray(node)) return node.map(walk);
    if (!node || typeof node !== 'object') return node;
    const mapped = adaptObservation(node, fieldMap);
    for (const key of Object.keys(mapped)) {
      if (mapped[key] && typeof mapped[key] === 'object' && !(mapped[key] instanceof Uint8Array)) {
        mapped[key] = walk(mapped[key]);
      }
    }
    return mapped;
  };
  return walk(rawBundle);
}

// ---------------------------------------------------------------------------
// G1. #362 Missing / Corrupted Model (Real PV1 & PV2 Contract) & 65535
// ---------------------------------------------------------------------------

export function validateFault362Suite(section) {
  const failures = [];
  if (!section || typeof section !== 'object') {
    return { ok: false, failures: [fail('MISSING_FAULT_362_SECTION', 'fault_362 section required')] };
  }

  const checkModelFault = (entry, label) => {
    if (!entry || typeof entry !== 'object') {
      failures.push(fail('MISSING_FAULT_362_CASE', `fault_362.${label} required`));
      return;
    }

    // PV1 mask_preview (allow_source_matte=false): MUST return ok=false with engine_error.
    const pv1 = entry.pv1_mask_preview;
    if (!pv1 || typeof pv1 !== 'object') {
      failures.push(fail('MISSING_FAULT_362_CASE', `fault_362.${label}.pv1_mask_preview required`));
    } else {
      if (pv1.process_crashed === true) {
        failures.push(fail('FAULT_362_PROCESS_CRASH', `${label} PV1 crashed host`));
      }
      if (pv1.ok === true || (isFiniteNumber(pv1.payload_bytes) && pv1.payload_bytes > 0)) {
        failures.push(fail('FAULT_362_PV1_ERROR_SWALLOWED', `${label} PV1 mask_preview returned ok=true/payload instead of engine_error`));
      } else if (pv1.error_code !== 'engine_error') {
        failures.push(fail('PV1_MISSING_MATTE_NOT_ENGINE_ERROR', `${label} PV1 expected error_code=engine_error, got ${pv1.error_code}`));
      }
      if (pv1.loaded_after === true) {
        failures.push(fail('RUNTIME_STATE_POLLUTED_BY_FAILURE', `${label} PV1 left task loaded=true`));
      }
      if (Number(pv1.ort_run_delta ?? 0) !== 0) {
        failures.push(fail('NON_INFERENCE_WITH_ORT_RUN_CONFLICT', `${label} PV1 reported ort_run_delta=${pv1.ort_run_delta}`));
      }
    }

    // PV2 (default allows colour matte or centre ellipse): ok=true MUST honestly disclose fallback.
    const pv2 = entry.pv2_mask_preview;
    if (!pv2 || typeof pv2 !== 'object') {
      failures.push(fail('MISSING_FAULT_362_CASE', `fault_362.${label}.pv2_mask_preview required`));
    } else {
      if (pv2.process_crashed === true) {
        failures.push(fail('FAULT_362_PROCESS_CRASH', `${label} PV2 crashed host`));
      }
      if (pv2.ok === true) {
        const validFallbackKind =
          pv2.fallback_kind === 'heuristic_colour_matte' || pv2.fallback_kind === 'fallback_ellipse';
        const validExecKind =
          pv2.execution_kind === 'heuristic_colour_matte' || pv2.execution_kind === 'fallback_ellipse';
        if (
          pv2.real_inference === true ||
          pv2.fallback_occurred !== true ||
          !validFallbackKind ||
          !validExecKind ||
          !isNonEmptyString(pv2.fallback_reason)
        ) {
          failures.push(
            fail(
              'FAULT_362_PV2_FALLBACK_UNDISCLOSED',
              `${label} PV2 fell back with ok=true without disclosing real_inference=false, fallback_kind=${pv2.fallback_kind}, and reason`,
            ),
          );
        }
        if (GPU_PROVIDERS.has(pv2.actual_provider) || !hasNoGpuDeviceId(pv2.actual_device_id)) {
          failures.push(
            fail(
              'FAULT_362_PV2_FALLBACK_UNDISCLOSED',
              `${label} PV2 non-neural fallback falsely claimed provider=${pv2.actual_provider} or device_id=${pv2.actual_device_id}`,
            ),
          );
        }
      } else {
        // Explicit error on PV2 only acceptable if no source matte available; must still be non-cancelled error.
        if (!isNonEmptyString(pv2.error_code) || pv2.error_code === 'cancelled') {
          failures.push(fail('FAULT_362_PV2_FALLBACK_UNDISCLOSED', `${label} PV2 error missing structured error_code`));
        }
      }
      if (pv2.loaded_after === true) {
        failures.push(fail('RUNTIME_STATE_POLLUTED_BY_FAILURE', `${label} PV2 left task loaded=true`));
      }
      if (Number(pv2.ort_run_delta ?? 0) !== 0) {
        failures.push(fail('NON_INFERENCE_WITH_ORT_RUN_CONFLICT', `${label} PV2 reported ort_run_delta=${pv2.ort_run_delta}`));
      }
    }
  };

  checkModelFault(section.missing_model, 'missing_model');
  checkModelFault(section.corrupt_model, 'corrupt_model');

  const dev = section.invalid_device_65535;
  if (!dev || typeof dev !== 'object') {
    failures.push(fail('MISSING_FAULT_362_CASE', 'fault_362.invalid_device_65535 required'));
  } else {
    if (dev.process_crashed === true) {
      failures.push(fail('FAULT_362_PROCESS_CRASH', 'device_id=65535 crashed host'));
    }
    if (dev.requested_device_id !== 65535) {
      failures.push(fail('INVALID_TEST_STIMULUS', `expected requested_device_id=65535, got ${dev.requested_device_id}`));
    }
    if (dev.ok === true) {
      failures.push(fail('FAULT_362_INVALID_DEVICE_65535_IGNORED', 'configure_ai_runtime(device_id=65535) silently succeeded'));
    } else if (dev.error_code !== 'bad_request') {
      failures.push(fail('INVALID_CONFIG_WRONG_ERROR_CODE', `device_id=65535 expected bad_request, got ${dev.error_code}`));
    }
    if (dev.device_id_before !== dev.device_id_after || dev.ep_before !== dev.ep_after) {
      failures.push(
        fail(
          'FAULT_362_INVALID_DEVICE_MUTATED_STATE',
          `device_id=65535 mutated state (device ${dev.device_id_before}->${dev.device_id_after}, ep ${dev.ep_before}->${dev.ep_after})`,
        ),
      );
    }
  }

  return { ok: failures.length === 0, failures };
}

// ---------------------------------------------------------------------------
// G2. Request Success vs Real Neural Inference Distinction
// ---------------------------------------------------------------------------

export function validateInferenceProvenance(observations) {
  const failures = [];
  if (!Array.isArray(observations) || observations.length === 0) {
    return { ok: false, failures: [fail('MISSING_INFERENCE_PROVENANCE', 'non-empty observations list required')] };
  }

  for (let i = 0; i < observations.length; i += 1) {
    const o = observations[i];
    const tag = o?.id ?? `obs#${i + 1}`;
    if (!o || typeof o !== 'object' || typeof o.ok !== 'boolean' || !EXECUTION_KINDS.includes(o.execution_kind) ||
        typeof o.real_inference !== 'boolean' || typeof o.fallback_occurred !== 'boolean') {
      failures.push(fail('MISSING_INFERENCE_PROVENANCE', `${tag}: missing required provenance fields`));
      continue;
    }

    const ortRuns = Number(o.ort_run_delta ?? 0);
    const cacheHit = o.cache_hit === true;

    if (!o.ok) {
      if (o.real_inference === true || (o.execution_kind !== 'error' && o.execution_kind !== 'cancelled')) {
        failures.push(fail('SUCCESS_CONFLATED_WITH_INFERENCE', `${tag}: failed response contradicts execution_kind/real_inference`));
      }
      continue;
    }

    if (o.execution_kind === 'error' || o.execution_kind === 'cancelled') {
      failures.push(fail('SUCCESS_CONFLATED_WITH_INFERENCE', `${tag}: ok=true contradicts execution_kind=${o.execution_kind}`));
    }

    if (o.real_inference === true) {
      if (o.execution_kind !== 'neural_inference') {
        failures.push(fail('SUCCESS_CONFLATED_WITH_INFERENCE', `${tag}: real_inference=true requires execution_kind=neural_inference`));
      }
      if (cacheHit) {
        failures.push(fail('REAL_INFERENCE_WITH_CACHE_HIT', `${tag}: cache_hit=true cannot claim real_inference=true`));
      }
      if (ortRuns !== 1 || o.provider_log_seen === false) {
        failures.push(fail('REAL_INFERENCE_WITHOUT_ORT_RUN', `${tag}: real_inference=true requires ort_run_delta=1 and provider log evidence`));
      }
      if (o.matches_heuristic_only === true) {
        failures.push(fail('DISGUISED_FALLBACK_AS_NEURAL', `${tag}: claimed real_inference=true but output matches heuristic fallback`));
      }
    } else {
      if (o.execution_kind === 'neural_inference') {
        failures.push(fail('SUCCESS_CONFLATED_WITH_INFERENCE', `${tag}: execution_kind=neural_inference requires real_inference=true`));
      }
      if (ortRuns !== 0 && o.post_neural_fallback !== true) {
        failures.push(fail('NON_INFERENCE_WITH_ORT_RUN_CONFLICT', `${tag}: real_inference=false conflicted with ort_run_delta=${ortRuns}`));
      }
      if ((o.execution_kind === 'cache_hit_memory' || o.execution_kind === 'cache_hit_disk') && !cacheHit) {
        failures.push(fail('MISSING_INFERENCE_PROVENANCE', `${tag}: cache execution_kind requires cache_hit=true`));
      }
      if (
        (o.execution_kind === 'heuristic_colour_matte' ||
          o.execution_kind === 'fallback_ellipse' ||
          o.execution_kind === 'other_fallback') &&
        !o.fallback_occurred
      ) {
        failures.push(fail('DISGUISED_FALLBACK_AS_NEURAL', `${tag}: ${o.execution_kind} must set fallback_occurred=true`));
      }
    }

    if (o.post_neural_fallback === true && (!o.fallback_occurred || o.fallback_kind !== 'fallback_ellipse')) {
      failures.push(fail('DISGUISED_FALLBACK_AS_NEURAL', `${tag}: post-neural centre ellipse must disclose fallback_occurred=true & fallback_kind=fallback_ellipse`));
    }
  }

  return { ok: failures.length === 0, failures };
}

// ---------------------------------------------------------------------------
// G3. Actual Model, Backend, Provider & EP Device Index (No LUID Required)
// ---------------------------------------------------------------------------

export function validateActualExecutionIdentity(records) {
  const failures = [];
  if (!Array.isArray(records) || records.length === 0) {
    return { ok: false, failures: [fail('MISSING_ACTUAL_MODEL_IDENTITY', 'execution identity records required')] };
  }

  for (let i = 0; i < records.length; i += 1) {
    const r = records[i];
    const tag = r?.id ?? `id#${i + 1}`;
    if (!r || typeof r !== 'object') {
      failures.push(fail('MISSING_ACTUAL_MODEL_IDENTITY', `${tag}: invalid record`));
      continue;
    }

    const isLegacyUnknown = r.cache_hit === true && r.provenance_status === 'legacy_unknown';
    const isNeural = r.real_inference === true || (r.cache_hit === true && r.origin_is_neural === true && !isLegacyUnknown);

    if (isNeural) {
      if (!isNonEmptyString(r.actual_model)) {
        failures.push(fail('MISSING_ACTUAL_MODEL_IDENTITY', `${tag}: actual_model required`));
      }
      if (!isNonEmptyString(r.actual_backend) || r.actual_backend === 'none') {
        failures.push(fail('MISSING_ACTUAL_BACKEND', `${tag}: actual_backend required`));
      }
      if (!isNonEmptyString(r.actual_provider) || r.actual_provider === 'none' || isUnknownMarker(r.actual_provider)) {
        failures.push(fail('MISSING_ACTUAL_PROVIDER', `${tag}: actual_provider required`));
      }
      if (GPU_PROVIDERS.has(r.actual_provider)) {
        if (!isValidGpuDeviceId(r.actual_device_id)) {
          failures.push(fail('MISSING_ACTUAL_DEVICE_ID', `${tag}: GPU provider ${r.actual_provider} requires integer actual_device_id in 0..15, got ${JSON.stringify(r.actual_device_id)}`));
        }
        if (isValidGpuDeviceId(r.expected_ep_device_id) && r.actual_device_id !== r.expected_ep_device_id) {
          failures.push(fail('ACTUAL_IDENTITY_CONTRADICTS_RUNTIME_EVIDENCE', `${tag}: actual_device_id=${r.actual_device_id} != EP device_id=${r.expected_ep_device_id}`));
        }
      } else if (r.actual_provider === 'CPU') {
        if (!hasNoGpuDeviceId(r.actual_device_id)) {
          failures.push(fail('CPU_REPORTED_GPU_DEVICE_ID', `${tag}: CPU execution must not report GPU device_id (${JSON.stringify(r.actual_device_id)})`));
        }
      }
    }

    if (isNonEmptyString(r.observed_log_provider) && isNonEmptyString(r.actual_provider) && r.actual_provider !== r.observed_log_provider) {
      failures.push(fail('ACTUAL_IDENTITY_CONTRADICTS_RUNTIME_EVIDENCE', `${tag}: claimed provider=${r.actual_provider} != log ${r.observed_log_provider}`));
    }
    if (isNonEmptyString(r.expected_model) && isNonEmptyString(r.actual_model) && r.actual_model !== r.expected_model) {
      failures.push(fail('MODEL_SWITCH_IDENTITY_STALE', `${tag}: actual_model=${r.actual_model} != expected ${r.expected_model}`));
    }
    if (r.observed_log_provider === 'CPU' && r.requested_ep && r.requested_ep !== 'cpu') {
      if (r.actual_provider !== 'CPU' || !hasNoGpuDeviceId(r.actual_device_id)) {
        failures.push(fail('REQUESTED_VS_ACTUAL_CONFLATION', `${tag}: requested ${r.requested_ep} ran on CPU but reported provider=${r.actual_provider} device_id=${r.actual_device_id}`));
      }
    }

    if (r.post_default_release_status && typeof r.post_default_release_status === 'object') {
      const st = r.post_default_release_status;
      const devOk = GPU_PROVIDERS.has(st.last_actual_provider)
        ? isValidGpuDeviceId(st.last_actual_device_id)
        : st.last_actual_provider === 'CPU'
          ? hasNoGpuDeviceId(st.last_actual_device_id)
          : false;
      if (
        !isNonEmptyString(st.last_actual_model) ||
        !isNonEmptyString(st.last_actual_backend) ||
        st.last_actual_backend === 'none' ||
        !isNonEmptyString(st.last_actual_provider) ||
        st.last_actual_provider === 'none' ||
        !devOk ||
        (isNonEmptyString(r.actual_provider) && st.last_actual_provider !== r.actual_provider)
      ) {
        failures.push(fail('PROVENANCE_ERASED_AFTER_RELEASE', `${tag}: default post-call release erased or altered last-execution provenance`));
      }
    }
  }

  return { ok: failures.length === 0, failures };
}

// ---------------------------------------------------------------------------
// G4. Auto & Explicit-EP GPU->CPU Fallback vs Explicit CPU
// ---------------------------------------------------------------------------

export function validateAutoCpuFallback(section) {
  const failures = [];
  if (!section || typeof section !== 'object') {
    return { ok: false, failures: [fail('MISSING_AUTO_CPU_SECTION', 'auto_cpu section required')] };
  }

  // Under ai_runtime.cpp:348 (allow_fallback=true), both ep_preference="auto" and explicit GPU EP
  // (e.g. "dml") may fall back to CPU on open/run failure and must disclose ep_cpu honestly.
  const fbCases = Array.isArray(section.cpu_fallback_cases) ? section.cpu_fallback_cases : [];
  if (fbCases.length === 0) {
    failures.push(fail('MISSING_AUTO_CPU_CASE', 'at least one GPU->CPU fallback case required'));
  }
  for (let i = 0; i < fbCases.length; i += 1) {
    const c = fbCases[i];
    const tag = c?.id ?? `cpu_fb#${i + 1}`;
    if (c.ok !== true) {
      failures.push(fail('AUTO_CPU_SILENT_FALLBACK', `${tag}: GPU->CPU fallback failed instead of completing on CPU`));
      continue;
    }
    if (c.actual_provider !== 'CPU' || !hasNoGpuDeviceId(c.actual_device_id)) {
      failures.push(fail('AUTO_CPU_MISREPORTED_AS_GPU', `${tag}: CPU fallback reported provider=${c.actual_provider}, device_id=${c.actual_device_id}`));
    }
    if (c.real_inference !== true || c.execution_kind !== 'neural_inference' || Number(c.ort_run_delta ?? 0) !== 1) {
      failures.push(fail('AUTO_CPU_MISLABELED_AS_HEURISTIC', `${tag}: GPU->CPU neural fallback must report real_inference=true & ort_run_delta=1`));
    }
    if (c.fallback_occurred !== true || c.fallback_kind !== 'ep_cpu') {
      failures.push(fail('AUTO_CPU_SILENT_FALLBACK', `${tag}: GPU->CPU fallback must set fallback_occurred=true & fallback_kind=ep_cpu`));
    }
    if (!isNonEmptyString(c.fallback_reason)) {
      failures.push(fail('AUTO_CPU_MISSING_REASON', `${tag}: GPU->CPU fallback missing fallback_reason`));
    }
    if (!isFiniteNumber(c.cpu_reference_iou) || c.cpu_reference_iou < TOLERANCES.autoCpuMinIoU) {
      failures.push(fail('AUTO_CPU_QUALITY_DIVERGENCE', `${tag}: CPU fallback IoU=${c.cpu_reference_iou} < ${TOLERANCES.autoCpuMinIoU}`));
    }
  }

  const explicitCpu = section.explicit_cpu_case;
  if (!explicitCpu || typeof explicitCpu !== 'object') {
    failures.push(fail('MISSING_EXPLICIT_CPU_CASE', 'explicit_cpu_case required'));
  } else {
    if (explicitCpu.ok !== true || explicitCpu.actual_provider !== 'CPU' || explicitCpu.real_inference !== true || !hasNoGpuDeviceId(explicitCpu.actual_device_id)) {
      failures.push(fail('AUTO_CPU_MISREPORTED_AS_GPU', 'explicit ep_preference=cpu must execute neural inference on CPU with actual_device_id=null'));
    }
    if (explicitCpu.fallback_occurred === true || (explicitCpu.fallback_kind && explicitCpu.fallback_kind !== 'none')) {
      failures.push(fail('EXPLICIT_CPU_MISLABELED_AS_FALLBACK', 'explicit ep_preference=cpu must set fallback_occurred=false & fallback_kind=none'));
    }
  }

  return { ok: failures.length === 0, failures };
}

// ---------------------------------------------------------------------------
// G5. Explicit Contract (Existing Real Contract + Config bad_request)
// ---------------------------------------------------------------------------

export function validateExplicitContract(section) {
  const failures = [];
  if (!section || typeof section !== 'object') {
    return { ok: false, failures: [fail('MISSING_EXPLICIT_CONTRACT_SECTION', 'explicit_contract section required')] };
  }

  // Invalid config parameters MUST explicitly return bad_request and preserve state.
  const invalidConfigs = Array.isArray(section.invalid_config_cases) ? section.invalid_config_cases : [];
  if (invalidConfigs.length === 0) {
    failures.push(fail('MISSING_CONTRACT_CASE', 'invalid_config_cases required'));
  }
  for (let i = 0; i < invalidConfigs.length; i += 1) {
    const ic = invalidConfigs[i];
    const tag = ic?.id ?? `invalid_cfg#${i + 1}`;
    if (ic.ok === true) {
      failures.push(fail('INVALID_CONFIG_NOT_REJECTED', `${tag}: invalid config (${ic.param}) accepted/ignored with ok=true`));
    } else if (ic.error_code !== 'bad_request') {
      failures.push(fail('INVALID_CONFIG_WRONG_ERROR_CODE', `${tag}: expected error_code=bad_request, got ${ic.error_code}`));
    }
    if (ic.state_preserved !== true) {
      failures.push(fail('FAULT_362_INVALID_DEVICE_MUTATED_STATE', `${tag}: rejected invalid config mutated runtime state`));
    }
  }

  // Existing PV1 mask_preview without model MUST return engine_error.
  const pv1 = section.pv1_no_model_contract;
  if (!pv1 || typeof pv1 !== 'object') {
    failures.push(fail('MISSING_CONTRACT_CASE', 'pv1_no_model_contract required'));
  } else if (pv1.ok === true || pv1.error_code !== 'engine_error') {
    failures.push(fail('PV1_MISSING_MATTE_NOT_ENGINE_ERROR', `PV1 without model expected ok=false & engine_error, got ok=${pv1.ok} code=${pv1.error_code}`));
  }

  // Existing PV2 fallback & EP fallback MUST disclose fallback explicitly (never silent).
  const pv2 = section.pv2_fallback_disclosure_contract;
  if (!pv2 || typeof pv2 !== 'object') {
    failures.push(fail('MISSING_CONTRACT_CASE', 'pv2_fallback_disclosure_contract required'));
  } else if (
    pv2.ok !== true ||
    pv2.fallback_occurred !== true ||
    !FALLBACK_KINDS.includes(pv2.fallback_kind) ||
    pv2.fallback_kind === 'none' ||
    !isNonEmptyString(pv2.fallback_reason)
  ) {
    failures.push(fail('FALLBACK_WITHOUT_EXPLICIT_DISCLOSURE', 'PV2 fallback succeeded without explicit fallback disclosure'));
  }

  // Existing allow_fallback=true contract on explicit GPU EP (e.g. dml -> CPU) remains intact & disclosed.
  const epFb = section.explicit_ep_cpu_fallback_contract;
  if (!epFb || typeof epFb !== 'object') {
    failures.push(fail('MISSING_CONTRACT_CASE', 'explicit_ep_cpu_fallback_contract required'));
  } else if (
    epFb.ok !== true ||
    epFb.actual_provider !== 'CPU' ||
    epFb.fallback_occurred !== true ||
    epFb.fallback_kind !== 'ep_cpu'
  ) {
    failures.push(fail('FALLBACK_WITHOUT_EXPLICIT_DISCLOSURE', 'explicit GPU EP fallback to CPU did not preserve existing allow_fallback=true contract with ep_cpu disclosure'));
  }

  // hello / capabilities match actual runtime behavior.
  const cap = section.capability_check;
  if (!cap || typeof cap !== 'object' || cap.hello_matches_behavior !== true) {
    failures.push(fail('CAPABILITY_ADVERTISEMENT_MISMATCH', cap?.detail || 'hello/capabilities disagrees with runtime behavior'));
  }

  return { ok: failures.length === 0, failures };
}

// ---------------------------------------------------------------------------
// G6. Heuristic, Centre-Ellipse (Pre- & Post-Neural) and Other Fallbacks
// ---------------------------------------------------------------------------

export function validateHeuristicAndOtherFallbacks(section) {
  const failures = [];
  if (!section || typeof section !== 'object') {
    return { ok: false, failures: [fail('MISSING_HEURISTIC_SECTION', 'heuristic_and_other_fallbacks section required')] };
  }

  const cases = Array.isArray(section.cases) ? section.cases : [];
  const requiredKinds = new Set(['heuristic_colour_matte', 'fallback_ellipse', 'post_neural_ellipse', 'other_fallback']);
  const seenKinds = new Set();

  for (let i = 0; i < cases.length; i += 1) {
    const c = cases[i];
    const tag = c?.id ?? `fallback#${i + 1}`;
    if (c.case_type) seenKinds.add(c.case_type);

    // Independent mathematical anti-disguised-ellipse detector.
    if (c.coverage_bytes instanceof Uint8Array && isFiniteNumber(c.width) && isFiniteNumber(c.height)) {
      const refEllipse = buildCentreEllipseMask(c.width, c.height);
      const ellipseIoU = computeBinaryIoU(c.coverage_bytes, refEllipse);
      if (c.off_centre_scene === true && ellipseIoU >= TOLERANCES.centreEllipseMatchIoU && c.fallback_occurred !== true) {
        failures.push(fail('UNANNOUNCED_CENTRE_ELLIPSE_SUBSTITUTION', `${tag}: coverage matches 60%x76% centre ellipse (IoU=${ellipseIoU.toFixed(4)}) while claiming fallback_occurred=false`));
      }
    } else if (
      isFiniteNumber(c.centre_ellipse_iou) &&
      c.off_centre_scene === true &&
      c.centre_ellipse_iou >= TOLERANCES.centreEllipseMatchIoU &&
      c.fallback_occurred !== true
    ) {
      failures.push(fail('UNANNOUNCED_CENTRE_ELLIPSE_SUBSTITUTION', `${tag}: centre_ellipse_iou=${c.centre_ellipse_iou.toFixed(4)} on off-centre scene with fallback_occurred=false`));
    }

    if (c.case_type === 'heuristic_colour_matte') {
      if (c.real_inference === true || c.execution_kind === 'neural_inference') {
        failures.push(fail('HEURISTIC_DISGUISED_AS_NEURAL', `${tag}: colour matte claimed neural inference`));
      }
      if (c.fallback_occurred !== true || c.fallback_kind !== 'heuristic_colour_matte') {
        failures.push(fail('FALLBACK_KIND_UNSPECIFIED_OR_WRONG', `${tag}: expected fallback_kind=heuristic_colour_matte, got ${c.fallback_kind}`));
      }
    } else if (c.case_type === 'fallback_ellipse') {
      if (c.real_inference === true) {
        failures.push(fail('HEURISTIC_DISGUISED_AS_NEURAL', `${tag}: degenerate centre ellipse claimed real_inference=true`));
      }
      if (c.fallback_occurred !== true || c.fallback_kind !== 'fallback_ellipse') {
        failures.push(fail('FALLBACK_KIND_UNSPECIFIED_OR_WRONG', `${tag}: expected fallback_kind=fallback_ellipse, got ${c.fallback_kind}`));
      }
    } else if (c.case_type === 'post_neural_ellipse') {
      if (c.fallback_occurred !== true || c.fallback_kind !== 'fallback_ellipse' || !isNonEmptyString(c.fallback_reason)) {
        failures.push(fail('POST_NEURAL_ELLIPSE_UNDISCLOSED', `${tag}: post-neural centre ellipse fallback was not disclosed with reason`));
      }
    } else if (c.case_type === 'other_fallback') {
      if (c.ok === true && (c.fallback_occurred !== true || !FALLBACK_KINDS.includes(c.fallback_kind) || c.fallback_kind === 'none')) {
        failures.push(fail('OTHER_FALLBACK_UNDISCLOSED', `${tag}: other fallback succeeded without explicit disclosure`));
      }
    }
  }

  for (const req of requiredKinds) {
    if (!seenKinds.has(req)) {
      failures.push(fail('MISSING_HEURISTIC_CASE', `missing required fallback case_type: ${req}`));
    }
  }

  return { ok: failures.length === 0, failures };
}

// ---------------------------------------------------------------------------
// G7. Cache Provenance: Legacy/Unknown (Direct Miss Allowed), Fresh, Corrupt
// ---------------------------------------------------------------------------

export function validateCacheProvenance(section) {
  const failures = [];
  if (!section || typeof section !== 'object') {
    return { ok: false, failures: [fail('MISSING_CACHE_PROVENANCE_SECTION', 'cache_provenance section required')] };
  }

  // 7a. Legacy disk .crsp (no metadata header): direct miss & recompute OR honest legacy_unknown hit.
  const legacy = section.legacy_disk_entry;
  if (!legacy || typeof legacy !== 'object') {
    failures.push(fail('MISSING_CACHE_CASE', 'legacy_disk_entry case required'));
  } else if (legacy.cache_hit === true) {
    if (legacy.real_inference === true || Number(legacy.ort_run_delta ?? 0) !== 0) {
      failures.push(fail('CACHE_HIT_CLAIMED_AS_REAL_INFERENCE', 'legacy disk cache hit claimed real_inference=true or ort_run_delta!=0'));
    }
    if (legacy.provenance_status !== 'legacy_unknown') {
      failures.push(fail('UNKNOWN_CACHE_ORIGIN_UNDISCLOSED', `legacy disk cache hit must set provenance_status=legacy_unknown, got ${legacy.provenance_status}`));
    }
    if (!isUnknownMarker(legacy.actual_provider) || !hasNoGpuDeviceId(legacy.actual_device_id)) {
      failures.push(
        fail(
          'LEGACY_CACHE_PROVENANCE_FABRICATED',
          `legacy .crsp fabricated provider=${legacy.actual_provider} or device_id=${legacy.actual_device_id}`,
        ),
      );
    }
  } else {
    // Direct miss & recompute: explicitly allowed.
    if (legacy.ok !== true || legacy.real_inference !== true || Number(legacy.ort_run_delta ?? 0) !== 1 || legacy.provenance_status !== 'verified') {
      failures.push(fail('UNKNOWN_CACHE_ORIGIN_UNDISCLOSED', 'legacy .crsp miss must recompute via real inference with verified provenance'));
    }
  }

  // 7b. Fresh disk entry across EP change: preserves origin or misses & recomputes cleanly.
  const crossEp = section.fresh_disk_cross_ep;
  if (!crossEp || typeof crossEp !== 'object') {
    failures.push(fail('MISSING_CACHE_CASE', 'fresh_disk_cross_ep case required'));
  } else if (crossEp.cache_hit === true) {
    if (crossEp.real_inference === true || Number(crossEp.ort_run_delta ?? 0) !== 0) {
      failures.push(fail('CACHE_HIT_CLAIMED_AS_REAL_INFERENCE', 'disk cache hit claimed real_inference=true'));
    }
    if (crossEp.actual_provider !== crossEp.stored_origin_provider) {
      failures.push(fail('CACHE_ORIGIN_OVERWRITTEN_BY_CURRENT_RUNTIME', `disk cache hit overwrote origin provider ${crossEp.stored_origin_provider} with ${crossEp.actual_provider}`));
    }
    if (crossEp.stored_origin_fallback_kind && crossEp.fallback_kind !== crossEp.stored_origin_fallback_kind) {
      failures.push(fail('CACHE_ORIGIN_OVERWRITTEN_BY_CURRENT_RUNTIME', `disk cache hit lost origin fallback_kind ${crossEp.stored_origin_fallback_kind}`));
    }
  } else if (crossEp.ok !== true || crossEp.real_inference !== true || Number(crossEp.ort_run_delta ?? 0) !== 1) {
    failures.push(fail('CACHE_ORIGIN_OVERWRITTEN_BY_CURRENT_RUNTIME', 'cross-EP disk cache miss must execute real inference cleanly'));
  }

  // 7c. Corrupt/truncated/symlinked .crsp entry: must miss and recover cleanly.
  const corrupt = section.corrupt_disk_entry;
  if (!corrupt || typeof corrupt !== 'object') {
    failures.push(fail('MISSING_CACHE_CASE', 'corrupt_disk_entry case required'));
  } else if (corrupt.cache_hit === true || corrupt.process_crashed === true || corrupt.ok !== true || corrupt.real_inference !== true || Number(corrupt.ort_run_delta ?? 0) !== 1) {
    failures.push(fail('CORRUPT_CACHE_ENTRY_SERVED', 'corrupt .crsp must miss and recover via real inference'));
  }

  // 7d. In-memory mask cache (g_mask_cache) hit provenance & invalidation across EP/device change.
  const memHit = section.memory_mask_cache_hit;
  if (!memHit || typeof memHit !== 'object') {
    failures.push(fail('MISSING_CACHE_CASE', 'memory_mask_cache_hit case required'));
  } else {
    if (memHit.cache_hit !== true || memHit.execution_kind !== 'cache_hit_memory') {
      failures.push(fail('MISSING_INFERENCE_PROVENANCE', 'repeat call must identify cache_hit_memory'));
    }
    if (memHit.real_inference === true || Number(memHit.ort_run_delta ?? 0) !== 0) {
      failures.push(fail('CACHE_HIT_CLAIMED_AS_REAL_INFERENCE', 'memory mask cache hit claimed real_inference=true'));
    }
    if (memHit.origin_provider && memHit.actual_provider !== memHit.origin_provider) {
      failures.push(fail('CACHE_ORIGIN_OVERWRITTEN_BY_CURRENT_RUNTIME', 'memory mask cache hit lost original provider'));
    }
  }

  const memSwitch = section.memory_cache_after_ep_or_device_change;
  if (!memSwitch || typeof memSwitch !== 'object') {
    failures.push(fail('MISSING_CACHE_CASE', 'memory_cache_after_ep_or_device_change case required'));
  } else if (memSwitch.served_stale_cached_mask === true || memSwitch.cache_hit === true) {
    failures.push(fail('MEMORY_CACHE_STALE_ACROSS_EP_OR_DEVICE', 'g_mask_cache served stale mask after EP/device reconfiguration'));
  }

  return { ok: failures.length === 0, failures };
}

// ---------------------------------------------------------------------------
// G8. Recovery After Faults & Model / EP Switching
// ---------------------------------------------------------------------------

export function validateRecoveryAndSwitching(section) {
  const failures = [];
  if (!section || typeof section !== 'object') {
    return { ok: false, failures: [fail('MISSING_RECOVERY_SECTION', 'recovery_and_switching section required')] };
  }

  const checkRecovery = (entry, label, code) => {
    if (!entry || typeof entry !== 'object') {
      failures.push(fail('MISSING_RECOVERY_CASE', `recovery_and_switching.${label} required`));
      return;
    }
    if (entry.ok !== true || entry.real_inference !== true || Number(entry.ort_run_delta ?? 0) !== 1 || entry.matches_reference !== true) {
      failures.push(fail(code, `${label} failed to recover to reference neural inference`));
    }
  };

  checkRecovery(section.after_missing_model, 'after_missing_model', 'RECOVERY_STUCK_AFTER_MISSING_MODEL');
  checkRecovery(section.after_corrupt_model, 'after_corrupt_model', 'RECOVERY_STUCK_AFTER_CORRUPT_MODEL');
  checkRecovery(section.after_same_path_fix, 'after_same_path_fix', 'RECOVERY_STUCK_AFTER_SAME_PATH_FIX');
  checkRecovery(section.after_invalid_device_65535, 'after_invalid_device_65535', 'RECOVERY_FAILED_AFTER_BAD_CONFIG');

  const ms = section.model_switch_roundtrip;
  if (!ms || typeof ms !== 'object') {
    failures.push(fail('MISSING_RECOVERY_CASE', 'model_switch_roundtrip required'));
  } else {
    if (ms.session_reset_on_switch !== true) {
      failures.push(fail('SWITCH_SESSION_NOT_RESET', 'model switch did not release previous session'));
    }
    if (ms.memory_cache_cleared !== true || ms.retouch_cache_cleared !== true) {
      failures.push(fail('SWITCH_STALE_MASK_SERVED', 'model switch did not clear mask/retouch caches'));
    }
    if (!ms.model_a_digest || !ms.model_b_digest || !ms.model_a_roundtrip_digest) {
      failures.push(fail('SWITCH_ROUNDTRIP_MISMATCH', 'model switch roundtrip missing digests'));
    } else {
      if (ms.model_a_digest === ms.model_b_digest) {
        failures.push(fail('SWITCH_STALE_MASK_SERVED', 'switching to Model B served identical mask digest as Model A'));
      }
      if (ms.model_a_digest !== ms.model_a_roundtrip_digest) {
        failures.push(fail('SWITCH_ROUNDTRIP_MISMATCH', 'switching back to Model A did not restore exact reference digest'));
      }
    }
    if (ms.model_b_actual_model === ms.model_a_actual_model) {
      failures.push(fail('MODEL_SWITCH_IDENTITY_STALE', 'actual_model did not change across model switch'));
    }
  }

  const es = section.ep_switch_roundtrip;
  if (!es || typeof es !== 'object') {
    failures.push(fail('MISSING_RECOVERY_CASE', 'ep_switch_roundtrip required'));
  } else {
    const seq = Array.isArray(es.providers) ? es.providers : [];
    if (seq.length !== 3 || seq[0] !== 'DirectML' || seq[1] !== 'CPU' || seq[2] !== 'DirectML') {
      failures.push(fail('EP_SWITCH_PROVIDER_STALE', `expected [DirectML, CPU, DirectML], got ${JSON.stringify(seq)}`));
    }
    if (es.session_reset_on_switch !== true) {
      failures.push(fail('SWITCH_SESSION_NOT_RESET', 'EP switch did not reset active session'));
    }
    if (es.served_stale_mask === true) {
      failures.push(fail('SWITCH_STALE_MASK_SERVED', 'EP switch served stale cached mask from previous EP'));
    }
    if (es.roundtrip_matches_reference !== true) {
      failures.push(fail('SWITCH_ROUNDTRIP_MISMATCH', 'EP switch roundtrip diverged from reference'));
    }
  }

  return { ok: failures.length === 0, failures };
}

// ---------------------------------------------------------------------------
// G9. Failure & Cancellation Must Not Pollute Both Caches & State
// ---------------------------------------------------------------------------

export function validateNoPollutionOnFailureOrCancel(section) {
  const failures = [];
  if (!section || typeof section !== 'object') {
    return { ok: false, failures: [fail('MISSING_POLLUTION_SECTION', 'no_pollution_on_failure_or_cancel section required')] };
  }

  const scenarios = Array.isArray(section.scenarios) ? section.scenarios : [];
  const required = new Set([
    'missing_model',
    'corrupt_model',
    'invalid_device_65535',
    'rpc_cancel',
    'process_cancel',
  ]);
  const seen = new Set();

  for (let i = 0; i < scenarios.length; i += 1) {
    const sc = scenarios[i];
    const tag = sc?.scenario ?? `scenario#${i + 1}`;
    if (sc?.scenario) seen.add(sc.scenario);
    const isCancel = sc.scenario === 'rpc_cancel' || sc.scenario === 'process_cancel';

    if (Number(sc.memory_mask_cache_entries_added ?? 0) > 0 || sc.memory_mask_cache_polluted === true) {
      failures.push(fail(isCancel ? 'CANCEL_POLLUTED_CACHE_OR_STATE' : 'MEMORY_MASK_CACHE_POLLUTED_BY_FAILURE', `${tag}: polluted g_mask_cache`));
    }
    if (sc.retouch_subject_cache_polluted === true) {
      failures.push(fail(isCancel ? 'CANCEL_POLLUTED_CACHE_OR_STATE' : 'RETOUCH_SUBJECT_CACHE_POLLUTED', `${tag}: polluted retouch_subject_prob`));
    }
    if (Number(sc.disk_cache_new_files ?? 0) > 0 || sc.disk_cache_polluted === true) {
      failures.push(fail(isCancel ? 'CANCEL_POLLUTED_CACHE_OR_STATE' : 'DISK_PREDICTION_CACHE_POLLUTED_BY_FALLBACK_OR_FAILURE', `${tag}: wrote to subjects-v1 disk cache`));
    }
    if (Number(sc.disk_cache_orphan_tmp_files ?? 0) > 0 || Number(sc.disk_cache_corrupt_files ?? 0) > 0) {
      failures.push(fail('DISK_CACHE_CORRUPT_OR_ORPHAN_TMP', `${tag}: orphan_tmp=${sc.disk_cache_orphan_tmp_files}, corrupt=${sc.disk_cache_corrupt_files}`));
    }
    if (sc.existing_valid_disk_cache_intact === false) {
      failures.push(fail('EXISTING_VALID_CACHE_CORRUPTED', `${tag}: pre-existing valid .crsp entry was corrupted`));
    }
    if (sc.runtime_state_clean !== true || sc.subsequent_valid_call_matches_reference !== true) {
      failures.push(fail(isCancel ? 'CANCEL_POLLUTED_CACHE_OR_STATE' : 'RUNTIME_STATE_POLLUTED_BY_FAILURE', `${tag}: left dirty/poisoned state or broke subsequent valid call`));
    }
    if (sc.scenario === 'rpc_cancel') {
      if (sc.cancel_error_code !== 'cancelled' || !isFiniteNumber(sc.cancel_ack_ms) || sc.cancel_ack_ms > TOLERANCES.maxCancelAckMs) {
        failures.push(fail('CANCEL_POLLUTED_CACHE_OR_STATE', `rpc_cancel invalid ack (code=${sc.cancel_error_code}, ms=${sc.cancel_ack_ms})`));
      }
    }
    if (isCancel && Number(sc.orphan_processes ?? 0) !== 0) {
      failures.push(fail('CANCEL_ORPHAN_PROCESS', `${tag}: left ${sc.orphan_processes} orphan process(es)`));
    }
  }

  for (const req of required) {
    if (!seen.has(req)) {
      failures.push(fail('MISSING_POLLUTION_SCENARIO', `missing required no-pollution scenario: ${req}`));
    }
  }

  return { ok: failures.length === 0, failures };
}

// ---------------------------------------------------------------------------
// G10. Legacy Client Compatibility & Real Consumers
// ---------------------------------------------------------------------------

export function validateLegacyAndRealConsumers(section) {
  const failures = [];
  if (!section || typeof section !== 'object') {
    return { ok: false, failures: [fail('MISSING_LEGACY_CONSUMERS_SECTION', 'legacy_and_real_consumers section required')] };
  }

  const leg = section.legacy_client;
  if (!leg || typeof leg !== 'object') {
    failures.push(fail('LEGACY_REQUEST_BROKEN', 'legacy_client check required'));
  } else {
    if (leg.old_requests_accepted !== true || leg.unconfigured_startup_ok !== true) {
      failures.push(fail('LEGACY_REQUEST_BROKEN', 'legacy RPC requests or unconfigured startup broke'));
    }
    if (leg.legacy_response_fields_intact !== true || leg.additive_fields_safe_for_legacy_parser !== true) {
      failures.push(fail('LEGACY_RESPONSE_SHAPE_BROKEN', 'legacy response shape broke or new fields were non-additive'));
    }
    if (leg.mask_preview_payload_exact !== true) {
      failures.push(fail('LEGACY_PAYLOAD_SIZE_MISMATCH', 'mask_preview payload byteLength != width * height'));
    }
  }

  const rc = section.real_consumers;
  if (!rc || typeof rc !== 'object') {
    failures.push(fail('REAL_CONSUMER_MASK_PREVIEW_INCONSISTENT', 'real_consumers section required'));
  } else {
    if (rc.mask_preview_consistent !== true) {
      failures.push(fail('REAL_CONSUMER_MASK_PREVIEW_INCONSISTENT', 'mask_preview / MaskCoverageOverlay consumer inconsistent'));
    }
    if (rc.render_view_pv2_consistent !== true || rc.render_view_pv1_consistent !== true ||
        rc.export_frame_consistent !== true || rc.prepare_linear_view_consistent !== true) {
      failures.push(fail('REAL_CONSUMER_RENDER_OR_EXPORT_INCONSISTENT', 'render_view / export_frame / prepare_linear_view consumer inconsistent'));
    }
    if (rc.optical_dodge_burn_fails_explicitly_without_matte !== true) {
      failures.push(fail('REAL_CONSUMER_OPTICAL_DODGE_BURN_SILENT_DROP', 'opticalDodgeBurn silently dropped or substituted full-frame mask when no matte available'));
    }
    if (rc.retouch_consistent !== true) {
      failures.push(fail('REAL_CONSUMER_RETOUCH_UNEXPECTED_BEHAVIOR', 'retouch consumer behavior inconsistent or polluted'));
    }
    if (rc.tauri_verify_ai_configuration_ok !== true || rc.settings_ai_status_display_ok !== true) {
      failures.push(fail('REAL_CONSUMER_TAURI_CONFIG_VERIFY_BROKEN', 'Tauri verify_ai_configuration or Settings AI status broken'));
    }
    if (rc.protocol_docs_and_types_synced !== true) {
      failures.push(fail('PROTOCOL_SYNC_DRIFT', 'API-SPEC, HOST-PROTOCOL.md, protocol.ts, and live hello/capabilities out of sync'));
    }
  }

  return { ok: failures.length === 0, failures };
}

// ---------------------------------------------------------------------------
// G11. Normal-Chain Pixel Preservation & Default Release (Arm A)
// ---------------------------------------------------------------------------

export function validateNormalChainAndDefaultRelease(section) {
  const failures = [];
  if (!section || typeof section !== 'object') {
    return { ok: false, failures: [fail('MISSING_NORMAL_CHAIN_SECTION', 'normal_chain_and_default_release section required')] };
  }

  const pix = section.pixel_preservation;
  if (!pix || typeof pix !== 'object') {
    failures.push(fail('NORMAL_CHAIN_PIXEL_DRIFT', 'pixel_preservation metrics required'));
  } else {
    if (pix.coverage_bytes instanceof Uint8Array && pix.reference_coverage_bytes instanceof Uint8Array) {
      const cmp = compareCoverageBytes(pix.coverage_bytes, pix.reference_coverage_bytes);
      if (!cmp.valid || cmp.iou < TOLERANCES.normalCoverageMinIoU || cmp.maxByteDiff > TOLERANCES.normalCoverageMaxByteDiff) {
        failures.push(fail('NORMAL_CHAIN_COVERAGE_DRIFT', `coverage diverged: IoU=${cmp.iou}, maxByteDiff=${cmp.maxByteDiff}`));
      }
    } else {
      if (!isFiniteNumber(pix.coverage_iou) || pix.coverage_iou < TOLERANCES.normalCoverageMinIoU ||
          !isFiniteNumber(pix.coverage_max_byte_diff) || pix.coverage_max_byte_diff > TOLERANCES.normalCoverageMaxByteDiff) {
        failures.push(fail('NORMAL_CHAIN_COVERAGE_DRIFT', `coverage_iou=${pix.coverage_iou}, max_byte_diff=${pix.coverage_max_byte_diff}`));
      }
    }
    if (pix.prob_max_abs_diff !== undefined && (!isFiniteNumber(pix.prob_max_abs_diff) || pix.prob_max_abs_diff > TOLERANCES.probMaxAbsDiff)) {
      failures.push(fail('NORMAL_CHAIN_PROB_DRIFT', `prob_max_abs_diff=${pix.prob_max_abs_diff} > ${TOLERANCES.probMaxAbsDiff}`));
    }
    if (pix.prob_mean_abs_diff !== undefined && (!isFiniteNumber(pix.prob_mean_abs_diff) || pix.prob_mean_abs_diff > TOLERANCES.probMeanAbsDiff)) {
      failures.push(fail('NORMAL_CHAIN_PROB_DRIFT', `prob_mean_abs_diff=${pix.prob_mean_abs_diff} > ${TOLERANCES.probMeanAbsDiff}`));
    }
    if (pix.render_view_max_pixel_diff !== 0 || pix.export_frame_max_pixel_diff !== 0) {
      failures.push(fail('NORMAL_CHAIN_PIXEL_DRIFT', `render_view=${pix.render_view_max_pixel_diff}, export_frame=${pix.export_frame_max_pixel_diff} (expected 0)`));
    }
    if (pix.distinct_inputs_produce_distinct_outputs !== true) {
      failures.push(fail('NORMAL_CHAIN_STALE_ACROSS_INPUTS', 'distinct synthetic inputs produced identical outputs'));
    }
  }

  const rel = section.default_release;
  if (!rel || typeof rel !== 'object') {
    failures.push(fail('DEFAULT_RELEASE_REGRESSED', 'default_release verification required'));
  } else {
    if (rel.keep_segmenter_env_set === true || rel.session_unloaded_after_call !== true ||
        rel.ai_status_loaded_after_call !== false || !isFiniteNumber(rel.release_ms) || rel.release_ms <= 0) {
      failures.push(fail('DEFAULT_RELEASE_REGRESSED', 'default GPU inference must immediately unload ORT session (loaded=false, release_ms > 0)'));
    }
    if (rel.last_execution_provenance_retained !== true) {
      failures.push(fail('DEFAULT_RELEASE_ERASED_PROVENANCE', 'default release erased last-execution model/backend/provider/device_id'));
    }
  }

  const opt = section.opt_in_resident;
  if (!opt || typeof opt !== 'object' || opt.loaded_while_resident !== true ||
      opt.explicit_unload_count !== 1 || opt.loaded_after_explicit_unload !== false) {
    failures.push(fail('OPT_IN_RESIDENT_OR_UNLOAD_BROKEN', 'CLEARROLL_AI_KEEP_SEGMENTER=1 residency or explicit ai_unload failed'));
  }

  return { ok: failures.length === 0, failures };
}

// ---------------------------------------------------------------------------
// G12. Isolation & Privacy Gate
// ---------------------------------------------------------------------------

const PRIVACY_PATTERNS = [
  { name: 'windows_user_path', re: /[A-Za-z]:\\Users\\(?!<|user\b|me\b|you\b)[A-Za-z0-9._-]+/i },
  { name: 'posix_user_path', re: /\/(?:Users|home)\/(?!<|user\b|me\b|you\b)[A-Za-z0-9._-]+/i },
  { name: 'unc_path', re: /\\\\[A-Za-z0-9._-]+\\[A-Za-z0-9$._-]+/ },
  { name: 'windows_hostname', re: /\b(?:DESKTOP|LAPTOP)-[A-Z0-9]{5,}\b/ },
  { name: 'local_proxy', re: /127\.0\.0\.1:(?:17890|7890|10809)\b/ },
  { name: 'private_agents_file', re: /AGENTS\.local\.md/i },
  { name: 'raw_photo_filename', re: /\b[A-Za-z0-9_-]+\.(?:cr2|cr3|nef|arw|raf|dng|orf|rw2)\b/i },
  { name: 'secret_token', re: /\b(?:ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16}|sk-[A-Za-z0-9]{24,})\b/ },
  { name: 'private_key', re: /-----BEGIN (?:RSA |EC |OPENSSH |PGP )?PRIVATE KEY-----/ },
];

export function scanPrivacyLeaks(value, path = '$') {
  const leaks = [];
  if (typeof value === 'string') {
    for (const rule of PRIVACY_PATTERNS) {
      if (rule.re.test(value)) leaks.push(fail('PRIVACY_LEAK', `${path} matched ${rule.name}`));
    }
    return leaks;
  }
  if (Array.isArray(value)) {
    for (let i = 0; i < value.length; i += 1) leaks.push(...scanPrivacyLeaks(value[i], `${path}[${i}]`));
    return leaks;
  }
  if (value && typeof value === 'object' && !(value instanceof Uint8Array)) {
    for (const [k, v] of Object.entries(value)) {
      if (/^(?:exif|gps|serial_number|owner_name|camera_serial|raw_pixels)$/i.test(k)) {
        leaks.push(fail('PRIVACY_LEAK', `${path}.${k} uses forbidden private key`));
      }
      leaks.push(...scanPrivacyLeaks(v, `${path}.${k}`));
    }
  }
  return leaks;
}

export function validateIsolationAndPrivacy(bundle) {
  const failures = [];
  const iso = bundle?.isolation;
  if (!iso || typeof iso !== 'object') {
    failures.push(fail('MISSING_ISOLATION_ATTESTATION', 'bundle.isolation attestation required'));
  } else {
    for (const key of ['isolated_data_dirs', 'synthetic_only', 'user_data_untouched', 'network_blocked', 'system_unmodified']) {
      if (iso[key] !== true) failures.push(fail('ISOLATION_VIOLATION', `${key} must be true`));
    }
  }
  failures.push(...scanPrivacyLeaks(bundle));
  return { ok: failures.length === 0, failures };
}

// ---------------------------------------------------------------------------
// Master Acceptance Judge
// ---------------------------------------------------------------------------

export function evaluateFallbackAcceptance(rawBundle, fieldMap = {}) {
  const bundle = adaptCandidateBundle(rawBundle, fieldMap);
  const evidenceFailures = [];
  const functionalFailures = [];

  if (!bundle || typeof bundle !== 'object') {
    return {
      task_id: TASK_ID,
      baseline_commit: BASELINE_COMMIT,
      verdict: 'incomplete_or_invalid_evidence',
      ok: false,
      probes_executed: [],
      missing_probes: [...REQUIRED_PROBES],
      functional_failures: [],
      evidence_failures: [fail('INVALID_BUNDLE', 'bundle must be a JSON object')],
      gates: {},
    };
  }

  const executed = Array.isArray(bundle.probes_executed) ? bundle.probes_executed : [];
  const executedSet = new Set(executed);
  const missingProbes = REQUIRED_PROBES.filter((id) => !executedSet.has(id));
  if (missingProbes.length > 0) {
    evidenceFailures.push(fail('MISSING_REQUIRED_PROBES', `missing probes: ${missingProbes.join(', ')}`));
  }

  const g12 = validateIsolationAndPrivacy(bundle);
  evidenceFailures.push(...g12.failures);

  const gates = {
    fault_362: validateFault362Suite(bundle.fault_362),
    inference_provenance: validateInferenceProvenance(bundle.inference_provenance),
    actual_execution_identity: validateActualExecutionIdentity(bundle.actual_execution_identity),
    auto_cpu: validateAutoCpuFallback(bundle.auto_cpu),
    explicit_contract: validateExplicitContract(bundle.explicit_contract),
    heuristic_and_other_fallbacks: validateHeuristicAndOtherFallbacks(bundle.heuristic_and_other_fallbacks),
    cache_provenance: validateCacheProvenance(bundle.cache_provenance),
    recovery_and_switching: validateRecoveryAndSwitching(bundle.recovery_and_switching),
    no_pollution_on_failure_or_cancel: validateNoPollutionOnFailureOrCancel(bundle.no_pollution_on_failure_or_cancel),
    legacy_and_real_consumers: validateLegacyAndRealConsumers(bundle.legacy_and_real_consumers),
    normal_chain_and_default_release: validateNormalChainAndDefaultRelease(bundle.normal_chain_and_default_release),
    isolation_and_privacy: g12,
  };

  for (const [name, res] of Object.entries(gates)) {
    if (name === 'isolation_and_privacy') continue;
    for (const f of res.failures) {
      if (f.code.startsWith('MISSING_') && !f.code.includes('REASON') && !f.code.includes('ACTUAL_') && !f.code.includes('INFERENCE_PROVENANCE')) {
        evidenceFailures.push(f);
      } else {
        functionalFailures.push(f);
      }
    }
  }

  let verdict = 'accept_candidate';
  if (functionalFailures.length > 0) {
    verdict = 'reject_candidate';
  } else if (evidenceFailures.length > 0) {
    verdict = 'incomplete_or_invalid_evidence';
  }

  return {
    task_id: TASK_ID,
    baseline_commit: BASELINE_COMMIT,
    candidate_commit: bundle.candidate_commit ?? null,
    verdict,
    ok: verdict === 'accept_candidate',
    probes_executed: executed,
    missing_probes: missingProbes,
    functional_failures: functionalFailures,
    evidence_failures: evidenceFailures,
    gates: Object.fromEntries(
      Object.entries(gates).map(([k, v]) => [k, { ok: v.ok, failure_count: v.failures.length, codes: v.failures.map((x) => x.code) }]),
    ),
  };
}
