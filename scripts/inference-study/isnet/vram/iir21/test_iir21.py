#!/usr/bin/env python3
"""Static synthetic tests for DIR-21 three-version comparison and instrumentation."""
from __future__ import annotations

import copy
import importlib
import importlib.util
import json
import math
from pathlib import Path
import re
import sys
import unittest

_HERE = Path(__file__).resolve().parent
_VRAM = _HERE.parent

try:
    from . import iir21  # noqa: E402
except ImportError:
    _spec = importlib.util.spec_from_file_location(
        "_iir21_local", _HERE / "iir21.py")
    if _spec is None or _spec.loader is None:
        raise RuntimeError("cannot load iir21")
    _module = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(_module)
    iir21 = _module


def _load_synth_test(version):
    full_name = "iir%s.test_iir%s" % (version, version)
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


_SYNTH = {version: _load_synth_test(version) for version in iir21.VERSIONS}
_INITIAL_SYS_PATH = list(sys.path)


def _synthetic_stats(version, width=512, height=512):
    return _SYNTH[version]._synthetic_stats(
        "exact", width, height, 85)


def _synthetic_breakdown(version, stats):
    plan = iir21.READONLY_MODELS[version].tile_plan(
        stats["width"], stats["height"], stats["strip_rows"])
    timing = stats["timing"]
    if version == "18":
        elapsed = timing["elapsed_ms"]
        pure = 0.4
        map_ms = 0.05
        unmap_ms = 0.05
        pack_ms = 0.1
        unpack_ms = 0.1
        components = map_ms + unmap_ms + pack_ms + unpack_ms
        total = elapsed + components
        return {
            "version": "18",
            "submissions": stats["submissions"],
            "fence_waits": stats["submissions"],
            "submit_to_wait_ms": elapsed,
            "pure_wait_ms": pure,
            "host_map_ms": map_ms,
            "host_unmap_ms": unmap_ms,
            "host_pack_ms": pack_ms,
            "host_unpack_ms": unpack_ms,
            "host_map_calls": 2,
            "host_unmap_calls": 2,
            "host_pack_calls": 1,
            "host_pack_bytes": stats["upload_bytes"],
            "host_unpack_calls": 1,
            "host_unpack_bytes": stats["readback_bytes"],
            "host_components_ms": components,
            "write_transfer_bytes": stats["upload_bytes"],
            "read_transfer_bytes": stats["readback_bytes"],
            "total_transfer_bytes": stats["total_transfer_bytes"],
            "total_cost_ms": total,
            "stream_wall_ms": total,
            "stream_wall_available": False,
            "device_peak_bytes": stats["device_memory_peak_bytes"],
            "device_local_peak_bytes": stats["device_local_peak_bytes"],
            "external_full_frame_bytes": 0,
            "external_full_frame_measured": False,
            "total_device_plus_external_peak_bytes": (
                stats["device_memory_peak_bytes"]),
            "budget_bytes": iir21.RESIDENT_CAP_BYTES,
        }
    if version == "19":
        elapsed = timing["elapsed_ms"]
        pure = timing["fence_wait_ms_total"]
        map_ms = 0.05
        unmap_ms = 0.05
        pack_ms = 0.1
        unpack_ms = 0.1
        components = map_ms + unmap_ms + pack_ms + unpack_ms
        return {
            "version": "19",
            "submissions": stats["submissions"],
            "fence_waits": stats["fence_waits"],
            "submit_to_wait_ms": elapsed,
            "pure_wait_ms": pure,
            "host_map_ms": map_ms,
            "host_unmap_ms": unmap_ms,
            "host_pack_ms": pack_ms,
            "host_unpack_ms": unpack_ms,
            "host_map_calls": 2 * stats["submissions"],
            "host_unmap_calls": 2 * stats["submissions"],
            "host_pack_calls": stats["commands"] + stats["y_tiles"],
            "host_pack_bytes": stats["tile_upload_bytes"],
            "host_unpack_calls": stats["commands"],
            "host_unpack_bytes": stats["readback_bytes"],
            "host_components_ms": components,
            "write_transfer_bytes": stats["upload_bytes"],
            "read_transfer_bytes": stats["readback_bytes"],
            "total_transfer_bytes": stats["total_transfer_bytes"],
            "total_cost_ms": elapsed + components,
            "stream_wall_ms": timing["stream_wall_ms"],
            "stream_wall_available": True,
            "device_peak_bytes": stats["device_memory_peak_bytes"],
            "device_local_peak_bytes": stats["device_local_peak_bytes"],
            "external_full_frame_bytes": stats["external_full_frame_bytes"],
            "external_full_frame_measured": True,
            "total_device_plus_external_peak_bytes": stats[
                "total_device_plus_external_peak_bytes"],
            "budget_bytes": stats["budget_bytes"],
        }
    if version == "20":
        elapsed = timing["elapsed_ms"]
        map_ms = timing["map_ms_total"]
        unmap_ms = timing["unmap_ms_total"]
        pack_ms = timing["host_pack_ms_total"]
        unpack_ms = timing["host_unpack_ms_total"]
        components = map_ms + unmap_ms + pack_ms + unpack_ms
        return {
            "version": "20",
            "submissions": stats["submissions"],
            "fence_waits": stats["fence_waits"],
            "submit_to_wait_ms": elapsed,
            "pure_wait_ms": timing["fence_wait_ms_total"],
            "host_map_ms": map_ms,
            "host_unmap_ms": unmap_ms,
            "host_pack_ms": pack_ms,
            "host_unpack_ms": unpack_ms,
            "host_map_calls": stats["map_calls"],
            "host_unmap_calls": stats["unmap_calls"],
            "host_pack_calls": stats["host_pack_calls"],
            "host_pack_bytes": stats["host_pack_bytes"],
            "host_unpack_calls": stats["host_unpack_calls"],
            "host_unpack_bytes": stats["host_unpack_bytes"],
            "host_components_ms": components,
            "write_transfer_bytes": stats["upload_bytes"],
            "read_transfer_bytes": stats["readback_bytes"],
            "total_transfer_bytes": stats["total_transfer_bytes"],
            "total_cost_ms": elapsed + components,
            "stream_wall_ms": timing["stream_wall_ms"],
            "stream_wall_available": True,
            "device_peak_bytes": stats["device_memory_peak_bytes"],
            "device_local_peak_bytes": stats["device_local_peak_bytes"],
            "external_full_frame_bytes": stats["external_full_frame_bytes"],
            "external_full_frame_measured": True,
            "total_device_plus_external_peak_bytes": stats[
                "total_device_plus_external_peak_bytes"],
            "budget_bytes": stats["budget_bytes"],
        }
    raise AssertionError(version)


