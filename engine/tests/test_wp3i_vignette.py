"""Run with the optional NumPy and tifffile environment used by wp3i_vignette."""
from pathlib import Path
import tempfile
import unittest

import numpy as np
import tifffile

import wp3i_vignette as test


class VignetteTests(unittest.TestCase):
    def test_rg_gb_and_list3(self):
        mosaic = np.full((48, 64), 12000, dtype="<u2")
        with tempfile.TemporaryDirectory() as tmp:
            clean, shaded, header = test.make_pair(Path(tmp), mosaic)
            self.assertEqual(header, "0000000100000003010300000000000000000038")
            with tifffile.TiffFile(clean) as image:
                self.assertNotIn(51022, image.pages[0].tags)
                np.testing.assert_array_equal(image.pages[0].asarray(), mosaic)
            with tifffile.TiffFile(shaded) as image:
                page = image.pages[0]
                self.assertEqual(bytes(page.tags[51022].value[:20]).hex(), header)
                pixels = page.asarray()
                self.assertGreater(pixels[24, 32], pixels[0, 0])
                self.assertEqual(pixels[0, 0], pixels[-1, -1])
            with self.assertRaises(ValueError):
                test.fixture.write_dng(clean, rggb16=b"bad")

    def test_spatial_residual_is_not_brightness(self):
        flat = np.full((32, 40, 3), 0.5)
        shaded = flat.copy()
        shaded[:5] *= 0.7
        result = test.measure(shaded, flat * 0.5, None)
        self.assertGreater(result["before_rmse"], 0)
        self.assertEqual(result["after_rmse"], 0)
        controlled = test.measure(shaded, flat * 0.5, flat)
        self.assertGreater(controlled["after_rmse"], controlled["before_rmse"])

    def test_reject_degenerate_inputs(self):
        flat = np.full((12, 12, 3), 0.5)
        for invalid in (flat[:2], flat * 0, flat * 2):
            with self.assertRaises(ValueError):
                test.measure(flat, invalid, None)


if __name__ == "__main__":
    unittest.main()
