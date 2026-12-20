"""Offline evidence contracts. Never compare current machine speeds in CI."""
from copy import deepcopy
from unittest import TestCase

from history import HERE, read
from replay import assess, replay, window
from track import guard


class Evidence(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = read(HERE / "study.json")
        cls.rows = cls.data["blocks"][0]["runs"]

    def test_history_and_coverage(self):
        stats = replay(self.data)
        old = [label for _, _, label, _ in stats["previous"]]
        self.assertEqual(old, ["abnormal", "uncertain", "abnormal",
                               "uncertain", "abnormal", "uncertain"] + ["normal"] * 6
                         + ["abnormal", "normal", "normal"] * 2)
        for block in stats["blocks"]:
            items = block["items"]
            self.assertEqual(len(items), 22)
            self.assertEqual(sum("active" in x for x in items), 3)
            self.assertEqual(sum(len(x.get("slices", [])) for x in items), 24)
            self.assertEqual(len(block["costs"]), 2)
            self.assertEqual(len(block["recovery"]), 3)

    def test_missing_and_independence(self):
        row = deepcopy(next(r for r in self.rows if r["probe"]))
        before = assess(row)["state"]
        for call in row["probe"]["calls"]:
            call[5] *= 10
        self.assertEqual(assess(row)["state"], before)
        for sample in row["signal"]:
            sample[1] = None
        self.assertEqual(assess(row)["state"], "uncertain")

    def test_time_base(self):
        row = deepcopy(self.rows[0])
        row["offsets"][0] = -1
        with self.assertRaises(AssertionError):
            window(row)
        for index, value in [(0, -1), (1, float("nan")), (1, 10**400), (5, -1), (6, 0)]:
            row = deepcopy(self.rows[0])
            row["signal"][0][index] = value
            with self.assertRaises(AssertionError):
                window(row)
        row = deepcopy(self.rows[0])
        row["buckets"][0][1][2] = 1
        with self.assertRaises(ValueError):
            assess(row)

    def test_stop(self):
        self.assertEqual(len(self.data["excluded"]["runs"]), 17)
        changed = deepcopy(self.data)
        changed["excluded"]["residual"][-10:] = [39.99] * 10
        with self.assertRaises(AssertionError):
            replay(changed)
        rows = [[0, 65, 25]] * 10
        guard(rows[:9], 1)
        for ac in (0, 255, None):
            with self.assertRaises(RuntimeError):
                guard([], ac)
        with self.assertRaises(RuntimeError):
            guard(rows, 1)
        with self.assertRaises(RuntimeError):
            guard([], 1, HERE / "track.py")
