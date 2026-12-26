"""Pure offline tests for the DIR-14 prepare/build_commands/offline helpers.

These tests never run a compiler, subprocess, GPU, network or experiment gate.
The coordinator runs them under experiment_gate.py from the vram directory
(for example `python -B -m unittest iir14.test_iir14`).  `_fake_stats` is kept
as a review helper for independent checks of the host stats contract.
"""

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import iir14_gpu as g  # noqa: E402
import iir12  # noqa: E402


def _fake_allocations(mode, strip_rows):
    model = iir12.allocations(mode, g.WIDTH, g.HEIGHT, strip_rows)["entries"]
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
    """Review helper: build a DIR-12-model-valid host stats object."""
    allocs, peak, peak_local = _fake_allocations(
        arm["mode"], arm["strip_rows"])
    return {
        "result": "ok",
        "mode": arm["mode"],
        "input_file": "input.bin",
        "output_file": "output.bin",
        "width": g.WIDTH,
        "height": g.HEIGHT,
        "strip_rows": arm["strip_rows"],
        "strip_count": arm["schedule"]["strip_count"],
        "lines": 111,
        "active_mask": 7,
        "fused_fma": True,
        "input_format": "IIR10IN1",
        "output_format": "raw_f32_le",
        "output_count": g.WORDS,
        "output_bytes": g.P_BYTES,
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
        "heap_usage_snapshot_note": "fake",
        "memory_budget_extension_enabled": True,
        "heaps": [{"heap_index": 0, "size_bytes": 1 << 30,
                   "device_local": True, "heap_usage_bytes": 0,
                   "heap_budget_bytes": 1 << 30}],
        "timing": {"boundary": iir12.TIMING_BOUNDARY, "elapsed_ms": 1.25},
    }


