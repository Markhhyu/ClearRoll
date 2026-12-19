# CR-65F-DML-80D7 native ISNet DirectML probe

Standalone Windows x64 probe for the frozen `CR-65F-DML-80D7` pre-registration
(`research/dml-65f-80d7` at `6fcab36`, baseline `9d6ba8c437b615e9f1e30c77d38b7aedbe2ae4c9`).
It reuses the `#355` instrumented-copy approach: production sources stay untouched and
instrumented copies are generated into a caller-supplied fresh out-of-repository build
directory. Only this `native/` directory is written in the repository; every build output,
input, profile and report lives under explicit out-of-repository directories supplied by the
caller. No network, no product change, no real/private images.

## Files

- `probe.cpp` — CLI (`measure`, `profile`, `strict`, `invalid`), one-session repeated-image
  pipeline, timing, real Run counting, DXGI adapter enumeration and `report.json`.
- `probe_observer.hpp` — observation state shared by `probe.cpp` and the generated copies.
- `build.mjs` — generates the instrumented copies in a fresh build dir, verifies every anchor
  count, compiles with the Windows MinGW-w64 `g++` and writes `probe.exe` + `build-manifest.json`.
- `selftest.mjs` — sequential synthetic positive/negative self-tests in a fresh out-of-repo dir.
- `README.md` — this contract, report schema and sample.

No file in this directory deletes or overwrites existing directories/files. Existing
`OUTPUT_DIR` (non-empty) and existing build/test `--out` roots are refused.

## Build

```powershell
node scripts/inference-study/isnet/dml/native/build.mjs <fresh-out-of-repo-build-dir>
```

- The build directory argument is required; its parent must already exist and resolve outside
  the repository. The target must not exist. `build.mjs` creates only that single layer plus
  `gen/`, writes generated sources, `probe_observer.hpp`, `build-manifest.json` and `probe.exe`.
- Compiler: Windows x64 MinGW-w64 GCC 16.2.0, flags `-std=c++20 -O2 -DNDEBUG` (no
  `-ffast-math`), link `-static -lpsapi -lws2_32 -lshell32 -ldxgi -ldxguid -lole32 -lversion`.
- Translation units: `probe.cpp`, generated `gen/ort_session.cpp`, `gen/subject_mask.cpp`,
  `gen/segmentation_model.cpp`, plus unmodified `engine/host/ai/ai_runtime.cpp`,
  `engine/host/local_adjust.cpp`, `engine/host/ai/inpaint_fast_ort.cpp`,
  `engine/host/ai/inpaint_worker_proc.cpp`, `engine/host/ai/inpaint_worker_client.cpp`,
  `engine/src/core/json.cpp`.
- Anchors (every find string is matched and counted; mismatch aborts before compiling):
  | Generated copy | Instrumentation |
  | --- | --- |
  | `gen/ort_session.cpp` | observer include; observe and reject failures of the three real options-object setters (`SetIntraOpNumThreads`, `SetInterOpNumThreads`, `SetSessionGraphOptimizationLevel`); observe DML option calls (`DisableMemPattern`, `SetSessionExecutionMode(ORT_SEQUENTIAL)`, DML append) with return statuses; observe provider append and every real `CreateSession` result — the DML/provider branch, the open_impl CPU/no-EP fallback branch (including `invalid` device 15 fallback and `auto`/`cpu` sessions) and `rebuild_cpu` — recording success only when the real call returns null and failure as `ok:false` with error text; record open provider/want/device/threads/fallback policy; record each real `api_->Run` outcome immediately with the persistent-output buffer-reuse flag; observe mid-run fallback attempts; when armed by the probe only, set `session.disable_cpu_ep_fallback=1` with `GetSessionConfigEntry` readback (strict) and call `EnableProfiling` with the output-dir prefix (profile/strict); call `SessionEndProfiling` before session release. Observation only: it does not alter the product provider/fallback branches or return values. |
  | `gen/subject_mask.cpp` | observer include; capture the product `smooth[i] >= 0.5f` threshold mask immediately after its loop (before morphology, connected components and hole fill); record any centred-ellipse fallback in `ellipse_mask`. |
  | `gen/segmentation_model.cpp` | add exported wrappers `probe_to_square_input` and `probe_normalize_probability` around the existing production functions; existing paths unchanged. |

Pinned identities (read-only; same locks as `scripts/inference-study/native.mjs`):

