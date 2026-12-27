"""Known analytic cases for the historical simulator. No files from a capture."""

import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import reference_exposure as e
import reference_table as t


class Geometry(unittest.TestCase):
    def setUp(self):
        self.origin = np.array([0.5, 0.5])
        self.edges = np.array([[0, 0], [1, 0], [1, 1], [0, 1]], float)

    def test_grid(self):
        grid = t.grid(9)
        self.assertTrue((grid[0] == [1, 0]).all())
        np.testing.assert_equal(grid[8, 8], [0, 1])
        np.testing.assert_equal(grid[2, 7], [0.5, 0.4375])
        expected = np.indices((9, 9)) / 8
        np.testing.assert_allclose(t.square(grid)[1:], np.moveaxis(expected, 0, -1)[1:], atol=3e-16)
        np.testing.assert_equal(t.square(np.array([[2, 1], [-1, -2]])), [[1, 1], [1, 0]])

    def test_knee(self):
        points = np.array(
            [[0.5, 0.5], [0.5 - 1e-11, 0.5], [0.75, 0.5], [1, 0.5], [0, 0.5], [0.5, 1.0], [0.5, 0], [1, 1]]
        )
        mapped = t.mapped(points, self.origin, self.edges)
        q = 2 ** (-1 / 6) * 0.5
        want = points.copy()
        want[2] = [0.5 + 0.25 / (1 + 0.5**6) ** (1 / 6), 0.5]
        want[3:] = [[0.5 + q, 0.5], [0.5 - q, 0.5], [0.5, 0.5 + q], [0.5, 0.5 - q], [0.5 + q, 0.5 + q]]
        np.testing.assert_allclose(mapped, want, atol=3e-16, rtol=0)
        np.testing.assert_equal(mapped[:2], points[:2])
        # The last-to-first edge is essential for the leftward ray.
        with self.assertRaises(ValueError):
            t.mapped(
                np.array([[0, 0.6]]), self.origin, np.array([[0.75, 0], [1, 0], [1, 1], [0.75, 1]], float)
            )
        locus = t.band_locus(np.column_stack((np.arange(81), np.ones(81), 2 * np.ones(81))))
        self.assertEqual(locus.shape, (65, 2))
        self.assertAlmostEqual(locus[-1, 0], 64 / 67)

    def test_bilinear(self):
        x, y = np.indices((3, 3))
        data = np.stack((x, y, x + 3 * y + x * y), axis=-1)
        a = t.interpolate(data, np.array([[0, 0], [1.25, -1], [0.25, 0.625], [1, 1]]))
        np.testing.assert_equal(a, [[0, 0, 0], [2, 0, 2], [0.5, 1.25, 4.875], [2, 2, 12]])
        with self.assertRaises(ValueError):
            t.interpolate(data[:2], np.ones((1, 2)))

    def test_order(self):
        spectra = np.zeros((1, 2, 81), dtype="<f2")
        spectra[0, 0, [0, 1, 2]] = [1, 1, -1]
        spectra[0, 1, -1] = 0.25
        w = np.zeros((81, 3), float)
        w[:3] = [[1e17, 1, 2], [1, 4, 5], [1e17, 0, 3]]
        w[-1] = [0.125, 2, 4]
        np.testing.assert_equal(t.accumulate(spectra, w), [[[0, 5, 4], [0.03125, 0.5, 1]]])
        with self.assertRaises(ValueError):
            t.accumulate(spectra, w[:-1])
        w[20, 2] = np.nan
        with self.assertRaises(ValueError):
            t.accumulate(spectra, w)

    def test_upload_rounding(self):
        x = np.array([0.0, 1.0, 2.0, 3.0])
        y = x.copy()
        y[0] = -0.0
        self.assertEqual(t.compare(x, y, "zero")["upload_diff"], 1)
        y = x.copy()
        y[1] = np.nextafter(y[1], np.inf)
        self.assertEqual(t.compare(x, y, "last")["upload_diff"], 0)
        y[1] += 1e-8
        report = t.compare(x, y, "host")
        self.assertEqual((report["outside"], report["upload_diff"]), (1, 0))
        y[1] += 1e-5
        self.assertEqual(t.compare(x, y, "both")["upload_diff"], 1)
        with self.assertRaises(ValueError):
            t.compare(x, y.astype("<f4"), "precision")


