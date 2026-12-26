"""Static tests for DIR-13 strip-height study and dedicated fstrip arrays."""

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
import iir13  # noqa: E402


HEIGHTS = (32, 64, 96, 128, 167)


def _bits(value: float) -> bytes:
    return struct.pack("<f", value)


def _values(count: int, seed: int, scale: float = 2.0):
    rng = random.Random(seed)
    return [iir13.f32(rng.uniform(-scale, scale)) for _ in range(count)]


def _shader_core(source: str) -> str:
    out = []
    skip = False
    starts = ("// IIR13_BEGIN_CONFIG", "// IIR13_BEGIN_GLOBAL_DECL",
              "// IIR13_BEGIN_LOCAL_DECL")
    ends = ("// IIR13_END_CONFIG", "// IIR13_END_GLOBAL_DECL",
            "// IIR13_END_LOCAL_DECL")
    for line in source.splitlines():
        stripped = line.strip()
        if stripped in starts:
            skip = True
            continue
        if stripped in ends:
            skip = False
            continue
        if not skip:
            out.append(line)
    return "\n".join(out)


class Iir13Test(unittest.TestCase):
    def test_constants_host_contract_template_and_manifest(self):
        self.assertEqual(iir13.STRIP_HEIGHTS, HEIGHTS)
        self.assertEqual(iir13.STORAGE_VARIANTS, ("private", "shared"))
        self.assertEqual(iir13.MAX_FUSED_ROWS, 167)
        self.assertEqual(iir13.WORKGROUP_SIZE, 64)
        self.assertEqual(iir13.SHARED_LIMIT_VULKAN_MIN, 16384)
        hc = iir13.host_contract()
        self.assertTrue(hc["model_only"])
        self.assertFalse(hc["compiled"])
        self.assertFalse(hc["device_measured"])
        self.assertEqual(hc["reused_host"],
                         "scripts/inference-study/isnet/vram/iir12/iir12_vulkan.cpp")
        self.assertEqual(hc["reused_host_modes"], ["full", "stream", "fused"])
        self.assertEqual(hc["unfused_control_mode"], "stream")
        self.assertEqual(hc["fused_mode"], "fused")
        self.assertEqual(hc["generated_shader_spv_name"],
                         "iir12_vertical_fused.spv")
        self.assertEqual(hc["host_strip_rows_limit"], 167)
        self.assertTrue(hc["host_rejects_strip_rows_above_167"])
        self.assertEqual(hc["commands"],
                         {"full": 2, "stream": "5*N", "fused": "4*N"})
        self.assertEqual(hc["barriers"], "commands + 3")
        self.assertEqual(hc["submissions"], 1)
        self.assertTrue(hc["no_old_file_modification"])
        self.assertFalse(hc["product_default_changed"])
        self.assertIn("glslangValidator", hc["compile_command_template"])
        self.assertIn("iir12_vertical_fused.spv",
                      hc["compile_command_template"])

        template = iir13._template_text()
        self.assertIn("// IIR13_BEGIN_CONFIG", template)
        self.assertIn("#define IIR13_FSTRIP_ROWS 64u", template)
        self.assertIn("float fstrip[64];", template)
        self.assertIn("IIR13_FSTRIP_AT(ry) = v.x;", template)
        self.assertIn("df_mul_f(B, IIR13_FSTRIP_AT(ry))", template)
        self.assertEqual(iir13.shader_source(64, "private"), template)

        manifest = iir13.shader_manifest()
        self.assertTrue(manifest["model_only"])
        self.assertFalse(manifest["compiled"])
        self.assertFalse(manifest["device_measured"])
        self.assertEqual(manifest["strip_heights"], list(HEIGHTS))
        self.assertEqual(manifest["storage_variants"],
                         ["private", "shared"])
        self.assertEqual(len(manifest["entries"]), 10)
        pairs = [(e["strip_rows"], e["storage"])
                 for e in manifest["entries"]]
        self.assertEqual(pairs, [(b, s) for b in HEIGHTS
                                 for s in ("private", "shared")])
        for entry in manifest["entries"]:
            self.assertEqual(entry["spv_name"],
                             "iir12_vertical_fused.spv")
            self.assertEqual(entry["host_mode"], "fused")
            self.assertTrue(entry["host_spv_dir_requires_reused_iir11_spv"])
            self.assertFalse(entry["compiled"])
            if entry["storage"] == "private":
                self.assertEqual(entry["shared_memory_bytes_per_workgroup"], 0)
                self.assertIsNone(entry["fits_vulkan_min_16k_block_limit"])
                self.assertIsNone(
                    entry["fits_illustrative_48k_nvidia_limit"])
                self.assertIsNone(entry["fits_illustrative_32k_limit"])
                self.assertIsNone(
                    entry["cannot_run_under_32k_shared_limit"])
                self.assertIsNone(entry["required_shared_limit_bytes"])
                self.assertFalse(entry["requires_device_shared_limit_query"])
            else:
                b = entry["strip_rows"]
                self.assertEqual(entry["shared_memory_bytes_per_workgroup"],
                                 64 * b * 4)
                self.assertEqual(entry["fits_vulkan_min_16k_block_limit"],
                                 b <= 64)
                self.assertTrue(
                    entry["fits_illustrative_48k_nvidia_limit"])
                self.assertEqual(entry["fits_illustrative_32k_limit"],
                                 b <= 128)
                self.assertEqual(
                    entry["cannot_run_under_32k_shared_limit"], b > 128)
                self.assertEqual(entry["required_shared_limit_bytes"],
                                 64 * b * 4)
                self.assertEqual(entry["requires_device_shared_limit_query"],
                                 b > 64)

    def test_shader_source_dedicated_array_and_shared_layout(self):
        template_core = _shader_core(iir13._template_text())
        for b in HEIGHTS:
            with self.subTest(strip_rows=b):
                private = iir13.shader_source(b, "private")
                shared = iir13.shader_source(b, "shared")
                self.assertIn("#define IIR13_FSTRIP_ROWS %du" % b,
                              private)
                self.assertIn("#define IIR13_FSTRIP_AT(ry) fstrip[ry]",
                              private)
                self.assertIn("float fstrip[%d];" % b, private)
                self.assertIn("shared float fstrip_shared", shared)
                self.assertIn(
                    "#define IIR13_FSTRIP_AT(ry) fstrip_shared["
                    "gl_LocalInvocationID.x * %du + (ry)]" % b, shared)
                self.assertIn(
                    "shared float fstrip_shared[%d];" % (64 * b), shared)
                self.assertNotIn("shared float fstrip_shared", private)
                self.assertNotIn("gl_LocalInvocationID", private)
                self.assertNotIn("float fstrip[", shared)
                if b != 167:
                    self.assertNotIn("float fstrip[167];", private)
                    self.assertNotIn("float fstrip[167];", shared)
                for source in (private, shared):
                    self.assertIn(
                        "const uint kMaxFusedRows = IIR13_FSTRIP_ROWS;",
                        source)
                    self.assertIn("if (rows > kMaxFusedRows) return;",
                                  source)
                    self.assertIn("IIR13_FSTRIP_AT(ry) = v.x;", source)
                    self.assertIn("df_mul_f(B, IIR13_FSTRIP_AT(ry))",
                                  source)
                    self.assertIn(
                        "if (pc.strip_index == pc.strip_count - 1u)",
                        source)
                    self.assertIn("if (!channel_enabled)", source)
                    self.assertIn(
                        "for (int ryi = int(rows) - 1; ryi >= 0; --ryi)",
                        source)
                    self.assertIn(
                        "precise float mixed = accumulator.value[full_idx] "
                        "+ prod;", source)
                    self.assertIn(
                        "carry_slot.value[state_base + 0u] = y1.x;",
                        source)
                    self.assertNotIn("barrier()", source)
                    self.assertNotIn("memoryBarrier", source)
                self.assertEqual(_shader_core(private), template_core)
                self.assertEqual(_shader_core(shared), template_core)

                cfg_p = iir13.shader_config(b, "private")
                cfg_s = iir13.shader_config(b, "shared")
                self.assertEqual(cfg_p["array_decl"],
                                 "float fstrip[%d];" % b)
                self.assertEqual(cfg_s["array_decl"],
                                 "shared float fstrip_shared[%d];"
                                 % (64 * b))
                self.assertEqual(cfg_p["array_elements"], b)
                self.assertEqual(cfg_s["array_elements"], 64 * b)
                self.assertEqual(cfg_p["bytes_per_invocation"], 4 * b)
                self.assertEqual(cfg_p["bytes_per_workgroup"], 64 * 4 * b)
                self.assertEqual(cfg_s["shared_memory_bytes_per_workgroup"],
                                 64 * 4 * b)
                self.assertEqual(cfg_p["in_shader_barriers"], 0)
                self.assertFalse(cfg_p["cross_workgroup_sync"])
                self.assertFalse(cfg_s["needs_workgroup_barrier"])

                layout = iir13.shared_array_layout(b)
                self.assertTrue(layout["valid"])
                self.assertTrue(layout["slices_disjoint"])
                self.assertFalse(layout["overlap_counterexample"])
                self.assertFalse(layout["out_of_bounds_counterexample"])
                self.assertEqual(layout["array_elements"], 64 * b)
                self.assertEqual(layout["bytes_per_workgroup"], 64 * 4 * b)
                self.assertEqual(layout["max_index"], 64 * b - 1)
                alias = iir13.shared_array_layout(b, b - 1)
                self.assertFalse(alias["valid"])
                self.assertTrue(alias["overlap_counterexample"])
                self.assertEqual(alias["synthetic_fault"],
                                 "stride_less_than_strip_rows_aliases_invocations")
                oob = iir13.shared_array_layout(b, b + 1)
                self.assertFalse(oob["valid"])
                self.assertTrue(oob["out_of_bounds_counterexample"])
                self.assertEqual(oob["synthetic_fault"],
                                 "stride_greater_than_strip_rows_out_of_bounds")

                self.assertTrue(iir13.validate_shader_request(
                    b, "private", input_strip_rows=b,
                    shader_capacity=b)["ok"])
                self.assertTrue(iir13.validate_shader_request(
                    b, "shared", input_strip_rows=b,
                    shader_capacity=b, shared_stride=b)["ok"])
                # b+1 is a capacity error while inside the 1..167 host range;
                # at b=167, b+1=168 is first rejected as an invalid input row.
                over_capacity = iir13.validate_shader_request(
                    b, "private", input_strip_rows=b + 1)
                expected_over = (
                    "invalid_input_strip_rows"
                    if b + 1 > iir13.MAX_FUSED_ROWS
                    else "input_strip_rows_exceeds_shader_capacity")
                self.assertIn(expected_over, over_capacity["errors"])
                if b == iir13.MAX_FUSED_ROWS:
                    self.assertEqual(over_capacity["errors"],
                                     ["invalid_input_strip_rows"])
                else:
                    self.assertEqual(over_capacity["errors"],
                                     ["input_strip_rows_exceeds_shader_capacity"])
                for storage in ("private", "shared"):
                    below_capacity = iir13.validate_shader_request(
                        b, storage, input_strip_rows=b - 1,
                        shared_stride=b if storage == "shared" else None)
                    self.assertFalse(below_capacity["ok"])
                    self.assertEqual(
                        below_capacity["errors"],
                        ["input_strip_rows_below_shader_capacity"])
                self.assertIn(
                    "shader_capacity_not_dedicated_exact_B",
                    iir13.validate_shader_request(
                        b, "private", shader_capacity=b - 1)["errors"])
                self.assertIn(
                    "shared_stride_alias_or_oob",
                    iir13.validate_shader_request(
                        b, "shared", shared_stride=b - 1)["errors"])
                self.assertIn(
                    "shared_stride_alias_or_oob",
                    iir13.validate_shader_request(
                        b, "shared", shared_stride=b + 1)["errors"])
                self.assertIn(
                    "invalid_storage",
                    iir13.validate_shader_request(
                        b, "global")["errors"])

        for bad in (0, 168, 32.0, True, "32", None):
            with self.assertRaises(ValueError):
                iir13.shader_source(bad, "private")
        with self.assertRaises(ValueError):
            iir13.shader_source(32, "global")
        with self.assertRaises(ValueError):
            iir13.shared_array_layout(32, 0)
        with self.assertRaises(ValueError):
            iir13.shared_array_layout(32, True)
        self.assertEqual(iir13.validate_shader_request(0)["errors"],
                         ["invalid_strip_rows"])
        self.assertEqual(iir13.validate_shader_request(168)["errors"],
                         ["invalid_strip_rows"])
        self.assertEqual(
            iir13.validate_shader_request(
                32, "private", input_strip_rows=33)["errors"],
            ["input_strip_rows_exceeds_shader_capacity"])
        self.assertEqual(
            iir13.validate_shader_request(
                167, "private", input_strip_rows=168)["errors"],
            ["invalid_input_strip_rows"])
        for storage in ("private", "shared"):
            mismatch = iir13.validate_shader_request(
                64, storage, input_strip_rows=32, shader_capacity=64,
                shared_stride=64 if storage == "shared" else None)
            self.assertFalse(mismatch["ok"])
            self.assertEqual(mismatch["errors"],
                             ["input_strip_rows_below_shader_capacity"])

    def test_cpu_parity_tails_seams_endpoints_inactive_and_faults(self):
        for b in HEIGHTS:
            cases = [
                (1, b + 7, b),      # 2 strips, tail 7
                (1, 2 * b + 5, b),  # 3 strips, tail 5
                (1, b, b),          # single strip, no checkpoints/carries
                (2, b + 1, b),      # 2 strips, tail 1, two x columns
            ]
            for width, height, strip_rows in cases:
                with self.subTest(b=b, width=width, height=height):
                    case = iir13.final_case(
                        width=width, height=height,
                        strip_rows=strip_rows, seed=40 + b + height)
                    full = case["expected"]["full"]
                    self.assertEqual(set(case["expected"]),
                                     {"full", "stream", "fused"})
                    for mode in ("stream", "fused"):
                        self.assertTrue(iir13.compare_output(
                            iir13.pack_output(case["expected"][mode]),
                            full, width, height)["exact"], (b, mode))
                    out = iir13.run_fused_output(
                        case["frames"]["input"], width, height,
                        iir13.SIGMAS, iir13.ACTIVE, iir13.WEIGHT,
                        list(case["frames"]["old_acc"]),
                        strip_rows=strip_rows)
                    self.assertTrue(iir13.compare_f32(out, full)["exact"])
                    trace = iir13._run_fused_component(
                        case["frames"]["input"], width, height,
                        iir13.SIGMAS, iir13.ACTIVE, iir13.WEIGHT,
                        list(case["frames"]["old_acc"]),
                        strip_rows=strip_rows)
                    n_strips = (height + strip_rows - 1) // strip_rows
                    self.assertEqual(trace["strip_count"], n_strips)
                    self.assertEqual(
                        trace["last_strip_rows"],
                        height - (n_strips - 1) * strip_rows)
                    self.assertEqual(trace["dispatches_emulated"],
                                     4 * n_strips)
                    self.assertEqual(len(trace["forward_checkpoints"]),
                                     n_strips - 1)
                    self.assertEqual(len(trace["backward_carry_states"]),
                                     n_strips - 1)
                    self.assertEqual(len(trace["bottom_forward"]),
                                     width * 3)
                    self.assertTrue(trace["result_aliases_old_acc"])
                    self.assertTrue(trace["fused_b2_b3"])
                    lines = width * 3
                    state_bytes = lines * 6 * 4
                    bottom_bytes = lines * 4
                    expected_traffic = (
                        5 * (n_strips - 1) * state_bytes
                        + 2 * bottom_bytes)
                    self.assertEqual(
                        trace["state_traffic"]["total_bytes"],
                        expected_traffic)
                    self.assertEqual(
                        trace["state_traffic"]["expected_total_bytes"],
                        expected_traffic)
                    self.assertEqual(
                        trace["local_fstrip_floats_active"],
                        lines * height)

        # Inactive channels across all studied strip heights.
        for b in HEIGHTS:
            for sigmas, active in (
                    ((3.2, 0.0, 10.0), (True, True, True)),
                    ((3.2, 6.0, 10.0), (True, False, False))):
                with self.subTest(b=b, sigmas=sigmas, active=active):
                    case = iir13.final_case(
                        width=1, height=b + 7, strip_rows=b,
                        sigmas=sigmas, active=active, seed=77 + b)
                    for mode in ("stream", "fused"):
                        self.assertTrue(iir13.compare_output(
                            iir13.pack_output(case["expected"][mode]),
                            case["expected"]["full"], 1, b + 7)["exact"],
                            (b, mode))

        # Edge cases reused from DIR-11/12 style geometry.
        for width, height, strip_rows in ((9, 7, 3), (7, 1, 1),
                                          (3, 12, 4), (4, 21, 7)):
            with self.subTest(edge=(width, height, strip_rows)):
                case = iir13.final_case(
                    width=width, height=height, strip_rows=strip_rows,
                    seed=99 + width + height)
                for mode in ("stream", "fused"):
                    self.assertTrue(iir13.compare_output(
                        iir13.pack_output(case["expected"][mode]),
                        case["expected"]["full"], width, height)["exact"])

        # Axis order is preserved: hv matches the stream/fused reference,
        # while vh is only a negative control and must differ.
        axis_differs = False
        for index, (aw, ah, seed) in enumerate(
                ((5, 4, 701), (7, 5, 702), (11, 7, 703))):
            axis_case = iir13.input_arrays(
                width=aw, height=ah, strip_rows=2,
                pattern="mixed", seed=seed)
            frame = axis_case["frames"]["input"]
            acc = axis_case["frames"]["old_acc"]
            hv = iir13.run_full_output(
                frame, aw, ah, iir13.SIGMAS, iir13.ACTIVE, iir13.WEIGHT,
                acc, axis_order="hv")
            vh = iir13.run_full_output(
                frame, aw, ah, iir13.SIGMAS, iir13.ACTIVE, iir13.WEIGHT,
                acc, axis_order="vh")
            if index == 0:
                stream = iir13.run_stream_output(
                    frame, aw, ah, iir13.SIGMAS, iir13.ACTIVE,
                    iir13.WEIGHT, list(acc), strip_rows=2)
                fused = iir13.run_fused_output(
                    frame, aw, ah, iir13.SIGMAS, iir13.ACTIVE,
                    iir13.WEIGHT, list(acc), strip_rows=2)
                self.assertTrue(iir13.compare_f32(hv, stream)["exact"])
                self.assertTrue(iir13.compare_f32(hv, fused)["exact"])
            if not iir13.compare_f32(vh, hv)["exact"]:
                axis_differs = True
        self.assertTrue(axis_differs)

        # Fault counterexamples for every studied strip height.
        for b in HEIGHTS:
            with self.subTest(faults_b=b):
                width, height, strip_rows = 1, b + 7, b
                n = width * height * 3
                frame = _values(n, 303 + b)
                acc = _values(n, 404 + b)
                good = iir13.run_fused_output(
                    frame, width, height, iir13.SIGMAS, iir13.ACTIVE,
                    iir13.WEIGHT, list(acc), strip_rows=strip_rows)
                for fault in ("reset_state_at_strip", "tail_one_row_short",
                              "forward_into_old_acc",
                              "fstrip_horizontal_not_forward",
                              "fstrip_off_by_one"):
                    bad = iir13.run_fused_output(
                        frame, width, height, iir13.SIGMAS, iir13.ACTIVE,
                        iir13.WEIGHT, list(acc), strip_rows=strip_rows,
                        fault=fault)
                    self.assertFalse(
                        iir13.compare_f32(bad, good)["exact"], (b, fault))
                good_trace = iir13._run_fused_component(
                    frame, width, height, iir13.SIGMAS, iir13.ACTIVE,
                    iir13.WEIGHT, list(acc), strip_rows=strip_rows)
                for fault, key in (
                        ("drop_forward_state_lo", "forward_checkpoints"),
                        ("drop_backward_carry_lo", "backward_carry_states")):
                    bad_trace = iir13._run_fused_component(
                        frame, width, height, iir13.SIGMAS, iir13.ACTIVE,
                        iir13.WEIGHT, list(acc), strip_rows=strip_rows,
                        fault=fault)
                    flat_bad = [v for state in bad_trace[key] for v in state]
                    flat_good = [v for state in good_trace[key]
                                 for v in state]
                    cmp = iir13.compare_f32(flat_bad, flat_good)
                    self.assertFalse(cmp["exact"], (b, fault))
                    self.assertGreater(cmp["mismatch_count"], 0)

        # Fused-FMA mix witness (inactive-channel 1x1 case).
        a = iir11.f32(1.0 + math.ldexp(1.0, -23))
        bval = iir11.f32(1.0 - math.ldexp(1.0, -23))
        good_mix = iir13.run_fused_output(
            [bval, bval, bval], 1, 1, (0.0, 0.0, 0.0),
            (True, True, True), (a, a, a), [-1.0, -1.0, -1.0],
            strip_rows=1)
        bad_mix = iir13.run_fused_output(
            [bval, bval, bval], 1, 1, (0.0, 0.0, 0.0),
            (True, True, True), (a, a, a), [-1.0, -1.0, -1.0],
            strip_rows=1, fault="mix_fused_fma")
        self.assertEqual([_bits(v) for v in good_mix],
                         [_bits(0.0)] * 3)
        self.assertEqual(
            [_bits(v) for v in bad_mix],
            [_bits(iir11.f32(-math.ldexp(1.0, -46)))] * 3)
        self.assertFalse(iir13.compare_f32(bad_mix, good_mix)["exact"])

        # Alias/in-place/out-of-place and invalid input guards.
        frame = _values(2 * 5 * 3, 601)
        acc = _values(2 * 5 * 3, 602)
        inplace = list(acc)
        trace_in = iir13._run_fused_component(
            frame, 2, 5, iir13.SIGMAS, iir13.ACTIVE, iir13.WEIGHT,
            inplace, strip_rows=2)
        self.assertTrue(trace_in["result_aliases_old_acc"])
        self.assertIs(trace_in["output"], inplace)
        trace_out = iir13._run_fused_component(
            frame, 2, 5, iir13.SIGMAS, iir13.ACTIVE, iir13.WEIGHT,
            list(acc), strip_rows=2, inplace_accumulator=False)
        self.assertFalse(trace_out["result_aliases_old_acc"])
        self.assertTrue(iir13.compare_f32(
            trace_out["output"], trace_in["output"])["exact"])
        self.assertEqual(acc, list(acc))
        shared = [0.25, -0.5, 0.75]
        with self.assertRaises(ValueError):
            iir13.run_fused_output(
                shared, 1, 1, iir13.SIGMAS, iir13.ACTIVE,
                iir13.WEIGHT, shared, strip_rows=1)
        with self.assertRaises(ValueError):
            iir13.run_fused_output(
                shared, 1, 1, iir13.SIGMAS, iir13.ACTIVE,
                iir13.WEIGHT, None, strip_rows=1)
        with self.assertRaises(ValueError):
            iir13.run_fused_output(
                shared, 1, 1, iir13.SIGMAS, iir13.ACTIVE,
                iir13.WEIGHT, (0.0, 0.0, 0.0), strip_rows=1)
        with self.assertRaises(ValueError):
            iir13.run_fused_output(
                shared, 1, 1, iir13.SIGMAS, iir13.ACTIVE,
                iir13.WEIGHT, [0.0, 0.0, 0.0], strip_rows=1,
                fault="unknown_fault")
        with self.assertRaises(ValueError):
            iir13.run_fused_output(
                [0.0] * (2 * 200 * 3), 2, 200,
                iir13.SIGMAS, iir13.ACTIVE, iir13.WEIGHT,
                [0.0] * (2 * 200 * 3), strip_rows=168)

    def test_array_models_register_pressure_shared_limits_and_spill(self):
        p = 37 * 341 * 12
        tails = {32: 21, 64: 21, 96: 53, 128: 85, 167: 7}
        counts = {32: 11, 64: 6, 96: 4, 128: 3, 167: 3}
        for b in HEIGHTS:
            with self.subTest(strip_rows=b):
                tail = tails[b]
                n = counts[b]
                rows = [b] * (n - 1) + [tail]
                priv = iir13.array_model(b, 37, 341, "private")
                shrd = iir13.array_model(b, 37, 341, "shared")
                for model in (priv, shrd):
                    self.assertTrue(model["model_only"])
                    self.assertFalse(model["measured"])
                    self.assertFalse(model["compiled"])
                    self.assertFalse(model["device_measured"])
                    self.assertFalse(model["spill_observed"])
                    self.assertTrue(
                        model["cannot_infer_spill_from_spirv_or_capacity"])
                    self.assertEqual(model["strip_rows"], b)
                    self.assertEqual(model["strip_count"], n)
                    self.assertEqual(model["last_strip_rows"], tail)
                    self.assertEqual(model["rows_per_strip"], rows)
                    self.assertEqual(model["lines"], 111)
                    self.assertEqual(model["effective_column_channels"], 111)
                    self.assertEqual(model["effective"], 111)
                    self.assertEqual(model["launched"], 128)
                    self.assertEqual(model["state_floats_per_line"], 6)
                    self.assertEqual(model["state_bytes_per_line"], 24)
                    self.assertEqual(model["state_bytes_all_lines"], 2664)
                    self.assertEqual(model["state_bytes_per_checkpoint"], 2664)
                    self.assertEqual(model["b23_dispatches_per_strip"], 1)
                    self.assertEqual(model["b23_dispatch_count"], n)
                    self.assertEqual(model["workgroups_per_b23"], 2)
                    self.assertEqual(model["launched_invocations_per_b23"],
                                     128)
                    self.assertEqual(
                        model["idle_launched_invocations_per_b23"], 17)
                    self.assertEqual(model["p_bytes"], p)
                    self.assertEqual(model["per_invocation_declared_bytes"],
                                     4 * b)
                    self.assertEqual(model["launch_declaration_bytes"],
                                     128 * 4 * b)
                    self.assertEqual(model["tail_useful_bytes"],
                                     111 * tail * 4)
                    self.assertEqual(model["spill_once_bytes_conditional"],
                                     2 * p if model["storage"] == "private"
                                     else 0)
                    self.assertEqual(
                        model["device_local_spill_write_read_bytes_under_condition"],
                        2 * p if model["storage"] == "private" else 0)
                    self.assertEqual(
                        model["shared_memory_write_read_bytes_under_condition"],
                        2 * p if model["storage"] == "shared" else 0)
                    self.assertIsNone(model["measured_residency"])
                    self.assertFalse(model["spill_known"])
                    self.assertFalse(model["physical_benefit_proven"])
                    self.assertFalse(model["device_verified"])
                    self.assertFalse(model["gpu_parity_measured"])
                    self.assertFalse(model["gpu_statistics_measured"])
                    self.assertFalse(model["gpu_bandwidth_measured"])
                    self.assertFalse(model["global_peak_measured"])
                    self.assertFalse(model["device_benefit_claim"])
                    self.assertEqual(model["fstrip_elements_total"],
                                     37 * 3 * 341)
                    self.assertEqual(model["fstrip_bytes_total"], p)
                    self.assertTrue(model["fstrip_bytes_equals_p"])
                    self.assertEqual(model["strip_buffer_bytes"],
                                     111 * b * 4)
                    self.assertEqual(len(model["strips"]), n)
                    self.assertEqual([s["rows"] for s in model["strips"]],
                                     rows)
                    self.assertEqual(
                        [s["is_tail"] for s in model["strips"]],
                        [False] * (n - 1) + [True])
                    self.assertTrue(all(
                        s["b23_dispatches"] == 1
                        and s["workgroups_launched"] == 2
                        and s["invocations_launched"] == 128
                        and s["effective_column_channels"] == 111
                        and s["idle_launched_invocations"] == 17
                        for s in model["strips"]))
                    self.assertEqual(
                        [s["effective_fstrip_bytes"]
                         for s in model["strips"]],
                        [111 * r * 4 for r in rows])
                    self.assertEqual(
                        sum(s["effective_fstrip_bytes"]
                            for s in model["strips"]), p)
                    expected_device_spill = (
                        [2 * 111 * r * 4 for r in rows]
                        if model["storage"] == "private" else [0] * n)
                    expected_shared_memory = (
                        [2 * 111 * r * 4 for r in rows]
                        if model["storage"] == "shared" else [0] * n)
                    self.assertEqual(
                        [s["spill_write_read_bytes_under_complete_write_read_once"]
                         for s in model["strips"]],
                        expected_device_spill)
                    self.assertEqual(
                        [s["device_local_spill_bytes_under_condition"]
                         for s in model["strips"]],
                        expected_device_spill)
                    self.assertEqual(
                        [s["shared_memory_write_read_bytes_under_condition"]
                         for s in model["strips"]],
                        expected_shared_memory)
                    self.assertEqual(
                        sum(s["spill_write_read_bytes_under_complete_write_read_once"]
                            for s in model["strips"]),
                        2 * p if model["storage"] == "private" else 0)
                    self.assertEqual(
                        sum(s["shared_memory_write_read_bytes_under_condition"]
                            for s in model["strips"]),
                        2 * p if model["storage"] == "shared" else 0)
                    self.assertEqual(
                        model["used_rows_bytes_launched_all_strips"],
                        128 * 341 * 4)
                    self.assertEqual(
                        model["used_rows_bytes_effective_all_strips"], p)
                    self.assertEqual(
                        model["used_rows_bytes_idle_all_strips"], 23188)
                    self.assertFalse(model["cross_workgroup_sync_used"])
                    self.assertEqual(model["in_shader_barriers"], 0)
                    self.assertFalse(model["needs_workgroup_barrier"])
                    self.assertTrue(model["local_memory_not_in_stats"])
                    self.assertTrue(
                        model["shared_memory_not_in_vkdevicememory_stats"])
                    self.assertIn("complete",
                                  model["spill_condition"])

                # Private exact-B array.
                self.assertEqual(priv["storage"], "private")
                self.assertEqual(priv["declared_array_elements"], b)
                self.assertEqual(priv["array_elements_total"], b)
                self.assertEqual(priv["declared_bytes_per_invocation"],
                                 4 * b)
                self.assertEqual(priv["declared_bytes_per_workgroup"],
                                 64 * 4 * b)
                self.assertEqual(priv["declared_bytes_launched_per_b23"],
                                 128 * 4 * b)
                self.assertEqual(priv["declared_bytes_effective_lines"],
                                 111 * 4 * b)
                self.assertEqual(priv["declared_bytes_idle_per_b23"],
                                 17 * 4 * b)
                self.assertEqual(
                    priv["declared_bytes_all_strips_launched_sum"],
                    n * 128 * 4 * b)
                self.assertEqual(
                    priv["declared_bytes_all_strips_effective_sum"],
                    n * 111 * 4 * b)
                self.assertEqual(
                    priv["declared_bytes_all_strips_idle_sum"],
                    n * 17 * 4 * b)
                self.assertEqual(priv["spill_conditional_write_read_bytes"],
                                 2 * p)
                self.assertEqual(priv["spill_conditional_planes"], 2)
                self.assertEqual(priv["logical_planes_without_spill"], 12)
                self.assertEqual(
                    priv["logical_planes_if_spilled_to_memory"], 14)
                self.assertFalse(priv["shared_memory_used"])
                sm = priv["spill_model"]
                self.assertTrue(sm["conditional"])
                self.assertEqual(sm["write_bytes_under_condition"], p)
                self.assertEqual(sm["read_bytes_under_condition"], p)
                self.assertEqual(sm["write_read_total_bytes_under_condition"],
                                 2 * p)
                self.assertEqual(sm["planes_under_condition"], 2)
                self.assertEqual(
                    sm["effective_logical_planes_under_condition"], 14)
                self.assertTrue(
                    sm["cancels_2p_logical_saving_under_condition"])
                self.assertEqual(
                    sm["per_strip_write_bytes_under_condition"],
                    [111 * r * 4 for r in rows])
                self.assertEqual(
                    sm["per_strip_write_read_bytes_under_condition"],
                    [2 * 111 * r * 4 for r in rows])
                self.assertEqual(
                    sm["per_strip_device_spill_write_read_bytes_under_condition"],
                    [2 * 111 * r * 4 for r in rows])
                self.assertEqual(
                    sm["per_strip_shared_memory_write_bytes_under_condition"],
                    [0] * n)
                self.assertEqual(
                    sm["per_strip_shared_memory_write_read_bytes_under_condition"],
                    [0] * n)
                self.assertIsNone(sm["partial_spill_traffic_bytes"])
                self.assertEqual(
                    sm["device_traffic_from_array_bytes_under_condition"],
                    2 * p)
                dr = priv["device_resident_model"]
                self.assertTrue(dr["conditional"])
                self.assertFalse(dr["in_vkdevicememory_stats"])
                fixed = dr["if_fixed_array_materialized"]
                self.assertEqual(
                    fixed["per_b23_dispatch_launched_bytes"], 128 * 4 * b)
                self.assertEqual(
                    fixed["per_b23_dispatch_effective_bytes"], 111 * 4 * b)
                self.assertEqual(
                    fixed["per_b23_dispatch_idle_bytes"], 17 * 4 * b)
                self.assertEqual(
                    fixed["max_concurrent_per_b23_dispatch_bytes"],
                    128 * 4 * b)
                self.assertEqual(
                    fixed["all_b23_dispatches_launched_sum_bytes"],
                    n * 128 * 4 * b)
                used_only = dr["if_used_rows_only"]
                self.assertEqual(used_only["tail_strip_launched_bytes"],
                                 128 * tail * 4)
                self.assertEqual(used_only["tail_strip_effective_bytes"],
                                 111 * tail * 4)
                self.assertEqual(used_only["tail_strip_idle_bytes"],
                                 17 * tail * 4)
                self.assertEqual(
                    used_only["all_b23_dispatches_launched_sum_bytes"],
                    128 * 341 * 4)
                self.assertEqual(
                    used_only["all_b23_dispatches_effective_sum_bytes"], p)
                self.assertEqual(
                    used_only["all_b23_dispatches_idle_sum_bytes"], 23188)
                rr = priv["register_risk"]
                self.assertEqual(rr["array_registers_if_no_spill"], b)
                self.assertEqual(rr["array_register_fraction_of_limit"],
                                 round(b / 255.0, 6))
                self.assertEqual(
                    rr["illustrative_total_registers_per_thread"], b + 13)
                self.assertEqual(rr["illustrative_registers_per_workgroup"],
                                 64 * (b + 13))
                self.assertEqual(
                    rr["illustrative_workgroups_per_sm"],
                    65536 // (64 * (b + 13)))
                self.assertEqual(rr["illustrative_single_dispatch_threads"],
                                 128)
                self.assertEqual(
                    rr["illustrative_single_dispatch_occupancy_if_one_sm_fraction"],
                    round(128 / 1536.0, 6))
                self.assertEqual(
                    rr["illustrative_single_workgroup_occupancy_fraction"],
                    round(64 / 1536.0, 6))

                # Shared dedicated array.
                self.assertEqual(shrd["storage"], "shared")
                self.assertEqual(shrd["declared_array_elements"], 64 * b)
                self.assertEqual(shrd["array_elements_total"], 64 * b)
                self.assertEqual(shrd["array_elements_per_invocation"], b)
                self.assertEqual(shrd["declared_bytes_per_invocation"], 4 * b)
                self.assertEqual(shrd["declared_bytes_per_workgroup"],
                                 64 * 4 * b)
                self.assertEqual(shrd["declared_bytes_launched_per_b23"],
                                 128 * 4 * b)
                self.assertEqual(shrd["spill_conditional_write_read_bytes"], 0)
                self.assertEqual(shrd["spill_conditional_planes"], 0)
                self.assertEqual(shrd["logical_planes_without_spill"], 12)
                self.assertEqual(
                    shrd["logical_planes_if_spilled_to_memory"], 12)
                self.assertTrue(shrd["shared_memory_used"])
                ssm = shrd["spill_model"]
                self.assertTrue(ssm["conditional"])
                self.assertEqual(ssm["write_bytes_under_condition"], 0)
                self.assertEqual(ssm["read_bytes_under_condition"], 0)
                self.assertEqual(ssm["write_read_total_bytes_under_condition"],
                                 0)
                self.assertEqual(ssm["shared_memory_write_bytes_under_condition"],
                                 p)
                self.assertEqual(ssm["shared_memory_read_bytes_under_condition"],
                                 p)
                self.assertEqual(
                    ssm["per_strip_write_read_bytes_under_condition"],
                    [0] * n)
                self.assertEqual(
                    ssm["per_strip_device_spill_write_read_bytes_under_condition"],
                    [0] * n)
                self.assertEqual(
                    ssm["per_strip_shared_memory_write_bytes_under_condition"],
                    [111 * r * 4 for r in rows])
                self.assertEqual(
                    ssm["per_strip_shared_memory_write_read_bytes_under_condition"],
                    [2 * 111 * r * 4 for r in rows])
                self.assertEqual(
                    ssm["device_traffic_from_array_bytes_under_condition"], 0)
                self.assertIsNone(ssm["partial_spill_traffic_bytes"])
                sdr = shrd["device_resident_model"]
                self.assertTrue(sdr["conditional"])
                self.assertFalse(sdr["in_vkdevicememory_stats"])
                shared_bytes = 64 * 4 * b
                self.assertEqual(sdr["shared_memory_per_workgroup_bytes"],
                                 shared_bytes)
                self.assertEqual(
                    sdr["shared_memory_per_b23_dispatch_bytes"],
                    2 * shared_bytes)
                self.assertEqual(sdr["required_shared_limit_bytes"],
                                 shared_bytes)
                self.assertEqual(sdr["fits_vulkan_min_16k_block_limit"],
                                 b <= 64)
                self.assertTrue(
                    sdr["fits_illustrative_48k_nvidia_limit"])
                self.assertEqual(sdr["fits_16k_shared_limit"], b <= 64)
                self.assertEqual(sdr["fits_32k_shared_limit"], b <= 128)
                self.assertTrue(sdr["fits_48k_shared_limit"])
                self.assertEqual(sdr["cannot_run_under_16k_shared_limit"],
                                 b > 64)
                self.assertEqual(sdr["cannot_run_under_32k_shared_limit"],
                                 b > 128)
                self.assertFalse(sdr["cannot_run_under_48k_shared_limit"])
                self.assertEqual(sdr["requires_device_shared_limit_query"],
                                 b > 64)
                occ48 = sdr["illustrative_shared_occupancy_48k"]
                occ32 = sdr["illustrative_shared_occupancy_32k"]
                occ16 = sdr["illustrative_shared_occupancy_16k"]
                self.assertEqual(occ48["workgroups_per_sm"],
                                 49152 // shared_bytes)
                self.assertEqual(occ32["workgroups_per_sm"],
                                 32768 // shared_bytes)
                self.assertEqual(occ16["workgroups_per_sm"],
                                 16384 // shared_bytes)
                self.assertEqual(occ48["occupancy_fraction"],
                                 round(min((49152 // shared_bytes) * 64,
                                           1536) / 1536.0, 6))
                self.assertEqual(occ32["occupancy_fraction"],
                                 round(min((32768 // shared_bytes) * 64,
                                           1536) / 1536.0, 6))
                self.assertEqual(occ16["occupancy_fraction"],
                                 round(min((16384 // shared_bytes) * 64,
                                           1536) / 1536.0, 6))
                srr = shrd["register_risk"]
                self.assertEqual(srr["array_registers_if_no_spill"], 0)
                self.assertEqual(srr["array_register_fraction_of_limit"], 0.0)
                self.assertEqual(
                    srr["illustrative_total_registers_per_thread"], 13)
                self.assertEqual(srr["illustrative_registers_per_workgroup"],
                                 64 * 13)
                self.assertEqual(srr["illustrative_workgroups_per_sm"],
                                 65536 // (64 * 13))

        # Hard-coded cross-height register/shared occupancy illustration.
        expected_regs = {32: 45, 64: 77, 96: 109, 128: 141, 167: 180}
        expected_occ = {32: 0.916667, 64: 0.541667, 96: 0.375,
                        128: 0.291667, 167: 0.208333}
        expected_occ48 = {32: 0.25, 64: 0.125, 96: 0.083333,
                          128: 0.041667, 167: 0.041667}
        expected_occ32 = {32: 0.166667, 64: 0.083333, 96: 0.041667,
                          128: 0.041667, 167: 0.0}
        expected_occ16 = {32: 0.083333, 64: 0.041667, 96: 0.0,
                          128: 0.0, 167: 0.0}
        for b in HEIGHTS:
            priv = iir13.array_model(b, 37, 341, "private")
            shrd = iir13.array_model(b, 37, 341, "shared")
            self.assertEqual(
                priv["register_risk"]
                ["illustrative_total_registers_per_thread"],
                expected_regs[b])
            self.assertEqual(
                priv["register_risk"]["illustrative_occupancy_fraction"],
                expected_occ[b])
            sdr = shrd["device_resident_model"]
            self.assertEqual(
                sdr["illustrative_shared_occupancy_48k"]
                ["occupancy_fraction"], expected_occ48[b])
            self.assertEqual(
                sdr["illustrative_shared_occupancy_32k"]
                ["occupancy_fraction"], expected_occ32[b])
            self.assertEqual(
                sdr["illustrative_shared_occupancy_16k"]
                ["occupancy_fraction"], expected_occ16[b])
        self.assertEqual(
            iir13.array_model(167, 37, 341, "shared")
            ["device_resident_model"]
            ["illustrative_shared_occupancy_32k"]["workgroups_per_sm"], 0)
        self.assertTrue(
            iir13.array_model(167, 37, 341, "shared")
            ["device_resident_model"]["requires_device_shared_limit_query"])
        b167_shared = iir13.array_model(
            167, 37, 341, "shared")["device_resident_model"]
        self.assertTrue(b167_shared["cannot_run_under_32k_shared_limit"])
        self.assertFalse(b167_shared["fits_32k_shared_limit"])
        self.assertEqual(b167_shared["required_shared_limit_bytes"], 42752)
        self.assertEqual(
            b167_shared["illustrative_shared_occupancy_32k"]
            ["workgroups_per_sm"], 0)
        with self.assertRaises(ValueError):
            iir13.array_model(168, 37, 341, "private")
        with self.assertRaises(ValueError):
            iir13.array_model(32, 37, 341, "global")

    def test_height_study_scheduling_reads_writes_and_target(self):
        study = iir13.height_study(37, 341)
        self.assertTrue(study["model_only"])
        self.assertFalse(study["compiled"])
        self.assertFalse(study["device_measured"])
        self.assertFalse(study["spill_observed"])
        self.assertTrue(study["cannot_infer_spill_from_spirv_or_capacity"])
        self.assertEqual(study["strip_heights"], list(HEIGHTS))
        table = study["table"]
        self.assertEqual(sorted(table), list(HEIGHTS))
        expected_n = {32: 11, 64: 6, 96: 4, 128: 3, 167: 3}
        expected_tail = {32: 21, 64: 21, 96: 53, 128: 85, 167: 7}
        expected_s_cmd = {32: 55, 64: 30, 96: 20, 128: 15, 167: 15}
        expected_f_cmd = {32: 44, 64: 24, 96: 16, 128: 12, 167: 12}
        expected_state = {32: 134088, 64: 67488, 96: 40848,
                          128: 27528, 167: 27528}
        expected_strip = {32: 14208, 64: 28416, 96: 42624,
                          128: 56832, 167: 74148}
        expected_scratch = {32: 43956, 64: 44844, 96: 53724,
                            128: 65268, 167: 82584}
        expected_device = {32: 346860, 64: 347748, 96: 356628,
                           128: 368172, 167: 385488}
        expected_total = {32: 801180, 64: 802068, 96: 810948,
                          128: 822492, 167: 839808}
        p = 151404
        for b in HEIGHTS:
            row = table[b]
            self.assertEqual(row["strip_count"], expected_n[b])
            self.assertEqual(row["last_strip_rows"], expected_tail[b])
            self.assertEqual(row["state_traffic_bytes"], expected_state[b])
            self.assertEqual(row["strip_buffer_bytes"], expected_strip[b])
            self.assertEqual(row["scratch_requested_bytes"],
                             expected_scratch[b])
            self.assertEqual(row["lines"], 111)
            self.assertEqual(row["state_floats_per_line"], 6)
            self.assertEqual(row["state_bytes_per_line"], 24)
            self.assertEqual(row["state_bytes_all_lines"], 2664)
            self.assertEqual(row["state_bytes_per_checkpoint"], 2664)
            self.assertEqual(row["workgroups_per_b23"], 2)
            self.assertEqual(row["launched_invocations_per_b23"], 128)
            self.assertEqual(row["idle_launched_invocations_per_b23"], 17)
            self.assertEqual(row["b23_dispatches_per_strip"], 1)
            self.assertEqual(row["b23_dispatch_count"], expected_n[b])
            self.assertEqual(row["p_bytes"], p)
            self.assertEqual(row["effective"], 111)
            self.assertEqual(row["launched"], 128)
            full = row["full"]
            self.assertEqual(full["commands"], 2)
            self.assertEqual(full["barriers"], 5)
            self.assertEqual(full["submissions"], 1)
            self.assertEqual(full["logical_planes"], 9)
            self.assertEqual(full["logical_bytes"], 9 * p)
            self.assertEqual(full["state_traffic_bytes"], 0)
            self.assertEqual(full["strip_buffer_bytes"], 0)
            self.assertEqual(full["device_requested_bytes"], 605712)
            self.assertEqual(full["staging_requested_bytes"], 454320)
            self.assertEqual(full["total_requested_bytes"], 1060032)
            s = row["S"]
            f = row["F"]
            self.assertEqual(s["commands"], expected_s_cmd[b])
            self.assertEqual(f["commands"], expected_f_cmd[b])
            self.assertEqual(s["barriers"], expected_s_cmd[b] + 3)
            self.assertEqual(f["barriers"], expected_f_cmd[b] + 3)
            self.assertEqual(s["submissions"], 1)
            self.assertEqual(f["submissions"], 1)
            self.assertEqual(s["logical_planes"], 14)
            self.assertEqual(f["logical_planes"], 12)
            self.assertEqual(s["logical_bytes"], 14 * p)
            self.assertEqual(f["logical_bytes"], 12 * p)
            self.assertEqual(f["logical_bytes_saved"], 2 * p)
            self.assertEqual(f["dispatch_reduction"],
                             expected_s_cmd[b] - expected_f_cmd[b])
            self.assertEqual(f["barrier_reduction"],
                             expected_s_cmd[b] - expected_f_cmd[b])
            self.assertEqual(s["state_traffic_bytes"], expected_state[b])
            self.assertEqual(f["state_traffic_bytes"], expected_state[b])
            self.assertEqual(s["device_requested_bytes"],
                             expected_device[b])
            self.assertEqual(f["device_requested_bytes"],
                             expected_device[b])
            self.assertEqual(s["staging_requested_bytes"], 454320)
            self.assertEqual(f["staging_requested_bytes"], 454320)
            self.assertEqual(s["total_requested_bytes"],
                             expected_total[b])
            self.assertEqual(f["total_requested_bytes"],
                             expected_total[b])
            self.assertEqual(row["array_private"]["strip_rows"], b)
            self.assertEqual(row["array_shared"]["strip_rows"], b)
            self.assertEqual(
                row["array_private"]["declared_bytes_per_invocation"], 4 * b)
            self.assertEqual(
                row["array_shared"]
                ["device_resident_model"]["shared_memory_per_workgroup_bytes"],
                64 * 4 * b)

        ordering = study["ordering"]
        self.assertEqual([o["strip_rows"] for o in ordering],
                         list(HEIGHTS))
        self.assertEqual([o["strip_count"] for o in ordering],
                         [expected_n[b] for b in HEIGHTS])
        self.assertEqual([o["S_commands"] for o in ordering],
                         [expected_s_cmd[b] for b in HEIGHTS])
        self.assertEqual([o["F_commands"] for o in ordering],
                         [expected_f_cmd[b] for b in HEIGHTS])
        self.assertEqual([o["full_commands"] for o in ordering], [2] * 5)
        self.assertEqual([o["full_barriers"] for o in ordering], [5] * 5)
        self.assertEqual([o["state_traffic_bytes"] for o in ordering],
                         [expected_state[b] for b in HEIGHTS])
        self.assertEqual([o["private_bytes_per_invocation"]
                          for o in ordering],
                         [4 * b for b in HEIGHTS])
        self.assertEqual([o["shared_bytes_per_workgroup"]
                          for o in ordering],
                         [64 * 4 * b for b in HEIGHTS])
        self.assertEqual([o["shared_fits_vulkan_min_16k"]
                          for o in ordering],
                         [True, True, False, False, False])
        self.assertEqual([o["shared_fits_32k"] for o in ordering],
                         [True, True, True, True, False])
        self.assertEqual([o["shared_cannot_run_under_32k"]
                          for o in ordering],
                         [False, False, False, False, True])
        self.assertEqual([o["shared_occupancy_48k_fraction"]
                          for o in ordering],
                         [0.25, 0.125, 0.083333, 0.041667, 0.041667])
        self.assertTrue(all(o["shared_fits_illustrative_48k"]
                            for o in ordering))
        self.assertTrue(all(o["spill_2p_private_conditional_bytes"] == 2 * p
                            for o in ordering))
        self.assertTrue(study["evidence_levels"])
        self.assertTrue(study["limits"])
        self.assertTrue(study["falsifiers"])

        target = iir13.height_study(7008, 4672)
        tt = target["table"]
        p_t = 392896512
        self.assertEqual([tt[b]["strip_count"] for b in HEIGHTS],
                         [146, 73, 49, 37, 28])
        self.assertEqual([tt[b]["last_strip_rows"] for b in HEIGHTS],
                         [32, 64, 64, 64, 163])
        self.assertEqual([tt[b]["S"]["commands"] for b in HEIGHTS],
                         [730, 365, 245, 185, 140])
        self.assertEqual([tt[b]["F"]["commands"] for b in HEIGHTS],
                         [584, 292, 196, 148, 112])
        self.assertEqual([tt[b]["S"]["barriers"] for b in HEIGHTS],
                         [733, 368, 248, 188, 143])
        self.assertEqual([tt[b]["F"]["barriers"] for b in HEIGHTS],
                         [587, 295, 199, 151, 115])
        self.assertEqual([tt[b]["state_traffic_bytes"] for b in HEIGHTS],
                         [365985792, 181815552, 121266432,
                          90991872, 68285952])
        self.assertEqual([tt[b]["strip_buffer_bytes"] for b in HEIGHTS],
                         [2691072, 5382144, 8073216,
                          10764288, 14044032])
        self.assertEqual([tt[b]["lines"] for b in HEIGHTS],
                         [21024] * 5)
        self.assertEqual([tt[b]["workgroups_per_b23"] for b in HEIGHTS],
                         [329] * 5)
        self.assertEqual([tt[b]["launched_invocations_per_b23"]
                          for b in HEIGHTS], [21056] * 5)
        self.assertEqual([tt[b]["idle_launched_invocations_per_b23"]
                          for b in HEIGHTS], [32] * 5)
        for b in HEIGHTS:
            self.assertEqual(tt[b]["p_bytes"], p_t)
            self.assertEqual(tt[b]["state_floats_per_line"], 6)
            self.assertEqual(tt[b]["state_bytes_per_line"], 24)
            self.assertEqual(tt[b]["state_bytes_all_lines"], 504576)
            self.assertEqual(tt[b]["state_bytes_per_checkpoint"], 504576)
            self.assertEqual(tt[b]["full"]["commands"], 2)
            self.assertEqual(tt[b]["full"]["barriers"], 5)
            self.assertEqual(tt[b]["full"]["logical_planes"], 9)
            self.assertEqual(tt[b]["full"]["logical_bytes"], 9 * p_t)
            self.assertEqual(tt[b]["S"]["logical_bytes"], 14 * p_t)
            self.assertEqual(tt[b]["F"]["logical_bytes"], 12 * p_t)
            self.assertEqual(tt[b]["F"]["logical_bytes_saved"], 2 * p_t)
        self.assertEqual(
            tt[167]["array_private"]["declared_bytes_launched_per_b23"],
            14065408)
        self.assertEqual(
            tt[167]["array_shared"]["device_resident_model"]
            ["shared_memory_per_workgroup_bytes"], 42752)
        self.assertEqual(
            tt[32]["array_shared"]["device_resident_model"]
            ["shared_memory_per_b23_dispatch_bytes"], 2695168)
        self.assertEqual(
            [o["shared_cannot_run_under_32k"]
             for o in target["ordering"]],
            [False, False, False, False, True])

        full = iir13.strip_height_study()
        self.assertTrue(full["model_only"])
        self.assertFalse(full["compiled"])
        self.assertFalse(full["device_measured"])
        self.assertFalse(full["spill_observed"])
        self.assertTrue(full["cannot_infer_spill_from_spirv_or_capacity"])
        self.assertIsNone(full["measured_residency"])
        self.assertFalse(full["spill_known"])
        self.assertFalse(full["physical_benefit_proven"])
        self.assertFalse(full["device_verified"])
        self.assertFalse(full["gpu_bandwidth_measured"])
        self.assertFalse(full["global_peak_measured"])
        self.assertFalse(full["device_benefit_claim"])
        self.assertEqual(full["strip_heights"], list(HEIGHTS))
        self.assertFalse(full["product_default_changed"])
        self.assertFalse(full["admission_changed"])
        self.assertEqual(full["small"]["strip_heights"], list(HEIGHTS))
        self.assertEqual(full["target"]["strip_heights"], list(HEIGHTS))
        self.assertEqual(full["host_contract"], iir13.host_contract())
        self.assertEqual(full["shader_manifest"], iir13.shader_manifest())

    def test_evidence_limits_failure_conditions_and_interface(self):
        failures = iir13.failure_conditions()
        for key in ("precision_state", "endpoints_seams_tail",
                    "alias_barrier", "dedicated_array_capacity", "evidence"):
            self.assertTrue(failures[key], key)
        text = " ".join(v for values in failures.values() for v in values)
        lower = text.lower()
        for phrase in ("signed zero", "low word", "seam", "tail",
                       "old accumulator", "barrier", "stride",
                       "maxcomputesharedmemorysize", "spir-v", "spill",
                       "product default", "axis order", "global memory peak",
                       "device benefit"):
            self.assertIn(phrase, lower)

        iface = iir13.interface_list()
        self.assertEqual(iface["strip_heights"], list(HEIGHTS))
        self.assertEqual(iface["storage_variants"],
                         ["private", "shared"])
        self.assertEqual(iface["files"]["model"], "iir13.py")
        self.assertEqual(iface["files"]["tests"], "test_iir13.py")
        self.assertEqual(iface["files"]["readme"], "iir13/README.md")
        self.assertEqual(iface["files"]["shader_template"],
                         "iir13/iir13_vertical_fused.template.comp")
        self.assertIn("iir12/iir12_vulkan.cpp",
                      iface["files"]["reused_dir12"])
        self.assertEqual(iface["host_contract"], iir13.host_contract())
        gen = iface["shader_generation"]
        self.assertIn("shader_source", gen["source"])
        self.assertIn("shader_manifest", gen["manifest"])
        self.assertIn("shared_array_layout", gen["shared_layout"])
        self.assertEqual(gen["spv_name_for_reused_host"],
                         "iir12_vertical_fused.spv")
        self.assertIn("private B=64", gen["default_template_configuration"])
        for name in ("shader_source", "shader_manifest",
                     "shared_array_layout", "array_model", "height_study",
                     "strip_height_study", "host_contract",
                     "interface_list"):
            self.assertIn(name, iface["python_api"])
        self.assertIn("model", iface["evidence_separation"])
        self.assertIn("compile", iface["evidence_separation"])
        self.assertIn("device", iface["evidence_separation"])
        limits = " ".join(iface["limits"])
        self.assertIn("16 KiB", limits)
        self.assertIn("1,000,000-pixel", limits)
        self.assertIn("SPIR-V", limits)
        self.assertIn("no dynamic command", limits)
        self.assertIn("no device measurement", limits)
        readme_path = os.path.join(
            os.path.dirname(os.path.abspath(iir13.__file__)),
            "iir13", "README.md")
        self.assertTrue(os.path.exists(readme_path))
        with open(readme_path, "r", encoding="utf-8") as handle:
            readme = handle.read()
        for phrase in ("32, 64, 96, 128 and 167", "shared",
                       "16,384", "SPIR-V", "spill",
                       "iir12_vertical_fused.spv"):
            self.assertIn(phrase, readme)


if __name__ == "__main__":
    unittest.main()
