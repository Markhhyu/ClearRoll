# ClearRoll host protocol (Linux / Windows desktop)

The Linux/Windows desktop app is two processes:

- **`clearroll-host`** (`engine/host/`, C++20): owns the engine (`spk_*` C ABI,
  Vulkan backend), RAW decode (LibRaw), raster decode, and file writing.
- **The TypeScript app** (`desktop/`, Tauri 2): the interface. The Tauri core
  (Rust) spawns the host as a sidecar and relays messages to the webview.

A process boundary instead of an in-process addon is deliberate: a GPU driver
fault takes down the host, not the window holding the user's edits; the host
cross-compiles with MinGW without any Rust/webview ABI; and the frontend can
restart a dead host and re-open the frame from its sidecar.

This file is the contract between `engine/host/` and `desktop/`. **Changes are
additive** (new methods, new optional fields). A breaking change bumps
`protocol` in `hello` and edits this file in the same commit.

---

## 1. Transport

`clearroll-host --resources <engine-resources-dir> [--device <index>] [--log-level info]`

stdin/stdout carry binary frames; stderr is a free-form log (one line per entry).

Every frame, in both directions:

```
u32 LE  header_len      (bytes of UTF-8 JSON that follow)
u32 LE  payload_len     (bytes of binary payload after the JSON; may be 0)
u8[header_len]  JSON header
u8[payload_len] binary payload
```

- Request:  `{"id": <u32>, "method": "<name>", "params": {...}}`
- Response: `{"id": <u32>, "ok": true, "result": {...}}` or
            `{"id": <u32>, "ok": false, "error": {"code": "<slug>", "message": "<text>"}}`
- Event (unsolicited, no id): `{"event": "<name>", ...}`

Requests are processed **in order on one worker thread**, except `cancel`,
`ping` and `shutdown`, which are handled immediately by the reader thread.
A response may carry a binary payload (pixels, encoded thumbnail).

Error codes: `bad_request`, `not_found`, `decode_failed`, `engine_error`,
`unsupported`, `cancelled`, `destination_exists`, `io_error`, `internal`.

## 2. Pixel payloads

A result that carries pixels has `result.image`:

```json
{"width": 1600, "height": 1067, "format": "rgba8", "color_space": "sRGB",
 "row_bytes": 6400}
```

- `rgba8`: 8-bit RGBA, display-encoded, top row first. Alpha = 255.
- `rgba16`: 16-bit LE RGBA, as the engine produced it; `color_space` names the
  engine's output space (read it, do not assume — AGENTS.md trap 28).
- `rgba16` **with** `display` (`"srgb"`, `"display-p3"` or `"prophoto"`): the
  output transform for that space, kept at 16 bits; `color_space` names it.

Legacy `render` display surfaces ask for `rgba8` with `display: "srgb"` (or `"display-p3"`); the
host performs the output transform so the renderer never does colour maths on
the frame. `rgba8` without `display` means `"srgb"`.

The output transform is the macOS canvas's (`Canvas/Shaders.metal`
`outputTransform`, RFC-018 §5.4) with every number from `spk_output_transform`:
the working space's curve off, the CAT02-adapted matrix, CAM16-UCS gamut
compression into the target, the target's curve on. When the target *is* the
working space the pixels pass through (the engine already compressed into it).

The current desktop uses `render_view` instead. Its ordinary SDR preview uses
the ProPhoto decode, adapted matrix and target transfer function, **without**
export CAM16 compression. Returned bytes are explicitly tagged sRGB or Display
P3 and the browser manages the monitor. It is not export gamut soft-proofing.

## 3. Methods

### Lifecycle

<!-- BEGIN GENERATED PARAMETER CAPABILITIES -->
<!-- Generated from schema/params.schema.json by scripts/gen-schema.mjs. -->
| Capability | Values |
| --- | --- |
| Export color space | `sRGB`, `display-p3`, `prophoto`, `adobe-rgb`, `rec2020` |
| Raster export format | `jpeg`, `png`, `png16`, `tiff8`, `tiff16`, `webp`, `avif`, `jxl`, `exr` |
| Local mask kind | `linear`, `radial`, `subject`, `brush` |
| Camera SSF | `off`, `auto`, `sony_a7m4`, `sony_a7r2`, `canon_5d_mk2`, `canon_r5`, `nikon_d810`, `nikon_z7`, `fujifilm_xt4`, `leica_m11`, `panasonic_s1h`, `arri_alexa` |
| Scanner model | `off`, `noritsu_hs1800`, `frontier_sp3000` |
| `filmStock` / `film_stock` | shoot layer, default `kodak_portra_400`, IDs from the active films catalog |
| `printStock` / `print_stock` | print layer, default `kodak_portra_endura`, IDs from the active papers catalog |
| `lensBlurUm` / `lens_blur_um` | shoot layer, default `0`, range 0–200 |
| `densityCurveGamma` / `density_curve_gamma` | shoot layer, default `1`, range 0.2–4 |
| `scannerLensBlur` / `scanner_lens_blur` | print layer, default `0`, range 0–20 |
| `cameraSsfProfile` / `camera_ssf_profile` | shoot layer, default `off` |
| `scannerModel` / `scanner_model` | print layer, default `off` |
| `scannerAmount` / `scanner_amount` | print layer, default `1`, range 0–1 |
<!-- END GENERATED PARAMETER CAPABILITIES -->
| method | params | result |
|---|---|---|
| `hello` | `{}` | `{protocol: 1, host_version, build_info, backend: {api: "vulkan", available, device_name, math_mode, render_core, error?}, capabilities: <spk_capabilities JSON> \| null, resources_dir, methods: [..]}` |
| `ping` | `{}` | `{}` |
| `shutdown` | `{}` | `{}` then exits 0 |
| `params_schema` | `{}` | `<spk_params_schema JSON>` |
| `print_lut_catalog` | `{}` | `<spk_print_lut_catalog JSON>` |
| `memory_report` | `{}` | `<spk_memory_report JSON>` |
| `warm_up` | `{film_stock?, print_stock?}` | `{steps: [...], elapsed_ms}` — idempotent stock-pair setup warm-up (tc_lut, CAM16 C_max, shader pipelines) |
| `set_profile_roots` | `{roots: string[]}` | `{}` — update per-frame content-pack profile search roots |
| `prefetch` | `{items: [{path, decode?}]}` | `{queued}` — background adjacent-photo pre-decode (interactive host only; `unsupported` on pipeline pool workers) |

On the native Vulkan engine, `capabilities.backend.vulkan_api_version` reports
the negotiated `"1.2"` or `"1.0"` execution profile. Automatic selection checks
the loader, the physical device and its timeline semaphore and scalar layout
features before enabling 1.2. `SPEKTRAFILM_VULKAN_API=1.0` selects the legacy
path for comparisons. Setting it to `1.2` requires the modern path to initialize.

### AI runtime & Object Removal (Retouch)
| method | params | result |
|---|---|---|
| `set_segmentation_model` | `{path}` | `{}` — legacy single-path setter for subject segmentation model |
| `configure_ai_models` | `{models: {<task>: {path, backend?, precision?, input_size?, pack_id?, cli_path?}}, runtime_dir?, worker_path?}` | `{ai_runtime: <AiRuntimeCapabilities>}` — register installed model packs (`subject-segmentation`, `inpaint-fast`, `inpaint-smart`) |
| `configure_ai_runtime` | `{ep_preference?, idle_timeout_secs?, device_id?, intra_threads?, smart_worker_path?, smart_cli_path?, smart_model_path?}` | `{ai: <AiRuntimeStatus>, ai_runtime: <AiRuntimeCapabilities>}` — configure ONNX Runtime execution provider and smart removal worker |
| `ai_runtime_status` | `{}` | `<AiRuntimeStatus>` — live ORT providers, per-task model status, and smart worker state |
| `ai_unload` | `{task?}` | `{unloaded, ai: <AiRuntimeStatus>}` — unload one or all idle/resident AI sessions |
| `retouch_apply` | `{session, op, ops?, progress_id?}` | `{op_id, bbox, backend_used, elapsed_ms, cache_hit, applied_count}` — apply and cache a non-destructive pre-film retouch patch. Clone uses `mode: "clone"` with normalized `source: [x, y]` aligned to the first positive stroke point and reports `backend_used: "clone"` on a cache miss. Poisson healing uses `mode: "heal"` with the same source geometry and reports `backend_used: "heal-poisson"`. Smart removal reports `sd-worker:ggml-vulkan` for in-memory inference or `sd-worker:sd-cli` for a legacy pack. |
| `retouch_sync` | `{session, ops, progress_id?}` | `{applied_count, cache_hits, elapsed_ms}` — synchronize a session's active retouch stack (reusing bounded disk patch cache) |

### Zero-copy shared-memory pixel transport (`_shm`)
When the Rust core provisions a shared-memory ring (`CLEARROLL_SHM_NAME`, `CLEARROLL_SHM_SLOTS`, `CLEARROLL_SHM_SLOT_BYTES`), the host may write large `render_view` pixel payloads directly into an available ring slot and reply with `payload_len = 0` plus `result._shm: {slot, len, width, height, format, color_space}`. The Rust core atomically claims the slot (`STATE_READY -> STATE_LEASED`), materializes or serves the bytes to the webview, and releases the slot (`STATE_FREE`) on drop. Frames exceeding `kMaxPayload` (512 MiB) are rejected on both ends.

The Windows/Linux engine also reports `suspended_bytes` for exact image-cache
bytes held in temporary disk storage. This is **not** resident GPU memory and
is excluded from `total_bytes`. Each `persistent.sessions` row includes
`residency_suspended` and `suspended_bytes`; its source/negative/view byte
counts describe only current GPU residency. The Vulkan staging allocations
are separately reported by optional transfer diagnostics, not the pool ledger.

### Files
| method | params | result |
|---|---|---|
| `probe` | `{path}` | `{kind: "raw"\|"tiff"\|"jpeg"\|"png", width, height, metadata}` (no full decode) |
| `thumbnail` | `{path, long_edge, embedded_only?: boolean}` | `{image, source: "embedded"\|"half-size decode"\|"decode", orientation_applied: true}` + rgba8 sRGB payload, **already turned to the camera's orientation** (embedded RAW preview when present, else a fast decode) |

