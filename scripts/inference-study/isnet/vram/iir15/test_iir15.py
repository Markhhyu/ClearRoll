"""Pure offline tests for the DIR-15 offline tool and analysis helpers.

No subprocess, compiler, GPU, network or experiment gate is used here.  The
coordinator runs these tests under experiment_gate.py from the vram directory
(for example `python -B -m unittest iir15.test_iir15`).  `_fake_stats` is kept
as a review helper for independent checks of the host stats contract.
"""

import hashlib
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import iir15_gpu as g  # noqa: E402
import iir11  # noqa: E402
import iir12  # noqa: E402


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
    """Review helper: build a DIR-12-model-valid host stats object."""
    width = arm["width"]
    height = arm["height"]
    allocs, peak, peak_local = _fake_allocations(
        arm["mode"], width, height, arm["strip_rows"])
    geom = arm["geometry"]
    return {
        "result": "ok",
        "mode": arm["mode"],
        "input_file": "input.bin",
        "output_file": "output.bin",
        "width": width,
        "height": height,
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
        "heap_usage_snapshot_note": "fake",
        "memory_budget_extension_enabled": True,
        "heaps": [{"heap_index": 0, "size_bytes": 1 << 34,
                   "device_local": True, "heap_usage_bytes": 0,
                   "heap_budget_bytes": 1 << 34}],
        "timing": {"boundary": iir12.TIMING_BOUNDARY, "elapsed_ms": 12.5},
    }


def _peak_records(width=512):
    peaks = {"S128": 10.0, "P128": 40.0, "H128": 11.0,
             "P167": 45.0, "H96": 9.0, "P96": 8.0}
    records = []
    for order in ("forward", "reverse"):
        for arm, peak in peaks.items():
            records.append({
                "width": width, "arm": arm, "order": order,
                "sample": {"peak": peak},
                "stats": {
                    "device_local_peak_bytes": int(peak * 1024 * 1024),
                    "device_memory_peak_bytes": int(
                        (peak + 1.0) * 1024 * 1024),
                },
            })
    return records


def _fence_records(width=512):
    records = []
    for order in ("forward", "reverse"):
        for arm in g.ORDER_FORWARD:
            if arm == "P128" and order == "reverse":
                records.append({
                    "width": width, "arm": arm, "order": order,
                    "stats": {"timing": {"elapsed_ms": 3.0}},
                    "wallMs": 12.0,
                    "sample": {"elapsedSec": 0.025},
                })
            else:
                rec = {
                    "width": width, "arm": arm, "order": order,
                    "submit_to_fence_ms": 2.0,
                    "g_to_drained_ms": 10.0,
                    "total_elapsed_ms": 20.0,
                }
                if arm == "P128" and order == "forward":
                    rec["drained_to_exit_ms"] = 1.0
                records.append(rec)
    return records


