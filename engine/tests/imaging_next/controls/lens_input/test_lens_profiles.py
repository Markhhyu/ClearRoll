"""Use synthetic small coefficients. Do not require a catalog or any image for CI."""

import unittest

import numpy as np

if __package__:
    from . import lens_profiles as p
else:
    import lens_profiles as p

# Same polynomial in real arithmetic; independent scalar FP32 with the two knot orders.
LOW_FIRST = [34, 34.05085754394531, 0.008097239769995213, -0.008699886500835419, -0.0008931515039876103]
HIGH_FIRST = [34, 34.05085754394531, 0.008097238838672638, -0.008699880912899971, -0.0008931574993766844]


def table():
    sample = np.array(
        [
            [28, 0.02, -0.07, 0.06],
            [35, 0.007, -0.003, -0.006],
            [42, 0.005, 0.008, -0.009],
            [50, 0.009, -0.007, 0.015],
            [75, 0.008, 0.033, -0.028],
        ],
        dtype="<f4",
    )
    focal, a, b, c = sample.T
    return np.stack((focal, focal * (1 - a - b - c), a, b, c), axis=-1).astype("<f8")


def built():
    data = []
    for i, (w, h) in enumerate(p.DIMS):
        if i % 2 == 0:
            points = table()
            if i:
                points = points[1:2]
            control = p.calibrated(points, 34 if not i else 35).astype("<f8")
            data.extend([points.tobytes(), control.tobytes()])
        _, real, a, b, c = control
        den = 1 - a - b - c
        factor = real / 12
        ns = np.hypot(36, 24) / np.hypot(w, h) / real
        scale = np.float32(1.03)
        fields = np.array(
            [
                scale,
                np.float32(1) / scale,
                ns,
                ns * (w - 1) / 2,
                ns * (h - 1) / 2,
                real,
                np.float32(a * factor**3 / den**4),
                np.float32(b * factor**2 / den**3),
                np.float32(c * factor / den**2),
            ],
            "<f8",
        )
        indexes = np.array([w, h, 0, (h - 1) // 2, h - 1], "<u4")
        _, grids = p.maps(w, h, fields, indexes[2:])
        data.extend(
            [
                indexes.tobytes(),
                fields.tobytes(),
                np.tile(grids["accumulate"], (1, 1, 3)).astype("<f4").tobytes(),
            ]
        )
    return b"".join(data)


class ProfileTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = built()

    def test_float_order(self):
        a = table()
        v = p.calibrated(a, 34)
        np.testing.assert_array_equal(v, HIGH_FIRST)
        self.assertFalse(np.array_equal(v, LOW_FIRST))
        np.testing.assert_array_equal(p.calibrated(a[1:2], 35), a[1])
        with self.assertRaises(ValueError):
            p.calibrated(a[::-1], 34)

    def test_typed_positions(self):
        data, curves = p.decode(self.data)
        self.assertEqual([len(v) for v in curves], [6, 2])
        self.assertEqual(sum(data["c" + str(i)].size for i in range(4)), 469008)
        reports = p.evaluate(self.data)["rows"]
        self.assertEqual(sum(r["accumulate"]["n"] for r in reports), 78168)
        for report in reports:
            n = report["accumulate"]["valid"]
            self.assertGreater(n, 0)
            for arm in report.values():
                self.assertEqual(arm["valid"], n)
                self.assertGreaterEqual(arm["radial"], max(arm["peak"]))

    def test_reject_corruption(self):
        for offset in (0, 200 + 16, 240, 260, len(self.data) - 1):
            wrong = bytearray(self.data)
            wrong[offset] ^= 1
            with self.assertRaises(ValueError):
                p.decode(wrong)
        with self.assertRaises(ValueError):
            p.decode(self.data[:-1])

    def test_reject_replicated_wrong_point(self):
        wrong = bytearray(self.data)
        for i in (0, 8, 16):
            wrong[240 + 92 + i] ^= 1
        with self.assertRaisesRegex(ValueError, "native replay"):
            p.evaluate(wrong)
