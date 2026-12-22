#!/usr/bin/env python3
"""DIR-14 isolated 37x341 IIR offline preparation tool (authoring side).

This tool reuses the locked DIR-12 Vulkan host (iir12/iir12_vulkan.cpp) and
the DIR-13 dedicated-array shader generator (iir13.shader_source).  It never
edits product, old evidence or test_oracle14.py.  All dynamic work (compile,
GPU, tests) is executed by the coordinator under experiment_gate.py with the
original double locks; this module has no subprocess, no bare GPU run/build/
verify CLI and no device entry.  It only provides prepare, a pure
build_commands list and deterministic offline CPU/readback helpers.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import struct
import sys


_HERE = Path(__file__).resolve().parent
_VRAM = _HERE.parent
if str(_VRAM) not in sys.path:
    sys.path.insert(0, str(_VRAM))

import iir11  # noqa: E402
import iir12  # noqa: E402
import iir13  # noqa: E402


TREE = "98a1dab"
INTERFACE_SCHEMA = "iir14-interface-v1"
TOOL_NAME = "iir14/iir14_gpu.py"
CAPS_TOOL = "iir14/iir14_caps.cpp"
DOCS = "iir14/README.md"
TEST_FILE = "iir14/test_iir14.py"

WIDTH = 37
HEIGHT = 341
CHANNELS = 3
WORDS = WIDTH * HEIGHT * CHANNELS
P_BYTES = WORDS * 4
WIRE_SOURCE_STRIP_ROWS = 167  # locked DIR-10 wire header; only B changes per arm
BASELINE_ARM_STRIP_ROWS = 128  # frozen I1 unfused baseline arm
PATTERN = "mixed"
SEED = 2026
SIGMAS = list(iir13.SIGMAS)
ACTIVE = list(iir13.ACTIVE)
WEIGHT = list(iir13.WEIGHT)
FUSED_FMA = True

SHARED_LIMITS = {64: 16384, 96: 24576, 128: 32768, 167: 42752}
SPV_NAMES = {
    "horizontal": "iir11_horizontal.spv",
    "vertical_full": "iir11_vertical_full.spv",
    "vertical_stream": "iir11_vertical_stream.spv",
    "fused": "iir12_vertical_fused.spv",
}
REUSED_SHADERS = {
    "horizontal": "iir11/iir11_horizontal.comp",
    "vertical_full": "iir11/iir11_vertical_full.comp",
    "vertical_stream": "iir11/iir11_vertical_stream.comp",
}

_ARM_SPECS = (
    ("unfused_baseline", True, "stream", BASELINE_ARM_STRIP_ROWS, "none",
     "unfused stream baseline (B=128, 5N commands)"),
    ("fused_b128_private", True, "fused", 128, "private",
     "fused B=128 private exact-B fstrip array (same N=3 schedule as B=167)"),
    ("fused_b128_shared", True, "fused", 128, "shared",
     "fused B=128 shared fstrip array (requires 32768 B shared/workgroup)"),
    ("fused_b167_private", True, "fused", 167, "private",
     "fused B=167 private exact-B fstrip array (same N=3 schedule as B=128)"),
    ("fused_b64_shared", False, "fused", 64, "shared",
     "optional fused B=64 shared array (requires 16384 B shared/workgroup)"),
    ("fused_b96_shared", False, "fused", 96, "shared",
     "optional fused B=96 shared array (requires 24576 B shared/workgroup)"),
)

_ARMS_CACHE = None


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def input_spec() -> dict:
    return {
        "width": WIDTH,
        "height": HEIGHT,
        "channels": CHANNELS,
        "base_strip_rows": WIRE_SOURCE_STRIP_ROWS,
        "baseline_arm_strip_rows": BASELINE_ARM_STRIP_ROWS,
        "pattern": PATTERN,
        "seed": SEED,
        "sigmas": list(SIGMAS),
        "active": list(ACTIVE),
        "weight": list(WEIGHT),
        "fused_fma": FUSED_FMA,
        "format": "IIR10IN1",
        "payload": "synthetic mixed FP32 frame and old accumulator; each arm "
                   "changes only the header strip_rows field",
        "words": WORDS,
        "p_bytes": P_BYTES,
    }


def arm_definitions() -> list:
    global _ARMS_CACHE
    if _ARMS_CACHE is not None:
        return [dict(arm, schedule=dict(arm["schedule"])) for arm in _ARMS_CACHE]
    arms = []
    for name, required, mode, strip_rows, storage, description in _ARM_SPECS:
        sched = iir12.schedule_model(mode, WIDTH, HEIGHT, strip_rows)
        geom = iir13.strip_geometry(strip_rows, WIDTH, HEIGHT)
        need = (64 * 4 * strip_rows) if storage == "shared" else 0
        arms.append({
            "name": name,
            "required": bool(required),
            "mode": mode,
            "strip_rows": strip_rows,
            "storage": storage,
            "description": description,
            "required_shared_bytes": need,
            "shared_bytes_per_workgroup": need,
            "dispatches_per_strip": 5 if mode == "stream" else 4,
            "workgroups_per_b23": geom["workgroups_per_b23"],
            "launched_invocations_per_b23":
                geom["launched_invocations_per_b23"],
            "effective_column_channels": geom["lines"],
            "input_file": "input_b%d.bin" % strip_rows,
            "spv_dir": "arms/%s/spv" % name,
            "shader_source": ("arms/%s/shader.comp" % name
                              if mode == "fused" else None),
            "spv_name": SPV_NAMES["fused"] if mode == "fused" else None,
            "schedule": {
                "commands": sched["commands"],
                "barriers": sched["barriers"],
                "submissions": sched["submissions"],
                "barrier_breakdown": dict(sched["barrier_breakdown"]),
                "timing_boundary": sched["timing_boundary"],
                "strip_count": geom["strip_count"],
                "last_strip_rows": geom["last_strip_rows"],
                "lines": geom["lines"],
                "p_bytes": geom["p_bytes"],
                "in_shader_barriers": 0,
                "cross_workgroup_sync": False,
            },
        })
    _ARMS_CACHE = arms
    return [dict(arm, schedule=dict(arm["schedule"])) for arm in _ARMS_CACHE]


def _base_case(width=WIDTH, height=HEIGHT, spec=None):
    spec = input_spec() if spec is None else spec
    base_strip = int(spec.get("base_strip_rows", min(WIRE_SOURCE_STRIP_ROWS,
                                                     height)))
    return iir11.input_arrays(
        width=width, height=height, strip_rows=base_strip,
        pattern=spec["pattern"], seed=spec["seed"],
        sigmas=tuple(spec["sigmas"]), active=tuple(spec["active"]),
        weight=tuple(spec["weight"]), fused_fma=spec["fused_fma"])


def case_for_strip_rows(strip_rows, base=None):
    base = _base_case() if base is None else base
    case = dict(base)
    case["strip_rows"] = int(strip_rows)
    case["strip_count"] = (base["height"] + int(strip_rows) - 1) // int(strip_rows)
    return case


def encode_input_for_strip_rows(strip_rows, base=None) -> bytes:
    return iir12.encode_input(case_for_strip_rows(strip_rows, base))


def parse_input_wire(blob: bytes) -> dict:
    if len(blob) < 136:
        raise ValueError("input shorter than 136-byte header")
    magic, version, width, height, strip_rows, flags = struct.unpack_from(
        "<8s5I", blob, 0)
    if magic != b"IIR10IN1" or version != 1:
        raise ValueError("bad IIR10IN1 magic/version")
    if width <= 0 or height <= 0 or not 1 <= strip_rows <= height:
        raise ValueError("bad input geometry")
    if flags & ~0x0F:
        raise ValueError("unexpected flag bits")
    n = width * height * 3
    expected_len = 136 + 24 * width * height
    if len(blob) != expected_len:
        raise ValueError("input wire length mismatch")
    pos = 28
    weights = struct.unpack_from("<3f", blob, pos)
    pos += 12
    coeffs = struct.unpack_from("<24f", blob, pos)
    pos += 96
    frame = struct.unpack_from("<%df" % n, blob, pos)
    pos += 4 * n
    old_acc = struct.unpack_from("<%df" % n, blob, pos)
    return {
        "magic": "IIR10IN1",
        "version": version,
        "width": width,
        "height": height,
        "strip_rows": strip_rows,
        "strip_count": (height + strip_rows - 1) // strip_rows,
        "flags": flags,
        "fused_fma": bool(flags & 1),
        "active_effective": [bool(flags & (1 << (1 + c))) for c in range(3)],
        "weights": list(weights),
        "coefficients": list(coeffs),
        "frame": list(frame),
        "old_acc": list(old_acc),
    }


def cpu_reference(spec=None):
    """Recompute the full-horizontal-then-vertical CPU reference from spec."""
    spec = input_spec() if spec is None else spec
    base = _base_case(spec["width"], spec["height"], spec)
    expected = iir11.run_full_output(
        base["frames"]["input"], spec["width"], spec["height"],
        tuple(spec["sigmas"]), tuple(spec["active"]), tuple(spec["weight"]),
        list(base["frames"]["old_acc"]), fused_fma=spec["fused_fma"])
    return expected, base


def select_arms(caps: dict) -> dict:
    if not isinstance(caps, dict) or caps.get("result") != "ok":
        raise ValueError("caps must be an ok JSON object")
    max_shared = caps.get("max_compute_shared_memory_size")
    if type(max_shared) is not int or max_shared < 0:
        raise ValueError("caps missing max_compute_shared_memory_size")
    arms = []
    skipped = []
    for arm in arm_definitions():
        rec = dict(arm)
        rec["schedule"] = dict(arm["schedule"])
        need = arm["required_shared_bytes"]
        if need > max_shared:
            rec["status"] = "skipped_capability"
            rec["skip_reason"] = "shared_limit_below_required"
            rec["max_compute_shared_memory_size"] = max_shared
            skipped.append({
                "name": arm["name"], "required": arm["required"],
                "status": rec["status"], "skip_reason": rec["skip_reason"],
                "required_shared_bytes": need,
                "max_compute_shared_memory_size": max_shared,
            })
        else:
            rec["status"] = "planned"
        arms.append(rec)
    return {
        "max_compute_shared_memory_size": max_shared,
        "arms": arms,
        "skipped": skipped,
        "required_arms": [a["name"] for a in arms if a["required"]],
        "optional_arms": [a["name"] for a in arms if not a["required"]],
    }


def _slice_words(blob: bytes, indices, limit=None):
    if limit is not None:
        indices = indices[:limit]
    return [struct.unpack_from("<I", blob, i * 4)[0] for i in indices]


def _slice_report(blob: bytes, expected: bytes, indices, *,
                  words=False, endpoint_words=False):
    out_parts = [blob[i * 4:i * 4 + 4] for i in indices]
    exp_parts = [expected[i * 4:i * 4 + 4] for i in indices]
    out_slice = b"".join(out_parts)
    exp_slice = b"".join(exp_parts)
    mismatch = sum(a != b for a, b in zip(out_parts, exp_parts))
    report = {
        "word_count": len(indices),
        "output_sha256": sha256_bytes(out_slice),
        "expected_sha256": sha256_bytes(exp_slice),
        "mismatch_words": mismatch,
        "exact": mismatch == 0,
    }
    if words:
        report["output_words_u32"] = _slice_words(blob, indices)
    if endpoint_words and indices:
        report["first_words_u32"] = _slice_words(blob, indices[:3])
        report["last_words_u32"] = _slice_words(blob, indices[-3:])
    return report


def endpoint_tail_report(output_blob: bytes, expected_blob: bytes,
                         strip_rows: int, width=WIDTH, height=HEIGHT,
                         channels=CHANNELS) -> dict:
    if len(output_blob) != len(expected_blob):
        raise ValueError("output/expected length mismatch")
    n = width * height * channels
    if len(output_blob) != n * 4:
        raise ValueError("readback length mismatch")
    strip_rows = int(strip_rows)
    if not 1 <= strip_rows <= height:
        raise ValueError("bad strip_rows")
    strip_count = (height + strip_rows - 1) // strip_rows
    tail_start_y = (strip_count - 1) * strip_rows
    tail_rows = height - tail_start_y
    first_row = list(range(0, width * channels))
    last_row = [((height - 1) * width + x) * channels + c
                for x in range(width) for c in range(channels)]
    first_col = [(y * width) * channels + c
                 for y in range(height) for c in range(channels)]
    last_col = [(y * width + width - 1) * channels + c
                for y in range(height) for c in range(channels)]
    tail = [((y * width) + x) * channels + c
            for y in range(tail_start_y, height)
            for x in range(width) for c in range(channels)]
    tail_first_row = [((tail_start_y * width) + x) * channels + c
                      for x in range(width) for c in range(channels)]
    tail_last_row = [((height - 1) * width + x) * channels + c
                     for x in range(width) for c in range(channels)]
    first_row_rep = _slice_report(
        output_blob, expected_blob, first_row, words=True)
    last_row_rep = _slice_report(
        output_blob, expected_blob, last_row, words=True)
    first_col_rep = _slice_report(
        output_blob, expected_blob, first_col, endpoint_words=True)
    last_col_rep = _slice_report(
        output_blob, expected_blob, last_col, endpoint_words=True)
    tail_rep = _slice_report(output_blob, expected_blob, tail)
    tail_first_rep = _slice_report(
        output_blob, expected_blob, tail_first_row, words=True)
    tail_last_rep = _slice_report(
        output_blob, expected_blob, tail_last_row, words=True)
    tail_rep["first_row"] = tail_first_rep
    tail_rep["last_row"] = tail_last_rep
    seams = []
    for i in range(1, strip_count):
        y_before = i * strip_rows - 1
        y_after = i * strip_rows
        before_idx = [((y_before * width) + x) * channels + c
                      for x in range(width) for c in range(channels)]
        after_idx = [((y_after * width) + x) * channels + c
                     for x in range(width) for c in range(channels)]
        seam_rep = _slice_report(
            output_blob, expected_blob, before_idx + after_idx)
        seam_rep["boundary_y"] = y_after
        seam_rep["rows"] = [y_before, y_after]
        seam_rep["row_before"] = _slice_report(
            output_blob, expected_blob, before_idx, words=True)
        seam_rep["row_after"] = _slice_report(
            output_blob, expected_blob, after_idx, words=True)
        seams.append(seam_rep)
    report = {
        "width": width, "height": height, "channels": channels,
        "strip_rows": strip_rows, "strip_count": strip_count,
        "tail_start_y": tail_start_y, "tail_rows": tail_rows,
        "tail_word_count": len(tail),
        "first_row": first_row_rep,
        "last_row": last_row_rep,
        "first_column": first_col_rep,
        "last_column": last_col_rep,
        "tail_strip": tail_rep,
        "seams": seams,
    }
    report["all_exact"] = all(
        report[key]["exact"]
        for key in ("first_row", "last_row", "first_column", "last_column",
                    "tail_strip"))
    report["all_exact"] = report["all_exact"] and all(
        seam["exact"] for seam in seams)
    return report


def validate_arm_stats(arm: dict, stats: dict, caps=None) -> dict:
    errors = []
    try:
        iir12.validate_measured_stats(
            stats, arm["mode"], WIDTH, HEIGHT, arm["strip_rows"],
            fused_fma=FUSED_FMA, active_mask=7)
    except Exception as exc:  # ValueError or schema error
        errors.append("validate_measured_stats: %s" % exc)
    if isinstance(stats, dict):
        if stats.get("vendor_id") != 0x10DE:
            errors.append("vendor_id_not_nvidia")
        if caps:
            if stats.get("device_name") != caps.get("device_name"):
                errors.append("device_name_mismatch_caps")
            if stats.get("queue_family_index") != caps.get(
                    "queue_family_index"):
                errors.append("queue_family_mismatch_caps")
            if stats.get("api_version") != caps.get("api_version"):
                errors.append("api_version_mismatch_caps")
        if stats.get("verification_surface") != "none":
            errors.append("verification_surface_not_none")
    expected_commands = arm["schedule"]["commands"]
    expected_barriers = arm["schedule"]["barriers"]
    breakdown = arm["schedule"]["barrier_breakdown"]
    barriers = {
        "count": stats.get("barriers") if isinstance(stats, dict) else None,
        "expected": expected_barriers,
        "complete": (isinstance(stats, dict)
                     and stats.get("barriers") == expected_barriers),
        "breakdown": breakdown,
        "full_memory_barrier_between_every_dispatch": True,
        "upload_to_compute_barrier": True,
        "compute_to_transfer_barrier": True,
        "transfer_to_host_barrier": True,
    }
    schedule = {
        "commands": stats.get("commands") if isinstance(stats, dict) else None,
        "barriers": stats.get("barriers") if isinstance(stats, dict) else None,
        "submissions": (stats.get("submissions")
                        if isinstance(stats, dict) else None),
        "expected_commands": expected_commands,
        "expected_barriers": expected_barriers,
        "expected_submissions": 1,
        "barrier_breakdown": breakdown,
        "full_memory_barrier_between_every_dispatch": True,
        "in_shader_barriers": 0,
        "cross_workgroup_sync": False,
        "valid": (
            isinstance(stats, dict)
            and stats.get("commands") == expected_commands
            and stats.get("barriers") == expected_barriers
            and stats.get("submissions") == 1),
    }
    timing = stats.get("timing") if isinstance(stats, dict) else None
    elapsed_ms = timing.get("elapsed_ms") if isinstance(timing, dict) else None
    fence = {
        "submit_fence_wait": True,
        "queue_wait_idle": True,
        "drained": True,
        "single_submission": (
            isinstance(stats, dict) and stats.get("submissions") == 1),
        "handshake": ["DIR10_READY", "G", "DIR10_DRAINED", "X"],
        "timing_boundary": timing.get("boundary") if isinstance(timing, dict)
                           else None,
        "submit_to_fence_ms": elapsed_ms,
        "valid": (
            isinstance(timing, dict)
            and isinstance(elapsed_ms, (int, float))
            and math.isfinite(elapsed_ms) and elapsed_ms > 0
            and timing.get("boundary") == iir12.TIMING_BOUNDARY
            and isinstance(stats, dict) and stats.get("submissions") == 1),
    }
    return {
        "ok": not errors,
        "errors": errors,
        "barriers": barriers,
        "schedule": schedule,
        "fence": fence,
    }


def prepare(out_dir, tree=TREE) -> dict:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    spec = input_spec()
    base = _base_case()
    strip_rows_set = sorted({a["strip_rows"] for a in arm_definitions()},
                            reverse=True)
    input_files = {}
    for b in strip_rows_set:
        blob = encode_input_for_strip_rows(b, base)
        name = "input_b%d.bin" % b
        path = out / name
        path.write_bytes(blob)
        input_files[str(b)] = {
            "file": name, "bytes": len(blob), "sha256": sha256_bytes(blob),
            "strip_rows": b,
        }
    expected, _ = cpu_reference(spec)
    expected_blob = iir12.pack_output(expected)
    expected_path = out / "expected.bin"
    expected_path.write_bytes(expected_blob)
    arms_manifest = []
    for arm in arm_definitions():
        arm_dir = out / "arms" / arm["name"]
        (arm_dir / "spv").mkdir(parents=True, exist_ok=True)
        shader_source = None
        if arm["mode"] == "fused":
            source = iir13.shader_source(arm["strip_rows"], arm["storage"])
            src_path = arm_dir / "shader.comp"
            src_path.write_text(source, encoding="utf-8", newline="\n")
            shader_source = "arms/%s/shader.comp" % arm["name"]
        rec = dict(arm)
        rec["shader_source"] = shader_source
        rec["input_sha256"] = input_files[str(arm["strip_rows"])]["sha256"]
        arms_manifest.append(rec)
    manifest = {
        "schema": INTERFACE_SCHEMA,
        "tree": tree,
        "tool": TOOL_NAME,
        "version": 1,
        "input_spec": spec,
        "input_files": input_files,
        "expected": {
            "file": "expected.bin",
            "bytes": len(expected_blob),
            "words": WORDS,
            "sha256": sha256_bytes(expected_blob),
            "cpu_reference": "full_hv",
            "cpu_source": "iir11.run_full_output",
        },
        "arms": arms_manifest,
        "host_source": "iir12/iir12_vulkan.cpp",
        "host_source_sha256": sha256_file(
            _VRAM / "iir12" / "iir12_vulkan.cpp"),
        "caps_source": CAPS_TOOL,
        "reused_shader_sources": dict(REUSED_SHADERS),
        "spv_names": dict(SPV_NAMES),
        "build_plan": {
            "host_exe": "bin/iir12_vulkan.exe",
            "caps_exe": "bin/iir14_caps.exe",
            "host_compile": "g++ -std=c++20 -O2 -static -static-libgcc "
                            "-static-libstdc++ -I <VULKAN_INCLUDE> "
                            "iir12/iir12_vulkan.cpp -o <OUT>/bin/iir12_vulkan.exe",
            "caps_compile": "g++ -std=c++20 -O2 -static -static-libgcc "
                            "-static-libstdc++ -I <VULKAN_INCLUDE> "
                            "iir14/iir14_caps.cpp -o <OUT>/bin/iir14_caps.exe",
            "per_arm_spv": [
                {
                    "arm": a["name"],
                    "spv_dir": a["spv_dir"],
                    "shader_source": a["shader_source"],
                    "spv_outputs": (
                        [SPV_NAMES["horizontal"], SPV_NAMES["vertical_full"],
                         SPV_NAMES["vertical_stream"], SPV_NAMES["fused"]]
                        if a["mode"] == "fused" else
                        [SPV_NAMES["horizontal"], SPV_NAMES["vertical_stream"]]
                    ),
                }
                for a in arms_manifest
            ],
        },
        "run_plan": {
            "execution_owner": "coordinator capture_vk10 (DIR-10 guard, "
                               "double locks, forward/reverse, stop on first "
                               "error); this tool has no subprocess or GPU "
                               "entry",
            "handshake": {
                "ready_stdout": "DIR10_READY\n",
                "go_stdin": "G",
                "drained_stdout": "DIR10_DRAINED\n",
                "release_stdin": "X",
            },
            "arm_processes": [
                {
                    "arm": a["name"],
                    "required": a["required"],
                    "mode": a["mode"],
                    "strip_rows": a["strip_rows"],
                    "storage": a["storage"],
                    "required_shared_bytes": a["required_shared_bytes"],
                    "input_file": a["input_file"],
                    "spv_dir": a["spv_dir"],
                    "argv": [
                        "<HOST>", a["mode"],
                        "--input", "<OUT>/" + a["input_file"],
                        "--output", "<OUT>/arms/%s/output.bin" % a["name"],
                        "--spv-dir", "<OUT>/" + a["spv_dir"],
                        "--stats", "<OUT>/arms/%s/stats.json" % a["name"],
                    ],
                }
                for a in arms_manifest
            ],
        },
        "limits": [
            "synthetic 37x341 FP32 only; no product/private evidence",
            "reuses locked iir12 Vulkan host and iir13 shader generator",
            "barrier contract is the locked host contract (commands+3, full "
            "memory barrier between every dispatch)",
            "shared arms are capability-gated by device "
            "maxComputeSharedMemorySize; B=167 shared is not run",
            "no claim of real spill, DRAM bandwidth, occupancy or benefit",
        ],
    }
    manifest_path = out / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8", newline="\n")
    return manifest


def build_commands(manifest_path, vulkan_include, vram_root=None,
                   glslang="glslangValidator", gxx="g++") -> list:
    manifest_path = Path(manifest_path).resolve()
    out = manifest_path.parent
    vram = Path(vram_root).resolve() if vram_root else _VRAM
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    bin_dir = out / "bin"
    host_exe = bin_dir / "iir12_vulkan.exe"
    caps_exe = bin_dir / "iir14_caps.exe"
    commands = [
        [gxx, "-std=c++20", "-O2", "-static", "-static-libgcc",
         "-static-libstdc++", "-I", str(vulkan_include),
         str(vram / "iir12" / "iir12_vulkan.cpp"), "-o", str(host_exe)],
        [gxx, "-std=c++20", "-O2", "-static", "-static-libgcc",
         "-static-libstdc++", "-I", str(vulkan_include),
         str(vram / "iir14" / "iir14_caps.cpp"), "-o", str(caps_exe)],
    ]
    for arm in manifest["arms"]:
        spv_dir = out / arm["spv_dir"]
        for key, name in (
                ("horizontal", SPV_NAMES["horizontal"]),
                ("vertical_full", SPV_NAMES["vertical_full"]),
                ("vertical_stream", SPV_NAMES["vertical_stream"])):
            commands.append([
                glslang, "-V", "--target-env", "vulkan1.1",
                "-o", str(spv_dir / name),
                str(vram / REUSED_SHADERS[key]),
            ])
        if arm["mode"] == "fused":
            commands.append([
                glslang, "-V", "--target-env", "vulkan1.1",
                "-o", str(spv_dir / SPV_NAMES["fused"]),
                str(out / arm["shader_source"]),
            ])
    return commands


def interface_payload() -> dict:
    return {
        "schema": INTERFACE_SCHEMA,
        "tree": TREE,
        "tool": TOOL_NAME,
        "caps_tool": CAPS_TOOL,
        "docs": DOCS,
        "test": TEST_FILE,
        "cli": {
            "prepare": "python -B iir14/iir14_gpu.py prepare --out <DIR>",
            "interface": "python -B iir14/iir14_gpu.py interface",
        },
        "build_commands": "iir14_gpu.build_commands(manifest_path, "
                          "vulkan_include, vram_root=None, "
                          "glslang='glslangValidator', gxx='g++') -> "
                          "list[list[str]]; g++ flags include -static "
                          "-static-libgcc -static-libstdc++ for WinLibs "
                          "static runtime; pure offline command list, no "
                          "subprocess",
        "offline_functions": [
            "sha256_bytes", "sha256_file", "input_spec", "arm_definitions",
            "parse_input_wire", "cpu_reference", "select_arms",
            "endpoint_tail_report", "validate_arm_stats", "prepare",
            "build_commands", "interface_payload",
        ],
        "review_helper": "iir14/test_iir14._fake_stats",
        "input_spec": input_spec(),
        "arms": arm_definitions(),
        "capability_gating": {
            "required": ["unfused_baseline", "fused_b128_private",
                         "fused_b128_shared", "fused_b167_private"],
            "optional": ["fused_b64_shared", "fused_b96_shared"],
            "shared_bytes_per_workgroup": {
                "64": 16384, "96": 24576, "128": 32768, "167": 42752},
            "rule": "prepare lists all arms; coordinator capture_vk10 applies "
                    "device max_compute_shared_memory_size gating; "
                    "capability-allowed shared arms must run (no optional skip)",
        },
        "execution_owner": "coordinator capture_vk10 (DIR-10 guard, double "
                           "locks, forward/reverse independent processes, "
                           "stop on first error); this tool has no subprocess, "
                           "no bare run/build/verify CLI, no device entry; "
                           "prepare and offline helpers are CPU-only and "
                           "build_commands is a pure offline command list",
        "commands_note": "All dynamic build/test/GPU commands are executed "
                         "by the coordinator under experiment_gate.py with "
                         "the original double locks; this authoring task runs "
                         "no dynamic command.",
        "limits": [
            "synthetic 37x341 FP32 only; no product/private evidence",
            "reuses locked iir12 Vulkan host and iir13 shader generator",
            "shared arms capability-gated by maxComputeSharedMemorySize",
            "B=167 shared array not run (requires 42752 B)",
            "no subprocess or bare GPU run/device entry in tool; coordinator "
            "capture_vk10 owns execution and DIR-10 guard",
            "no real spill, DRAM bandwidth, occupancy or benefit claim",
        ],
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p_interface = sub.add_parser("interface")
    p_interface.add_argument("--json", action="store_true")
    p_prepare = sub.add_parser("prepare")
    p_prepare.add_argument("--out", required=True)
    p_prepare.add_argument("--tree", default=TREE)
    args = parser.parse_args(argv)
    if args.command == "interface":
        print(json.dumps(interface_payload(), indent=2, sort_keys=True))
        return 0
    if args.command == "prepare":
        manifest = prepare(args.out, tree=args.tree)
        print(json.dumps({
            "ok": True, "out": str(Path(args.out).resolve()),
            "arms": [a["name"] for a in manifest["arms"]],
            "input_files": manifest["input_files"],
            "expected_sha256": manifest["expected"]["sha256"],
            "manifest": str((Path(args.out) / "manifest.json").resolve()),
        }, indent=2, sort_keys=True))
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
