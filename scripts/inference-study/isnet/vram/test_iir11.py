"""Static tests for DIR-11 isolated final-output reference and model."""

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


def _bits(value: float) -> bytes:
    return struct.pack("<f", value)


def _values(count: int, seed: int, scale: float = 2.0):
    rng = random.Random(seed)
    return [iir11.f32(rng.uniform(-scale, scale)) for _ in range(count)]


def _synthetic_stats(mode: str, width=37, height=341, strip_rows=167):
    g = iir11._geometry(width, height, strip_rows)
    model = iir11.allocations(mode, width, height, strip_rows)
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
    commands = 2 if mode == "full" else 5 * g["strip_count"]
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
        "timing": {"boundary": iir11.TIMING_BOUNDARY,
                   "elapsed_ms": 1.0},
    }


class Iir11Test(unittest.TestCase):
    def test_constants_37x341_167_fssf_and_prototype_scope(self):
        self.assertEqual((iir11.WIDTH, iir11.HEIGHT), (37, 341))
        self.assertEqual(iir11.STRIPS, (167, 64))
        self.assertEqual(iir11.PRIMARY_STRIP, 167)
        self.assertEqual(iir11.MODES, ("full", "stream", "stream", "full"))
        plan = iir11.fssf_plan(167)
        self.assertTrue(plan["primary"])
        self.assertEqual(plan["strip_rows"], 167)
        self.assertEqual(plan["strip_count"], 3)
        self.assertEqual(plan["last_strip_rows"], 7)
        self.assertEqual(plan["order"], ["full", "stream", "stream", "full"])
        self.assertEqual([a["mode"] for a in plan["arms"]],
                         ["full", "stream", "stream", "full"])
        self.assertTrue(all(a["new_process"] and a["same_input"]
                            and a["downloads_only_output"]
                            for a in plan["arms"]))
        self.assertFalse(plan["product_default_changed"])
        self.assertEqual(plan["single_variable"].split(";")[0],
                         "F/S final-output stripped prototype only")
        self.assertEqual(plan["io_equivalence"]["timing_boundary"],
                         iir11.TIMING_BOUNDARY)
        for phrase in ("GPU upload copies", "final-output result copy",
                       "CPU map", "file writes", "handshake waits"):
            self.assertIn(phrase, iir11.TIMING_BOUNDARY)

    def test_input_wire_37x341_and_minimal_final_output_interface(self):
        case = iir11.input_arrays()  # compute=False equivalent; no CPU run
        self.assertEqual((case["width"], case["height"]), (37, 341))
        self.assertEqual(case["strip_rows"], 167)
        self.assertEqual(case["strip_count"], 3)
        n = 37 * 341 * 3
        self.assertEqual(len(case["frames"]["input"]), n)
        self.assertEqual(len(case["frames"]["old_acc"]), n)
        self.assertEqual(len([v for row in case["coefficients"]
                              for v in row]), 24)
        blob = iir11.encode_input(case)
        self.assertEqual(len(blob), 136 + 24 * 37 * 341)
        magic, version, w, h, b, flags = struct.unpack_from("<8s5I", blob, 0)
        self.assertEqual((magic, version, w, h, b, flags),
                         (b"IIR10IN1", 1, 37, 341, 167, 15))
        self.assertEqual(blob[28:40], iir11.pack_f32([0.25, 0.5, 0.75]))
        self.assertEqual(blob[40:136], iir11.pack_f32(
            [v for row in case["coefficients"] for v in row]))
        self.assertEqual(blob[136:136 + 4 * n],
                         iir11.pack_f32(case["frames"]["input"]))
        self.assertEqual(blob[136 + 4 * n:],
                         iir11.pack_f32(case["frames"]["old_acc"]))

        # Small complete CPU final-output comparison (F/S same final wire).
        small = iir11.final_case(
            width=9, height=7, strip_rows=3, seed=17)
        self.assertEqual(set(small["expected"]), {"full", "stream"})
        self.assertTrue(iir11.compare_output(
            iir11.pack_output(small["expected"]["full"]),
            small["expected"]["stream"], 9, 7)["exact"])
        out = iir11.pack_output(small["expected"]["full"])
        self.assertEqual(len(out), 9 * 7 * 3 * 4)
        self.assertEqual(iir11.unpack_output(out, 9 * 7 * 3),
                         small["expected"]["full"])
        self.assertEqual(out, iir11.pack_output(small["expected"]["stream"]))
        with self.assertRaises(ValueError):
            iir11.unpack_output(out[:-1], 9 * 7 * 3)
        with self.assertRaises(ValueError):
            iir11.unpack_output(out, 9 * 7 * 3 + 1)
        with self.assertRaises(ValueError):
            iir11.unpack_output(
                struct.pack("<f", float("inf")), 1)
        with self.assertRaises(ValueError):
            iir11.pack_output([float("nan")])
        with self.assertRaises(ValueError):
            iir11.final_case(
                width=1, height=1, strip_rows=1,
                sigmas=(0.0, 0.0, 0.0), weight=(2.0, 2.0, 2.0),
                frame=[3e38] * 3, accumulator=[0.0] * 3)
        shared = [0.25, -0.5, 0.75]
        with self.assertRaises(ValueError):
            iir11.input_arrays(
                width=1, height=1, strip_rows=1,
                frame=shared, accumulator=shared)

    def test_cpu_final_parity_tails_odd_fused_and_split(self):
        cases = [(9, 7, 3), (17, 11, 5), (18, 10, 4),
                 (1, 7, 3), (7, 1, 1)]
        for width, height, strip_rows in cases:
            with self.subTest(width=width, height=height,
                              strip_rows=strip_rows):
                case = iir11.final_case(
                    width=width, height=height, strip_rows=strip_rows,
                    seed=40 + width * 11 + height)
                self.assertTrue(iir11.compare_output(
                    iir11.pack_output(case["expected"]["full"]),
                    case["expected"]["stream"], width, height)["exact"])
                out = iir11.run_stream_output(
                    case["frames"]["input"], width, height,
                    iir11.SIGMAS, iir11.ACTIVE, iir11.WEIGHT,
                    list(case["frames"]["old_acc"]), strip_rows=strip_rows)
                self.assertTrue(iir11.compare_f32(
                    out, case["expected"]["full"])["exact"])
        # Fused and split two_prod agree on moderate normal inputs.
        frame = [iir11.f32(((i % 23) - 11) / 3.0) for i in range(4 * 3 * 3)]
        acc = [iir11.f32(((i % 17) - 8) / 5.0) for i in range(4 * 3 * 3)]
        ff = iir11.run_full_output(
            frame, 4, 3, iir11.SIGMAS, iir11.ACTIVE, iir11.WEIGHT, acc,
            fused_fma=True)
        fs = iir11.run_full_output(
            frame, 4, 3, iir11.SIGMAS, iir11.ACTIVE, iir11.WEIGHT, acc,
            fused_fma=False)
        sf = iir11.run_stream_output(
            frame, 4, 3, iir11.SIGMAS, iir11.ACTIVE, iir11.WEIGHT,
            list(acc), strip_rows=2, fused_fma=True)
        ss = iir11.run_stream_output(
            frame, 4, 3, iir11.SIGMAS, iir11.ACTIVE, iir11.WEIGHT,
            list(acc), strip_rows=2, fused_fma=False)
        self.assertTrue(iir11.compare_f32(ff, fs)["exact"])
        self.assertTrue(iir11.compare_f32(sf, ff)["exact"])
        self.assertTrue(iir11.compare_f32(ss, fs)["exact"])
        self.assertTrue(iir11.compare_f32(sf, ss)["exact"])

    def test_low_word_boundary_accumulation_and_failure_counterexamples(self):
        # Low word at the binary32 rounding boundary changes the high word.
        lo = iir11.f32(math.ldexp(1.0, -24))
        half = (iir11.f32(1.0), lo)
        step = (iir11.f32(0.0), lo)
        crossed = iir11._df_add(half, step)
        self.assertEqual(_bits(crossed[0]),
                         _bits(iir11.f32(1.0 + math.ldexp(1.0, -23))))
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
        stepmix = iir11.mix_accumulate(iir11.f32(-1.0), b, a)
        self.assertEqual(_bits(stepmix), _bits(0.0))
        self.assertNotEqual(_bits(stepmix), _bits(-0.0))
        fused = iir11.f32(a * b - 1.0)
        self.assertEqual(_bits(fused),
                         _bits(iir11.f32(-math.ldexp(1.0, -46))))
        self.assertNotEqual(_bits(fused), _bits(stepmix))

        # Low-word drop faults are detectable in state traces and final output
        # faults are rejected by exact comparison on small edge cases.
        width, height, strip_rows = 7, 5, 2
        n = width * height * 3
        frame = _values(n, 303)
        acc = _values(n, 404)
        good = iir11.run_full_output(
            frame, width, height, iir11.SIGMAS, iir11.ACTIVE,
            iir11.WEIGHT, acc)
        for fault in ("reset_state_at_strip", "tail_one_row_short",
                      "forward_into_old_acc"):
            bad = iir11.run_stream_output(
                frame, width, height, iir11.SIGMAS, iir11.ACTIVE,
                iir11.WEIGHT, list(acc), strip_rows=strip_rows, fault=fault)
            self.assertFalse(iir11.compare_f32(bad, good)["exact"], fault)

        width, height, strip_rows = 3, 12, 4
        n = width * height * 3
        frame = _values(n, 501)
        acc = _values(n, 502)
        good = iir11._run_checkpoint_component(
            frame, width, height, iir11.SIGMAS, iir11.ACTIVE,
            iir11.WEIGHT, list(acc), strip_rows=strip_rows)
        for fault, key in (
                ("drop_forward_state_lo", "forward_checkpoints"),
                ("drop_backward_carry_lo", "backward_carry_states")):
            bad = iir11._run_checkpoint_component(
                frame, width, height, iir11.SIGMAS, iir11.ACTIVE,
                iir11.WEIGHT, list(acc), strip_rows=strip_rows, fault=fault)
            flat_bad = [v for state in bad[key] for v in state]
            flat_good = [v for state in good[key] for v in state]
            cmp = iir11.compare_f32(flat_bad, flat_good)
            self.assertFalse(cmp["exact"], fault)
            self.assertGreater(cmp["mismatch_count"], 0)

    def test_allocations_logical_traffic_and_model_vs_measured(self):
        f = iir11.allocations("full", 37, 341, 167)
        s = iir11.allocations("stream", 37, 341, 167)
        p = 37 * 341 * 12
        self.assertEqual(f["requested_bytes"], [
            96, p, p, p, p, 302912, 151408])
        self.assertEqual(s["requested_bytes"], [
            96, p, p, 74148, 5328, 444, 2664, 302912, 151408])
        self.assertEqual(f["total_requested_bytes"], 1060032)
        self.assertEqual(s["total_requested_bytes"], 839808)
        self.assertEqual(f["scratch_requested_bytes"], 2 * p)
        self.assertEqual(s["scratch_requested_bytes"], 82584)
        self.assertNotIn("vertical_forward_debug",
                         [e["purpose"] for e in f["entries"]])
        self.assertNotIn("vertical_backward_debug",
                         [e["purpose"] for e in f["entries"]])
        self.assertNotIn("backward_carry_log",
                         [e["purpose"] for e in s["entries"]])
        self.assertNotIn("forward_checkpoints",
                         [e["purpose"] for e in f["entries"]])
        self.assertTrue(f["model_only"] and not f["measured"])
        self.assertTrue(s["model_only"] and not s["measured"])

        eq = iir11.io_equivalence(37, 341, 167)
        self.assertTrue(eq["full_matches_stream_upload_staging"])
        self.assertTrue(eq["full_matches_stream_readback_staging"])
        self.assertEqual(eq["output_format"], "raw_f32_le")
        self.assertEqual(eq["full_readback_arrays"], ["output"])
        self.assertEqual(eq["stream_readback_arrays"], ["output"])
        self.assertEqual(eq["handshake"],
                         ["DIR10_READY", "G", "DIR10_DRAINED", "X"])
        self.assertEqual(eq["verification_surface"], "none")

        lf = iir11.logical_traffic("full", 37, 341, 167)
        ls = iir11.logical_traffic("stream", 37, 341, 167)
        self.assertEqual((lf["read_planes"], lf["write_planes"],
                          lf["logical_full_plane_planes"]), (5, 4, 9))
        self.assertEqual((ls["read_planes"], ls["write_planes"],
                          ls["logical_full_plane_planes"]), (8, 6, 14))
        self.assertEqual(lf["logical_full_plane_bytes"], 9 * p)
        self.assertEqual(ls["logical_full_plane_bytes"], 14 * p)
        self.assertEqual(lf["state_traffic_bytes"], 0)
        self.assertEqual(ls["state_traffic_bytes"], 27528)
        self.assertEqual(lf["upload_payload_bytes"], 96 + 2 * p)
        self.assertEqual(ls["upload_payload_bytes"], 96 + 2 * p)
        self.assertEqual(lf["download_payload_bytes"], p)
        self.assertEqual(ls["download_payload_bytes"], p)
        self.assertTrue(lf["model_only"] and lf["not_dram_measurement"])
        self.assertTrue(ls["model_only"] and ls["not_dram_measurement"])
        self.assertEqual(ls["removed_verification_surface"][
            "carry_log_bytes"], 5328)

        for mode in ("full", "stream"):
            stats = _synthetic_stats(mode)
            result = iir11.validate_measured_stats(stats, mode)
            self.assertEqual(set(result), {"model", "measured"})
            self.assertEqual(result["measured"]["elapsed_ms"], 1.0)
            self.assertEqual(result["model"]["expected_commands"],
                             2 if mode == "full" else 15)
        # Debug/log allocations and altered readback fields are rejected.
        bad = _synthetic_stats("full")
        bad["allocs"].append({"purpose": "vertical_forward_debug",
                              "requested_bytes": p, "allocation_bytes": p,
                              "device_local": True})
        with self.assertRaises(ValueError):
            iir11.validate_measured_stats(bad, "full")
        bad = _synthetic_stats("stream")
        bad["allocs"].append({"purpose": "backward_carry_log",
                              "requested_bytes": 5328,
                              "allocation_bytes": 5328,
                              "device_local": True})
        with self.assertRaises(ValueError):
            iir11.validate_allocations("stream", bad["allocs"])
        bad = _synthetic_stats("stream")
        bad["verification_surface"] = "state_readback"
        with self.assertRaises(ValueError):
            iir11.validate_measured_stats(bad, "stream")

        def reject(mutator):
            bad = _synthetic_stats("stream")
            mutator(bad)
            with self.assertRaises(ValueError):
                iir11.validate_measured_stats(bad, "stream")

        for elapsed in (float("nan"), float("inf"), -float("inf"),
                        True, False, 0, 0.0, -1.0):
            reject(lambda s, v=elapsed: s["timing"].__setitem__(
                "elapsed_ms", v))
        reject(lambda s: s["timing"].__setitem__("boundary", "other"))
        reject(lambda s: s["timing"].pop("boundary"))
        reject(lambda s: s.__setitem__("heaps", []))
        reject(lambda s: s.__setitem__("heaps", "not-a-list"))
        reject(lambda s: s.__setitem__("input_format", "IIR10OU1"))
        reject(lambda s: s.__setitem__("lines", s["lines"] + 1))
        reject(lambda s: s.__setitem__("fused_fma", False))
        reject(lambda s: s.__setitem__("fused_fma", 1))
        reject(lambda s: s.__setitem__("active_mask", 3))
        reject(lambda s: s.__setitem__("active_mask", True))
        for key in ("commands", "barriers", "submissions",
                    "allocation_count", "output_count"):
            reject(lambda s, k=key: s.__setitem__(k, True))
        bad = _synthetic_stats("full")
        bad["allocs"][0]["requested_bytes"] = True
        with self.assertRaises(ValueError):
            iir11.validate_allocations("full", bad["allocs"])
        bad = _synthetic_stats("full")
        bad["allocs"][0]["allocation_bytes"] = True
        with self.assertRaises(ValueError):
            iir11.validate_allocations("full", bad["allocs"])

    def test_schedule_barriers_order_and_failure_counterexamples(self):
        full = iir11.schedule_model("full", 37, 341, 167)
        self.assertEqual((full["commands"], full["barriers"],
                          full["submissions"]), (2, 5, 1))
        self.assertEqual([s["phase"] for s in full["steps"]],
                         ["horizontal_full", "vertical_full"])
        self.assertTrue(iir11.validate_schedule(full)["ok"])

        stream = iir11.schedule_model("stream", 37, 341, 167)
        self.assertEqual((stream["strip_count"], stream["commands"],
                          stream["barriers"]), (3, 15, 18))
        self.assertEqual(stream["submissions"], 1)
        self.assertEqual(stream["barrier_breakdown"], {
            "upload_to_compute": 1, "inter_command": 15,
            "compute_to_transfer": 1, "transfer_to_host": 1,
        })
        self.assertEqual(stream["timing_boundary"], iir11.TIMING_BOUNDARY)
        self.assertEqual(stream["steps"][0]["phase"], "A1_horizontal_strip")
        self.assertEqual(stream["steps"][1]["phase"],
                         "A2_vertical_forward_checkpoint")
        self.assertEqual(stream["steps"][-1]["phase"],
                         "B3_vertical_backward_accumulate")
        self.assertEqual(stream["steps"][-1]["strip"], 0)
        self.assertEqual(stream["steps"][-1]["rows"], 167)
        self.assertEqual(stream["steps"][4]["rows"], 7)  # tail strip A1
        self.assertTrue(all(s["barrier_before"] for s in stream["steps"]))
        self.assertTrue(iir11.validate_schedule(stream)["ok"])
        self.assertEqual(iir11.schedule_model("stream", 37, 341, 64)[
            "commands"], 30)
        self.assertEqual(iir11.schedule_model("stream", 37, 341, 64)[
            "barriers"], 33)

        # Failure counterexamples: missing barrier, order swap, tail range,
        # dependency removal and barrier-count mismatch.
        bad = copy.deepcopy(stream)
        bad["steps"][0]["barrier_before"] = False
        res = iir11.validate_schedule(bad)
        self.assertFalse(res["ok"])
        self.assertTrue(any("missing_barrier" in e for e in res["errors"]))

        bad = copy.deepcopy(stream)
        bad["steps"][0]["strip"], bad["steps"][2]["strip"] = (
            bad["steps"][2]["strip"], bad["steps"][0]["strip"])
        res = iir11.validate_schedule(bad)
        self.assertFalse(res["ok"])
        self.assertTrue(any("order_or_range" in e for e in res["errors"]))

        bad = copy.deepcopy(stream)
        bad["steps"][4]["y1"] = 342
        bad["steps"][4]["rows"] = 342 - bad["steps"][4]["y0"]
        res = iir11.validate_schedule(bad)
        self.assertFalse(res["ok"])
        self.assertTrue(any("order_or_range" in e for e in res["errors"]))

        bad = copy.deepcopy(stream)
        bad["steps"][-1]["depends_on"] = [
            d for d in bad["steps"][-1]["depends_on"] if d != 13]
        res = iir11.validate_schedule(bad)
        self.assertFalse(res["ok"])
        self.assertTrue(any("missing_dependency" in e
                            for e in res["errors"]))

        bad = copy.deepcopy(stream)
        bad["barriers"] = bad["commands"] + 2
        res = iir11.validate_schedule(bad)
        self.assertFalse(res["ok"])
        self.assertTrue(any("barriers_field_mismatch" in e
                            for e in res["errors"]))

        bad = copy.deepcopy(stream)
        del bad["submissions"]
        res = iir11.validate_schedule(bad)
        self.assertFalse(res["ok"])
        self.assertTrue(any("submissions_mismatch" in e
                            for e in res["errors"]))
        bad = copy.deepcopy(stream)
        bad["submissions"] = True
        res = iir11.validate_schedule(bad)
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
            bad = copy.deepcopy(stream)
            mutator(bad)
            res = iir11.validate_schedule(bad)
            self.assertFalse(res["ok"])
            self.assertTrue(any(code in e for e in res["errors"]),
                            (code, res["errors"]))

        bad = copy.deepcopy(stream)
        bad["steps"][1]["command"] = 999
        res = iir11.validate_schedule(bad)
        self.assertFalse(res["ok"])
        self.assertTrue(any("invalid_command_index" in e
                            for e in res["errors"]))
        bad = copy.deepcopy(stream)
        bad["steps"][1]["command"] = "bad"
        res = iir11.validate_schedule(bad)
        self.assertFalse(res["ok"])
        self.assertTrue(any("invalid_command_index" in e
                            for e in res["errors"]))
        bad = copy.deepcopy(stream)
        bad["steps"].pop()
        res = iir11.validate_schedule(bad)
        self.assertFalse(res["ok"])
        self.assertTrue(any("missing_step" in e for e in res["errors"]))

    def test_dispatch_peak_study_and_falsifiers(self):
        study = iir11.dispatch_peak_study(167)
        self.assertTrue(study["model_only"])
        self.assertFalse(study["device_measured"])
        self.assertFalse(study["product_default_changed"])
        self.assertFalse(study["admission_changed"])
        self.assertTrue(study["prototype_unchanged"])
        self.assertEqual(study["five_node_scope"], iir11.FIVE_NODE_SCOPE)
        self.assertIn("requested static model only",
                      study["five_node_scope"])
        self.assertIn("no device measurement", study["five_node_scope"])
        self.assertEqual(study["admission_floor_mib"], 5496)
        target = study["target_geometry"]
        self.assertEqual(target["strip_count"], 28)
        self.assertEqual(target["scratch_bytes"], 28256256)
        self.assertEqual(target["state_traffic_bytes"], 68285952)
        self.assertEqual(study["small_geometry"]["scratch_bytes"], 82584)
        by = {c["name"]: c for c in study["dispatch_candidates"]}
        self.assertEqual(by["F_stripped_baseline"]["commands_small"], 2)
        self.assertEqual(by["S_stripped_checkpoint_baseline"][
            "commands_small"], 15)
        self.assertEqual(by["S_stripped_checkpoint_baseline"][
            "commands_target"], 140)
        self.assertEqual(by["S_fuse_B2_B3_local_fstrip"]["commands_small"], 12)
        self.assertEqual(by["S_fuse_B2_B3_local_fstrip"]["commands_target"], 112)
        self.assertEqual(by["S_fuse_B2_B3_local_fstrip"]["logical_planes"], 12)
        self.assertEqual(by["S_fuse_B2_B3_local_fstrip"][
            "admissible_without_other_changes"], "conditional")
        self.assertFalse(by["S_full_horizontal_plane"][
            "admissible_without_other_changes"])
        self.assertEqual(by["S_full_horizontal_plane"]["extra_full_planes"], 1)
        self.assertFalse(by["S_full_forward_plane_no_B2"][
            "admissible_without_other_changes"])
        self.assertEqual(by["S_full_forward_plane_no_B2"]["commands_target"], 84)
        self.assertFalse(by["S_inline_horizontal_recompute"][
            "admissible_without_other_changes"])
        self.assertFalse(by["S_persistent_grid_sync_megakernel"][
            "admissible_without_other_changes"])
        for candidate in study["dispatch_candidates"]:
            self.assertTrue(candidate["falsifiers"])

        peaks = study["remaining_four_peaks"]
        self.assertTrue(peaks["model_only"])
        self.assertFalse(peaks["device_measured"])
        self.assertEqual(peaks["scope"], iir11.FIVE_NODE_SCOPE)
        self.assertEqual(peaks["target_node"], "mix_inter_1")
        self.assertEqual(peaks["remaining_nodes"],
                         ["apply_corr1", "mix_same_1", "mix_same_2",
                          "mix_inter_2"])
        self.assertEqual(peaks["baseline_stage_planes"], 7)
        self.assertEqual(peaks["target_streaming_only_stage_planes"], 7)
        self.assertEqual(peaks["target_local_complete_stage_planes"], 7)
        self.assertEqual(peaks["all_five_local_moves"]["co_high_remaining"],
                         ["mix_inter_1", "mix_inter_2"])
        self.assertTrue(peaks["all_five_local_moves"]["improves_below_7p"])
        P = iir11.TARGET_P_BYTES
        scratch = target["scratch_bytes"]
        self.assertEqual(peaks["all_five_local_moves"]["stage_bytes"],
                         6 * P + scratch)
        self.assertEqual(peaks["optional_early_cmy"]["co_high_remaining"],
                         ["mix_inter_1"])
        self.assertEqual(peaks["optional_early_cmy"]["stage_bytes"],
                         6 * P + scratch)
        self.assertTrue(peaks["local_gains_not_additive"])
        self.assertEqual(set(peaks["moves"]), {
            "apply_corr1", "mix_same_1", "mix_same_2", "mix_inter_2"})
        for move in peaks["moves"].values():
            self.assertTrue(move["conditions"])
            self.assertTrue(move["falsifiers"])
        self.assertTrue(peaks["falsifiers"])
        self.assertTrue(study["falsifiers"])
        failures = iir11.failure_conditions()
        for key in ("final_output", "stripped_surface", "barrier_order",
                    "low_word_accumulation", "model_vs_measured"):
            self.assertTrue(failures[key])


if __name__ == "__main__":
    unittest.main()
