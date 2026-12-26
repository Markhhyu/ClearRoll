# DIR-12 single-variable B2/B3 same-column fusion prototype

This directory is the isolated DIR-12 derivative of the DIR-11 final-output
prototype.  It adds exactly one prototype variable relative to unfused `stream`
mode: **B2 vertical-forward recompute and B3 backward accumulate are fused
inside one same-column invocation**, with the forward `fstrip` values kept in a
private f32 local array (`float fstrip[167]`) instead of being written to and
read back from `strip_buffer`.

Authoring is static-only.  No test, compiler, GPU/device, network, commit or
push was run for this task; the coordinator builds and runs it under the
project experiment gate/locks.

## Files and reuse

New files (DIR-12 exclusive):

* `iir12_vulkan.cpp` - DIR-12 host derivative of `../iir11/iir11_vulkan.cpp`;
  dynamic Vulkan loading (`LoadLibraryA("vulkan-1.dll")` on Windows; `dlopen`
  fallback), no Vulkan import library, modes `full|stream|fused`.
* `iir12_vertical_fused.comp` - new fused B2/B3 same-column shader (same
  descriptor set layout and push-constant layout as
  `../iir11/iir11_vertical_stream.comp`; no shared memory, no in-shader
  barrier, no cross-workgroup spin).
* `../iir12.py` - DIR-12 CPU reference/model/interface list; imports
  `../iir11.py` for the double-float core, wire codec, geometry, comparison
  and DIR-11 full/stream references instead of copying them.
* `../test_iir12.py` - static unit tests (parity, seams/tail/low words,
  accumulation order, aliasing, faults, schedule/barriers, model vs measured,
  spill risk, interface list).

Reused unchanged from DIR-11 (no copies here):

* `../iir11/iir11_horizontal.comp` (`iir11_horizontal.spv`) - A1/B1 horizontal
  strip pass and full horizontal pass.
* `../iir11/iir11_vertical_full.comp` (`iir11_vertical_full.spv`) - full-mode
  vertical pass.
* `../iir11/iir11_vertical_stream.comp` (`iir11_vertical_stream.spv`) -
  unfused S control phases 0/1/2, and fused mode's A2 phase 0 checkpoint pass.
* `../iir11.py` - DIR-11 CPU reference and helper/model interface.

## Build (coordinator, later)

All four SPIR-V files must be present in the directory passed to `--spv-dir`:

```powershell
glslangValidator -V --target-env vulkan1.1 -o iir11_horizontal.spv ../iir11/iir11_horizontal.comp
glslangValidator -V --target-env vulkan1.1 -o iir11_vertical_full.spv ../iir11/iir11_vertical_full.comp
glslangValidator -V --target-env vulkan1.1 -o iir11_vertical_stream.spv ../iir11/iir11_vertical_stream.comp
glslangValidator -V --target-env vulkan1.1 -o iir12_vertical_fused.spv iir12_vertical_fused.comp
g++ -std=c++20 -O2 -I <path-to-Vulkan-Headers/include> iir12_vulkan.cpp -o iir12_vulkan.exe
```

No `-lvulkan`/`vulkan-1.lib` is linked.  On Linux add `-ldl`; controlled mode
reports unsupported on non-Windows and exits non-zero (compile-only fallback).

## Interface list

### CLI

```text
iir12_vulkan <full|stream|fused> --input <in.bin> --output <out.bin> \
             [--spv-dir <dir>] [--stats <stats.json>]
```

One invocation runs one mode.  `--spv-dir` defaults to `.`.  Requires Vulkan
1.1 and exactly one NVIDIA compute adapter.  Errors, missing symbols/SPIR-V,
bad input, non-finite results, handshake violations, fused
`strip_rows > 167`, and the 30 s fence wait all exit non-zero.
CLI aliases `S` = `stream` and `F` = `fused` are accepted and normalized to
the canonical mode string in stats (`full`/`stream`/`fused`).

### Modes

| Mode | Role | Dispatches | Barriers | Logical full-plane traffic |
| --- | --- | ---: | ---: | ---: |
| `full` | optional unchanged DIR-11 full-frame baseline (not an SFFS arm) | 2 | 5 | 9P |
| `stream` | S: unchanged DIR-11 unfused checkpoint/recompute control | 5*N | 5*N+3 | 14P |
| `fused` | F: single variable B2/B3 same-column fusion, local f32 `fstrip[167]` | 4*N | 4*N+3 | 12P |

