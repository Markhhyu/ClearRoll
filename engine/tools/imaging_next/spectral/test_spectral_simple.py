"""In-memory synthetic controls for the offline S2 comparison."""

import unittest
from math import exp

import numpy as np

if __package__:
    from .spectral_simple import fit, pair, sensor, templates
else:
    from spectral_simple import fit, pair, sensor, templates


class TestTemplates(unittest.TestCase):
    def test_patch_order_and_wavelengths(self):
        table = templates()
        self.assertEqual(table.shape, (24, 81))
        self.assertEqual(table.dtype, np.float64)
        self.assertTrue(np.all((table >= 0.01) & (table <= 0.98)))
        for row, value in enumerate((0.90, 0.59, 0.36, 0.19, 0.09, 0.032), start=18):
            np.testing.assert_array_equal(table[row], np.full(81, value))
        for row, nm, value in (
            (5, 515, 0.56),
            (6, 575, 0.33),
            (11, 550, 0.36),
            (13, 535, 0.39),
            (15, 520, 0.43),
        ):
            self.assertAlmostEqual(table[row, (nm - 380) // 5], value, places=14)
        self.assertAlmostEqual(
            table[0, 0], 0.05 + 0.09 / (1 + exp(180 / 38)) + 0.04 / (1 + exp(260 / 25)), places=14
        )
        self.assertAlmostEqual(table[14, -1], 0.04 + 0.58 / (1 + exp(-172 / 16)), places=14)

    def test_sensor_rgb_ratios_and_peak_convention(self):
        def raw(nm):
            def gaussian(center, width):
                return exp(-(((nm - center) / width) ** 2) / 2)

            red = gaussian(608, 34) + 0.08 * gaussian(450, 24)
            green = gaussian(533.8 if nm > 532 else 532, 38)
            blue = gaussian(458, 31) + 0.02 * gaussian(520, 22)
            gate = 1 / ((1 + exp((396 - nm) / 5.5)) * (1 + exp((nm - 682) / 9)))
            return gate * np.array(
                [red + 0.10 * green, green + 0.16 * red + 0.14 * blue, blue + 0.09 * green]
            )

        rgb = sensor()
        self.assertEqual(rgb.shape, (81, 3))
        self.assertEqual(rgb.dtype, np.float64)
        self.assertTrue(np.all(rgb >= 0))
        np.testing.assert_array_equal(rgb.max(axis=0), np.ones(3))
        for nm in (380, 395, 450, 530, 535, 610, 685, 780):
            np.testing.assert_allclose(
                rgb[(nm - 380) // 5] / rgb[34], raw(nm) / raw(550), rtol=2e-11, atol=0
            )


class TestFit(unittest.TestCase):
    def setUp(self):
        self.a = np.tile(np.eye(3), (8, 1)) * [0.50, 0.35, 0.90]
        self.target = np.array([[0.20, 0.50, 0.30], [0.50, 0.45, 0.05], [0.05, 0.25, 0.70]])
        self.b = self.a @ self.target.T

    def test_closed_form_ridge_and_direction(self):
        m = fit(self.a, self.b)
        self.assertEqual(m.shape, (3, 3))
        self.assertEqual(m.dtype, np.float64)
        power = 8 * np.square([0.50, 0.35, 0.90])
        expected = self.target * (power / (power + 1e-4))
        expected /= expected.sum(axis=1, keepdims=True)
        np.testing.assert_allclose(m, expected, atol=2e-14, rtol=0)
        np.testing.assert_allclose(m @ np.ones(3), np.ones(3), atol=2e-14, rtol=0)
        np.testing.assert_allclose(self.a @ m.T, self.b, atol=1e-4, rtol=0)
        self.assertGreater(np.max(np.abs(self.a @ m - self.b)), 0.1)

    def test_reject_invalid_training_arrays(self):
        for bad in (
            self.a.T,
            self.a.tolist(),
            self.a.astype(np.float32),
            self.a.astype(bool),
            np.ma.array(self.a, mask=False),
        ):
            self.assertRaises(ValueError, fit, bad, self.b)
            self.assertRaises(ValueError, fit, self.a, bad)
        for value in (-1e-15, 1.000000000000001, np.nan, np.inf, -np.inf):
            bad = self.a.copy()
            bad[2, 1] = value
            self.assertRaises(ValueError, fit, bad, self.b)
            self.assertRaises(ValueError, fit, self.a, bad)

    def test_reject_degenerate_before_and_after_ridge(self):
        self.assertRaises(ValueError, fit, np.ones_like(self.a), self.b)
        self.assertRaises(ValueError, fit, self.a, np.ones_like(self.b))
        self.assertRaises(ValueError, fit, self.a, 1e-11 * self.b)
        a = np.zeros_like(self.a)
        a[:3] = np.eye(3)
        b = np.zeros_like(self.b)
        b[:3] = 1.0
        b[3:6] = np.eye(3)
        # Both inputs span three dimensions, but the cross product has rank one.
        self.assertRaises(ValueError, fit, a, b)


class TestPair(unittest.TestCase):
    def setUp(self):
        x = np.linspace(0.1, 1.0, 81)
        self.light = 0.75 + x**3
        self.cmf = np.column_stack((np.ones(81), x, x**2))

    def test_fixed_projection_and_both_observers(self):
        light, cmf = self.light.copy(), self.cmf.copy()
        rows = pair(light, cmf)
        self.assertEqual(rows.shape, (2, 81))
        self.assertEqual(rows.dtype, np.float64)
        self.assertAlmostEqual(rows.min(), 0.1, places=14)
        self.assertAlmostEqual(rows.max(), 0.9, places=14)
        np.testing.assert_allclose(rows.sum(axis=0), 1.0, atol=2e-15, rtol=0)
        np.testing.assert_array_equal(light, self.light)
        np.testing.assert_array_equal(cmf, self.cmf)
        weights = 5 * light[:, None] * np.column_stack((sensor(), cmf))
        observations = rows @ weights
        np.testing.assert_allclose(observations[0], observations[1], atol=2e-12, rtol=0)
        # Independent least-squares residual for the preselected pulse.
        pulse = np.zeros(81)
        pulse[34] = 1.0
        residual = pulse - weights @ np.linalg.lstsq(weights, pulse, rcond=None)[0]
        np.testing.assert_allclose(
            rows[0], 0.5 + 0.4 * residual / np.max(np.abs(residual)), atol=2e-12, rtol=0
        )
        np.testing.assert_allclose(pair(2 * light, cmf), rows, atol=2e-12, rtol=0)

    def test_reject_invalid_light_and_cmf(self):
        for bad in (
            self.light[:, None],
            self.light.tolist(),
            self.light.astype(np.float32),
            self.light.astype(bool),
            np.ma.array(self.light, mask=False),
        ):
            self.assertRaises(ValueError, pair, bad, self.cmf)
        for value in (0.0, -1.0, np.nan, np.inf):
            bad = self.light.copy()
            bad[34] = value
            self.assertRaises(ValueError, pair, bad, self.cmf)
        for bad in (self.cmf.T, self.cmf.tolist(), self.cmf.astype(np.float32), self.cmf.astype(bool)):
            self.assertRaises(ValueError, pair, self.light, bad)
        for value in (-1.2705494208814505e-21, -1e-30, np.nan, np.inf):
            bad = self.cmf.copy()
            # Even the exact S1 value at the right index must fail on a synthetic table.
            bad[54, 2] = value
            self.assertRaises(ValueError, pair, self.light, bad)

    def test_reject_degenerate_constraints_and_vanishing_pulse(self):
        for bad in (np.zeros_like(self.cmf), np.ones_like(self.cmf), sensor()):
            self.assertRaises(ValueError, pair, self.light, bad)
        # Six independent columns, one already equal to the 550 nm basis vector.
        cmf = np.eye(81)[:, [0, 34, 80]]
        self.assertRaisesRegex(ValueError, "550 nm projection", pair, self.light, cmf)
