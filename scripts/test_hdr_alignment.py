"""Offline tests for the HDR alignment checks. Requires only NumPy."""
import unittest

import numpy as np

from hdr_alignment import check_edits, crop_box, expected_gain, recipe, registration


class AlignmentTests(unittest.TestCase):
    def setUp(self):
        self.original = np.random.default_rng(211).random((268, 463, 3), dtype=np.float32)
        # Manually specified endpoints and transpose, independent of crop_box and rot90.
        self.turned = self.original[53:188, 42:319][::-1].transpose(1, 0, 2).copy()
        self.gain = expected_gain(135, 277, 0, 277)
        self.masked = self.turned * self.gain[..., None]

    def test_odd_crop_and_clockwise_rotation(self):
        self.assertEqual(crop_box(463, 268), (42, 53, 277, 135))
        opts = recipe(463, 268, True)
        self.assertEqual(opts["geometry"]["quarterTurns"], 1)
        self.assertEqual(len(opts["adjustments"]["localAdjustments"]), 2)
        result = check_edits(self.original, self.turned, self.masked)
        self.assertEqual(result["geometry_max"], 0)
        self.assertEqual(result["mask_max"], 0)
        self.assertGreater(result["lighter"], 0)
        self.assertGreater(result["darker"], 0)

    def test_mask_landmarks_and_strip_boundaries(self):
        # Top left is untouched. Bottom right receives -1 EV. Inside the ellipse,
        # choose a point before the linear layer's transition.
        self.assertEqual(self.gain[0, 0], 1)
        self.assertEqual(self.gain[-1, -1], 0.5)
        self.assertAlmostEqual(float(self.gain[171, 25]), 2 ** 0.5, places=6)
        # At (0.24074, 0.60830) both masks apply. Keep the partial-gain check.
        t = (((32.5 / 135 - 0.15) * 0.6 + (168.5 / 277 - 0.3) * 0.3) / 0.45 - 0.275) / 0.45
        self.assertAlmostEqual(float(self.gain[168, 32]), 2 ** (0.5 - 3*t*t + 2*t**3), places=6)
        np.testing.assert_array_equal(self.gain[127:130], expected_gain(135, 277, 127, 130))

    def test_correct_orientation_with_a_different_print_is_rejected(self):
        changed = self.turned + 0.025
        with self.assertRaisesRegex(ValueError, "diverge"):
            check_edits(self.original, changed, changed * self.gain[..., None])

    def test_missed_or_misplaced_mask_fails(self):
        for gain in (np.ones_like(self.gain), np.roll(self.gain, 1, axis=0), self.gain[:, ::-1]):
            with self.assertRaisesRegex(ValueError, "local exposure"):
                check_edits(self.original, self.turned, self.turned * gain[..., None])

    def test_one_pixel_errors_are_detected_in_every_direction(self):
        for axis in (0, 1):
            for shift in (-1, 1):
                with self.subTest(axis=axis, shift=shift):
                    with self.assertRaisesRegex(ValueError, "one-pixel"):
                        registration(self.masked, np.roll(self.masked, shift, axis=axis))

    def test_only_the_gain_moves(self):
        def render(start, end, block):
            return self.turned[start:end, 1:-1] * block

        codes = self.gain[..., None]
        self.assertEqual(registration(self.masked, codes, render)["centre"], 0)
        with self.assertRaisesRegex(ValueError, "one-pixel"):
            registration(self.masked, np.roll(codes, -1, axis=1), render)

    def test_flat_or_non_finite_data_cannot_pass(self):
        flat = np.ones_like(self.turned)
        with self.assertRaisesRegex(ValueError, "texture"):
            registration(flat, flat)
        self.masked[0, 0, 0] = np.nan
        with self.assertRaisesRegex(ValueError, "non-finite"):
            check_edits(self.original, self.turned, self.masked)


if __name__ == "__main__":
    unittest.main()
