"""Synthetic tests. No discovery, profiles, photo paths or GPU."""
import unittest

import numpy as np
from index_page import REGIONS, render
from native import encode, registration, verify_png


class Native(unittest.TestCase):
    def setUp(self):
        self.a = np.random.default_rng(211).integers(0, 65536, (96, 128, 3), dtype=np.uint16)

    def test_shift_and_flip(self):
        self.assertGreater(registration(self.a, self.a // 2)["zero"], .99)
        for b in (self.a[:, ::-1], self.a[::-1], self.a[::-1, ::-1], self.a[:-1],
                  np.roll(self.a, 1, axis=1), np.roll(self.a, -4, axis=0), self.a.astype(float)):
            with self.assertRaises(ValueError):
                registration(self.a, b)
        with self.assertRaises(ValueError):
            registration(self.a * 0, self.a)

    def test_native(self):
        roi = self.a[1:91, 15:90]
        blob = encode(roi)
        verify_png(blob, roi)
        for bad in (blob[:-1], blob + b"x", blob[:38]+b"z"+blob[39:]):
            with self.assertRaises(ValueError):
                verify_png(bad, roi)
        other = roi.copy()
        other[3, 4, 1] ^= 1
        with self.assertRaises(ValueError):
            verify_png(blob, other)
        with self.assertRaises(ValueError):
            verify_png(blob, self.a[1:91, 16:91])

    def test_uniform(self):
        image = np.zeros((1024, 1024, 3), np.uint16)
        verify_png(encode(image), image)

    def test_index_does_not_substitute_missing_arms(self):
        boxes = dict.fromkeys(REGIONS, (0, 0, 512))
        html = render({("none", "pv2")}, boxes, "<private>")
        self.assertEqual(html.count("缺测"), 29)
        self.assertEqual(html.count("<img "), 5)
        self.assertIn('href="none-pv2-full.png"', html)
        self.assertNotIn("<private>", html)
        with self.assertRaises(ValueError):
            render({("none", "../foo")}, boxes, "")
