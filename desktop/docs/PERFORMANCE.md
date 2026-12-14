# Performance budgets

What "fast enough" means for the Windows app, where the baseline numbers
come from, and how a regression is caught before a release. The gate cannot
measure a GPU (no Vulkan device on CI); the budget is a measurement you
record, not a unit test that turns red.

## Reference machine

RTX 4070 Laptop (8 GB), Windows 11, a 32.95 MP Sony ARW (4688 × 7028),
Portra 400 on Portra Endura, the static host build. Numbers from another GPU
are useful context, not the budget.

## Baseline (measured 2026-10/11)

| stage | measured | source |
| --- | --- | --- |
| open: RAW → engine ready | 1.21–1.55 s | `WINDOWS-PORT.md`, Verification summary |
| first live frame | 226.7 ms | same |
| preview warm | 34.6 ms | same |
| full frame at view resolution | 158 ms | same |
| TIFF16 export, 32.95 MP | 217 ms | unified export path, `DIFFERENCES.md` |
| batch: three 32.95 MP TIFFs | 18.1 s → 5.8 s (3.1×, render-pool measurement) | render-pool measurement |

### Historical host measurements (post-PR #6 / #7, 2026-12-03/04, unbundled host)

Measured on the reference RTX 4070 Laptop before packaging the next release (host/dev timings; full installed-UI budgets still require re-measurement on the packaged build):

| stage | measured | notes |
| --- | --- | --- |
| RAW decode (OpenMP + fused pack) | ~0.6 s (vs 1.65 s single-threaded) | `ac6178c` off-heap large JPEG thumbnails eliminate post-JPEG CRT heap slowdown |
| first live preview | steady ~255 ms | `802f928` one submit per kernel eliminates prior 841 ms bimodal stalls |
| full-frame local adjustments | ~5.2 s → ~0.62 s | `544ea9a` float grade + LUT encode + multithreaded; now included in `timings_ms.total` (max 1 8-bit code diff vs double) |
| first ISNet subject mask | ~10.6 s → ~1.1 s | `7557346` DirectML ONNX Runtime 1.20.1 + DirectML 1.15.2 (CPU fallback retained) |

In 4.0, BiRefNet Lite FP16 is the recommended optional subject model.
Record the model name, pack version, execution provider and whether the
prediction was cached. The ISNet result above is specific to that older setup.

## Budgets

| budget | target | why |
| --- | --- | --- |
| open: RAW → first live frame | ≤ 1.8 s, live frame ≤ 350 ms | decode dominates; the first frame is what feels like "open" |
| slider step at fit | ≤ 100 ms | below the ~150 ms where dragging feels detached |
| full frame at view resolution | ≤ 400 ms | the quiet-window render after an edit |
| TIFF16 export, 33 MP | ≤ 1.5 s | includes encode and write |
| three-frame batch, 3 lanes | ≤ 8 s | end-to-end wall clock |
| installer | ≤ 220 MB | measure only the setup executable. Report optional model downloads separately |
| peak VRAM | ≤ 4 GB | leaves room for the desktop on an 8 GB card |
| idle | no render queued | the scheduler cancels and coalesces; an idle app must not re-render |

### Import-preview admission

The desktop frame cache and the host's adjacent pre-decode and retouch caches
use the same source-file revision fields. Windows uses volume, file index,
size, creation time, last write time and change time from one open handle.
Linux uses device, inode, size, modification time and change time, with
nanoseconds. If the revision is unavailable, the image is decoded without
reusing a derived cache entry. Sidecar identity still follows renamed files.

`RenderScheduler` admits one background embedded-preview job after 1.2 seconds
of library idle, with no active print render or pending re-decode. Foreground
work aborts publication and prevents the next thumbnail; an in-flight native
job occupies its slot until the host responds. The importer requests at most
2048 px on a side (16 MiB of RGBA8 output pixels) and does not create a GPU
session. The output ceiling is not a measurement or limit of native decoder
scratch memory, WebView RSS, render-pool memory or GPU VRAM; record those
separately on the reference Windows build.

### Batch-export lane admission

