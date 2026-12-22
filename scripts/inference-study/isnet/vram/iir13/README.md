# DIR-13 strip-height study and dedicated fstrip array shaders

This directory is the isolated DIR-13 deliverable for the B2/B3 same-column
fusion at strip heights **32, 64, 96, 128 and 167**.  It reuses the DIR-12
host (`iir12/iir12_vulkan.cpp`), the DIR-12 unfused `stream` control, the
DIR-12/11 CPU double-float reference and wire codecs; no old file is copied or
modified.  Authoring is static-only: this task runs no compiler, test, GPU,
network, commit/push or dispatch, and touches no private data or external
evidence.

## Files and reuse

New files (DIR-13 exclusive):

* `../iir13.py` - strip-height scheduling/read-write/allocation/register/
  shared-memory model, dedicated-array shader generator and validation.
* `../test_iir13.py` - static tests: CPU parity and synthetic counterexamples
  across all five heights, capacity/stride faults, model/evidence limits.
* `iir13/README.md` - this interface and limits note.
* `iir13/iir13_vertical_fused.template.comp` - compilable GLSL template
  (default configuration is exact-size **private B=64**); generated per B and
  storage by `iir13.shader_source(B, storage)`.

Reused unchanged:

* `../iir12/iir12_vulkan.cpp` - host (`full|stream|fused`, handshake, timing,
  allocations, stats; rejects `strip_rows > 167`).  For a given B, put the
  generated shader's SPIR-V in an isolated spv directory as
  `iir12_vertical_fused.spv`, together with the three reused
  `iir11_horizontal.spv`, `iir11_vertical_full.spv` and
  `iir11_vertical_stream.spv`; run `fused` with input `strip_rows == B` and
  `stream` with the same input as the unfused control.
* `../iir12.py` / `../iir11.py` - CPU reference, `IIR10IN1` input, raw
  `f32[n]` final output, comparison, allocations and schedule helpers.
* `../iir12/iir12_vertical_fused.comp` - DIR-12 fixed-167 reference shader;
  the DIR-13 template keeps its arithmetic/state/barrier body and changes only
  the dedicated array declaration/access and exact capacity guard.

## Host interface (unchanged iir12 host)

```text
iir12_vulkan <full|stream|fused> --input <in.bin> --output <out.bin> \
             [--spv-dir <dir>] [--stats <stats.json>]
```

* Input wire `IIR10IN1` unchanged; output wire raw little-endian `f32[n]`
  unchanged for `full`, `stream` (S) and `fused` (F).
* Controlled handshake `DIR10_READY`/`G` and `DIR10_DRAINED`/`X` unchanged;
  submit-to-fence timing boundary unchanged.
* `strip_rows == B` must match the generated shader capacity B; B <= 167.
  `stream`: `5*N` commands, `5*N+3` barriers; `fused`: `4*N` commands,
  `4*N+3` barriers; submissions 1; VkBuffer allocation list identical for
  S and F.  `N = ceil(height/B)`.
* The unchanged host's 1,000,000-pixel cap still rejects the target
  7008x4672 case; its numbers are model only.

## Shader generation interface

```python
import iir13
src_private = iir13.shader_source(64, "private")   # float fstrip[64]
src_shared  = iir13.shader_source(64, "shared")    # shared float fstrip_shared[4096]
iir13.write_shader_source("build/B64/private/iir13_vertical_fused_B64_private.comp",
                          64, "private")           # coordinator writes under gate
manifest = iir13.shader_manifest()                  # 5 heights x 2 storages
```

* `shader_source(B, "private")`: exact-size private `float fstrip[B];`,
  access `fstrip[ry]`, macro `IIR13_FSTRIP_ROWS = B`, guard
  `if (rows > kMaxFusedRows) return;`.
* `shader_source(B, "shared")`: global
  `shared float fstrip_shared[64 * B];`, access
  `fstrip_shared[gl_LocalInvocationID.x * B + (ry)]`; each invocation owns a
  disjoint B-row slice, no workgroup barrier and no cross-workgroup sync is
  needed or used.
* Both variants keep the DIR-12 arithmetic, coefficient order,
  checkpoint/carry/bottom state words, inactive-channel path, in-place
  old-accumulator read-before-write order and host inter-command barriers.
* `shader_manifest()` returns source/SPV names, isolated spv-dir hints,
  array/shared byte counts, shared-limit flags and compile command template.
  Compilation is **not** run in this task; the coordinator compiles under the
  experiment gate:

```text
glslangValidator -V --target-env vulkan1.1 -o <isolated-spv-dir>/iir12_vertical_fused.spv <generated-source.comp>
```