class TestIir15(unittest.TestCase):
    def test_interface_json_matches_payload(self):
        path = _HERE / "interface.json"
        static = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(static, g.interface_payload())
        self.assertEqual(static["schema"], g.INTERFACE_SCHEMA)
        self.assertEqual(static["tree"], "cc83e07")
        self.assertEqual(set(static["cli"]), {"prepare", "interface"})
        self.assertEqual(static["sizes"], [512, 1024, 2048])
        self.assertEqual(static["order_forward"],
                         ["S128", "P128", "H128", "P167", "H96", "P96"])
        self.assertEqual(static["order_reverse"],
                         ["P96", "H96", "P167", "H128", "P128", "S128"])
        self.assertEqual(static["arms"], [
            {"name": "S128", "mode": "stream", "strip_rows": 128,
             "storage": "none"},
            {"name": "P128", "mode": "fused", "strip_rows": 128,
             "storage": "private"},
            {"name": "H128", "mode": "fused", "strip_rows": 128,
             "storage": "shared"},
            {"name": "P167", "mode": "fused", "strip_rows": 167,
             "storage": "private"},
            {"name": "H96", "mode": "fused", "strip_rows": 96,
             "storage": "shared"},
            {"name": "P96", "mode": "fused", "strip_rows": 96,
             "storage": "private"}])
        self.assertEqual(static["review_helper"],
                         "iir15/test_iir15._fake_stats")
        self.assertIn("-static", static["build_commands"])
        self.assertIn("-ffp-contract=off", static["build_commands"])
        self.assertIn("generation_commands", static)
        self.assertEqual(static["reused_qualification"]["tree"], "98a1dab")
        self.assertEqual(static["host_source"], "host/iir15_vulkan.cpp")
        self.assertEqual(static["host_origin"], "iir12/iir12_vulkan.cpp")
        self.assertEqual(static["reused_host"]["origin"],
                         "iir12/iir12_vulkan.cpp")
        self.assertEqual(static["reused_host"]["derived_by"],
                         "strict anchor replacement in prepare")
        self.assertEqual(static["host_limits"]["max_compute_shared_memory_bytes"],
                         49152)
        self.assertEqual(static["host_limits"]["max_pixels"], 4194304)
        self.assertEqual(static["host_limits"]["max_allocation_bytes"],
                         256 * 1024 * 1024)
        self.assertEqual(static["analysis_contract"]["records_per_size"], 12)
        self.assertEqual(static["analysis_contract"]["workgroup_size"], 64)
        self.assertEqual(static["analysis_contract"]["cpp_ref_subcommands"],
                         ["gen", "ref"])

    def test_no_subprocess_or_execution_entry(self):
        self.assertFalse(hasattr(g, "subprocess"))
        self.assertFalse((_HERE / "iir15_vulkan.cpp").exists())
        for name in ("run", "build", "assemble", "verify_evidence",
                     "_run_host_arm", "_load_caps"):
            self.assertFalse(hasattr(g, name), name)

    def test_cpp_ref_keeps_only_gen_and_ref(self):
        source = (_HERE / "iir15_ref.cpp").read_text(encoding="utf-8")
        self.assertIn("int cmd_gen(", source)
        self.assertIn("int cmd_ref(", source)
        self.assertNotIn("cmd_compare", source)
        self.assertNotIn("iir15_ref compare", source)
        self.assertIn("iir15_ref ref --input", source)

    def test_derive_host_source_strict_anchors(self):
        origin = (_HERE.parent / "iir12" / "iir12_vulkan.cpp").read_text(
            encoding="utf-8")
        derived = g.derive_host_source(origin)
        self.assertEqual(
            derived.count("constexpr uint64_t kMaxPixels = 4194304ULL;"), 1)
        self.assertNotIn("1000000ULL", derived)
        self.assertEqual(
            derived.count("DIR-15 only supports 512/1024/2048 squares"), 1)
        self.assertEqual(len(derived.splitlines()),
                         len(origin.splitlines()) + 4)
        self.assertIn("if (in.width != in.height ||", derived)
        self.assertIn("constexpr uint32_t kWorkgroupSize = 64u;", derived)
        with self.assertRaises(ValueError):
            g.derive_host_source(origin.replace(
                "kMaxPixels = 1000000ULL", "kMaxPixels = 1000001ULL"))
        with self.assertRaises(ValueError):
            g.derive_host_source(origin.replace(
                "dimensions out of range", "dimensions changed"))

    def test_wire_header_matches_tiny_python_wire(self):
        header = g.wire_header_bytes()
        self.assertEqual(len(header), 136)
        tiny = iir12.encode_input(iir12.input_arrays(
            width=1, height=1, strip_rows=1))
        self.assertEqual(header[:12], tiny[:12])   # magic + version
        self.assertEqual(header[24:136], tiny[24:136])  # flags/weights/coeffs
        meta = g.wire_header_metadata()
        self.assertEqual(meta["magic"], "IIR10IN1")
        self.assertEqual(meta["version"], 1)
        self.assertEqual(meta["flags"], 15)
        self.assertTrue(meta["fused_fma"])
        self.assertEqual(meta["active_effective"], [True, True, True])
        self.assertEqual(meta["weights"], [0.25, 0.5, 0.75])
        self.assertEqual(len(meta["coefficients"]), 24)
        self.assertEqual(meta["header_bytes"], 136)
        self.assertEqual(meta["sha256"], hashlib.sha256(header).hexdigest())

    def test_geometry_schedule_allocation_models(self):
        expected = {
            512: {"lines": 1536, "wg": 24, "launch": 1536, "idle": 0,
                  "B128": (4, 128), "B167": (4, 11), "B96": (6, 32),
                  "S_cmd": 20, "F128_cmd": 16, "F167_cmd": 16, "F96_cmd": 24},
            1024: {"lines": 3072, "wg": 48, "launch": 3072, "idle": 0,
                   "B128": (8, 128), "B167": (7, 22), "B96": (11, 64),
                   "S_cmd": 40, "F128_cmd": 32, "F167_cmd": 28, "F96_cmd": 44},
            2048: {"lines": 6144, "wg": 96, "launch": 6144, "idle": 0,
                   "B128": (16, 128), "B167": (13, 44), "B96": (22, 32),
                   "S_cmd": 80, "F128_cmd": 64, "F167_cmd": 52, "F96_cmd": 88},
        }
        for width, exp in expected.items():
            arms = {a["name"]: a for a in g.arm_definitions(width, width)}
            for name, arm in arms.items():
                self.assertEqual(arm["width"], width)
                self.assertEqual(arm["height"], width)
                self.assertEqual(arm["geometry"]["lines"], exp["lines"])
                self.assertEqual(arm["workgroups_per_b23"], exp["wg"])
                self.assertEqual(arm["workgroup_size"], 64)
                self.assertEqual(arm["max_dispatch_groups_x"], exp["wg"])
                self.assertEqual(arm["dispatch_groups"]["max_x"], exp["wg"])
                self.assertEqual(
                    arm["dispatch_groups"]["horizontal_full"], exp["wg"])
                self.assertEqual(
                    arm["dispatch_groups"]["vertical"], exp["wg"])
                self.assertEqual(
                    arm["dispatch_groups"]["horizontal_strip_max"],
                    (3 * arm["strip_rows"] + 63) // 64)
                self.assertEqual(arm["launched_invocations_per_b23"],
                                 exp["launch"])
                self.assertEqual(arm["idle_launched_invocations_per_b23"],
                                 exp["idle"])
                self.assertEqual(arm["schedule"]["submissions"], 1)
                self.assertEqual(arm["schedule"]["barriers"],
                                 arm["schedule"]["commands"] + 3)
                self.assertTrue(arm["limits"]["limits_ok"])
                self.assertEqual(len(arm["allocation_model"]["entries"]), 9)
                self.assertEqual(arm["input_bytes"],
                                 136 + 24 * width * width)
                self.assertEqual(arm["output_bytes"], 12 * width * width)
                self.assertEqual(arm["words"], 3 * width * width)
                ets = arm["endpoints_tail_seams"]
                self.assertEqual(ets["first_row_word_count"], 3 * width)
                self.assertEqual(ets["first_column_word_count"], 3 * width)
                self.assertEqual(ets["seam_count"],
                                 arm["geometry"]["strip_count"] - 1)
                self.assertEqual(ets["seam_word_count"], 6 * width)
                self.assertEqual(ets["tail_word_count"],
                                 arm["geometry"]["last_strip_rows"] * 3 * width)
            self.assertEqual(arms["S128"]["mode"], "stream")
            self.assertEqual(arms["S128"]["schedule"]["commands"],
                             exp["S_cmd"])
            self.assertEqual(arms["P128"]["schedule"]["commands"],
                             exp["F128_cmd"])
            self.assertEqual(arms["P167"]["schedule"]["commands"],
                             exp["F167_cmd"])
            self.assertEqual(arms["H96"]["schedule"]["commands"],
                             exp["F96_cmd"])
            self.assertEqual(arms["P96"]["schedule"]["commands"],
                             exp["F96_cmd"])
            self.assertEqual(arms["H128"]["required_shared_bytes"], 32768)
            self.assertEqual(arms["H96"]["required_shared_bytes"], 24576)
            self.assertEqual(arms["P128"]["required_shared_bytes"], 0)
            for name, (strips, tail) in (
                    ("S128", exp["B128"]), ("P128", exp["B128"]),
                    ("H128", exp["B128"]), ("P167", exp["B167"]),
                    ("P96", exp["B96"]), ("H96", exp["B96"])):
                self.assertEqual(arms[name]["geometry"]["strip_count"], strips)
                self.assertEqual(arms[name]["geometry"]["last_strip_rows"], tail)
            self.assertLess(136 + 24 * 2048 * 2048,
                        g.HOST_LIMITS["max_input_file_bytes"])
        self.assertLessEqual(2048 * 2048, g.HOST_LIMITS["max_pixels"])
        p167_2048 = g.arm_definition("P167", 2048, 2048)
        self.assertEqual(
            p167_2048["allocation_model"]["total_requested_bytes"],
            257704128)
        self.assertLess(257704128, 256 * 1024 * 1024)
        for invalid in ((511, 511), (2048, 1024), (1024.0, 1024),
                        (True, True), (512, 1024), (4096, 4096)):
            with self.assertRaises(ValueError):
                g.arm_definition("P128", *invalid)
            with self.assertRaises(ValueError):
                g.size_definition(*invalid)

    def test_streaming_compare_and_sha(self):
        with tempfile.TemporaryDirectory() as td:
            a = Path(td) / "a.bin"
            b = Path(td) / "b.bin"
            data = struct.pack("<6f", 1.0, -0.0, 2.5, 3.0, 4.0, 5.0)
            a.write_bytes(data)
            b.write_bytes(data)
            r = g.streaming_compare(a, b, chunk_size=16)
            self.assertTrue(r["exact"])
            self.assertTrue(r["finite"])
            self.assertTrue(r["nonempty"])
            self.assertEqual(r["errors"], [])
            self.assertEqual(r["mismatch_words"], 0)
            self.assertEqual(r["words_compared"], 6)
            self.assertEqual(r["words_read_actual"], 6)
            self.assertEqual(r["words_read_expected"], 6)
            self.assertEqual(r["nonfinite_words_actual"], 0)
            self.assertEqual(r["nonfinite_words_expected"], 0)
            self.assertEqual(g.file_sha256(a),
                             hashlib.sha256(data).hexdigest())
            bad = bytearray(data)
            bad[8:12] = struct.pack("<I", 0x12345678)
            b.write_bytes(bytes(bad))
            r2 = g.streaming_compare(a, b, chunk_size=16)
            self.assertFalse(r2["exact"])
            self.assertEqual(r2["mismatch_words"], 1)
            self.assertEqual(r2["first_mismatch_word"], 2)
            b.write_bytes(data[:-4])
            r3 = g.streaming_compare(a, b, chunk_size=16)
            self.assertFalse(r3["exact"])
            self.assertFalse(r3["size_ok"])
            # Empty files must never pass.
            a.write_bytes(b"")
            b.write_bytes(b"")
            empty = g.streaming_compare(a, b, chunk_size=16)
            self.assertFalse(empty["exact"])
            self.assertFalse(empty["nonempty"])
            self.assertIn("empty_actual", empty["errors"])
            self.assertIn("empty_expected", empty["errors"])
            # Non-word-multiple files must never pass.
            a.write_bytes(data[:5])
            b.write_bytes(data[:5])
            partial = g.streaming_compare(a, b, chunk_size=16)
            self.assertFalse(partial["exact"])
            self.assertIn("actual_size_not_word_multiple",
                          partial["errors"])
            self.assertIn("expected_size_not_word_multiple",
                          partial["errors"])
            # Identical NaN / Inf words must never pass.
            for pattern in (0x7FC00000, 0xFF800000, 0x7F800000):
                payload = struct.pack("<2I", 0x3F800000, pattern)
                a.write_bytes(payload)
                b.write_bytes(payload)
                nonfinite = g.streaming_compare(a, b, chunk_size=16)
                self.assertFalse(nonfinite["exact"])
                self.assertFalse(nonfinite["finite"])
                self.assertEqual(nonfinite["mismatch_words"], 0)
                self.assertEqual(nonfinite["nonfinite_words_actual"], 1)
                self.assertEqual(nonfinite["nonfinite_words_expected"], 1)
                self.assertEqual(nonfinite["first_nonfinite_word_actual"], 1)
                self.assertEqual(nonfinite["first_nonfinite_word_expected"], 1)
                self.assertIn("nonfinite_words_actual", nonfinite["errors"])
                self.assertIn("nonfinite_words_expected", nonfinite["errors"])
            # Finite subnormals and signed zeros are allowed and equal.
            finite_payload = struct.pack(
                "<4I", 0x00000001, 0x80000000, 0x7F7FFFFF, 0x00000000)
            a.write_bytes(finite_payload)
            b.write_bytes(finite_payload)
            finite = g.streaming_compare(a, b, chunk_size=16)
            self.assertTrue(finite["exact"])
            self.assertTrue(finite["finite"])

    def test_endpoint_tail_seam_streaming_report(self):
        width, height, strip_rows = 5, 7, 3
        words = width * height * 3
        expected = b"\x00" * (words * 4)
        with tempfile.TemporaryDirectory() as td:
            a = Path(td) / "out.bin"
            b = Path(td) / "expected.bin"
            a.write_bytes(expected)
            b.write_bytes(expected)
            rep = g.endpoint_tail_seam_report_files(
                a, b, width, height, strip_rows)
            self.assertTrue(rep["ok"])
            self.assertTrue(rep["all_exact"])
            self.assertEqual(rep["first_row"]["word_count"], 15)
            self.assertEqual(rep["last_row"]["word_count"], 15)
            self.assertEqual(rep["first_column"]["word_count"], 21)
            self.assertEqual(rep["last_column"]["word_count"], 21)
            self.assertEqual(rep["strip_count"], 3)
            self.assertEqual(rep["tail_start_y"], 6)
            self.assertEqual(rep["tail_rows"], 1)
            self.assertEqual(rep["tail_word_count"], 15)
            self.assertEqual(len(rep["seams"]), 2)
            self.assertEqual([s["boundary_y"] for s in rep["seams"]],
                             [3, 6])
            self.assertEqual([s["word_count"] for s in rep["seams"]],
                             [30, 30])
            self.assertEqual(rep["first_row"]["output_words_u32"],
                             [0, 0, 0])
            bad = bytearray(expected)
            bad[0] ^= 1
            a.write_bytes(bytes(bad))
            rep2 = g.endpoint_tail_seam_report_files(
                a, b, width, height, strip_rows)
            self.assertFalse(rep2["all_exact"])
            self.assertEqual(rep2["first_row"]["mismatch_words"], 1)
            a.write_bytes(expected[:-4])
            rep3 = g.endpoint_tail_seam_report_files(
                a, b, width, height, strip_rows)
            self.assertFalse(rep3["ok"])
            self.assertFalse(rep3["all_exact"])

    def test_validate_arm_stats_synthetic(self):
        caps = {
            "result": "ok", "device_name": "fake-nvidia", "vendor_id": 0x10DE,
            "api_version": 4202496, "queue_family_index": 0,
            "max_compute_shared_memory_size": 49152,
            "max_workgroup_size_x": 1024,
            "max_workgroup_size_y": 1024,
            "max_workgroup_size_z": 64,
            "max_workgroup_count_x": 65535,
            "max_compute_work_group_invocations": 1024,
            "max_storage_buffer_range": 1 << 32,
        }
        for width in (512, 2048):
            for arm in g.arm_definitions(width, width):
                stats = _fake_stats(arm)
                result = g.validate_arm_stats(arm, stats, caps)
                self.assertTrue(result["ok"], (width, arm["name"],
                                               result["errors"]))
                self.assertTrue(result["barriers"]["complete"])
                self.assertEqual(result["barriers"]["count"],
                                 arm["schedule"]["barriers"])
                self.assertEqual(result["schedule"]["commands"],
                                 arm["schedule"]["commands"])
                self.assertTrue(result["fence"]["valid"])
                self.assertTrue(result["memory"]["limits_ok"])
                self.assertTrue(
                    result["memory"]["within_256mib_allocation_limit"])
                self.assertTrue(result["caps"]["checked"])
                self.assertTrue(result["caps"]["valid"])
                self.assertEqual(
                    result["caps"]["required_shared_bytes"],
                    arm["required_shared_bytes"])
                self.assertEqual(result["caps"]["workgroup_size"], 64)
                self.assertEqual(
                    result["caps"]["max_dispatch_groups_x"],
                    arm["max_dispatch_groups_x"])
                self.assertEqual(
                    result["caps"]["max_compute_shared_memory_size"], 49152)
                # No caps: skip caps checks but still validate stats.
                no_caps = g.validate_arm_stats(arm, stats, None)
                self.assertTrue(no_caps["ok"], no_caps["errors"])
                self.assertFalse(no_caps["caps"]["checked"])
                bad = dict(stats)
                bad["commands"] = stats["commands"] + 1
                self.assertFalse(g.validate_arm_stats(arm, bad, caps)["ok"])
                bad2 = dict(stats)
                bad2["barriers"] = stats["barriers"] - 1
                self.assertFalse(g.validate_arm_stats(arm, bad2, caps)["ok"])
                bad3 = dict(stats)
                bad3["vendor_id"] = 0x1002
                self.assertFalse(g.validate_arm_stats(arm, bad3, caps)["ok"])
                bad4 = dict(stats)
                bad4["device_name"] = "other"
                self.assertFalse(g.validate_arm_stats(arm, bad4, caps)["ok"])
        # Caps shared-memory limit is checked against the real required bytes.
        h128 = g.arm_definition("H128", 512, 512)
        h96 = g.arm_definition("H96", 512, 512)
        p128 = g.arm_definition("P128", 512, 512)
        self.assertFalse(g.validate_arm_stats(
            h128, _fake_stats(h128),
            dict(caps, max_compute_shared_memory_size=20000))["ok"])
        self.assertFalse(g.validate_arm_stats(
            h96, _fake_stats(h96),
            dict(caps, max_compute_shared_memory_size=24575))["ok"])
        self.assertTrue(g.validate_arm_stats(
            h128, _fake_stats(h128),
            dict(caps, max_compute_shared_memory_size=32768))["ok"])
        self.assertTrue(g.validate_arm_stats(
            p128, _fake_stats(p128),
            dict(caps, max_compute_shared_memory_size=20000))["ok"])
        # 64 invocations/group and dispatch count bounds.
        self.assertFalse(g.validate_arm_stats(
            h128, _fake_stats(h128),
            dict(caps, max_compute_work_group_invocations=32))["ok"])
        self.assertFalse(g.validate_arm_stats(
            h128, _fake_stats(h128),
            dict(caps, max_workgroup_size_x=32))["ok"])
        self.assertFalse(g.validate_arm_stats(
            h128, _fake_stats(h128),
            dict(caps, max_workgroup_count_x=23))["ok"])
        self.assertTrue(g.validate_arm_stats(
            h128, _fake_stats(h128),
            dict(caps, max_workgroup_count_x=24))["ok"])
        w2048 = g.arm_definition("H128", 2048, 2048)
        self.assertFalse(g.validate_arm_stats(
            w2048, _fake_stats(w2048),
            dict(caps, max_workgroup_count_x=95))["ok"])
        self.assertTrue(g.validate_arm_stats(
            w2048, _fake_stats(w2048),
            dict(caps, max_workgroup_count_x=96))["ok"])
        # Missing caps fields and bad caps identity fail when caps are given.
        missing = dict(caps)
        missing.pop("max_compute_shared_memory_size")
        self.assertFalse(g.validate_arm_stats(
            h128, _fake_stats(h128), missing)["ok"])
        self.assertFalse(g.validate_arm_stats(
            h128, _fake_stats(h128),
            dict(caps, vendor_id=0x1002))["ok"])
        self.assertFalse(g.validate_arm_stats(
            h128, _fake_stats(h128),
            dict(caps, result="bad"))["ok"])
        self.assertFalse(g.validate_arm_stats(
            h128, _fake_stats(h128),
            dict(caps, max_workgroup_size_y=0))["ok"])

    def test_recompute_peak_deltas(self):
        records = _peak_records(512)
        result = g.recompute_peak_deltas(records)
        self.assertTrue(result["ok"], result["errors"])
        self.assertEqual(result["records_per_size"], 12)
        self.assertEqual(result["sizes"], [512])
        by_label = {p["label"]: p for p in result["pairs"]}
        self.assertEqual(
            by_label["B128_S128_to_P128"]
            ["dedicated_peak_delta_mib_median"], 30.0)
        self.assertEqual(
            by_label["B128_P128_to_H128"]
            ["dedicated_peak_delta_mib_median"], -29.0)
        self.assertEqual(
            by_label["B96_P96_to_H96"]
            ["dedicated_peak_delta_mib_median"], 1.0)
        self.assertTrue(by_label["B128_S128_to_P128"]["same_strip_height"])
        self.assertFalse(by_label["P167_to_P128"]["same_strip_height"])
        self.assertEqual(
            by_label["B128_S128_to_P128"]
            ["device_local_peak_delta_bytes_by_order"]["forward"],
            30 * 1024 * 1024)
        # Multiple complete size tiers (12 records each) are accepted.
        multi = (_peak_records(512) + _peak_records(1024)
                 + _peak_records(2048))
        multi_result = g.recompute_peak_deltas(multi)
        self.assertTrue(multi_result["ok"], multi_result["errors"])
        self.assertEqual(multi_result["sizes"], [512, 1024, 2048])
        self.assertEqual(len(multi_result["pairs"]), 3 * len(g.PAIRS))
        # Empty / incomplete / duplicate / wrong-label / non-finite rejected.
        self.assertFalse(g.recompute_peak_deltas([])["ok"])
        bad = g.recompute_peak_deltas(records[:-1])
        self.assertFalse(bad["ok"])
        dup = g.recompute_peak_deltas(records + [records[0]])
        self.assertFalse(dup["ok"])
        partial = g.recompute_peak_deltas(records[:6])
        self.assertFalse(partial["ok"])
        mixed_partial = g.recompute_peak_deltas(
            records + [_peak_records(1024)[0]])
        self.assertFalse(mixed_partial["ok"])
        for key, value in (("arm", "P64"), ("order", "backward"),
                           ("width", 256), ("width", 512.0),
                           ("height", 1024)):
            wrong = [dict(r) for r in records]
            wrong[0][key] = value
            self.assertFalse(g.recompute_peak_deltas(wrong)["ok"],
                             (key, value))
        wrong_size_string = [dict(r) for r in records]
        wrong_size_string[0]["size"] = "1024x1024"
        self.assertFalse(g.recompute_peak_deltas(wrong_size_string)["ok"])
        for bad_value in (float("nan"), float("inf"), -1.0, True):
            wrong_peak = [dict(r) for r in records]
            wrong_peak[0] = dict(wrong_peak[0],
                                 sample={"peak": bad_value})
            self.assertFalse(g.recompute_peak_deltas(wrong_peak)["ok"],
                             bad_value)
            wrong_host = [dict(r) for r in records]
            wrong_host[0] = dict(wrong_host[0])
            wrong_host[0]["stats"] = {
                "device_local_peak_bytes": bad_value,
                "device_memory_peak_bytes": 1,
            }
            self.assertFalse(g.recompute_peak_deltas(wrong_host)["ok"],
                             bad_value)
        missing_peak = [dict(r) for r in records]
        missing_peak[0] = {k: v for k, v in missing_peak[0].items()
                           if k != "sample"}
        self.assertFalse(g.recompute_peak_deltas(missing_peak)["ok"])
        missing_host = [dict(r) for r in records]
        missing_host[0] = {k: v for k, v in missing_host[0].items()
                           if k != "stats"}
        self.assertFalse(g.recompute_peak_deltas(missing_host)["ok"])
        bad_pair = g.recompute_peak_deltas(
            records, pairs=[{"label": "bad", "a": "X", "b": "S128",
                             "strip_rows": 128, "same_strip_height": True}])
        self.assertFalse(bad_pair["ok"])

    def test_recompute_fence_drain_cost(self):
        records = _fence_records(512)
        result = g.recompute_fence_drain_cost(records)
        self.assertTrue(result["ok"], result["errors"])
        self.assertEqual(result["records_per_size"], 12)
        self.assertIn("g_to_drained_minus_submit_ms",
                      result["field_meanings"])
        self.assertIn("pre-submit",
                      result["field_meanings"]["g_to_drained_minus_submit_ms"])
        first = result["by_key"]["512:P128:forward"]
        self.assertEqual(first["g_to_drained_minus_submit_ms"], 8.0)
        self.assertNotIn("post_fence_drain_ms", first)
        self.assertIn("pre-submit",
                      first["g_to_drained_minus_submit_meaning"])
        self.assertIn("NOT pure post-fence drain",
                      first["g_to_drained_minus_submit_meaning"])
        self.assertEqual(first["fence_drain_total_ms"], 10.0)
        self.assertEqual(first["g_to_drained_total_ms"], 10.0)
        self.assertIn("pre-submit",
                      first["fence_drain_total_meaning"])
        self.assertEqual(first["outside_g_to_drained_ms"], 10.0)
        self.assertNotIn("outside_fence_drain_ms", first)
        self.assertTrue(
            first["identity_submit_plus_g_minus_submit_equals_g_to_drained"])
        self.assertNotIn(
            "identity_submit_plus_post_equals_fence_drain", first)
        self.assertEqual(first["fence_drain_share_of_total"], 0.5)
        self.assertEqual(first["fence_drain_exit_total_ms"], 11.0)
        second = result["by_key"]["512:P128:reverse"]
        self.assertEqual(second["submit_to_fence_ms"], 3.0)
        self.assertEqual(second["g_to_drained_ms"], 12.0)
        self.assertEqual(second["total_elapsed_ms"], 25.0)
        self.assertEqual(second["g_to_drained_minus_submit_ms"], 9.0)
        self.assertEqual(second["outside_g_to_drained_ms"], 13.0)
        # Two complete size tiers are accepted.
        multi = _fence_records(512) + _fence_records(1024)
        multi_result = g.recompute_fence_drain_cost(multi)
        self.assertTrue(multi_result["ok"], multi_result["errors"])
        self.assertEqual(len(multi_result["records"]), 24)
        # Empty / incomplete / duplicate / wrong-label / non-finite rejected.
        self.assertFalse(g.recompute_fence_drain_cost([])["ok"])
        self.assertFalse(g.recompute_fence_drain_cost(records[:-1])["ok"])
        self.assertFalse(
            g.recompute_fence_drain_cost(records + [records[0]])["ok"])
        self.assertFalse(g.recompute_fence_drain_cost(records[:6])["ok"])
        for key, value in (("arm", "P64"), ("order", "backward"),
                           ("width", 256), ("height", 1024)):
            wrong = [dict(r) for r in records]
            wrong[0][key] = value
            self.assertFalse(g.recompute_fence_drain_cost(wrong)["ok"],
                             (key, value))
        for field in ("submit_to_fence_ms", "g_to_drained_ms",
                      "total_elapsed_ms"):
            for bad_value in (float("nan"), float("inf"), -1.0,
                              True, None):
                wrong = [dict(r) for r in records]
                wrong[0] = dict(wrong[0])
                wrong[0][field] = bad_value
                self.assertFalse(g.recompute_fence_drain_cost(wrong)["ok"],
                                 (field, bad_value))
        # Timing order inequalities are still checked per record.
        bad = [dict(r) for r in records]
        bad[0] = dict(bad[0], submit_to_fence_ms=12.0,
                      g_to_drained_ms=10.0, total_elapsed_ms=20.0)
        bad_result = g.recompute_fence_drain_cost(bad)
        self.assertFalse(bad_result["ok"])
        self.assertTrue(any("timing_order_inequality" in e
                            for e in bad_result["errors"]))
        bad2 = [dict(r) for r in records]
        bad2[0] = dict(bad2[0], submit_to_fence_ms=1.0,
                       g_to_drained_ms=10.0, total_elapsed_ms=9.0)
        self.assertFalse(g.recompute_fence_drain_cost(bad2)["ok"])
        bad_exit = [dict(r) for r in records]
        bad_exit[0] = dict(bad_exit[0], drained_to_exit_ms=float("inf"))
        self.assertFalse(g.recompute_fence_drain_cost(bad_exit)["ok"])

    def test_prepare_build_commands_and_generation_commands(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "out"
            manifest = g.prepare(out)
            self.assertEqual(manifest["schema"], g.INTERFACE_SCHEMA)
            self.assertEqual(manifest["tree"], "cc83e07")
            self.assertEqual([s["width"] for s in manifest["sizes"]],
                             [512, 1024, 2048])
            self.assertTrue((out / "wire_header.bin").is_file())
            self.assertEqual((out / "wire_header.bin").stat().st_size, 136)
            host_source = out / "host" / "iir15_vulkan.cpp"
            self.assertTrue(host_source.is_file())
            host_text = host_source.read_text(encoding="utf-8")
            self.assertIn("kMaxPixels = 4194304ULL", host_text)
            self.assertNotIn("1000000ULL", host_text)
            self.assertIn("DIR-15 only supports 512/1024/2048 squares",
                          host_text)
            for size in manifest["sizes"]:
                self.assertEqual(len(size["arms"]), 6)
                self.assertEqual(size["order_forward"], list(g.ORDER_FORWARD))
                self.assertEqual(size["order_reverse"], list(g.ORDER_REVERSE))
                self.assertIn("generation_plan", size)
                self.assertIn("run_plan", size)
                self.assertEqual(
                    size["run_plan"]["handshake"]["ready_stdout"],
                    "DIR10_READY\n")
                self.assertEqual(
                    size["run_plan"]["handshake"]["release_stdin"], "X")
                for arm in size["arms"]:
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
            self.assertEqual(len(cmds), 3 + 3 * (2 + 5 * 4))
            flat = [" ".join(c) for c in cmds]
            host_marker = str(Path("host") / "iir15_vulkan.cpp")
            host_cmd = next(c for c in flat
                            if host_marker in c)
            ref_cmd = next(c for c in flat if "iir15_ref.cpp" in c)
            caps_cmd = next(c for c in flat if "iir14_caps.cpp" in c)
            for cmd in (host_cmd, ref_cmd, caps_cmd):
                self.assertIn("-static", cmd)
                self.assertIn("-static-libgcc", cmd)
                self.assertIn("-static-libstdc++", cmd)
            self.assertIn("-ffp-contract=off", ref_cmd)
            self.assertIn("-fno-fast-math", ref_cmd)
            gen = g.generation_commands(out / "manifest.json")
            self.assertEqual(len(gen), 3)
            self.assertEqual([int(c[c.index("--width") + 1]) for c in gen],
                             [512, 1024, 2048])
            for cmd in gen:
                self.assertIn("gen", cmd)
                self.assertIn("--strip-rows-list", cmd)
                self.assertIn("96,128,167", cmd)
                self.assertIn("--wire-header", cmd)
                self.assertIn("2026", cmd)


if __name__ == "__main__":
    unittest.main()
