# CR-65F-ISNET-80D7 native probe

Standalone Windows x64 CPU probe for the frozen pre-registration at
`a8952c5:scripts/inference-study/isnet/oracle/PREREGISTRATION.md`.
It never changes product files, API, algorithms or defaults. All build outputs,
generated source copies and run results live outside the repository under
`../cr65f-isnet-80d7-evidence/dsh/`.

## Files

- `probe.cpp` — CLI (`measure`, `reference`, `check`), production-equivalent pipeline, timing,
  full-element checks, binary outputs and `report.json`.
- `probe_observer.hpp` — observation state shared by `probe.cpp` and the generated source copies.
- `build.mjs` — generates the instrumented product copies under `dsh/build/gen`, verifies every
  anchor count, compiles with `g++`, and writes `dsh/build/build-manifest.json` + `probe.exe`.
- `selftest.mjs` — runs fresh probe processes for measure A, reference A, check mode and CLI
  negative cases over the coordinator inputs; validates reports, binaries, frozen mask semantics,
  repeat exactness, image sensitivity, reference parity and recovery.

## Build

From the repository root (writes only under `../cr65f-isnet-80d7-evidence/dsh/build/`):

```powershell
node scripts/inference-study/isnet/native/build.mjs
node scripts/inference-study/isnet/native/selftest.mjs
```

The probe is built for x64 with MinGW-w64 GCC 16.2.0:

```text
g++ -std=c++20 -O2 -DNDEBUG <includes> <sources> -o dsh/build/probe.exe -static -lpsapi -lws2_32 -lshell32
```

No `-ffast-math` and no `-msse4.2`. Sources: `probe.cpp`, generated copies of
`engine/host/ai/ort_session.cpp`, `engine/host/subject_mask.cpp`,
`engine/host/segmentation_model.cpp`, `engine/host/ai/ai_runtime.cpp`, plus unmodified
`engine/host/local_adjust.cpp`, `engine/host/ai/inpaint_fast_ort.cpp`,
`engine/host/ai/inpaint_worker_proc.cpp`, `engine/host/ai/inpaint_worker_client.cpp`,
`engine/src/core/json.cpp` (same translation-unit set as `spk_segment_bench`).

Product files are read-only inputs to `build.mjs`. Each generated copy is produced by exact
string anchors; the build aborts unless every anchor occurs the expected number of times:

| Generated copy | Anchors (expected count) | Purpose |
| --- | --- | --- |
| `gen/ort_session.cpp` | include observer (1), same-options setter block (1), graph setter (1), open observation (1), raw output observation (1), Run-success counter (1), fallback-attempt observation (2) | R1: three real setter statuses on the options object used by `CreateSession`; reject any failure; observation hooks only otherwise |
| `gen/subject_mask.cpp` | include observer (1), threshold-loop capture (1) | R2: copy the frozen `smooth[i] >= 0.5f` mask straight after the production threshold loop; no double computation in timing |
| `gen/segmentation_model.cpp` | final namespace close (1) | export `probe_normalize_probability` wrapping the existing `normalize_probability`; existing paths unchanged |
| `gen/ai_runtime.cpp` | `cfg.allow_fallback = true;` (1) | reference path only: pin `allow_fallback=false` for strict CPU/no-fallback policy; CPU success path and outputs unchanged |

`build-manifest.json` records source/generated SHA-256, every anchor name and match count, compiler
version, flags, generated observer header hash and `probe.exe` SHA-256.

## CLI and environment

```text
probe.exe ORT_DIR MODEL INPUT_DIR OUTPUT_DIR ORDER MODE
```

- `ORT_DIR`: directory containing `onnxruntime.dll` (API 24, version 1.24.4; loaded path must be
  equivalent to `ORT_DIR/onnxruntime.dll`, else exit 3/2).
- `MODEL`: regular ISNet model file, not a Git LFS pointer, basename contains `isnet` and not
  `birefnet`. SHA-256 pinning is checked by the outer harness.