`N = ceil(height / strip_rows)`.  Locked case: 37x341, B=167, N=3, tail strip
7 rows -> full 2/5, S 15/18, F (fused) 12/15 dispatches/barriers; submissions =
1 for all modes.  Target 7008x4672 B=167: N=28, tail 163 -> full 2/5,
S 140/143, F (fused) 112/115.  Here `F` only ever means `fused` (B2/B3
fusion), never the `full` baseline.

### Input wire (`IIR10IN1`, unchanged)

All little-endian, fixed header 136 B:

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
`width*height <= 1,000,000`, `1 <= strip_rows <= height`, finite input.  The
same input file is valid for `full`, `stream` and `fused`.  Fused mode
additionally rejects `strip_rows > 167` before allocating or submitting.

### Output wire (same for full, S (stream) and F (fused))

Exactly `4*n` bytes of little-endian binary32 values, raw final output in pixel
order (no header, no debug planes, no checkpoints/state, no carry log).  The
host validates all output words finite before writing.  `../iir12.py` provides
`encode_input`, `pack_output`, `unpack_output` and `compare_output`.

### Stats JSON (same schema as DIR-11)

Observed/measured host data, not the logical model: `result`, `mode`, geometry
(`width`, `height`, `strip_rows`, `strip_count`, `lines`), `active_mask`,
`fused_fma`, `input_format`, `output_format`, `output_count`, `output_bytes`,
`commands` (counted in `cmd_dispatch`), `barriers` (counted in `cmd_barrier`),
`submissions` (counted after successful `vkQueueSubmit`),
`verification_surface="none"`, per-allocation
`purpose`/`requested_bytes`/`allocation_bytes`/`device_local`, actual
`VkDeviceMemory` peaks, optional `VK_EXT_memory_budget` heap usage/budget, and
submit-to-fence `elapsed_ms`.

The host rejects the run before submission if recorded command/barrier/
submission counts do not match: full 2 commands, stream `5*N`, fused `4*N`;
barriers always `commands + 3`; submissions 1.

### Allocations (host creation order)

* `full`: `coeffs`(96), `input_frame`(P), `old_acc_inplace`(P),
  `horizontal_plane`(P), `output_plane`(P), `staging_upload`, `staging_readback`.
* `stream`: `coeffs`(96), `input_frame`(P), `old_acc_inplace`(P),
  `strip_buffer`(strip_rows*width*3*4), `forward_checkpoints`((N-1)*lines*6*4),
  `bottom_forward`(lines*4), `backward_carry_slot`(lines*6*4),
  `staging_upload`, `staging_readback`.
* `fused`: **identical VkBuffer list and requested sizes to `stream`**; the f32
  `fstrip[167]` array is shader-private, not a VkBuffer allocation and not a
  stats entry.

For 37x341 B=167 (P=151404 B): full requested total 1,060,032 B; stream and
fused requested total 839,808 B (device 385,488 B, staging 454,320 B).  Actual
`VkDeviceMemory` sizes include driver alignment/minimum-16 bytes and are
reported separately in stats.

### Handshake and timing boundary

Same controlled protocol as DIR-10/DIR-11:

1. After all buffers, pipelines, descriptors and the command buffer are
   allocated/recorded and before `vkQueueSubmit`, print/flush `DIR10_READY\n`
   and wait for one raw stdin byte `G` (30 s bounded).  EOF, wrong byte,
   non-pipe stdin or timeout fails non-zero.
2. Start timing immediately before `vkQueueSubmit`; stop immediately after
   `vkWaitForFences`.  Submit-to-fence includes GPU upload copies, all compute
   dispatches and the final-output result copy.  CPU map, finite validation,
   file writes, both handshake waits, `vkQueueWaitIdle` drain and stats writing
   are outside the timer.
3. After drain/readback/output/stats and before resource destruction,
   print/flush `DIR10_DRAINED\n` and wait for one raw byte `X` (30 s bounded).
   GPU resources remain alive during this wait.
