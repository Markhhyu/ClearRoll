"""Pure checks for the exposure-only comparison. All inputs are invented here."""

import copy
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import spectral_io as samples
import spectral_stats as stats
from spectral_inputs import BANDS, PROPHOTO, close
from spectral_model import attribution


def source():
    # Independent positive integrals with a known analytic white, not product data.
    cmf = np.array([2 + (BANDS - 380) / 400, 1 + 0 * BANDS, 2 - (BANDS - 380) / 400]).T
    sensitivity = np.column_stack((cmf[:, 0], 1.0 + (BANDS - 500) ** 2 / 10000, cmf[:, 2]))
    curves = np.vstack((np.ones(81), np.linspace(0, 1, 81), np.zeros(81), np.eye(81)[-1]))
    point = np.array([0.33, 0.33])
    pack = {
        "colour/cs/" + PROPHOTO + "/whitepoint": point,
        "colour/cat/CAT16": np.eye(3),
        "colour/cs/" + PROPHOTO + "/matrix_RGB_to_XYZ": np.eye(3),
    }
    return curves, np.linspace(1, 2, 81), cmf, sensitivity, pack


def positive():
    t = np.ones(stats.SHAPE)
    p = np.ones((6, *stats.SHAPE))
    p[0] *= 2**0.2
    p[4] *= 2**0.1
    return t, p


def fake_blob():
    # Artificial table satisfying the metadata, deliberately not the registered CSV.
    data = np.zeros((81, 6))
    data[:, 0] = BANDS
    data[28, 1:] = [2.10, 20.02, 34.22, 34.45, 48.70]
    data[27, 1:] = np.array([2534.73, 4929.55, 3329.71, 3591.43, 3885.13]) - data[28, 1:]
    return data


def blob(x):
    return ("\n".join(",".join(str(a) for a in v) for v in x) + "\n").encode()


class TestInputs(unittest.TestCase):
    def test_source_qualification(self):
        z = fake_blob()
        np.testing.assert_array_equal(samples.hp1_table(blob(z)), z[:, 1])
        for bad in (z[:, [0, 2, 1, 3, 4, 5]], z[::-1], z[:80], z[:, :5], z + 1):
            with self.assertRaises(ValueError):
                samples.hp1_table(blob(bad))
        with TemporaryDirectory() as tmp:
            p = Path(tmp).resolve() / "CIE_illum_HPs.csv"
            p.write_bytes(blob(z))
            with self.assertRaisesRegex(ValueError, "lamp identity"):
                samples.hp1(p)

    def test_input_math(self):
        r, e, c, s, pack = source()
        result = samples.predict_inputs(r, e, c, s, pack)
        samples.scalar_check(r, e, c, s, result)
        another = samples.predict_inputs(r, 4 * e, c, s, pack)
        for key in result:
            close(another[key], result[key], key)
        close(result["rgb"][0], np.ones(3), "unit RGB")
        close(result["target"][0], np.ones(3), "film")
        close(result["absolute"][2], np.zeros(6), "black")
        close(result["absolute"][3, :3], 5 * e[-1] * s[-1] / e.mean(), "end bin")
        for wrong in (e**2, e[::-1]):
            with self.assertRaises(ValueError):
                samples.scalar_check(r, wrong, c, s, result)
        for wrong in (s[:, ::-1], 2 * s):
            with self.assertRaises(ValueError):
                samples.scalar_check(r, e, c, wrong, result)
        for wrong in (r[:, :-1], r.astype(np.float32), -r, 2 * r):
            with self.assertRaises(ValueError):
                samples.predict_inputs(wrong, e, c, s, pack)
        for wrong in (np.full(81, np.nan), -e, np.zeros(81), e[:-1]):
            with self.assertRaises(ValueError):
                samples.illuminate(wrong)

    def test_domains(self):
        rgb = np.array([[0, 0, 0], [2, 0.18, 0.18], [-0.05, 0.18, 0.18], [0.1, 0.5, 0.5]])
        meta = attribution(rgb, np.eye(3))
        np.testing.assert_array_equal(meta["negative"], [0, 0, 1, 0])
        np.testing.assert_array_equal(meta["over_one"], [0, 1, 0, 0])
        np.testing.assert_array_equal(meta["nonpositive_sum"], [True, False, False, False])
        self.assertTrue(meta["edge"][0])


