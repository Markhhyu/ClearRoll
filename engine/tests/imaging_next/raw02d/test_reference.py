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

    def test_regression(self):
        import regression as reg
        self.assertFalse(set(reg.NEW.values()) & set(reg.SEEN.values()))
        self.assertEqual(len(set(reg.SEEN.values())), 8)
        self.assertEqual(len(set(reg.schedule())), 203)
        a = dict(light=.5, chroma=.03, hue=359)
        small = reg.colour_guard(dict(a, hue=1), a, a)
        self.assertAlmostEqual(small["ab"], .06 * np.sin(np.pi / 180))
        self.assertFalse(small["veto"])
        for changed in (dict(a, light=.525), dict(a, chroma=.037), dict(a, hue=None)):
            self.assertTrue(reg.colour_guard(changed, a, a)["veto"])
        self.assertTrue(reg.colour_guard(dict(a, chroma=.014), a, a)["low"])

    def test_grouped_regression(self):
        import regression as reg
        import diagnostics
        image = np.full((512, 512, 3), [8000, 3000, 2000], dtype=np.uint16)
        boxes = dict.fromkeys(("warm", "light", "detail", "dark", "contrast"), (0, 0, 512, 0))
        base = diagnostics.measure(image, image, image, boxes)
        rows = {}
        for frame, mode, arm in reg.schedule():
            new = 0
            if mode == "none" and frame == "S01":
                new = 300 if arm == "A" else 120
            rows[frame, mode, arm] = dict(base, new=new, black=new)
        by_key = {(r["split"], r["mode"], r["arm"]): r for r in reg.findings(rows)}
        self.assertEqual(by_key["seen", "none", "A"]["frames"]["S01"]["flags"], [])
        self.assertEqual(by_key["seen", "neg", "D2"]["groups"], 3)
        self.assertEqual(by_key["new", "neg", "D2"]["groups"], 1)
        result = by_key["seen", "none", "D2"]
        self.assertIn("anchor", result["frames"]["S01"]["flags"])
        self.assertEqual(result["frame_reductions"], 1)
        self.assertEqual(result["reductions"], 1)
        self.assertAlmostEqual(result["new_rate"], 120 / 512**2 / 3 / 8)

    def test_format_veto(self):
        for data in (frame(self.image, None), frame(self.image, b"srgb"),
                     frame(self.image, direction=6), frame(self.image, pages=2),
                     frame(self.image.astype("u1")), frame(self.image // 257 * 257), frame(self.image)[:-1]):
            with self.assertRaises(ref.Reject):
                ref.decode(data, ICC)

    def test_native_geometry(self):
        import observation
        rng = np.random.default_rng(76)
        image = rng.integers(0, 65536, (390, 480, 3), dtype=np.uint16)
        ref_image = np.pad(image, ((8, 8), (10, 10), (0, 0)))
        aligned = observation.geometry(ref_image, image)
        self.assertTrue(aligned["upright_support"])
        self.assertFalse(aligned["same_size"] or aligned["pixel_comparison"])
        self.assertTrue(all(c["supported"] and c["dx"] == c["dy"] == 0
                            for c in aligned["cells"]))
        shifted = observation.geometry(ref_image, np.roll(image, 8, axis=1))
        self.assertTrue(all(c["dx"] == 8 for c in shifted["cells"]))
        self.assertFalse(observation.geometry(ref_image, image[::-1])["upright_support"])
        self.assertEqual(observation.distribution(image)["pixels"], 390 * 480)

    def test_observation_is_separate_and_bounded(self):
        def sample(thumb=None, orientation=True, profile=ICC):
            buf = io.BytesIO()
            with tifffile.TiffWriter(buf) as writer:
                writer.write(self.image, photometric="rgb", metadata=None, iccprofile=profile,
                             extratags=[(274, "H", 1, 1, False)] if orientation else [])
                if thumb is not None:
                    writer.write(thumb, photometric="rgb", metadata=None)
            return buf.getvalue()

        mini = self.image[::8, ::8].astype("u1")
        for data, app, flag in [(sample(mini), "CaptureOne", "extra_pages_thumbnail_only"),
                                (sample(orientation=False), "Lightroom",
                                 "orientation_tag_omitted_assumed_1")]:
            with self.assertRaises(ref.Reject):
                ref.decode(data, ICC)
            a, info = ref.observe_default(data, ICC, app, (280, 308))
            np.testing.assert_array_equal(self.image, a)
            self.assertTrue(info[flag])
            self.assertFalse(info["pixel_comparison"] or info["same_size"])
            self.assertEqual(info["status"], "DEFERRED_EXTERNAL")
            with self.assertRaises(ref.Reject):
                ref.observe_default(data, ICC, app, (308, 280))
        for data in (frame(self.image, pages=2), frame(self.image, direction=6),
                     sample(orientation=False), sample(mini, profile=None),
                     sample(self.image.astype("u1")), sample(self.image[::8, ::8]),
                     sample(mini)[:-1]):
            with self.assertRaises(ref.Reject):
                ref.observe_default(data, ICC, "DxO", (280, 308))

    def test_dxo_exif_only(self):
        stream = io.BytesIO()
        tifffile.imwrite(stream, self.image, photometric="rgb", byteorder="<", metadata=None,
                         extratags=[(274, "H", 1, 1, False), (65000, "I", 1, 1, False)])
        # Replace a placeholder entry with an EXIF pointer to a one-tag IFD.
        blob = bytearray(stream.getvalue())
        pos = blob.index(struct.pack("<HHII", 65000, 4, 1, 1))
        struct.pack_into("<HHII", blob, pos, 34665, 4, 1, len(blob))
        for space in (1, 65535):
            data = blob + struct.pack("<HHHIIII", 1, 40961, 3, 1, space, 0, 0)
            with self.assertRaises(ref.Reject):
                ref.decode(data, ICC)
            if space == 1:
                a, info = ref.observe_default(data, ICC, "DxO", (280, 308))
                self.assertEqual(info["icc"], "icc_missing_exif_srgb_only")
                np.testing.assert_array_equal(a, self.image)
            else:
                with self.assertRaises(ref.Reject):
                    ref.observe_default(data, ICC, "DxO", (280, 308))

    def test_stray_tiff_names(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory) / "DxO" / "Default"
            folder.mkdir(parents=True)
            for name in ("S01_DxO.tif", "S02.tiff", "S13.tif", "S01_copy.tiff", "extra.txt"):
                (folder / name).touch()
            self.assertEqual(ref.stray_tiff_count(Path(directory), "DxO", "Default"), 2)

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

    def test_dxo_default_alias_is_one_to_one(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            data = frame(self.image)
            for app, batch in (("DxO", "Default"), ("DxO", "Neutral"), ("CaptureOne", "Default")):
                folder = root / app / batch
                folder.mkdir(parents=True)
                for name in ("S12_DxO.tif", "S01_DxO.tiff", "S03_DxO_1.tif", "S2_DxO.tif"):
                    path = folder / name
                    path.write_bytes(data)
                    os.utime(path, (1700000000, 1700000000))
                allowed = (app, batch) == ("DxO", "Default")
                for key in ("S01", "S02", "S03", "S12"):
                    if allowed and key in ("S01", "S12"):
                        np.testing.assert_array_equal(ref.inspect(root, app, batch, key, ICC)[0], self.image)
                    else:
                        with self.assertRaisesRegex(ref.Reject, "missing"):
                            ref.inspect(root, app, batch, key, ICC)
            for name in ("S01.tif", "S12_DxO.tiff"):
                (root / "DxO" / "Default" / name).write_bytes(data)
                with self.assertRaisesRegex(ref.Reject, "duplicate"):
                    ref.inspect(root, "DxO", "Default", name[:3], ICC)

    def test_path_veto(self):
        with self.assertRaises(ref.Reject):
            ref.local(Path("a") / ".." / "b")
        with self.assertRaises(ref.Reject):
            ref.inspect(Path("."), "DxO", "..", "S01", ICC)


if __name__ == "__main__":
    unittest.main()
