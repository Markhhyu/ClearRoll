# DIR-21 three-version 512x512 comparison and offline instrumentation

Static synthetic module only.  It reuses the read-only `iir18/`, `iir19/`
and `iir20/` model, reference, shader and host sources and never starts a
process, compiles, loads a Vulkan device, uses the network, or writes outside
this module.  Build/device execution remains the coordinator gate's job.

## Scope and invariants

* Tiers remain exactly `37x341` (primary qualification) and `512x512`
  (comparison); no dimension expansion is implemented.
* `iir18` is the full-frame resident baseline (one submission, 256 MiB cap).
  `iir19` and `iir20` are the two streaming versions with the fixed 4 MiB
  actual/cumulative VRAM budget; `iir19` submits one tile per fence and
  `iir20` uses batched dynamic tiling.
* Original hard protections are checked from the read-only host sources:
  mandatory non-empty independent stats, protected `DIR10_READY`/`G`/
  `DIR10_DRAINED`/`X` handshake, exclusive output/stats creation and path
  protection, `maxMemoryAllocationSize`, the 100 s stream deadline, and the
  streaming 4 MiB cumulative actual allocation cap.
* FP32 seam/tail word-for-word equality is checked across all three versions
  at the primary 37x341 geometry for exact, reset-x and reset-y, together
  with the precise-float/FMA shader tokens and no shared/barrier shortcuts.
* The disconnected negative controls (`reset-x` and `reset-y`) are listed
  separately from normal counterexamples: both must differ from the exact
  full-frame reference and from each other, and must cover the primary seams
  and one-pixel tails.

## `instrument(version, text)`

`instrument(version, text)` accepts version `18`, `19` or `20` (also
`iir18`/`vulkan19`-style aliases) and C++ host source text.  It applies
strict offline source instrumentation: every anchor must occur exactly once,
and an already-instrumented source is rejected.  For versions `19` and `20`
the coordinator composes it **before** the original
`vulkan19.instrument(source)` / `vulkan20.instrument(text)`; every original
instrument anchor remains present exactly once.

Version `20` reuses its measured `map_ms_total_`, `unmap_ms_total_`,
`host_pack_ms_total_` and `host_unpack_ms_total_` members.  Versions `18` and
`19` get strict-anchor host timers/counters for pure fence wait, upload and
readback map/unmap, host packing and unpacking.  Versions `18` and `19`
originally stream doubles at default 6 significant digits; `instrument`
injects `out.precision(std::numeric_limits<double>::max_digits10);` after
`std::ostringstream out;` (version `20` already carries it and is checked for
exactly one occurrence).  Every version is checked against its explicit
prototype identifier (`iir18_tiled_v1`, `iir19_budget_v1`,
`iir20_dynamic_batch_v1`) and its existing startup anchors; version `18`
uses the same seven startup anchors as version `19`.  The injected stats
field is one new top-level object `dir21_breakdown` emitted before the
original `x_tiles` anchor; frozen original field names are not renamed or
removed, so the original validators continue to accept the stats.

`dir21_breakdown` keys:

* counts/bytes: `version`, `submissions`, `fence_waits`, `host_map_calls`,
  `host_unmap_calls`, `host_pack_calls`, `host_pack_bytes`,
  `host_unpack_calls`, `host_unpack_bytes`, `write_transfer_bytes`,
  `read_transfer_bytes`, `total_transfer_bytes`, `device_peak_bytes`,
  `device_local_peak_bytes`, `external_full_frame_bytes`,
  `total_device_plus_external_peak_bytes`, `budget_bytes`;
* timings: `submit_to_wait_ms`, `pure_wait_ms`, `host_map_ms`,
  `host_unmap_ms`, `host_pack_ms`, `host_unpack_ms`, `host_components_ms`,
  `total_cost_ms`, `stream_wall_ms`;
* availability flags: `stream_wall_available`,
  `external_full_frame_measured`.

`host_components_ms` is the sum of the four host map/unmap/pack/unpack
components.  `total_cost_ms` is `submit_to_wait_ms + host_components_ms`.
For `19`/`20`, `stream_wall_available` and
`external_full_frame_measured` are true and the stream wall and external
3P bytes come from the original host stats; for `18` they are false, the
external measured bytes are zero, and `stream_wall_ms` equals
`total_cost_ms`.  The validator uses a 1e-6 ms tolerance for decomposed sum
identities (all instrumented hosts now emit full `max_digits10` doubles) and
strictly rejects `pure_wait_ms > submit_to_wait_ms`, including sub-0.01 ms
inversions.  `host_components_ms` and `total_cost_ms` are component sums
only, not wall-clock claims.

