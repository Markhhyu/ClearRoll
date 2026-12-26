"""Static tests for DIR-12 B2/B3 same-column fusion reference and model."""

from __future__ import annotations

import copy
import math
import os
import random
import struct
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import iir11  # noqa: E402
import iir12  # noqa: E402


def _bits(value: float) -> bytes:
    return struct.pack("<f", value)


def _values(count: int, seed: int, scale: float = 2.0):
    rng = random.Random(seed)
    return [iir12.f32(rng.uniform(-scale, scale)) for _ in range(count)]


def _synthetic_stats(mode: str, width=37, height=341, strip_rows=167):
    g = iir11._geometry(width, height, strip_rows)
    model = iir12.allocations(mode, width, height, strip_rows)
    allocs = []
    for entry in model["entries"]:
        requested = entry["requested_bytes"]
        allocated = max(requested, 16)
        allocs.append({
            "purpose": entry["purpose"],
            "requested_bytes": requested,
            "allocation_bytes": allocated,
            "device_local": entry["kind"] == "device",
            "memory_type_index": 0 if entry["kind"] == "device" else 1,
            "heap_index": 0,
        })
    schedule = iir12.schedule_model(mode, width, height, strip_rows)
    commands = schedule["commands"]
    total = sum(a["allocation_bytes"] for a in allocs)
    local = sum(a["allocation_bytes"] for a in allocs if a["device_local"])
    return {
        "result": "ok", "mode": mode,
        "input_file": "input.bin", "output_file": "out.bin",
        "width": width, "height": height,
        "strip_rows": strip_rows, "strip_count": g["strip_count"],
        "lines": g["lines"], "active_mask": 7, "fused_fma": True,
        "device_name": "synthetic", "vendor_id": 0x10de,
        "api_version": 0, "queue_family_index": 0,
        "memory_type_device_local": 0, "memory_type_staging": 1,
        "input_format": "IIR10IN1", "output_format": "raw_f32_le",
        "output_count": g["n_values"],
        "output_bytes": g["n_values"] * 4,
        "commands": commands, "barriers": commands + 3,
        "submissions": 1, "verification_surface": "none",
        "allocation_count": len(allocs), "allocs": allocs,
        "device_memory_peak_bytes": total,
        "device_local_peak_bytes": local,
        "heap_usage_supported": True,
        "memory_budget_extension_enabled": True,
        "heap_usage_is_peak": False,
        "heap_usage_snapshot_note":
            "VK_EXT_memory_budget heapUsage sampled after drain/readback; "
            "snapshot, not heap peak",
        "heaps": [
            {"heap_index": 0, "size_bytes": 1 << 30,
             "device_local": True,
             "heap_usage_bytes": 1, "heap_budget_bytes": 1 << 30},
            {"heap_index": 1, "size_bytes": 1 << 30,
             "device_local": False,
             "heap_usage_bytes": None, "heap_budget_bytes": None},
        ],
        "timing": {"boundary": iir12.TIMING_BOUNDARY,
                   "elapsed_ms": 1.0},
    }


