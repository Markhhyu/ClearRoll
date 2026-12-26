# DIR-10 standalone Vulkan CPU-parity prototype

This directory is exclusive to the DIR-10 GPU prototype.  It is a small
standalone C++20 + Vulkan compute prototype for one intermediate IIR component:

* `full`: full-frame horizontal-then-vertical baseline (`iir10.py`
  `run_full_component`/`iir_full` arithmetic), including horizontal/vertical
  forward/backward debug planes.
* `stream`: checkpoint + recompute row strips with exact forward checkpoints,
  bottom-forward `xn`, one physical backward carry slot (plus readback log),
  and in-place old-accumulator result (`iir10.py` `run_checkpoint_component`).

One invocation runs exactly one mode.  No dynamic testing or compilation is
performed by the author; the coordinator compiles after CPU and independent
review.

## Files

* `iir10_vulkan.cpp` - standalone host (dynamic Vulkan loader, no Vulkan import
  library; Win32 `LoadLibraryA("vulkan-1.dll")`, POSIX `dlopen` fallback).
* `iir10_horizontal.comp` - horizontal strip/full pass (unused by full=hv
  accumulate in horizontal; accumulation is in vertical as in the engine).
* `iir10_vertical_full.comp` - full-frame vertical forward/backward +
  old-acc mix + debug planes.
* `iir10_vertical_stream.comp` - phases A2 checkpoint, B2 forward recompute,
  B3 backward in-place accumulate.

The shader arithmetic is the same double-float `precise` code as
`spk_iir_h_tiled.comp`/`spk_iir_df_acc.comp`, including the specialization
constant `constant_id = 0` `SPK_FUSED_FMA` and `spk_split_product` fallback.
Unlike the engine's tiled shared-memory horizontal kernel, the prototype uses
one invocation per row-channel/line with sequential bounded loops; state carry
and operation order are identical, while performance is not the target.

## Compile (coordinator, later)

SPIR-V target `vulkan1.1`; names must match `iir10_*.spv` under `--spv-dir`:

```powershell
glslangValidator -V --target-env vulkan1.1 -o iir10_horizontal.spv iir10_horizontal.comp
glslangValidator -V --target-env vulkan1.1 -o iir10_vertical_full.spv iir10_vertical_full.comp
glslangValidator -V --target-env vulkan1.1 -o iir10_vertical_stream.spv iir10_vertical_stream.comp
g++ -std=c++20 -O2 -I <path-to-Vulkan-Headers/include> iir10_vulkan.cpp -o iir10_vulkan.exe
```

No `-lvulkan`/`vulkan-1.lib` link is needed (dynamic loading).  On Linux:
add `-ldl`.  C++20 files are plain C++ (no external libraries beyond the
Vulkan headers and platform loader symbols).

## Run

```text
iir10_vulkan <full|stream> --input <in.bin> --output <out.bin> \
             [--spv-dir <dir>] [--stats <stats.json>]
```

`--spv-dir` defaults to `.`.  Exit code is non-zero for bad input, missing
SPIR-V, adapter/extension failure, Vulkan errors, or a 30-second fence wait
timeout.  It is also non-zero for any controlled-handshake violation (EOF,
wrong byte, non-pipe stdin, 30-second handshake timeout) or on non-Windows,
where controlled mode reports itself unsupported.  Mode is positional and
exactly one mode is executed.

Requires Vulkan 1.1 loader/device and exactly one NVIDIA compute adapter with
Vulkan 1.1 (vendor `0x10de`).  Zero or multiple matching NVIDIA compute adapters
fail closed.  Only a single compute queue is used; transfer copies and compute
share the same command buffer with explicit global memory barriers and a
`VkFence` wait followed by `vkQueueWaitIdle`.

### Controlled parent handshake (Windows, required)

The prototype is launched by the coordinator inside the experiment lock with
stdin and stdout connected to anonymous pipes.  It never submits GPU work or
destroys its GPU resources before the parent releases each gate:

1. After every buffer, pipeline, descriptor, command buffer and upload staging
   resource is allocated/recorded, and strictly before the first
   `vkQueueSubmit`, the host writes exactly one flushed line
   `DIR10_READY\n` to stdout and waits for exactly one raw stdin byte `G`
   (no newline).  The wait uses `PeekNamedPipe`/`ReadFile` polling on Windows
   with a 30-second deadline.  EOF, any other byte, non-pipe stdin, or timeout
   fails immediately with a non-zero exit.
2. Only after `G` does the host start its submission timer and call
   `vkQueueSubmit`, wait on the fence, drain with `vkQueueWaitIdle`, read back
   results, write the output and stats files, and collect heap stats.
