# DIR-24 V24 IIR band-fused checkpoint streaming prototype

Self-contained static module.  Copy `iir24/` to
`scripts/inference-study/isnet/vram/iir24`.  The module is synthetic/static
only: it does not start processes, compile shaders or the host, load Vulkan
devices, use the network or write files.  Build and device execution are
separate reproducible steps using the commands below.

## Scope and invariants

- Tiers: 37x341 qualification, 512x512, 1024x1024, 2048x2048 and the
  non-divisible 1021x1031 tier.
- Cumulative actual Vulkan allocations across all device and staging blocks
  stay within the 4 MiB budget with a 256 KiB safety margin: the host rejects
  requested plans above 3,932,160 bytes and rejects any single actual
  allocation or cumulative actual allocation above 4,194,304 bytes.  External
  CPU host arrays (`frame`, `old_acc`, plus `checkpoints` for host store) and
  the sampled process peak are reported separately.
- Host and device checkpoint placements use the same common maximum chunk
  rows and schedule whenever device checkpoints fit; only at 2048x2048, where
  device checkpoints cannot fit, does the host use its independent maximum.
  37x341 is a single-chunk (K=1) qualification negative control.
- All descriptor bindings are scalar with `descriptorCount = 1`; no
  descriptor array or dynamic-indexing device feature is required or enabled.
- Full-frame 18, V20 baseline and V24 candidate are compared on the same
  width/height/strip_rows/mode/flags/active/fused_fma/output condition.
- Verbatim FP32 reference equality, seam/tail checks, and disconnected
  horizontal/vertical reset controls are kept separate from normal runs.
  Normal paired forward/reverse-order repeats are separate from the
  disconnected negative controls.
- Transfer, unpack, sync, drain, full-process and correctness are reported
  separately.  A per-pair full-process reduction of at least 5% is required
  before a candidate is recorded; measurement noise is judged separately and
  this module only models and never claims the candidate.

## Design

V20 is the baseline (4 MiB cumulative cap, 9P host transfer, 4P CPU unpack,
14 submissions at 512x512).  V24 keeps the same tile/seam planner as V20
(anchors 12x85 at 37x341 and 105x105 at 512x512; V20 budget-maximized square
tiles for 1024x1024=52, 2048x2048=25, 1021x1031=51) and uses row-chunk
checkpoint streaming:

- Let `P = width*height*12`, `VC = width*72`, `w12 = width*12`,
  `limit = 3,932,160`, `C = R*w12`, `K = ceil(height/R)`.
- Common chunk rows `R` are the largest rows in `1..height` for which BOTH
  placements fit:
  - device placement: `4C + max(16,(K-1)*VC) + VC + 192 <= limit`;
  - host placement: `4C + 3*VC + 192 <= limit`.
  Both `device` and `host` variants use this common `R`, `K`, chunks, tile
  plan and schedule.  If no `R` satisfies both (2048x2048), `auto`/`host`
  use the largest host-only feasible `R`; `device` rejects that tier.
- Device/staging blocks (requested bytes):
  - device store: `coeffs 96`, `band_acc 2C`, `checkpoints
    max(16,(K-1)VC)`, `vcarry_backward VC`, `staging_upload 2C`,
    `staging_coeffs 96`.
  - host store: `coeffs 96`, `band_acc 2C`, `fwd_state VC`,
    `vcarry_backward VC`, `staging_upload 2C`, `staging_ckpt VC`,
    `staging_coeffs 96`.
- `band_acc` packs the band section and old-acc section contiguously per
  chunk; the shader receives `band_offset = rows*width*3` floats.  The
  `staging_upload` block holds frame and old-acc chunks contiguously so one
  copy uploads both, and it is reused for final readback.
- Phase A (top-down chunks): upload frame chunk -> fused horizontal
  forward+backward pass (one compute launch per chunk, internal x-tile reset
  seams) -> vertical forward checkpoint pass (writes end-of-chunk
  double-float state to GPU checkpoints or `fwd_state`; host store copies
  the state out per chunk).
- Phase B (bottom-up chunks): pack frame+old-acc -> upload -> fused
  horizontal recompute -> fused vertical forward recompute + backward +
  old-acc mix (GPU-resident checkpoints/`fwd_state` and backward carry) ->
  readback -> host unpack final chunk in place into `old_acc`.
- `reset_y` is handled inside the vertical shader by restarting forward at
  y-band boundaries and backward at band-end rows, including boundaries
  inside or across chunk boundaries; chunk checkpoints preserve exact state
  for arbitrary chunk cuts.