For both streaming versions the pack timer includes the 96-byte coefficient
load on the first batch, while `host_pack_calls`/`host_pack_bytes` count
image tile packing only (no coefficient bytes).  In version `18` the upload
staging map/pack happens before `DIR10_READY`/`G`, and the readback map/unpack
happens after `vkQueueWaitIdle`; its `stream_wall_ms` is therefore only the
decomposed subtotal and `stream_wall_available` is false.  The streaming 3P
external bytes are logical frame/old_acc/plane bytes, not a full-process
host peak.  In `compare_512`, `stream_wall_ms_delta` is `None` whenever
either side has `stream_wall_available` false, and
`total_device_plus_external_peak_bytes_delta` is `None` whenever either side
has `external_full_frame_measured` false (so both are `None` in comparisons
against version `18`).

## Comparison API

* `validate_breakdown(version, stats)` validates the original stats through
  the read-only version validator, then checks the exact `dir21_breakdown`
  schema, types, positive/negative bounds, transfer/peak/budget consistency
  and version-specific host call/byte relationships.
* `model_512()` returns the same-condition 512x512 static model for `18`,
  `19` and `20`: 18 = tile 12x85, 43x7 tiles, 1 submission, 100 commands,
  4 copies, upload `96+2P`, readback `P`, 256 MiB cap; 19 = tile 12x85,
  43x7 tiles, 100 submissions/fences, 400 barriers, 208 copies, 200/200
  map/unmap, 107 pack calls/5P bytes, 100 unpack calls/4P bytes, 4 MiB cap;
  20 = dynamic tile 105x105, 5x5 tiles, 14 submissions/fences, 80 barriers,
  46 copies, 2/2 map/unmap, 25 pack calls/5P bytes, 20 unpack calls/4P
  bytes, 4 MiB cap.  Both streaming versions report 3P external arrays.
* `compare_512(stats_by_version)` requires validated exact-mode 512x512
  stats for all three versions and returns the measured breakdown plus
  pairwise deltas for submissions, waits, host components, total cost,
  transfer bytes and peaks.
* `qualification_checks()` rechecks the 37x341 primary plans, both 4 MiB
  streaming caps, hard protection tokens and FP32 shader tokens.
* `reference_equivalence()` checks bit-for-bit CPU reference equality across
  the three versions at 37x341 by calling `pack_output` separately for each
  version and comparing packed bytes, checks both sides of every seam and
  the tail band, verifies each target reset seam has a positive FP32
  word-difference count on its two sides relative to exact, and checks the
  disconnected reset negative controls.  `reference_seam_checks(...)` exposes
  the per-seam checks; the reset's own before/after band sums are descriptive
  only and do not constrain `ok`.  `packed_bytes_equal(...)` is byte-sensitive,
  so signed zero (`+0.0` versus `-0.0`) is distinguished.  Normal
  counterexamples include a signed-zero pair and a missing-one-seam mutation;
  the disconnected negative controls remain in a separate test method.

## Tests and counterexample separation

`test_iir21.py` is static synthetic only.  It verifies interface parity,
prototype/startup-anchor validation, strict anchors and actual-order
composition preserving all seven original anchors, the 512x512 three-version
model and measured comparison (including `None` deltas against version `18`),
37x341 qualification and both 4 MiB caps, per-version packed-byte reference
 equality, both seam sides/tail band, per-seam reset FP32 word differences,
 shader
hygiene, and keeps normal counterexamples (bad anchors, wrong source, bad
versions, invalid/mismatched breakdowns, sub-0.01 ms wait inversion,
signed-zero and missing-seam reference mutations, wrong geometry, wrong mode)
in separate test methods from the disconnected negative controls.  Package
imports reuse `iir18.iir18`/`iir19.iir19`/`iir20.iir20` namespaces when
already loaded in the same process, and read-only test/model loading saves
and restores `sys.path` so no global path pollution remains.  No dynamic
build, execution, network, device, dispatch, adjacent/private material access
or commit is performed here.