class Iir12Test(unittest.TestCase):
    def test_constants_plan_37x341_tail7_and_interface_list(self):
        self.assertEqual((iir12.WIDTH, iir12.HEIGHT), (37, 341))
        self.assertEqual(iir12.PRIMARY_STRIP, 167)
        self.assertEqual(iir12.STRIPS, (167, 64))
        self.assertEqual(iir12.MAX_FUSED_ROWS, 167)
        self.assertEqual(iir12.MODES, ("full", "stream", "fused"))
        self.assertEqual(iir12.PLAN_NAME, "SFFS")
        self.assertEqual(iir12.PLAN_ORDER,
                         ("stream", "fused", "fused", "stream"))
        # Reused DIR-11 CPU core/codec objects, not copies.
        self.assertIs(iir12.run_full_output, iir11.run_full_output)
        self.assertIs(iir12.run_stream_output, iir11.run_stream_output)
        self.assertIs(iir12.encode_input, iir11.encode_input)
        self.assertIs(iir12.pack_output, iir11.pack_output)
        self.assertIs(iir12.compare_output, iir11.compare_output)

        plan = iir12.fssf_plan(167)
        self.assertTrue(plan["primary"])
        self.assertEqual(plan["strip_rows"], 167)
        self.assertEqual(plan["strip_count"], 3)
        self.assertEqual(plan["last_strip_rows"], 7)
        self.assertEqual(plan["order"],
                         ["stream", "fused", "fused", "stream"])
        self.assertEqual(plan["order_name"], "SFFS")
        self.assertEqual([a["mode"] for a in plan["arms"]],
                         ["stream", "fused", "fused", "stream"])
        self.assertEqual([a["role"] for a in plan["arms"]],
                         ["S", "F", "F", "S"])
        self.assertEqual(plan["legend"]["S"],
                         "stream (unfused strip control)")
        self.assertEqual(plan["legend"]["F"],
                         "fused (only B2/B3 same-column fusion)")
        self.assertEqual(plan["expected_schedule"]["S_stream"],
                         {"commands": 15, "barriers": 18, "submissions": 1})
        self.assertEqual(plan["expected_schedule"]["F_fused"],
                         {"commands": 12, "barriers": 15, "submissions": 1})
        self.assertTrue(plan["bitwise_locked_output_all_arms"])
        self.assertEqual(plan["control_mode"], "stream")
        self.assertEqual(plan["fused_mode"], "fused")
        self.assertTrue(all(a["new_process"] and a["same_input"]
                            and a["downloads_only_output"]
                            and a["readback_arrays"] == ["output"]
                            for a in plan["arms"]))
        self.assertFalse(plan["product_default_changed"])
        self.assertFalse(plan["admission_changed"])
        self.assertIn("B2/B3 same-column fusion", plan["single_variable"])
        self.assertIn("no extra VkBuffer", plan["single_variable"])
        eq = plan["io_equivalence"]
        self.assertTrue(eq["full_matches_stream_upload_staging"])
        self.assertTrue(eq["full_matches_stream_readback_staging"])
        self.assertTrue(eq["fused_matches_stream_upload_staging"])
        self.assertTrue(eq["fused_matches_stream_readback_staging"])
        self.assertTrue(eq["full_matches_fused_upload_staging"])
        self.assertTrue(eq["full_matches_fused_readback_staging"])
        self.assertTrue(eq["fused_matches_stream_device_purposes"])
        self.assertEqual(eq["fused_readback_arrays"], ["output"])
        self.assertEqual(eq["output_format"], "raw_f32_le")
        self.assertEqual(eq["verification_surface"], "none")
        self.assertTrue(eq["local_array_is_not_vkbuffer"])
        self.assertEqual(eq["handshake"],
                         ["DIR10_READY", "G", "DIR10_DRAINED", "X"])
        self.assertEqual(eq["timing_boundary"], iir12.TIMING_BOUNDARY)
        for phrase in ("GPU upload copies", "final-output result copy",
                       "CPU map", "file writes", "handshake waits"):
            self.assertIn(phrase, iir12.TIMING_BOUNDARY)

        iface = iir12.interface_list()
        self.assertEqual(iface["files"]["host"],
                         "iir12/iir12_vulkan.cpp")
        self.assertEqual(iface["files"]["fused_shader"],
                         "iir12/iir12_vertical_fused.comp")
        self.assertIn("full|stream|fused", iface["cli"])
        self.assertEqual(iface["cli_aliases"],
                         {"S": "stream", "F": "fused"})
        self.assertEqual(iface["fusion_plan"]["name"], "SFFS")
        self.assertEqual(iface["fusion_plan"]["order"],
                         ["stream", "fused", "fused", "stream"])
        self.assertEqual(iface["input_wire"].split()[0], "IIR10IN1")
        self.assertIn("raw little-endian f32[n]", iface["output_wire"])
        self.assertEqual(iface["handshake"],
                         ["DIR10_READY", "G", "DIR10_DRAINED", "X"])
        self.assertEqual(iface["expected_commands"],
                         {"full": 2, "stream": "5*N", "fused": "4*N"})
        self.assertEqual(iface["expected_barriers"], "commands + 3")
        self.assertEqual(iface["submissions"], 1)
        self.assertIn("run_fused_output", iface["python_api"])
        self.assertIn("local_array_model", iface["python_api"])
        self.assertIn("commands", iface["stats_fields"])
        self.assertIn("barriers", iface["stats_fields"])
        self.assertIn("submissions", iface["stats_fields"])
        self.assertEqual(iface["primary_geometry"],
                         {"width": 37, "height": 341, "strip_rows": 167,
                          "strip_count": 3, "last_strip_rows": 7})
        self.assertTrue(iface["not_run_in_this_task"])
        self.assertTrue(iface["model_vs_measured"]["unmeasured"])
        las = iface["local_array_summary"]
        self.assertEqual(las["effective_column_channels"], 111)
        self.assertEqual(las["workgroups_per_b23"], 2)
        self.assertEqual(las["launched_invocations_per_b23"], 128)
        self.assertEqual(las["idle_launched_invocations_per_b23"], 17)
        self.assertEqual(las["b23_dispatches_per_strip"], 1)
        self.assertEqual(las["b23_dispatch_count"], 3)
        self.assertEqual(las["declared_bytes_per_invocation"], 668)
        self.assertEqual(las["declared_bytes_launched_per_b23"], 85504)
        self.assertEqual(las["declared_bytes_effective_per_b23"], 74148)
        self.assertEqual(las["declared_bytes_idle_per_b23"], 11356)
        self.assertEqual(las["tail_strip_effective_bytes"], 3108)
        self.assertTrue(las["device_resident_conditional"])
        self.assertTrue(las["spill_2p_conditional"])
        self.assertIn("complete single write+read",
                      las["spill_condition"])

    def test_input_wire_and_fused_final_output_interface(self):
        case = iir12.input_arrays()
        self.assertEqual((case["width"], case["height"]), (37, 341))
        self.assertEqual(case["strip_rows"], 167)
        self.assertEqual(case["strip_count"], 3)
        n = 37 * 341 * 3
        self.assertEqual(len(case["frames"]["input"]), n)
        self.assertEqual(len(case["frames"]["old_acc"]), n)
        self.assertEqual(len([v for row in case["coefficients"]
                              for v in row]), 24)
        blob = iir12.encode_input(case)
        self.assertEqual(len(blob), 136 + 24 * 37 * 341)
        magic, version, w, h, b, flags = struct.unpack_from("<8s5I", blob, 0)
        self.assertEqual((magic, version, w, h, b, flags),
                         (b"IIR10IN1", 1, 37, 341, 167, 15))
        self.assertEqual(blob[28:40], iir12.pack_output([0.25, 0.5, 0.75]))
        self.assertEqual(blob[40:136], iir12.pack_output(
            [v for row in case["coefficients"] for v in row]))
        self.assertEqual(blob[136:136 + 4 * n],
                         iir12.pack_output(case["frames"]["input"]))
        self.assertEqual(blob[136 + 4 * n:],
                         iir12.pack_output(case["frames"]["old_acc"]))

        small = iir12.final_case(width=9, height=7, strip_rows=3, seed=17)
        self.assertEqual(set(small["expected"]),
                         {"full", "stream", "fused"})
        for mode in ("stream", "fused"):
            self.assertTrue(iir12.compare_output(
                iir12.pack_output(small["expected"][mode]),
                small["expected"]["full"], 9, 7)["exact"], mode)
        out = iir12.pack_output(small["expected"]["fused"])
        self.assertEqual(len(out), 9 * 7 * 3 * 4)
        self.assertEqual(out, iir12.pack_output(small["expected"]["full"]))
        self.assertEqual(out, iir12.pack_output(small["expected"]["stream"]))
        self.assertEqual(iir12.unpack_output(out, 9 * 7 * 3),
                         small["expected"]["fused"])
        with self.assertRaises(ValueError):
            iir12.unpack_output(out[:-1], 9 * 7 * 3)
        with self.assertRaises(ValueError):
            iir12.unpack_output(out, 9 * 7 * 3 + 1)
        with self.assertRaises(ValueError):
            iir12.unpack_output(struct.pack("<f", float("inf")), 1)
        with self.assertRaises(ValueError):
            iir12.pack_output([float("nan")])
        with self.assertRaises(ValueError):
            iir12.final_case(
                width=1, height=1, strip_rows=1,
                sigmas=(0.0, 0.0, 0.0), weight=(2.0, 2.0, 2.0),
                frame=[3e38] * 3, accumulator=[0.0] * 3)
        shared = [0.25, -0.5, 0.75]
        with self.assertRaises(ValueError):
            iir12.input_arrays(
                width=1, height=1, strip_rows=1,
                frame=shared, accumulator=shared)
        with self.assertRaises(ValueError):
            iir12.final_case(width=2, height=200, strip_rows=168)
        with self.assertRaises(ValueError):
            iir12.run_fused_output(
                [0.0] * (2 * 200 * 3), 2, 200,
                iir12.SIGMAS, iir12.ACTIVE, iir12.WEIGHT,
                [0.0] * (2 * 200 * 3), strip_rows=168)

    def test_cpu_fused_parity_tails_seams_inactive_and_split(self):
        cases = [
            (4, 21, 7),   # tail 7 rows, 3 strips (primary tail shape)
            (9, 7, 3),
            (17, 11, 5),
            (18, 10, 4),
            (5, 12, 5),
            (1, 7, 3),
            (7, 1, 1),
            (3, 9, 9),    # single strip, no checkpoints/carries
            (5, 8, 2),
        ]
        for width, height, strip_rows in cases:
            with self.subTest(width=width, height=height,
                              strip_rows=strip_rows):
                case = iir12.final_case(
                    width=width, height=height, strip_rows=strip_rows,
                    seed=40 + width * 11 + height)
                full = case["expected"]["full"]
                for mode in ("stream", "fused"):
                    self.assertTrue(iir12.compare_output(
                        iir12.pack_output(case["expected"][mode]),
                        full, width, height)["exact"], mode)
                out = iir12.run_fused_output(
                    case["frames"]["input"], width, height,
                    iir12.SIGMAS, iir12.ACTIVE, iir12.WEIGHT,
                    list(case["frames"]["old_acc"]), strip_rows=strip_rows)
                self.assertTrue(iir12.compare_f32(out, full)["exact"])
                trace = iir12._run_fused_component(
                    case["frames"]["input"], width, height,
                    iir12.SIGMAS, iir12.ACTIVE, iir12.WEIGHT,
                    list(case["frames"]["old_acc"]), strip_rows=strip_rows)
                n_strips = (height + strip_rows - 1) // strip_rows
                self.assertEqual(trace["strip_count"], n_strips)
                self.assertEqual(trace["dispatches_emulated"], 4 * n_strips)
                self.assertEqual(len(trace["forward_checkpoints"]),
                                 n_strips - 1)
                self.assertEqual(len(trace["backward_carry_states"]),
                                 n_strips - 1)
                self.assertEqual(len(trace["bottom_forward"]), width * 3)
                self.assertTrue(trace["result_aliases_old_acc"])
                self.assertTrue(trace["fused_b2_b3"])
                lines = width * 3
                state_bytes = lines * 6 * 4
                bottom_bytes = lines * 4
                expected_traffic = (5 * (n_strips - 1) * state_bytes
                                    + 2 * bottom_bytes)
                self.assertEqual(trace["state_traffic"]["total_bytes"],
                                 expected_traffic)
                self.assertEqual(
                    trace["state_traffic"]["expected_total_bytes"],
                    expected_traffic)
                if (width, height, strip_rows) == (4, 21, 7):
                    self.assertEqual(trace["strip_count"], 3)
                    self.assertEqual(trace["last_strip_rows"], 7)
                    self.assertEqual(
                        trace["local_fstrip_floats_active"],
                        width * 3 * height)

        # Inactive channels keep the S identity/mix path in fused mode.
        for sigmas, active in (
                ((3.2, 0.0, 10.0), (True, True, True)),
                ((3.2, 6.0, 10.0), (True, False, False)),
                ((3.2, 6.0, 10.0), (False, False, False)),
                ((0.0, 0.0, 0.0), (True, True, True))):
            with self.subTest(sigmas=sigmas, active=active):
                case = iir12.final_case(
                    width=5, height=7, strip_rows=3,
                    sigmas=sigmas, active=active, seed=77)
                for mode in ("stream", "fused"):
                    self.assertTrue(iir12.compare_output(
                        iir12.pack_output(case["expected"][mode]),
                        case["expected"]["full"], 5, 7)["exact"], mode)

        # Fused and split two_prod agree on moderate normal inputs.
        frame = [iir12.f32(((i % 23) - 11) / 3.0) for i in range(4 * 3 * 3)]
        acc = [iir12.f32(((i % 17) - 8) / 5.0) for i in range(4 * 3 * 3)]
        ff = iir12.run_full_output(
            frame, 4, 3, iir12.SIGMAS, iir12.ACTIVE, iir12.WEIGHT, acc,
            fused_fma=True)
        fs = iir12.run_full_output(
            frame, 4, 3, iir12.SIGMAS, iir12.ACTIVE, iir12.WEIGHT, acc,
            fused_fma=False)
        xf = iir12.run_fused_output(
            frame, 4, 3, iir12.SIGMAS, iir12.ACTIVE, iir12.WEIGHT,
            list(acc), strip_rows=2, fused_fma=True)
        xs = iir12.run_fused_output(
            frame, 4, 3, iir12.SIGMAS, iir12.ACTIVE, iir12.WEIGHT,
            list(acc), strip_rows=2, fused_fma=False)
        self.assertTrue(iir12.compare_f32(ff, fs)["exact"])
        self.assertTrue(iir12.compare_f32(xf, ff)["exact"])
        self.assertTrue(iir12.compare_f32(xs, fs)["exact"])
        self.assertTrue(iir12.compare_f32(xf, xs)["exact"])

        # Out-of-place fused equals in-place and leaves the input list intact.
        original = list(acc)
        trace_out = iir12._run_fused_component(
            frame, 4, 3, iir12.SIGMAS, iir12.ACTIVE, iir12.WEIGHT,
            list(acc), strip_rows=2, inplace_accumulator=False)
        self.assertFalse(trace_out["result_aliases_old_acc"])
        self.assertTrue(iir12.compare_f32(trace_out["output"], xf)["exact"])
        self.assertEqual(acc, original)
        acc_inplace = list(acc)
        trace_in = iir12._run_fused_component(
            frame, 4, 3, iir12.SIGMAS, iir12.ACTIVE, iir12.WEIGHT,
            acc_inplace, strip_rows=2)
        self.assertTrue(trace_in["result_aliases_old_acc"])
        self.assertIs(trace_in["output"], acc_inplace)

    def test_low_word_accumulation_alias_and_fused_fault_counterexamples(self):
        # Low word at the binary32 rounding boundary changes the high word.
        lo = iir11.f32(math.ldexp(1.0, -24))
        half = (iir11.f32(1.0), lo)
        step = (iir11.f32(0.0), lo)
        crossed = iir11._df_add(half, step)
        self.assertEqual(_bits(crossed[0]),
                         _bits(iir11.f32(1.0 + 2.0 ** -23)))
        dropped = iir11._df_add((iir11.f32(1.0), iir11.f32(0.0)), step)
        self.assertEqual(_bits(dropped[0]), _bits(1.0))
        self.assertNotEqual(_bits(crossed[0]), _bits(dropped[0]))

        # Final accumulation: product rounds to 1, then -1 -> positive zero,
        # not fused -2^-46.
        a = iir11.f32(1.0 + math.ldexp(1.0, -23))
        b = iir11.f32(1.0 - math.ldexp(1.0, -23))
        self.assertEqual(_bits(iir11.f32(a * b)), _bits(1.0))
        stepmix = iir12.mix_accumulate(iir11.f32(-1.0), a, b)
        self.assertEqual(_bits(stepmix), _bits(0.0))
        fusedmix = iir12._mix_accumulate_fused(iir11.f32(-1.0), a, b)
        self.assertEqual(_bits(fusedmix),
                         _bits(iir11.f32(-math.ldexp(1.0, -46))))
        self.assertNotEqual(_bits(fusedmix), _bits(stepmix))

        # Component-level witness: inactive channels mix weight*frame+old_acc.
        good = iir12.run_fused_output(
            [b, b, b], 1, 1, (0.0, 0.0, 0.0), (True, True, True),
            (a, a, a), [-1.0, -1.0, -1.0], strip_rows=1)
        bad = iir12.run_fused_output(
            [b, b, b], 1, 1, (0.0, 0.0, 0.0), (True, True, True),
            (a, a, a), [-1.0, -1.0, -1.0], strip_rows=1,
            fault="mix_fused_fma")
        self.assertEqual([_bits(v) for v in good],
                         [_bits(0.0)] * 3)
        self.assertEqual([_bits(v) for v in bad],
                         [_bits(iir11.f32(-math.ldexp(1.0, -46)))] * 3)
        self.assertFalse(iir12.compare_f32(bad, good)["exact"])
        self.assertTrue(iir12.compare_f32(
            iir12.run_full_output(
                [b, b, b], 1, 1, (0.0, 0.0, 0.0),
                (True, True, True), (a, a, a), [-1.0, -1.0, -1.0]),
            good)["exact"])

        # Final-output faults are rejected by exact comparison on small cases.
        width, height, strip_rows = 7, 5, 2
        n = width * height * 3
        frame = _values(n, 303)
        acc = _values(n, 404)
        good_out = iir12.run_fused_output(
            frame, width, height, iir12.SIGMAS, iir12.ACTIVE,
            iir12.WEIGHT, list(acc), strip_rows=strip_rows)
        for fault in ("reset_state_at_strip", "tail_one_row_short",
                      "forward_into_old_acc",
                      "fstrip_horizontal_not_forward",
                      "fstrip_off_by_one"):
            bad_out = iir12.run_fused_output(
                frame, width, height, iir12.SIGMAS, iir12.ACTIVE,
                iir12.WEIGHT, list(acc), strip_rows=strip_rows,
                fault=fault)
            self.assertFalse(
                iir12.compare_f32(bad_out, good_out)["exact"], fault)

        # Low-word drop faults are detectable in fused checkpoint/carry traces.
        width, height, strip_rows = 3, 12, 4
        n = width * height * 3
        frame = _values(n, 501)
        acc = _values(n, 502)
        good_trace = iir12._run_fused_component(
            frame, width, height, iir12.SIGMAS, iir12.ACTIVE,
            iir12.WEIGHT, list(acc), strip_rows=strip_rows)
        for fault, key in (
                ("drop_forward_state_lo", "forward_checkpoints"),
                ("drop_backward_carry_lo", "backward_carry_states")):
            bad_trace = iir12._run_fused_component(
                frame, width, height, iir12.SIGMAS, iir12.ACTIVE,
                iir12.WEIGHT, list(acc), strip_rows=strip_rows,
                fault=fault)
            flat_bad = [v for state in bad_trace[key] for v in state]
            flat_good = [v for state in good_trace[key] for v in state]
            cmp = iir12.compare_f32(flat_bad, flat_good)
            self.assertFalse(cmp["exact"], fault)
            self.assertGreater(cmp["mismatch_count"], 0)

        # Alias and validation guards.
        shared = [0.25, -0.5, 0.75]
        with self.assertRaises(ValueError):
            iir12.run_fused_output(
                shared, 1, 1, iir12.SIGMAS, iir12.ACTIVE,
                iir12.WEIGHT, shared, strip_rows=1)
        with self.assertRaises(ValueError):
            iir12.run_fused_output(
                shared, 1, 1, iir12.SIGMAS, iir12.ACTIVE,
                iir12.WEIGHT, None, strip_rows=1)
        with self.assertRaises(ValueError):
            iir12.run_fused_output(
                shared, 1, 1, iir12.SIGMAS, iir12.ACTIVE,
                iir12.WEIGHT, (0.0, 0.0, 0.0), strip_rows=1)
        with self.assertRaises(ValueError):
            iir12.run_fused_output(
                shared, 1, 1, iir12.SIGMAS, iir12.ACTIVE,
                iir12.WEIGHT, [0.0, 0.0, 0.0], strip_rows=1,
                fault="unknown_fault")

    def test_allocations_logical_traffic_local_array_and_model_vs_measured(self):
        f = iir12.allocations("full", 37, 341, 167)
        s = iir12.allocations("stream", 37, 341, 167)
        x = iir12.allocations("fused", 37, 341, 167)
        p = 37 * 341 * 12
        self.assertEqual(f["requested_bytes"], [
            96, p, p, p, p, 302912, 151408])
        self.assertEqual(s["requested_bytes"], [
            96, p, p, 74148, 5328, 444, 2664, 302912, 151408])
        self.assertEqual(x["requested_bytes"], s["requested_bytes"])
        self.assertEqual(x["entries"], s["entries"])
        self.assertEqual(f["total_requested_bytes"], 1060032)
        self.assertEqual(s["total_requested_bytes"], 839808)
        self.assertEqual(x["total_requested_bytes"], 839808)
        self.assertEqual(f["scratch_requested_bytes"], 2 * p)
        self.assertEqual(s["scratch_requested_bytes"], 82584)
        self.assertEqual(x["scratch_requested_bytes"], 82584)
        self.assertEqual(f["device_requested_bytes"], 605712)
        self.assertEqual(s["device_requested_bytes"], 385488)
        self.assertEqual(x["device_requested_bytes"], 385488)
        self.assertEqual(f["staging_requested_bytes"], 454320)
        self.assertEqual(s["staging_requested_bytes"], 454320)
        self.assertEqual(x["staging_requested_bytes"], 454320)
        self.assertNotIn("vertical_forward_debug",
                         [e["purpose"] for e in f["entries"]])
        self.assertNotIn("vertical_backward_debug",
                         [e["purpose"] for e in f["entries"]])
        self.assertNotIn("backward_carry_log",
                         [e["purpose"] for e in s["entries"]])
        self.assertNotIn("backward_carry_log",
                         [e["purpose"] for e in x["entries"]])
        self.assertNotIn("fstrip", [e["purpose"] for e in x["entries"]])
        self.assertEqual([e["purpose"] for e in x["entries"]],
                         [e["purpose"] for e in s["entries"]])
        self.assertTrue(f["model_only"] and not f["measured"])
        self.assertTrue(s["model_only"] and not s["measured"])
        self.assertTrue(x["model_only"] and not x["measured"])
        self.assertIn("shader_private_storage", x)
        self.assertTrue(x["shader_private_storage"]["model_only"])
        self.assertFalse(x["shader_private_storage"]["measured"])
        with self.assertRaises(ValueError):
            iir12.allocations("fused", 37, 341, 168)
        with self.assertRaises(ValueError):
            iir12.allocations("bogus", 37, 341, 167)

        eq = iir12.io_equivalence(37, 341, 167)
        self.assertTrue(eq["full_matches_stream_upload_staging"])
        self.assertTrue(eq["full_matches_stream_readback_staging"])
        self.assertTrue(eq["fused_matches_stream_upload_staging"])
        self.assertTrue(eq["fused_matches_stream_readback_staging"])
        self.assertTrue(eq["fused_matches_stream_device_purposes"])
        self.assertEqual(eq["full_readback_arrays"], ["output"])
        self.assertEqual(eq["stream_readback_arrays"], ["output"])
        self.assertEqual(eq["fused_readback_arrays"], ["output"])
        self.assertEqual(eq["output_format"], "raw_f32_le")
        self.assertEqual(eq["verification_surface"], "none")
        self.assertEqual(eq["handshake"],
                         ["DIR10_READY", "G", "DIR10_DRAINED", "X"])

        lf = iir12.logical_traffic("full", 37, 341, 167)
        ls = iir12.logical_traffic("stream", 37, 341, 167)
        lx = iir12.logical_traffic("fused", 37, 341, 167)
        self.assertEqual((lf["read_planes"], lf["write_planes"],
                          lf["logical_full_plane_planes"]), (5, 4, 9))
        self.assertEqual((ls["read_planes"], ls["write_planes"],
                          ls["logical_full_plane_planes"]), (8, 6, 14))
        self.assertEqual((lx["read_planes"], lx["write_planes"],
                          lx["logical_full_plane_planes"]), (7, 5, 12))
        self.assertEqual(lf["logical_full_plane_bytes"], 9 * p)
        self.assertEqual(ls["logical_full_plane_bytes"], 14 * p)
        self.assertEqual(lx["logical_full_plane_bytes"], 12 * p)
        self.assertEqual(lf["state_traffic_bytes"], 0)
        self.assertEqual(ls["state_traffic_bytes"], 27528)
        self.assertEqual(lx["state_traffic_bytes"], 27528)
        self.assertEqual(lx["upload_payload_bytes"], 96 + 2 * p)
        self.assertEqual(lx["download_payload_bytes"], p)
        self.assertEqual(lx["strip_buffer_traffic_saved_planes"], 2)
        self.assertEqual(lx["spill_conditional_traffic_bytes"], 2 * p)
        self.assertEqual(lx["logical_planes_if_spill_to_memory"], 14)
        self.assertEqual([ph["phase"] for ph in lx["phases"]],
                         ["A1_horizontal_strip",
                          "A2_vertical_forward_checkpoint",
                          "B1_horizontal_recompute",
                          "B23_fused_forward_backward"])
        self.assertEqual(lx["phases"][-1],
                         {"phase": "B23_fused_forward_backward",
                          "read_planes": 2, "write_planes": 1,
                          "total_planes": 3})
        self.assertIn("B2 forward recompute", lx["fusion"])
        self.assertTrue(lx["model_only"] and lx["not_dram_measurement"])
        self.assertFalse(lx["measured"])
        scm = lx["spill_conditional_traffic_model"]
        self.assertTrue(scm["conditional"])
        self.assertFalse(scm["measured"])
        self.assertEqual(scm["write_bytes_under_condition"], p)
        self.assertEqual(scm["read_bytes_under_condition"], p)
        self.assertEqual(scm["write_read_total_bytes_under_condition"], 2 * p)
        self.assertEqual(scm["planes_under_condition"], 2)
        self.assertEqual(scm["effective_logical_planes_under_condition"], 14)
        self.assertIsNone(scm["partial_spill_traffic_bytes"])
        self.assertIn("complete single write",
                      scm["condition"])

        la = iir12.local_array_model(167, 37, 341)
        self.assertTrue(la["model_only"] and not la["measured"])
        self.assertFalse(la["verified_on_device"])
        self.assertEqual(la["strip_count"], 3)
        self.assertEqual(la["last_strip_rows"], 7)
        self.assertEqual(la["rows_per_strip"], [167, 167, 7])
        self.assertEqual(la["lines"], 111)
        self.assertEqual(la["effective_column_channels"], 111)
        self.assertEqual(la["b23_dispatches_per_strip"], 1)
        self.assertEqual(la["b23_dispatch_count"], 3)
        self.assertEqual(la["workgroups_per_b23"], 2)
        self.assertEqual(la["launched_invocations_per_b23"], 128)
        self.assertEqual(la["idle_launched_invocations_per_b23"], 17)
        self.assertEqual(la["p_bytes"], p)
        self.assertEqual(la["declared_array_elements"], 167)
        self.assertEqual(la["declared_bytes_per_invocation"], 668)
        self.assertEqual(la["used_bytes_per_invocation"], 668)
        self.assertEqual(la["workgroup_size"], 64)
        self.assertEqual(la["declared_bytes_per_workgroup"], 42752)
        self.assertEqual(la["used_bytes_per_workgroup"], 42752)
        self.assertEqual(la["declared_bytes_all_invocations"], 74148)
        self.assertEqual(la["declared_bytes_effective_lines"], 74148)
        self.assertEqual(la["declared_bytes_launched_per_b23"], 85504)
        self.assertEqual(la["declared_bytes_idle_per_b23"], 11356)
        self.assertEqual(la["declared_bytes_all_strips_launched_sum"], 256512)
        self.assertEqual(la["declared_bytes_all_strips_effective_sum"], 222444)
        self.assertEqual(la["declared_bytes_all_strips_idle_sum"], 34068)
        self.assertEqual(la["used_rows_bytes_launched_per_b23_max_rows"],
                         85504)
        self.assertEqual(la["used_rows_bytes_effective_per_b23_max_rows"],
                         74148)
        self.assertEqual(la["used_rows_bytes_idle_per_b23_max_rows"], 11356)
        self.assertEqual(la["used_rows_bytes_launched_all_strips"], 174592)
        self.assertEqual(la["used_rows_bytes_effective_all_strips"], p)
        self.assertEqual(la["used_rows_bytes_idle_all_strips"], 23188)
        self.assertEqual(len(la["strips"]), 3)
        self.assertEqual([s["rows"] for s in la["strips"]], [167, 167, 7])
        self.assertEqual([s["is_tail"] for s in la["strips"]],
                         [False, False, True])
        self.assertTrue(all(s["b23_dispatches"] == 1
                            and s["workgroups_launched"] == 2
                            and s["invocations_launched"] == 128
                            and s["effective_column_channels"] == 111
                            and s["idle_launched_invocations"] == 17
                            for s in la["strips"]))
        self.assertEqual([s["effective_fstrip_elements"]
                          for s in la["strips"]],
                         [111 * 167, 111 * 167, 111 * 7])
        self.assertEqual([s["effective_fstrip_bytes"]
                          for s in la["strips"]],
                         [74148, 74148, 3108])
        self.assertEqual([s["used_rows_bytes_launched"]
                          for s in la["strips"]],
                         [85504, 85504, 3584])
        self.assertEqual([s["used_rows_bytes_effective"]
                          for s in la["strips"]],
                         [74148, 74148, 3108])
        self.assertEqual([s["used_rows_bytes_idle"]
                          for s in la["strips"]],
                         [11356, 11356, 476])
        self.assertEqual(
            [s["spill_write_read_bytes_under_complete_write_read_once"]
             for s in la["strips"]],
            [148296, 148296, 6216])
        self.assertEqual(la["fstrip_elements_total"], 37 * 3 * 341)
        self.assertEqual(la["fstrip_bytes_total"], p)
        self.assertTrue(la["fstrip_bytes_equals_p"])
        self.assertEqual(la["strip_buffer_bytes"], 74148)
        self.assertEqual(la["spill_conditional_write_read_bytes"], 2 * p)
        self.assertIn("complete single write+read",
                      la["spill_conditional_write_read_bytes_condition"])
        self.assertEqual(la["spill_conditional_planes"], 2)
        self.assertEqual(la["logical_planes_without_spill"], 12)
        self.assertEqual(la["logical_planes_if_spilled_to_memory"], 14)
        self.assertIn("complete single write+read",
                      la["logical_planes_if_spilled_to_memory_condition"])
        self.assertTrue(la["spill_cancels_logical_saving"])
        self.assertIn("complete single write+read",
                      la["spill_cancels_logical_saving_condition"])
        self.assertIn("complete single write+read", la["spill_condition"])
        sm = la["spill_model"]
        self.assertTrue(sm["conditional"])
        self.assertFalse(sm["measured"])
        self.assertEqual(sm["write_bytes_under_condition"], p)
        self.assertEqual(sm["read_bytes_under_condition"], p)
        self.assertEqual(sm["write_read_total_bytes_under_condition"], 2 * p)
        self.assertEqual(sm["planes_under_condition"], 2)
        self.assertEqual(sm["effective_logical_planes_under_condition"], 14)
        self.assertTrue(sm["cancels_2p_logical_saving_under_condition"])
        self.assertEqual(sm["per_strip_write_bytes_under_condition"],
                         [74148, 74148, 3108])
        self.assertEqual(sm["per_strip_write_read_bytes_under_condition"],
                         [148296, 148296, 6216])
        self.assertEqual(sm["register_resident_extra_traffic_bytes"], 0)
        self.assertIsNone(sm["partial_spill_traffic_bytes"])
        dr = la["device_resident_model"]
        self.assertTrue(dr["conditional"])
        self.assertFalse(dr["measured"])
        self.assertFalse(dr["in_vkdevicememory_stats"])
        fixed = dr["if_fixed_array_materialized"]
        self.assertEqual(fixed["per_b23_dispatch_launched_bytes"], 85504)
        self.assertEqual(fixed["per_b23_dispatch_effective_bytes"], 74148)
        self.assertEqual(fixed["per_b23_dispatch_idle_bytes"], 11356)
        self.assertEqual(fixed["max_concurrent_per_b23_dispatch_bytes"],
                         85504)
        self.assertEqual(fixed["all_b23_dispatches_launched_sum_bytes"],
                         256512)
        self.assertEqual(fixed["all_b23_dispatches_effective_sum_bytes"],
                         222444)
        self.assertEqual(fixed["all_b23_dispatches_idle_sum_bytes"], 34068)
        used_only = dr["if_used_rows_only"]
        self.assertEqual(
            used_only["per_b23_dispatch_launched_bytes_max_rows"], 85504)
        self.assertEqual(
            used_only["per_b23_dispatch_effective_bytes_max_rows"], 74148)
        self.assertEqual(
            used_only["per_b23_dispatch_idle_bytes_max_rows"], 11356)
        self.assertEqual(used_only["max_concurrent_per_b23_dispatch_bytes"],
                         85504)
        self.assertEqual(used_only["tail_strip_launched_bytes"], 3584)
        self.assertEqual(used_only["tail_strip_effective_bytes"], 3108)
        self.assertEqual(used_only["tail_strip_idle_bytes"], 476)
        self.assertEqual(used_only["all_b23_dispatches_launched_sum_bytes"],
                         174592)
        self.assertEqual(used_only["all_b23_dispatches_effective_sum_bytes"],
                         p)
        self.assertEqual(used_only["all_b23_dispatches_idle_sum_bytes"],
                         23188)
        self.assertTrue(la["local_memory_not_in_stats"])
        self.assertFalse(la["shared_memory_used"])
        self.assertFalse(la["cross_workgroup_sync_used"])
        self.assertEqual(la["in_shader_barriers"], 0)
        rr = la["register_risk"]
        self.assertTrue(rr["model_only"] and not rr["measured"])
        self.assertEqual(rr["f32_array_registers_if_no_spill"], 167)
        self.assertEqual(rr["assumed_max_registers_per_thread"], 255)
        self.assertEqual(rr["array_register_fraction_of_limit"],
                         round(167 / 255.0, 6))
        self.assertEqual(rr["illustrative_workgroups_per_sm"], 5)
        self.assertEqual(rr["illustrative_active_threads_per_sm"], 320)
        self.assertEqual(rr["illustrative_occupancy_fraction"],
                         round(320 / 1536.0, 6))
        self.assertEqual(rr["effective_column_channels"], 111)
        self.assertEqual(rr["workgroups_per_b23"], 2)
        self.assertEqual(rr["launched_invocations_per_b23"], 128)
        self.assertEqual(rr["idle_launched_invocations_per_b23"], 17)
        self.assertEqual(rr["b23_dispatches_per_strip"], 1)
        self.assertEqual(rr["b23_dispatch_count"], 3)
        self.assertEqual(rr["illustrative_single_dispatch_threads"], 128)
        self.assertEqual(
            rr["illustrative_single_dispatch_occupancy_if_one_sm_fraction"],
            round(128 / 1536.0, 6))
        self.assertEqual(
            rr["illustrative_single_workgroup_occupancy_fraction"],
            round(64 / 1536.0, 6))

        la64 = iir12.local_array_model(64, 37, 341)
        self.assertEqual(la64["strip_count"], 6)
        self.assertEqual(la64["last_strip_rows"], 21)
        self.assertEqual(la64["effective_column_channels"], 111)
        self.assertEqual(la64["workgroups_per_b23"], 2)
        self.assertEqual(la64["launched_invocations_per_b23"], 128)
        self.assertEqual(la64["idle_launched_invocations_per_b23"], 17)
        self.assertEqual(la64["b23_dispatch_count"], 6)
        self.assertEqual(la64["rows_per_strip"], [64, 64, 64, 64, 64, 21])
        self.assertEqual(la64["declared_bytes_per_invocation"], 668)
        self.assertEqual(la64["used_bytes_per_invocation"], 256)
        self.assertEqual(la64["used_rows_bytes_launched_per_b23_max_rows"],
                         32768)
        self.assertEqual(la64["used_rows_bytes_effective_per_b23_max_rows"],
                         28416)
        self.assertEqual(la64["used_rows_bytes_idle_per_b23_max_rows"], 4352)
        self.assertEqual(la64["strips"][-1]["used_rows_bytes_launched"],
                         10752)
        self.assertEqual(la64["strips"][-1]["used_rows_bytes_effective"],
                         9324)
        self.assertEqual(la64["strips"][-1]["used_rows_bytes_idle"], 1428)
        self.assertEqual(la64["spill_conditional_write_read_bytes"], 2 * p)
        with self.assertRaises(ValueError):
            iir12.local_array_model(168, 37, 341)

        la_target = iir12.local_array_model(167, 7008, 4672)
        self.assertEqual(la_target["p_bytes"], 392896512)
        self.assertEqual(la_target["strip_count"], 28)
        self.assertEqual(la_target["last_strip_rows"], 163)
        self.assertEqual(la_target["effective_column_channels"], 21024)
        self.assertEqual(la_target["workgroups_per_b23"], 329)
        self.assertEqual(la_target["launched_invocations_per_b23"], 21056)
        self.assertEqual(la_target["idle_launched_invocations_per_b23"], 32)
        self.assertEqual(la_target["b23_dispatch_count"], 28)
        self.assertEqual(la_target["declared_bytes_launched_per_b23"],
                         14065408)
        self.assertEqual(la_target["declared_bytes_effective_lines"],
                         14044032)
        self.assertEqual(la_target["declared_bytes_idle_per_b23"], 21376)
        self.assertEqual(la_target["fstrip_bytes_total"], 392896512)
        self.assertTrue(la_target["fstrip_bytes_equals_p"])
        self.assertEqual(la_target["strips"][-1]["effective_fstrip_bytes"],
                         13707648)
        self.assertEqual(
            la_target["strips"][-1]["used_rows_bytes_launched"], 13728512)
        self.assertEqual(
            la_target["strips"][-1]["used_rows_bytes_effective"], 13707648)
        self.assertEqual(
            la_target["strips"][-1]["used_rows_bytes_idle"], 20864)
        self.assertEqual(
            la_target["spill_model"]["per_strip_write_read_bytes_under_condition"][0],
                         28088064)
        self.assertEqual(
            la_target["spill_model"]["per_strip_write_read_bytes_under_condition"][-1],
                         27415296)
        self.assertEqual(
            la_target["device_resident_model"]["if_fixed_array_materialized"]
            ["max_concurrent_per_b23_dispatch_bytes"], 14065408)
        self.assertEqual(
            la_target["device_resident_model"]["if_used_rows_only"]
            ["tail_strip_launched_bytes"], 13728512)
        self.assertEqual(la_target["used_rows_bytes_launched_all_strips"],
                         393494528)
        self.assertEqual(la_target["used_rows_bytes_effective_all_strips"],
                         392896512)
        self.assertEqual(la_target["used_rows_bytes_idle_all_strips"], 598016)
        self.assertEqual(la_target["spill_conditional_write_read_bytes"],
                         785793024)
        self.assertEqual(la_target["declared_bytes_all_invocations"],
                         14044032)

        for mode in ("full", "stream", "fused"):
            stats = _synthetic_stats(mode)
            result = iir12.validate_measured_stats(stats, mode)
            self.assertEqual(set(result), {"model", "measured"})
            self.assertEqual(result["measured"]["elapsed_ms"], 1.0)
            expected_commands = {"full": 2, "stream": 15, "fused": 12}[mode]
            self.assertEqual(result["model"]["expected_commands"],
                             expected_commands)
            self.assertEqual(result["model"]["expected_barriers"],
                             expected_commands + 3)
            self.assertEqual(
                result["model"]["logical_traffic"]["logical_full_plane_planes"],
                {"full": 9, "stream": 14, "fused": 12}[mode])
        # Full/stream validation matches the reused DIR-11 interface.
        for mode in ("full", "stream"):
            stats = _synthetic_stats(mode)
            a = iir12.validate_measured_stats(stats, mode)
            b = iir11.validate_measured_stats(stats, mode)
            self.assertEqual(a["model"]["expected_commands"],
                             b["model"]["expected_commands"])
            self.assertEqual(a["measured"], b["measured"])

        def reject(mode, mutator):
            bad = _synthetic_stats(mode)
            mutator(bad)
            with self.assertRaises(ValueError):
                iir12.validate_measured_stats(bad, mode)

        # Fused stats must report 4*N commands, not stream 5*N or full 2.
        for wrong in (2, 15, 13):
            reject("fused", lambda s, v=wrong: s.__setitem__(
                "commands", v))
        reject("fused", lambda s: s.__setitem__("barriers", 16))
        reject("fused", lambda s: s.__setitem__("mode", "stream"))
        reject("fused", lambda s: s.__setitem__("verification_surface",
                                                "state_readback"))
        reject("fused", lambda s: s.__setitem__("input_format", "IIR10OU1"))
        reject("fused", lambda s: s.__setitem__("lines", s["lines"] + 1))
        reject("fused", lambda s: s.__setitem__("fused_fma", False))
        reject("fused", lambda s: s.__setitem__("fused_fma", 1))
        reject("fused", lambda s: s.__setitem__("active_mask", 3))
        reject("fused", lambda s: s.__setitem__("active_mask", True))
        for key in ("commands", "barriers", "submissions",
                    "allocation_count", "output_count"):
            reject("fused", lambda s, k=key: s.__setitem__(k, True))
        for elapsed in (float("nan"), float("inf"), -float("inf"),
                        True, False, 0, 0.0, -1.0):
            reject("fused", lambda s, v=elapsed: s["timing"].__setitem__(
                "elapsed_ms", v))
        reject("fused", lambda s: s["timing"].__setitem__("boundary", "other"))
        reject("fused", lambda s: s["timing"].pop("boundary"))
        reject("fused", lambda s: s.__setitem__("heaps", []))
        reject("fused", lambda s: s.__setitem__("heaps", "not-a-list"))

        # Debug/log allocations or extra fused VkBuffers are rejected.
        bad = _synthetic_stats("full")
        bad["allocs"].append({"purpose": "vertical_forward_debug",
                              "requested_bytes": p, "allocation_bytes": p,
                              "device_local": True})
        with self.assertRaises(ValueError):
            iir12.validate_measured_stats(bad, "full")
        bad = _synthetic_stats("stream")
        bad["allocs"].append({"purpose": "backward_carry_log",
                              "requested_bytes": 5328,
                              "allocation_bytes": 5328,
                              "device_local": True})
        with self.assertRaises(ValueError):
            iir12.validate_allocations("stream", bad["allocs"])
        bad = _synthetic_stats("fused")
        bad["allocs"].append({"purpose": "fstrip_plane",
                              "requested_bytes": p, "allocation_bytes": p,
                              "device_local": True})
        with self.assertRaises(ValueError):
            iir12.validate_allocations("fused", bad["allocs"])
        bad = _synthetic_stats("fused")
        bad["allocs"][0]["requested_bytes"] = True
        with self.assertRaises(ValueError):
            iir12.validate_allocations("fused", bad["allocs"])
        bad = _synthetic_stats("fused")
        bad["allocs"][0]["allocation_bytes"] = True
        with self.assertRaises(ValueError):
            iir12.validate_allocations("fused", bad["allocs"])
        bad = _synthetic_stats("fused")
        bad["allocs"][0]["device_local"] = False
        with self.assertRaises(ValueError):
            iir12.validate_allocations("fused", bad["allocs"])

    def test_schedule_barriers_order_fused_counterexamples(self):
        full = iir12.schedule_model("full", 37, 341, 167)
        self.assertEqual((full["commands"], full["barriers"],
                          full["submissions"]), (2, 5, 1))
        self.assertIs(full["cross_workgroup_sync"], False)
        self.assertIs(type(full["in_shader_barriers"]), int)
        self.assertEqual(full["in_shader_barriers"], 0)
        self.assertTrue(iir12.validate_schedule(full)["ok"])

        stream = iir12.schedule_model("stream", 37, 341, 167)
        self.assertEqual((stream["strip_count"], stream["commands"],
                          stream["barriers"]), (3, 15, 18))
        self.assertIs(stream["cross_workgroup_sync"], False)
        self.assertIs(type(stream["in_shader_barriers"]), int)
        self.assertEqual(stream["in_shader_barriers"], 0)
        self.assertTrue(iir12.validate_schedule(stream)["ok"])
        self.assertEqual(iir12.schedule_model("stream", 37, 341, 64)[
            "commands"], 30)

        fused = iir12.schedule_model("fused", 37, 341, 167)
        self.assertEqual((fused["strip_count"], fused["commands"],
                          fused["barriers"], fused["submissions"]),
                         (3, 12, 15, 1))
        self.assertEqual(fused["barrier_breakdown"], {
            "upload_to_compute": 1, "inter_command": 12,
            "compute_to_transfer": 1, "transfer_to_host": 1,
        })
        self.assertEqual(fused["timing_boundary"], iir12.TIMING_BOUNDARY)
        self.assertIs(fused["cross_workgroup_sync"], False)
        self.assertIs(type(fused["in_shader_barriers"]), int)
        self.assertEqual(fused["in_shader_barriers"], 0)
        self.assertEqual([s["phase"] for s in fused["steps"]], [
            "A1_horizontal_strip", "A2_vertical_forward_checkpoint",
            "A1_horizontal_strip", "A2_vertical_forward_checkpoint",
            "A1_horizontal_strip", "A2_vertical_forward_checkpoint",
            "B1_horizontal_recompute", "B23_fused_forward_backward",
            "B1_horizontal_recompute", "B23_fused_forward_backward",
            "B1_horizontal_recompute", "B23_fused_forward_backward",
        ])
        self.assertEqual(fused["steps"][4]["rows"], 7)  # tail strip A1
        self.assertEqual(fused["steps"][5]["rows"], 7)  # tail strip A2
        self.assertEqual(fused["steps"][7]["strip"], 2)
        self.assertEqual(fused["steps"][7]["rows"], 7)  # tail B23
        self.assertEqual(fused["steps"][-1]["strip"], 0)
        self.assertEqual(fused["steps"][-1]["rows"], 167)
        self.assertTrue(all(s["barrier_before"] for s in fused["steps"]))
        res = iir12.validate_schedule(fused)
        self.assertTrue(res["ok"], res["errors"])
        self.assertEqual(res["tail"], {"strip": 2, "rows": 7})

        fused64 = iir12.schedule_model("fused", 37, 341, 64)
        self.assertEqual((fused64["strip_count"], fused64["commands"],
                          fused64["barriers"]), (6, 24, 27))
        self.assertTrue(iir12.validate_schedule(fused64)["ok"])
        single = iir12.schedule_model("fused", 5, 8, 8)
        self.assertEqual((single["strip_count"], single["commands"],
                          single["barriers"]), (1, 4, 7))
        self.assertTrue(iir12.validate_schedule(single)["ok"])
        with self.assertRaises(ValueError):
            iir12.schedule_model("fused", 37, 341, 168)
        bad_over = copy.deepcopy(fused)
        bad_over["strip_rows"] = 168
        res = iir12.validate_schedule(bad_over)
        self.assertFalse(res["ok"])
        self.assertIn("fused_strip_rows_above_167", res["errors"])

        # I1: strict sync-field checks (missing/True/1/wrong type rejected).
        for raw_mode in ("full", "stream"):
            raw = iir11.schedule_model(raw_mode, 37, 341, 167)
            res = iir12.validate_schedule(raw)
            self.assertFalse(res["ok"], raw_mode)
            self.assertIn("missing_cross_workgroup_sync", res["errors"])
            self.assertIn("missing_in_shader_barriers", res["errors"])
        for field, code in (
                ("cross_workgroup_sync", "missing_cross_workgroup_sync"),
                ("in_shader_barriers", "missing_in_shader_barriers")):
            bad = copy.deepcopy(fused)
            del bad[field]
            res = iir12.validate_schedule(bad)
            self.assertFalse(res["ok"], field)
            self.assertIn(code, res["errors"], (field, res["errors"]))
        for field, value, code in (
                ("cross_workgroup_sync", True,
                 "cross_workgroup_sync_mismatch"),
                ("cross_workgroup_sync", 1,
                 "cross_workgroup_sync_mismatch"),
                ("cross_workgroup_sync", 0,
                 "cross_workgroup_sync_mismatch"),
                ("cross_workgroup_sync", "false",
                 "cross_workgroup_sync_mismatch"),
                ("cross_workgroup_sync", None,
                 "cross_workgroup_sync_mismatch"),
                ("in_shader_barriers", 1,
                 "in_shader_barriers_mismatch"),
                ("in_shader_barriers", True,
                 "in_shader_barriers_mismatch"),
                ("in_shader_barriers", False,
                 "in_shader_barriers_mismatch"),
                ("in_shader_barriers", 0.0,
                 "in_shader_barriers_mismatch"),
                ("in_shader_barriers", "0",
                 "in_shader_barriers_mismatch"),
                ("in_shader_barriers", None,
                 "in_shader_barriers_mismatch")):
            bad = copy.deepcopy(fused)
            bad[field] = value
            res = iir12.validate_schedule(bad)
            self.assertFalse(res["ok"], (field, value))
            self.assertIn(code, res["errors"], (field, value, res["errors"]))
        for base, field, value, code in (
                (full, "cross_workgroup_sync", True,
                 "cross_workgroup_sync_mismatch"),
                (stream, "in_shader_barriers", 1,
                 "in_shader_barriers_mismatch")):
            bad = copy.deepcopy(base)
            bad[field] = value
            res = iir12.validate_schedule(bad)
            self.assertFalse(res["ok"], (base["mode"], field))
            self.assertIn(code, res["errors"])

        # Failure counterexamples: missing barrier, order swap, tail range,
        # dependency removal, barrier count and metadata mismatches.
        bad = copy.deepcopy(fused)
        bad["steps"][0]["barrier_before"] = False
        res = iir12.validate_schedule(bad)
        self.assertFalse(res["ok"])
        self.assertTrue(any("missing_barrier" in e for e in res["errors"]))

        bad = copy.deepcopy(fused)
        bad["steps"][0]["strip"], bad["steps"][2]["strip"] = (
            bad["steps"][2]["strip"], bad["steps"][0]["strip"])
        res = iir12.validate_schedule(bad)
        self.assertFalse(res["ok"])
        self.assertTrue(any("order_or_range" in e for e in res["errors"]))

        bad = copy.deepcopy(fused)
        bad["steps"][4]["y1"] = 342
        bad["steps"][4]["rows"] = 342 - bad["steps"][4]["y0"]
        res = iir12.validate_schedule(bad)
        self.assertFalse(res["ok"])
        self.assertTrue(any("order_or_range" in e for e in res["errors"]))

        # Remove the B1->B23 dependency on the last command.
        last = fused["steps"][-1]
        b1_dep = [d for d in last["depends_on"]
                  if fused["steps"][d]["phase"] ==
                  "B1_horizontal_recompute"][0]
        bad = copy.deepcopy(fused)
        bad["steps"][-1]["depends_on"] = [
            d for d in bad["steps"][-1]["depends_on"] if d != b1_dep]
        res = iir12.validate_schedule(bad)
        self.assertFalse(res["ok"])
        self.assertTrue(any("missing_dependency" in e
                            for e in res["errors"]))

        bad = copy.deepcopy(fused)
        bad["barriers"] = bad["commands"] + 2
        res = iir12.validate_schedule(bad)
        self.assertFalse(res["ok"])
        self.assertTrue(any("barriers_field_mismatch" in e
                            for e in res["errors"]))

        bad = copy.deepcopy(fused)
        del bad["submissions"]
        res = iir12.validate_schedule(bad)
        self.assertFalse(res["ok"])
        self.assertTrue(any("submissions_mismatch" in e
                            for e in res["errors"]))
        bad = copy.deepcopy(fused)
        bad["submissions"] = True
        res = iir12.validate_schedule(bad)
        self.assertFalse(res["ok"])
        self.assertTrue(any("submissions_mismatch" in e
                            for e in res["errors"]))

        for mutator, code in (
                (lambda s: s.pop("barrier_breakdown"),
                 "barrier_breakdown_mismatch"),
                (lambda s: s["barrier_breakdown"].__setitem__(
                    "upload_to_compute", 2),
                 "barrier_breakdown_mismatch"),
                (lambda s: s["barrier_breakdown"].__setitem__(
                    "upload_to_compute", True),
                 "barrier_breakdown_mismatch"),
                (lambda s: s.pop("timing_boundary"),
                 "timing_boundary_mismatch"),
                (lambda s: s.__setitem__("timing_boundary", "short"),
                 "timing_boundary_mismatch")):
            bad = copy.deepcopy(fused)
            mutator(bad)
            res = iir12.validate_schedule(bad)
            self.assertFalse(res["ok"])
            self.assertTrue(any(code in e for e in res["errors"]),
                            (code, res["errors"]))

        bad = copy.deepcopy(fused)
        bad["steps"][1]["command"] = 999
        res = iir12.validate_schedule(bad)
        self.assertFalse(res["ok"])
        self.assertTrue(any("invalid_command_index" in e
                            for e in res["errors"]))
        bad = copy.deepcopy(fused)
        bad["steps"][1]["command"] = "bad"
        res = iir12.validate_schedule(bad)
        self.assertFalse(res["ok"])
        self.assertTrue(any("invalid_command_index" in e
                            for e in res["errors"]))
        bad = copy.deepcopy(fused)
        bad["steps"].pop()
        res = iir12.validate_schedule(bad)
        self.assertFalse(res["ok"])
        self.assertTrue(any("missing_step" in e for e in res["errors"]))
        bad = copy.deepcopy(fused)
        bad["strip_count"] = 4
        res = iir12.validate_schedule(bad)
        self.assertFalse(res["ok"])
        self.assertTrue(any("strip_count_mismatch" in e
                            for e in res["errors"]))
        bad = copy.deepcopy(fused)
        bad["last_strip_rows"] = 8
        res = iir12.validate_schedule(bad)
        self.assertFalse(res["ok"])
        self.assertTrue(any("tail_rows_mismatch" in e
                            for e in res["errors"]))
        bad = copy.deepcopy(fused)
        bad["commands"] = True
        res = iir12.validate_schedule(bad)
        self.assertFalse(res["ok"])
        self.assertTrue(any("commands_field_mismatch" in e
                            for e in res["errors"]))
        bad = copy.deepcopy(fused)
        bad["mode"] = "bogus"
        res = iir12.validate_schedule(bad)
        self.assertFalse(res["ok"])
        self.assertEqual(res["errors"], ["invalid_mode"])

    def test_fused_study_failure_conditions_and_model_scope(self):
        study = iir12.fused_study(167)
        self.assertTrue(study["model_only"])
        self.assertFalse(study["device_measured"])
        self.assertFalse(study["product_default_changed"])
        self.assertFalse(study["admission_changed"])
        self.assertEqual(study["admission_floor_mib"], 5496)
        self.assertEqual(study["five_node_scope"], iir12.FIVE_NODE_SCOPE)
        self.assertIn("requested static model only",
                      study["five_node_scope"])
        self.assertEqual(study["plan_name"], "SFFS")
        self.assertEqual(study["plan_order"],
                         ["stream", "fused", "fused", "stream"])
        self.assertEqual(study["timing_boundary"], iir12.TIMING_BOUNDARY)
        small = study["small_geometry"]
        target = study["target_geometry"]
        self.assertEqual((small["strip_count"], small["last_strip_rows"]),
                         (3, 7))
        self.assertEqual(small["p_bytes"], 151404)
        self.assertEqual(small["scratch_bytes"], 82584)
        self.assertEqual(small["state_traffic_bytes"], 27528)
        self.assertEqual((target["strip_count"], target["last_strip_rows"]),
                         (28, 163))
        self.assertEqual(target["scratch_bytes"], 28256256)
        self.assertEqual(target["state_traffic_bytes"], 68285952)
        comp = study["comparison"]
        self.assertEqual((comp["dir11_full_baseline"]["commands_small"],
                          comp["dir11_full_baseline"]["commands_target"],
                          comp["dir11_full_baseline"]["barriers_small"],
                          comp["dir11_full_baseline"]["barriers_target"],
                          comp["dir11_full_baseline"]["logical_planes"]),
                         (2, 2, 5, 5, 9))
        self.assertEqual((comp["S_unfused_stream"]["commands_small"],
                          comp["S_unfused_stream"]["commands_target"],
                          comp["S_unfused_stream"]["barriers_small"],
                          comp["S_unfused_stream"]["barriers_target"],
                          comp["S_unfused_stream"]["logical_planes"]),
                         (15, 140, 18, 143, 14))
        x = comp["F_fused_B2_B3"]
        self.assertEqual((x["commands_small"], x["commands_target"],
                          x["barriers_small"], x["barriers_target"],
                          x["logical_planes"]), (12, 112, 15, 115, 12))
        p_s = small["p_bytes"]
        p_t = target["p_bytes"]
        self.assertEqual(x["logical_bytes_small"], 12 * p_s)
        self.assertEqual(x["logical_bytes_target"], 12 * p_t)
        self.assertEqual(x["read_planes"], 7)
        self.assertEqual(x["write_planes"], 5)
        self.assertEqual(x["strip_buffer_traffic_saved_planes"], 2)
        self.assertEqual(x["state_traffic_small"], 27528)
        self.assertEqual(x["state_traffic_target"], 68285952)
        self.assertEqual(x["local_array_model_small"],
                         iir12.local_array_model(167, 37, 341))
        self.assertEqual(x["local_array_model_target"],
                         iir12.local_array_model(167, 7008, 4672))
        delta = study["delta_S_to_fused"]
        self.assertEqual(delta["commands_small"], 3)
        self.assertEqual(delta["commands_target"], 28)
        self.assertEqual(delta["barriers_small"], 3)
        self.assertEqual(delta["barriers_target"], 28)
        self.assertEqual(delta["logical_planes"], -2)
        self.assertEqual(delta["logical_bytes_small"], -2 * p_s)
        self.assertEqual(delta["logical_bytes_target"], -2 * p_t)
        self.assertEqual(delta["logical_bytes_target_mib"],
                         2 * p_t / (1 << 20))
        self.assertEqual(delta["state_traffic_delta_bytes"], 0)
        self.assertEqual(delta["vk_allocation_delta_bytes"], 0)
        am = study["allocations_model"]
        self.assertTrue(am["model_only"] and not am["measured"])
        self.assertTrue(am["stream_matches_fused_vkbuffers"])
        self.assertEqual(am["small"]["full"]["device_requested_bytes"],
                         605712)
        self.assertEqual(am["small"]["full"]["staging_requested_bytes"],
                         454320)
        self.assertEqual(am["small"]["full"]["total_requested_bytes"],
                         1060032)
        self.assertEqual(am["small"]["stream"]["device_requested_bytes"],
                         385488)
        self.assertEqual(am["small"]["stream"]["staging_requested_bytes"],
                         454320)
        self.assertEqual(am["small"]["stream"]["total_requested_bytes"],
                         839808)
        self.assertEqual(am["small"]["fused"],
                         am["small"]["stream"])
        self.assertEqual(am["target"]["stream"]["total_requested_bytes"],
                         am["target"]["fused"]["total_requested_bytes"])
        self.assertEqual(study["local_array_model"]["small"],
                         iir12.local_array_model(167, 37, 341))
        self.assertEqual(study["local_array_model"]["target"],
                         iir12.local_array_model(167, 7008, 4672))
        risk = study["register_spill_risk"]
        self.assertTrue(risk["model_only"] and not risk["measured"])
        self.assertTrue(risk["conditional"])
        self.assertIn("complete single write+read", risk["condition"])
        self.assertIn("complete single write+read",
                      risk["spill_conditional_extra_traffic_bytes_condition"])
        self.assertEqual(risk["declared_array_elements"], 167)
        self.assertEqual(risk["declared_bytes_per_invocation"], 668)
        self.assertEqual(risk["effective_column_channels"],
                         {"small": 111, "target": 21024})
        self.assertEqual(risk["workgroups_per_b23"],
                         {"small": 2, "target": 329})
        self.assertEqual(risk["launched_invocations_per_b23"],
                         {"small": 128, "target": 21056})
        self.assertEqual(risk["idle_launched_invocations_per_b23"],
                         {"small": 17, "target": 32})
        self.assertEqual(risk["b23_dispatches_per_strip"], 1)
        self.assertEqual(risk["b23_dispatch_count"],
                         {"small": 3, "target": 28})
        self.assertEqual(risk["declared_bytes_launched_per_b23"],
                         {"small": 85504, "target": 14065408})
        self.assertEqual(risk["spill_conditional_extra_traffic_bytes"],
                         {"small": 2 * p_s, "target": 2 * p_t})
        self.assertTrue(risk["spill_cancels_2p_logical_saving"])
        self.assertIn("complete single write+read",
                      risk["spill_cancels_2p_logical_saving_condition"])
        self.assertEqual(risk["logical_planes_if_spilled"], 14)
        self.assertIn("complete single write+read",
                      risk["logical_planes_if_spilled_condition"])
        self.assertTrue(risk["local_memory_absent_from_host_stats"])
        self.assertTrue(risk["requires_disassembly_or_profiler"])
        self.assertTrue(study["conditions"])
        self.assertTrue(study["falsifiers"])
        self.assertTrue(study["untested"])
        joined = " ".join(study["falsifiers"] + study["untested"])
        for phrase in ("14P", "spill", "strip_rows > 167",
                       "7008x4672", "12P"):
            self.assertIn(phrase, joined)
        self.assertTrue(any("complete single write+read" in text
                            for text in study["falsifiers"] + study["conditions"]))
        self.assertTrue(any("partial spill" in text
                            for text in study["falsifiers"]))
        self.assertEqual(iir12.dispatch_peak_study(167), study)

        failures = iir12.failure_conditions()
        for key in ("final_output", "fused_single_variable",
                    "local_array_spill", "stripped_surface",
                    "barrier_order", "low_word_accumulation",
                    "alias_sync", "model_vs_measured"):
            self.assertTrue(failures[key], key)
        spill_text = " ".join(failures["local_array_spill"])
        self.assertIn("complete single write+read", spill_text)
        self.assertIn("partial spill", spill_text)
        self.assertIn("111", spill_text)
        self.assertIn("128", spill_text)
        self.assertIn("one B23 dispatch", spill_text)
        barrier_text = " ".join(failures["barrier_order"])
        self.assertIn("cross_workgroup_sync", barrier_text)
        self.assertIn("in_shader_barriers", barrier_text)


if __name__ == "__main__":
    unittest.main()
