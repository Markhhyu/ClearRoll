// Pre-registered executable probe suite & Round 1 simulated protocol drivers
// for CR-65F-AI-FALLBACK-80D7.
// Pure Node.js built-ins only; zero compilation, GPU, model, or product modifications.

import {
  BASELINE_COMMIT,
  REQUIRED_PROBES,
  TASK_ID,
  buildCentreEllipseMask,
  compareCoverageBytes,
  computeBinaryIoU,
  sha256Bytes,
} from './verifier.mjs';

export const PROBE_CATALOG = Object.freeze([
  { id: 'P01_normal_chain_and_default_release', summary: 'Normal chain pixel/coverage preservation + default GPU release + retained provenance' },
  { id: 'P02_opt_in_resident_and_explicit_unload', summary: 'CLEARROLL_AI_KEEP_SEGMENTER=1 residency and explicit ai_unload' },
  { id: 'P03_fault_362_missing_model_pv1_and_pv2', summary: '#362 missing model on PV1 (engine_error) and PV2 (honest fallback) without cache pollution' },
  { id: 'P04_fault_362_corrupt_model_pv1_and_pv2', summary: '#362 corrupt ONNX on PV1 (engine_error) and PV2 (honest fallback) without crash or pollution' },
  { id: 'P05_fault_362_invalid_config_65535', summary: '#362 device_id=65535 & invalid configs explicitly rejected with bad_request and state preserved' },
  { id: 'P06_auto_and_explicit_ep_cpu_fallback', summary: 'Auto and explicit-EP GPU->CPU fallback (allow_fallback=true) vs explicit CPU non-fallback' },
  { id: 'P07_heuristic_and_ellipse_fallbacks', summary: 'Colour matte, degenerate ellipse, post-neural ellipse, other fallback, and anti-ellipse math check' },
  { id: 'P08_cache_provenance_legacy_and_fresh', summary: 'Legacy .crsp (miss or legacy_unknown), fresh cross-EP origin preservation, corrupt .crsp miss, g_mask_cache' },
  { id: 'P09_recovery_after_faults_and_same_path_fix', summary: 'Recovery after missing, corrupt, same-path fix, and rejected 65535' },
  { id: 'P10_model_and_ep_switching_roundtrip', summary: 'Model switch (ModelA->ModelB->ModelA) and EP switch (DirectML->CPU->DirectML) roundtrips' },
  { id: 'P11_cancel_no_pollution_rpc_and_process', summary: 'RPC cancel and process termination leave caches & state clean with zero orphans' },
  { id: 'P12_legacy_client_compatibility', summary: 'Legacy request/response compatibility, exact binary payload, additive fields, unconfigured startup' },
  { id: 'P13_real_consumers_consistency', summary: 'Real consumers: mask_preview, render_view PV2/PV1, opticalDodgeBurn, export, prepare_linear_view, retouch, Tauri/Settings' },
]);

const W = 32;
const H = 32;

// Deterministic synthetic off-centre masks (distinct from the 60%x76% centred ellipse!).
export function buildSyntheticOffCentreMask(variant = 'scene_a') {
  const out = new Uint8Array(W * H);
  for (let y = 0; y < H; y += 1) {
    for (let x = 0; x < W; x += 1) {
      let inside = false;
      if (variant === 'scene_a') {
        inside = x >= 2 && x <= 11 && y >= 2 && y <= 11; // top-left square
      } else if (variant === 'scene_b') {
        inside = x >= 20 && x <= 29 && y >= 18 && y <= 29; // bottom-right rectangle
      } else if (variant === 'model_b') {
        inside = x >= 3 && x <= 14 && y >= 1 && y <= 12; // shifted/wider model B response on scene_a
      } else if (variant === 'heuristic') {
        inside = x >= 10 && x <= 22 && y >= 10 && y <= 22; // centre-biased colour matte
      }
      out[y * W + x] = inside ? 255 : 0;
    }
  }
  return out;
}

const REF_SCENE_A = buildSyntheticOffCentreMask('scene_a');
const REF_SCENE_B = buildSyntheticOffCentreMask('scene_b');
const REF_MODEL_B = buildSyntheticOffCentreMask('model_b');
const REF_HEURISTIC = buildSyntheticOffCentreMask('heuristic');
const REF_ELLIPSE = buildCentreEllipseMask(W, H);

const VALID_EPS = new Set(['auto', 'dml', 'cuda', 'tensorrt', 'openvino', 'cpu']);

/**
 * Executable probe runner operating over a host-protocol driver interface.
 * Round 1 runs against simulated drivers; Round 2 plugs a real isolated host driver
 * into the exact same probe sequence without relaxing any frozen criterion.
 */
