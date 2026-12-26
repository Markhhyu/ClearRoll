#!/usr/bin/env python3
"""DIR-21 512x512 three-version comparison and offline strict-anchor instrumentation.

Static synthetic module only.  Reuses the read-only DIR-18/19/20 model and
reference sources; never starts a process, compiles, or touches a device.
"""
from __future__ import annotations

import copy
import hashlib
import importlib
import json
import math
from pathlib import Path
import re
import struct
import sys

_HERE = Path(__file__).resolve().parent
_VRAM = _HERE.parent

WIDTH = 512
HEIGHT = 512
STRIP_ROWS = 85
PRIMARY = {"width": 37, "height": 341, "strip_rows": 85}
TIERS = (
    {"width": 37, "height": 341, "strip_rows": 85},
    {"width": 512, "height": 512, "strip_rows": 85},
)
VERSIONS = ("18", "19", "20")
MODES = ("exact", "reset-x", "reset-y")
BUDGET_BYTES = 4 * 1024 * 1024
RESIDENT_CAP_BYTES = 256 * 1024 * 1024
BREAKDOWN_KEY = "dir21_breakdown"
BREAKDOWN_KEYS = (
    "version",
    "submissions",
    "fence_waits",
    "submit_to_wait_ms",
    "pure_wait_ms",
    "host_map_ms",
    "host_unmap_ms",
    "host_pack_ms",
    "host_unpack_ms",
    "host_map_calls",
    "host_unmap_calls",
    "host_pack_calls",
    "host_pack_bytes",
    "host_unpack_calls",
    "host_unpack_bytes",
    "host_components_ms",
    "write_transfer_bytes",
    "read_transfer_bytes",
    "total_transfer_bytes",
    "total_cost_ms",
    "stream_wall_ms",
    "stream_wall_available",
    "device_peak_bytes",
    "device_local_peak_bytes",
    "external_full_frame_bytes",
    "external_full_frame_measured",
    "total_device_plus_external_peak_bytes",
    "budget_bytes",
)
BREAKDOWN_MS_KEYS = (
    "submit_to_wait_ms",
    "pure_wait_ms",
    "host_map_ms",
    "host_unmap_ms",
    "host_pack_ms",
    "host_unpack_ms",
    "host_components_ms",
    "total_cost_ms",
    "stream_wall_ms",
)
BREAKDOWN_INT_KEYS = (
    "submissions",
    "fence_waits",
    "host_map_calls",
    "host_unmap_calls",
    "host_pack_calls",
    "host_pack_bytes",
    "host_unpack_calls",
    "host_unpack_bytes",
    "write_transfer_bytes",
    "read_transfer_bytes",
    "total_transfer_bytes",
    "device_peak_bytes",
    "device_local_peak_bytes",
    "external_full_frame_bytes",
    "total_device_plus_external_peak_bytes",
    "budget_bytes",
)
BREAKDOWN_BOOL_KEYS = ("stream_wall_available", "external_full_frame_measured")
SUM_TOLERANCE_MS = 1e-6
PROTOTYPE_IDS = {
    "18": "iir18_tiled_v1",
    "19": "iir19_budget_v1",
    "20": "iir20_dynamic_batch_v1",
}
PRECISION_LINE = "out.precision(std::numeric_limits<double>::max_digits10);"
ORIGINAL_INSTRUMENT_ANCHORS = {
    "19": (
        "#include <chrono>",
        "int main(int argc, char** argv) {",
        "check_vk(api_.vkCreateDevice(",
        '"vkCreateDevice");\n    api_.vkGetDeviceQueue',
        "gpu.allocated = static_cast<uint64_t>(req.size);",
        'std::fprintf(stdout, "DIR10_READY\\n");',
        'out << "  \\"x_tiles\\": "',
    ),
    "20": (
        "#include <chrono>",
        "int main(int argc, char** argv) {",
        "check_vk(api_.vkCreateDevice(",
        '"vkCreateDevice");',
        '"vkAllocateMemory");',
        'std::fprintf(stdout, "DIR10_READY\\n");',
        'out << "  \\"x_tiles\\": "',
    ),
}
ORIGINAL_INSTRUMENT_ANCHORS["18"] = ORIGINAL_INSTRUMENT_ANCHORS["19"]
HOST_PATHS = {
    "18": _VRAM / "iir18" / "iir18_vulkan.cpp",
    "19": _VRAM / "iir19" / "iir19_vulkan.cpp",
    "20": _VRAM / "iir20" / "iir20_vulkan.cpp",
}


def _load_readonly(version: str):
    """Load or reuse the iirNN.iirNN namespace package without polluting sys.path."""
    full_name = "iir%s.iir%s" % (version, version)
    if full_name in sys.modules:
        return sys.modules[full_name]
    saved_path = list(sys.path)
    inserted = str(_VRAM) not in sys.path
    if inserted:
        sys.path.insert(0, str(_VRAM))
    try:
        return importlib.import_module(full_name)
    finally:
        sys.path[:] = saved_path


iir18 = _load_readonly("18")
iir19 = _load_readonly("19")
iir20 = _load_readonly("20")
READONLY_MODELS = {"18": iir18, "19": iir19, "20": iir20}


def normalize_version(version) -> str:
    if isinstance(version, bool):
        raise ValueError("DIR21 version must be 18, 19 or 20")
    if isinstance(version, int):
        value = str(version)
    elif isinstance(version, str):
        value = version.strip().lower()
    else:
        raise ValueError("DIR21 version must be 18, 19 or 20")
    for token in VERSIONS:
        if value in (token, "iir" + token, "vulkan" + token):
            return token
        if value.startswith("iir" + token + "_"):
            return token
        if value.startswith("vulkan" + token + "_"):
            return token
    raise ValueError("unsupported DIR21 version: %r" % (version,))


def _anchor_apply(version: str, text: str, anchors) -> str:
    result = text
    for anchor, replacement in anchors:
        count = result.count(anchor)
        if count != 1:
            raise ValueError(
                "DIR21 version %s strict anchor count %d != 1: %r" % (
                    version, count, anchor))
        result = result.replace(anchor, replacement, 1)
    return result


