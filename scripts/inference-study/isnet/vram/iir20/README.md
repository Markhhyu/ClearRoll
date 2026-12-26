# DIR-20 improved batched dynamic-tile streaming IIR prototype

## Files

* `iir20_vulkan.cpp` - new protected host with dynamic Vulkan loading, no
  Vulkan import library, IIR10IN1 input, raw little-endian FP32 output,
  strict `DIR10_READY` / `G` / `DIR10_DRAINED` / `X` handshake, required
  non-empty independent `--stats`, exclusive new output/stats with checked
  write/flush/close, 4 MiB cumulative actual allocation cap, 100 s total
  stream deadline, dynamic tiling and batched streaming.
* `iir20_horizontal_tile.comp`, `iir20_vertical_tile.comp` - tile-local
  precise FP32 shaders with device carry state and reset-x/reset-y restart
  semantics.
* `iir20.py` - static dynamic-tiling, allocation, batching, transfer, sync,
  peak/cost models, CPU exact/reset references and strict measured-stats
  validator.
* `test_iir20.py` - static geometry/dynamic-plan/budget/batching/model/
  interface/source tests and stats mutation counterexamples.
* `interface.json` - static mirror of `iir20.interface_list()`.

## Protected CLI and handshake

```text
iir20_vulkan <exact|reset-x|reset-y> --input <in.bin> --output <out.bin> \
             [--spv-dir <dir>] --stats <stats.json>
```

`--stats` is mandatory, non-empty and independent: missing, empty, duplicate,
alias-of-input/output or existing stats paths fail before GPU work; missing
or empty stats is a rejection counterexample, not a silent no-op.  Output
and stats are created exclusively (`CREATE_NEW` / `O_CREAT|O_EXCL`); writes
are checked, flushed and closed before success.  The host prints
`DIR10_READY`, waits for byte `G`, streams batches, writes final output and
stats, prints `DIR10_DRAINED`, waits for byte `X`, and exits.  Handshake
waits, final output/stats writes, CPU finite validation and queue-idle drain
are outside the measured timing boundaries.  Windows stdin-pipe precheck
runs before Vulkan loader/device initialization; controlled mode fails on
non-Windows or non-pipe stdin.  There is no bare execution entry or
handshake-bypass flag.

## Retained controls and dynamic tiling

Tiers are exactly `37x341` (primary qualification) and `512x512`; header
`strip_rows` must be 85; `flags` must be exactly 15; weights, 24 coefficient
words, frame and old accumulator must be finite.  `exact` output must match
the locked CPU full-frame reference bit-for-bit (raw binary32 words),
including endpoints, tails and seams.  `reset-x` and `reset-y` are negative
controls that must match their own CPU local-restart references
(`reference_reset_x()` / `reference_reset_y()`) bit-for-bit, not the
full-frame reference; both reset modes hit every target-axis seam.

* **37x341 qualification anchor**: `tile_x=12`, `tile_y=85` (4 x 5 tiles;
  x seams `12,24,36`, y seams `85,170,255,340`, tails 1/1), retaining the
  DIR-19 small-tier seam/tail qualification.
* **512x512 budget-maximized dynamic tiling**: the planner searches tile
  dimensions below width/height and picks `tile_x=tile_y=105` (5 x 5 tiles;
  x/y seams `105,210,315,420`, tails 92/92), the largest square tile that
  fits the 4 MiB budget with a 256 KiB safety margin for actual allocation
  alignment/driver overhead.  This is dynamic tiling driven by budget,
  geometry and the safety margin, not a fixed copied 12x85 layout.  The
  input header keeps `strip_rows=85` as the IIR10IN1 wire format;
  `strip_count=5` is the actual vertical block count for dynamic
  `tile_y=105` (not the 85-based header strip count 7).

## Fixed VRAM budget and six buffers

The fixed device VRAM budget is **4 MiB = 4,194,304 bytes**, enforced on each
actual allocation and on cumulative actual Vulkan allocations before
`vkAllocateMemory` (and preflighted on requested sizes).  A reported
`maxMemoryAllocationSize == 0` is a hard failure.  Exactly **six** buffers
(<=7) are allocated:

| purpose | kind | requested bytes |
| --- | --- | ---: |
| `coeffs` | device | 96 |
| `tile_a` | device | `max_tile_bytes` |
| `tile_b` | device | `max_tile_bytes` |
| `carry_slot_reused` | device | `4*6*3*max(W,H)` |
| `staging_upload` | staging | `2*align16(max_tile_bytes) + 96` (2 slots + coeffs) |
| `staging_readback` | staging | `2*align16(max_tile_bytes)` (2 slots) |

