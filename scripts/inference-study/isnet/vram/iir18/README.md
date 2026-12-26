# DIR-18 synthetic IIR Vulkan dual-axis tiled prototype

## Files

* `iir18_vulkan.cpp` - protected host derived from the DIR-12 host protocol
  and ABI: dynamic Vulkan loading (`vulkan-1.dll` / `libvulkan.so.1`), no
  Vulkan import library, IIR10IN1 input, raw little-endian FP32 final output,
  strict `DIR10_READY` / `G` / `DIR10_DRAINED` / `X` pipe handshake, one
  `vkQueueSubmit` with one fence wait, and DIR-12-style stats, allocations,
  heaps and submit-to-fence timing.
* `iir18_horizontal_tile.comp` - horizontal x-tiled pass with forward and
  backward cross-tile state carries and `reset_x` negative-control restarts.
* `iir18_vertical_tile.comp` - vertical y-tiled pass with forward and backward
  cross-tile state carries, in-place plane reuse, in-place old-accumulator mix
  and `reset_y` negative-control restarts.
* `iir18.py` - independent CPU full-frame reference helpers, tile geometry,
  allocations, logical traffic, transfer/sync/peak models and measured-stats
  validator.  It also provides CPU local-restart references
  `reference_reset_x()` / `reference_reset_y()` / `reference_mode()` built
  from the original `iir11` column pass; `test_iir18.py` checks that the two
  negative controls differ from `exact` and from each other and hit every
  target-axis seam.
* `test_iir18.py` - static boundary, budget, stats-mutation, interface and
  source-protocol tests (no subprocess, compiler, GPU or network entry).
* `interface.json` - static mirror of `iir18.interface_list()`.

## Protected CLI and handshake

```text
iir18_vulkan <exact|reset-x|reset-y> --input <in.bin> --output <out.bin> \
             [--spv-dir <dir>] --stats <stats.json>
```

One invocation runs one mode.  `exact` is the only full-frame
reference-equality mode; `reset-x` and `reset-y` are deliberate tile-local
restart negative controls that must match their own CPU local-restart
references bit-for-bit (`reference_reset_x()` / `reference_reset_y()`) and
are expected to differ from `exact`.  There is no bare
execution entry, no mode aliasing to full/stream/fused, no handshake bypass
flag, and controlled mode fails on non-Windows or when stdin is not a pipe.
On Windows the stdin-pipe precheck runs before the Vulkan loader/device
initialization.  Output and stats files are created exclusively with
`CREATE_NEW` / `O_CREAT|O_EXCL`; existing files, input aliases and
output/stats aliases are rejected before GPU work, and every write is
checked, flushed and closed before success.  Stats omits host-path and
device-name metadata fields.
`--stats` is mandatory and must be a non-empty independent path: a missing
or empty `--stats` fails during argument parsing before input/GPU work, and
the stats path may not alias input/output or an existing file.  Stats write
success is checked through the exclusive write/flush/close path; missing or
empty stats is a rejection counterexample, not a silent no-op.
The host prints `DIR10_READY`, waits for byte `G`, submits exactly one command
buffer and waits on its fence (30 s timeout), downloads only the final raw
output, prints `DIR10_DRAINED`, waits for byte `X`, and exits.  Handshake
waits, CPU map/finite checks/file writes and queue-idle drain are outside the
submit-to-fence timer.  This is compatible with the `capture_vk10` protected
runner shape (`exe mode --input ... --output ... --spv-dir ... --stats ...`)
and its single-submission/fence protocol.

## Geometry, input ABI and limits

* Input wire is unchanged `IIR10IN1`: 136-byte header, `frame` and `old_acc`
  raw little-endian FP32 arrays of `3 * width * height` words.  `flags` must
  be exactly 15 (fused FMA and all three channels active); weights, 24
  coefficient words, `frame` and `old_acc` must all be finite.
  The DIR-18 input may be derived from the locked 167-row mixed-2026 CPU
  input by changing only header `strip_rows` at byte offset 20 from 167 to 85;
  all other header bytes and frame/old_acc arrays remain unchanged.
* Horizontal tile width is fixed at 12 and vertical tile height is fixed at
  85; the input header `strip_rows` must equal 85 for both tiers.
* Primary geometry: `37x341`, `tile_x=12`, `tile_y=85` gives
  `x_tiles=4` (`12,12,12,1`, tail 1, seams `12,24,36`) and `y_tiles=5`
  (`85,85,85,85,1`, tail 1, seams `85,170,255,340`).  Both axes are
  non-divisible with tail 1.
