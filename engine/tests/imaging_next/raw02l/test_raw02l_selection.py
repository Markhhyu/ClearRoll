"""Predeclared eligibility checks. No data discovery or rendering."""
from pathlib import Path
import sys
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from raw02l_selection import screen


class FileScreen(unittest.TestCase):
    @staticmethod
    def inputs(n):
        prior = np.arange(n) == 0
        gap, corr, signs, ev = [np.full((n, 1), v) for v in (600., .1, .1, 2.)]
        return prior, gap, corr, signs, ev, np.full((n, 3), .5)

    def test_exclusions_do_not_overlap(self):
        p, g, c, s, ev, v = self.inputs(6)
        g[1], g[2], c[2], ev[2], c[3], s[4], s[5] = 120, 300, .6, 1, .75, .76, .82
        chosen, counts = screen(p, g, c, s, ev, v)
        self.assertIsNone(chosen)
        self.assertEqual(counts, dict(excluded_prior=1, excluded_direct=3,
                                      excluded_suspect=2, file_only_eligible=0))
        ev[2] = 1.001
        self.assertEqual(screen(p, g, c, s, ev, v)[0], 2)
        c[3] = np.nan
        with self.assertRaisesRegex(ValueError, "comparison"):
            screen(p, g, c, s, ev, v)

    def test_zero_signal_and_tie_order(self):
        p, g, c, s, ev, v = self.inputs(5)
        v[1] = [1, 1, 0]
        v[2] = [.1, .1, .1]
        g[3] = 350
        self.assertEqual(screen(p, g, c, s, ev, v)[0], 4)
        g[3] = g[4]
        self.assertEqual(screen(p, g, c, s, ev, v)[0], 3)
        v[4] = [.5, .7, .5]
        self.assertEqual(screen(p, g, c, s, ev, v)[0], 4)
