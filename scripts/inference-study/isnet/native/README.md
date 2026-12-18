# CR-65F-ISNET-80D7 native probe

Standalone Windows x64 CPU probe for the frozen pre-registration at
`a8952c5:scripts/inference-study/isnet/oracle/PREREGISTRATION.md`.
It never changes product files, API, algorithms or defaults. The repository only contains
this `native/` directory; every build output and run result is written to explicit
out-of-repository directories passed on the command line.

## Files

- `probe.cpp` — CLI (`measure`, `reference`, `check`), production-equivalent pipeline, timing,
  full-element checks, binary outputs and `report.json`.
- `probe_observer.hpp` — observation state shared by `probe.cpp` and the generated source copies.
- `build.mjs` — generates instrumented product copies in a caller-supplied fresh build dir,
  verifies every anchor count, compiles with `g++`, and writes `build-manifest.json` + `probe.exe`.
- `selftest.mjs` — runs fresh probe processes for measure A, measure B, reference A, check mode,
  CLI negative cases and sentinel-preservation cases; validates reports, binaries, frozen mask
  semantics, exact repeats, image sensitivity, parity and recovery.

No recursive deletion or overwrite exists in any of these files. Existing directories and files
are refused, never cleaned or replaced.

## Build

```powershell
node scripts/inference-study/isnet/native/build.mjs <fresh-out-of-repo-build-dir>
```

- The build directory argument is required. Its parent must already exist; the parent's real path
  must resolve outside the repository. The target must not exist (including as a symlink).
- `build.mjs` creates only that new single directory layer (`mkdir` non-recursive), then creates
  `gen/` inside it and writes generated sources, `probe_observer.hpp`, `build-manifest.json` and
  `probe.exe`. It never deletes or overwrites anything; on failure the partial evidence stays.
- Compiler subprocess timeout: 180,000 ms. Compiler: MinGW-w64 GCC 16.2.0 x64, flags
  `-std=c++20 -O2 -DNDEBUG` (no `-ffast-math`, no `-msse4.2`), link
  `-static -lpsapi -lws2_32 -lshell32`.
- Source translation units: `probe.cpp`, generated `gen/ort_session.cpp`, `gen/subject_mask.cpp`,
  `gen/segmentation_model.cpp`, `gen/ai_runtime.cpp`, plus unmodified
  `engine/host/local_adjust.cpp`, `engine/host/ai/inpaint_fast_ort.cpp`,
  `engine/host/ai/inpaint_worker_proc.cpp`, `engine/host/ai/inpaint_worker_client.cpp`,
  `engine/src/core/json.cpp` (same set as `spk_segment_bench`).

Product files remain untouched. Anchors are exact strings, each matched and counted; the build
aborts unless every expected count holds:

| Generated copy | Anchors (expected count) | Purpose |
| --- | --- | --- |
| `gen/ort_session.cpp` | include observer (1), same-options setter block (1), graph setter (1), open observation (1), raw output observation (1), Run-success counter immediately after `st = api_->Run(...)` (1), fallback-attempt observation (2) | R1: three real setter statuses on the options object used by `CreateSession`; reject any failure. Run success increments by one immediately when that Run's `st` is null. All other hooks are observation only. |
| `gen/subject_mask.cpp` | include observer (1), threshold-loop capture (1) | R2: copy the frozen `smooth[i] >= 0.5f` mask directly after the production threshold loop; no double computation in timing. |
| `gen/segmentation_model.cpp` | final namespace close (1) | export `probe_normalize_probability` wrapping existing `normalize_probability`; existing paths unchanged. |
| `gen/ai_runtime.cpp` | `cfg.allow_fallback = true;` (1) | reference path only: pin `allow_fallback=false` for strict CPU/no-fallback policy; CPU success path and outputs unchanged. |

`build-manifest.json` records compiler, flags, source/generated SHA-256, every anchor count,
observer header hash, probe executable hash/size, and notes. The Run-success hook counts one
increment per real `api_->Run` call whose status is null; `openSuccesses` in the observer counts
successful fresh session opens and is checked to equal 1 per process.

## CLI and environment

```text
probe.exe ORT_DIR MODEL INPUT_DIR OUTPUT_DIR ORDER MODE
```

- `ORT_DIR`: directory containing `onnxruntime.dll` (API 24, version 1.24.4; loaded path must be
  equivalent to `ORT_DIR/onnxruntime.dll`, else exit 2/3).