- `auto` (default) prefers GPU-resident device checkpoints and falls back to
  host checkpoints only when device checkpoints cannot fit the cumulative
  4 MiB budget (2048x2048).  `device` and `host` force a store for
  single-variable isolation.
- Checkpoints and backward carry are device-resident when the budget allows;
  old_acc is updated in place; staging is persistently mapped and reused
  across chunks; no frame-resident blocks are allocated because they cannot
  fit the cumulative 4 MiB budget at 512x512 or larger.

## Compile and call interface

```
glslangValidator -V --target-env vulkan1.1 -o <spv-dir>/iir24_horizontal.spv iir24_horizontal.comp
glslangValidator -V --target-env vulkan1.1 -o <spv-dir>/iir24_vertical.spv iir24_vertical.comp
g++ -std=c++20 -O2 -I <Vulkan-Headers/include> iir24_vulkan.cpp -o iir24_vulkan.exe
```

No Vulkan import library is linked; the host loads `vulkan-1.dll` dynamically
with `LoadLibraryA`.  Call interface:

```
iir24_vulkan <exact|reset-x|reset-y> --input <in.bin> --output <out.bin> \
  [--spv-dir <dir>] --stats <stats.json> [--variant auto|device|host] \
  [--repeat 1..8]
```

Protected protocol sequence: `DIR10_READY`, `G`, `DIR10_DRAINED`, `X`.
Input format is `IIR10IN1`; output is raw FP32 little-endian.  `--stats` is
required, non-empty and independent of `--output`.  `interface.json` lists
the API, modes, variants, tiers and stats contract.

`--repeat N` (1..8, default 1) is verification-only: it runs the same fixed
workload N times in one process, restoring the input accumulator before each
repeat and uploading the coefficients each repeat.  All repeat counters are
checked against the plan per repeat; top-level counters are the N-repeat
totals and `repeat_verification.repeats[]` carries per-repeat timings and
counters.  Repeat 0 output is kept in a host reference array and each later
repeat is compared word-for-word; `repeat_verification.repeat_identical`
must be true and `repeat_mismatch_words_total` must be 0.  The restore and
reference arrays are host verification arrays allocated only when N > 1 and
reported separately from the cumulative 4 MiB device budget and
`external_arrays_bytes`.

`timing_breakdown` reports Phase A and Phase B host wall windows
(`phase_a_wall_ms`, `phase_b_wall_ms`) that include host pack, upload
copies, barriers, dispatches, fence wait, readback and host unpack; they
are explicitly not pure compute times.  It also reports transfer/unpack
(payload bytes, copies, map/unmap/pack/unpack ms), sync (submit-to-wait
elapsed, pure fence wait, submissions/barriers), drain, the coordinator's
fixed 6 s + 1.45 s guard windows and whole-process time (measured
externally) separately.  V18/V20 have no recompute phase and no separate
queue-idle drain; the original per-pair 5% full-process screening is
reported separately and is not claimed by the host.

## Static plan table (requested bytes, model only)

| tier | store | tile | tiles | R | K | C | checkpoints | device+staging | external arrays | upload | readback | transfer | copies | cmds | subs | barriers | pack calls | unpack calls |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 37x341 | device | 12x85 | 4x5 | 341 | 1 | 151,404 | 16 alloc / 0 states | 608,488 | 302,808 | 454,308 | 151,404 | 605,712 | 4 | 4 | 2 | 8 | 3 | 1 |
| 37x341 | host | 12x85 | 4x5 | 341 | 1 | 151,404 | 0 host | 613,800 | 302,808 | 454,308 | 151,404 | 605,712 | 4 | 4 | 2 | 8 | 3 | 1 |
| 512x512 | device (auto) | 105x105 | 5x5 | 153 | 4 | 940,032 | 110,592 device | 3,907,776 | 6,291,456 | 9,437,280 | 3,145,728 | 12,583,008 | 13 | 16 | 8 | 32 | 12 | 4 |
| 512x512 | host | 105x105 | 5x5 | 153 | 4 | 940,032 | 110,592 host | 3,870,912 | 6,402,048 | 9,547,872 | 3,256,320 | 12,804,192 | 19 | 16 | 8 | 38 | 15 | 7 |
| 1024x1024 | device (auto) | 52x52 | 20x20 | 45 | 23 | 552,960 | 1,622,016 device | 3,907,776 | 25,165,824 | 37,748,832 | 12,582,912 | 50,331,744 | 70 | 92 | 46 | 184 | 69 | 23 |
| 1024x1024 | host | 52x52 | 20x20 | 45 | 23 | 552,960 | 1,622,016 host | 2,433,216 | 26,787,840 | 39,370,848 | 14,204,928 | 53,575,776 | 114 | 92 | 46 | 228 | 91 | 45 |
| 2048x2048 | host (auto) | 25x25 | 82x82 | 35 | 59 | 860,160 | 8,552,448 host | 3,883,200 | 109,215,744 | 159,547,488 | 58,884,096 | 218,431,584 | 294 | 236 | 118 | 588 | 235 | 117 |
| 1021x1031 | device (auto) | 51x51 | 21x21 | 47 | 22 | 575,844 | 1,543,752 device | 3,920,832 | 25,263,624 | 37,895,532 | 12,631,812 | 50,527,344 | 67 | 88 | 44 | 176 | 66 | 22 |
| 1021x1031 | host | 51x51 | 21x21 | 47 | 22 | 575,844 | 1,543,752 host | 2,524,104 | 26,807,376 | 39,439,284 | 14,175,564 | 53,614,848 | 109 | 88 | 44 | 218 | 87 | 43 |

