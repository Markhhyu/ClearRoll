"""Replay the frozen collection and reject splices, drift and false attributions."""
from copy import deepcopy
import unittest

import ladder as L
import results09c1 as results


class Evidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bundle = L.read(L.HERE/"dir09c1.json")

    def test_complete_capture(self):
        reports = results.check_bundle(self.bundle)
        self.assertEqual(list(reports), [k+"-1" for k in results.GROUPS])
        self.assertEqual(sum(r["accepted"] for r in reports.values()), 36)
        for label, delta in (("plain12-1", -137.3291015625), ("plain24-1", -274.658203125)):
            r = reports[label]
            self.assertTrue(r["deviceBenefit"])
            self.assertLessEqual(r["ratio"], 1.05)
            self.assertEqual([p["order"] for p in r["pairs"]], ["DC","CD"]*2)
            self.assertEqual([p["heapPeak"] for p in r["pairs"]], [delta]*4)
        d = reports["diagnostic12-1"]
        self.assertFalse(d["stable"])
        self.assertFalse(d["causal"])
        self.assertEqual(d["maximaNs"][1] - d["maximaNs"][0], 27441900)
        counters = results.diagnostic_summary(self.bundle["diagnostic12-1"]["data"])
        self.assertEqual(counters["observed"]["verify"], [None, None])
        self.assertEqual(counters["export"]["cycle"][0], 15)
        self.assertEqual(counters["worst"]["cycle"], 150.1369)

    def test_receipts_and_order(self):
        for field, value in ((0, 0), (1, 0), (2, 1), (2, False)):
            x = deepcopy(self.bundle)
            x["plain12-1"]["receipt"][field] = value
            with self.assertRaises(ValueError):
                results.check_bundle(x)
        for key in ("float12-1", "probe24-1", "diagnostic12-1"):
            x = dict(self.bundle)
            x[key[:-1]+"2"] = x.pop(key)
            with self.assertRaises(ValueError):
                results.check_bundle(x)
        x = dict(self.bundle)
        x["float12-2"] = x["float12-1"]
        with self.assertRaises(ValueError):
            results.check_bundle(x)

    def test_no_promotions_after_failure(self):
        for field, value in (("maximum", 3.00001e-5), ("outliers", 361), ("uncached", False)):
            x = deepcopy(self.bundle)
            x["float12-1"]["data"]["float"][field] = value
            with self.assertRaises(ValueError):
                results.check_bundle(x)
        x = deepcopy(self.bundle)
        rows = x["plain12-1"]["data"]["entries"]
        rows[1]["entry"]["sample"]["row"]["rpcMs"]["export_frame"] = 274
        with self.assertRaises(ValueError):
            results.check_bundle(x)

    def test_diagnostic_incomplete(self):
        for change in ("clock", "stamp", "order", "missing"):
            group = deepcopy(self.bundle["diagnostic12-1"]["data"])
            d = group["entries"][1]["detail"]
            if change == "clock":
                d["telemetry"][0][2] = True
            elif change == "stamp":
                d["telemetry"][0][1] = 0
            elif change == "order":
                d["verified"][0] = d["export"][1]
            else:
                d["telemetry"].pop()
            with self.assertRaises(ValueError):
                results.study.report(group, group["batch"], [])