* `shared_array_layout(B, stride)` returns the slice index/layout and detects
  synthetic counterexamples: `stride < B` aliases invocation slices,
  `stride > B` goes out of bounds; only `stride == B` is valid.
* `validate_shader_request(B, storage, input_strip_rows=..., shader_capacity=...,
  shared_stride=...)` enforces the dedicated strip-height contract
  `input_strip_rows == B`: rows greater than capacity are rejected as
  `input_strip_rows_exceeds_shader_capacity`, rows smaller than capacity as
  `input_strip_rows_below_shader_capacity` (e.g. B=64 with input 32 is
  rejected for both private and shared storage), and out-of-range input as
  `invalid_input_strip_rows`; capacity not exactly B, invalid storage/height
  and invalid shared stride are also rejected.

## Static study at 37x341 (model only; P = 151,404 B, lines = 111)

Per B23 dispatch: 2 workgroups x 64 = 128 launched invocations, 111 effective
column channels, 17 idle launched slots; one B23 dispatch per strip.
The unchanged full-frame baseline (`full`) is also included in
`height_study()` alongside the unfused `stream` (S) and fused (F) arms:
2 commands, 5 barriers, 1 submission, 9P = 1,362,636 B small (9*P target),
requested total 1,060,032 B small (device 605,712 B + staging 454,320 B).

| B | N | tail rows | S cmd/bar | F cmd/bar | state traffic B | strip_buffer B | private B/inv | private regs/thread (illustrative) | shared B/workgroup | fits Vulkan min 16 KiB | shared 48 KiB occ (illustrative) | conditional private spill 2P B |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: | ---: |
| 32 | 11 | 21 | 55/58 | 44/47 | 134,088 | 14,208 | 128 | 45 (~0.917) | 8,192 | yes | 0.250 | 302,808 |
| 64 | 6 | 21 | 30/33 | 24/27 | 67,488 | 28,416 | 256 | 77 (~0.542) | 16,384 | yes | 0.125 | 302,808 |
| 96 | 4 | 53 | 20/23 | 16/19 | 40,848 | 42,624 | 384 | 109 (~0.375) | 24,576 | no | 0.083 | 302,808 |
| 128 | 3 | 85 | 15/18 | 12/15 | 27,528 | 56,832 | 512 | 141 (~0.292) | 32,768 | no | 0.042 | 302,808 |
| 167 | 3 | 7 | 15/18 | 12/15 | 27,528 | 74,148 | 668 | 180 (~0.208) | 42,752 | no | 0.042 | 302,808 |

* Logical full-plane traffic is B-independent: S 14P = 2,119,656 B, F 12P =
  1,816,848 B (saves 2P = 302,808 B).  State traffic grows with N; smaller B
  saves strip_buffer but adds checkpoint allocation/state traffic.  Requested
  total allocation (device + staging) at 37x341: B=32 801,180 B; B=64 802,068;
  B=96 810,948; B=128 822,492; B=167 839,808 B (staging 454,320 B constant).
* State units: each vertical line carries 6 f32 = 24 B of checkpoint/carry
  state; 2,664 B is the 111-line aggregate per checkpoint/carry slot at
  37x341 (111*24), and 504,576 B is the 21,024-line aggregate at target.
  `height_study()` reports `state_bytes_per_line=24` separately from
  `state_bytes_all_lines=2664` (small) / `504576` (target); state traffic is
  `5*(N-1)*state_bytes_all_lines + 2*bottom_bytes`.
* Effective fstrip bytes per strip: main strips `111*B*4`; tail strips
  (21/21/53/85/7 rows) 9,324 / 9,324 / 23,532 / 37,740 / 3,108 B; total across
  strips is always P = 151,404 B.  Declared per B23 dispatch launched:
  `128*4B` = 16,384 / 32,768 / 49,152 / 65,536 / 85,504 B; effective
  `111*4B` = 14,208 / 28,416 / 42,624 / 56,832 / 74,148 B; idle
  `17*4B` = 2,176 / 4,352 / 6,528 / 8,704 / 11,356 B.
* Target 7008x4672 (model only; lines 21,024, 329 workgroups x 64 = 21,056
  launched, 32 idle): N/tail are 146/32, 73/64, 49/64, 37/64, 28/163 for
  B=32/64/96/128/167; S/F commands are 730/584, 365/292, 245/196, 185/148,
  140/112; state traffic is 365,985,792 / 181,815,552 / 121,266,432 /
  90,991,872 / 68,285,952 B; strip_buffer is 2,691,072 / 5,382,144 /
  8,073,216 / 10,764,288 / 14,044,032 B.
