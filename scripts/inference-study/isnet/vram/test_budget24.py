import unittest
import budget24 as b


class BudgetTest(unittest.TestCase):
    def setUp(self):
        self.rows = [dict.fromkeys(b.KEYS, n * b.M) for n in (2750, 2980, 3100, 3200)]

    def test_old_floor_and_dynamic(self):
        self.assertEqual(b.predict([], 0)[0], 4605)
        self.assertGreaterEqual(b.predict(self.rows, 4)[0], 5630)
        self.rows[3]["drop"] = 3900 * b.M
        self.assertGreater(b.predict(self.rows, 4)[0], 5630)

    def test_holdout_cannot_refit(self):
        _, before = b.predict(self.rows, 4)
        self.rows[2]["filmReq"] += 700 * b.M
        self.assertEqual(before, b.predict(self.rows, 4)[1])

    def test_one_byte_even_below_global(self):
        _, limits = b.predict(self.rows[:2], 2)
        actual = dict(limits)
        self.assertEqual(max(b.errors(actual, limits).values()), 0)
        actual["filmReq"] += 1
        self.assertLess(max(actual[k] for k in b.ENGINE), limits["peak"])
        self.assertEqual(max(b.errors(actual, limits).values()), 1)

    def test_reject_incomplete(self):
        with self.assertRaises(ValueError):
            b.predict(self.rows, 3)
        for v in (True, -1, 0.25):
            self.rows[0]["drop"] = v
            with self.assertRaises(ValueError):
                b.predict(self.rows, 4)
        with self.assertRaises(ValueError):
            b.errors({}, self.rows[0])
