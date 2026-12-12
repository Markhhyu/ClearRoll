"""Offline controls for the HDR peak stress experiment."""
import unittest

import numpy as np

import hdr_peak as peak
import hdr_peak_stress as stress


class StressTests(unittest.TestCase):
    def test_chart_runs_through_all_block_phases(self):
        charts = [stress.edge_chart(i) for i in range(8)]
        self.assertEqual(len({a.tobytes() for a in charts}), 8)
        for phase, chart in enumerate(charts):
            self.assertEqual(chart.shape, (65, 97, 3))
            self.assertEqual(chart.dtype, np.float32)
            self.assertGreater(chart.max(), 4)
            self.assertLess(chart.min(), 1)
            self.assertEqual(chart[0, :, 0].argmax() % 8, phase)
            self.assertTrue(np.isfinite(chart).all())

    def test_sdr_base_has_required_metadata(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from PIL import Image, JpegImagePlugin

        with TemporaryDirectory() as folder:
            path = Path(folder) / "base.jpg"
            stress.write_base(path, stress.edge_chart(0))
            with Image.open(path) as image:
                self.assertTrue(image.info["exif"] and image.info["icc_profile"])
                self.assertEqual(image.size, (97, 65))
                self.assertEqual(JpegImagePlugin.get_sampling(image), 0)

    def test_overflow_partition_on_each_side_of_limit(self):
        target = np.zeros((2, 3, 3), dtype=np.float32)
        target[0, 0, 0] = 4.5
        target[0, 1, 2] = 5
        target[0, 2, 0] = 4
        actual = target.copy()
        actual[0, 0, 0] = 4
        actual[0, 2, 1] = 4.1
        actual[1, 0] = 6
        summary = stress.overflow(target, actual)
        self.assertEqual(summary["source_over"], 2)
        self.assertEqual(summary["both_over"], 1)
        self.assertEqual(summary["decode_only"], 2)

    def test_quality_uses_same_reference_for_all_methods(self):
        target = np.array([[[8, 0, -2], [3, 3, 3]]], dtype=float)
        before = np.array([[[5, 0, 0], [3, 3, 3]]], dtype=float)
        after = np.array([[[4, 0, 0], [2, 2, 2]]], dtype=float)
        stats = stress.quality(target, before, after)
        self.assertEqual(stats["l1_delta"], 2)
        self.assertEqual(stats["improved_pixels"], 1)
        self.assertEqual(stats["worsened_pixels"], 1)

    def test_mixed_changes_count_once_per_pixel(self):
        target = np.ones((1, 2, 3))
        a = target.copy()
        b = target.copy()
        a[0, 0] = [3, 3, 1]
        b[0, 0] = [1, 1, 2]
        stats = stress.quality(target, a, b)
        self.assertEqual(stats["worsened_pixels"], 0)
        self.assertEqual(stats["improved_pixels"], 1)
        self.assertEqual(stats["l1_delta"], -3)

    def test_saturated_jpeg_retry_must_move_the_decoded_code(self):
        # Q95 rounds this peak back up to 255 after several one-code changes.
        codes = np.zeros((8, 8, 3), dtype=np.uint8)
        codes[..., 0] = [
            [97, 143, 84, 249, 129, 62, 242, 35], [242, 183, 22, 239, 106, 72, 57, 138],
            [97, 220, 91, 110, 26, 255, 61, 146], [31, 251, 145, 202, 182, 82, 45, 33],
            [225, 230, 168, 26, 186, 219, 179, 82], [185, 245, 132, 241, 94, 154, 81, 192],
            [67, 136, 145, 28, 209, 186, 33, 227], [118, 143, 108, 108, 190, 72, 112, 79],
        ]
        native = np.ones_like(codes, dtype=float)
        native[2, 5, 0] = 4.00390625
        other = np.minimum(native, 4)
        plan = peak.corrections(native, other, [4]*3)
        self.assertEqual(plan, {(0, 0, 0): 1})
        peak.apply(codes, plan)
        stored = peak.jpeg_trials(codes[None])[0]
        self.assertEqual(stored[2, 5, 0], 255)
        amount = peak.retry_step(codes, 0, stored, native, other, 4)
        self.assertGreater(amount, 1)
        peak.apply(codes, {(0, 0, 0): amount})
        self.assertLess(peak.jpeg_trials(codes[None])[0, 2, 5, 0], 255)

    def test_partial_block_retry_protects_both_readers(self):
        codes = np.full((3, 7, 3), 128, dtype=np.uint8)
        a = np.ones_like(codes, dtype=float)
        b = a.copy()
        a[0, 0, 1], b[-1, -1, 1] = 4.01, 4.2
        amount = peak.retry_step(codes, 1, codes, a, b, 4)
        self.assertEqual(amount, 5)
        self.assertTrue((codes == 128).all())

    def test_invalid_planes_fail(self):
        target = np.zeros((3, 3, 3))
        for bad in (target[0], target * np.nan):
            with self.assertRaises(ValueError):
                stress.overflow(target, bad)
            with self.assertRaises(ValueError):
                stress.quality(target, bad, target)


if __name__ == "__main__":
    unittest.main()