Requested totals: 37x341 = 319,368 B (device 122,856 B, staging 196,512 B,
headroom 3,874,936 B); 512x512 = 3,907,776 B (device 1,327,200 B, staging
2,580,576 B, headroom 286,528 B).  Host stats report measured actual
allocations/peaks and budget headroom; Python allocations are requested-size
models only.

The **3P streaming logical arrays** stay in external host memory: `frame`,
`old_acc` (initial old accumulator and in-place final output) and `plane`
(horizontal final then vertical-forward in-place), totaling `3P` bytes
(454,212 B for 37x341; 9,437,184 B for 512x512).  This `3P` is **not a full-process host peak**.  `write_final_output` separately builds a P-byte serialization vector (`write_final_output_serialization_bytes`) while
`frame`, `old_acc` and `plane` remain in scope (`plane remains in scope`
during output serialization).  Host stats record
`external_full_frame_is_process_peak: false`,
`write_final_output_serialization_excluded: true`,
`plane_alive_during_write_final_output: true`, and `external_excludes`:
the `write_final_output` P-byte serialization vector, input parsing
temporaries, Vulkan driver/runtime/allocator overhead, heap
fragmentation/metadata and other process memory.  The device-plus-external
sum is likewise not a full-process host peak and excludes the same items.
Requested sizes and budget headroom never prove actual residency or imply
spill; the coordinator gate separately records PID peak working set and
card free/headroom.

## Batched streaming, persistent mapping and sync

1. **Horizontal forward** (x tiles left-to-right): pack up to 2 frame tiles
   into the two staging-upload slots, copy/dispatch sequentially in one
   command buffer, unpack two readback slots to external `plane`.
2. **Horizontal backward** (x tiles right-to-left): same batching, reading
   and writing external `plane`.
3. **Vertical forward** (y tiles top-to-bottom): same batching, reading and
   writing external `plane`.
4. **Vertical backward** (y tiles bottom-to-top): 1 tile per submit because
   each tile needs two input slots (vplane tile + old-acc tile); dispatch
   in-place into `tile_b` and write final output tile to external `old_acc`.

Staging upload/readback buffers are persistently mapped once per stream
(`map_calls=2`, `unmap_calls=2`); the two upload and two readback slots are
double-buffered staging used to batch up to 2 tiles per submit.  Coeffs are
uploaded once on the first tile (`coeffs_upload_count=1`,
`coeffs_upload_bytes=96`).  Cross-tile carry state lives in the dedicated
`carry_slot_reused` device buffer and persists across dispatches,
submissions and axes; there is no carry readback.  Reset-axis carry stores
are skipped.

Each tile has **four** explicit global memory barriers in order:

1. **Upload barrier**: transfer read/write -> compute shader read/write.
2. **Carry global barrier**: compute shader write -> compute shader
   read/write, establishing the cross-submission/cross-tile global
   dependency from prior carry-state writes to the current dispatch.
3. **Compute-to-transfer barrier**: compute shader write -> transfer
   read/write before readback copy.
4. **Transfer-to-host barrier**: transfer write -> host read.

Each batch submission has exactly one fence wait (one fence wait per batch);
vertical backward batches contain one tile, while other sweeps batch up to
two tiles per fence.

Primary 37x341: `commands=18`, `submissions=12`, `fence_waits=12`,
`barriers=72` (18 each class), `copies=42`, batched submissions 6, single
tile submissions 6, map/unmap 2/2, host pack/unpack calls 23/18.  512x512:
`commands=20`, `submissions=14`, `fence_waits=14`, `barriers=80` (20 each
class), `copies=46`, batched 6, single 8, map/unmap 2/2, host pack/unpack
calls 25/20.  Compared with the 4 MiB streaming baseline at 512x512, this
reduces tiles 100 -> 20, submissions/fence waits 100 -> 14, barriers
400 -> 80, and staging map/unmap calls 200 -> 2; 37x341 submissions drop
18 -> 12 and map/unmap 36 -> 2 while retaining its qualification seams.

## Transfer, logical traffic, timing and model vs measured

Host-device copy payload remains exact: upload = `96 + 5P`, readback = `4P`,
total = `96 + 9P`.  For 37x341 (P=151,404): upload 757,116 B, readback
605,616 B, total 1,362,732 B.  For 512x512 (P=3,145,728): upload
15,728,736 B, readback 12,582,912 B, total 28,311,648 B.  Logical compute
traffic is the mode-specific 9P base plus exact/reset carry model
(`iir20.py`), model-only and not a DRAM measurement.  Cost model sums
logical traffic and host-device transfer; it is model-only.

