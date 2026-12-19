import copy
import json
import unittest

import replay as r


def fixture():
    return dict(n=6, ep="dml", provider="DirectML", fallback=False, cached=False, created=300,
                runs=6, outer=2100, peakMiB=700, systemMiB=16000, cpuMs=200, meanMHz=None,
                offloadMax=None, local=512, shared=300, engine=40, ticks=None,
                samples=[[500, 170], [1000, 80]], state="uncertain", deviceMatch=True,
                reuse=5, release=1, working=[600] * 6, calls=[[5, 100, 1, 3, 110] for _ in range(6)])


class Replay(unittest.TestCase):
    def test_overlap(self):
        self.assertEqual(r.overlap_floor([(1, 3), (5, 7)], [(1, 3)], 4), 0)
        self.assertAlmostEqual(r.overlap_floor([(0, 5), (7, 15)], [(1, 5)], 8), 1.998)
        self.assertGreater(r.overlap_floor([(0, 5)], [(1, 2), (1.999, 4)], 0), 2.99)
        with self.assertRaises(ValueError):
            r.overlap_floor([(0, 5), (4, 6)], [(1, 2)], 1)

    def test_schedule(self):
        for real in (True, False):
            eps = r.plan(real)
            self.assertEqual(eps[1:9], "cpu dml dml cpu dml cpu cpu dml".split())
            self.assertEqual(len(eps), 10 if real else 18)
            for i in range(1, len(eps) - 1, 2):
                order = r.image_order(i, 4, real)
                self.assertEqual(order, r.image_order(i + 1, 4, real))
                self.assertEqual(order[0], "0" if i % 4 == 1 else "3" if real else "1")

    def test_evidence_limits(self):
        row = dict(fixture(), ticks=5000, local=4097, working=[600] * 5 + [665])
        self.assertEqual(len(r.limitations(row)), 3)
        self.assertFalse(r.regression(100, 125))
        self.assertTrue(r.regression(100, 126))
        self.assertTrue(r.regression(300, 351))

    def test_tail(self):
        self.assertEqual(r.stats(list(range(1, 39))), [38, 19.5, 37, 38])
        self.assertEqual(r.interval(([1, 1], [3, 3]), 650807), [2, 2])

    def test_rejections(self):
        r.validate(fixture(), "dml", 6)
        for key, value in dict(local=None, engine=0, fallback=True, cached=True, runs=5,
                               deviceMatch=False, offloadMax=40, provider="CPU", outer=940,
                               meanMHz=float("inf"), peakMiB=6145, state="normal", reuse=6,
                               samples=[[2, 10], [1, 20]], n=True, unknown="value").items():
            with self.subTest(key=key), self.assertRaises(ValueError):
                r.validate(dict(fixture(), **{key: value}), "dml", 6)
        short = fixture()
        short["calls"][-1][-1] = 101
        with self.assertRaises(ValueError):
            r.validate(short, "dml", 6)
        with self.assertRaises(ValueError):
            json.loads('{"ep":"cpu","ep":"dml"}', object_pairs_hook=r.unique)

    def test_pairs(self):
        rows = []
        for ep in r.plan(False):
            row = dict(fixture(), ep=ep)
            if ep == "cpu":
                row.update(provider="CPU", deviceMatch=False, outer=4200)
                row["calls"] = [[10, 200, 2, 6, 220] for _ in range(6)]
            rows.append(row)
        result = r.summary(rows, False)
        self.assertIn("missing-balanced-normal-state", result["limitations"])
        self.assertTrue(result["diagnosticOnly"])
        self.assertEqual(result["warm"]["order"], [-50, -50])
        self.assertEqual(result["outer"]["ms"], -2100)
        self.assertEqual(result["tail"]["primary"], [-50, -50])
        self.assertEqual(result["warm"]["states"], {"uncertain/uncertain": 8})
        arms = r.compact(rows, False)
        self.assertNotIn("calls", arms[0])
        self.assertTrue(r.published(arms, False, result)["diagnosticOnly"])
        edited = copy.deepcopy(result)
        edited["warm"]["primary"][0] += 1
        for bad in (edited, dict(result, diagnosticOnly=False), dict(result, limitations={})):
            with self.assertRaises(ValueError):
                r.published(arms, False, bad)
        for key, value in dict(deviceMatch=False, provider="CPU", reuse=4, cached=True,
                               runs=0, path="extra", warm=900, active=200, state="other").items():
            with self.subTest(key=key), self.assertRaises(ValueError):
                r.recompute([dict(arms[0], **{key: value}), *arms[1:]], False)
        broken = copy.deepcopy(rows)
        broken[1], broken[2] = broken[2], broken[1]
        with self.assertRaises(ValueError):
            r.summary(broken, False)
        with self.assertRaises(ValueError):
            r.summary(rows[:-1], False)


if __name__ == "__main__":
    unittest.main()
