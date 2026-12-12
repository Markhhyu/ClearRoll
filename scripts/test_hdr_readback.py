"""Small deterministic fixtures for the independent WP-3J JPEG readback."""
from io import BytesIO
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest

import numpy as np
from PIL import Image, ImageCms

from hdr_readback import measure, parse_map, reconstruct

VERSION = bytes(4)
WHITE = struct.pack(">IIII", 0, 1, 2, 1)
# Each colour channel covers -1..+2 stops with gamma 1 and two zero offsets.
CHANNEL = struct.pack(">iIiIIIIIII", -1, 1, 2, 1, 1, 1, 0, 1, 0, 1)
METADATA = VERSION + b"\xc0" + WHITE + CHANNEL * 3


def app2(data):
    return b"\xff\xe2" + struct.pack(">H", len(data) + 2) + data


def jpeg(level, metadata, **options):
    data = BytesIO()
    packet = app2(b"urn:iso:std:iso:ts:21496:-1\0" + metadata)
    Image.new("RGB", (17, 131), level if isinstance(level, tuple) else (level,) * 3).save(
        data, "JPEG", quality=100, subsampling=0, extra=packet, **options)
    return data.getvalue()


def pair(rgb=True, meta=METADATA, level=255):
    # Build a two-entry MP index. Its offsets are relative to the TIFF header
    # after SOI, APP2, segment length and the MPF identifier (10 bytes).
    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    base = jpeg(188, VERSION, icc_profile=profile)
    gain = jpeg(level, meta, keep_rgb=rgb)
    index = (b"MPF\0II*\0" + struct.pack("<IH", 8, 3)
             + struct.pack("<HHI4s", 0xB000, 7, 4, b"0100")
             + struct.pack("<HHII", 0xB001, 4, 1, 2)
             + struct.pack("<HHII", 0xB002, 7, 32, 50) + bytes(4))
    size = len(base) + len(app2(index + bytes(32)))
    entries = struct.pack("<III4xIII4x", 0x30000, size, 0, 0, len(gain), size - 10)
    return base[:2] + app2(index + entries) + base[2:] + gain


class ReadbackTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "pair.jpg"

    def test_real_jpegs_and_partial_display_boost(self):
        gray = ((188 / 255 + 0.055) / 1.055) ** 2.4
        for rgb in (True, False):
            self.path.write_bytes(pair(rgb))
            for boost in (1, 2, 4, 8):
                with self.subTest(rgb=rgb, boost=boost):
                    result = measure(self.path, boost)
                    self.assertEqual(result["gain_encoding"], "RGB" if rgb else "YCbCr")
                    self.assertAlmostEqual(result["peak"], gray * min(boost, 4), places=5)
                    self.assertEqual(result["above_white_pixels"], 0 if boost == 1 else 17 * 131)

    def test_rgb_channels_stay_in_order(self):
        self.path.write_bytes(pair(level=(0, 85, 255)))
        target = self.path.with_suffix(".f32")
        gray = ((188 / 255 + 0.055) / 1.055) ** 2.4
        expected = np.array([0.5, 1, 4], dtype="<f4") * gray
        np.tile(expected, (131, 17, 1)).tofile(target)
        self.assertLess(measure(self.path, target=target)["target"]["maximum"], 1e-6)
        with self.assertRaises(ValueError):
            measure(self.path, 2, target=target)

    def test_distinct_channels_signed_ratios_gamma_and_offsets(self):
        nonlinear = struct.pack(">iIiIIIIIII", -1, 2, 3, 2, 2, 1, 1, 4, 1, 8)
        info = parse_map(VERSION + b"\xc0" + WHITE + CHANNEL + nonlinear + CHANNEL)
        codes = np.array([0, 64, 255], dtype=np.uint8)
        expected = [0.5, 1.25 * 2 ** (-0.5 + 2 * (64 / 255) ** 0.5) - 0.125, 4.0]
        np.testing.assert_allclose(reconstruct(np.ones(3), codes, info, 1), expected, rtol=1e-6)

    def test_invalid_profile_is_not_a_successful_sdr_fallback(self):
        self.path.write_bytes(jpeg(188, VERSION))
        with self.assertRaises(ValueError):
            measure(self.path)
        for bad in (METADATA[:-1], VERSION + b"\x40" + METADATA[5:],
                    METADATA[:9] + bytes(4) + METADATA[13:],
                    METADATA[:37] + bytes(4) + METADATA[41:]):
            self.path.write_bytes(pair(meta=bad))
            with self.assertRaises(ValueError):
                measure(self.path)

    def test_comparison_data_cannot_drive_reconstruction(self):
        self.path.write_bytes(pair())
        raw = self.path.with_suffix(".raw")
        raw.write_bytes(bytes(17 * 131 * 8))
        result = measure(self.path, control=raw)
        self.assertGreater(result["peak"], 2)
        self.assertEqual(result["control"]["maximum"], result["peak"])
        raw.write_bytes(b"short")
        with self.assertRaises(ValueError):
            measure(self.path, control=raw)
        with self.assertRaises(ValueError):
            measure(self.path, float("nan"))


if __name__ == "__main__":
    unittest.main()
