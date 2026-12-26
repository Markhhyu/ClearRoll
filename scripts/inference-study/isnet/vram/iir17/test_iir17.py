#!/usr/bin/env python3
"""Pure offline tests for DIR-17 tools; no subprocess, compiler, GPU or net."""

from __future__ import annotations

import json
import contextlib
import io
from pathlib import Path
import struct
import sys
import tempfile
import unittest


_HERE = Path(__file__).resolve().parent
_VRAM = _HERE.parent
for _path in (_VRAM, _HERE):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import iir12  # noqa: E402
import iir17_gpu as g  # noqa: E402
import iir17_budget as budget  # noqa: E402


def _fake_allocations(mode, width, height, strip_rows):
    model = iir12.allocations(mode, width, height, strip_rows)["entries"]
    allocs = []
    active = 0
    peak = 0
    active_local = 0
    peak_local = 0
    for item in model:
        requested = item["requested_bytes"]
        allocated = max(requested, 16)
        local = item["kind"] == "device"
        active += allocated
        peak = max(peak, active)
        if local:
            active_local += allocated
            peak_local = max(peak_local, active_local)
        allocs.append({
            "purpose": item["purpose"],
            "requested_bytes": requested,
            "allocation_bytes": allocated,
            "memory_type_index": 0,
            "heap_index": 0,
            "device_local": local,
            "active_bytes_after": active,
            "peak_bytes_after": peak,
            "active_local_after": active_local,
            "peak_local_after": peak_local,
        })
    return allocs, peak, peak_local


def _fake_stats(arm):
    allocs, peak, peak_local = _fake_allocations(
        arm["mode"], arm["width"], arm["height"], arm["strip_rows"])
    geom = arm["geometry"]
    return {
        "result": "ok",
        "mode": arm["mode"],
        "input_file": "input.bin",
        "output_file": "output.bin",
        "width": arm["width"],
        "height": arm["height"],
        "strip_rows": arm["strip_rows"],
        "strip_count": geom["strip_count"],
        "lines": geom["lines"],
        "active_mask": 7,
        "fused_fma": True,
        "input_format": "IIR10IN1",
        "output_format": "raw_f32_le",
        "output_count": geom["n_values"],
        "output_bytes": geom["p_bytes"],
        "commands": arm["schedule"]["commands"],
        "barriers": arm["schedule"]["barriers"],
        "submissions": 1,
        "verification_surface": "none",
        "device_name": "fake-nvidia",
        "vendor_id": 0x10DE,
        "api_version": 4202496,
        "queue_family_index": 0,
        "memory_type_device_local": 1,
        "memory_type_staging": 2,
        "device_memory_peak_bytes": peak,
        "device_local_peak_bytes": peak_local,
        "allocation_count": len(allocs),
        "allocs": allocs,
        "heap_usage_supported": True,
        "heap_usage_is_peak": False,
        "heap_usage_snapshot_note": "fake snapshot",
        "memory_budget_extension_enabled": True,
        "heaps": [{"heap_index": 0, "size_bytes": 1 << 34,
                   "device_local": True, "heap_usage_bytes": 0,
                   "heap_budget_bytes": 1 << 34}],
        "timing": {"boundary": iir12.TIMING_BOUNDARY, "elapsed_ms": 12.5},
    }


def _fake_caps():
    return {
        "device_name": "fake-nvidia",
        "queue_family_index": 0,
        "api_version": 4202496,
        "max_compute_shared_memory_size": 49152,
        "max_compute_work_group_invocations": 1024,
        "max_workgroup_size_x": 1024,
        "max_workgroup_count_x": 65535,
    }


def _peak_records(width, height):
    peaks = {"S128": 10.0, "H128": 11.0, "P128": 40.0, "P167": 45.0}
    records = []
    for order in ("forward", "reverse"):
        for arm, peak in peaks.items():
            records.append({
                "width": width, "height": height, "arm": arm,
                "order": order,
                "sample": {"peak": peak, "shared": 20.0,
                           "free": 6000.0, "working": 150.0,
                           "preflightFree": 6010.0},
                "stats": {
                    "device_local_peak_bytes": int(peak * 1024 * 1024),
                    "device_memory_peak_bytes": int(
                        (peak + 1.0) * 1024 * 1024),
                },
            })
    return records


def _fence_records(width, height):
    records = []
    for order in ("forward", "reverse"):
        for arm in g.ORDER_FORWARD:
            if arm == "P128" and order == "reverse":
                records.append({
                    "width": width, "height": height, "arm": arm,
                    "order": order,
                    "stats": {"timing": {"elapsed_ms": 3.0}},
                    "wallMs": 12.0,
                    "sample": {"elapsedSec": 0.025},
                })
            else:
                rec = {
                    "width": width, "height": height, "arm": arm,
                    "order": order,
                    "submit_to_fence_ms": 2.0,
                    "g_to_drained_ms": 10.0,
                    "total_elapsed_ms": 20.0,
                }
                if arm == "P128" and order == "forward":
                    rec["drained_to_exit_ms"] = 1.0
                records.append(rec)
    return records


def _card_records(width, height):
    size = 8 * 1024 ** 3
    budget_bytes = 7 * 1024 ** 3
    usage = 64 * 1024 ** 2
    records = []
    for order in ("forward", "reverse"):
        for j, arm in enumerate(g.ORDER_FORWARD):
            peak = 100.0 + j
            rec = {
                "width": width, "height": height, "arm": arm,
                "order": order,
                "submit_to_fence_ms": 2.0,
                "g_to_drained_ms": 10.0,
                "total_elapsed_ms": 20.0,
                "wallMs": 10.0,
                "sample": {
                    "peak": peak,
                    "shared": 32.0 + j,
                    "free": 6000.0 - j,
                    "working": 150.0 + j,
                    "preflightFree": 6010.0,
                    "elapsedSec": 0.020,
                },
                "stats": {
                    "heap_usage_is_peak": False,
                    "device_local_peak_bytes": int(
                        peak * 1024 * 1024),
                    "device_memory_peak_bytes": int(
                        (peak + 1.0) * 1024 * 1024),
                    "heaps": [
                        {"heap_index": 0, "size_bytes": size,
                         "device_local": True, "heap_usage_bytes": usage,
                         "heap_budget_bytes": budget_bytes},
                        {"heap_index": 1, "size_bytes": 16 * 1024 ** 3,
                         "device_local": False,
                         "heap_usage_bytes": 128 * 1024 ** 2,
                         "heap_budget_bytes": 15 * 1024 ** 3},
                    ],
                },
            }
            if arm == "P128" and order == "forward":
                rec["drained_to_exit_ms"] = 1.0
            records.append(rec)
    return records


