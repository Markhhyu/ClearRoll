"""CPU-only tests of the pack/clamp models and the Malvar oracle."""

from __future__ import annotations

import math
import unittest

import numpy as np

import raw03a_model as model
import raw03a_synth as synth


class PackModelTest(unittest.TestCase):
    def test_boundaries_and_known_clipping(self):
        values = np.asarray([-0.5, 0.0, 1.0, 1.5, np.nan], dtype=np.float32)
        codes = model.pack_codes(values, 0, 16)
        self.assertEqual(codes.tolist(), [0, 0, 65535, 65535, 0])
        self.assertEqual(model.pack_codes(values, 1, 16).tolist(), [0, 0, 65535, 65535, 0])
        self.assertEqual(model.pack_codes(values, 3, 16).tolist(), [0, 0, 65535, 65535, 0])
        self.assertEqual(model.pack_codes(np.asarray([-1.0, 0.0], np.float32), 2, 16).tolist(),
                         [0, 0])
        # Mode 2 returns NaN for negatives; encoded16 turns that into zero.
        self.assertEqual(model.pack_codes(np.asarray([-1.0], np.float32), 2, 8).tolist(), [0])

    def test_continuous_breakpoints(self):
        # ProPhoto: 1/512 * 16 == (1/512)^(1/1.8) == 1/32.
        code = int(model.pack_codes(np.asarray([1.0 / 512.0], np.float32), 1, 16)[0])
        self.assertEqual(code, int(math.floor(0.03125 * 65535.0 + 0.5)))
        # sRGB linear segment: 12.92 * 0.001 == 0.01292.
        code = int(model.pack_codes(np.asarray([0.001], np.float32), 0, 16)[0])
        self.assertEqual(code, int(math.floor(12.92 * 0.001 * 65535.0 + 0.5)))
        # Mid value differs from a double reference by at most one code.
        mid = float(model.pack_codes(np.asarray([0.5], np.float32), 0, 16)[0])
        expected = math.floor((1.055 * 0.5 ** (1.0 / 2.4) - 0.055) * 65535.0 + 0.5)
        self.assertLessEqual(abs(mid - expected), 1)

    def test_8bit_and_12bit_quantisation(self):
        rgb = np.asarray([[0.0, 0.5, 1.0]], dtype=np.float32).reshape(1, 1, 3)
        codes16 = model.pack_codes(rgb, 0, 16)
        codes8 = model.pack_codes(rgb, 0, 8)
        self.assertEqual(int(codes8[0, 0, 0]), 0)
        self.assertEqual(int(codes8[0, 0, 2]), 255)
        for c in range(3):
            v = int(codes16[0, 0, c])
            self.assertEqual(int(codes8[0, 0, c]), (v * 255 + 32767) // 65535)

    def test_channel_counts(self):
        arr = np.asarray([[[-1.0, 2.0, 0.0], [np.nan, 1.0, 0.0]]], dtype=np.float32)
        stats = model.channel_counts(arr)
        self.assertEqual(stats["pixels"], 2)
        self.assertEqual(stats["nonfinite"], 1)
        self.assertEqual(stats["negative_pixels"], 1)
        self.assertEqual(stats["above_one_pixels"], 1)
        self.assertEqual(stats["all_zero_pixels"], 0)
        self.assertEqual(stats_zero(arr), 2)

    def test_orient_all_flips(self):
        h, w = 5, 7
        arr = np.arange(h * w).reshape(h, w)
        for flip in range(8):
            out = model.orient(arr, flip)
            out_h, out_w = (w, h) if (flip & 4) else (h, w)
            self.assertEqual(out.shape, (out_h, out_w))
            for y in range(out_h):
                for x in range(out_w):
                    sy = x if (flip & 4) else y
                    sx = y if (flip & 4) else x
                    if flip & 2:
                        sy = h - 1 - sy
                    if flip & 1:
                        sx = w - 1 - sx
                    self.assertEqual(int(out[y, x]), int(arr[sy, sx]), (flip, y, x))


def stats_zero(arr):
    return int((np.isfinite(arr) & (arr == 0)).any(axis=2).sum())


class MalvarOracleTest(unittest.TestCase):
    def test_flat_field(self):
        raw = np.full((12, 16), 10000, dtype=np.uint16)
        meta = synth.default_meta(raw, black=[0, 0, 0, 0], white=[65535] * 4)
        out = model.malvar_oracle(raw, meta, headroom=False)
        expected = np.float32(10000.0 / 65535.0)
        self.assertLessEqual(float(np.abs(out - expected).max()), 1e-6)

    def test_white_balance_compatible_clip_vs_headroom(self):
        raw = np.full((12, 16), 65535, dtype=np.uint16)
        wb = (2.0, 1.0, 1.0, 1.0)
        compat_meta = synth.default_meta(raw, wb=wb, headroom=False)
        head_meta = synth.default_meta(raw, wb=wb, headroom=True)
        compat = model.malvar_oracle(raw, compat_meta, headroom=False)
        head = model.malvar_oracle(raw, head_meta, headroom=True)
        self.assertLessEqual(float(compat.max()), 1.0 + 1e-6)
        self.assertGreater(float(head.max()), 1.5)
        # Unclipped dark pixels agree after headroom restores exposure.
        dark = np.full((12, 16), 1000, dtype=np.uint16)
        compat_dark = model.malvar_oracle(dark, synth.default_meta(dark, wb=wb, headroom=False),
                                          headroom=False)
        head_dark = model.malvar_oracle(dark, synth.default_meta(dark, wb=wb, headroom=True),
                                        headroom=True)
        self.assertLessEqual(float(np.abs(compat_dark - head_dark).max()), 1e-6)

    def test_negative_matrix_is_clamped_only_in_compatible(self):
        raw = np.empty((12, 16), dtype=np.uint16)
        for y in range(12):
            for x in range(16):
                slot = ((y & 1) << 1) | (x & 1)
                raw[y, x] = {0: 4000, 1: 12000, 2: 8000, 3: 12000}[slot]
        matrix = [[1.0, -1.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
        compat = model.malvar_oracle(raw, synth.default_meta(raw, camera_to_output=matrix),
                                     headroom=False)
        head = model.malvar_oracle(raw, synth.default_meta(raw, camera_to_output=matrix,
                                                           headroom=True), headroom=True)
        self.assertGreaterEqual(float(compat[..., 0].min()), 0.0)
        self.assertLess(float(head[..., 0].min()), -0.05)
        # The green and blue channels stay positive and agree across modes.
        self.assertLessEqual(float(np.abs(compat[..., 1] - head[..., 1]).max()), 1e-5)
        self.assertLessEqual(float(np.abs(compat[..., 2] - head[..., 2]).max()), 1e-5)

    def test_highlight_gradient_counterexample(self):
        raw = np.empty((32, 64), dtype=np.uint16)
        sample = synth.highlight_gradient()
        for y in range(32):
            for x in range(64):
                raw[y, x] = sample(x, y)
        meta = synth.default_meta(raw, black=[512] * 4, white=[65535] * 4,
                                  wb=(2.0, 1.0, 1.0, 1.0))
        compat = model.malvar_oracle(raw, meta, headroom=False)
        head = model.malvar_oracle(raw, synth.default_meta(
            raw, black=[512] * 4, white=[65535] * 4, wb=(2.0, 1.0, 1.0, 1.0),
            headroom=True), headroom=True)
        self.assertLessEqual(float(compat.max()), 1.0 + 1e-6)
        self.assertGreater(float(head.max()), 1.5)
        saturated = int((raw >= 65535).sum())
        self.assertGreater(saturated, 20)


if __name__ == "__main__":
    unittest.main()