`device` 2048x2048 is infeasible under the cumulative 4 MiB budget, so
`auto` resolves to `host` there.  Every requested total is at most
3,932,160 bytes, leaving at least the 256 KiB safety margin below 4 MiB.
External arrays are `frame` + `old_acc` (2P) for device store and
`frame` + `old_acc` + `checkpoints` for host store; `write_final_output`
serialization (P bytes), input temporaries, driver overhead and other process
memory are excluded and reported separately.

## 512x512 full-frame / V20 / V24 comparison (static model, exact mode)

| metric | full-frame 18 | V20 baseline | V24 device (auto) | V24 host |
| --- | --- | --- | --- | --- |
| transfer bytes | 9,437,280 (96+3P) | 28,311,648 (96+9P) | 12,583,008 (96+4P) | 12,804,192 |
| host unpack calls / bytes | 1 / P | 20 / 4P | 4 / P | 7 / P+CK |
| host pack calls / bytes | 1 / P | 25 / 5P | 12 / 3P | 15 / 3P+CK |
| submissions / fence waits | 1 / 1 | 14 / 14 | 8 / 8 | 8 / 8 |
| commands | 100 | 20 | 16 | 16 |
| barriers | 103 | 80 | 32 | 38 |
| copies | 4 (not reported) | 46 | 13 | 19 |
| device-only requested bytes | 9,474,144 | 1,327,200 | 2,027,616 | 1,953,888 |
| device+staging requested bytes | 18,911,424 | 3,907,776 | 3,907,776 | 3,870,912 |
| external arrays bytes | 0 (full-frame not reported) | 9,437,184 (3P) | 6,291,456 (2P) | 6,402,048 (2P+CK) |

