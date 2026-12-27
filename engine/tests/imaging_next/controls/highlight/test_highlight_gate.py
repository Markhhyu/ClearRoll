"""Public falsification cases, separate from the sealed question set."""

import sys
import unittest
from dataclasses import replace
from fractions import Fraction
from itertools import product
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import highlight_gate as hg


def render(dx, dy, texture=False):
    short = np.full((96, 112, 3), 64, np.int32)
    long = short.copy()
    for x, y in ((12, 12), (99, 12), (12, 83), (99, 83), (40, 32), (72, 32), (40, 64), (72, 64)):
        for i, j in product((-1, 0, 1), repeat=2):
            impulse = 64 * (2 - abs(i)) * (2 - abs(j))
            short[y + j, x + i] += impulse
            # Evaluate the continuous triangular basis directly, independent
            # of the gate's inverse project and weighted reads.
            for v in range(y + j - 2, y + j + 3):
                for u in range(x + i - 2, x + i + 3):
                    a = max(4 - abs((u - x - i) * 4 - dx), 0)
                    b = max(4 - abs((v - y - j) * 4 - dy), 0)
                    long[v, u] += impulse * a * b // 8
    for x, y in ((25, 24), (86, 24), (25, 71), (86, 71)):
        short[y - 3 : y + 4, x - 3 : x + 4] = 192
        long[y - 3 : y + 4, x - 3 : x + 4] = 320

    def codes(u4, v4):
        return (832 + u4, 704 - v4, 448 + u4 - v4) if texture else (832, 704, 448)

    for y, x in product(range(40, 56), range(48, 64)):
        short[y, x] = codes(4 * (x - 55), 4 * (y - 48))
        src = codes(4 * (x - 55) - dx, 4 * (y - 48) - dy)
        long[y, x] = [min(1088, 2 * c - 64) for c in src]
    return (
        hg.Exposure(short.astype(np.uint16), Fraction(1, 200), hg.SCENE),
        hg.Exposure(long.astype(np.uint16), Fraction(1, 100), hg.SCENE),
        (dx, dy),
    )


def output(clip=False):
    y = np.array([[0.25] * 3] * 36 + [[1.5, 1.25, 0.75]] * 144)
    return hg.metric.Reading(hg.GRID, y.clip(max=1) if clip else y)