* Capability tiers are exactly the two DIR-18 tiers: `37x341` (primary) and
  `512x512` (capability ceiling), both with `tile_x=12`, `tile_y=85`.  Other
  dimensions (including 64x64, 128x128, 256x256, 512x341, mixed rectangles
  and larger images) are rejected.  The original DIR-12 limits remain
  enforced (`max_dim=4096`, `max_pixels=1,000,000`, input file <= 128 MiB).
* The host checks the selected device limits before allocation/dispatch:
  `maxStorageBufferRange`, `maxMemoryAllocationSize`,
  `maxComputeWorkGroupSize.x >= 64`, `maxComputeWorkGroupCount.x >=` required
  groups, and exactly one NVIDIA Vulkan 1.1 compute adapter.  A reported
  `maxMemoryAllocationSize == 0` is a hard failure (no fallback), and each
  actual allocation plus the cumulative actual allocation total must be at
  most 256 MiB before `vkAllocateMemory` is called.  No shared memory or
  compile-time local array is used by either shader.
* Mixed-2026 input data, header coefficients and old accumulator values are
  generated and externally checked by the coordinator (`qa.wire` and the
  locked reference); this prototype checks structure/finiteness and executes
  the tiled passes.

## Tiled algorithm

1. **Horizontal forward**: dispatch per x tile left-to-right; each invocation
   owns one (row, channel) line, reads `frame`, carries `(w1,w2,w3)` state
   through `carry_slot`, and writes forward values into `plane`.  `exact`
   carries state across every x tile; `reset-x` reinitializes at each tile's
   first column.
2. **Horizontal backward**: dispatch per x tile right-to-left; each invocation
   reads forward values from `plane`, carries `(y1,y2,y3)` state, and writes
   final horizontal values back into `plane` in-place.  `exact` starts only at
   the rightmost column and carries left; `reset-x` restarts at each tile's
   last column.
3. **Vertical forward**: dispatch per y tile top-to-bottom; each invocation
   owns one (column, channel) line, reads horizontal values from `plane`,
   carries vertical `(w1,w2,w3)` state through the same `carry_slot`, and
   overwrites `plane` in-place with vertical forward values.  `exact` carries
   across y tiles; `reset-y` reinitializes at each tile's first row.
4. **Vertical backward**: dispatch per y tile bottom-to-top; each invocation
   reads vertical forward values from `plane`, carries `(y1,y2,y3)` state, and
   mixes `old_acc[idx] + weight[c] * v.x` into the `old_acc` buffer in-place
   (this buffer is the final output).  `exact` starts only at the global
   bottom row and carries upward; `reset-y` restarts at each tile's last row.

Both shaders use the same binary32 double-float arithmetic and `precise`
operations as the existing IIR shaders (`df_mul_f`, `df_mul`, `df_add`,
`fma(a,b,-p)` for fused `two_prod`, and the exact `mix_accumulate` rounding
order).  `exact` output is intended to match the locked full-frame reference
bit-for-bit (raw binary32 words), including endpoints, tails and both-axis
seams.  The reset controls are negative controls that must match their own
CPU local-restart references bit-for-bit (`reference_reset_x()` and
`reference_reset_y()`), not the full-frame reference: both forward and
backward directions restart at each local tile edge on the target axis while
the other axis remains continuous.

## Buffers, reuse, peak and cost model

Host allocation order and requested sizes (before driver alignment):

| purpose | kind | requested bytes |
| --- | --- | ---: |
| `coeffs` | device | 96 |
| `input_frame` | device | `4*3*W*H` |
| `old_acc_inplace` | device | `4*3*W*H` (final output) |
| `plane_horiz_vert_inplace` | device | `4*3*W*H` |
| `carry_slot_reused` | device | `4*6*3*max(W,H)` |
| `staging_upload` | staging | `align16(96 + 2*4*3*W*H)` |
| `staging_readback` | staging | `max(align16(4*3*W*H), 16)` |

Reuse: the single `plane` holds horizontal results and is then overwritten
in-place by vertical forward results; the single `carry_slot` is reused for
horizontal and vertical, forward and backward state; `old_acc` is read before
write and becomes the final output.  There is no strip buffer, checkpoint
buffer, bottom buffer or separate output plane.