Hosts advertising `hello.thumbnail_options: ["embedded-only"]` accept
`embedded_only: true` for background RAW preview preparation. It returns the
camera's embedded preview or `decode_failed` when no usable preview exists;
it never starts the fallback RAW demosaic. Raster files and half-frame pairs
return `unsupported`, and a non-boolean option returns `bad_request`.
Omitting the option or passing `false` preserves the existing fallback. A
camera preview carries its own sRGB appearance, not the current film edits.

`metadata`: `{make?, model?, lens?, iso?, shutter_s?, aperture?, focal_mm?, exposure_program?, exposure_bias_ev?, focal_35mm?, datetime_original?, orientation, as_shot?: {temperature_k, tint}, lens_correction?, profile?, lens_opcodes?, color_calibration?}` — feeds the date back and the info readouts. `datetime_original` is ISO-8601 local time without a zone (`2026-09-14T17:03:22`), from EXIF `DateTimeOriginal`. `orientation` is the EXIF value (1–8) of the file as stored; `probe`'s `width`/`height` are **as displayed** (orientation applied), and so is every frame the host hands the engine. `lens_correction` (WP-3I adds `selection`/`requested`), `profile`, `lens_opcodes` and `color_calibration` are described in “WP-3I decode capabilities” below; a host that predates them simply omits the blocks, which clients must read as “not enabled”.

White balance at decode (R2): `temperature_k` 2000–50000 and `tint` −150…150
in the Adobe DNG SDK's definition (Robertson isotherms; tint = −3000 × the
distance from the Planckian locus in CIE 1960 uv, positive is magenta) — the
scale Lightroom/ACR use. The camera side is LibRaw's XYZ→camera matrix, so
`as_shot` → `custom` with the same numbers reproduces As Shot (measured: mean
difference 0.01/255). Both `compatible16` and `headroom` accept custom RAW white balance; raster inputs reject decode white balance. `half_size: true` asks LibRaw for its fast half-resolution output (no demosaic; the reported width/height are halved), so a client can paint a first look sooner and then call `redecode` without it for the full frame; raster inputs reject `half_size` as `unsupported`. `lens_correction: true` uses the pinned Lensfun profile when the camera/lens match is unique; missing or ambiguous profiles and non-RAW inputs are explicitly `unsupported`
(LibRaw supplies the sensor decode; bundled Lensfun supplies calibration).

What a file is decoded *to* (the engine develops linear ProPhoto RGB, top row first; AGENTS.md traps 11–12): RAW through LibRaw; TIFF/JPEG/PNG through their embedded matrix/TRC ICC profile (D50 colorants to XYZ to ProPhoto, as ColorSync does); without a profile, 8-bit files are sRGB and 16-bit/float TIFFs are linear ProPhoto (the macOS decoder's rule for an untagged deep TIFF). TIFF: 8/16-bit integer and 32-bit float, RGB or grey, uncompressed/LZW/deflate/PackBits, strips or tiles; not BigTIFF or CMYK. RGB LUT ICC profiles use LittleCMS; malformed profiles are rejected explicitly. HEIC/HEIF/HIF supports SDR HEVC through libheif/libde265 with ICC or NCLX; PQ/HLG is explicitly unsupported. EXR supports flat first-part RGB/Y float32 data with embedded primaries or default Rec.709; deep EXR is unsupported.

#### WP-3I decode capabilities: camera profile, DNG opcodes, manual lens selection

All four capabilities below are decode-stage (host) options in the `decode`
object of `open`/`redecode`/`prefetch`. Every one is **opt-in**: when its key is
absent the decode path is the pre-WP-3I one and the decoded frame is
byte-identical to the previous build. Each is validated before any decode, and
an unknown sub-key is `bad_request` (never “spell it wrong and get the
default”).

```jsonc
"decode": {
  "camera_profile": { "source": "embedded" } | { "source": "file", "path": "<utf8>" },
  "lens_opcodes": "ignore" | "apply",
  "lens_selection": { "camera"?: string, "lens": string, "focal_mm"?: number, "aperture"?: number },
  "lens_effects": { "distortion"?: boolean, "tca"?: boolean, "vignetting"?: boolean },
  "color_calibration": "decoder" | "dng-dual"   // when the host advertises it
}
```

* `camera_profile` applies an Adobe camera profile’s `ProfileHueSatMapData1/2`
  and `ProfileLookTableData` after LibRaw’s camera→ProPhoto matrix, on the
  scene-linear ProPhoto frame (DNG 1.7 §Camera Profiles; the same maths as the
  Adobe DNG SDK’s `dng_reference.cpp::RefBaselineHueSatMap`). `source:
  "embedded"` reads the input DNG’s own IFD0 and requires a DNG (`unsupported`
  otherwise); `source: "file"` reads a standalone `.dcp`, which must be a
  classic TIFF (`unsupported: camera profile is not a TIFF`) and must exist
  (`not_found`). `ProfileToneCurve`, `BaselineExposureOffset` and
  `DefaultBlackRender` are not applied and are listed in
  `metadata.profile.ignored`. Tables that are all-identity are skipped
  structurally, so “enabled but no data” never changes a pixel.
* `lens_opcodes: "apply"` consumes the DNG’s **OpcodeList3** (the post-demosaic
  list). ID 1 `WarpRectilinear` and ID 3 `FixVignetteRadial` are implemented;
  the gains are applied at the uncorrected source coordinate first, then the
  bicubic resample runs. `OpcodeList1/2` are reported, never applied (this host
  has no pre-demosaic buffer). An opcode this host does not implement is
  skipped only when its header’s optional bit is set (it is listed in
  `metadata.lens_opcodes.skipped_optional`); a required one fails the decode
  with `unsupported: opcode <id> is required but not supported`. A malformed
  payload or a truncated list fails with `unsupported`. A `half_size` decode
  defers the opcodes and says so (`deferred_full_size: true`); the
  full-resolution `redecode` applies them.
* `lens_selection` replaces EXIF’s camera/lens/focal/aperture for the Lensfun
  match (a manual match still uses the pinned database; nothing is
  fuzzy-matched). `lens` is required; `camera` defaults to EXIF `Model`,
  `focal_mm` to `FocalLength`, `aperture` to `FNumber`. A selection that does
  not match is not an error: `metadata.lens_correction` reports
  `available: false`, `applied: false` and one of the reasons
  `"manually selected camera is not in the lens database"` /
  `"manually selected lens is not in the lens database"`, and the pixels are
  untouched. The selection is honoured for metadata reporting even when
  `lens_correction` is `false`.
* `lens_effects` subtracts individual Lensfun components; a missing sub-field
  means `true` (the old “profile has it, so it is on”). `lens_correction: true`
  with all three `false` succeeds with `available: true, applied: false` and
  leaves every pixel alone.
* `lens_correction: true` and `lens_opcodes: "apply"` together are
  `bad_request`: the profile and the file’s own opcodes would correct the same
  distortion/vignetting twice.

`metadata.profile`: `{requested, applied, source: "embedded"|"file", path?, present, name?, copyright?, calibration_signature?, unique_camera_model?, hue_sat_map?: {hue, sat, val, encoding: "linear"|"sRGB"|"unsupported", interpolated}, look_table?: {hue, sat, val, encoding}, encoding_ignored_for_2_5d, weight_g, white_point_k, ignored: [<tag name>], reason?}`. `requested` is whether `decode.camera_profile` was present; `applied` is whether the tables changed pixels. When the profile carries nothing this host applies, `applied` is `false` with a human-readable `reason` such as `"no hue/sat or look table"` or `"DNG has no profile tables"` (success, pixels unchanged).

`metadata.lens_opcodes`: `{requested: "ignore"|"apply", present, applied, lists: {"1": n, "2": n, "3": n}, applied_ids: [id…] (execution order), skipped_optional: [id…], skipped_unsupported: [id…], unsupported_names?: [name…], deferred_full_size, reason?}`. `present: false` with a reason (`"this file is not a DNG; no embedded opcode lists"`, `"the DNG carries no opcode lists"`) is how a file without opcodes is reported — never silently as “corrected”.

`metadata.color_calibration` (reported by hosts that implement it): `{requested: "decoder"|"dng-dual", available, illuminant1_k, illuminant2_k, weight_g, white_point: {temperature_k, tint}, reason?}`. `color_calibration: "dng-dual"` requires a DNG whose two calibration illuminants are known and different; otherwise it is `unsupported` (never a silent fallback to the single matrix).

When — and only when — `color_calibration: "dng-dual"` was **applied** to the frame, that block additionally carries three read-only keys: `camera_to_output` (`number[9]`), `gain` (`number[9]`) and `matrices_from: "camera_to_output"`. Both arrays are **row-major 3×3** (`[r0c0, r0c1, r0c2, r1c0, …]`, row *i* = output ProPhoto channel *i*, column *j* = input channel *j*): `camera_to_output` is the decoder matrix that produced the pixels (M_old, `RawMetadata::camera_to_output`), `gain` is the matrix this decode actually applied, `G = M_new · M_old⁻¹`. Values are full-precision finite doubles, not the 8/16-bit display or export encodings, so a client can verify the colour re-derivation against its own M_unnorm without inverting a transfer function. Every other request (`decoder`, single-illuminant files, `.dcp`-only requests, `probe`) keeps the shorter shape above unchanged.

`metadata.lens_correction` additionally carries `selection: "auto"|"manual"` and, for a manual request, `requested: {camera?, lens, focal_mm?, aperture?}`. Its `applied` stays `false` until the correction actually runs.

Half-frame pair sessions honour the same decode keys: `pair`/`update_pair` translate each
hole's persisted camelCase settings (`lensSelection` with `focalMm`, `lensEffects`,
`lensOpcodes`, `cameraProfile`, `colorCalibration`) into the wire names above, so a hole
with a manual lens or a disabled component behaves exactly like a single frame. Unknown
sub-keys are forwarded and rejected by the same validation (`bad_request`), never dropped;
a pair whose settings omit the keys keeps the pre-WP-3I wire and pixels.

