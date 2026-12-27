"""External protocol checks using only synthetic observer data."""

import copy
import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import integral_binding as b


class Binding(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        i = np.arange(81, dtype=float) / 80
        cls.inputs = (
            1 + 0.5 * i,
            np.column_stack((0.5 + i, 1 - i / 2, 0.2 + i**3)),
            np.column_stack((i - 1, 0.1 - 0.3 * i, 0.5 * i * i - 1)),
        )
        cls.rep = b.calculate(b.BANDS, *cls.inputs)

    def test_binding(self):
        table = b.verify(self.rep, *self.inputs)
        self.assertEqual(table.shape, (81, 6))
        for key in ("count", "valid_stops", "bin_width_nm"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                b.verify({**self.rep, key: 0}, *self.inputs)

    def test_records(self):
        for i, k, v in (
            (87, "index", False),
            (0, "stops", [0.0] * 3),
            (3, "stops", [1.0, 2.0, 3.0]),
            (45, "reflectance", b.spectrum(64)),
            (5, "xyz_raw", [1.0] * 3),
            (8, "relative", [0.0] * 3),
        ):
            copy0 = copy.deepcopy(self.rep)
            copy0["rows"][i][k] = v
            with self.subTest(i=i), self.assertRaises(ValueError):
                b.verify(copy0, *self.inputs)
        swapped = copy.deepcopy(self.rep)
        swapped["rows"][50], swapped["rows"][51] = swapped["rows"][51], swapped["rows"][50]
        with self.assertRaises(ValueError):
            b.verify(swapped, *self.inputs)

    def test_observation_contract(self):
        for path, value in (
            ("checks", {}),
            ("checks.scalar.response.failed", 1),
            ("checks.scalar.stops.count", 273),
            ("checks.scalar.stops.worst_index", [90, 0]),
            ("checks.scalar.xy.max_absolute_index", [False]),
            ("checks.closures.xyz.max_limit_ratio", 1.0001),
            ("checks.d55_times_two.relative.first_failed", [0, 2]),
            ("checks.normalized_light_times_two.xyz.mean_absolute", float("nan")),
            ("negative_controls.numerical.width_missing.failed", True),
            ("negative_controls.numerical.wrong_layer.count", 545),
            ("negative_controls.numerical.wrong_bin.failed", 0),
            ("negative_controls.numerical.half_endpoints.first_failed", [0, 6]),
            ("negative_controls.rejected.cmf_axis", 1),
            ("atol", 1),
            ("rtol", 0),
            ("stop_check_first_row", 0),
            ("row_order", []),
            ("control_columns", list("RGBXZY")),
            ("closure_order", []),
            ("rows.6.name", "pulse_780nm"),
            ("rows.5.xyz.1", True),
            ("rows.0.response.0", -1e-13),
            ("rows.0.relative.1", 1e-15),
            ("rows.3.stops.2", False),
            ("normalized_d55.40", True),
            ("white.xyz.1", True),
            ("rows.5.xyz_raw.0", "8"),
        ):
            r = copy.deepcopy(self.rep)
            chain = path.split(".")
            m = r
            for k in chain[:-1]:
                m = m[int(k) if k.isdecimal() else k]
            last = chain[-1]
            m[int(last) if last.isdecimal() else last] = value
            with self.subTest(path=path), self.assertRaises(ValueError):
                b.verify(r, *self.inputs)
        for group in ("numerical", "rejected"):
            r = copy.deepcopy(self.rep)
            m = r["negative_controls"][group]
            m["other"] = m.pop(next(iter(m)))
            with self.assertRaises(ValueError):
                b.verify(r, *self.inputs)

    def test_forged_statistics(self):
        for key, v in (("first_failed", [0, 0]), ("failed", 546)):
            fake = copy.deepcopy(self.rep)
            fake["negative_controls"]["numerical"]["width_missing"][key] = v
            with self.subTest(key=key), self.assertRaises(ValueError):
                b.verify(fake, *self.inputs)
        fake = copy.deepcopy(self.rep)
        fake["checks"]["scalar"]["response"]["max_absolute"] = 0.5
        with self.assertRaises(ValueError):
            b.verify(fake, *self.inputs)

    def test_signed_result_contract(self):
        from unittest.mock import patch

        light, cmf, logs = self.inputs
        cmf = cmf.copy()
        cmf[54, 2] = -1.2705494208814505e-21
        with self.assertRaises(ValueError):
            b.verify(self.rep, light, cmf, logs, sealed_observer=True)
        with self.assertRaises(ValueError):
            b.verify(self.rep, light, cmf, logs)
        # Synthetic observer. Isolate only this test's artificial material pin.
        digest = b.hashlib.sha256(cmf.astype("<f8").tobytes()).hexdigest()
        import direct_integral

        with (
            patch.object(b, "OBSERVER_SHA", digest),
            patch.object(direct_integral, "CMF_1931_SHA256", digest),
        ):
            report = b.calculate(b.BANDS, light, cmf, logs, sealed_observer=True)
            b.verify(report, light, cmf, logs, sealed_observer=True)
            f = copy.deepcopy(report)
            f["normalized_d55"][54] += 1e-12
            drift = 5 * (f["normalized_d55"][54] * cmf[54, 2])
            f["rows"][60]["xyz_raw"][2] = drift
            f["rows"][60]["xyz"][2] = drift / f["white"]["xyz_raw"][1]
            with self.assertRaises(ValueError):
                b.verify(f, light, cmf, logs, sealed_observer=True)
            for key in ("xyz_raw", "xyz"):
                for replace in (0.0, 1e-21, -1e-22):
                    c = copy.deepcopy(report)
                    c["rows"][60][key][2] = replace
                    with self.assertRaises(ValueError):
                        b.verify(c, light, cmf, logs, sealed_observer=True)
            for pos in ((55, 2), (54, 2)):
                m = cmf.copy()
                m[pos] = 0
                with self.assertRaises(ValueError):
                    b.verify(report, light, m, logs, sealed_observer=True)

    def test_calibration(self):
        il, cmf, logs = self.inputs
        for data in ((il[::-1], cmf, logs), (il, cmf[:, ::-1], logs), (il, cmf, logs[:, ::-1])):
            with self.assertRaises(ValueError):
                b.verify(self.rep, *data)
        for key, value in (
            ("passed", False),
            ("rejected", {}),
            ("numerical", {}),
            ("undetected", ["grid"]),
        ):
            ctrl = {**self.rep["negative_controls"], key: value}
            with self.assertRaises(ValueError):
                b.verify({**self.rep, "negative_controls": ctrl}, *self.inputs)


if __name__ == "__main__":
    unittest.main()
