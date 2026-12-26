"""CPU tests for RAW-03D frozen A/D2, recipes, quantization and zero classification."""
from __future__ import annotations

import math
import unittest

import numpy as np

import raw03d_ops as ops


class OpsTest(unittest.TestCase):
    def test_arms_recipes_and_no_d3(self):
        self.assertEqual(ops.ARMS, ("A", "D2"))
        self.assertEqual(set(ops.RECIPES), {"zero", "restore4", "pure15", "film50d2383"})
        self.assertTrue(ops.recipe_no_film("zero"))
        self.assertTrue(ops.recipe_no_film("restore4"))
        self.assertTrue(ops.recipe_no_film("pure15"))
        self.assertFalse(ops.recipe_no_film("film50d2383"))
        self.assertNotIn("D3", ops.ARMS)
        self.assertEqual(ops.RECIPES["film50d2383"]["open_params"]["film_stock"],
                         "kodak_vision3_50d")
        self.assertEqual(ops.RECIPES["film50d2383"]["open_params"]["print_stock"],
                         "kodak_2383")
        self.assertEqual(ops.RECIPES["film50d2383"]["open_params"]["grain_seed"], 211)
        for key in ("grain_active", "halation_active", "glare_active", "scan_film"):
            self.assertFalse(ops.RECIPES["film50d2383"]["open_params"][key])
        self.assertEqual(ops.recipe_adjustments("restore4")["contrast"], 4.0)
        self.assertEqual(ops.recipe_adjustments("pure15")["contrast"], 15.0)
        with self.assertRaises(KeyError):
            ops.recipe_adjustments("missing")

    def test_zero_identity_and_original_identity(self):
        vals = np.array([-0.01, -1e-6, 0.0, 1e-12, 1e-9, 5.906e-7, 1e-6,
                         1e-4, 0.001, 0.18, 0.5, 1.0], dtype=np.float32)
        rgb = np.repeat(vals[:, None], 3, axis=1)
        for arm in ops.ARMS:
            np.testing.assert_array_equal(ops.apply_operator(rgb, arm, 0.0), rgb)
            if arm == "A":
                np.testing.assert_array_equal(ops.operator_a(rgb, 0.0), rgb)
            grade = ops.grade_model(rgb, ops.RECIPES["zero"]["adjustments"], arm)
            np.testing.assert_array_equal(grade, rgb)
        zero = np.zeros((2, 3), dtype=np.float32)
        for arm in ops.ARMS:
            np.testing.assert_array_equal(ops.apply_operator(zero, arm, 0.0), zero)
            np.testing.assert_array_equal(ops.grade_model(zero, ops.RECIPES["zero"]["adjustments"], arm), zero)
            code, _ = ops.quantize16(zero, 0)
            self.assertTrue(np.all(code == 0))

    def test_a_and_frozen_d2_restore_pure(self):
        # Restore +4 and pure +15 on low-light neutral: A goes negative below its
        # clip point; D2 protects true black and stays nonnegative.
        x = np.array([[0.0, 0.0, 0.0], [1e-7, 1e-7, 1e-7],
                      [1e-5, 1e-5, 1e-5], [1e-3, 1e-3, 1e-3],
                      [0.18, 0.18, 0.18]], dtype=np.float32)
        for recipe, contrast in (("restore4", 4.0), ("pure15", 15.0)):
            adj = ops.recipe_adjustments(recipe)
            a = ops.grade_model(x, adj, "A")
            d2 = ops.grade_model(x, adj, "D2")
            if recipe == "pure15":
                self.assertLess(float(a[0, 0]), 0.0)
                self.assertEqual(float(d2[0, 0]), 0.0)
            else:
                self.assertLess(float(a[0, 0]), 0.0)
                self.assertGreaterEqual(float(d2[0, 0]), 0.0)
            # Pure +15 A at mid-grey stays 0.18; D2 too.
            self.assertAlmostEqual(float(ops.apply_operator(
                np.array([[0.18, 0.18, 0.18]], dtype=np.float32), "A", contrast)[0, 0]),
                0.18, delta=1e-6)
            self.assertAlmostEqual(float(ops.apply_operator(
                np.array([[0.18, 0.18, 0.18]], dtype=np.float32), "D2", contrast)[0, 0]),
                0.18, delta=1e-6)
            self.assertTrue(np.all(np.isfinite(d2)))
            self.assertTrue(np.all(d2 >= -1e-7))
        # D2 differs from A in the dark region (not a silent fallback).
        a = ops.grade_model(x, ops.recipe_adjustments("restore4"), "A")
        d2 = ops.grade_model(x, ops.recipe_adjustments("restore4"), "D2")
        self.assertFalse(np.array_equal(a, d2))

    def test_d2_feasible_range_and_frozen_math(self):
        self.assertAlmostEqual(ops.D2_MIN_S, -100.0 * 5.0 / 6.0, places=9)
        for s in (-100.0, -84.0):
            with self.assertRaisesRegex(ValueError, "k<0"):
                ops.operator_d2(np.array([[0.18, 0.18, 0.18]], dtype=np.float32), s)
        with self.assertRaises(ValueError):
            ops.operator_d2(np.array([[0.18, 0.18, 0.18]], dtype=np.float32), 101.0)
        for s in (-83.3333, -50.0, 0.0, 4.0, 15.0, 50.0, 100.0):
            out = ops.operator_d2(np.array([[0.18, 0.18, 0.18]], dtype=np.float32), s)
            self.assertAlmostEqual(float(out[0, 0]), 0.18, delta=1e-6)
        # Frozen positive D2: t=p(k-1)/k, j=1.5t, eps identity/plateau, stable k(Y-t).
        k = ops.slope_a(4.0)
        t = ops.MID_GREY * (k - 1.0) / k
        j = 1.5 * t
        self.assertAlmostEqual(j, ops.d2_positive_params(k)["j"], delta=1e-15)
        self.assertAlmostEqual(float(ops.f_d2_scalar(np.array([1e-12]), k)[0]), 1e-12)
        self.assertAlmostEqual(float(ops.f_d2_scalar(np.array([1e-9]), k)[0]), 1e-12)
        self.assertAlmostEqual(float(ops.f_d2_scalar(np.array([t]), k)[0]),
                               max(1e-12, (k / 3.0) * t * (t / j) ** 2), delta=1e-12)
        self.assertAlmostEqual(float(ops.f_d2_scalar(np.array([j]), k)[0]),
                               k * (j - t), delta=1e-12)
        # Negative branch keeps fixed band and Y<=1e-12 identity.
        kn = ops.slope_a(-50.0)
        self.assertAlmostEqual(float(ops.f_d2_scalar(np.array([1e-13]), kn)[0]), 1e-13)
        self.assertAlmostEqual(float(ops.f_d2_scalar(np.array([0.01]), kn)[0]),
                               float(ops.f_b_scalar(np.array([0.01]), max(kn, 0.05))[0]),
                               delta=1e-12)

    def test_cctf_modes_and_min_resolvable(self):
        # Mode 0 sRGB: threshold 0.5/(65535*12.92) = 5.906e-7.
        thr = ops.min_resolvable_input(0)
        self.assertAlmostEqual(thr, 0.5 / (65535.0 * 12.92), delta=1e-15)
        below = np.array([0.0, thr * 0.99, thr * 1.01, 1e-3, 0.18, 1.0])
        code, enc = ops.quantize16(below, 0)
        self.assertEqual(int(code[0]), 0)
        self.assertEqual(int(code[1]), 0)
        self.assertEqual(int(code[2]), 1)
        self.assertGreater(int(code[3]), 0)
        self.assertAlmostEqual(float(enc[4]), 0.461356, delta=1e-4)
        self.assertAlmostEqual(float(enc[5]), 1.0, delta=1e-12)
        # Negative values encode negative and clamp to code 0.
        code_neg, enc_neg = ops.quantize16(np.array([-1e-6, -0.01]), 0)
        self.assertTrue(np.all(code_neg == 0))
        self.assertTrue(np.all(enc_neg < 0))
        for mode in (0, 1, 2, 3):
            thr = ops.min_resolvable_input(mode)
            c0, _ = ops.quantize16(np.array([thr * 0.5]), mode)
            c1, _ = ops.quantize16(np.array([thr * 1.5]), mode)
            self.assertEqual(int(c0[0]), 0, mode)
            self.assertGreaterEqual(int(c1[0]), 1, mode)
            self.assertGreater(thr, 0.0)

    def test_classify_zero_negative_vs_quantization(self):
        thr = ops.min_resolvable_input(0)
        self.assertEqual(ops.classify_zero(-1e-9), "negative_clip")
        self.assertEqual(ops.classify_zero(0.0), "true_zero")
        self.assertEqual(ops.classify_zero(thr * 0.5), "quantization_zero")
        self.assertEqual(ops.classify_zero(thr * 2.0), "nonzero")
        self.assertEqual(ops.classify_zero(float("nan")), "nan_clip")

    def test_color_transform_neutral_and_shape(self):
        neutral = np.array([[0.0, 0.0, 0.0], [1e-6, 1e-6, 1e-6],
                            [0.001, 0.001, 0.001], [0.18, 0.18, 0.18],
                            [1.0, 1.0, 1.0]], dtype=np.float32)
        out = ops.linear_color_transform(neutral)
        np.testing.assert_allclose(out, neutral, atol=1e-6)
        colors = np.array([[0.4, 0.1, 0.05], [0.02, 0.01, 0.005],
                           [0.0, 0.0, 0.01]], dtype=np.float32)
        c = ops.linear_color_transform(colors)
        self.assertEqual(c.shape, colors.shape)
        self.assertTrue(np.all(np.isfinite(c)))
        self.assertTrue(np.all(np.abs(c) < 10.0))

    def test_film_recipe_requires_stage_dump(self):
        trace = ops.trace_pixel((0.01, 0.01, 0.01), "film50d2383", "D2")
        self.assertTrue(trace.get("requires_stage_dump"))
        # Synthetic stage trace for film path classification.
        film = {
            "film_in": np.array([[0.01, 0.01, 0.01]], dtype=np.float32),
            "film_negative": np.array([[0.02, 0.01, 0.005]], dtype=np.float32),
            "linear_in": np.array([[0.01, 0.01, 0.01]], dtype=np.float32),
        }
        tr = ops.trace_pixel((0.01, 0.01, 0.01), "film50d2383", "D2", film_stages=film)
        self.assertFalse(tr.get("requires_stage_dump", False))
        self.assertIn("out16_code", tr)
        self.assertIn("film_negative", tr)


if __name__ == "__main__":
    unittest.main()
