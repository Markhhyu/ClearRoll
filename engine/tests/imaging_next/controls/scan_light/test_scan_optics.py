"""Synthetic B2 checks. The spectra and matrices here are invented controls."""

import json
import unittest

import numpy as np

if __package__:
    from . import scan_optics as optics
else:
    import scan_optics as optics


def flat():
    base = np.zeros(81)
    dyes = np.full((81, 3), np.nan)
    dyes[5:64] = [1.0, 2.0, 3.0]
    dyes[64] = [0.0, np.nan, 0.0]  # partial 700 nm row
    lamp = np.ones(81)
    cmf = np.tile([0.5, 1.0, 2.0], (81, 1))
    return base, dyes, lamp, cmf


class ScanTests(unittest.TestCase):
    def test_known_density_and_normalizer_controls(self):
        base, dyes, lamp, cmf = flat()
        cmy = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1]], np.float32)
        expected = np.array([1, 0.1, 0.01, 0.001])[:, None] * [0.5, 1.0, 2.0]
        out = optics.integrate(cmy, base, dyes, lamp, cmf)
        self.assertEqual(out.dtype, np.float64)
        np.testing.assert_allclose(out, (59 / 81) * expected + 1e-10, rtol=0, atol=2e-15)
        short = optics.integrate(cmy, base, dyes, lamp, cmf, truncate=True)
        np.testing.assert_allclose(short, expected + 1e-10, rtol=0, atol=2e-15)
        self.assertGreater(np.max(np.abs(out - short)), 1e-4)
        np.testing.assert_array_equal(optics.white(lamp, cmf), [0.5, 1, 2])
        np.testing.assert_array_equal(optics.integrate(cmy, base, dyes, lamp * 8, cmf), out)

        # Add power only where a dye is missing. White Y doubles while
        # the numerator is unchanged, even when no dye density is requested.
        lamp[64] += 81
        other = optics.integrate(cmy, base, dyes, lamp, cmf)
        np.testing.assert_allclose(other - 1e-10, 0.5 * (out - 1e-10), rtol=0, atol=2e-15)
        self.assertGreater(np.max(np.abs(out - other)), 1e-3)

    def test_spectral_shift_at_fixed_white_y(self):
        base, dyes, lamp, cmf = flat()
        cmf[5], cmf[63] = [2, 1, 0.2], [0.2, 1, 2]
        shifted = lamp.copy()
        shifted[5], shifted[63] = 1.5, 0.5
        # Equal Y normalization. The X and Z shifts have opposite signs.
        delta = np.array([0.9, 0, -0.9]) / 81
        np.testing.assert_allclose(
            optics.white(shifted, cmf) - optics.white(lamp, cmf), delta, rtol=0, atol=1e-15
        )
        cmy = np.zeros((2049, 3))
        cmy[-1, 0] = 1  # one sample in the next block, tenfold attenuation
        a = optics.integrate(cmy, base, dyes, lamp, cmf)
        b = optics.integrate(cmy, base, dyes, shifted, cmf)
        np.testing.assert_allclose(b[0] - a[0], delta, rtol=0, atol=1e-15)
        np.testing.assert_allclose(b[-1] - a[-1], delta / 10, rtol=0, atol=1e-15)

    def test_endpoints_signed_cmf_and_final_floor(self):
        base, dyes, lamp, cmf = flat()
        base[5] = 1
        dyes[[5, 54]] = 0
        dyes[63] = [0, 1, 0]
        lamp[5] = 2
        cmf.fill(0)
        cmf[5] = [2, 1, 0]  # 405 nm
        cmf[54] = [0, 0, -2e-9]  # 650 nm
        cmf[63] = [0, 1, 1e-8]  # 695 nm
        cmf[64] = [0, 2, 1]  # 700 nm contributes to white only
        np.testing.assert_allclose(optics.white(lamp, cmf), [0.8, 1, (1 + 8e-9) / 5], rtol=0, atol=1e-15)
        cmy = np.array([[0.0, 0.0, 0.0], [0.0, 1.0, 0.0]])
        expected = np.array([[0.4, 1.2, 8e-9], [0.4, 0.3, 0]]) / 5 + 1e-10
        actual = optics.integrate(cmy, base, dyes, lamp, cmf)
        np.testing.assert_allclose(actual, expected, rtol=0, atol=1e-15)
        self.assertEqual(actual[1, 2], 1e-10)

    def test_coverage_is_positional_and_all_dyes_required(self):
        cmy = np.zeros((1, 3))
        base, dyes, lamp, cmf = flat()
        for i in (5, 63):
            wrong = dyes.copy()
            wrong[i, 0] = np.nan
            wrong[64] = 0  # same complete-row count, wrong wavelengths
            with self.assertRaises(ValueError):
                optics.integrate(cmy, base, wrong, lamp, cmf)
        for i in (0, 64, 80):
            wrong = dyes.copy()
            wrong[i] = 0
            with self.assertRaises(ValueError):
                optics.integrate(cmy, base, wrong, lamp, cmf)
        dyes[0, 1] = np.inf
        with self.assertRaises(ValueError):
            optics.integrate(cmy, base, dyes, lamp, cmf)

    def test_rejects_invalid_samples_and_white(self):
        base, dyes, lamp, cmf = flat()
        for bad in (np.empty((0, 3)), np.zeros((1, 4)), np.full((1, 3), np.nan)):
            with self.assertRaises(ValueError):
                optics.integrate(bad, base, dyes, lamp, cmf)
        with self.assertRaises(TypeError):
            optics.integrate(np.zeros((1, 3), np.uint16), base, dyes, lamp, cmf)
        with self.assertRaises(TypeError):
            optics.integrate(np.zeros((1, 3)), base, dyes, lamp, cmf, truncate=1)
        for bad in (lamp[:-1], lamp * 0, -lamp, lamp * np.nan):
            with self.assertRaises(ValueError):
                optics.white(bad, cmf)
        for bad in (cmf.T, cmf * 0, -cmf):
            with self.assertRaises(ValueError):
                optics.white(lamp, bad)
        missing_y = cmf.copy()
        missing_y[5:64, 1] = 0
        with self.assertRaises(ValueError):
            optics.integrate(np.zeros((1, 3)), base, dyes, lamp, missing_y, truncate=True)
        base[0] = np.inf
        with self.assertRaises(ValueError):
            optics.integrate(np.zeros((1, 3)), base, dyes, lamp, cmf)


