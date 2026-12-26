"""Independent of the first-order support solver. Public inputs only."""
from itertools import combinations
import unittest

import numpy as np

import raw02j_review as review
import raw02j_witness as witness
from raw02j_review import PROPOSED, color


class Calibration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.e = review.sources()
        cls.k, cls.vol = cls.e["constants"], cls.e["old"]
        cls.H, cls.I = [review.failures(cls.e, key) for key in ("old", "new")]

    def test_masks_and_endpoints(self):
        self.assertEqual(review.endpoints([5., 5., 5.]), {(5, 5, 5): 1.})
        self.assertEqual(review.endpoints([0, .25, 0]), {(0, 0, 0): .75, (0, 1, 0): .25})
        self.assertEqual(review.mask((8, 8, 7), PROPOSED), "01000000")
        self.assertEqual([row["I_weight"] for row in review.segments(self.e)],
                         [.097991943359375, 0, 0, 0])
        for q in ((-1., 0., 0.), (1., 64., 2.)):
            with self.assertRaises(ValueError):
                review.endpoints(q)

    def test_exact_cover_against_enumeration(self):
        points = [(i, i, i) for i in range(5)]
        families = [{points[i] for i in comb} for comb in combinations(range(5), 2)]
        for n in range(1, len(families)+1):
            edges = families[:n]
            answer = review.cover(edges + [set(points), edges[0]], 12)
            oracle = min(r for r in range(6) for s in combinations(points, r)
                         if all(e.intersection(s) for e in edges))
            self.assertEqual(len(answer), oracle)
        self.assertIsNone(review.cover(families, 2))

    def test_counterexample_retention(self):
        n, a, cells, before, _ = self.H
        _, b, _, after, _ = self.I
        self.assertEqual((len(a), len(b)), (2747, 728))
        self.assertEqual(sum(x for k, x in n.items() if k.startswith("offset")), 2183)
        for rows, count in ((a, 10), (a+b, 11)):
            s = review.structural(rows)
            self.assertEqual((s["min_radius"], s["min_size"]), (8, count))
            self.assertEqual(len(s["at_min_radius"]), count)
        summaries, pair = review.ledger(self.e, PROPOSED, cells, before, after)
        self.assertEqual(len(pair), 181)
        self.assertEqual(sum(row["introduced"] for row in summaries), 89)
        self.assertEqual(sum(row["persistent"] for row in summaries), 247)
        self.assertEqual(sum(row["J_active"] for row in summaries), 57)

    def test_closure(self):
        all_faces = review.links(PROPOSED)
        self.assertEqual(len(all_faces), 101)
        self.assertEqual(sum(len(x["shared"].split()) for x in all_faces), 402)
        self.assertEqual(sum(len(x["exterior"].split()) for x in all_faces), 175)
        self.assertEqual(sum(x["walls"] for x in all_faces), 29)
        for v in ([], [[13, 0, 0]], [[1.2, 2, 3]], [[-1, 1, 2]]):
            with self.assertRaises(ValueError):
                color.neighbors(v)
        with self.assertRaises(ValueError):
            color.coverage([[0, 0, 0]], PROPOSED, self.vol, self.k)

    def test_color_existence_control(self):
        cells = color.neighbors(PROPOSED)
        bound = color.enclose(cells, self.vol, self.k, limit=2.4)
        self.assertTrue(bound["enclosed"])
        self.assertLess(bound["upper"], 2.4)
        self.assertFalse(color.enclose(cells, self.vol, self.k, limit=2.4, depth=0)["enclosed"])
        # A corner on the far side can evade a regular grid. Merely having
        # this corner in the closure does not give it positive weight.
        opt = [(8, 10, 10)]
        other = color.neighbors(opt)
        self.assertEqual(color.coverage(other, opt, self.vol, self.k)["c3"], 0)
        self.assertFalse(color.enclose(other, self.vol, self.k)["enclosed"])
        q = np.array([[7+1/32, 11-1/32, 11-1/32]], "f")
        xyz = color.scan(color.sample(q, color.original.UNITS, self.vol)["paper"], self.k)
        self.assertGreater(float(np.linalg.norm(color.prior.lab(xyz)[0, 1:])), 3)
        self.assertGreater(review.endpoints(q[0])[opt[0]], 0)

    def test_chromaticity_strata_are_not_a_pass_on_zero(self):
        frozen = color.tiers(self.e, PROPOSED)
        self.assertEqual(frozen["vertices"]["c15"]["n"], 1)
        self.assertEqual(frozen["interiors"]["c15"]["n"], 361)
        self.assertEqual(frozen["interiors"]["c3"]["status"], "N/A")
        panel = color.panel(self.vol, self.k, PROPOSED)
        self.assertEqual((panel["high"]["pool"], panel["high"]["active"]), (580, 0))
        self.assertEqual(panel["moderate"]["active"], 1)
        red = np.array([[.014, .01, .007]])
        neutral = color.WHITE[None, :]*.01
        self.assertEqual(color.strata(red, neutral)["c3"]["ratio_fails"], 1)

    def test_joint_conflict_not_visible_in_individual_checks(self):
        old = witness.single(self.k, self.vol, self.H[1], review.PEAK_ONLY)
        self.assertEqual([x["index"] for x in old], [30, 31, 32, 40, 41, 42])
        self.assertFalse(witness.single(self.k, self.vol, self.H[1], PROPOSED))
        cert = witness.pair(self.k, self.vol, PROPOSED)
        self.assertTrue(cert["conflict"])
        self.assertLess(cert["conditional_upper"], -8e-6)
        self.assertFalse(witness.pair(self.k, self.vol, PROPOSED, parts=1)["conflict"])
        for v in (PROPOSED+[(9, 8, 7)], [], [(8, 8, 7)]):
            with self.assertRaises(ValueError):
                witness.pair(self.k, self.vol, v)

    def test_reject_wrong_scanner_or_invalid_cells(self):
        bad = self.k["scan_ixs"].copy()
        bad[1] = -1
        with self.assertRaises(ValueError):
            witness.pair(dict(self.k, scan_ixs=bad), self.vol, PROPOSED)
        for cells in ([[0, 0, -1]], [[64, 0, 0]], [], [[0., .5, 0.]]):
            with self.assertRaises(ValueError):
                color.enclose(cells, self.vol, self.k)