| Item | Lock |
| --- | --- |
| `ORT_DIR/onnxruntime.dll` | ORT 1.24.4, C API 24, SHA-256 `e7eedec6a6f26dc39dc948276a75ef6d2bee3fff944d874ceed0bbd3b97bff40`, 17,328,152 bytes |
| `ORT_DIR/DirectML.dll` | DirectML 1.15.4, SHA-256 `9c9e6d822561c6c41b90e6994b3e8857cf1d66dbfb1e0c4c799c7c89b4e92da1`, 18,527,776 bytes |
| ISNet model | `isnet-general-use.onnx`, 178,648,008 bytes, SHA-256 `60920e99c45464f2ba57bee2ad08c919a52bbf852739e96947fbb4358c0d964a` |

`ORT_DIR` is only read for those two DLLs. `selftest.mjs` verifies those SHA-256 pins. The
probe itself deliberately does not hash the model inside the measured process (it would warm
the cold-session file cache and violate the report privacy rule); it verifies the loaded
module paths (`onnxruntime.dll` and `DirectML.dll` equivalent to `ORT_DIR`), API 24, version
strings, file sizes, and reports only booleans/versions/byte counts.

## CLI

```text
probe.exe ORT_DIR MODEL INPUT_DIR NEW_OUTPUT_DIR ORDER EP MODE
```

Exit codes: `0` ok, `1` self-check/validation failure, `2` preflight/CLI/input/output
precondition error, `3` session-open/Run/runtime failure, `4` output write failure. On failure
after a usable fresh `NEW_OUTPUT_DIR`, a `report.json` with `status:"failed"`, `error` and
`selfChecks.failures` is written (the probe still never writes into a non-empty or missing
output directory). Success runs are silent on stdout/stderr.

Environment preflight (rejected before any DLL/model load): `CLEARROLL_ORT_THREADS` /
`SPEKTRALAB_ORT_THREADS`, `CLEARROLL_ORT_EP` / `SPEKTRALAB_ORT_EP`, `CLEARROLL_ORT_DEVICE` /
`SPEKTRALAB_ORT_DEVICE`, `CLEARROLL_AI_KEEP_SEGMENTER` must be unset/empty (probe does not set
threads/EP/device via env); `CLEARROLL_RETOUCH_CACHE_DIR` must be unset/empty (prediction cache
disabled); `CLEARROLL_ORT_OPT_LEVEL` must be unset/empty or `basic`. Environment values are
reported only as booleans (plus the safe option-level enum).

### Inputs

- `ORDER`: 1..64 characters from digits `0..7`; repeats allowed. Each digit `N` references
  `INPUT_DIR/N.f32` and optional `INPUT_DIR/N.txt`.
- `N.f32`: HWC RGB little-endian float32, `width*height*3*4` bytes, all finite, validated
  before any ORT/model load. Wrong size or non-finite values are rejected.
- `N.txt`: optional whitespace-separated exactly three integers `w h encoded`; `8 <= w,h <= 1024`;
  `encoded` is `0` (linear RGB, converted by product `to_square_input` to sRGB) or `1` (native
  sRGB, clamped by product `to_square_input`). Missing `N.txt` defaults to `1024 1024 0`
  (the `#355` synthetic linear input layout). Non-square frames and `encoded=1` are supported.
- Working mask grid: same product formula as `build_subject_mask_uncached`:
  `scale = min(1, 384 / max(w,h))`, `mw = max(1, lround(w*scale))`, `mh = max(1, lround(h*scale))`.
  Both dimensions must be `>= 8`. `INPUT_DIR` is only read for referenced `N.f32`/`N.txt`.
- `NEW_OUTPUT_DIR`: must already exist and be an empty directory (no symlink). The caller
  creates a fresh per-process directory; the probe never creates/cleans/overwrites it outside
  its own `report.json`, `i.prob`/`i.mask`/`i.sdf` and (profile/strict only) `profile/` files.

### EP and MODE

| EP | Behavior |
| --- | --- |
| `cpu` | Explicit product `ep_request="cpu"`; `allow_fallback=false`; device follows product default (`0`). |
| `dml` | Explicit product `ep_request="dml"`; `allow_fallback=false` for `measure`/`profile`/`strict`; `allow_fallback=true` only for `invalid`; product default device (`0`) except `invalid` uses `15`. |
| `auto` | Leaves `ep_request` empty and `device_id=-1` so the product resolves `auto`/default device (env verified unset); `allow_fallback=true` as product default. |

