"""Contract and pairing checks for the public counter replay."""

import json
import unittest

import replay


class Evidence(unittest.TestCase):
    def setUp(self):
        self.data = replay.load()
        self.group = self.data["embedded"]["groups"][0]

    def reject(self):
        with self.assertRaises(ValueError):
            replay.verify(self.data)

    def test_pair_by_photo_not_position(self):
        table = replay.verify(self.data)
        effects = []
        for group in self.data["embedded"]["groups"]:
            by_arm = {r["arm"]: r["render"] for r in group}
            effects.append(by_arm["B"] - by_arm["A"])
        self.assertEqual(table["embedded"]["render.B-A"], [round(x, 2) for x in sorted(effects)])

    def test_unknown_fields(self):
        self.group[0]["private"] = "redacted"
        self.reject()

    def test_order(self):
        self.group.reverse()
        self.reject()

    def test_missing_pair(self):
        self.data["embedded"]["groups"].pop()
        self.reject()

    def test_native_stop_must_remain(self):
        self.data["primary"]["state"] = "passed"
        self.reject()

    def test_no_idle_lifting(self):
        self.data["embeddedIdle"]["groups"][0][1]["idleSeconds"] = 60
        self.assertFalse(replay.verify(self.data)["embeddedIdle"]["lateEnough"])

    def test_bad_samples(self):
        for value in (float("nan"), False, -2, "missing", None):
            with self.subTest(value=value):
                self.group[0]["mask"] = value
                self.reject()

    def test_missing_window(self):
        self.group[0]["samples"] = 29
        self.reject()

    def test_inconsistent_peak(self):
        self.group[0]["peak"] = self.group[0]["mask"] - 1
        self.reject()

    def test_no_cross_arm_average(self):
        a, b, r = self.group
        for row in (b, r):
            row["peak"] = row["renderPeak"] = 6144
        b["render"] = a["render"] + 512
        self.assertFalse(replay.verify(self.data)["embedded"]["reversible"])
        b["render"] += 0.01
        r["render"] = a["render"] + 128.01
        self.assertFalse(replay.verify(self.data)["embedded"]["reversible"])

    def test_duplicate_fields(self):
        with self.assertRaises(ValueError):
            json.loads('{"arm":"A","arm":"R"}', object_pairs_hook=replay.unique)

    def test_cycles_require_all_rounds(self):
        self.data["loops"]["groups"][0][1]["rounds"].pop()
        self.reject()

    def test_budget_and_cleanup(self):
        self.group[0]["free"] = 1023
        self.reject()
        self.data = replay.load()
        self.data["embeddedIdle"]["clean"] = False
        self.reject()

    def test_released_drift(self):
        points = self.data["loops"]["groups"][0][1]["rounds"]
        points[-1][1] = points[0][1] + 65
        self.assertFalse(replay.verify(self.data)["loops"]["afterWithin64"])

    def test_malformed_cycle_pair(self):
        self.data["loops"]["groups"][0][0]["rounds"][1] = {"live": 1, "after": 2}
        self.reject()

    def test_reported_effects(self):
        table = replay.verify(self.data)
        self.assertTrue(table["embedded"]["reversible"])
        self.assertEqual(table["embedded"]["render.B-A"], [1080.76] * 3)
        self.assertEqual(table["embedded"]["peak.B-A"], [64.06, 64.94, 128.06])
        self.assertEqual(table["embeddedIdle"]["fall"], 1144.83)
        self.assertEqual(table["loops"]["drift"], [0, 0])


if __name__ == "__main__":
    unittest.main()