4. No other stdout line appears before `DIR10_READY`, between READY and
   DRAINED, or before DRAINED; stderr stays empty on success.

### Python interface (`../iir12.py`)

Public final-output interface: `run_full_output`, `run_stream_output`,
`run_fused_output`, `input_arrays`, `final_case`, `encode_input`,
`pack_output`/`unpack_output`/`compare_output`, `compare_f32`,
`effective_coefficients`.

Model/validation helpers: `allocations(mode,...)`, `logical_traffic(mode,...)`,
`local_array_model(...)`, `io_equivalence(...)`, `fssf_plan(strip_rows=167)`,
`sffs_plan(strip_rows=167)` (alias `fssf_plan`),
`schedule_model` and `validate_schedule`,
`validate_allocations`/`validate_measured_stats` (model vs measured
separated), `fused_study`/`dispatch_peak_study`, `failure_conditions` and
`interface_list`.

```python
import iir12
case = iir12.final_case(strip_rows=167)       # 37x341 SFFS primary case
input_blob = iir12.encode_input(case)         # IIR10IN1 raw input
expected = case["expected"]["fused"]          # or ["full"] / ["stream"]
# after GPU run: compare_output(gpu_output_bytes, expected, 37, 341)
```

The DIR-12 pre-registered `fusion-1` plan is **SFFS** (see
`../PLAN-DIR12.md`): `S` = unfused `stream` strip control (5N dispatches), `F`
= only B2/B3 same-column fusion (`fused`, 4N dispatches), order
`S F F S`; each arm is a new process with the same input, same raw final
output wire, same upload/readback, same handshake/timing and unchanged strip
processing order.  The unchanged DIR-11 `full` baseline remains available as
an optional reference mode but is not an SFFS arm.

## Model, spill risk and what is not measured

All numbers below are **static model** values, not device measurements:

* **Dispatch/barrier/submit**: S 5N/5N+3/1 -> fused 4N/4N+3/1.  For 37x341
  B=167: 15/18/1 -> 12/15/1.  For target 7008x4672 B=167: 140/143/1 ->
  112/115/1.
* **Logical plane traffic**: fused phases A1 4P (2 read/2 write), A2 1P
  (1 read), B1 4P (2/2), B23 3P (2 read: strip + old_acc; 1 write: old_acc)
  = 12P (7 read/5 write) vs S 14P (8/6).  Saves 2P = 302,808 B at 37x341
  (302,808/1,048,576 = 0.2888 MiB) and 785,793,024 B = 749.390625 MiB at
  7008x4672.  State traffic is unchanged at 5*(N-1)*state_bytes + 2*bottom
  (27,528 B small; 68,285,952 B target).
* **VkBuffer allocations**: fused adds zero VkBuffer bytes relative to S.
* **Local array: effective lines vs launched invocations, per strip**: there
  are 111 effective column channels (`width*3 = 37*3`) but one `local_size_x =
  64` B23 dispatch launches `ceil(111/64) = 2` workgroups x 64 = 128
  invocations, so 17 launched invocations are idle slots.  Each strip has
  exactly one B23 dispatch (3 dispatches for 37x341 B=167; 28 for target
  7008x4672 B=167).  Effective fstrip amounts per strip at 37x341: main strips
  (167 rows) `111*167 = 18,537` f32 = 74,148 B each; tail strip (7 rows)
  `111*7 = 777` f32 = 3,108 B; total `P = 151,404 B`.  At target B=167:
  329 workgroups x 64 = 21,056 launched invocations (32 idle), main strips
  14,044,032 B each, tail strip (163 rows) 13,707,648 B, total
  `P = 392,896,512 B`.
* **Declared vs conditional device-resident**: the shader declaration is fixed
  `f32 fstrip[167] = 668 B` per invocation (42,752 B per 64-thread workgroup).
  Per B23 dispatch at 37x341: launched declaration `128*668 = 85,504 B`
  (`111*668 = 74,148 B` effective lines, `17*668 = 11,356 B` idle); if only
  used rows were materialized, the tail strip would be `128*28 = 3,584 B`
  launched (`111*28 = 3,108 B` effective, `17*28 = 476 B` idle).  The
  conditional device-resident footprint (private/local memory if `fstrip` is
  materialized off-register) is driver/compiler-managed, is **not** a
  `VkBuffer`/`VkDeviceMemory` allocation, is absent from host stats, and is
  not additive across sequential B23 dispatches: fixed-array max concurrent
  per dispatch is 85,504 B at 37x341 (14,065,408 B target); used-rows-only
  tail footprint is 3,584 B (13,728,512 B target).  Declared capacity and
  device-resident footprint are reported separately in `local_array_model`.
