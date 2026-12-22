# DIR-14 · 37×341 FP32 IIR offline preparation tool (iir14)

Version: tree `98a1dab`.  Scope: synthetic 37×341 FP32 only.  This directory
does **not** modify product, old evidence, old files, or `test_oracle14.py`
(independent Codex owns that file).  All dynamic work (compile, tests, GPU,
timing) is executed by the coordinator under `experiment_gate.py` with the
original double locks; the authoring task runs no dynamic command.

## Files and role

| file | role |
| --- | --- |
| `iir14_gpu.py` | offline `prepare`, pure `build_commands`, offline CPU/input/endpoint/stats helpers, `interface`; **no subprocess, no bare run/build/verify CLI, no GPU/device entry** |
| `iir14_caps.cpp` | capability-probe source compiled/run only by the coordinator under the gate (`maxComputeSharedMemorySize`, unique NVIDIA Vulkan 1.1 compute adapter, `PFN_##name` loading) |
| `test_iir14.py` | pure offline tests and the `_fake_stats` review helper (`iir14/test_iir14._fake_stats`) |
| `interface.json` | static mirror of `iir14_gpu.py interface` |
| `README.md` | this file |

GPU execution belongs exclusively to the coordinator's `capture_vk10` flow
with DIR-10 guard, double locks, forward/reverse independent processes and
stop-on-first-error.  This tool never launches a host, compiler, caps probe
or GPU.

## Arms and frozen I1 baseline

Input is the synthetic mixed FP32 case (`width=37`, `height=341`,
`pattern="mixed"`, `seed=2026`, default sigmas/active/weight, fused FMA) from
`iir11.input_arrays`; each arm changes only the `IIR10IN1` header
`strip_rows` field.  The locked wire source header is B=167 (`base_strip_rows`
in `input_spec`); the frozen I1 unfused baseline arm is **B=128**
(`baseline_arm_strip_rows`).  CPU reference is `iir11.run_full_output` (full
horizontal-then-vertical, `full_hv`), packed as raw little-endian f32.

| arm | required | mode | B | storage | shared B/workgroup | N | commands | barriers |
| --- | --- | --- | ---: | --- | ---: | ---: | ---: | ---: |
| `unfused_baseline` | yes | stream | 128 | none | 0 | 3 | 15 | 18 |
| `fused_b128_private` | yes | fused | 128 | private | 0 | 3 | 12 | 15 |
| `fused_b128_shared` | yes | fused | 128 | shared | 32,768 | 3 | 12 | 15 |
| `fused_b167_private` | yes | fused | 167 | private | 0 | 3 | 12 | 15 |
| `fused_b64_shared` | optional | fused | 64 | shared | 16,384 | 6 | 24 | 27 |
| `fused_b96_shared` | optional | fused | 96 | shared | 24,576 | 4 | 16 | 19 |

All arms launch 2 workgroups x 64 = 128 invocations with 111 effective column
channels; shared arrays use 256 x B bytes per workgroup.  `prepare` lists all
arms; the coordinator's capture applies device
`maxComputeSharedMemorySize` gating and must run every capability-allowed
shared arm (no optional skip).  B=167 shared (42,752 B) is intentionally not
an arm.

## Offline commands (working directory: `scripts/inference-study/isnet/vram`)

```powershell
# 1. CPU-only prepare (no compiler/GPU/subprocess): writes
#    input_b{64,96,128,167}.bin, expected.bin, per-arm shader sources,
#    manifest.json with build_plan and run_plan.
python -B iir14/iir14_gpu.py prepare --out <OUT>

# 2. Pure offline compile command list (no subprocess in the tool).
#    Call from Python; g++ commands include WinLibs static flags
#    -static -static-libgcc -static-libstdc++.
python -B -c "import sys; sys.path.insert(0, 'iir14'); import iir14_gpu as g, json; print(json.dumps(g.build_commands('<OUT>/manifest.json', '<VULKAN_INCLUDE>', glslang='glslangValidator', gxx='g++'), indent=2))"

# 3. Coordinator runs the listed compiles and capture_vk10 per-arm host
#    processes under the gate/DIR-10 guard.  Each arm is one independent
#    reused-host process; argv and handshake are in manifest.run_plan:
#      DIR10_READY\n -> write G -> DIR10_DRAINED\n -> write X -> exit 0
#    Outputs: arms/<arm>/output.bin, stats.json (host_stats), plus timing.json
#    as required by the coordinator's capture/evidence path.

# 4. Pure offline tests (no compiler/GPU/subprocess/network):
python -B -m unittest iir14.test_iir14

# 5. Static interface:
python -B iir14/iir14_gpu.py interface
```

`build_commands(manifest_path, vulkan_include, vram_root=None,
glslang='glslangValidator', gxx='g++')` returns host/caps compile commands
and per-arm isolated SPIR-V commands.  The host/caps g++ commands include
`-std=c++20 -O2 -static -static-libgcc -static-libstdc++ -I <include>` for
WinLibs static linking; runtime execution is exclusively the coordinator's
`capture_vk10`.

## Offline functions kept for independent review

`iir14_gpu.py` keeps only offline helpers: `sha256_bytes`, `sha256_file`,
`input_spec`, `arm_definitions`, `parse_input_wire`, `cpu_reference`,
`select_arms`, `endpoint_tail_report` (endpoints, seams, tail), `validate_arm_stats`
(host stats commands/barriers/submissions/allocations/heaps/timing), `prepare`,
`build_commands` and `interface_payload`.  `test_iir14._fake_stats(arm)`
builds a DIR-12-model-valid host stats object for independent checks.

`prepare` writes per-arm inputs (37,851 FP32 words; only header `strip_rows`
changes), CPU `full_hv` expected output, shader sources via
`iir13.shader_source`, and a manifest with per-arm schedule/geometry and
`run_plan` handshake tokens (`DIR10_READY\n`/`G`/`DIR10_DRAINED\n`/`X`) and
argv.  `validate_arm_stats` checks actual commands/barriers/submissions,
allocation layout/peaks, heaps and timing boundary; it does not infer real
spill, occupancy, DRAM bandwidth or device benefit.

## Limits

* Authoring only here; no dynamic command, compiler, test, GPU, network,
  private evidence, product edit, old-file edit, dispatch or commit was
  performed in this task.
* No subprocess, bare run/build/verify CLI, or device entry remains in
  `iir14_gpu.py`; the coordinator's `capture_vk10` owns execution and DIR-10
  guard.
* Synthetic 37×341 FP32 only; no claim of real register allocation/spill,
  shared-memory occupancy, DRAM bandwidth, global memory peak or device
  benefit.
* Capability-gated shared arms: the coordinator must not skip shared arms the
  probed device limit allows; unavailable shared arms are not silently
  treated as passing.
