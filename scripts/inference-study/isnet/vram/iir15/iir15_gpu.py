#!/usr/bin/env python3
"""DIR-15 offline preparation and analysis helpers for 512/1024/2048 squares.

Reuses the DIR-14 small-image qualification (37x341, dir14.json) and the
locked DIR-12 host/wire/shader contracts.  This module is offline only: it
has no subprocess, no bare GPU run/build/verify CLI and no device entry.
The coordinator compiles iir15_ref.cpp / iir15_vulkan.cpp and runs generation
and capture_vk10 under experiment_gate.py with the original double locks.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import struct
import sys
from statistics import median


_HERE = Path(__file__).resolve().parent
_VRAM = _HERE.parent
if str(_VRAM) not in sys.path:
    sys.path.insert(0, str(_VRAM))

import iir11  # noqa: E402
import iir12  # noqa: E402
import iir13  # noqa: E402


TREE = "cc83e07"
INTERFACE_SCHEMA = "iir15-interface-v1"
TOOL_NAME = "iir15/iir15_gpu.py"
REF_SOURCE = "iir15/iir15_ref.cpp"
HOST_SOURCE = "host/iir15_vulkan.cpp"
HOST_ORIGIN = "iir12/iir12_vulkan.cpp"
CAPS_SOURCE = "iir14/iir14_caps.cpp"
DOCS = "iir15/README.md"
TEST_FILE = "iir15/test_iir15.py"

SIZES = (512, 1024, 2048)
SEED = 2026
PATTERN = "mixed"
CHANNELS = 3
WIRE_HEADER_BYTES = 136
WIRE_FORMAT = "IIR10IN1"
OUTPUT_FORMAT = "raw_f32_le"

HOST_LIMITS = {
    "max_dim": 2048,
    "max_pixels": 4194304,
    "max_input_file_bytes": 128 * 1024 * 1024,
    "max_allocation_bytes": 256 * 1024 * 1024,
    "max_total_requested_bytes": 256 * 1024 * 1024,
    "max_fused_rows": 167,
    "max_compute_shared_memory_bytes": 49152,
}
HOST_ONLY_LIMIT_CHANGE = (
    "kMaxPixels=4194304ULL and width==height in {512,1024,2048}; "
    "IIR10IN1 wire, DIR10_READY/G/DIR10_DRAINED/X handshake, shader "
    "loading, barriers and stats unchanged")
HOST_DERIVATION = (
    "prepare derives <OUT>/host/iir15_vulkan.cpp from "
    "iir12/iir12_vulkan.cpp by strict anchor replacement; no full old-host "
    "copy is kept in iir15/")

_ARM_SPECS = (
    ("S128", "stream", 128, "none"),
    ("P128", "fused", 128, "private"),
    ("H128", "fused", 128, "shared"),
    ("P167", "fused", 167, "private"),
    ("H96", "fused", 96, "shared"),
    ("P96", "fused", 96, "private"),
)
ORDER_FORWARD = tuple(name for name, _, _, _ in _ARM_SPECS)
ORDER_REVERSE = tuple(reversed(ORDER_FORWARD))

REUSED_SHADERS = {
    "horizontal": "iir11/iir11_horizontal.comp",
    "vertical_full": "iir11/iir11_vertical_full.comp",
    "vertical_stream": "iir11/iir11_vertical_stream.comp",
}
SPV_NAMES = {
    "horizontal": "iir11_horizontal.spv",
    "vertical_full": "iir11_vertical_full.spv",
    "vertical_stream": "iir11_vertical_stream.spv",
    "fused": "iir12_vertical_fused.spv",
}

REUSED_QUALIFICATION = {
    "tree": "98a1dab",
    "evidence": "dir14.json",
    "readme": "iir14/README.md",
    "small_width": 37,
    "small_height": 341,
    "small_arms": ["S128", "P128", "H128", "P167", "H64", "H96"],
    "note": "DIR-14 small-image qualification (12/12 exact, 454212 FP32 "
            "words) is the prerequisite for DIR-15 large-square runs; "
            "prepare derives host/iir15_vulkan.cpp from iir12/iir12_vulkan.cpp "
            "by strict anchors with kMaxPixels=4194304ULL and the "
            "512/1024/2048 square guard.",
}

PAIRS = (
    {"label": "B128_S128_to_P128", "a": "P128", "b": "S128",
     "strip_rows": 128, "same_strip_height": True},
    {"label": "B128_P128_to_H128", "a": "H128", "b": "P128",
     "strip_rows": 128, "same_strip_height": True},
    {"label": "B96_P96_to_H96", "a": "H96", "b": "P96",
     "strip_rows": 96, "same_strip_height": True},
    {"label": "P167_to_P128", "a": "P167", "b": "P128",
     "strip_rows": 167, "same_strip_height": False},
    {"label": "P96_to_P128", "a": "P96", "b": "P128",
     "strip_rows": 96, "same_strip_height": False},
)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def file_sha256(path, chunk_size=1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(chunk_size), b""):
            h.update(chunk)
    return h.hexdigest()


def wire_header_bytes() -> bytes:
    """136-byte IIR10IN1 header template: magic/version/flags/weights/coeffs.

    width/height/strip_rows are left as zero; iir15_ref gen fills them per
    image/arm.  Coefficients/weights are the locked default DIR-10/11 values.
    """
    active = list(iir11.ACTIVE)
    eff = iir11.effective_coefficients(iir11.SIGMAS, active)
    flags = 1 if iir11.FUSED_FMA else 0
    for c, enabled in enumerate(eff["active_effective"]):
        if enabled:
            flags |= 1 << (1 + c)
    weights = list(iir11.WEIGHT)
    coeffs = [v for row in eff["coefficients"] for v in row]
    if len(weights) != 3 or len(coeffs) != 24:
        raise ValueError("default wire header shape mismatch")
    blob = (struct.pack("<8s5I", b"IIR10IN1", 1, 0, 0, 0, flags)
            + struct.pack("<3f", *weights)
            + struct.pack("<24f", *coeffs))
    if len(blob) != WIRE_HEADER_BYTES:
        raise ValueError("wire header length mismatch")
    return blob


def wire_header_metadata() -> dict:
    blob = wire_header_bytes()
    magic, version, width, height, strip_rows, flags = struct.unpack_from(
        "<8s5I", blob, 0)
    weights = struct.unpack_from("<3f", blob, 28)
    coeffs = struct.unpack_from("<24f", blob, 40)
    return {
        "magic": magic.decode("ascii"),
        "version": version,
        "template_width": width,
        "template_height": height,
        "template_strip_rows": strip_rows,
        "flags": flags,
        "fused_fma": bool(flags & 1),
        "active_effective": [bool(flags & (1 << (1 + c)))
                             for c in range(3)],
        "weights": list(weights),
        "coefficients": list(coeffs),
        "header_bytes": len(blob),
        "sha256": sha256_bytes(blob),
    }


_HOST_KMAX_ANCHOR = "constexpr uint64_t kMaxPixels = 1000000ULL;"
_HOST_KMAX_REPLACEMENT = "constexpr uint64_t kMaxPixels = 4194304ULL;"
_HOST_DIM_ANCHOR = (
    "    if (in.width == 0u || in.width > kMaxDim ||\n"
    "        in.height == 0u || in.height > kMaxDim) {\n"
    "        throw std::runtime_error(\"dimensions out of range\");\n"
    "    }\n")
_HOST_DIM_REPLACEMENT = _HOST_DIM_ANCHOR + (
    "    if (in.width != in.height ||\n"
    "        (in.width != 512u && in.width != 1024u && in.width != 2048u)) {\n"
    "        throw std::runtime_error(\"DIR-15 only supports 512/1024/2048 "
    "squares\");\n"
    "    }\n")


def derive_host_source(source_text: str) -> str:
    """Derive the DIR-15 host from iir12 source with strict anchors only.

    Exactly two anchors must occur once each: kMaxPixels=1000000ULL ->
    4194304ULL, and the dimensions block gains the square-size guard
    512/1024/2048.  Any drift raises instead of silently copying a host.
    """
    if source_text.count(_HOST_KMAX_ANCHOR) != 1:
        raise ValueError("strict kMaxPixels anchor not found exactly once")
    derived = source_text.replace(
        _HOST_KMAX_ANCHOR, _HOST_KMAX_REPLACEMENT, 1)
    if derived.count(_HOST_DIM_ANCHOR) != 1:
        raise ValueError("strict dimensions anchor not found exactly once")
    derived = derived.replace(_HOST_DIM_ANCHOR, _HOST_DIM_REPLACEMENT, 1)
    if derived.count(_HOST_KMAX_REPLACEMENT) != 1:
        raise ValueError("derived kMaxPixels anchor count mismatch")
    if derived.count("DIR-15 only supports 512/1024/2048 squares") != 1:
        raise ValueError("derived square guard count mismatch")
    return derived


def arm_definition(name, width, height) -> dict:
    if (type(width) is not int or type(height) is not int
            or width != height or width not in SIZES):
        raise ValueError(
            "arm_definition only supports 512/1024/2048 squares")
    spec = next((s for s in _ARM_SPECS if s[0] == name), None)
    if spec is None:
        raise ValueError("unknown arm: %s" % name)
    _, mode, strip_rows, storage = spec
    if mode == "fused":
        iir12._validate_fused_strip_rows(strip_rows, height)
    geom = iir11._geometry(width, height, strip_rows)
    sched = iir12.schedule_model(mode, width, height, strip_rows)
    alloc = iir12.allocations(mode, width, height, strip_rows)
    lines = geom["lines"]
    workgroups_b23 = (lines + 63) // 64
    launched = workgroups_b23 * 64
    idle = launched - lines
    horizontal_strip_groups = (3 * strip_rows + 63) // 64
    horizontal_full_groups = (3 * height + 63) // 64
    vertical_groups = (3 * width + 63) // 64
    max_dispatch_groups_x = max(
        horizontal_strip_groups, horizontal_full_groups, vertical_groups)
    shared_bytes = 64 * 4 * strip_rows if storage == "shared" else 0
    strips = geom["strip_count"]
    tail_start_y = (strips - 1) * strip_rows
    tail_rows = height - tail_start_y
    row_words = width * CHANNELS
    col_words = height * CHANNELS
    seam_boundaries = [i * strip_rows for i in range(1, strips)]
    input_bytes = WIRE_HEADER_BYTES + 24 * width * height
    output_bytes = geom["p_bytes"]
    limits_ok = (
        width <= HOST_LIMITS["max_dim"]
        and height <= HOST_LIMITS["max_dim"]
        and width * height <= HOST_LIMITS["max_pixels"]
        and input_bytes <= HOST_LIMITS["max_input_file_bytes"]
        and alloc["total_requested_bytes"]
            <= HOST_LIMITS["max_total_requested_bytes"]
        and all(e["requested_bytes"] <= HOST_LIMITS["max_allocation_bytes"]
                for e in alloc["entries"])
        and (mode != "fused"
             or strip_rows <= HOST_LIMITS["max_fused_rows"])
        and shared_bytes <= HOST_LIMITS["max_compute_shared_memory_bytes"])
    return {
        "name": name,
        "width": width,
        "height": height,
        "mode": mode,
        "strip_rows": strip_rows,
        "storage": storage,
        "required": True,
        "required_shared_bytes": shared_bytes,
        "shared_bytes_per_workgroup": shared_bytes,
        "dispatches_per_strip": 5 if mode == "stream" else 4,
        "workgroup_size": 64,
        "dispatch_groups": {
            "horizontal_strip_max": horizontal_strip_groups,
            "horizontal_full": horizontal_full_groups,
            "vertical": vertical_groups,
            "max_x": max_dispatch_groups_x,
        },
        "max_dispatch_groups_x": max_dispatch_groups_x,
        "workgroups_per_b23": workgroups_b23,
        "launched_invocations_per_b23": launched,
        "effective_column_channels": lines,
        "idle_launched_invocations_per_b23": idle,
        "p_bytes": geom["p_bytes"],
        "words": geom["n_values"],
        "input_bytes": input_bytes,
        "output_bytes": output_bytes,
        "input_file": "input_b%d.bin" % strip_rows,
        "expected_file": "expected.bin",
        "spv_dir": "sizes/%d/arms/%s/spv" % (width, name),
        "shader_source": (
            "sizes/%d/arms/%s/shader.comp" % (width, name)
            if mode == "fused" else None),
        "spv_name": SPV_NAMES["fused"] if mode == "fused" else None,
        "geometry": {
            "width": width, "height": height, "strip_rows": strip_rows,
            "strip_count": strips, "last_strip_rows": tail_rows,
            "lines": lines, "n_values": geom["n_values"],
            "p_bytes": geom["p_bytes"],
            "row_bytes": geom["row_bytes"],
            "state_bytes": geom["state_bytes"],
            "state_count": geom["state_count"],
            "strip_bytes": geom["strip_bytes"],
            "bottom_bytes": geom["bottom_bytes"],
            "carry_slot_bytes": geom["carry_slot_bytes"],
            "scratch_bytes": geom["scratch_bytes"],
            "upload_staging_bytes": geom["upload_staging_bytes"],
            "readback_staging_bytes": geom["readback_staging_bytes"],
        },
        "schedule": {
            "commands": sched["commands"],
            "barriers": sched["barriers"],
            "submissions": sched["submissions"],
            "barrier_breakdown": dict(sched["barrier_breakdown"]),
            "timing_boundary": sched["timing_boundary"],
            "in_shader_barriers": 0,
            "cross_workgroup_sync": False,
            "strip_count": sched["strip_count"],
            "last_strip_rows": sched["last_strip_rows"],
        },
        "allocation_model": {
            "mode": alloc["mode"],
            "entries": alloc["entries"],
            "total_requested_bytes": alloc["total_requested_bytes"],
            "device_requested_bytes": alloc["device_requested_bytes"],
            "staging_requested_bytes": alloc["staging_requested_bytes"],
            "scratch_requested_bytes": alloc["scratch_requested_bytes"],
            "upload_staging_bytes": alloc["upload_staging_bytes"],
            "readback_staging_bytes": alloc["readback_staging_bytes"],
        },
        "endpoints_tail_seams": {
            "width": width, "height": height, "channels": CHANNELS,
            "strip_rows": strip_rows, "strip_count": strips,
            "tail_start_y": tail_start_y, "tail_rows": tail_rows,
            "tail_word_count": tail_rows * row_words,
            "first_row_word_count": row_words,
            "last_row_word_count": row_words,
            "first_column_word_count": col_words,
            "last_column_word_count": col_words,
            "seam_boundaries_y": seam_boundaries,
            "seam_count": len(seam_boundaries),
            "seam_word_count": 2 * row_words,
        },
        "limits": {
            "host_limits": dict(HOST_LIMITS),
            "limits_ok": limits_ok,
            "input_bytes": input_bytes,
            "output_bytes": output_bytes,
            "shared_bytes_per_workgroup": shared_bytes,
        },
    }


def arm_definitions(width, height) -> list:
    return [arm_definition(name, width, height)
            for name in ORDER_FORWARD]


def size_definition(width, height) -> dict:
    if (type(width) is not int or type(height) is not int
            or width != height or width not in SIZES):
        raise ValueError("size_definition only supports 512/1024/2048 squares")
    arms = arm_definitions(width, height)
    geom_arms = {a["name"]: a for a in arms}
    return {
        "width": width,
        "height": height,
        "size": "%dx%d" % (width, height),
        "out_subdir": str(width),
        "words": width * height * CHANNELS,
        "p_bytes": 12 * width * height,
        "input_bytes": WIRE_HEADER_BYTES + 24 * width * height,
        "output_bytes": 12 * width * height,
        "strip_rows_list": [96, 128, 167],
        "input_files": {
            "96": "input_b96.bin",
            "128": "input_b128.bin",
            "167": "input_b167.bin",
        },
        "expected_file": "expected.bin",
        "order_forward": list(ORDER_FORWARD),
        "order_reverse": list(ORDER_REVERSE),
        "same_strip_height_pairs": [
            p for p in PAIRS if p["same_strip_height"]],
        "strip_height_controls": [
            p for p in PAIRS if not p["same_strip_height"]],
        "arms": arms,
        "arm_schedule_summary": {
            a["name"]: {
                "mode": a["mode"],
                "strip_rows": a["strip_rows"],
                "storage": a["storage"],
                "commands": a["schedule"]["commands"],
                "barriers": a["schedule"]["barriers"],
                "submissions": 1,
                "strip_count": a["geometry"]["strip_count"],
                "last_strip_rows": a["geometry"]["last_strip_rows"],
                "workgroups_per_b23": a["workgroups_per_b23"],
                "workgroup_size": a["workgroup_size"],
                "max_dispatch_groups_x": a["max_dispatch_groups_x"],
                "launched_invocations_per_b23":
                    a["launched_invocations_per_b23"],
                "effective_column_channels": a["effective_column_channels"],
                "required_shared_bytes": a["required_shared_bytes"],
                "allocation_total_requested_bytes":
                    a["allocation_model"]["total_requested_bytes"],
                "allocation_device_requested_bytes":
                    a["allocation_model"]["device_requested_bytes"],
                "allocation_staging_requested_bytes":
                    a["allocation_model"]["staging_requested_bytes"],
            }
            for a in arms
        },
    }


def prepare(out_dir, tree=TREE) -> dict:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "bin").mkdir(parents=True, exist_ok=True)
    (out / "host").mkdir(parents=True, exist_ok=True)
    origin_text = (_VRAM / HOST_ORIGIN).read_text(encoding="utf-8")
    host_text = derive_host_source(origin_text)
    (out / "host" / "iir15_vulkan.cpp").write_text(
        host_text, encoding="utf-8", newline="\n")
    header = wire_header_bytes()
    header_path = out / "wire_header.bin"
    header_path.write_bytes(header)
    sizes_manifest = []
    for width in SIZES:
        height = width
        size_def = size_definition(width, height)
        size_dir = out / "sizes" / str(width)
        size_dir.mkdir(parents=True, exist_ok=True)
        for arm in size_def["arms"]:
            arm_dir = out / "sizes" / str(width) / "arms" / arm["name"]
            (arm_dir / "spv").mkdir(parents=True, exist_ok=True)
            if arm["mode"] == "fused":
                src = iir13.shader_source(
                    arm["strip_rows"], arm["storage"])
                (arm_dir / "shader.comp").write_text(
                    src, encoding="utf-8", newline="\n")
        size_def["wire_header_file"] = "wire_header.bin"
        size_def["wire_header_sha256"] = sha256_bytes(header)
        size_def["generation_plan"] = {
            "command_template": [
                "<REF>", "gen",
                "--width", str(width), "--height", str(height),
                "--out-dir", "<OUT>/sizes/%d" % width,
                "--wire-header", "<OUT>/wire_header.bin",
                "--strip-rows-list", "96,128,167",
                "--seed", str(SEED),
                "--stats", "<OUT>/sizes/%d/gen_stats.json" % width,
            ],
            "input_files": size_def["input_files"],
            "expected_file": size_def["expected_file"],
            "note": "coordinator runs iir15_ref gen under gate per D15-* "
                    "size; no Python large-array generation",
        }
        size_def["run_plan"] = {
            "execution_owner": "coordinator capture_vk10 (DIR-10 guard, "
                               "double locks, forward/reverse independent "
                               "processes, stop on first error); this tool "
                               "has no subprocess/bare run/device entry",
            "handshake": {
                "ready_stdout": "DIR10_READY\n",
                "go_stdin": "G",
                "drained_stdout": "DIR10_DRAINED\n",
                "release_stdin": "X",
            },
            "host_exe": "bin/iir15_vulkan.exe",
            "orders": ["forward", "reverse"],
            "arm_processes": [
                {
                    "arm": a["name"],
                    "mode": a["mode"],
                    "strip_rows": a["strip_rows"],
                    "storage": a["storage"],
                    "required_shared_bytes": a["required_shared_bytes"],
                    "input_file": "sizes/%d/%s" % (width, a["input_file"]),
                    "spv_dir": a["spv_dir"],
                    "argv": [
                        "<HOST>", a["mode"],
                        "--input", "<OUT>/sizes/%d/%s"
                                   % (width, a["input_file"]),
                        "--output", "<OUT>/sizes/%d/arms/%s/output.bin"
                                    % (width, a["name"]),
                        "--spv-dir", "<OUT>/" + a["spv_dir"],
                        "--stats", "<OUT>/sizes/%d/arms/%s/stats.json"
                                   % (width, a["name"]),
                    ],
                }
                for a in size_def["arms"]
            ],
        }
        sizes_manifest.append(size_def)
    manifest = {
        "schema": INTERFACE_SCHEMA,
        "tree": tree,
        "tool": TOOL_NAME,
        "version": 1,
        "input_spec": {
            "pattern": PATTERN,
            "seed": SEED,
            "channels": CHANNELS,
            "wire_format": WIRE_FORMAT,
            "output_format": OUTPUT_FORMAT,
            "wire_header_file": "wire_header.bin",
            "wire_header_sha256": sha256_bytes(header),
            "wire_header": wire_header_metadata(),
            "sizes": list(SIZES),
            "note": "synthetic mixed FP32 seed 2026; same frame/old_acc/"
                    "coeffs/weights per size, only header strip_rows changes",
        },
        "sizes": sizes_manifest,
        "reused_qualification": dict(REUSED_QUALIFICATION),
        "reused_host": {
            "source": HOST_SOURCE,
            "origin": HOST_ORIGIN,
            "derived_by": "strict anchor replacement in prepare",
            "derivation": HOST_DERIVATION,
            "only_limit_change": HOST_ONLY_LIMIT_CHANGE,
            "host_limits": dict(HOST_LIMITS),
        },
        "host_source": HOST_SOURCE,
        "host_origin": HOST_ORIGIN,
        "host_derivation": HOST_DERIVATION,
        "ref_source": REF_SOURCE,
        "caps_source": CAPS_SOURCE,
        "reused_shader_sources": dict(REUSED_SHADERS),
        "spv_names": dict(SPV_NAMES),
        "build_plan": {
            "host_exe": "bin/iir15_vulkan.exe",
            "ref_exe": "bin/iir15_ref.exe",
            "caps_exe": "bin/iir14_caps.exe",
            "host_compile": "g++ -std=c++20 -O2 -static -static-libgcc "
                            "-static-libstdc++ -I <VULKAN_INCLUDE> "
                            "<OUT>/host/iir15_vulkan.cpp -o "
                            "<OUT>/bin/iir15_vulkan.exe",
            "ref_compile": "g++ -std=c++20 -O2 -ffp-contract=off "
                           "-fno-fast-math -static -static-libgcc "
                           "-static-libstdc++ iir15/iir15_ref.cpp -o "
                           "<OUT>/bin/iir15_ref.exe",
            "caps_compile": "g++ -std=c++20 -O2 -static -static-libgcc "
                            "-static-libstdc++ -I <VULKAN_INCLUDE> "
                            "iir14/iir14_caps.cpp -o <OUT>/bin/iir14_caps.exe",
        },
        "limits": [
            "synthetic FP32 squares 512/1024/2048 only; no product/private "
            "evidence",
            "no subprocess or bare GPU run/device entry in iir15_gpu.py; "
            "coordinator experiment_gate/capture_vk10 owns compilation, "
            "iir15_ref generation and GPU execution",
            "host is generated at prepare from iir12/iir12_vulkan.cpp by "
            "strict anchor replacement (kMaxPixels=4194304ULL and square "
            "guard 512/1024/2048); no full old-host copy is kept in iir15/; "
            "wire/handshake/barriers/stats unchanged",
            "large-image input/expected generation is C++ iir15_ref, not "
            "Python lists; iir15_gpu.py only writes small metadata/headers",
            "no claim of real register allocation/spill, DRAM bandwidth, "
            "occupancy or device benefit",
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
    static_flags = ["-static", "-static-libgcc", "-static-libstdc++"]
    commands = [
        [gxx, "-std=c++20", "-O2"] + static_flags
        + ["-I", str(vulkan_include), str(out / HOST_SOURCE),
           "-o", str(bin_dir / "iir15_vulkan.exe")],
        [gxx, "-std=c++20", "-O2", "-ffp-contract=off", "-fno-fast-math"]
        + static_flags
        + [str(vram / REF_SOURCE),
           "-o", str(bin_dir / "iir15_ref.exe")],
        [gxx, "-std=c++20", "-O2"] + static_flags
        + ["-I", str(vulkan_include), str(vram / CAPS_SOURCE),
           "-o", str(bin_dir / "iir14_caps.exe")],
    ]
    for size in manifest["sizes"]:
        width = size["width"]
        for arm in size["arms"]:
            spv_dir = out / arm["spv_dir"]
            reused = [
                ("horizontal", SPV_NAMES["horizontal"]),
                ("vertical_stream", SPV_NAMES["vertical_stream"]),
            ]
            if arm["mode"] == "fused":
                reused += [
                    ("vertical_full", SPV_NAMES["vertical_full"]),
                ]
            for key, name in reused:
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


def generation_commands(manifest_path, ref_exe=None) -> list:
    manifest_path = Path(manifest_path).resolve()
    out = manifest_path.parent
    ref = str(Path(ref_exe).resolve()) if ref_exe else str(
        out / "bin" / "iir15_ref.exe")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    commands = []
    for size in manifest["sizes"]:
        cmd = list(size["generation_plan"]["command_template"])
        cmd = [ref if c == "<REF>" else
               c.replace("<OUT>", str(out)) for c in cmd]
        commands.append(cmd)
    return commands


def _read_range(handle, offset, length) -> bytes:
    handle.seek(offset)
    data = handle.read(length)
    if len(data) != length:
        raise ValueError("short read at %d length %d" % (offset, length))
    return data


def streaming_compare(actual_path, expected_path,
                      chunk_size=1 << 20) -> dict:
    """Strict streaming word compare of two non-empty finite raw f32 files.

    Rejects empty files, non-word-multiple sizes, size mismatches, short or
    incomplete reads, word mismatches and non-finite binary32 words in either
    file (identical NaN/Inf words therefore cannot pass).
    """
    if chunk_size <= 0 or chunk_size % 4 != 0:
        raise ValueError("chunk_size must be positive multiple of 4")
    size_a = os.path.getsize(actual_path)
    size_b = os.path.getsize(expected_path)
    errors = []
    if size_a == 0:
        errors.append("empty_actual")
    if size_b == 0:
        errors.append("empty_expected")
    if size_a % 4 != 0:
        errors.append("actual_size_not_word_multiple")
    if size_b % 4 != 0:
        errors.append("expected_size_not_word_multiple")
    if size_a != size_b:
        errors.append("size_mismatch")
    size_ok = (size_a == size_b and size_a > 0 and size_a % 4 == 0)
    mismatch_words = 0
    first_mismatch = None
    nonfinite_a = 0
    nonfinite_b = 0
    first_nonfinite_a = None
    first_nonfinite_b = None
    words_read_a = 0
    words_read_b = 0
    common_offset = 0
    words_compared = 0
    with open(actual_path, "rb") as fa, open(expected_path, "rb") as fb:
        while True:
            ca = fa.read(chunk_size)
            cb = fb.read(chunk_size)
            if not ca and not cb:
                break
            wa_words = len(ca) // 4
            wb_words = len(cb) // 4
            wa = (struct.unpack("<%dI" % wa_words, ca[:wa_words * 4])
                  if wa_words else ())
            wb = (struct.unpack("<%dI" % wb_words, cb[:wb_words * 4])
                  if wb_words else ())
            for i, word in enumerate(wa):
                if (word & 0x7F800000) == 0x7F800000:
                    if first_nonfinite_a is None:
                        first_nonfinite_a = words_read_a + i
                    nonfinite_a += 1
            for i, word in enumerate(wb):
                if (word & 0x7F800000) == 0x7F800000:
                    if first_nonfinite_b is None:
                        first_nonfinite_b = words_read_b + i
                    nonfinite_b += 1
            common = min(wa_words, wb_words)
            if common:
                for i in range(common):
                    if wa[i] != wb[i]:
                        if first_mismatch is None:
                            first_mismatch = common_offset + i
                        mismatch_words += 1
                words_compared += common
                common_offset += common
            words_read_a += wa_words
            words_read_b += wb_words
    if nonfinite_a:
        errors.append("nonfinite_words_actual")
    if nonfinite_b:
        errors.append("nonfinite_words_expected")
    if size_a > 0 and size_a % 4 == 0 and words_read_a != size_a // 4:
        errors.append("actual_words_not_fully_read")
    if size_b > 0 and size_b % 4 == 0 and words_read_b != size_b // 4:
        errors.append("expected_words_not_fully_read")
    if size_a == size_b and size_a > 0 and size_a % 4 == 0 \
            and words_compared != size_a // 4:
        errors.append("compared_words_incomplete")
    exact = bool(
        not errors and size_ok and mismatch_words == 0
        and nonfinite_a == 0 and nonfinite_b == 0
        and words_read_a == size_a // 4
        and words_read_b == size_b // 4
        and words_compared == size_a // 4)
    return {
        "actual_bytes": size_a,
        "expected_bytes": size_b,
        "size_ok": size_ok,
        "nonempty": size_a > 0 and size_b > 0,
        "finite": nonfinite_a == 0 and nonfinite_b == 0,
        "errors": errors,
        "words_read_actual": words_read_a,
        "words_read_expected": words_read_b,
        "words_compared": words_compared,
        "mismatch_words": mismatch_words,
        "first_mismatch_word": first_mismatch,
        "nonfinite_words_actual": nonfinite_a,
        "nonfinite_words_expected": nonfinite_b,
        "first_nonfinite_word_actual": first_nonfinite_a,
        "first_nonfinite_word_expected": first_nonfinite_b,
        "exact": exact,
    }


def _slice_report_files(fa, fb, ranges) -> dict:
    """Compare a slice defined by ordered byte ranges [(offset, length), ...]."""
    sha_a = hashlib.sha256()
    sha_b = hashlib.sha256()
    mismatch = 0
    first_word = None
    word_count = 0
    for offset, length in ranges:
        a = _read_range(fa, offset, length)
        b = _read_range(fb, offset, length)
        sha_a.update(a)
        sha_b.update(b)
        if a != b:
            for i, (wa, wb) in enumerate(zip(
                    struct.unpack("<%dI" % (length // 4), a),
                    struct.unpack("<%dI" % (length // 4), b))):
                if wa != wb:
                    if first_word is None:
                        first_word = word_count + i
                    mismatch += 1
        word_count += length // 4
    return {
        "word_count": word_count,
        "output_sha256": sha_a.hexdigest(),
        "expected_sha256": sha_b.hexdigest(),
        "mismatch_words": mismatch,
        "first_mismatch_word": first_word,
        "exact": mismatch == 0,
    }


def _endpoint_words(fa, fb, offset):
    a = _read_range(fa, offset, 12)
    b = _read_range(fb, offset, 12)
    return {
        "output_words_u32": list(struct.unpack("<3I", a)),
        "expected_words_u32": list(struct.unpack("<3I", b)),
    }


def endpoint_tail_seam_report_files(actual_path, expected_path,
                                    width, height, strip_rows,
                                    channels=CHANNELS) -> dict:
    """Streaming endpoint/column/tail/seam exact report for large outputs."""
    if width <= 0 or height <= 0:
        raise ValueError("bad dimensions")
    if not 1 <= strip_rows <= height:
        raise ValueError("bad strip_rows")
    words = width * height * channels
    expected_bytes = words * 4
    size_a = os.path.getsize(actual_path)
    size_b = os.path.getsize(expected_path)
    errors = []
    if size_a != expected_bytes:
        errors.append("actual_size_mismatch")
    if size_b != expected_bytes:
        errors.append("expected_size_mismatch")
    if errors:
        return {"ok": False, "errors": errors, "all_exact": False,
                "actual_bytes": size_a, "expected_bytes": size_b}
    row_bytes = width * channels * 4
    strip_count = (height + strip_rows - 1) // strip_rows
    tail_start_y = (strip_count - 1) * strip_rows
    tail_rows = height - tail_start_y
    first_row_range = [(0, row_bytes)]
    last_row_range = [((height - 1) * row_bytes, row_bytes)]
    first_col_ranges = [(y * row_bytes, channels * 4)
                        for y in range(height)]
    last_col_ranges = [(y * row_bytes + (width - 1) * channels * 4,
                        channels * 4) for y in range(height)]
    tail_ranges = [(tail_start_y * row_bytes,
                    tail_rows * row_bytes)]
    seam_reports = []
    with open(actual_path, "rb") as fa, open(expected_path, "rb") as fb:
        first_row = _slice_report_files(fa, fb, first_row_range)
        first_row.update(_endpoint_words(fa, fb, 0))
        last_row = _slice_report_files(fa, fb, last_row_range)
        last_row.update(_endpoint_words(
            fa, fb, (height - 1) * row_bytes))
        first_col = _slice_report_files(fa, fb, first_col_ranges)
        first_col.update(_endpoint_words(fa, fb, 0))
        last_col = _slice_report_files(fa, fb, last_col_ranges)
        last_col.update(_endpoint_words(
            fa, fb, (height - 1) * row_bytes
            + (width - 1) * channels * 4))
        tail = _slice_report_files(fa, fb, tail_ranges)
        tail_first = _slice_report_files(
            fa, fb, [(tail_start_y * row_bytes, row_bytes)])
        tail_first.update(_endpoint_words(
            fa, fb, tail_start_y * row_bytes))
        tail_last = _slice_report_files(
            fa, fb, [((height - 1) * row_bytes, row_bytes)])
        tail_last.update(_endpoint_words(
            fa, fb, (height - 1) * row_bytes))
        tail["first_row"] = tail_first
        tail["last_row"] = tail_last
        for i in range(1, strip_count):
            y_before = i * strip_rows - 1
            y_after = i * strip_rows
            before_off = y_before * row_bytes
            after_off = y_after * row_bytes
            seam = _slice_report_files(
                fa, fb, [(before_off, row_bytes),
                         (after_off, row_bytes)])
            seam["boundary_y"] = y_after
            seam["rows"] = [y_before, y_after]
            seam["row_before"] = _slice_report_files(
                fa, fb, [(before_off, row_bytes)])
            seam["row_after"] = _slice_report_files(
                fa, fb, [(after_off, row_bytes)])
            seam_reports.append(seam)
    report = {
        "ok": True,
        "errors": [],
        "width": width, "height": height, "channels": channels,
        "strip_rows": strip_rows, "strip_count": strip_count,
        "tail_start_y": tail_start_y, "tail_rows": tail_rows,
        "tail_word_count": tail_rows * width * channels,
        "first_row": first_row,
        "last_row": last_row,
        "first_column": first_col,
        "last_column": last_col,
        "tail_strip": tail,
        "seams": seam_reports,
    }
    report["all_exact"] = (
        first_row["exact"] and last_row["exact"]
        and first_col["exact"] and last_col["exact"]
        and tail["exact"] and all(s["exact"] for s in seam_reports))
    return report


def _validate_arm_caps(arm: dict, caps) -> dict:
    errors = []
    if not isinstance(caps, dict):
        return {
            "checked": True,
            "valid": False,
            "errors": ["caps_not_object"],
            "required_shared_bytes": arm["required_shared_bytes"],
            "workgroup_size": arm["workgroup_size"],
            "max_dispatch_groups_x": arm["max_dispatch_groups_x"],
        }
    required_shared = arm["required_shared_bytes"]
    caps_shared = caps.get("max_compute_shared_memory_size")
    if type(caps_shared) is not int or caps_shared <= 0:
        errors.append("caps_missing_or_invalid_shared_memory_limit")
    elif required_shared > caps_shared:
        errors.append("caps_shared_memory_insufficient_%d_gt_%d"
                      % (required_shared, caps_shared))
    workgroup_size = arm["workgroup_size"]
    if workgroup_size != 64:
        errors.append("arm_workgroup_size_not_64")
    invocations = caps.get("max_compute_work_group_invocations")
    if type(invocations) is not int or invocations < workgroup_size:
        errors.append("caps_workgroup_invocations_insufficient_for_64")
    size_x = caps.get("max_workgroup_size_x")
    if type(size_x) is not int or size_x < workgroup_size:
        errors.append("caps_workgroup_size_x_insufficient_for_64")
    for key in ("max_workgroup_size_y", "max_workgroup_size_z"):
        if key in caps:
            value = caps.get(key)
            if type(value) is not int or value < 1:
                errors.append("caps_invalid_%s" % key)
    max_count_x = caps.get("max_workgroup_count_x")
    if type(max_count_x) is not int or max_count_x < 1:
        errors.append("caps_missing_or_invalid_workgroup_count_x")
    elif max_count_x < arm["max_dispatch_groups_x"]:
        errors.append("caps_workgroup_count_x_insufficient_%d_gt_%d"
                      % (arm["max_dispatch_groups_x"], max_count_x))
    for key, groups in arm["dispatch_groups"].items():
        if groups <= 0:
            errors.append("invalid_dispatch_groups_%s" % key)
        elif type(max_count_x) is int and groups > max_count_x:
            errors.append("caps_dispatch_bound_exceeded_%s_%d_gt_%d"
                          % (key, groups, max_count_x))
    if "result" in caps and caps.get("result") != "ok":
        errors.append("caps_result_not_ok")
    if "vendor_id" in caps and caps.get("vendor_id") != 0x10DE:
        errors.append("caps_vendor_not_nvidia")
    return {
        "checked": True,
        "valid": not errors,
        "errors": errors,
        "required_shared_bytes": required_shared,
        "max_compute_shared_memory_size": caps_shared,
        "workgroup_size": workgroup_size,
        "max_compute_work_group_invocations": invocations,
        "max_workgroup_size_x": size_x,
        "max_workgroup_count_x": max_count_x,
        "dispatch_groups": dict(arm["dispatch_groups"]),
        "max_dispatch_groups_x": arm["max_dispatch_groups_x"],
    }


def validate_arm_stats(arm: dict, stats: dict, caps=None) -> dict:
    errors = []
    width = arm["width"]
    height = arm["height"]
    strip_rows = arm["strip_rows"]
    mode = arm["mode"]
    try:
        iir12.validate_measured_stats(
            stats, mode, width, height, strip_rows,
            fused_fma=True, active_mask=7)
    except Exception as exc:
        errors.append("validate_measured_stats: %s" % exc)
    if isinstance(stats, dict):
        if stats.get("vendor_id") != 0x10DE:
            errors.append("vendor_id_not_nvidia")
        if caps is not None and isinstance(caps, dict):
            for key in ("device_name", "queue_family_index", "api_version"):
                if stats.get(key) != caps.get(key):
                    errors.append("%s_mismatch_caps" % key)
        elif caps is not None:
            errors.append("caps_not_object")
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
        "timing_boundary": timing.get("boundary")
                           if isinstance(timing, dict) else None,
        "submit_to_fence_ms": elapsed_ms,
        "valid": (
            isinstance(timing, dict)
            and isinstance(elapsed_ms, (int, float))
            and math.isfinite(elapsed_ms) and elapsed_ms > 0
            and timing.get("boundary") == iir12.TIMING_BOUNDARY
            and isinstance(stats, dict)
            and stats.get("submissions") == 1),
    }
    limits = arm.get("limits", {})
    allocs = stats.get("allocs") if isinstance(stats, dict) else None
    alloc_bytes = (
        [a.get("allocation_bytes") for a in allocs
         if isinstance(a, dict)
         and isinstance(a.get("allocation_bytes"), int)]
        if isinstance(allocs, list) else [])
    measured_total_alloc = sum(alloc_bytes)
    max_single_alloc = max(alloc_bytes) if alloc_bytes else 0
    within_allocation_limit = (
        measured_total_alloc <= HOST_LIMITS["max_allocation_bytes"]
        and max_single_alloc <= HOST_LIMITS["max_allocation_bytes"]
        and arm["allocation_model"]["total_requested_bytes"]
        <= HOST_LIMITS["max_total_requested_bytes"])
    if not within_allocation_limit:
        errors.append("allocation_limit_exceeded")
    memory = {
        "allocation_count": stats.get("allocation_count")
                            if isinstance(stats, dict) else None,
        "device_memory_peak_bytes": stats.get("device_memory_peak_bytes")
                                    if isinstance(stats, dict) else None,
        "device_local_peak_bytes": stats.get("device_local_peak_bytes")
                                   if isinstance(stats, dict) else None,
        "requested_total_bytes":
            arm["allocation_model"]["total_requested_bytes"],
        "requested_device_bytes":
            arm["allocation_model"]["device_requested_bytes"],
        "requested_staging_bytes":
            arm["allocation_model"]["staging_requested_bytes"],
        "limits_ok": limits.get("limits_ok") is True,
        "measured_total_allocation_bytes": measured_total_alloc,
        "max_single_allocation_bytes": max_single_alloc,
        "within_256mib_allocation_limit": within_allocation_limit,
        "input_bytes": arm.get("input_bytes"),
        "output_bytes": arm.get("output_bytes"),
        "shared_bytes_per_workgroup":
            arm.get("shared_bytes_per_workgroup"),
    }
    if limits.get("limits_ok") is not True:
        errors.append("arm_limits_not_ok")
    caps_report = {
        "checked": False,
        "valid": None,
        "errors": [],
        "required_shared_bytes": arm["required_shared_bytes"],
        "workgroup_size": arm["workgroup_size"],
        "max_dispatch_groups_x": arm["max_dispatch_groups_x"],
    }
    if caps is not None:
        caps_report = _validate_arm_caps(arm, caps)
        if not caps_report["valid"]:
            errors.extend("caps: %s" % e for e in caps_report["errors"])
    return {
        "ok": not errors,
        "errors": errors,
        "barriers": barriers,
        "schedule": schedule,
        "fence": fence,
        "memory": memory,
        "caps": caps_report,
    }


RECORD_ORDERS = ("forward", "reverse")
RECORDS_PER_SIZE = len(ORDER_FORWARD) * len(RECORD_ORDERS)

FENCE_FIELD_MEANINGS = {
    "submit_to_fence_ms": (
        "host steady_clock from immediately before vkQueueSubmit to "
        "immediately after vkWaitForFences; includes upload copies, all "
        "compute dispatches and final-output copy; excludes G/DRAINED/X "
        "handshake, CPU map, finite validation, file writes and "
        "vkQueueWaitIdle drain"),
    "g_to_drained_ms": (
        "wall time from writing G to reading DIR10_DRAINED; includes "
        "pre-vkQueueSubmit/G handshake overhead, submit-to-fence, "
        "post-fence readback/validation, vkQueueWaitIdle drain and ack"),
    "g_to_drained_minus_submit_ms": (
        "g_to_drained_ms - submit_to_fence_ms; includes pre-submit overhead "
        "before vkQueueSubmit plus post-fence readback/validation/drain/ack; "
        "NOT pure post-fence drain"),
    "outside_g_to_drained_ms": (
        "total_elapsed_ms - g_to_drained_ms; includes startup/registration "
        "before G and exit/cleanup after DIR10_DRAINED"),
    "fence_drain_total_ms": (
        "g_to_drained_ms window from G write through DIR10_DRAINED ack; "
        "includes pre-submit overhead, fence wait and post-fence drain/ack"),
    "g_to_drained_total_ms": (
        "alias of fence_drain_total_ms (g_to_drained_ms); G write through "
        "DIR10_DRAINED ack including pre-submit overhead"),
    "fence_drain_exit_total_ms": (
        "g_to_drained_ms + drained_to_exit_ms when drained_to_exit_ms is "
        "supplied"),
}


def _is_finite_number(value, *, positive=False, nonnegative=False):
    if type(value) not in (int, float):
        return False
    if not math.isfinite(value):
        return False
    if positive:
        return value > 0
    if nonnegative:
        return value >= 0
    return True


def _validate_record_batch(records):
    """Validate a capture batch: per size exactly 12 unique forward/reverse records."""
    errors = []
    index = {}
    per_size_counts = {}
    if not isinstance(records, (list, tuple)):
        return {}, ["records_not_list"]
    if len(records) == 0:
        return {}, ["empty_records"]
    expected_keys = {(arm, order) for arm in ORDER_FORWARD
                     for order in RECORD_ORDERS}
    for pos, rec in enumerate(records):
        if not isinstance(rec, dict):
            errors.append("record_%d_not_object" % pos)
            continue
        width = rec.get("width")
        arm = rec.get("arm")
        order = rec.get("order")
        if type(width) is not int or width not in SIZES:
            errors.append("record_%d_bad_size_label" % pos)
            continue
        if type(arm) is not str or arm not in ORDER_FORWARD:
            errors.append("record_%d_bad_arm_label" % pos)
            continue
        if type(order) is not str or order not in RECORD_ORDERS:
            errors.append("record_%d_bad_order_label" % pos)
            continue
        if "size" in rec:
            size_label = rec.get("size")
            if size_label not in (None, width, str(width),
                                  "%dx%d" % (width, width)):
                errors.append("record_%d_bad_size_string" % pos)
                continue
        if "height" in rec and rec.get("height") not in (None, width):
            errors.append("record_%d_bad_height_label" % pos)
            continue
        key = (width, arm, order)
        if key in index:
            errors.append("duplicate_record_%s_%s_%s" % key)
        else:
            index[key] = rec
        per_size_counts[width] = per_size_counts.get(width, 0) + 1
    if not index:
        if not errors:
            errors.append("empty_records")
        return index, errors
    for width in sorted(per_size_counts):
        keys = {(k[1], k[2]) for k in index if k[0] == width}
        missing = expected_keys - keys
        if missing:
            errors.append("incomplete_size_%d_missing_%d"
                          % (width, len(missing)))
        if len(keys) != len(expected_keys):
            errors.append("incomplete_size_%d_unique_%d_not_12"
                          % (width, len(keys)))
        if per_size_counts[width] != len(expected_keys):
            errors.append("size_%d_record_count_%d_not_12"
                          % (width, per_size_counts[width]))
    return index, errors


def _validate_pairs(pairs):
    errors = []
    valid = []
    if not isinstance(pairs, (list, tuple)) or not pairs:
        return [], ["empty_pairs"]
    labels = set()
    for pos, pair in enumerate(pairs):
        if not isinstance(pair, dict):
            errors.append("pair_%d_not_object" % pos)
            continue
        label = pair.get("label")
        a = pair.get("a")
        b = pair.get("b")
        strip_rows = pair.get("strip_rows")
        same = pair.get("same_strip_height")
        if not isinstance(label, str) or not label or label in labels:
            errors.append("pair_%d_bad_label" % pos)
            continue
        if a not in ORDER_FORWARD or b not in ORDER_FORWARD or a == b:
            errors.append("pair_%d_bad_arm_label" % pos)
            continue
        if type(strip_rows) is not int or strip_rows <= 0:
            errors.append("pair_%d_bad_strip_rows" % pos)
            continue
        if type(same) is not bool:
            errors.append("pair_%d_bad_same_strip_height" % pos)
            continue
        labels.add(label)
        valid.append(pair)
    return valid, errors


def _get_record_peak(record):
    for key in ("dedicated_peak_mib", "process_peak_mib"):
        if key in record:
            value = record.get(key)
            return (float(value)
                    if _is_finite_number(value, positive=True) else None)
    sample = record.get("sample")
    if isinstance(sample, dict) and "peak" in sample:
        value = sample.get("peak")
        return (float(value)
                if _is_finite_number(value, positive=True) else None)
    return None


def _get_record_host_peaks(record):
    stats = record.get("stats") if isinstance(record.get("stats"), dict) else {}
    row = record.get("row") if isinstance(record.get("row"), dict) else {}
    local = record.get("device_local_peak_bytes",
                       stats.get("device_local_peak_bytes", row.get("local")))
    total = record.get("device_memory_peak_bytes",
                       stats.get("device_memory_peak_bytes", row.get("total")))
    return local, total


def recompute_peak_deltas(records, pairs=None) -> dict:
    """Recompute dedicated peak deltas (MiB) and host allocation peak deltas.

    Requires non-empty, finite, unique, correctly labelled records with
    exactly 12 entries per size tier (6 arms x forward/reverse); rejects
    empty, incomplete, duplicate, wrong-label and non-finite inputs.
    """
    pair_list, pair_errors = _validate_pairs(PAIRS if pairs is None else pairs)
    index, batch_errors = _validate_record_batch(records)
    errors = list(pair_errors) + list(batch_errors)
    for (width, arm, order), rec in sorted(index.items()):
        peak = _get_record_peak(rec)
        if peak is None:
            errors.append(
                "missing_or_nonfinite_dedicated_peak_%d_%s_%s"
                % (width, arm, order))
        local, total = _get_record_host_peaks(rec)
        if not _is_finite_number(local, nonnegative=True):
            errors.append(
                "missing_or_nonfinite_device_local_peak_%d_%s_%s"
                % (width, arm, order))
        if not _is_finite_number(total, nonnegative=True):
            errors.append(
                "missing_or_nonfinite_device_memory_peak_%d_%s_%s"
                % (width, arm, order))
    sizes = sorted({k[0] for k in index})
    results = []
    for width in sizes:
        for pair in pair_list:
            entry = {
                "width": width,
                "label": pair["label"],
                "a": pair["a"],
                "b": pair["b"],
                "strip_rows": pair["strip_rows"],
                "same_strip_height": pair["same_strip_height"],
                "dedicated_peak_delta_mib_by_order": {},
                "device_local_peak_delta_bytes_by_order": {},
                "device_total_peak_delta_bytes_by_order": {},
            }
            for order in RECORD_ORDERS:
                ra = index.get((width, pair["a"], order))
                rb = index.get((width, pair["b"], order))
                if ra is None or rb is None:
                    errors.append("missing_record_%d_%s_%s" % (
                        width, pair["label"], order))
                    continue
                pa, pb = _get_record_peak(ra), _get_record_peak(rb)
                if pa is not None and pb is not None:
                    entry["dedicated_peak_delta_mib_by_order"][order] = (
                        round(pa - pb, 6))
                la, ta = _get_record_host_peaks(ra)
                lb, tb = _get_record_host_peaks(rb)
                if (_is_finite_number(la, nonnegative=True)
                        and _is_finite_number(lb, nonnegative=True)):
                    entry["device_local_peak_delta_bytes_by_order"][order] = (
                        la - lb)
                if (_is_finite_number(ta, nonnegative=True)
                        and _is_finite_number(tb, nonnegative=True)):
                    entry["device_total_peak_delta_bytes_by_order"][order] = (
                        ta - tb)
            ded = list(entry["dedicated_peak_delta_mib_by_order"].values())
            if len(ded) == 2:
                entry["dedicated_peak_delta_mib_median"] = round(
                    float(median(ded)), 6)
            results.append(entry)
    return {"ok": not errors, "errors": errors, "sizes": sizes,
            "pairs": results, "records_per_size": RECORDS_PER_SIZE}


def _record_timing(record):
    stats = record.get("stats") if isinstance(record.get("stats"), dict) else {}
    row = record.get("row") if isinstance(record.get("row"), dict) else {}
    timing = stats.get("timing") if isinstance(
        stats.get("timing"), dict) else {}
    submit = record.get("submit_to_fence_ms",
                        record.get("submitMs",
                                   timing.get("elapsed_ms",
                                              row.get("submitMs"))))
    g_to_drained = record.get("g_to_drained_ms",
                              record.get("wallMs"))
    if g_to_drained is None:
        timing2 = record.get("timing")
        if isinstance(timing2, dict):
            g_to_drained = timing2.get("g_to_drained_ms")
    total = record.get("total_elapsed_ms", record.get("totalMs"))
    if total is None:
        if _is_finite_number(record.get("elapsed_sec"), nonnegative=True):
            total = record["elapsed_sec"] * 1000.0
        elif isinstance(record.get("sample"), dict) and _is_finite_number(
                record["sample"].get("elapsedSec"), nonnegative=True):
            total = record["sample"]["elapsedSec"] * 1000.0
        elif isinstance(record.get("timing"), dict) and _is_finite_number(
                record["timing"].get("total_elapsed_ms"), nonnegative=True):
            total = record["timing"]["total_elapsed_ms"]
    drained_to_exit = record.get("drained_to_exit_ms",
                                 record.get("exit_after_drained_ms"))
    return submit, g_to_drained, total, drained_to_exit


def recompute_fence_drain_cost(records) -> dict:
    """Recompute G-to-drained/fence/process cost with strict batch validation.

    Requires non-empty, finite, unique, correctly labelled records with
    exactly 12 entries per size tier (6 arms x forward/reverse), enforces
    0 < submit_to_fence_ms <= g_to_drained_ms <= total_elapsed_ms, and
    renames the old post-fence field: g_to_drained_minus_submit_ms is the
    G-to-drained window minus the host submit-to-fence timer, so it includes
    pre-submit overhead plus post-fence drain/ack (not pure post-fence drain).
    """
    index, batch_errors = _validate_record_batch(records)
    errors = list(batch_errors)
    derived = []
    for (width, arm, order), rec in sorted(index.items()):
        submit, g_to_drained, total, drained_to_exit = _record_timing(rec)
        item = {
            "width": width, "arm": arm, "order": order,
            "submit_to_fence_ms": submit,
            "g_to_drained_ms": g_to_drained,
            "total_elapsed_ms": total,
        }
        values = [submit, g_to_drained, total]
        if any(not _is_finite_number(v, positive=True) for v in values):
            errors.append("missing_or_nonfinite_timing_%s_%s_%s" % (
                width, arm, order))
            item["valid"] = False
            derived.append(item)
            continue
        if (drained_to_exit is not None
                and not _is_finite_number(
                    drained_to_exit, nonnegative=True)):
            errors.append("nonfinite_drained_to_exit_%s_%s_%s" % (
                width, arm, order))
            item["valid"] = False
            derived.append(item)
            continue
        if not (0 < submit <= g_to_drained <= total):
            errors.append("timing_order_inequality_%s_%s_%s" % (
                width, arm, order))
        remainder = g_to_drained - submit
        outside = total - g_to_drained
        item.update({
            "g_to_drained_minus_submit_ms": remainder,
            "g_to_drained_minus_submit_meaning":
                FENCE_FIELD_MEANINGS["g_to_drained_minus_submit_ms"],
            "fence_drain_total_ms": g_to_drained,
            "fence_drain_total_meaning":
                FENCE_FIELD_MEANINGS["fence_drain_total_ms"],
            "g_to_drained_total_ms": g_to_drained,
            "g_to_drained_total_meaning":
                FENCE_FIELD_MEANINGS["g_to_drained_total_ms"],
            "outside_g_to_drained_ms": outside,
            "outside_g_to_drained_meaning":
                FENCE_FIELD_MEANINGS["outside_g_to_drained_ms"],
            "identity_submit_plus_g_minus_submit_equals_g_to_drained": (
                abs(submit + remainder - g_to_drained) < 1e-9),
            "fence_drain_share_of_total": round(
                g_to_drained / total, 6),
            "valid": (0 < submit <= g_to_drained <= total),
        })
        if drained_to_exit is not None:
            item["drained_to_exit_ms"] = drained_to_exit
            item["fence_drain_exit_total_ms"] = (
                g_to_drained + drained_to_exit)
            item["fence_drain_exit_total_meaning"] = (
                FENCE_FIELD_MEANINGS["fence_drain_exit_total_ms"])
        derived.append(item)
    by_key = {}
    for item in derived:
        key = "%s:%s:%s" % (item["width"], item["arm"], item["order"])
        by_key[key] = item
    return {
        "ok": not errors,
        "errors": errors,
        "records": derived,
        "by_key": by_key,
        "records_per_size": RECORDS_PER_SIZE,
        "field_meanings": dict(FENCE_FIELD_MEANINGS),
    }


def interface_payload() -> dict:
    return {
        "schema": INTERFACE_SCHEMA,
        "tree": TREE,
        "tool": TOOL_NAME,
        "ref_source": REF_SOURCE,
        "host_source": HOST_SOURCE,
        "host_origin": HOST_ORIGIN,
        "host_derivation": HOST_DERIVATION,
        "caps_source": CAPS_SOURCE,
        "docs": DOCS,
        "test": TEST_FILE,
        "cli": {
            "prepare": "python -B iir15/iir15_gpu.py prepare --out <OUT>",
            "interface": "python -B iir15/iir15_gpu.py interface",
        },
        "build_commands": "iir15_gpu.build_commands(manifest_path, "
                          "vulkan_include, vram_root=None, "
                          "glslang='glslangValidator', gxx='g++') -> "
                          "list[list[str]]; g++ flags include -static "
                          "-static-libgcc -static-libstdc++ for WinLibs "
                          "static runtime; iir15_ref additionally uses "
                          "-ffp-contract=off -fno-fast-math",
        "generation_commands": "iir15_gpu.generation_commands("
                               "manifest_path, ref_exe=None) -> "
                               "list[list[str]] for iir15_ref gen per size",
        "offline_functions": [
            "wire_header_bytes", "wire_header_metadata", "arm_definition",
            "arm_definitions", "size_definition", "derive_host_source",
            "prepare",
            "build_commands", "generation_commands", "streaming_compare",
            "endpoint_tail_seam_report_files", "validate_arm_stats",
            "recompute_peak_deltas", "recompute_fence_drain_cost",
            "file_sha256", "interface_payload",
        ],
        "review_helper": "iir15/test_iir15._fake_stats",
        "reused_qualification": dict(REUSED_QUALIFICATION),
        "reused_host": {
            "source": HOST_SOURCE,
            "origin": HOST_ORIGIN,
            "derived_by": "strict anchor replacement in prepare",
            "derivation": HOST_DERIVATION,
            "only_limit_change": HOST_ONLY_LIMIT_CHANGE,
            "host_limits": dict(HOST_LIMITS),
        },
        "sizes": list(SIZES),
        "arms": [
            {"name": name, "mode": mode, "strip_rows": strip_rows,
             "storage": storage}
            for name, mode, strip_rows, storage in _ARM_SPECS],
        "order_forward": list(ORDER_FORWARD),
        "order_reverse": list(ORDER_REVERSE),
        "pairs": [dict(p) for p in PAIRS],
        "host_limits": dict(HOST_LIMITS),
        "analysis_contract": {
            "arm_definition_sizes": list(SIZES),
            "workgroup_size": 64,
            "records_per_size": RECORDS_PER_SIZE,
            "record_batch": (
                "per size exactly 12 unique records: 6 arms x forward/reverse; "
                "empty/incomplete/duplicate/wrong-label/non-finite rejected"),
            "streaming_compare": (
                "rejects empty, non-word-multiple, size mismatch, short or "
                "incomplete reads, word mismatch and non-finite words in "
                "either file; requires all words read"),
            "caps_checks_when_provided": [
                "max_compute_shared_memory_size >= required_shared_bytes "
                "(real device limit)",
                "max_compute_work_group_invocations >= 64 and "
                "max_workgroup_size_x >= 64",
                "max_workgroup_count_x >= horizontal strip/full and vertical "
                "dispatch group bounds",
            ],
            "fence_renamed_field": (
                "g_to_drained_minus_submit_ms includes pre-submit overhead "
                "plus post-fence drain/ack; not pure post-fence drain"),
            "cpp_ref_subcommands": ["gen", "ref"],
        },
        "execution_owner": "coordinator experiment_gate/capture_vk10 "
                           "(DIR-10 guard, double locks, forward/reverse "
                           "independent processes, stop on first error, "
                           "outputs adjacent dir-15); this tool has no "
                           "subprocess, no bare GPU run/build/verify CLI "
                           "and no device entry",
        "commands_note": "All dynamic build/test/GPU commands are executed "
                         "by the coordinator under experiment_gate.py with "
                         "the original double locks; this authoring task runs "
                         "no dynamic command.",
        "limits": [
            "synthetic FP32 squares 512/1024/2048 only; no product/private "
            "evidence",
            "reuses DIR-14 small-image qualification and locked iir12 "
            "host/wire/shader contracts",
            "large-image input/expected generation is C++ iir15_ref under "
            "gate, avoiding Python large arrays/peak",
            "no subprocess or bare GPU run/device entry in tool; coordinator "
            "capture_vk10 owns execution and DIR-10 guard",
            "no claim of real register allocation/spill, DRAM bandwidth, "
            "occupancy or device benefit",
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
            "sizes": [s["width"] for s in manifest["sizes"]],
            "manifest": str((Path(args.out) / "manifest.json").resolve()),
        }, indent=2, sort_keys=True))
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
