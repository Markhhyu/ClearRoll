#!/usr/bin/env python3
"""Offline checks for the FP16 window measurements."""
import unittest

import numpy as np

from hdr_display import chart, score, unpack, validate_chart


def frame():
    rgb = chart()
    data = np.ones((160, 1024, 4), dtype="<f2")
    data[:32, 256:512, :3] = .216
    data[32:, :512, :3] = rgb / (1 + rgb)
    data[32:, 512:, :3] = rgb
    return data


class WindowTests(unittest.TestCase):
    def test_normalize_channels_and_separate_panels(self):
        data = frame()
        data[..., :3] *= [2, 1.5, 1]
        a, b, white = unpack(data.tobytes(), 512, 128)
        self.assertEqual(white, [2, 1.5, 1])
        self.assertEqual(validate_chart(a, b)["hdr_steps"][-1], 4)
        self.assertLess(score(a, b, chart())["maximum"], .001)

    def test_overflow_counted_once_and_not_at_threshold(self):
        a = np.ones((1, 3, 3))
        b = np.array([[[1, 1, 1], [1, 1.01, 1], [2, 3, 4]]])
        stats = score(a, b, b)
        self.assertEqual(stats["displayed"]["above_white"], 1)
        self.assertEqual(stats["sdr"]["above_white"], 0)
        self.assertAlmostEqual(stats["maximum"], 0)

    def test_reject_clipped_or_swapped_output(self):
        a, b, _ = unpack(frame().tobytes(), 512, 128)
        for x, y in ((a, a), (b, a), (a*0, b)):
            with self.assertRaises(ValueError):
                score(x, y, chart())
        with self.assertRaises(ValueError):
            validate_chart(a, np.minimum(b, 1))

    def test_missing_header_markers(self):
        for i in range(4):
            data = frame()
            data[:32, i*256:(i+1)*256, :3] = 0
            with self.assertRaises(ValueError):
                unpack(data.tobytes(), 512, 128)

    def test_invalid_readback(self):
        with self.assertRaises(ValueError):
            unpack(b"", 512, 128)
        for channel, value in ((0, np.nan), (1, np.inf), (3, 0)):
            data = frame()
            data[70, 22, channel] = value
            with self.assertRaises(ValueError):
                unpack(data.tobytes(), 512, 128)
        with self.assertRaises(ValueError):
            score(chart(), chart(), chart()[:-1])


if __name__ == "__main__":
    unittest.main()
