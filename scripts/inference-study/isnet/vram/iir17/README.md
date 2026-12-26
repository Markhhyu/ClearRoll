# DIR-17 · 1023/1024/1025/1031 single-axis width/height FP32 IIR tools

Version: original Run tree `dd3fbab`.  Scope: synthetic FP32 rectangles and
squares with single-axis variation around `1024x1024` over
`{1023, 1024, 1025, 1031}`.  The tools themselves do not launch compilers,
scripts, tests, GPU/Vulkan/device commands, or network access.  Compilation,
offline tests, generation, GPU capture and timing are performed by the
coordinator under `experiment_gate.py` with the original double locks,
per-tier `D17-*` independent release, stop-on-first-error, and no
mixing/backfill.  The tools read only synthetic repository files
and do not touch private material, private evidence, private directories or
derived private information.

## Pre-registered synthetic tiers and arms

`AXIS_VALUES = (1023, 1024, 1025, 1031)`.  Seven single-axis ordered
`(width, height)` tiers are pre-registered, matching the independent oracle
order:

1. `1024x1024` (baseline square);
2. width variation with height 1024: `1023x1024`, `1025x1024`, `1031x1024`;
3. height variation with width 1024: `1024x1023`, `1024x1025`, `1024x1031`.

Mixed two-axis rectangles such as `1023x1023`, `1023x1025` or `1031x1031`
are not registered and are rejected by `arm_definition`/`size_definition` and
the derived host guard.  The width-variation set is
`1024x1024, 1023x1024, 1025x1024, 1031x1024`, the height-variation set is
`1024x1024, 1024x1023, 1024x1025, 1024x1031`, and the square set is
`1024x1024`.

Arms are `S128` (stream, B=128), `H128` (fused shared, B=128, 32,768 B per
workgroup), `P128` (fused private, B=128), `P167` (fused private, B=167).
Forward roles are `S128, H128, P128, P167`; reverse roles are
`P167, P128, H128, S128`, so the 8-process order is
`S128, H128, P128, P167, P167, P128, H128, S128`.  Each tier has 4 arms x
forward/reverse = 8 independent process records (7 tiers x 8 = 56 expected
records).  Records must carry both `width` and `height`; empty, incomplete,
duplicate, wrong-label, missing-height and non-finite inputs are rejected.  The
coordinator drives per-tier GPU order and independent review enforces
promotion; these tools record preregistration metadata and recompute by key
only, with `tool_promotion_role=none` and `promotion_role=none` (no tool
promotion role).

## Full-frame FP32 endpoints/tail/seams

`endpoint_tail_seam_report_files(actual, expected, width, height, strip_rows)`
reuses the strict iir15/iir16 report and is rectangular-aware: first row,
last row, first column, last column, tail strip, tail first/last rows and
every strip seam boundary.  Each arm's `endpoints_tail_seams` records
rectangular `width`, `height`, `strip_count`, `tail_start_y`, `tail_rows`,
`seam_boundaries_y`, row/column word counts and seam word counts.

## Reuse, host derivation and old reference

* `iir17_gpu.py` imports `iir16/iir16_gpu.py` (and through it iir15/iir12/
  iir11/iir13 helpers).  It reuses wire header, strict `streaming_compare`,
  endpoint/tail/seam report, caps checks, shared headroom, explicit
  allocations, heap-snapshot separation and fence field semantics.
* No big file is copied: no `iir17_ref.cpp`, no full old-host copy and no
  shader copy exist in `iir17/`.
* `iir17_ref.cpp` is not created.  `build_commands` compiles the existing
  `iir15/iir15_ref.cpp` to `<OUT>/bin/iir17_ref.exe`.  Static reading of that
  reference confirms `gen`/`ref` accept arbitrary `--width`/`--height` and
  `--strip-rows-list` within the original `kMaxWords = 3 * 4194304` guard.
* `derive_host_source` reuses `iir16_gpu.derive_host_source` (strict anchors
  on `iir12/iir12_vulkan.cpp`) then strict-replaces the square guard with a
  single-axis guard allowing width or height variation around 1024 in
  `{1023,1024,1025,1031}` (7 tiers).  `kMaxPixels=4194304ULL`, wire
  `IIR10IN1`, `DIR10_READY/G/DIR10_DRAINED/X` handshake, shader loading,
  barriers and stats remain unchanged.

