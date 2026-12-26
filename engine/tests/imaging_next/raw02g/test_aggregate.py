"""Schema rejection and lossless native-domain CSV checks for sanitized records."""
import copy
import csv
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("raw02g_aggregate_tests", HERE / "aggregate.py")
ag = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ag)


def sample(name="S01"):
    return dict(sample=name, modes={"r": dict(width=10, height=10,
        metrics=dict(pixels=100, black=1, clip=2, p05=.1, p50=.3, p95=.8, iqr=.3, rg=0, bg=0),
        effective=None)}, stages=[dict(sample=name, mode="r", stage="paper", median_rgb=[1, 2, 3])])


class AggregateTests(unittest.TestCase):
    def test_csv_unknown_and_density_stay_blank(self):
        data = ag.tables([sample(), sample("S09"), sample("S07")])
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / "out"
            ag.write(out, data)
            with (out / "modes.csv").open(encoding="utf8", newline="") as fp:
                rows = list(csv.DictReader(fp))
            self.assertEqual(len(rows), 3)
            self.assertEqual(rows[0]["effective.camera.auto_exposure"], "")
            with (out / "stages.csv").open(encoding="utf8", newline="") as fp:
                self.assertEqual(next(csv.DictReader(fp))["median_y"], "")
            summary = json.loads((out / "summary.json").read_text())
            self.assertEqual(summary["seen_exploratory_count"], 3)
            self.assertEqual(summary["new_independent_samples"], 0)
            with self.assertRaises(ValueError):
                ag.write(out, data)

    def test_duplicate_json_mode_and_nonfinite(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "in.json"
            for text in ('{"modes":{"r":1,"r":2}}', '{"v":NaN}', '{"v":1e999}'):
                path.write_text(text)
                with self.assertRaises(ValueError):
                    ag.read(path)

    def test_duplicate_sample_stage_and_wrong_binding(self):
        with self.assertRaises(ValueError):
            ag.tables([sample(), sample()])
        one = sample()
        one["stages"].append(dict(one["stages"][0]))
        with self.assertRaises(ValueError):
            ag.tables([one])
        for key, value in (("sample", "S09"), ("mode", "missing")):
            one = sample()
            one["stages"][0][key] = value
            with self.assertRaises(ValueError):
                ag.tables([one])

    def test_metrics_geometry_count_and_finiteness(self):
        for key, value in (("pixels", 101), ("black", .5), ("clip", 101), ("p50", 2), ("rg", float("inf"))):
            one = sample()
            one["modes"]["r"]["metrics"][key] = value
            with self.assertRaises(ValueError):
                ag.tables([one])
        one = sample()
        one["stages"][0]["median_y"] = .2
        with self.assertRaises(ValueError):
            ag.tables([one])

    def test_config_partial_vs_false_and_invalid(self):
        one = sample()
        one["modes"]["r"]["effective"] = {"schema": 1, "camera.auto_exposure": False}
        got = ag.tables([one])["modes"][0]
        self.assertEqual(got["effective.camera.auto_exposure"], 0)
        self.assertIsNone(got["effective.enlarger.print_exposure"])
        one["modes"]["r"]["effective"]["camera.auto_exposure"] = .5
        with self.assertRaises(ValueError):
            ag.tables([one])

    def test_patch_domain_filter_identity_and_whitelist(self):
        one = sample("chart")
        one["private_path"] = "DO_NOT_EXPORT"
        stats = dict(samples=3, p50=[.1, .2, .3], y={"p50": .2})
        one["modes"]["r"]["patch_response"] = dict(schema=1, fixture="chart", width=10, height=10,
            stages={"source": dict(domain="linear_ProPhoto", patches={"gray_+0": stats})})
        got = ag.tables([one], {"source"})
        self.assertEqual(len(got["patches"]), 1)
        self.assertEqual(got["stages"], [])
        self.assertNotIn("DO_NOT_EXPORT", str(got))
        self.assertEqual(got["modes"][0]["set"], "synthetic")
        one["modes"]["r"]["patch_response"]["stages"]["source"]["domain"] = "paper_density"
        with self.assertRaises(ValueError):
            ag.tables([one])
        one = sample("not_allowed")
        with self.assertRaises(ValueError):
            ag.tables([one])


if __name__ == "__main__":
    unittest.main()
