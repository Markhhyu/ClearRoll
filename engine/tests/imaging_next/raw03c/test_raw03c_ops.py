"""CPU tests for RAW-03C operators A/C/D/D2 and frozen INV-03..08 checks."""

from __future__ import annotations

import math
import unittest

import numpy as np

import raw03c_ops as ops


class CalibrationTest(unittest.TestCase):
    def test_calibration_full_slider_and_pivot(self):
        self.assertEqual(ops.ARMS, ("A", "C", "D", "D2"))
        self.assertAlmostEqual(ops.D2_Y_LO, 0.06, places=12)
        self.assertAlmostEqual(ops.D2_Y_HI, 0.12, places=12)
        self.assertAlmostEqual(ops.D2_MIN_S, -100.0 * 5.0 / 6.0, places=9)
        self.assertEqual(ops.D2_MAX_S, 100.0)
        self.assertAlmostEqual(ops.calibrate(100.0)["g_C"], 2.2, places=12)
        for old in ("_A", "_U", "_SMOOTH_HALF", "_C", "_B"):
            self.assertFalse(hasattr(ops, old), old)
        for s in (-100, -75, -50, -30, -25, -10, 4, 15, 25, 50, 100):
            cal = ops.calibrate(s)
            self.assertEqual(cal["domain"], "calibrated")
            self.assertAlmostEqual(cal["g_A"], 1.0 + 1.2 * s / 100.0, places=12)
            target = max(cal["g_A"], ops.SLOPE_FLOOR)
            self.assertAlmostEqual(cal["g_C"], target, places=12)
            self.assertAlmostEqual(cal["g_D"], target, places=12)
            self.assertAlmostEqual(cal["g_D2"], target, places=12)
            if cal["g_C"] > 1.0:
                self.assertGreater(cal["x_cap_C"], ops.MID_GREY * 2.0 ** 0.05)
                if -30 <= s <= 50:
                    self.assertGreater(cal["x_cap_C"], ops.MID_GREY * ops.SQRT2)
            else:
                self.assertLess(cal["x_cap_C"], ops.MID_GREY)
        for s in (-100, -50, 0, 4, 15, 50, 100):
            for arm in ops.ARMS:
                if arm == "D2" and s != 0 and not (ops.D2_MIN_S <= s <= ops.D2_MAX_S):
                    with self.assertRaises(ValueError):
                        ops.apply_operator(np.array([[0.18, 0.18, 0.18]], dtype=np.float32), arm, s)
                    continue
                rgb = np.array([[0.18, 0.18, 0.18]], dtype=np.float32)
                pivot = float(ops.apply_operator(rgb, arm, s)[0, 0])
                self.assertAlmostEqual(pivot, 0.18, delta=1e-6)
                expected_slope = (1.0 if s == 0 else (
                    ops.slope_a(s) if arm == "A"
                    else max(ops.slope_a(s), ops.SLOPE_FLOOR)))
                if arm != "A":
                    self.assertAlmostEqual(ops.local_slope(arm, s) if s != 0 else 1.0,
                                           expected_slope,
                                           delta=0.02 * abs(expected_slope) if s != 0 else 1e-9)

    def test_inv04_frozen_points(self):
        report = ops.invariant04_report()
        self.assertTrue(report["ok"], report["failures"])
        for row in report["local"]:
            self.assertLessEqual(row["rel_local"], 0.02, row)
            self.assertLessEqual(row["rel_log"], 0.02, row)
            self.assertTrue(row["anti_cheat_ok"], row)
        for row in report["band"]:
            self.assertLessEqual(row["rel"], 0.05, row)

    def test_usable_range_and_zero_boundary(self):
        for arm in ops.ARMS:
            x = np.array([-0.1, -0.001, 0.0, 0.001, 0.18, 0.5, 1.0], dtype=np.float32)
            rgb = np.repeat(x[:, None], 3, axis=1)
            out = ops.apply_operator(rgb, arm, 0.0)[:, 0]
            np.testing.assert_array_equal(out, x)
        for s in (-101.0, 101.0):
            with self.assertRaises(ValueError):
                ops.calibrate(s)
        x = np.array([0.0, 0.01, 0.18, 0.5, 1.0], dtype=np.float32)
        a = ops.operator_a(x, -40.0)
        rgb = np.repeat(x[:, None], 3, axis=1)
        for arm in ("C", "D", "D2"):
            self.assertFalse(np.array_equal(ops.apply_operator(rgb, arm, -40.0)[:, 0], a))
        for arm in ("C", "D", "D2"):
            rgb = np.array([[0.0, 0.0, 0.0], [1e-4, 1e-4, 1e-4],
                            [0.01, 0.01, 0.01], [0.18, 0.18, 0.18],
                            [0.5, 0.5, 0.5]], dtype=np.float32)
            s = -100.0 if arm != "D2" else -75.0
            out = ops.apply_operator(rgb, arm, s)
            self.assertTrue(np.all(np.isfinite(out)))
            self.assertEqual(float(out[0, 0]), 0.0)
            self.assertGreater(float(out[1, 0]), 0.0)
            self.assertTrue(np.all(np.diff(out[:, 0]) >= 0.0))
        # D2 explicitly rejects outside its feasible region.
        for s in (-100.0, -84.0):
            with self.assertRaisesRegex(ValueError, "k<0"):
                ops.operator_d2(np.array([[0.18, 0.18, 0.18]], dtype=np.float32), s)
        for s in (101.0,):
            with self.assertRaises(ValueError):
                ops.operator_d2(np.array([[0.18, 0.18, 0.18]], dtype=np.float32), s)
        # 3C-P01 float32 j<=1e-12 guard: tiny positive c returns identity.
        k_tiny = ops.slope_a(1e-10)
        self.assertTrue(ops.d2_positive_params(k_tiny)["guard"])
        self.assertLessEqual(ops.d2_positive_params(k_tiny)["j"], ops.D2_EPS)
        rgb = np.array([[0.001, 0.01, 0.05], [0.18, 0.18, 0.18]], dtype=np.float32)
        np.testing.assert_array_equal(ops.apply_operator(rgb, "D2", 1e-10), rgb)
        ys = np.array([1e-9, 1e-4, 0.18], dtype=np.float64)
        np.testing.assert_array_equal(ops.f_d2_scalar(ys, k_tiny), ys)
        # Just above the guard, j>1e-12 and the cubic is active.
        k_small = ops.slope_a(1e-8)
        self.assertFalse(ops.d2_positive_params(k_small)["guard"])
        self.assertGreater(ops.d2_positive_params(k_small)["j"], ops.D2_EPS)

    def test_zero_negative_and_true_black(self):
        for arm in ops.ARMS:
            x = np.array([-0.1, -0.001, 0.0, 0.001, 0.18, 0.5, 1.0], dtype=np.float32)
            rgb = np.repeat(x[:, None], 3, axis=1)
            if arm == "A":
                g = ops.slope_a(40.0)
                out = ops.apply_operator(rgb, arm, 40.0)[:, 0]
                for i, v in enumerate(x):
                    expected = ops.MID_GREY + (float(v) - ops.MID_GREY) * g
                    self.assertAlmostEqual(float(out[i]), expected, delta=1e-6)
                continue
            for s in (-100.0, -75.0, -50.0, -25.0, 4.0, 15.0, 50.0, 100.0):
                if arm == "D2" and not (ops.D2_MIN_S <= s <= ops.D2_MAX_S):
                    continue
                out = ops.apply_operator(rgb, arm, s)
                self.assertTrue(np.all(np.isfinite(out)))
                self.assertEqual(float(out[2, 0]), 0.0, f"{arm} s={s}")
                self.assertGreaterEqual(float(out[3, 0]), 0.0)
                for i, v in enumerate(x):
                    if v < 0:
                        self.assertAlmostEqual(float(out[i, 0]), float(v), delta=1e-6,
                                               msg=f"{arm} s={s} negative {v}")
        cases = np.array([
            [-2.91e-11, 0.0, 0.0], [-0.05, 0.02, 0.30],
            [-0.02, 0.008, 0.50], [-0.02, -0.02, -0.02],
            [0.0, 0.0, 0.5], [0.0, 0.0, 1.0], [0.001, 0.001, 0.5],
        ], dtype=np.float32)
        for arm in ("C", "D", "D2"):
            for s in (-50.0, 50.0):
                out = ops.apply_operator(cases, arm, s)
                self.assertTrue(np.all(np.isfinite(out)), f"{arm} s={s}")
                self.assertLessEqual(float(np.max(np.abs(out[0]))), 1e-7)
                sig = np.abs(cases) >= 0.05
                if np.any(sig):
                    gains = np.abs(out[sig]) / np.abs(cases[sig])
                    self.assertLessEqual(float(np.max(gains)), 8.0, f"{arm} s={s}")
        x = np.array([0.0, 0.001, 0.005], dtype=np.float32)
        self.assertLess(float(ops.operator_a(x, 40.0)[0]), 0.0)

    def test_inv06_monotonic_and_parameter_monotonic(self):
        x = np.concatenate([
            np.array([0.0, 1e-6, 1e-5, 1e-4, 1e-3, 0.01], dtype=np.float64),
            np.geomspace(0.01, 4.0, 2000),
        ])
        for arm in ("C", "D", "D2"):
            for s in (-100, -83.34, -75, -50, -10, 4, 50, 100):
                if arm == "D2" and not (ops.D2_MIN_S <= s <= ops.D2_MAX_S):
                    continue
                f = ops._arm_scalar(x, arm, s)
                self.assertTrue(np.all(np.isfinite(f)))
                self.assertTrue(np.all(np.diff(f) >= -1e-12), f"{arm} s={s} input")
            xs_hi = np.array([0.181, 0.25, 0.5, 1.0, 2.0])
            xs_lo = np.array([1e-4, 0.001, 0.01, 0.05, 0.1, 0.179])
            cs = np.linspace(-1.0, 1.0, 41)
            hi = np.array([ops._arm_scalar(xs_hi, arm, c * 100) for c in cs])
            lo = np.array([ops._arm_scalar(xs_lo, arm, c * 100) for c in cs])
            self.assertTrue(np.all(np.diff(hi, axis=0) >= -1e-12), f"{arm} hi param")
            self.assertTrue(np.all(np.diff(lo, axis=0) <= 1e-12), f"{arm} lo param")
        # Outside D2 feasible region the A luminance slope is negative.
        y = np.array([0.2, 0.5], dtype=np.float64)
        bad = ops.f_d2_scalar(y, ops.slope_a(-100.0))
        self.assertLess(float(bad[1]), float(bad[0]))
        self.assertLess(ops.slope_a(-100.0), 0.0)

    def test_gain_cap_for_c(self):
        for s in (-100, -75, -50, -25, 4, 25, 50, 100):
            g = ops.calibrate(s)["g_C"]
            x = np.linspace(0.0, 16.0, 40001, dtype=np.float64)
            y = ops.f_c_scalar(x, g)
            slopes = np.diff(y) / np.diff(x)
            self.assertLessEqual(float(slopes.max()), ops.GAIN_CAP + 1e-9)
            self.assertGreaterEqual(float(slopes.min()), -1e-12)
            self.assertTrue(np.all(np.isfinite(y)))
            self.assertAlmostEqual(float(ops.f_c_scalar(np.array([0.18]), g)[0]),
                                   0.18, delta=1e-9)
            if g < 1.0:
                low = float(ops.f_c_scalar(np.array([1e-6]), g)[0] / 1e-6)
                self.assertAlmostEqual(low, ops.GAIN_CAP, delta=1e-3)

    def test_inv07_hue_and_chroma(self):
        report = ops.invariant07_report()
        self.assertTrue(report["ok"], report["failures"])
        for row in report["rows"]:
            self.assertLessEqual(row["max_abs_hue_shift_deg"], 12.0, row)
            self.assertLessEqual(row["max_hue_degradation_vs_A_deg"], 3.0, row)
            self.assertTrue(math.isfinite(row["max_chroma_ratio"]))

    def test_d_d2_preserve_chromaticity(self):
        rgb = np.array([[0.4, 0.1, 0.05], [0.05, 0.3, 0.2], [0.02, 0.01, 0.005],
                        [0.18, 0.18, 0.18]], dtype=np.float32)
        for arm in ("D", "D2"):
            for s in (-50, 4, 40, 100):
                out = ops.apply_operator(rgb, arm, s)
                yin = rgb @ ops.LUMA
                yout = out @ ops.LUMA
                cin = rgb / yin[:, None]
                cout = out / yout[:, None]
                self.assertLess(float(np.max(np.abs(cin - cout))), 1e-5)
                self.assertTrue(np.all(np.isfinite(out)))

    def test_c_is_per_channel_and_negative_contrast_bounded(self):
        blue = np.array([[0.0, 0.0, 1.0], [0.0, 0.0, 0.5],
                         [0.001, 0.001, 0.5]], dtype=np.float32)
        for s in (-100.0, -50.0, -25.0, -10.0, 4.0, 15.0, 50.0, 100.0):
            g = ops.calibrate(s)["g_C"]
            out = ops.apply_operator(blue, "C", s)
            self.assertTrue(np.all(np.isfinite(out)))
            for ch in range(3):
                expected_ch = ops.f_c_scalar(blue[:, ch], g).astype(np.float32)
                np.testing.assert_allclose(out[:, ch], expected_ch, atol=1e-6)
            self.assertGreaterEqual(float(out[:, 2].min()), 0.0)
            if s < 0.0:
                for row, in_b in zip(out, blue[:, 2]):
                    self.assertLessEqual(abs(float(row[2])), max(float(in_b), 1.5))
            pos = blue[:, 2] > 0.0
            ratio = np.abs(out[pos, 2]) / blue[pos, 2]
            self.assertLessEqual(float(ratio.max()), ops.GAIN_CAP + 1e-6)

    def test_d2_dynamic_positive_and_negative_branches(self):
        # Negative branch keeps the original fixed band and feasible range.
        self.assertLess(ops.D2_Y_HI, ops.MID_GREY / ops.SQRT2)
        self.assertLess(ops.MID_GREY * (2.2 - 1.0) / 2.2, ops.D2_Y_HI)
        for s in (-75, -50, -25):
            k = ops.slope_a(s)
            g = max(k, ops.SLOPE_FLOOR)
            for y in (ops.MID_GREY, ops.MID_GREY * 2 ** 0.05, ops.MID_GREY * 2 ** -0.05,
                      ops.MID_GREY * ops.SQRT2, ops.MID_GREY / ops.SQRT2):
                expected = ops.MID_GREY + (y - ops.MID_GREY) * k
                self.assertAlmostEqual(float(ops.f_d2_scalar(np.array([y]), k)[0]),
                                       expected, delta=1e-12)
            for y in (1e-9, 0.001, 0.02, 0.059):
                self.assertAlmostEqual(float(ops.f_d2_scalar(np.array([y]), k)[0]),
                                       float(ops.f_b_scalar(np.array([y]), g)[0]),
                                       delta=1e-12)
            self.assertEqual(float(ops.f_d2_scalar(np.array([1e-13]), k)[0]), 1e-13)
            self.assertEqual(float(ops.f_d2_scalar(np.array([-0.01]), k)[0]), -0.01)
        # Positive branch: dynamic t=p(k-1)/k, j=1.5t; Y<=0 identity,
        # 0<Y<j cubic (k/3)Y(Y/j)^2, Y>=j A luminance.
        for s in (4, 15, 50, 100):
            k = ops.slope_a(s)
            t = ops.MID_GREY * (k - 1.0) / k
            j = 1.5 * t
            self.assertAlmostEqual(j, ops.d2_positive_params(k)["j"], delta=1e-15)
            self.assertEqual(float(ops.f_d2_scalar(np.array([0.0]), k)[0]), 0.0)
            self.assertEqual(float(ops.f_d2_scalar(np.array([-0.01]), k)[0]), -0.01)
            for y in (1e-13, 1e-12):
                self.assertEqual(float(ops.f_d2_scalar(np.array([y]), k)[0]), y)
            low_ys = [1e-9, 1e-6, t * 0.5, t, j * 0.9]
            if 0.12 < j:
                low_ys.append(0.12)
            for y in low_ys:
                expected = max(ops.D2_EPS, (k / 3.0) * y * (y / j) ** 2)
                self.assertAlmostEqual(float(ops.f_d2_scalar(np.array([y]), k)[0]),
                                       expected, delta=1e-12)
            high_ys = [j, j * 1.1, ops.MID_GREY, 1.0]
            if 0.12 >= j:
                high_ys.append(0.12)
            for y in high_ys:
                expected = max(ops.D2_EPS, k * (y - t))
                self.assertAlmostEqual(float(ops.f_d2_scalar(np.array([y]), k)[0]),
                                       expected, delta=1e-12)
            # C1 at j: derivative matches A slope k from both sides.
            eps = 1e-6
            slope_lo = (float(ops.f_d2_scalar(np.array([j]), k)[0])
                        - float(ops.f_d2_scalar(np.array([j - eps]), k)[0])) / eps
            slope_hi = (float(ops.f_d2_scalar(np.array([j + eps]), k)[0])
                        - float(ops.f_d2_scalar(np.array([j]), k)[0])) / eps
            self.assertAlmostEqual(slope_lo, k, delta=2e-3)
            self.assertAlmostEqual(slope_hi, k, delta=2e-3)
            # New dynamic D2 differs from D at the clip point; the rejected
            # fixed band would have equaled D there.
            d_val = float(ops.f_b_scalar(np.array([t]), k)[0])
            new_val = float(ops.f_d2_scalar(np.array([t]), k)[0])
            self.assertGreater(abs(d_val - new_val), 1e-4)
            # Mid-grey and +/-0.05 EV stay exact A for all c.
            for y in (ops.MID_GREY, ops.MID_GREY * 2 ** 0.05,
                      ops.MID_GREY * 2 ** -0.05):
                expected = ops.MID_GREY + (y - ops.MID_GREY) * k
                self.assertAlmostEqual(float(ops.f_d2_scalar(np.array([y]), k)[0]),
                                       expected, delta=1e-12)
            if s <= 50:
                for y in (ops.MID_GREY * ops.SQRT2, ops.MID_GREY / ops.SQRT2):
                    expected = ops.MID_GREY + (y - ops.MID_GREY) * k
                    self.assertAlmostEqual(float(ops.f_d2_scalar(np.array([y]), k)[0]),
                                           expected, delta=1e-12)
        # Positive branch keeps Y<=eps identity and uses max(eps,T_orig):
        # scalar neutral is non-decreasing with a tiny T=eps plateau, no drop.
        for s in (4, 15, 50, 100):
            k = ops.slope_a(s)
            ys = np.array([0.0, 1e-15, 1e-12, 1e-9, 1e-6, 1e-4, 0.001])
            vals = ops.f_d2_scalar(ys, k)
            self.assertTrue(np.all(np.diff(vals) >= 0.0), f"D2 s={s} near zero")
            self.assertEqual(float(vals[2]), ops.D2_EPS)
            self.assertEqual(float(vals[3]), ops.D2_EPS)
            seam = ops.d2_positive_seam(k)
            self.assertGreater(seam, ops.D2_EPS)
        report = ops.d2_conflict_report()
        self.assertEqual(report["feasible_slider"], [ops.D2_MIN_S, ops.D2_MAX_S])
        self.assertGreater(report["colored_outside_band"]["max_abs_diff"], 1e-3)
        self.assertGreater(report["negative_contrast_true_black"]["A_zero"][0], 0.0)
        self.assertEqual(report["negative_contrast_true_black"]["D2_zero"], [0.0, 0.0, 0.0])
        self.assertTrue(report["outside_feasible_monotonicity"]["decreasing"])
        self.assertTrue(report["positive_region"]["fixed_band_rejected"][0]["old_equals_D"])
        self.assertFalse(report["positive_region"]["fixed_band_rejected"][0]["new_equals_D"])
        self.assertTrue(report["smoothness_positive"]["c1_at_j"])
        self.assertIn("keep Y<=eps identity", report["identity_1e12_handling"]["positive_branch"])
        self.assertIn("max(eps,T)", report["identity_1e12_handling"]["positive_branch"])
        self.assertLess(
            report["identity_1e12_handling"]["raw_drop_counterexample"]["raw_cubic_without_max"],
            report["identity_1e12_handling"]["raw_drop_counterexample"]["max_with_eps"])
        self.assertLess(
            report["identity_1e12_handling"]["mixed_negative_near_eps"]["max_abs_diff_vs_below"],
            0.05)
        self.assertIn("Y<=1e-12 identity", report["identity_1e12_handling"]["negative_branch"])
        self.assertGreater(report["mixed_negative_channel"]["Y_mixed"], 1e-12)
        self.assertLess(report["mixed_negative_channel"]["Y_negative"], 0.0)

    def test_d2_negative_and_gain_safety(self):
        blue = np.array([[0.0, 0.0, 1.0], [0.0, 0.0, 0.5],
                         [0.001, 0.001, 0.5]], dtype=np.float32)
        for s in (-75.0, -50.0, -25.0, 4.0, 15.0, 50.0, 100.0):
            out = ops.apply_operator(blue, "D2", s)
            self.assertTrue(np.all(np.isfinite(out)))
            self.assertGreaterEqual(float(out[:, 2].min()), 0.0)
            if s < 0.0:
                for row, in_b in zip(out, blue[:, 2]):
                    self.assertLessEqual(abs(float(row[2])), max(float(in_b), 1.5))
            pos = blue[:, 2] > 0.0
            ratio = np.abs(out[pos, 2]) / blue[pos, 2]
            self.assertLessEqual(float(ratio.max()), ops.GAIN_CAP + 1e-6)
            if s > 0.0:
                # Positive cubic near zero is strongly protective, not blown up.
                self.assertLess(float(ratio.max()), 0.1)
        mixed = np.array([[-0.02, 0.05, 0.50]], dtype=np.float32)
        neg = np.array([[-0.02, 0.008, 0.50]], dtype=np.float32)
        self.assertGreater(float((mixed @ ops.LUMA)[0]), 1e-12)
        self.assertLessEqual(float((neg @ ops.LUMA)[0]), 1e-12)
        np.testing.assert_array_equal(ops.apply_operator(neg, "D2", 50.0), neg)
        out = ops.apply_operator(mixed, "D2", 50.0)
        self.assertLess(float(out[0, 0]), 0.0)
        self.assertNotAlmostEqual(float(out[0, 0]), float(mixed[0, 0]), places=4)
        # Negative branch keeps Y<=1e-12 identity and scales Y>1e-12.
        out_neg = ops.apply_operator(mixed, "D2", -50.0)
        self.assertLess(float(out_neg[0, 0]), 0.0)
        self.assertNotAlmostEqual(float(out_neg[0, 0]), float(mixed[0, 0]), places=4)

    def test_property_report_passes(self):
        report = ops.property_report()
        for arm in ops.ARMS:
            rows = {r["contrast_percent"]: r for r in report["arms"][arm]}
            self.assertEqual(rows[0]["identity_at_zero"], 0.0)
            for s in (-100, -50, -25, 0, 4, 25, 50, 100):
                if arm == "D2" and s != 0 and not (ops.D2_MIN_S <= s <= ops.D2_MAX_S):
                    self.assertNotIn(s, rows)
                    continue
                row = rows[s]
                self.assertLess(row["pivot_error"], 1e-9)
                self.assertTrue(row["finite"])
                if s != 0:
                    self.assertLess(row["max_true_derivative"], ops.GAIN_CAP + 1e-4)
                    self.assertLess(row["chromaticity"]["neutral_channel_spread"], 1e-6)
                if arm == "A":
                    if s != 0:
                        g = ops.slope_a(s)
                        self.assertAlmostEqual(row["zero_value"],
                                               ops.MID_GREY * (1.0 - g), delta=1e-9)
                        self.assertAlmostEqual(row["low_end_true_derivative"], g, delta=1e-9)
                        self.assertFalse(row["rgb_ratio_bounded"])
                    if s > -83.3333:
                        self.assertGreater(row["min_secant"], -1e-9)
                else:
                    self.assertEqual(row["zero_value"], 0.0)
                    self.assertLess(row["negative_identity_error"], 1e-9)
                    self.assertGreater(row["min_secant"], -1e-9)
                    if s != 0:
                        self.assertTrue(row["rgb_ratio_bounded"])
                        self.assertLessEqual(row["max_rgb_ratio"], ops.GAIN_CAP + 1e-3)
                        if arm == "D":
                            self.assertAlmostEqual(row["low_end_true_derivative"], 1.0,
                                                   delta=1e-9)
                        elif arm == "D2":
                            expected = 1.0
                            self.assertAlmostEqual(row["low_end_true_derivative"],
                                                   expected, delta=1e-9)
                        else:
                            expected = ops.GAIN_CAP if s < 0 else 0.0
                            self.assertAlmostEqual(row["low_end_true_derivative"],
                                                   expected, delta=1e-9)

    def test_piecewise_bounds_and_d_mixed_sign_identity(self):
        for s in (-100.0, -75.0, -50.0, 25.0, 50.0, 100.0):
            g = ops.calibrate(s)["g_D"]
            for arm in ("D",):
                row = ops.scalar_properties(s, arm)
                db = row["math_derivative_bounds"]
                rb = row["math_ratio_bounds"]
                if g >= 1.0:
                    self.assertAlmostEqual(db[0], 1.8 - 0.8 * g, delta=1e-12)
                    self.assertAlmostEqual(db[1], g, delta=1e-12)
                    self.assertAlmostEqual(rb[0], 1.0 - ops.D_RATIO_FACTOR_MAX * (g - 1.0),
                                           delta=1e-12)
                    self.assertAlmostEqual(rb[1], g, delta=1e-12)
                else:
                    self.assertAlmostEqual(db[0], g, delta=1e-12)
                    self.assertAlmostEqual(db[1], 1.8 - 0.8 * g, delta=1e-12)
                    self.assertAlmostEqual(rb[0], g, delta=1e-12)
                    self.assertAlmostEqual(rb[1], 1.0 + ops.D_RATIO_FACTOR_MAX * (1.0 - g),
                                           delta=1e-12)
                    self.assertGreater(row["sampled_max_true_derivative"], g)
                    self.assertGreater(row["sampled_max_rgb_ratio"], g)
                self.assertLessEqual(row["sampled_max_true_derivative"], db[1] + 1e-6)
                self.assertGreaterEqual(row["sampled_max_true_derivative"], db[0] - 1e-6)
                self.assertLessEqual(row["sampled_max_rgb_ratio"], rb[1] + 1e-6)
                self.assertGreaterEqual(row["sampled_max_rgb_ratio"], rb[0] - 1e-6)
            a_row = ops.scalar_properties(s, "A")
            self.assertIsNone(a_row["math_ratio_bounds"])
            self.assertAlmostEqual(a_row["math_derivative_bounds"][0], ops.slope_a(s), delta=1e-12)
            self.assertAlmostEqual(a_row["math_derivative_bounds"][1], ops.slope_a(s), delta=1e-12)
            c_row = ops.scalar_properties(s, "C")
            self.assertEqual(c_row["math_derivative_bounds"], [0.0, ops.GAIN_CAP])
            self.assertEqual(c_row["math_ratio_bounds"], [0.0, ops.GAIN_CAP])
        # D2 math bounds are bounded and within the declared gain cap on ratio.
        for s in (-75.0, -50.0, 4.0, 50.0, 100.0):
            row = ops.scalar_properties(s, "D2")
            db = row["math_derivative_bounds"]
            rb = row["math_ratio_bounds"]
            self.assertIsNotNone(db)
            self.assertIsNotNone(rb)
            self.assertLessEqual(rb[1], ops.GAIN_CAP + 1e-9)
            self.assertLessEqual(row["sampled_max_rgb_ratio"], rb[1] + 1e-6)
            self.assertLessEqual(row["sampled_max_true_derivative"], db[1] + 1e-6)
        row = ops.scalar_properties(100.0, "D")
        self.assertLess(row["sampled_max_rgb_ratio"], row["math_ratio_bounds"][1])
        low = np.array([[-0.02, 0.008, 0.50], [0.0, 0.0, 0.0]], dtype=np.float32)
        y = low @ ops.LUMA
        self.assertTrue(np.all(y <= 1e-12))
        for s in (-100.0, 50.0, 100.0):
            np.testing.assert_array_equal(ops.apply_operator(low, "D", s), low)
        mixed = np.array([[-0.02, 0.05, 0.50]], dtype=np.float32)
        self.assertGreater(float((mixed @ ops.LUMA)[0]), 1e-12)
        for s in (-50.0, 50.0):
            g = ops.calibrate(s)["g_D"]
            t = ops.f_b_scalar(mixed @ ops.LUMA, g)
            expected = mixed * (t / (mixed @ ops.LUMA))[:, None]
            np.testing.assert_allclose(ops.apply_operator(mixed, "D", s), expected,
                                       rtol=0, atol=1e-7)
            out = ops.apply_operator(mixed, "D", s)
            self.assertLess(float(out[0, 0]), 0.0)
            self.assertNotAlmostEqual(float(out[0, 0]), float(mixed[0, 0]), places=4)
        c_out = ops.apply_operator(mixed, "C", 50.0)
        self.assertEqual(float(c_out[0, 0]), float(mixed[0, 0]))

    def test_grade_model_zero_recipe_identity(self):
        rng = np.random.default_rng(7)
        rgb = rng.uniform(0.0, 0.5, size=(17, 13, 3)).astype(np.float32)
        for arm in ops.ARMS:
            out = ops.grade_model(rgb, ops.DEFAULT_ADJUSTMENTS, arm)
            np.testing.assert_allclose(out, rgb, atol=1e-7)
            disabled = ops.grade_model(rgb, {"enabled": False, "contrast": 50}, arm)
            np.testing.assert_array_equal(disabled, rgb)
        recipe = {"exposure": 0.18, "contrast": 4.0, "brightness": 13.0,
                  "highlights": -45.0, "shadows": 1.0}
        a = ops.grade_model(rgb, recipe, "A")
        d2 = ops.grade_model(rgb, recipe, "D2")
        self.assertFalse(np.array_equal(a, d2))
        self.assertTrue(np.all(np.isfinite(d2)))
        for arm in ("C", "D", "D2"):
            out = ops.grade_model(rgb, recipe, arm)
            self.assertTrue(np.all(out >= -1e-7), arm)
        neg_recipe = {"contrast": -40.0}
        na = ops.grade_model(rgb, neg_recipe, "A")
        for arm in ("C", "D", "D2"):
            nb = ops.grade_model(rgb, neg_recipe, arm)
            self.assertFalse(np.array_equal(na, nb), arm)
            self.assertTrue(np.all(np.isfinite(nb)), arm)


if __name__ == "__main__":
    unittest.main()
