import io
import unittest

import numpy as np
import tifffile
from compare import tiff_pair


def tiff(a, icc=b"icc", orientation=1):
    f = io.BytesIO()
    tifffile.imwrite(
        f,
        a,
        photometric="rgb",
        iccprofile=icc,
        extratags=[(274, "H", 1, orientation, False)],
    )
    f.seek(0)
    return f


class OfflineTiff(unittest.TestCase):
    def setUp(self):
        self.a = np.arange(16 * 24 * 3, dtype="u2").reshape(16, 24, 3)
        self.b = 65535 - self.a

    def test_tiff(self):
        a, b = tiff_pair(tiff(self.a), tiff(self.b), (24, 16), b"icc")
        np.testing.assert_array_equal(a, self.a)
        np.testing.assert_array_equal(b, self.b)
        for bad in (
            tiff(self.b, b"bad"),
            tiff(self.b, orientation=6),
            tiff(self.b.astype("u1")),
            tiff(self.b[1:]),
            tiff(self.b, None),
        ):
            with self.assertRaises(ValueError):
                tiff_pair(tiff(self.a), bad, (24, 16), b"icc")

    def test_tiff_boundaries(self):
        tiny = self.a[:1, :1]
        for size, profile in (
            ((True, True), b"icc"),
            ((1, 1), bytearray(b"icc")),
            ((1, 1), b""),
        ):
            with self.assertRaises(ValueError):
                tiff_pair(tiff(tiny), tiff(tiny), size, profile)
        pyramid = io.BytesIO()
        with tifffile.TiffWriter(pyramid) as writer:
            writer.write(
                self.a,
                subifds=1,
                iccprofile=b"icc",
                extratags=[(274, "H", 1, 1, False)],
            )
            writer.write(self.a[::2, ::2], subfiletype=1)
        pyramid.seek(0)
        for stream in (
            pyramid,
            io.BytesIO(b"bad"),
            io.BytesIO(b"II*\x00\x00\x00\x00\x00"),
            "filename",
        ):
            with self.assertRaises(ValueError):
                tiff_pair(stream, tiff(self.b), (24, 16), b"icc")


if __name__ == "__main__":
    unittest.main()