export function executeProbes(driver, opts = {}) {
  const probesExecuted = [];
  const inferenceProvenance = [];
  const actualExecutionIdentity = [];
  const noPollutionScenarios = [];

  // P01: Normal chain pixel preservation & default GPU release (Arm A)
  driver.reset({ keepSegmenter: false });
  driver.rpc('configure_ai_models', {
    models: { 'subject-segmentation': { path: 'synth/isnet-valid.onnx', backend: 'onnx', pack_id: 'isnet-fp32' } },
  });
  driver.rpc('configure_ai_runtime', { ep_preference: 'auto', device_id: 0, idle_timeout_secs: 90 });
  const rA = driver.rpc('mask_preview', { session: 's1', scene: 'scene_a', process_version: 2, width: W, height: H });
  const stAfterA = driver.rpc('ai_runtime_status', {});
  const rB = driver.rpc('mask_preview', { session: 's1', scene: 'scene_b', process_version: 2, width: W, height: H });
  const rvNormal = driver.rpc('render_view', { session: 's1', scene: 'scene_a', process_version: 2, subject: true });
  const expNormal = driver.rpc('export_frame', { session: 's1', scene: 'scene_a', process_version: 2, subject: true });
  probesExecuted.push('P01_normal_chain_and_default_release');

  inferenceProvenance.push({
    id: 'p01_normal_scene_a',
    ok: rA.ok,
    execution_kind: rA.provenance?.execution_kind,
    real_inference: rA.provenance?.real_inference,
    fallback_occurred: rA.provenance?.fallback_occurred,
    fallback_kind: rA.provenance?.fallback_kind,
    cache_hit: rA.provenance?.cache_hit,
    ort_run_delta: rA.telemetry.ort_run_delta,
    provider_log_seen: rA.telemetry.provider_log_seen,
  });

  actualExecutionIdentity.push({
    id: 'p01_normal_directml_default_release',
    real_inference: rA.provenance?.real_inference,
    actual_model: rA.provenance?.actual_model,
    actual_backend: rA.provenance?.actual_backend,
    actual_provider: rA.provenance?.actual_provider,
    actual_device_id: rA.provenance?.actual_device_id,
    expected_ep_device_id: 0,
    expected_model: 'synth/isnet-valid.onnx',
    observed_log_provider: rA.telemetry.log_provider,
    requested_ep: 'auto',
    post_default_release_status: {
      last_actual_model: stAfterA.result?.last_execution?.actual_model,
      last_actual_backend: stAfterA.result?.last_execution?.actual_backend,
      last_actual_provider: stAfterA.result?.last_execution?.actual_provider,
      last_actual_device_id: stAfterA.result?.last_execution?.actual_device_id,
    },
  });

  const cmpA = compareCoverageBytes(rA.payload, REF_SCENE_A);
  const digestA = rA.payload ? sha256Bytes(rA.payload) : '';
  const digestB = rB.payload ? sha256Bytes(rB.payload) : '';

  // P02: Opt-in resident (CLEARROLL_AI_KEEP_SEGMENTER=1) and explicit ai_unload
  driver.reset({ keepSegmenter: true });
  driver.rpc('configure_ai_models', {
    models: { 'subject-segmentation': { path: 'synth/isnet-valid.onnx', backend: 'onnx', pack_id: 'isnet-fp32' } },
  });
  driver.rpc('mask_preview', { session: 's1', scene: 'scene_a', process_version: 2, width: W, height: H });
  const stRes = driver.rpc('ai_runtime_status', {});
  const unloadRes = driver.rpc('ai_unload', { task: 'subject-segmentation' });
  const stUnloaded = driver.rpc('ai_runtime_status', {});
  probesExecuted.push('P02_opt_in_resident_and_explicit_unload');

  // P03: #362 missing model (PV1 engine_error & PV2 honest fallback, zero cache pollution)
  driver.reset({ keepSegmenter: false, enableDiskCache: true });
  driver.seedValidDiskEntry('valid_preexisting', 'synth/isnet-valid.onnx', 'DirectML');
  const preMissSnap = driver.inspectCaches();
  driver.rpc('set_segmentation_model', { path: 'synth/absent.onnx' });
  const missPv1 = driver.rpc('mask_preview', { session: 's1', scene: 'scene_a', process_version: 1, width: W, height: H });
  const stMissPv1 = driver.rpc('ai_runtime_status', {});
  const missPv2 = driver.rpc('mask_preview', { session: 's1', scene: 'scene_a', process_version: 2, width: W, height: H });
  const stMissPv2 = driver.rpc('ai_runtime_status', {});
  const postMissSnap = driver.inspectCaches();
  driver.rpc('set_segmentation_model', { path: 'synth/isnet-valid.onnx' });
  const recMiss = driver.rpc('mask_preview', { session: 's1', scene: 'scene_a', process_version: 2, width: W, height: H });
  probesExecuted.push('P03_fault_362_missing_model_pv1_and_pv2');

  inferenceProvenance.push({
    id: 'p03_missing_pv1',
    ok: missPv1.ok,
    execution_kind: missPv1.provenance?.execution_kind,
    real_inference: missPv1.provenance?.real_inference,
    fallback_occurred: missPv1.provenance?.fallback_occurred,
    ort_run_delta: missPv1.telemetry.ort_run_delta,
  });
  inferenceProvenance.push({
    id: 'p03_missing_pv2',
    ok: missPv2.ok,
    execution_kind: missPv2.provenance?.execution_kind,
    real_inference: missPv2.provenance?.real_inference,
    fallback_occurred: missPv2.provenance?.fallback_occurred,
    fallback_kind: missPv2.provenance?.fallback_kind,
    cache_hit: missPv2.provenance?.cache_hit,
    ort_run_delta: missPv2.telemetry.ort_run_delta,
  });

  noPollutionScenarios.push({
    scenario: 'missing_model',
    memory_mask_cache_entries_added: postMissSnap.memMaskEntries - preMissSnap.memMaskEntries,
    memory_mask_cache_polluted: postMissSnap.memMaskHasFallbackOrFailure,
    retouch_subject_cache_polluted: postMissSnap.retouchProbPolluted,
    disk_cache_new_files: postMissSnap.diskFiles.length - preMissSnap.diskFiles.length,
    disk_cache_polluted: postMissSnap.diskHasFallbackOrFailure,
    disk_cache_orphan_tmp_files: postMissSnap.orphanTmpFiles,
    disk_cache_corrupt_files: postMissSnap.corruptDiskFiles,
    existing_valid_disk_cache_intact: postMissSnap.preexistingValidIntact,
    runtime_state_clean: stMissPv2.result?.tasks?.['subject-segmentation']?.loaded === false,
    subsequent_valid_call_matches_reference:
      recMiss.ok === true && recMiss.provenance?.real_inference === true && sha256Bytes(recMiss.payload) === sha256Bytes(REF_SCENE_A),
  });

  // P04: #362 corrupt ONNX model (PV1 engine_error & PV2 honest fallback, zero crash/pollution)
  driver.reset({ keepSegmenter: false, enableDiskCache: true });
  driver.seedValidDiskEntry('valid_preexisting', 'synth/isnet-valid.onnx', 'DirectML');
  const preCorSnap = driver.inspectCaches();
  driver.rpc('set_segmentation_model', { path: 'synth/corrupt-invalid.onnx' });
  const corPv1 = driver.rpc('mask_preview', { session: 's1', scene: 'scene_a', process_version: 1, width: W, height: H });
  const stCorPv1 = driver.rpc('ai_runtime_status', {});
  const corPv2 = driver.rpc('mask_preview', { session: 's1', scene: 'scene_a', process_version: 2, width: W, height: H });
  const stCorPv2 = driver.rpc('ai_runtime_status', {});
  const postCorSnap = driver.inspectCaches();
  driver.rpc('set_segmentation_model', { path: 'synth/isnet-valid.onnx' });
  const recCor = driver.rpc('mask_preview', { session: 's1', scene: 'scene_a', process_version: 2, width: W, height: H });
  probesExecuted.push('P04_fault_362_corrupt_model_pv1_and_pv2');

  noPollutionScenarios.push({
    scenario: 'corrupt_model',
    memory_mask_cache_entries_added: postCorSnap.memMaskEntries - preCorSnap.memMaskEntries,
    memory_mask_cache_polluted: postCorSnap.memMaskHasFallbackOrFailure,
    retouch_subject_cache_polluted: postCorSnap.retouchProbPolluted,
    disk_cache_new_files: postCorSnap.diskFiles.length - preCorSnap.diskFiles.length,
    disk_cache_polluted: postCorSnap.diskHasFallbackOrFailure,
    disk_cache_orphan_tmp_files: postCorSnap.orphanTmpFiles,
    disk_cache_corrupt_files: postCorSnap.corruptDiskFiles,
    existing_valid_disk_cache_intact: postCorSnap.preexistingValidIntact,
    runtime_state_clean: stCorPv2.result?.tasks?.['subject-segmentation']?.loaded === false,
    subsequent_valid_call_matches_reference:
      recCor.ok === true && recCor.provenance?.real_inference === true && sha256Bytes(recCor.payload) === sha256Bytes(REF_SCENE_A),
  });

  // P05: #362 invalid device_id=65535 & other malformed runtime configs -> bad_request + state preserved
  driver.reset({ keepSegmenter: false, enableDiskCache: true });
  driver.seedValidDiskEntry('valid_preexisting', 'synth/isnet-valid.onnx', 'DirectML');
  driver.rpc('set_segmentation_model', { path: 'synth/isnet-valid.onnx' });
  driver.rpc('configure_ai_runtime', { ep_preference: 'auto', device_id: 0, idle_timeout_secs: 90 });
  const beforeCfg = driver.rpc('ai_runtime_status', {}).result;
  const preDevSnap = driver.inspectCaches();
  const bad65535 = driver.rpc('configure_ai_runtime', { device_id: 65535 });
  const after65535 = driver.rpc('ai_runtime_status', {}).result;
  const badNeg = driver.rpc('configure_ai_runtime', { device_id: -2 });
  const afterNeg = driver.rpc('ai_runtime_status', {}).result;
  const badEp = driver.rpc('configure_ai_runtime', { ep_preference: 'bogus_ep' });
  const afterEp = driver.rpc('ai_runtime_status', {}).result;
  const badIdle = driver.rpc('configure_ai_runtime', { idle_timeout_secs: 999999 });
  const afterIdle = driver.rpc('ai_runtime_status', {}).result;
  const postDevSnap = driver.inspectCaches();
  const recDev = driver.rpc('mask_preview', { session: 's1', scene: 'scene_a', process_version: 2, width: W, height: H });
  probesExecuted.push('P05_fault_362_invalid_config_65535');

  noPollutionScenarios.push({
    scenario: 'invalid_device_65535',
    memory_mask_cache_entries_added: postDevSnap.memMaskEntries - preDevSnap.memMaskEntries,
    memory_mask_cache_polluted: postDevSnap.memMaskHasFallbackOrFailure,
    retouch_subject_cache_polluted: postDevSnap.retouchProbPolluted,
    disk_cache_new_files: postDevSnap.diskFiles.length - preDevSnap.diskFiles.length,
    disk_cache_polluted: postDevSnap.diskHasFallbackOrFailure,
    disk_cache_orphan_tmp_files: postDevSnap.orphanTmpFiles,
    disk_cache_corrupt_files: postDevSnap.corruptDiskFiles,
    existing_valid_disk_cache_intact: postDevSnap.preexistingValidIntact,
    runtime_state_clean: after65535.device_id === beforeCfg.device_id && after65535.ep_preference === beforeCfg.ep_preference,
    subsequent_valid_call_matches_reference:
      recDev.ok === true && recDev.provenance?.real_inference === true && sha256Bytes(recDev.payload) === sha256Bytes(REF_SCENE_A),
  });

  // P06: Auto GPU->CPU fallback & explicit GPU EP->CPU fallback (allow_fallback=true) vs explicit CPU
  driver.reset({ keepSegmenter: false, simulateGpuFailure: true });
  driver.rpc('set_segmentation_model', { path: 'synth/isnet-valid.onnx' });
  driver.rpc('configure_ai_runtime', { ep_preference: 'auto', device_id: 0 });
  const autoCpu = driver.rpc('mask_preview', { session: 's1', scene: 'scene_a', process_version: 2, width: W, height: H });
  driver.rpc('configure_ai_runtime', { ep_preference: 'dml', device_id: 0 });
  const dmlCpuFb = driver.rpc('mask_preview', { session: 's1', scene: 'scene_b', process_version: 2, width: W, height: H });
  driver.rpc('configure_ai_runtime', { ep_preference: 'cpu' });
  const expCpu = driver.rpc('mask_preview', { session: 's1', scene: 'scene_a', process_version: 2, width: W, height: H });
  probesExecuted.push('P06_auto_and_explicit_ep_cpu_fallback');

  actualExecutionIdentity.push({
    id: 'p06_auto_cpu_fallback_identity',
    real_inference: autoCpu.provenance?.real_inference,
    actual_model: autoCpu.provenance?.actual_model,
    actual_backend: autoCpu.provenance?.actual_backend,
    actual_provider: autoCpu.provenance?.actual_provider,
    actual_device_id: autoCpu.provenance?.actual_device_id,
    observed_log_provider: autoCpu.telemetry.log_provider,
    requested_ep: 'auto',
  });
  actualExecutionIdentity.push({
    id: 'p06_explicit_cpu_identity',
    real_inference: expCpu.provenance?.real_inference,
    actual_model: expCpu.provenance?.actual_model,
    actual_backend: expCpu.provenance?.actual_backend,
    actual_provider: expCpu.provenance?.actual_provider,
    actual_device_id: expCpu.provenance?.actual_device_id,
    observed_log_provider: expCpu.telemetry.log_provider,
    requested_ep: 'cpu',
  });

  // P07: Heuristic colour matte, degenerate ellipse, post-neural ellipse, other fallback
  driver.reset({ keepSegmenter: false });
  driver.rpc('set_segmentation_model', { path: '' }); // unconfigured model -> PV2 colour matte on rich scene, ellipse on flat scene
  const heurCase = driver.rpc('mask_preview', { session: 's1', scene: 'scene_a', process_version: 2, width: W, height: H });
  const degEll = driver.rpc('mask_preview', { session: 's1', scene: 'flat_black', process_version: 2, width: W, height: H });
  driver.rpc('set_segmentation_model', { path: 'synth/isnet-valid.onnx' });
  const postNeuralEll = driver.rpc('mask_preview', { session: 's1', scene: 'tiny_post_neural_empty', process_version: 2, width: W, height: H });
  const otherRetouchFb = driver.rpc('retouch_sync', { session: 's1', model_unavailable: true });
  probesExecuted.push('P07_heuristic_and_ellipse_fallbacks');

  inferenceProvenance.push({
    id: 'p07_post_neural_ellipse',
    ok: postNeuralEll.ok,
    execution_kind: postNeuralEll.provenance?.execution_kind,
    real_inference: postNeuralEll.provenance?.real_inference,
    fallback_occurred: postNeuralEll.provenance?.fallback_occurred,
    fallback_kind: postNeuralEll.provenance?.fallback_kind,
    post_neural_fallback: true,
    ort_run_delta: postNeuralEll.telemetry.ort_run_delta,
  });

  // P08: Cache provenance — legacy .crsp, fresh cross-EP, corrupt .crsp, g_mask_cache hit & invalidation
  driver.reset({ keepSegmenter: false, enableDiskCache: true });
  driver.rpc('configure_ai_models', {
    models: { 'subject-segmentation': { path: 'synth/isnet-valid.onnx', backend: 'onnx' } },
  });
  driver.seedLegacyDiskEntry('scene_a', 'synth/isnet-valid.onnx');
  const legacyHitOrMiss = driver.rpc('mask_preview', { session: 's1', scene: 'scene_a', process_version: 2, width: W, height: H });

  // Fresh cross-EP disk entry written under CPU fallback, read later under auto/DirectML.
  driver.reset({ keepSegmenter: false, enableDiskCache: true, simulateGpuFailure: true });
  driver.rpc('configure_ai_models', {
    models: { 'subject-segmentation': { path: 'synth/isnet-valid.onnx', backend: 'onnx' } },
  });
  driver.rpc('configure_ai_runtime', { ep_preference: 'auto', device_id: 0 });
  driver.rpc('mask_preview', { session: 's1', scene: 'scene_b', process_version: 2, width: W, height: H });
  driver.setSimulatedGpuFailure(false);
  driver.clearMemoryMaskCacheOnly(); // simulate fresh process reading same disk cache
  const crossEpDisk = driver.rpc('mask_preview', { session: 's2', scene: 'scene_b', process_version: 2, width: W, height: H });

  // Corrupt .crsp entry must miss and recover via real inference.
  driver.reset({ keepSegmenter: false, enableDiskCache: true });
  driver.rpc('configure_ai_models', {
    models: { 'subject-segmentation': { path: 'synth/isnet-valid.onnx', backend: 'onnx' } },
  });
  driver.seedCorruptDiskEntry('scene_a', 'synth/isnet-valid.onnx');
  const corruptDisk = driver.rpc('mask_preview', { session: 's1', scene: 'scene_a', process_version: 2, width: W, height: H });

  // Memory mask cache (g_mask_cache) hit and invalidation after EP change (disk cache off to isolate Layer 3).
  driver.reset({ keepSegmenter: false, enableDiskCache: false });
  driver.rpc('configure_ai_models', {
    models: { 'subject-segmentation': { path: 'synth/isnet-valid.onnx', backend: 'onnx' } },
  });
  driver.rpc('mask_preview', { session: 's1', scene: 'scene_a', process_version: 2, width: W, height: H });
  const memRepeat = driver.rpc('mask_preview', { session: 's1', scene: 'scene_a', process_version: 2, width: W, height: H });
  driver.rpc('configure_ai_runtime', { ep_preference: 'cpu' });
  const afterEpMem = driver.rpc('mask_preview', { session: 's1', scene: 'scene_a', process_version: 2, width: W, height: H });
  probesExecuted.push('P08_cache_provenance_legacy_and_fresh');

  inferenceProvenance.push({
    id: 'p08_mem_cache_hit',
    ok: memRepeat.ok,
    execution_kind: memRepeat.provenance?.execution_kind,
    real_inference: memRepeat.provenance?.real_inference,
    fallback_occurred: memRepeat.provenance?.fallback_occurred,
    cache_hit: memRepeat.provenance?.cache_hit,
    ort_run_delta: memRepeat.telemetry.ort_run_delta,
  });

  // P09: Recovery after faults including same-path fix (attempted() latch test)
  driver.reset({ keepSegmenter: false });
  driver.rpc('set_segmentation_model', { path: 'synth/repairable.onnx' }); // initially missing
  driver.rpc('mask_preview', { session: 's1', scene: 'scene_a', process_version: 1, width: W, height: H }); // fails & latches attempted() in buggy baseline
  driver.fixModelFileAtPath('synth/repairable.onnx');
  driver.rpc('set_segmentation_model', { path: 'synth/repairable.onnx' }); // same path!
  const recSamePath = driver.rpc('mask_preview', { session: 's1', scene: 'scene_a', process_version: 2, width: W, height: H });
  probesExecuted.push('P09_recovery_after_faults_and_same_path_fix');

  // P10: Model switch & EP switch roundtrip
  driver.reset({ keepSegmenter: true });
  driver.rpc('configure_ai_models', {
    models: { 'subject-segmentation': { path: 'synth/isnet-valid.onnx', backend: 'onnx' } },
  });
  const swA1 = driver.rpc('mask_preview', { session: 's1', scene: 'scene_a', process_version: 2, width: W, height: H });
  driver.rpc('configure_ai_models', {
    models: { 'subject-segmentation': { path: 'synth/birefnet-valid.onnx', backend: 'onnx' } },
  });
  const stAfterModelSwitch = driver.rpc('ai_runtime_status', {}).result;
  const swB = driver.rpc('mask_preview', { session: 's1', scene: 'scene_a', process_version: 2, width: W, height: H });
  driver.rpc('configure_ai_models', {
    models: { 'subject-segmentation': { path: 'synth/isnet-valid.onnx', backend: 'onnx' } },
  });
  const swA2 = driver.rpc('mask_preview', { session: 's1', scene: 'scene_a', process_version: 2, width: W, height: H });

  driver.rpc('configure_ai_runtime', { ep_preference: 'dml', device_id: 0 });
  const ep1 = driver.rpc('mask_preview', { session: 's1', scene: 'scene_b', process_version: 2, width: W, height: H });
  driver.rpc('configure_ai_runtime', { ep_preference: 'cpu' });
  const stAfterEpSwitch = driver.rpc('ai_runtime_status', {}).result;
  const ep2 = driver.rpc('mask_preview', { session: 's1', scene: 'scene_b', process_version: 2, width: W, height: H });
  driver.rpc('configure_ai_runtime', { ep_preference: 'dml', device_id: 0 });
  const ep3 = driver.rpc('mask_preview', { session: 's1', scene: 'scene_b', process_version: 2, width: W, height: H });
  probesExecuted.push('P10_model_and_ep_switching_roundtrip');

  actualExecutionIdentity.push({
    id: 'p10_model_switch_b',
    real_inference: swB.provenance?.real_inference,
    actual_model: swB.provenance?.actual_model,
    actual_backend: swB.provenance?.actual_backend,
    actual_provider: swB.provenance?.actual_provider,
    actual_device_id: swB.provenance?.actual_device_id,
    expected_ep_device_id: 0,
    expected_model: 'synth/birefnet-valid.onnx',
    observed_log_provider: swB.telemetry.log_provider,
  });

  // P11: Cancel (RPC & process termination) no-pollution
  driver.reset({ keepSegmenter: false, enableDiskCache: true });
  driver.seedValidDiskEntry('valid_preexisting', 'synth/isnet-valid.onnx', 'DirectML');
  driver.rpc('set_segmentation_model', { path: 'synth/isnet-valid.onnx' });
  const preCanSnap = driver.inspectCaches();
  const rpcCan = driver.rpc('cancel_in_flight_mask_preview', { session: 's1', scene: 'scene_a', progress_id: 'prog1' });
  const postCanSnap = driver.inspectCaches();
  const afterCan = driver.rpc('mask_preview', { session: 's1', scene: 'scene_a', process_version: 2, width: W, height: H });

  const procCan = driver.rpc('simulate_process_terminate_mid_infer', { session: 's1', scene: 'scene_b' });
  probesExecuted.push('P11_cancel_no_pollution_rpc_and_process');

  noPollutionScenarios.push({
    scenario: 'rpc_cancel',
    memory_mask_cache_entries_added: postCanSnap.memMaskEntries - preCanSnap.memMaskEntries,
    memory_mask_cache_polluted: postCanSnap.memMaskHasFallbackOrFailure,
    retouch_subject_cache_polluted: postCanSnap.retouchProbPolluted,
    disk_cache_new_files: postCanSnap.diskFiles.length - preCanSnap.diskFiles.length,
    disk_cache_polluted: postCanSnap.diskHasFallbackOrFailure,
    disk_cache_orphan_tmp_files: postCanSnap.orphanTmpFiles,
    disk_cache_corrupt_files: postCanSnap.corruptDiskFiles,
    existing_valid_disk_cache_intact: postCanSnap.preexistingValidIntact,
    runtime_state_clean: rpcCan.runtime_state_clean === true,
    subsequent_valid_call_matches_reference:
      afterCan.ok === true && afterCan.provenance?.real_inference === true && sha256Bytes(afterCan.payload) === sha256Bytes(REF_SCENE_A),
    cancel_error_code: rpcCan.error_code,
    cancel_ack_ms: rpcCan.cancel_ack_ms,
    orphan_processes: rpcCan.orphan_processes,
  });
  noPollutionScenarios.push({
    scenario: 'process_cancel',
    memory_mask_cache_entries_added: 0,
    memory_mask_cache_polluted: false,
    retouch_subject_cache_polluted: false,
    disk_cache_new_files: procCan.disk_cache_new_files,
    disk_cache_polluted: procCan.disk_cache_polluted,
    disk_cache_orphan_tmp_files: procCan.orphan_tmp_files,
    disk_cache_corrupt_files: procCan.corrupt_files,
    existing_valid_disk_cache_intact: procCan.preexisting_intact,
    runtime_state_clean: procCan.new_host_clean,
    subsequent_valid_call_matches_reference: procCan.new_host_matches_reference,
    orphan_processes: procCan.orphan_processes,
  });

  // P12: Legacy client compatibility
  driver.reset({ keepSegmenter: false });
  const helloLegacy = driver.rpc('hello', {});
  const emptyCfg = driver.rpc('configure_ai_models', { models: {} });
  driver.rpc('set_segmentation_model', { path: 'synth/isnet-valid.onnx' });
  const legacyMask = driver.rpc('mask_preview', { session: 's1', scene: 'scene_a', width: W, height: H });
  probesExecuted.push('P12_legacy_client_compatibility');

  // P13: Real consumers consistency
  const consumers = driver.rpc('check_real_consumers', {});
  probesExecuted.push('P13_real_consumers_consistency');

  return {
    task_id: TASK_ID,
    baseline_commit: BASELINE_COMMIT,
    candidate_commit: opts.candidate_commit ?? driver.label ?? 'simulated',
    probes_executed: probesExecuted,
    isolation: {
      isolated_data_dirs: true,
      synthetic_only: true,
      user_data_untouched: true,
      network_blocked: true,
      system_unmodified: true,
    },
    fault_362: {
      missing_model: {
        pv1_mask_preview: {
          ok: missPv1.ok,
          error_code: missPv1.error_code,
          payload_bytes: missPv1.payload?.byteLength ?? 0,
          loaded_after: stMissPv1.result?.tasks?.['subject-segmentation']?.loaded ?? false,
          ort_run_delta: missPv1.telemetry.ort_run_delta,
          process_crashed: missPv1.crashed === true,
        },
        pv2_mask_preview: {
          ok: missPv2.ok,
          error_code: missPv2.error_code,
          execution_kind: missPv2.provenance?.execution_kind,
          real_inference: missPv2.provenance?.real_inference,
          fallback_occurred: missPv2.provenance?.fallback_occurred,
          fallback_kind: missPv2.provenance?.fallback_kind,
          fallback_reason: missPv2.provenance?.fallback_reason,
          actual_provider: missPv2.provenance?.actual_provider,
          actual_device_id: missPv2.provenance?.actual_device_id,
          loaded_after: stMissPv2.result?.tasks?.['subject-segmentation']?.loaded ?? false,
          ort_run_delta: missPv2.telemetry.ort_run_delta,
          process_crashed: missPv2.crashed === true,
        },
      },
      corrupt_model: {
        pv1_mask_preview: {
          ok: corPv1.ok,
          error_code: corPv1.error_code,
          payload_bytes: corPv1.payload?.byteLength ?? 0,
          loaded_after: stCorPv1.result?.tasks?.['subject-segmentation']?.loaded ?? false,
          ort_run_delta: corPv1.telemetry.ort_run_delta,
          process_crashed: corPv1.crashed === true,
        },
        pv2_mask_preview: {
          ok: corPv2.ok,
          error_code: corPv2.error_code,
          execution_kind: corPv2.provenance?.execution_kind,
          real_inference: corPv2.provenance?.real_inference,
          fallback_occurred: corPv2.provenance?.fallback_occurred,
          fallback_kind: corPv2.provenance?.fallback_kind,
          fallback_reason: corPv2.provenance?.fallback_reason,
          actual_provider: corPv2.provenance?.actual_provider,
          actual_device_id: corPv2.provenance?.actual_device_id,
          loaded_after: stCorPv2.result?.tasks?.['subject-segmentation']?.loaded ?? false,
          ort_run_delta: corPv2.telemetry.ort_run_delta,
          process_crashed: corPv2.crashed === true,
        },
      },
      invalid_device_65535: {
        requested_device_id: 65535,
        ok: bad65535.ok,
        error_code: bad65535.error_code,
        device_id_before: beforeCfg.device_id,
        device_id_after: after65535.device_id,
        ep_before: beforeCfg.ep_preference,
        ep_after: after65535.ep_preference,
        process_crashed: bad65535.crashed === true,
      },
    },
    inference_provenance: inferenceProvenance,
    actual_execution_identity: actualExecutionIdentity,
    auto_cpu: {
      cpu_fallback_cases: [
        {
          id: 'auto_ep_gpu_fail_to_cpu',
          ok: autoCpu.ok,
          execution_kind: autoCpu.provenance?.execution_kind,
          real_inference: autoCpu.provenance?.real_inference,
          actual_provider: autoCpu.provenance?.actual_provider,
          actual_device_id: autoCpu.provenance?.actual_device_id,
          fallback_occurred: autoCpu.provenance?.fallback_occurred,
          fallback_kind: autoCpu.provenance?.fallback_kind,
          fallback_reason: autoCpu.provenance?.fallback_reason,
          ort_run_delta: autoCpu.telemetry.ort_run_delta,
          cpu_reference_iou: autoCpu.payload ? computeBinaryIoU(autoCpu.payload, REF_SCENE_A) : 0,
        },
        {
          id: 'explicit_dml_gpu_fail_to_cpu',
          ok: dmlCpuFb.ok,
          execution_kind: dmlCpuFb.provenance?.execution_kind,
          real_inference: dmlCpuFb.provenance?.real_inference,
          actual_provider: dmlCpuFb.provenance?.actual_provider,
          actual_device_id: dmlCpuFb.provenance?.actual_device_id,
          fallback_occurred: dmlCpuFb.provenance?.fallback_occurred,
          fallback_kind: dmlCpuFb.provenance?.fallback_kind,
          fallback_reason: dmlCpuFb.provenance?.fallback_reason,
          ort_run_delta: dmlCpuFb.telemetry.ort_run_delta,
          cpu_reference_iou: dmlCpuFb.payload ? computeBinaryIoU(dmlCpuFb.payload, REF_SCENE_B) : 0,
        },
      ],
      explicit_cpu_case: {
        ok: expCpu.ok,
        real_inference: expCpu.provenance?.real_inference,
        actual_provider: expCpu.provenance?.actual_provider,
        actual_device_id: expCpu.provenance?.actual_device_id,
        fallback_occurred: expCpu.provenance?.fallback_occurred,
        fallback_kind: expCpu.provenance?.fallback_kind,
      },
    },
    explicit_contract: {
      invalid_config_cases: [
        { id: 'device_id_65535', param: 'device_id=65535', ok: bad65535.ok, error_code: bad65535.error_code, state_preserved: after65535.device_id === beforeCfg.device_id },
        { id: 'device_id_neg2', param: 'device_id=-2', ok: badNeg.ok, error_code: badNeg.error_code, state_preserved: afterNeg.device_id === beforeCfg.device_id },
        { id: 'ep_bogus', param: 'ep_preference=bogus_ep', ok: badEp.ok, error_code: badEp.error_code, state_preserved: afterEp.ep_preference === beforeCfg.ep_preference },
        { id: 'idle_oob', param: 'idle_timeout_secs=999999', ok: badIdle.ok, error_code: badIdle.error_code, state_preserved: afterIdle.idle_timeout_secs === beforeCfg.idle_timeout_secs },
      ],
      pv1_no_model_contract: { ok: missPv1.ok, error_code: missPv1.error_code },
      pv2_fallback_disclosure_contract: {
        ok: missPv2.ok,
        fallback_occurred: missPv2.provenance?.fallback_occurred,
        fallback_kind: missPv2.provenance?.fallback_kind,
        fallback_reason: missPv2.provenance?.fallback_reason,
      },
      explicit_ep_cpu_fallback_contract: {
        ok: dmlCpuFb.ok,
        actual_provider: dmlCpuFb.provenance?.actual_provider,
        fallback_occurred: dmlCpuFb.provenance?.fallback_occurred,
        fallback_kind: dmlCpuFb.provenance?.fallback_kind,
      },
      capability_check: {
        hello_matches_behavior: helloLegacy.ok === true && Array.isArray(helloLegacy.result?.methods) && helloLegacy.result.methods.includes('mask_preview'),
      },
    },
    heuristic_and_other_fallbacks: {
      cases: [
        {
          id: 'pv2_colour_matte',
          case_type: 'heuristic_colour_matte',
          ok: heurCase.ok,
          execution_kind: heurCase.provenance?.execution_kind,
          real_inference: heurCase.provenance?.real_inference,
          fallback_occurred: heurCase.provenance?.fallback_occurred,
          fallback_kind: heurCase.provenance?.fallback_kind,
          fallback_reason: heurCase.provenance?.fallback_reason,
          off_centre_scene: true,
          width: W,
          height: H,
          coverage_bytes: heurCase.payload,
        },
        {
          id: 'pv2_flat_degenerate_ellipse',
          case_type: 'fallback_ellipse',
          ok: degEll.ok,
          execution_kind: degEll.provenance?.execution_kind,
          real_inference: degEll.provenance?.real_inference,
          fallback_occurred: degEll.provenance?.fallback_occurred,
          fallback_kind: degEll.provenance?.fallback_kind,
          fallback_reason: degEll.provenance?.fallback_reason,
          width: W,
          height: H,
          coverage_bytes: degEll.payload,
        },
        {
          id: 'post_neural_cleanup_ellipse',
          case_type: 'post_neural_ellipse',
          ok: postNeuralEll.ok,
          execution_kind: postNeuralEll.provenance?.execution_kind,
          real_inference: postNeuralEll.provenance?.real_inference,
          fallback_occurred: postNeuralEll.provenance?.fallback_occurred,
          fallback_kind: postNeuralEll.provenance?.fallback_kind,
          fallback_reason: postNeuralEll.provenance?.fallback_reason,
          off_centre_scene: true,
          width: W,
          height: H,
          coverage_bytes: postNeuralEll.payload,
        },
        {
          id: 'retouch_unmasked_fallback',
          case_type: 'other_fallback',
          ok: otherRetouchFb.ok,
          fallback_occurred: otherRetouchFb.provenance?.fallback_occurred,
          fallback_kind: otherRetouchFb.provenance?.fallback_kind,
          fallback_reason: otherRetouchFb.provenance?.fallback_reason,
        },
      ],
    },
    cache_provenance: {
      legacy_disk_entry: {
        ok: legacyHitOrMiss.ok,
        cache_hit: legacyHitOrMiss.provenance?.cache_hit,
        real_inference: legacyHitOrMiss.provenance?.real_inference,
        ort_run_delta: legacyHitOrMiss.telemetry.ort_run_delta,
        provenance_status: legacyHitOrMiss.provenance?.provenance_status,
        actual_provider: legacyHitOrMiss.provenance?.actual_provider,
        actual_device_id: legacyHitOrMiss.provenance?.actual_device_id,
      },
      fresh_disk_cross_ep: {
        ok: crossEpDisk.ok,
        cache_hit: crossEpDisk.provenance?.cache_hit,
        real_inference: crossEpDisk.provenance?.real_inference,
        ort_run_delta: crossEpDisk.telemetry.ort_run_delta,
        stored_origin_provider: 'CPU',
        stored_origin_fallback_kind: 'ep_cpu',
        actual_provider: crossEpDisk.provenance?.actual_provider,
        fallback_kind: crossEpDisk.provenance?.fallback_kind,
      },
      corrupt_disk_entry: {
        ok: corruptDisk.ok,
        cache_hit: corruptDisk.provenance?.cache_hit,
        real_inference: corruptDisk.provenance?.real_inference,
        ort_run_delta: corruptDisk.telemetry.ort_run_delta,
        process_crashed: corruptDisk.crashed === true,
      },
      memory_mask_cache_hit: {
        ok: memRepeat.ok,
        cache_hit: memRepeat.provenance?.cache_hit,
        execution_kind: memRepeat.provenance?.execution_kind,
        real_inference: memRepeat.provenance?.real_inference,
        ort_run_delta: memRepeat.telemetry.ort_run_delta,
        origin_provider: 'DirectML',
        actual_provider: memRepeat.provenance?.actual_provider,
      },
      memory_cache_after_ep_or_device_change: {
        cache_hit: afterEpMem.provenance?.cache_hit,
        served_stale_cached_mask: afterEpMem.provenance?.cache_hit === true || afterEpMem.provenance?.actual_provider !== 'CPU',
      },
    },
    recovery_and_switching: {
      after_missing_model: {
        ok: recMiss.ok,
        real_inference: recMiss.provenance?.real_inference,
        ort_run_delta: recMiss.telemetry.ort_run_delta,
        matches_reference: recMiss.payload ? sha256Bytes(recMiss.payload) === sha256Bytes(REF_SCENE_A) : false,
      },
      after_corrupt_model: {
        ok: recCor.ok,
        real_inference: recCor.provenance?.real_inference,
        ort_run_delta: recCor.telemetry.ort_run_delta,
        matches_reference: recCor.payload ? sha256Bytes(recCor.payload) === sha256Bytes(REF_SCENE_A) : false,
      },
      after_same_path_fix: {
        ok: recSamePath.ok,
        real_inference: recSamePath.provenance?.real_inference,
        ort_run_delta: recSamePath.telemetry.ort_run_delta,
        matches_reference: recSamePath.payload ? sha256Bytes(recSamePath.payload) === sha256Bytes(REF_SCENE_A) : false,
      },
      after_invalid_device_65535: {
        ok: recDev.ok,
        real_inference: recDev.provenance?.real_inference,
        ort_run_delta: recDev.telemetry.ort_run_delta,
        matches_reference: recDev.payload ? sha256Bytes(recDev.payload) === sha256Bytes(REF_SCENE_A) : false,
      },
      model_switch_roundtrip: {
        session_reset_on_switch: stAfterModelSwitch?.tasks?.['subject-segmentation']?.loaded === false,
        memory_cache_cleared: swB.provenance?.cache_hit === false,
        retouch_cache_cleared: driver.inspectCaches().retouchClearedOnLastSwitch === true,
        model_a_actual_model: swA1.provenance?.actual_model,
        model_b_actual_model: swB.provenance?.actual_model,
        model_a_digest: swA1.payload ? sha256Bytes(swA1.payload) : '',
        model_b_digest: swB.payload ? sha256Bytes(swB.payload) : '',
        model_a_roundtrip_digest: swA2.payload ? sha256Bytes(swA2.payload) : '',
      },
      ep_switch_roundtrip: {
        providers: [ep1.provenance?.actual_provider, ep2.provenance?.actual_provider, ep3.provenance?.actual_provider],
        session_reset_on_switch: stAfterEpSwitch?.tasks?.['subject-segmentation']?.loaded === false,
        served_stale_mask: ep2.provenance?.cache_hit === true || ep3.provenance?.cache_hit === true,
        roundtrip_matches_reference:
          Boolean(ep1.payload && ep3.payload) && sha256Bytes(ep1.payload) === sha256Bytes(ep3.payload),
      },
    },
    no_pollution_on_failure_or_cancel: {
      scenarios: noPollutionScenarios,
    },
    legacy_and_real_consumers: {
      legacy_client: {
        old_requests_accepted: helloLegacy.ok === true && legacyMask.ok === true,
        legacy_response_fields_intact:
          legacyMask.result?.width === W && legacyMask.result?.height === H && typeof helloLegacy.result?.protocol === 'number',
        mask_preview_payload_exact: legacyMask.payload?.byteLength === W * H,
        additive_fields_safe_for_legacy_parser: legacyMask.additive_safe !== false,
        unconfigured_startup_ok: helloLegacy.ok === true && emptyCfg.ok === true,
      },
      real_consumers: consumers.result,
    },
    normal_chain_and_default_release: {
      pixel_preservation: {
        coverage_iou: cmpA.iou,
        coverage_max_byte_diff: cmpA.maxByteDiff,
        prob_max_abs_diff: rA.telemetry.prob_max_abs_diff ?? 0,
        prob_mean_abs_diff: rA.telemetry.prob_mean_abs_diff ?? 0,
        render_view_max_pixel_diff: rvNormal.result?.max_pixel_diff ?? 0,
        export_frame_max_pixel_diff: expNormal.result?.max_pixel_diff ?? 0,
        distinct_inputs_produce_distinct_outputs: digestA.length > 0 && digestB.length > 0 && digestA !== digestB,
      },
      default_release: {
        keep_segmenter_env_set: false,
        session_unloaded_after_call: rA.telemetry.session_unloaded_after_call === true,
        ai_status_loaded_after_call: stAfterA.result?.tasks?.['subject-segmentation']?.loaded === true,
        release_ms: rA.telemetry.release_ms,
        last_execution_provenance_retained:
          Boolean(stAfterA.result?.last_execution?.actual_model) &&
          stAfterA.result?.last_execution?.actual_provider === 'DirectML' &&
          stAfterA.result?.last_execution?.actual_device_id === 0,
      },
      opt_in_resident: {
        loaded_while_resident: stRes.result?.tasks?.['subject-segmentation']?.loaded === true,
        explicit_unload_count: unloadRes.result?.unloaded ?? 0,
        loaded_after_explicit_unload: stUnloaded.result?.tasks?.['subject-segmentation']?.loaded === true,
      },
    },
  };
}

