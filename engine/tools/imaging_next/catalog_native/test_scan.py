"""Validate work and evidence independently of timing direction."""
from copy import deepcopy
import json
import unittest

from scan_study import DESIGN, replay, visits
from study import HERE


class ScanPairs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((HERE / "scan_pairs.json").read_text(encoding="utf-8"))

    def test_design(self):
        report = replay(self.data)
        self.assertEqual(report["primary"]["ms"]["walk"]["all"]["n"], 6)
        self.assertEqual(report["primary"]["diagnostics"]["A"]["walk"]["nVisit"], 800000)
        self.assertEqual(report["primary"]["diagnostics"]["B"]["walk"]["nVisit"], 100195)
        self.assertEqual(visits("cluster", "B", 0), 20501)
        self.assertEqual(visits("cluster", "B", 119), 20500)
        self.assertEqual(visits("sparse", "B", 1), 25050)
        self.assertEqual(report["sparse"]["bytes"]["deep"]["BA"]["delta"]["p50"], 0)
        for broken in (self.data[:-1], self.data[::-1], self.data[:1] + self.data):
            with self.assertRaises(ValueError):
                replay(broken)

    def test_reject_tampering(self):
        for field, value in [("wire", "f"*64), ("bytes", [1, 2, 4]), ("trace", "a"*64),
                             ("ms", [1, 2, float("inf")]), ("mode", "visit"), ("pages", 1)]:
            data = deepcopy(self.data)
            data[0]["arms"][1][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                replay(data)
        data = deepcopy(self.data)
        a, b = data[0]["arms"]
        b["meta"]["plan"][1] = a["meta"]["plan"][1]
        with self.assertRaisesRegex(ValueError, "plan"):
            replay(data)
        for field in ("image", "schema"):
            data = deepcopy(self.data)
            for arm in data[-1]["arms"]:
                arm["meta"][field] = "0"*64
            with self.assertRaisesRegex(ValueError, "changed"):
                replay(data)

    def test_diagnostics(self):
        for field, value in [("vmStep", 0), ("sort", 1), ("nVisit", None), ("nVisit", 2500),
                             ("fullscanStep", 1), ("autoindex", 1), ("stepNs", -1),
                             ("clientNs", True)]:
            data = deepcopy(self.data)
            data[len(DESIGN)]["arms"][1]["counters"][1][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                replay(data)
        data = deepcopy(self.data)
        data[-1]["arms"][1]["counters"].pop()
        with self.assertRaisesRegex(ValueError, "missing counters"):
            replay(data)


if __name__ == "__main__":
    unittest.main()
