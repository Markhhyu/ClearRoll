"""Synthetic tests for RAW02H NumPy FP32 replay of spk_minilab.comp.

Pure in-memory synthetic constants/LUTs; no private images, logs or old
experiment directories; no GPU and no LUT error assumptions.
"""
from __future__ import annotations

import unittest

import numpy as np

import raw02h_replay as replay_mod


def make_lut(s=4):
    idx = np.arange(s, dtype=np.float32)
    ch = np.arange(3, dtype=np.float32)
    lut = (0.01 + 0.13 * idx[:, None, None, None]
           + 0.07 * idx[None, :, None, None]
           + 0.03 * idx[None, None, :, None]
           + 0.011 * ch[None, None, None, :])
    return lut.astype(np.float32)


def make_constants():
    chd = np.array([[0.3, -0.2, 0.1], [-0.1, 0.4, -0.2], [0.2, 0.1, 0.5]],
                   dtype=np.float32)
    ixs = np.array([[0.8, 1.1, 0.9], [0.6, 1.3, 0.7], [0.4, 0.9, 1.2]],
                   dtype=np.float32)
    base = np.array([0.1, 0.2, 0.05], dtype=np.float32)
    ep = np.array([1.2, 0.9, 1.1, 0.01, 0.02, 0.005], dtype=np.float32)
    x = np.array([[0.0, -1.0, 0.1], [0.5, -0.2, 0.4], [1.2, 0.3, 0.9],
                  [2.5, 1.1, 1.7], [4.0, 2.0, 3.1]], dtype=np.float32)
    y = (0.25 + 0.7 * x + 0.05 * x * x).astype(np.float32)
    inv = np.zeros((x.shape[0] - 1, 3), dtype=np.float32)
    for i in range(x.shape[0] - 1):
        inv[i] = np.float32(1.0) / (x[i + 1] - x[i])
    lo = np.array([0.2, 0.1, 0.0], dtype=np.float32)
    inv_span = np.array([0.5, 0.8, 0.4], dtype=np.float32)
    return {
        "chd": chd.reshape(-1), "ixs": ixs.reshape(-1), "base": base,
        "ep": ep, "x": x.reshape(-1), "inv": inv.reshape(-1),
        "y": y.reshape(-1), "lo": lo, "inv_span": inv_span,
    }, make_lut(4)


def scalar_reference(neg, constants, lut):
    c0, c1, c2 = (np.float32(neg[0]), np.float32(neg[1]), np.float32(neg[2]))
    chd = constants["chd"].reshape(-1, 3)
    ixs = constants["ixs"].reshape(-1, 3)
    base = constants["base"]
    ep = constants["ep"]
    a = [np.float32(0.0), np.float32(0.0), np.float32(0.0)]
    for l in range(chd.shape[0]):
        d = c0 * chd[l, 0] + c1 * chd[l, 1] + c2 * chd[l, 2] + base[l]
        t = np.exp2((-d) * np.float32(3.321928094887362))
        for ch in range(3):
            a[ch] = a[ch] + t * ixs[l, ch]
    log10 = np.float32(np.log(np.float32(10.0)))
    v = []
    for ch in range(3):
        z = a[ch] * ep[ch] + ep[3 + ch]
        z = np.maximum(z, np.float32(0.0)) + np.float32(1e-10)
        v.append(np.log(z) / log10)
    k = constants["x"].size // 3
    x = constants["x"].reshape(k, 3)
    inv = constants["inv"].reshape(k - 1, 3)
    y = constants["y"].reshape(k, 3)
    pos = []
    for ch in range(3):
        val = v[ch]
        if val <= x[0, ch]:
            pos.append(y[0, ch])
        elif val >= x[-1, ch]:
            pos.append(y[-1, ch])
        else:
            lo, hi = 0, k
            while lo < hi:
                mid = lo + ((hi - lo) >> 1)
                if x[mid, ch] <= val:
                    lo = mid + 1
                else:
                    hi = mid
            low = lo - 1
            frac = (val - x[low, ch]) * inv[low, ch]
            pos.append(y[low, ch] + frac * (y[low + 1, ch] - y[low, ch]))
    lo = constants["lo"]
    inv_span = constants["inv_span"]
    raw = [(pos[ch] - lo[ch]) * inv_span[ch] for ch in range(3)]
    clamped = [np.minimum(np.maximum(r, np.float32(0.0)), np.float32(1.0))
               for r in raw]
    s = lut.shape[0]
    q = [clamped[ch] * np.float32(s - 1) for ch in range(3)]
    cell = [int(np.floor(q[ch])) for ch in range(3)]
    frac = [q[ch] - np.float32(cell[ch]) for ch in range(3)]
    i0, j0, k0 = cell
    i1, j1, k1 = min(i0 + 1, s - 1), min(j0 + 1, s - 1), min(k0 + 1, s - 1)
    verts = np.stack([
        lut[i0, j0, k0], lut[i0, j0, k1], lut[i0, j1, k0], lut[i0, j1, k1],
        lut[i1, j0, k0], lut[i1, j0, k1], lut[i1, j1, k0], lut[i1, j1, k1],
    ], axis=0)
    w0, w1 = np.float32(1.0) - frac[0], frac[0]
    vv0, vv1 = np.float32(1.0) - frac[1], frac[1]
    u0, u1 = np.float32(1.0) - frac[2], frac[2]
    weights = np.array([
        w0 * vv0 * u0, w0 * vv0 * u1, w0 * vv1 * u0, w0 * vv1 * u1,
        w1 * vv0 * u0, w1 * vv0 * u1, w1 * vv1 * u0, w1 * vv1 * u1,
    ], dtype=np.float32)
    paper = []
    for ch in range(3):
        c = verts[:, ch]
        c00 = c[0] * u0 + c[1] * u1
        c01 = c[2] * u0 + c[3] * u1
        c10 = c[4] * u0 + c[5] * u1
        c11 = c[6] * u0 + c[7] * u1
        paper.append((c00 * vv0 + c01 * vv1) * w0 + (c10 * vv0 + c11 * vv1) * w1)
    return {
        "a": np.array(a, dtype=np.float32), "v": np.array(v, dtype=np.float32),
        "positive": np.array(pos, dtype=np.float32),
        "raw": np.array(raw, dtype=np.float32),
        "clamped": np.array(clamped, dtype=np.float32),
        "outside": np.array([r < 0 or r > 1 for r in raw], dtype=bool),
        "q": np.array(q, dtype=np.float32),
        "cell": np.array(cell, dtype=np.int64),
        "frac": np.array(frac, dtype=np.float32),
        "paper": np.array(paper, dtype=np.float32),
        "vertices": verts, "weights": weights,
    }


