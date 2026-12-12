#!/usr/bin/env python3
"""Offline checks for the linear WebGPU display study."""
import unittest

import numpy as np

from hdr_linear import compare, prepare, select_region


class LinearDisplayTests(unittest.TestCase):
    def setUp(self):
        self.linear = np.full((64, 96, 3), .25, dtype="<f4")
        self.preview = np.full((64, 96, 4), 65535, dtype="<u2")

    def test_matrix_rows_exposure_and_channel_order(self):
        matrix = np.array([[0, 1, 0], [0, 0, 1], [1, 0, 0]])
        self.linear[2, 9] = [-.25, .75, 1.5]
        inputs, actual, start = prepare(self.preview, self.linear, matrix, 2)
        self.assertEqual(start, [0, 0])
        np.testing.assert_array_equal(actual[2, 9], [3, 6, -1])
        np.testing.assert_array_equal(inputs["params.bin"], [96, 4, 0, 1, 0, 0, 0, 1, 1, 0, 0])
        self.assertEqual(inputs["params.bin"].dtype, np.dtype("<f4"))
        self.assertEqual(inputs["preview.bin"].nbytes, 96*64*8)
        self.assertEqual(inputs["print.bin"].nbytes, 96*64*12)

    def test_same_crop_for_both_sources_and_brightest_at_edge(self):
        linear = np.zeros((513, 651, 3), dtype="<f4")
        linear[-1, -1] = [0, 0, 1]
        preview = np.full((513, 651, 4), 65535, dtype="<u2")
        preview[-1, -1, 0] = 42
        inputs, target, start = prepare(preview, linear, np.eye(3), 0)
        self.assertEqual(start, [139, 1])
        self.assertEqual(target.shape, (512, 512, 3))
        self.assertEqual(inputs["preview.bin"][-1, -1, 0], 42)
        self.assertEqual(inputs["print.bin"][-1, -1, 2], 1)

    def test_bad_inputs(self):
        for data in (self.linear[:60], self.linear[:, :95], self.linear * np.nan):
            with self.assertRaises(ValueError):
                select_region(data)
        for data in (self.preview[:, :-1], self.preview.astype(np.uint8), self.preview * 0):
            with self.assertRaises(ValueError):
                prepare(data, self.linear, np.eye(3), 0)

    def test_channels_clipping_and_threshold_crossings(self):
        ref = np.array([[[2, 2, 2], [-1, 6, 1], [1.011, 0, 0], [1, 1, 1]]])
        rgb = np.clip(ref, 0, 4)
        rgb[0, 2, 0] = 1.
        rgb[0, 3, 0] = 1.011
        stats = compare(np.ones_like(rgb), rgb, self.preview[:1, :4], ref)
        self.assertEqual(stats["all_above"], 1)
        self.assertEqual(stats["reference_all_above"], 1)
        self.assertEqual(stats["displayed"]["above_white"], 3)
        self.assertEqual(stats["reference"]["above_white"], 3)
        self.assertEqual(stats["above_four"], 1)
        self.assertEqual((stats["missed"], stats["extra"]), (1, 1))

    def test_reject_clipped_or_misregistered_capture(self):
        left = np.ones_like(self.linear)
        target = left * 2
        for a, b in ((left, left), (left, target * .9), (left * .8, target)):
            with self.assertRaises(ValueError):
                compare(a, b, self.preview, target)

    def test_sdr_reference_inverts_both_srgb_segments(self):
        self.preview[..., 0] = 1000
        self.preview[..., 1] = 32768
        left = np.broadcast_to([.001181, .214048, 1], self.linear.shape)
        stats = compare(left, self.linear, self.preview, self.linear)
        self.assertLess(stats["sdr_max_error"], .00001)


if __name__ == "__main__":
    unittest.main()
