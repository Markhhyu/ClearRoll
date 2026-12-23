# DIR-19 fixed-VRAM-budget tiled residency IIR prototype

## Files

* `iir19_vulkan.cpp` - protected host with dynamic Vulkan loading
  (`vulkan-1.dll` / `libvulkan.so.1`), no Vulkan import library, IIR10IN1
  input, raw little-endian FP32 output, strict `DIR10_READY` / `G` /
  `DIR10_DRAINED` / `X` pipe handshake, required non-empty independent
  `--stats`, exclusive new output/stats with checked write/flush/close, and
  fixed-budget streaming execution.
* `iir19_horizontal_tile.comp` - horizontal tile pass over tile-local input
  and output buffers with device carry state and `reset_x` restarts.
* `iir19_vertical_tile.comp` - vertical tile pass over tile-local input and
  accumulator buffers with device carry state, in-place old-accumulator mix
  and `reset_y` restarts.
* `iir19.py` - static geometry, fixed-budget allocations, mode-specific
  logical traffic, transfer/sync/peak/cost models, CPU exact/reset-x/reset-y
  references and measured-stats validator.
* `test_iir19.py` - static geometry/budget/model/interface/source tests,
  strict stats mutations and rejection counterexamples (no subprocess,
  compiler, GPU or network entry).
* `interface.json` - static mirror of `iir19.interface_list()`.

## Protected CLI and handshake

```text
iir19_vulkan <exact|reset-x|reset-y> --input <in.bin> --output <out.bin> \
             [--spv-dir <dir>] --stats <stats.json>
```

`--stats` is mandatory, non-empty and independent: missing, empty, duplicate,
alias-of-input/output or existing stats paths fail before GPU work; missing
or empty stats is a rejection counterexample, not a silent no-op.  Output
and stats are created exclusively (`CREATE_NEW` / `O_CREAT|O_EXCL`); writes
are checked, flushed and closed before success.  The host prints
`DIR10_READY`, waits for byte `G`, streams tiles, writes final output and
stats, prints `DIR10_DRAINED`, waits for byte `X`, and exits.  Handshake
waits, final output/stats writes, CPU finite validation and queue-idle drain
are outside the measured timing boundaries.  Windows stdin-pipe precheck
runs before Vulkan loader/device initialization; controlled mode fails on
non-Windows or non-pipe stdin.  There is no bare execution entry or
handshake-bypass flag.

## Control matrix reused from DIR-18

* Tiers are exactly `37x341` (primary) and `512x512`; header `strip_rows`
  must be 85; `flags` must be exactly 15 (fused FMA, all three channels
  active); weights, 24 coefficient words, frame and old accumulator must be
  finite.
* Tile geometry and reset semantics match DIR-18: `tile_x=12`, `tile_y=85`.
  Primary x seams are `12,24,36` (tail 1) and y seams are
  `85,170,255,340` (tail 1); 512x512 has tails 8 and 2.
* `exact` output must match the locked CPU full-frame reference bit-for-bit
  (raw binary32 words), including endpoints, tails and both-axis seams.
  `reset-x` and `reset-y` are negative controls that must match their own
  CPU local-restart references (`reference_reset_x()` / `reference_reset_y()`)
  bit-for-bit, not the full-frame reference; the reset modes hit every
  target-axis seam.  The coordinator gate compares both tiers/modes and
  forward/reverse process order against the reused DIR-18 controls.

## Fixed VRAM budget and streaming external arrays

The fixed device VRAM budget is **4 MiB = 4,194,304 bytes**, enforced on
each actual allocation and on cumulative actual Vulkan allocations before
`vkAllocateMemory` (and preflighted on requested sizes).  A reported
`maxMemoryAllocationSize == 0` is a hard failure.  Exactly **six** buffers
(<=7) are allocated:

| purpose | kind | requested bytes |
| --- | --- | ---: |
| `coeffs` | device | 96 |
| `tile_a` | device | `max_tile_bytes` |
| `tile_b` | device | `max_tile_bytes` |
| `carry_slot_reused` | device | `4*6*3*max(W,H)` |
| `staging_upload` | staging | `2*align16(max_tile_bytes) + 96` |
| `staging_readback` | staging | `align16(max_tile_bytes)` |

`max_tile_bytes = max(12*H*3*4, 85*W*3*4)` (49,104 B for 37x341; 522,240 B
for 512x512).  Requested totals: 37x341 = 270,264 B (device 122,856 B,
staging 147,408 B, headroom 3,924,040 B); 512x512 = 2,648,256 B (device
1,081,440 B, staging 1,566,816 B, headroom 1,546,048 B).  Host stats report
measured actual allocations/peaks and budget headroom; the Python model is
requested-size only.  The 512x512 DIR-18 full-frame device working set
(18,911,424 B requested) exceeds the 4 MiB budget, so residency is forced;
37x341 uses the same streaming path and external arrays.

