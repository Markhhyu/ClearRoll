"""DIR-13 strip-height study and dedicated fstrip array generator.

This module is the isolated DIR-13 derivative of ``iir12.py``.  It reuses the
DIR-12 CPU double-float reference, final-output wire codec, comparison,
allocation/schedule model and the unchanged ``iir12_vulkan.cpp`` host instead
of copying them.  The new static deliverables are:

* strip-height study for B in (32, 64, 96, 128, 167): S/F dispatch, barrier,
  logical full-plane, state, allocation and register/shared-memory pressure;
* a dedicated compile-time array shader transformation under ``iir13/``:
  ``shader_source(B, "private")`` emits an exact-size private ``float
  fstrip[B]`` variant and ``shader_source(B, "shared")`` emits an exact-size
  on-chip shared-array variant ``shared float fstrip_shared[64*B]``; both keep
  the iir12 arithmetic/state/barrier body unchanged;
* synthetic counterexamples and validation for capacity mismatch, shared
  stride aliasing/out-of-bounds, tails/seams/endpoints, low words, old
  accumulator aliasing and barriers.

Everything here is a static model/authoring deliverable.  No compiler, GPU,
test, network, commit or old-file modification is performed by this module's
authoring task.  Array capacity, shared-memory size, SPIR-V text and occupancy
illustrations are not evidence of real register allocation or local-memory
spill; see ``strip_height_study()``, ``interface_list()`` and README.md.
"""

from __future__ import annotations

import os

import iir11
import iir12


WIDTH, HEIGHT = iir12.WIDTH, iir12.HEIGHT  # 37, 341
PRIMARY_STRIP = iir12.PRIMARY_STRIP  # 167
STRIPS = iir12.STRIPS  # (167, 64)
TARGET_DIMS = iir12.TARGET_DIMS  # (7008, 4672)
TARGET_P_BYTES = iir12.TARGET_P_BYTES
TARGET_P_MIB = iir12.TARGET_P_MIB
STRIP_HEIGHTS = (32, 64, 96, 128, 167)
MAX_FUSED_ROWS = iir12.MAX_FUSED_ROWS  # 167
SEED = iir12.SEED
SIGMAS = iir12.SIGMAS
ACTIVE = iir12.ACTIVE
WEIGHT = iir12.WEIGHT
FUSED_FMA = iir12.FUSED_FMA
ADMISSION_FLOOR_MIB = iir12.ADMISSION_FLOOR_MIB
TIMING_BOUNDARY = iir12.TIMING_BOUNDARY
FIVE_NODE_SCOPE = iir12.FIVE_NODE_SCOPE
PLAN_ORDER = iir12.PLAN_ORDER
STORAGE_VARIANTS = ("private", "shared")
PLAN_NAME = "SFFS"
WORKGROUP_SIZE = 64
SHARED_LIMIT_VULKAN_MIN = 16384
SHARED_LIMIT_TYPICAL_NVIDIA = 49152  # illustrative only, not device queried
ASSUMED_MAX_REGISTERS_PER_THREAD = 255
ASSUMED_REGISTERS_PER_SM = 65536
ASSUMED_MAX_THREADS_PER_SM = 1536
REGISTER_OVERHEAD_PER_THREAD = 13  # illustrative non-array temporaries
TEMPLATE_RELATIVE = os.path.join("iir13", "iir13_vertical_fused.template.comp")
TEMPLATE_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), TEMPLATE_RELATIVE)

# Reused unchanged from DIR-12/DIR-11.
f32 = iir12.f32
compare_f32 = iir12.compare_f32
effective_coefficients = iir12.effective_coefficients
encode_input = iir12.encode_input
pack_output = iir12.pack_output
unpack_output = iir12.unpack_output
compare_output = iir12.compare_output
run_full_output = iir12.run_full_output
run_stream_output = iir12.run_stream_output
run_fused_output = iir12.run_fused_output
_run_fused_component = iir12._run_fused_component
input_arrays = iir12.input_arrays
final_case = iir12.final_case
mix_accumulate = iir12.mix_accumulate
_FAULTS = iir12._FAULTS


def _validate_strip_height(strip_rows) -> int:
    if type(strip_rows) is not int or not 1 <= strip_rows <= MAX_FUSED_ROWS:
        raise ValueError("strip_rows must be an int in 1..167")
    return strip_rows


def _validate_storage(storage: str) -> str:
    if storage not in STORAGE_VARIANTS:
        raise ValueError("storage must be private or shared")
    return storage


def strip_geometry(strip_rows=167, width=WIDTH, height=HEIGHT) -> dict:
    """Geometry/state/allocation summary for one strip height (model)."""
    strip_rows = _validate_strip_height(strip_rows)
    strip_rows = iir11._validate_strip_rows(strip_rows, height)
    g = dict(iir11._geometry(width, height, strip_rows))
    g["rows_per_strip"] = (
        [strip_rows] * (g["strip_count"] - 1) + [g["last_strip_rows"]])
    g["b23_dispatches_per_strip"] = 1
    g["b23_dispatch_count"] = g["strip_count"]
    g["effective_column_channels"] = g["lines"]
    g["effective"] = g["lines"]
    g["state_floats_per_line"] = 6
    g["state_bytes_per_line"] = 6 * 4  # 24 B per line
    g["state_bytes_all_lines"] = g["state_bytes"]  # 111*24 = 2664 B small
    g["state_bytes_per_checkpoint"] = g["state_bytes"]
    g["workgroups_per_b23"] = (
        g["lines"] + WORKGROUP_SIZE - 1) // WORKGROUP_SIZE
    g["launched_invocations_per_b23"] = (
        g["workgroups_per_b23"] * WORKGROUP_SIZE)
    g["idle_launched_invocations_per_b23"] = (
        g["launched_invocations_per_b23"] - g["lines"])
    g["launched"] = g["launched_invocations_per_b23"]
    return g