class Protocol(unittest.TestCase):
    def test_all_translations(self):
        for dx, dy in product(range(-8, 9), repeat=2):
            with self.subTest(dx=dx, dy=dy):
                s, t, d = render(dx, dy, True)
                a = hg.receive(s, t, d)
                self.assertEqual((a.shift, len(a.ref.indices)), (d, 144))
                for idx, (x, y) in enumerate(hg.BRIGHT):
                    u, v = 4 * (x - 55) - dx, 4 * (y - 48) - dy
                    self.assertEqual(
                        a.ref.values[idx], ((768 + u) / 512, (640 - v) / 512, (384 + u - v) / 512)
                    )

    def test_flat_control(self):
        for d in ((0, 0), (2, -1), (-8, 8), (7, 7)):
            s, t, d = render(*d)
            seal = hg.receive(s, t, d).lock
            self.assertEqual(
                hg.score(s, t, d, seal, output(), output(True)),
                {
                    "valid_pixels": 144,
                    "excluded_short": 0,
                    "artifact_only": 0,
                    "control": 0.0,
                    "trial": 3 / 14,
                },
            )
            swapped = hg.score(s, t, d, seal, output(True), output())
            self.assertEqual((swapped["control"], swapped["trial"]), (3 / 14, 0))

    def test_cutoff(self):
        for pos, clamp in product(range(3), (0, 64, 1088, 1500)):
            s, t, d = render(1, -2)
            s.pixels[48, 56, pos] = clamp
            t.pixels[48, 56] = 1088
            a = hg.receive(s, t, d)
            self.assertEqual((a.ref.rejected_short, a.ref.artifact_only), (4, 0))
            self.assertEqual(len(a.ref.indices), 140)
            v = hg.score(s, t, d, a.lock, output(), output(True))
            self.assertEqual((v["control"], v["trial"]), (0, 3 / 14))

    def test_empty_or_partial(self):
        s, t, d = render(0, 0)
        s.pixels[42:54, 49] = 64
        a = hg.receive(s, t, d)
        self.assertEqual(a.ref.rejected_short, 0)
        t.pixels[42, 50] = (64, 1088, 1088)
        b = hg.receive(s, t, d)
        self.assertEqual((len(b.ref.indices), b.ref.artifact_only), (143, 1))
        with self.assertRaises(ValueError):
            hg.score(s, t, d, a.lock, output(), output(True))
        t.pixels[42:54, 50:62] = 1088
        with self.assertRaises(ValueError):
            hg.receive(s, t, d)
        s.pixels[42:54, 50:62, 1] = 64
        with self.assertRaises(ValueError):
            hg.receive(s, t, d)

    def test_motion_and_colour(self):
        for k in (
            "reverse",
            "gray",
            "channel",
            "local",
            "profile",
            "ambiguous",
            "motion",
            "blur",
            "same",
            "noise",
            "fraction",
        ):
            s, t, d = render(1, 3)
            if k == "reverse":
                d = (-1, -3)
            elif k == "gray":
                s.pixels[24, 25, 1] += 1
            elif k == "channel":
                s = replace(s, pixels=s.pixels[:, :, ::-1])
            elif k == "local":
                t.pixels[50, 56, 2] += 4
            elif k == "profile":
                s = replace(s, settings=(*hg.SCENE[:6], "cctf", *hg.SCENE[7:]))
            elif k == "ambiguous":
                d = (True, 3)
            elif k == "motion":
                t.pixels[26:39, 34:47] = np.roll(t.pixels[26:39, 34:47], 1, axis=0)
            elif k == "blur":
                patch = s.pixels[11:14, 11:14, 0]
                patch[0, 0] += 1
                patch[2, 2] += 1
                patch[1, 1] -= 2
            elif k == "same":
                s = replace(s, shutter=t.shutter)
            elif k == "noise":
                t.pixels[71, 86, 0] -= 1
            elif k == "fraction":
                s.pixels[50, 56, 0] += 1
            with self.subTest(k=k), self.assertRaises(ValueError):
                hg.receive(s, t, d)
        s, t, d = render(1, 3)
        for pair in ((t, s), (s, s), (s, replace(t, settings=(*hg.SCENE[:7], True, 64, 1088)))):
            with self.assertRaises(ValueError):
                hg.receive(*pair, d)

    def test_integrity(self):
        from unittest.mock import patch

        import blind_reference as blind

        s, t, d = render(0, 0)
        t.pixels[32, 40, 0] -= 2
        t.pixels[32, 39, 0] += 1
        t.pixels[32, 41, 0] += 1
        self.assertEqual(hg.registration.estimate(s.pixels, t.pixels), d)
        with self.assertRaises(hg.Rejected):
            hg.receive(s, t, d)
        s, t, d = render(2, 0)
        s.pixels[24, 23:27, 0] = [191, 193, 191, 193]
        with self.assertRaises(hg.Rejected):
            hg.receive(s, t, d)
        s, t, d = render(0, 0)
        q = {"short": [s.pixels], "long": [t.pixels], "declared": [d], "direction": [1], "domain": [0]}
        with (
            patch.object(hg.registration, "sample", side_effect=ValueError("internal")),
            self.assertRaisesRegex(ValueError, "internal"),
        ):
            blind.case(q, 0)
        bogus = replace(hg.receive(s, t, d).ref, rejected_short=1)
        with (
            patch.object(hg.metric, "prepare", return_value=bogus),
            self.assertRaisesRegex(RuntimeError, "coverage"),
        ):
            blind.case(q, 0)
        self.assertEqual(blind.case(q, 0), [144, 0, 0])
        q["domain"][0] = 1
        self.assertIsNone(blind.case(q, 0))
        q["domain"][0] = 0
        q["direction"][0] = 6
        self.assertIsNone(blind.case(q, 0))
        q["direction"][0] = 1
        t.pixels[12, 12] = 64
        self.assertIsNone(blind.case(q, 0))

    def test_exact_joint_mask(self):
        s, t, d = render(1, -2)
        s.pixels[48, 56, 0] = 64
        t.pixels[48, 56] = 1088
        t.pixels[45, 54] = 1088
        r = hg.receive(s, t, d).ref
        excluded = {(x, y) for x, y in product((56, 57), (47, 48))}
        self.assertEqual(set(hg.BRIGHT) - {hg.COORDS[i] for i in r.indices}, excluded | {(54, 45)})
        self.assertEqual((r.rejected_short, r.artifact_only), (4, 1))

    def test_candidate_boundary(self):
        s, t, d = render(5, -3)
        a = hg.receive(s, t, d)
        swapped = replace(output(), grid=replace(hg.GRID, points=hg.COORDS[::-1]))
        wrong = replace(output(), grid=replace(hg.GRID, space="cctf"))
        for value in (
            swapped,
            wrong,
            replace(output(), values=np.zeros((144, 3))),
            replace(output(), values=np.full((180, 3), np.nan)),
        ):
            with self.assertRaises(ValueError):
                hg.score(s, t, d, a.lock, output(), value)
        with self.assertRaises(ValueError):
            hg.score(s, t, d, "0" * 64, output(), output())
        t.pixels[0, 0, 0] += 1
        with self.assertRaises(ValueError):
            hg.score(s, t, d, a.lock, output(), output())


if __name__ == "__main__":
    unittest.main()
