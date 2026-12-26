# DIR-11 isolated final-output Vulkan prototype

This directory is the isolated DIR-11 derivative of the DIR-10 prototype for
one intermediate IIR component.  It keeps the exact double-float arithmetic
and controlled handshake but removes the verification surface:

* `F` (`full`): full-frame horizontal->vertical baseline; the two debug planes
  (`vertical_forward_debug`, `vertical_backward_debug`) and their bindings,
  allocations and copies are removed.
* `S` (`stream`): checkpoint/recompute strips with exact forward checkpoints,
  bottom seed and one physical backward carry slot; the carry log buffer and
  all checkpoint/bottom/carry state readbacks are removed.
* Both modes upload the same inputs (`coeffs`, `frame`, `old_acc`), download
  only the same final output array, use the same controlled handshake and the
  same submission timing boundary.  F/S differ only in the single compute
  variable (the stripped baseline vs the stripped checkpoint/recompute plan);
  dispatch-fusion and peak studies are not applied to this prototype.

Authoring is static-only; the coordinator compiles and runs it under the
project gate/locks.

## Files and build

* `iir11_vulkan.cpp` - C++20 host, dynamic Vulkan loading (`LoadLibraryA`
  `vulkan-1.dll` on Windows; `dlopen` fallback), no Vulkan import library.
* `iir11_horizontal.comp` - horizontal strip/full pass.
* `iir11_vertical_full.comp` - full vertical pass, output only (no debug).
* `iir11_vertical_stream.comp` - A2/B2/B3 phases, no carry log.

```powershell
glslangValidator -V --target-env vulkan1.1 -o iir11_horizontal.spv iir11_horizontal.comp
glslangValidator -V --target-env vulkan1.1 -o iir11_vertical_full.spv iir11_vertical_full.comp
glslangValidator -V --target-env vulkan1.1 -o iir11_vertical_stream.spv iir11_vertical_stream.comp
g++ -std=c++20 -O2 -I <path-to-Vulkan-Headers/include> iir11_vulkan.cpp -o iir11_vulkan.exe
```

No `-lvulkan`/`vulkan-1.lib` is linked.  On Linux add `-ldl`; controlled mode
reports unsupported on non-Windows and exits non-zero (compile-only fallback).

## Run and minimal binary interface

```text
iir11_vulkan <full|stream> --input <in.bin> --output <out.bin> \
             [--spv-dir <dir>] [--stats <stats.json>]
```

One invocation runs one mode.  `--spv-dir` defaults to `.`.  Requires Vulkan
1.1 and exactly one NVIDIA compute adapter.  Errors, missing symbols/SPIR-V,
bad input, non-finite results, handshake violations and the 30 s fence wait
all exit non-zero.

Input wire is unchanged `IIR10IN1` (all little-endian, fixed header 136 B):

```text
0    char[8]  "IIR10IN1"
8    u32[5]   version=1, width, height, strip_rows, flags
28   f32[3]   weight R,G,B
40   f32[24]  coefficients, channel c at 8*c: Bhi,Blo,B1hi,B1lo,B2hi,B2lo,B3hi,B3lo
136  f32[n]   input frame (n = width*height*3, y*width*3 + x*3 + c)
136+4n f32[n] old accumulator, same index
total size = 136 + 8*n bytes
```

`flags`: bit 0 fused FMA, bits 1..3 active R/G/B (effective active); upper
bits zero.  Host limits: `1 <= width,height <= 4096`,
`width*height <= 1,000,000`, `1 <= strip_rows <= height`, finite input.

Output wire is the **same minimal final-output format for F and S**: exactly
`4*n` bytes of little-endian binary32 values, raw output in the same pixel
order (no header, no debug planes, no checkpoints/state, no carry log).  The
host validates all output words finite before writing.  `iir11.py` provides
`encode_input`, `pack_output`, `unpack_output` and `compare_output` for exact
complete CPU comparison.

Stats file is observed/measured host data, not the logical model:
`result`, `mode`, geometry (`width`, `height`, `strip_rows`, `strip_count`,
`lines`), `active_mask`, `fused_fma`, `input_format`, `output_format`,
`output_count`, `output_bytes`, `commands` (counted in `cmd_dispatch`),
`barriers` (counted in `cmd_barrier`), `submissions` (counted after successful
`vkQueueSubmit`), `verification_surface="none"`, per-allocation
`purpose`/`requested_bytes`/`allocation_bytes`/`device_local`, actual
`VkDeviceMemory` peaks, optional `VK_EXT_memory_budget` heap usage/budget,
and submit-to-fence `elapsed_ms`.  The host rejects the run before submission
if recorded command/barrier/submission counts do not match the expected
2 (F) or 5*N (S) commands and commands+3 barriers.  Requested allocation sizes, logical
shader-plane bytes and state-traffic bytes are **model** values in `iir11.py`;
actual allocated bytes, heap usage and elapsed time are **measured** in stats.
The model never claims DRAM traffic or product/device benefits.
`heapUsage` is sampled in `collect_heaps()` after queue drain/readback and
before resource destruction (`heap_usage_is_peak=false`, plus
`heap_usage_snapshot_note`); it is an instantaneous snapshot, not a heap peak.
The `VkDeviceMemory` allocation peaks are tracked separately over all live
allocations.