def host_contract() -> dict:
    """Unchanged iir12 host reuse contract for generated per-height shaders."""
    return {
        "model_only": True,
        "compiled": False,
        "device_measured": False,
        "reused_host": "scripts/inference-study/isnet/vram/iir12/iir12_vulkan.cpp",
        "reused_host_modes": ["full", "stream", "fused"],
        "unfused_control_mode": "stream",
        "fused_mode": "fused",
        "reused_shaders": [
            "iir11_horizontal.spv",
            "iir11_vertical_full.spv",
            "iir11_vertical_stream.spv",
        ],
        "generated_shader_spv_name": "iir12_vertical_fused.spv",
        "host_strip_rows_limit": MAX_FUSED_ROWS,
        "host_rejects_strip_rows_above_167": True,
        "input_wire": "IIR10IN1 unchanged",
        "output_wire": "raw little-endian f32[n] unchanged",
        "handshake": ["DIR10_READY", "G", "DIR10_DRAINED", "X"],
        "timing_boundary": iir12.TIMING_BOUNDARY,
        "commands": {"full": 2, "stream": "5*N", "fused": "4*N"},
        "barriers": "commands + 3",
        "submissions": 1,
        "allocations": "fused uses the identical VkBuffer list as stream",
        "generated_shader_usage": (
            "call shader_source(B, storage), write the generated GLSL into an "
            "isolated build directory, compile it to the directory's "
            "iir12_vertical_fused.spv together with the three reused iir11 "
            "SPIR-V files, then invoke the unchanged iir12 host in fused mode "
            "with input strip_rows == B (B <= 167); run the unchanged stream "
            "mode with the same input as the unfused control"),
        "compile_command_template": (
            "glslangValidator -V --target-env vulkan1.1 -o "
            "<isolated-spv-dir>/iir12_vertical_fused.spv "
            "<generated-source.comp>"),
        "no_old_file_modification": True,
        "product_default_changed": False,
    }


def _template_text() -> str:
    with open(TEMPLATE_PATH, "r", encoding="utf-8") as handle:
        return handle.read()


def _replace_block(text: str, begin: str, end: str, content: str) -> str:
    start = text.index(begin)
    stop = text.index(end, start)
    if text.count(begin) != 1 or text.count(end) != 1:
        raise ValueError("template marker must appear exactly once: " + begin)
    head = text[:start + len(begin)]
    tail = text[stop:]
    return head + "\n" + content + "\n" + tail


def shader_config(strip_rows, storage="private") -> dict:
    """Declarative config for one generated dedicated-array shader."""
    strip_rows = _validate_strip_height(strip_rows)
    storage = _validate_storage(storage)
    elements_per_invocation = strip_rows
    bytes_per_invocation = elements_per_invocation * 4
    bytes_per_workgroup = WORKGROUP_SIZE * bytes_per_invocation
    if storage == "private":
        array_decl = "float fstrip[%d];" % strip_rows
        array_elements = elements_per_invocation
        access_expr = "fstrip[ry]"
        shared_bytes = 0
    else:
        array_elements = WORKGROUP_SIZE * strip_rows
        array_decl = "shared float fstrip_shared[%d];" % array_elements
        access_expr = (
            "fstrip_shared[gl_LocalInvocationID.x * %du + (ry)]" % strip_rows)
        shared_bytes = bytes_per_workgroup
    return {
        "model_only": True,
        "compiled": False,
        "device_measured": False,
        "strip_rows": strip_rows,
        "storage": storage,
        "rows_macro": "%du" % strip_rows,
        "elements_per_invocation": elements_per_invocation,
        "array_elements": array_elements,
        "array_decl": array_decl,
        "access_expr": access_expr,
        "bytes_per_invocation": bytes_per_invocation,
        "bytes_per_workgroup": bytes_per_workgroup,
        "shared_memory_bytes_per_workgroup": shared_bytes,
        "workgroup_size": WORKGROUP_SIZE,
        "in_shader_barriers": 0,
        "cross_workgroup_sync": False,
        "needs_workgroup_barrier": False,
        "shared_memory_used": storage == "shared",
    }


def shader_source(strip_rows, storage="private") -> str:
    """Generate compilable GLSL for exact-size dedicated fstrip array B."""
    strip_rows = _validate_strip_height(strip_rows)
    storage = _validate_storage(storage)
    text = _template_text()
    if storage == "private":
        config = (
            "#define IIR13_FSTRIP_ROWS %du\n"
            "#define IIR13_FSTRIP_AT(ry) fstrip[ry]" % strip_rows)
        global_decl = "// private fstrip[%d] declared in main" % strip_rows
        local_decl = "    float fstrip[%d];" % strip_rows
    else:
        total = WORKGROUP_SIZE * strip_rows
        config = (
            "#define IIR13_FSTRIP_ROWS %du\n"
            "#define IIR13_FSTRIP_AT(ry) fstrip_shared["
            "gl_LocalInvocationID.x * %du + (ry)]"
            % (strip_rows, strip_rows))
        global_decl = "shared float fstrip_shared[%d];" % total
        local_decl = "    // fstrip_shared declared at global shared scope"
    text = _replace_block(
        text, "// IIR13_BEGIN_CONFIG", "// IIR13_END_CONFIG", config)
    text = _replace_block(
        text, "// IIR13_BEGIN_GLOBAL_DECL", "// IIR13_END_GLOBAL_DECL",
        global_decl)
    text = _replace_block(
        text, "// IIR13_BEGIN_LOCAL_DECL", "// IIR13_END_LOCAL_DECL",
        local_decl)
    return text


def write_shader_source(path, strip_rows, storage="private") -> dict:
    """Write one generated shader source to a coordinator-chosen path."""
    source = shader_source(strip_rows, storage)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(source)
    return {
        "path": path,
        "strip_rows": strip_rows,
        "storage": storage,
        "bytes": len(source.encode("utf-8")),
        "model_only": True,
        "compiled": False,
        "device_measured": False,
    }


