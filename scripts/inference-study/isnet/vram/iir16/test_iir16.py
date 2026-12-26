"""Pure offline tests for DIR-16 (tree 9facbd7) iir16 offline tool.

No subprocess, compiler, GPU, network or experiment gate is used here.
The coordinator runs these tests under experiment_gate.py from the vram
directory (for example `python -B -m unittest iir16.test_iir16`).
`_fake_stats` is kept as a review helper for the host stats contract.
"""

import hashlib
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest

_HERE = Path(__file__).resolve().parent
_VRAM = _HERE.parent
for _path in (_HERE, _VRAM):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import iir16_gpu as g  # noqa: E402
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


def _peak_records(width):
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


def _fence_records(width):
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


def _card_records(width):
    size = 8 * 1024 ** 3
    budget = 7 * 1024 ** 3
    usage = 64 * 1024 ** 2
    records = []
    for order in ("forward", "reverse"):
        for j, arm in enumerate(g.ORDER_FORWARD):
            peak = 100.0 + j
            records.append({
                "width": width, "arm": arm, "order": order,
                "sample": {
                    "peak": peak,
                    "shared": 32.0 + j,
                    "free": 6000.0 - j,
                    "working": 150.0 + j,
                    "preflightFree": 6010.0,
                },
                "stats": {
                    "heap_usage_is_peak": False,
                    "heaps": [
                        {"heap_index": 0, "size_bytes": size,
                         "device_local": True, "heap_usage_bytes": usage,
                         "heap_budget_bytes": budget},
                        {"heap_index": 1, "size_bytes": 16 * 1024 ** 3,
                         "device_local": False, "heap_usage_bytes": 128 * 1024 ** 2,
                         "heap_budget_bytes": 15 * 1024 ** 3},
                    ],
                },
            })
    return records


def _full_caps():
    return {
        "result": "ok", "device_name": "fake-nvidia", "vendor_id": 0x10DE,
        "api_version": 4202496, "queue_family_index": 0,
        "max_compute_shared_memory_size": 49152,
        "max_workgroup_size_x": 1024,
        "max_workgroup_size_y": 1024,
        "max_workgroup_size_z": 64,
        "max_workgroup_count_x": 2147483647,
        "max_compute_work_group_invocations": 1024,
        "max_storage_buffer_range": 4294967295,
    }


