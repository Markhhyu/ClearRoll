"""WP-3J peak controls. Run directly with NumPy and Pillow installed."""
from io import BytesIO
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np
from PIL import Image

import hdr_peak as peak


class PeakTests(unittest.TestCase):
    def test_limit_is_inclusive_and_either_reader_can_trigger(self):
        native = np.full((12, 19, 3), 4.0)
        other = native.copy()
        self.assertFalse(peak.corrections(native, other, [3, 4, 5]))
        native[10, 0, 2] = 4.01
        other[3, 16, 0] = 4.03
        self.assertEqual(peak.corrections(native, other, [3, 4, 5]),
                         {(1, 0, 2): 1, (0, 2, 0): 1})

    def test_use_largest_excess_per_block_and_channel(self):
        a = np.zeros((8, 8, 3))
        b = a.copy()
        a[1, 1, 1] = 4.01
        b[2, 3, 1] = 4.13671875
        b[2, 3, 2] = 4.13671875
        self.assertEqual(peak.corrections(a, b, [1, 4, 8]), {(0, 0, 1): 4, (0, 0, 2): 2})

    def test_zero_floor_partial_block_and_channel_isolation(self):
        codes = np.full((11, 19, 3), 100, np.uint8)
        codes[-1, -1, 1] = 1
        before = codes.copy()
        peak.apply(codes, {(1, 2, 1): 7})
        before[8:, 16:, 1] = 93
        before[-1, -1, 1] = 0
        np.testing.assert_array_equal(codes, before)

    def test_no_progress_fails(self):
        with self.assertRaises(ValueError):
            peak.apply(np.zeros((8, 8, 3), np.uint8), {(0, 0, 2): 2})

    def test_invalid_feedback_fails(self):
        a = np.zeros((8, 8, 3))
        for b, spans in ((a[1:], [1]*3), (a * np.nan, [1]*3), (a, [1, 0, 1])):
            with self.assertRaises(ValueError):
                peak.corrections(a, b, spans)

    def test_reject_change_outside_patched_blocks(self):
        a = np.ones((12, 17, 3))
        b = a.copy()
        b[1, 8, 0] = 0
        with self.assertRaises(ValueError):
            peak.collateral(a, b, a, {(0, 0, 0)})
        with self.assertRaises(ValueError):
            peak.collateral(a, b, a, {(0, 1, 1)})
        self.assertEqual(peak.collateral(a, b, a, {(0, 1, 0)})["changed_pixels"], 1)

    def test_jpeg_reencode_preserves_other_blocks_and_components(self):
        def decode(codes):
            with BytesIO() as stream:
                Image.fromarray(codes).save(stream, "JPEG", quality=95, keep_rgb=True, subsampling=0)
                stream.seek(0)
                with Image.open(stream) as im:
                    return np.asarray(im).astype(float)

        codes = np.full((17, 23, 3), 128, np.uint8)
        codes[8:16, 16:, 2] = 132
        before = decode(codes)
        # Place just the final blue block above 4 in linear light.
        def light(values):
            return (4 + 1/64) * np.exp2((values - 129) * 5 / 255) - 1/64

        plan = peak.corrections(light(before), light(before), [5]*3)
        self.assertEqual(set(plan), {(1, 2, 2)})
        peak.apply(codes, plan)
        after = decode(codes)
        self.assertLessEqual(light(after).max(), 4)
        peak.collateral(light(before), light(after), light(after), set(plan))

    def test_attempt_budget_and_metadata_mismatch_fail_closed(self):
        pixels = np.ones((8, 8, 3), dtype=np.float32)
        trial = ({}, {(0, 0, 0): 1}, {})
        with TemporaryDirectory() as tmp, patch.object(peak, "inspect", return_value=trial):
            root = Path(tmp)
            (root / "decoded.raw").write_bytes(b"control")
            for changed, reason, attempts in ((False, "remaining", peak.MAX_RETRIES), (True, "metadata", 1)):
                measure = Mock(return_value=({}, {"changed": True} if changed else {}))
                with patch.dict(sys.modules, hdr_map_scale=SimpleNamespace(measure=measure)):
                    with self.assertRaisesRegex(ValueError, reason):
                        peak.feedback(None, root, pixels, np.full(pixels.shape, 64, np.uint8), {}, {})
                self.assertEqual(measure.call_count, attempts)

    def test_clean_image_skips_reencoding(self):
        measure = Mock()
        with patch.dict(sys.modules, hdr_map_scale=SimpleNamespace(measure=measure)):
            with patch.object(peak, "inspect", return_value=({}, {}, {})):
                result = peak.feedback(None, Path("."), None, None, {}, {})
        measure.assert_not_called()
        self.assertEqual(result["changed_pixels"], 0)

    def test_search_evaluates_the_reencoded_block(self):
        from hdr_readback import MapInfo, reconstruct

        info = MapInfo(0, 2, np.zeros(3), np.full(3, 4.0), np.ones(3),
                       np.full(3, 1/64), np.full(3, 1/64))
        base = np.full((8, 8, 3), 0.2)
        base[2, 5, 1] = 1
        codes = np.full((8, 8, 3), 128, dtype=np.uint8)
        old = reconstruct(base, codes, info, 1)
        target = np.clip(old, 0, 4)
        self.assertIsNone(peak.search_block(codes, 1, base, info, codes, old, target))
        target[2, 5, 1] = 3.0
        result = peak.search_block(codes, 1, base, info, codes, old, target)
        self.assertIsNotNone(result)
        self.assertLess(result[2, 5], 128)
        direct = peak.search_block(codes, 1, base, info, codes, old, target, single=True)
        self.assertEqual(np.count_nonzero(direct != 128), 1)
        self.assertLessEqual(np.count_nonzero(result != 128), 4)

        def loss(component):
            candidate = codes.copy()
            candidate[..., 1] = component
            decoded = peak.jpeg_trials(candidate[None])[0]
            restored = reconstruct(base, decoded, info, 1)
            self.assertLessEqual(restored.max(), 4)
            return np.abs(restored - target).sum()

        self.assertLessEqual(loss(result), loss(direct))
        self.assertTrue(np.all(codes == 128))

    def test_search_can_decline_an_impossible_limit(self):
        from hdr_readback import MapInfo

        info = MapInfo(0, 2, np.full(3, 3.0), np.full(3, 4.0), np.ones(3),
                       np.full(3, 1/64), np.full(3, 1/64))
        base = np.ones((3, 6, 3))
        codes = np.full((3, 6, 3), 255, dtype=np.uint8)
        self.assertIsNone(peak.search_block(codes, 1, base, info, codes, base * 16, base))


if __name__ == "__main__":
    unittest.main()