def _breakdown_block(version: str) -> str:
    if version == "20":
        return (
            '    out << "  \\"dir21_breakdown\\": {"\n'
            '        << "\\"version\\": \\"20\\", "\n'
            '        << "\\"submissions\\": " << submission_count_\n'
            '        << ", \\"fence_waits\\": " << fence_wait_count_\n'
            '        << ", \\"submit_to_wait_ms\\": " << elapsed_ms_\n'
            '        << ", \\"pure_wait_ms\\": " << fence_wait_ms_total_\n'
            '        << ", \\"host_map_ms\\": " << map_ms_total_\n'
            '        << ", \\"host_unmap_ms\\": " << unmap_ms_total_\n'
            '        << ", \\"host_pack_ms\\": " << host_pack_ms_total_\n'
            '        << ", \\"host_unpack_ms\\": " << host_unpack_ms_total_\n'
            '        << ", \\"host_map_calls\\": " << map_count_\n'
            '        << ", \\"host_unmap_calls\\": " << unmap_count_\n'
            '        << ", \\"host_pack_calls\\": " << host_pack_calls_\n'
            '        << ", \\"host_pack_bytes\\": " << host_pack_bytes_\n'
            '        << ", \\"host_unpack_calls\\": " << host_unpack_calls_\n'
            '        << ", \\"host_unpack_bytes\\": " << host_unpack_bytes_\n'
            '        << ", \\"host_components_ms\\": " << '
            "(map_ms_total_ + unmap_ms_total_ + host_pack_ms_total_ + "
            "host_unpack_ms_total_)\n"
            '        << ", \\"write_transfer_bytes\\": " << upload_bytes_\n'
            '        << ", \\"read_transfer_bytes\\": " << readback_bytes_\n'
            '        << ", \\"total_transfer_bytes\\": " << '
            "(upload_bytes_ + readback_bytes_)\n"
            '        << ", \\"total_cost_ms\\": " << '
            "(elapsed_ms_ + map_ms_total_ + unmap_ms_total_ + "
            "host_pack_ms_total_ + host_unpack_ms_total_)\n"
            '        << ", \\"stream_wall_ms\\": " << stream_wall_ms_\n'
            '        << ", \\"stream_wall_available\\": true"\n'
            '        << ", \\"device_peak_bytes\\": " << peak_bytes_\n'
            '        << ", \\"device_local_peak_bytes\\": " << peak_local_bytes_\n'
            '        << ", \\"external_full_frame_bytes\\": " << '
            "external_full_frame_bytes_\n"
            '        << ", \\"external_full_frame_measured\\": true"\n'
            '        << ", \\"total_device_plus_external_peak_bytes\\": " << '
            "(peak_bytes_ + external_full_frame_bytes_)\n"
            '        << ", \\"budget_bytes\\": " << kDir20VramBudgetBytes\n'
            '        << "},\\n";\n'
        )
    if version == "19":
        return (
            '    out << "  \\"dir21_breakdown\\": {"\n'
            '        << "\\"version\\": \\"19\\", "\n'
            '        << "\\"submissions\\": " << submission_count_\n'
            '        << ", \\"fence_waits\\": " << fence_wait_count_\n'
            '        << ", \\"submit_to_wait_ms\\": " << elapsed_ms_\n'
            '        << ", \\"pure_wait_ms\\": " << fence_wait_ms_total_\n'
            '        << ", \\"host_map_ms\\": " << dir21_map_ms_\n'
            '        << ", \\"host_unmap_ms\\": " << dir21_unmap_ms_\n'
            '        << ", \\"host_pack_ms\\": " << dir21_pack_ms_\n'
            '        << ", \\"host_unpack_ms\\": " << dir21_unpack_ms_\n'
            '        << ", \\"host_map_calls\\": " << dir21_map_calls_\n'
            '        << ", \\"host_unmap_calls\\": " << dir21_unmap_calls_\n'
            '        << ", \\"host_pack_calls\\": " << dir21_pack_calls_\n'
            '        << ", \\"host_pack_bytes\\": " << dir21_pack_bytes_\n'
            '        << ", \\"host_unpack_calls\\": " << dir21_unpack_calls_\n'
            '        << ", \\"host_unpack_bytes\\": " << dir21_unpack_bytes_\n'
            '        << ", \\"host_components_ms\\": " << '
            "(dir21_map_ms_ + dir21_unmap_ms_ + dir21_pack_ms_ + "
            "dir21_unpack_ms_)\n"
            '        << ", \\"write_transfer_bytes\\": " << upload_bytes_\n'
            '        << ", \\"read_transfer_bytes\\": " << readback_bytes_\n'
            '        << ", \\"total_transfer_bytes\\": " << '
            "(upload_bytes_ + readback_bytes_)\n"
            '        << ", \\"total_cost_ms\\": " << '
            "(elapsed_ms_ + dir21_map_ms_ + dir21_unmap_ms_ + "
            "dir21_pack_ms_ + dir21_unpack_ms_)\n"
            '        << ", \\"stream_wall_ms\\": " << stream_wall_ms_\n'
            '        << ", \\"stream_wall_available\\": true"\n'
            '        << ", \\"device_peak_bytes\\": " << peak_bytes_\n'
            '        << ", \\"device_local_peak_bytes\\": " << peak_local_bytes_\n'
            '        << ", \\"external_full_frame_bytes\\": " << '
            "external_full_frame_bytes_\n"
            '        << ", \\"external_full_frame_measured\\": true"\n'
            '        << ", \\"total_device_plus_external_peak_bytes\\": " << '
            "(peak_bytes_ + external_full_frame_bytes_)\n"
            '        << ", \\"budget_bytes\\": " << kDir19VramBudgetBytes\n'
            '        << "},\\n";\n'
        )
    if version == "18":
        total = (
            "(elapsed_ms_ + dir21_map_ms_ + dir21_unmap_ms_ + "
            "dir21_pack_ms_ + dir21_unpack_ms_)")
        return (
            '    out << "  \\"dir21_breakdown\\": {"\n'
            '        << "\\"version\\": \\"18\\", "\n'
            '        << "\\"submissions\\": " << submission_count_\n'
            '        << ", \\"fence_waits\\": " << submission_count_\n'
            '        << ", \\"submit_to_wait_ms\\": " << elapsed_ms_\n'
            '        << ", \\"pure_wait_ms\\": " << dir21_wait_ms_\n'
            '        << ", \\"host_map_ms\\": " << dir21_map_ms_\n'
            '        << ", \\"host_unmap_ms\\": " << dir21_unmap_ms_\n'
            '        << ", \\"host_pack_ms\\": " << dir21_pack_ms_\n'
            '        << ", \\"host_unpack_ms\\": " << dir21_unpack_ms_\n'
            '        << ", \\"host_map_calls\\": " << dir21_map_calls_\n'
            '        << ", \\"host_unmap_calls\\": " << dir21_unmap_calls_\n'
            '        << ", \\"host_pack_calls\\": " << dir21_pack_calls_\n'
            '        << ", \\"host_pack_bytes\\": " << dir21_pack_bytes_\n'
            '        << ", \\"host_unpack_calls\\": " << dir21_unpack_calls_\n'
            '        << ", \\"host_unpack_bytes\\": " << dir21_unpack_bytes_\n'
            '        << ", \\"host_components_ms\\": " << '
            "(dir21_map_ms_ + dir21_unmap_ms_ + dir21_pack_ms_ + "
            "dir21_unpack_ms_)\n"
            '        << ", \\"write_transfer_bytes\\": " << upload_bytes_\n'
            '        << ", \\"read_transfer_bytes\\": " << readback_bytes_\n'
            '        << ", \\"total_transfer_bytes\\": " << '
            "(upload_bytes_ + readback_bytes_)\n"
            '        << ", \\"total_cost_ms\\": " << ' + total + "\n"
            '        << ", \\"stream_wall_ms\\": " << ' + total + "\n"
            '        << ", \\"stream_wall_available\\": false"\n'
            '        << ", \\"device_peak_bytes\\": " << peak_bytes_\n'
            '        << ", \\"device_local_peak_bytes\\": " << peak_local_bytes_\n'
            '        << ", \\"external_full_frame_bytes\\": 0"\n'
            '        << ", \\"external_full_frame_measured\\": false"\n'
            '        << ", \\"total_device_plus_external_peak_bytes\\": " << '
            "peak_bytes_\n"
            '        << ", \\"budget_bytes\\": " << kDir18AllocationCapBytes\n'
            '        << "},\\n";\n'
        )
    raise ValueError("unsupported DIR21 version: %r" % (version,))


