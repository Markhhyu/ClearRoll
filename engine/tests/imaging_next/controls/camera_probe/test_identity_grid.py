"""One synthetic grid. All corruptions below exist only in memory."""

from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import identity_grid as grid


def entry(raw, key):
    for i in range(int.from_bytes(raw[8:10], "little")):
        at = 10 + 12*i
        if int.from_bytes(raw[at:at+2], "little") == key:
            return at
    raise AssertionError(key)


class IdentityGridTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.folder = Path(tmp.name) / "grid"
        cls.report = grid.generate(cls.folder)
        cls.blobs = {p.stem: p.read_bytes() for p in cls.folder.iterdir()}

    def test_original_bytes_and_independent_replay(self):
        # Only the old synthetic byte generator is used. No sessions or decodes.
        import camera_probe
        old = camera_probe.fixture_bytes()
        self.assertEqual(self.blobs["000"], old[6])
        self.assertEqual(self.blobs["111"], old[0])
        with patch.object(grid, "make_tiff", side_effect=AssertionError("re-encoded")):
            self.assertEqual(grid.verify(self.folder), self.report)
        with self.assertRaises(FileExistsError):
            grid.generate(self.folder)

    def test_bit_order_explicit_empty_and_strip(self):
        self.assertEqual(self.report["bit_order"], [271, 272, 50708])
        self.assertEqual(len(set(self.blobs.values())), 8)
        rows = self.report["rows"]
        self.assertEqual([r["bits"] for r in rows], [f"{i:03b}" for i in range(8)])
        for i, row in enumerate(rows):
            blob = self.blobs[row["bits"]]
            expected = ("SONY" if i & 4 else "", "ILCE-7M4" if i & 2 else "",
                        "ILCE-7M4" if i & 1 else "")
            self.assertEqual((row["make"], row["model"], row["unique_camera_model"]), expected)
            for key, text in zip((271, 272, 50708), expected, strict=True):
                at = entry(blob, key)
                kind, count, offset = struct.unpack_from("<HII", blob, at+2)
                self.assertEqual((kind, count), (2, len(text)+1))
                start = offset if text else at+8
                self.assertEqual(blob[start:start+count], text.encode("ascii") + b"\0")
            self.assertEqual(row["strip_offset"], 438 + 6*(i >> 2) + 10*(i >> 1 & 1) + 10*(i & 1))
            self.assertEqual(blob[row["strip_offset"]:], self.blobs["000"][438:])

    def test_missing_duplicate_swapped_or_renamed_cases(self):
        bad = dict(self.blobs)
        del bad["010"]
        with self.assertRaises(ValueError):
            grid.assess(bad)
        bad["010"] = self.blobs["001"]
        with self.assertRaises(ValueError):
            grid.assess(bad)
        bad["001"] = self.blobs["010"]
        with self.assertRaises(ValueError):
            grid.assess(bad)
        with self.assertRaises(ValueError):
            grid.assess(dict(self.blobs, extra=self.blobs["000"]))

    def test_tags_offsets_padding_and_sensor_corruption(self):
        blob = self.blobs["110"]
        make, model, empty = (entry(blob, k) for k in (271, 272, 50708))
        text = int.from_bytes(blob[make+8:make+12], "little")
        for label, at in (
            ("missing identity", empty), ("empty type", empty+2), ("zero count", empty+4),
            ("nonzero padding", empty+9), ("make", text), ("ascii terminator", text+4),
            ("out-of-line padding", text+5), ("pointer", model+8), ("type", entry(blob, 257)+2),
            ("CFA layout", entry(blob, 33422)+9), ("strip offset", entry(blob, 273)+8),
            ("matrix", int.from_bytes(blob[entry(blob, 50721)+8:entry(blob, 50721)+12], "little")),
            ("second IFD", 322), ("sensor", -1),
        ):
            wrong = bytearray(blob)
            wrong[at] ^= 1
            with self.subTest(label=label), self.assertRaises(ValueError):
                grid.assess({**self.blobs, "110": bytes(wrong)})
        duplicate = bytearray(blob)
        struct.pack_into("<H", duplicate, model, 271)
        for wrong in (bytes(duplicate), blob[:-1], blob + b"\0"):
            with self.assertRaises(ValueError):
                grid.assess({**self.blobs, "110": wrong})

    def test_synchronised_sensor_or_metadata_drift(self):
        for at in (-1, entry(self.blobs["000"], 274)+8):
            changed = {}
            for key, blob in self.blobs.items():
                wrong = bytearray(blob)
                wrong[at] ^= 1
                changed[key] = bytes(wrong)
            with self.assertRaises(ValueError):
                grid.assess(changed)
