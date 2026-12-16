"""Synthetic CLI controls for paired, descriptive tail latency."""

from fractions import Fraction
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from test_paired_latency import SAMPLE_PLAN, SAMPLE_RUNS, make_plan, make_runs


TOOL = Path(__file__).with_name("paired_tail.py")


def fixture(pairs):
    plan = make_plan(batches=len(pairs), switches=len(pairs[0][0]))
    raw = json.dumps(plan).encode()
    return raw, make_runs(plan, pairs, raw)


class TailTests(unittest.TestCase):
    def cli(self, *paths, verdict="descriptive", tool=TOOL):
        result = subprocess.run([sys.executable, "-B", str(tool), *paths],
                                capture_output=True, encoding="utf-8", timeout=30)
        self.assertEqual(result.stderr, "")
        doc = json.loads(result.stdout)
        code = {"descriptive": 0, "supported": 0, "unconfirmed": 1, "hard_failure": 1, "invalid": 2}
        self.assertEqual((result.returncode, doc["verdict"]), (code[verdict], verdict), doc)
        self.assertIs(doc["product_eligible"], False)
        if verdict == "descriptive":
            self.assertEqual((doc["issues"], doc["draws"]), ([], 0))
            self.assertNotIn("ci95_pct", doc)
        elif verdict != "supported":
            self.assertTrue(doc["issues"])
            self.assertFalse(doc.get("pairs"))
            for key in ("overall", "by_order", "ba_minus_ab", "worst_order"):
                self.assertNotIn(key, doc)
        return doc

    def run_data(self, raw, data, **options):
        with tempfile.TemporaryDirectory() as tmp:
            plan, runs = Path(tmp) / "plan.json", Path(tmp) / "runs.json"
            plan.write_bytes(raw)
            runs.write_bytes(data if isinstance(data, bytes) else json.dumps(data).encode())
            return self.cli(plan, runs, **options)

    def test_shared_sample_and_out_of_order_rows(self):
        doc = self.cli(SAMPLE_PLAN, SAMPLE_RUNS)
        self.assertEqual(doc["p95_rank"], 3)
        self.assertEqual(doc["runs_sha256"], hashlib.sha256(SAMPLE_RUNS.read_bytes()).hexdigest())
        second = doc["pairs"][1]
        self.assertEqual((second["batch"], second["order"], second["baseline_run"],
                          second["candidate_run"]), (2, "BA", "r22", "r21"))
        self.assertEqual((second["baseline_p95_us"], second["candidate_p95_us"]), (90970, 85570))
        self.assertEqual(second["delta_ms"], -5.4)
        self.assertEqual(second["change_pct_exact"], str(Fraction(-540000, 90970)))
        self.assertEqual(doc["overall"]["delta_ms_exact"], "-193/20")
        self.assertAlmostEqual(doc["overall"]["change_pct"], -7.441715459475734)
        self.assertEqual(doc["worst_order"], {"change_pct": ["BA"], "delta_ms": ["BA"]})
        data = json.loads(SAMPLE_RUNS.read_bytes())
        data["runs"].reverse()
        shuffled = self.run_data(SAMPLE_PLAN.read_bytes(), data)
        self.assertNotEqual(doc.pop("runs_sha256"), shuffled.pop("runs_sha256"))
        self.assertEqual(doc, shuffled)

    def test_p50_gain_can_hide_a_tail_loss(self):
        # The maximum improves too. Only the within-arm nearest rank sees the regression.
        # At n=38, rounding 36.1 to 36 would turn the tail loss into a gain.
        for n, rank in ((20, 19), (21, 20), (38, 37)):
            with self.subTest(n=n):
                a = [9000, 2000] + [1000] * (n - 2)
                b = [2400, 3000] + [800] * (n - 2)
                raw, data = fixture([(a, b)] * 8)
                primary = self.run_data(raw, data, tool=TOOL.with_name("paired_latency.py"),
                                        verdict="supported")
                self.assertEqual(primary["estimate_pct"], -20)
                doc = self.run_data(raw, data)
                self.assertEqual(doc["p95_rank"], rank)
                for pair in doc["pairs"]:
                    self.assertEqual((pair["baseline_p95_us"], pair["candidate_p95_us"]), (2000, 2400))
                self.assertEqual((doc["overall"]["change_pct"], doc["overall"]["delta_ms"]), (20, 0.4))
                self.assertEqual(doc["worst_order"], {"change_pct": ["AB", "BA"], "delta_ms": ["AB", "BA"]})
                repeated = self.run_data(*fixture([(a * 2, b * 2)] * 8))
                for key in ("overall", "by_order", "worst_order"):
                    self.assertEqual(doc[key], repeated[key])
                self.assertEqual(repeated["overall"]["batches"], 8)

    def test_worst_by_unit_and_equal_batch_weights(self):
        pairs = []
        for ab, ba in zip((1100, 1200, 1400, 1500), (10000, 10500, 11000, 11500)):
            pairs.extend([([1000] * 3, [ab] * 3), ([10000] * 3, [ba] * 3)])
        doc = self.run_data(*fixture(pairs))
        for group, n, pct, ms in ((doc["by_order"]["AB"], 4, 30, 0.3),
                                  (doc["by_order"]["BA"], 4, 7.5, 0.75),
                                  (doc["overall"], 8, 12.5, 0.45)):
            self.assertEqual((group["batches"], group["change_pct"], group["delta_ms"]), (n, pct, ms))
        self.assertEqual(doc["worst_order"], {"change_pct": ["AB"], "delta_ms": ["BA"]})
        self.assertEqual(doc["ba_minus_ab"]["change_pp"], -22.5)
        self.assertEqual(doc["ba_minus_ab"]["delta_ms"], 0.45)

    def test_float_tie_is_not_an_exact_tie(self):
        n = 400_000_000_000
        pairs = [([a] * 2, [2 * a + 1] * 2) for a in (n, n - 1)] * 4
        doc = self.run_data(*fixture(pairs))
        ab, ba = doc["by_order"]["AB"], doc["by_order"]["BA"]
        self.assertEqual(ab["change_pct"], ba["change_pct"])
        self.assertLess(Fraction(ab["change_pct_exact"]), Fraction(ba["change_pct_exact"]))
        self.assertEqual(doc["worst_order"], {"change_pct": ["BA"], "delta_ms": ["AB"]})

    def test_exact_ties_and_odd_layer_sizes(self):
        # (0.1 + 0.2) / 2 and 0.15 differ in binary floating point.
        pairs = [([1000] * 2, [1000 + d] * 2) for d in (100, 150, 200, 150)] * 2
        doc = self.run_data(*fixture(pairs))
        self.assertEqual(doc["by_order"]["AB"]["delta_ms_exact"], "3/20")
        self.assertEqual(doc["worst_order"], {"change_pct": ["AB", "BA"], "delta_ms": ["AB", "BA"]})
        pairs.extend([([1000] * 2, [1200] * 2), ([1000] * 2, [1100] * 2)])
        odd = self.run_data(*fixture(pairs))
        self.assertEqual(odd["by_order"]["AB"]["batches"], 5)
        self.assertEqual(odd["by_order"]["AB"]["change_pct"], 20)
        self.assertEqual(odd["by_order"]["BA"]["change_pct"], 15)
        self.assertEqual(odd["worst_order"], {"change_pct": ["AB"], "delta_ms": ["AB"]})

    def test_no_partial_summary_and_failure_precedence(self):
        raw, data = fixture([([1000] * 3, [800] * 3)] * 8)
        runs = data["runs"]
        runs[3]["latency_us"] = [90, 100, 9000]  # P50 at the v1 floor despite the large P95.
        doc = self.run_data(raw, data, verdict="unconfirmed")
        self.assertEqual(doc["issues"], [{"batch": 2, "position": 2, "run": "b2_p2",
                                          "reason": "baseline_too_small"}])
        runs[3]["latency_us"] = [90, 101, 9000]
        self.run_data(raw, data)
        # Even-length baseline P50 is 100.5 us, just above the floor.
        self.run_data(*fixture([([9000, 100, 101, 90], [50] * 4)] * 8))
        runs.pop()
        runs[1]["status"] = "missing"
        runs[2]["latency_us"].pop()
        doc = self.run_data(raw, data, verdict="unconfirmed")
        self.assertEqual([i["reason"] for i in doc["issues"]], ["missing", "short_run", "missing_run"])
        for status in ("timeout", "wrong_frame", "device_lost", "error"):
            runs[4].update(status=status, latency_us=[])
            doc = self.run_data(raw, data, verdict="hard_failure")
            self.assertIn({"batch": 3, "position": 1, "run": "b3_p1", "reason": status}, doc["issues"])
        runs[-1]["latency_us"][0] = True
        self.run_data(raw, data, verdict="invalid")
        small = self.run_data(*fixture([([1000] * 2, [800] * 2)] * 6), verdict="unconfirmed")
        self.assertEqual(small["issues"], [{"reason": "too_few_batches"}])

    def test_contract_rejected_before_analysis(self):
        self.cli(verdict="invalid")
        self.cli(SAMPLE_PLAN, SAMPLE_RUNS, SAMPLE_RUNS, verdict="invalid")
        raw, data = fixture([([1000] * 2, [800] * 2)] * 8)
        self.run_data(raw + b"\n", data, verdict="invalid")
        self.run_data(raw, {**data, "endpoint": "preview"}, verdict="invalid")
        duplicate = json.dumps(data).replace('"runs":', '"runs": [], "runs":').encode()
        self.run_data(raw, duplicate, verdict="invalid")
        original = data["runs"][1]
        for edit in ({"position": 1}, {"run": "b1_p1"}, {"build": "base-build"},
                     {"scene": "other"}, {"latency_us": [1, 2, 3]}):
            with self.subTest(edit=edit):
                data["runs"][1] = {**original, **edit}
                self.run_data(raw, data, verdict="invalid")


if __name__ == "__main__":
    unittest.main()