The **3P streaming logical arrays** stay in external host memory: `frame`
(input), `old_acc` (initial old accumulator and in-place final output) and
`plane` (horizontal final then vertical-forward in-place), totaling `3P`
bytes (454,212 B for 37x341; 9,437,184 B for 512x512).  These arrays are
host allocations, not device VRAM; host stats report
`external_full_frame_bytes` / `external_streaming_logical_bytes` (3P),
`external_full_frame_is_process_peak: false`, and
`total_device_plus_external_peak_bytes` separately from the fixed VRAM
budget.

This `3P` is **not a full-process host peak**.  `write_final_output`
separately builds a P-byte serialization vector (`write_final_output_serialization_bytes`)
while `frame`, `old_acc` and `plane` remain in scope (`plane remains in scope`
during output serialization).  Host stats therefore also record
`write_final_output_serialization_excluded: true`,
`plane_alive_during_write_final_output: true`,
`external_full_frame_is_process_peak: false`,
`total_device_plus_external_is_process_peak: false`, and the explicit
exclusion list `external_excludes`: the `write_final_output` P-byte
serialization vector, input parsing temporaries, Vulkan driver/runtime/allocator overhead, heap fragmentation/metadata and other
process memory.  The device-plus-external sum is likewise not a full-process
host peak and excludes the same items.  Requested sizes and budget headroom
never prove actual residency or imply spill; the coordinator gate separately
records the host PID peak working set and card free/headroom under its
protected monitoring.

## Streaming algorithm, cross-tile state and sync

1. **Horizontal forward** (x tiles left-to-right): pack frame tile into
   `staging_upload`, copy to `tile_a`, dispatch horizontal forward, copy
   `tile_b` to `staging_readback`, unpack to external `plane`.
2. **Horizontal backward** (x tiles right-to-left): upload external `plane`
   forward tile, dispatch horizontal backward into `tile_b`, write final
   horizontal tile back to external `plane`.
3. **Vertical forward** (y tiles top-to-bottom): upload horizontal plane
   tile, dispatch vertical forward into `tile_b`, write vertical forward
   plane back to external `plane`.
4. **Vertical backward** (y tiles bottom-to-top): upload vertical-forward
   plane tile into `tile_a` and old-accumulator tile into `tile_b` (second
   staging slot), dispatch vertical backward in-place into `tile_b`, write
   final output tile back to external `old_acc`.

Each tile is one `vkQueueSubmit` with one 30 s fence wait and **four**
explicit global memory barriers in this order:

1. **Upload barrier**: transfer write -> compute shader read/write, making
   the tile copy(ies) and (on the first submission) coefficients visible.
2. **Carry global barrier**: compute shader write -> compute shader
   read/write, establishing the cross-submission global dependency from prior
   carry-state shader writes to the current tile compute dispatch (and
   covering in-place read/write).
3. **Compute-to-transfer barrier**: compute shader write -> transfer read,
   before the readback copy.
4. **Transfer-to-host barrier**: transfer write -> host read, before the
   fence wait/readback unmap.

`coeffs` is uploaded once in the first tile submission
(`coeffs_upload_count=1`, `coeffs_upload_bytes=96`); the host stats also
report `barrier_breakdown` for the four barrier classes.  Cross-tile
forward/backward carry state lives in the dedicated `carry_slot_reused`
device buffer and persists across submissions/axes; there is no carry
readback.  Reset-axis carry stores are skipped.  Every cross-submission
dependency is fenced (wait timeout `min(30 s, remaining total budget)`) and
explicitly barriered.

Primary 37x341: `commands=18`, `submissions=18`, `fence_waits=18`,
`barriers=72` (18 each upload / carry-global / compute-to-transfer /
transfer-to-host), `copies=42`, total groups 148 (16 horizontal / 2 vertical
per dispatch).  512x512: `commands=100`, `submissions=100`,
`fence_waits=100`, `barriers=400` (100 each class), `copies=208`, total
groups 2400 (24 horizontal / 24 vertical per dispatch).  Counts are recorded
by the host and checked against the model.

## Transfer, logical traffic, peak and cost