## Per-tier GPU interface and preparation

```sh
# Static preparation (writes host, wire header, per-tier shader sources,
# manifest and tier directories; no subprocess/compiler/GPU/network):
python -B iir17/iir17_gpu.py prepare --out <OUT>

# Static interface and tier listing:
python -B iir17/iir17_gpu.py interface
python -B iir17/iir17_gpu.py tiers
python -B iir17/iir17_gpu.py tier --width 1023 --height 1024 --out <OUT>

# Pure offline tests (coordinator gate):
python -B -m unittest iir17.test_iir17
```

`tier_gpu_interface(width, height, out_dir=None, caps=None)` returns the
per-tier coordinator contract: `tier_id`, dimensions/pixels, arms/orders,
8 process entries in order `S128,H128,P128,P167,P167,P128,H128,S128` with
unique output/stats paths and argv templates,
expected/input files, generation command template, build/generation command
hints, endpoint/tail/seam spec by arm, record schema, validation function
list, caps checks and host guard/protections.  `tier_gpu_interfaces()` returns
all 7.  `prepare` writes `<OUT>/host/iir17_vulkan.cpp`,
`<OUT>/wire_header.bin`, `<OUT>/tiers/<WxH>/...` shader sources and
`<OUT>/manifest.json`.  `generation_commands(manifest, ref_exe=None,
tiers=None)` returns reused `iir15_ref gen` commands per tier (`--width`,
`--height`, `--strip-rows-list 128,167`).  `build_commands(manifest,
vulkan_include, ..., tiers=None, include_static=True)` returns static
host/ref/caps compiles plus per-tier SPIR-V commands; use
`tiers=['1023x1024'], include_static=False` for per-tier builds.  The
coordinator owns compilation, generation, capture_vk10 and per-tier GPU
execution under the gate.

## Full-run, peak and headroom accounting

`recompute_tier_summary(records)` reports separately per tier and overall:

* **full_run**: sums of `total_elapsed_ms`, `submit_to_fence_ms`,
  `g_to_drained_ms`, `g_to_drained_minus_submit_ms`,
  `outside_g_to_drained_ms`, and optional `wallMs` and sample `elapsedSec`
  sums (also filled in the overall summary when available); these are
  whole-process windows (including pre-submit/outside/drain/ack), not pure
  compute.
* **peak**: maximum dedicated process peak (`sample.peak`), process shared
  peak (`sample.shared`), shared+dedicated **upper bound** (peaks may be
  sampled at different times), and host allocation peaks
  (`device_local_peak_bytes`, `device_memory_peak_bytes`) separately; host
  peaks are also filled in the overall summary.
* **headroom**: minimum full-card free memory `sample.free` only
  (`full_card_headroom_mib/bytes`); no heap budget/size minus PID peak value
  is computed or used as headroom or promotion.
* **heap_snapshot**: device-local heap size/budget/usage snapshot occupancy
  is reported separately, snapshot-only, not full-card headroom and never
  promotion input; snapshot occupancy and runtime protection are stated
  separately.

`recompute_peak_deltas`, `recompute_fence_drain_cost`,
`recompute_memory_samples` and `recompute_card_headroom` enforce the strict
8-record-per-tier contract.  `recompute_fence_drain_cost` enforces
`0 < submit_to_fence_ms <= g_to_drained_ms <= total_elapsed_ms` and
`g_to_drained_ms + drained_to_exit_ms <= total_elapsed_ms` when
`drained_to_exit_ms` is supplied (for example 10 ms G->D + 11 ms exit > 20 ms
total is rejected).  Synonymous timing fields (`submit_to_fence_ms`/`submitMs`/
stats timing, `g_to_drained_ms`/`wallMs`, `total_elapsed_ms`/`sample.elapsedSec`
and drained fields) must be finite, positive, unit-consistent and equal;
conflicting synonyms are rejected instead of priority-selected.  Synonymous
peak fields (`dedicated_peak_mib`/`process_peak_mib`/`sample.peak`) and host
peak synonyms must agree, host peaks must be finite positive with
`local <= total`, and conflicts are rejected.  `g_to_drained_minus_submit_ms`
includes pre-submit overhead plus post-fence drain/ack, not pure post-fence
drain.
`validate_arm_stats` reuses iir16/iir15 validation, reports shared headroom,
explicit allocations and heap snapshot separately, and rejects invalid caps/
stats.  `max_storage_buffer_range` is checked by the coordinator.