- `MODEL`: regular ISNet model file, not a Git LFS pointer, basename contains `isnet` and not
  `birefnet`. SHA-256 pinning is checked by the outer harness.
- `INPUT_DIR`: `0.f32` / `1.f32`, each exactly `12,582,912` bytes = `1024*1024*3` little-endian
  float32 HWC linear RGB, all finite. Measure/reference load images referenced by `ORDER`; check
  loads `0.f32` for recovery. Wrong size or any non-finite sample is rejected before inference
  (exit 2).
- `OUTPUT_DIR`: must already exist and be **empty** (`directory_iterator == end`). The probe
  rejects non-empty output (including a pre-existing `native.log`) and missing directories without
  creating or deleting anything (exit 2). The caller/coordinator creates a separate fresh empty
  directory and passes it per process.
- `ORDER`: 1..64 chars of `0`/`1`. Measure uses 12-call alternating strings; reference uses `01`;
  check validates syntax and ignores the characters.
- `MODE`: `measure` | `reference` | `check`.
- Exit codes: `0` ok, `1` self-check/check failure, `2` preflight/CLI/output precondition error,
  `3` open/run/runtime failure, `4` output write failure.

Check mode creates `OUTPUT_DIR/check-tmp` atomically with single-layer `create_directory` and
refuses if it already exists; it never removes `check-tmp` or its files, preserving evidence
(`lfs.onnx`, `isnet-corrupt.onnx`, `bad-ort/onnxruntime.dll`).

Environment preflight:
- `CLEARROLL_ORT_OPT_LEVEL` must be unset/empty or `basic` (BASIC graph optimization).
- Measure: no config override; intra threads follow the production `OrtSessionWrapper` policy
  (`CLEARROLL_ORT_THREADS` → `SPEKTRALAB_ORT_THREADS` → hardware concurrency); `ep_request` is
  explicitly `cpu`, `allow_fallback=false`, one fresh session per process. Nothing loads the DLL
  or touches ORT before the timed `session.open`, so `sessionOpenMs` includes DLL/model loading.
- Reference: requires effective `CLEARROLL_ORT_EP=cpu` and `CLEARROLL_RETOUCH_CACHE_DIR`
  unset/empty. It calls `AiRuntime::configure_runtime_dir(ORT_DIR)` and
  `configure_subject_segmenter_model(MODEL)`, times `subject_segmenter_available()` as
  `sessionOpenMs`, then runs both images through the unaltered production entry
  `predict_subject_probability(..., encoded_srgb=false)` and `subject_mask_from_probability`.
  `preprocessMs` and `normalizeMs` are reported as `0` because that public entry bundles them;
  `runMs` is measured wall time of `predict_subject_probability` (linear preprocess + Run +
  min-max normalize); `maskMs` measures `subject_mask_from_probability` (includes SDF);
  `postprocessMs = normalizeMs + maskMs`. This is also stated in `report.referenceInfo`.
- Check: explicit strict CPU sessions; only the OPT-level preflight applies.
- All modes use `encoded_srgb=false` for linear RGB input (R3).

## Report (`OUTPUT_DIR/report.json`)

Run reports keep the camelCase structure of `a8952c5 oracle/oracle.test.mjs`
(`makeValidRunReport`): `schema`, `mode`, `order`, `hardwareConcurrency`, `env`, `configOverride`,
`effectiveIntraThreads`, `runtime` (`ortVersion`, `ortApiVersion`, `loadedFromOrtDir`), `model`
(`name`, `bytes`, `isLfsPointer`), `build` (`arch`, `compiler`, `flags`), `execution`
(`epRequest`, `allowFallback`, `provider`, `fallbackUsed`, `vramBytes`, `freshSessionPerProcess`,
plus `vramMeasured:false`/`vramBasis`), `setters` (`intraOp`, `interOp`, `graphOpt` with
called/ok/value/level/error from the actual options-object calls), `diskCacheEnabled`,
`maskCacheEnabled`, `cacheHits`, `actualRunSuccesses` (generated Run observer count),
`ellipseSubstitutions`, `droppedCalls`, `timing` (`sessionOpenMs`, `primaryMs`, `p95FullCallMs`),
`peakWorkingSetBytes`, `processCpuMs`, `selfChecks`, `calls`.
Each call carries oracle fields (`position`, `imageId`, `runSucceeded`, `provider`, `cacheHit`,
`ellipseSubstituted`, `rawShape`, `rawMin`, `rawMax`, `preprocessMs`, `runMs`, `postprocessMs`,
`fullCallMs`) and diagnostics (`normalizeMs`, `maskMs`, `elapsedMs` from session-open start to
call end, `cpuMs` process CPU delta for the call, `workingSetBytes` after the call).
Timing does not include dumps, hashing, checks or logging; `postprocessMs = normalizeMs + maskMs`,
`primaryMs = sessionOpenMs + sum(fullCallMs)`, `p95FullCallMs` is nearest-rank P95.