class Exposure(unittest.TestCase):
    def test_edge_mirror(self):
        tab = np.zeros((192, 192, 3))
        tab[0, 0] = [1, 0, 0]
        tab[-1, -1] = [0, 1, 0]
        tab[0, -1] = [0, 0, 1]
        sample = e.sample(tab, np.array([[0, 0], [1, 1], [0, 1]], float))
        np.testing.assert_allclose(sample, np.eye(3) * (64 / 81), rtol=0, atol=2e-15)
        self.assertNotAlmostEqual(sample[0, 0], 289 / 324)
        ids, w = e.axis(np.array([0, 1]), 192)
        np.testing.assert_equal(ids, [[1, 0, 1, 2], [189, 190, 191, 190]])
        np.testing.assert_allclose(
            w, [[1 / 18, 16 / 18, 1 / 18, 0], [0, 1 / 18, 16 / 18, 1 / 18]], atol=1e-15
        )

    def test_normalization(self):
        vec = np.array([[0.0, 0.75], [1.0, 0.12], [0.5, 0.5]])
        x, y = (e.axis(v, 9) for v in vec.T)
        tab = np.full((9, 9, 3), 1.25)
        np.testing.assert_allclose(e.weighted(tab, (x[0], 2 * x[1]), y), 1.25, atol=1e-14, rtol=0)
        with self.assertRaises(ValueError):
            e.weighted(tab, (x[0], 0 * x[1]), y)
        with self.assertRaises(ValueError):
            e.axis(np.array([1.1]), 9)

    def test_brightness_and_threshold(self):
        rgb = np.array([[[0.0, 0.0, 0.0], [-1.0, 0.0, 0.0], [0.2, 0.4, 0.4], [0.4, 0.1, 0.0]]])
        ref = np.array([0.0, -1.0, 1.0, 0.5])
        actual = e.exposure(np.ones((9, 9, 3)), np.eye(3), rgb)
        np.testing.assert_allclose(actual[0, :, 0], ref, rtol=0, atol=1e-15)
        uv, _, _ = e.project(rgb, np.eye(3))
        np.testing.assert_allclose(uv[0, 2], [0.64, 0.5])
        self.assertEqual(tuple(uv[0, 0]), (1, 0))
        expected = np.zeros_like(rgb)
        expected[0, 1] = [-3e-5, 3e-5, np.nextafter(3e-5, 1)]
        r = e.stats(expected, np.zeros_like(rgb, dtype="<f4"), np.ones((1, 4), bool))
        self.assertEqual((r["outside"], r["count"], r["x_y_channel"]), (1, 12, [1, 0, 2]))
        self.assertEqual(r["p95"], r["max_abs"])
        with self.assertRaises(ValueError):
            e.stats(expected, rgb, np.zeros((1, 4), bool))

    def test_generator(self):
        c = np.indices((9, 9), dtype=float)
        tab = np.moveaxis(np.array([1 + c[0], 1 + 2 * c[1], 1 + c[0] * c[1]]), 0, -1)
        pixels = np.tile(np.array([1.2, -0.05, 0.2], "<f4"), (48, 64, 1))
        pixels[:8] = 0.18
        projected, controls = e.generated(tab, np.eye(3), pixels)
        self.assertTrue(all(r["affected"] for r in controls.values()))
        self.assertEqual(projected["raw"].tobytes(), projected["input"].tobytes())
        r = e.regions(pixels)
        self.assertEqual(
            [int(r[key].sum()) for key in ("ramp", "blue1", "blue2", "color", "negative", "high", "grey")],
            [512, 64, 64, 2048, 2560, 2560, 512],
        )


if __name__ == "__main__":
    unittest.main()