- `INPUT_DIR`: `0.f32` / `1.f32`, each exactly `12,582,912` bytes = `1024*1024*3` little-endian
  float32 HWC linear RGB, all finite. Measure/reference load images referenced by `ORDER`; check
  loads `0.f32` for recovery. Non-finite input or wrong size is rejected before inference (exit 2).
- `OUTPUT_DIR`: must exist; probe writes only inside it.
- `ORDER`: 1..64 chars of `0`/`1`. Measure uses 12-call alternating strings; reference uses `01`;
  check validates syntax and ignores the characters.
- `MODE`: `measure` | `reference` | `check`.
- Exit codes: `0` ok, `1` self-check/check failure, `2` preflight/CLI error, `3` open/run/runtime
  failure, `4` output write failure.

Environment preflight:
- `CLEARROLL_ORT_OPT_LEVEL` must be unset/empty or `basic` (BASIC graph optimization).
- Measure: no other config override; intra threads follow the production `OrtSessionWrapper`
  policy (`CLEARROLL_ORT_THREADS` → `SPEKTRALAB_ORT_THREADS` → hardware concurrency); `ep_request`
  is explicitly `cpu`, `allow_fallback=false`, one fresh session per process. The process does not
  load the DLL or touch ORT before the timed `session.open`, so `sessionOpenMs` includes DLL/model
  loading.
- Reference: requires effective `CLEARROLL_ORT_EP=cpu` and `CLEARROLL_RETOUCH_CACHE_DIR`
  unset/empty. It configures `AiRuntime::configure_runtime_dir(ORT_DIR)` and
  `configure_subject_segmenter_model(MODEL)`, times `subject_segmenter_available()` as
  `sessionOpenMs`, then runs both images through the unaltered production entry
  `predict_subject_probability(..., encoded_srgb=false)` and `subject_mask_from_probability`.
  `preprocessMs` and `normalizeMs` are reported as `0` because that public entry bundles them;
  `runMs` is the measured wall time of `predict_subject_probability` (linear preprocess + Run +
  min-max normalize); `maskMs` is measured around `subject_mask_from_probability` (includes SDF);
  `postprocessMs = normalizeMs + maskMs`. This distinction is also recorded in
  `report.referenceInfo`.
- Check: explicit strict CPU sessions; no env override needed beyond the OPT-level preflight.

All modes use `encoded_srgb=false` for linear RGB input (R3).

## Report (`OUTPUT_DIR/report.json`)