Host-device transfer payload is exact: upload = `96 + 5P`, readback = `4P`,
total = `96 + 9P`.  For 37x341 (P=151,404): upload 757,116 B, readback
605,616 B, total 1,362,732 B.  For 512x512 (P=3,145,728): upload
15,728,736 B, readback 12,582,912 B, total 28,311,648 B.  This is much
larger than DIR-18's full-resident transfer because external full-frame
logical-array tiles are streamed; it is an explicit budget-residency
tradeoff.

Logical compute traffic follows DIR-18's mode split: 9P main-loop base;
`exact` adds full two-axis carry (37x341: 1,362,636 B plane + 337,248 B
carry = 1,699,884 B; 512x512: 28,311,552 B plane + 7,077,888 B carry =
35,389,440 B); `reset-x` keeps vertical-only carry; `reset-y` keeps
horizontal-only carry.  Boundary initialization/endpoint seed reads and
coefficient reads are not counted.  Cost model sums logical traffic and
host-device transfer for a static data-movement estimate; it is model-only,
not a timing/bandwidth claim.

**Measured vs model:** host stats report measured device allocations/peaks,
budget headroom, recorded copy payload bytes, sync counts and barrier
breakdown.  `timing.elapsed_ms` is the sum over all tile submissions of host
steady_clock from immediately before `vkQueueSubmit` to immediately after
`vkWaitForFences`; it includes the submitted upload copies, barriers,
compute dispatch, readback copy and fence wait, and is explicitly
submit-to-wait elapsed time, **not pure fence wait**.  `timing.fence_wait_ms_total`
separately sums only the pure `vkWaitForFences` durations.
`timing.stream_wall_ms` separately reports full host stream wall time from
before the first tile staging map/pack to after the final tile readback
copy/unmap, including per-tile host staging map/unmap, packing, submit,
fence wait and readback/unpack; handshake waits, final output/stats writes,
CPU finite validation and queue-idle drain are outside both boundaries.
The strict validator requires `0 < fence_wait_ms_total <= elapsed_ms <=
stream_wall_ms <= 100000 ms` (the 100 s total-stream limit), with strict
integer budget headroom and device-plus-external totals.
`iir19.py` logical traffic, transfer/sync/peak cost and requested allocations
are static models (`model_only=True`, `measured=False`).  Host stats carry
`model_vs_measured` and `measurement_surface` labels; no
DRAM/register/spill/timing claims are inferred from models.  Requested sizes
and budget headroom never prove actual residency or imply spill; the
coordinator gate separately records the host PID peak working set and card
free/headroom under its protected monitoring, while host stats report
measured actual allocations/peaks and the `VK_EXT_memory_budget` heap
snapshot separately.

## Safety and limits

* Only tiers 37x341 and 512x512, strip_rows 85, flags 15; one NVIDIA Vulkan
  1.1 compute adapter; device `maxStorageBufferRange`,
  `maxMemoryAllocationSize` (zero fails), workgroup size/count caps checked.
* Fixed 4 MiB actual/cumulative VRAM budget and <=7 buffers (exactly 6);
  external arrays are host memory and reported separately.
* Required non-empty independent stats, exclusive new output/stats,
  checked write/flush/close, path alias/existing rejection, Windows pipe
  precheck before Vulkan init, 30 s handshake timeout, per-tile fence timeout
  `min(30 s, remaining)`, 100 s total tile-stream host deadline with a
  remaining-budget check before every submit, finite output, protected
  handshake and no bare entry.  The 100 s outer gate limit is unchanged; an
  ordinary total-deadline timeout after a completed fence keeps
  `gpu_wait_failed_` false and goes through normal destructor cleanup.
* No host-local absolute path is embedded; input/output/SPV/stats paths are
  CLI arguments.  No private/adjacent material, dynamic self-test, network,
  commit or monitoring path exists.
* Static model only for logical traffic/cost; host measurements are limited
  to reported allocations/copies/sync counts/wall/fence-wait times.
  Multi-submission per-tile streaming is intentional; it does not claim
  DIR-18 single-submission behavior.  No authorization beyond the two tiers
  or product defaults is implied.

## Build and gate

The coordinator builds and runs under the experiment gate:

```powershell
glslangValidator -V --target-env vulkan1.1 -o iir19_horizontal_tile.spv iir19_horizontal_tile.comp
glslangValidator -V --target-env vulkan1.1 -o iir19_vertical_tile.spv iir19_vertical_tile.comp
g++ -std=c++20 -O2 -I <Vulkan-Headers/include> iir19_vulkan.cpp -o iir19_vulkan.exe
```

No `-lvulkan`/`vulkan-1.lib` is linked.  On Linux add `-ldl`; controlled
handshake is Windows-pipe-only and non-Windows execution fails non-zero.
