"""Synthetic files only."""
import io
import os
import struct
from pathlib import Path
import tempfile
import unittest

import numpy as np
import tifffile

import reference as ref
import slots

ICC = (Path(__file__).resolve().parents[3] / "resources/io/sRGB.icc").read_bytes()


def frame(image, profile=ICC, direction=1, pages=1):
    stream = io.BytesIO()
    with tifffile.TiffWriter(stream) as writer:
        for _ in range(pages):
            writer.write(image, photometric="rgb", iccprofile=profile,
                         metadata=None, extratags=[(274, "H", 1, direction, False)])
    return stream.getvalue()


class Intake(unittest.TestCase):
    def setUp(self):
        self.image = np.random.default_rng(211).integers(
            0, 65536, (256, 288, 3), dtype=np.uint16)

    def test_single_frame(self):
        a, info = ref.decode(frame(self.image), ICC)
        np.testing.assert_array_equal(a, self.image)
        self.assertEqual(info["icc"], "exact")
        self.assertEqual(info["size"], [288, 256])

    def test_format_veto(self):
        for data in (frame(self.image, None), frame(self.image, b"srgb"),
                     frame(self.image, direction=6), frame(self.image, pages=2),
                     frame(self.image.astype("u1")), frame(self.image // 257 * 257), frame(self.image)[:-1]):
            with self.assertRaises(ref.Reject):
                ref.decode(data, ICC)

    def test_icc(self):
        import icc
        self.assertTrue(icc.compatible(ICC, ICC))
        changed = bytearray(ICC)
        changed[80] ^= 1
        self.assertEqual(ref.profile_kind(bytes(changed), ICC), 'matrix_trc')
        for name in (b'rXYZ', b'gTRC'):
            pos = ICC.index(icc.tags(ICC)[name])
            bad = bytearray(ICC)
            bad[pos + 12] ^= 7
            self.assertFalse(icc.compatible(bytes(bad), ICC))

    def test_sampling_veto(self):
        a = self.image
        for b in (a[::-1], np.roll(a, 1, axis=1), a[1:]):
            self.assertNotEqual(ref.compare_field(a, b, "exact")["field"], "screened")
        shifted = a.copy()
        shifted[:85, :96] = np.roll(a[:85, :96], 1, axis=1)
        self.assertIn(0, ref.compare_field(a, shifted, "exact")["excluded"])
        self.assertEqual(ref.compare_field(a, a, "grid_only")["field"], "profile_unconfirmed")
        small = a[:191, :191]
        self.assertEqual(ref.compare_field(small, small, "exact")["field"],
                         "insufficient_for_local_grid")

    def test_legacy_and_malformed_profile(self):
        import icc
        legacy = bytearray(ICC)
        legacy[8] = 2
        pos = ICC.index(icc.tags(ICC)[b"wtpt"])
        struct.pack_into(">iii", legacy, pos + 8, 62290, 65536, 71358)
        self.assertTrue(icc.compatible(bytes(legacy), ICC))
        legacy[8] = 4
        self.assertFalse(icc.compatible(bytes(legacy), ICC))
        trc = icc.tags(ICC)[b"rTRC"]
        for bad in (trc + bytes(4), trc[:-1], trc[:10] + b"xx" + trc[12:]):
            with self.assertRaises(ValueError):
                icc.transfer(bad, np.arange(10))

    def test_compression_and_failed_provider(self):
        def broken(*_):
            raise ref.Reject("internal_icc")

        stream = io.BytesIO()
        tifffile.imwrite(stream, self.image, tile=(32, 32), photometric="rgb", iccprofile=ICC,
                         compression="deflate", extratags=[(274, "H", 1, 1, False)])
        data = stream.getvalue()
        np.testing.assert_array_equal(ref.decode(data, ICC)[0], self.image)
        with tifffile.TiffFile(io.BytesIO(data)) as tif:
            offset = tif.pages[0].dataoffsets[0]
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp) / "CaptureOne" / "Neutral"
            folder.mkdir(parents=True)
            for key in ("S01", "S02"):
                path = folder / (key + ".tif")
                buf = bytearray(data)
                if key == "S01":
                    buf[offset] ^= 1
                path.write_bytes(buf)
                os.utime(path, (1700000000, 1700000000))
            self.assertEqual(ref.complete(str(path)), data)
            rows = ref.scan(Path(temp), "Neutral", ICC, broken)
            self.assertEqual(rows["S01"]["CaptureOne"]["status"], "unreadable_or_codec")
            self.assertEqual(rows["S02"]["CaptureOne"]["PV1"]["field"],
                             "internal_reference_rejected")
            report = slots.checked_batch("Neutral", rows)
            self.assertEqual(report["states"]["S02"]["CaptureOne"], "DEFERRED_EXTERNAL")
            for key in ("rank_order", "best_app", "local"):
                rows["S02"]["CaptureOne"]["levels"][key] = 1 if key != "local" else "x.tif"
                with self.assertRaises(ValueError):
                    slots.checked_batch("Neutral", rows)
                del rows["S02"]["CaptureOne"]["levels"][key]

    def test_intake(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            folder = root / "DxO" / "Default"
            folder.mkdir(parents=True)
            path = folder / "S01.tiff"
            data = frame(self.image)
            path.write_bytes(data)
            with self.assertRaisesRegex(ref.Reject, "unfinished"):
                ref.complete(path)
            os.utime(path, (1700000000, 1700000000))
            result = ref.scan(root, "Default", ICC, lambda *_: self.image)
            row = result["S01"]["DxO"]
            self.assertEqual(row["status"], "decoded")
            for pv in ("PV1", "PV2"):
                self.assertEqual(row[pv]["field"], "screened")
            self.assertEqual(result["S02"]["DxO"]["status"], "missing")
            self.assertEqual(ref.scan(root, "Neutral", ICC)["S01"]["DxO"]["status"], "missing")
            (folder / "S01.tif").write_bytes(data)
            self.assertEqual(ref.scan(root, "Default", ICC)["S01"]["DxO"]["status"], "duplicate")
            self.assertEqual(path.read_bytes(), data)

    def test_path_veto(self):
        with self.assertRaises(ref.Reject):
            ref.local(Path("a") / ".." / "b")
        with self.assertRaises(ref.Reject):
            ref.inspect(Path("."), "DxO", "..", "S01", ICC)


if __name__ == "__main__":
    unittest.main()
