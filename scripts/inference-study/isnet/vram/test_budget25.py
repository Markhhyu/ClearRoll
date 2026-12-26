import unittest
from copy import deepcopy
from pathlib import Path

import budget24
import budget25 as b
import instant25
import ladder as L
import lifetime25
import results25


class Budget(unittest.TestCase):
    def test_history(self):
        row = L.read(L.HERE / "budget24.json")["calibration"]
        observed = b.envelope(row["samples"])
        self.assertEqual(max(b.errors(observed, budget24.predict([], 0)[1]).values()), 58 * b.M)
        floor, limits = b.predict([], 0)
        self.assertEqual(floor, 4776)
        self.assertLess(max(b.errors(observed, limits).values()), 0)
        for s in row["samples"]:
            delta = b.arm_errors(s, limits)
            self.assertEqual(len(delta), 9 if s["mode"] == "D" else 18)
            self.assertLess(max(delta.values()), 0)
        low = dict(limits, drop=observed["drop"] - 1)
        self.assertEqual(b.arm_errors(row["samples"][0], low)["drop"], 1)

    def test_boundaries(self):
        rows = [dict.fromkeys(budget24.KEYS, 1) for _ in range(4)]
        self.assertEqual([b.predict(rows[:i], i)[0] for i in range(5)],
                         [4776, 4978, 5188, 5290, 5709])
        for i in (0, 1, 2, 3, 4):
            self.assertEqual(results25.target_floor(rows[:i]), 5709)
        base = b.predict(rows, 4)[1]
        rows[2]["drop"] = 4096 * b.M
        higher, envelope = b.predict(rows, 4)
        self.assertGreater(higher, 5709)
        self.assertEqual(results25.target_floor(rows), higher)
        self.assertEqual(envelope, base)
        for key in budget24.KEYS:
            self.assertEqual(b.errors(dict(base, **{key: base[key]+1}), base)[key], 1)
        rows[1]["drop"] = True
        with self.assertRaises(ValueError):
            b.predict(rows, 4)

    def test_instant(self):
        data = L.read(L.HERE / "budget25.json")["idle"][0]
        levels = deepcopy(data["checks"])
        for row in levels["regular"]:
            row[1] = 5000
        for row in levels["interim"]:
            row[3] = 5000
        final = dict(data["instant"][0], smi=4744, nvml=5000)
        self.assertEqual(instant25.validate(levels, final, 4744, 4507), 256)
        for change in (dict(nvml=4743), dict(smiNs=0), dict(nvml=True)):
            with self.assertRaises(ValueError):
                instant25.validate(levels, dict(final, **change), 4744, 4507)
        levels["interim"][9][3] = 5001
        with self.assertRaises(ValueError):
            instant25.validate(levels, final, 4744, 4507)

    def test_overlay(self):
        root = Path(__file__).resolve().parents[4] / "engine/src"
        base, early, trim = [lifetime25.sources(root, arm) for arm in "BET"]
        keys = lifetime25.SOURCES
        self.assertEqual({k for k in base if base[k] != early[k]}, set(keys[:3]))
        self.assertEqual({k for k in base if base[k] != trim[k]}, set(keys[3:]))
        self.assertNotIn("finish_batch", lifetime25.TRIM)
        self.assertIn("b->persistent || b->refs != 0 || b->queued", lifetime25.TRIM)
        self.assertIn("b->queued = false;", base[keys[3]])

    def test_inflight(self):
        def edge(i, action, loan, q, refs=1, tick=0):
            return [i, 2, 0, action, 1, loan, refs, q, 10, tick, 0]
        rows = [edge(1, 1, 1, 0), edge(2, 3, 1, 1), edge(3, 4, 1, 1),
                edge(4, 2, 2, 1), edge(5, 5, 2, 1), edge(6, 6, 2, 0),
                edge(7, 4, 2, 0, tick=1)]
        self.assertEqual(lifetime25.physical_events(rows, 1, "E")["fences"], 1)
        for i, key, value in ((3, 8, 11), (5, 3, 7), (2, 6, 2), (6, 3, 2)):
            changed = deepcopy(rows)
            changed[i][key] = value
            with self.assertRaises(ValueError):
                lifetime25.physical_events(changed, 1, "E")

    def test_replay(self):
        data = L.read(L.HERE / "budget25.json")
        self.assertGreaterEqual(results25.replay(data)["tiers"], 1)
        data["groups"][0]["armErrors"][0]["peak"] += 1
        with self.assertRaises(ValueError):
            results25.replay(data)
    def test_final_ladder(self):
        import audit25
        data = L.read(L.HERE / "budget25.json")
        self.assertEqual(audit25.audit(data)["tiers"], 4)
        for obj, key, value in ((data, "groups", data["groups"][:3]),
                                (data["groups"][2], "gateSeconds", 900),
                                (data["screen"], "rawAccess", True),
                                (data["screen"], "hosts", 1),
                                (data["groups"][1], "index", 2)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                old, obj[key] = obj[key], value
                try:
                    audit25.audit(data)
                finally:
                    obj[key] = old
