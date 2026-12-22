"""Pure synthetic tests for iir10 CPU FP32 full/checkpoint reference."""

from __future__ import annotations

import math
import os
import random
import struct
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import iir10  # noqa: E402


SIGMAS = (3.2, 6.0, 10.0)
ACTIVE = (True, True, True)
WEIGHT = (0.25, 0.5, 0.75)


def _values(count: int, seed: int, scale: float = 2.0):
    rng = random.Random(seed)
    return [iir10.f32(rng.uniform(-scale, scale)) for _ in range(count)]


def _bits(value: float) -> bytes:
    return struct.pack("<f", value)


def _ref_yvv_words(sigmas, active):
    """Independent numeric.cpp yvv_coeffs + blur.cpp split reference."""
    rows = []
    for c in range(3):
        if not (active[c] and sigmas[c] > 0.0):
            rows.append([0.0] * 8)
            continue
        sigma = float(sigmas[c])
        if sigma >= 2.5:
            q = 0.98711 * sigma - 0.96330
        else:
            q = 3.97156 - 4.14554 * math.sqrt(1.0 - 0.26891 * sigma)
        q2 = q * q
        q3 = q2 * q
        b0 = 1.57825 + 2.44413 * q + 1.4281 * q2 + 0.422205 * q3
        b1 = 2.44413 * q + 2.85619 * q2 + 1.26661 * q3
        b2 = -(1.4281 * q2 + 1.26661 * q3)
        b3 = 0.422205 * q3
        vals = (
            1.0 - (b1 + b2 + b3) / b0,
            b1 / b0,
            b2 / b0,
            b3 / b0,
        )
        words = []
        for value in vals:
            hi = struct.unpack("<f", struct.pack("<f", value))[0]
            lo = struct.unpack("<f", struct.pack("<f", value - float(hi)))[0]
            words.extend([hi, lo])
        rows.append(words)
    return rows