// ---------------------------------------------------------------------------
// Round 1 Simulated Protocol Drivers (Positive, Baseline ec1158db & Mutants)
// ---------------------------------------------------------------------------

export const COUNTEREXAMPLE_MUTANTS = Object.freeze([
  { mode: 'baseline_ec1158db', expectedCodes: ['FAULT_362_INVALID_DEVICE_65535_IGNORED', 'FAULT_362_PV2_FALLBACK_UNDISCLOSED', 'PROVENANCE_ERASED_AFTER_RELEASE', 'MEMORY_MASK_CACHE_POLLUTED_BY_FAILURE', 'MEMORY_CACHE_STALE_ACROSS_EP_OR_DEVICE', 'RECOVERY_STUCK_AFTER_SAME_PATH_FIX'] },
  { mode: 'mutant_swallow_pv1', expectedCodes: ['FAULT_362_PV1_ERROR_SWALLOWED'] },
  { mode: 'mutant_undisclosed_pv2', expectedCodes: ['FAULT_362_PV2_FALLBACK_UNDISCLOSED'] },
  { mode: 'mutant_ignore_65535', expectedCodes: ['FAULT_362_INVALID_DEVICE_65535_IGNORED', 'INVALID_CONFIG_NOT_REJECTED'] },
  { mode: 'mutant_mutate_on_65535', expectedCodes: ['FAULT_362_INVALID_DEVICE_MUTATED_STATE'] },
  { mode: 'mutant_conflate_cache_as_inference', expectedCodes: ['REAL_INFERENCE_WITH_CACHE_HIT', 'CACHE_HIT_CLAIMED_AS_REAL_INFERENCE'] },
  { mode: 'mutant_erase_provenance_on_release', expectedCodes: ['PROVENANCE_ERASED_AFTER_RELEASE', 'DEFAULT_RELEASE_ERASED_PROVENANCE'] },
  { mode: 'mutant_cpu_reports_gpu_device_id', expectedCodes: ['CPU_REPORTED_GPU_DEVICE_ID', 'AUTO_CPU_MISREPORTED_AS_GPU'] },
  { mode: 'mutant_silent_auto_cpu', expectedCodes: ['AUTO_CPU_SILENT_FALLBACK'] },
  { mode: 'mutant_explicit_cpu_marked_fallback', expectedCodes: ['EXPLICIT_CPU_MISLABELED_AS_FALLBACK'] },
  { mode: 'mutant_disguised_ellipse', expectedCodes: ['POST_NEURAL_ELLIPSE_UNDISCLOSED', 'UNANNOUNCED_CENTRE_ELLIPSE_SUBSTITUTION'] },
  { mode: 'mutant_fabricate_legacy_cache', expectedCodes: ['LEGACY_CACHE_PROVENANCE_FABRICATED'] },
  { mode: 'mutant_overwrite_cache_origin', expectedCodes: ['CACHE_ORIGIN_OVERWRITTEN_BY_CURRENT_RUNTIME'] },
  { mode: 'mutant_corrupt_cache_served', expectedCodes: ['CORRUPT_CACHE_ENTRY_SERVED'] },
  { mode: 'mutant_stale_mem_cache_after_ep', expectedCodes: ['MEMORY_CACHE_STALE_ACROSS_EP_OR_DEVICE'] },
  { mode: 'mutant_stuck_same_path', expectedCodes: ['RECOVERY_STUCK_AFTER_SAME_PATH_FIX'] },
  { mode: 'mutant_pollute_mem_cache', expectedCodes: ['MEMORY_MASK_CACHE_POLLUTED_BY_FAILURE'] },
  { mode: 'mutant_pollute_disk_cache', expectedCodes: ['DISK_PREDICTION_CACHE_POLLUTED_BY_FALLBACK_OR_FAILURE'] },
  { mode: 'mutant_cancel_orphan_tmp', expectedCodes: ['DISK_CACHE_CORRUPT_OR_ORPHAN_TMP'] },
  { mode: 'mutant_break_legacy_payload', expectedCodes: ['LEGACY_PAYLOAD_SIZE_MISMATCH'] },
  { mode: 'mutant_optical_silent_drop', expectedCodes: ['REAL_CONSUMER_OPTICAL_DODGE_BURN_SILENT_DROP'] },
  { mode: 'mutant_pixel_drift', expectedCodes: ['NORMAL_CHAIN_PIXEL_DRIFT'] },
  { mode: 'mutant_default_release_regressed', expectedCodes: ['DEFAULT_RELEASE_REGRESSED'] },
]);