def _stats_with_breakdown(version, width=512, height=512):
    stats = _synthetic_stats(version, width, height)
    stats["dir21_breakdown"] = _synthetic_breakdown(version, stats)
    return stats


def _bracket_balance(text):
    stack = []
    pairs = {")": "(", "]": "[", "}": "{"}
    in_string = None
    escape = False
    i = 0
    while i < len(text):
        ch = text[i]
        if in_string:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == in_string:
                in_string = None
        else:
            if ch in ('"', "'"):
                in_string = ch
            elif ch in "([{":
                stack.append(ch)
            elif ch in ")]}":
                if not stack or stack.pop() != pairs[ch]:
                    return False
        i += 1
    return not stack and in_string is None


def _compose_original_instrument(version, text):
    if version in ("18", "19"):
        anchors = [
            ("#include <chrono>", """#include <chrono>
static std::chrono::steady_clock::time_point origin19;
static double deviceStart19, deviceEnd19, firstAllocation19, ready19;
static double elapsed19() {
    return std::chrono::duration<double,std::milli>(
        std::chrono::steady_clock::now()-origin19).count();
}"""),
            ("int main(int argc, char** argv) {",
             "int main(int argc, char** argv) {\n"
             "    origin19=std::chrono::steady_clock::now();"),
            ("check_vk(api_.vkCreateDevice(",
             "deviceStart19=elapsed19();\n"
             "    check_vk(api_.vkCreateDevice("),
            ('"vkCreateDevice");\n    api_.vkGetDeviceQueue',
             '"vkCreateDevice");\n'
             "    deviceEnd19=elapsed19();\n"
             "    api_.vkGetDeviceQueue"),
            ("gpu.allocated = static_cast<uint64_t>(req.size);",
             "if(firstAllocation19==0) firstAllocation19=elapsed19();\n"
             "    gpu.allocated = static_cast<uint64_t>(req.size);"),
            ('std::fprintf(stdout, "DIR10_READY\\n");',
             "ready19=elapsed19();\n"
             '    std::fprintf(stdout, "DIR10_READY\\n");'),
            ('out << "  \\"x_tiles\\": "',
             r'''out << "  \"startup_ms\": [" << deviceStart19 << "," << deviceEnd19
        << "," << firstAllocation19 << "," << ready19 << "],\n";
    out << "  \"x_tiles\": "'''),
        ]
    else:
        anchors = [
            ("#include <chrono>", """#include <chrono>
static std::chrono::steady_clock::time_point origin20;
static double beginDevice20, endDevice20, allocation20, ready20;
static double now20() {
    return std::chrono::duration<double,std::milli>(
        std::chrono::steady_clock::now()-origin20).count();
}"""),
            ("int main(int argc, char** argv) {",
             "int main(int argc, char** argv) {\n"
             "    origin20=std::chrono::steady_clock::now();"),
            ("check_vk(api_.vkCreateDevice(",
             "beginDevice20=now20();\n"
             "    check_vk(api_.vkCreateDevice("),
            ('"vkCreateDevice");',
             '"vkCreateDevice");\n    endDevice20=now20();'),
            ('"vkAllocateMemory");',
             '"vkAllocateMemory");\n'
             "        if(!allocation20) allocation20=now20();"),
            ('std::fprintf(stdout, "DIR10_READY\\n");',
             "ready20=now20();\n"
             '    std::fprintf(stdout, "DIR10_READY\\n");'),
            ('out << "  \\"x_tiles\\": "',
             r'''out << "  \"startup_ms\": [" << beginDevice20 << "," << endDevice20 << ","
        << allocation20 << "," << ready20 << "],\n";
    out << "  \"x_tiles\": "'''),
        ]
    for before, after in anchors:
        if text.count(before) != 1:
            raise AssertionError("original anchor count: " + before)
        text = text.replace(before, after, 1)
    return text