The outer coordinator adds `arm`, `exitCode`, `startedAtMs`, `timeoutTriggered`, `inheritedEnv`,
`timing.outerWallMs`, `runtime.ortDllSha256`, `model.sha256`; the probe never pre-fills them.

Check report: `mode:"check"`, `separateProcess:true` (declared contract; launcher runs it in a
separate process), `cases` with the six required names (`missing_model`, `corrupt_or_lfs_model`,
`wrong_ort_or_api`, `bad_input_shape`, `nonfinite_input`, `thread_setter_check`), each with
`rejected`, non-empty `error`, `fallbackUsed:false` and subcase diagnostics; `recovery` with
`triggerCaseRejected`, `subsequentValidSucceeded`, `provider:"CPU"`, `fallbackUsed:false`,
`imageId:0`, `rawShape`, `ellipseSubstituted:false` and `outputsFiles` for `1.prob`, `1.mask`,
`1.sdf` written from the recovered image 0 run. The outer harness attaches those binaries to
`recovery.outputs` before calling `verifyCheckModeReport`.

Check case notes:
- `missing_model`, `wrong_ort_or_api`, `bad_input_shape`: real product/ORT rejections.
- `corrupt_or_lfs_model`: real Git LFS pointer preflight rejection plus real corrupt-ONNX
  `CreateSession` rejection.
- `nonfinite_input`: real raw-input validator rejection plus real Run rejection after placing NaN
  in the prepared tensor (`non-finite output` observed).
- `thread_setter_check`: `injected:true`, a **simulated** failing setter status injected through
  the generated-copy test hook to exercise the wrapper's reject-on-failure path. Real ORT 1.24.4
  accepted only the tested integer values (`SetIntraOpNumThreads`: -1, 0, 1, 24, 256, 257, 65536,
  1000000, INT_MIN, INT_MAX; `SetInterOpNumThreads`: -1, 0, 1, 256, 100000); this is not a claim
  about all integers. A real ORT rejection of an invalid graph optimization enum
  (`graph_optimization_level is not valid`) is recorded in the same case.
- `wrong_ort_or_api` exercises an invalid DLL load because no alternative API-version ORT DLL is
  available offline; version 1.24.4 / API 24 identity is verified on the valid runtime.

Outputs (measure/reference, 1-based position): `N.prob` 4,194,304 bytes float32 row-major
1024×1024 normalized probability; `N.mask` 147,456 bytes uint8 0/1 row-major 384×384 captured
frozen smooth-threshold mask; `N.sdf` 589,824 bytes float32 row-major 384×384 signed distance.
Dumps happen after the timed series.

## Selftest

```powershell
node scripts/inference-study/isnet/native/selftest.mjs `
  --probe <probe.exe> --inputs <inputs-dir> --ort <ort-dir> `
  --out <fresh-out-of-repo-selftest-root> [--model <isnet.onnx>]
```

- `--probe`, `--inputs`, `--ort`, `--out` are required; `--out` must not exist, its parent must
  exist, the parent real path must be outside the repository, and the root is created as one fresh
  layer. No directory or file is ever deleted; `bad-inputs/`, sentinel directories and check-tmp
  evidence stay under the root.
- Probe child processes are spawned from the fresh out-of-repo root with explicit absolute args;
  timeout 240,000 ms per full run (PLAN process timeout) and 30,000 ms for CLI negatives.
- Covers: measure A (`010101010101`, default threads = hardwareConcurrency); measure B
  (`101010101010`, `CLEARROLL_ORT_THREADS=12`, arm/role self-test); reference A (`01`,
  `CLEARROLL_ORT_EP=cpu`); check mode (six negatives + recovery, `check-tmp` preserved); CLI and
  non-finite input rejection; sentinel preservation (non-empty output dir with `keep.txt` and
  `native.log`, pre-existing `check-tmp`, missing output dir, existing selftest `--out`).
- Run-count checks: `actualRunSuccesses == order.length` in every run report (12/12 measure A,
  12/12 measure B, 2/2 reference A), per-call increment exactly 1 checked in the probe, recovery
  increment exactly 1, and one successful fresh session open per process.
