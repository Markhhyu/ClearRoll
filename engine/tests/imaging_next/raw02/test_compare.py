"""Synthetic only. No image paths or external readers needed."""

import struct
import unittest
import zlib

import numpy as np
from compare import panel, regions, surfaces


class Comparison(unittest.TestCase):
    def setUp(self):
        self.a = np.arange(16 * 24 * 3, dtype="u2").reshape(16, 24, 3)
        self.b = 65535 - self.a

    def test_threshold_and_rounding(self):
        e = np.zeros((129, 1, 3), "u2")
        v = e.copy()
        e[-1] = [128, 129, 65535]
        v[0] = [513, 513, 513]
        v[1] = [514, 0, 514]
        p = e.astype("u1")
        p[-1] = [0, 1, 255]
        row = surfaces(v, p, e, (1, 129))
        self.assertEqual(
            row,
            {
                "pixels": 129,
                "l1": 3 * 513 + 2 * 514 + 257 + 65535,
                "over": 2,
                "peak": 65535,
                "proof_peak": 0,
            },
        )
        p[-1, 0, 0] = 7
        self.assertEqual(surfaces(e, p, e, (1, 129))["proof_peak"], 7)

    def test_geometry(self):
        for view in (self.a[:, :-1], self.a.astype("u1"), self.a[:, :, 0]):
            with self.assertRaises(ValueError):
                surfaces(view, self.a.astype("u1"), self.a, (24, 16))
        with self.assertRaises(ValueError):
            regions(self.a, 16)
        with self.assertRaises(ValueError):
            panel(self.a, self.b, (19, 0, 6))

    def test_five_boxes(self):
        boxes = regions(self.a, 8)
        self.assertEqual(len({v[:2] for v in boxes.values()}), 5)
        self.assertEqual(boxes, regions(self.a.copy(), 8))

    def test_png_native(self):
        data = panel(self.a, self.b, (3, 4, 8))
        self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
        pos = 8
        chunks = {}
        while pos < len(data):
            n, key = struct.unpack_from(">I4s", data, pos)
            chunk = data[pos + 8 : pos + 8 + n]
            self.assertEqual(
                zlib.crc32(key + chunk), struct.unpack_from(">I", data, pos + 8 + n)[0]
            )
            chunks[key] = chunk
            pos += 12 + n
        self.assertEqual(
            struct.unpack(">IIBBBBB", chunks[b"IHDR"]), (16, 8, 16, 2, 0, 0, 0)
        )
        self.assertEqual(list(chunks), [b"IHDR", b"IDAT", b"IEND"])
        raw = zlib.decompress(chunks[b"IDAT"])
        rows = np.frombuffer(raw, "u1").reshape(8, 97)
        self.assertFalse(rows[:, 0].any())
        pair = rows[:, 1:].copy().view(">u2").reshape(8, 16, 3)
        np.testing.assert_array_equal(pair[:, :8], self.a[4:12, 3:11])
        np.testing.assert_array_equal(pair[:, 8:], self.b[4:12, 3:11])

    def test_plain_arrays_and_integer_size(self):
        class SubArray(np.ndarray):
            pass

        for v in (self.a.view(SubArray), np.ma.array(self.a, mask=True)):
            with self.assertRaises(ValueError):
                surfaces(v, self.a.astype("u1"), self.a, (24, 16))
            with self.assertRaises(ValueError):
                panel(v, self.a, (0, 0, 4))
            with self.assertRaises(ValueError):
                regions(v, 8)
        a = self.a[:1, :1]
        for size in ((True, True), (1.0, 1.0), [1], None):
            with self.assertRaises(ValueError):
                surfaces(a, a.astype("u1"), a, size)

    def test_panel8(self):
        a, b = self.a.astype("u1"), self.b.astype("u1")
        data = panel(a, b, (2, 3, 5))
        self.assertEqual(data[24], 8)
        n = struct.unpack_from(">I", data, 33)[0]
        scan = zlib.decompress(data[41 : 41 + n])
        self.assertEqual(
            scan,
            b"".join(
                b"\0" + x.tobytes() + y.tobytes()
                for x, y in zip(a[3:8, 2:7], b[3:8, 2:7])
            ),
        )
        with self.assertRaises(ValueError):
            panel(a, self.b, (0, 0, 5))


if __name__ == "__main__":
    unittest.main()