def _instrument_anchors(version: str):
    x_tiles = '    out << "  \\"x_tiles\\": "'
    if version == "20":
        return [
            (
                "    " + PRECISION_LINE,
                "    " + PRECISION_LINE,
            ),
            (x_tiles, _breakdown_block("20") + x_tiles),
        ]
    if version == "19":
        return [
            (
                "    double elapsed_ms_ = 0.0;",
                "    double elapsed_ms_ = 0.0;\n"
                "    double dir21_map_ms_ = 0.0;\n"
                "    double dir21_unmap_ms_ = 0.0;\n"
                "    double dir21_pack_ms_ = 0.0;\n"
                "    double dir21_unpack_ms_ = 0.0;\n"
                "    uint64_t dir21_map_calls_ = 0u;\n"
                "    uint64_t dir21_unmap_calls_ = 0u;\n"
                "    uint64_t dir21_pack_calls_ = 0u;\n"
                "    uint64_t dir21_pack_bytes_ = 0u;\n"
                "    uint64_t dir21_unpack_calls_ = 0u;\n"
                "    uint64_t dir21_unpack_bytes_ = 0u;",
            ),
            (
                "    std::ostringstream out;",
                "    std::ostringstream out;\n"
                "    " + PRECISION_LINE,
            ),
            (
                "        check_vk(api_.vkMapMemory(device_, buffers_[buf_upload_].memory, 0u,",
                "        const auto dir21_map_upload_start = "
                "std::chrono::steady_clock::now();\n"
                "        check_vk(api_.vkMapMemory(device_, buffers_[buf_upload_].memory, 0u,",
            ),
            (
                '                 "vkMapMemory(upload)");',
                '                 "vkMapMemory(upload)");\n'
                "        dir21_map_ms_ += std::chrono::duration<double, std::milli>(\n"
                "            std::chrono::steady_clock::now() - "
                "dir21_map_upload_start).count();\n"
                "        ++dir21_map_calls_;",
            ),
            (
                "        uint8_t* upload_base = static_cast<uint8_t*>(upload_map);",
                "        uint8_t* upload_base = static_cast<uint8_t*>(upload_map);\n"
                "        const auto dir21_pack_start = "
                "std::chrono::steady_clock::now();",
            ),
            (
                "            pack_horizontal(src1, start, end,\n"
                "                            reinterpret_cast<float*>(upload_base));",
                "            pack_horizontal(src1, start, end,\n"
                "                            reinterpret_cast<float*>(upload_base));\n"
                "            ++dir21_pack_calls_;\n"
                "            dir21_pack_bytes_ += tile_bytes;",
            ),
            (
                "            pack_vertical(src1, start, end,\n"
                "                          reinterpret_cast<float*>(upload_base));",
                "            pack_vertical(src1, start, end,\n"
                "                          reinterpret_cast<float*>(upload_base));\n"
                "            ++dir21_pack_calls_;\n"
                "            dir21_pack_bytes_ += tile_bytes;",
            ),
            (
                "                pack_vertical(*src2, start, end,\n"
                "                              reinterpret_cast<float*>(\n"
                "                                  upload_base + slot_stride_));",
                "                pack_vertical(*src2, start, end,\n"
                "                              reinterpret_cast<float*>(\n"
                "                                  upload_base + slot_stride_));\n"
                "                ++dir21_pack_calls_;\n"
                "                dir21_pack_bytes_ += tile_bytes;",
            ),
            (
                "        api_.vkUnmapMemory(device_, buffers_[buf_upload_].memory);",
                "        dir21_pack_ms_ += std::chrono::duration<double, std::milli>(\n"
                "            std::chrono::steady_clock::now() - "
                "dir21_pack_start).count();\n"
                "        const auto dir21_unmap_upload_start = "
                "std::chrono::steady_clock::now();\n"
                "        api_.vkUnmapMemory(device_, buffers_[buf_upload_].memory);\n"
                "        dir21_unmap_ms_ += std::chrono::duration<double, std::milli>(\n"
                "            std::chrono::steady_clock::now() - "
                "dir21_unmap_upload_start).count();\n"
                "        ++dir21_unmap_calls_;",
            ),
            (
                "        check_vk(api_.vkMapMemory(device_, buffers_[buf_readback_].memory, 0u,",
                "        const auto dir21_map_readback_start = "
                "std::chrono::steady_clock::now();\n"
                "        check_vk(api_.vkMapMemory(device_, buffers_[buf_readback_].memory, 0u,",
            ),
            (
                '                 "vkMapMemory(readback)");',
                '                 "vkMapMemory(readback)");\n'
                "        dir21_map_ms_ += std::chrono::duration<double, std::milli>(\n"
                "            std::chrono::steady_clock::now() - "
                "dir21_map_readback_start).count();\n"
                "        ++dir21_map_calls_;",
            ),
            (
                "        const float* readback_ptr = "
                "static_cast<const float*>(readback_map);",
                "        const float* readback_ptr = "
                "static_cast<const float*>(readback_map);\n"
                "        const auto dir21_unpack_start = "
                "std::chrono::steady_clock::now();",
            ),
            (
                "            unpack_horizontal(readback_ptr, start, end, dst);",
                "            unpack_horizontal(readback_ptr, start, end, dst);\n"
                "            ++dir21_unpack_calls_;\n"
                "            dir21_unpack_bytes_ += tile_bytes;",
            ),
            (
                "            unpack_vertical(readback_ptr, start, end, dst);",
                "            unpack_vertical(readback_ptr, start, end, dst);\n"
                "            ++dir21_unpack_calls_;\n"
                "            dir21_unpack_bytes_ += tile_bytes;",
            ),
            (
                "        api_.vkUnmapMemory(device_, buffers_[buf_readback_].memory);",
                "        dir21_unpack_ms_ += std::chrono::duration<double, std::milli>(\n"
                "            std::chrono::steady_clock::now() - "
                "dir21_unpack_start).count();\n"
                "        const auto dir21_unmap_readback_start = "
                "std::chrono::steady_clock::now();\n"
                "        api_.vkUnmapMemory(device_, buffers_[buf_readback_].memory);\n"
                "        dir21_unmap_ms_ += std::chrono::duration<double, std::milli>(\n"
                "            std::chrono::steady_clock::now() - "
                "dir21_unmap_readback_start).count();\n"
                "        ++dir21_unmap_calls_;",
            ),
            (x_tiles, _breakdown_block("19") + x_tiles),
        ]
    if version == "18":
        return [
            (
                "    double elapsed_ms_ = 0.0;",
                "    double elapsed_ms_ = 0.0;\n"
                "    double dir21_wait_ms_ = 0.0;\n"
                "    double dir21_map_ms_ = 0.0;\n"
                "    double dir21_unmap_ms_ = 0.0;\n"
                "    double dir21_pack_ms_ = 0.0;\n"
                "    double dir21_unpack_ms_ = 0.0;\n"
                "    uint64_t dir21_map_calls_ = 0u;\n"
                "    uint64_t dir21_unmap_calls_ = 0u;\n"
                "    uint64_t dir21_pack_calls_ = 0u;\n"
                "    uint64_t dir21_pack_bytes_ = 0u;\n"
                "    uint64_t dir21_unpack_calls_ = 0u;\n"
                "    uint64_t dir21_unpack_bytes_ = 0u;",
            ),
            (
                "    std::ostringstream out;",
                "    std::ostringstream out;\n"
                "    " + PRECISION_LINE,
            ),
            (
                "    check_vk(api_.vkMapMemory(device_, buffers_[buffer_index].memory, 0u,",
                "    const auto dir21_map_upload_start = "
                "std::chrono::steady_clock::now();\n"
                "    check_vk(api_.vkMapMemory(device_, buffers_[buffer_index].memory, 0u,",
            ),
            (
                '             "vkMapMemory(upload)");',
                '             "vkMapMemory(upload)");\n'
                "    dir21_map_ms_ += std::chrono::duration<double, std::milli>(\n"
                "        std::chrono::steady_clock::now() - "
                "dir21_map_upload_start).count();\n"
                "    ++dir21_map_calls_;",
            ),
            (
                "    uint8_t* base = static_cast<uint8_t*>(mapped);",
                "    uint8_t* base = static_cast<uint8_t*>(mapped);\n"
                "    const auto dir21_pack_start = "
                "std::chrono::steady_clock::now();",
            ),
            (
                "    (void)total;",
                "    dir21_pack_ms_ += std::chrono::duration<double, std::milli>(\n"
                "        std::chrono::steady_clock::now() - "
                "dir21_pack_start).count();\n"
                "    ++dir21_pack_calls_;\n"
                "    dir21_pack_bytes_ += upload_bytes_;\n"
                "    (void)total;",
            ),
            (
                "    api_.vkUnmapMemory(device_, buffers_[buffer_index].memory);",
                "    const auto dir21_unmap_upload_start = "
                "std::chrono::steady_clock::now();\n"
                "    api_.vkUnmapMemory(device_, buffers_[buffer_index].memory);\n"
                "    dir21_unmap_ms_ += std::chrono::duration<double, std::milli>(\n"
                "        std::chrono::steady_clock::now() - "
                "dir21_unmap_upload_start).count();\n"
                "    ++dir21_unmap_calls_;",
            ),
            (
                "    VkResult wait_result = api_.vkWaitForFences(",
                "    const auto dir21_wait_start = "
                "std::chrono::steady_clock::now();\n"
                "    VkResult wait_result = api_.vkWaitForFences(",
            ),
            (
                "        device_, 1u, &fence_, VK_TRUE, kFenceWaitNs);",
                "        device_, 1u, &fence_, VK_TRUE, kFenceWaitNs);\n"
                "    dir21_wait_ms_ += std::chrono::duration<double, std::milli>(\n"
                "        std::chrono::steady_clock::now() - "
                "dir21_wait_start).count();",
            ),
            (
                "    check_vk(api_.vkMapMemory(device_, buffers_[buf_readback_].memory, 0u,",
                "    const auto dir21_map_readback_start = "
                "std::chrono::steady_clock::now();\n"
                "    check_vk(api_.vkMapMemory(device_, buffers_[buf_readback_].memory, 0u,",
            ),
            (
                '             "vkMapMemory(readback)");',
                '             "vkMapMemory(readback)");\n'
                "    dir21_map_ms_ += std::chrono::duration<double, std::milli>(\n"
                "        std::chrono::steady_clock::now() - "
                "dir21_map_readback_start).count();\n"
                "    ++dir21_map_calls_;",
            ),
            (
                "    std::memcpy(out.output.data(), rb, n_bytes_);",
                "    const auto dir21_unpack_start = "
                "std::chrono::steady_clock::now();\n"
                "    std::memcpy(out.output.data(), rb, n_bytes_);\n"
                "    dir21_unpack_ms_ += std::chrono::duration<double, std::milli>(\n"
                "        std::chrono::steady_clock::now() - "
                "dir21_unpack_start).count();\n"
                "    ++dir21_unpack_calls_;\n"
                "    dir21_unpack_bytes_ += n_bytes_;",
            ),
            (
                "    api_.vkUnmapMemory(device_, buffers_[buf_readback_].memory);",
                "    const auto dir21_unmap_readback_start = "
                "std::chrono::steady_clock::now();\n"
                "    api_.vkUnmapMemory(device_, buffers_[buf_readback_].memory);\n"
                "    dir21_unmap_ms_ += std::chrono::duration<double, std::milli>(\n"
                "        std::chrono::steady_clock::now() - "
                "dir21_unmap_readback_start).count();\n"
                "    ++dir21_unmap_calls_;",
            ),
            (x_tiles, _breakdown_block("18") + x_tiles),
        ]
    raise ValueError("unsupported DIR21 version: %r" % (version,))


