"""CPU tests for the RAW-03C synthetic DNG fixtures."""

from __future__ import annotations

import json
import struct
import tempfile
import unittest
from pathlib import Path

import numpy as np

import raw03c_synth as synth


def read_ifd(path: Path) -> dict[int, tuple[int, int, int]]:
    data = path.read_bytes()
    if data[:4] != b"II*\0":
        raise ValueError("not little-endian TIFF")
    ifd = struct.unpack_from("<I", data, 4)[0]
    count = struct.unpack_from("<H", data, ifd)[0]
    tags = {}
    for i in range(count):
        tag, kind, n, value = struct.unpack_from("<HHII", data, ifd + 2 + 12 * i)
        tags[tag] = (kind, n, value)
    return tags


class SynthTest(unittest.TestCase):
    def test_write_cases_and_metadata(self):
        with tempfile.TemporaryDirectory(prefix="raw03c-synth-") as tmp:
            out = Path(tmp)
            paths = synth.write_cases(out)
            self.assertEqual([p.name for p in paths], ["patches.dng", "ramp.dng"])
            meta = json.loads((out / "cases.json").read_text(encoding="utf-8"))
            self.assertEqual(meta["patches"]["width"], synth.WIDTH)
            self.assertEqual(meta["patches"]["height"], synth.HEIGHT)
            self.assertEqual(len(meta["patches"]["blocks"]), synth.COLS * synth.ROWS)
            self.assertEqual(meta["ramp"]["width"], 256)
            tags = read_ifd(out / "patches.dng")
            self.assertEqual(tags[256][2], synth.WIDTH)
            self.assertEqual(tags[257][2], synth.HEIGHT)
            self.assertEqual(tags[258][2], 16)
            self.assertEqual(tags[262][2], 32803)
            self.assertEqual(tags[50717][2], 65535)
            pixels = (out / "patches.dng").read_bytes()
            # pixel data starts after IFD + extra; simply check total size grew.
            self.assertGreater(len(pixels), synth.WIDTH * synth.HEIGHT * 2)
            synth.write_cases(out / "again")
            self.assertEqual((out / "patches.dng").read_bytes(),
                             (out / "again" / "patches.dng").read_bytes())

    def test_known_samples(self):
        self.assertEqual(synth._sample_patches(0, 0), 0)  # dark_0 block
        self.assertEqual(synth._sample_patches(4 * synth.BLOCK, 3 * synth.BLOCK), 0)  # all_zero
        # all_saturated block row 3 col 0: every CFA sample is 65535
        for y in range(3 * synth.BLOCK, 4 * synth.BLOCK):
            for x in range(0, synth.BLOCK):
                self.assertEqual(synth._sample_patches(x, y), 65535)
        # r_saturated block row 3 col 1: only red CFA samples saturated
        r_val = synth._sample_patches(1 * synth.BLOCK, 3 * synth.BLOCK)
        g_val = synth._sample_patches(1 * synth.BLOCK + 1, 3 * synth.BLOCK)
        self.assertEqual(r_val, 65535)
        self.assertEqual(g_val, 0)
        self.assertEqual(synth._sample_ramp(0, 0), 0)
        self.assertEqual(synth._sample_ramp(255, 0), 65535)


if __name__ == "__main__":
    unittest.main()

