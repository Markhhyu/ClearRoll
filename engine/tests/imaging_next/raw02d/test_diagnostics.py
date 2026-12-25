import unittest

import numpy as np

import diagnostics as d
import slots
from reference import APPS, BATCHES, IDS


class Tests(unittest.TestCase):
    def test_metrics(self):
        self.assertEqual(d.hue_gap(359, 1), 2)
        self.assertIsNone(d.hue_gap(90, None))
        a = np.full((512, 512, 3), (30000, 27000, 24000), dtype=np.uint16)
        a[0, :4] = 0
        candidate = a.copy()
        candidate[0, 2:4] = 400
        candidate[0, 4:105] = 0
        candidate[0, 105, 1] = 65535
        boxes = {k: (0, 0, 512, 1) for k in ("warm", "dark", "light", "detail", "contrast")}
        base = d.measure(a, a, a, boxes)
        row = d.measure(candidate, a, a, boxes)
        self.assertEqual([row[k] for k in ("b0", "kept", "lifted", "new", "clip_new")],
                         [4, 2, 2, 101, 1])
        self.assertEqual(row["clip_rgb"], [0, 1, 0])
        self.assertEqual(row["warm"]["bottom_new"], 101)
        self.assertEqual(d.flags(base, base), [])
        self.assertTrue({"anchor", "lift", "warm_endpoints"} <= set(d.flags(row, base, True)))
        slots.safe_numbers(row)

    def test_disclosure(self):
        for item in ({"rank": 1}, {"foo": ["bad.tiff"]}, {"winner": False},
                     {"overall_score": None}, {"a"*64: 1}, {"unc": "//local"},
                     {"ok": float("inf")}, {"field": "a"*64}):
            with self.assertRaises(ValueError):
                slots.safe_numbers(item)

    def test_completeness(self):
        data = {b: {k: {a: {"status": "missing"} for a in APPS}
                    for k in IDS} for b in BATCHES}
        data["Default"]["S01"]["DxO"]["status"] = "decoded"
        result = slots.inventory(data)
        self.assertEqual(result["Default"]["S01"]["DxO"], "DEFERRED_EXTERNAL")
        result["Default"]["S01"]["rank"] = 0
        with self.assertRaises(ValueError):
            slots.validate(result)
        del data["Neutral"]["S12"]
        with self.assertRaises(ValueError):
            slots.inventory(data)


if __name__ == "__main__":
    unittest.main()