def instrument(version, text: str) -> str:
    """Apply DIR-21 strict-anchor offline instrumentation to host source text.

    Intended composition order for versions 19/20 is
    original_instrument(instrument(version, source)); every original
    vulkan19/vulkan20.instrument anchor remains unique and unchanged.
    """
    version = normalize_version(version)
    if type(text) is not str:
        raise ValueError("DIR21 instrument text must be a string")
    if not text:
        raise ValueError("DIR21 instrument text must not be empty")
    prototype = PROTOTYPE_IDS[version]
    if text.count(prototype) != 1:
        raise ValueError(
            "DIR21 version %s source prototype identifier count %d != 1: %r" % (
                version, text.count(prototype), prototype))
    for anchor in ORIGINAL_INSTRUMENT_ANCHORS[version]:
        count = text.count(anchor)
        if count != 1:
            raise ValueError(
                "DIR21 version %s startup anchor count %d != 1: %r" % (
                    version, count, anchor))
    if BREAKDOWN_KEY in text:
        raise ValueError("DIR21 source already contains dir21_breakdown")
    result = _anchor_apply(version, text, _instrument_anchors(version))
    for anchor in ORIGINAL_INSTRUMENT_ANCHORS[version]:
        if result.count(anchor) != 1:
            raise ValueError(
                "DIR21 version %s broke original anchor: %r" % (
                    version, anchor))
    if result.count(PRECISION_LINE) != 1:
        raise ValueError(
            "DIR21 version %s max_digits10 precision line count != 1" % version)
    return result


def _read_host(version: str) -> str:
    return HOST_PATHS[normalize_version(version)].read_text(encoding="utf-8")


def _model_for(version: str, width: int, height: int, strip_rows: int):
    mod = READONLY_MODELS[version]
    plan = mod.tile_plan(width, height, strip_rows)
    alloc = mod.allocations(width, height, strip_rows)
    transfer = mod.transfer_model(width, height, strip_rows)
    sync = mod.sync_model(width, height, strip_rows)
    peak = mod.peak_model(width, height, strip_rows)
    return plan, alloc, transfer, sync, peak


def model_512() -> dict:
    """Static same-condition 512x512 model for versions 18, 19 and 20."""
    width, height, strip_rows = WIDTH, HEIGHT, STRIP_ROWS
    versions = {}
    for version in VERSIONS:
        plan, alloc, transfer, sync, peak = _model_for(
            version, width, height, strip_rows)
        p = plan["n_bytes"]
        if version == "18":
            entries = {
                "tile_x": plan["tile_x"],
                "tile_y": plan["tile_y"],
                "x_tiles": plan["x_tiles"],
                "y_tiles": plan["y_tiles"],
                "x_seams": plan["x_seams"],
                "y_seams": plan["y_seams"],
                "x_tail": plan["x_tail"],
                "y_tail": plan["y_tail"],
                "submissions": 1,
                "fence_waits": 1,
                "commands": sync["commands"],
                "barriers": sync["barriers"],
                "copies": 4,
                "host_map_calls": 2,
                "host_unmap_calls": 2,
                "host_pack_calls": 1,
                "host_pack_bytes": transfer["upload_bytes"],
                "host_unpack_calls": 1,
                "host_unpack_bytes": transfer["readback_bytes"],
                "write_transfer_bytes": transfer["upload_bytes"],
                "read_transfer_bytes": transfer["readback_bytes"],
                "total_transfer_bytes": transfer["total_transfer_bytes"],
                "device_requested_bytes": alloc["device_requested_bytes"],
                "staging_requested_bytes": alloc["staging_requested_bytes"],
                "total_requested_bytes": alloc["total_requested_bytes"],
                "budget_bytes": RESIDENT_CAP_BYTES,
                "budget_headroom_bytes": (
                    RESIDENT_CAP_BYTES - alloc["total_requested_bytes"]),
                "external_full_frame_bytes": 0,
                "external_full_frame_measured": False,
                "total_device_plus_external_requested_bytes": (
                    alloc["total_requested_bytes"]),
                "streaming_4mib": False,
                "single_submission": True,
                "external_arrays": [],
            }
        elif version == "19":
            commands = sync["commands"]
            y_tiles = plan["y_tiles"]
            entries = {
                "tile_x": plan["tile_x"],
                "tile_y": plan["tile_y"],
                "x_tiles": plan["x_tiles"],
                "y_tiles": y_tiles,
                "x_seams": plan["x_seams"],
                "y_seams": plan["y_seams"],
                "x_tail": plan["x_tail"],
                "y_tail": plan["y_tail"],
                "submissions": sync["submissions"],
                "fence_waits": sync["fence_waits"],
                "commands": commands,
                "barriers": sync["barriers"],
                "copies": sync["copies"],
                "host_map_calls": 2 * sync["submissions"],
                "host_unmap_calls": 2 * sync["submissions"],
                "host_pack_calls": commands + y_tiles,
                "host_pack_bytes": 5 * p,
                "host_unpack_calls": commands,
                "host_unpack_bytes": 4 * p,
                "write_transfer_bytes": transfer["upload_bytes"],
                "read_transfer_bytes": transfer["readback_bytes"],
                "total_transfer_bytes": transfer["total_transfer_bytes"],
                "device_requested_bytes": alloc["device_requested_bytes"],
                "staging_requested_bytes": alloc["staging_requested_bytes"],
                "total_requested_bytes": alloc["total_requested_bytes"],
                "budget_bytes": BUDGET_BYTES,
                "budget_headroom_bytes": alloc["budget_headroom_bytes"],
                "external_full_frame_bytes": plan["external_full_frame_bytes"],
                "external_full_frame_measured": True,
                "total_device_plus_external_requested_bytes": (
                    alloc["total_requested_bytes"] +
                    plan["external_full_frame_bytes"]),
                "streaming_4mib": True,
                "single_submission": False,
                "external_arrays": ["frame", "old_acc", "plane"],
            }
        else:
            entries = {
                "tile_x": plan["tile_x"],
                "tile_y": plan["tile_y"],
                "x_tiles": plan["x_tiles"],
                "y_tiles": plan["y_tiles"],
                "x_seams": plan["x_seams"],
                "y_seams": plan["y_seams"],
                "x_tail": plan["x_tail"],
                "y_tail": plan["y_tail"],
                "submissions": sync["submissions"],
                "fence_waits": sync["fence_waits"],
                "commands": sync["commands"],
                "barriers": sync["barriers"],
                "copies": sync["copies"],
                "host_map_calls": 2,
                "host_unmap_calls": 2,
                "host_pack_calls": plan["host_pack_calls"],
                "host_pack_bytes": plan["host_pack_bytes"],
                "host_unpack_calls": plan["host_unpack_calls"],
                "host_unpack_bytes": plan["host_unpack_bytes"],
                "write_transfer_bytes": transfer["upload_bytes"],
                "read_transfer_bytes": transfer["readback_bytes"],
                "total_transfer_bytes": transfer["total_transfer_bytes"],
                "device_requested_bytes": alloc["device_requested_bytes"],
                "staging_requested_bytes": alloc["staging_requested_bytes"],
                "total_requested_bytes": alloc["total_requested_bytes"],
                "budget_bytes": BUDGET_BYTES,
                "budget_headroom_bytes": alloc["budget_headroom_bytes"],
                "external_full_frame_bytes": plan["external_full_frame_bytes"],
                "external_full_frame_measured": True,
                "total_device_plus_external_requested_bytes": (
                    alloc["total_requested_bytes"] +
                    plan["external_full_frame_bytes"]),
                "streaming_4mib": True,
                "single_submission": False,
                "external_arrays": ["frame", "old_acc", "plane"],
            }
        versions[version] = entries
    return {
        "schema": "iir21-model-512-v1",
        "tier": {"width": width, "height": height, "strip_rows": strip_rows},
        "mode": "exact",
        "same_condition": True,
        "dimension_expansion": False,
        "versions": versions,
        "model_only": True,
        "measured": False,
    }