class TestIir14(unittest.TestCase):
    def test_interface_json_matches_payload(self):
        path = _HERE / "interface.json"
        static = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(static, g.interface_payload())
        self.assertEqual(static["schema"], g.INTERFACE_SCHEMA)
        self.assertEqual(static["tree"], "98a1dab")
        self.assertEqual(set(static["cli"]), {"prepare", "interface"})
        self.assertIn("build_commands", static)
        self.assertIn("-static", static["build_commands"])
        self.assertEqual(static["review_helper"],
                         "iir14/test_iir14._fake_stats")
        self.assertNotIn("evidence_schema", static)
        arms = {a["name"]: a for a in static["arms"]}
        self.assertEqual(set(arms), {
            "unfused_baseline", "fused_b128_private",
            "fused_b128_shared", "fused_b167_private",
            "fused_b64_shared", "fused_b96_shared"})
        self.assertEqual(arms["unfused_baseline"]["mode"], "stream")
        self.assertEqual(arms["unfused_baseline"]["strip_rows"], 128)
        self.assertEqual(arms["unfused_baseline"]["input_file"],
                         "input_b128.bin")
        self.assertEqual(arms["unfused_baseline"]["schedule"]["commands"], 15)
        self.assertEqual(arms["unfused_baseline"]["schedule"]["barriers"], 18)
        self.assertEqual(arms["unfused_baseline"]["schedule"]
                         ["last_strip_rows"], 85)
        self.assertEqual(arms["unfused_baseline"]["dispatches_per_strip"], 5)
        for name, commands, barriers, tail in (
                ("fused_b128_private", 12, 15, 85),
                ("fused_b128_shared", 12, 15, 85),
                ("fused_b167_private", 12, 15, 7),
                ("fused_b64_shared", 24, 27, 21),
                ("fused_b96_shared", 16, 19, 53)):
            self.assertEqual(arms[name]["mode"], "fused")
            self.assertEqual(arms[name]["dispatches_per_strip"], 4)
            self.assertEqual(arms[name]["launched_invocations_per_b23"], 128)
            self.assertEqual(arms[name]["effective_column_channels"], 111)
            self.assertEqual(arms[name]["schedule"]["commands"], commands)
            self.assertEqual(arms[name]["schedule"]["barriers"], barriers)
            self.assertEqual(arms[name]["schedule"]["last_strip_rows"], tail)
        self.assertEqual(arms["fused_b128_shared"]["required_shared_bytes"],
                         32768)
        self.assertEqual(arms["fused_b64_shared"]["required_shared_bytes"],
                         16384)
        self.assertEqual(arms["fused_b96_shared"]["required_shared_bytes"],
                         24576)

    def test_no_subprocess_or_execution_entry(self):
        self.assertFalse(hasattr(g, "subprocess"))
        for name in ("run", "build", "assemble", "verify_evidence",
                     "_run_host_arm", "_load_caps", "_check_spv_files"):
            self.assertFalse(hasattr(g, name), name)

    def test_capability_gating(self):
        def caps(max_shared):
            return {"result": "ok", "max_compute_shared_memory_size":
                    max_shared, "device_name": "fake-nvidia",
                    "vendor_id": 0x10DE, "api_version": 4202496,
                    "queue_family_index": 0}

        s0 = g.select_arms(caps(0))
        status0 = {a["name"]: a["status"] for a in s0["arms"]}
        self.assertEqual(status0["fused_b128_shared"], "skipped_capability")
        self.assertEqual(status0["fused_b64_shared"], "skipped_capability")
        self.assertEqual(status0["fused_b96_shared"], "skipped_capability")
        self.assertEqual(status0["unfused_baseline"], "planned")
        s16 = g.select_arms(caps(16384))
        st16 = {a["name"]: a["status"] for a in s16["arms"]}
        self.assertEqual(st16["fused_b64_shared"], "planned")
        self.assertEqual(st16["fused_b96_shared"], "skipped_capability")
        s24 = g.select_arms(caps(24576))
        st24 = {a["name"]: a["status"] for a in s24["arms"]}
        self.assertEqual(st24["fused_b64_shared"], "planned")
        self.assertEqual(st24["fused_b96_shared"], "planned")
        self.assertEqual(st24["fused_b128_shared"], "skipped_capability")
        s48 = g.select_arms(caps(49152))
        st48 = {a["name"]: a["status"] for a in s48["arms"]}
        self.assertTrue(all(v == "planned" for v in st48.values()))
        self.assertTrue(all(a["status"] != "skipped_optional"
                            for a in s48["arms"]))

    def test_input_roundtrip_and_small_cpu_reference(self):
        spec = {
            "width": 5, "height": 7, "channels": 3, "base_strip_rows": 3,
            "pattern": "mixed", "seed": 7,
            "sigmas": [3.2, 6.0, 10.0], "active": [True, True, True],
            "weight": [0.25, 0.5, 0.75], "fused_fma": True,
        }
        base = g._base_case(5, 7, spec)
        blob = g.encode_input_for_strip_rows(3, base)
        parsed = g.parse_input_wire(blob)
        self.assertEqual(parsed["width"], 5)
        self.assertEqual(parsed["height"], 7)
        self.assertEqual(parsed["strip_rows"], 3)
        self.assertEqual(parsed["strip_count"], 3)
        self.assertEqual(parsed["flags"], 15)
        self.assertTrue(parsed["fused_fma"])
        self.assertEqual(parsed["active_effective"], [True, True, True])
        self.assertEqual(parsed["weights"], list(base["weight"]))
        self.assertEqual(parsed["coefficients"],
                         [v for row in base["coefficients"] for v in row])
        self.assertEqual(parsed["frame"], base["frames"]["input"])
        self.assertEqual(parsed["old_acc"], base["frames"]["old_acc"])
        with self.assertRaises(ValueError):
            g.parse_input_wire(b"BADMAGIC" + blob[8:])
        with self.assertRaises(ValueError):
            g.parse_input_wire(blob[:-4])
        expected, base2 = g.cpu_reference(spec)
        self.assertEqual(len(expected), 105)
        out = iir12.run_stream_output(
            base2["frames"]["input"], 5, 7,
            tuple(spec["sigmas"]), tuple(spec["active"]),
            tuple(spec["weight"]), list(base2["frames"]["old_acc"]),
            strip_rows=3)
        self.assertTrue(iir12.compare_f32(expected, out)["exact"])
        self.assertEqual(len(iir12.pack_output(expected)), 105 * 4)

    def test_endpoint_tail_report_small_and_large_metadata(self):
        expected = b"\x00" * (5 * 7 * 3 * 4)
        report = g.endpoint_tail_report(expected, expected, 3, 5, 7, 3)
        self.assertTrue(report["all_exact"])
        self.assertEqual(report["first_row"]["word_count"], 15)
        self.assertEqual(report["last_row"]["word_count"], 15)
        self.assertEqual(report["first_column"]["word_count"], 21)
        self.assertEqual(report["last_column"]["word_count"], 21)
        self.assertEqual(report["strip_count"], 3)
        self.assertEqual(report["tail_start_y"], 6)
        self.assertEqual(report["tail_rows"], 1)
        self.assertEqual(report["tail_strip"]["word_count"], 15)
        self.assertEqual(len(report["seams"]), 2)
        self.assertEqual([s["boundary_y"] for s in report["seams"]], [3, 6])
        self.assertEqual([s["word_count"] for s in report["seams"]], [30, 30])
        bad = bytearray(expected)
        bad[0] ^= 1
        rep_bad = g.endpoint_tail_report(bytes(bad), expected, 3, 5, 7, 3)
        self.assertFalse(rep_bad["all_exact"])
        self.assertEqual(rep_bad["first_row"]["mismatch_words"], 1)
        zeros = b"\x00" * g.P_BYTES
        for b, n, tail_start, tail_rows, tail_words, seam_count in (
                (167, 3, 334, 7, 777, 2),
                (128, 3, 256, 85, 9435, 2),
                (96, 4, 288, 53, 5883, 3),
                (64, 6, 320, 21, 2331, 5)):
            rep = g.endpoint_tail_report(zeros, zeros, b)
            self.assertEqual(rep["first_row"]["word_count"], 111)
            self.assertEqual(rep["last_row"]["word_count"], 111)
            self.assertEqual(rep["first_column"]["word_count"], 1023)
            self.assertEqual(rep["last_column"]["word_count"], 1023)
            self.assertEqual(rep["strip_count"], n)
            self.assertEqual(rep["tail_start_y"], tail_start)
            self.assertEqual(rep["tail_rows"], tail_rows)
            self.assertEqual(rep["tail_strip"]["word_count"], tail_words)
            self.assertEqual(len(rep["seams"]), seam_count)
            self.assertTrue(all(s["word_count"] == 222
                                for s in rep["seams"]))
            self.assertTrue(rep["all_exact"])

    def test_validate_arm_stats_synthetic(self):
        caps = {"result": "ok", "max_compute_shared_memory_size": 49152,
                "device_name": "fake-nvidia", "vendor_id": 0x10DE,
                "api_version": 4202496, "queue_family_index": 0}
        for arm in g.arm_definitions():
            stats = _fake_stats(arm)
            result = g.validate_arm_stats(arm, stats, caps)
            self.assertTrue(result["ok"], (arm["name"], result["errors"]))
            self.assertTrue(result["barriers"]["complete"])
            self.assertEqual(result["barriers"]["count"],
                             arm["schedule"]["barriers"])
            self.assertEqual(result["barriers"]["breakdown"],
                             arm["schedule"]["barrier_breakdown"])
            self.assertTrue(result["schedule"]["valid"])
            self.assertTrue(result["fence"]["valid"])
            bad = dict(stats)
            bad["commands"] = stats["commands"] + 1
            self.assertFalse(g.validate_arm_stats(arm, bad, caps)["ok"])
            bad2 = dict(stats)
            bad2["barriers"] = stats["barriers"] - 1
            rbad2 = g.validate_arm_stats(arm, bad2, caps)
            self.assertFalse(rbad2["ok"])
            self.assertFalse(rbad2["barriers"]["complete"])
            bad3 = dict(stats)
            bad3["vendor_id"] = 0x1002
            self.assertFalse(g.validate_arm_stats(arm, bad3, caps)["ok"])

    def test_prepare_build_plan_and_commands(self):
        dummy_base = {
            "width": g.WIDTH, "height": g.HEIGHT,
            "strip_rows": g.WIRE_SOURCE_STRIP_ROWS,
            "strip_count": 3, "fused_fma": True,
            "active_effective": [True, True, True],
            "weight": [0.0, 0.0, 0.0],
            "coefficients": [[0.0] * 8 for _ in range(3)],
            "frames": {"input": [0.0] * g.WORDS,
                       "old_acc": [0.0] * g.WORDS},
        }
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "run"
            with patch.object(g, "_base_case", return_value=dummy_base), \
                    patch.object(g, "cpu_reference",
                                 return_value=([0.0] * g.WORDS,
                                               dummy_base)):
                manifest = g.prepare(out)
            self.assertEqual(manifest["schema"], g.INTERFACE_SCHEMA)
            self.assertEqual(manifest["tree"], "98a1dab")
            self.assertEqual(len(manifest["arms"]), 6)
            self.assertEqual(set(manifest["input_files"]),
                             {"167", "128", "96", "64"})
            self.assertTrue((out / "expected.bin").is_file())
            self.assertEqual(
                (out / "expected.bin").stat().st_size, g.P_BYTES)
            for arm in manifest["arms"]:
                if arm["mode"] == "fused":
                    self.assertTrue(
                        (out / arm["shader_source"]).is_file())
                    self.assertIn("IIR13_FSTRIP_ROWS",
                                  (out / arm["shader_source"]).read_text(
                                      encoding="utf-8"))
                else:
                    self.assertIsNone(arm["shader_source"])
            cmds = g.build_commands(
                out / "manifest.json", "VULKAN_INC",
                vram_root="/vram", glslang="glslang", gxx="gxx")
            self.assertEqual(len(cmds), 2 + 6 * 3 + 5)
            flat = [" ".join(c) for c in cmds]
            host_cmd = next(c for c in flat if "iir12_vulkan.cpp" in c)
            caps_cmd = next(c for c in flat if "iir14_caps.cpp" in c)
            for cmd in (host_cmd, caps_cmd):
                self.assertIn("-static", cmd)
                self.assertIn("-static-libgcc", cmd)
                self.assertIn("-static-libstdc++", cmd)
            self.assertTrue(any("iir12_vertical_fused.spv" in c
                                for c in flat))
            self.assertFalse(any("unfused_baseline/spv/iir12_vertical_fused"
                                 in c for c in flat))


if __name__ == "__main__":
    unittest.main()