**Measured vs model:** host stats report measured device allocations/peaks,
transfer payload, sync counts, map/unmap and host pack/unpack counts.
`timing.fence_wait_ms_total` is the sum of pure `vkWaitForFences`
durations; remaining-budget/timeout arithmetic is computed before
`wait_start`, and `wait_start` is placed immediately before
`vkWaitForFences` so that arithmetic is excluded from pure fence wait.
`timing.elapsed_ms` is the sum over batched submissions from
immediately before `vkQueueSubmit` to immediately after `vkWaitForFences`
(submit-to-wait elapsed time, not pure fence wait); `timing.stream_wall_ms`
includes persistent map/unmap, host packing/unpacking, submits, waits and
unpacking.  Normal teardown unmaps upload first and readback last, so
`stream_end` matches the "after final readback unmap" boundary.  Stats JSON
sets `ostringstream` precision to
`std::numeric_limits<double>::max_digits10` (17 significant digits) rather
than the default 6 significant digits, so reported timing components remain
consistent with the 1e-6 ms validator tolerance; frozen field names and
semantics are unchanged.  The strict validator enforces
`0 < fence_wait_ms_total <= elapsed_ms <= stream_wall_ms <= 100000 ms`
(100 s total limit), strict integer budget headroom and device-plus-external
totals.  Timing additionally reports separately measured actual host
`timing.map_ms_total`, `timing.unmap_ms_total`,
`timing.host_pack_ms_total`, and `timing.host_unpack_ms_total`;
`host_pack_ms_total` includes first-batch coefficient loading
(`host_pack_includes_first_coeff_load=true`).  Each component must be
strictly positive and finite, and the validator enforces
`elapsed_ms + map_ms_total + unmap_ms_total + host_pack_ms_total +
host_unpack_ms_total <= stream_wall_ms + 1e-6 ms` (precision tolerance),
while retaining all old timing fields.  Top-level
`memory_type_candidates` records only the first memory types matching the
required flags and may differ from actual allocations; per-buffer
`allocs[].memory_type_index` is authoritative.  `iir20.py` logical traffic
and cost estimates are static
(`model_only=True`, `measured=False`); host stats carry
`model_vs_measured` and `measurement_surface` labels.

## Safety and limits

* Only tiers 37x341 and 512x512, strip_rows 85, flags 15; exactly one
  compatible NVIDIA Vulkan 1.1+ adapter with queueCount > 0 and a compute
  queue is required (zero or multiple candidates stop; no first-pick);
  `maxMemoryAllocationSize` is obtained dynamically via
  `vkGetPhysicalDeviceProperties2` + `VkPhysicalDeviceMaintenance3Properties`
  and zero fails; `maxStorageBufferRange`, workgroup size/count caps checked.
* Fixed 4 MiB actual/cumulative VRAM budget and <=7 buffers (exactly 6);
  external arrays are host memory and reported separately with scope and
  exclusions.
* Required non-empty independent stats, exclusive new output/stats,
  checked write/flush/close, path alias/existing rejection, Windows pipe
  precheck before Vulkan init, 30 s handshake timeout, per-tile fence wait
  timeout recomputed after submit before wait as `min(30 s, remaining)`;
  if remaining is exhausted, a 0-timeout fence poll is allowed; a submitted
  but unconfirmed fence sets `gpu_wait_failed_`, while completed-fence
  ordinary total-deadline timeouts keep it false for normal destructor
  cleanup.  100 s total stream host deadline with remaining-budget check
  before every submit, finite output, protected handshake and no bare entry;
  the outer 100 s gate limit is unchanged.
* No host-local absolute path is embedded; input/output/SPV/stats paths are
  CLI arguments.  Static synthetic module only; no private/adjacent
  material, dynamic self-test, network, commit or monitoring path exists.
  All dynamic build/run validation is coordinator-gated.

## Build and gate

```powershell
glslangValidator -V --target-env vulkan1.1 -o iir20_horizontal_tile.spv iir20_horizontal_tile.comp
glslangValidator -V --target-env vulkan1.1 -o iir20_vertical_tile.spv iir20_vertical_tile.comp
g++ -std=c++20 -O2 -I <Vulkan-Headers/include> iir20_vulkan.cpp -o iir20_vulkan.exe
```

No `-lvulkan`/`vulkan-1.lib` is linked.  On Linux add `-ldl`; controlled
handshake is Windows-pipe-only and non-Windows execution fails non-zero.
