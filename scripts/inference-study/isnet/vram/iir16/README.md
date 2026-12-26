# DIR-16 · 1024/2048/1031 square FP32 IIR offline tool (iir16)

Version: tree `9facbd7` (original run tree).  Scope: synthetic FP32 squares
only.  This directory does not modify product, old files, old evidence or
`test_oracle14.py`; authoring is static-only and runs no dynamic command.
All dynamic work (compilation, offline tests, generation, GPU, timing) is
executed by the coordinator under `experiment_gate.py` with the original
double locks, per-tier `D16-*` independent release, stop-on-first-error, no
mixing/backfill, and adjacent `dir-16` outputs.

## Pre-registered tiers and qualified 512 reuse

Pre-registered tier order (metadata; coordinator drives, independent review
enforces):

1. `1024x1024`
2. `2048x2048`
3. `1031x1031` (supplementary non-divisible tier)

The coordinator drives this tier order and independent review enforces
promotion after each complete 12-process tier; `iir16_gpu.py` only records
preregistration metadata and recomputes by key, and does **not** perform or
enforce promotion (`tool_promotion_role=none`).  Each tier has 6 arms x
forward/reverse independent processes with bitwise finite exact,
endpoints/tail/seams, stats/caps, explicit allocations, dedicated peak,
shared peak, sample.free full-card headroom and fence/drain total-cost
checks; no skipping, mixing, backfill or promotion on partial/failed data.
The already-qualified `512x512` from DIR-15 (`vk512-2` in `dir15.json`,
12/12 exact) is reused as the prerequisite and is **not rerun** in DIR-16.

`1031x1031` is supplementary and non-divisible: 1031 is not divisible by
96/128/167, and `3*1031 = 3093` is not divisible by 64.  Its strip counts/
tails are B96: 11/71, B128: 9/7, B167: 7/29; workgroups = 49, launched =
3136, idle launched lanes = 43 (vertical/full and horizontal tail idle:
P167 tail horizontal idle = 41, other arms = 43).  All tails are non-empty.

## Files and reuse (no big copies)

| file | role |
| --- | --- |
| `iir16_gpu.py` | offline `prepare`, pure `build_commands`/`generation_commands`, preregistration metadata, geometry/schedule/allocation model, strict streaming compare, endpoint/tail/seam report, stats/caps/shared-memory/peak/heap-snapshot/sample.free/fence analysis, `interface`; no subprocess, no bare run/build/verify CLI, no device entry |
| `test_iir16.py` | pure offline tests and `_fake_stats` review helper |
| `interface.json` | static mirror of `iir16_gpu.py interface` |
| `README.md` | this file |

Reuse rules:

* `iir16_gpu.py` imports the existing `iir15/iir15_gpu.py` and reuses its
  arm/order/pair constants, wire header, strict `streaming_compare`,
  endpoint/tail/seam report, caps checks and fence field semantics.  It does
  not copy `iir15_gpu.py` or `iir15_ref.cpp`.
* `iir16_ref.cpp` is not created; `build_commands` compiles the existing
  `iir15/iir15_ref.cpp` to `<OUT>/bin/iir16_ref.exe`.  Its `gen`/`ref`
  subcommands support 1024/2048/1031 and the DIR-14 37x341 qualification
  wire; there is no C++ `compare` (strict Python `streaming_compare` is
  compatible with iir15).
* The host is generated at prepare time as `<OUT>/host/iir16_vulkan.cpp`:
  `derive_host_source` reuses `iir15_gpu.derive_host_source` (strict anchors
  on `iir12/iir12_vulkan.cpp`) and then strict-anchors the square guard to
  allow `512/1024/2048/1031` squares with `kMaxPixels=4194304ULL`.  No full
  old-host copy is kept in `iir16/`.  Wire, `DIR10_READY/G/DIR10_DRAINED/X`
  handshake, shaders, barriers and stats are unchanged.
* Shader sources are the existing `iir11`/`iir13` contracts; caps source is
  the existing `iir14/iir14_caps.cpp`.

## Arms, order and pairs

Arms (S = unfused stream, P = fused private, H = fused shared):
`S128` (stream, B=128), `P128` (fused private, B=128), `H128` (fused shared,
B=128, 32,768 B/workgroup), `P167` (fused private, B=167), `H96` (fused
shared, B=96, 24,576 B/workgroup), `P96` (fused private, B=96).
Forward order is `S128, P128, H128, P167, H96, P96`; reverse is reversed;
each arm is an independent host process.  Same-strip-height pairs:
`P128-S128`, `H128-P128` (B=128), `H96-P96` (B=96); strip-height controls:
`P167-P128`, `P96-P128`.

Per-tier geometry (lines = 3W, workgroups = ceil(lines/64), launched =
64 x workgroups, idle = launched - lines):

