"""Synthetic counterexamples for the edge proof reader. No camera images."""
import copy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

from edge_files import capture, edge_diff


def sample():
    shot = dict(w=1024, h=128, cs="srgb", window=[1500, 900, 1], stats="1024 × 128 sRGB 8 bit")
    return dict(id="A8", params=dict(id="A8", format="tiff", bitDepth=8, longEdge=1024,
                colorSpace="sRGB", quality=95, instantFrame=False),
                complete=True, sessionOK=True, c=shot, before2=shot.copy(), after=shot.copy())


class Edge(unittest.TestCase):
    def test_outer_vs_center(self):
        a = np.zeros((21, 25, 3), dtype=np.uint16)
        b = a.copy()
        b[3, 6, 0] = 65535
        b[4, 5, 1:] = 1
        b[-1, -1, 2] = 17
        self.assertEqual(edge_diff(a, b),
                         dict(pixels=3, core=1, core_peak=1, outer=2, total=65554, peak=65535))
        self.assertEqual(edge_diff(b, a), edge_diff(a, b))

    def test_reject_unbound_metadata(self):
        case = sample()
        for section, key, bad in [
            ("params", "format", "jpeg"), ("params", "longEdge", 512),
            ("params", "bitDepth", 16), ("params", "instantFrame", True),
            ("c", "cs", "display-p3"), ("c", "stats", "1024 × 128 → 512 × 64 sRGB 8 bit"),
        ]:
            with self.subTest(section=section, key=key):
                c = copy.deepcopy(case)
                c[section][key] = bad
                with self.assertRaises(ValueError):
                    capture(Path("."), c, b"")

    def test_three_captures(self):
        with TemporaryDirectory() as scratch:
            root = Path(scratch)
            (root / "A8").mkdir()
            (root / "A8" / "output.tif").touch()
            a = np.full((128, 1024, 4), 255, dtype=np.uint8)
            a[2, 2, 1] = 0
            for extension in ("rgba", "second", "after"):
                a.tofile(root / f"A8.{extension}")
            case = sample()
            with patch("edge_files.read_file", return_value=a[:, :, :3]):
                proof, rgb = capture(root, case, b"")
                np.testing.assert_array_equal(proof, rgb)
                for extension in ("second", "after"):
                    path = root / f"A8.{extension}"
                    bad = a.copy()
                    bad[0, 0, 0] -= 1
                    bad.tofile(path)
                    with self.assertRaisesRegex(ValueError, "unstable proof pixels"):
                        capture(root, case, b"")
                    a.tofile(path)
                case["after"]["window"] = [1500, 900, 2]
                with self.assertRaisesRegex(ValueError, "unstable proof settings"):
                    capture(root, case, b"")
                case["after"] = case["c"].copy()
                (root / "A8" / "unexpected.tif").touch()
                with self.assertRaises(ValueError):
                    capture(root, case, b"")


if __name__ == "__main__":
    unittest.main()