class TestDecision(unittest.TestCase):
    def test_joint_and_individual(self):
        t, p = positive()
        p[2:4] = -1.0
        p[5] = 0.0
        a = stats.compare(t, p, "full")
        self.assertEqual(a["blockers"], [])
        self.assertEqual(a["domain"]["all"]["primary"], 672)
        self.assertIsNone(a["own_valid"]["all"]["H0"])
        self.assertEqual(a["signs"]["L65"]["zero"], 672)
        p[1, 0, 0, 0] = -1
        p[0, 0, 0, 1] = 0.0
        p[4, 0, 0, 2] = -1
        row = stats.compare(t, p, "zero")
        self.assertEqual(row["domain"]["all"]["primary"], 669)
        self.assertEqual(row["domain"]["all"]["pair_n"]["H/N"], 670)
        self.assertEqual(row["new_invalid"], [["D55", "near_black", 0, "R"]])
        self.assertIn(["all", "new_invalid"], row["blockers"])
        self.assertEqual(row["stats"]["D55/near_black"]["N"]["n"], 9)
        self.assertEqual(row["own_valid"]["all"]["L"]["n"], 671)

    def test_empty_protection(self):
        t, p = positive()
        t[4, 4:8] = 0
        row = stats.compare(t, p, "full")
        self.assertIn(["rgb_led/neutral_gray", "empty"], row["blockers"])
        self.assertEqual(row["signs"]["target"]["zero"], 12)
        self.assertIsNone(row["stats"]["rgb_led/neutral_gray"]["H"])
        with self.assertRaises(ValueError):
            stats.check_improvement(
                {k: v for k, v in row["stats"].items() if not k.startswith("rgb_led")}, "full"
            )

    def test_nonfinite_and_missing(self):
        t, p = positive()
        with self.assertRaises(ValueError):
            stats.compare(t, p[:5], "full")
        p[-1, -1, -1, -1] = np.nan
        with self.assertRaises(ValueError):
            stats.compare(t, p, "full")
        with self.assertRaises(ValueError):
            stats.to_ev(t[:, ::-1], np.swapaxes(p, 0, 1))

    def test_thresholds(self):
        t, p = positive()
        known = stats.compare(t, p, "full")["stats"]
        for field in ("p95", "max"):
            cases = copy.deepcopy(known)
            cases["all"]["N"][field] = cases["all"]["L"][field] + 1.0e-13
            self.assertIn(["all", "L", field], stats.check_improvement(cases, "full"))
        for mode in ("zero", "flat"):
            cases = copy.deepcopy(known)
            cases["all"]["N"]["mae"] = cases["all"]["H"]["mae"] - 0.5e-6
            self.assertIn(["all", "H", "mae"], stats.check_improvement(cases, mode))
        cases = copy.deepcopy(known)
        cases["all"]["N"]["mae"] = cases["all"]["L"]["mae"] - 0.0099999
        cases["blue_violet"]["N"]["mae"] = cases["blue_violet"]["L"]["mae"] + 1.01e-6
        self.assertIn(["all", "L", "mae"], stats.check_improvement(cases, "full"))
        self.assertIn(["blue_violet", "L", "mae"], stats.check_improvement(cases, "full"))

    def test_nearest_rank_absolute_and_sign(self):
        delta = np.zeros(stats.SHAPE)
        selected = np.arange(delta.size).reshape(delta.shape) < 20
        delta.flat[:20] = -np.arange(20.0)
        res = stats.measures(delta, selected)
        self.assertEqual([res[x] for x in ("bias", "mae", "p95", "max")], [-9.5, 9.5, 18.0, 19.0])
        self.assertEqual(res["where"], ["D55", "neutral_gray", 2, "G"])
        self.assertEqual(stats.coordinate(671), ["HP1", "narrow_band", 3, "B"])

    def test_both_scales_and_endpoint_reversals(self):
        t, p = positive()
        truth = np.stack([t] * 3)
        models = np.stack([p] * 3)
        source_set = {"target": truth, "own": models.swapaxes(1, 2), "frozen": models.swapaxes(1, 2)}
        self.assertTrue(stats.evaluate(source_set)["retain"])
        variants = models.copy()
        variants[1, 1] = 2.0
        variants[2, 1] = p[0]
        variants[2, 4, 1, 1, 1] = 0
        out = stats.changes(truth, variants)
        self.assertEqual(out["H/N"][0], ["all", 671, 1, -1, 0])
        source_set["own"] = variants.swapaxes(1, 2)
        self.assertFalse(stats.evaluate(source_set)["retain"])