def _require_int(value, name: str, minimum: int = 0) -> int:
    if type(value) is not int or value < minimum:
        raise ValueError("invalid %s" % name)
    return value


def _require_ms(value, name: str, positive: bool = True) -> float:
    if (type(value) not in (int, float)
            or not math.isfinite(value)
            or (positive and value <= 0)):
        raise ValueError("invalid %s" % name)
    return float(value)


def validate_breakdown(version, stats: dict) -> dict:
    """Validate dir21_breakdown and its consistency with original stats."""
    version = normalize_version(version)
    if type(stats) is not dict:
        raise ValueError("stats must be a dict")
    width = stats.get("width")
    height = stats.get("height")
    strip_rows = stats.get("strip_rows")
    if (width, height, strip_rows) not in (
            (37, 341, 85), (512, 512, 85)):
        raise ValueError("DIR21 supports only 37x341 and 512x512 at 85 rows")
    READONLY_MODELS[version].validate_measured_stats(
        stats, width, height, strip_rows)
    breakdown = stats.get(BREAKDOWN_KEY)
    if type(breakdown) is not dict:
        raise ValueError("missing dir21_breakdown")
    if set(breakdown.keys()) != set(BREAKDOWN_KEYS):
        raise ValueError("dir21_breakdown key set mismatch")
    if breakdown.get("version") != version:
        raise ValueError("dir21_breakdown version mismatch")
    for key in BREAKDOWN_INT_KEYS:
        _require_int(breakdown.get(key), "dir21_breakdown." + key)
    for key in BREAKDOWN_MS_KEYS:
        _require_ms(breakdown.get(key), "dir21_breakdown." + key)
    for key in BREAKDOWN_BOOL_KEYS:
        if type(breakdown.get(key)) is not bool:
            raise ValueError("invalid dir21_breakdown.%s" % key)
    for key in ("submissions", "fence_waits", "host_map_calls",
                "host_unmap_calls", "host_pack_calls", "host_unpack_calls"):
        if breakdown[key] < 1:
            raise ValueError("dir21_breakdown.%s must be positive" % key)
    host_components = (
        breakdown["host_map_ms"] + breakdown["host_unmap_ms"] +
        breakdown["host_pack_ms"] + breakdown["host_unpack_ms"])
    if abs(breakdown["host_components_ms"] - host_components) > SUM_TOLERANCE_MS:
        raise ValueError("host_components_ms sum mismatch")
    total_cost = breakdown["submit_to_wait_ms"] + breakdown["host_components_ms"]
    if abs(breakdown["total_cost_ms"] - total_cost) > SUM_TOLERANCE_MS:
        raise ValueError("total_cost_ms decomposition mismatch")
    if breakdown["pure_wait_ms"] > breakdown["submit_to_wait_ms"]:
        raise ValueError("pure_wait_ms exceeds submit_to_wait_ms")
    if (breakdown["submit_to_wait_ms"] >
            breakdown["stream_wall_ms"] + SUM_TOLERANCE_MS):
        raise ValueError("submit_to_wait_ms exceeds stream_wall_ms")
    if (breakdown["total_cost_ms"] >
            breakdown["stream_wall_ms"] + SUM_TOLERANCE_MS):
        raise ValueError("total_cost_ms exceeds stream_wall_ms")
    if (breakdown["total_transfer_bytes"] !=
            breakdown["write_transfer_bytes"] +
            breakdown["read_transfer_bytes"]):
        raise ValueError("total_transfer_bytes mismatch")
    if breakdown["write_transfer_bytes"] != stats["upload_bytes"]:
        raise ValueError("write_transfer_bytes mismatch")
    if breakdown["read_transfer_bytes"] != stats["readback_bytes"]:
        raise ValueError("read_transfer_bytes mismatch")
    if breakdown["total_transfer_bytes"] != stats["total_transfer_bytes"]:
        raise ValueError("total_transfer_bytes stats mismatch")
    if breakdown["device_peak_bytes"] != stats["device_memory_peak_bytes"]:
        raise ValueError("device_peak_bytes mismatch")
    if (breakdown["device_local_peak_bytes"] !=
            stats["device_local_peak_bytes"]):
        raise ValueError("device_local_peak_bytes mismatch")
    timing = stats.get("timing")
    if type(timing) is not dict:
        raise ValueError("missing timing")
    elapsed = timing.get("elapsed_ms")
    if breakdown["submit_to_wait_ms"] != elapsed:
        raise ValueError("submit_to_wait_ms mismatch")
    if version == "18":
        if breakdown["stream_wall_available"] is not False:
            raise ValueError("iir18 stream_wall_available must be false")
        if breakdown["external_full_frame_measured"] is not False:
            raise ValueError("iir18 external_full_frame_measured must be false")
        if breakdown["external_full_frame_bytes"] != 0:
            raise ValueError("iir18 external_full_frame_bytes must be 0")
        if breakdown["total_device_plus_external_peak_bytes"] != (
                breakdown["device_peak_bytes"]):
            raise ValueError("iir18 total peak mismatch")
        if abs(breakdown["stream_wall_ms"] -
               breakdown["total_cost_ms"]) > SUM_TOLERANCE_MS:
            raise ValueError("iir18 stream_wall_ms mismatch")
        if breakdown["budget_bytes"] != RESIDENT_CAP_BYTES:
            raise ValueError("iir18 budget_bytes mismatch")
        if breakdown["submissions"] != stats["submissions"]:
            raise ValueError("iir18 submissions mismatch")
        if breakdown["fence_waits"] != stats["submissions"]:
            raise ValueError("iir18 fence_waits mismatch")
        if breakdown["host_map_calls"] != 2 or breakdown["host_unmap_calls"] != 2:
            raise ValueError("iir18 map/unmap calls mismatch")
        if breakdown["host_pack_calls"] != 1 or breakdown["host_unpack_calls"] != 1:
            raise ValueError("iir18 pack/unpack calls mismatch")
        if breakdown["host_pack_bytes"] != stats["upload_bytes"]:
            raise ValueError("iir18 host_pack_bytes mismatch")
        if breakdown["host_unpack_bytes"] != stats["readback_bytes"]:
            raise ValueError("iir18 host_unpack_bytes mismatch")
    else:
        if breakdown["stream_wall_available"] is not True:
            raise ValueError("streaming stream_wall_available must be true")
        if breakdown["external_full_frame_measured"] is not True:
            raise ValueError("streaming external_full_frame_measured must be true")
        if breakdown["submissions"] != stats["submissions"]:
            raise ValueError("submissions mismatch")
        if breakdown["fence_waits"] != stats["fence_waits"]:
            raise ValueError("fence_waits mismatch")
        if breakdown["pure_wait_ms"] != timing["fence_wait_ms_total"]:
            raise ValueError("pure_wait_ms mismatch")
        if breakdown["stream_wall_ms"] != timing["stream_wall_ms"]:
            raise ValueError("stream_wall_ms mismatch")
        if breakdown["external_full_frame_bytes"] != stats[
                "external_full_frame_bytes"]:
            raise ValueError("external_full_frame_bytes mismatch")
        if breakdown["total_device_plus_external_peak_bytes"] != stats[
                "total_device_plus_external_peak_bytes"]:
            raise ValueError("total device+external peak mismatch")
        if breakdown["total_device_plus_external_peak_bytes"] != (
                breakdown["device_peak_bytes"] +
                breakdown["external_full_frame_bytes"]):
            raise ValueError("total peak decomposition mismatch")
        if breakdown["budget_bytes"] != stats["budget_bytes"]:
            raise ValueError("budget_bytes mismatch")
        if breakdown["budget_bytes"] != BUDGET_BYTES:
            raise ValueError("streaming budget_bytes must be 4 MiB")
        if version == "19":
            commands = stats["commands"]
            y_tiles = stats["y_tiles"]
            if breakdown["host_map_calls"] != 2 * stats["submissions"]:
                raise ValueError("iir19 host_map_calls mismatch")
            if breakdown["host_unmap_calls"] != 2 * stats["submissions"]:
                raise ValueError("iir19 host_unmap_calls mismatch")
            if breakdown["host_pack_calls"] != commands + y_tiles:
                raise ValueError("iir19 host_pack_calls mismatch")
            if breakdown["host_pack_bytes"] != stats["tile_upload_bytes"]:
                raise ValueError("iir19 host_pack_bytes mismatch")
            if breakdown["host_unpack_calls"] != commands:
                raise ValueError("iir19 host_unpack_calls mismatch")
            if breakdown["host_unpack_bytes"] != stats["readback_bytes"]:
                raise ValueError("iir19 host_unpack_bytes mismatch")
        else:
            for bkey, skey in (
                    ("host_map_calls", "map_calls"),
                    ("host_unmap_calls", "unmap_calls"),
                    ("host_pack_calls", "host_pack_calls"),
                    ("host_pack_bytes", "host_pack_bytes"),
                    ("host_unpack_calls", "host_unpack_calls"),
                    ("host_unpack_bytes", "host_unpack_bytes")):
                if breakdown[bkey] != stats[skey]:
                    raise ValueError("iir20 %s mismatch" % bkey)
            for bkey, tkey in (
                    ("host_map_ms", "map_ms_total"),
                    ("host_unmap_ms", "unmap_ms_total"),
                    ("host_pack_ms", "host_pack_ms_total"),
                    ("host_unpack_ms", "host_unpack_ms_total")):
                if breakdown[bkey] != timing[tkey]:
                    raise ValueError("iir20 %s mismatch" % bkey)
    return {
        "version": version,
        "breakdown": copy.deepcopy(breakdown),
        "original_validated": True,
        "tier": {"width": width, "height": height, "strip_rows": strip_rows},
    }