`carry_slot_reused` is a dedicated device buffer, independent of `plane` and
`old_acc_inplace`; reusing it across all four sweeps requires no GPU state
readback.  The only readback copy is `old_acc_inplace -> staging_readback`.
Every dispatch is followed by an explicit compute-to-compute memory barrier
so cross-tile state and in-place planes are visible across dispatches; the
upload barrier and final compute-to-transfer/transfer-to-host barriers make
`barriers = commands + 3`.  No host-local absolute path is embedded in the
host, shaders, model, interface or documentation; input/output/SPV/stats
paths are CLI arguments.

For the primary 37x341 case: device requested = 478,860 B, staging requested =
454,320 B, total requested = 933,180 B.  The host stats report actual
VkDeviceMemory allocations, `device_memory_peak_bytes` and
`device_local_peak_bytes`; the Python `peak_model()` is only a requested-size
model and is not a measured peak.

For the 512x512 capability tier: device requested = 9,474,144 B, staging
requested = 9,437,280 B, total requested = 18,911,424 B.

Static logical traffic model: 9 full-plane equivalents (5 plane/array reads
and 4 writes across the four passes, including input/old-acc and in-place
output) is the main-loop base for every mode.  `9P + carry` is an `exact`
main-loop model only: for 37x341 `exact` full-plane traffic is 1,362,636 B
and cross-tile carry traffic is 337,248 B.  Boundary initialization /
endpoint seed reads and coefficient reads are not counted.  The reset modes
do not apply full two-axis carry traffic: `reset-x` resets the horizontal
axis locally (the shaders skip horizontal carry stores) and retains only
vertical-only cross-tile carry, while `reset-y` resets the vertical axis
locally (skips vertical carry stores) and has horizontal-only cross-tile carry.
The Python `logical_traffic(..., mode=...)` model reports each mode's
non-reset-axis carry separately; neither reset mode is given the exact
two-axis carry read total.  Host copy bytes are exact: upload 302,904 B,
readback 151,404 B, total 454,308 B.

Sync/cost model: `commands = 2*(x_tiles + y_tiles)`, `barriers = commands + 3`,
`submissions = 1`; primary is 18 compute dispatches (4+4 horizontal, 5+5
vertical), 21 barriers and 148 total workgroups (16 groups per horizontal
dispatch, 2 per vertical).  These are dispatch/barrier/group and byte models,
not a measured timing, bandwidth or DRAM claim.  The stats file includes
`tile_x`, `tile_y`, `x_tiles`, `y_tiles`, tails, seams, per-phase dispatch
counts, reset flags, handshake, buffer-reuse flags, transfer bytes, groups,
caps, allocations, heaps and timing boundary/elapsed_ms.

## Build and gate

The coordinator builds and runs under the experiment gate; the source has no
bare execution entry and no dynamic self-test path.  Expected build commands:

```powershell
glslangValidator -V --target-env vulkan1.1 -o iir18_horizontal_tile.spv iir18_horizontal_tile.comp
glslangValidator -V --target-env vulkan1.1 -o iir18_vertical_tile.spv iir18_vertical_tile.comp
g++ -std=c++20 -O2 -I <Vulkan-Headers/include> iir18_vulkan.cpp -o iir18_vulkan.exe
```

No `-lvulkan`/`vulkan-1.lib` is linked.  On Linux add `-ldl`; controlled
handshake is Windows-pipe-only and non-Windows execution fails non-zero.

## Limits

* Static prototype/model only; no performance, bandwidth, occupancy, spill
  or measured VRAM claims beyond host-reported allocation/heap stats.
* DIR-18 accepts only the 37x341 and 512x512 tiers; it does not authorize
  other dimensions, larger images or product defaults.
* Shaders use no shared memory or local arrays; only storage buffers and
  workgroup size 64.  Device capability checks reject unsupported buffers or
  dispatch groups.
* `reset-x` and `reset-y` are negative controls, not production algorithms.
* Only `exact` requires bitwise equality with the locked full-frame reference;
  mixed-2026/coeff/old-acc provenance is externally verified by the
  coordinator.
* The Python traffic/transfer/sync/peak models are static logical accounting,
  not runtime measurements.  Measured-stats validation uses strict JSON
  types (rejecting `submissions=True`, `reset_x=0`, `elapsed_ms=True/0`),
  positive finite timing, NVIDIA vendor `0x10de`, allocation/caps bounds and
  per-mode traffic; `reference_full()` and `compare_output()` validate input
  sizes.