| MODE | Behavior |
| --- | --- |
| `measure` | Profiling off. Persistent one-session timed series through ORDER; each call records preprocess (`to_square_input`), encapsulated `run_single_float` (tensor creation, H2D, real `Run`, sync copy to host, finite-output check), product `normalize_probability`, product `subject_mask_from_probability` (resample to working grid, 3x3 smooth + captured pre-morph threshold mask, morphology, connected components, hole fill, Chamfer SDF), and full call wall time including inter-stage gaps. `timing.validForPerformance=true`. |
| `profile` | Real ORT `EnableProfiling` with prefix under `NEW_OUTPUT_DIR/profile/`; `SessionEndProfiling` runs in the patched release. Raw profile JSON stays only in the synthetic output dir. Parses ORT Node trace events into per-node provider placement/execution counts and DML execution durations; `timing.validForPerformance=false`. DXGI adapter enumeration is included in every mode. |
| `strict` | Requires `EP=dml`. `allow_fallback=false`; additionally arms `session.disable_cpu_ep_fallback=1` (readback `"1"` required) and enables profiling so placement must show zero CPU/other nodes. Any unconfirmed config or non-DML node fails self-checks. |
| `invalid` | Requires `EP=dml`. Uses device `15` with `allow_fallback=true` to exercise the real product provider-append failure and CPU fallback; requires final provider `CPU`, `sessionFallbackOccurred=true`, recorded DML append failure, and successful CPU runs. Error text is reduced to safe words/error code (no raw logs/paths). |

`auto` allows the product's real fallback; report `session.provider` and
`session.autoCpuSelected` reflect the actual result. Mid-run fallback (`run_single_float` retry
after a failed run) is observed and reported; it is not expected/fail-checked only under
`auto`. Explicit `dml`/`cpu` arms have whole-session fallback disabled.

### Production pipeline and residency

- One fresh session per process (`session.openSuccesses == 1`), reused across all ORDER calls
  (persistent-session residency). No per-call unload between calls; `session.release()` runs
  once after the timed series (product default single-shot GPU unload is measured separately
  by the coordinator, not by this probe). `residency:"persistent-session"`,
  `singleShotUnload:false`.
- Same product functions as production: exported wrappers around `to_square_input` and
  `normalize_probability`; `OrtSessionWrapper::run_single_float` (same wrapper used by
  production segmentation); public `subject_mask_from_probability`. Prediction disk cache is
  unreachable (preflight rejects `CLEARROLL_RETOUCH_CACHE_DIR`); mask cache is bypassed by
  calling `subject_mask_from_probability` directly; product ellipse fallback is detected by an
  observer hook and fails `selfChecks` (`ellipseSubstituted`).
- `CLEARROLL_AI_KEEP_SEGMENTER` does not affect this probe (the probe owns its single session
  and never calls the auto-unload prediction entry).
- Real Run success count increments immediately after the real `api_->Run` returns null; each
  call reports `runAttemptsDelta`, `runSuccessesDelta`, `actualRunSuccessesTotal`,
  `providerBefore`/`providerAfterRun`/`providerAfterCall`, `midRunFallbackOccurred`, and
  `bufferReused` (product persistent-output buffer reuse; false only on the first successful
  Run, true afterwards).
- Threshold mask capture (`probe_obs::capture_threshold_mask`) copies the 384-grid byte mask
  inside `mask_from_probability` (sub-millisecond instrumentation overhead, documented; not
  an uninstrumented production claim). All binary outputs are written after the timed series.

## Outputs (0-based call position `i`)

Written after timing, in `NEW_OUTPUT_DIR`:

| File | Type / bytes | Shape (row-major) | Meaning |
| --- | --- | --- | --- |
| `i.prob` | float32, `1024*1024*4` | `[1024, 1024]` (H×W) | Product normalized probability in `[0,1]`. |
| `i.mask` | uint8 0/1, `mh*mw` | `[mh, mw]` (H×W) | Product `smooth[i] >= 0.5f` threshold mask **before** 3×3 morphology, connected components and hole fill. |
| `i.sdf` | float32, `mh*mw*4` | `[mh, mw]` (H×W) | Product final signed distance normalized by `1/min(mw,mh)`; positive inside the final subject mask, negative outside. Final mask is `sdf > 0` (report `finalMaskFromSdfSign:true`, `sdfPositivePixels`/`sdfNegativePixels`). |

Shapes are explicitly repeated in each call's `maskShape`, `sdfShape`, `probShape` and
`outputs` object. `mh`/`mw` follow the product formula above (e.g. 640×360 → 216×384,
512×320 → 240×384, 256×192 → 192×256, 1024×1024 → 384×384).

## `report.json` schema (`schema: "dml-native-probe/1"`)

Privacy rule: the report and console contain **no** filesystem paths, input contents, hashes
or raw logs. External ORT/product runtime error text is **never echoed**: only fixed
probe-authored labels are emitted (`setter failed`, `option call failed`, `config entry failed`,
`provider append failed`, `CreateSession failed`, `session open failed`, `run failed`,
`profiling failed`, and `session.status` is `ready (CPU)` / `ready (DirectML)` /
`open failed`). `Redactor::apply` consumes full drive/UNC paths including embedded spaces for
defense in depth. Raw ORT profile files remain only under the synthetic output dir's
`profile/` subdirectory and are never referenced by path in the report.