Run reports follow the camelCase structure in `a8952c5 oracle/oracle.test.mjs` (`makeValidRunReport`).
The probe records: `schema`, `mode`, `order`, `hardwareConcurrency`, `env`, `configOverride`,
`effectiveIntraThreads`, `runtime` (`ortVersion`, `ortApiVersion`, `loadedFromOrtDir`), `model`
(`name`, `bytes`, `isLfsPointer`), `build` (`arch`, `compiler`, `flags`), `execution`
(`epRequest`, `allowFallback`, `provider`, `fallbackUsed`, `vramBytes`, `freshSessionPerProcess`,
plus `vramMeasured:false`/`vramBasis`), `setters` (`intraOp`, `interOp`, `graphOpt` with
called/ok/value/level/error from the actual options-object calls), `diskCacheEnabled`,
`maskCacheEnabled`, `cacheHits`, `actualRunSuccesses` (counted by the generated observer),
`ellipseSubstitutions`, `droppedCalls`, `timing` (`sessionOpenMs`, `primaryMs`, `p95FullCallMs`),
`peakWorkingSetBytes`, `processCpuMs`, `selfChecks`, and `calls`.
Each call carries oracle fields (`position`, `imageId`, `runSucceeded`, `provider`, `cacheHit`,
`ellipseSubstituted`, `rawShape`, `rawMin`, `rawMax`, `preprocessMs`, `runMs`, `postprocessMs`,
`fullCallMs`) plus the requested diagnostics: `normalizeMs`, `maskMs`, `elapsedMs` (from session
open start to that call's end), `cpuMs` (process CPU time delta for the call), `workingSetBytes`
(current working set after the call). `fullCallMs` is the continuous wall time of the full
pipeline (prepare + run + normalize + mask/SDF); checks, hashing, logging and disk dumps happen
only after the timed series. `postprocessMs = normalizeMs + maskMs`; `primaryMs =
sessionOpenMs + sum(fullCallMs)`; `p95FullCallMs` is nearest-rank P95 of `fullCallMs`.

The outer coordinator adds `arm`, `exitCode`, `startedAtMs`, `timeoutTriggered`, `inheritedEnv`,
`timing.outerWallMs`, `runtime.ortDllSha256` and `model.sha256`; the probe does not fabricate them.

Check report: `mode:"check"`, `separateProcess:true` (declared contract; launcher runs it in a
separate process), `cases` with the six required names (`missing_model`, `corrupt_or_lfs_model`,
`wrong_ort_or_api`, `bad_input_shape`, `nonfinite_input`, `thread_setter_check`), each with
`rejected`, non-empty `error`, `fallbackUsed:false`, and diagnostic subcases; `recovery` with
`triggerCaseRejected`, `subsequentValidSucceeded`, `provider:"CPU"`, `fallbackUsed:false`,
`imageId:0`, `rawShape`, `ellipseSubstituted:false` and `outputsFiles` pointing to `1.prob`,
`1.mask`, `1.sdf` written from the recovered image 0 run. The outer harness attaches those binary
outputs to `recovery.outputs` before calling `verifyCheckModeReport`.

Check case notes (distinguishing measured vs injected):
- `missing_model`, `wrong_ort_or_api`, `bad_input_shape`: real product/ORT rejections (missing
  model path, invalid `onnxruntime.dll` load, real Run with wrong dims).
- `corrupt_or_lfs_model`: both a real Git LFS pointer preflight rejection and a real corrupt ONNX
  `CreateSession` rejection.
- `nonfinite_input`: real raw-input validator rejection plus a real Run rejection after placing
  NaN in the prepared tensor (`non-finite output` observed).
- `thread_setter_check`: clearly marked `injected:true`. Real ORT 1.24.4 `SetIntraOpNumThreads`
  and `SetInterOpNumThreads` accept all tested integer values, so a failing status cannot be
  produced from the product's valid parsing paths. The generated-copy hook injects one failing
  `intraOp` status to exercise the wrapper's reject-on-failure handling; additionally a real ORT
  rejection of an invalid graph optimization enum (`graph_optimization_level is not valid`) is
  recorded in the same case (`realOrtInvalidGraphEnumRejected:true`). `wrong_ort_or_api` exercises
  an invalid DLL load because no alternative API-version ORT DLL exists offline; version 1.24.4 /
  API 24 identity is verified on the valid runtime.

Output layouts (measure/reference, 1-based position): `N.prob` = 4,194,304 bytes float32
row-major 1024×1024 normalized probability; `N.mask` = 147,456 bytes uint8 0/1 row-major 384×384
captured frozen smooth-threshold mask; `N.sdf` = 589,824 bytes float32 row-major 384×384 signed
distance. All dumps happen after the timed series.

## Verification

```powershell
node scripts/inference-study/isnet/native/selftest.mjs
```

Local verification additionally ran the extracted frozen oracle
(`../cr65f-isnet-80d7-evidence/dsh/oracle-ref/verify-local.mjs`) against probe outputs:
`verifyRun` for measure A and reference A, `verifyCrossArmParity` for reference vs measure
(exact: prob/sdf maxAbs 0, 0 flips), and `verifyCheckModeReport` (with recovery binaries attached)
all returned `ok:true`. Authoritative acceptance remains with the coordinator / independent oracle.
