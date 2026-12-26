"""Arithmetic control adapted from the independent chart audit.

Use exact rational intermediates to test the observed finite binary32 values.
No hardware instruction inference, and no assumption about the local libm.
"""
from fractions import Fraction
from itertools import product
import json
from pathlib import Path
import sys
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_raw02l_replay import frozen
import raw02l_replay as r


def nearest(x):
    """Round one rational to FP32 nearest/even. The chart has no negative zeros."""
    if not x:
        return Fraction()
    num, den = abs(x.numerator), x.denominator
    e = num.bit_length()-den.bit_length()
    e -= int(abs(x) < Fraction(2)**e)
    unit = Fraction(2)**max(-149, e-23)
    v = round(abs(x)/unit)*unit
    if v >= Fraction(2)**128:
        raise OverflowError
    return v if x > 0 else -v


def sample(table, q, legacy):
    low = q.astype(int)
    corners = [table[tuple(np.minimum(64, low+offset))] for offset in product((0, 1), repeat=3)]
    out = []
    for channel in range(3):
        v = [Fraction(float(t[channel])) for t in corners]
        for axis in (2, 1, 0):
            f = Fraction(float(q[axis]))-int(low[axis])
            pairs = zip(v[::2], v[1::2], strict=True)
            if axis or legacy:
                v = [nearest(a*nearest(1-f)+nearest(b*f)) for a, b in pairs]
            else:
                v = [nearest(nearest(b-a)*f+a) for a, b in pairs]
        out.append(float(v[0]))
    return np.asarray(out, "<f4")


class ChartOrder(unittest.TestCase):
    def test_fp32_rounding(self):
        ulp = Fraction(1, 2**23)
        self.assertEqual(nearest(1+ulp/2), 1)
        self.assertEqual(nearest(1+3*ulp/2), 1+2*ulp)
        self.assertEqual(nearest(Fraction(3, 2**150)), Fraction(1, 2**148))
        self.assertEqual(nearest(Fraction(1, 2**150)), 0)

    def test_two_orders_on_registered_diagnostic_coordinates(self):
        receipt = json.loads((Path(__file__).resolve().parents[4]/
                              "docs/imaging-next/RAW02L-CHART.json").read_text(encoding="utf-8"))
        h, k, _ = frozen()
        records = r.d.read()
        for t, table in (("H", h), ("K", k)):
            changed = points = total = 0
            for data in records.values():
                coords, paper = data["trace_q"], data["paper"]
                # One exact evaluation per distinct q, then account for every registered occurrence.
                unique, inv = np.unique(coords, axis=0, return_inverse=True)
                d0, d = [np.array([sample(table, q, old) for q in unique])[inv.reshape(-1)]
                         for old in (True, False)]
                if t == "H":
                    self.assertTrue(r._same(d, paper))
                flags = d.view("<u4") != d0.view("<u4")
                changed += int(flags.sum())
                points += int(flags.any(1).sum())
                total += len(coords)
            self.assertEqual(total, receipt["registered"])
            self.assertEqual(changed, receipt["registered_trace"][t]["D0_G"]["channels"])
            self.assertEqual(points, receipt["registered_trace"][t]["D0_G"]["points"])
