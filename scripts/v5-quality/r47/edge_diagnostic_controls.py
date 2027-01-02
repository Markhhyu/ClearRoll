"""Negative controls for the two post-screen diagnostics only."""
from copy import deepcopy
import unittest

import numpy as np

from base_chart import phase
from edge_color import JUMP
from edge_diagnostic import line_terms, locate, replay


class Diagnostics(unittest.TestCase):
    def test_routing(self):
        q = np.zeros((40, 8, 3))
        q[20:, :, 2] = JUMP+1
        m = np.ones(q.shape[:2])
        v = np.zeros_like(q)
        v[19, 3, 0] = 2*JUMP
        self.assertEqual(locate(q, v, m, 19, 3),
                         dict(gate="used", dy=-14, dx=0, change=2*JUMP))
        v[19, 3, 0] += 1
        self.assertEqual(locate(q, v, m, 19, 3)["gate"], "distance")
        m[5, 3] = .9
        self.assertEqual(locate(q, v, m, 19, 3)["gate"], "support")
        self.assertEqual(locate(q, v, m, 0, 3)["gate"], "inactive")

    def test_decomposition(self):
        p = phase(6)[16:64, 16:64]
        neutral = np.repeat((.04+.005*p)[..., None], 3, axis=2)
        a = line_terms(neutral, np.ones_like(neutral))
        np.testing.assert_allclose(a["continuous"], a["light"], atol=1e-7)
        limited = neutral.copy()
        limited[..., 2] = .04-.005*p
        b = line_terms(limited, limited/limited.max(axis=2, keepdims=True))
        self.assertGreater(b["light"][2], 0)
        self.assertLess(b["continuous"][2], -1)
        self.assertLess(b["packed"][2], 0)
        with self.assertRaises(ValueError):
            line_terms(limited, np.ones_like(neutral))
        with self.assertRaises(ValueError):
            line_terms(neutral*.01, np.ones_like(neutral))

    def test_replay_rejects_drift(self):
        rgb = np.ones((48, 48, 3))
        row = line_terms(rgb*.05, rgb)
        case = dict(line=dict(base=row, detail=deepcopy(row)),
                    edges=[dict(used=1, crossed=0, failed=[])]*2)
        case["line"]["detail"]["packed"][2] = 2.
        with self.assertRaises(ValueError):
            replay({"N": case, "P": case})


if __name__ == "__main__":
    unittest.main(verbosity=2)
