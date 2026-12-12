"""Numerical controls for the WP-3J gain-map resolution experiment."""
import unittest

import numpy as np

import hdr_map_scale as study


class ScaleTests(unittest.TestCase):
    def test_full_size_does_not_resample(self):
        codes = np.arange(9 * 13 * 3, dtype=np.uint8).reshape(9, 13, 3)
        self.assertIs(study.shrink(codes, 1), codes)

    def test_area_on_even_blocks_and_channel_order(self):
        rng = np.random.default_rng(3)
        codes = rng.integers(0, 256, size=(280, 180, 3), dtype=np.uint8)
        for n in (2, 4):
            blocks = codes.reshape(280 // n, n, 180 // n, n, 3)
            want = np.rint(blocks.mean(axis=(1, 3)))
            np.testing.assert_array_equal(study.shrink(codes, n), want)

    def test_odd_area_has_no_dropped_last_row_or_column(self):
        codes = np.zeros((5, 7, 3), dtype=np.uint8)
        codes[-1, -1] = (210, 140, 70)
        # 7 by 5 to 4 by 3, the last source pixel covers 12/35 of the cell.
        out = study.shrink(codes, 2)
        self.assertEqual(out.shape, (3, 4, 3))
        np.testing.assert_array_equal(out[-1, -1], [72, 48, 24])
        self.assertEqual(np.count_nonzero(out), 3)

    def test_fractional_boundary_splits_the_middle_pixel(self):
        codes = np.zeros((1, 5, 3), dtype=np.uint8)
        codes[0, 2] = 255
        np.testing.assert_array_equal(study.shrink(codes, 4), np.full((1, 2, 3), 51))

    def test_white_is_preserved_without_overflow(self):
        codes = np.full((547, 819, 3), 255, dtype=np.uint8)
        out = study.shrink(codes, 4)
        self.assertEqual(out.dtype, np.uint8)
        self.assertTrue((out == 255).all())

    def test_odd_sizes_match_independent_area_integral(self):
        rng = np.random.default_rng(4)
        codes = rng.integers(0, 256, size=(135, 15, 3), dtype=np.uint8)
        for n in (2, 4):
            out = study.shrink(codes, n)
            h, w = out.shape[:2]
            # Subdivide each source pixel into h by w equal pieces.
            fine = codes.repeat(h, 0).repeat(w, 1)
            expected = fine.reshape(h, 135, w, 15, 3).mean(axis=(1, 3))
            np.testing.assert_array_equal(out, np.rint(expected))

    def test_area_and_flip_symmetry_across_strip_boundaries(self):
        def coverage(n, m):
            pixels = np.arange(n, dtype=np.int64)[None, :] * m
            cells = np.arange(m, dtype=np.int64)[:, None] * n
            ends = np.minimum(pixels + m, cells + n)
            return np.maximum(0, ends - np.maximum(pixels, cells))

        rng = np.random.default_rng(21496)
        sizes = [*range(1, 10), 13, 31, 32, 33, 63, 64, 65]
        for h in [*sizes, 127, 128, 129]:
            for w in sizes:
                codes = rng.integers(0, 256, size=(h, w, 3), dtype=np.uint8)
                for d in (1, 2, 4):
                    with self.subTest(height=h, width=w, divisor=d):
                        a = coverage(h, (h + d - 1) // d)
                        b = coverage(w, (w + d - 1) // d)
                        sums = np.stack([a @ channel @ b.T for channel in np.moveaxis(codes, 2, 0)], -1)
                        out = study.shrink(codes, d)
                        np.testing.assert_array_equal(out, np.rint(sums / (h * w)))
                        np.testing.assert_array_equal(study.shrink(codes[::-1, ::-1], d), out[::-1, ::-1])

    def test_all_three_by_three_highlight_patterns(self):
        for bits in range(512):
            white = np.array([(bits >> i) & 1 for i in range(9)], dtype=bool).reshape(3, 3)
            expected = np.zeros_like(white)
            for y, x in np.ndindex(white.shape):
                expected[y, x] = any(white[y, x] != white[i, j] for i, j in np.ndindex(white.shape)
                                     if abs(y - i) + abs(x - j) == 1)
            np.testing.assert_array_equal(study.crossings(white), expected)

    def test_crossing_includes_both_sides_but_not_diagonals(self):
        white = np.zeros((4, 5), dtype=bool)
        white[0, 0] = True
        white[2, 3] = True
        expected = np.array([[1, 1, 0, 0, 0], [1, 0, 0, 1, 0],
                             [0, 0, 1, 1, 1], [0, 0, 0, 1, 0]], dtype=bool)
        np.testing.assert_array_equal(study.crossings(white), expected)
        self.assertFalse(study.crossings(np.zeros_like(white)).any())

    def test_metrics_separate_missed_and_false_highlights(self):
        target = np.zeros((4, 5, 3), np.float32)
        target[0, 0, 0] = 2
        target[2, 3, 1] = 1.5
        target[0, 1, 1] = 1
        actual = target.copy()
        actual[0, 0, 0] = 1
        actual[0, 1, 1] = 1.25
        stats = study.errors(target, actual)
        self.assertEqual((stats["missed"], stats["extra"]), (1, 1))
        self.assertEqual(stats["boundary_pixels"], 8)
        self.assertEqual((stats["target_above"], stats["decoded_above"]), (2, 2))
        self.assertEqual(stats["maximum"], 1)
        self.assertGreater(stats["boundary_p95"], stats["p95"])

    def test_peak_retains_unclipped_decode_and_counts_pixels_once(self):
        target = np.zeros((68, 5, 3), np.float32)
        target[65, 2] = [1, 5, 2.75]
        actual = target.astype(np.float16)
        actual[65, 2] = [1, 6, 17]
        actual[66, 0, 0] = 4
        stats = study.errors(target, actual)
        self.assertEqual(stats["decoded_over_four"], 1)
        self.assertEqual(stats["maximum"], 14.25)
        self.assertEqual(stats["peak"], dict(x=2, y=65, channel="B", target=2.75, decoded=17.0))

    def test_sdr_only_decode_is_rejected(self):
        target = np.zeros((3, 3, 3), np.float32)
        target[1, 1] = 1.01
        with self.assertRaises(ValueError):
            study.errors(target, target.clip(0, 1))

    def test_invalid_or_uninformative_inputs_are_rejected(self):
        flat = np.ones((7, 7, 3), dtype=np.float32)
        for other in (flat, flat[0], flat * np.nan):
            with self.assertRaises(ValueError):
                study.errors(flat, other)
        with self.assertRaises(ValueError):
            study.shrink(flat, 2)


if __name__ == "__main__":
    unittest.main()
