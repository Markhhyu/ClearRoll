"""Synthetic controls for matched percentiles, endpoint movement and alignment."""
import unittest

import numpy as np

from paired_tails import compare_registered, levels


class PairedTails(unittest.TestCase):
    def setUp(self):
        codes = np.rint(np.array([0.10, 0.46, 0.90]) * 65535).astype(np.uint16)
        field = np.random.default_rng(211).choice(codes, (128, 192))
        self.a = np.repeat(field[..., None], 3, axis=2)

    def test_matched_percentiles_do_not_exclude_endpoints(self):
        self.a[0, 0, 1] = 65535
        self.a[0, 1] = 0
        self.a[0, 2, 0] = 0
        result = levels(self.a)
        self.assertTrue(result["in_target"])
        self.assertEqual((result["clip"], result["black"]), (1, 1))
        self.assertFalse(levels(self.a // 2)["in_target"])

    def test_equal_totals_can_move(self):
        self.a[15, 11:13, 0] = 65535
        self.a[15, 13] = 0
        b = self.a.copy()
        b[15, [11, 13]] = b[15, [13, 11]]
        result = compare_registered(self.a, b)["endpoints"]
        self.assertEqual(result["clip"], dict(both=1, reference_only=1, candidate_only=1))
        self.assertEqual(result["black"], dict(both=0, reference_only=1, candidate_only=1))

    def test_veto(self):
        for b in (self.a[:, 1:], self.a[:, ::-1], np.roll(self.a, 2, axis=0),
                  self.a.astype(np.uint8), np.zeros_like(self.a)):
            with self.assertRaises(ValueError):
                compare_registered(self.a, b)
