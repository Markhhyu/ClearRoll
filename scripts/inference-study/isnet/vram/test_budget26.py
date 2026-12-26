import unittest

import budget26 as b
import ladder


class Pressure(unittest.TestCase):
    def test_geometry(self):
        for w, path in ((6480, "fir"), (6562, "fir"), (6563, "iir"), (6594, "iir")):
            for dims in ((w, 4374), (4374, w)):
                self.assertEqual(b.operator(*dims, [[path] * 3] * 2), path)
                self.assertEqual(b.operator(*dims, [["fir", "iir", path]] * 2), "mixed")
        with self.assertRaises(ValueError):
            b.operator(6562, 4374, [["iir"] * 3] * 2)

    def test_holdout(self):
        records = ladder.read(ladder.HERE / "budget25.json")["groups"]
        measured = b.base.replay(records)
        history = []
        for i, obs in enumerate(measured):
            # Historical control, no operator evidence assumed for these counters.
            estimate = b.forecast("D25-A", "default", None, i, history)
            self.assertFalse(estimate["calibrated"])
            self.assertEqual(estimate["floor"], records[i]["floor"])
            b.audit(estimate, obs)
            history.append(("D25-A", "default", None, obs))
        target = b.forecast("D25-A", "default", [["iir"] * 3] * 2, 4, history)
        self.assertFalse(target["calibrated"])
        self.assertGreaterEqual(target["floor"], 5709)
        high = dict(measured[2], drop=6000 * b.M)
        history[2] = (*history[2][:3], high)
        stress = b.forecast("D25-A", "default", [["iir"] * 3] * 2, 4, history)
        self.assertEqual(target["limits"], stress["limits"])
        self.assertGreater(stress["floor"], target["floor"])
        with self.assertRaises(ValueError):
            b.forecast("D26-A", "default", None, 4, history)
        with self.assertRaises(ValueError):
            b.forecast("D25-A", "sync", None, 4, history)

    def test_false_route(self):
        fir = [["fir"] * 3] * 2
        iir = [["iir"] * 3] * 2
        version = "D26-A", "default"
        previous = [(*version, fir, dict.fromkeys(b.base.old.KEYS, 1))] * 2
        self.assertTrue(b.forecast(*version, fir, 2, previous)["calibrated"])
        with self.assertRaises(ValueError):
            b.forecast(*version, iir, 2, previous)
        with self.assertRaises(ValueError):
            b.forecast(*version, fir, 2, [(*version, iir, h[-1]) for h in previous])

    def test_one_byte(self):
        estimate = b.forecast("D26-B", "default", [["fir"] * 3] * 2, 0, [])
        for key in estimate["limits"]:
            observed = estimate["limits"].copy()
            observed[key] += 1
            with self.assertRaisesRegex(ValueError, "underestimate"):
                b.audit(estimate, observed)

    def test_symmetry(self):
        rows = []
        for arm in "BETTEB":
            baseline = arm == "B"
            amount = 288000000 * (9 if baseline else 8)
            rows.append(dict(arm=arm, mode="sync", heap=amount, dedicated=amount,
                             capacity=amount, registered=amount, request=amount,
                             pre=5000, low=2000 if baseline else 2100,
                             exportUs=100 if baseline else 105,
                             totalUs=1000 if baseline else 950))
        for result in b.paired(rows).values():
            self.assertTrue(all(result[k] for k in ("capacity", "headroom", "speed", "export")))
        rows[4]["pre"] += 150
        self.assertEqual(b.paired(rows)["E"]["gains"][1]["drop"], -50)
        rows[4]["low"] = 1999
        self.assertFalse(b.paired(rows)["E"]["headroom"])
        rows[4]["dedicated"] += 1
        rows[4]["exportUs"] += 1
        rows[4]["totalUs"] += 1
        result = b.paired(rows)
        self.assertFalse(any(result["E"][k] for k in ("capacity", "speed", "export")))
        self.assertTrue(result["T"]["capacity"])
        with self.assertRaises(ValueError):
            b.paired(rows[:-1])


    def test_conditioned_history(self):
        measured = b.base.replay(ladder.read(ladder.HERE / "budget25.json")["groups"])
        rows = b.pressure("D25-A", measured)
        self.assertEqual([x["calibrated"] for x in rows], [False, False, True, False])
        self.assertEqual([x["holdout"] for x in rows], [False, False, True, True])
        self.assertEqual(rows[0]["sevenPlaneError"], 286951640)
        self.assertGreater(rows[2]["sevenPlaneError"], 0)
        self.assertLess(rows[3]["sevenPlaneError"], 0)
        self.assertEqual(len(rows[3]["candidateDelta"]), 18)