```python
import iir11
case = iir11.final_case(strip_rows=167)       # 37x341 FSSF primary case
input_blob = iir11.encode_input(case)         # IIR10IN1 raw input
expected = case["expected"]["full"]           # or ["stream"]
# after GPU run: compare_output(gpu_output_bytes, expected, 37, 341)
```

## Controlled handshake and timing boundary (Windows)

Same protocol as DIR-10 for parent registration under the experiment lock:

1. After all buffers, pipelines, descriptors and the command buffer are
   allocated/recorded and before `vkQueueSubmit`, print/flush standalone line
   `DIR10_READY\n` on stdout, then wait for exactly one raw stdin byte `G`
   (no newline) using `PeekNamedPipe`/`ReadFile` polling with a 30 s deadline.
   EOF, wrong byte, non-pipe stdin or timeout fails non-zero.
2. Start timing immediately before `vkQueueSubmit`; stop immediately after
   `vkWaitForFences`.  The submit-to-fence interval includes GPU upload copies,
   all compute dispatches and the final-output result copy.  CPU readback
   mapping, finite validation, file writes, both DIR10 handshake waits,
   `vkQueueWaitIdle` drain and stats writing are outside the timer.  After
   stopping the timer: `vkQueueWaitIdle`, map readback staging, validate finite
   final output, write raw output and stats.
3. Before resource destruction, print/flush `DIR10_DRAINED\n`, then wait for
   exactly one raw byte `X` (30 s bounded, same failure rules).  GPU resources
   remain alive during this wait; after `X` print summary and return, then the
   destructor releases pipelines/buffers/memory/device/instance.
4. No other stdout line appears before `DIR10_READY`, between READY and
   DRAINED, or before DRAINED; stderr stays empty on success.  Both handshake
   waits are outside the submission timer.  The parent sets its own outer
   timeout.

## Model and tests (`../iir11.py`, `../test_iir11.py`)

`iir11.py` is self-contained (no `iir10`/product imports), reusing the DIR-10
CPU binary32 double-float core.  Public final-output interface:
`run_full_output`, `run_stream_output`, `input_arrays`, `final_case`,
`encode_input`, `pack_output`/`unpack_output`/`compare_output`,
`effective_coefficients`.  Model helpers in host allocation order:
`allocations(mode,...)`, `logical_traffic(mode,...)`, `io_equivalence(...)`,
`fssf_plan(strip_rows=167)` (FSSF order for 37x341), `schedule_model` and
`validate_schedule`, `validate_allocations`/`validate_measured_stats`
(model vs measured separated) and `dispatch_peak_study()`.

`dispatch_peak_study()` is a separate static study, not applied to the
prototype or product default: it compares baseline F/S dispatches/barriers/
logical planes with conditional reductions (fusing B2+B3 into a local-Fstrip
dispatch: 4N dispatches, 12P logical), rejected extra-full-plane or grid-sync
alternatives, and models the other four co-high peaks relative to
`mix_inter_1` with explicit ownership/rounding/scratch conditions and
falsifiers.  Admission floor 5496 MiB and product defaults are unchanged.
The five-node peak discussion is limited to this requested static model
(`FIVE_NODE_SCOPE`): no device measurement, performance claim, or product
default change is made.

## Risks / unverified items

* Static-only authoring: shader `fma`/`precise` and specialization compile,
  driver behavior, compute-queue transfer support, memory types,
  `VK_EXT_memory_budget`, and Windows pipe handshake are unverified until the
  coordinator builds and runs.
* Allocation model is requested sizes; actual `VkDeviceMemory` sizes include
  driver alignment/minimum-16 bytes and are reported separately by stats.
* Output byte order assumes little-endian x86_64 host; target large images
  (7008x4672) are rejected by the 1,000,000-pixel cap for now.
* No debug-plane or carry-log verification is available in this stripped
  prototype by design; CPU `iir11.py` retains internal state traces only for
  its own tests/failure controls.
