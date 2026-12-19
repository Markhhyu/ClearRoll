# CR-65F-DML-AB-80D7 isolated lifecycle host: native tools

This directory contains the DeepSeek developer's isolated pieces for the
lifecycle study of the same-version production host (`clearroll-host.exe`)
running ISNet FP32 subject segmentation on DirectML:

- `build.mjs` — copies the necessary repository sources into a fresh
  out-of-repository directory, applies exact-count/ fail-closed observer
  patches (or `--clean` for an unmodified control build), and builds a Release
  host with CMake + Ninja + GCC.  It never modifies the repository and never
  copies any `.onnx` model file.
- `lifecycle_obs.hpp` — header copied only into the generated source copy.
  It observes real production calls and provides optional DXGI memory and
  quality diagnostics.  No product ABI, protocol, provider/fallback or thread
  policy is changed.
- `driver.py` — importable Python driver (`Host`) compatible with the #359
  `dml/host.py` surface plus slot requests, event readback/verification,
  real-state helpers, explicit same-image-cache versus distinct-image-Run
  classification, and settlement.
- `test_offline.py` — device-free self-test (protocol frames, event and
  privacy checks, driver flow against a pure-Python protocol peer, build
  anchor `--check`).  Requires no GPU, model load or compiler.
- `selftest.py` — real synthetic host self-test for A/B, continuous slots,
  mask/prediction cache, explicit unload/rebuild, configure 120, failure
  recovery, CPU reference and quality export.  Needs the device token and a
  previously built diagnostic host.

Everything written at runtime (build tree, host working directories, cache,
quality exports, logs) stays in caller-supplied out-of-repository directories.
The driver never prints host stderr, model content, image pixels or paths; the
selftest writes only fixed boolean/numeric summary fields.

## Build

Read-only dependencies are taken from the main tree's `build/deps` directory;
the pinned runtime DLLs under `<deps>/onnxruntime/win-x64` are verified against
the two SHA-256 pins from #359 before any build, and the repository model is
verified by the driver before use.  LFS models are never copied into the
generated source tree; the host is pointed at the repository model through
`CLEARROLL_SEGMENTATION_MODEL`.

```powershell
# device-free anchor / pin / path check (writes nothing)
node scripts/inference-study/isnet/lifecycle/native/build.mjs --check --deps $deps

# fresh out-of-repo directory; requires exclusive device token for compile
node scripts/inference-study/isnet/lifecycle/native/build.mjs $work/host-build --deps $deps

# optional unmodified clean control build for measurement-overhead comparison
node scripts/inference-study/isnet/lifecycle/native/build.mjs $work/host-clean --deps $deps --clean
```

- `$deps` is the read-only main-tree `build/deps` directory; `$work` is an
  exclusive out-of-repository directory (for example a sibling `*-out` tree).
- The build script creates only the fresh single-layer output directory
  (refusing an existing target or a parent inside the repository).
- It generates the instrumented copies under `<out>/src/engine/` (11 files,
  54 anchored patches at baseline `d109058`, including the generated
  `engine/src/gpu/vulkan_gpu.cpp` physical-device LUID record; any mismatch
  aborts before compiling), writes `<out>/build-manifest.json` and builds
  `<out>/build/engine/host/clearroll-host.exe` and
  `<out>/build/engine/resources`.
- CMake arguments are fixed to `-G Ninja -DCMAKE_BUILD_TYPE=Release`,
  `-DSPEKTRALAB_REQUIRE_VULKAN=ON`, `-DSPEKTRALAB_BUILD_NATIVE_RAW=ON`,
  `-DSPEKTRALAB_BUILD_HOST=ON`, `-DSPEKTRALAB_STATIC_RUNTIME=ON`,
  `-DSPEKTRALAB_LIBRAW_OPENMP=ON`, `-DSPEKTRALAB_BUILD_DESKTOP=OFF`,
  `-DSPEKTRALAB_ENABLE_LTO=OFF`, `-DBUILD_TESTING=OFF`,
  `-DSPEKTRALAB_DEPS_DIR=$deps`; `glslang.exe` defaults to
  `<deps>/glslang-16.7.0/bin/glslang.exe` (override with `--glslang`), and
  the build runs with `--parallel 5`.
- `--clean` builds the same out-of-repository source copy with no observer
  header and no patches; it is a control binary, not the main study host.

## Host interface contract (`driver.py`)