def shader_manifest(strip_rows=None) -> dict:
    """Per-height/per-storage shader source manifest for the coordinator."""
    if strip_rows is None:
        heights = STRIP_HEIGHTS
    else:
        heights = (_validate_strip_height(strip_rows),)
    entries = []
    for rows in heights:
        for storage in STORAGE_VARIANTS:
            cfg = shader_config(rows, storage)
            entries.append({
                "strip_rows": rows,
                "storage": storage,
                "source_name": "iir13_vertical_fused_B%d_%s.comp"
                               % (rows, storage),
                "spv_name": "iir12_vertical_fused.spv",
                "isolated_spv_dir_hint": "iir13-build/B%d/%s/"
                                         % (rows, storage),
                "array_decl": cfg["array_decl"],
                "array_elements": cfg["array_elements"],
                "bytes_per_invocation": cfg["bytes_per_invocation"],
                "bytes_per_workgroup": cfg["bytes_per_workgroup"],
                "shared_memory_bytes_per_workgroup":
                    cfg["shared_memory_bytes_per_workgroup"],
                "fits_vulkan_min_16k_block_limit": (
                    cfg["shared_memory_bytes_per_workgroup"]
                    <= SHARED_LIMIT_VULKAN_MIN
                    if storage == "shared" else None),
                "fits_illustrative_48k_nvidia_limit": (
                    cfg["shared_memory_bytes_per_workgroup"]
                    <= SHARED_LIMIT_TYPICAL_NVIDIA
                    if storage == "shared" else None),
                "fits_illustrative_32k_limit": (
                    cfg["shared_memory_bytes_per_workgroup"] <= 32768
                    if storage == "shared" else None),
                "cannot_run_under_32k_shared_limit": (
                    cfg["shared_memory_bytes_per_workgroup"] > 32768
                    if storage == "shared" else None),
                "required_shared_limit_bytes": (
                    cfg["shared_memory_bytes_per_workgroup"]
                    if storage == "shared" else None),
                "requires_device_shared_limit_query": (
                    storage == "shared"
                    and cfg["shared_memory_bytes_per_workgroup"]
                    > SHARED_LIMIT_VULKAN_MIN),
                "host_mode": "fused",
                "host_spv_dir_requires_reused_iir11_spv": True,
                "source_generator": "iir13.shader_source(strip_rows, storage)",
                "compile_command_template": (
                    "glslangValidator -V --target-env vulkan1.1 -o "
                    "<isolated-spv-dir>/iir12_vertical_fused.spv <source>"),
                "model_only": True,
                "compiled": False,
                "device_measured": False,
            })
    return {
        "model_only": True,
        "compiled": False,
        "device_measured": False,
        "strip_heights": list(heights),
        "storage_variants": list(STORAGE_VARIANTS),
        "template_path": "iir13/iir13_vertical_fused.template.comp",
        "entries": entries,
        "host_contract": host_contract(),
    }


def shared_array_layout(strip_rows, stride=None) -> dict:
    """Shared-array slice layout and synthetic aliasing/OOB counterexample."""
    strip_rows = _validate_strip_height(strip_rows)
    if stride is None:
        stride = strip_rows
    if type(stride) is not int or stride <= 0:
        raise ValueError("stride must be a positive int")
    elements = WORKGROUP_SIZE * strip_rows
    bytes_per_workgroup = elements * 4
    max_index = (WORKGROUP_SIZE - 1) * stride + (strip_rows - 1)
    overlap = stride < strip_rows
    out_of_bounds = max_index >= elements
    valid = (stride == strip_rows)
    return {
        "model_only": True,
        "strip_rows": strip_rows,
        "workgroup_size": WORKGROUP_SIZE,
        "stride": stride,
        "required_stride": strip_rows,
        "array_elements": elements,
        "bytes_per_workgroup": bytes_per_workgroup,
        "index_formula": "local_id * %d + ry" % stride,
        "max_index": max_index,
        "slices_disjoint": not overlap,
        "overlap_counterexample": overlap,
        "out_of_bounds_counterexample": out_of_bounds,
        "valid": valid,
        "synthetic_fault": (
            None if valid
            else ("stride_less_than_strip_rows_aliases_invocations"
                  if overlap else "stride_greater_than_strip_rows_out_of_bounds")),
    }


def validate_shader_request(strip_rows, storage="private", *,
                            input_strip_rows=None, shader_capacity=None,
                            shared_stride=None) -> dict:
    """Require input strip_rows == dedicated B and reject mismatch/stride."""
    errors = []
    try:
        rows = _validate_strip_height(strip_rows)
    except ValueError:
        return {"ok": False, "errors": ["invalid_strip_rows"]}
    if storage not in STORAGE_VARIANTS:
        errors.append("invalid_storage")
    if input_strip_rows is not None:
        if (type(input_strip_rows) is not int
                or not 1 <= input_strip_rows <= MAX_FUSED_ROWS):
            errors.append("invalid_input_strip_rows")
        elif input_strip_rows > rows:
            errors.append("input_strip_rows_exceeds_shader_capacity")
        elif input_strip_rows < rows:
            errors.append("input_strip_rows_below_shader_capacity")
    if shader_capacity is not None:
        if type(shader_capacity) is not int or shader_capacity != rows:
            errors.append("shader_capacity_not_dedicated_exact_B")
    if storage == "shared" and shared_stride is not None:
        layout = shared_array_layout(rows, shared_stride)
        if not layout["valid"]:
            errors.append("shared_stride_alias_or_oob")
    return {
        "ok": not errors,
        "errors": errors,
        "strip_rows": rows,
        "storage": storage,
        "input_strip_rows": input_strip_rows,
        "shader_capacity": shader_capacity,
        "shared_stride": shared_stride,
        "model_only": True,
        "compiled": False,
        "device_measured": False,
    }