Top-level fields:

- `schema`, `status` (`ok`|`failed`), `mode`, `ep`, `residency`, `singleShotUnload`, `order`,
  `processId` (PID for controller PID→LUID lookup), `startedAtUnixMs`, `elapsedToReportMs`,
  `hardwareConcurrency`, `env` (booleans + `optLevelValue`), `inputs` (referenced ids,
  width/height/encoded/working grid/elements), `runtime` (`ortVersion`, `ortApiVersion`,
  `ortApiRequested`, `ortDllBytes`, `loadedFromOrtDir`, `ortModuleVerified`,
  `directmlDllBytes`, `directmlVersion`, `directmlLoaded`, `directmlFromOrtDir`),
  `model` (`kind`, `bytes`, `isLfsPointer`), `build` (`compiler`, `flags`, `standard`).
- `session`: `opened`, `openMs`, `releaseMs`, `openSuccesses`, `epArg`, `epRequestConfig`,
  `wantEpResolved`, `allowFallback`, `requestedDeviceId`, `deviceDefault`, `provider`,
  `sessionFallbackOccurred`, `autoCpuSelected`, `effectiveIntraThreads`, `setters`
  (`intraOp`/`interOp`/`graphOpt`: `called`,`ok`,`value`,`error`), `dmlOptions`
  (`disableMemPattern`/`executionSequential`/`appendDml`: `called`,`ok`,`error`), `strict`
  (`armed`,`nodeCpuFallbackDisabled`,`configSetAttempted`,`configSetOk`,`configSetError`,
  `configReadbackAttempted`,`configReadbackOk`,`configReadback`), `providerAttempts`
  (`name`,`ok`,`detail`), `sessionCreates` (`provider`,`ok`,`error`), `status` (fixed
  `ready (CPU)`/`ready (DirectML)`/`open failed` label). Whenever the actual provider is
  `DirectML` (including `auto` selecting DirectML), the identity guard requires
  `directmlLoaded=true`, `directmlFromOrtDir=true` and `directmlVersion` prefix `1.15.4`.
  `sessionCreates` records every real `OrtApi::CreateSession` call in the session
  lifecycle: the provider branch, the open_impl CPU/no-EP fallback branch (so CPU `measure`/
  `profile` and `invalid` device-15 fallback report `[{provider:"CPU", ok:true, error:""}]`)
  and `rebuild_cpu` mid-run retries. A failed `CreateSession` is recorded as `ok:false` with a
  fixed non-empty error (`CreateSession failed`) and never as a success; a successful one has
  `error:""`.
  Normal successful open paths have exactly one successful `CreateSession` whose `provider`
  equals `session.provider` (a mid-run `rebuild_cpu` fallback would add a second, CPU entry
  together with `fallbackAttempts`/`midRunFallbackOccurred`); provider-append failure remains
  in `providerAttempts` and `dmlOptions.appendDml`, and failed preflight reports have empty
  `sessionCreates`. These hooks are observation-only and do not change the product fallback
  branches, provider selection, status strings or return values.
- `timing`: `profilingEnabled`, `validForPerformance`.
- `dxgi`: `ok`, `error`, `adapterCount`, `requestedDeviceId`, `requestedAdapterLuid`,
  `adapters[]` with `index` (DXGI enumeration index), `luid`, `luidLow`, `luidHigh`,
  `vendorId`, `deviceId`, `description`, `dedicatedVideoMemoryBytes`/`MiB`,
  `sharedSystemMemoryBytes`/`MiB`, `isSoftware`, `adapterClass`
  (`software`|`discrete`|`integrated` heuristic: software flag/0x1414:0x008c, else dedicated
  >= 512 MiB discrete, else integrated). `requestedAdapterLuid` maps the product device id to
  the enumerated adapter index; the coordinator verifies the actual adapter with its own
  PID→LUID system query.
