"""Independent arithmetic and fault checks on invented in-memory spectra only."""

import json
import math
import unittest
from hashlib import sha256
from unittest.mock import patch

import numpy as np

import direct_integral as di


def inputs():
    i = np.arange(81, dtype=np.float64)
    d55 = 3.0 + i / 40
    cmf = np.column_stack((1 + i / 10, 2 + (i / 40) ** 2, 4 - i / 25))
    logs = np.column_stack((-4 + i / 40, -1 - i / 25, 0.1 - ((i - 43) / 45) ** 2))
    return np.arange(380, 781, 5), d55, cmf, logs


def analytical():
    greys = [0, 0.001, 0.0184, 0.184, 0.5, 1]
    for g in greys:
        yield [g] * 81
    for centre in range(81):
        yield [float(i == centre) for i in range(81)]
    yield [i / 80 for i in range(81)]
    yield [(80 - i) / 80 for i in range(81)]
    yield [(i + 1) % 2 for i in range(81)]
    yield [i % 2 for i in range(81)]


def scalar_radiance(r, light, basis):
    return [math.fsum(5.0 * r[i] * light[i] * basis[i, c] for i in range(81)) for c in range(3)]


def signed_fixture():
    # Only the registered scalar is reused. All other entries remain artificial.
    nm, e, cmf, logs = inputs()
    cmf[54, 2] = -1.2705494208814505e-21
    return nm, e, cmf, logs


def synthetic_seal(cmf):
    return patch.object(di, "CMF_1931_SHA256", sha256(np.asarray(cmf, dtype="<f8").tobytes()).hexdigest())


