"""Synthetic controls for the exploratory analytic cases."""

import unittest

import numpy as np

if __package__:
    from .spectral_cases import extend, lights, surfaces
else:
    from spectral_cases import extend, lights, surfaces


class TestAnalyticCases(unittest.TestCase):
    def test_light_units_and_peaks(self):
        with np.errstate(all="raise"):
            curves = lights()
        self.assertEqual(set(curves), {"narrow_led", "rgb_led", "mixed"})
        for curve in curves.values():
            self.assertEqual(curve.shape, (81,))
            self.assertEqual(curve.dtype, np.float64)
            self.assertTrue(np.all(np.isfinite(curve) & (curve > 0)))
            self.assertAlmostEqual(curve.mean(), 1.0, places=14)
        self.assertEqual(380 + 5 * np.argmax(curves["narrow_led"]), 455)
        rgb = curves["rgb_led"]
        peaks = np.flatnonzero((rgb[1:-1] > rgb[:-2]) & (rgb[1:-1] > rgb[2:])) + 1
        np.testing.assert_array_equal(380 + 5 * peaks, [450, 535, 625])
        self.assertGreater(curves["mixed"].min(), curves["rgb_led"].min())

    def test_group_bounds_and_shape_controls(self):
        with np.errstate(all="raise"):
            groups = surfaces()
        self.assertEqual(
            set(groups),
            {
                "near_black",
                "neutral_gray",
                "blue_violet",
                "red_lip",
                "green_leaf",
                "light_skin",
                "dark_skin",
                "narrow_band",
            },
        )
        for rows in groups.values():
            self.assertEqual(rows.shape, (4, 81))
            self.assertEqual(rows.dtype, np.float64)
            self.assertTrue(np.isfinite(rows).all())
            self.assertTrue(np.all((rows > 0) & (rows <= 1)))
        self.assertEqual(len(np.unique(np.vstack(list(groups.values())), axis=0)), 32)
        self.assertLess(groups["near_black"].max(), 0.01)
        for row, value in zip(groups["neutral_gray"], (0.0184, 0.184, 0.5, 1.0)):
            np.testing.assert_array_equal(row, np.full(81, value))
        self.assertTrue(np.all(groups["light_skin"] > groups["dark_skin"]))
        np.testing.assert_array_equal(380 + 5 * groups["narrow_band"].argmax(axis=1), [385, 770, 520, 675])

    def test_fresh_results(self):
        for factory in (lights, surfaces):
            expected = factory()
            changed = factory()
            for rows in changed.values():
                rows.fill(-1)
            for name, rows in factory().items():
                np.testing.assert_array_equal(rows, expected[name])
                self.assertFalse(np.shares_memory(rows, changed[name]))


class TestExtension(unittest.TestCase):
    def test_inclusive_endpoints_and_only_twenty_outer_bins(self):
        ramp = np.arange(1, 82, dtype=np.float64) / 82
        original = np.stack((ramp, ramp[::-1]))
        inputs = original.copy()
        inputs.flags.writeable = False
        nm = np.arange(380, 781, 5)
        for mode in ("full", "zero", "flat"):
            result = extend(inputs, mode)
            self.assertFalse(np.shares_memory(inputs, result))
            self.assertEqual(result.dtype, np.float64)
            expected = original.copy()
            if mode == "zero":
                expected[:, (nm < 400) | (nm > 700)] = 0
            if mode == "flat":
                expected[:, nm < 400] = original[:, nm == 400]
                expected[:, nm > 700] = original[:, nm == 700]
            np.testing.assert_array_equal(result, expected)
            changed = np.count_nonzero(result != original, axis=1)
            np.testing.assert_array_equal(changed, [0, 0] if mode == "full" else [20, 20])
        np.testing.assert_array_equal(inputs, original)

    def test_invalid_inputs_rejected_before_extension(self):
        row = np.ones((1, 81))
        for bad in (
            row[0],
            row.T,
            row[:, :-1],
            row[:, :, None],
            row[:0],
            row.tolist(),
            row.astype(bool),
            row.astype(np.float32),
            np.ma.array(row, mask=False),
        ):
            self.assertRaises(ValueError, extend, bad, "full")
        for mode in ("", "Flat", None, 0, ["full"]):
            self.assertRaises(ValueError, extend, row, mode)
        for value in (-1e-10, 1.0000000001, np.nan, np.inf, -np.inf):
            bad = row.copy()
            bad[0, -1] = value
            for mode in ("full", "zero", "flat"):
                self.assertRaises(ValueError, extend, bad, mode)