class TestIir17(unittest.TestCase):
    def test_interface_json_matches_payload(self):
        static = json.loads((_HERE / "interface.json").read_text(
            encoding="utf-8"))
        self.assertEqual(static, g.interface_payload())
        self.assertEqual(static["schema"], "iir17-interface-v1")
        self.assertEqual(static["tree"], "dd3fbab")
        self.assertEqual(static["axis_values"], [1023, 1024, 1025, 1031])
        self.assertEqual(len(static["tier_order"]), 7)
        self.assertEqual(len(static["tier_ids"]), 7)
        self.assertEqual(static["arms"], ["S128", "H128", "P128", "P167"])
        self.assertEqual(static["orders"], ["forward", "reverse"])
        self.assertEqual(static["process_order"],
                         ["S128", "H128", "P128", "P167",
                          "P167", "P128", "H128", "S128"])
        self.assertTrue(static["single_axis_only"])
        self.assertFalse(static["width_height_independent"])
        self.assertEqual(static["records_per_tier"], 8)
        self.assertEqual(static["preregistration"]["tool_promotion_role"],
                         "none")
        self.assertEqual(static["analysis_contract"]["promotion_role"],
                         "none")
        self.assertIn("sample.free",
                      static["analysis_contract"]["full_card_headroom"])
        self.assertIn("drained_to_exit",
                      static["analysis_contract"]["fence_time_guard"])
        self.assertIn("local <= total",
                      static["analysis_contract"]["synonym_consistency"])
        self.assertIn("recompute_tier_summary",
                      static["offline_functions"])
        self.assertIn("tier_gpu_interface",
                      static["offline_functions"])
        self.assertEqual(static["highres_prototype"]["module"],
                         "iir17/iir17_budget.py")
        self.assertEqual(static["host_limits"]["max_dim"], 4096)
        self.assertEqual(static["host_limits"]["max_pixels"], 4194304)

    def test_no_subprocess_or_big_copy(self):
        for name in ("iir17_gpu.py", "iir17_budget.py"):
            source = (_HERE / name).read_text(encoding="utf-8")
            for forbidden in (
                    "import subprocess", "from subprocess", "os.system",
                    "os.popen", "import socket", "from socket",
                    "urllib.request", "import requests", "http.client",
                    "ctypes"):
                self.assertNotIn(forbidden, source, (name, forbidden))
        self.assertFalse((_HERE / "iir17_ref.cpp").exists())
        cpp_files = sorted(p.name for p in _HERE.iterdir()
                           if p.suffix == ".cpp")
        self.assertEqual(cpp_files, ["tile_cpu17.cpp"])
        cpu_src = (_HERE / "tile_cpu17.cpp").read_text(encoding="utf-8")
        self.assertIn('#include "../iir15/iir15_ref.cpp"', cpu_src)
        self.assertIn("#define main iir15_ref_embedded_main", cpu_src)
        for token in (
                "kCpu17TileX = 128u",
                "for (uint32_t ti = 0; ti < x_tiles; ++ti)",
                "for (uint32_t yt = 0; yt < y_tiles; ++yt)",
                "if (!have || reset_x)",
                "if (!have || reset_y)",
                "band_restart",
                "mix_accumulate"):
            self.assertIn(token, cpu_src, token)
        for forbidden in (
                "full_hv", "horizontal_plane", "vertical_plane",
                "iir15_ref_embedded_main(", "cmd_gen(", "cmd_ref(",
                "make_mixed(", "write_wire_file(", "write_stats(",
                "VK_", "vkCreate", "Vulkan", "vulkan", "shader",
                "iir12_vulkan"):
            self.assertNotIn(forbidden, cpu_src, forbidden)
        ref = (_VRAM / "iir15" / "iir15_ref.cpp").read_text(encoding="utf-8")
        self.assertIn("--width", ref)
        self.assertIn("--height", ref)
        self.assertIn("--strip-rows-list", ref)
        self.assertIn("kMaxWords = 3ULL * 4194304ULL", ref)
        self.assertIn("iir15/iir15_ref.cpp", g.REF_SOURCE)

    def test_preregistration_rectangular_tiers(self):
        prereg = g.preregistration_payload()
        self.assertEqual(prereg["axis_values"], [1023, 1024, 1025, 1031])
        self.assertEqual(prereg["tier_count"], 7)
        self.assertEqual(prereg["arms"], ["S128", "H128", "P128", "P167"])
        self.assertEqual(prereg["orders"], ["forward", "reverse"])
        self.assertEqual(prereg["process_order"],
                         ["S128", "H128", "P128", "P167",
                          "P167", "P128", "H128", "S128"])
        self.assertEqual(prereg["records_per_tier"], 8)
        self.assertEqual(prereg["expected_total_records"], 56)
        self.assertTrue(prereg["single_axis_only"])
        self.assertFalse(prereg["width_height_independent"])
        self.assertEqual(prereg["tool_promotion_role"], "none")
        self.assertEqual(len(prereg["tier_ids"]), 7)
        self.assertEqual(g.PREREGISTERED_TIERS,
                         ((1024, 1024), (1023, 1024), (1025, 1024),
                          (1031, 1024), (1024, 1023), (1024, 1025),
                          (1024, 1031)))
        self.assertIn("1024x1024", prereg["width_variation_tier_ids"])
        self.assertIn("1023x1024", prereg["width_variation_tier_ids"])
        self.assertIn("1031x1024", prereg["width_variation_tier_ids"])
        self.assertIn("1024x1024", prereg["height_variation_tier_ids"])
        self.assertIn("1024x1023", prereg["height_variation_tier_ids"])
        self.assertIn("1024x1031", prereg["height_variation_tier_ids"])
        self.assertEqual(prereg["square_tier_ids"], ["1024x1024"])
        sd = g.size_definition(1023, 1024)
        self.assertEqual(sd["tier_id"], "1023x1024")
        self.assertTrue(sd["width_variation"])
        self.assertFalse(sd["height_variation"])
        self.assertTrue(sd["rectangular"])
        self.assertEqual(sd["arm_names"],
                         ["S128", "H128", "P128", "P167"])
        self.assertEqual(sd["records_per_tier"], 8)
        self.assertEqual(sd["input_files"],
                         ["input_b128.bin", "input_b167.bin"])
        base = g.size_definition(1024, 1024)
        self.assertTrue(base["width_variation"])
        self.assertTrue(base["height_variation"])
        self.assertTrue(base["square"])
        self.assertFalse(base["rectangular"])
        hsd = g.size_definition(1024, 1023)
        self.assertFalse(hsd["width_variation"])
        self.assertTrue(hsd["height_variation"])
        self.assertTrue(hsd["rectangular"])
        arm = g.arm_definition("P167", 1023, 1024)
        self.assertEqual(arm["width"], 1023)
        self.assertEqual(arm["height"], 1024)
        self.assertEqual(arm["strip_rows"], 167)
        self.assertEqual(arm["strip_count"], 7)
        self.assertEqual(arm["tail"], 22)
        self.assertEqual(arm["lines"], 3069)
        self.assertEqual(arm["vertical_groups"], 48)
        self.assertEqual(arm["vertical_idle_invocations"], 3)
        self.assertEqual(arm["horizontal_full_groups"], 48)
        self.assertEqual(arm["horizontal_full_idle_invocations"], 0)
        self.assertEqual(arm["horizontal_tail_lanes"], 66)
        self.assertEqual(arm["horizontal_tail_groups"], 2)
        self.assertEqual(arm["horizontal_tail_idle_invocations"], 62)
        self.assertEqual(arm["required_shared_bytes"], 0)
        self.assertTrue(arm["limits"]["limits_ok"])
        self.assertTrue(arm["no_spill_or_bandwidth_claim"])
        h128 = g.arm_definition("H128", 1024, 1023)
        self.assertEqual(h128["required_shared_bytes"], 32768)
        self.assertEqual(h128["strip_count"], 8)
        self.assertEqual(h128["tail"], 127)
        self.assertEqual(h128["lines"], 3072)
        self.assertEqual(h128["vertical_idle_invocations"], 0)
        self.assertEqual(h128["horizontal_full_groups"], 48)
        self.assertEqual(h128["horizontal_full_idle_invocations"], 3)
        self.assertEqual(h128["horizontal_tail_lanes"], 381)
        self.assertEqual(h128["horizontal_tail_groups"], 6)
        self.assertEqual(h128["horizontal_tail_idle_invocations"], 3)
        self.assertTrue(h128["shared_headroom_ok"])
        p128 = g.arm_definition("P128", 1024, 1031)
        self.assertEqual(p128["strip_count"], 9)
        self.assertEqual(p128["tail"], 7)
        s128 = g.arm_definition("S128", 1031, 1024)
        self.assertEqual(s128["mode"], "stream")
        self.assertEqual(s128["storage"], "none")
        with self.assertRaises(ValueError):
            g.arm_definition("P167", 1022, 1024)
        with self.assertRaises(ValueError):
            g.arm_definition("P167", 1024, 1022)
        with self.assertRaises(ValueError):
            g.arm_definition("P167", 1023, 1023)
        with self.assertRaises(ValueError):
            g.arm_definition("P96", 1024, 1024)

    def test_host_derivation_rectangular_guard(self):
        source = (_VRAM / "iir12" / "iir12_vulkan.cpp").read_text(
            encoding="utf-8")
        derived = g.derive_host_source(source)
        self.assertEqual(
            derived.count("constexpr uint64_t kMaxPixels = 4194304ULL;"), 1)
        self.assertEqual(
            derived.count("DIR-17 only supports single-axis 1023/1024/1025/"
                          "1031 width or height variation around 1024"), 1)
        self.assertNotIn("in.width != in.height", derived)
        self.assertNotIn("DIR-16 only supports", derived)
        self.assertNotIn("DIR-15 only supports", derived)
        self.assertNotIn("1000000ULL", derived)
        self.assertIn("in.width == 1024u", derived)
        self.assertIn("in.height == 1024u", derived)
        self.assertIn("in.width == 1023u", derived)
        self.assertIn("in.width == 1031u", derived)
        self.assertIn("in.height == 1025u", derived)
        self.assertIn("in.height == 1031u", derived)
        for token in ("DIR10_READY", "DIR10_DRAINED", "IIR10IN1"):
            self.assertIn(token, derived)
        with self.assertRaises(ValueError):
            g.derive_host_source("bad source")

    def test_prepare_build_generation_tier_interface(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            manifest = g.prepare(out)
            self.assertEqual(manifest["schema"], "iir17-interface-v1")
            self.assertEqual(manifest["tree"], "dd3fbab")
            self.assertEqual(len(manifest["tiers"]), 7)
            self.assertEqual(len(manifest["tier_ids"]), 7)
            self.assertTrue((out / "host" / "iir17_vulkan.cpp").is_file())
            self.assertEqual((out / "wire_header.bin").stat().st_size, 136)
            self.assertTrue((out / "manifest.json").is_file())
            shader_count = 0
            for tier in manifest["tiers"]:
                tid = tier["tier_id"]
                self.assertEqual(tier["width"], int(tid.split("x")[0]))
                self.assertEqual(tier["height"], int(tid.split("x")[1]))
                self.assertEqual(tier["records_per_tier"], 8)
                self.assertEqual(tier["generation_plan"]["command_template"][2],
                                 "--width")
                self.assertEqual(tier["generation_plan"]["command_template"][4],
                                 "--height")
                self.assertEqual(
                    tier["generation_plan"]["command_template"][10],
                    "--strip-rows-list")
                self.assertEqual(
                    tier["generation_plan"]["command_template"][11],
                                 "128,167")
                self.assertEqual(len(tier["run_plan"]["arm_processes"]), 4)
                for arm in tier["arms"]:
                    if arm["mode"] == "fused":
                        path = (out / "tiers" / tid / "arms" / arm["name"]
                                / "shader.comp")
                        self.assertTrue(path.is_file())
                        shader_count += 1
            self.assertEqual(shader_count, 21)
            all_cmds = g.build_commands(
                out / "manifest.json", "<VULKAN_INCLUDE>")
            self.assertEqual(len(all_cmds), 3 + 7 * 14)
            one = g.build_commands(
                out / "manifest.json", "<VULKAN_INCLUDE>",
                tiers=["1023x1024"])
            self.assertEqual(len(one), 3 + 14)
            one_only = g.build_commands(
                out / "manifest.json", "<VULKAN_INCLUDE>",
                tiers=["1023x1024"], include_static=False)
            self.assertEqual(len(one_only), 14)
            ref_cmd = all_cmds[1]
            self.assertIn("iir15_ref.cpp", " ".join(ref_cmd))
            gen = g.generation_commands(out / "manifest.json")
            self.assertEqual(len(gen), 7)
            gen_one = g.generation_commands(
                out / "manifest.json", tiers=["1023x1024"])
            self.assertEqual(len(gen_one), 1)
            joined = " ".join(gen_one[0])
            self.assertIn("--width 1023", joined)
            self.assertIn("--height 1024", joined)
            self.assertIn("--strip-rows-list 128,167", joined)
            self.assertIn("input_b128.bin", manifest["tiers"][0]["input_files"])
            self.assertIn("input_b167.bin", manifest["tiers"][0]["input_files"])
            self.assertEqual(manifest["host_derivation"],
                             g.HOST_DERIVATION)
            iface = g.tier_gpu_interface(1023, 1024)
            self.assertEqual(iface["tier_id"], "1023x1024")
            self.assertEqual(iface["records_per_tier"], 8)
            self.assertEqual(len(iface["processes"]), 8)
            self.assertEqual(iface["arms"],
                             ["S128", "H128", "P128", "P167"])
            self.assertEqual(iface["orders"], ["forward", "reverse"])
            self.assertEqual(iface["process_order"],
                             ["S128", "H128", "P128", "P167",
                              "P167", "P128", "H128", "S128"])
            self.assertEqual([p["arm"] for p in iface["processes"]],
                             iface["process_order"])
            self.assertEqual(
                len({p["stats_file"] for p in iface["processes"]}), 8)
            self.assertEqual(
                len({p["output_file"] for p in iface["processes"]}), 8)
            self.assertTrue(iface["protections"]["host_guard"]
                            ["single_axis_only"])
            self.assertFalse(iface["protections"]["host_guard"]
                             ["width_height_independent"])
            self.assertTrue(iface["no_spill_or_bandwidth_claim"])
            iface2 = g.tier_gpu_interface("1031x1024")
            self.assertTrue(iface2["rectangular"])
            self.assertEqual(iface2["width"], 1031)
            self.assertEqual(iface2["height"], 1024)
            self.assertEqual(len(g.tier_gpu_interfaces()), 7)
            with self.assertRaises(ValueError):
                g.tier_gpu_interface(1022, 1024)
            with self.assertRaises(ValueError):
                g.tier_gpu_interface(1023, 1023)

    def test_wire_header_and_endpoint_tail_seam(self):
        blob = g.wire_header_bytes()
        self.assertEqual(len(blob), 136)
        self.assertEqual(blob[:8], b"IIR10IN1")
        meta = g.wire_header_metadata()
        self.assertEqual(meta["header_bytes"], 136)
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            good = tmp / "good.bin"
            bad = tmp / "bad.bin"
            short = tmp / "short.bin"
            nonfinite = tmp / "nonfinite.bin"
            words = [float(i + 1) for i in range(48)]
            payload = struct.pack("<48f", *words)
            good.write_bytes(payload)
            bad_words = list(words)
            bad_words[0] = -words[0]
            bad.write_bytes(struct.pack("<48f", *bad_words))
            short.write_bytes(payload[:-4])
            nf = list(words)
            nf[5] = float("nan")
            nonfinite.write_bytes(struct.pack("<48f", *nf))
            self.assertTrue(g.streaming_compare(good, good)["exact"])
            self.assertFalse(g.streaming_compare(good, bad)["exact"])
            self.assertFalse(g.streaming_compare(good, short)["exact"])
            self.assertFalse(g.streaming_compare(good, nonfinite)["exact"])
            empty = tmp / "empty.bin"
            empty.write_bytes(b"")
            self.assertFalse(g.streaming_compare(good, empty)["exact"])
            actual = tmp / "actual.bin"
            expected = tmp / "expected.bin"
            width, height, strip_rows = 8, 6, 3
            vals = [float((i * 17) % 29) * 0.25
                    for i in range(width * height * 3)]
            raw = struct.pack("<%df" % len(vals), *vals)
            actual.write_bytes(raw)
            expected.write_bytes(raw)
            report = g.endpoint_tail_seam_report_files(
                actual, expected, width, height, strip_rows)
            self.assertTrue(report["ok"])
            self.assertTrue(report["all_exact"])
            self.assertEqual(report["width"], 8)
            self.assertEqual(report["height"], 6)
            self.assertEqual(report["strip_count"], 2)
            self.assertEqual(report["tail_start_y"], 3)
            self.assertEqual(report["tail_rows"], 3)
            self.assertEqual(len(report["seams"]), 1)
            self.assertEqual(report["seams"][0]["boundary_y"], 3)
            mutated = list(vals)
            mutated[(strip_rows * width * 3) + 1] += 1.0
            actual.write_bytes(struct.pack("<%df" % len(mutated), *mutated))
            bad_report = g.endpoint_tail_seam_report_files(
                actual, expected, width, height, strip_rows)
            self.assertTrue(bad_report["ok"])
            self.assertFalse(bad_report["all_exact"])
            self.assertFalse(bad_report["seams"][0]["exact"])

    def test_validate_arm_stats_caps_headroom(self):
        arm = g.arm_definition("P167", 1023, 1024)
        stats = _fake_stats(arm)
        caps = _fake_caps()
        result = g.validate_arm_stats(arm, stats, caps)
        self.assertTrue(result["ok"], result["errors"])
        self.assertEqual(result["tier_id"], "1023x1024")
        self.assertTrue(result["rectangular"])
        self.assertTrue(result["heap_snapshot"]["available"])
        self.assertTrue(result["heap_snapshot_ok"])
        self.assertIn("sample.free", result["full_card_headroom_note"])
        self.assertNotIn("fits_card_size", result)
        self.assertNotIn("fits_budget", result)
        alloc = g.explicit_allocations(arm, stats)
        self.assertTrue(alloc["explicit"])
        self.assertEqual(alloc["allocation_count"],
                         len(arm["allocation_model"]["entries"]))
        self.assertGreater(alloc["measured_total_allocation_bytes"], 0)
        head = g.shared_memory_headroom(arm, caps)
        self.assertTrue(head["fits"])
        self.assertEqual(head["shared_headroom_bytes"], 49152)
        h128 = g.arm_definition("H128", 1024, 1031)
        hstats = _fake_stats(h128)
        hres = g.validate_arm_stats(h128, hstats, caps)
        self.assertTrue(hres["ok"], hres["errors"])
        hhead = g.shared_memory_headroom(h128, caps)
        self.assertEqual(hhead["shared_headroom_bytes"], 16384)
        bad_caps = dict(caps, max_compute_shared_memory_size=1024)
        self.assertFalse(g._validate_arm_caps(h128, bad_caps)["valid"])
        self.assertFalse(g.shared_memory_headroom(h128, bad_caps)["fits"])
        bad_stats = dict(stats, height=1023)
        self.assertFalse(g.validate_arm_stats(arm, bad_stats, caps)["ok"])
        no_local = dict(stats, heaps=[{
            "heap_index": 0, "size_bytes": 1 << 34,
            "device_local": False, "heap_usage_bytes": 0,
            "heap_budget_bytes": 1 << 34}])
        snap = g.validate_arm_stats(arm, no_local, caps)
        self.assertFalse(snap["heap_snapshot"]["available"])
        self.assertFalse(snap["heap_snapshot_ok"])
        self.assertTrue(snap["ok"])
        bad_result = g.validate_arm_stats(
            arm, stats, dict(caps, device_name="other"))
        self.assertFalse(bad_result["ok"])

    def test_record_batch_and_peak_deltas(self):
        records = _peak_records(1023, 1024) + _peak_records(1024, 1031)
        self.assertTrue(g.recompute_peak_deltas(records)["ok"])
        self.assertTrue(g._validate_record_batch(records)[1] == [])
        for bad in ([], records[:-1], records + [records[0]],
                    [dict(records[0], arm="P96")] + records[1:],
                    [dict(records[0], order="backward")] + records[1:],
                    [dict(records[0], height=1022)] + records[1:]):
            self.assertFalse(g.recompute_peak_deltas(bad)["ok"])
        missing_height = [dict(r) for r in records]
        missing_height[0].pop("height")
        self.assertFalse(g.recompute_peak_deltas(missing_height)["ok"])
        wrong_size = [dict(r) for r in records]
        wrong_size[0]["size"] = "1024x1024"
        self.assertFalse(g.recompute_peak_deltas(wrong_size)["ok"])
        multi = list(reversed(records))
        result = g.recompute_peak_deltas(multi)
        self.assertTrue(result["ok"], result["errors"])
        self.assertEqual(result["tier_ids"], ["1023x1024", "1024x1031"])
        self.assertEqual(result["sizes"], [[1023, 1024], [1024, 1031]])
        self.assertEqual(len(result["pairs"]), 10)
        pair = next(p for p in result["pairs"]
                    if p["tier_id"] == "1023x1024"
                    and p["label"] == "B128_S128_to_P128")
        self.assertEqual(pair["dedicated_peak_delta_mib_by_order"]
                         ["forward"], 30.0)
        self.assertEqual(pair["dedicated_peak_delta_mib_median"], 30.0)
        self.assertEqual(pair["device_local_peak_delta_bytes_by_order"]
                         ["forward"], 30 * 1024 * 1024)
        self.assertTrue(result["no_spill_or_bandwidth_claim"])
        bad_peak = [dict(r) for r in records]
        bad_peak[0] = dict(bad_peak[0], sample={
            **bad_peak[0]["sample"], "peak": float("nan")})
        self.assertFalse(g.recompute_peak_deltas(bad_peak)["ok"])
        bad_host = [dict(r) for r in records]
        bad_host[0] = dict(bad_host[0], stats={
            "device_local_peak_bytes": float("inf"),
            "device_memory_peak_bytes": 1.0})
        self.assertFalse(g.recompute_peak_deltas(bad_host)["ok"])
        conflict_peak = [dict(r) for r in records]
        conflict_peak[0] = dict(
            conflict_peak[0],
            dedicated_peak_mib=conflict_peak[0]["sample"]["peak"] + 1.0)
        conflict_result = g.recompute_peak_deltas(conflict_peak)
        self.assertFalse(conflict_result["ok"])
        self.assertTrue(any("peak_conflict" in e
                            for e in conflict_result["errors"]))
        with self.assertRaises(ValueError):
            g._get_record_peak(conflict_peak[0])
        conflict_host = [dict(r) for r in records]
        conflict_host[0] = dict(
            conflict_host[0],
            device_local_peak_bytes=11 * 1024 * 1024)
        host_result = g.recompute_peak_deltas(conflict_host)
        self.assertFalse(host_result["ok"])
        self.assertTrue(any("local_peak_conflict" in e
                            for e in host_result["errors"]))
        with self.assertRaises(ValueError):
            g._get_record_host_peaks(conflict_host[0])
        local_gt_total = [dict(r) for r in records]
        local_gt_total[0] = dict(local_gt_total[0], stats={
            "device_local_peak_bytes": 50 * 1024 * 1024,
            "device_memory_peak_bytes": 40 * 1024 * 1024})
        gt_result = g.recompute_peak_deltas(local_gt_total)
        self.assertFalse(gt_result["ok"])
        self.assertTrue(any("local_exceeds_total" in e
                            for e in gt_result["errors"]))
        with self.assertRaises(ValueError):
            g._get_record_host_peaks(local_gt_total[0])
        bad_host_zero = [dict(r) for r in records]
        bad_host_zero[0] = dict(bad_host_zero[0], stats={
            "device_local_peak_bytes": 0,
            "device_memory_peak_bytes": 10 * 1024 * 1024})
        zero_result = g.recompute_peak_deltas(bad_host_zero)
        self.assertFalse(zero_result["ok"])
        self.assertTrue(any("local_peak_invalid" in e
                            for e in zero_result["errors"]))

    def test_recompute_fence_drain_cost(self):
        records = _fence_records(1023, 1024)
        result = g.recompute_fence_drain_cost(records)
        self.assertTrue(result["ok"], result["errors"])
        self.assertEqual(result["records_per_tier"], 8)
        key = "1023x1024:P128:reverse"
        self.assertTrue(result["by_key"][key]["valid"])
        self.assertEqual(result["by_key"][key]["fence_drain_total_ms"], 12.0)
        self.assertAlmostEqual(
            result["by_key"][key]["total_elapsed_ms"], 25.0, places=9)
        self.assertEqual(result["by_key"][key]["g_to_drained_minus_submit_ms"],
                         9.0)
        totals = result["tier_totals_ms"]["1023x1024"]
        self.assertEqual(totals["count"], 8)
        self.assertEqual(totals["g_to_drained_ms"], 12.0 + 7 * 10.0)
        self.assertEqual(g._record_timing(records[0]),
                         (2.0, 10.0, 20.0, None))
        rev_timing = g._record_timing(records[6])
        self.assertAlmostEqual(rev_timing[0], 3.0, places=9)
        self.assertAlmostEqual(rev_timing[1], 12.0, places=9)
        self.assertAlmostEqual(rev_timing[2], 25.0, places=9)
        self.assertIsNone(rev_timing[3])
        conflict_wall = [dict(r) for r in records]
        conflict_wall[0] = dict(conflict_wall[0], wallMs=12.0)
        wall_result = g.recompute_fence_drain_cost(conflict_wall)
        self.assertFalse(wall_result["ok"])
        self.assertTrue(any("g_to_drained_conflict" in e
                            for e in wall_result["errors"]))
        with self.assertRaises(ValueError):
            g._record_timing(conflict_wall[0])
        conflict_total = [dict(r) for r in records]
        conflict_total[0] = dict(
            conflict_total[0],
            sample={**conflict_total[0].get("sample", {}),
                    "elapsedSec": 0.025})
        total_result = g.recompute_fence_drain_cost(conflict_total)
        self.assertFalse(total_result["ok"])
        self.assertTrue(any("total_conflict" in e
                            for e in total_result["errors"]))
        with self.assertRaises(ValueError):
            g._record_timing(conflict_total[0])
        conflict_submit = [dict(r) for r in records]
        conflict_submit[0] = dict(conflict_submit[0], submitMs=3.0)
        submit_result = g.recompute_fence_drain_cost(conflict_submit)
        self.assertFalse(submit_result["ok"])
        self.assertTrue(any("submit_conflict" in e
                            for e in submit_result["errors"]))
        conflict_drained = [dict(r) for r in records]
        conflict_drained[2] = dict(
            conflict_drained[2], exit_after_drained_ms=2.0)
        drained_result = g.recompute_fence_drain_cost(conflict_drained)
        self.assertFalse(drained_result["ok"])
        self.assertTrue(any("drained_to_exit_conflict" in e
                            for e in drained_result["errors"]))
        for bad_field, bad_value in (
                ("submit_to_fence_ms", 0.0),
                ("g_to_drained_ms", float("nan")),
                ("total_elapsed_ms", -1.0)):
            bad_timing = [dict(r) for r in records]
            bad_timing[0] = dict(bad_timing[0],
                                 **{bad_field: bad_value})
            self.assertFalse(
                g.recompute_fence_drain_cost(bad_timing)["ok"],
                (bad_field, bad_value))
        bad_order = [dict(r) for r in records]
        bad_order[0] = dict(bad_order[0], submit_to_fence_ms=12.0,
                            g_to_drained_ms=10.0, total_elapsed_ms=20.0)
        self.assertFalse(g.recompute_fence_drain_cost(bad_order)["ok"])
        bad_exit = [dict(r) for r in records]
        bad_exit[0] = dict(bad_exit[0], drained_to_exit_ms=float("inf"))
        self.assertFalse(g.recompute_fence_drain_cost(bad_exit)["ok"])
        bad_over = [dict(r) for r in records]
        bad_over[0] = dict(bad_over[0], drained_to_exit_ms=11.0)
        over_result = g.recompute_fence_drain_cost(bad_over)
        self.assertFalse(over_result["ok"])
        self.assertTrue(any("drained_to_exit_exceeds_total" in e
                            for e in over_result["errors"]))
        self.assertFalse(over_result["by_key"]
                         ["1023x1024:S128:forward"]["valid"])
        self.assertTrue(over_result["by_key"]
                        ["1023x1024:S128:forward"]
                        ["drained_to_exit_exceeds_total"])
        ok_exit = [dict(r) for r in records]
        ok_exit[0] = dict(ok_exit[0], drained_to_exit_ms=10.0)
        ok_result = g.recompute_fence_drain_cost(ok_exit)
        self.assertTrue(ok_result["ok"], ok_result["errors"])
        self.assertEqual(ok_result["by_key"]
                         ["1023x1024:S128:forward"]
                         ["fence_drain_exit_total_ms"], 20.0)
        self.assertFalse(g.recompute_fence_drain_cost(records[:-1])["ok"])
        self.assertFalse(g.recompute_fence_drain_cost([])["ok"])

    def test_recompute_memory_card_and_summary(self):
        records = _card_records(1023, 1024) + _card_records(1024, 1031)
        mem = g.recompute_memory_samples(records)
        self.assertTrue(mem["ok"], mem["errors"])
        self.assertEqual(mem["records_per_tier"], 8)
        self.assertEqual(mem["minimum_full_card_headroom_mib"], 5997.0)
        first = mem["by_key"]["1023x1024:P128:forward"]
        self.assertEqual(first["dedicated_peak_mib"], 102.0)
        self.assertEqual(first["shared_mib"], 34.0)
        self.assertEqual(first["full_card_headroom_mib"], 5998.0)
        self.assertEqual(first["full_card_free_mib"], 5998.0)
        self.assertEqual(
            first["shared_plus_dedicated_upper_bound_mib"], 136.0)
        self.assertNotIn("shared_plus_dedicated_mib", first)
        self.assertIn("upper bound",
                      first["shared_plus_dedicated_upper_bound_note"])
        self.assertIn(
            "shared_plus_dedicated_upper_bound_mib",
            mem["field_meanings"])
        self.assertEqual(mem["tier_summary"]["1023x1024"]
                         ["min_full_card_headroom_mib"], 5997.0)
        self.assertEqual(mem["qualification_role"],
                         "recompute_by_key_only_no_promotion")
        card = g.recompute_card_headroom(records)
        self.assertTrue(card["ok"], card["errors"])
        self.assertTrue(card["heap_snapshot_ok"])
        self.assertEqual(card["minimum_full_card_headroom_mib"], 5997.0)
        cfirst = card["by_key"]["1023x1024:P128:forward"]
        self.assertEqual(cfirst["full_card_headroom_mib"], 5998.0)
        self.assertEqual(cfirst["full_card_free_mib"], 5998.0)
        self.assertEqual(
            cfirst["shared_plus_dedicated_upper_bound_mib"], 136.0)
        self.assertNotIn("shared_plus_dedicated_mib", cfirst)
        self.assertEqual(cfirst["heap_budget_bytes"], float(7 * 1024 ** 3))
        self.assertEqual(cfirst["snapshot_budget_minus_usage_bytes"],
                         7 * 1024 ** 3 - 64 * 1024 ** 2)
        for forbidden in (
                "fits_card_size", "fits_budget",
                "budget_minus_dedicated_peak_bytes",
                "size_minus_dedicated_peak_bytes",
                "minimum_budget_headroom_bytes",
                "minimum_card_size_headroom_bytes"):
            self.assertNotIn(forbidden, cfirst)
        self.assertIn("sample.free",
                      cfirst["full_card_headroom_definition"])
        self.assertEqual(cfirst["spill_or_occupancy_inference"], "none")
        missing_heaps = [dict(r) for r in records]
        missing_heaps[0] = dict(missing_heaps[0], stats={
            "heap_usage_is_peak": False, "heaps": [],
            "device_local_peak_bytes": 100 * 1024 * 1024,
            "device_memory_peak_bytes": 101 * 1024 * 1024})
        mres = g.recompute_card_headroom(missing_heaps)
        self.assertTrue(mres["ok"], mres["errors"])
        self.assertFalse(mres["heap_snapshot_ok"])
        self.assertFalse(mres["by_key"]
                         ["1023x1024:S128:forward"]
                         ["heap_snapshot_available"])
        big_peak = [dict(r) for r in records]
        big_peak[0] = dict(big_peak[0], sample={
            **big_peak[0]["sample"], "peak": 9000.0})
        big_result = g.recompute_card_headroom(big_peak)
        self.assertTrue(big_result["ok"], big_result["errors"])
        self.assertEqual(big_result["by_key"]
                         ["1023x1024:S128:forward"]
                         ["full_card_headroom_mib"], 6000.0)
        for res_fn in (g.recompute_memory_samples,
                       g.recompute_card_headroom):
            self.assertFalse(res_fn([])["ok"])
            self.assertFalse(res_fn(records[:-1])["ok"])
            self.assertFalse(res_fn(records + [records[0]])["ok"])
            wrong = [dict(r) for r in records]
            wrong[0]["height"] = 1022
            self.assertFalse(res_fn(wrong)["ok"])
            bad = [dict(r) for r in records]
            sample = dict(bad[0]["sample"])
            sample["free"] = float("nan")
            bad[0] = dict(bad[0], sample=sample)
            self.assertFalse(res_fn(bad)["ok"])
            missing = [dict(r) for r in records]
            sample = dict(missing[0]["sample"])
            sample.pop("shared")
            missing[0] = dict(missing[0], sample=sample)
            self.assertFalse(res_fn(missing)["ok"])
            conflict = [dict(r) for r in records]
            conflict[0] = dict(
                conflict[0],
                dedicated_peak_mib=conflict[0]["sample"]["peak"] + 1.0)
            conflict_res = res_fn(conflict)
            self.assertFalse(conflict_res["ok"])
            self.assertTrue(any("peak_conflict" in e
                                for e in conflict_res["errors"]))
        summary = g.recompute_tier_summary(records)
        self.assertTrue(summary["ok"], summary["errors"])
        self.assertEqual(summary["tier_ids"], ["1023x1024", "1024x1031"])
        self.assertEqual(summary["promotion_role"], "none")
        self.assertEqual(summary["qualification_role"],
                         "recompute_by_key_only_no_promotion")
        self.assertTrue(summary["no_spill_or_bandwidth_claim"])
        tier = summary["by_tier"]["1023x1024"]
        self.assertEqual(tier["record_count"], 8)
        self.assertEqual(tier["full_run"]["record_count"], 8)
        self.assertEqual(tier["full_run"]["total_elapsed_ms_sum"], 160.0)
        self.assertEqual(tier["full_run"]["g_to_drained_ms_sum"], 80.0)
        self.assertEqual(tier["full_run"]["wall_ms_sum"], 80.0)
        self.assertAlmostEqual(
            tier["full_run"]["sample_elapsed_sec_sum"], 0.16, places=9)
        self.assertEqual(tier["peak"]["max_dedicated_peak_mib"], 103.0)
        self.assertEqual(tier["peak"]["max_shared_mib"], 35.0)
        self.assertEqual(
            tier["peak"]["max_shared_plus_dedicated_upper_bound_mib"],
            138.0)
        self.assertIn("upper bound",
                      tier["peak"]["shared_plus_dedicated_upper_bound_note"])
        self.assertEqual(tier["headroom"]["min_full_card_headroom_mib"],
                         5997.0)
        self.assertTrue(tier["heap_snapshot"]["heap_snapshot_ok"])
        overall = summary["overall"]
        self.assertEqual(overall["tier_count"], 2)
        self.assertEqual(overall["record_count"], 16)
        self.assertEqual(overall["full_run"]["total_elapsed_ms_sum"], 320.0)
        self.assertEqual(overall["full_run"]["wall_ms_sum"], 160.0)
        self.assertAlmostEqual(
            overall["full_run"]["sample_elapsed_sec_sum"], 0.32, places=9)
        self.assertEqual(overall["peak"]["max_device_local_peak_bytes"],
                         103 * 1024 * 1024)
        self.assertEqual(overall["peak"]["max_device_memory_peak_bytes"],
                         104 * 1024 * 1024)
        self.assertEqual(
            overall["peak"]["max_shared_plus_dedicated_upper_bound_mib"],
            138.0)
        self.assertIn(
            "upper bound",
            overall["peak"]["shared_plus_dedicated_upper_bound_note"])
        self.assertEqual(overall["headroom"]["min_full_card_headroom_mib"],
                         5997.0)
        self.assertFalse(g.recompute_tier_summary(records[:-1])["ok"])
        self.assertFalse(g.recompute_tier_summary([])["ok"])

    def test_highres_budget_prototype(self):
        limits = budget.original_limits_payload()
        self.assertEqual(limits["original_limits"]["max_dim"], 4096)
        self.assertEqual(limits["original_limits"]["max_pixels"], 4194304)
        self.assertEqual(limits["original_limits"]["max_fused_rows"], 167)
        self.assertEqual(
            limits["original_limits"]["max_compute_shared_memory_bytes"],
            49152)
        self.assertTrue(limits["no_spill_or_bandwidth_claim"])
        self.assertTrue(limits["host_guard"]["single_axis_only"])
        self.assertFalse(limits["host_guard"]["width_height_independent"])
        protections_text = " ".join(limits["protections"])
        self.assertNotIn("all explicit", protections_text)
        self.assertIn("staging/geometry offsets", protections_text)
        self.assertIn("chunk/tile plans are offline_planning_only",
                      protections_text)
        small = budget.full_frame_budget(1031, 1024)
        self.assertTrue(small["ok"], small["errors"])
        self.assertTrue(small["host_guard_allowed"])
        self.assertFalse(small["offline_planning_only"])
        mixed = budget.full_frame_budget(1023, 1023)
        self.assertFalse(mixed["host_guard_allowed"])
        self.assertTrue(mixed["offline_planning_only"])
        high = budget.full_frame_budget(2048, 2048)
        self.assertTrue(high["ok"], high["errors"])
        self.assertFalse(high["host_guard_allowed"])
        self.assertTrue(high["offline_planning_only"])
        self.assertLessEqual(high["max_total_requested_bytes"],
                             256 * 1024 * 1024)
        self.assertLessEqual(high["max_single_allocation_bytes"],
                             256 * 1024 * 1024)
        rect = budget.full_frame_budget(4096, 1024)
        self.assertTrue(rect["ok"], rect["errors"])
        self.assertFalse(rect["host_guard_allowed"])
        self.assertLessEqual(rect["max_total_requested_bytes"],
                             256 * 1024 * 1024)
        self.assertFalse(budget.full_frame_budget(4096, 4096)["ok"])
        self.assertIn("pixels_exceed_max_pixels_4194304",
                      budget.full_frame_budget(4096, 4096)["errors"])
        self.assertFalse(budget.full_frame_budget(8192, 512)["ok"])
        self.assertIn("dimension_exceeds_max_dim_4096",
                      budget.full_frame_budget(8192, 512)["errors"])
        self.assertFalse(budget.full_frame_budget(0, 1024)["ok"])
        for bad_arms in ([], ["P167", "P167"], ["P167", "BAD"],
                         "P167", [None]):
            bad_res = budget.full_frame_budget(2048, 2048, arms=bad_arms)
            self.assertFalse(bad_res["ok"], bad_arms)
            self.assertTrue(bad_res["errors"], bad_arms)
        plan = budget.chunked_budget(
            4096, 1024, arm="P167", tile_width=4096, tile_height=128,
            target_bytes=64 * 1024 * 1024)
        self.assertTrue(plan["ok"], plan["errors"])
        self.assertTrue(plan["within_target"])
        self.assertTrue(plan["within_original_limits"])
        self.assertTrue(plan["protections"]["alignment_ok"])
        self.assertFalse(plan["host_guard_allowed"])
        self.assertTrue(plan["offline_planning_only"])
        self.assertLessEqual(plan["total_requested_bytes"],
                             64 * 1024 * 1024)
        self.assertLessEqual(plan["max_single_allocation_bytes"],
                             64 * 1024 * 1024)
        self.assertGreater(plan["tile_count"], 1)
        self.assertTrue(all(e["requested_bytes"] % 16 == 0
                            for e in plan["entries"]))
        self.assertEqual(plan["spill_or_occupancy_inference"], "none")
        self.assertTrue(plan["no_spill_or_bandwidth_claim"])
        for forbidden in ("fits_card_size", "fits_budget",
                          "budget_minus_dedicated_peak_bytes",
                          "size_minus_dedicated_peak_bytes"):
            self.assertNotIn(forbidden, plan)
        opt = budget.optimize_chunked_budget(
            2048, 2048, arm="P167", target_bytes=64 * 1024 * 1024)
        self.assertTrue(opt["ok"], opt["errors"])
        self.assertGreater(opt["optimization"]["feasible_candidates"], 0)
        self.assertLessEqual(opt["total_requested_bytes"],
                             64 * 1024 * 1024)
        self.assertLessEqual(opt["max_single_allocation_bytes"],
                             64 * 1024 * 1024)
        self.assertGreater(
            opt["optimization"]["full_frame_total_requested_bytes"],
            opt["total_requested_bytes"])
        opt_rect = budget.optimize_chunked_budget(
            4096, 1024, arm="P167", target_bytes=64 * 1024 * 1024)
        self.assertTrue(opt_rect["ok"], opt_rect["errors"])
        nofit = budget.optimize_chunked_budget(
            2048, 2048, arm="P167", target_bytes=1024)
        self.assertFalse(nofit["ok"])
        self.assertIn("no_feasible_tile_plan_within_target",
                      nofit["errors"])
        self.assertFalse(budget.chunked_budget(4096, 4096)["ok"])
        self.assertFalse(budget.chunked_budget(
            2048, 2048, tile_width=0)["ok"])
        self.assertFalse(budget.chunked_budget(
            2048, 2048, strip_rows=168)["ok"])
        for bad_kwargs in (
                {"tile_height": "bad"}, {"tile_height": 64.5},
                {"tile_height": True}, {"tile_height": 0},
                {"tile_height": 4097}, {"tile_width": "bad"},
                {"strip_rows": "bad"}, {"target_bytes": 0},
                {"target_bytes": -1}, {"target_bytes": True},
                {"target_bytes": 256 * 1024 * 1024 + 1}):
            bad_res = budget.chunked_budget(1024, 1024, **bad_kwargs)
            self.assertFalse(bad_res["ok"], bad_kwargs)
            self.assertTrue(bad_res["errors"], bad_kwargs)
            self.assertTrue(bad_res["offline_planning_only"], bad_kwargs)
        self.assertFalse(
            budget.optimize_chunked_budget(1024, 1024, arm="BAD")["ok"])
        self.assertFalse(
            budget.optimize_chunked_budget(1024, 1024, arm="")["ok"])
        for bad_target in (0, -1, True, "x", 256 * 1024 * 1024 + 1):
            self.assertFalse(
                budget.optimize_chunked_budget(
                    1024, 1024, target_bytes=bad_target)["ok"], bad_target)
            self.assertFalse(
                budget.highres_matrix(target_bytes=bad_target)["ok"],
                bad_target)
            self.assertEqual(
                budget.highres_matrix(target_bytes=bad_target)["entries"],
                [])
        h128 = budget.chunked_budget(
            1024, 1024, arm="H128", tile_width=1024, tile_height=64,
            target_bytes=64 * 1024 * 1024)
        self.assertTrue(h128["ok"], h128["errors"])
        self.assertTrue(h128["host_guard_allowed"])
        self.assertTrue(h128["offline_planning_only"])
        self.assertEqual(h128["compiled_arm_strip_rows"], 128)
        self.assertEqual(h128["compiled_shared_bytes"], 32768)
        self.assertEqual(h128["shared_bytes"], 32768)
        self.assertEqual(h128["hypothetical_tiled_strip_rows"], 64)
        self.assertEqual(h128["hypothetical_tiled_shared_bytes"], 16384)
        self.assertIn("separate", h128["shared_bytes_note"])
        self.assertTrue(h128["protections"]["shared_ok"])
        h_opt = budget.optimize_chunked_budget(
            1024, 1024, arm="H128", target_bytes=64 * 1024 * 1024)
        self.assertTrue(h_opt["ok"], h_opt["errors"])
        self.assertTrue(h_opt["host_guard_allowed"])
        self.assertTrue(h_opt["offline_planning_only"])
        matrix = budget.highres_matrix(target_bytes=64 * 1024 * 1024)
        self.assertTrue(matrix["ok"])
        statuses = {(e["width"], e["height"]): e["status"]
                    for e in matrix["entries"]}
        self.assertEqual(statuses[(2048, 2048)], "planned")
        self.assertEqual(statuses[(4096, 4096)],
                         "rejected_by_original_guards")
        self.assertEqual(statuses[(8192, 512)],
                         "rejected_by_original_guards")
        self.assertTrue(matrix["no_spill_or_bandwidth_claim"])
        for entry in matrix["entries"]:
            self.assertTrue(entry["no_spill_or_bandwidth_claim"])
            self.assertTrue(entry["offline_planning_only"])
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(budget.main(["limits"]), 0)
            self.assertEqual(budget.main(["full", "--width", "1024",
                                          "--height", "1024"]), 0)
            self.assertEqual(budget.main(["plan", "--width", "4096",
                                          "--height", "1024",
                                          "--tile-width", "4096",
                                          "--tile-height", "128"]), 0)

    def test_original_limits_protections_and_ref_reuse(self):
        for name in ("iir17_gpu.py", "iir17_budget.py"):
            source = (_HERE / name).read_text(encoding="utf-8")
            self.assertNotIn("import subprocess", source)
            self.assertNotIn("import socket", source)
            self.assertNotIn("urllib.request", source)
        self.assertEqual(g.HIGHRES_LIMITS, budget.ORIGINAL_LIMITS)
        self.assertEqual(g.HOST_LIMITS["max_dim"], 4096)
        self.assertEqual(g.HOST_LIMITS["max_pixels"], 4194304)
        self.assertEqual(g.HOST_LIMITS["max_input_file_bytes"],
                         128 * 1024 * 1024)
        self.assertEqual(g.HOST_LIMITS["max_allocation_bytes"],
                         256 * 1024 * 1024)
        self.assertEqual(g.HOST_LIMITS["max_total_requested_bytes"],
                         256 * 1024 * 1024)
        self.assertEqual(g.HOST_LIMITS["max_fused_rows"], 167)
        self.assertEqual(g.HOST_LIMITS["max_compute_shared_memory_bytes"],
                         49152)
        self.assertEqual(g.HIGHRES_LIMITS["alignment_bytes"], 16)
        for w, h in g.PREREGISTERED_TIERS:
            self.assertIn(w, g.AXIS_VALUES)
            self.assertIn(h, g.AXIS_VALUES)
            arm = g.arm_definition("P167", w, h)
            self.assertEqual(arm["width"], w)
            self.assertEqual(arm["height"], h)
            self.assertTrue(arm["limits"]["limits_ok"])
            self.assertLessEqual(arm["required_shared_bytes"], 49152)
        self.assertEqual(g.interface_payload()["tree"], "dd3fbab")


if __name__ == "__main__":
    unittest.main()
