"""CPU-only checks of the independent HDR resampling reference."""
import unittest

import numpy as np

import hdr_resampling as probe


class ResamplingTests(unittest.TestCase):
    def test_rounding_and_no_upscale(self):
        self.assertEqual(probe.fit(100, 51, 50), (50, 26))
        self.assertEqual(probe.fit(51, 100, 50), (26, 50))
        self.assertEqual(probe.fit(1, 101, 11), (1, 11))
        self.assertEqual(probe.fit(7, 5, 0), (7, 5))
        self.assertEqual(probe.fit(7, 5, 11), (7, 5))

    def test_right_angle_keeps_pixel_centres(self):
        source = np.arange(9 * 13 * 3).reshape(9, 13, 3)
        rotated = probe.straighten(source, (2, 3, 7, 4), 0, 1)
        np.testing.assert_array_equal(rotated, np.rot90(source[3:7, 2:9], -1))

    def test_coordinate_ramp_and_clamped_edges(self):
        y, x = np.indices((7, 11))
        source = np.stack([x, y, x + y], axis=-1)
        for angle, sign in [(30, 1), (-30, -1)]:
            out = probe.straighten(source, (0, 0, 11, 7), angle, 0)
            np.testing.assert_allclose(out[3, 5], [5, 3, 8])
            np.testing.assert_allclose(out[3, 7, :2], [5 + np.sqrt(3), 3 + sign], atol=1e-6)
            self.assertEqual(out[0, 0, 1 if sign == 1 else 0], 0)

    def test_lanczos_preserves_signed_flat_field_at_edges(self):
        image = np.broadcast_to(np.array([-0.125, 0.5, 3.25]), (67, 53, 3))
        out = probe.reduce_print(image, (19, 21))
        np.testing.assert_allclose(out, np.broadcast_to(image[0, 0], out.shape), atol=1e-6)

    def test_lanczos_kernel_is_symmetric_and_has_negative_lobes(self):
        image = np.zeros((17, 81, 3))
        image[:, 40] = 3
        out = probe.reduce_print(image, (27, 17))
        np.testing.assert_allclose(out[:, 13], 1, atol=0.01)
        image[:, 40] = 0
        image[:, 41] = 3
        right = probe.reduce_print(image, (27, 17))
        self.assertLess(right.min(), -0.01)
        left = probe.reduce_print(image[:, ::-1], (27, 17))
        np.testing.assert_allclose(right[:, ::-1], left, atol=1e-6)

    def test_half_pixel_shift_catches_a_wrong_gain_layer(self):
        codes = np.random.default_rng(218).random((143, 117, 3), dtype=np.float32)
        target = 0.5 + codes

        def render(start, end, block):
            return 0.5 + block

        results = probe.half_pixel_errors(target, codes, render)
        self.assertEqual(results["centre"], 0)
        self.assertGreater(min(results[k] for k in ("up", "down", "left", "right")), 0)
        with self.assertRaises(ValueError):
            probe.half_pixel_errors(target, np.roll(codes, 1, axis=0), render)

    def test_invalid_print_cannot_pass_error_gate(self):
        image = np.ones((3, 5, 3), dtype=np.float32)
        with self.assertRaises(ValueError):
            probe.differences(image, image[0])
        with self.assertRaises(ValueError):
            probe.differences(image, image * np.nan)

    def test_half_pixel_interpolates_unsigned_codes_without_overflow(self):
        y, x = np.indices((9, 11))
        codes = np.repeat((200 + 2 * x + 4 * y)[..., None], 3, axis=-1).astype(np.uint8)
        errors = probe.half_pixel_errors(codes / 64, codes, lambda start, end, block: block / 64)
        self.assertEqual(errors["centre"], 0)
        self.assertEqual(errors["left"], 1 / 64)
        self.assertEqual(errors["down"], 2 / 64)

    def test_no_texture_is_inconclusive(self):
        flat = np.ones((17, 19, 3))
        with self.assertRaises(ValueError):
            probe.half_pixel_errors(flat, flat, lambda start, end, block: block)


if __name__ == "__main__":
    unittest.main()