### Sessions (one per open frame)
| method | params | result |
|---|---|---|
| `open` | `{path, decode?: {raw_mode?: "compatible16"\|"headroom", white_balance?: {mode: "as_shot"\|"custom", temperature_k?, tint?}, lens_correction?: boolean, lens_effects?: {distortion?, tca?, vignetting?}, lens_selection?: {camera?, lens, focal_mm?, aperture?}, lens_opcodes?: "ignore"\|"apply", camera_profile?: {source: "embedded"}\|{source: "file", path}, color_calibration?: "decoder"\|"dng-dual", half_size?: boolean, input_color_space_override?: "auto"\|"srgb"\|"display-p3"\|"adobe-rgb"\|"linear-prophoto"}, params?: <full or partial params JSON>}` | `{session: "<sid>", width, height, kind, metadata, params, detected_input, input_profile?: {source: "embedded-icc"\|"assumed-linear-prophoto"\|"assumed-srgb"\|"user-override", profile_name?}, output_color_space, timings_ms: {decode, open}, coupler_scale?: 0…1}` — any other `decode` key is `unsupported`; `input_color_space_override` applies to non-RAW TIFF/PNG/JPEG inputs (default `"auto"` preserves legacy untagged 16-bit TIFF -> linear ProPhoto); `coupler_scale` is the DIR amount the build applied (1 = untrimmed, <1 = the monotone guard trimmed it; see the DIR note below) |
| `redecode` | `{session, decode}` | as `open` (same `session` id, params kept): decode the session's file again with other decode settings. The engine session is replaced; on failure the old one is untouched (R2) |
| `close` | `{session}` | `{}` |
| `render_source` | `{session,display:"srgb"\|"display-p3",long_edge?,generation?,process_version?}` | `{image,generation,source:"decoded",process_version}` + RGBA8 of the current decoded source; film/grade edits do not affect it. An explicit `process_version` binds the reply to that decoded source (a Bayer source re-decodes when needed); the reply always reports the effective version. A half-frame pair is PV1-only: explicit PV2 is `unsupported`. |
| `mask_preview` | `{session, width, height, adjustments: {localAdjustments: [layer]}, geometry?, source_geometry?, process_version?, no_film?}` | `{width,height,subject_ai?}` + top-first UNORM8 mask coverage with exactly `width * height` bytes |
| `pick_neutral` | `{session,x,y,side?:"left"\|"right",process_version?}` | `{temperature_k,tint,process_version}` from calibrated RAW source, normalized whole-source coordinates and 5×5 patch. Pair requires `side`, rejects gap/edge/other-hole samples, removes that hole's exposure gain, and retains calibration on cache hits. Non-RAW is unsupported. An explicit `process_version` binds the sample to that decoded source (a Bayer source re-decodes when needed) and is echoed as the effective version; a half-frame pair is PV1-only and explicit PV2 is `unsupported`. |
| `sample_linear_print` | `{session,x,y,radius?,process_version?}` | `{rgb:[r,g,b],width,height,radius,process_version?}` — the mean of one small patch of the **live-tier PV2 linear print**, before Layer 2 and before the display transform (see below). `x`/`y` are normalized whole-source coordinates (0..1, top-left origin), `radius` a print-pixel radius (0..8, default 2 = the 5×5 mean). `rgb` is linear ProPhoto float, signed and unclamped; `width`/`height` are the print's own dimensions. PV2 only (`unsupported`), and out-of-range coordinates, an invalid radius or an unknown session are `bad_request`. An explicit `process_version` binds the sample to that decoded source (a Bayer source re-decodes when needed) and is echoed when supplied. |
| `set_params` | `{session, delta: {...}}` | `{params, coupler_scale?: 0…1}` (the delta is applied transactionally: on error the session is unchanged; `coupler_scale` follows the rebuild) |
| `get_params` | `{session}` | `{params}` |
| `solve` | `{session, target}` | `<spk_solve JSON>` |
| `render` | `{session, tier: "live"\|"preview"\|"full", reprint?: bool, format: "rgba8"\|"rgba16", display?: "srgb"\|"display-p3"\|"prophoto", progress_id?}` | `{image, tier, reprinted: bool, negative_was_cached: bool, engine_progress_id, timings_ms: {engine, render, transform}}` + pixels |
| `render_view` | `{session, tier, adjustments, geometry, display: "srgb"\|"display-p3", format?: "rgba8"\|"rgba16", long_edge?: 0, export_intent?: bool, color_space?: "sRGB"\|"display-p3"\|"prophoto"\|"adobe-rgb"\|"rec2020", generation, progress_id?}` | `{image, tier, print_cached, generation, proof_stats?, proof_color_space?, timings_ms: {print, post, readback, total}}` + requested display pixels |
| `scene_latitude` | `{session, request: {...}}` | `<spk_scene_latitude JSON>` |
| `overscan_geometry` | `{session}` | `<spk_overscan_geometry JSON>` |
| `preview_stock_lut` | `{session, print_stock, tier?: "preview", format, display?}` | `{image, lut: <spk_preview_stock_lut JSON>}` + pixels; the LUT's own output space (catalog `output_color_space`) is the source of the transform |
| `cancel` | `{session, progress_id}` | `{was_running}` — handled on the reader thread: the request carrying that `progress_id` is cancelled if running (`spk_cancel`) or refused with `cancelled` when it reaches the worker |
| `progress` | `{session, engine_progress_id?}` | `<spk_progress JSON>` of the session's last render (queued behind the worker, so it reports a finished render, not one in flight; live progress is the `progress` event) |

`reprint: true` uses `spk_reprint` (print-side edits only; API-SPEC §2); the host
falls back to `spk_render` and reports `reprinted: false` when the engine refuses.

**DIR couplers at the ceiling.** `dir_couplers_amount` is accepted up to `1.7`
(`kMaxDirCouplersAmount`; above ≈1.736 the coupler inverse is not monotonic).
Near that boundary the engine's runtime monotone guard
(`core/curves.cpp::dir_couplers_monotone_scale`, a 5% slope margin) may rescale
the coupler matrix, so the amount the build applies can be smaller than the one
requested. `open` and `set_params` report that fraction as `coupler_scale`
(`1.0` = applied unchanged). The desktop slider stops at `1.5` for the same
reason; the field exists so agents, diagnostics and a future wider slider can
show what the engine actually applied.

### Export
| method | params | result |
|---|---|---|
| `export_image` | `{session, path, format: "tiff16"\|"tiff8"\|"jpeg"\|"png"\|"png16"\|"webp"\|"avif"\|"jxl"\|"exr", quality?: 92, color_space?: "sRGB"\|"display-p3"\|"prophoto", long_edge?, overwrite?: false, progress_id?}` | `{path, width, height, bytes, color_space}` |
| `write_image` | `{path, format, quality?, color_space, width, height, source_path?, overwrite?: false}` + rgba16 LE payload (top row first, encoded in `color_space`) | `{path, width, height, bytes, color_space, exif_copied}` (R1) |

`hello.output_formats` lists the raster formats accepted by `export_image`,
`write_image`, `export_frame` and `render_proof`. `png` selects 8-bit PNG.
`png16` selects lossless 16-bit PNG with the selected ICC profile and EXIF.
`webp` selects lossless 8-bit WebP with ICC, EXIF and rounded instant-frame alpha. It accepts up to 16,383 pixels per axis.
`avif` selects 12-bit full-range lossless RGB (4:4:4 identity matrix) with ICC, EXIF and optional alpha. Proof quantizes to 12 bits before display conversion.
`jxl` selects lossless 16-bit JPEG XL with ICC, an Exif box and optional alpha.
`exr` exports linear RGB in 32-bit float channels with ZIP compression and target chromaticities. It embeds a linear ICC profile and available EXIF in byte attributes. File export and proof use the current geometry and grade. OpenEXR requires the instant frame and watermark to be disabled.
`export_frame` preserves instant-print corner transparency in both PNG depths.
| `export_cube` | `{print_stock, path, overwrite?}` | `{path, manifest_path, ocio_path, size}` — the baked print LUT (`spk_print_lut_table`), domain 0..1 of normalised negative density; a sibling `.manifest.json` records the LUT/profile FNV-1a 64 and host version, and a sibling `.ocio` exposes it as a NamedTransform (not a scene-linear colour space) |
| `export_di` | `{session, print_stock?, path, overwrite?}` | `{path, width, height, bytes, di: <spk_export_di JSON>}` — 16-bit TIFF of normalised negative density, no ICC (it is not a colour space) |