| W | lines | wg | launch | idle | S cmd/bar | fused B128 cmd/bar | fused B167 cmd/bar | fused B96 cmd/bar | B128 N/tail | B167 N/tail | B96 N/tail |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1024 | 3072 | 48 | 3072 | 0 | 40/43 | 32/35 | 28/31 | 44/47 | 8/128 | 7/22 | 11/64 |
| 2048 | 6144 | 96 | 6144 | 0 | 80/83 | 64/67 | 52/55 | 88/91 | 16/128 | 13/44 | 22/32 |
| 1031 | 3093 | 49 | 3136 | 43 | 45/48 | 36/39 | 28/31 | 44/47 | 9/7 | 7/29 | 11/71 |

(`512x512` reuse metadata: lines 1536, wg 24, launch 1536, idle 0; B128
4/128, B167 4/11, B96 6/32.)

Each arm manifest records geometry, `commands`/`barriers`/`submissions`,
barrier breakdown (`upload_to_compute=1`, `inter_command=commands`,
`compute_to_transfer=1`, `transfer_to_host=1`), full memory barrier between
every dispatch, in-shader barriers 0, cross-workgroup sync false, explicit
allocation model (9 VkBuffer roles with requested device/local/staging/
scratch totals and align16 staging sizes), endpoint/tail/seam counts,
workgroup size 64 and horizontal strip-max/full/vertical dispatch group
bounds, shared bytes/headroom, and host limits (`max_dim=2048`,
`max_pixels=4,194,304`, `max_input_file_bytes=128 MiB`,
`max_allocation_bytes=max_total_requested_bytes=256 MiB`,
`max_fused_rows=167`, `max_shared=49,152 B`).

For 1031x1031 the align16 allocation model is explicit (not rounded to
power-of-two squares): `p_bytes=12,755,532`, staging upload
`25,511,168 B`, readback `12,755,536 B`; P167 total requested
`66,375,984 B`.  For 2048x2048 P167 total requested is `257,704,128 B`.

## Memory/headroom and no-spill rule

* **Explicit allocations**: `explicit_allocations(arm, stats=None)` returns
  the 9-role model entries/totals and, when stats are supplied, measured
  allocation totals.
* **Dedicated peak**: `recompute_peak_deltas(records, pairs=None)` recomputes
  per-size/order dedicated process peak differences (MiB) from
  `sample.peak` and host allocation peak deltas; it also returns per-record
  dedicated/host peaks.
* **Shared headroom**: `shared_memory_headroom(arm, caps=None)` and
  `recompute_shared_headroom(arms, caps)` compute real caps
  `max_compute_shared_memory_size - required_shared_bytes` (H128 = 16,384 B
  headroom, H96 = 24,576 B, P/S = 49,152 B on a 49,152 B caps device).
* **Full-card headroom**: only the minimum capture `sample.free` value.
  `recompute_card_headroom(records)` and `recompute_memory_samples(records)`
  report `full_card_headroom_mib/bytes` (equal to `sample.free` MiB/bytes)
  and per-tier minimums; no budget or card-capacity minus PID-peak value is
  computed or used as full-card headroom or promotion.
* **Peaks vs heap snapshot (separate)**: dedicated peak (`sample.peak`),
  process shared peak (`sample.shared`) and `sample.free` are reported
  separately.  `heap_budget_snapshot_from_stats(stats)` (legacy alias
  `full_card_headroom_from_stats`) reports device-local heap
  size/budget/usage snapshot and `snapshot_budget_minus_usage_bytes` /
  `snapshot_size_minus_usage_bytes` as snapshot occupancy only, not
  full-card headroom and never qualification/promotion input.
  `heap_usage_bytes` is a post-drain/readback `VK_EXT_memory_budget`
  snapshot, not a peak; `sample.shared` is process shared GPU memory,
  distinct from per-workgroup shared memory.  Snapshot occupancy and
  runtime protection are stated separately.
* **No speculative spill/overflow**: no field claims register spilling,
  occupancy, DRAM bandwidth or overflow; analysis values carry
  `no_spill_or_bandwidth_claim=true` and `spill_or_occupancy_inference="none"`.

## Fence/drain total cost

`recompute_fence_drain_cost(records)` reuses the iir15 G15-3 contract:
`0 < submit_to_fence_ms <= g_to_drained_ms <= total_elapsed_ms`,
and when `drained_to_exit_ms` is supplied it requires
`g_to_drained_ms + drained_to_exit_ms <= total_elapsed_ms` (for example
10 ms G->D + 11 ms D->exit > 20 ms total is rejected),
`g_to_drained_minus_submit_ms = g_to_drained_ms - submit_to_fence_ms` (it
includes pre-submit G/queue-submit overhead plus post-fence readback/
validation/drain/ack, **not** pure post-fence drain),
`outside_g_to_drained_ms = total_elapsed_ms - g_to_drained_ms`,
`fence_drain_total_ms = g_to_drained_total_ms = g_to_drained_ms`, optional
`fence_drain_exit_total_ms`, `field_meanings`, and per-tier totals.  Both
recompute functions require non-empty, finite, unique, correctly labelled
records with exactly 12 entries per size tier (6 arms x forward/reverse);
empty, incomplete, duplicate, wrong-label and non-finite inputs are
  rejected.  `max_storage_buffer_range` is checked by the coordinator, not
  this tool.

