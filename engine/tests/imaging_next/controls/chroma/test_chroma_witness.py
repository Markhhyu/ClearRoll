"""Offline checks of the fixed chart and analytic RAW-06 B2 expectations."""

from __future__ import annotations

import unittest

import numpy as np

if __package__:
    from . import chroma_witness as witness
else:
    import chroma_witness as witness


def _roi(rgb, name):
    x0, y0, x1, y1 = witness.rois()[name]
    return rgb[y0:y1, x0:x1]


def _purple(rgb):
    return np.minimum(rgb[..., 0], rgb[..., 2]) - rgb[..., 1]


class ChromaWitnessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.chart = witness.image()
        cls.chart.flags.writeable = False
        cls.off, cls.denoised, cls.both = (
            witness.reference(cls.chart, mode, headroom=False) for mode in witness.MODES
        )

    def test_frozen_input_and_regions(self):
        self.assertEqual(witness.MODES, ("Off", "Denoise", "DenoiseAndDefringe"))
        self.assertEqual(self.chart.shape, (32, 96, 3))
        self.assertEqual(self.chart.dtype, np.float32)
        self.assertTrue(self.chart.flags.c_contiguous)
        self.assertEqual(
            witness.rois(),
            {
                "true3": (8, 4, 9, 28),
                "wide5": (24, 4, 25, 28),
                "equal3": (40, 4, 41, 28),
                "fringe1": (56, 4, 57, 28),
                "texture6": (68, 4, 92, 28),
            },
        )
        other = witness.image()
        self.assertFalse(np.shares_memory(other, self.chart))
        np.testing.assert_array_equal(self.chart, other)
        np.testing.assert_array_equal(self.off, self.chart)
        for center, width in ((8, 3), (24, 5), (40, 3), (56, 1)):
            strip = self.off[:, center - 8 : center + 8]
            np.testing.assert_array_equal(np.sum(_purple(strip) > 0.05, axis=1), width)

    def test_compatible16_luminance_and_domain(self):
        weights = np.array([0.2880, 0.7119, 0.0001])
        for result in (self.off, self.denoised, self.both):
            self.assertEqual(result.dtype, np.float64)
            self.assertTrue(result.flags.c_contiguous)
            self.assertTrue(np.all((0 <= result) & (result <= 1)))
            np.testing.assert_allclose(result @ weights, self.off @ weights, rtol=0, atol=1e-15)

    def test_true_colour_and_artifact_are_both_removed(self):
        # One is authored colour, the other a known spurious fringe. Measure
        # the signed excess relative to the same unfiltered float32 input.
        for name, neutral in (("true3", 0.197286), ("fringe1", 0.16)):
            with self.subTest(name=name):
                original = _roi(self.off, name)
                np.testing.assert_array_equal(_roi(self.denoised, name), original)
                np.testing.assert_allclose(_purple(original), 0.06, rtol=0, atol=2e-8)
                cleaned = _roi(self.both, name)
                np.testing.assert_allclose(cleaned, neutral, rtol=0, atol=2e-8)
                np.testing.assert_allclose(_purple(cleaned) / _purple(original), 0, atol=1e-13)

    def test_width_and_equal_flanks_preserve_the_center(self):
        for name in ("wide5", "equal3"):
            original = _roi(self.off, name)
            for result in (self.denoised, self.both):
                np.testing.assert_array_equal(_roi(result, name), original)
                np.testing.assert_array_equal(_purple(_roi(result, name)) / _purple(original), 1)

    def test_opponent_fundamental_across_four_whole_periods(self):
        source = witness.texture_amplitude(self.chart)
        self.assertAlmostEqual(source, 0.004, delta=2e-8)
        # In the fully open gates the horizontal filter is [1,2,1]/4.
        # Its transfer at 1/6 cycles/pixel is (1 + cos(pi / 3)) / 2.
        for result in (self.denoised, self.both):
            self.assertAlmostEqual(witness.texture_amplitude(result) / source, 0.75, delta=1e-12)
        shifted = self.chart.copy()
        roi = _roi(shifted, "texture6")
        roi[:] = np.roll(roi, 1, axis=1)
        self.assertAlmostEqual(witness.texture_amplitude(shifted), source, delta=1e-14)
        self.assertEqual(witness.texture_amplitude(np.full_like(self.chart, 0.18)), 0)

    def test_image_border_clamps_and_single_pixel_is_stable(self):
        # R-G is filtered by [1,2,1]/4 with a repeated first and last pixel.
        line = np.full((1, 3, 3), 0.18, np.float32)
        line[0, :, 0] += np.array([0.001, 0, -0.001], np.float32)
        u = line[0, :, 0].astype(np.float64) - line[0, :, 1]
        expected = np.array([3 * u[0] + u[1], u[0] + 2 * u[1] + u[2], u[1] + 3 * u[2]]) / 4
        for mode in witness.MODES[1:]:
            for shape in ((1, 3, 3), (3, 1, 3)):
                out = witness.reference(line.reshape(shape), mode).reshape(3, 3)
                np.testing.assert_allclose(out[:, 0] - out[:, 1], expected, rtol=0, atol=1e-15)
            single = np.array([[[0.6, 0.0, 0.2]]], np.float32)
            np.testing.assert_array_equal(witness.reference(single, mode), single)

    def test_room_limit_is_shared_across_channels(self):
        for upper in (False, True):
            rgb = np.full((3, 3, 3), [0, 0.181, 0.18], np.float32)
            rgb[1, 1, 1] = 0.18
            if upper:
                rgb = 1 - rgb
            bounded = witness.reference(rgb, "Denoise", headroom=False)
            free = witness.reference(rgb, "Denoise", headroom=True)
            np.testing.assert_array_equal(bounded[1, 1], rgb[1, 1])
            self.assertTrue(free[1, 1, 0] > 1 if upper else free[1, 1, 0] < 0)
            self.assertNotEqual(free[1, 1, 1], bounded[1, 1, 1])

    def test_partial_opponent_gate(self):
        line = np.full((1, 3, 3), 0.16, np.float32)
        # Constant Y. At Y=0.16 the gate fades from 0.012 to 0.024.
        # A step of 0.018 gives weight 0.5, or 2 out of 14 after summing rows.
        line[0, 2] = 0.16 + 0.018 * np.array([0.712, -0.288, -0.288])
        mid = witness.reference(line, "Denoise")[0, 1]
        self.assertAlmostEqual(mid[0] - mid[1], 0.018 / 7, delta=2e-8)

    def test_diagonal_alone_can_trigger_correction(self):
        for corner in ((4, 4), (4, 0)):
            rgb = np.full((5, 5, 3), 0.16, np.float32)
            rgb[1:4, 1:4] = [0.24, 0.18, 0.24]
            rgb[corner] = 0.64
            out = witness.reference(rgb, "DenoiseAndDefringe")
            np.testing.assert_allclose(out[2, 2], 0.197286, rtol=0, atol=2e-8)

    def test_reject_invalid_requests_before_bypass(self):
        for invalid in (
            None,
            self.chart.tolist(),
            self.off,
            self.chart[..., :2].copy(),
            self.chart[0],
            self.chart[:0],
            self.chart[:, ::2],
            np.ma.array(self.chart),
        ):
            with self.assertRaises(ValueError):
                witness.reference(invalid, "Off")
        for value in (np.nan, np.inf, -np.inf, -0.001, 1.001):
            bad = self.chart.copy()
            bad[0, 0, 0] = value
            with self.assertRaises(ValueError):
                witness.reference(bad, "Off")
            if np.isfinite(value):
                np.testing.assert_array_equal(witness.reference(bad, "Off", headroom=True), bad)
            else:
                with self.assertRaises(ValueError):
                    witness.reference(bad, "Off", headroom=True)
                with self.assertRaises(ValueError):
                    witness.texture_amplitude(bad)
        for unknown in (0, "off", "Defringe", None):
            with self.assertRaises(ValueError):
                witness.reference(self.chart, unknown)
        with self.assertRaises(ValueError):
            witness.reference(self.chart, "Off", headroom=1)
        with self.assertRaises(ValueError):
            witness.texture_amplitude(self.chart[:1])


if __name__ == "__main__":
    unittest.main()