class TestIir16(unittest.TestCase):
    def test_interface_json_matches_payload(self):
        static = json.loads((_HERE / "interface.json").read_text(
            encoding="utf-8"))
        self.assertEqual(static, g.interface_payload())
        self.assertEqual(static["schema"], "iir16-interface-v1")
        self.assertEqual(static["compatible_schema"], "iir15-interface-v1")
        self.assertEqual(static["tree"], "9facbd7")
        self.assertEqual(static["tool"], "iir16/iir16_gpu.py")
        self.assertEqual(static["ref_source"], "iir15/iir15_ref.cpp")
        self.assertEqual(static["host_source"], "host/iir16_vulkan.cpp")
        self.assertEqual(static["host_origin"], "iir12/iir12_vulkan.cpp")
        self.assertEqual(static["sizes"], [1024, 2048, 1031])
        self.assertEqual(static["all_sizes"], [512, 1024, 2048, 1031])
        self.assertEqual(static["tier_order"], [1024, 2048, 1031])
        self.assertEqual(static["preregistration"]["tier_order"],
                         [1024, 2048, 1031])
        self.assertEqual(static["preregistration"]["per_tier_processes"], 12)
        self.assertTrue(static["preregistration"]["qualified_reuse_512"]
                        ["reuse_only"])
        self.assertFalse(static["preregistration"]["qualified_reuse_512"]
                         ["rerun"])
        self.assertEqual(static["analysis_contract"]["run_tier_order"],
                         [1024, 2048, 1031])
        self.assertEqual(static["analysis_contract"]["arm_definition_sizes"],
                         [512, 1024, 2048, 1031])
        self.assertEqual(static["analysis_contract"]["records_per_size"], 12)
        self.assertTrue(static["analysis_contract"]
                        ["no_spill_or_bandwidth_claim"])
        self.assertEqual(static["analysis_contract"]["cpp_ref_subcommands"],
                         ["gen", "ref"])
        self.assertEqual(static["preregistration"]["tool_promotion_role"],
                         "none")
        self.assertEqual(static["analysis_contract"]["promotion_role"],
                         "none")
        self.assertIn("sample.free",
                      static["analysis_contract"]["full_card_headroom"])
        self.assertIn("heap_budget_snapshot",
                      static["analysis_contract"])
        self.assertIn("drained_to_exit",
                      static["analysis_contract"]["fence_time_guard"])
        self.assertIn("heap_budget_snapshot_from_stats",
                      static["offline_functions"])
        self.assertEqual(static["review_helper"], "iir16/test_iir16._fake_stats")
        self.assertIn("iir15_gpu.derive_host_source",
                      static["reused_host"]["derived_by"])
        self.assertEqual(static["host_limits"]["max_pixels"], 4194304)

    def test_no_subprocess_or_big_copy(self):
        self.assertFalse(hasattr(g, "subprocess"))
        self.assertFalse((_HERE / "iir16_vulkan.cpp").exists())
        self.assertFalse((_HERE / "iir16_ref.cpp").exists())
        for name in ("run", "build", "assemble", "verify_evidence",
                     "_run_host_arm", "_load_caps"):
            self.assertFalse(hasattr(g, name), name)
        self.assertTrue(callable(g.streaming_compare))
        self.assertIs(g.compare_files, g.streaming_compare)

    def test_derive_host_source_strict_anchors(self):
        origin = (_HERE.parent / "iir12" / "iir12_vulkan.cpp").read_text(
            encoding="utf-8")
        derived = g.derive_host_source(origin)
        self.assertEqual(
            derived.count("constexpr uint64_t kMaxPixels = 4194304ULL;"), 1)
        self.assertNotIn("1000000ULL", derived)
        self.assertIn("DIR-16 only supports 512/1024/2048/1031 squares",
                      derived)
        self.assertIn("in.width != 1031u", derived)
        self.assertNotIn("DIR-15 only supports 512/1024/2048 squares",
                         derived)
        self.assertIn("constexpr uint32_t kWorkgroupSize = 64u;", derived)
        self.assertEqual(len(derived.splitlines()),
                         len(origin.splitlines()) + 4)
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
        self.assertEqual(header[:12], tiny[:12])
        self.assertEqual(header[24:136], tiny[24:136])
        meta = g.wire_header_metadata()
        self.assertEqual(meta["magic"], "IIR10IN1")
        self.assertEqual(meta["flags"], 15)
        self.assertTrue(meta["fused_fma"])
        self.assertEqual(meta["weights"], [0.25, 0.5, 0.75])
        self.assertEqual(len(meta["coefficients"]), 24)
        self.assertEqual(meta["sha256"], hashlib.sha256(header).hexdigest())

    def test_geometry_schedule_allocation_and_tiers(self):
        expected = {
            512: {"lines": 1536, "wg": 24, "launch": 1536, "idle": 0,
                  "B128": (4, 128), "B167": (4, 11), "B96": (6, 32),
                  "S": 20, "F128": 16, "F167": 16, "F96": 24,
                  "tier": None, "run": False, "reuse": True},
            1024: {"lines": 3072, "wg": 48, "launch": 3072, "idle": 0,
                   "B128": (8, 128), "B167": (7, 22), "B96": (11, 64),
                   "S": 40, "F128": 32, "F167": 28, "F96": 44,
                   "tier": 1, "run": True, "reuse": False},
            2048: {"lines": 6144, "wg": 96, "launch": 6144, "idle": 0,
                   "B128": (16, 128), "B167": (13, 44), "B96": (22, 32),
                   "S": 80, "F128": 64, "F167": 52, "F96": 88,
                   "tier": 2, "run": True, "reuse": False},
            1031: {"lines": 3093, "wg": 49, "launch": 3136, "idle": 43,
                   "B128": (9, 7), "B167": (7, 29), "B96": (11, 71),
                   "S": 45, "F128": 36, "F167": 28, "F96": 44,
                   "tier": 3, "run": True, "reuse": False},
        }
        for width, exp in expected.items():
            arms = {a["name"]: a for a in g.arm_definitions(width, width)}
            for name, arm in arms.items():
                self.assertEqual(arm["width"], width)
                self.assertEqual(arm["height"], width)
                self.assertEqual(arm["geometry"]["lines"], exp["lines"])
                self.assertEqual(arm["workgroups_per_b23"], exp["wg"])
                self.assertEqual(arm["launched_invocations_per_b23"],
                                 exp["launch"])
                self.assertEqual(arm["idle_launched_invocations_per_b23"],
                                 exp["idle"])
                self.assertEqual(arm["workgroup_size"], 64)
                self.assertEqual(arm["max_dispatch_groups_x"], exp["wg"])
                self.assertEqual(arm["dispatch_groups"]["max_x"], exp["wg"])
                self.assertEqual(arm["dispatch_groups"]["horizontal_full"],
                                 exp["wg"])
                self.assertEqual(arm["dispatch_groups"]["vertical"], exp["wg"])
                self.assertEqual(
                    arm["dispatch_groups"]["horizontal_strip_max"],
                    (3 * arm["strip_rows"] + 63) // 64)
                self.assertEqual(arm["tier_index"], exp["tier"])
                self.assertEqual(arm["execution_required"], exp["run"])
                self.assertEqual(arm["qualified_reuse"], exp["reuse"])
                self.assertTrue(arm["no_spill_or_bandwidth_claim"])
                self.assertTrue(arm["limits"]["limits_ok"])
                self.assertEqual(arm["schedule"]["barriers"],
                                 arm["schedule"]["commands"] + 3)
                self.assertEqual(arm["commands"], arm["schedule"]["commands"])
                self.assertEqual(arm["barriers"], arm["schedule"]["barriers"])
                self.assertEqual(arm["strip_count"],
                                 arm["geometry"]["strip_count"])
                self.assertEqual(arm["tail"],
                                 arm["geometry"]["last_strip_rows"])
                self.assertEqual(arm["shared_bytes"],
                                 arm["required_shared_bytes"])
                self.assertEqual(len(arm["allocation_model"]["entries"]), 9)
                self.assertEqual(
                    arm["requested"],
                    {e["purpose"]: e["requested_bytes"]
                     for e in arm["allocation_model"]["entries"]})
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
            self.assertEqual(arms["S128"]["schedule"]["commands"], exp["S"])
            self.assertEqual(arms["P128"]["schedule"]["commands"], exp["F128"])
            self.assertEqual(arms["P167"]["schedule"]["commands"], exp["F167"])
            self.assertEqual(arms["H96"]["schedule"]["commands"], exp["F96"])
            self.assertEqual(arms["P96"]["schedule"]["commands"], exp["F96"])
            self.assertEqual(arms["H128"]["required_shared_bytes"], 32768)
            self.assertEqual(arms["H96"]["required_shared_bytes"], 24576)
            self.assertEqual(arms["P128"]["required_shared_bytes"], 0)
            self.assertEqual(arms["H128"]["shared_limit_bytes"], 49152)
            self.assertEqual(arms["H128"]["shared_headroom_bytes"], 16384)
            self.assertEqual(arms["H96"]["shared_headroom_bytes"], 24576)
            self.assertEqual(arms["P128"]["shared_headroom_bytes"], 49152)
            for name, (strips, tail) in (
                    ("S128", exp["B128"]), ("P128", exp["B128"]),
                    ("H128", exp["B128"]), ("P167", exp["B167"]),
                    ("P96", exp["B96"]), ("H96", exp["B96"])):
                self.assertEqual(arms[name]["geometry"]["strip_count"], strips)
                self.assertEqual(arms[name]["geometry"]["last_strip_rows"], tail)
            sd = g.size_definition(width, width)
            self.assertEqual(sd["tier_index"], exp["tier"])
            self.assertEqual(sd["execution_required"], exp["run"])
            self.assertEqual(sd["qualified_reuse"], exp["reuse"])
        p167_1031 = g.arm_definition("P167", 1031, 1031)
        self.assertEqual(p167_1031["allocation_model"]["total_requested_bytes"],
                         66375984)
        self.assertEqual(
            p167_1031["geometry"]["upload_staging_bytes"], 25511168)
        self.assertEqual(
            p167_1031["geometry"]["readback_staging_bytes"], 12755536)
        p167_2048 = g.arm_definition("P167", 2048, 2048)
        self.assertEqual(p167_2048["allocation_model"]["total_requested_bytes"],
                         257704128)
        sup = g.preregistration_payload()["supplementary_non_divisible"]["1031"]
        self.assertEqual(sup["lines"], 3093)
        self.assertEqual(sup["lines_mod_64"], 21)
        self.assertEqual(sup["workgroups_b23"], 49)
        self.assertEqual(sup["idle_launched_invocations"], 43)
        self.assertEqual(sup["strips_and_tails"]["96"]["tail_rows"], 71)
        self.assertEqual(sup["strips_and_tails"]["128"]["tail_rows"], 7)
        self.assertEqual(sup["strips_and_tails"]["167"]["tail_rows"], 29)
        self.assertTrue(all(v["tail_nonempty"]
                            for v in sup["strips_and_tails"].values()))
        arms1031 = {a["name"]: a for a in g.arm_definitions(1031, 1031)}
        self.assertEqual(
            arms1031["P167"]["horizontal_tail_idle_invocations"], 41)
        for name in ("S128", "P128", "H128", "H96", "P96"):
            self.assertEqual(
                arms1031[name]["horizontal_tail_idle_invocations"], 43)
        for invalid in ((511, 511), (1023, 1023), (1030, 1030),
                        (1032, 1032), (2048, 1024), (1024.0, 1024),
                        (True, True), (4096, 4096)):
            with self.assertRaises(ValueError):
                g.arm_definition("P128", *invalid)
            with self.assertRaises(ValueError):
                g.size_definition(*invalid)

    def test_preregistration_prepare_build_and_generation(self):
        prereg = g.preregistration_payload()
        self.assertEqual(prereg["schema"], "iir16-preregistration-v1")
        self.assertEqual(prereg["tree"], "9facbd7")
        self.assertEqual(prereg["tier_order"], [1024, 2048, 1031])
        self.assertEqual(prereg["per_tier_processes"], 12)
        self.assertTrue(prereg["stop_on_first_error"])
        self.assertTrue(prereg["no_mixing_or_backfill"])
        self.assertTrue(prereg["independent_review_required"])
        self.assertIn("1024x1024 -> 2048x2048 -> 1031x1031",
                      prereg["promotion_rule"])
        self.assertEqual(prereg["tool_promotion_role"], "none")
        self.assertIn("does not perform or enforce promotion",
                      prereg["promotion_rule"])
        self.assertTrue(prereg["qualified_reuse_512"]["reuse_only"])
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "out"
            manifest = g.prepare(out)
            self.assertEqual(manifest["schema"], "iir16-interface-v1")
            self.assertEqual(manifest["compatible_schema"],
                             "iir15-interface-v1")
            self.assertEqual(manifest["tree"], "9facbd7")
            self.assertEqual([s["width"] for s in manifest["sizes"]],
                             [1024, 2048, 1031])
            self.assertEqual(manifest["all_sizes"], [512, 1024, 2048, 1031])
            self.assertEqual(manifest["tier_order"], [1024, 2048, 1031])
            self.assertEqual(manifest["reused_qualified_512"]["size"],
                             "512x512")
            self.assertEqual(manifest["preregistration"]["tier_order"],
                             [1024, 2048, 1031])
            self.assertEqual(manifest["analysis_contract"],
                             g.analysis_contract_payload())
            self.assertTrue((out / "wire_header.bin").is_file())
            self.assertEqual((out / "wire_header.bin").stat().st_size, 136)
            host_source = out / "host" / "iir16_vulkan.cpp"
            self.assertTrue(host_source.is_file())
            host_text = host_source.read_text(encoding="utf-8")
            self.assertIn("kMaxPixels = 4194304ULL", host_text)
            self.assertIn("DIR-16 only supports 512/1024/2048/1031 squares",
                          host_text)
            self.assertNotIn("1000000ULL", host_text)
            self.assertFalse((out / "iir16_ref.cpp").exists())
            for size in manifest["sizes"]:
                self.assertTrue(size["execution_required"])
                self.assertIn("prerequisite", size)
                self.assertEqual(size["order_forward"],
                                 list(g.ORDER_FORWARD))
                self.assertEqual(size["order_reverse"],
                                 list(g.ORDER_REVERSE))
                self.assertIn("generation_plan", size)
                self.assertIn("run_plan", size)
                self.assertEqual(
                    size["run_plan"]["handshake"]["ready_stdout"],
                    "DIR10_READY\n")
                self.assertEqual(
                    size["run_plan"]["handshake"]["release_stdin"], "X")
                for arm in size["arms"]:
                    if arm["mode"] == "fused":
                        self.assertTrue((out / arm["shader_source"]).is_file())
                        self.assertIn(
                            "IIR13_FSTRIP_ROWS",
                            (out / arm["shader_source"]).read_text(
                                encoding="utf-8"))
                    else:
                        self.assertIsNone(arm["shader_source"])
            cmds = g.build_commands(
                out / "manifest.json", "VULKAN_INC",
                vram_root="/vram", glslang="glslang", gxx="gxx")
            self.assertEqual(len(cmds), 3 + 3 * (2 + 5 * 4))
            flat = [" ".join(c) for c in cmds]
            host_marker = str(Path("host") / "iir16_vulkan.cpp")
            host_cmd = next(c for c in flat if host_marker in c)
            ref_cmd = next(c for c in flat if "iir15_ref.cpp" in c)
            caps_cmd = next(c for c in flat if "iir14_caps.cpp" in c)
            for cmd in (host_cmd, ref_cmd, caps_cmd):
                self.assertIn("-static", cmd)
                self.assertIn("-static-libgcc", cmd)
                self.assertIn("-static-libstdc++", cmd)
            self.assertIn("-ffp-contract=off", ref_cmd)
            self.assertIn("-fno-fast-math", ref_cmd)
            self.assertIn("iir15/iir15_ref.cpp", ref_cmd.replace("\\", "/"))
            gen = g.generation_commands(out / "manifest.json")
            self.assertEqual(len(gen), 3)
            self.assertEqual([int(c[c.index("--width") + 1]) for c in gen],
                             [1024, 2048, 1031])
            for cmd in gen:
                self.assertIn("gen", cmd)
                self.assertIn("--strip-rows-list", cmd)
                self.assertIn("96,128,167", cmd)
                self.assertIn("--wire-header", cmd)
                self.assertIn("2026", cmd)

    def test_streaming_compare_strict(self):
        with tempfile.TemporaryDirectory() as td:
            a = Path(td) / "a.bin"
            b = Path(td) / "b.bin"
            data = struct.pack("<6f", 1.0, -0.0, 2.5, 3.0, 4.0, 5.0)
            a.write_bytes(data)
            b.write_bytes(data)
            r = g.streaming_compare(a, b, chunk_size=16)
            self.assertTrue(r["exact"])
            self.assertTrue(r["finite"])
            self.assertEqual(r["errors"], [])
            self.assertEqual(r["mismatch_words"], 0)
            self.assertEqual(r["words_compared"], 6)
            self.assertEqual(g.file_sha256(a),
                             hashlib.sha256(data).hexdigest())
            bad = bytearray(data)
            bad[8:12] = struct.pack("<I", 0x12345678)
            b.write_bytes(bytes(bad))
            r2 = g.compare_files(a, b, chunk_size=16)
            self.assertFalse(r2["exact"])
            self.assertEqual(r2["mismatch_words"], 1)
            self.assertEqual(r2["first_mismatch_word"], 2)
            b.write_bytes(data[:-4])
            self.assertFalse(g.streaming_compare(a, b)["exact"])
            a.write_bytes(b"")
            b.write_bytes(b"")
            empty = g.streaming_compare(a, b)
            self.assertFalse(empty["exact"])
            self.assertIn("empty_actual", empty["errors"])
            self.assertIn("empty_expected", empty["errors"])
            a.write_bytes(data[:5])
            b.write_bytes(data[:5])
            partial = g.streaming_compare(a, b)
            self.assertFalse(partial["exact"])
            self.assertIn("actual_size_not_word_multiple",
                          partial["errors"])
            for pattern in (0x7FC00000, 0xFF800000, 0x7F800000):
                payload = struct.pack("<2I", 0x3F800000, pattern)
                a.write_bytes(payload)
                b.write_bytes(payload)
                nf = g.streaming_compare(a, b)
                self.assertFalse(nf["exact"])
                self.assertFalse(nf["finite"])
                self.assertEqual(nf["nonfinite_words_actual"], 1)
                self.assertEqual(nf["nonfinite_words_expected"], 1)
            finite = struct.pack("<4I", 0x00000001, 0x80000000,
                                 0x7F7FFFFF, 0x00000000)
            a.write_bytes(finite)
            b.write_bytes(finite)
            self.assertTrue(g.streaming_compare(a, b)["exact"])

    def test_endpoint_tail_seam_report_small(self):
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
            self.assertEqual(rep["first_column"]["word_count"], 21)
            self.assertEqual(rep["strip_count"], 3)
            self.assertEqual(rep["tail_start_y"], 6)
            self.assertEqual(rep["tail_rows"], 1)
            self.assertEqual(rep["tail_word_count"], 15)
            self.assertEqual([s["boundary_y"] for s in rep["seams"]],
                             [3, 6])
            bad = bytearray(expected)
            bad[0] ^= 1
            a.write_bytes(bytes(bad))
            rep2 = g.endpoint_tail_seam_report_files(
                a, b, width, height, strip_rows)
            self.assertFalse(rep2["all_exact"])
            self.assertEqual(rep2["first_row"]["mismatch_words"], 1)
            a.write_bytes(expected[:-4])
            self.assertFalse(g.endpoint_tail_seam_report_files(
                a, b, width, height, strip_rows)["ok"])

    def test_validate_arm_stats_caps_and_headroom(self):
        caps = _full_caps()
        for width in (512, 1024, 2048, 1031):
            for arm in g.arm_definitions(width, width):
                stats = _fake_stats(arm)
                result = g.validate_arm_stats(arm, stats, caps)
                self.assertTrue(result["ok"], (width, arm["name"],
                                               result["errors"]))
                self.assertTrue(result["caps"]["valid"])
                self.assertTrue(result["caps"]["checked"])
                self.assertTrue(result["shared_headroom"]["fits"])
                self.assertEqual(
                    result["shared_headroom"]["shared_headroom_bytes"],
                    arm["shared_headroom_bytes"])
                self.assertTrue(result["heap_snapshot"]["available"])
                self.assertTrue(result["heap_snapshot_ok"])
                self.assertIn("sample.free",
                              result["full_card_headroom_note"])
                self.assertEqual(
                    result["heap_snapshot"]
                    ["heap_budget_bytes"], float(1 << 34))
                self.assertTrue(
                    result["explicit_allocations"]["explicit"])
                self.assertEqual(
                    result["explicit_allocations"]
                    ["total_requested_bytes"],
                    arm["allocation_model"]["total_requested_bytes"])
                self.assertTrue(result["no_spill_or_bandwidth_claim"])
                no_caps = g.validate_arm_stats(arm, stats, None)
                self.assertTrue(no_caps["ok"], no_caps["errors"])
                self.assertFalse(no_caps["caps"]["checked"])
                self.assertEqual(
                    no_caps["shared_headroom"]["limit_source"], "host_model")
        h128 = g.arm_definition("H128", 1031, 1031)
        h96 = g.arm_definition("H96", 1031, 1031)
        p128 = g.arm_definition("P128", 1031, 1031)
        self.assertTrue(g._validate_arm_caps(h128, caps)["valid"])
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
        self.assertFalse(g.validate_arm_stats(
            h128, _fake_stats(h128),
            dict(caps, max_compute_work_group_invocations=32))["ok"])
        self.assertFalse(g.validate_arm_stats(
            h128, _fake_stats(h128),
            dict(caps, max_workgroup_size_x=32))["ok"])
        self.assertFalse(g.validate_arm_stats(
            h128, _fake_stats(h128),
            dict(caps, max_workgroup_count_x=48))["ok"])
        self.assertTrue(g.validate_arm_stats(
            h128, _fake_stats(h128),
            dict(caps, max_workgroup_count_x=49))["ok"])
        missing = dict(caps)
        missing.pop("max_compute_shared_memory_size")
        self.assertFalse(g.validate_arm_stats(
            h128, _fake_stats(h128), missing)["ok"])
        self.assertFalse(g.validate_arm_stats(
            h128, _fake_stats(h128), dict(caps, result="bad"))["ok"])
        self.assertFalse(g.validate_arm_stats(
            h128, _fake_stats(h128), dict(caps, vendor_id=0x1002))["ok"])
        self.assertFalse(g.validate_arm_stats(
            h128, _fake_stats(h128), dict(caps, max_workgroup_size_y=0))["ok"])
        bad_stats = _fake_stats(h128)
        bad_stats["heaps"] = [{"heap_index": 0, "size_bytes": 1,
                               "device_local": False,
                               "heap_usage_bytes": 0,
                               "heap_budget_bytes": 1}]
        bad_result = g.validate_arm_stats(h128, bad_stats, caps)
        self.assertFalse(bad_result["heap_snapshot"]["available"])
        self.assertFalse(bad_result["heap_snapshot_ok"])
        self.assertTrue(bad_result["ok"])

    def test_shared_headroom_and_explicit_allocations(self):
        caps = _full_caps()
        h128 = g.arm_definition("H128", 1031, 1031)
        h96 = g.arm_definition("H96", 1031, 1031)
        p128 = g.arm_definition("P128", 1031, 1031)
        self.assertEqual(
            g.shared_memory_headroom(h128, caps)["shared_headroom_bytes"],
            16384)
        self.assertEqual(
            g.shared_memory_headroom(h96, caps)["shared_headroom_bytes"],
            24576)
        self.assertEqual(
            g.shared_memory_headroom(p128, caps)["shared_headroom_bytes"],
            49152)
        self.assertEqual(
            g.shared_memory_headroom(
                h128, dict(caps, max_compute_shared_memory_size=32768))
            ["shared_headroom_bytes"], 0)
        missing = g.shared_memory_headroom(h128, {})
        self.assertFalse(missing["fits"])
        self.assertIsNone(missing["shared_headroom_bytes"])
        self.assertEqual(
            g.shared_memory_headroom(h128, caps)
            ["spill_or_occupancy_inference"], "none")
        self.assertFalse(g.recompute_shared_headroom([], caps)["ok"])
        arms = g.arm_definitions(1031, 1031)
        self.assertTrue(g.recompute_shared_headroom(arms, caps)["ok"])
        self.assertFalse(g.recompute_shared_headroom(
            [h128], dict(caps, max_compute_shared_memory_size=20000))["ok"])
        p167 = g.arm_definition("P167", 1031, 1031)
        alloc = g.explicit_allocations(p167, _fake_stats(p167))
        self.assertTrue(alloc["explicit"])
        self.assertEqual(alloc["allocation_count"], 9)
        self.assertEqual(alloc["total_requested_bytes"], 66375984)
        self.assertEqual(alloc["measured_total_allocation_bytes"], 66375984)
        self.assertTrue(alloc["no_spill_or_bandwidth_claim"])

    def test_recompute_peak_deltas(self):
        records = _peak_records(1031)
        result = g.recompute_peak_deltas(records)
        self.assertTrue(result["ok"], result["errors"])
        self.assertEqual(result["records_per_size"], 12)
        self.assertEqual(result["sizes"], [1031])
        self.assertEqual(
            result["dedicated_peak_mib_by_key"]["1031:P128:forward"], 40.0)
        self.assertEqual(
            result["host_device_local_peak_bytes_by_key"]
            ["1031:P128:forward"], 40 * 1024 * 1024)
        self.assertTrue(result["no_spill_or_bandwidth_claim"])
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
        multi = (_peak_records(1024) + _peak_records(2048)
                 + _peak_records(1031))
        multi_result = g.recompute_peak_deltas(multi)
        self.assertTrue(multi_result["ok"], multi_result["errors"])
        self.assertEqual(multi_result["sizes"], [1024, 2048, 1031])
        self.assertEqual(len(multi_result["pairs"]), 3 * len(g.PAIRS))
        self.assertFalse(g.recompute_peak_deltas([])["ok"])
        self.assertFalse(g.recompute_peak_deltas(records[:-1])["ok"])
        self.assertFalse(
            g.recompute_peak_deltas(records + [records[0]])["ok"])
        self.assertFalse(g.recompute_peak_deltas(records[:6])["ok"])
        for key, value in (("arm", "P64"), ("order", "backward"),
                           ("width", 256), ("width", 1031.0),
                           ("height", 1024)):
            wrong = [dict(r) for r in records]
            wrong[0][key] = value
            self.assertFalse(g.recompute_peak_deltas(wrong)["ok"],
                             (key, value))
        for bad_value in (float("nan"), float("inf"), -1.0, True):
            wrong_peak = [dict(r) for r in records]
            sample = dict(wrong_peak[0]["sample"])
            sample["peak"] = bad_value
            wrong_peak[0] = dict(wrong_peak[0], sample=sample)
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

    def test_recompute_fence_drain_cost(self):
        records = _fence_records(1031)
        result = g.recompute_fence_drain_cost(records)
        self.assertTrue(result["ok"], result["errors"])
        self.assertEqual(result["records_per_size"], 12)
        self.assertIn("g_to_drained_minus_submit_ms",
                      result["field_meanings"])
        self.assertIn("pre-submit",
                      result["field_meanings"]["g_to_drained_minus_submit_ms"])
        first = result["by_key"]["1031:P128:forward"]
        self.assertEqual(first["g_to_drained_minus_submit_ms"], 8.0)
        self.assertNotIn("post_fence_drain_ms", first)
        self.assertIn("NOT pure post-fence drain",
                      first["g_to_drained_minus_submit_meaning"])
        self.assertEqual(first["fence_drain_total_ms"], 10.0)
        self.assertEqual(first["g_to_drained_total_ms"], 10.0)
        self.assertEqual(first["outside_g_to_drained_ms"], 10.0)
        self.assertNotIn("outside_fence_drain_ms", first)
        self.assertTrue(
            first["identity_submit_plus_g_minus_submit_equals_g_to_drained"])
        self.assertEqual(first["fence_drain_share_of_total"], 0.5)
        self.assertEqual(first["fence_drain_exit_total_ms"], 11.0)
        second = result["by_key"]["1031:P128:reverse"]
        self.assertEqual(second["submit_to_fence_ms"], 3.0)
        self.assertEqual(second["g_to_drained_ms"], 12.0)
        self.assertEqual(second["total_elapsed_ms"], 25.0)
        self.assertEqual(second["g_to_drained_minus_submit_ms"], 9.0)
        totals = result["tier_totals_ms"]["1031"]
        self.assertEqual(totals["count"], 12)
        self.assertEqual(totals["fence_drain_total_ms"], 122.0)
        self.assertEqual(totals["g_to_drained_minus_submit_ms"], 97.0)
        self.assertEqual(totals["outside_g_to_drained_ms"], 123.0)
        self.assertEqual(totals["total_elapsed_ms"], 245.0)
        multi = _fence_records(1024) + _fence_records(1031)
        multi_result = g.recompute_fence_drain_cost(multi)
        self.assertTrue(multi_result["ok"], multi_result["errors"])
        self.assertEqual(len(multi_result["records"]), 24)
        self.assertEqual(set(multi_result["tier_totals_ms"]),
                         {"1024", "1031"})
        self.assertFalse(g.recompute_fence_drain_cost([])["ok"])
        self.assertFalse(g.recompute_fence_drain_cost(records[:-1])["ok"])
        self.assertFalse(g.recompute_fence_drain_cost(
            records + [records[0]])["ok"])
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
        # G16-2: 10 ms G->D + 11 ms D->exit > 20 ms total must be rejected.
        bad_exit_over = [dict(r) for r in records]
        bad_exit_over[0] = dict(bad_exit_over[0], drained_to_exit_ms=11.0)
        bad_exit_result = g.recompute_fence_drain_cost(bad_exit_over)
        self.assertFalse(bad_exit_result["ok"])
        self.assertTrue(any("drained_to_exit_exceeds_total" in e
                            for e in bad_exit_result["errors"]))
        self.assertFalse(bad_exit_result["by_key"]
                         ["1031:S128:forward"]["valid"])
        self.assertTrue(bad_exit_result["by_key"]
                        ["1031:S128:forward"]
                        ["drained_to_exit_exceeds_total"])
        ok_exit = [dict(r) for r in records]
        ok_exit[0] = dict(ok_exit[0], drained_to_exit_ms=10.0)
        ok_exit_result = g.recompute_fence_drain_cost(ok_exit)
        self.assertTrue(ok_exit_result["ok"], ok_exit_result["errors"])
        self.assertTrue(ok_exit_result["by_key"]
                        ["1031:S128:forward"]["valid"])
        self.assertEqual(ok_exit_result["by_key"]
                         ["1031:S128:forward"]
                         ["fence_drain_exit_total_ms"], 20.0)

    def test_recompute_card_headroom(self):
        records = _card_records(1031)
        result = g.recompute_card_headroom(records)
        self.assertTrue(result["ok"], result["errors"])
        self.assertEqual(result["records_per_size"], 12)
        self.assertTrue(result["no_spill_or_bandwidth_claim"])
        self.assertIn("heap_usage_snapshot_bytes", result["field_meanings"])
        first = result["by_key"]["1031:P128:forward"]
        peak = 101.0
        peak_bytes = peak * 1024.0 * 1024.0
        self.assertEqual(first["dedicated_peak_mib"], peak)
        self.assertEqual(first["dedicated_peak_bytes"], peak_bytes)
        self.assertEqual(first["shared_mib"], 33.0)
        self.assertEqual(first["shared_bytes"], 33.0 * 1024.0 * 1024.0)
        self.assertEqual(first["full_card_headroom_mib"], 5999.0)
        self.assertEqual(first["full_card_headroom_bytes"],
                         5999.0 * 1024.0 * 1024.0)
        self.assertEqual(first["full_card_free_mib"], 5999.0)
        self.assertEqual(first["full_card_free_bytes"],
                         5999.0 * 1024.0 * 1024.0)
        self.assertEqual(first["shared_plus_dedicated_mib"], 134.0)
        self.assertEqual(first["working_mib"], 151.0)
        self.assertEqual(first["preflight_free_mib"], 6010.0)
        size = 8 * 1024 ** 3
        budget = 7 * 1024 ** 3
        usage = 64 * 1024 ** 2
        self.assertEqual(first["heap_size_bytes"], float(size))
        self.assertEqual(first["heap_budget_bytes"], float(budget))
        self.assertEqual(first["heap_usage_snapshot_bytes"], float(usage))
        self.assertEqual(first["snapshot_budget_minus_usage_bytes"],
                         budget - usage)
        self.assertEqual(first["snapshot_size_minus_usage_bytes"],
                         size - usage)
        for forbidden in (
                "fits_card_size", "fits_budget",
                "budget_minus_dedicated_peak_bytes",
                "size_minus_dedicated_peak_bytes",
                "minimum_budget_headroom_bytes",
                "minimum_card_size_headroom_bytes"):
            self.assertNotIn(forbidden, first)
        self.assertTrue(first["heap_snapshot_available"])
        self.assertEqual(first["spill_or_occupancy_inference"], "none")
        self.assertIn("snapshot", first["snapshot_note"])
        self.assertIn("sample.free", first["full_card_headroom_definition"])
        self.assertEqual(result["minimum_full_card_headroom_mib"], 5995.0)
        self.assertEqual(result["minimum_full_card_headroom_bytes"],
                         5995.0 * 1024.0 * 1024.0)
        self.assertEqual(
            result["tier_summary"]["1031"]["min_full_card_headroom_mib"],
            5995.0)
        self.assertTrue(result["heap_snapshot_ok"])
        self.assertEqual(result["qualification_role"],
                         "recompute_by_key_only_no_promotion")
        multi = _card_records(1024) + _card_records(1031)
        multi_result = g.recompute_card_headroom(multi)
        self.assertTrue(multi_result["ok"], multi_result["errors"])
        self.assertEqual(len(multi_result["records"]), 24)
        self.assertFalse(g.recompute_card_headroom([])["ok"])
        self.assertFalse(g.recompute_card_headroom(records[:-1])["ok"])
        self.assertFalse(
            g.recompute_card_headroom(records + [records[0]])["ok"])
        for key, value in (("arm", "P64"), ("order", "backward"),
                           ("width", 256), ("height", 1024)):
            wrong = [dict(r) for r in records]
            wrong[0][key] = value
            self.assertFalse(g.recompute_card_headroom(wrong)["ok"],
                             (key, value))
        for bad_value in (float("nan"), float("inf"), -1.0, True):
            wrong = [dict(r) for r in records]
            sample = dict(wrong[0]["sample"])
            sample["peak"] = bad_value
            wrong[0] = dict(wrong[0], sample=sample)
            self.assertFalse(g.recompute_card_headroom(wrong)["ok"],
                             bad_value)
            wrong_shared = [dict(r) for r in records]
            sample = dict(wrong_shared[0]["sample"])
            sample["shared"] = bad_value
            wrong_shared[0] = dict(wrong_shared[0], sample=sample)
            self.assertFalse(g.recompute_card_headroom(wrong_shared)["ok"],
                             bad_value)
            wrong_free = [dict(r) for r in records]
            sample = dict(wrong_free[0]["sample"])
            sample["free"] = bad_value
            wrong_free[0] = dict(wrong_free[0], sample=sample)
            self.assertFalse(g.recompute_card_headroom(wrong_free)["ok"],
                             bad_value)
        missing_sample = [dict(r) for r in records]
        missing_sample[0] = dict(missing_sample[0],
                                 sample={"peak": 100.0, "free": 6000.0})
        self.assertFalse(g.recompute_card_headroom(missing_sample)["ok"])
        missing_heaps = [dict(r) for r in records]
        missing_heaps[0] = dict(missing_heaps[0],
                                stats={"heap_usage_is_peak": False,
                                       "heaps": []})
        missing_result = g.recompute_card_headroom(missing_heaps)
        self.assertTrue(missing_result["ok"], missing_result["errors"])
        self.assertFalse(missing_result["heap_snapshot_ok"])
        self.assertTrue(missing_result["heap_snapshot_errors"])
        self.assertFalse(missing_result["by_key"]
                         ["1031:S128:forward"]
                         ["heap_snapshot_available"])
        negative = [dict(r) for r in records]
        sample = dict(negative[0]["sample"])
        sample["peak"] = 9000.0
        negative[0] = dict(negative[0], sample=sample)
        negative_result = g.recompute_card_headroom(negative)
        self.assertTrue(negative_result["ok"], negative_result["errors"])
        self.assertEqual(negative_result["by_key"]
                         ["1031:S128:forward"]["full_card_headroom_mib"],
                         6000.0)
        self.assertFalse(
            g.full_card_headroom_from_stats({})["available"])
        no_local = g.full_card_headroom_from_stats({
            "heaps": [{"heap_index": 0, "size_bytes": 1,
                       "device_local": False, "heap_usage_bytes": 0,
                       "heap_budget_bytes": 1}]})
        self.assertFalse(no_local["available"])
        self.assertIn("no_device_local_heap", no_local["errors"])

    def test_recompute_memory_samples(self):
        records = _card_records(1031)
        result = g.recompute_memory_samples(records)
        self.assertTrue(result["ok"], result["errors"])
        self.assertEqual(result["records_per_size"], 12)
        self.assertTrue(result["no_spill_or_bandwidth_claim"])
        self.assertIn("full_card_free_mib", result["field_meanings"])
        first = result["by_key"]["1031:P128:forward"]
        self.assertEqual(first["dedicated_peak_mib"], 101.0)
        self.assertEqual(first["shared_mib"], 33.0)
        self.assertEqual(first["full_card_headroom_mib"], 5999.0)
        self.assertEqual(first["full_card_headroom_bytes"],
                         5999.0 * 1024.0 * 1024.0)
        self.assertEqual(first["full_card_free_mib"], 5999.0)
        self.assertEqual(first["full_card_free_bytes"],
                         5999.0 * 1024.0 * 1024.0)
        self.assertEqual(first["shared_plus_dedicated_mib"], 134.0)
        self.assertEqual(first["working_mib"], 151.0)
        self.assertEqual(first["preflight_free_mib"], 6010.0)
        self.assertEqual(first["spill_or_occupancy_inference"], "none")
        summary = result["tier_summary"]["1031"]
        self.assertEqual(summary["count"], 12)
        self.assertEqual(summary["max_dedicated_peak_mib"], 105.0)
        self.assertEqual(summary["max_shared_mib"], 37.0)
        self.assertEqual(summary["max_shared_plus_dedicated_mib"], 142.0)
        self.assertEqual(summary["min_full_card_free_mib"], 5995.0)
        self.assertEqual(summary["min_full_card_headroom_mib"], 5995.0)
        self.assertEqual(summary["min_full_card_headroom_bytes"],
                         5995.0 * 1024.0 * 1024.0)
        self.assertEqual(result["minimum_full_card_headroom_mib"], 5995.0)
        self.assertEqual(result["minimum_full_card_headroom_bytes"],
                         5995.0 * 1024.0 * 1024.0)
        self.assertEqual(result["qualification_role"],
                         "recompute_by_key_only_no_promotion")
        multi = _card_records(1024) + _card_records(1031)
        multi_result = g.recompute_memory_samples(multi)
        self.assertTrue(multi_result["ok"], multi_result["errors"])
        self.assertEqual(set(multi_result["tier_summary"]),
                         {"1024", "1031"})
        self.assertFalse(g.recompute_memory_samples([])["ok"])
        self.assertFalse(g.recompute_memory_samples(records[:-1])["ok"])
        self.assertFalse(
            g.recompute_memory_samples(records + [records[0]])["ok"])
        for key, value in (("arm", "P64"), ("order", "backward"),
                           ("width", 256), ("height", 1024)):
            wrong = [dict(r) for r in records]
            wrong[0][key] = value
            self.assertFalse(g.recompute_memory_samples(wrong)["ok"],
                             (key, value))
        for bad_value in (float("nan"), float("inf"), -1.0, True):
            for field in ("peak", "shared", "free"):
                wrong = [dict(r) for r in records]
                sample = dict(wrong[0]["sample"])
                sample[field] = bad_value
                wrong[0] = dict(wrong[0], sample=sample)
                self.assertFalse(g.recompute_memory_samples(wrong)["ok"],
                                 (field, bad_value))
        missing = [dict(r) for r in records]
        sample = dict(missing[0]["sample"])
        sample.pop("shared")
        missing[0] = dict(missing[0], sample=sample)
        self.assertFalse(g.recompute_memory_samples(missing)["ok"])


if __name__ == "__main__":
    unittest.main()