- `profile`: `enabled`, `rawFileWritten`, `rawFileInsideOutputDir`, `rawFileBytes`, `parseOk`,
  `parseError`, `eventCount`, `nodeEventCount`, `totalNodes`, `dmlNodes`, `cpuNodes`,
  `otherNodes`, `dmlNodeRatio`, `computeNodes`, `dmlComputeNodes`, `cpuComputeNodes`,
  `fusedNodes`, `dmlFusedNodes`, `literalComputeOpNodes`, `fusedCoreOpsUnobservable`,
  `computeObservation` (`observable`|`unknown_fused`|`none`), `fusedCorePlacement`
  (`unknown`|`none`), `dmlComputeRatio`, `nodePlacementGate` (`threshold:0.8`,
  `ratio`, `status`), `computePlacementGate` (`threshold:0.9`, `ratio`, `status`),
  `dmlNodeEvents`, `dmlNodeDurUs`, `dmlNodeDurMs`, `callRunSyncSumMs`,
  `dmlExecutionObserved`, `providerCounts`, `mixedProviderNodes[]`, `nodes[]`
  (`name`,`op`,`provider`,`executions`,`durUs`). Node keys combine the ORT event name,
  `node_index` when present, and `op_name`, so multiple fused nodes sharing `op_name`
  (e.g. several `DmlFusedNode` entries) remain distinct instead of collapsing into one key.
  `computeNodes`/`dmlComputeNodes` count only observable literal `Conv`/`MatMul`/`Gemm` Node
  events; a DirectML fused node hides its interior ops, so it is explicitly reported as
  unobservable (`fusedNodes`/`dmlFusedNodes`, `fusedCoreOpsUnobservable:true`,
  `computeObservation:"unknown_fused"`, `fusedCorePlacement:"unknown"`, `dmlComputeRatio:null`)
  and is **not** guessed to cover core compute ops. CPU profiling exposes individual ORT
  nodes (e.g. 370 nodes / 119 literal Conv/MatMul/Gemm) with `CPUExecutionProvider`.
  Explicit gates in `profile`/`strict` modes: for `EP=dml` and for `EP=auto` when the actual
  provider is `DirectML`, self-checks require `dmlNodes>0`, `dmlNodes/totalNodes >= 0.80`
  (`nodePlacementGate`), DML node events and duration, and either observable compute nodes
  with `dmlComputeNodes/computeNodes >= 0.90` (`computePlacementGate`) or fused nodes with
  explicit unknown compute placement (warning, no fabricated ratio); observable compute
  entries below 0.90 or no observable compute without fused evidence fail. Non-DML arms report
  gate status `not_applicable`. `callRunSyncSumMs + 0.5 >= dmlNodeDurMs` is also checked as the
  asynchronous undercount guard.
- `summary`: `callCount`, `warmCallCount`, `coldSessionCreateMs`, `firstCallMs`,
  `coldPlusFirstMs`, `warmMedianMs`, `warmP95Ms`, `allMedianMs`, `allP95Ms`, `maxCallMs`,
  `preprocessMedianMs`, `runSyncMedianMs`, `normalizeMedianMs`, `maskSdfMedianMs`,
  `sessionReleaseMs`, `totalActiveMs` (= openMs + sum fullCallMs), `totalActiveWithReleaseMs`,
  `actualRunSuccesses`, `actualRunAttempts`, `fallbackAttempts`, `ellipseFallbacks`,
  `processPeakWorkingSetBytesBeforeAnalysis`, `processPeakWorkingSetBytes`, `processCpuMs`,
  `processCpuAfterAnalysisMs`. P50 is the standard median (even count averages middle two);
  P95 is nearest-rank `sorted[ceil(0.95*n)-1]`. Warm = successful calls after the first;
  all calls include the first. `session.openMs` includes DLL load, Env, options, model load,
  EP/graph setup, `CreateSession` and bind_io; for profile/strict it also includes profiling
  setup. Units are ms except `*Bytes`.
- `peakWorkingSetBytesBeforeAnalysis`, `peakWorkingSetBytes`, `processCpuMs`,
  `processCpuAfterAnalysisMs`, `selfChecks` (`ok`, `failures[]`, `warnings[]`), `error`,
  `calls[]`.
- Per call: `position` (0-based), `imageId`, `runSucceeded`, `providerBefore`,
  `providerAfterRun`, `providerAfterCall`, `midRunFallbackOccurred`, `runAttemptsDelta`,
  `runSuccessesDelta`, `actualRunSuccessesTotal`, `fallbackAttemptsDelta`, `bufferReused`,
  `ellipseSubstituted`, `ellipseFallbacksTotal`, `runAttempts[]`, `timing` (`preprocessMs`,
  `runSyncMs`, `normalizeMs`, `maskSdfMs`, `stageSumMs`, `gapMs`, `fullCallMs`,
  `elapsedSinceSessionOpenMs`, `callCpuMs`, `workingSetBytes`), `rawShape`, `rawMin`,
  `rawMax`, `probShape`, `probMin`, `probMax`, `probForegroundFraction`, `maskShape`,
  `maskForegroundPixels`, `maskSource`, `sdfShape`, `sdfPositivePixels`, `sdfNegativePixels`,
  `sdfMin`, `sdfMax`, `finalMaskFromSdfSign`, `outputs` (`prob`/`mask`/`sdf` with `suffix`,
  `dtype`, `shape`, `layout`, and mask/SDF meanings).