def compare_512(stats_by_version: dict) -> dict:
    """Compare validated 512x512 measured stats for versions 18, 19 and 20."""
    if type(stats_by_version) is not dict:
        raise ValueError("stats_by_version must be a dict")
    if set(stats_by_version.keys()) != set(VERSIONS):
        raise ValueError("stats_by_version must contain versions 18, 19, 20")
    model = model_512()
    measured = {}
    for version in VERSIONS:
        stats = stats_by_version[version]
        if (stats.get("width"), stats.get("height"),
                stats.get("strip_rows")) != (WIDTH, HEIGHT, STRIP_ROWS):
            raise ValueError("compare_512 requires 512x512 stats")
        if stats.get("mode") != "exact":
            raise ValueError("compare_512 requires exact mode stats")
        result = validate_breakdown(version, stats)
        measured[version] = result["breakdown"]
    deltas = {}
    for left, right in (("20", "19"), ("20", "18"), ("19", "18")):
        a = measured[left]
        b = measured[right]
        stream_available = (
            a["stream_wall_available"] and b["stream_wall_available"])
        external_measured = (
            a["external_full_frame_measured"] and
            b["external_full_frame_measured"])
        deltas[left + "_vs_" + right] = {
            "submissions_delta": a["submissions"] - b["submissions"],
            "fence_waits_delta": a["fence_waits"] - b["fence_waits"],
            "submit_to_wait_ms_delta": (
                a["submit_to_wait_ms"] - b["submit_to_wait_ms"]),
            "pure_wait_ms_delta": (
                a["pure_wait_ms"] - b["pure_wait_ms"]),
            "host_map_ms_delta": (
                a["host_map_ms"] - b["host_map_ms"]),
            "host_unmap_ms_delta": (
                a["host_unmap_ms"] - b["host_unmap_ms"]),
            "host_pack_ms_delta": (
                a["host_pack_ms"] - b["host_pack_ms"]),
            "host_unpack_ms_delta": (
                a["host_unpack_ms"] - b["host_unpack_ms"]),
            "total_cost_ms_delta": (
                a["total_cost_ms"] - b["total_cost_ms"]),
            "stream_wall_ms_delta": (
                a["stream_wall_ms"] - b["stream_wall_ms"]
                if stream_available else None),
            "stream_wall_ms_delta_available": stream_available,
            "total_transfer_bytes_delta": (
                a["total_transfer_bytes"] - b["total_transfer_bytes"]),
            "device_peak_bytes_delta": (
                a["device_peak_bytes"] - b["device_peak_bytes"]),
            "total_device_plus_external_peak_bytes_delta": (
                a["total_device_plus_external_peak_bytes"] -
                b["total_device_plus_external_peak_bytes"]
                if external_measured else None),
            "total_device_plus_external_peak_bytes_delta_available": (
                external_measured),
        }
    return {
        "schema": "iir21-compare-512-v1",
        "tier": {"width": WIDTH, "height": HEIGHT, "strip_rows": STRIP_ROWS},
        "mode": "exact",
        "same_condition": True,
        "dimension_expansion": False,
        "model": model,
        "measured": measured,
        "deltas": deltas,
        "measured_only": False,
        "static_synthetic_only": True,
    }


def _shader_checks() -> dict:
    tokens = (
        "precise float",
        "fma(a, b, -p)",
        "df_mul_f",
        "df_add",
        "carry.value",
        "bool enabled =",
    )
    checked = {}
    for version in VERSIONS:
        files = []
        for axis in ("horizontal", "vertical"):
            path = _VRAM / ("iir" + version) / (
                "iir%s_%s_tile.comp" % (version, axis))
            text = path.read_text(encoding="utf-8")
            for token in tokens:
                if token not in text:
                    raise ValueError("missing FP32 shader token %s in %s" % (
                        token, path.name))
            if re.search(r"\bactive\b", text):
                raise ValueError("active token in %s" % path.name)
            if "shared" in text or "barrier()" in text:
                raise ValueError("forbidden shared/barrier in %s" % path.name)
            files.append(path.name)
        checked[version] = files
    return checked


