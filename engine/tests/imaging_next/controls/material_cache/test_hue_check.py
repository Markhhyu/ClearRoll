"""Synthetic controls for cross-illumination, gamma, relighting and exact reopen checks."""

from __future__ import annotations

import unittest

import hue_check as hc
import hue_read_a as alt
import numpy as np


def const(n, v):
    return np.full(n, v, dtype="<f8")


def anchors():
    return {k: (const(110592, i), const(9, 10 + i)) for i, k in enumerate("AB", 1)}


def synthetic(ref, c, i, broken=None):
    buf = {k: const(n, 1) for k, n in hc.WIDTHS.items()}
    buf["header"][:] = ord(c), i, 1.1 if c == "G" else 1.0
    buf["lut"][:] = ref["B" if c in "BY" else "A"][0]
    buf["matrix"][:] = ref["B" if c in "BX" else "A"][1]
    buf["bounds"][:] = 0, 1
    buf["stats"][:] = 10081, 8, 0.2, 0.3
    if c == "G":
        buf["y"][0] = 3
        buf["layers"][1] = 2
    if c == "P":
        for k in ("ixs", "xy", "to_d65", "gamut"):
            buf[k][0] = 2
    if c not in "AP":
        buf["map"][3:6] = [ord(c), 1, 3]
    if broken:
        broken(buf)
    return b"".join(a.tobytes() for a in buf.values())


class TestReopen(unittest.TestCase):
    def setUp(self):
        self.ref = anchors()
        self.reader = hc.Checker(self.ref)
        for k in hc.SINGLES:
            self.reader.accept(k, 0, synthetic(self.ref, k, 0))

    def test_layout(self):
        self.assertEqual(hc.WORDS, 178150)
        self.assertEqual(sum(map(len, hc.SERIES)), 28)
        for name in hc.SERIES[6:]:
            for i, k in enumerate(name):
                self.reader.accept(k, i, synthetic(self.ref, k, i))

    def test_invalid(self):
        good = synthetic(self.ref, "B", 1)
        for blob in (good[1:], good + b"!", synthetic(self.ref, "B", 0), synthetic(self.ref, "X", 1)):
            with self.assertRaises(ValueError):
                self.reader.accept("B", 1, blob)

    def test_mutations(self):
        for key in hc.WIDTHS:

            def bump(buf, k=key):
                buf[k][-1] += 2

            with self.subTest(k=key), self.assertRaises(ValueError):
                self.reader.accept("G", 3, synthetic(self.ref, "G", 3, bump))

    def test_nonfinite(self):
        def bad(buf):
            buf["gamut"][25] = np.nan

        with self.assertRaises(ValueError):
            self.reader.accept("P", 3, synthetic(self.ref, "P", 3, bad))

    def test_collapse(self):
        for k, key in (
            ("X", "matrix"),
            ("Y", "lut"),
            ("G", "y"),
            ("G", "layers"),
            ("P", "ixs"),
            ("P", "xy"),
            ("P", "to_d65"),
        ):
            checker = hc.Checker(self.ref)
            checker.accept("A", 0, synthetic(self.ref, "A", 0))

            def flatten(buf, b=key, cold=checker.cold):
                buf[b][:] = cold["A"][b]

            with self.subTest(c=k, key=key), self.assertRaises(ValueError):
                checker.accept(k, 0, synthetic(self.ref, k, 0, flatten))

    def test_numbers(self):
        a = const(6, 0)
        b = np.array([0, 0.25, 0.25, 1, -0.5, 0], dtype="<f8")
        self.assertEqual(hc.metrics(a, a), alt.compare(a.tobytes(), a.tobytes()))
        out = hc.metrics(a, b)
        self.assertEqual(out, alt.compare(a.tobytes(), b.tobytes()))
        self.assertEqual(out["first"], 1)
        self.assertEqual(out["peak_index"], 3)
        self.assertEqual((out["points"], out["elements"]), (3, 4))
        self.assertEqual(out["peak"], 1)
        self.assertEqual(out["p95"], 0.875)
        self.assertAlmostEqual(out["mean"], 1 / 3)

    def test_control_limits(self):
        with self.assertRaises(ValueError):
            self.reader.finish()

        def reversed_bounds(buf):
            buf["bounds"][:] = 1, 0

        with self.assertRaises(ValueError):
            hc.unpack(synthetic(self.ref, "A", 0, reversed_bounds), "A", 0)
