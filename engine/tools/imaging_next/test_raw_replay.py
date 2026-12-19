"""Safety controls for private RAW comparisons. Synthetic bytes only."""

import hashlib
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest

from raw_replay import compare, rgb_digest, validate_preview


def fixture(icc=b"abcd", depth=16, strip=b"abcdef", height=1, overlap=False, orientation=1, planar=1, predictor=1):
    offset = 8 + 2 + 13 * 12 + 4
    profile = icc + bytes(12) + b"RGB " + bytes(16) + b"acsp" + bytes(88)
    table = offset + 6 + len(profile)
    start = table + (16 if height == 2 else 0)
    fields = ((256, 4, 1, 1), (257, 4, 1, height), (258, 3, 3, offset),
              (259, 3, 1, 1), (262, 3, 1, 2), (273, 4, height, table),
              (277, 3, 1, 3), (278, 4, 1, 1), (279, 4, height, 6 if height == 1 else table + 8),
              (274, 3, 1, orientation), (284, 3, 1, planar), (317, 3, 1, predictor),
              (34675, 7, len(profile), offset + 6))
    extra = struct.pack("<IIII", start, start if overlap else start + 6, 6, 6) if height == 2 else b""
    return (struct.pack("<2sHIH", b"II", 42, 8, len(fields))
            + b"".join(struct.pack("<HHII", *f) for f in fields)
            + struct.pack("<IHHH", 0, depth, depth, depth) + profile + extra + strip)


class RawReplayTests(unittest.TestCase):
    def test_strip(self):
        with TemporaryDirectory() as tmp:
            f = Path(tmp) / "test.tif"
            for icc in (b"abcd", b"1234"):
                f.write_bytes(fixture(icc=icc))
                self.assertEqual(rgb_digest(f, 1, 1)[0], hashlib.sha256(b"abcdef").hexdigest())
            f.write_bytes(fixture(strip=b"abcdeg"))
            self.assertNotEqual(rgb_digest(f, 1, 1)[0], hashlib.sha256(b"abcdef").hexdigest())

    def test_multiple_strips(self):
        with TemporaryDirectory() as tmp:
            f = Path(tmp) / "test.tif"
            pixels = b"012345abcdef"
            f.write_bytes(fixture(height=2, strip=pixels))
            self.assertEqual(rgb_digest(f, 1, 2)[0], hashlib.sha256(pixels).hexdigest())
            f.write_bytes(fixture(height=2, strip=pixels, overlap=True))
            with self.assertRaises(ValueError):
                rgb_digest(f, 1, 2)

    def test_invalid_tiff(self):
        with TemporaryDirectory() as tmp:
            f = Path(tmp) / "test.tif"
            for data in (fixture(depth=8), fixture()[:-1], b"not a TIFF", fixture(orientation=6),
                         fixture(planar=2), fixture(predictor=2), fixture().replace(
                             struct.pack("<HH", 274, 3), struct.pack("<HH", 284, 3))):
                f.write_bytes(data)
                with self.assertRaises(ValueError):
                    rgb_digest(f, 1, 1)
            f.write_bytes(fixture())
            with self.assertRaises(ValueError):
                rgb_digest(f, 2, 1)

    def test_preview_contract(self):
        image = dict(width=1200, height=8, format="rgba16", row_bytes=9600, color_space="sRGB", processed=True)
        frame = dict(image=image, process_version=2, print_cached=False, tier="full")
        pixels = bytes(1200 * 8 * 8)
        self.assertEqual(validate_preview(frame, pixels, False, (2400, 16)), [1200, 8])
        for changed in (dict(row_bytes=4800), dict(format="rgba8"), dict(processed=False),
                        dict(color_space="Display P3"), dict(width=8, height=1200, row_bytes=64)):
            with self.assertRaises(ValueError):
                validate_preview(dict(frame, image={**image, **changed}), pixels, False, (2400, 16))

    def test_mismatch(self):
        row = dict(input_sha256="input", size=[1, 1], preview_size=[1, 1], preview="a", alternate="b", rgb16="c", icc="profile")
        compare([row], [dict(row, ms={"export": 500})])
        for key in row:
            with self.assertRaisesRegex(ValueError, key):
                compare([row], [{**row, key: None}])
        for a, b in (([], []), ([row], []), ([row], [row, row])):
            with self.assertRaises(ValueError):
                compare(a, b)


if __name__ == "__main__":
    unittest.main()
