"""No application or customer files needed for these R-05 comparator checks."""
import copy
import json
import unittest

import numpy as np

from style_files import compare, frame, payload, q8, unique


def case():
    c = dict(w=512, h=342, window=[1601, 941, 1.75],
             cs="srgb", stats="512 × 342 sRGB 16 bit")
    params = dict(filmStock="kodak_vision3_50d", printStock="kodak_2393",
                  printBrightnessStops=.75, exposureBaselineEV=-.5,
                  exposureCompensationEV=.5, autoExposure=False)
    return dict(id="T16", paper="kodak_2393", stops=.75, stamp="OK",
                saved=dict(token={"stamp": "OK"}, raw={"params": params}),
                c=c, after=c.copy(), before2=c.copy(), complete=True, sessionOK=True,
                params=dict(id="T16", longEdge=512, quality=95, bitDepth=16,
                            format="tiff", colorSpace="sRGB"))


class Proof(unittest.TestCase):
    def test_rounding(self):
        x = np.arange(65536, dtype=np.uint32)
        np.testing.assert_array_equal(q8(x.astype(np.uint16)), (x * 255 + 32767) // 65535)

    def test_signed(self):
        a = np.zeros((1, 2, 3), np.uint16)
        b = a.copy()
        b[0, 0] = [65535, 1, 0]
        for pair in ((a, b), (b, a)):
            self.assertEqual(compare(*pair), dict(pixels=1, peak=65535, total=65536))
        with self.assertRaises(ValueError):
            compare(a, b.astype(np.uint8))

    def test_receipt(self):
        baseline = case()
        self.assertEqual(frame(baseline), (342, 512, 16))
        for path, value in [
            ("saved.token.stamp", "prior"), ("params.longEdge", 3514), ("after.cs", "p3"),
            ("before2.h", 341), ("params.bitDepth", 8), ("saved.raw.params.exposureBaselineEV", 0),
            ("saved.raw.params.printBrightnessStops", 1.75), ("sessionOK", False),
            ("saved.raw.params.printStock", "kodak_2383"), ("complete", False),
        ]:
            record = copy.deepcopy(baseline)
            slot = record
            *keys, last = path.split(".")
            for key in keys:
                slot = slot[key]
            slot[last] = value
            with self.subTest(path=path), self.assertRaises(ValueError):
                frame(record)
        with self.assertRaises(ValueError):
            json.loads('{"id":"T16","id":"T16"}', object_pairs_hook=unique)

    def test_jpeg(self):
        start, end = b"\xff\xd8", b"\xff\xdbbody\xff\xd9"
        self.assertEqual(payload(start + b"\xff\xe0\0\4xy\xff\xfe\0\3z" + end), end)
        for wrong in (start + b"\xff\xe0\x01\x01" + end, start + end[:-1]):
            with self.assertRaises(ValueError):
                payload(wrong)


if __name__ == "__main__":
    unittest.main()