class Iir21Tests(unittest.TestCase):
    def test_interface_json_matches_payload(self):
        payload = json.loads(
            (_HERE / "interface.json").read_text(encoding="utf-8"))
        self.assertEqual(payload, iir21.interface_list())
        self.assertEqual(payload["schema"], "iir21-interface-v1")
        self.assertEqual(payload["versions"], ["18", "19", "20"])
        self.assertEqual(payload["tiers"], [
            {"width": 37, "height": 341, "strip_rows": 85},
            {"width": 512, "height": 512, "strip_rows": 85},
        ])
        self.assertEqual(payload["comparison_tier"], {
            "width": 512, "height": 512, "strip_rows": 85})
        self.assertEqual(payload["breakdown_key"], "dir21_breakdown")
        self.assertEqual(payload["breakdown_keys"],
                         list(iir21.BREAKDOWN_KEYS))
        self.assertEqual(payload["sum_tolerance_ms"], 1e-6)
        self.assertTrue(payload["pure_wait_le_submit_strict"])
        self.assertTrue(payload["sub_0p01ms_inversion_rejected"])
        self.assertEqual(payload["max_digits10_instrumented_versions"],
                         ["18", "19", "20"])
        self.assertEqual(payload["prototype_ids"], {
            "18": "iir18_tiled_v1",
            "19": "iir19_budget_v1",
            "20": "iir20_dynamic_batch_v1",
        })
        self.assertEqual(payload["pack_timing_includes_coeff_bytes"], 96)
        self.assertTrue(payload["pack_counts_bytes_image_only"])
        self.assertTrue(payload["iir18_upload_before_ready"])
        self.assertTrue(payload["iir18_readback_after_wait_idle"])
        self.assertEqual(payload["subtotal_scope"],
                         "component_sum_only_not_wall_clock")
        self.assertEqual(
            payload["external_3p_scope"],
            "logical_streaming_bytes_not_process_peak")
        self.assertIn("None", payload["delta_none_policy"])
        self.assertTrue(payload["reference_pack_bytes_per_version"])
        self.assertTrue(payload["reference_seam_both_sides_and_tail"])
        self.assertTrue(payload["reference_seam_reset_word_diff"])
        self.assertTrue(payload["reference_seam_side_sums_descriptive_only"])
        self.assertTrue(payload["reference_signed_zero_byte_sensitive"])
        self.assertTrue(payload["new_fields_compatible_with_original_validation"])
        self.assertFalse(payload["frozen_original_fields_renamed"])
        self.assertTrue(payload["hard_protections_preserved"])
        self.assertTrue(payload["qualification_37x341_preserved"])
        self.assertEqual(payload["streaming_4mib_versions"], ["19", "20"])
        self.assertTrue(payload["fp32_seam_tail_byte_equality"])
        self.assertTrue(payload["disconnected_negative_controls"])
        self.assertFalse(payload["dimension_expansion"])
        self.assertTrue(payload["static_synthetic_only"])
        self.assertFalse(payload["dynamic_execution"])
        self.assertFalse(payload["network"])
        self.assertFalse(payload["device"])
        self.assertIn("instrument(version, text)", payload["instrument_api"])
        self.assertIn("before original", payload["composition_order"])
        self.assertEqual(payload["original_instrument_anchor_count"],
                         {"18": 7, "19": 7, "20": 7})
        self.assertIn("packed_bytes_equal", " ".join(payload["api"]))
        self.assertIn("reference_seam_checks", " ".join(payload["api"]))
        self.assertIn("normal_counterexamples",
                      payload["counterexample_groups"])
        self.assertIn("disconnected_negative_controls",
                      payload["counterexample_groups"])

    def test_instrument_strict_anchors_and_original_composition(self):
        for version in iir21.VERSIONS:
            source = iir21.HOST_PATHS[version].read_text(encoding="utf-8")
            out = iir21.instrument(version, source)
            self.assertNotEqual(out, source)
            self.assertIn("dir21_breakdown", out)
            self.assertIn('\\"version\\": \\"' + version + '\\"', out)
            self.assertEqual(out.count('out << "  \\"x_tiles\\": "'), 1)
            self.assertLess(
                out.index('out << "  \\"dir21_breakdown\\": {"'),
                out.index('out << "  \\"x_tiles\\": "'))
            self.assertEqual(out.count("int main(int argc, char** argv) {"), 1)
            self.assertEqual(out.count("#include <chrono>"), 1)
            self.assertIn(iir21.PROTOTYPE_IDS[version], out)
            self.assertEqual(out.count(iir21.PROTOTYPE_IDS[version]), 1)
            self.assertEqual(out.count(iir21.PRECISION_LINE), 1)
            if version in ("18", "19"):
                self.assertNotIn(iir21.PRECISION_LINE, source)
            else:
                self.assertEqual(source.count(iir21.PRECISION_LINE), 1)
            self.assertTrue(_bracket_balance(out))
            anchors = iir21.ORIGINAL_INSTRUMENT_ANCHORS[version]
            self.assertEqual(len(anchors), 7)
            for anchor in anchors:
                self.assertEqual(out.count(anchor), 1, anchor)
            composed = _compose_original_instrument(version, out)
            self.assertTrue(_bracket_balance(composed))
            self.assertEqual(composed.count("#include <chrono>"), 1)
            self.assertIn("startup_ms", composed)
            self.assertEqual(composed.count('out << "  \\"x_tiles\\": "'), 1)
            if version in ("18", "19"):
                for token in ("origin19", "deviceStart19", "deviceEnd19",
                              "firstAllocation19", "ready19", "startup_ms"):
                    self.assertIn(token, composed)
            else:
                for token in ("origin20", "beginDevice20", "endDevice20",
                              "allocation20", "ready20", "startup_ms"):
                    self.assertIn(token, composed)
            self.assertLess(
                composed.index('out << "  \\"dir21_breakdown\\": {"'),
                composed.index('out << "  \\"startup_ms\\": ['))
            self.assertLess(
                composed.index('out << "  \\"startup_ms\\": ['),
                composed.index('out << "  \\"x_tiles\\": "'))
            if version in ("18", "19"):
                for token in ("dir21_map_ms_", "dir21_unmap_ms_",
                              "dir21_pack_ms_", "dir21_unpack_ms_"):
                    self.assertIn(token, out)
                self.assertGreaterEqual(out.count("steady_clock::now()"), 4)
            if version == "18":
                self.assertIn("dir21_wait_ms_", out)
                self.assertIn("dir21_pack_bytes_ += upload_bytes_;", out)
            if version == "19":
                self.assertIn("dir21_pack_bytes_ += tile_bytes;", out)
                self.assertIn("dir21_unpack_bytes_ += tile_bytes;", out)
            if version == "20":
                self.assertIn("map_ms_total_", out)
                self.assertIn("host_pack_ms_total_", out)
                self.assertIn("host_unpack_ms_total_", out)
            for token in (
                    "--stats is required", "DIR10_READY", "DIR10_DRAINED",
                    "maxMemoryAllocationSize", "refusing to overwrite"):
                self.assertIn(token, out)
            for forbidden in ("input" + "_file", "output" + "_file",
                              "device" + "_name"):
                self.assertNotIn(forbidden, out)
            with self.assertRaises(ValueError):
                iir21.instrument(version, out)
            for other in iir21.VERSIONS:
                if other != version:
                    with self.assertRaises(ValueError):
                        iir21.instrument(version, iir21.HOST_PATHS[other].read_text(
                            encoding="utf-8"))
            with self.assertRaises(ValueError):
                iir21.instrument(version, source.replace(
                    iir21.PROTOTYPE_IDS[version], "wrong_prototype", 1))
            with self.assertRaises(ValueError):
                iir21.instrument(version, source.replace(
                    "#include <chrono>", "#include <time>", 1))
            with self.assertRaises(ValueError):
                iir21.instrument(version, source + "\n#include <chrono>\n")
            with self.assertRaises(ValueError):
                iir21.instrument(version, source.replace(
                    'out << "  \\"x_tiles\\": "', "x_tiles_removed", 1))
            with self.assertRaises(ValueError):
                iir21.instrument(version, source.replace(
                    'out << "  \\"x_tiles\\": "',
                    'out << "  \\"x_tiles\\": " out << "  \\"x_tiles\\": "',
                    1))
            with self.assertRaises(ValueError):
                iir21.instrument(version, "")
            with self.assertRaises(ValueError):
                iir21.instrument(version, None)
            with self.assertRaises(ValueError):
                iir21.instrument("17", source)
            with self.assertRaises(ValueError):
                iir21.instrument(True, source)
            with self.assertRaises(ValueError):
                iir21.instrument("vulkan21", source)

    def test_instrument_version_aliases(self):
        for version in iir21.VERSIONS:
            source = iir21.HOST_PATHS[version].read_text(encoding="utf-8")
            for alias in (version, int(version), "iir" + version,
                          "vulkan" + version, "IIR" + version + "_vulkan.cpp"):
                out = iir21.instrument(alias, source)
                self.assertIn("dir21_breakdown", out)

    def test_512_three_version_same_condition_model(self):
        model = iir21.model_512()
        self.assertEqual(model["schema"], "iir21-model-512-v1")
        self.assertTrue(model["same_condition"])
        self.assertFalse(model["dimension_expansion"])
        self.assertTrue(model["model_only"])
        self.assertFalse(model["measured"])
        self.assertEqual(set(model["versions"]), {"18", "19", "20"})
        p = 512 * 512 * 3 * 4
        m18 = model["versions"]["18"]
        m19 = model["versions"]["19"]
        m20 = model["versions"]["20"]
        self.assertEqual((m18["tile_x"], m18["tile_y"]), (12, 85))
        self.assertEqual((m18["x_tiles"], m18["y_tiles"]), (43, 7))
        self.assertEqual((m18["x_tail"], m18["y_tail"]), (8, 2))
        self.assertEqual(m18["submissions"], 1)
        self.assertEqual(m18["fence_waits"], 1)
        self.assertEqual(m18["commands"], 100)
        self.assertEqual(m18["barriers"], 103)
        self.assertEqual(m18["copies"], 4)
        self.assertEqual(m18["host_map_calls"], 2)
        self.assertEqual(m18["host_pack_bytes"], 96 + 2 * p)
        self.assertEqual(m18["write_transfer_bytes"], 96 + 2 * p)
        self.assertEqual(m18["read_transfer_bytes"], p)
        self.assertEqual(m18["budget_bytes"], 256 * 1024 * 1024)
        self.assertFalse(m18["streaming_4mib"])
        self.assertFalse(m18["external_full_frame_measured"])
        self.assertEqual(m19["tile_x"], 12)
        self.assertEqual(m19["x_tiles"], 43)
        self.assertEqual(m19["y_tiles"], 7)
        self.assertEqual(m19["submissions"], 100)
        self.assertEqual(m19["fence_waits"], 100)
        self.assertEqual(m19["commands"], 100)
        self.assertEqual(m19["barriers"], 400)
        self.assertEqual(m19["copies"], 208)
        self.assertEqual(m19["host_map_calls"], 200)
        self.assertEqual(m19["host_unmap_calls"], 200)
        self.assertEqual(m19["host_pack_calls"], 107)
        self.assertEqual(m19["host_pack_bytes"], 5 * p)
        self.assertEqual(m19["host_unpack_calls"], 100)
        self.assertEqual(m19["host_unpack_bytes"], 4 * p)
        self.assertEqual(m19["budget_bytes"], 4 * 1024 * 1024)
        self.assertTrue(m19["streaming_4mib"])
        self.assertEqual(m19["external_full_frame_bytes"], 3 * p)
        self.assertEqual((m20["tile_x"], m20["tile_y"]), (105, 105))
        self.assertEqual((m20["x_tiles"], m20["y_tiles"]), (5, 5))
        self.assertEqual((m20["x_tail"], m20["y_tail"]), (92, 92))
        self.assertEqual(m20["submissions"], 14)
        self.assertEqual(m20["fence_waits"], 14)
        self.assertEqual(m20["commands"], 20)
        self.assertEqual(m20["barriers"], 80)
        self.assertEqual(m20["copies"], 46)
        self.assertEqual(m20["host_map_calls"], 2)
        self.assertEqual(m20["host_unmap_calls"], 2)
        self.assertEqual(m20["host_pack_calls"], 25)
        self.assertEqual(m20["host_pack_bytes"], 5 * p)
        self.assertEqual(m20["host_unpack_calls"], 20)
        self.assertEqual(m20["host_unpack_bytes"], 4 * p)
        self.assertEqual(m20["budget_bytes"], 4 * 1024 * 1024)
        self.assertTrue(m20["streaming_4mib"])
        self.assertEqual(m20["external_full_frame_bytes"], 3 * p)
        self.assertLessEqual(m19["total_requested_bytes"], 4 * 1024 * 1024)
        self.assertLessEqual(m20["total_requested_bytes"], 4 * 1024 * 1024)

    def test_compare_512_measured_breakdown(self):
        stats = {
            version: _stats_with_breakdown(version, 512, 512)
            for version in iir21.VERSIONS
        }
        for version in iir21.VERSIONS:
            result = iir21.validate_breakdown(version, stats[version])
            self.assertTrue(result["original_validated"])
            iir21.READONLY_MODELS[version].validate_measured_stats(
                stats[version], 512, 512, 85)
        comparison = iir21.compare_512(stats)
        self.assertEqual(comparison["schema"], "iir21-compare-512-v1")
        self.assertTrue(comparison["same_condition"])
        self.assertFalse(comparison["dimension_expansion"])
        self.assertEqual(set(comparison["measured"]), {"18", "19", "20"})
        self.assertEqual(comparison["measured"]["18"]["submissions"], 1)
        self.assertEqual(comparison["measured"]["19"]["submissions"], 100)
        self.assertEqual(comparison["measured"]["20"]["submissions"], 14)
        self.assertEqual(
            comparison["measured"]["20"]["host_pack_calls"], 25)
        self.assertEqual(
            comparison["measured"]["19"]["host_pack_calls"], 107)
        self.assertEqual(
            comparison["deltas"]["20_vs_19"]["submissions_delta"], -86)
        self.assertEqual(
            comparison["deltas"]["20_vs_18"]["submissions_delta"], 13)
        self.assertEqual(
            comparison["deltas"]["19_vs_18"]["submissions_delta"], 99)
        self.assertIsNotNone(
            comparison["deltas"]["20_vs_19"]["stream_wall_ms_delta"])
        self.assertIsNotNone(
            comparison["deltas"]["20_vs_19"][
                "total_device_plus_external_peak_bytes_delta"])
        self.assertTrue(
            comparison["deltas"]["20_vs_19"][
                "stream_wall_ms_delta_available"])
        self.assertTrue(
            comparison["deltas"]["20_vs_19"][
                "total_device_plus_external_peak_bytes_delta_available"])
        for pair in ("20_vs_18", "19_vs_18"):
            self.assertIsNone(
                comparison["deltas"][pair]["stream_wall_ms_delta"])
            self.assertIsNone(
                comparison["deltas"][pair][
                    "total_device_plus_external_peak_bytes_delta"])
            self.assertFalse(
                comparison["deltas"][pair]["stream_wall_ms_delta_available"])
            self.assertFalse(
                comparison["deltas"][pair][
                    "total_device_plus_external_peak_bytes_delta_available"])
        for key in ("submit_to_wait_ms_delta", "pure_wait_ms_delta",
                    "host_map_ms_delta", "host_unmap_ms_delta",
                    "host_pack_ms_delta", "host_unpack_ms_delta",
                    "total_cost_ms_delta", "stream_wall_ms_delta",
                    "total_transfer_bytes_delta",
                    "device_peak_bytes_delta",
                    "total_device_plus_external_peak_bytes_delta"):
            self.assertIn(key, comparison["deltas"]["20_vs_19"])

    def test_qualification_37x341_and_4mib_protections(self):
        checks = iir21.qualification_checks()
        self.assertEqual(checks["tiers"], [
            {"width": 37, "height": 341, "strip_rows": 85},
            {"width": 512, "height": 512, "strip_rows": 85},
        ])
        self.assertEqual(checks["streaming_4mib_versions"], ["19", "20"])
        self.assertEqual(checks["budget_bytes"], 4 * 1024 * 1024)
        self.assertEqual(checks["resident_cap_bytes"], 256 * 1024 * 1024)
        self.assertFalse(checks["dimension_expansion"])
        for version in iir21.VERSIONS:
            plan = checks["primary_plans"][version]
            self.assertEqual((plan["tile_x"], plan["tile_y"]), (12, 85))
            self.assertEqual((plan["x_tiles"], plan["y_tiles"]), (4, 5))
            self.assertEqual(plan["x_seams"], [12, 24, 36])
            self.assertEqual(plan["y_seams"], [85, 170, 255, 340])
            self.assertEqual((plan["x_tail"], plan["y_tail"]), (1, 1))
            self.assertGreaterEqual(
                len(checks["hard_protection_tokens"][version]), 9)
            self.assertEqual(len(checks["fp32_shader_files"][version]), 2)
        for version in ("19", "20"):
            alloc = iir21.READONLY_MODELS[version].allocations(
                512, 512, 85)
            self.assertTrue(alloc["fits_budget"])
            self.assertEqual(alloc["budget_bytes"], 4 * 1024 * 1024)
            self.assertEqual(alloc["allocation_count"], 6)
            self.assertLessEqual(alloc["total_requested_bytes"],
                                 4 * 1024 * 1024)
        for version in iir21.VERSIONS:
            with self.assertRaises(ValueError):
                iir21.READONLY_MODELS[version].tile_plan(64, 64, 85)
            with self.assertRaises(ValueError):
                iir21.READONLY_MODELS[version].tile_plan(1024, 1024, 85)
            with self.assertRaises(ValueError):
                iir21.READONLY_MODELS[version].tile_plan(37, 341, 84)
        host18 = iir21.HOST_PATHS["18"].read_text(encoding="utf-8")
        self.assertLess(
            host18.index("map_upload_staging(buf_upload_"),
            host18.index('std::fprintf(stdout, "DIR10_READY\\n");'))
        self.assertLess(
            host18.index('check_vk(api_.vkQueueWaitIdle(queue_), "vkQueueWaitIdle");'),
            host18.index(
                "check_vk(api_.vkMapMemory(device_, buffers_[buf_readback_].memory, 0u,"))
        out18 = iir21.instrument("18", host18)
        out18_pack_region = out18.index("void Prototype::map_upload_staging")
        out18_pack_start = out18.index("dir21_pack_start", out18_pack_region)
        out18_coeff = out18.index("in.coefficients", out18_pack_start)
        out18_pack_end = out18.index("dir21_pack_ms_ +=", out18_coeff)
        self.assertLess(
            out18_pack_start, out18_coeff)
        self.assertLess(
            out18_coeff, out18_pack_end)
        out19 = iir21.instrument(
            "19", iir21.HOST_PATHS["19"].read_text(encoding="utf-8"))
        out19_pack_region = out19.index("auto run_tile = [&]")
        out19_pack_start = out19.index("dir21_pack_start", out19_pack_region)
        out19_coeff = out19.index(
            "upload_base + coeff_offset_", out19_pack_start)
        out19_pack_end = out19.index("dir21_pack_ms_ +=", out19_coeff)
        self.assertLess(
            out19_pack_start, out19_coeff)
        self.assertLess(
            out19_coeff, out19_pack_end)
        host20 = iir21.HOST_PATHS["20"].read_text(encoding="utf-8")
        host20_pack_region = host20.index("auto run_batch = [&]")
        host20_pack_start = host20.index(
            "const auto pack_start", host20_pack_region)
        host20_coeff = host20.index(
            "in.coefficients", host20_pack_start)
        host20_pack_end = host20.index(
            "host_pack_ms_total_ +=", host20_coeff)
        self.assertLess(
            host20_pack_start, host20_coeff)
        self.assertLess(
            host20_coeff, host20_pack_end)

    def test_fp32_seam_tail_byte_equality_and_disconnected_controls(self):
        ref = iir21.reference_equivalence()
        self.assertTrue(ref["full_byte_equal_across_versions"])
        self.assertTrue(ref["packed_bytes_equal_across_versions"])
        self.assertTrue(ref["seam_tail_byte_equal_across_versions"])
        self.assertTrue(ref["seam_tail_both_sides_and_tail"])
        self.assertTrue(ref["seam_reset_checks"]["ok"])
        self.assertEqual(
            ref["seam_reset_checks"]["target_seams"]["reset-x"],
            [12, 24, 36])
        self.assertEqual(
            ref["seam_reset_checks"]["target_seams"]["reset-y"],
            [85, 170, 255, 340])
        for mode_name in ("reset-x", "reset-y"):
            for seam_item in ref["seam_reset_checks"]["checks"][mode_name]:
                self.assertGreater(seam_item["diff_word_count"], 0)
                self.assertIn("before_sum", seam_item)
                self.assertIn("after_sum", seam_item)
                self.assertNotIn("before_after_sum_changed", seam_item)
        self.assertTrue(ref["negative_controls_disconnected"])
        self.assertEqual(ref["negative_control_modes"],
                         ["reset-x", "reset-y"])
        self.assertEqual(ref["reference_modes"],
                         ["exact", "reset-x", "reset-y"])
        for mode in iir21.MODES:
            entry = ref["modes"][mode]
            self.assertTrue(entry["equal_across_versions"])
            self.assertTrue(entry["packed_byte_equal_across_versions"])
            self.assertTrue(entry["seam_tail_byte_equal_across_versions"])
            self.assertTrue(entry["seam_tail_both_sides"])
            self.assertTrue(entry["seam_tail_band_covered"])
            self.assertGreater(entry["seam_tail_word_count"], 0)
            self.assertEqual(len(entry["full_byte_digest"]), 64)
            self.assertEqual(len(entry["seam_tail_byte_digest"]), 64)
        exact = iir21.iir18.reference_mode("exact", 37, 341)
        reset_x = iir21.iir18.reference_mode("reset-x", 37, 341)
        reset_y = iir21.iir18.reference_mode("reset-y", 37, 341)
        self.assertNotEqual(exact, reset_x)
        self.assertNotEqual(exact, reset_y)
        self.assertNotEqual(reset_x, reset_y)
        plan = iir21.iir18.tile_plan(37, 341, 85)
        self.assertEqual(plan["x_seams"], [12, 24, 36])
        self.assertEqual(plan["y_seams"], [85, 170, 255, 340])
        self.assertEqual((plan["x_tail"], plan["y_tail"]), (1, 1))
        for version in iir21.VERSIONS:
            for axis in ("horizontal", "vertical"):
                path = _VRAM / ("iir" + version) / (
                    "iir%s_%s_tile.comp" % (version, axis))
                shader = path.read_text(encoding="utf-8")
                for token in ("precise float", "fma(a, b, -p)",
                              "df_mul_f", "df_add", "carry.value",
                              "bool enabled ="):
                    self.assertIn(token, shader)
                self.assertIsNone(re.search(r"\bactive\b", shader))
                self.assertNotIn("shared", shader)
                self.assertNotIn("barrier()", shader)

    def test_normal_counterexamples_reference(self):
        for version in iir21.VERSIONS:
            self.assertTrue(iir21.packed_bytes_equal(
                [0.0], [0.0], version))
            self.assertFalse(iir21.packed_bytes_equal(
                [0.0], [-0.0], version))
            self.assertNotEqual(
                iir21.READONLY_MODELS[version].pack_output([0.0]),
                iir21.READONLY_MODELS[version].pack_output([-0.0]))
        exact = iir21.iir18.reference_mode("exact", 37, 341)
        reset_x = iir21.iir18.reference_mode("reset-x", 37, 341)
        reset_y = iir21.iir18.reference_mode("reset-y", 37, 341)
        self.assertTrue(iir21.reference_seam_checks(
            exact, reset_x, reset_y, 37, 341)["ok"])
        missing_x = copy.deepcopy(reset_x)
        seam = 12
        for y in range(341):
            for x in (seam - 1, seam):
                base = (y * 37 + x) * 3
                missing_x[base:base + 3] = exact[base:base + 3]
        bad_x = iir21.reference_seam_checks(
            exact, missing_x, reset_y, 37, 341)
        self.assertFalse(bad_x["ok"])
        bad_x_seam = [
            item for item in bad_x["checks"]["reset-x"]
            if item["seam"] == seam]
        self.assertEqual(len(bad_x_seam), 1)
        self.assertFalse(bad_x_seam[0]["ok"])
        self.assertEqual(bad_x_seam[0]["diff_word_count"], 0)
        missing_y = copy.deepcopy(reset_y)
        seam_y = 85
        for x in range(37):
            for y in (seam_y - 1, seam_y):
                base = (y * 37 + x) * 3
                missing_y[base:base + 3] = exact[base:base + 3]
        bad_y = iir21.reference_seam_checks(
            exact, reset_x, missing_y, 37, 341)
        self.assertFalse(bad_y["ok"])
        bad_y_seam = [
            item for item in bad_y["checks"]["reset-y"]
            if item["seam"] == seam_y]
        self.assertEqual(len(bad_y_seam), 1)
        self.assertFalse(bad_y_seam[0]["ok"])
        self.assertEqual(bad_y_seam[0]["diff_word_count"], 0)

    def test_package_imports_and_no_sys_path_pollution(self):
        self.assertEqual(sys.path, _INITIAL_SYS_PATH)
        for version in iir21.VERSIONS:
            self.assertEqual(
                iir21.READONLY_MODELS[version].__name__,
                "iir%s.iir%s" % (version, version))
            self.assertEqual(
                _SYNTH[version].__name__,
                "iir%s.test_iir%s" % (version, version))
            self.assertIs(
                sys.modules.get("iir%s.iir%s" % (version, version)),
                iir21.READONLY_MODELS[version])

    def test_normal_counterexamples_breakdown(self):
        for version in iir21.VERSIONS:
            base = _stats_with_breakdown(version, 512, 512)
            iir21.validate_breakdown(version, base)

            def mutate(fn, base=base, version=version):
                bad = copy.deepcopy(base)
                fn(bad)
                self.assertNotEqual(
                    json.dumps(bad, sort_keys=True),
                    json.dumps(base, sort_keys=True),
                    "mutation did not change input")
                with self.assertRaises(ValueError):
                    iir21.validate_breakdown(version, bad)

            def bset(key, value):
                return lambda s: s["dir21_breakdown"].__setitem__(key, value)

            mutate(bset("version", "99"))
            mutate(lambda s: s["dir21_breakdown"].pop("host_map_ms"))
            mutate(bset("extra", 1))
            mutate(bset("submissions", True))
            mutate(bset("host_pack_bytes", -1))
            mutate(bset("host_map_ms", 0))
            mutate(bset("pure_wait_ms", True))
            mutate(bset("host_unpack_ms", float("nan")))
            mutate(bset("host_unpack_ms", float("inf")))
            mutate(bset("host_components_ms", 99.0))
            mutate(bset("total_cost_ms", 99.0))
            mutate(bset("pure_wait_ms", 2.0))
            mutate(bset("submit_to_wait_ms", 99.0))
            mutate(bset("total_transfer_bytes", 1))
            mutate(bset("write_transfer_bytes", 1))
            mutate(bset("read_transfer_bytes", 1))
            mutate(bset("device_peak_bytes", 1))
            mutate(bset("device_local_peak_bytes", 1))
            mutate(bset("stream_wall_available", not base[
                "dir21_breakdown"]["stream_wall_available"]))
            mutate(bset("external_full_frame_measured", not base[
                "dir21_breakdown"]["external_full_frame_measured"]))
            mutate(bset("external_full_frame_bytes", 1))
            mutate(bset("total_device_plus_external_peak_bytes", 1))
            mutate(bset("budget_bytes", 1))
            mutate(bset("submissions", base["dir21_breakdown"]["submissions"] + 1))
            mutate(bset("fence_waits", base["dir21_breakdown"]["fence_waits"] + 1))
            mutate(bset("host_map_calls", base["dir21_breakdown"][
                "host_map_calls"] + 1))
            mutate(bset("host_unmap_calls", base["dir21_breakdown"][
                "host_unmap_calls"] + 1))
            mutate(bset("host_pack_calls", base["dir21_breakdown"][
                "host_pack_calls"] + 1))
            mutate(bset("host_pack_bytes", base["dir21_breakdown"][
                "host_pack_bytes"] + 1))
            mutate(bset("host_unpack_calls", base["dir21_breakdown"][
                "host_unpack_calls"] + 1))
            mutate(bset("host_unpack_bytes", base["dir21_breakdown"][
                "host_unpack_bytes"] + 1))
            mutate(bset("submit_to_wait_ms", base["dir21_breakdown"][
                "submit_to_wait_ms"] + 0.5))
            mutate(bset("pure_wait_ms", base["dir21_breakdown"][
                "submit_to_wait_ms"] + 0.5))
            mutate(bset("pure_wait_ms", base["dir21_breakdown"][
                "submit_to_wait_ms"] + 0.001))
            mutate(bset("stream_wall_ms", base["dir21_breakdown"][
                "stream_wall_ms"] + 0.5))
            if version == "20":
                mutate(bset("host_map_ms", base["dir21_breakdown"][
                    "host_map_ms"] + 0.5))
                mutate(bset("host_unmap_ms", base["dir21_breakdown"][
                    "host_unmap_ms"] + 0.5))
                mutate(bset("host_pack_ms", base["dir21_breakdown"][
                    "host_pack_ms"] + 0.5))
                mutate(bset("host_unpack_ms", base["dir21_breakdown"][
                    "host_unpack_ms"] + 0.5))
            if version == "18":
                mutate(bset("stream_wall_available", True))
                mutate(bset("external_full_frame_measured", True))
            if version in ("19", "20"):
                mutate(bset("stream_wall_available", False))
                mutate(bset("external_full_frame_measured", False))
            mutate(lambda s: s.__setitem__("width", 64))
            mutate(lambda s: s.__setitem__("height", 64))
            mutate(lambda s: s.__setitem__("mode", "reset-x"))

    def test_normal_counterexamples_compare_and_instrument(self):
        stats = {
            version: _stats_with_breakdown(version, 512, 512)
            for version in iir21.VERSIONS
        }
        bad_missing = copy.deepcopy(stats)
        bad_missing.pop("20")
        with self.assertRaises(ValueError):
            iir21.compare_512(bad_missing)
        bad_extra = copy.deepcopy(stats)
        bad_extra["21"] = copy.deepcopy(stats["20"])
        with self.assertRaises(ValueError):
            iir21.compare_512(bad_extra)
        bad_dim = copy.deepcopy(stats)
        bad_dim["19"]["width"] = 64
        with self.assertRaises(ValueError):
            iir21.compare_512(bad_dim)
        bad_mode = copy.deepcopy(stats)
        bad_mode["20"]["mode"] = "reset-x"
        with self.assertRaises(ValueError):
            iir21.compare_512(bad_mode)
        bad_breakdown = copy.deepcopy(stats)
        bad_breakdown["18"]["dir21_breakdown"]["total_cost_ms"] = 1.0
        with self.assertRaises(ValueError):
            iir21.compare_512(bad_breakdown)
        self.assertNotEqual(
            json.dumps(bad_breakdown, sort_keys=True),
            json.dumps(stats, sort_keys=True))
        for version in iir21.VERSIONS:
            source = iir21.HOST_PATHS[version].read_text(encoding="utf-8")
            with self.assertRaises(ValueError):
                iir21.instrument(version, source.replace(
                    'out << "  \\"x_tiles\\": "', "", 1))
            with self.assertRaises(ValueError):
                iir21.instrument(version, source + " out << \"  \\\"x_tiles\\\": \"")
        with self.assertRaises(ValueError):
            iir21.validate_breakdown("18", _synthetic_stats("18", 512, 512))
        with self.assertRaises(ValueError):
            iir21.validate_breakdown("18", _stats_with_breakdown(
                "18", 37, 341) | {"width": 64, "height": 64})

    def test_source_hygiene_and_no_forbidden_material(self):
        abs_re = re.compile(
            r"(?:[A-Za-z]:[\\/]|\\\\[A-Za-z0-9_.-]+\\|"
            r"(?<![A-Za-z0-9_.:-])/(?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.-]+)")
        for path in (
                _HERE / "iir21.py", _HERE / "test_iir21.py",
                _HERE / "interface.json", _HERE / "README.md"):
            text = path.read_text(encoding="utf-8")
            body = "\n".join(
                line for line in text.splitlines()
                if not line.startswith("#!"))
            self.assertIsNone(abs_re.search(body), path.name)
            for token in ("input" + "_file", "output" + "_file",
                          "device" + "_name"):
                self.assertNotIn(token, text, path.name)
        host = iir21.HOST_PATHS["20"].read_text(encoding="utf-8")
        self.assertIn("cpci.stage.pSpecializationInfo = &spec;", host)
        self.assertNotIn("cpci.pSpecializationInfo", host)


if __name__ == "__main__":
    unittest.main()