Self-checks (non-empty `failures` ⇒ `status:"failed"`, exit 1): required call/session/Run
counts, provider identity/consistency per mode, no mid-run fallback outside `auto`, no ellipse
substitution, finite probability in `[0,1]`, non-degenerate probability/mask/SDF signs, exact
raw `[1,1,1024,1024]`, mask/SDF shapes match the product working grid, positive timings with
`stageSumMs <= fullCallMs`, profile raw file inside output dir and parseable, DML profile
nodes/events/duration present, strict zero non-DML nodes + config readback `"1"`, peak working
set <= 6 GiB.

### Sample (illustrative values; 1-call measure DML shape)

```json
{
  "schema": "dml-native-probe/1",
  "status": "ok",
  "mode": "measure",
  "ep": "dml",
  "residency": "persistent-session",
  "singleShotUnload": false,
  "order": "0",
  "processId": 12345,
  "startedAtUnixMs": 1797662385797,
  "elapsedToReportMs": 610.5,
  "hardwareConcurrency": 24,
  "env": {"threadsEnvSet": false, "epEnvSet": false, "deviceEnvSet": false,
          "retouchCacheDirSet": false, "optLevelEnvSet": false, "optLevelValid": true,
          "optLevelValue": null, "keepSegmenterSet": false, "segModelEnvSet": false,
          "ortDirEnvSet": false},
  "inputs": [{"id": 0, "width": 1024, "height": 1024, "encoded": 0,
              "workingWidth": 384, "workingHeight": 384, "elements": 3145728}],
  "runtime": {"ortVersion": "1.24.4", "ortApiVersion": 24, "ortApiRequested": 24,
              "ortDllBytes": 17328152, "loadedFromOrtDir": true, "ortModuleVerified": true,
              "directmlDllBytes": 18527776, "directmlVersion": "1.15.4.0",
              "directmlLoaded": true, "directmlFromOrtDir": true},
  "model": {"kind": "isnet", "bytes": 178648008, "isLfsPointer": false},
  "build": {"compiler": "g++ 16.2.0", "flags": ["-O2", "-DNDEBUG"], "standard": "c++20"},
  "session": {"opened": true, "openMs": 1027.6, "releaseMs": 86.5, "openSuccesses": 1,
              "epArg": "dml", "epRequestConfig": "dml", "wantEpResolved": "dml",
              "allowFallback": false, "requestedDeviceId": 0, "deviceDefault": true,
              "provider": "DirectML", "sessionFallbackOccurred": false, "autoCpuSelected": false,
              "effectiveIntraThreads": 24,
              "setters": {"intraOp": {"called": true, "ok": true, "value": 24, "error": ""},
                          "interOp": {"called": true, "ok": true, "value": 1, "error": ""},
                          "graphOpt": {"called": true, "ok": true, "value": 1, "error": ""}},
              "dmlOptions": {"disableMemPattern": {"called": true, "ok": true, "error": ""},
                             "executionSequential": {"called": true, "ok": true, "error": ""},
                             "appendDml": {"called": true, "ok": true, "error": ""}},
              "strict": {"armed": false, "nodeCpuFallbackDisabled": false,
                         "configSetAttempted": false, "configSetOk": false, "configSetError": "",
                         "configReadbackAttempted": false, "configReadbackOk": false,
                         "configReadback": ""},
              "providerAttempts": [{"name": "dml", "ok": true, "detail": "DirectML"}],
              "sessionCreates": [{"provider": "DirectML", "ok": true, "error": ""}],
              "status": "ready (DirectML)"},
  "timing": {"profilingEnabled": false, "validForPerformance": true},
  "dxgi": {"ok": true, "error": "", "adapterCount": 1, "requestedDeviceId": 0,
           "requestedAdapterLuid": "0x00000000-0x000111fd",
           "adapters": [{"index": 0, "luid": "0x00000000-0x000111fd", "luidLow": 70141,
                         "luidHigh": 0, "vendorId": 4318, "deviceId": 10272,
                         "description": "GPU adapter", "dedicatedVideoMemoryBytes": 8334082048,
                         "dedicatedVideoMemoryMiB": 7948, "sharedSystemMemoryBytes": 51264598016,
                         "sharedSystemMemoryMiB": 48889.73, "isSoftware": false,
                         "adapterClass": "discrete"}]},
  "profile": {"enabled": false, "rawFileWritten": false, "rawFileInsideOutputDir": false,
              "rawFileBytes": 0, "parseOk": false, "parseError": "", "eventCount": 0,
              "nodeEventCount": 0, "totalNodes": 0, "dmlNodes": 0, "cpuNodes": 0,
              "otherNodes": 0, "dmlNodeRatio": null, "computeNodes": 0, "dmlComputeNodes": 0,
              "cpuComputeNodes": 0, "fusedNodes": 0, "dmlFusedNodes": 0,
              "literalComputeOpNodes": 0, "fusedCoreOpsUnobservable": false,
              "computeObservation": "none", "fusedCorePlacement": "none",
              "dmlComputeRatio": null,
              "nodePlacementGate": {"threshold": 0.8, "ratio": null, "status": "not_applicable"},
              "computePlacementGate": {"threshold": 0.9, "ratio": null, "status": "not_applicable"},
              "dmlNodeEvents": 0, "dmlNodeDurUs": 0, "dmlNodeDurMs": 0,
              "callRunSyncSumMs": 58.7, "dmlExecutionObserved": false,
              "providerCounts": {}, "mixedProviderNodes": [], "nodes": []},
  "summary": {"callCount": 1, "warmCallCount": 0, "coldSessionCreateMs": 1027.6,
              "firstCallMs": 98.3, "coldPlusFirstMs": 1125.9, "warmMedianMs": null,
              "warmP95Ms": null, "allMedianMs": 98.3, "allP95Ms": 98.3, "maxCallMs": 98.3,
              "preprocessMedianMs": 8.0, "runSyncMedianMs": 58.7, "normalizeMedianMs": 2.3,
              "maskSdfMedianMs": 11.4, "sessionReleaseMs": 86.5, "totalActiveMs": 1125.9,
              "totalActiveWithReleaseMs": 1212.4, "actualRunSuccesses": 1,
              "actualRunAttempts": 1, "fallbackAttempts": 0, "ellipseFallbacks": 0,
              "processPeakWorkingSetBytesBeforeAnalysis": 566661120,
              "processPeakWorkingSetBytes": 566661120, "processCpuMs": 3100.0,
              "processCpuAfterAnalysisMs": 3100.0},
  "peakWorkingSetBytesBeforeAnalysis": 566661120,
  "peakWorkingSetBytes": 566661120,
  "processCpuMs": 3100.0,
  "processCpuAfterAnalysisMs": 3100.0,
  "selfChecks": {"ok": true, "failures": [], "warnings": []},
  "error": "",
  "calls": [{
    "position": 0, "imageId": 0, "runSucceeded": true,
    "providerBefore": "DirectML", "providerAfterRun": "DirectML", "providerAfterCall": "DirectML",
    "midRunFallbackOccurred": false, "runAttemptsDelta": 1, "runSuccessesDelta": 1,
    "actualRunSuccessesTotal": 1, "fallbackAttemptsDelta": 0, "bufferReused": false,
    "ellipseSubstituted": false, "ellipseFallbacksTotal": 0,
    "runAttempts": [{"providerBefore": "DirectML", "success": true, "bufferReused": false}],
    "timing": {"preprocessMs": 8.3, "runSyncMs": 58.7, "normalizeMs": 2.3, "maskSdfMs": 11.4,
               "stageSumMs": 80.7, "gapMs": 0.6, "fullCallMs": 81.3,
               "elapsedSinceSessionOpenMs": 1108.9, "callCpuMs": 2900.0,
               "workingSetBytes": 520000000},
    "rawShape": [1, 1, 1024, 1024], "rawMin": 0, "rawMax": 1,
    "probShape": [1024, 1024], "probMin": 0, "probMax": 1, "probForegroundFraction": 0.22,
    "maskShape": [384, 384], "maskForegroundPixels": 32683,
    "maskSource": "product smooth>=0.5f threshold before morphology",
    "sdfShape": [384, 384], "sdfPositivePixels": 32683, "sdfNegativePixels": 114773,
    "sdfMin": -0.545, "sdfMax": 0.25, "finalMaskFromSdfSign": true,
    "outputs": {"prob": {"suffix": ".prob", "dtype": "float32", "shape": [1024, 1024], "layout": "row-major"},
                "mask": {"suffix": ".mask", "dtype": "uint8", "values": [0, 1], "shape": [384, 384], "layout": "row-major", "meaning": "product smooth>=0.5f threshold before morphology"},
                "sdf": {"suffix": ".sdf", "dtype": "float32", "shape": [384, 384], "layout": "row-major", "meaning": "product signed distance normalised by 1/min(mw,mh); positive inside final subject mask; final mask = sdf > 0"}}
  }]
}
```

