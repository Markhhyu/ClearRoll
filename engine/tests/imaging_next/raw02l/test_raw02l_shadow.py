"""File-level stress diagnostics with synthetic RGB16 endpoints."""
from pathlib import Path
import sys
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import raw02l_shadow as s


class ShadowControls(unittest.TestCase):
    def test_tails_are_cohorts_not_totals(self):
        h = np.full((512, 512, 3), 21000, dtype=np.uint16)
        h[0, :3] = [[0]*3, [65535]*3, [0, 1, 0]]
        k = h.copy()
        k[0, :4] = [[1]*3, [30000]*3, [0]*3, [65535]*3]
        bands = s.bands(dict(H=h, K=k, O=h))
        for name in ("black", "at_least_085"):
            self.assertEqual([bands[name][key] for key in ("H", "K", "entered", "left", "retained")],
                             [1, 1, 1, 1, 0])
        self.assertEqual(bands["below_002"]["H"], 2)
        self.assertLess(bands["at_least_085"]["means_on_H"]["signed"], 0)

    def test_texture_uses_original_edges_when_lifted(self):
        x = np.full((512, 512, 3), 3000, dtype=np.uint16)
        x[:, ::2] = 8000
        plain = np.full_like(x, 22000)
        h = np.hstack((x, plain))
        k = np.hstack((plain, x))
        b = s.extra_boxes(h)
        self.assertNotEqual(b["low_texture"], s.extra_boxes(k)["low_texture"])
        data = dict(H=h, K=k, O=h)
        with self.assertRaisesRegex(ValueError, "different H"):
            s.check(data, s.extra_boxes(k))
        record = s.check(data, b)
        t = record["regions"]["low_texture"]["texture"]
        self.assertEqual(t["edges"], 2*512*511)
        self.assertEqual(t["retention"], 0)
        self.assertEqual(t["mean_step_error_to_optical"]["H"], 0)

    def test_missing_coverage_or_malformed_frame(self):
        h = np.full((512, 512, 3), 15000, dtype=np.uint16)
        b = s.extra_boxes(h)
        self.assertIsNone(s.texture(dict.fromkeys("HKO", h))["retention"])
        data = s.check(dict.fromkeys("HKO", h), b)
        self.assertEqual(data["different_extra_boxes"], 1)
        for row in data["full"].values():
            self.assertEqual(row["H"], 0)
            self.assertTrue(all(x is None for x in row["means_on_H"].values()))
        for invalid in (h[:511], h[:, :, :2], h.astype("u1")):
            with self.assertRaisesRegex(ValueError, "RGB16"):
                s.extra_boxes(invalid)
        with self.assertRaisesRegex(ValueError, "unaligned"):
            s.check(dict(H=h, K=np.vstack((h, h)), O=h), b)