* Register/occupancy numbers are illustrative assumptions only: 255 regs/thread
  limit, ~13 non-array registers/thread overhead, 65,536-register/1,536-thread
  SM.  Exact-B private array lowers declared capacity/registers versus fixed
  167, but dynamic indexing may still spill; array size/capacity does not prove
  register allocation or absence of spill.  At 37x341 each B23 dispatch only
  launches 2 workgroups (128 threads, 111 effective), so single-dispatch
  per-SM occupancy illustration is capped at 128/1536 = 0.083333 even when
  register capacity is higher.
* Shared-array variant moves the array off private/local memory but uses
  `64*4B` shared bytes per workgroup (`required_shared_limit_bytes` =
  8,192/16,384/24,576/32,768/42,752 B for B=32/64/96/128/167).  B=96/128/167
  exceed the Vulkan minimum `maxComputeSharedMemorySize` of 16,384 B and
  require a device query; B=128 fits a 32 KiB limit exactly, while **B=167
  requires 42,752 B so it cannot run under a 32 KiB shared limit**
  (`cannot_run_under_32k_shared_limit=True`, 0 workgroups/SM).  All five fit
  an illustrative 48 KiB limit; only B=32/64 fit 16 KiB.  Illustrative 48 KiB
  SM occupancy is 0.250/0.125/0.083/0.042/0.042.  Shared memory avoids private
  local-memory spill only if the shared allocation succeeds and the compiler
  does not fall back/spill; shared capacity/occupancy/bank behavior is
  unmeasured.
* Private spill 2P (302,808 B small; 785,793,024 B target) is a **conditional**
  device local-memory spill model only for one complete single write and one
  complete single read per effective element through device-backed local
  memory; partial spill, register caching, compiler fallback or reload are not
  2P and require disassembly/profiler.  For shared storage, per-strip
  `spill_write_read_bytes_under_complete_write_read_once` and device
  local-memory spill are 0 under the on-chip shared-allocation assumption;
  the per-strip on-chip shared write+read is 2P shared-memory traffic
  (`shared_memory_write_read_bytes_under_condition`), not device spill, and
  the whole shared group keeps zero device-spill accounting.  Shared
  occupancy/limits remain unmeasured.

## Synthetic counterexamples and preserved contracts

Tests cover all five heights and tail shapes (tail 7/1/5/21/53/85/163 as
applicable), single-strip and multi-strip seams, global first/last rows,
inactive channels, horizontal-then-vertical axis order (`hv` matches
stream/fused; `vh` is a negative control that must differ), fused/split
`two_prod`, forward-then-backward scan order, old-accumulator in-place/alias,
low-word boundary/drop faults (`drop_forward_state_lo`,
`drop_backward_carry_lo`), state reset, short tail row, forward-into-old-acc,
horizontal-instead-of-forward, off-by-one fstrip and fused-FMA mix faults.
Capacity/stride counterexamples reject `strip_rows > B`, capacity != B,
input strip rows below the dedicated capacity (`B=64` with input `32`, both
private and shared storage; rows greater than capacity remain rejected too),
shared `stride < B` alias and `stride > B` OOB, invalid storage/height and
host `strip_rows > 167`.  Schedule validation keeps strict
`cross_workgroup_sync == False` and `in_shader_barriers == 0` fields from
DIR-12.

## Evidence separation and limits

* **Model**: geometry, commands/barriers, logical/state traffic, requested
  allocations, array/shared bytes, illustrative register/shared occupancy and
  conditional spill model (`model_only=True`, `compiled=False`,
  `device_measured=False`, `spill_observed=False`,
  `cannot_infer_spill_from_spirv_or_capacity=True`).
* **Compile**: not executed in this task.  The template default private B=64
  is authored as compilable GLSL; all generated variants await coordinator
  `glslangValidator`/SPIR-V compilation under the gate.  SPIR-V text, array
  capacity or shared bytes cannot prove real spill.
* **Device**: not executed.  Real register allocation/local-memory spill,
  shared capacity/occupancy, DRAM/local/shared traffic, GPU bitwise parity
  and submit-to-fence latency require device measurement/profiler under the
  coordinator's experiment gate.  Without device measurement there is no
  claim of real spill, DRAM bandwidth, global memory peak or device benefit
  (`measured_residency=None`, `spill_known=False`,
  `physical_benefit_proven=False`, `device_verified=False`,
  `device_benefit_claim=False`).  No product default, admission floor, old
  file, private data or external evidence was changed or accessed.