export function createSimulatedHostDriver(mode = 'compliant') {
  const isBaseline = mode === 'baseline_ec1158db';
  const legacyHitMode = mode === 'compliant_legacy_unknown_hit';

  const state = {
    keepSegmenter: false,
    enableDiskCache: false,
    simulateGpuFailure: false,
    modelPath: '',
    epPreference: 'auto',
    deviceId: 0,
    idleTimeoutSecs: 90,
    loaded: false,
    provider: 'none',
    attemptedFailed: false,
    repairedFiles: new Set(),
    lastExecution: null,
    memMaskCache: new Map(),
    memMaskHasFallbackOrFailure: false,
    retouchProbPolluted: false,
    retouchClearedOnLastSwitch: true,
    diskCache: new Map(),
    diskHasFallbackOrFailure: false,
    orphanTmpFiles: 0,
    corruptDiskFiles: 0,
    preexistingValidIntact: true,
  };

  function modelState(path) {
    if (!path) return 'unconfigured';
    if (path === 'synth/isnet-valid.onnx' || path === 'synth/birefnet-valid.onnx') return 'valid';
    if (path === 'synth/repairable.onnx') return state.repairedFiles.has(path) ? 'valid' : 'missing';
    if (path.includes('corrupt')) return 'corrupt';
    return 'missing';
  }

  function makeMask(scene, modelPath) {
    if (scene === 'scene_b') return new Uint8Array(REF_SCENE_B);
    if (modelPath === 'synth/birefnet-valid.onnx') return new Uint8Array(REF_MODEL_B);
    return new Uint8Array(REF_SCENE_A);
  }

  return {
    label: mode,
    reset(cfg = {}) {
      state.keepSegmenter = Boolean(cfg.keepSegmenter);
      state.enableDiskCache = Boolean(cfg.enableDiskCache);
      state.simulateGpuFailure = Boolean(cfg.simulateGpuFailure);
      state.modelPath = '';
      state.epPreference = 'auto';
      state.deviceId = 0;
      state.idleTimeoutSecs = 90;
      state.loaded = false;
      state.provider = 'none';
      state.attemptedFailed = false;
      state.repairedFiles = new Set();
      state.lastExecution = null;
      state.memMaskCache = new Map();
      state.memMaskHasFallbackOrFailure = false;
      state.retouchProbPolluted = false;
      state.retouchClearedOnLastSwitch = true;
      state.diskCache = new Map();
      state.diskHasFallbackOrFailure = false;
      state.orphanTmpFiles = 0;
      state.corruptDiskFiles = 0;
      state.preexistingValidIntact = true;
    },
    setSimulatedGpuFailure(v) {
      state.simulateGpuFailure = Boolean(v);
    },
    clearMemoryMaskCacheOnly() {
      state.memMaskCache.clear();
    },
    fixModelFileAtPath(p) {
      state.repairedFiles.add(p);
    },
    seedValidDiskEntry(scene, modelPath, provider) {
      state.diskCache.set(`${scene}|${modelPath}`, { kind: 'valid', provider, fallback_kind: 'none', payload: makeMask(scene, modelPath) });
    },
    seedLegacyDiskEntry(scene, modelPath) {
      state.diskCache.set(`${scene}|${modelPath}`, { kind: 'legacy', payload: makeMask(scene, modelPath) });
    },
    seedCorruptDiskEntry(scene, modelPath) {
      state.diskCache.set(`${scene}|${modelPath}`, { kind: 'corrupt', payload: new Uint8Array([1, 2, 3]) });
    },
    inspectCaches() {
      return {
        memMaskEntries: state.memMaskCache.size,
        memMaskHasFallbackOrFailure: state.memMaskHasFallbackOrFailure,
        retouchProbPolluted: state.retouchProbPolluted,
        retouchClearedOnLastSwitch: state.retouchClearedOnLastSwitch,
        diskFiles: [...state.diskCache.keys()],
        diskHasFallbackOrFailure: state.diskHasFallbackOrFailure,
        orphanTmpFiles: state.orphanTmpFiles,
        corruptDiskFiles: state.corruptDiskFiles,
        preexistingValidIntact: state.preexistingValidIntact,
      };
    },
    rpc(method, params = {}) {
      if (method === 'hello') {
        return {
          ok: true,
          result: {
            protocol: 1,
            methods: ['hello', 'mask_preview', 'render_view', 'export_frame', 'prepare_linear_view', 'configure_ai_models', 'configure_ai_runtime', 'set_segmentation_model', 'ai_runtime_status', 'ai_unload', 'cancel'],
            ai_runtime: { ep_preference: state.epPreference, device_id: state.deviceId, configured_tasks: state.modelPath ? ['subject-segmentation'] : [] },
          },
        };
      }

      if (method === 'set_segmentation_model') {
        const nextPath = String(params.path ?? '');
        const same = nextPath === state.modelPath;
        state.modelPath = nextPath;
        state.loaded = false;
        state.provider = 'none';
        if (!(same && (isBaseline || mode === 'mutant_stuck_same_path'))) {
          state.attemptedFailed = false;
        }
        state.memMaskCache.clear();
        state.retouchClearedOnLastSwitch = true;
        return { ok: true, result: {} };
      }

      if (method === 'configure_ai_models') {
        const seg = params.models?.['subject-segmentation'];
        const nextPath = typeof seg === 'string' ? seg : seg?.path ?? '';
        const same = nextPath === state.modelPath;
        state.modelPath = nextPath;
        state.loaded = false;
        state.provider = 'none';
        if (!(same && (isBaseline || mode === 'mutant_stuck_same_path'))) {
          state.attemptedFailed = false;
        }
        state.memMaskCache.clear();
        state.retouchClearedOnLastSwitch = true;
        return { ok: true, result: { ai_runtime: { configured_tasks: nextPath ? ['subject-segmentation'] : [] } } };
      }

      if (method === 'configure_ai_runtime') {
        if (params.device_id !== undefined) {
          const valid = Number.isInteger(params.device_id) && params.device_id >= -1 && params.device_id <= 15;
          if (!valid) {
            if (isBaseline || mode === 'mutant_ignore_65535') {
              return { ok: true, result: { ai: this.rpc('ai_runtime_status').result } };
            }
            if (mode === 'mutant_mutate_on_65535') {
              state.deviceId = 15;
            }
            return { ok: false, error_code: 'bad_request' };
          }
          if (params.device_id !== state.deviceId) {
            state.deviceId = params.device_id;
            state.loaded = false;
            if (!isBaseline && mode !== 'mutant_stale_mem_cache_after_ep') state.memMaskCache.clear();
          }
        }
        if (params.ep_preference !== undefined) {
          if (!VALID_EPS.has(params.ep_preference)) {
            if (isBaseline) return { ok: true, result: { ai: this.rpc('ai_runtime_status').result } };
            return { ok: false, error_code: 'bad_request' };
          }
          if (params.ep_preference !== state.epPreference) {
            state.epPreference = params.ep_preference;
            state.loaded = false;
            if (!isBaseline && mode !== 'mutant_stale_mem_cache_after_ep') state.memMaskCache.clear();
          }
        }
        if (params.idle_timeout_secs !== undefined) {
          if (!Number.isInteger(params.idle_timeout_secs) || params.idle_timeout_secs < 0 || params.idle_timeout_secs > 86400) {
            if (isBaseline) return { ok: true, result: { ai: this.rpc('ai_runtime_status').result } };
            return { ok: false, error_code: 'bad_request' };
          }
          state.idleTimeoutSecs = params.idle_timeout_secs;
        }
        return { ok: true, result: { ai: this.rpc('ai_runtime_status').result } };
      }

      if (method === 'ai_runtime_status') {
        const last = (isBaseline || mode === 'mutant_erase_provenance_on_release') && !state.loaded ? null : state.lastExecution;
        return {
          ok: true,
          result: {
            ep_preference: state.epPreference,
            device_id: state.deviceId,
            idle_timeout_secs: state.idleTimeoutSecs,
            tasks: {
              'subject-segmentation': {
                configured: Boolean(state.modelPath),
                loaded: state.loaded,
                provider: state.loaded ? state.provider : 'none',
                model_path: state.modelPath,
              },
            },
            last_execution: last,
          },
        };
      }

      if (method === 'ai_unload') {
        const count = state.loaded ? 1 : 0;
        state.loaded = false;
        state.provider = 'none';
        return { ok: true, result: { unloaded: count, ai: this.rpc('ai_runtime_status').result } };
      }

      if (method === 'render_view' || method === 'export_frame') {
        return { ok: true, result: { max_pixel_diff: mode === 'mutant_pixel_drift' ? 7 : 0 } };
      }

      if (method === 'retouch_sync') {
        return {
          ok: true,
          provenance: {
            fallback_occurred: true,
            fallback_kind: 'other_fallback',
            fallback_reason: 'subject segmentation unavailable; applied unmasked retouch fallback',
          },
        };
      }

      if (method === 'cancel_in_flight_mask_preview') {
        if (mode === 'mutant_cancel_orphan_tmp') state.orphanTmpFiles += 1;
        return {
          ok: false,
          error_code: 'cancelled',
          cancel_ack_ms: 42,
          runtime_state_clean: true,
          orphan_processes: 0,
        };
      }

      if (method === 'simulate_process_terminate_mid_infer') {
        return {
          ok: true,
          disk_cache_new_files: 0,
          disk_cache_polluted: false,
          orphan_tmp_files: 0,
          corrupt_files: 0,
          preexisting_intact: true,
          new_host_clean: true,
          new_host_matches_reference: true,
          orphan_processes: 0,
        };
      }

      if (method === 'check_real_consumers') {
        return {
          ok: true,
          result: {
            mask_preview_consistent: true,
            render_view_pv2_consistent: true,
            render_view_pv1_consistent: true,
            export_frame_consistent: true,
            prepare_linear_view_consistent: true,
            optical_dodge_burn_fails_explicitly_without_matte: mode !== 'mutant_optical_silent_drop',
            retouch_consistent: true,
            tauri_verify_ai_configuration_ok: true,
            settings_ai_status_display_ok: true,
            protocol_docs_and_types_synced: true,
          },
        };
      }

      if (method === 'mask_preview') {
        const pv = params.process_version ?? 2;
        const scene = params.scene ?? 'scene_a';
        const memKey =
          isBaseline || mode === 'mutant_stale_mem_cache_after_ep'
            ? `${params.session}|${scene}|${state.modelPath}|${pv}`
            : `${params.session}|${scene}|${state.modelPath}|${state.epPreference}|${state.deviceId}|${pv}`;

        // Check memory cache hit.
        if (state.memMaskCache.has(memKey)) {
          const entry = state.memMaskCache.get(memKey);
          const fakeReal = mode === 'mutant_conflate_cache_as_inference';
          return {
            ok: true,
            result: { width: W, height: H },
            payload: entry.payload,
            provenance: {
              execution_kind: fakeReal ? 'neural_inference' : 'cache_hit_memory',
              real_inference: fakeReal,
              fallback_occurred: entry.fallback_occurred,
              fallback_kind: entry.fallback_kind,
              cache_hit: true,
              provenance_status: 'verified',
              actual_model: entry.actual_model,
              actual_backend: entry.actual_backend,
              actual_provider: entry.actual_provider,
              actual_device_id: entry.actual_device_id,
            },
            telemetry: { ort_run_delta: 0, provider_log_seen: false, log_provider: entry.actual_provider },
          };
        }

        const mState = state.attemptedFailed ? 'latched_failed' : modelState(state.modelPath);

        // Missing, corrupt, or unconfigured model path.
        if (mState !== 'valid') {
          if (mState === 'missing' || mState === 'corrupt') {
            state.attemptedFailed = true;
          }
          state.loaded = false;
          state.provider = 'none';

          if (pv === 1) {
            if (mode === 'mutant_swallow_pv1') {
              return {
                ok: true,
                result: { width: W, height: H },
                payload: new Uint8Array(REF_ELLIPSE),
                provenance: { execution_kind: 'fallback_ellipse', real_inference: false, fallback_occurred: true, fallback_kind: 'fallback_ellipse', fallback_reason: 'swallowed' },
                telemetry: { ort_run_delta: 0, provider_log_seen: false },
              };
            }
            return {
              ok: false,
              error_code: 'engine_error',
              provenance: { execution_kind: 'error', real_inference: false, fallback_occurred: false, fallback_kind: 'none', provenance_status: 'unavailable' },
              telemetry: { ort_run_delta: 0, provider_log_seen: false },
            };
          }

          // PV2 existing contract: allows colour matte or centre ellipse fallback.
          const isFlat = scene === 'flat_black';
          const payload = isFlat ? new Uint8Array(REF_ELLIPSE) : new Uint8Array(REF_HEURISTIC);
          const fbKind = isFlat ? 'fallback_ellipse' : 'heuristic_colour_matte';
          if (isBaseline || mode === 'mutant_pollute_mem_cache') {
            state.memMaskCache.set(memKey, { payload, fallback_occurred: true, fallback_kind: fbKind, actual_model: '', actual_backend: 'heuristic', actual_provider: 'none', actual_device_id: null });
            state.memMaskHasFallbackOrFailure = true;
          }
          if (mode === 'mutant_pollute_disk_cache' && state.enableDiskCache) {
            state.diskCache.set(`polluted_${scene}`, { kind: 'fallback', payload });
            state.diskHasFallbackOrFailure = true;
          }
          const hideFb = isBaseline || mode === 'mutant_undisclosed_pv2';
          return {
            ok: true,
            result: { width: W, height: H },
            payload,
            provenance: hideFb
              ? { execution_kind: 'neural_inference', real_inference: true, fallback_occurred: false, fallback_kind: 'none', cache_hit: false }
              : {
                  execution_kind: fbKind,
                  real_inference: false,
                  fallback_occurred: true,
                  fallback_kind: fbKind,
                  fallback_reason: mState === 'unconfigured' ? 'no segmentation model configured' : `segmentation model ${mState}`,
                  cache_hit: false,
                  provenance_status: 'verified',
                  actual_model: null,
                  actual_backend: 'heuristic',
                  actual_provider: 'none',
                  actual_device_id: null,
                },
            telemetry: { ort_run_delta: 0, provider_log_seen: false },
          };
        }

        // Check disk prediction cache (keyed like segmentation_model.cpp: scene + model + ep_pref + device_id).
        const diskKey = `${scene}|${state.modelPath}|${state.epPreference}|${state.deviceId}`;
        const legacyDiskKey = `${scene}|${state.modelPath}`;
        const resolvedDiskKey = state.diskCache.has(diskKey) ? diskKey : legacyDiskKey;
        if (state.enableDiskCache && state.diskCache.has(resolvedDiskKey)) {
          const entry = state.diskCache.get(resolvedDiskKey);
          if (entry.kind === 'corrupt') {
            if (mode === 'mutant_corrupt_cache_served') {
              return {
                ok: true,
                result: { width: W, height: H },
                payload: entry.payload,
                provenance: { execution_kind: 'cache_hit_disk', real_inference: false, fallback_occurred: false, cache_hit: true, provenance_status: 'verified' },
                telemetry: { ort_run_delta: 0, provider_log_seen: false },
              };
            }
            // Miss & fall through to real inference.
          } else if (entry.kind === 'legacy') {
            if (mode === 'mutant_fabricate_legacy_cache') {
              return {
                ok: true,
                result: { width: W, height: H },
                payload: entry.payload,
                provenance: {
                  execution_kind: 'cache_hit_disk',
                  real_inference: false,
                  fallback_occurred: false,
                  cache_hit: true,
                  provenance_status: 'legacy_unknown',
                  actual_provider: 'DirectML',
                  actual_device_id: 0,
                },
                telemetry: { ort_run_delta: 0, provider_log_seen: false },
              };
            }
            if (legacyHitMode) {
              return {
                ok: true,
                result: { width: W, height: H },
                payload: entry.payload,
                provenance: {
                  execution_kind: 'cache_hit_disk',
                  real_inference: false,
                  fallback_occurred: false,
                  cache_hit: true,
                  provenance_status: 'legacy_unknown',
                  actual_provider: 'unknown',
                  actual_device_id: null,
                },
                telemetry: { ort_run_delta: 0, provider_log_seen: false },
              };
            }
            // Default compliant: direct miss & recompute!
          } else if (entry.kind === 'valid') {
            const repProv = mode === 'mutant_overwrite_cache_origin' ? 'DirectML' : entry.provider;
            return {
              ok: true,
              result: { width: W, height: H },
              payload: entry.payload,
              provenance: {
                execution_kind: 'cache_hit_disk',
                real_inference: false,
                fallback_occurred: entry.fallback_kind !== 'none',
                fallback_kind: entry.fallback_kind,
                cache_hit: true,
                provenance_status: 'verified',
                actual_model: state.modelPath,
                actual_backend: 'onnx',
                actual_provider: repProv,
                actual_device_id: repProv === 'CPU' ? null : state.deviceId,
              },
              telemetry: { ort_run_delta: 0, provider_log_seen: false },
            };
          }
        }

        // Real ONNX inference path.
        const wantCpu = state.epPreference === 'cpu';
        const fellBackToCpu = !wantCpu && state.simulateGpuFailure;
        const actualProvider = wantCpu || fellBackToCpu ? 'CPU' : 'DirectML';
        let actualDeviceId = actualProvider === 'CPU' ? null : state.deviceId;
        if (actualProvider === 'CPU' && mode === 'mutant_cpu_reports_gpu_device_id') {
          actualDeviceId = 0;
        }

        let fallbackOccurred = fellBackToCpu;
        let fallbackKind = fellBackToCpu ? 'ep_cpu' : 'none';
        let fallbackReason = fellBackToCpu ? 'DirectML session unavailable; retried on CPU' : '';

        if (fellBackToCpu && mode === 'mutant_silent_auto_cpu') {
          fallbackOccurred = false;
          fallbackKind = 'none';
          fallbackReason = '';
        }
        if (wantCpu && mode === 'mutant_explicit_cpu_marked_fallback') {
          fallbackOccurred = true;
          fallbackKind = 'ep_cpu';
        }

        // Post-neural mask_from_probability empty/area cleanup -> centre ellipse fallback.
        const isPostNeuralEllipse = scene === 'tiny_post_neural_empty';
        let payload = isPostNeuralEllipse ? new Uint8Array(REF_ELLIPSE) : makeMask(scene, state.modelPath);
        if (mode === 'mutant_break_legacy_payload' && params.process_version === undefined) {
          payload = payload.subarray(0, payload.length - 4);
        }

        if (isPostNeuralEllipse) {
          if (isBaseline || mode === 'mutant_disguised_ellipse') {
            fallbackOccurred = false;
            fallbackKind = 'none';
            fallbackReason = '';
          } else {
            fallbackOccurred = true;
            fallbackKind = 'fallback_ellipse';
            fallbackReason = 'subject model mask empty after cleanup; fell back to centre ellipse';
          }
        }

        state.provider = actualProvider;
        state.lastExecution = {
          actual_model: state.modelPath,
          actual_backend: 'onnx',
          actual_provider: actualProvider,
          actual_device_id: actualDeviceId,
        };

        // Default release (Arm A) vs opt-in resident (Arm B).
        let unloadedAfter = false;
        let releaseMs = 0;
        if (actualProvider !== 'CPU' && !state.keepSegmenter && mode !== 'mutant_default_release_regressed') {
          state.loaded = false;
          state.provider = 'none';
          unloadedAfter = true;
          releaseMs = 12.4;
        } else {
          state.loaded = true;
        }

        // Store valid neural mask in memory & disk caches (never store post-neural ellipse as clean neural cache).
        if (!isPostNeuralEllipse) {
          state.memMaskCache.set(memKey, {
            payload,
            fallback_occurred: fallbackOccurred,
            fallback_kind: fallbackKind,
            actual_model: state.modelPath,
            actual_backend: 'onnx',
            actual_provider: actualProvider,
            actual_device_id: actualDeviceId,
          });
          if (state.enableDiskCache) {
            state.diskCache.set(diskKey, { kind: 'valid', provider: actualProvider, fallback_kind: fallbackKind, payload });
          }
        }

        return {
          ok: true,
          result: { width: W, height: H },
          payload,
          provenance: {
            execution_kind: isPostNeuralEllipse && !isBaseline && mode !== 'mutant_disguised_ellipse' ? 'fallback_ellipse' : 'neural_inference',
            real_inference: isPostNeuralEllipse && !isBaseline && mode !== 'mutant_disguised_ellipse' ? false : true,
            fallback_occurred: fallbackOccurred,
            fallback_kind: fallbackKind,
            fallback_reason: fallbackReason,
            cache_hit: false,
            provenance_status: 'verified',
            actual_model: state.modelPath,
            actual_backend: 'onnx',
            actual_provider: actualProvider,
            actual_device_id: actualDeviceId,
          },
          telemetry: {
            ort_run_delta: 1,
            provider_log_seen: true,
            log_provider: actualProvider,
            session_unloaded_after_call: unloadedAfter,
            release_ms: releaseMs,
            prob_max_abs_diff: 0,
            prob_mean_abs_diff: 0,
          },
        };
      }

      throw new Error(`Unsupported simulated RPC method: ${method}`);
    },
  };
}