def qualification_checks() -> dict:
    """Preserve original hard protections, 37x341 qualification and 4 MiB caps."""
    if tuple(TIERS) != (
            {"width": 37, "height": 341, "strip_rows": 85},
            {"width": 512, "height": 512, "strip_rows": 85}):
        raise ValueError("DIR21 tier expansion is forbidden")
    plans = {}
    for version in VERSIONS:
        plan = READONLY_MODELS[version].tile_plan(37, 341, 85)
        if (plan["tile_x"], plan["tile_y"]) != (12, 85):
            raise ValueError("iir%s primary tile mismatch" % version)
        if (plan["x_tiles"], plan["y_tiles"]) != (4, 5):
            raise ValueError("iir%s primary tile counts mismatch" % version)
        if plan["x_seams"] != [12, 24, 36]:
            raise ValueError("iir%s primary x seams mismatch" % version)
        if plan["y_seams"] != [85, 170, 255, 340]:
            raise ValueError("iir%s primary y seams mismatch" % version)
        if (plan["x_tail"], plan["y_tail"]) != (1, 1):
            raise ValueError("iir%s primary tails mismatch" % version)
        plans[version] = {
            "tile_x": plan["tile_x"],
            "tile_y": plan["tile_y"],
            "x_tiles": plan["x_tiles"],
            "y_tiles": plan["y_tiles"],
            "x_seams": list(plan["x_seams"]),
            "y_seams": list(plan["y_seams"]),
            "x_tail": plan["x_tail"],
            "y_tail": plan["y_tail"],
        }
    for version in ("19", "20"):
        alloc = READONLY_MODELS[version].allocations(512, 512, 85)
        if not alloc["fits_budget"] or alloc["budget_bytes"] != BUDGET_BYTES:
            raise ValueError("iir%s 4 MiB streaming budget mismatch" % version)
        if alloc["total_requested_bytes"] > BUDGET_BYTES:
            raise ValueError("iir%s 512 requested exceeds 4 MiB" % version)
        if alloc["allocation_count"] != 6:
            raise ValueError("iir%s streaming buffer count mismatch" % version)
    hard_tokens = {
        "18": (
            "--stats is required",
            "--stats must not be empty",
            "DIR10_READY",
            "DIR10_DRAINED",
            "maxMemoryAllocationSize",
            "refusing to overwrite",
            "O_WRONLY | O_CREAT | O_EXCL",
            "kDir18AllocationCapBytes",
            "requested allocations exceed 256 MiB cap",
        ),
        "19": (
            "--stats is required",
            "--stats must not be empty",
            "DIR10_READY",
            "DIR10_DRAINED",
            "maxMemoryAllocationSize",
            "refusing to overwrite",
            "O_WRONLY | O_CREAT | O_EXCL",
            "fixed 4 MiB VRAM budget",
            "cumulative actual allocations exceed fixed 4 MiB VRAM budget",
            "100 s host deadline",
            "kDir19VramBudgetBytes",
        ),
        "20": (
            "--stats is required",
            "--stats must not be empty",
            "DIR10_READY",
            "DIR10_DRAINED",
            "maxMemoryAllocationSize",
            "refusing to overwrite",
            "O_WRONLY | O_CREAT | O_EXCL",
            "fixed 4 MiB VRAM budget",
            "cumulative actual allocations exceed fixed 4 MiB VRAM budget",
            "100 s host deadline",
            "kDir20VramBudgetBytes",
        ),
    }
    for version in VERSIONS:
        host = _read_host(version)
        for token in hard_tokens[version]:
            if token not in host:
                raise ValueError("iir%s missing hard protection token %s" % (
                    version, token))
    return {
        "tiers": [dict(t) for t in TIERS],
        "primary_plans": plans,
        "streaming_4mib_versions": ["19", "20"],
        "budget_bytes": BUDGET_BYTES,
        "resident_cap_bytes": RESIDENT_CAP_BYTES,
        "hard_protection_tokens": {
            v: list(t) for v, t in hard_tokens.items()},
        "fp32_shader_files": _shader_checks(),
        "dimension_expansion": False,
    }


def _seam_tail_coordinates(width, height, plan):
    x_seams = set(plan["x_seams"])
    y_seams = set(plan["y_seams"])
    x_side = set()
    for seam in x_seams:
        x_side.add(seam)
        if seam > 0:
            x_side.add(seam - 1)
    y_side = set()
    for seam in y_seams:
        y_side.add(seam)
        if seam > 0:
            y_side.add(seam - 1)
    x_tail = set(range(max(0, width - plan["x_tail"]), width))
    y_tail = set(range(max(0, height - plan["y_tail"]), height))
    coords = []
    selected_x = set()
    selected_y = set()
    for y in range(height):
        for x in range(width):
            if x in x_side or y in y_side or x in x_tail or y in y_tail:
                coords.append((x, y))
                selected_x.add(x)
                selected_y.add(y)
    both_sides = all(
        seam in x_side and (seam - 1) in x_side for seam in x_seams
        if seam > 0) and all(
        seam in y_side and (seam - 1) in y_side for seam in y_seams
        if seam > 0)
    tail_covered = bool(selected_x & x_tail) and bool(selected_y & y_tail)
    return coords, {
        "both_sides": both_sides,
        "tail": tail_covered,
        "count": len(coords),
        "x_seams": sorted(x_seams),
        "y_seams": sorted(y_seams),
        "x_tail": sorted(x_tail),
        "y_tail": sorted(y_tail),
    }


def _seam_tail_words(values, width, height, plan=None):
    if plan is None:
        plan = iir18.tile_plan(width, height, 85)
    coords, info = _seam_tail_coordinates(width, height, plan)
    words = []
    for x, y in coords:
        base = (y * width + x) * 3
        words.extend(values[base:base + 3])
    return words, info


def packed_bytes_equal(values_a, values_b, version="18") -> bool:
    """Compare packed FP32 bytes (distinguishes +0.0 from -0.0)."""
    version = normalize_version(version)
    mod = READONLY_MODELS[version]
    return mod.pack_output(values_a) == mod.pack_output(values_b)


def _band_words(values, axis, coord, width, height):
    words = []
    if axis == "x":
        for y in range(height):
            base = (y * width + coord) * 3
            words.extend(values[base:base + 3])
    else:
        for x in range(width):
            base = (coord * width + x) * 3
            words.extend(values[base:base + 3])
    return words


def _fp32_word_diff_count(a, b):
    if len(a) != len(b):
        raise ValueError("FP32 word band length mismatch")
    diff = 0
    for left, right in zip(a, b):
        if struct.pack("<f", left) != struct.pack("<f", right):
            diff += 1
    return diff


def reference_seam_checks(exact, reset_x, reset_y,
                          width=37, height=341) -> dict:
    """Check each target reset seam differs from exact on both sides in FP32 words.

    The reset's own before/after band sums are descriptive only and do not
    constrain ok; ok requires a positive FP32 word-difference count summed
    over both sides of every target seam relative to exact.
    """
    plan = iir18.tile_plan(width, height, 85)
    expected_len = width * height * 3
    for name, values in (("exact", exact), ("reset-x", reset_x),
                         ("reset-y", reset_y)):
        if type(values) is not list or len(values) != expected_len:
            raise ValueError("invalid reference length for %s" % name)
    ok = True
    details = {}
    for mode, values, axis in (("reset-x", reset_x, "x"),
                               ("reset-y", reset_y, "y")):
        seams = plan["x_seams"] if axis == "x" else plan["y_seams"]
        mode_details = []
        for seam in seams:
            limit = width if axis == "x" else height
            if seam <= 0 or seam >= limit:
                raise ValueError("invalid target seam")
            before = _band_words(values, axis, seam - 1, width, height)
            after = _band_words(values, axis, seam, width, height)
            exact_before = _band_words(exact, axis, seam - 1, width, height)
            exact_after = _band_words(exact, axis, seam, width, height)
            before_sum = sum(before)
            after_sum = sum(after)
            before_exact_diff_words = _fp32_word_diff_count(
                before, exact_before)
            after_exact_diff_words = _fp32_word_diff_count(
                after, exact_after)
            diff_word_count = (
                before_exact_diff_words + after_exact_diff_words)
            seam_ok = diff_word_count > 0
            mode_details.append({
                "axis": axis,
                "seam": seam,
                "before_sum": before_sum,
                "after_sum": after_sum,
                "before_exact_diff_words": before_exact_diff_words,
                "after_exact_diff_words": after_exact_diff_words,
                "diff_word_count": diff_word_count,
                "ok": seam_ok,
            })
            ok = ok and seam_ok
        details[mode] = mode_details
    return {
        "ok": ok,
        "tier": {"width": width, "height": height, "strip_rows": 85},
        "target_seams": {
            "reset-x": list(plan["x_seams"]),
            "reset-y": list(plan["y_seams"]),
        },
        "checks": details,
    }