def array_model(strip_rows, width=WIDTH, height=HEIGHT,
                storage="private") -> dict:
    """Model dedicated fstrip array capacity, occupancy and spill conditions."""
    strip_rows = _validate_strip_height(strip_rows)
    storage = _validate_storage(storage)
    g = strip_geometry(strip_rows, width, height)
    lines = g["lines"]
    p = g["p_bytes"]
    workgroup = WORKGROUP_SIZE
    workgroups_per_b23 = g["workgroups_per_b23"]
    launched = g["launched_invocations_per_b23"]
    idle = g["idle_launched_invocations_per_b23"]
    strip_count = g["strip_count"]
    rows_per_strip = g["rows_per_strip"]
    bytes_per_invocation = strip_rows * 4
    bytes_per_workgroup = workgroup * bytes_per_invocation
    declared_launched_per_b23 = launched * bytes_per_invocation
    declared_effective_per_b23 = lines * bytes_per_invocation
    declared_idle_per_b23 = idle * bytes_per_invocation
    used_launched_per_b23 = launched * bytes_per_invocation
    used_effective_per_b23 = lines * bytes_per_invocation
    used_idle_per_b23 = idle * bytes_per_invocation
    used_launched_all_strips = launched * height * 4
    used_effective_all_strips = lines * height * 4
    used_idle_all_strips = idle * height * 4
    is_private = storage == "private"
    strips = []
    spill_per_strip = []
    for index, rows in enumerate(rows_per_strip):
        effective_elements = lines * rows
        effective_bytes = effective_elements * 4
        spill_per_strip.append(2 * effective_bytes)
        used_launched = launched * rows * 4
        used_effective = lines * rows * 4
        used_idle = idle * rows * 4
        strips.append({
            "strip_index": index,
            "y0": index * strip_rows,
            "rows": rows,
            "is_tail": index == strip_count - 1,
            "b23_dispatches": 1,
            "workgroups_launched": workgroups_per_b23,
            "invocations_launched": launched,
            "effective_column_channels": lines,
            "idle_launched_invocations": idle,
            "effective_fstrip_elements": effective_elements,
            "effective_fstrip_bytes": effective_bytes,
            "declared_bytes_launched": declared_launched_per_b23,
            "declared_bytes_effective": declared_effective_per_b23,
            "declared_bytes_idle": declared_idle_per_b23,
            "used_rows_bytes_launched": used_launched,
            "used_rows_bytes_effective": used_effective,
            "used_rows_bytes_idle": used_idle,
            "spill_write_read_bytes_under_complete_write_read_once":
                2 * effective_bytes if is_private else 0,
            "device_local_spill_bytes_under_condition":
                2 * effective_bytes if is_private else 0,
            "shared_memory_write_bytes_under_condition":
                0 if is_private else effective_bytes,
            "shared_memory_write_read_bytes_under_condition":
                0 if is_private else 2 * effective_bytes,
            "device_resident_bytes_if_materialized_launched":
                (declared_launched_per_b23 if storage == "private"
                 else workgroups_per_b23 * bytes_per_workgroup),
        })
    spill_condition = (
        "each effective fstrip element is written exactly once in B2 forward "
        "and read exactly once in B3 backward through the dedicated array; "
        "for private storage this is device-backed local memory (complete "
        "single write+read) giving conditional 2P device local-memory spill; "
        "for shared storage device local-memory spill is 0 under the on-chip "
        "shared allocation assumption, while the on-chip shared write+read is "
        "2P shared-memory traffic (not device spill) conditional on the "
        "shared allocation succeeding; partial spill, register caching, "
        "compiler fallback, reload or coalescing are not 2P and require "
        "disassembly/profiler")
    if storage == "private":
        spill_model = {
            "conditional": True,
            "measured": False,
            "not_dram_measurement": True,
            "condition": spill_condition,
            "write_bytes_under_condition": p,
            "read_bytes_under_condition": p,
            "write_read_total_bytes_under_condition": 2 * p,
            "planes_under_condition": 2,
            "effective_logical_planes_under_condition": 14,
            "cancels_2p_logical_saving_under_condition": True,
            "per_strip_write_bytes_under_condition": [
                value // 2 for value in spill_per_strip],
            "per_strip_write_read_bytes_under_condition": spill_per_strip,
            "per_strip_device_spill_write_read_bytes_under_condition":
                spill_per_strip,
            "per_strip_shared_memory_write_bytes_under_condition":
                [0] * strip_count,
            "per_strip_shared_memory_write_read_bytes_under_condition":
                [0] * strip_count,
            "register_resident_extra_traffic_bytes": 0,
            "partial_spill_traffic_bytes": None,
            "shared_memory_write_bytes_under_condition": 0,
            "shared_memory_read_bytes_under_condition": 0,
            "device_traffic_from_array_bytes_under_condition": 2 * p,
            "partial_spill_note": "not equal to 2P in general; unknown "
                                  "without compiler disassembly or profiler",
        }
    else:
        spill_model = {
            "conditional": True,
            "measured": False,
            "not_dram_measurement": True,
            "condition": spill_condition,
            "write_bytes_under_condition": 0,
            "read_bytes_under_condition": 0,
            "write_read_total_bytes_under_condition": 0,
            "planes_under_condition": 0,
            "effective_logical_planes_under_condition": 12,
            "cancels_2p_logical_saving_under_condition": False,
            "per_strip_write_bytes_under_condition": [0] * strip_count,
            "per_strip_write_read_bytes_under_condition": [0] * strip_count,
            "per_strip_device_spill_write_read_bytes_under_condition":
                [0] * strip_count,
            "per_strip_shared_memory_write_bytes_under_condition": [
                value // 2 for value in spill_per_strip],
            "per_strip_shared_memory_write_read_bytes_under_condition":
                spill_per_strip,
            "register_resident_extra_traffic_bytes": 0,
            "partial_spill_traffic_bytes": None,
            "shared_memory_write_bytes_under_condition": p,
            "shared_memory_read_bytes_under_condition": p,
            "device_traffic_from_array_bytes_under_condition": 0,
            "partial_spill_note": "shared array avoids private local-memory "
                                  "spill only if the shared allocation succeeds "
                                  "and the compiler does not fall back/spill; "
                                  "shared capacity/occupancy/bank behavior is "
                                  "unmeasured and not inferred from SPIR-V",
        }
    if storage == "private":
        array_registers = strip_rows
        total_regs_thread = strip_rows + REGISTER_OVERHEAD_PER_THREAD
        regs_workgroup = workgroup * total_regs_thread
        reg_workgroups_sm = ASSUMED_REGISTERS_PER_SM // regs_workgroup
        reg_threads_sm = min(
            reg_workgroups_sm * workgroup, ASSUMED_MAX_THREADS_PER_SM)
        register_risk = {
            "model_only": True,
            "measured": False,
            "array_registers_if_no_spill": array_registers,
            "array_register_fraction_of_limit": round(
                array_registers / float(ASSUMED_MAX_REGISTERS_PER_THREAD), 6),
            "assumed_max_registers_per_thread":
                ASSUMED_MAX_REGISTERS_PER_THREAD,
            "assumed_registers_per_sm": ASSUMED_REGISTERS_PER_SM,
            "assumed_max_threads_per_sm": ASSUMED_MAX_THREADS_PER_SM,
            "illustrative_register_overhead_per_thread":
                REGISTER_OVERHEAD_PER_THREAD,
            "illustrative_total_registers_per_thread": total_regs_thread,
            "illustrative_registers_per_workgroup": regs_workgroup,
            "illustrative_workgroups_per_sm": reg_workgroups_sm,
            "illustrative_active_threads_per_sm": reg_threads_sm,
            "illustrative_occupancy_fraction": round(
                reg_threads_sm / float(ASSUMED_MAX_THREADS_PER_SM), 6),
            "illustrative_single_dispatch_threads": launched,
            "illustrative_single_dispatch_occupancy_if_one_sm_fraction":
                round(min(launched, reg_threads_sm,
                          ASSUMED_MAX_THREADS_PER_SM)
                      / float(ASSUMED_MAX_THREADS_PER_SM), 6),
            "illustrative_single_workgroup_occupancy_fraction":
                round(min(workgroup, ASSUMED_MAX_THREADS_PER_SM)
                      / float(ASSUMED_MAX_THREADS_PER_SM), 6),
            "note": "illustrative register/occupancy assumptions only, not "
                    "measured hardware; exact-size array B lowers declared "
                    "capacity/register count versus fixed 167 but dynamic "
                    "indexing may still spill to local memory",
        }
        device_resident = {
            "conditional": True,
            "measured": False,
            "in_vkdevicememory_stats": False,
            "note": "private fstrip[B] is driver/compiler-managed if "
                    "materialized off-register; not a VkBuffer/VkDeviceMemory "
                    "allocation, absent from host stats, not additive across "
                    "sequential B23 dispatches",
            "if_fixed_array_materialized": {
                "per_b23_dispatch_launched_bytes": declared_launched_per_b23,
                "per_b23_dispatch_effective_bytes":
                    declared_effective_per_b23,
                "per_b23_dispatch_idle_bytes": declared_idle_per_b23,
                "max_concurrent_per_b23_dispatch_bytes":
                    declared_launched_per_b23,
                "all_b23_dispatches_launched_sum_bytes":
                    strip_count * declared_launched_per_b23,
                "all_b23_dispatches_effective_sum_bytes":
                    strip_count * declared_effective_per_b23,
                "all_b23_dispatches_idle_sum_bytes":
                    strip_count * declared_idle_per_b23,
            },
            "if_used_rows_only": {
                "per_b23_dispatch_launched_bytes_max_rows":
                    used_launched_per_b23,
                "per_b23_dispatch_effective_bytes_max_rows":
                    used_effective_per_b23,
                "per_b23_dispatch_idle_bytes_max_rows": used_idle_per_b23,
                "max_concurrent_per_b23_dispatch_bytes": max(
                    launched * rows * 4 for rows in rows_per_strip),
                "tail_strip_launched_bytes":
                    launched * rows_per_strip[-1] * 4,
                "tail_strip_effective_bytes":
                    lines * rows_per_strip[-1] * 4,
                "tail_strip_idle_bytes": idle * rows_per_strip[-1] * 4,
                "all_b23_dispatches_launched_sum_bytes":
                    used_launched_all_strips,
                "all_b23_dispatches_effective_sum_bytes":
                    used_effective_all_strips,
                "all_b23_dispatches_idle_sum_bytes": used_idle_all_strips,
            },
        }
    else:
        shared_bytes = bytes_per_workgroup
        regs_thread = REGISTER_OVERHEAD_PER_THREAD
        regs_workgroup = workgroup * regs_thread
        reg_workgroups_sm = ASSUMED_REGISTERS_PER_SM // regs_workgroup
        reg_threads_sm = min(
            reg_workgroups_sm * workgroup, ASSUMED_MAX_THREADS_PER_SM)
        reg_occupancy = round(
            reg_threads_sm / float(ASSUMED_MAX_THREADS_PER_SM), 6)
        def shared_occupancy(limit_bytes):
            wgs = limit_bytes // shared_bytes if shared_bytes else 0
            threads = min(wgs * workgroup, ASSUMED_MAX_THREADS_PER_SM)
            return {
                "shared_limit_bytes": limit_bytes,
                "workgroups_per_sm": wgs,
                "active_threads_per_sm": threads,
                "occupancy_fraction": round(
                    threads / float(ASSUMED_MAX_THREADS_PER_SM), 6),
            }
        register_risk = {
            "model_only": True,
            "measured": False,
            "array_registers_if_no_spill": 0,
            "array_register_fraction_of_limit": 0.0,
            "assumed_max_registers_per_thread":
                ASSUMED_MAX_REGISTERS_PER_THREAD,
            "assumed_registers_per_sm": ASSUMED_REGISTERS_PER_SM,
            "assumed_max_threads_per_sm": ASSUMED_MAX_THREADS_PER_SM,
            "illustrative_register_overhead_per_thread": regs_thread,
            "illustrative_total_registers_per_thread": regs_thread,
            "illustrative_registers_per_workgroup": regs_workgroup,
            "illustrative_workgroups_per_sm": reg_workgroups_sm,
            "illustrative_active_threads_per_sm": reg_threads_sm,
            "illustrative_occupancy_fraction": reg_occupancy,
            "illustrative_single_dispatch_threads": launched,
            "illustrative_single_dispatch_occupancy_if_one_sm_fraction":
                round(min(launched, reg_threads_sm,
                          ASSUMED_MAX_THREADS_PER_SM)
                      / float(ASSUMED_MAX_THREADS_PER_SM), 6),
            "illustrative_single_workgroup_occupancy_fraction":
                round(min(workgroup, ASSUMED_MAX_THREADS_PER_SM)
                      / float(ASSUMED_MAX_THREADS_PER_SM), 6),
            "note": "shared array moves storage off private registers/local "
                    "memory but shared capacity limits occupancy; register "
                    "assumptions are illustrative only, not measured hardware",
        }
        device_resident = {
            "conditional": True,
            "measured": False,
            "in_vkdevicememory_stats": False,
            "note": "shared memory is on-chip workgroup storage, not a "
                    "VkBuffer/VkDeviceMemory allocation and absent from host "
                    "stats; per-workgroup footprint is not additive across "
                    "sequential B23 dispatches",
            "shared_memory_per_workgroup_bytes": shared_bytes,
            "shared_memory_per_b23_dispatch_bytes":
                workgroups_per_b23 * shared_bytes,
            "required_shared_limit_bytes": shared_bytes,
            "fits_vulkan_min_16k_block_limit":
                shared_bytes <= SHARED_LIMIT_VULKAN_MIN,
            "fits_illustrative_48k_nvidia_limit":
                shared_bytes <= SHARED_LIMIT_TYPICAL_NVIDIA,
            "fits_16k_shared_limit":
                shared_bytes <= SHARED_LIMIT_VULKAN_MIN,
            "fits_32k_shared_limit": shared_bytes <= 32768,
            "fits_48k_shared_limit":
                shared_bytes <= SHARED_LIMIT_TYPICAL_NVIDIA,
            "cannot_run_under_16k_shared_limit":
                shared_bytes > SHARED_LIMIT_VULKAN_MIN,
            "cannot_run_under_32k_shared_limit": shared_bytes > 32768,
            "cannot_run_under_48k_shared_limit":
                shared_bytes > SHARED_LIMIT_TYPICAL_NVIDIA,
            "requires_device_shared_limit_query":
                shared_bytes > SHARED_LIMIT_VULKAN_MIN,
            "illustrative_shared_occupancy_48k":
                shared_occupancy(SHARED_LIMIT_TYPICAL_NVIDIA),
            "illustrative_shared_occupancy_32k":
                shared_occupancy(32768),
            "illustrative_shared_occupancy_16k":
                shared_occupancy(SHARED_LIMIT_VULKAN_MIN),
        }
    return {
        "model_only": True,
        "measured": False,
        "compiled": False,
        "device_measured": False,
        "spill_observed": False,
        "cannot_infer_spill_from_spirv_or_capacity": True,
        "strip_rows": strip_rows,
        "storage": storage,
        "width": width,
        "height": height,
        "effective": lines,
        "launched": launched,
        "strip_count": strip_count,
        "last_strip_rows": g["last_strip_rows"],
        "rows_per_strip": rows_per_strip,
        "lines": lines,
        "effective_column_channels": lines,
        "state_floats_per_line": 6,
        "state_bytes_per_line": g["state_bytes_per_line"],
        "state_bytes_all_lines": g["state_bytes_all_lines"],
        "state_bytes_per_checkpoint": g["state_bytes_per_checkpoint"],
        "b23_dispatches_per_strip": 1,
        "b23_dispatch_count": strip_count,
        "workgroups_per_b23": workgroups_per_b23,
        "launched_invocations_per_b23": launched,
        "idle_launched_invocations_per_b23": idle,
        "strips": strips,
        "p_bytes": p,
        "array_elements_per_invocation": strip_rows,
        "array_elements_total": (strip_rows if storage == "private"
                                 else workgroup * strip_rows),
        "declared_array_elements": (
            strip_rows if storage == "private" else workgroup * strip_rows),
        "declared_bytes_per_invocation": bytes_per_invocation,
        "declared_bytes_per_workgroup": bytes_per_workgroup,
        "declared_bytes_launched_per_b23": declared_launched_per_b23,
        "declared_bytes_effective_lines": declared_effective_per_b23,
        "declared_bytes_idle_per_b23": declared_idle_per_b23,
        "declared_bytes_all_strips_launched_sum":
            strip_count * declared_launched_per_b23,
        "declared_bytes_all_strips_effective_sum":
            strip_count * declared_effective_per_b23,
        "declared_bytes_all_strips_idle_sum":
            strip_count * declared_idle_per_b23,
        "used_rows_bytes_launched_per_b23_max_rows": used_launched_per_b23,
        "used_rows_bytes_effective_per_b23_max_rows": used_effective_per_b23,
        "used_rows_bytes_idle_per_b23_max_rows": used_idle_per_b23,
        "used_rows_bytes_launched_all_strips": used_launched_all_strips,
        "used_rows_bytes_effective_all_strips": used_effective_all_strips,
        "used_rows_bytes_idle_all_strips": used_idle_all_strips,
        "fstrip_elements_total": lines * height,
        "fstrip_bytes_total": lines * height * 4,
        "fstrip_bytes_equals_p": lines * height * 4 == p,
        "per_invocation_declared_bytes": bytes_per_invocation,
        "launch_declaration_bytes": launched * bytes_per_invocation,
        "tail_useful_bytes": lines * rows_per_strip[-1] * 4,
        "spill_once_bytes_conditional": (
            2 * p if storage == "private" else 0),
        "measured_residency": None,
        "spill_known": False,
        "physical_benefit_proven": False,
        "device_verified": False,
        "gpu_parity_measured": False,
        "gpu_statistics_measured": False,
        "gpu_bandwidth_measured": False,
        "global_peak_measured": False,
        "device_benefit_claim": False,
        "strip_buffer_bytes": g["strip_bytes"],
        "spill_conditional_write_read_bytes": (
            2 * p if storage == "private" else 0),
        "device_local_spill_write_read_bytes_under_condition": (
            2 * p if storage == "private" else 0),
        "shared_memory_write_read_bytes_under_condition": (
            0 if storage == "private" else 2 * p),
        "spill_conditional_write_read_bytes_condition": spill_condition,
        "spill_conditional_planes": 2 if storage == "private" else 0,
        "logical_planes_without_spill": 12,
        "logical_planes_if_spilled_to_memory": (
            14 if storage == "private" else 12),
        "logical_planes_if_spilled_to_memory_condition": spill_condition,
        "spill_condition": spill_condition,
        "spill_model": spill_model,
        "device_resident_model": device_resident,
        "register_risk": register_risk,
        "local_memory_not_in_stats": True,
        "shared_memory_not_in_vkdevicememory_stats": True,
        "shared_memory_used": storage == "shared",
        "cross_workgroup_sync_used": False,
        "in_shader_barriers": 0,
        "needs_workgroup_barrier": False,
        "note": "dedicated array capacity/shared size/SPIR-V do not prove "
                "real register allocation, local-memory spill or device "
                "residency; spill model is conditional and unmeasured",
    }


def height_study(width=WIDTH, height=HEIGHT) -> dict:
    """Scheduling, traffic, allocation and array-pressure table per B."""
    table = {}
    ordering = []
    for strip_rows in STRIP_HEIGHTS:
        if strip_rows > height:
            continue
        g = strip_geometry(strip_rows, width, height)
        p = g["p_bytes"]
        s_sched = iir12.schedule_model("stream", width, height, strip_rows)
        f_sched = iir12.schedule_model("fused", width, height, strip_rows)
        full_sched = iir12.schedule_model("full", width, height, strip_rows)
        s_alloc = iir12.allocations("stream", width, height, strip_rows)
        f_alloc = s_alloc
        full_alloc = iir12.allocations("full", width, height, strip_rows)
        priv = array_model(strip_rows, width, height, "private")
        shrd = array_model(strip_rows, width, height, "shared")
        row = {
            "strip_rows": strip_rows,
            "strip_count": g["strip_count"],
            "last_strip_rows": g["last_strip_rows"],
            "rows_per_strip": g["rows_per_strip"],
            "lines": g["lines"],
            "effective_column_channels": g["effective_column_channels"],
            "effective": g["effective"],
            "workgroups_per_b23": g["workgroups_per_b23"],
            "launched_invocations_per_b23":
                g["launched_invocations_per_b23"],
            "idle_launched_invocations_per_b23":
                g["idle_launched_invocations_per_b23"],
            "launched": g["launched"],
            "b23_dispatches_per_strip": 1,
            "b23_dispatch_count": g["strip_count"],
            "p_bytes": p,
            "state_floats_per_line": g["state_floats_per_line"],
            "state_bytes_per_line": g["state_bytes_per_line"],
            "state_bytes_all_lines": g["state_bytes_all_lines"],
            "state_bytes_per_checkpoint": g["state_bytes_per_checkpoint"],
            "state_traffic_bytes": g["state_traffic_bytes"],
            "strip_buffer_bytes": g["strip_bytes"],
            "scratch_requested_bytes": s_alloc["scratch_requested_bytes"],
            "full": {
                "commands": full_sched["commands"],
                "barriers": full_sched["barriers"],
                "submissions": 1,
                "logical_planes": 9,
                "logical_bytes": 9 * p,
                "state_traffic_bytes": 0,
                "strip_buffer_bytes": 0,
                "device_requested_bytes":
                    full_alloc["device_requested_bytes"],
                "staging_requested_bytes":
                    full_alloc["staging_requested_bytes"],
                "total_requested_bytes": full_alloc["total_requested_bytes"],
            },
            "S": {
                "commands": s_sched["commands"],
                "barriers": s_sched["barriers"],
                "submissions": 1,
                "logical_planes": 14,
                "logical_bytes": 14 * p,
                "state_traffic_bytes": g["state_traffic_bytes"],
                "strip_buffer_bytes": g["strip_bytes"],
                "device_requested_bytes":
                    s_alloc["device_requested_bytes"],
                "staging_requested_bytes":
                    s_alloc["staging_requested_bytes"],
                "total_requested_bytes": s_alloc["total_requested_bytes"],
            },
            "F": {
                "commands": f_sched["commands"],
                "barriers": f_sched["barriers"],
                "submissions": 1,
                "logical_planes": 12,
                "logical_bytes": 12 * p,
                "state_traffic_bytes": g["state_traffic_bytes"],
                "strip_buffer_bytes": g["strip_bytes"],
                "device_requested_bytes":
                    f_alloc["device_requested_bytes"],
                "staging_requested_bytes":
                    f_alloc["staging_requested_bytes"],
                "total_requested_bytes": f_alloc["total_requested_bytes"],
                "dispatch_reduction": (
                    s_sched["commands"] - f_sched["commands"]),
                "barrier_reduction": (
                    s_sched["barriers"] - f_sched["barriers"]),
                "logical_bytes_saved": 2 * p,
            },
            "array_private": priv,
            "array_shared": shrd,
        }
        table[strip_rows] = row
        ordering.append({
            "strip_rows": strip_rows,
            "strip_count": g["strip_count"],
            "last_strip_rows": g["last_strip_rows"],
            "S_commands": s_sched["commands"],
            "F_commands": f_sched["commands"],
            "full_commands": full_sched["commands"],
            "full_barriers": full_sched["barriers"],
            "S_barriers": s_sched["barriers"],
            "F_barriers": f_sched["barriers"],
            "state_traffic_bytes": g["state_traffic_bytes"],
            "strip_buffer_bytes": g["strip_bytes"],
            "private_bytes_per_invocation": strip_rows * 4,
            "private_registers_if_no_spill": strip_rows,
            "private_register_fraction": round(strip_rows / 255.0, 6),
            "shared_bytes_per_workgroup": strip_rows * 64 * 4,
            "shared_fits_vulkan_min_16k": strip_rows * 64 * 4 <= 16384,
            "shared_fits_32k": strip_rows * 64 * 4 <= 32768,
            "shared_fits_illustrative_48k": strip_rows * 64 * 4 <= 49152,
            "shared_cannot_run_under_32k": strip_rows * 64 * 4 > 32768,
            "shared_occupancy_48k_fraction":
                shrd["device_resident_model"]
                ["illustrative_shared_occupancy_48k"]["occupancy_fraction"],
            "spill_2p_private_conditional_bytes": 2 * p,
        })
    return {
        "model_only": True,
        "compiled": False,
        "device_measured": False,
        "spill_observed": False,
        "cannot_infer_spill_from_spirv_or_capacity": True,
        "measured_residency": None,
        "spill_known": False,
        "physical_benefit_proven": False,
        "device_verified": False,
        "gpu_bandwidth_measured": False,
        "global_peak_measured": False,
        "device_benefit_claim": False,
        "width": width,
        "height": height,
        "strip_heights": [b for b in STRIP_HEIGHTS if b in table],
        "table": table,
        "ordering": ordering,
        "evidence_levels": {
            "model": "geometry, dispatch/barrier, logical/state traffic, "
                     "allocations, array/shared bytes, register/shared "
                     "occupancy illustrations, conditional spill model",
            "compile": "not run here; glslangValidator/SPIR-V compilation and "
                       "driver pipeline creation are pending coordinator gate; "
                       "SPIR-V or capacity does not prove spill",
            "device": "not run here; actual register allocation, local-memory "
                      "spill, shared capacity/occupancy, traffic and latency "
                      "need device measurement/profiler under gate",
        },
        "limits": [
            "array capacity, shared-memory size and SPIR-V text cannot prove "
            "real register allocation or local-memory spill",
            "private/shared occupancy numbers are illustrative assumptions, "
            "not measured hardware",
            "shared variants with workgroup bytes > 16384 exceed the Vulkan "
            "minimum maxComputeSharedMemorySize and need a device query",
            "no GPU, compile, test, network or old-file modification here",
        ],
        "falsifiers": [
            "Any final binary32 word differs from full/stream including "
            "signed zero, tail strip, seams, endpoints or low-word drop",
            "Old accumulator aliased/overwritten before read, missing host "
            "barrier, in-shader barrier or cross-workgroup sync",
            "Generated shader capacity B used with input strip_rows > B, or "
            "shared stride < B aliases invocation slices / stride > B OOB",
            "Shared workgroup footprint exceeds device shared limit or "
            "occupancy/spill worsens latency",
            "Model capacity/SPIR-V/illustrative occupancy presented as "
            "measured spill or device traffic",
        ],
    }


def strip_height_study() -> dict:
    """Complete DIR-13 static study for 37x341 and target 7008x4672."""
    return {
        "model_only": True,
        "compiled": False,
        "device_measured": False,
        "spill_observed": False,
        "cannot_infer_spill_from_spirv_or_capacity": True,
        "measured_residency": None,
        "spill_known": False,
        "physical_benefit_proven": False,
        "device_verified": False,
        "gpu_bandwidth_measured": False,
        "global_peak_measured": False,
        "device_benefit_claim": False,
        "strip_heights": list(STRIP_HEIGHTS),
        "plan_name": PLAN_NAME,
        "small": height_study(WIDTH, HEIGHT),
        "target": height_study(TARGET_DIMS[0], TARGET_DIMS[1]),
        "host_contract": host_contract(),
        "shader_manifest": shader_manifest(),
        "product_default_changed": False,
        "admission_changed": False,
    }


def failure_conditions() -> dict:
    return {
        "precision_state": [
            "Any differing binary32 word including signed zero, or dropped "
            "double-float checkpoint/carry low word.",
            "Accumulation order changed (weight*value rounded then added, not "
            "fused FMA) or inactive-channel path changed.",
            "Axis order changed from horizontal-then-vertical (vh negative "
            "control) or forward/backward scan order swapped.",
            "State unit confusion: 6 f32 = 24 B per line, while 2664 B is the "
            "111-line aggregate per checkpoint/carry slot (not per line).",
        ],
        "endpoints_seams_tail": [
            "Wrong first-row initial state, last-row bottom seed, strip seam "
            "carry/checkpoint or tail strip rows (e.g. 7/21/53/85/163).",
        ],
        "alias_barrier": [
            "Old accumulator aliases input frame or is overwritten before "
            "read; host inter-command barrier/dependency removed.",
            "In-shader barrier, shared-memory race, or cross-workgroup spin; "
            "shared array slice stride != B aliases or goes out of bounds.",
        ],
        "dedicated_array_capacity": [
            "Input strip_rows != generated array capacity B (greater or "
            "smaller; B=64 with input 32 is rejected), or generated capacity "
            "not exactly B; host limit >167.",
            "Shared workgroup bytes exceed device maxComputeSharedMemorySize "
            "(Vulkan minimum 16384 B; B=96/128/167 exceed the minimum; B=167 "
            "needs 42752 B so cannot run under a 32 KiB shared limit, where "
            "0 workgroups fit).",
            "Private exact-size array still dynamically indexed: capacity "
            "reduction does not prove absence of local-memory spill.",
            "Shared per-strip on-chip write+read is shared-memory traffic, "
            "not device local-memory spill; private conditional 2P spill and "
            "shared zero-device-spill assumption must not be mixed.",
        ],
        "evidence": [
            "Array capacity, shared bytes, SPIR-V text or illustrative "
            "occupancy presented as measured register allocation, spill, "
            "device traffic or latency.",
            "No device measurement: must not claim real spill, DRAM "
            "bandwidth, global memory peak or device benefit.",
            "Product default, admission floor or old files modified; DIR-13 "
            "prototype is isolated.",
        ],
    }


def interface_list() -> dict:
    return {
        "directory": "scripts/inference-study/isnet/vram/iir13/",
        "files": {
            "model": "iir13.py",
            "tests": "test_iir13.py",
            "readme": "iir13/README.md",
            "shader_template":
                "iir13/iir13_vertical_fused.template.comp",
            "reused_dir12": [
                "iir12/iir12_vulkan.cpp",
                "iir12.py",
                "iir12/iir12_vertical_fused.comp",
            ],
            "reused_dir11": [
                "iir11/iir11_horizontal.comp",
                "iir11/iir11_vertical_full.comp",
                "iir11/iir11_vertical_stream.comp",
                "iir11.py",
            ],
        },
        "strip_heights": list(STRIP_HEIGHTS),
        "storage_variants": list(STORAGE_VARIANTS),
        "host_contract": host_contract(),
        "shader_generation": {
            "source": "iir13.shader_source(strip_rows, storage)",
            "write": "iir13.write_shader_source(path, strip_rows, storage)",
            "manifest": "iir13.shader_manifest(strip_rows=None)",
            "validate": "iir13.validate_shader_request(...)",
            "shared_layout": "iir13.shared_array_layout(strip_rows, stride)",
            "template": "iir13/iir13_vertical_fused.template.comp",
            "default_template_configuration": "private B=64 compilable",
            "spv_name_for_reused_host": "iir12_vertical_fused.spv",
        },
        "python_api": [
            "strip_geometry", "host_contract", "shader_config",
            "shader_source", "write_shader_source", "shader_manifest",
            "shared_array_layout", "validate_shader_request", "array_model",
            "height_study", "strip_height_study", "failure_conditions",
            "interface_list", "final_case", "run_fused_output",
            "run_stream_output", "run_full_output", "encode_input",
            "pack_output", "unpack_output", "compare_output", "compare_f32",
        ],
        "evidence_separation": {
            "model": "geometry/schedule/traffic/allocation/array/occupancy "
                     "illustrations/conditional spill",
            "compile": "not executed here; coordinator compiles generated "
                       "GLSL under gate; SPIR-V/capacity not spill proof",
            "device": "not executed here; real spill/occupancy/traffic/"
                      "latency require device measurement/profiler",
        },
        "limits": [
            "no dynamic command, compiler, test, GPU, network, private data, "
            "external evidence, commit/push or old-file modification in this "
            "authoring task",
            "SPIR-V text, array capacity and shared-memory size cannot prove "
            "real register allocation or local-memory spill",
            "no device measurement: no real spill, DRAM bandwidth, global "
            "peak or device benefit claim",
            "shared variant B=96/128/167 exceed Vulkan minimum 16 KiB shared "
            "limit and require device maxComputeSharedMemorySize query",
            "B=167 shared array needs 42,752 B per workgroup and cannot run "
            "under a 32 KiB shared limit; input strip_rows must equal B",
            "target 7008x4672 remains above reused host 1,000,000-pixel cap; "
            "study is model only",
        ],
    }