class ReplayTests(unittest.TestCase):
    def test_replay_shapes_keys_dtypes(self):
        constants, lut = make_constants()
        neg = np.array([[-1.2, 0.4, 0.8], [0.0, 0.1, 0.2], [2.5, -0.5, 1.0],
                        [0.2, 0.2, 0.2], [4.0, 3.0, 2.0]], dtype=np.float32)
        got = replay_mod.replay(neg, constants, lut)
        self.assertEqual(tuple(got.keys()), replay_mod.REPLAY_KEYS)
        n = neg.shape[0]
        for key in ("a", "v", "positive", "raw", "clamped", "q", "frac", "paper"):
            self.assertEqual(got[key].shape, (n, 3), key)
            self.assertEqual(got[key].dtype, np.float32, key)
            self.assertTrue(np.isfinite(got[key]).all(), key)
        self.assertEqual(got["outside"].shape, (n, 3))
        self.assertEqual(got["outside"].dtype, np.bool_)
        self.assertEqual(got["cell"].shape, (n, 3))
        self.assertEqual(got["cell"].dtype, np.int64)
        self.assertEqual(got["vertices"].shape, (n, 8, 3))
        self.assertEqual(got["vertices"].dtype, np.float32)
        self.assertEqual(got["weights"].shape, (n, 8))
        self.assertEqual(got["weights"].dtype, np.float32)
        np.testing.assert_allclose(got["weights"].sum(axis=1), 1.0, atol=2e-6)
        reconstructed = np.einsum("nk,nkc->nc", got["weights"], got["vertices"])
        np.testing.assert_allclose(got["paper"], reconstructed, rtol=1e-6, atol=1e-3)

    def test_axis_order_cell_vertices_weights(self):
        s = 4
        idx = np.arange(s, dtype=np.float32)
        ch = np.arange(3, dtype=np.float32)
        lut = (1000.0 * ch[None, None, None, :]
               + 100.0 * idx[:, None, None, None]
               + 10.0 * idx[None, :, None, None]
               + idx[None, None, :, None]).astype(np.float32)
        constants = {"lo": np.zeros(3, np.float32),
                     "inv_span": np.ones(3, np.float32)}
        positive = np.array([[0.2, 0.45, 0.8]], dtype=np.float32)
        got = replay_mod.sample(positive, constants, lut)
        self.assertEqual(tuple(got.keys()), replay_mod.SAMPLE_KEYS)
        np.testing.assert_array_equal(got["raw"], positive)
        np.testing.assert_array_equal(got["clamped"], positive)
        np.testing.assert_array_equal(got["outside"], np.zeros((1, 3), bool))
        np.testing.assert_allclose(got["q"], positive * np.float32(s - 1), rtol=0, atol=1e-7)
        np.testing.assert_array_equal(got["cell"], np.array([[0, 1, 2]], dtype=np.int64))
        np.testing.assert_allclose(got["frac"], np.array([[0.6, 0.35, 0.4]], np.float32),
                                   rtol=0, atol=1e-7)
        # Vertices are 000,001,010,011,100,101,110,111 with k fastest.
        expected_idx = [(0, 1, 2), (0, 1, 3), (0, 2, 2), (0, 2, 3),
                        (1, 1, 2), (1, 1, 3), (1, 2, 2), (1, 2, 3)]
        for vertex, (i, j, k) in enumerate(expected_idx):
            np.testing.assert_array_equal(got["vertices"][0, vertex], lut[i, j, k])
        w = np.array([0.4, 0.6], np.float32)
        vv = np.array([0.65, 0.35], np.float32)
        u = np.array([0.6, 0.4], np.float32)
        expected_w = np.array([
            w[0] * vv[0] * u[0], w[0] * vv[0] * u[1],
            w[0] * vv[1] * u[0], w[0] * vv[1] * u[1],
            w[1] * vv[0] * u[0], w[1] * vv[0] * u[1],
            w[1] * vv[1] * u[0], w[1] * vv[1] * u[1],
        ], dtype=np.float32)
        np.testing.assert_allclose(got["weights"][0], expected_w, rtol=0, atol=1e-7)
        paper = np.einsum("k,kc->c", expected_w, got["vertices"][0])
        np.testing.assert_allclose(got["paper"][0], paper, rtol=1e-6, atol=1e-3)

    def test_domain_clamp_outside_boundaries(self):
        s = 3
        idx = np.arange(s, dtype=np.float32)
        lut = (idx[:, None, None, None] * 10.0 + idx[None, :, None, None] * 1.0
               + idx[None, None, :, None] * 0.1).astype(np.float32)
        lut = np.repeat(lut, 3, axis=3).astype(np.float32)
        constants = {"lo": np.zeros(3, np.float32),
                     "inv_span": np.ones(3, np.float32)}
        positive = np.array([[-0.5, 0.0, 1.0], [1.5, 0.5, 0.25]], dtype=np.float32)
        got = replay_mod.sample(positive, constants, lut)
        np.testing.assert_array_equal(got["raw"], positive)
        np.testing.assert_array_equal(got["outside"],
                                      np.array([[True, False, False], [True, False, False]]))
        np.testing.assert_array_equal(got["clamped"],
                                      np.array([[0.0, 0.0, 1.0], [1.0, 0.5, 0.25]], np.float32))
        np.testing.assert_allclose(got["q"], np.array([[0, 0, 2], [2, 1, 0.5]], np.float32),
                                   rtol=0, atol=1e-7)
        np.testing.assert_array_equal(got["cell"], np.array([[0, 0, 2], [2, 1, 0]], np.int64))
        np.testing.assert_allclose(got["frac"], np.array([[0, 0, 0], [0, 0, 0.5]], np.float32),
                                   rtol=0, atol=1e-7)
        self.assertTrue(np.all(got["cell"] >= 0) and np.all(got["cell"] <= s - 1))
        np.testing.assert_allclose(got["weights"].sum(axis=1), 1.0, atol=2e-6)
        # Upper endpoint uses clamped i1/j1/k1=S-1; lower endpoint uses 0.
        np.testing.assert_array_equal(got["vertices"][1, 7], lut[s - 1, s - 1, 1])
        np.testing.assert_array_equal(got["vertices"][0, 0], lut[0, 0, 2])

    def test_curve_endpoints_nonuniform_steps_and_right_bias(self):
        x = np.array([[0.0, 0.0, 0.0], [1.0, 0.2, 1.0], [1.0, 1.0, 2.0],
                      [2.0, 3.0, 3.0], [4.0, 6.0, 4.0]], dtype=np.float32)
        y = np.array([[1.0, 10.0, 0.0], [3.0, 14.0, 2.0], [7.0, 30.0, 4.0],
                      [11.0, 42.0, 6.0], [19.0, 70.0, 8.0]], dtype=np.float32)
        inv = np.zeros((x.shape[0] - 1, 3), dtype=np.float32)
        for i in range(x.shape[0] - 1):
            dx = x[i + 1] - x[i]
            for ch in range(3):
                if dx[ch] != 0:
                    inv[i, ch] = np.float32(1.0) / dx[ch]
        constants = {"x": x.reshape(-1), "inv": inv.reshape(-1), "y": y.reshape(-1)}
        v = np.array([[0.0, 0.0, 0.0], [4.0, 6.0, 4.0], [0.5, 0.6, 0.5],
                      [1.0, 1.5, 1.0], [2.5, 4.5, 2.5], [-1.0, 7.0, -1.0]],
                     dtype=np.float32)
        got = replay_mod.interpolate(v, constants)
        # Channel 0: x0=0 -> y0; xlast=4 -> ylast; interior nonuniform steps.
        self.assertEqual(float(got[0, 0]), 1.0)
        self.assertEqual(float(got[1, 0]), 19.0)
        self.assertAlmostEqual(float(got[2, 0]), 1.0 + 0.5 * (3.0 - 1.0), delta=1e-5)
        # Duplicate x=1 is right-biased: v=1 selects the second x=1 node y=7.
        self.assertAlmostEqual(float(got[3, 0]), 7.0, delta=1e-5)
        self.assertAlmostEqual(float(got[4, 0]), 11.0 + 0.25 * (19.0 - 11.0), delta=1e-5)
        # Endpoint precedence: below x0 returns y0, above xlast returns ylast.
        self.assertEqual(float(got[5, 0]), 1.0)
        self.assertEqual(float(got[0, 1]), 10.0)
        self.assertEqual(float(got[1, 1]), 70.0)
        self.assertAlmostEqual(float(got[2, 1]),
                               14.0 + 0.5 * (30.0 - 14.0), delta=1e-5)
        self.assertAlmostEqual(float(got[5, 1]), 70.0, delta=1e-5)
        self.assertAlmostEqual(float(got[2, 2]), 1.0, delta=1e-5)
        self.assertAlmostEqual(float(got[5, 2]), 0.0, delta=1e-5)
        # K=1 always returns the single y value.
        one = {"x": np.array([0.0, 0.0, 0.0], np.float32),
               "inv": np.array([], np.float32),
               "y": np.array([2.5, -1.0, 0.5], np.float32)}
        got1 = replay_mod.interpolate(
            np.array([[-5.0, 9.0, 0.0], [0.0, 0.0, 0.0], [5.0, -9.0, 1.0]], np.float32),
            one)
        np.testing.assert_allclose(got1, np.array([[2.5, -1.0, 0.5]] * 3, np.float32))

    def test_epilogue_analytic(self):
        constants = {
            "chd": np.array([1.0, 0.0, 0.0], np.float32),
            "ixs": np.array([1.0, 0.5, 2.0], np.float32),
            "base": np.array([0.0], np.float32),
            "ep": np.array([2.0, 1.0, 0.5, 0.1, 0.0, 0.2], np.float32),
        }
        d = np.array([0.0, 1.0, -1.0], np.float32)
        neg = np.stack([d, np.zeros(3, np.float32), np.zeros(3, np.float32)], axis=1)
        got = replay_mod.epilogue(neg, constants)
        a_expected = np.stack([10.0 ** (-d) * np.float32(k) for k in (1.0, 0.5, 2.0)], axis=1)
        np.testing.assert_allclose(got["a"], a_expected, rtol=2e-6, atol=2e-6)
        for ch, (gain, off) in enumerate(((2.0, 0.1), (1.0, 0.0), (0.5, 0.2))):
            z = np.maximum(got["a"][:, ch] * np.float32(gain) + np.float32(off), np.float32(0.0))
            z = z + np.float32(1e-10)
            expected = np.log(z) / np.float32(np.log(np.float32(10.0)))
            np.testing.assert_allclose(got["v"][:, ch], expected, rtol=2e-6, atol=2e-6)
        # Negative epilogue response clamps to 0 + 1e-10 -> v = -10.
        neg2 = np.array([[-2.0, 0.0, 0.0]], np.float32)
        constants2 = dict(constants)
        constants2["ep"] = np.array([-1.0, 0.0, 0.0, 0.0, 0.0, 0.0], np.float32)
        got2 = replay_mod.epilogue(neg2, constants2)
        self.assertAlmostEqual(float(got2["v"][0, 0]), -10.0, delta=2e-5)

    def test_epilogue_overflow_masking_rejected_and_legal_cases(self):
        zero = np.array([[0.0, 0.0, 0.0]], np.float32)
        # Legal finite negative response still clamps to 0 + 1e-10.
        legal_neg = {
            "chd": np.array([1.0, 0.0, 0.0], np.float32),
            "ixs": np.ones(3, np.float32),
            "base": np.array([0.0], np.float32),
            "ep": np.array([-1.0, 1.0, 1.0, 0.0, 0.0, 0.0], np.float32),
        }
        got = replay_mod.epilogue(zero, legal_neg)
        self.assertTrue(np.isfinite(got["a"]).all() and np.isfinite(got["v"]).all())
        self.assertAlmostEqual(float(got["v"][0, 0]), -10.0, delta=2e-5)
        # Legal underflow of exp2 (finite exponent -> t=0) is not an error.
        legal_underflow = {
            "chd": np.array([1.0, 0.0, 0.0], np.float32),
            "ixs": np.ones(3, np.float32),
            "base": np.array([100.0], np.float32),
            "ep": np.array([1.0, 1.0, 1.0, 0.0, 0.0, 0.0], np.float32),
        }
        got = replay_mod.epilogue(zero, legal_underflow)
        np.testing.assert_array_equal(got["a"], np.zeros((1, 3), np.float32))
        self.assertAlmostEqual(float(got["v"][0, 0]), -10.0, delta=2e-5)
        # Legal large finite a and response remain accepted.
        legal_large = {
            "chd": np.array([1.0, 0.0, 0.0], np.float32),
            "ixs": np.ones(3, np.float32),
            "base": np.array([-37.0], np.float32),
            "ep": np.array([1.0, 1.0, 1.0, 0.0, 0.0, 0.0], np.float32),
        }
        got = replay_mod.epilogue(zero, legal_large)
        self.assertTrue(np.isfinite(got["a"]).all() and np.isfinite(got["v"]).all())
        self.assertGreater(float(got["a"][0, 0]), 1e36)
        # Full replay also accepts these legal finite epilogue paths.
        base_constants, lut = make_constants()
        legal_full = {k: v.copy() for k, v in base_constants.items()}
        legal_full["chd"] = np.zeros(9, np.float32)
        legal_full["chd"][0] = 1.0
        legal_full["base"] = np.zeros(3, np.float32)
        legal_full["ixs"] = np.ones(9, np.float32)
        legal_full["ep"] = np.array([-1.0, 1.0, 1.0, 0.0, 0.0, 0.0], np.float32)
        got_full = replay_mod.replay(zero, legal_full, lut)
        self.assertTrue(np.isfinite(got_full["paper"]).all())

        def assert_both_reject(mutate, neg):
            bad = {k: v.copy() for k, v in base_constants.items()}
            mutate(bad)
            with self.assertRaises(ValueError):
                replay_mod.replay(neg, bad, lut)
            with self.assertRaises(ValueError):
                replay_mod.epilogue(neg, bad)

        # c*chd positive overflow -> d=+inf must not be swallowed by exp2(-inf)=0.
        def pos_product(c):
            c["chd"] = np.zeros(9, np.float32)
            c["chd"][0] = 3.0e38
            c["base"] = np.zeros(3, np.float32)
            c["ixs"] = np.ones(9, np.float32)
            c["ep"] = np.array([1.0, 1.0, 1.0, 0.0, 0.0, 0.0], np.float32)
        assert_both_reject(pos_product, np.array([[3.0e38, 0.0, 0.0]], np.float32))

        # Finite d but -d*log2(10) overflow to -inf/+inf must be rejected.
        for base_value in (1.1e38, -1.1e38):
            def exponent_overflow(c, bv=base_value):
                c["chd"] = np.zeros(9, np.float32)
                c["chd"][0] = 1.0
                c["base"] = np.zeros(3, np.float32)
                c["base"][0] = bv
                c["ixs"] = np.ones(9, np.float32)
                c["ep"] = np.array([1.0, 1.0, 1.0, 0.0, 0.0, 0.0], np.float32)
            assert_both_reject(exponent_overflow, zero)

        # exp2 overflow to +inf must be rejected before a accumulation.
        def exp2_overflow(c):
            c["chd"] = np.zeros(9, np.float32)
            c["chd"][0] = 1.0
            c["base"] = np.zeros(3, np.float32)
            c["base"][0] = -40.0
            c["ixs"] = np.ones(9, np.float32)
            c["ep"] = np.array([1.0, 1.0, 1.0, 0.0, 0.0, 0.0], np.float32)
        assert_both_reject(exp2_overflow, zero)

        # a*gain+offset = -inf must be rejected before maximum(-inf, 0)=0.
        def response_neg_inf(c):
            c["chd"] = np.zeros(9, np.float32)
            c["chd"][0] = 1.0
            c["base"] = np.zeros(3, np.float32)
            c["base"][0] = -37.0
            c["ixs"] = np.ones(9, np.float32)
            c["ep"] = np.array([-3.0e38, 1.0, 1.0, 0.0, 0.0, 0.0], np.float32)
        assert_both_reject(response_neg_inf, zero)

        # Positive response overflow is likewise rejected explicitly.
        def response_pos_inf(c):
            c["chd"] = np.zeros(9, np.float32)
            c["chd"][0] = 1.0
            c["base"] = np.zeros(3, np.float32)
            c["base"][0] = -37.0
            c["ixs"] = np.ones(9, np.float32)
            c["ep"] = np.array([3.0e38, 1.0, 1.0, 0.0, 0.0, 0.0], np.float32)
        assert_both_reject(response_pos_inf, zero)

    def test_neutral_axis_analytic_table(self):
        s = 5
        x = np.array([[-1.0, -1.0, -1.0], [0.0, 0.0, 0.0], [1.0, 1.0, 1.0],
                      [2.0, 2.0, 2.0]], dtype=np.float32)
        y = (0.5 + 0.5 * x).astype(np.float32)
        inv = np.zeros((x.shape[0] - 1, 3), dtype=np.float32)
        for i in range(x.shape[0] - 1):
            inv[i] = np.float32(1.0) / (x[i + 1] - x[i])
        constants = {
            "chd": np.array([1.0, 0.0, 0.0], np.float32),
            "ixs": np.array([1.0, 1.0, 1.0], np.float32),
            "base": np.array([0.0], np.float32),
            "ep": np.array([1.0, 1.0, 1.0, 0.0, 0.0, 0.0], np.float32),
            "x": x.reshape(-1), "inv": inv.reshape(-1), "y": y.reshape(-1),
            "lo": np.array([0.0, 0.0, 0.0], np.float32),
            "inv_span": np.array([1.0, 1.0, 1.0], np.float32),
        }
        idx = np.arange(s, dtype=np.float32) / np.float32(s - 1)
        lut = np.stack([idx[:, None, None] * np.ones((1, s, s)),
                        idx[None, :, None] * np.ones((s, 1, s)),
                        idx[None, None, :] * np.ones((s, s, 1))], axis=3).astype(np.float32)
        neg = np.array([[0.0, 0.0, 0.0], [0.5, 0.5, 0.5], [1.5, 1.5, 1.5]], np.float32)
        got = replay_mod.replay(neg, constants, lut)
        # Neutral input keeps all three channels equal at every stage.
        for key in ("a", "v", "positive", "raw", "clamped", "q", "frac", "paper"):
            np.testing.assert_allclose(got[key][:, 0], got[key][:, 1], rtol=0, atol=1e-6)
            np.testing.assert_allclose(got[key][:, 1], got[key][:, 2], rtol=0, atol=1e-6)
        expected_v = np.log(np.maximum(10.0 ** (-neg[:, 0]), 0.0) + 1e-10) / np.log(10.0)
        np.testing.assert_allclose(got["v"][:, 0], expected_v, rtol=2e-6, atol=2e-6)
        expected_pos = np.where(expected_v <= -1.0, 0.0,
                                np.where(expected_v >= 2.0, 1.5,
                                         0.5 + 0.5 * expected_v))
        np.testing.assert_allclose(got["positive"][:, 0], expected_pos, rtol=2e-6, atol=2e-6)
        inside = (expected_pos >= 0.0) & (expected_pos <= 1.0)
        if np.any(inside):
            np.testing.assert_allclose(got["paper"][inside], got["clamped"][inside],
                                       rtol=0, atol=3e-6)
        downstream = replay_mod.sample(got["positive"], constants, lut)
        for key in replay_mod.SAMPLE_KEYS:
            np.testing.assert_array_equal(got[key], downstream[key])

    def test_replay_matches_scalar_reference(self):
        constants, lut = make_constants()
        neg = np.array([[-1.2, 0.4, 0.8], [0.0, 0.1, 0.2], [2.5, -0.5, 1.0],
                        [0.2, 0.2, 0.2], [4.0, 3.0, 2.0]], dtype=np.float32)
        got = replay_mod.replay(neg, constants, lut)
        for i in range(neg.shape[0]):
            ref = scalar_reference(neg[i], constants, lut)
            for key in ("a", "v", "positive", "raw", "clamped", "q", "frac", "paper"):
                np.testing.assert_allclose(got[key][i], ref[key], rtol=2e-5, atol=2e-5,
                                           err_msg=f"{key}[{i}]")
            np.testing.assert_array_equal(got["outside"][i], ref["outside"])
            np.testing.assert_array_equal(got["cell"][i], ref["cell"])
            np.testing.assert_allclose(got["vertices"][i], ref["vertices"], rtol=0, atol=0)
            np.testing.assert_allclose(got["weights"][i], ref["weights"], rtol=2e-5, atol=2e-5)
        ep = replay_mod.epilogue(neg, constants)
        np.testing.assert_array_equal(ep["a"], got["a"])
        np.testing.assert_array_equal(ep["v"], got["v"])
        pos = replay_mod.interpolate(got["v"], constants)
        np.testing.assert_array_equal(pos, got["positive"])
        sm = replay_mod.sample(got["positive"], constants, lut)
        for key in replay_mod.SAMPLE_KEYS:
            np.testing.assert_array_equal(sm[key], got[key])

    def test_float64_inputs_cast_to_fp32(self):
        constants, lut = make_constants()
        neg = np.array([[-1.2, 0.4, 0.8], [0.2, 0.1, 0.3]], dtype=np.float64)
        got64 = replay_mod.replay(neg, constants, lut)
        got32 = replay_mod.replay(neg.astype(np.float32), constants, lut)
        for key in replay_mod.REPLAY_KEYS:
            np.testing.assert_array_equal(got64[key], got32[key])

    def test_empty_batch(self):
        constants, lut = make_constants()
        neg = np.zeros((0, 3), dtype=np.float32)
        got = replay_mod.replay(neg, constants, lut)
        for key in ("a", "v", "positive", "raw", "clamped", "outside", "q", "cell",
                    "frac", "paper"):
            self.assertEqual(got[key].shape, (0, 3), key)
        self.assertEqual(got["vertices"].shape, (0, 8, 3))
        self.assertEqual(got["weights"].shape, (0, 8))
        self.assertEqual(got["cell"].dtype, np.int64)
        sm = replay_mod.sample(np.zeros((0, 3), np.float32), constants, lut)
        self.assertEqual(sm["paper"].shape, (0, 3))

    def test_nonfinite_and_shape_validation(self):
        constants, lut = make_constants()
        bad_neg = [
            np.array([[np.nan, 0.0, 0.0]], np.float32),
            np.array([[np.inf, 0.0, 0.0]], np.float32),
            np.array([[0.0, 0.0]], np.float32),
            np.array([0.0, 0.0, 0.0], np.float32),
            np.array([[1.0 + 1.0j, 0.0, 0.0]], np.complex64),
            None,
        ]
        for value in bad_neg:
            with self.assertRaises(ValueError):
                replay_mod.replay(value, constants, lut)
        for key in constants:
            bad = dict(constants)
            arr = constants[key].copy()
            arr[0] = np.nan
            bad[key] = arr
            with self.assertRaises(ValueError, msg=key):
                replay_mod.replay(np.zeros((1, 3), np.float32), bad, lut)
        for mutate in (
            lambda c: c.pop("lo"),
            lambda c: c.update({"chd": c["chd"].reshape(-1, 1)}),
            lambda c: c.update({"ep": c["ep"][:-1]}),
            lambda c: c.update({"lo": c["lo"][:-1]}),
            lambda c: c.update({"inv_span": c["inv_span"][:-1]}),
            lambda c: c.update({"base": c["base"][:-1]}),
            lambda c: c.update({"ixs": c["ixs"][:-1]}),
            lambda c: c.update({"y": c["y"][:-1]}),
            lambda c: c.update({"inv": c["inv"][:-1]}),
        ):
            bad = {k: v.copy() for k, v in constants.items()}
            mutate(bad)
            with self.assertRaises(ValueError):
                replay_mod.replay(np.zeros((1, 3), np.float32), bad, lut)
        for bad_lut in (
            np.zeros((4, 4, 4), np.float32),
            np.zeros((4, 4, 3, 3), np.float32),
            np.zeros((0, 0, 0, 3), np.float32),
            np.zeros((4, 4, 4, 4), np.float32),
            np.full((2, 2, 2, 3), np.nan, np.float32),
            np.zeros((2, 2, 2, 3), np.complex64),
        ):
            with self.assertRaises(ValueError):
                replay_mod.replay(np.zeros((1, 3), np.float32), constants, bad_lut)
        with self.assertRaises(ValueError):
            replay_mod.sample(np.array([[np.nan, 0.0, 0.0]], np.float32), constants, lut)
        with self.assertRaises(ValueError):
            replay_mod.sample(np.zeros((1, 3), np.float32), {"lo": np.zeros(2, np.float32),
                                                             "inv_span": np.ones(3, np.float32)}, lut)
        with self.assertRaises(ValueError):
            replay_mod.epilogue(np.zeros((1, 3), np.float32), {"chd": constants["chd"]})
        with self.assertRaises(ValueError):
            replay_mod.interpolate(np.zeros((1, 3), np.float32), {"x": constants["x"]})
        # Overflowing intermediate must raise rather than silently emit inf/nan.
        overflow = dict(constants)
        overflow["chd"] = np.array([3.0e38, 0.0, 0.0], np.float32)
        with self.assertRaises(ValueError):
            replay_mod.replay(np.array([[-3.0e38, 0.0, 0.0]], np.float32), overflow, lut)
        with self.assertRaises(ValueError):
            replay_mod.sample(np.array([[3.0e38, 0.0, 0.0]], np.float32),
                              {"lo": np.zeros(3, np.float32),
                               "inv_span": np.array([3.0e38, 1.0, 1.0], np.float32)}, lut)

    def test_curve_protocol_inv_length_and_non_decreasing_x(self):
        # inv is strictly 3*(K-1); x/y are 3*K; K=1 has empty inv.
        x = np.array([[0.0, 0.0, 0.0], [1.0, 1.0, 1.0], [2.0, 2.0, 2.0]],
                     dtype=np.float32)
        y = np.array([[0.0, 1.0, 2.0], [10.0, 11.0, 12.0], [20.0, 21.0, 22.0]],
                     dtype=np.float32)
        inv = np.full((2, 3), 1.0, dtype=np.float32)
        v = np.array([[0.5, 0.5, 0.5]], dtype=np.float32)
        got = replay_mod.interpolate(
            v, {"x": x.reshape(-1), "inv": inv.reshape(-1), "y": y.reshape(-1)})
        np.testing.assert_allclose(got, np.array([[5.0, 6.0, 7.0]], np.float32),
                                   rtol=0, atol=1e-6)
        # K*3 inv is the old wrong length and must be rejected.
        with self.assertRaises(ValueError):
            replay_mod.interpolate(
                v, {"x": x.reshape(-1), "inv": np.zeros_like(x).reshape(-1),
                    "y": y.reshape(-1)})
        with self.assertRaises(ValueError):
            replay_mod.interpolate(
                v, {"x": x.reshape(-1), "inv": np.zeros(3, np.float32),
                    "y": y.reshape(-1)})
        one = {"x": np.array([0.0, 0.0, 0.0], np.float32),
               "inv": np.array([], np.float32),
               "y": np.array([2.5, -1.0, 0.5], np.float32)}
        np.testing.assert_allclose(
            replay_mod.interpolate(np.array([[0.0, 0.0, 0.0]], np.float32), one),
            np.array([[2.5, -1.0, 0.5]], np.float32))
        with self.assertRaises(ValueError):
            replay_mod.interpolate(
                np.array([[0.0, 0.0, 0.0]], np.float32),
                {"x": one["x"], "inv": np.zeros(3, np.float32), "y": one["y"]})
        # Non-decreasing x with duplicates (double 1e-9 step rounded to FP32):
        # right-biased search chooses the right duplicate.
        xd = np.array([[0.0, 0.0, 0.0], [1.0, 1.0, 1.0],
                       [1.0 + 1e-9, 1.0 + 1e-9, 1.0 + 1e-9],
                       [2.0, 2.0, 2.0]], dtype=np.float64)
        xf = xd.astype(np.float32)
        self.assertTrue(np.all(xf[1] == xf[2]))
        yd = np.array([[0.0, 0.0, 0.0], [10.0, 10.0, 10.0],
                       [20.0, 20.0, 20.0], [40.0, 40.0, 40.0]], dtype=np.float32)
        invd = np.zeros((3, 3), dtype=np.float64)
        for i in range(3):
            dx = xd[i + 1] - xd[i]
            invd[i] = 1.0 / dx
        constants = {"x": xf.reshape(-1), "inv": invd.astype(np.float32).reshape(-1),
                     "y": yd.reshape(-1)}
        got_dup = replay_mod.interpolate(
            np.array([[1.0, 1.0, 1.0], [1.5, 1.5, 1.5]], np.float32), constants)
        np.testing.assert_allclose(got_dup[0], np.array([20.0, 20.0, 20.0], np.float32),
                                   rtol=0, atol=1e-6)
        np.testing.assert_allclose(got_dup[1], np.array([30.0, 30.0, 30.0], np.float32),
                                   rtol=0, atol=1e-5)
        # Decreasing x is outside the real non-decreasing protocol.
        with self.assertRaises(ValueError):
            replay_mod.interpolate(
                np.array([[0.5, 0.5, 0.5]], np.float32),
                {"x": np.array([0.0, 0.0, 0.0, 2.0, 2.0, 2.0, 1.0, 1.0, 1.0],
                               np.float32),
                 "inv": np.ones(6, np.float32),
                 "y": np.ones(9, np.float32)})

    def test_inv_span_must_be_positive(self):
        constants, lut = make_constants()
        neg = np.array([[-0.5, 0.2, 0.3]], np.float32)
        for span in (np.array([0.5, 0.0, 0.4], np.float32),
                     np.array([0.5, -0.1, 0.4], np.float32),
                     np.array([0.5, 0.4, -0.0], np.float32)):
            bad = dict(constants)
            bad["inv_span"] = span
            with self.assertRaises(ValueError):
                replay_mod.replay(neg, bad, lut)
            with self.assertRaises(ValueError):
                replay_mod.sample(np.array([[0.2, 0.2, 0.2]], np.float32),
                                  {"lo": constants["lo"], "inv_span": span}, lut)

    def test_stage_residuals(self):
        constants, lut = make_constants()
        neg = np.array([[-1.2, 0.4, 0.8], [0.0, 0.1, 0.2]], np.float32)
        got = replay_mod.replay(neg, constants, lut)
        same = replay_mod.stage_residuals(got, got)
        self.assertEqual(set(same), set(replay_mod.REPLAY_KEYS))
        for key, row in same.items():
            self.assertTrue(row["shape_ok"], key)
            self.assertTrue(row["exact"], key)
            self.assertEqual(row["differing_count"], 0, key)
            self.assertEqual(row["max_abs"], 0.0, key)
            self.assertTrue(row["finite"], key)
        changed = {k: v.copy() for k, v in got.items()}
        changed["paper"][0, 1] += np.float32(1e-3)
        changed["outside"][0, 0] = not changed["outside"][0, 0]
        changed["cell"][0, 2] += 1
        res = replay_mod.stage_residuals(got, changed, keys=["paper", "outside", "cell", "a"])
        self.assertAlmostEqual(res["paper"]["max_abs"], 1e-3, delta=2e-6)
        self.assertEqual(res["paper"]["differing_count"], 1)
        self.assertEqual(res["outside"]["differing_count"], 1)
        self.assertEqual(res["cell"]["differing_count"], 1)
        self.assertEqual(res["a"]["max_abs"], 0.0)
        self.assertTrue(replay_mod.residuals is replay_mod.stage_residuals)
        with self.assertRaises(ValueError):
            replay_mod.stage_residuals(got, changed, keys=["missing"])
        with self.assertRaises(ValueError):
            replay_mod.stage_residuals(got, {"unknown": np.zeros(1)})
        with self.assertRaises(ValueError):
            replay_mod.stage_residuals(got, {})
        mismatch = replay_mod.stage_residuals(got, {"paper": np.zeros((1, 3), np.float32)})
        self.assertFalse(mismatch["paper"]["shape_ok"])
        self.assertFalse(mismatch["paper"]["exact"])
        nonfinite_ref = {k: v.copy() for k, v in got.items()}
        nonfinite_ref["paper"][0, 0] = np.nan
        res = replay_mod.stage_residuals(got, nonfinite_ref, keys=["paper"])
        self.assertFalse(res["paper"]["finite"])
        self.assertIsNone(res["paper"]["max_abs"])
        empty = replay_mod.stage_residuals(
            {"paper": np.zeros((0, 3), np.float32)},
            {"paper": np.zeros((0, 3), np.float32)})
        self.assertTrue(empty["paper"]["exact"])
        self.assertEqual(empty["paper"]["max_abs"], 0.0)


if __name__ == "__main__":
    unittest.main()