## Efficient exact CPU full_hv reference

The reused `iir15/iir15_ref.cpp` is compiled by the coordinator (WinLibs
static, `-O2 -ffp-contract=off -fno-fast-math`) and run under the gate:

* `gen --width W --height H --out-dir DIR --wire-header HEADER.bin
  --strip-rows-list 96,128,167 --seed 2026 [--stats stats.json]` writes
  `input_b96.bin`, `input_b128.bin`, `input_b167.bin` (IIR10IN1, FP32, mixed
  seed 2026, same payload; only header strip_rows changes) and exact CPU
  `full_hv` `expected.bin`.
* `ref --input IN.bin --output OUT.bin [--stats stats.json]` recomputes the
  exact CPU reference from any IIR10IN1 wire, including DIR-14 37x341
  qualification and 1031x1031.

`wire_header.bin` is the 136-byte IIR10IN1 header template with locked
default flags/weights/coefficients; width/height/strip_rows are filled by
`gen`.  `streaming_compare(actual, expected)` is strict: it rejects empty
files, non-word-multiple sizes, size mismatches, short/incomplete reads,
word mismatches and non-finite binary32 words in either file (identical
NaN/Inf cannot pass); finite signed zeros/subnormals are allowed.

## Commands (working directory: `scripts/inference-study/isnet/vram`)

```powershell
# 1. Offline prepare: writes wire_header.bin, manifest.json, preregistration,
#    shader sources/spv dirs, generated host/iir16_vulkan.cpp; no big arrays.
python -B iir16/iir16_gpu.py prepare --out <OUT>

# 2. Pure compile command list (no subprocess in the tool).
python -B -c "import sys; sys.path.insert(0, 'iir16'); import iir16_gpu as g, json; print(json.dumps(g.build_commands('<OUT>/manifest.json', '<VULKAN_INCLUDE>', glslang='glslangValidator', gxx='g++'), indent=2))"

# 3. Pure per-tier generation commands (reused iir15_ref gen; 1024/2048/1031).
python -B -c "import sys; sys.path.insert(0, 'iir16'); import iir16_gpu as g, json; print(json.dumps(g.generation_commands('<OUT>/manifest.json'), indent=2))"

# 4. Coordinator runs compiles/generation/capture_vk10 under experiment_gate
#    with DIR-10 guard/double locks, tier order 1024 -> 2048 -> 1031, 12
#    independent processes per tier (forward/reverse), outputs adjacent dir-16.
#    capture_vk10 stages the compiled host as non-symlink probe.exe in the
#    isolated run folder.

# 5. Pure offline tests:
python -B -m unittest iir16.test_iir16

# 6. Static interface:
python -B iir16/iir16_gpu.py interface
```

`build_commands` returns 69 commands for the 3 new tiers: host/ref/caps
static-WinLibs g++ commands plus per-tier isolated SPIR-V compiles (stream
2 reused shaders; fused 3 reused + generated fused shader).
`generation_commands` returns 3 `gen` commands (1024/2048/1031).
`interface`/`manifest` include preregistration, tier prerequisites, 512
reuse, arm/stats/manifest/gen/compare compatibility and analysis contract.

## Limits

* Static authoring only; no dynamic command, compiler, test, GPU, network,
  private evidence, product edit, old-file edit, dispatch or commit was
  performed in this task.
* No subprocess, bare run/build/verify CLI or device entry exists in
  `iir16_gpu.py`; coordinator gate/capture_vk10 owns all dynamic work.
* Synthetic FP32 squares only; 512x512 is reused from DIR-15 qualification,
  not rerun; 1024/2048/1031 are pre-registered in strict order.
* Tier order is driven by the coordinator and promotion is enforced by
  independent review; `iir16_gpu.py` recomputes by key only and does not
  perform or enforce promotion.
* Full-card headroom uses the minimum `sample.free` only; dedicated/shared
  peaks and the heap-budget snapshot are separate.  No heap budget/size
  minus PID peak value is used as full-card headroom or promotion input.
* `max_storage_buffer_range` is checked by the coordinator, not this tool.
* No claim of register spill, shared occupancy, DRAM bandwidth, global
  memory peak or device benefit; no speculative overflow/spill inference.
