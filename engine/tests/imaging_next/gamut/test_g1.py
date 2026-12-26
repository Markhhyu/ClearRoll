"""Synthetic arithmetic and rejection controls. No access to recorded batches."""

from pathlib import Path
import sys
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import g1
import cam16_cpu as cam


class EdgeTests(unittest.TestCase):
    def test_signed_differences_and_center_pair(self):
        values = np.array([[65535, 0, 3], [8, 9, 7]], dtype="<u2")
        np.testing.assert_array_equal(g1.delta(values), [[-65535, 3], [1, -2]])
        points = np.repeat(np.arange(10)[:, None], 4097, axis=1)
        points[0, 2048], points[5, 2048] = 17, 11
        self.assertEqual(g1.centers(points), dict(A=17, B=11, delta=-6))
        self.assertEqual(g1.delta(points).shape, (10, 4096))

    def test_sign_channel_change_and_exact_threshold(self):
        m = np.array([[[8, 0, 0], [9, 0, 0], [0, 0, 0], [1, 2, 3]]])
        c = np.array([[[-8, 0, 0], [0, 9, 0], [4, 0, 0], [1, 2, 8]]])
        check = g1.screens(m, c)
        np.testing.assert_array_equal(check["difference"], [[True, True, False, True]])
        np.testing.assert_array_equal(check["amplification"], [[False, True, False, True]])
        np.testing.assert_array_equal(check["norm"], [[False, False, False, True]])

    def test_endpoints_and_all_ties_never_cross_rows(self):
        mask = np.array([[True, False, True, True], [True, False, False, True]])
        result = g1.coverage(mask)
        self.assertEqual(result["segments"], [[0, 0, 0], [0, 2, 3], [1, 0, 0], [1, 3, 3]])
        self.assertEqual((result["edges"], result["positions"], result["fraction"]), (5, 9, .9))
        self.assertEqual(g1.peak(mask.astype("f8"))["ties"], result["segments"])
        self.assertEqual(g1.coverage(~np.ones((2, 2), bool))["positions"], 0)

    def test_actual_gain_and_zero_width(self):
        np.testing.assert_allclose(g1.gain(np.array([[2., 0.]]), np.array([[.5, 0.]])),
                                   [[4., np.nan]], equal_nan=True)
        self.assertIsNone(g1.peak(np.full((2, 3), np.nan))["maximum"])
        with self.assertRaises(ValueError):
            g1.gain(np.ones((1, 2)), np.zeros((1, 2)))

    def test_encoding_clip_quantization_and_cancellation(self):
        # Distinct negative linear steps give identical clipped codes.
        m = np.array([[[-.01, .2, .1], [-.02, .2, .1]]])
        c = np.array([[[-.1, .2, .1], [-.5, .2, .1]]])
        fields = g1.stages(m, c, g1.gb.codes(m), g1.gb.codes(c))
        self.assertLess(fields["gap_linear"][0, 0, 0], 0)
        self.assertLess(fields["gap_encoded"][0, 0, 0], 0)
        self.assertEqual(fields["gap_clipped"][0, 0, 0], 0)
        self.assertEqual(fields["gap_code"][0, 0, 0], 0)
        self.assertGreater(fields["contribution_clip"][0, 0, 0], 0)
        with self.assertRaises(ValueError):
            g1.stages(m, c, g1.gb.codes(m)+2, g1.gb.codes(c))

    def test_signed_residual_at_all_four_endpoints(self):
        m = np.array([[[.1, .2, .3], [.12, .2, .31]]])
        c = np.array([[[.11, .25, .29], [.13, .25, .3]]])
        offset = np.array([[[-1, -1, -1], [1, 1, 1]]])
        values = g1.stages(m, c, g1.gb.codes(m)-offset, g1.gb.codes(c)+offset)
        np.testing.assert_array_equal(values["contribution_residual"], np.full((1, 1, 3), 4))
        total = sum(values["contribution_"+s] for s in ("encoded", "clip", "round", "residual"))
        np.testing.assert_allclose(total, values["gap_code"], atol=1e-10, rtol=0)

    def test_each_row_has_its_own_ties_and_gain_denominator(self):
        x = np.array([[0., 3., 3.], [1., 0., 1.]])
        result = g1.profile(x)
        self.assertEqual(result["ties"], [[0, 1, 2]])
        self.assertEqual(result["rows"][1]["ties"], [[1, 0, 0], [1, 2, 2]])
        result = g1.profile(g1.gain(x, np.array([[1., 1., 1.], [.25, 1., .5]])))
        self.assertEqual(result["ties"], [[1, 0, 0]])

    def test_hue_wrap_and_achromatic_endpoint(self):
        h = np.deg2rad([[179, -179, 179, 90]])
        valid = np.array([[True, True, True, False]])
        actual = cam.hue_step(h, valid)
        np.testing.assert_allclose(np.rad2deg(actual), [[2, -2, np.nan]], equal_nan=True)
        self.assertEqual(cam.hue_step(np.array([[0., np.pi]]), valid[:, :2])[0, 0], -np.pi)

    def test_cold_replay_or_shared_drift(self):
        self.assertEqual(set(g1.MANIFEST), {x for x in g1.gb.FILES if x.endswith((".f32", ".u16"))})
        self.assertEqual(len(g1.MANIFEST), 30)
        a = {name: b"synthetic" for name in g1.MANIFEST}
        with self.assertRaisesRegex(ValueError, "cold"):
            g1.match(a, {**a, "C/m2x.f32": b"drift"})
        with self.assertRaisesRegex(ValueError, "digest"):
            g1.match(a, a.copy())
        del a["M/pack.u16"]
        with self.assertRaisesRegex(ValueError, "missing"):
            g1.match(a, a.copy())

    def test_cam_grid_boundaries_and_signed_denominator(self):
        grid = np.arange(64*720, dtype="f8").reshape(64, 720)
        k = np.array([.68, 1, 1, .2, 1.93, 37, .69, 1, 1, 110, -np.pi, np.pi/360,
                      0, 1, 6, .7, 1, 2.2, 100, 1.02, .99, .93])
        sample = cam.lookup(np.array([0., 111.]), np.array([-np.pi, np.pi-k[11]/2]), k, grid)
        np.testing.assert_array_equal(sample["l0"], [0, 62])
        np.testing.assert_array_equal(sample["h1"], [1, 0])
        np.testing.assert_allclose(sample["Cmax"], [0., (grid[63, 719]+grid[63, 0])*.5])
        x = np.array([[[0., 0., 0.], [-.3, -.6, -.7], [.2, .3, .4]]])
        values = cam.replay(x, np.eye(3), np.eye(3), k, grid)
        self.assertLess(values["den"][0, 1], 0.)
        self.assertLess(values["t"][0, 1], 0.)
        self.assertEqual(values["C"][0, 1], 0.)
        self.assertFalse(values["chromatic"][0, 1])
        self.assertTrue(np.isfinite(values["predicted"]).all())


if __name__ == "__main__":
    unittest.main()