## High-resolution budget and tiled memory optimization prototype

`iir17/iir17_budget.py` is an executable **offline** prototype (pure Python;
no subprocess/GPU/network) for high-resolution explicit-buffer budgeting and
chunk/tile memory optimization.  It preserves original protections:
`kMaxDim=4096`, `kMaxPixels=4194304`, input file <=128 MiB, each allocation
<=256 MiB, total requested <=256 MiB, fused rows <=167, shared <=49,152 B,
staging/geometry and chunk/tile plan buffers 16-byte aligned (original device
requested sizes follow raw iir11/iir12 requested_bytes with host
max(requested,16)), explicit errors and no silent overflow.

```sh
python -B iir17/iir17_budget.py limits
python -B iir17/iir17_budget.py full --width 2048 --height 2048
python -B iir17/iir17_budget.py plan --width 4096 --height 1024 \
  --tile-width 4096 --tile-height 128 --target-mib 64
python -B iir17/iir17_budget.py optimize --width 2048 --height 2048 \
  --target-mib 64
python -B iir17/iir17_budget.py matrix --target-mib 64
```

`full_frame_budget` computes explicit full-frame allocations per arm and
guards; it rejects empty, duplicate, non-list or unknown arm selections.
`chunked_budget` computes an explicit per-tile allocation plan
(tile input/accumulator/strip/checkpoints/bottom/carry slot/carry state and
staging) with alignment, limits and optional target budget checks; it rejects
non-integer/out-of-range tile or strip inputs and invalid targets without
crashing.  For H128 the compiled arm shared memory (32,768 B at strip_rows
128) and the hypothetical tiled shared memory (e.g. 16,384 B at tile_height
64) are reported separately; all chunk/tile plans are
`offline_planning_only=true` regardless of host guard.
`optimize_chunked_budget` searches deterministic candidate tile sizes to fit
the target and minimize total per-tile bytes times tile count; invalid arm or
target inputs are rejected.  `highres_matrix` validates the target before
planning (zero/negative/non-integer/over-limit targets are rejected),
evaluates high-resolution candidates and explicitly rejects
oversized ones by original guards.  The prototype is offline planning only
for dimensions outside the DIR-17 single-axis host guard (7 tiers around
1024 over `{1023,1024,1025,1031}`); it does not bypass guards and does not
claim current GPU execution for those dims.
It is a budget/state-carry planning prototype, not a numerical tiling proof;
it makes no register-spill, occupancy, bandwidth or overflow inference
(`spill_or_occupancy_inference="none"`,
`no_spill_or_bandwidth_claim=true`).

## Files and limits

| file | role |
| --- | --- |
| `iir17_gpu.py` | offline prepare, strict host derivation, single-axis arm/geometry model, preregistration, per-tier GPU interface, compare/endpoint/stats/records/full-run/peak/headroom helpers, interface; no subprocess/GPU/network entry |
| `iir17_budget.py` | offline high-resolution explicit-buffer budget and tile/chunk optimization prototype |
| `test_iir17.py` | pure offline tests and `_fake_stats` helper |
| `interface.json` | static mirror of `iir17_gpu.py interface` |
| `CPU.md` | CPU dual-axis tiled state-continuation prototype entry (`tile_cpu17.cpp`) |
| `TILED.md` | Python CPU tiled state-continuation prototype entry (`tiled17.py`) |
| `README.md` | this file |

* Synthetic FP32 only; single-axis widths/heights 1023/1024/1025/1031 around
  1024 (7 tiers); full-frame endpoints/tail/seams; S128/H128/P128/P167
  forward/reverse in process order `S128,H128,P128,P167,P167,P128,H128,S128`.
* Tier order/promotion is coordinator-driven and review-enforced; the tools
  recompute by key only and do not perform or enforce promotion.
* Full-card headroom uses `sample.free` minimum only; peaks and heap snapshot
  are separate; no heap budget/size minus PID peak arithmetic; no speculative
  register spill/occupancy/DRAM bandwidth/overflow claims.
* No subprocess, bare GPU run/build/verify CLI, device or network entry exists
  in the tools; coordinator `experiment_gate`/`capture_vk10` owns all dynamic
  work.  `max_storage_buffer_range` is checked by the coordinator.