## Selftest

```powershell
node scripts/inference-study/isnet/dml/native/selftest.mjs `
  --probe <build-dir>/probe.exe --ort <ORT_DIR> --model <MODEL> `
  --out <fresh-out-of-repo-test-root>
```

- `--out` must not exist; its parent must exist and resolve outside the repository. The
  selftest creates one fresh layer plus `inputs/`, `neg-inputs/`, `bad-model/`, `bad-ort/`,
  `runs/` and preserves everything for inspection. No deletion or overwrite.
- Verifies the three SHA-256 pins and sizes above. Generates only synthetic inputs: `#355`
  scenes `0`/`1` (1024×1024 linear) plus self-made non-square linear (640×360), native-sRGB
  (512×320, `encoded=1`) and small unscaled working-grid (256×192, 128×96) frames.
- Runs probe child processes sequentially, one at a time, with timeout 120,000 ms each,
  clean `CLEARROLL_*`/`SPEKTRALAB_*`/`SPK_*` environment, and checks each report's peak
  working set against the 6 GiB budget. No parallel heavy load.
- 34 cases: `measure` CPU/DML/auto, CPU↔DML numeric parity (probability/SDF/flips/IoU/
  area thresholds from the frozen synthetic standard geometry; `areaRel` uses the final
  SDF-sign mask `sdf > 0`, not the pre-morphology `i.mask`), DML same-input repeat stability,
  non-square and `encoded=1` and unscaled working-grid shapes, `profile` DML and CPU node
  placement/execution evidence + explicit 0.80/0.90 gates (fused-only DML compute placement
  must be reported `unknown_fused`, not guessed) + raw profile only inside output dir,
  `strict` DML (`disable_cpu_ep_fallback` readback + zero non-DML nodes), `invalid` device
  15→CPU fallback with bit-exact CPU output and fixed error labels, a synthetic
  space/hostname/RAW-named ORT_DIR invalid-fallback counterexample, plus 21 negative cases
  (CLI/ORDER/EP/MODE, sidecar width/encoded/extra tokens, wrong `N.f32` size, non-finite
  input, missing input/model, sensitive space/hostname/RAW-like input path, LFS pointer,
  missing ORT DLL, env thread/cache overrides, non-empty/missing output dir, sentinel
  preservation). Every report/console is scanned for drive/UNC paths, 64-hex hashes,
  hostnames (`DESKTOP-`/`LAPTOP-`/`WIN-`), RAW extensions/names, `file://` URIs, local config
  names and forbidden private tokens. Successful runs assert exactly one successful
  `sessionCreates` entry matching the actual provider (CPU `measure`/`profile` arms and
  `invalid` fallback assert the single `CPU` create; DML arms assert `DirectML`), failed
  entries must carry an error, and failed preflight reports assert `sessionCreates == []`;
  whenever the actual provider is `DirectML` (including `auto`), `directmlLoaded`,
  `directmlFromOrtDir` and DirectML version `1.15.4` are required.