Files carry EXIF (TIFF Exif IFD, JPEG APP1, PNG eXIf): Make, Model,
LensModel, DateTimeOriginal, ExposureTime, FNumber, ISO, FocalLength, the
written PixelX/YDimension, Orientation 1 (the pixels are upright) and
Software. `export_image` takes them from the session's file, `write_image`
from `source_path` (rebuilt from the parsed fields, not a byte copy of the
source's EXIF; maker notes are not carried). Standard self-contained EXIF
shooting values additionally retain their original type, count and rational
bytes, including exposure program/bias, 35 mm focal length, metering/flash,
original/digitized timestamps and subsecond/timezone fields, lens specifications
and camera/lens serials. Retention is limited to 16 KiB per tag and 32 KiB total;
unknown tags, MakerNote, GPS, source pointers and stale pixel dimensions are
excluded. The host rewrites output dimensions and upright orientation. An
exposure bias of zero remains present.

Files: every writer embeds an ICC profile for its `color_space` (the bundled
`io/sRGB.icc`; generated v2 matrix/TRC profiles for Display P3 and ProPhoto),
writes a hidden `.<name>.partial-<pid>-<n>` beside the destination and renames
it into place, and refuses an existing destination unless `overwrite` (§7.8
"files land whole"). PNG supports 8 and 16 bits per channel. TIFF defaults to
uncompressed, little-endian storage.
Legacy `export_image`'s `long_edge` downsamples in linear light (area average) after the output
transform's matrix and gamut step, before the curve.

### Complete frame export and resident views (additive, protocol 1)

`export_frame` and `export_cineon` return `destination_exists` when
`overwrite` is false and the destination already exists or appears before
the atomic commit. A client can then skip or try a different filename. Other
write failures are `io_error`. The legacy `export_image` method reports an
occupied destination as `io_error` as before.

#### Render timing (`trace_id`)

#### Subject inference and fallback (optional v1 extension)

The host advertises the same `subject_ai` object in `hello.capabilities` and
`params_schema` alongside the existing schema. This is host metadata, outside
the editable photo fields. The standalone `capabilities` method remains
unsupported. Version 1 reports `device_min=-1`, `device_max=15`,
`allow_cpu_fallback=true` and `pv2_allow_heuristic=true`.

For requests which compute or reuse a subject mask, including `mask_preview`,
`render_view`, linear print and view preparation, and `export_frame`
(including the pipelined encoder), read the optional `result.subject_ai` on
that reply. Older hosts and requests without a subject operation can omit it.
Treat absence as unknown. Never reuse an earlier reply. No payload format changes.

| Field | Meaning |
| --- | --- |
| `source` | Final mask source, `ai`, `colour`, `ellipse`, `unknown` or `failed`. A degenerate probability map can yield an ellipse even after a successful Run. |
| `inferred` | A successful model execution in this request. A cache hit alone cannot set it. |
| `cache` | `none`, `mask` or `prediction`. A hit carries its original execution identity when known. |
| `model`, `provider` | Model family and actual ORT session provider. Unknown model is `unknown`. An unavailable provider is null. This does not describe per-node scheduling. |
| `requested_ep`, `requested_device`, `device` | Normalized preference, resolved configuration index and actual provider index. CPU and unverified devices use null for `device`. |
| `cpu_fallback`, `reason` | GPU preference or automatic selection fell back to CPU, plus a diagnostic code. The code is extensible. No host paths or exception text in this record. |

`configure_ai_runtime` accepts integral device indices 0–15. Omit to preserve
the setting or pass -1 for the environment/default selection. A valid index
does not establish device availability. An invalid index or unknown EP is
`bad_request` before applying the patch. A subject model entry accepts a nonempty path string or an object with a nonempty `path`. Registration does not load the model. Supplied idle timeouts must be integers from
0 through 86400, thread counts from -1 through 256 and smart paths strings.
A named GPU EP is a preference.
The existing CPU retry is allowed. Configuring a path does not load a model.
If no usable model is available, PV2 can still return a colour or ellipse
mask. PV1 preview without a matte retains `engine_error`. Failures retain
`ok=false` and `error.code`, including `cancelled`, without a usable payload.
When available, `error.subject_ai` describes work attempted before failure.
Session residency in `ai_runtime_status` is independent of all these results.
An unloaded task reports provider `none`, including after a failed open.

`mask_preview` is advertised in `hello.methods`. The caller sizes its coverage grid to the aspect of the rendered frame, with each dimension between 1 and 1024. Subject/background masks use the source geometry and segmentation cache from `render_view`, including refinement strokes. The reply does not include the image's colour grade and is consumed by the Develop overlay only.

**PV2 look LUT.** The desktop accepts an optional
`look_lut: { id, version, strength }` on `render_view`, `render_proof` and
`export_frame`. Strength is a percentage from 0 to 100. At zero the desktop
omits the field and sends no table. A positive value requires explicit
`process_version: 2` and a retained, enabled repository LUT at that exact
version. DI output is excluded. The desktop rejects caller-supplied table
bytes and resolves the installed pack before dispatch, including pool jobs.

On the native wire `look_lut` contains the resolved descriptor from
[PACKS §3.2](docs/PACKS.md) plus positive `strength`. The required fields
are `size` (17, 33 or 65), `input`, `output`, `domainMin`, `domainMax` and
`strength`. The payload is exactly `12 * size ** 3` bytes of little-endian
float32 RGB samples in red-fastest order. Invalid domains, non-finite samples
and unsupported spaces fail the request. Each request owns its table.
Omitting the field and payload leaves the frame ungraded by a LUT.

`render_view` accepts an optional opaque `trace_id` of up to 64 UTF-8 bytes.
The reply echoes it and includes `trace_stages_ms` with `film`, `print`,
`view`, `pack` and `readback` wall-clock durations. A skipped cached stage
contributes zero. Native submission and flush times can include queued Vulkan
work. `timings_ms.total` continues to include the entire host render handler.
Decode takes place in `open` or `redecode` and is measured separately through
their `timings_ms.decode`.

`memory_report` may include `peak_vram_bytes`, the host Vulkan allocator's
device-local heap high-water mark, and `process_peak_rss_bytes`, the operating
system's peak resident working set for the host process. Both are cumulative
since the host started. On unified-memory devices the device-local heap can
use shared system memory.

#### Photograph process version

`hello.process_versions` lists the integer photograph process versions this
host executes. A host with the linear grading shaders lists `[1, 2]`. Clients
can assume version 1 when an older host omits the list. The frozen recipe
supplies an optional top-level `process_version` on open/redecode, pair
requests, `render_view`, `render_source`, `pick_neutral`, `sample_linear_print`,
soft proof and export. A new session or a standalone
export defaults to 1. A render or export through an existing session defaults
to the version selected on open. An explicit recipe selects a version for
its own render or export. An explicit version on `render_source`, `pick_neutral`
or `sample_linear_print` selects that decoded source for the request (a Bayer
source re-decodes when needed), so a stale request cannot read another
version's decode. Open and rendered-view replies report the version as
`process_version`; `render_source` and `pick_neutral` report the effective
source version, and `sample_linear_print` echoes it when the request supplies
one. `process_version` is a request-envelope field, not a film parameter: it is
not listed in `params_schema` and is rejected inside `params` as an unknown
parameter. A real host advertises available versions in `hello.process_versions`
and the picker/source methods in `hello.methods`; `hello.capabilities.backend`
reports the active GPU, render core and math mode, and `params_schema.subject_ai`
matches `hello.capabilities.subject_ai`. The desktop rejects a successful
reply that omits or mismatches the requested `process_version`; there is no
legacy exception for explicit versioned requests.

Version 2 uses GPU Ratio Corrected Demosaicing (RCD) for supported full-size
Bayer RAWs. With valid sensor white levels it first reconstructs clipped
photosites using the opposing colors in the Bayer neighborhood. When all four
photosites of a Bayer cell are clipped, a coarse-to-fine guided Laplacian uses
surrounding measured color and luminance gradients to estimate the cell. Both
reconstruction passes retain the measured photosites below sensor saturation.
A 3×3 edge-aware chroma filter then smooths small opponent-color differences in
linear ProPhoto RGB while carrying the original luminance into the pipeline.
The same pass suppresses narrow purple overshoots across strong luminance edges
using neighboring colors on both sides of the edge.
Version 1 keeps
the Malvar demosaic, and both versions keep the 2×2 half-size RAW preview. A render or redecode can switch a resident Bayer
source without reopening LibRaw. A proof or export with a different version
uses a private decoded source so the editor keeps its current pixels.

Version 2 uses a floating-point linear ProPhoto print with local and global
grading before the target colour transform. Its host workflow supports
single-image film and No Film recipes. Paired half-frames and Digital
Intermediate recipes use version 1. If a version 2 local mask cannot be
prepared, the host reports the mask error. Unsupported or malformed version
values return `bad_request` before opening a source, changing a session, or
queueing a file export. `schemaVersion` continues to identify the sidecar format.

#### Optical dodge/burn (`optical_dodge_burn`, 2026-12-12, WP-3E)

`hello.view_options` includes `"optical_dodge_burn"` when the host can modulate
the paper exposure locally before the paper's H&D curve. A client must check it
before promising the control; an older host hides it and keeps the sidecar field.

`adjustments.opticalDodgeBurn` is an array of at most 16 layers. Each layer uses
the WP-3C mask record (`kind: "linear" | "radial" | "subject" | "brush"`,
`enabled`, `invert`, `x0/y0/x1/y1`, `cx/cy/radius/radiusY/angle`, `feather`,
`strokes`, `components`) plus one optical-only field:

| field | meaning |
| --- | --- |
| `ev` | net paper exposure change over the mask, in stops, `-4..+4`; negative dodges, positive burns; missing/0 contributes nothing. A non-number or non-finite value is a `bad_request`; a finite value outside the range is clamped. |

The grade-only fields (`opacity`, `grayscale`, `contrast`, `saturation`,
`temperature`, `tint`, `highlights`, `shadows`, the luma/hue windows and
`clarity`) are **not read** for this array even when present: at this stage the
pixels are `log10(paper exposure)` and have no displayed luma or hue a window
could gate on. `mask_preview` does not take this array; the canvas `O` overlay
sends the same shape as one `localAdjustments` layer instead.

The host rasterises `dEV = clamp(sum(ev_i * w_i), -4, +4)` into one float32 grid
in the **visible frame** (crop, rotation, pair layout and flips already applied)
and the engine samples it with the inverse view geometry between the paper
exposure and the paper curves. `w_i` is the same coverage the local grade and
the overlay use (linear/radial/brush subject/refinement strokes/components,
`feather`, `invert`), so one shape never means two weights. `subject` layers
reuse the session's cached segmentation source and matte; if an active subject
layer has no matte the render fails with `engine_error` ("subject mask is
unavailable") instead of silently dropping the dodge or covering the whole frame.

When the desktop supplies `CLEARROLL_RETOUCH_CACHE_DIR`, the host can reuse
successful ONNX subject probabilities between sessions in its `subjects-v1`
subdirectory. The separate limit is 128 MiB and 32 entries. The key covers
the normalized input tensor, model file contents, preprocessing, activation
and runtime preferences. Brush refinements and grading remain editable.
Unreadable or corrupt entries trigger inference. The cache stores neither
the original pixels nor the fallback colour matte. Removing this subdirectory
with the application closed only discards predictions.

Grid density follows the tier's print, not the requested display size, and is
capped at 4096 on the long edge: `live` uses `io.preview_long_edge`, `preview`
3400, `full` the frame's own long edge (and never more samples than the visible
frame has pixels). `render_view` and `render_linear_print` report what happened
in an additive `optical_dodge_burn: {active, width, height, bytes, uploaded,
ms}` object, and `timings_ms.optical_dodge_burn` carries the host rasterisation
milliseconds (`0` on a cache hit). `export_frame`/`render_proof` return the same
object. The engine keeps one grid per tier; `memory_report.persistent.print_exposure_map_bytes`
reports its device bytes.

Process version 1 **does not parse or inject** this field: its pixels stay
byte-identical to the same recipe without dodge/burn. `no_film` and half-frame
pair renders do not inject either (a pair is a `bad_request` when a layer set is
present). Cineon/DI exports reject an active layer set with `bad_request`: a DI
has no paper curve. Legacy `render`/`reprint`, `preview_stock_lut` and
`export_di` refuse while a tier's map is active (`bad_request`/`SPK_ERR_USER`):
they have no view geometry (or no paper curve) to apply it. `render_source`
returns the decoded negative before the paper curve, so it cannot show the
effect: while any tier's map is active it is refused (`engine_error`) instead
of silently returning a source the print cannot reflect. A catalogued minilab
pair falls back to the physical
enlarger chain while a map is active: the qualified 3D table is a fixed look
and cannot represent a pre-curve local exposure. **This is a user-visible
cost**: the table is replaced for the whole frame, so the unmasked picture
changes print model too, not only inside the mask. Measured on the default
`kodak_portra_400` + `kodak_portra_endura` pair (96×64 live, PV2, RTX 4070),
the 16-bit code difference against the no-map render, three-channel max |Δ|,
is mean ≈ 2793, p50 ≈ 2044, p99 ≈ 8572, max ≈ 8963; it is the
table-versus-physical-model difference, not the dodge's EV. Clearing the field
returns to the table byte for byte. A client that offers this control on a
catalogued pair should say so, and a two-print A/B must keep both prints on one
chain (a non-catalogued pair, or `SPK_V2_REFERENCE_OPTICAL=1` for both).
A tier's grid is content-hashed: re-sending an identical grid keeps the cached
print (and its grain), while a changed grid invalidates only that tier's print,
not the negative.

#### Linear print for interactive grading

`render_linear_print` returns the live-tier PV2 print immediately after print
EDR. The payload has three little-endian float32 channels per pixel in linear
ProPhoto RGB, with `row_bytes = 12 × width` and no row padding. Signed and
above-white values carry through to the consumer. The viewport applies the
post-develop grade and its geometry after acquiring this snapshot.

Send the session, generation, and current film/print snapshot. `no_film: true`
captures the linear decoded image. The response echoes the generation, reports
the source and capture dimensions, and indicates whether it reused the print.
The method is listed in `hello.methods` when the PV2 shaders are installed.
It accepts a single-photo live recipe and bounds the payload to one default
WebGPU storage binding. [WebGPU resource limits](https://www.w3.org/TR/webgpu/#dom-supported-limits-maxstoragebufferbindingsize)

`sample_linear_print` is Layer 2's white-balance eyedropper: it reads **one
small patch of that same print** so the client never pays for a whole-frame
readback on a click. `x` and `y` are normalized coordinates of the source frame
the client clicked (0..1, top-left origin) — the whole source, not the cropped,
rotated or graded output — and `radius` is a radius in **print** pixels: 0 is
the single nearest pixel, 2 (the default) the 5×5 mean, 8 the 17×17 ceiling.
The patch is clamped to the print edge, so a corner sample is the mean of the
pixels that exist there instead of a refusal. The reply echoes the effective
`radius` and the print's own `width`/`height`, which is what `x`/`y` were
resolved against and what a client needs to map a canvas coordinate back to a
pixel. The print is the whole source at the live tier's long edge
(`io.preview_long_edge`, or the source itself when the source is smaller), so a
normalized source coordinate names the same point on the canvas.

This is the print **before** Layer 2 and **before** any target colour
transform: never converted to a display space, never quantized to 8/16-bit, and
never clamped, so signed and above-white values reach the client exactly as the
engine holds them (`rgb` is linear ProPhoto RGB). Because it is pre-grade, the
sample does not depend on `adjustments`, and it is always the film print — a
`no_film` decode is never sampled, so a client showing the bypass view must not
promise the eyedropper that pixel. The method reuses the print
`render_linear_print` already cached for the viewport: a click after a viewport
frame costs one small transfer (measured 0.5–0.7 ms warm on a 45 MP frame,
RTX 4070 Laptop). When no live print of the current recipe is cached — first
interaction, or a print-layer edit since the last frame — it is developed once
(measured 107–125 ms cold on the same frame) and cached, so the next click is
again the warm cost. It is listed in `hello.methods` when the PV2 shaders are
installed.

The method serves `process_version` 2 sessions only. A version 1 session, a
half-frame pair, or an explicit `process_version: 1` returns `unsupported`.
An explicit `process_version: 2` binds the sample to the PV2 decoded source
(re-decoding a Bayer session if needed). Refusals leave the session untouched.
Coordinates outside 0..1, a `radius` outside 0..8 or one that is not a whole
number, and an unknown session id are readable `bad_request` refusals — no
value is clamped silently, and a refusal leaves the session untouched.

`prepare_linear_view` accepts the same live recipe plus `print_width` and
`print_height` from the snapshot. The reply echoes the generation and supplies
output dimensions, geometry steps in execution order, and the native target
matrix and CAM16-UCS parameters for sRGB or Display P3. The binary payload
contains the little-endian float32 `C_max` table, then packed local layers
with 128 four-byte words per PV2 layer, then mask planes. `cmax_bytes`, `layer_bytes`
and `mask_bytes` delimit the sections. The native view and the viewport plan
share geometry rounding and mask preparation. A pure downscale step may
include `resize_filter: "mitchell"`. When that field is absent, clients apply
the existing geometry kernel. Mitchell–Netravali is used for preview size
limits, while Lanczos3 serves file size limits in `export_frame` and
`render_proof`. A smaller proof thumbnail keeps bilinear interpolation of the quantized file samples.
Native-size outputs skip the resize passes.

#### Per-frame film bypass (`no_film`, 2026-10-28)

`hello.frame_options` includes `"no-film"` for export/proof.
`hello.view_options` includes `"no_film"` when this host implements the source
choice. A client must check that capability before promising bypass behavior;
older hosts do not implement it. `render_view`, `export_frame` and
`render_proof` accept optional `no_film: boolean`, default `false`. An explicit
non-boolean value, including null, is a `bad_request`. This is a request option,
not an engine parameter or a replacement film stock.

For ordinary output, `true` selects the current decoded **linear ProPhoto**
source instead of the film print. It encodes that source as float working RGB
and runs the same Post-Dev, output geometry, colour conversion and proof chain.
Highlights remain unclipped until the normal Layer 2 output boundary, so a
negative Post-Dev exposure can recover source values above 1. The source's own
native dimensions are reported as `image.source_width/source_height`; crop and
rotation in `geometry` still determine the output. `source_geometry` is ignored
for these requests, leaving the dormant film/date crop untouched. Film edge,
date exposure, scene-placement fit and the film's DI-view LUT are not applied.
Other supplied `params` are still validated/applied as the frozen film settings.

#### Live Develop-canvas target soft-proofing (`export_intent`, 2026-12-10)

`hello.view_options` includes `"export_intent"` when `render_view` supports live
target-space soft-proofing. When `render_view` receives `export_intent: true` and
optional `color_space` (`"sRGB"` | `"display-p3"` | `"prophoto"` | `"adobe-rgb"` |
`"rec2020"`, defaulting to `display`), the host runs the same CAM16-UCS output
gamut compression, 8-bit target quantisation, proof statistics, and
`target_space -> display` conversion as `render_proof`, returning RGBA8 pixels
in `display` together with `proof_stats: {pixels, moved_fraction, clipped_fraction,
outside_fraction}` and `proof_color_space`. This is pure view state and never
mutates session parameters or Sidecars.

Bypass never populates or replaces the film-print cache and reports
`print_cached: false`. Turning it off can reuse the existing random film result.
A half-frame pair rejects ordinary bypass at both host and native-view
boundaries, including private/background exports. `export_cineon` and
`render_proof` with `format: "di"` **reject** `no_film: true` with `bad_request`: they
retain the negative, source-geometry and ungraded Cineon behavior below.

`render_view` and `export_frame` are independently advertised by `hello.methods`.
The new desktop requires `export_frame` to save an edited frame; it must show an
incompatibility message rather than silently use an incomplete legacy export.
The old `render`, `export_image` and `write_image` contracts remain available.

#### Instant-print card (`instant_frame`, 2026-11-30)

`hello.frame_options` includes `"instant-card"` when the host can draw an
integral-instant card around the finished pixels, and `"instant-paper"` when
that card can wear one of the paper borders below. `export_frame` and
`render_proof` accept an optional `instant_frame: { "family": <id> }`; absent
or null writes the plain frame. An unknown family, a non-object value, or
`instant_frame` on `export_cineon` (or a proof with `format: "di"`) is a
`bad_request`.

Families and their physical cards (image -> card, with left / top / foot
margins in millimetres; the host scales them by the image's short side):

| id | image | card | margins |
|---|---|---|---|
| `polaroid600` | 79 x 79 | 88 x 107 | 4.5 / 4.5 / 23.5 |
| `polaroid_spectra` | 92 x 73 | 102 x 102 | 5 / 14.5 / 14.5 |
| `instax_mini` | 62 x 46 | 86 x 54 | 12 / 4 / 4 |
| `instax_square` | 62 x 62 | 86 x 72 | 12 / 5 / 5 |
| `instax_wide` | 99 x 62 | 108 x 86 | 4.5 / 12 / 12 |

The table is the card's landscape orientation. A portrait image is the same
physical card rotated 90°: the short-side margins become top/bottom and the
long-side margins become left/right (`polaroid600` and `instax_square` are
square, so their card never rotates). The client should crop the image to the
family's own window ratio; the host does not silently crop the photograph.

`instant_frame.paper` is an optional border id from the shared table
(`desktop/src/shared/instantFrame.ts::INSTANT_PAPER_STYLES` and
`engine/host/instant_frame.hpp::kPapers`). Absent, null, or `"auto"` uses the
family's own paper (the pre-existing behaviour), so an older client's request is
unchanged. A non-string or an unknown id is a `bad_request`. The host paints
the same sRGB code values the canvas previews:

| group | ids |
|---|---|
| classic | `auto`, `classic`, `pure`, `ivory`, `cream` |
| colour | `black`, `charcoal`, `blush`, `rose`, `peach`, `butter`, `mint`, `sage`, `sky`, `ice`, `lilac`, `lavender`, `coral`, `navy`, `emerald`, `wine` |
| pattern | `sunset`, `aurora`, `rainbow`, `candy`, `pinstripe`, `polka`, `checker` |
| metallic | `gold`, `silver`, `copper` |

`sunset` and `aurora` are vertical gradients, `rainbow` is five fixed bands,
`candy` and `pinstripe` are hard-edged vertical stripes, `polka` is a dot grid,
and `checker` is a 16-cell checkerboard. Patterns are evaluated at the card's
own pixel resolution, so the exported file and the canvas agree about which
cell a pixel belongs to.

The card is composed after the engine render, Layer 2 adjustments and local
adjustments, in the output space, at the exported bit depth (RGB8 or RGB16
little-endian; the proof's RGBA8 keeps alpha 255). The image itself is not
resampled or cropped. A successful reply reports the card's dimensions in
`width`/`height` (and in the proof's `image`); `file_width`/`file_height` stay
the photograph's own. The engine has no instant format: `overscan` draws film
strips only, so this is a host-side card, not a film-edge mode.

Before the card is drawn the host applies the print's resolution limit from
the published 7–10 lp/mm band: a separable Gaussian sized for 50 % contrast at
8 lp/mm on the image window's short side (`engine/host/instant_mtf.hpp`, the
same formula as the canvas preview). It is a one-parameter approximation of
the real MTF, not a measured print MTF.

The physical card's four corners are rounded at 3 % of the short side, with a
4×4 coverage edge. The RGBA proof keeps the paper RGB but makes the outside
transparent, so the proof shows the cut-out. An 8-bit or 16-bit PNG export
keeps the cut-out in its alpha channel. JPEG and TIFF export square RGB corners.

`instant_frame.caption` is an optional UTF-8 line (at most 200 bytes, `\n`
between at most four lines). The host draws it in the foot with the bundled
**Patrick Hand** face (`resources/engine/fonts/PatrickHand-Regular.ttf`); a
caption containing any non-ASCII character uses the bundled **Ma Shan Zheng**
face (`resources/engine/fonts/MaShanZheng-Regular.ttf`, OFL) instead, which
covers Chinese as well as Latin and digits. The caption is composited after
the card, so the proof carries the same handwriting as the file. The ink
follows the paper: dark cards get a light warm grey. Control characters and
invalid UTF-8 are skipped; a missing font or empty text draws nothing rather
than failing the export.

`instant_frame.development` (0..1, default 1) blends the picture towards the
card's base paper before composition: 0 is blank paper, 1 is the finished
print. The border's pattern is composed after that veil, so a half-developed
print keeps its border.
`instant_frame.gloss` (0..1, default 0) adds the print's broad diagonal surface
sheen after the card and its caption. Both are output-space finishing passes,
not film parameters; a non-number or a value outside 0..1 is a `bad_request`.
The proof runs both passes, so it shows the development stage and the gloss
that the file will carry.

`hello.view_formats:["rgba8","rgba16"]` advertises the additive high-precision
view transport. `render_view.format` defaults to `rgba8` for older clients;
`rgba16` is little-endian display-encoded RGBA UNORM16, eight bytes per pixel,
and its `image.row_bytes` is `width * 8`. The desktop requests 16 bits only
when advertised, keeps exact codes in a WebGL2 RGBA16UI texture and performs
interpolation in float. Where `drawingBufferStorage` and
`EXT_color_buffer_float` actually accept RGBA16F, the SDR drawing buffer is
float16; otherwise it falls back to RGBA8 without prematurely rounding the
source texture. This is not HDR, nor a claim that a monitor outputs 10 bits.
Navigation/histogram/thumbnail targets remain small RGBA8 images; source and
export-proof transports currently remain RGBA8. The print/export computations
and exported bit depth are unaffected by the display buffer choice.

`hello.export_spaces` advertises the supported recipe wire names: `sRGB`,
`display-p3`, `prophoto`, `adobe-rgb`, `rec2020`. The latter two are Adobe RGB
(1998) and ITU-R BT.2020 with their own transfer functions and generated ICCs
from the baked colour-space primaries, not merely different profile labels.

`export_frame` accepts JSON only (nonempty binary payloads are rejected):

```json
{"session":"s1", "source_path":"D:/photos/example.ARW",
 "params":{"output_color_space":"ProPhoto RGB","output_cctf_encoding":true},
 "decode":{"raw_mode":"compatible16"},
 "adjustments":{}, "geometry":{},
 "path":"D:/exports/example.jpg", "format":"jpeg", "quality":92,
 "color_space":"display-p3", "long_edge":0, "overwrite":false,
 "progress_id":"unique-export-job"}
```

`params` is a complete engine parameter snapshot in the existing flat wire
format, including the enabled feature gate. `adjustments` and `geometry` use
the desktop sidecar schema (camelCase); omitted fields receive neutral defaults.

Layer 2's settings block is 64 floats on the wire as of the 8-band HSL mixer:
`0..31` keep their previous meaning, `32 + band*3 + {0, 1, 2}` carry that
band's hue, saturation and luminance (each a UI value in `-100..100` divided by
100), `56` carries the colour balance's `balance` (a UI value in `-100..100`
divided by 100, so `-1..1`), and `57..63` are reserved zero. The bands are, in
order, red, orange, yellow, green, cyan, blue, purple and magenta.
`adjustments.hsl` supplies them as `{ hue: number[8], sat: number[8],
lum: number[8] }`; a missing array, a wrong length or a non-finite entry reads
as zero, never as an error. With all 24 values zero the mixer does not run at
all, so the pixels are bit-identical to the kernel before it existed. Bands are
weighted by OkLch chroma: at or below 0.01 the mixer is skipped outright and
0.01..0.02 fades the weights in, so a neutral pixel is returned untouched (bit
for bit) by every band, while a saturated colour keeps its full weight. A cast
that the film and paper genuinely push past 0.01 is treated as colour, which is
what the mask of a hue band should do. When a pixel's bands cancel out, the
original value is returned as well instead of a round-tripped one.
`adjustments.colorBalance.balance` (a missing or non-finite value reads as `0`,
values outside `-100..100` are clamped) supplies slot 56: it moves the shadow /
midtone / highlight split toward the shadows (`-1`) or the highlights (`+1`).
At `0` the split is exactly where it was before the slider existed, so a
document that never touched it renders bit for bit as before.
`adjustments.curves` carries the five tone curves (`rgb`, `luma`, `red`,
`green`, `blue`) as `{ points }` arrays. Its sibling `curves.parametric`
(`{ highlights, lights, darks, shadows }`, each `-100..100`) is a client-side
slider record, not a second pixel path: the desktop panel derives the luma
points from it deterministically. A host never reads `parametric` and only
samples `curves.<channel>.points`, so preview and export share the one curve
table; when every slider is `0` the panel writes back the exact two-point
identity curve and the host takes its bit-exact bypass.
`format` is `jpeg`, `png`, `tiff8` or `tiff16`. A session can be omitted if
`source_path` is supplied; the host decodes and opens one private session,
exports without a preview, and releases it on success, cancellation or error.
When a supplied session has different effective decode options from the
snapshot, the host privately reopens its source so a pending white-balance edit
cannot be omitted. The editor session is preserved. A matching session reuses
its full print or negative cache.

Hosts advertising `"watermark-font"` in `hello.frame_options` accept an
optional `watermark.font` on `export_frame` and `render_proof`: `"sans"`
(default), `"hand"` or `"cjk"`. These select bundled fonts, not arbitrary
files. `watermark.text` is UTF-8, up to 200 characters. The selected font
must support the supplied text: if drawing fails, the request returns
`watermark_error` instead of exporting an unmarked image. Only omit the
font field for an older host if the default face was requested.

Processing order for both new methods is: encoded ProPhoto RGBA16 print on GPU
-> float32 ProPhoto encoded-domain post adjustments (middle grey 0.3857)
-> geometry and 16-bit quantization -> resize and 16-bit quantization
-> output conversion -> one CPU readback. `export_frame` retains CAM16 output
gamut compression with **lightness compression disabled** because the print
already applied its lightness shoulder. As on Mac, the target chroma knee
also runs on same-space ProPhoto exports. This corrects the former Windows
double-shoulder / same-space bypass; legacy methods retain their old processing.
For radial layers in `adjustments.localAdjustments`, `cx` and `cy` are
normalised coordinates in the finished frame. `radius` is the horizontal
semi-axis in frame widths. The optional `radiusY` is the vertical semi-axis
in frame heights. Omitting it preserves the original radial falloff. View,
proof and standard photo export use the same ellipse and feather weights.

Local layers also accept `kind: "subject"` (the wire's numeric kind `2`). The
host separates the rendered frame into a subject matte and applies the grade
inside it; `invert: true` applies it outside instead, i.e. on the background.
The host prefers its optional ONNX subject segmentation model (IS-Net or
BiRefNet via `model.json` `mean`/`std`/`activation`/`inputSize`, run through
`onnxruntime.dll` on the DirectML execution provider when that DLL exports it)
on a small, display-encoded source view in the same crop and rotation.
Without the model it falls back to the older colour matte (a
border-ring background model, a centred foreground seed and morphological
cleanup), and a failed or implausible mask falls back to a centred ellipse.
`feather` is the transition width in fractions of the frame's short edge; the
geometry fields (`x0`/`cx`/`radius`...) are ignored for these layers. Subject
layers also accept an optional `strokes` array (same schema as `kind: "brush"`,
with normalised stroke `radius` in `0.0005..0.5` frame widths evaluated circularly
in image-pixel aspect on a `<= 1024 px` mask grid) applied sequentially on top
of the post-`feather`, post-`invert` subject weight so users can add
(`erase: false`) or subtract (`erase: true`) regions in the visible mask space. The matte is built once per frame and crop and cached
across local-grade renders, so a slider move does not rerun the network.

Process-version 2 layers also accept the WP-3C controls: `opacity` (`0..1`,
default `1`) scales the grade without changing the mask, `grayscale`
(`0..100`) mixes the graded pixel towards its luma, and two restrictions
narrow the mask itself. `lumaLow`/`lumaHigh` are fractions of
`log2(Y / 0.18)` mapped through `[-6, +4]` stops, with `lumaFeather` as the
transition width in the same units; `colorHue` (degrees), `colorTolerance`
(degrees of hue width, `0` disables the window) and `colorSaturation`
(`0..1` floor) select a hue band. Both read the pixel *before* that layer's
grade, so moving the grade sliders does not move the selection, and their
defaults (full luma span, no hue window) select everything. The encoded path
(`process_version` 1) keeps its previous pixels and ignores these fields, so
an existing photograph cannot drift; `mask_preview` reports the geometric
mask only, not a restriction, because a restriction is a pixel test.

Every layer also accepts `enabled` (boolean, default `true`) and `name`
(string, a panel label the host ignores). A disabled layer is not graded on
either pipeline — the GPU side never fills its slots — and `mask_preview`
answers an all-zero grid for it, so the `O` overlay cannot draw a hidden mask.
Both are plain sidecar edits: the pixels change only because a layer stopped
contributing, and the host needs no extra state.

A PV2 layer may also carry `components`: up to four extra shapes folded into
its mask, each `{kind, op, ...shape fields, invert?, strokes?}` where `op` is
`"union"`, `"intersect"` or `"subtract"`. Union is a soft screen blend
(`a + b - a*b`) so feathered edges stay smooth, intersect multiplies, subtract
takes the complement; components apply in array order after the layer's own
invert, and the layer keeps a single grade for the combined region. Each
component uses the same shape record the primary mask uses, so `linear`,
`radial`, `brush` and `subject` components share one evaluator, with the
operator in the high byte of the wire's shape word. `mask_preview` reports the
combined mask, so the `O` overlay and the render agree.

`clarity` (`-100..100`, PV2 only) adds local contrast inside the mask. The
renderer builds a blurred luma plane for the frame — a box downsample to at
most 1024 px on the long edge, then a separable Gaussian with sigma at 0.15 %
of that grid — and every layer adds `(Y - blur(Y)) * clarity * weight` back,
scaling all three channels by the luminance ratio so hue is preserved. Because
sigma is defined in grid pixels, a live viewport and a full export see the same
neighbourhood. The `spk_clarity_grid` kernel runs the three steps with one
entry point; the encoded path has no plane and ignores the field.

`render_view` uses ordinary display conversion. `long_edge`
limits the final cropped result; zero keeps its native dimensions. The print
cache depends on session, source size and film/print parameters. Grade,
geometry, size and display changes reuse it and do not generate new grain.

An optional `scene_placement` carries target-independent copied placement
intent (highlight/shadow pullback, rolloff, maximum lift, norm and percentiles).
After applying the source/decode/film snapshot, the host obtains that target's
`scene_latitude` fit and applies its complete `params_delta` before rendering.
An invalid or incomplete fit rejects the job; it never silently drops the edit.

### Export soft proof (`render_proof`, additive, protocol 1)

Advertised independently in `hello.methods`. Accepts the same immutable source,
params/decode, adjustments/geometry, format, color_space and long_edge snapshot
as `export_frame`, plus `proof_long_edge` (integer 1–4096), `display` (`srgb` or
`display-p3`), `generation`, and `progress_id`. It accepts no image payload and
does not require or write a target path. `format:"di"` uses the dedicated
Cineon contract below and requires `export_cineon` capability as well.

The shared export chain runs at **the recipe's actual file dimensions**, then
quantises to its chosen 8/16-bit codes. Only then does the GPU downsample for
the proof and convert from the file's encoding to the requested display.
The host returns bounded RGBA8 pixels tagged with their actual display space:
`{image,generation,file_width,file_height,color_space,bit_depth,print_cached,
compression_simulated:false,stats,timings_ms}`. `stats` contains `pixels`,
`moved_fraction` (CAM16 knee acted), `outside_fraction` (pre-knee chroma exceeds
the target), and `clipped_fraction` (any target-encoded channel at/past 0 or 1
after local adjustments).
These count **file pixels before proof downsampling**, matching the Mac counter
definitions. `color_space` names the file; `image.color_space` names the display.

The depth quantisation follows the actual Windows file. Mac's proof currently
keeps its UNORM16 texture until ImageIO's eventual depth conversion; this Windows
proof deliberately includes the selected file-depth quantisation. JPEG proof
is **before lossy compression**, as on Mac: it does not simulate JPEG artifacts.
Only bounded display pixels cross IPC. Full-tier film cache, private-session
lifetimes, snapshot semantics and cancellation follow `export_frame`.
Clients debounce recipe edits, cancel obsolete jobs, verify `generation`, and
hide the old image while a new proof is pending. Missing capability is an explicit
message; the editor canvas is never substituted as an export proof.

### Cineon Digital Intermediate (`export_cineon`, additive, protocol 1)

This independently advertised method accepts the same frozen session/source,
decode, film parameters, scene placement intent, geometry, path, overwrite and
progress ID as `export_frame`. The host keeps the current editor pipeline and
finished print intact, reuses its negative when valid, and runs a separate DI
print pipeline. It always writes native-size 16-bit Cineon in ProPhoto primaries;
the recipe's ordinary colour-space, resize, format and Post-Dev fields do not
change these log codes. Committed crop/rotation remains part of the photograph.

The main TIFF page has **no ICC**, and EXIF ColorSpace is Uncalibrated (65535).
An sRGB-tagged reduced second page shows the codes through the shipped DI view
LUT. Both exact bundled `.cube` files (to ProPhoto RGB and to Rec.709) are copied
beside the TIFF once per directory, without replacing existing different files.
The response adds `encoding:"cineon"`, `primaries:"ProPhoto RGB"`,
`color_space:"untagged Cineon"`, and `view_luts:[paths]`; binary payload is empty.
Legacy `export_di` still means normalized density and is **not** this method.

`render_proof` with `format:"di"` runs the same file-size Cineon/geometry path on
the GPU, then the bundled view LUT before display conversion/downsampling. It
returns `encoding:"cineon"`; ordinary output-gamut statistics are inapplicable
and are not shown. Only the bounded proof image is read back. The ordinary DI
editor and regular image exports likewise apply the shipped LUT **before**
ProPhoto Post-Dev, at float precision with Mac's binary16 LUT storage and
UNORM16 stage boundaries. A missing/malformed table is an explicit error.

`render_view`, `export_frame`, `render_proof`, and `scene_latitude` accept
an optional `source_geometry` with the same geometry shape. Its complete
crop/angle/quarter-turn/flip state is applied atomically with `params` before
metering and film exposure; `{}` resets all source geometry fields. Film
Edge/date use this held crop, with identity post geometry. The float source
resampler retains RAW headroom, and crop size becomes the physical film gate.
`render_source` and neutral sampling always use the unchanged decoded original.
Omitting `source_geometry` preserves the current state for legacy clients.

`render_view.image` also reports `source_width`, `source_height`, `processed:true`
and the applied `geometry`. Source dimensions are the full-resolution film
canvas (including Film Edge), independent of preview tier or display scaling. The client must skip its old post-processing and
must not crop the result a second time. `generation` is echoed for stale-result
rejection. Fit previews can use a full-source print with a bounded output size;
100% views request native output, subject to the canvas texture-size limit.

`export_frame` returns `{path,width,height,bytes,color_space,print_cached,
exif_copied,timings_ms}` and **zero binary payload bytes**. `timings_ms` contains
`print`, `post`, `readback`, `encode_write`, and whole-call `total`; private opens
also include `source:{decode,open,raw?}`. Open/redecode's optional `raw` diagnostics
contain `open`, `unpack`, `process`, `convert`, `total` (milliseconds),
`openmp_enabled`, `workers`, and (for a supported compatible16 source)
`fused_pack: true` when the fused packing path ran. Engine upload is included in `open`, separate
from decode. UI logs separately measure request and first-display latency.

Batch clients freeze snapshots before starting and submit them in order; they
do not select each frame in the editor. `cancel` can use an empty `session` plus
a unique `progress_id` for a private export. Queued work is refused; active RAW
decode/encode checks cancellation at the next safe boundary. A cancelled encode
does not rename its temporary file into place. Current execution is serial;
no second RAW decode or GPU render is started concurrently.

JPEG uses accurate integer-DCT libjpeg-turbo with SIMD for Q1–95. Q96–100 retain
the previous floating-DCT encoder because integer-DCT substitution failed the
high-quality fidelity gate; sampling remains 4:2:0 at Q<=90 and 4:4:4 above 90.
PNG uses libpng plus zlib-ng at compression level 3, RGB8 lossless. Both stream
rows to the atomic temporary file and preserve ICC/EXIF. TIFF retains its
existing bit depth and uncompressed default; the complete-frame path
writes it in bounded chunks without constructing a second full-file buffer.

Before a private batch source is decoded, the host may suspend existing editor
image caches to an owned temporary file. The exact source, negative and print
bytes, aliases and pipeline state are preserved; no random effects are
regenerated. The editor restores lazily before its next source-touching call.
Closing it removes the snapshot without restoring it. A temporary-file failure
returns `io_error` and retains either the original GPU data or a recoverable
disk snapshot. Cancellation and failed private exports retain the editor.
Temporary files use delete-on-close lifetime on Windows. This lowers peak
residency at the cost of disk I/O and one restoration when returning to editing;
it does not add concurrent RAW decoding, GPU rendering or CPU encoding.

Events: `{"event": "progress", "session", "progress_id", "fraction", "stage"}`
are emitted only for requests with a `progress_id`. A private export can send
`retouch` or `retouch_smart` before `render`, `transform`/`encode` and `done`.
Retouch fractions refer to the current operation and can restart for another
stroke. A `done` event belongs to one request. Count a processed frame once
its final outcome is known, including a skip or failure, excluding cancellations.

Errors: `decode_failed` (unreadable/unsupported file), `not_found` (no such
file or session), `bad_request` (a malformed parameter, or the engine's
`SPK_ERR_USER`/`INVALID_ARG` — including the refused features in
`capabilities.backend.unsupported_features`), `unsupported` (an unknown method
or decode key), `engine_error`, `cancelled`, `io_error`, `internal`.

If the engine cannot start (no Vulkan driver), the host still answers `hello`
with `backend.available: false` and `backend.error`, and every engine method
fails with `engine_error`; `probe` and `thumbnail` still work.

Lavapipe (Mesa's CPU Vulkan) works as a fallback device: the engine accepts its
unfused `fma` and, after a probe at start-up, storage buffers past its
advertised 128 MiB range; both are stated in `backend.math_mode`.

## 4. Packaging layout

The staging directories `build/host-linux-x64/` and `build/host-win-x64/` contain `clearroll-host` and `clearroll-inpaint-worker` (with `.exe` on Windows), `engine/` with resources and Vulkan shaders, and `licenses/`. Use `CLEARROLL_HOST_DIR` to select a staged development host. The legacy `SPEKTRALAB_HOST_DIR` remains a fallback.

For Windows the packaged application launches `clearroll-host.exe` next to the desktop executable. Resources are in `host/engine/` and the smart removal worker is `host/clearroll-inpaint-worker.exe`. See [Windows installation](docs/WINDOWS-INSTALLER.md).

### TIFF lossless compression and embedded preview (F16)

`hello.tiff_options` advertises `lzw`, `deflate` and `preview-page`. `export_frame` accepts
`tiff_compression: "none" | "lzw" | "deflate"` (default `none`) and `embed_preview: boolean`
(default `false`) for TIFF only. Invalid values and non-default TIFF options on
JPEG/PNG fail explicitly. The frontend checks these capabilities before writing;
old recipes retain their uncompressed/no-preview behavior. The legacy writers
keep their previous defaults.

LZW is TIFF early-change, MSB-first, independently restarted per strip, using a
bounded dictionary/output slab. Deflate is zlib on each strip with horizontal
differencing (TIFF predictor tag 317 = 2); on 16-bit film scans that predictor is
what makes Deflate worth offering (~11% smaller than uncompressed; LZW expands
noisy 16-bit data and is kept for compatibility). Neither path builds a full
compressed image in RAM.
A preview is IFD1 with NewSubfileType=1, long edge at most 2048, 8-bit RGB and the
same ICC as the actual file: bilinear resampling/quantization of those exact file
codes, not a second film render. Requested previews exist even for small files.
Both pages use the selected compression. Directory and strip offsets are patched
in the temporary seekable file before the existing atomic commit.

`export_cineon` accepts the same compression option but always embeds its
2048-edge sRGB view preview; its primary remains untagged 16-bit Cineon codes.
Neither TIFF option changes the file-resolution soft proof's pixel processing.

### Desktop settings, diagnostics and optional agents (F17/F18)

The Memory settings page reads the existing `memory_report` ledger serially,
at most once per two seconds while visible. It reports engine GPU allocations,
decoded sources, negative/print caches, reusable buffers, and separately the
bytes suspended to temporary files. These are not process RSS, total driver
VRAM or an operating-system memory limit. No duplicate sampler is presented as
the engine's ledger. Windows currently uses serial GPU/RAW work, bounded transfer
buffers and idle reclamation; Mac's unified-memory reserve/working-set override
is not exposed as a fictitious Windows cap.

Native hosts may also report `device_heap_capacity_bytes` (largest Vulkan
discrete device-local heap; not current free driver VRAM),
`process_rss_bytes` (this host's working set), and
`system_physical_available_bytes`. Windows may additionally report
`system_commit_available_bytes`. These optional fields are separate
observations, not additive to `total_bytes`. The batch lane policy uses
them only for prospective admission; hosts without enough telemetry use
the interactive lane.

The Tauri `frame_cache_status`, `frame_cache_configure({capBytes})` and
`frame_cache_clear` commands control only checked display-cache entries. The UI
allows 0–64 GiB (0 disables caching), shows actual usage/path and refreshes after
configuration or clearing. The store's 64 MiB per-entry limit and source/engine
fingerprints remain enforced by Rust. Original images, sidecars and exports are
not cache entries. Browser-only development explicitly reports these native
controls as unavailable.

Diagnostic copying and ZIP saving are user initiated. The default report includes
app/engine versions, GPU/API, negotiated methods/formats and the engine memory
ledger. The ZIP also carries settings, previous-session clean-exit status and
the newest five owned logs (at most the last 4 MiB per file). By default, paths,
arguments and the host stderr tail are omitted from the summary; entire log
records containing paths or image filenames are omitted conservatively. An
explicit opt-in includes them. No image pixels are included and nothing is
uploaded. ZIP entries use CRC32, UTF-8 names and store-only compression. The
destination must be a new `.zip`; a synced temporary is atomically published
without overwriting an existing file. An unwritable destination reports failure.

Native commands `diagnostics_get`, `diagnostics_set({settings})`,
`diagnostics_clear_logs` and `diagnostics_save_bundle({path,summary,includePaths})`
back these controls. Settings are `{level:"error"|"info"|"debug",per_node,
export_job_log,days,megabytes,files,directory}`. Retention defaults to 7 days,
50 MB and 15 files; supported ranges are 1–365 days, 10–10000 MB and 1–500
files. The oldest owned files are removed at startup, after changes and every
60 seconds while the host is idle. The exact active log is preserved; older
rotations can be removed. Only regular owned files are candidates; foreign
names, symlinks and reparse entries are excluded, and a linked log-directory
root is rejected. Cleanup failures remain visible. Changing the directory
applies on the next app launch; existing logs are not moved or deleted.

Core log level applies immediately; host verbosity and per-node instrumentation
apply at the next engine restart. The visible warning explains the synchronization
and diagnostic overhead. With instrumentation enabled, `render_view` and
export/proof log the actual `spk_progress` node timings; normal operation does
not pay for those timings. Optional per-export job logs (off by default) save
the frozen request, completed result and complete host-call duration beside the
output, without image data. Job-log write failure does not turn a successfully
saved photograph into a failed export. Windows keeps its existing bounded
allocation/idle strategy and does not claim a Mac process-footprint sampler or
an operating-system hard memory cap.

The update button makes an anonymous, no-cookie/no-cache, five-second request
to the official GitHub releases endpoint, only after a click. It examines the
latest 30 public stable releases and requires an uploaded, nonempty Windows x64
asset (explicit Windows/win64 and x64/amd64 naming, supported archive/installer
extension) and official repository release/download URLs. Mac-only, ARM,
source/debug, draft and prerelease assets do not qualify. Comparable release
tags are `spektralab-vX.Y.Z`, `vX.Y.Z`, or their `-windows[-x64]` variants.
No match is **not** "up to date"; network/HTTP/version failures are shown as
failures. Available updates only open the release page; no download, install,
or restart occurs automatically. CSP permits only the GitHub API in addition
to existing local connections.

Agents settings uses `agent_access_get` and `agent_access_set({enabled})` to
display and change explicit local access (off by default). The response is
`{enabled,runtime_available,executable,command,mcp_config}`. Missing bundled
runtime is shown as unavailable. `agent_cli_install` returns the exact managed
wrapper path; `agent_cli_uninstall` only removes the owned wrapper. The UI does
not modify PATH. MCP configuration is copied only on request. Moving the app
requires reinstalling the wrapper so its absolute target remains valid.

## Half-frame pair source and immutable export

`open_pair {path,pair,params}` and `update_pair {session,pair,params}` use the
stored HalfFramePair schema. An update preserves the session ID and leaves the
negative cache intact when only per-hole print/Post-Dev settings change. Source
changes compose sequentially decoded, bounded binary16 hole caches into one
linear ProPhoto strip with an unexposed gap. Fresh and cached hole samples use
the same quantisation. Automatic exposure is measured per hole; the composite
is not metered globally. Pair `solve both` solves the paper without measuring
the gap as scene content.

Open/probe replies and every `render_view` carry `pair_info`: left/right source
dimensions, availability/error, metadata and optional metered EV, plus two
normalised gate rectangles for the current display canvas. Partial sources can
be previewed, but direct export and proof require both holes to be readable.
Export/proof requests include the frozen pair recipe; a source snapshot that
differs from the editor is composed privately and does not discard its cached
negative. Per-hole print trims and Post-Dev run in the engine on the same
negative, preserving grain; Cineon exports intentionally bypass print layers.
Automatic per-hole readings include `metered_for`, an opaque token of the real
file stamp, decode, source geometry and metering intent. The pair recipe saves
it as `meteredFor` with `meteredEV`; matching finite readings survive reopening
and private export after placement changes. Invalid/stale tokens are measured
again. Computed reading adoption does not invalidate the existing negative;
a genuinely different validated reading does change its source signature.

A pending `scene_placement` on a pair includes its selected source-hole
`region:[x0,y0,x1,y1]`. For the right hole, `scene_placement_side:"right"` maps
the fit's active/knee/room fields to the B curve while retaining shared norm,
rolloff and max-lift. An invalid fit fails instead of silently exporting an
unfitted or wrong-hole edit.

## User CLI and MCP

RAW filename recognition is shared with the desktop importer, including ARI,
BAY, K25 and GPR. Recognition only selects LibRaw; support for a particular
camera and compression variant still depends on the bundled decoder. Unsupported
variants return a decode error rather than being treated as a supported format.

The bundled agent layer is a distinct user protocol, documented in
`AGENTS-CLI.md`. It exposes 14 photo tools and 10 creative project tools.
The native agent uses the existing host for image processing and the desktop
catalogue for plans, reviews, output links and draft sequences. A persistent MCP workspace retains one host/session.
The app's `--agent-files` mode reuses the native SidecarStore and serves only
status, access-checked begin/end, sidecar load/save, saved recipe reads,
profile discovery and root resolution, creative operations, successful export tracking and the two pixel-affecting app rendering preferences.
Each tool freezes the preferences once. Only a missing preference file permits
the shared defaults. `profile_roots` takes `refs` with up to two `{id, version}`
entries under an active workspace lease. It resolves usable installed profile
versions from the same registry as the desktop. Agent image requests carry those
roots explicitly and refuse a saved pin that the registry cannot resolve.
`profile_stocks` returns the film and paper entries from usable active versions
under the same lease. New selections persist the resolved pack ID and version.
An OS lease excludes simultaneous GUI batches/agent operations and dies with
the owner process. A UI timeout ends only its wait: the native operation keeps
the lease until its reply or confirmed child exit. Restart kills and reaps the
old host before starting a replacement; late replies are isolated by generation.
Cancel, ping and shutdown remain available while that lease is held.
The GUI receives `{revision,paths,all}` change journals
(last 64 unique paths; `all` persists after overflow), checks on focus/timer and
protects unsaved snapshots from overwriting external sidecar edits.

Full exported images never pass through the agent's JSON transport. MCP image
content is limited to small JPEG previews and PNG contact sheets of up to nine
project thumbnails. Temporary JPEGs are removed after reading. Source photographs and occupied explicit preview paths
are protected. Access is off initially, rechecked on every tool, and revoking
it affects the next call without restarting MCP.