* **Spill 2P is conditional on one complete write+read**: only if each
  effective fstrip element is written exactly once in B2 forward and read
  exactly once in B3 backward through device-backed local memory (no partial
  spill, no register caching of rows, no reload, no coalescing assumption)
  does spill add write P + read P = 2P (302,808 B small; 785,793,024 B target;
  per strip main 148,296 B each and tail 6,216 B at 37x341), exactly
  cancelling the 2P logical saving.  Register-resident extra traffic is 0;
  partial spill traffic is not 2P in general and is unknown without shader
  disassembly/profiler.
* **Register/occupancy risk**: the 167 f32 entries alone are 65.49% of an
  assumed 255-register/thread limit; under an assumed 65,536-register SM and
  ~180 regs/thread, capacity is 5 workgroups/SM = 320/1536 threads (~20.8%).
  However host barriers serialize strips and a 37x341 B23 dispatch launches
  only 2 workgroups (128 threads, 111 effective), so a single-dispatch
  per-SM occupancy illustration is at most 128/1536 = 8.33% if both
  workgroups share one SM, or 64/1536 = 4.17% per single workgroup if split;
  the target dispatch launches 329 workgroups (21,056 invocations, 32 idle).
  These SM/register assumptions are illustrative only, not measured hardware.
  Confirming register allocation/spill and actual device-resident footprint
  requires shader disassembly or a profiler under separate approval.
* **Synchronization/aliasing**: fused keeps the same host inter-command
  barriers, bottom-up carry dependency, single physical carry slot, checkpoint
  read/write order and in-place old-accumulator read-before-write order as S.
  It adds no shared memory, no workgroup barrier and no cross-workgroup spin.
  `schedule_model`/`validate_schedule` strictly require
  `cross_workgroup_sync` to be exactly `bool False` and `in_shader_barriers`
  to be exactly `int 0`; missing fields, `True`, `1` or other types are
  rejected.
  Fused leaves `strip_buffer` holding horizontal values after B23; that content
  is dead and overwritten by the next B1 before any read.
* **Low words/seams**: both S and fused store only `v.x` (f32) in the strip
  forward values (`strip_buffer` vs local `fstrip`); double-float low words
  remain only in the checkpoint/carry state, unchanged from S.  The CPU
  reference tests drop those low words (`drop_forward_state_lo`,
  `drop_backward_carry_lo`) and skip/reset tail/seam rows as counterexamples.
* **Not measured / untested**: glslangValidator compile and SPIR-V validation;
  driver handling of dynamic `fstrip[167]` indexing, register allocation/spill
  and occupancy, declared vs conditional device-resident footprint, partial
  spill traffic, effective 111 vs launched 128 invocations per B23 and 17 idle
  launched slots; GPU bitwise final-output parity; actual stats
  `commands`/`barriers`/`submissions`; submit-to-fence latency (including
  whether the fused dispatch worsens latency); DRAM/L2/local-memory traffic;
  target 7008x4672 execution (host 1,000,000-pixel cap still rejects it);
  `strip_rows > 167` (rejected by fused host/model); any product default,
  admission floor 5496 MiB, high-end imaging or real-photo claim.

## Risks / falsifiers

Any final output binary32 word differing from unfused S or full CPU reference
(including signed zero, tail rows, seams, low-word drop or accumulation-order
change); local-array spill: only one complete single write+read gives the
conditional 2P (>=14P) model, while partial spill or register residency is
not 2P, or latency worse;
missing/extra barrier, wrong dependency/order/tail range; old-accumulator
aliasing or early overwrite; extra full intermediate plane or VkBuffer;
in-shader/cross-workgroup synchronization; `strip_rows > 167`; presenting
model logical traffic, spill estimates or illustrative occupancy as measured
device results; changing product defaults or admission floor.