- Last local synthetic run before the CPU `CreateSession` observation addition: 32/32 passed
  (Windows x64, GCC 16.2.0, pinned ORT 1.24.4 / DirectML 1.15.4, synthetic inputs only).
  The subsequent CPU-observation and review-fix revisions were statically checked only in the
  worker (no compile/model run per coordinator isolation); the coordinator re-verifies the
  34-case selftest. See the coordinator for the official multi-run P50/P95 paired batch; the
  probe is only the single-process collection tool.

## Scope, gaps and risks

- Synthetic-only and single-machine: no real RAW/photo, no human subject, no blind quality
  evaluation; no product default change. Product default single-shot GPU unload is not
  measured here (persistent-session only; coordinator's separate arm).
- GPU dedicated VRAM peak, system-wide CPU state (`#357`), Vulkan contention, cancellation
  and device-loss injection are outside this probe (process working set and DXGI enumeration
  are reported; actual DML adapter must be confirmed by the coordinator's PID→LUID system
  query). Optional mid-run fault injection for `run_single_float` fallback was not added;
  whole-session fallback is covered by `invalid` and config/whole-session fallback off by
  `measure`/`strict`.
- DirectML EP fuses ISNet into one DML node event in ORT profiling; per-op Conv/MatMul/Gemm
  placement inside the fused node cannot be separated by ORT profiling alone (reported
  honestly as `unknown_fused` via `fusedNodes`/`fusedCorePlacement`, never guessed). CPU
  profiling exposes per-node ops. The native selftest covers probability/mask/SDF parity but
  not the stage-5 hair/far-field band metrics; those remain with the independent oracle.
- Profile/strict timings include ORT profiling overhead and are marked
  `validForPerformance=false`; measure mode has `profilingEnabled=false`.
- The threshold-mask copy hook adds sub-millisecond instrumentation overhead inside
  `subject_mask_from_probability`; no uninstrumented production timing claim is made.
- Report/console privacy is enforced by whitelisting fields and discarding external runtime
  error text in favor of fixed labels; raw ORT profile JSON is synthetic-only evidence
  written inside the caller's fresh output dir and must not be shared publicly.