class MatrixTests(unittest.TestCase):
    def test_two_scan_based_adaptations_and_matrix_orientation(self):
        scan = np.ones(3)
        view = np.array([3.0, 1.0, 2.0])
        rgb = np.array([2.0, 1.0, 0.5])
        cone = np.array([[1.0, 1.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]])
        convert = np.array([[1.0, 0.0, 2.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]])
        # Cone whites are (2,1,1), (4,1,2), (3,1,0.5). The combined
        # cone multiplier is (3,1,1), so XYZ becomes (3X + 2Y, Y, Z).
        m = optics.matrix(scan, view, rgb, convert, cone)
        np.testing.assert_array_equal(m, [[3, 2, 2], [0, 1, 0], [0, 0, 1]])
        sample = np.array([1.0, 2.0, 3.0])
        np.testing.assert_array_equal(m @ sample, [13, 2, 3])
        self.assertFalse(np.array_equal(m @ sample, sample @ m))
        # Omitting the viewing CAT and adapting view back to RGB white
        # both remove the proofing effect. Swapping the two CATs cannot
        # detect this mistake because the two share the same cone basis.
        no_view = optics.matrix(scan, scan, rgb, convert, cone)
        np.testing.assert_array_equal(no_view @ scan, convert @ rgb)
        self.assertGreater(np.max(np.abs(m - no_view)), 0.5)

    def test_identity_and_xy_tolerance_apply_to_the_correct_leg(self):
        w = np.ones(3)
        nearby = np.array([1.000001, 1.0, 1.0])
        convert = np.diag([2.0, 3.0, 4.0])
        for rgb in (w, nearby):
            np.testing.assert_array_equal(optics.matrix(w, w, rgb, convert, np.eye(3)), convert)
        explicit_view = optics.matrix(w, nearby, w, convert, np.eye(3))
        np.testing.assert_array_equal(explicit_view @ w, convert @ nearby)
        self.assertGreater(explicit_view[0, 0], convert[0, 0])

    def test_invalid_white_basis_and_cone_denominator(self):
        w, unit = np.ones(3), np.eye(3)
        for bad in (w * 2, -w, w[:2], w * np.inf):
            with self.assertRaises(ValueError):
                optics.matrix(w, bad, w, unit, unit)
        for bad in (unit.ravel(), np.zeros((3, 3)), unit * np.nan):
            with self.assertRaises(ValueError):
                optics.matrix(w, w, w, bad, unit)
            with self.assertRaises(ValueError):
                optics.matrix(w, w, w, unit, bad)
        zero_cone = unit.copy()
        zero_cone[0, 1] = -1
        with self.assertRaises(ValueError):
            optics.matrix(w, w, w, unit, zero_cone)


class GrayTests(unittest.TestCase):
    def test_one_code_in_the_full_frame_sum_changes_the_decision(self):
        base = np.full((128, 128, 3), 30000, np.uint16)
        denom = 128 * 128 * 65535

        def change(frame, delta, channel):
            step, remainder = divmod(delta, 128 * 128)
            out = frame.astype(np.int32)
            out[:, :, channel] += step
            out.reshape(-1, 3)[:remainder, channel] += 1
            return out.astype(np.uint16)

        for extra in (0, 1):
            scan = change(base, -(denom // 500 + extra), 0)
            view = change(base, denom // 100 + extra, 1)
            both = change(scan, denom // 5000 + extra, 2)
            report = optics.gray_checks(base, scan, both, view)
            self.assertEqual(report["denominator"], denom)
            self.assertEqual(report["signed_sums"]["scan"], [-(denom // 500 + extra), 0, 0])
            self.assertEqual(report["scan"], extra == 1)
            self.assertEqual(report["view"], extra == 1)
            self.assertEqual(report["no_double_adaptation"], extra == 0)
            self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)

    def test_signed_cancellation_and_frame_shape(self):
        base = np.zeros((128, 128, 3), np.uint16)
        base[:64] = 65535
        scan = base[::-1]
        self.assertFalse(optics.gray_checks(base, scan, scan, base)["scan"])
        with self.assertRaises(ValueError):
            optics.gray_checks(base, scan[64, 64], scan, base)
        with self.assertRaises(TypeError):
            optics.gray_checks(base, scan, scan, base.astype(np.float64))


if __name__ == "__main__":
    unittest.main()
