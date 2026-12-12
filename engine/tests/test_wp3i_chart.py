"""CPU checks for chart sampling and gates. Never count these as physical camera tests."""
from pathlib import Path
import tempfile
import unittest

import wp3i_chart as chart
import wp3i_verify as verify


class ChartTests(unittest.TestCase):
    def setUp(self):
        self.plan = {"light": "warm", "reference": "test chart",
                     "lab_d50": [[50, 0, 0]] * 24,
                     "centers": [[6 + 12*x, 6 + 12*y] for y in range(4) for x in range(6)]}

    def test_bad_plan(self):
        chart.validate(self.plan)
        for overrides in ({"light": "unknown"}, {"reference": " "}, {"centers": [[4, 4]] * 24},
                          {"lab_d50": [[float("nan"), 0, 0]] * 24}, {"centers": self.plan["centers"][:-1]}):
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                chart.validate({**self.plan, **overrides})

    def test_toe_and_patch_order(self):
        self.assertAlmostEqual(chart.linear(500), 500 / 65535 / 16)
        self.assertAlmostEqual(chart.linear(32768), (32768 / 65535) ** 1.8)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "patches.tiff"
            verify.write_chart_tiff(path)
            size, results = chart.patches(path, self.plan["centers"])
            self.assertEqual(size, [72, 48])
            self.assertEqual(len(results), 24)
            for rgb, patch in zip(verify.chart_prophoto_d50(), results):
                # The test chart stores linear numbers. Treat the codes as encoded
                # here to check addressing, without using the sampling code as oracle.
                expected = verify.to_lab_prophoto([v / 16 if v < 1 / 32 else v ** 1.8 for v in rgb])
                for a, b in zip(expected, patch["lab"]):
                    self.assertAlmostEqual(a, b, delta=0.02)
            with self.assertRaises(ValueError):
                chart.patches(path, [[68, 4]])
            path.write_bytes(path.read_bytes()[:-1])
            with self.assertRaises(ValueError):
                chart.patches(path, [[6, 6]])

    def test_reference_and_percentiles(self):
        patch = {"lab": [50, 2.6772, -79.7751]}
        metrics = chart.scores([patch] * 24, [[50, 0, -82.7485]] * 24)
        for metric in ("median", "p95"):
            self.assertAlmostEqual(metrics[metric], 2.0425, places=4)
        samples = [{"lab": [50+i, 0, 0]} for i in range(24)]
        metrics = chart.scores(samples, self.plan["lab_d50"])
        errors = [s["delta_e00"] for s in metrics["patches"]]
        self.assertAlmostEqual(metrics["median"], (errors[11] + errors[12]) / 2)
        self.assertAlmostEqual(metrics["p95"], errors[21] * 0.15 + errors[22] * 0.85)

    def test_no_false_pass(self):
        pair = {"decoder": {"size": [72, 48], "median": 0, "p95": 4.5},
                "dng-dual": {"size": [72, 48], "median": 1, "p95": 4.5}}
        result = chart.compare(self.plan, pair)
        self.assertFalse(result["both_lower"])
        self.assertIsNone(result["reduction_percent"]["median"])
        self.assertTrue(result["within_estimated_limits"])
        pair["decoder"].update(median=2, p95=6)
        result = chart.compare({**self.plan, "light": "daylight"}, pair)
        self.assertTrue(result["both_lower"])
        self.assertFalse(result["within_estimated_limits"])
        pair["decoder"]["size"] = [48, 72]
        with self.assertRaises(ValueError):
            chart.compare(self.plan, pair)


if __name__ == "__main__":
    unittest.main()
