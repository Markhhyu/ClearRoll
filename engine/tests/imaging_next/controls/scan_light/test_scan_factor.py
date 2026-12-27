"""No engine tables. All spectra and RGB primaries in these tests are invented."""

import unittest

import numpy as np

if __package__:
    from . import scan_factor as sf
else:
    import scan_factor as sf


def materials():
    band = np.linspace(0.0, 1.0, 81)
    dyes = np.stack((band**2, 1 - band * 0.65, 0.9 - 0.3 * band**2), axis=1)
    dyes[~sf.VALID] = np.nan
    dyes[64] = [1.0, np.nan, 0.2]
    return {
        "base": 0.04 + 0.06 * band,
        "dyes": dyes,
        "D50": 1.3 - band * 0.7,
        "D65": 0.4 + 1.2 * band,
        "cmf": np.stack((1 - band * 0.5, 0.8 + band * 0.4, 0.15 + 0.8 * band**2), axis=1),
        "white": np.array([0.96, 1.0, 0.83]),
        "rgb": np.array([[1.7, -0.2, -0.3], [-0.1, 1.4, -0.2], [0.02, -0.11, 1.2]]),
        "cat": np.array([[0.9, 0.1, 0.0], [0.03, 0.94, 0.03], [0.0, 0.2, 0.8]]),
    }


class Factor(unittest.TestCase):
    def test_projected_grid_and_equal_brightness(self):
        d = sf.factor(materials())
        self.assertEqual(d["z"].shape, (698, 2, 2, 3))
        self.assertEqual(d["effects"].shape, (698, 6, 3))
        self.assertEqual(d["weak"].dtype, np.bool_)
        self.assertEqual(d["point"].dtype, np.int8)
        self.assertEqual(
            d["cmy"][[0, 1, 7, 49, -1]].tolist(),
            [[0.0] * 3, [0, 0, 0.0625], [0, 0.0625, 0], [0.0625, 0, 0], [2.5] * 3],
        )
        np.testing.assert_allclose(d["xyz"][:343, 0, 1], d["xyz"][343:686, 0, 1], atol=2e-12, rtol=0.0)
        for i in (0, 1):
            for j in (0, 1):
                np.testing.assert_allclose(
                    d["xyz"][:, i] @ d["matrix"][j].T, d["z"][:, i, j], atol=2e-12, rtol=0.0
                )
        np.testing.assert_allclose(d["xyz"][686:692] + 1e-10, d["xyz"][692:], atol=2e-12, rtol=0.0)
        r = sf.summarize(d)
        self.assertEqual(r["equal_dye"]["points"], 7)
        self.assertGreater(r["n_shape"], 0)
        self.assertTrue((d["wrong"] > sf.FLOOR).all())
        self.assertLessEqual(r["ideal_delta"], sf.TOL)

    def test_simple_interaction_and_opposed_channels(self):
        z = np.zeros((2, 2, 2, 3))
        z[0, 0, 1] = [-4, -2, 4]
        z[0, 1, 0] = [5, 1, -3]
        z[0, 1, 1] = [2, 1, 6]
        e, w, p = sf.terms(z)
        self.assertEqual(
            e[0].tolist(), [[5, 1, -3], [6, 3, 2], [-4, -2, 4], [-3, 0, 9], [1, 2, 5], [2, 1, 6]]
        )
        self.assertEqual(w[0].tolist(), [[True, False, False], [True, True, False]])
        self.assertEqual(p.tolist(), [[1, 0], [0, 0]])

    def test_nearly_balanced_not_claimed(self):
        z = np.zeros((2, 2, 2, 3))
        z[:, 1, 0] = 1.0
        z[:, 1, 1] = 1.0 - sf.TOL / 2
        z[1, 1, 1] = 0.04
        z[1, 0, 1] = -0.96
        _, w, p = sf.terms(z)
        self.assertFalse(w[0].any())
        self.assertTrue(w[1].all())
        self.assertEqual(p.tolist(), [[0, 0], [-1, -1]])

    def test_zero_illumination_change_detected(self):
        bad = materials()
        bad["D65"] = bad["D50"].copy()
        bad["white"] = sf.optics.white(bad["D50"], bad["cmf"])
        with self.assertRaisesRegex(ValueError, "insensitive"):
            sf.factor(bad)

    def test_identical_spectrum_at_matched_y(self):
        m = materials()
        m["dyes"][sf.VALID] = [0.2, 0.5, 0.35]
        m["base"][:] = 0.1
        d = sf.factor(m)
        self.assertTrue((d["separate"] <= sf.TOL).all())
        self.assertEqual(sf.summarize(d)["n_shape"], 0)

    def test_missing_band_mask_wrong_precision_and_nonfinite(self):
        m = materials()
        m["dyes"][64, 1] = 0.0
        with self.assertRaises(ValueError):
            sf.factor(m)
        for case in (
            np.zeros((1, 2, 2, 3), np.float32),
            np.zeros((1, 2, 3)),
            np.full((1, 2, 2, 3), np.inf),
        ):
            with self.assertRaises(ValueError):
                sf.terms(case)