class TestIntegral(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = inputs()
        cls.result = di.calculate(*cls.data)

    def close(self, actual, expected):
        np.testing.assert_allclose(actual, expected, atol=2e-12, rtol=2e-12, equal_nan=False)

    def test_sequence_and_all_outputs(self):
        result = self.result
        self.assertEqual(json.loads(json.dumps(result, allow_nan=False)), result)
        self.assertEqual(result["count"], 91)
        self.assertEqual(result["valid_stops"], 270)
        self.assertEqual(result["wavelengths_nm"], list(range(380, 781, 5)))
        self.assertEqual(result["bin_width_nm"], 5)
        self.assertEqual(result["layer_order"], list("RGB"))
        self.assertEqual(result["cmf_order"], list("XYZ"))
        rows = result["rows"]
        self.assertEqual(len({row["name"] for row in rows}), 91)
        _, d55, cmf, logs = self.data
        light = [81.0 * v / math.fsum(d55) for v in d55]
        self.close(result["normalized_d55"], light)
        s = np.array([[math.pow(10, x) for x in row] for row in logs])
        white = scalar_radiance([1] * 81, light, s)
        xyz = scalar_radiance([1] * 81, light, cmf)
        self.close(result["white"]["response"], white)
        self.close(result["white"]["xyz_raw"], xyz)
        self.close(result["white"]["xy"], [xyz[0] / sum(xyz), xyz[1] / sum(xyz)])
        self.close(result["white"]["xyz"], np.array(xyz) / xyz[1])
        for i, (row, r) in enumerate(zip(rows, analytical(), strict=True)):
            with self.subTest(i=i):
                self.assertEqual(row["index"], i)
                self.close(row["reflectance"], r)
                absolute = scalar_radiance(r, light, s)
                color = scalar_radiance(r, light, cmf)
                rel = [absolute[c] / white[c] for c in range(3)]
                self.close(row["response"], absolute)
                self.close(row["relative"], rel)
                self.close(row["xyz_raw"], color)
                self.close(row["xyz"], np.array(color) / xyz[1])
                if i:
                    self.close(row["stops"], [math.log2(v / 0.184) for v in rel])
                else:
                    self.assertEqual(row["stops"], [None] * 3)
                    self.assertEqual(row["response"], [0] * 3)
        self.close(rows[3]["stops"], [0] * 3)
        self.close(rows[2]["stops"], [-math.log2(10)] * 3)

    def test_white_and_end_bins_have_full_width(self):
        nm = list(range(380, 781, 5))
        result = di.calculate(nm, [77] * 81, [[2, 1, 0.5]] * 81, [[-1, 0, 1]] * 81)
        self.close(result["white"]["response"], [40.5, 405, 4050])
        self.close(result["white"]["xyz_raw"], [810, 405, 202.5])
        self.close(result["white"]["xy"], [4 / 7, 2 / 7])
        for index in (6, 46, 86):
            self.close(result["rows"][index]["response"], [0.5, 5, 50])
            self.close(result["rows"][index]["xyz_raw"], [10, 5, 2.5])
        for index, width in ((87, 40.5), (88, 40.5), (89, 41), (90, 40)):
            self.close(result["rows"][index]["relative"], [width / 81] * 3)
        negative = result["negative_controls"]
        self.assertFalse(negative["passed"])
        self.assertEqual(set(negative["undetected"]), {"light_twice", "wrong_bin"})

    def test_same_layers_do_not_diagnose_a_layer_swap(self):
        nm, e, cmf, logs = self.data
        result = di.calculate(nm, e, cmf, np.repeat(logs[:, :1], 3, axis=1))
        self.assertEqual(result["negative_controls"]["undetected"], ["wrong_layer"])

    def test_scale_before_and_after_normalization(self):
        nm, light, cmf, logs = self.data
        # A non-power-of-two factor exercises normalization roundoff.
        rescaled = di.calculate(nm, 3.7 * light, cmf, logs)
        doubled = di._measure(
            np.array(list(analytical())), 2 * light / light.mean(), np.column_stack((10.0**logs, cmf))
        )
        for a, b in zip(self.result["rows"], rescaled["rows"], strict=True):
            for key in ("response", "relative", "xyz", "xyz_raw", "stops"):
                if key == "stops" and a["index"] == 0:
                    continue
                self.close(a[key], b[key])
                index = a["index"] - int(key == "stops")
                factor = 2 if key in ("response", "xyz_raw") else 1
                self.close(doubled[key][index], factor * np.array(a[key]))
        self.close(doubled["xy"], self.result["white"]["xy"])

    def test_report_denominators_and_controls(self):
        for key, group in self.result["checks"].items():
            for name, stat in group.items():
                n = 9 if key == "closures" else {"stops": 270, "xy": 2}.get(name, 273)
                self.assertEqual(stat["count"], n)
                self.assertEqual(stat["failed"], 0)
                self.assertLessEqual(stat["max_limit_ratio"], 1)
                self.assertIsNone(stat["first_failed"])
                self.assertLessEqual(stat["p95_absolute"], stat["max_absolute"])
        negative = self.result["negative_controls"]
        self.assertTrue(negative["passed"])
        self.assertEqual(negative["undetected"], [])
        self.assertTrue(all(negative["rejected"].values()))
        self.assertEqual(len(negative["rejected"]), 6)
        errors = negative["numerical"]
        self.assertEqual(len(errors), 8)
        for name, check in errors.items():
            with self.subTest(name=name):
                self.assertEqual(check["count"], 91 * 6)
                self.assertGreater(check["failed"], 0)
                self.assertGreater(check["max_limit_ratio"], 1)
                self.assertIsNotNone(check["first_failed"])
        # All three XYZ and all three layers in the 90 non-black entries.
        self.assertEqual(errors["width_missing"]["failed"], 540)
        self.assertEqual(errors["width_twice"]["failed"], 540)
        self.assertEqual(errors["wrong_layer"]["failed"], 270)
        # The synthetic window retains the constant white but changes isolated pulses.
        self.assertEqual(errors["white_preserving_taper"]["first_failed"][0], 6)

    def test_metrics_and_first_excess(self):
        expected = np.zeros(20)
        got = expected.copy()
        got[1] = -di.TOL
        got[2] = 2 * di.TOL
        got[18] = 4 * di.TOL
        check = di._compare(got, expected, enforce=False)
        self.assertEqual(check["first_failed"], [2])
        self.assertEqual(check["worst_index"], [18])
        self.assertEqual(check["failed"], 2)
        self.assertEqual(check["p95_absolute"], 2 * di.TOL)
        self.assertEqual(check["max_limit_ratio"], 4)
        with self.assertRaisesRegex(ValueError, "integral disagreement"):
            di._compare(got, expected)

    def test_faults_fail_the_independent_scalar_gate(self):
        original = di._integrate

        def faulty_integral(r, e, basis):
            return original(r, e, basis) * multiplier

        for multiplier in (5, 0.2):
            with (
                self.subTest(factor=multiplier),
                patch.object(di, "_integrate", faulty_integral),
                self.assertRaisesRegex(ValueError, "integral disagreement"),
            ):
                di.calculate(*self.data)
        names, valid = di._spectra()
        for i, j in ((6, 86), (87, 88), (89, 90), (3, 4)):
            changed = valid.copy()
            changed[[i, j]] = changed[[j, i]]
            with (
                self.subTest(i=i),
                patch.object(di, "_spectra", return_value=(names, changed)),
                self.assertRaisesRegex(ValueError, "integral disagreement"),
            ):
                di.calculate(*self.data)

    def test_invalid_spectra_and_nonfinite_inputs(self):
        for index, source in enumerate(self.data):
            for fault in ("axis", "nan", "inf", "mask", "bool", "string", "truncated"):
                with self.subTest(index=index, fault=fault):
                    if fault == "axis":
                        invalid = source.T if source.ndim == 2 else source[:, None]
                    elif fault == "mask":
                        invalid = np.ma.array(source.copy(), mask=False)
                        invalid.mask.flat[0] = True
                    elif fault == "string":
                        invalid = source.astype(str)
                    elif fault == "bool":
                        invalid = source.astype(bool)
                    elif fault == "truncated":
                        invalid = source[:-1]
                    else:
                        invalid = source.astype(float)
                        invalid.flat[-1] = float(fault)
                    values = list(self.data)
                    values[index] = invalid
                    with self.assertRaises(ValueError):
                        di.calculate(*values)
        for v in (-1e-15, 1.00001, np.inf, np.nan):
            r = di._spectra()[1]
            r[10, 20] = v
            with self.subTest(reflectance=v), self.assertRaises(ValueError):
                di._bins(r)

    def test_bad_grid_bad_units_and_white(self):
        nm, e, cmf, logs = self.data
        missing_y = cmf.copy()
        missing_y[:, 1] = 0
        for i, replacement in (
            (0, nm[::-1]),
            (0, nm + 1),
            (0, np.roll(nm, 5)),
            (0, nm / 1000),
            (1, np.zeros(81)),
            (1, [True] + e[1:].tolist()),
            (1, np.r_[e[:-1], 0]),
            (1, -e),
            (2, -cmf),
            (2, missing_y),
            (3, logs * 0 + 500),
            (3, logs * 0 - 500),
        ):
            values = list(self.data)
            values[i] = replacement
            with self.subTest(index=i), self.assertRaises(ValueError):
                di.calculate(*values)

    def test_observer_requires_opt_in_and_full_table(self):
        nm, e, cmf, logs = signed_fixture()
        self.assertEqual(
            di.CMF_1931_SHA256, "67353d5763477a0c39ea061f37b46c4c7bfc768f963aebd151ec0830f62903a1"
        )
        with self.assertRaisesRegex(ValueError, "unregistered"):
            di.calculate(nm, e, cmf, logs, sealed_observer=True)
        with self.assertRaises(TypeError):
            di.calculate(nm, e, cmf, logs, True)
        with synthetic_seal(cmf):
            with self.assertRaisesRegex(ValueError, "nonnegative CMF"):
                di.calculate(nm, e, cmf, logs)
            for flag in (False, 0, 1, "true", None):
                with self.subTest(flag=flag), self.assertRaises(ValueError):
                    di.calculate(nm, e, cmf, logs, sealed_observer=flag)
            for row, column in ((0, 0), (54, 2), (80, 1)):
                altered = cmf.copy()
                altered[row, column] = np.nextafter(altered[row, column], np.inf)
                with self.subTest(row=row), self.assertRaisesRegex(ValueError, "unregistered"):
                    di.calculate(nm, e, altered, logs, sealed_observer=True)

    def test_exact_location_value_and_count_even_with_matching_digest(self):
        nm, e, cmf, logs = signed_fixture()
        for case in ("clipped", "positive", "two", "wrong row", "wrong column", "ulp"):
            wrong = cmf.copy()
            if case == "clipped":
                wrong[54, 2] = 0
            elif case == "positive":
                wrong[54, 2] *= -1
            elif case == "two":
                wrong[53, 2] = wrong[54, 2]
            elif case == "wrong row":
                wrong[[53, 54]] = wrong[[54, 53]]
            elif case == "wrong column":
                wrong[:, [0, 2]] = wrong[:, [2, 0]]
            else:
                wrong[54, 2] = np.nextafter(wrong[54, 2], -np.inf)
            with (
                self.subTest(case=case),
                synthetic_seal(wrong),
                self.assertRaisesRegex(ValueError, "unregistered"),
            ):
                di.calculate(nm, e, wrong, logs, sealed_observer=True)

    def test_signed_650nm_pulse_and_positive_layers(self):
        nm, e, cmf, logs = signed_fixture()
        before = cmf.copy()
        for source in (cmf, np.asfortranarray(cmf), cmf.astype(">f8")):
            with synthetic_seal(cmf):
                result = di.calculate(nm, e, source, logs, sealed_observer=True)
            np.testing.assert_array_equal(source, before)
            rows = result["rows"]
            pulse = rows[60]
            self.assertEqual(pulse["name"], "pulse_650nm")
            expected = 5 * ((e[54] / e.mean()) * before[54, 2])
            self.assertEqual(pulse["xyz_raw"][2], expected)
            self.assertEqual(pulse["xyz"][2], expected / result["white"]["xyz_raw"][1])
            for field in ("xyz_raw", "xyz"):
                self.assertEqual(np.argwhere(np.array([r[field] for r in rows]) < 0).tolist(), [[60, 2]])
            self.assertTrue(all(v > 0 for row in rows[1:] for v in row["response"]))
            self.assertEqual(rows[0]["stops"], [None] * 3)
            self.assertEqual(result["valid_stops"], 270)
            self.assertTrue(result["negative_controls"]["passed"])
            self.assertEqual(result["atol"], 2e-12)
            self.assertEqual(result["rtol"], 2e-12)

    def test_faulty_pulse_cannot_hide_beneath_absolute_tolerance(self):
        nm, e, cmf, logs = signed_fixture()
        original = di._integrate

        def faulty(r, energy, basis):
            values = original(r, energy, basis)
            values[row, column] = replacement
            return values

        for row, column, replacement in (
            (60, 5, 0.0),
            (60, 5, -0.0),
            (60, 5, 1e-21),
            (60, 5, -1e-21),
            (59, 5, -1e-21),
            (60, 3, -1e-21),
            (60, 2, -1e-21),
            (60, 1, 0),
        ):
            with (
                self.subTest(index=(row, column), value=replacement),
                synthetic_seal(cmf),
                patch.object(di, "_integrate", faulty),
                self.assertRaises(ValueError),
            ):
                di.calculate(nm, e, cmf, logs, sealed_observer=True)

    def test_original_inputs_unchanged(self):
        for old, fresh in zip(self.data, inputs(), strict=True):
            np.testing.assert_array_equal(old, fresh)


if __name__ == "__main__":
    unittest.main()