3. After submission/drain/readback/output/stats and strictly before resource
   destruction, the host writes exactly one flushed line `DIR10_DRAINED\n` to
   stdout and waits for exactly one raw stdin byte `X` (no newline) with the
   same bounded 30-second `PeekNamedPipe`/`ReadFile` wait.  EOF, any other
   byte, or timeout fails non-zero.  All Vulkan resources remain alive during
   this wait; the parent may inspect output/stats after seeing `DIR10_DRAINED`.
4. After `X`, the host prints its one-line summary and returns; the
   `Prototype` destructor then destroys pipelines/buffers/`VkDeviceMemory` and
   the device/instance.  Neither handshake wait is included in the submission
   timer.  The parent should also enforce its own outer timeout.

No other stdout line is emitted before `DIR10_READY`, between `DIR10_READY`
and `DIR10_DRAINED`, or before `DIR10_DRAINED`; the summary line is printed
only after `X`.  On a successful run stderr remains empty; failures write a
single diagnostic line to stderr and exit non-zero.

Non-Windows builds compile the same host but report controlled mode
unsupported and exit non-zero at startup (they do not print `DIR10_READY`).

## Input file format (`IIR10IN1`, all little-endian)

Fixed header (136 bytes before the two arrays):

| offset | type | field |
| --- | --- | --- |
| 0 | char[8] | `IIR10IN1` |
| 8 | u32 | version = 1 |
| 12 | u32 | width |
| 16 | u32 | height |
| 20 | u32 | strip_rows |
| 24 | u32 | flags |
| 28 | f32[3] | weight R,G,B (already f32 from CPU) |
| 40 | f32[24] | coefficients: channel c at `8*c`: Bhi,Blo,B1hi,B1lo,B2hi,B2lo,B3hi,B3lo |
| 136 | f32[n] | input frame, `n = width*height*3`, index `y*width*3 + x*3 + c` |
| 136+4n | f32[n] | old accumulator, same index |

Total size is exactly `136 + 8*n` bytes.

`flags`:
* bit 0: `fused_fma` (1 = explicit `fma` two_prod, 0 = `spk_split_product`)
* bit 1: active R / channel 0 (effective active)
* bit 2: active G / channel 1
* bit 3: active B / channel 2
* bits 4..31 must be zero.

Limits enforced by host: `1 <= width,height <= 4096`,
`width*height <= 1,000,000`, `1 <= strip_rows <= height`, input file
`<= 128 MiB`, all f32 values finite, exact file size.  Target `37x341`,
`strip_rows=167` or `64` is well inside these limits.

The same input file is valid for both `full` and `stream`.

## Output file format (`IIR10OU1`, all little-endian)

Header after 8-byte magic `IIR10OU1` is 16 little-endian u32 fields:

```text
version, mode(0=full,1=stream), width, height, strip_rows, strip_count,
lines(=width*3), flags, output_count(=n), state_floats(=lines*6),
checkpoint_count, bottom_count, carry_count,
horizontal_count, vertical_forward_count, vertical_backward_count
```

Then arrays in this order:

* `full` (`mode=0`):
  `output[n]`, `horizontal_plane[n]`, `vertical_forward_plane[n]`,
  `vertical_backward_plane[n]`.
  Counts: checkpoint/bottom/carry = 0; horizontal/vf/vb = n.
* `stream` (`mode=1`):
  `output[n]` (the in-place old-accumulator result),
  `forward_checkpoints[(N-1)*state_floats]`,
  `bottom_forward[lines]`,
  `backward_carry_states[(N-1)*state_floats]`.
  Counts: state_floats=`lines*6`; checkpoint_count=carry_count=`N-1`;
  bottom_count=`lines`; horizontal/vf/vb=0.

State layout matches `iir10.py`:
* line index = `x*3 + c`, `lines = width*3`;
* floats per line = 6: `w1_hi,w1_lo,w2_hi,w2_lo,w3_hi,w3_lo` for forward
  checkpoints and `y1_hi,y1_lo,y2_hi,y2_lo,y3_hi,y3_lo` for backward carry;
* `forward_checkpoints` flattened order is target top strip 1..N-1 (same as
  `stream["forward_checkpoints"]` in `iir10.py`);
* `backward_carry_states` flattened order is target strip 0..N-2 (same as
  `stream["backward_carry_states"]` in `iir10.py`); the prototype uses one
  physical `VkBuffer` carry slot for B3 and writes each version to a readback
  log purely for verification;
* `bottom_forward[line]` is the last-row vertical-forward high word; inactive
  lines are written as `0.0` matching the CPU model;
* inactive checkpoints/carry states are zeros.

## Python handoff snippet (generator and reader)

Given a CPU case from `iir10.make_case` (or arrays assembled with the CPU
`iir10.run_full_component`/`run_checkpoint_component`):