V24 transfer at 512x512 is 4P (2.25x below V20's 9P), which is the minimum
for checkpoint/recompute streaming under the cumulative 4 MiB cap: frame
must be read once in Phase A and re-read for horizontal recompute in Phase B
because the P-byte frame/plane cannot stay device-resident alongside the
chunk and staging blocks.  Against V20, V24 cuts copy round trips 3.54x
(46 -> 13), CPU unpack bytes 4x and unpack calls 5x (20 -> 4), barriers 2.5x,
submissions 1.75x and external host arrays 1.5x, while total device+staging
requested bytes stay at the same 3,907,776 cumulative level; V24 shifts more
of that budget to device-resident buffers (device-only 2,027,616 vs V20
1,327,200) and keeps checkpoints/backward carry GPU-resident.  The 37x341
qualification tier: V24 device transfer 605,712 vs V20 1,362,732 (2.25x),
copies 4 vs 42 (10.5x), unpack calls 1 vs 18 (18x), unpack bytes P vs 4P
(4x), submissions 2 vs 12 (6x), commands 4 vs 18 (4.5x), barriers 8 vs 72
(9x), external arrays 302,808 (2P) vs 454,212 (3P); V24 device+staging
requested is 608,488 vs V20 319,368 because V24 uses more of the same
cumulative 4 MiB budget for its band/checkpoint buffers.

## Single-variable isolation (512x512, common chunk plan R=153, K=4)

Only `checkpoint_store` changes (device vs host); geometry, tile plan, chunk
rows/count, shader algorithms and modes are identical:

| delta (device - host) | value |
| --- | --- |
| device+staging requested bytes | +36,864 |
| external arrays bytes | -110,592 |
| total transfer bytes | -221,184 |
| copies | -6 |
| barriers | -6 |
| host pack calls / unpack calls | -3 / -3 |
| map calls | -1 |

The device store keeps checkpoints GPU-resident; the host store moves them
to an external host array and adds checkpoint readback/upload copies and
pack/unpack calls.  At 2048x2048 device checkpoints are infeasible, so the
isolation reports `device_feasible: false` and `auto` uses host store.

## Correctness and counterexamples (CPU references, static synthetic)

- `reference_equivalence()` checks 37x341 exact/reset-x/reset-y bit-for-bit
  against `iir18` and `iir20` references, both full bytes and seam/tail
  words; seam/tail checks cover both sides of every seam and the tail bands.
- Disconnected controls `reset-x` and `reset-y` differ from exact and from
  each other; they are reported separately from normal runs.
- Normal paired forward/reverse-order repeats are recorded separately from
  the disconnected arms.  `balanced_repeat_plan()` gives the palindrome
  `exact, reset-x, reset-y, reset-y, reset-x, exact` and normal arm indices
  [0, 5]; classification keeps normal and disconnected arms separate.
- Non-divisible checks use 53 by 71 against `iir11.run_full_output` and also
  cover the 1021x1031 tier plan (21x21 tiles, x_tail 1, y_tail 11, 22
  chunks device).
- Common-chunking counterexample: at 512x512/1024x1024/1021x1031 the
  host-only maximum rows are 155/75/75, which fit the host-only budget but
  exceed the common device+host budget; the common maxima are 153/45/47.
  `common_chunking_counterexample()` and the tests reject host-only plans
  when device checkpoints fit.  At 2048x2048 device is infeasible and host
  uses its independent maximum 35.  At 37x341 both placements use the single
  chunk R=341, K=1 (negative control only).
- Host stats only check output finiteness (`verification_surface: none`);
  bitwise FP32 reference comparison and seam/tail/disconnected checks are
  performed offline and are separate from timing and resource metrics.

## Report sections and candidate policy

`report_sections_model()` and host stats keep `transfer`, `unpack`, `sync`,
`drain`, `full_process`, `correctness` and `candidate_policy` separate.
Host stats report measured allocations, copy payload bytes, sync counts,
map/unmap and pack/unpack counts and actual milliseconds, submit-to-wait
elapsed, stream wall, pure fence-wait time, queue-idle drain, heap snapshot
and caps.  `full_process` is explicitly not measured in the host: only
`stream_wall_ms + drain_ms` is reported as a subtotal and full process time
is measured externally.  A candidate requires at least 5% full-process
reduction per pair; measurement noise is judged separately; this module does
not claim the candidate.

## Limits

- No dynamic build, compile, test, device or full-process measurement is run
  by the static module; the build/call commands above and the host CLI are
  the reproducible experiment entry points.
- At 2048x2048, GPU-resident checkpoints do not fit the cumulative 4 MiB
  budget; `auto` uses host checkpoints (external array) and adds checkpoint
  host traffic and pack/unpack calls.  The `device` variant rejects that
  tier.
- Transfer bytes at 512x512 are 4P rather than 3P because cumulative 4 MiB
  cannot hold a resident frame/plane; copy round trips improve 3.54x and CPU
  unpack 4-5x, while transfer bytes improve 2.25x.
- Heap occupancy is a post-drain snapshot, not a heap peak.  External arrays and
  sampled process peak are reported separately from the 4 MiB device budget.

## DIR-25 verification additions (algorithm unchanged)

`batch_plan()` and `repeat_verification_plan()` describe the new whole batch:
37x341 (single-chunk qualification negative control), 512x512 (K=4),
1024x1024 (K=23 true multi-chunk), 2048x2048 (V20 and V24 host checkpoint
only; device checkpoints infeasible), and 1021x1031 (K=22).  Qualification
(exact/reset-x/reset-y) is kept separate from balanced normal runs and from
same-process fixed-workload repeats; the balanced order is arms followed by
its reverse and includes forward/reverse A/A pairs per V24 arm.  The
original per-pair 5% full-process screening is reported separately.
`validate_measured_stats()` accepts repeat counts 1..8, enforces the
cumulative actual allocation cap of 4,194,304 B, and checks the separated
timing breakdown and repeat determinism fields.