Settings → Rendering configures a maximum of four lanes, plus GPU and native
render-host memory budgets (defaults: 4 GiB and 6 GiB). A batch estimates
each lane from the largest source, including full-resolution work even when
the delivery image is smaller. The policy reserves eight float RGB planes
plus 256 MiB for device memory, and four float RGB planes plus 256 MiB for
host memory. It subtracts the interactive engine's tracked buffers and
native process RSS, leaves part of the device heap and system RAM free, and
reserves at least 3 GiB of Windows system commit when reported.

The admission log distinguishes a measured baseline from an estimated
baseline (RSS missing: only two background lanes may be considered) and
missing sizing data (main host only). Sizing times out after 1.5 s; pressing
Stop while sizing releases the batch lease without starting background
workers. Reported heap capacity is not
free driver VRAM; the estimates are not a memory reservation or a per-process
OS limit. The measured Windows GPU/RSS and throughput gates above still apply.

## How to measure

1. `spk_gate action=engine` says what this machine can build; it cannot
   measure a GPU.
2. In the app: **Settings → Diagnostics → Save diagnostic bundle**; the host
   log carries per-stage timings and the decode/print phases.
3. `film-validation/bench/*` probes cover host throughput, the pool and local
   adjustments.
4. Record the result with `spk_audit write`, naming the commit, the GPU and
   the input file. A failing budget is a claim with verdict `diverges`, not a
   note that disappears.

### L1 candidate evidence (2026-12-03, v3 on `ca07642`)

On the reference laptop, the native Vulkan host opened a 7028 × 4688 Sony
ARW, drew a 1600 px live frame and exported a full-resolution TIFF16. The
open and first live requests totalled **1,873 ms** (1,489 ms + 385 ms);
the subsequent 3400 px view request took **475 ms**, and TIFF16 encoding and
writing took **276 ms** after the full render. These are host timings, taken
during other build activity. They are **not comparable** with the installed
UI budgets, which include the shell, display and, for export, rendering.
No slider, batch, peak VRAM/RSS or idle-queue result was obtained in the
installed app.

The v3 installer itself measured **218,565,549 bytes** and met its 220 MB
budget. Do not carry this gate forward to a later build without remeasuring.
For the offline report, run
`python engine/tools/desktop_acceptance_audit.py measurements.json audit.json`.
Its scopes explicitly separate `native-host` from `installed-ui`, and omit no
missing budgets. A native run can provide evidence without passing a UI gate.

### Large catalogue and packaged rendering benchmarks

Run on Windows from the repository root with a Vulkan-capable driver. Pass
the packaged executable for each build being compared.

```powershell
node desktop/scripts/catalog-benchmark.mjs "<installation>\clearroll.exe" "<output>\catalog.json" 10000 50000
node desktop/scripts/live-verify.mjs --exe "<installation>\clearroll.exe" `
  --photo "<test Bayer RAW>" --suite smoke,batch,perf --out "<output>\render"
```

The catalogue benchmark seeds a separate SQLite profile for each size and
links a JPEG under each preview key. It records launch-to-grid, launch-to-first
thumbnail, WebView JavaScript heap and the 95th percentile of animation-frame
intervals during 24 scroll steps. Report its heap separately from process RSS.
For the second executable, set `CLEARROLL_CATALOG_FIXTURES` to the first
report's `scratch` directory to reuse the same fixtures. Rerun the first
executable for another interleaved sample when comparing small differences.

When the rendering command takes a RAW fixture and both `batch` and `perf`
are selected, the batch uses three paths with the same RAW dimensions. The
slider measurement is the mean of three bridge-driven exposure updates.

## When a budget fails

- More than 20 % over on the reference machine: investigate before the
  release, and record the audit.
- This machine drifts (AGENTS.md trap 17): measure interleaved in one session
  and say what else was running.
- A slow render is not a CPU fallback — there is no CPU path. Check the tier,
  the generation and the pool before blaming the GPU.

## What is not budgeted here

- Startup to window (WebView2 and Rust shell): dominated by the webview; the
  splash-to-editor path is measured by the session's own clock.
- Thumbnail import throughput: it is deliberately background and cancellable;
  it must not block the editor, which is a rule, not a number.