```python
from driver import Host, verify_pins, write_slot
```

```python
Host(build, folder, ort, model, stop, arm, ep="auto", *,
     cache_dir=None, mem=False, quality=False, exclusive=True,
     verify=True, diagnostics=True, timeout_s=240, max_payload=512 << 20)
```

- `build`: build root (`<out>/build`) containing `engine/host/clearroll-host.exe`
  and `engine/resources`; verified against `hello.resources_dir`.
- `folder`: existing process-exclusive working directory.  It is the host child
  `cwd`, all `AppData`/cache/quality outputs stay inside it, and slot files
  are only read as fixed relative names from it.  The driver never accepts a
  path from an RPC for slot inputs.
- `ort`, `model`: pinned runtime directory and repository LFS model.  With
  `verify=True` (default) the three #359 SHA-256 pins are checked via
  `trial.pins` once per process/argument pair.  `model` must resolve to the
  repository pinned ISNet file; LFS pointers fail the pin check.
- `stop`: stop-file path watched by the watchdog.
- `arm`: `"A"` (default release; child env has no
  `CLEARROLL_AI_KEEP_SEGMENTER`) or `"B"` (only the child env gets
  `CLEARROLL_AI_KEEP_SEGMENTER=1`).  Parent environment is never modified.
- `ep`: `"auto"` (no EP env; auto DirectML on this machine), `"cpu"` (explicit
  `CLEARROLL_ORT_EP=cpu` #359 reference) or `"dml"` (explicit DML).
  `OMP_NUM_THREADS=4` is set in both arms.  A positional legacy call
  `Host(..., stop, "cpu")` is accepted as `ep` with arm A.
- `cache_dir`: default `None` leaves `CLEARROLL_RETOUCH_CACHE_DIR` unset (as
  required by frozen §1.1/§2.2 and #359), and `telemetry.env` strips inherited
  `CLEARROLL_*` so no production or shared cache is ever reachable — this is
  the default isolation.  For the explicit cache self-test pass
  `cache_dir=True` (uses `folder/prediction-cache`) or a fresh directory inside
  `folder`; outside paths and symlinks are refused.  Distinct images therefore
  run; a different slot with identical input hits the isolated disk cache.
- `mem`: when `True` the child receives `CLEARROLL_LIFECYCLE_MEM=1`; the host
  samples this process's DXGI adapter-0 LUID and
  `IDXGIAdapter3::QueryVideoMemoryInfo(0, DXGI_MEMORY_SEGMENT_GROUP_LOCAL)` at
  stage points and adds `memOk/memUsage/memBudget/memAvailReserve/
  memReservation/luidMatch` fields.  `luidMatch` is the local equality result
  between DXGI adapter 0 and the physical device actually selected by the
  engine (`vkGetPhysicalDeviceProperties2` ->
  `VkPhysicalDeviceIDProperties::deviceLUID`, recorded once in the generated
  `engine/src/gpu/vulkan_gpu.cpp` copy).  Raw LUIDs never leave the host
  process; only the equality boolean is serialized.  Default off.
- `quality`: when `True` the child receives `CLEARROLL_LIFECYCLE_QUALITY=1`;
  production source RGB, normalized probability, pre-morphology
  `smooth>=0.5f` mask and final SDF are written under `folder/quality/<req>/`
  (`0.f32`, `0.txt`, `0.prob`, `0.mask`, `0.sdf`) and are readable with #359
  `quality.read(folder/quality/<req>, 0, (mh, mw))`.  Default off; treat these
  runs as diagnostic, not timing arms.
- `diagnostics`: when `False` sets `CLEARROLL_LIFECYCLE_DIAG=0` (observer hooks
  become no-ops, for overhead controls).  `exclusive=True` calls
  `telemetry.exclusive()` before spawn; pass `False` only if the coordinator
  manages competing hosts.
- Watchdog guards mirror #359 `host.py`: 240 s timeout (configurable for
  tests), stop file, 10-sample external-load window, AC power state, 6 GiB
  working-set budget, 4 MiB stderr buffer end-point.  The host protocol is
  validated frame-by-frame; event frames may arrive before responses; response
  headers are validated before reading payload bytes; payload limit is
  relaxed to the host's 512 MiB bound so full-size `render_view` payloads
  (which may exceed 64 MiB) are read and checked after the header.
- Compatible #359 surface: `resources`, `seq`, `sid`, `log`, `start`, `proc`,
  `peak`, `raw`, `gpu`, `rpc(method, **params) -> (result, payload, elapsed_ms)`,
  `open(photo)`, `view(generation, source=False, ...)`, `subject(slot=None, ...)`,
  `segment_times(ep)`, context manager, and one-open-per-host.  `view` accepts
  overrides such as `tier="full", long_edge=0` for full-resolution previews
  and `require_uncached=False` when a cache hit is intentionally requested.
- Additions: `request(method, params, allow_error=False)` (no raw error
  message is returned; only the fixed error code),
  `write_slot(slot, rgb)` / `put_slot`, `slot_subject`, `ai_status()`,
  `configure_runtime(...)`, `ai_unload(task=None)`,
  `configure_ai_models(...)`, `set_segmentation_model(path)`,
  `module_check(dml)`, `quality_dir(request_id)`, `event_mark()`,
  `events_since(mark)`, `events_for(req)`, `events_named(name)`,
  `classify_slot_outcome(slot, mark)`, `verify_events(allow_empty=False)`,
  `check_alive()`, `segment_times_all(ep)`, `accounting()`, `close()`.
- `classify_slot_outcome` returns one of `same_image_mask_cache_hit`,
  `same_image_prediction_cache_hit`, `real_run` from observed events, making
  same-image cache hits and distinct-image Runs explicit.
- `close()` / context exit sends `close` + `shutdown`, waits for exit, drains
  and verifies trailing stdout is empty, joins both watcher threads, closes
  pipes, and returns settlement accounting (outer ms, open ms, call count,
  RPC sum, payload bytes, peak working set, return code, guard/teardown
  status, events count).  `verify_events()` after close checks event
  sequencing, QPC timebase consistency, request/queue/run pairing,
  session generation uniqueness, unload reasons, and privacy patterns.

### Slot input format

`mask_preview` accepts an optional integer research parameter `slot` (0..7)
only with one subject layer.  It rejects non-integer/out-of-range values and
never reads a path from the request.  The generated host reads
`<slot>.f32` and `<slot>.txt` from the process cwd (the driver's `folder`):

- `N.txt`: exactly `width height encoded`; `width,height` in 8..1024,
  `encoded` must be `1` (sRGB-encoded, same as #359 `Study.prepare` output).
- `N.f32`: HWC RGB little-endian float32, `width*height*3` values, all finite
  and in `[0,1]`; `width*height*3*4` bytes.  Both files must be regular,
  non-symlink files.
- The loaded source replaces `ensure_subject_source`'s result for that request
  only; `view_request`, frame layout, production `build_subject_mask`,
  prediction cache, mask cache, coverage and subject mask/SDF path are reused.
  The mask cache key appends `|slot=N`, so the same image under another slot
  is a mask-cache miss but can hit the isolated disk prediction cache.
- Normal `mask_preview` without `slot` is unchanged.

### Events

The generated host emits protocol-compatible event frames
`{"event": "lifecycle", "schema": 1, ...}` from `main.cpp` before the
corresponding response (no `id`/`ok`/`result`/`error` keys, so #359
`Host.rpc` ignores them while this driver records them).  Base fields: `seq`
(process-increasing), `name`, `req` (request id; 0 for idle events), `slot`,
`gen` (unique CreateSession generation, also carried by the active wrapper),
`t` (QPC ticks) and `qpf` (QPC frequency, aligned with Python
`perf_counter`).  Event names include: `queue_begin`/`queue_end` (main worker
gpu_mutex scope, for Vulkan serialization checks), `request_begin`/
`request_end`, `session_open_begin`/`session_open`, `session_create`,
`session_release` (with `reason`: `default_release`, `explicit`, `idle`,
`memory_pressure`, `reconfigure`, `switch_model`, `clear_model`,
`editor_suspend`, `rebuild_cpu`, ...), `session_rebuild`, `run_begin`/`run_end`
(real `api_->Run` around the call, `bufferReused`, `success`), `run_fallback`,
`infer_done`, `prediction_cache_hit`, `prediction_cache_store`, `mask_cache`,
`mask_cache_clear`, `slot_loaded`, `slot_rejected`, `ellipse_fallback`,
`threshold_mask`, `sdf_result`, `quality_export`, `open_session`,
`render_view_done`, `export_done`, `ai_configure`, `idle_trim`, `mem_stage`.
Failure responses record `request_end` with `success:false` and `errorCode`
(fixed error code only; raw error text, logs, paths and pixel data are never
included).

### Memory stage S1 contract

- Normal `mask_preview` does **not** call `trim_idle_memory` (the product path
  is unchanged and the generated host adds no trim).  With the memory switch
  on, `mem_stage("S1")` is recorded immediately after `ensure_subject_source`
  succeeds (or after a research slot source is loaded) and before
  `build_subject_mask` / any ONNX session creation.  An additional
  `mem_stage("pre_session")` is recorded in `predict_subject_probability`
  immediately before `with_ort_session` (after prediction-cache lookup).
- Native `render_view` with a subject local layer uses `prepare_view_local`:
  `ensure_subject_source` renders the source, production
  `trim_idle_memory` runs only when `fresh_subject_source` is true, then
  `mem_stage("S1")` is recorded after that trim and before
  `prepare_gpu_local_layers`.  The export subject-source path records the
  same post-trim S1.  When the source is already cached
  (`fresh_subject_source == false`), production does not trim and S1 is still
  recorded after the source step.
- Memory events carry `memOk`, `memUsage`, `memBudget`, `memAvailReserve`,
  `memReservation` and `luidMatch`; they never contain raw LUID fields, and
  `driver.Host.verify_events()` rejects events with `luidLow`/`luidHigh`.

## Offline self-test (no device token)

```powershell
$env:TEMP = "$work/tmp"; $env:TMP = "$work/tmp"
python -B scripts/inference-study/isnet/lifecycle/native/test_offline.py --deps $deps
```

This checks anchor counts/pins with `build.mjs --check` (no writes, no
compiler), the protocol guards with in-memory frames, `write_slot` validation,
and a complete Host flow (hello/open/slot cache classifications, failure
recovery, full-size >64 MiB payload, events verification, accounting) against
a pure-Python protocol peer.  It needs no GPU or model load.

## Real synthetic command (device token required)

Ask the coordinator for the exclusive device before compiling or running this.

```powershell
$out   = "<fresh out-of-repo dir>"          # e.g. sibling ...-out
$deps  = "<main tree>/build/deps"           # read-only pinned dependencies
$model = "<this repo>/engine/resources_product/segmentation/isnet-general-use.onnx"
node scripts/inference-study/isnet/lifecycle/native/build.mjs "$out/host-build" --deps $deps
$env:TEMP = "$out/tmp"; $env:TMP = "$out/tmp"
python -B scripts/inference-study/isnet/lifecycle/native/selftest.py `
  --build "$out/host-build/build" `
  --work "$out/selftest" `
  --ort "$deps/onnxruntime/win-x64" `
  --model "$model"
```

`selftest.py` uses the two public #359 synthetic scenes (via
`inputs.mjs`) converted to sRGB, plus a mirrored deterministic derivative and
a synthetic base PNG.  Its phases are sequential fresh hosts:

1. Arm B (`auto` DirectML, isolated `cache_dir=True`, `mem=True`): first slot
   cold session + real Run, same slot mask-cache hit, different slot same input
   prediction-cache hit proof, different image real Run with resident session
   and buffer reuse, module provenance check, bare-host default idle timeout
   90 s, `configure_ai_runtime(idle_timeout_secs=120)` readback, explicit
   `ai_unload` then rebuild with a new session generation, invalid/missing
   slot rejection without session poisoning and subsequent valid Run, DXGI
   memory events with positive local budget and `luidMatch:true`, observed
   `mem_stage("S1")`, provider log checks and full event verification after
   close.
2. Quality phase (`quality=True`): production source/probability/pre-morph
   mask/SDF export in the private cwd, read back through #359 `quality.read`,
   with ellipse fallback recorded false.
3. Arm A (`auto` DirectML, default cache unset): two distinct slots each
   create and release a DML session (`default_release`), mask-cache repeat.
4. CPU reference (`ep="cpu"`): explicit CPU provider, one real Run, provider
   log and `segment_times`.

The selftest writes `selftest-report.json` (no paths, pixels, hashes or raw
logs) into its fresh work directory and prints only `selftest ok` on success.
It does not claim performance numbers and does not run formal pairing,
external PDH sampling, idle-timeout waiting, model/EP switching, cancellation
or same-process Vulkan preview/export interference; those remain the
coordinator's high-level collection.  Do not start study C or 7A.