def reference_equivalence() -> dict:
    """37x341 FP32 seam/tail byte equality and disconnected reset controls."""
    width, height = 37, 341
    plan = iir18.tile_plan(width, height, 85)
    modes = {}
    mode_outputs = {}
    mode_bytes = {}
    for mode in MODES:
        outputs = {}
        packed = {}
        seam_words = {}
        seam_info = {}
        for version in VERSIONS:
            mod = READONLY_MODELS[version]
            outputs[version] = mod.reference_mode(mode, width, height)
            packed[version] = mod.pack_output(outputs[version])
            seam_words[version], seam_info[version] = _seam_tail_words(
                outputs[version], width, height, plan)
        base = outputs["18"]
        for version in ("19", "20"):
            if outputs[version] != base:
                raise ValueError(
                    "iir%s reference differs from iir18 for %s" % (
                        version, mode))
            if packed[version] != packed["18"]:
                raise ValueError(
                    "iir%s packed bytes differ from iir18 for %s" % (
                        version, mode))
            if seam_words[version] != seam_words["18"]:
                raise ValueError(
                    "iir%s seam/tail words differ from iir18 for %s" % (
                        version, mode))
        for version in VERSIONS:
            if not seam_info[version]["both_sides"]:
                raise ValueError("seam both-sides coverage missing")
            if not seam_info[version]["tail"]:
                raise ValueError("seam/tail band coverage missing")
        seam_blob = struct.pack(
            "<%df" % len(seam_words["18"]), *seam_words["18"])
        modes[mode] = {
            "equal_across_versions": True,
            "packed_byte_equal_across_versions": True,
            "seam_tail_byte_equal_across_versions": True,
            "full_byte_digest": hashlib.sha256(packed["18"]).hexdigest(),
            "seam_tail_byte_digest": hashlib.sha256(seam_blob).hexdigest(),
            "seam_tail_word_count": len(seam_words["18"]),
            "seam_tail_both_sides": True,
            "seam_tail_band_covered": True,
        }
        mode_outputs[mode] = base
        mode_bytes[mode] = packed["18"]
    seam_checks = reference_seam_checks(
        mode_outputs["exact"], mode_outputs["reset-x"],
        mode_outputs["reset-y"], width, height)
    if not seam_checks["ok"]:
        raise ValueError("reference target seam FP32 word differences missing")
    disconnected = (
        mode_bytes["exact"] != mode_bytes["reset-x"] and
        mode_bytes["exact"] != mode_bytes["reset-y"] and
        mode_bytes["reset-x"] != mode_bytes["reset-y"])
    if not disconnected:
        raise ValueError("disconnected reset negative controls did not differ")
    return {
        "tier": {"width": width, "height": height, "strip_rows": 85},
        "modes": modes,
        "full_byte_equal_across_versions": True,
        "packed_bytes_equal_across_versions": True,
        "seam_tail_byte_equal_across_versions": True,
        "seam_tail_both_sides_and_tail": True,
        "seam_pixels": plan["seam_pixels"],
        "tail_word_count": plan["tail_word_count"],
        "seam_reset_checks": seam_checks,
        "negative_controls_disconnected": disconnected,
        "negative_control_modes": ["reset-x", "reset-y"],
        "reference_modes": list(MODES),
    }


def interface_list() -> dict:
    return {
        "schema": "iir21-interface-v1",
        "module": "iir21",
        "hosts_reused_read_only": [
            "iir18/iir18_vulkan.cpp",
            "iir19/iir19_vulkan.cpp",
            "iir20/iir20_vulkan.cpp",
        ],
        "versions": list(VERSIONS),
        "tiers": [dict(t) for t in TIERS],
        "primary": dict(PRIMARY),
        "comparison_tier": {
            "width": WIDTH, "height": HEIGHT, "strip_rows": STRIP_ROWS},
        "modes": list(MODES),
        "instrument_api": "instrument(version, text) -> instrumented C++ source text",
        "instrument_versions": list(VERSIONS),
        "composition_order": (
            "iir21.instrument(version, source) before original "
            "vulkan19/vulkan20.instrument(source/text)"),
        "original_instrument_anchor_count": {
            v: len(a) for v, a in ORIGINAL_INSTRUMENT_ANCHORS.items()},
        "strict_anchor_policy": (
            "every DIR21 anchor must occur exactly once; original "
            "vulkan19/vulkan20 anchors remain exactly once"),
        "breakdown_key": BREAKDOWN_KEY,
        "breakdown_keys": list(BREAKDOWN_KEYS),
        "breakdown_ms_keys": list(BREAKDOWN_MS_KEYS),
        "breakdown_int_keys": list(BREAKDOWN_INT_KEYS),
        "breakdown_bool_keys": list(BREAKDOWN_BOOL_KEYS),
        "sum_tolerance_ms": SUM_TOLERANCE_MS,
        "pure_wait_le_submit_strict": True,
        "sub_0p01ms_inversion_rejected": True,
        "max_digits10_instrumented_versions": ["18", "19", "20"],
        "prototype_ids": dict(PROTOTYPE_IDS),
        "api": [
            "normalize_version(version)",
            "instrument(version, text)",
            "validate_breakdown(version, stats)",
            "model_512()",
            "compare_512(stats_by_version)",
            "packed_bytes_equal(values_a, values_b, version='18')",
            "reference_seam_checks(exact, reset_x, reset_y, width=37, height=341)",
            "qualification_checks()",
            "reference_equivalence()",
            "interface_list()",
        ],
        "pack_timing_includes_coeff_bytes": 96,
        "pack_counts_bytes_image_only": True,
        "iir18_upload_before_ready": True,
        "iir18_readback_after_wait_idle": True,
        "subtotal_scope": "component_sum_only_not_wall_clock",
        "external_3p_scope": "logical_streaming_bytes_not_process_peak",
        "delta_none_policy": (
            "stream_wall_ms_delta and "
            "total_device_plus_external_peak_bytes_delta are None when "
            "either corresponding available/measured flag is false"),
        "reference_pack_bytes_per_version": True,
        "reference_seam_both_sides_and_tail": True,
        "reference_seam_reset_word_diff": True,
        "reference_seam_side_sums_descriptive_only": True,
        "reference_signed_zero_byte_sensitive": True,
        "new_fields_compatible_with_original_validation": True,
        "frozen_original_fields_renamed": False,
        "hard_protections_preserved": True,
        "qualification_37x341_preserved": True,
        "streaming_4mib_versions": ["19", "20"],
        "streaming_4mib_actual_budget": True,
        "fp32_seam_tail_byte_equality": True,
        "disconnected_negative_controls": True,
        "counterexample_groups": {
            "normal_counterexamples": [
                "missing or duplicate strict instrument anchors",
                "invalid version or empty source text",
                "invalid dir21_breakdown schema/types/relationships",
                "breakdown mismatch against original measured stats",
                "breakdown injected into non-tier geometry or wrong mode",
            ],
            "disconnected_negative_controls": [
                "reset-x and reset-y references must differ from exact",
                "reset-x reference must differ from reset-y",
                "both reset modes hit primary target-axis seams",
            ],
        },
        "dimension_expansion": False,
        "static_synthetic_only": True,
        "dynamic_execution": False,
        "network": False,
        "device": False,
        "model_only": True,
        "measured": False,
    }
