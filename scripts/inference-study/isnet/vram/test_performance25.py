import unittest

import performance25 as p


class Performance(unittest.TestCase):
    def setup_plan(self, i):
        plan = p.batch_plan(i)
        normals = [(e["arm"], e["direction"], 10000 if e["arm"] in ("18", "20")
                    else 9500 if e["direction"] == "forward" else 9501)
                   for e in plan["schedule"] if e["phase"] == "normal"]
        repeats = [(a, [10, 10, 11]) for a in plan["repeat_sequence"]]
        return plan, normals, repeats

    def test_two_directions(self):
        for i in range(5):
            plan, normals, repeats = self.setup_plan(i)
            report = p.compare(plan, normals, repeats)
            self.assertFalse(report["release"])
            self.assertEqual(len(report["comparisons"]), 1 if i == 3 else 4)
            for result in report["comparisons"].values():
                self.assertEqual(result["meets"], [True, False])
            self.assertEqual(report["normalMs"]["host"]["median"], 9500.5)
            self.assertTrue(report["repeatsMs"]["host"][2]["warning"])
            with self.assertRaises(ValueError):
                p.compare(plan, normals[1:], repeats)
            with self.assertRaises(ValueError):
                p.compare(plan, normals, repeats[:-1])

    def test_drift(self):
        self.assertEqual(p.spread([1, 1, 1, 3, 3, 3])["upperMedian"], 3)
        self.assertFalse(p.spread([19, 20, 20])["warning"])
        with self.assertRaises(ValueError):
            p.spread([1, 2, float("nan")])
    def test_synthetic_complete_tiers(self):
        from test_verify25 import _record
        for i in range(5):
            with self.subTest(i=i):
                report = p.report(_record(i))
                self.assertEqual(len(report["comparisons"]), 1 if i == 3 else 4)
                self.assertFalse(report["release"])

    def test_actual_cpu_controls(self):
        import ladder as L
        import proof25
        proofs = L.read(L.HERE / "cpu25.json")
        self.assertEqual(proof25.replay(proofs), 54)
        proofs[0]["18"]["reset-x"]["x_sides"][0]["before"] -= 1
        with self.assertRaises(ValueError):
            proof25.replay(proofs)
