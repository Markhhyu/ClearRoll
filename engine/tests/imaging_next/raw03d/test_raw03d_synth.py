"""CPU tests for RAW-03D synthetic low-light DNG fixtures."""
from __future__ import annotations

import json
import struct
import tempfile
import unittest
from pathlib import Path

import raw03d_synth as synth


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
        with tempfile.TemporaryDirectory(prefix="raw03d-synth-") as tmp:
            out = Path(tmp)
            paths = synth.write_cases(out)
            self.assertEqual([p.name for p in paths],
                             ["lowlight_ramp.dng", "nearzero_patches.dng"])
            meta = json.loads((out / "cases.json").read_text(encoding="utf-8"))
            self.assertEqual(meta["lowlight_ramp"]["width"], synth.WIDTH)
            self.assertEqual(meta["lowlight_ramp"]["height"], synth.HEIGHT)
            self.assertEqual(meta["lowlight_ramp"]["codes"], synth.LOWLIGHT_CODES)
            self.assertEqual(len(meta["nearzero_patches"]["blocks"]),
                             synth.COLS * synth.ROWS)
            for name in ("lowlight_ramp.dng", "nearzero_patches.dng"):
                tags = read_ifd(out / name)
                self.assertEqual(tags[256][2], synth.WIDTH)
                self.assertEqual(tags[257][2], synth.HEIGHT)
                self.assertEqual(tags[258][2], 16)
                self.assertEqual(tags[262][2], 32803)
                self.assertEqual(tags[50717][2], 65535)
            # Deterministic repeat.
            synth.write_cases(out / "again")
            for name in ("lowlight_ramp.dng", "nearzero_patches.dng"):
                self.assertEqual((out / name).read_bytes(),
                                 (out / "again" / name).read_bytes())

    def test_known_samples(self):
        self.assertEqual(synth._sample_lowlight_ramp(0, 0), 0)
        self.assertEqual(synth._sample_lowlight_ramp(synth.BLOCK, 0), 1)
        self.assertEqual(synth._sample_lowlight_ramp(31 * synth.BLOCK, 0), 31)
        self.assertEqual(synth._sample_lowlight_ramp(32 * synth.BLOCK, 0), 32)
        self.assertEqual(synth._sample_lowlight_ramp(47 * synth.BLOCK, 0), 2048)
        # Row 1 col 0 is R raw 0; row 1 col 16 is G raw 0; row 1 col 32 is B raw 0.
        for col in (0, 16, 32):
            self.assertEqual(synth._sample_nearzero_patches(col * synth.BLOCK, synth.BLOCK), 0)
        # All-zero combo block in row 2 col 0.
        for dy in range(synth.BLOCK):
            for dx in range(synth.BLOCK):
                self.assertEqual(synth._sample_nearzero_patches(dx, 2 * synth.BLOCK + dy), 0)
        # Single-channel R raw 1 block row 1 col 1: red site = 1, green/blue = 0.
        x = synth.BLOCK + 1
        y = synth.BLOCK
        vals = []
        for dy in range(2):
            for dx in range(2):
                vals.append(synth._sample_nearzero_patches(x + dx, y + dy))
        self.assertEqual(sorted(vals), [0, 0, 0, 1])


if __name__ == "__main__":
    unittest.main()