class Iir10Test(unittest.TestCase):
    def test_fp32_math_coefficients_and_fused_split_modes(self):
        self.assertEqual(_bits(iir10.f32(-0.0)), struct.pack("<f", -0.0))
        with self.assertRaises(ValueError):
            iir10.f32(1e39)
        tiny = math.ldexp(1.0, -149)
        self.assertEqual(iir10.f32(tiny), tiny)
        coeffs = iir10.yvv_coeffs(3.2)
        self.assertEqual(len(coeffs), 4)
        self.assertAlmostEqual(sum(coeffs), 1.0, places=12)
        with self.assertRaises(ValueError):
            iir10.yvv_coeffs(-1.0)

        width, height = 4, 3
        n = width * height * 3
        frame = _values(n, 101)
        acc = _values(n, 202)
        full_f = iir10.run_full_component(
            frame, width, height, SIGMAS, ACTIVE, WEIGHT, acc,
            fused_fma=True)
        full_s = iir10.run_full_component(
            frame, width, height, SIGMAS, ACTIVE, WEIGHT, acc,
            fused_fma=False)
        self.assertTrue(iir10.compare_f32(
            full_f["output"], full_s["output"])["exact"])
        self.assertEqual(
            iir10.iir_full(frame, width, height, SIGMAS, ACTIVE, WEIGHT, acc,
                           fused_fma=True),
            full_f["output"])

        stream_f = iir10.run_checkpoint_component(
            frame, width, height, SIGMAS, ACTIVE, WEIGHT, list(acc),
            strip_rows=2, fused_fma=True)
        stream_s = iir10.run_checkpoint_component(
            frame, width, height, SIGMAS, ACTIVE, WEIGHT, list(acc),
            strip_rows=2, fused_fma=False)
        self.assertTrue(iir10.compare_f32(
            stream_f["output"], full_f["output"])["exact"])
        self.assertTrue(iir10.compare_f32(
            stream_s["output"], full_s["output"])["exact"])
        self.assertTrue(iir10.compare_f32(
            stream_f["output"], stream_s["output"])["exact"])

    def test_full_vs_streaming_odd_tails_and_seams(self):
        cases = [
            (9, 7, 3),
            (17, 11, 5),  # odd width beyond 16-pixel chunk, tail 1
            (18, 10, 4),  # tail remainder 2
            (1, 7, 3),    # single column
            (7, 1, 1),    # single row / no checkpoint
        ]
        for width, height, strip_rows in cases:
            with self.subTest(width=width, height=height,
                              strip_rows=strip_rows):
                n_pixels = width * height * 3
                frame = _values(n_pixels, 11 + width * 17 + height)
                acc = _values(n_pixels, 29 + width * 13 + height)
                frame_before = list(frame)
                acc_before = list(acc)
                full = iir10.run_full_component(
                    frame, width, height, SIGMAS, ACTIVE, WEIGHT, acc,
                    fused_fma=True)
                live = list(acc)
                stream = iir10.run_checkpoint_component(
                    frame, width, height, SIGMAS, ACTIVE, WEIGHT, live,
                    strip_rows=strip_rows, fused_fma=True,
                    inplace_accumulator=True)
                cmp = iir10.compare_f32(stream["output"], full["output"])
                self.assertTrue(cmp["exact"], cmp)
                self.assertIs(stream["output"], live)
                self.assertEqual(frame, frame_before)
                self.assertEqual(acc, acc_before)
                strips = (height + strip_rows - 1) // strip_rows
                self.assertEqual(stream["strip_count"], strips)
                self.assertEqual(stream["last_strip_rows"],
                                 height - (strips - 1) * strip_rows)
                self.assertEqual(len(stream["forward_checkpoints"]),
                                 strips - 1)
                self.assertEqual(len(stream["backward_carry_states"]),
                                 strips - 1)
                lines = width * 3
                state_bytes = lines * 6 * 4
                bottom_bytes = lines * 4
                traffic = stream["state_traffic"]
                self.assertEqual(traffic["checkpoint_write_bytes"],
                                 (strips - 1) * state_bytes)
                self.assertEqual(traffic["checkpoint_read_bytes"],
                                 2 * (strips - 1) * state_bytes)
                self.assertEqual(traffic["backward_carry_write_bytes"],
                                 (strips - 1) * state_bytes)
                self.assertEqual(traffic["backward_carry_read_bytes"],
                                 (strips - 1) * state_bytes)
                self.assertEqual(traffic["bottom_seed_write_bytes"],
                                 bottom_bytes)
                self.assertEqual(traffic["bottom_seed_read_bytes"],
                                 bottom_bytes)
                expected_total = (
                    5 * (strips - 1) * state_bytes + 2 * bottom_bytes)
                self.assertEqual(traffic["total_bytes"], expected_total)
                self.assertEqual(traffic["expected_total_bytes"],
                                 expected_total)
                self.assertEqual(stream["dispatches_emulated"], 5 * strips)
                # Explicit seam rows around every strip boundary.
                row_len = width * 3
                seam_rows = set()
                for y0 in range(strip_rows, height, strip_rows):
                    seam_rows.add(y0 - 1)
                    seam_rows.add(y0)
                for row in sorted(seam_rows):
                    a = stream["output"][row * row_len:(row + 1) * row_len]
                    b = full["output"][row * row_len:(row + 1) * row_len]
                    self.assertTrue(iir10.compare_f32(a, b)["exact"],
                                    f"seam row {row}")

    def test_endpoints_checkpoints_carry_and_old_acc_aliases(self):
        width, height, strip_rows = 3, 4, 1
        n_pixels = width * height * 3
        frame = _values(n_pixels, 77)
        acc = _values(n_pixels, 88)
        full = iir10.run_full_component(
            frame, width, height, SIGMAS, ACTIVE, WEIGHT, acc,
            fused_fma=True)
        live = list(acc)
        stream = iir10.run_checkpoint_component(
            frame, width, height, SIGMAS, ACTIVE, WEIGHT, live,
            strip_rows=strip_rows, fused_fma=True,
            inplace_accumulator=True)
        self.assertTrue(iir10.compare_f32(
            stream["output"], full["output"])["exact"])
        self.assertEqual(stream["strip_count"], height)
        self.assertEqual(stream["last_strip_rows"], 1)
        lines = width * 3
        state_len = lines * 6
        vf = full["vertical_forward_plane"]
        bw = full["vertical_backward_plane"]
        horiz = full["horizontal_plane"]
        # Forward checkpoint at each strip top stores exact w1/w2/w3 pairs.
        for target_strip in range(1, height):
            y0 = target_strip
            prev = y0 - 1
            ckpt = stream["forward_checkpoints"][target_strip - 1]
            self.assertEqual(len(ckpt), state_len)
            for x in range(width):
                for c in range(3):
                    line = x * 3 + c
                    off = line * 6
                    top_seed = horiz[x * 3 + c]
                    self.assertEqual(
                        ckpt[off],
                        vf[((prev) * width + x) * 3 + c])
                    if prev - 1 >= 0:
                        exp_w2 = vf[((prev - 1) * width + x) * 3 + c]
                    else:
                        exp_w2 = top_seed
                    if prev - 2 >= 0:
                        exp_w3 = vf[((prev - 2) * width + x) * 3 + c]
                    else:
                        exp_w3 = top_seed
                    self.assertEqual(ckpt[off + 2], exp_w2)
                    self.assertEqual(ckpt[off + 4], exp_w3)
        # Bottom forward seed is the last vertical-forward high word.
        for x in range(width):
            for c in range(3):
                line = x * 3 + c
                self.assertEqual(
                    stream["bottom_forward"][line],
                    vf[((height - 1) * width + x) * 3 + c])
        # Backward carry state at target strip j is the exact y1..y3 state
        # after processing strip j+1's top row.
        for target in range(height - 1):
            k = target + 1  # top row of the producing strip
            carry = stream["backward_carry_states"][target]
            self.assertEqual(len(carry), state_len)
            for x in range(width):
                for c in range(3):
                    line = x * 3 + c
                    off = line * 6
                    seed = vf[((height - 1) * width + x) * 3 + c]
                    exp_y1 = bw[((k) * width + x) * 3 + c]
                    exp_y2 = (bw[((k + 1) * width + x) * 3 + c]
                              if k + 1 <= height - 1 else seed)
                    exp_y3 = (bw[((k + 2) * width + x) * 3 + c]
                              if k + 2 <= height - 1 else seed)
                    self.assertEqual(carry[off], exp_y1)
                    self.assertEqual(carry[off + 2], exp_y2)
                    self.assertEqual(carry[off + 4], exp_y3)

        # Old accumulator is read/written in place; input stays separate.
        self.assertIs(stream["output"], live)
        self.assertTrue(stream["result_aliases_old_acc"])
        acc_copy = list(acc)
        noninplace = iir10.run_checkpoint_component(
            frame, width, height, SIGMAS, ACTIVE, WEIGHT, acc,
            strip_rows=strip_rows, fused_fma=True,
            inplace_accumulator=False)
        self.assertIsNot(noninplace["output"], acc)
        self.assertEqual(acc, acc_copy)
        self.assertTrue(iir10.compare_f32(
            noninplace["output"], full["output"])["exact"])
        with self.assertRaises(ValueError):
            iir10.run_checkpoint_component(
                frame, width, height, SIGMAS, ACTIVE, WEIGHT, frame,
                strip_rows=strip_rows)
        with self.assertRaises(ValueError):
            iir10.run_full_component(
                frame, width, height, SIGMAS, ACTIVE, WEIGHT, frame)

    def test_negative_controls_axis_faults_tail_and_rounding(self):
        width, height, strip_rows = 7, 5, 2
        n_pixels = width * height * 3
        frame = _values(n_pixels, 303)
        acc = _values(n_pixels, 404)
        full = iir10.run_full_component(
            frame, width, height, SIGMAS, ACTIVE, WEIGHT, acc,
            fused_fma=True)
        stream = iir10.run_checkpoint_component(
            frame, width, height, SIGMAS, ACTIVE, WEIGHT, list(acc),
            strip_rows=strip_rows, fused_fma=True)
        self.assertTrue(iir10.compare_f32(
            stream["output"], full["output"])["exact"])

        # Wrong axis order changes binary32 rounding.
        full_vh = iir10.run_full_component(
            frame, width, height, SIGMAS, ACTIVE, WEIGHT, acc,
            fused_fma=True, axis_order="vh")
        axis_cmp = iir10.compare_f32(full_vh["output"], full["output"])
        self.assertFalse(axis_cmp["exact"])
        self.assertGreater(axis_cmp["mismatch_count"], 0)

        # State reset per strip, skipped tail row and forward-into-old_acc
        # aliasing are independent negative controls.
        for fault in ("reset_state_at_strip", "tail_one_row_short",
                      "forward_into_old_acc"):
            with self.subTest(fault=fault):
                bad = iir10.run_checkpoint_component(
                    frame, width, height, SIGMAS, ACTIVE, WEIGHT,
                    list(acc), strip_rows=strip_rows, fused_fma=True,
                    fault=fault)
                cmp = iir10.compare_f32(bad["output"], full["output"])
                self.assertFalse(cmp["exact"], fault)
                self.assertGreater(cmp["mismatch_count"], 0)
                self.assertEqual(bad["fault"], fault)
        # Dropped low words are detected independently in exported states
        # even when high-word output happens to round identically.
        for fault, key in (
                ("drop_forward_state_lo", "forward_checkpoints"),
                ("drop_backward_carry_lo", "backward_carry_states")):
            with self.subTest(low_word_fault=fault):
                bad = iir10.run_checkpoint_component(
                    frame, width, height, SIGMAS, ACTIVE, WEIGHT,
                    list(acc), strip_rows=strip_rows, fused_fma=True,
                    fault=fault)
                flat_bad = [v for state in bad[key] for v in state]
                flat_good = [v for state in stream[key] for v in state]
                cmp = iir10.compare_f32(flat_bad, flat_good)
                self.assertFalse(cmp["exact"], fault)
                self.assertGreater(cmp["mismatch_count"], 0)

        # Both fused-FMA and split-product modes are bit exact; moderate
        # normal inputs give the same error-free products in both modes.
        frame_ramp = [
            iir10.f32(((i % 23) - 11) / 3.0) for i in range(n_pixels)]
        acc_ramp = [
            iir10.f32(((i % 17) - 8) / 5.0) for i in range(n_pixels)]
        ff = iir10.run_full_component(
            frame_ramp, width, height, SIGMAS, ACTIVE, WEIGHT, acc_ramp,
            fused_fma=True)
        fs = iir10.run_full_component(
            frame_ramp, width, height, SIGMAS, ACTIVE, WEIGHT, acc_ramp,
            fused_fma=False)
        self.assertTrue(iir10.compare_f32(
            ff["output"], fs["output"])["exact"])
        sf = iir10.run_checkpoint_component(
            frame_ramp, width, height, SIGMAS, ACTIVE, WEIGHT,
            list(acc_ramp), strip_rows=strip_rows, fused_fma=True)
        ss = iir10.run_checkpoint_component(
            frame_ramp, width, height, SIGMAS, ACTIVE, WEIGHT,
            list(acc_ramp), strip_rows=strip_rows, fused_fma=False)
        self.assertTrue(iir10.compare_f32(
            sf["output"], ff["output"])["exact"])
        self.assertTrue(iir10.compare_f32(
            ss["output"], fs["output"])["exact"])
        self.assertTrue(iir10.compare_f32(
            sf["output"], ss["output"])["exact"])

    def test_inactive_extremes_identity_and_validation(self):
        # Inactive channel: identity horizontal, weighted old_acc in vertical.
        width, height, strip_rows = 5, 4, 2
        n_pixels = width * height * 3
        frame = _values(n_pixels, 55)
        acc = _values(n_pixels, 66)
        active = (True, False, True)
        full = iir10.run_full_component(
            frame, width, height, SIGMAS, active, WEIGHT, acc)
        stream = iir10.run_checkpoint_component(
            frame, width, height, SIGMAS, active, WEIGHT, list(acc),
            strip_rows=strip_rows)
        self.assertTrue(iir10.compare_f32(
            stream["output"], full["output"])["exact"])
        for x in range(width):
            line = x * 3 + 1
            self.assertEqual(_bits(stream["bottom_forward"][line]),
                             _bits(0.0))
            for y in range(height):
                idx = ((y * width) + x) * 3 + 1
                expected = iir10.f32(
                    acc[idx] + iir10.f32(WEIGHT[1] * frame[idx]))
                self.assertEqual(_bits(stream["output"][idx]),
                                 _bits(expected))

        # No active channel is pure identity without acc.
        small = [iir10.f32(v) for v in (0.0, -0.0, 1.0, -2.0, 3.0, -4.0,
                                        5.0, -6.0, 7.0, -8.0, 9.0, -10.0)]
        identity = iir10.run_full_component(
            small, 2, 2, SIGMAS, (False, False, False), WEIGHT)
        self.assertTrue(iir10.compare_f32(
            identity["output"], small)["exact"])
        mixed_identity = iir10.run_full_component(
            small, 2, 2, SIGMAS, (False, False, False), WEIGHT,
            list(small))
        for i in range(len(small)):
            expected = iir10.f32(
                small[i] + iir10.f32(WEIGHT[i % 3] * small[i]))
            self.assertEqual(_bits(mixed_identity["output"][i]),
                             _bits(expected))

        # Extreme finite values and signed zeros preserve bit-exact parity.
        specials = [
            0.0, -0.0, math.ldexp(1.0, -149), -math.ldexp(1.0, -149),
            1e20, -1e20, 1e-20, -1e-20, 7.0, -9.0, 0.5, -0.25,
        ]
        w2, h2 = 4, 3
        n2 = w2 * h2 * 3
        frame2 = [iir10.f32(specials[i % len(specials)])
                  for i in range(n2)]
        acc2 = [iir10.f32(specials[(i * 5 + 3) % len(specials)])
                for i in range(n2)]
        full2 = iir10.run_full_component(
            frame2, w2, h2, SIGMAS, ACTIVE, WEIGHT, acc2)
        stream2 = iir10.run_checkpoint_component(
            frame2, w2, h2, SIGMAS, ACTIVE, WEIGHT, list(acc2),
            strip_rows=2)
        self.assertTrue(iir10.compare_f32(
            stream2["output"], full2["output"])["exact"])

        # Validation and alias rejection.
        with self.assertRaises(ValueError):
            iir10.run_full_component(small, 0, 2, SIGMAS, ACTIVE)
        with self.assertRaises(ValueError):
            iir10.run_full_component(small, 2, 2, SIGMAS, (True, False))
        with self.assertRaises(ValueError):
            iir10.run_full_component(small, 2, 2, (-1.0, 3.0, 3.0), ACTIVE)
        with self.assertRaises(ValueError):
            iir10.run_full_component(small, 2, 2, SIGMAS, ACTIVE,
                                     weight=(1.0, float("nan"), 1.0))
        with self.assertRaises(ValueError):
            iir10.run_full_component(small[:-1], 2, 2, SIGMAS, ACTIVE)
        with self.assertRaises(ValueError):
            iir10.run_full_component([float("nan")] + small[1:], 2, 2,
                                     SIGMAS, ACTIVE)
        with self.assertRaises(ValueError):
            iir10.run_checkpoint_component(small, 2, 2, SIGMAS, ACTIVE,
                                           WEIGHT, None, strip_rows=1)
        with self.assertRaises(ValueError):
            iir10.run_checkpoint_component(small, 2, 2, SIGMAS, ACTIVE,
                                           WEIGHT, tuple(small),
                                           strip_rows=1,
                                           inplace_accumulator=True)
        with self.assertRaises(ValueError):
            iir10.run_checkpoint_component(small, 2, 2, SIGMAS, ACTIVE,
                                           WEIGHT, list(small),
                                           strip_rows=0)
        with self.assertRaises(ValueError):
            iir10.run_checkpoint_component(small, 2, 2, SIGMAS, ACTIVE,
                                           WEIGHT, list(small),
                                           strip_rows=3)
        with self.assertRaises(ValueError):
            iir10.run_checkpoint_component(small, 2, 2, SIGMAS, ACTIVE,
                                           WEIGHT, list(small),
                                           strip_rows=1, fault="bad")
        with self.assertRaises(ValueError):
            iir10.run_full_component(small, 2, 2, SIGMAS, ACTIVE,
                                     axis_order="vv")
        with self.assertRaises(ValueError):
            iir10.run_full_component(small, 2, 2, SIGMAS, ACTIVE,
                                     fused_fma=1)

    def test_gpu_case_export_json_binary_compare_and_plan(self):
        case = iir10.make_case(
            width=17, height=11, strip_rows=5, pattern="mixed",
            seed=11, fused_fma=True)
        self.assertEqual(case["format"], "iir10-cpu-case-v1")
        self.assertEqual((case["width"], case["height"]), (17, 11))
        self.assertEqual(case["strip_count"], 3)
        self.assertEqual(case["last_strip_rows"], 1)
        self.assertEqual(case["strip_ranges"],
                         [[0, 5], [5, 10], [10, 11]])
        self.assertTrue(case["parity"]["exact"])
        self.assertEqual(len(case["coefficients"]), 3)
        self.assertTrue(all(len(row) == 8
                            for row in case["coefficients"]))
        self.assertEqual(case["active_effective"], [True, True, True])
        n_pixels = 17 * 11 * 3
        self.assertEqual(len(case["frames"]["input"]), n_pixels)
        self.assertEqual(len(case["frames"]["old_acc"]), n_pixels)
        self.assertEqual(len(case["expected"]["output"]), n_pixels)
        self.assertEqual(len(case["expected"]["horizontal_plane"]), n_pixels)
        self.assertEqual(len(case["expected"]["vertical_forward_plane"]),
                         n_pixels)
        self.assertEqual(len(case["expected"]["vertical_backward_plane"]),
                         n_pixels)
        self.assertEqual(len(case["expected"]["bottom_forward"]), 17 * 3)
        self.assertEqual(len(case["expected"]["checkpoints"]), 2)
        self.assertEqual(len(case["expected"]["backward_carry_states"]), 2)
        for matrix in (case["expected"]["checkpoints"],
                       case["expected"]["backward_carry_states"]):
            for row in matrix:
                self.assertEqual(len(row), 17 * 3 * 6)
        self.assertTrue(iir10.compare_f32(
            case["expected"]["output"],
            case["expected"]["streaming_output"])["exact"])
        state_bytes = 17 * 3 * 6 * 4
        bottom_bytes = 17 * 3 * 4
        traffic = case["expected"]["state_traffic"]
        self.assertEqual(traffic["total_bytes"],
                         5 * 2 * state_bytes + 2 * bottom_bytes)
        self.assertEqual(traffic["total_bytes"], 12648)
        plan = case["plan"]
        self.assertEqual(len(plan), 15)
        self.assertEqual(plan[0]["phase"], "A1_horizontal_strip")
        self.assertEqual(plan[0]["strip"], 0)
        self.assertEqual(plan[-1]["phase"],
                         "B3_vertical_backward_accumulate")
        self.assertEqual(plan[-1]["strip"], 0)
        for idx, step in enumerate(plan):
            self.assertEqual(step["step"], idx)
            self.assertEqual(step["barrier_before"], idx > 0)
            for dep in step["depends_on"]:
                self.assertLess(dep, idx)

        # JSON export/import.
        text = iir10.export_json(case)
        self.assertNotIn("NaN", text)
        loaded = iir10.import_json(text)
        self.assertEqual(loaded, case)
        self.assertTrue(iir10.compare_f32(
            loaded["frames"]["input"],
            case["frames"]["input"])["exact"])
        self.assertTrue(iir10.compare_f32(
            loaded["expected"]["output"],
            case["expected"]["output"])["exact"])

        # Binary export/import restores metadata and exact float32 arrays.
        blob = iir10.pack_binary(case)
        self.assertEqual(blob[:8], b"IIR10BIN")
        restored = iir10.unpack_binary(blob)
        self.assertEqual(restored, case)
        for path in (
            ("frames", "input"), ("frames", "old_acc"),
            ("expected", "output"), ("expected", "horizontal_plane"),
            ("expected", "vertical_forward_plane"),
            ("expected", "bottom_forward"),
        ):
            left = iir10._get_path(case, path)
            right = iir10._get_path(restored, path)
            self.assertTrue(iir10.compare_f32(left, right)["exact"])
        for path in (("expected", "checkpoints"),
                     ("expected", "backward_carry_states")):
            left = [v for row in iir10._get_path(case, path) for v in row]
            right = [v for row in iir10._get_path(restored, path)
                     for v in row]
            self.assertTrue(iir10.compare_f32(left, right)["exact"])
        # Empty checkpoint matrices (single strip) also round-trip.
        case1 = iir10.make_case(
            width=3, height=2, strip_rows=2, pattern="ramp", seed=3)
        self.assertEqual(case1["expected"]["checkpoints"], [])
        self.assertEqual(case1["expected"]["backward_carry_states"], [])
        self.assertEqual(iir10.unpack_binary(iir10.pack_binary(case1)),
                         case1)

        # Packed float helpers and comparison diagnostics.
        vals = [0.0, -0.0, math.ldexp(1.0, -149), 1.0, -2.5]
        packed = iir10.pack_f32(vals)
        unpacked = iir10.unpack_f32(packed)
        self.assertTrue(iir10.compare_f32(vals, unpacked)["exact"])
        for a, b in zip(vals, unpacked):
            self.assertEqual(_bits(a), _bits(b))
        same = iir10.compare_f32(case["expected"]["output"],
                                 case["expected"]["output"])
        self.assertTrue(same["exact"])
        self.assertEqual(same["mismatch_count"], 0)
        tampered = list(case["expected"]["output"])
        target_index = None
        for idx, value in enumerate(tampered):
            if math.isfinite(value) and abs(value) < 1e6:
                tampered[idx] = iir10.f32(value + 0.25)
                target_index = idx
                break
        self.assertIsNotNone(target_index)
        bad = iir10.compare_f32(tampered, case["expected"]["output"])
        self.assertFalse(bad["exact"])
        self.assertGreaterEqual(bad["mismatch_count"], 1)
        self.assertEqual(bad["first_mismatch"], target_index)
        signed_zero = iir10.compare_f32([0.0], [-0.0])
        self.assertFalse(signed_zero["exact"])
        self.assertEqual(signed_zero["mismatch_count"], 1)

    def test_i1_tail1_bidirectional_state_trace_and_low_word_counterexamples(self):
        width, height, strip_rows = 3, 335, 167
        n_pixels = width * height * 3
        frame = _values(n_pixels, 9101)
        acc = _values(n_pixels, 9102)
        full = iir10.run_full_component(
            frame, width, height, SIGMAS, ACTIVE, WEIGHT, list(acc),
            fused_fma=True, trace_states=True)
        live = list(acc)
        stream = iir10.run_checkpoint_component(
            frame, width, height, SIGMAS, ACTIVE, WEIGHT, live,
            strip_rows=strip_rows, fused_fma=True)
        self.assertEqual(stream["strip_count"], 3)
        self.assertEqual(stream["last_strip_rows"], 1)
        self.assertEqual(len(full["vertical_forward_state_rows"]), height)
        self.assertEqual(len(full["vertical_backward_state_rows"]), height)
        self.assertTrue(iir10.compare_f32(
            stream["output"], full["output"])["exact"])
        lines = width * 3
        state_len = lines * 6

        forward_refs = []
        for target_strip in (1, 2):
            y0 = target_strip * strip_rows
            ref = full["vertical_forward_state_rows"][y0 - 1]
            forward_refs.append(ref)
            ckpt = stream["forward_checkpoints"][target_strip - 1]
            self.assertEqual(len(ckpt), state_len)
            cmp = iir10.compare_f32(ckpt, ref)
            self.assertTrue(cmp["exact"], (target_strip, cmp))

        backward_refs = []
        for target in (0, 1):
            top_row = (target + 1) * strip_rows
            ref = full["vertical_backward_state_rows"][top_row]
            backward_refs.append(ref)
            carry = stream["backward_carry_states"][target]
            self.assertEqual(len(carry), state_len)
            cmp = iir10.compare_f32(carry, ref)
            self.assertTrue(cmp["exact"], (target, cmp))

        # Last-row forward seed (bottom xn) is the high word of w1 at H-1.
        last_state = full["vertical_forward_state_rows"][height - 1]
        last_plane_offset = (height - 1) * lines
        for line in range(lines):
            self.assertEqual(_bits(stream["bottom_forward"][line]),
                             _bits(last_state[line * 6]))
            self.assertEqual(
                _bits(last_state[line * 6]),
                _bits(full["vertical_forward_plane"][last_plane_offset + line]))

        # Tail-1 strip boundary/seam rows match full-frame bitwise.
        for y in (strip_rows - 1, strip_rows,
                  2 * strip_rows - 1, 2 * strip_rows):
            left = stream["output"][y * lines:(y + 1) * lines]
            right = full["output"][y * lines:(y + 1) * lines]
            self.assertTrue(iir10.compare_f32(left, right)["exact"], y)

        def has_nonzero_lo(states):
            for state in states:
                for line in range(lines):
                    off = line * 6
                    for k in (1, 3, 5):
                        if _bits(state[off + k]) != _bits(0.0):
                            return True
            return False

        self.assertTrue(has_nonzero_lo([stream["forward_checkpoints"][0]]))
        self.assertTrue(has_nonzero_lo([stream["backward_carry_states"][0]]))

        def drop_lows(states):
            bad = [list(state) for state in states]
            for state in bad:
                for line in range(lines):
                    off = line * 6
                    state[off + 1] = 0.0
                    state[off + 3] = 0.0
                    state[off + 5] = 0.0
            return bad

        bad_forward = drop_lows(stream["forward_checkpoints"])
        cmp = iir10.compare_f32(bad_forward[0], forward_refs[0])
        self.assertFalse(cmp["exact"])
        self.assertGreater(cmp["mismatch_count"], 0)
        for line in range(lines):
            off = line * 6
            for k in (0, 2, 4):
                self.assertEqual(
                    _bits(bad_forward[0][off + k]),
                    _bits(forward_refs[0][off + k]))

        bad_backward = drop_lows(stream["backward_carry_states"])
        cmp = iir10.compare_f32(bad_backward[0], backward_refs[0])
        self.assertFalse(cmp["exact"])
        self.assertGreater(cmp["mismatch_count"], 0)
        for line in range(lines):
            off = line * 6
            for k in (1, 3, 5):
                self.assertEqual(_bits(bad_backward[0][off + k]),
                                 _bits(0.0))

    def test_i2_fp32_overflow_inf_rejection_and_finite_contract(self):
        for bad in (1e39, -1e39, float("inf"), float("-inf"), float("nan")):
            with self.assertRaises(ValueError):
                iir10.f32(bad)
        with self.assertRaises(ValueError):
            iir10.yvv_coeffs(1e308)
        with self.assertRaises(ValueError):
            iir10.make_case(
                width=1, height=1, strip_rows=1,
                sigmas=(0.0, 0.0, 0.0), weight=(2.0, 2.0, 2.0),
                frame=[3e38] * 3, accumulator=[0.0] * 3)
        with self.assertRaises(ValueError):
            iir10.run_full_component(
                [3e38] * 3, 1, 1, (0.0, 0.0, 0.0),
                (False, False, False), (2.0, 2.0, 2.0), [0.0] * 3)
        with self.assertRaises(ValueError):
            iir10.run_checkpoint_component(
                [3e38] * 3, 1, 1, (0.0, 0.0, 0.0),
                (False, False, False), (2.0, 2.0, 2.0),
                [0.0] * 3, strip_rows=1)
        with self.assertRaises(ValueError):
            iir10.run_full_component(
                [4e38] * 3, 1, 1, SIGMAS, ACTIVE, WEIGHT)
        with self.assertRaises(ValueError):
            iir10.compare_f32([float("inf")], [float("inf")])
        with self.assertRaises(ValueError):
            iir10.compare_f32([float("nan")], [float("nan")])
        with self.assertRaises(ValueError):
            iir10.pack_f32([float("inf")])

        case = iir10.make_case(
            width=3, height=2, strip_rows=1, pattern="ramp", seed=7)
        arrays = {
            "input": case["frames"]["input"],
            "old_acc": case["frames"]["old_acc"],
            "weight": case["weight"],
            "coefficients": [v for row in case["coefficients"]
                             for v in row],
            "output": case["expected"]["output"],
            "horizontal": case["expected"]["horizontal_plane"],
            "vertical_forward": case["expected"]["vertical_forward_plane"],
            "vertical_backward": case["expected"]["vertical_backward_plane"],
            "bottom": case["expected"]["bottom_forward"],
        }
        for key in ("checkpoints", "backward_carry_states"):
            arrays[key] = [v for state in case["expected"][key]
                           for v in state]
        self.assertEqual(len(arrays["coefficients"]), 24)
        for label, values in arrays.items():
            self.assertTrue(all(math.isfinite(v) for v in values), label)

    def test_i3_make_case_rejects_same_frame_accumulator_object(self):
        shared = [0.25, -0.5, 0.75]
        with self.assertRaises(ValueError):
            iir10.make_case(height=1, width=1, strip_rows=1,
                            frame=shared, accumulator=shared)
        shared_tuple = tuple(shared)
        with self.assertRaises(ValueError):
            iir10.make_case(width=1, height=1, strip_rows=1,
                            frame=shared_tuple, accumulator=shared_tuple)
        with self.assertRaises(ValueError):
            iir10.run_full_component(
                shared, 1, 1, SIGMAS, ACTIVE, WEIGHT, shared)
        with self.assertRaises(ValueError):
            iir10.run_checkpoint_component(
                shared, 1, 1, SIGMAS, ACTIVE, WEIGHT, shared, strip_rows=1)
        distinct = iir10.make_case(
            width=1, height=1, strip_rows=1,
            frame=list(shared), accumulator=list(shared))
        self.assertEqual(distinct["width"], 1)
        self.assertEqual(len(distinct["frames"]["input"]), 3)

    def test_i4_effective_coefficient_24_word_lock_zero_blocks_and_stepwise_mix(self):
        sigmas = (3.2, 6.0, 10.0)
        eff = iir10.effective_coefficients(sigmas, (True, True, True))
        ref = _ref_yvv_words(sigmas, (True, True, True))
        self.assertEqual(eff["active_effective"], [True, True, True])
        flat = [v for row in eff["coefficients"] for v in row]
        self.assertEqual(len(flat), 24)
        self.assertTrue(all(math.isfinite(v) for v in flat))
        for got_row, ref_row in zip(eff["coefficients"], ref):
            self.assertEqual(len(got_row), 8)
            for got, expected in zip(got_row, ref_row):
                self.assertEqual(_bits(got), _bits(expected))
        small = [iir10.f32(v) for v in (0.5, -0.25, 0.125)]
        full = iir10.run_full_component(
            small, 1, 1, sigmas, (True, True, True), WEIGHT)
        flat_full = [v for row in full["coefficients"] for v in row]
        self.assertEqual(len(flat_full), 24)
        for got, expected in zip(flat_full, flat):
            self.assertEqual(_bits(got), _bits(expected))

        # active=True with sigma=0 disables the channel and yields a zero block.
        eff_zero = iir10.effective_coefficients(
            (0.0, 3.2, 6.0), (True, True, True))
        self.assertEqual(eff_zero["active_effective"],
                         [False, True, True])
        self.assertTrue(all(_bits(v) == _bits(0.0)
                            for v in eff_zero["coefficients"][0]))
        ref_zero = _ref_yvv_words((0.0, 3.2, 6.0), (True, True, True))
        for c in (1, 2):
            for got, expected in zip(eff_zero["coefficients"][c],
                                     ref_zero[c]):
                self.assertEqual(_bits(got), _bits(expected))

        # active=False with sigma>0 is a disabled zero block.
        eff_off = iir10.effective_coefficients(
            (3.2, 6.0, 10.0), (False, True, True))
        self.assertEqual(eff_off["active_effective"],
                         [False, True, True])
        self.assertTrue(all(_bits(v) == _bits(0.0)
                            for v in eff_off["coefficients"][0]))
        eff_off_huge = iir10.effective_coefficients(
            (1e308, 3.2, 6.0), (False, True, True))
        self.assertEqual(eff_off_huge["active_effective"],
                         [False, True, True])
        self.assertTrue(all(_bits(v) == _bits(0.0)
                            for v in eff_off_huge["coefficients"][0]))

        # Final accumulation must round weight*value first, then add old_acc:
        # (1+2^-23)*(1-2^-23) rounds to 1, and 1 + (-1) is positive zero.
        a = iir10.f32(1.0 + math.ldexp(1.0, -23))
        b = iir10.f32(1.0 - math.ldexp(1.0, -23))
        self.assertEqual(_bits(iir10.f32(a * b)), _bits(1.0))
        step = iir10.mix_accumulate(iir10.f32(-1.0), b, a)
        self.assertEqual(_bits(step), _bits(0.0))
        self.assertNotEqual(_bits(step), _bits(-0.0))
        fused = iir10.f32(a * b - 1.0)
        self.assertEqual(_bits(fused),
                         _bits(iir10.f32(-math.ldexp(1.0, -46))))
        self.assertNotEqual(_bits(fused), _bits(step))

        frame = [a, a, a]
        acc = [iir10.f32(-1.0)] * 3
        weight = (b, b, b)
        full_mix = iir10.run_full_component(
            frame, 1, 1, (0.0, 0.0, 0.0), (True, True, True),
            weight, acc)
        stream_mix = iir10.run_checkpoint_component(
            frame, 1, 1, (0.0, 0.0, 0.0), (True, True, True),
            weight, list(acc), strip_rows=1)
        self.assertEqual(full_mix["active_effective"],
                         [False, False, False])
        self.assertTrue(all(_bits(v) == _bits(0.0)
                            for row in full_mix["coefficients"] for v in row))
        for value in full_mix["output"] + stream_mix["output"]:
            self.assertEqual(_bits(value), _bits(0.0))


if __name__ == "__main__":
    unittest.main()
