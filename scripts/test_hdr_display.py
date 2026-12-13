#!/usr/bin/env python3
"""Offline checks for the FP16 window measurements."""
import argparse
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

import hdr_display as display
from hdr_display import chart, score, unpack, validate_chart


def frame():
    rgb = chart()
    data = np.ones((160, 1024, 4), dtype="<f2")
    data[:32, 256:512, :3] = .216
    data[32:, :512, :3] = rgb / (1 + rgb)
    data[32:, 512:, :3] = rgb
    return data


class RGBGainTests(unittest.TestCase):
    def setUp(self):
        levels = np.array([[.5, .5, .5], [.5, 1, 2], [.5, 2, 1], [1, .5, 2],
                           [1, 2, .5], [2, .5, 1], [2, 1, .5], [2, 2, 2]], np.float32)
        self.rgb = np.repeat(np.repeat(levels[None], 64, axis=1), 128, axis=0)
        self.base = np.full_like(self.rgb, .5)

    def test_independent_channels_and_jpeg_tolerance(self):
        np.testing.assert_array_equal(display.rgb_chart(), self.rgb)
        report = display.validate_rgb(self.base + .003, self.rgb + .005, self.rgb)
        self.assertEqual(report["decoded_rgb"][1], [.5, 1, 2])
        np.testing.assert_allclose(report["center_max_abs_rgb"], [.005]*3, atol=1e-6)

    def test_peak_and_count_cannot_detect_wrong_channels(self):
        mono = np.broadcast_to(self.rgb.max(axis=2, keepdims=True), self.rgb.shape)
        for bad in (self.rgb[..., ::-1], mono, np.roll(self.rgb, 1, axis=2)):
            stats = score(self.base, bad, self.rgb)
            self.assertEqual(stats["displayed"], stats["decoded"])
            with self.assertRaisesRegex(ValueError, "displayed"):
                display.validate_rgb(self.base, bad, self.rgb)

    def test_check_base_and_reference_independently(self):
        tinted = self.base.copy()
        tinted[:, 64:128, 1] += .06
        with self.assertRaisesRegex(ValueError, "SDR"):
            display.validate_rgb(tinted, self.rgb, self.rgb)
        swapped = self.rgb[..., ::-1]
        with self.assertRaisesRegex(ValueError, "decoded"):
            display.validate_rgb(self.base, swapped, swapped)

    def test_window_failure_survives_cleanup_on_windows(self):
        args = argparse.Namespace(display=None, uhdr=None, rgb=True)
        control = (self.base, self.base, [1]*3)
        swapped = (self.base, self.rgb[..., ::-1], [1]*3)
        with (patch.object(display, "gain_codes"), patch.object(display, "measure"),
              patch.object(display, "window", side_effect=[control, swapped]),
              self.assertRaisesRegex(ValueError, "displayed RGB"),
              TemporaryDirectory() as name):
            folder = Path(name)
            rgba = np.ones((*self.rgb.shape[:2], 4), dtype="<f2")
            rgba[..., :3] = self.rgb
            rgba.tofile(folder / "decoded.raw")
            display.study(args, folder, self.rgb, True)

    def test_single_channel_disagreement_with_decoder(self):
        # Both samples are within the target tolerance, but disagree with each other.
        a, b = self.rgb.copy(), self.rgb.copy()
        a[:, 64:128, 2] -= .04
        b[:, 64:128, 2] += .04
        with self.assertRaisesRegex(ValueError, "decoder"):
            display.validate_rgb(self.base, a, b)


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
