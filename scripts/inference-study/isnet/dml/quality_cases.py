"""Optional NumPy checks with artificial arrays only."""
import unittest
import numpy as np
import quality


class Quality(unittest.TestCase):
    def test_components(self):
        mask = np.eye(6, dtype=bool)
        self.assertEqual(quality.components(mask), 1)
        mask[0, -2:] = True
        self.assertEqual(quality.components(mask), 2)
        mask[1, -3] = True
        mask[2] = True
        self.assertEqual(quality.components(mask), 1)

    def test_identity_and_damage(self):
        p = np.zeros((1024, 1024), np.float32)
        p[100:900, 100:900] = .97
        p[100, 150:700] = .50001
        colors = np.zeros((80, 120, 3), np.float32)
        m = np.zeros((80, 120), np.uint8)
        m[10:70, 15:105] = 1
        s = np.where(m, 1, -1) / 80
        s[30, 60] = 10 / 80
        cpu = p, m, s
        _, metrics, issues = quality.compare(cpu, cpu, colors, True)
        self.assertEqual(issues, [])
        self.assertEqual(metrics["iou"], 1)
        q, n, t = p.copy(), m.copy(), s.copy()
        q[100, 150:700] = .49999
        q[0, 0] = 1
        n[20:50, 30:60] = 0
        t[30, 60] *= -1
        _, _, issues = quality.compare(cpu, (q, n, t), colors, True)
        self.assertTrue({"max", "flip", "pre", "confident", "bandFlip", "far", "farProb",
                         "sdfMaxPx"}.issubset(issues))


if __name__ == "__main__":
    unittest.main()