```python
import struct

def pack_gpu_input(case):
    w = int(case["width"]); h = int(case["height"])
    strip_rows = int(case["strip_rows"])
    flags = 1 if case.get("fused_fma", True) else 0
    for c, active in enumerate(case["active_effective"]):
        if active:
            flags |= 1 << (1 + c)
    coeffs = [v for ch in case["coefficients"] for v in ch]
    assert len(coeffs) == 24
    frame = case["frames"]["input"]
    old_acc = case["frames"]["old_acc"]
    n = w * h * 3
    assert len(frame) == n and len(old_acc) == n
    out = bytearray(b"IIR10IN1")
    out += struct.pack("<IIIII", 1, w, h, strip_rows, flags)
    out += struct.pack("<3f", *case["weight"])
    out += struct.pack("<24f", *coeffs)
    out += struct.pack(f"<{n}f", *frame)
    out += struct.pack(f"<{n}f", *old_acc)
    return bytes(out)

def unpack_gpu_output(data):
    assert data[:8] == b"IIR10OU1"
    fields = struct.unpack_from("<16I", data, 8)
    (version, mode, w, h, strip_rows, strip_count, lines, flags,
     out_count, state_floats, cp_count, bottom_count, carry_count,
     horiz_count, vf_count, vb_count) = fields
    pos = 8 + 16 * 4
    def take(count):
        nonlocal pos
        vals = list(struct.unpack_from(f"<{count}f", data, pos))
        pos += 4 * count
        return vals
    result = dict(version=version, mode=mode, width=w, height=h,
                  strip_rows=strip_rows, strip_count=strip_count,
                  lines=lines, flags=flags, output=take(out_count))
    if mode == 0:
        result["horizontal_plane"] = take(horiz_count)
        result["vertical_forward_plane"] = take(vf_count)
        result["vertical_backward_plane"] = take(vb_count)
    else:
        result["checkpoints"] = take(cp_count * state_floats)
        result["bottom_forward"] = take(bottom_count)
        result["backward_carry"] = take(carry_count * state_floats)
    assert pos == len(data)
    return result
```

Acceptance should compare output arrays bitwise (float32 bits) against the CPU
`iir10` full/stream arrays; for `stream` also compare the flattened checkpoint,
bottom-forward and backward-carry state arrays.  Stats JSON records per-buffer
allocation sizes and actual `VkDeviceMemory` peak (`device_memory_peak_bytes`,
`device_local_peak_bytes`), optional `VK_EXT_memory_budget` `heapUsage` per
heap, and elapsed time between `vkQueueSubmit` and `vkWaitForFences`.

## Timing, memory, and risks / unverified items

* Each logical device buffer is allocated in its own `VkDeviceMemory` with
  `VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT`; input/output readback and upload
  staging are separate host-visible+coherent allocations, also tracked in the
  peak and allocation JSON list.  No staging memory is aliased with compute
  buffers.
* `VK_EXT_memory_budget` is enabled only if the device advertises it and the
  headers define it; stats then include `heap_usage_bytes`/`heap_budget_bytes`
  for every heap.  Otherwise the fields are `null` and
  `heap_usage_supported=false`.
* Timing boundary: `std::chrono::steady_clock` starts immediately after the
  `DIR10_READY`/`G` handshake and immediately before `vkQueueSubmit`, and stops
  immediately after `vkWaitForFences` returns.  The `G` and `X` handshake waits
  are outside the timer, as are `vkQueueWaitIdle` drain, readback mapping,
  output/stats writing and `DIR10_DRAINED`/`X`.  The command buffer includes the
  upload copies, compute dispatches and readback copies.  This is a
  whole-submission boundary, not a pure compute timestamp query; add timestamp
  queries if isolated dispatch timing is later required.
* All shader loops are bounded by validated `width`, `height`, `rows` and
  `strip_rows`; input/output/state indices are checked by construction and host
  dimension/pixel caps.  Fence wait timeout is 30 seconds; on timeout the
  process exits non-zero without driver teardown waits.
* Old accumulator is read then overwritten per pixel in B3 (in-place); input
  frame and old accumulator are separate device buffers.  Full mode reads old
  accumulator into a separate output buffer.
* Not yet compiled or executed (static-only task); shader `fma`/`precise`
  support and SPIR-V specialization binding are based on the existing engine
  shaders.  Compute queue transfer support, driver memory type selection,
  `VK_EXT_memory_budget` availability and any validation-layer requirements
  are unverified until the coordinator builds and runs.
* Host file format assumes little-endian host for readback float bytes
  (Windows/Linux x86_64); target large images (7008x4672) are intentionally
  rejected by the 1,000,000-pixel cap until small-image parity is accepted.
* The host rejects non-finite input values and validates every readback array
  (output, debug planes, checkpoints, bottom seed, backward carry) as finite
  before writing the output file; a GPU overflow/inf result exits non-zero
  before `DIR10_DRAINED`.  The CPU `iir10.py` uses strict binary32 narrowing
  and rejects non-finite intermediates, coefficients, states and outputs.
