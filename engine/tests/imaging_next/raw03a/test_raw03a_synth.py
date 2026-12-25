"""CPU-only tests of the synthetic fixtures and the DNG writer."""

from __future__ import annotations

import struct
import tempfile
import unittest
from pathlib import Path

import numpy as np

import raw03a_synth as synth


def _read_ifd(path):
    data = Path(path).read_bytes()
    assert data[:4] == b"II*\0"
    offset = struct.unpack_from("<I", data, 4)[0]
    count = struct.unpack_from("<H", data, offset)[0]
    tags = {}
    for index in range(count):
        tag, kind, n, value = struct.unpack_from("<HHII", data, offset + 2 + 12 * index)
        tags[tag] = (kind, n, value)
    return data, tags


def _values(data, tags, tag, fmt):
    kind, count, value = tags[tag]
    if count == 1:
        return struct.unpack_from("<" + fmt, struct.pack("<I", value), 0)
    return struct.unpack_from("<" + fmt * count, data, value)


class SynthTest(unittest.TestCase):
    def test_dng_writer_tags_and_pixels(self):
        with tempfile.TemporaryDirectory(prefix="raw03a-synth-") as tmp:
            path = Path(tmp) / "fixture.dng"
            def sample(x, y):
                return 100 + 7 * x + 13 * y
            synth.write_dng(path, 8, 6, sample, black=128, white=60000,
                            orientation=6, cfa=(1, 0, 2, 1))
            data, tags = _read_ifd(path)
            self.assertEqual(tags[256][2], 8)
            self.assertEqual(tags[257][2], 6)
            self.assertEqual(tags[274][2], 6)
            self.assertEqual(tags[50714][2], 128)
            self.assertEqual(tags[50717][2], 60000)
            self.assertEqual(_values(data, tags, 50719, "I"), (0, 0))
            self.assertEqual(_values(data, tags, 50720, "I"), (8, 6))
            self.assertEqual(tags[50721][0], 10)
            self.assertEqual(tags[50721][1], 9)
            pixel_at = tags[273][2]
            pixels = np.frombuffer(data, dtype="<u2", count=48, offset=pixel_at).reshape(6, 8)
            for y in range(6):
                for x in range(8):
                    self.assertEqual(int(pixels[y, x]), sample(x, y))

    def test_dng_legal_border_crop_tags(self):
        with tempfile.TemporaryDirectory(prefix="raw03a-synth-") as tmp:
            path = Path(tmp) / "border.dng"
            case = synth.cases()["legal_black_border"]
            w, h = case["size"]
            synth.write_dng(path, w, h, case["sample"], **case["kwargs"])
            data, tags = _read_ifd(path)
            self.assertEqual(tags[256][2], 32)
            self.assertEqual(tags[257][2], 24)
            self.assertEqual(_values(data, tags, 50719, "I"), (4, 4))
            self.assertEqual(_values(data, tags, 50720, "I"), (24, 16))
            pixel_at = tags[273][2]
            pixels = np.frombuffer(data, dtype="<u2", count=32 * 24, offset=pixel_at).reshape(24, 32)
            self.assertEqual(int(pixels[0, 0]), 0)
            self.assertEqual(int(pixels[1, 0]), 65535)
            # Active-area known values: (8,8) maps to raw (12,12) -> 0.
            self.assertEqual(int(pixels[12, 12]), 0)
            self.assertEqual(int(pixels[7, 7]), 65535)

    def test_highlight_gradient_is_known(self):
        w, h = 64, 32
        sample = synth.highlight_gradient()
        raw = np.asarray([[sample(x, y) for x in range(w)] for y in range(h)], dtype=np.uint16)
        self.assertTrue((raw[4:6, 8:10] == 65535).all())
        self.assertEqual(int(raw[12, 20]), 65535)
        saturated = int((raw >= 65535).sum())
        # Independent count of the ramp reaching white plus the known cells.
        black = 512
        expected = 0
        for y in range(h):
            for x in range(w):
                ch = (0, 1, 1, 2)[((y & 1) << 1) | (x & 1)]
                gain = (1.30, 1.00, 0.80)[ch]
                base = black + int(round((x / (w - 1)) * 1.25 * (65535 - black) * gain))
                if 8 <= x < 10 and 4 <= y < 6:
                    expected += 1
                elif (x, y) == (20, 12):
                    expected += 1
                elif min(65535, base) >= 65535:
                    expected += 1
        self.assertEqual(saturated, expected)
        # Each channel saturates at a different horizontal position.
        def first_sat(channel):
            for x in range(w):
                for y in range(2):
                    if ((y & 1) << 1 | (x & 1)) == channel and sample(x, y) >= 65535:
                        return x
            return None
        r = first_sat(0)
        g = first_sat(1)
        b = first_sat(2)
        self.assertIsNotNone(r)
        self.assertIsNotNone(g)
        self.assertIsNotNone(b)
        self.assertLess(r, g)
        self.assertLess(g, b)

    def test_dark_steps_are_known(self):
        w, h = 52, 24
        sample = synth.dark_steps()
        raw = np.asarray([[sample(x, y) for x in range(w)] for y in range(h)], dtype=np.uint16)
        bands = [0, 512, 1023, 1024, 1025, 1026, 1032, 1088, 4096, 8192, 32768, 65534, 65535]
        for index, value in enumerate(bands):
            x = (index * w) // len(bands)
            self.assertEqual(int(raw[0, x]), value, (index, x))
        below = int((raw < 1024).sum())
        zero = int((raw == 0).sum())
        self.assertGreater(below, 0)
        self.assertGreater(zero, 0)

    def test_known_clip_cells_are_known(self):
        w, h = 16, 16
        sample = synth.known_clip_cells()
        raw = np.asarray([[sample(x, y) for x in range(w)] for y in range(h)], dtype=np.uint16)
        self.assertTrue((raw[4:6, 4:6] == 65535).all())
        self.assertEqual(int((raw == 65535).sum()), 4 + 3 + 1)
        self.assertEqual(int(raw[2, 2]), 0)
        self.assertEqual(int(raw[3, 2]), 0)

    def test_stage_dir_writer_roundtrip(self):
        with tempfile.TemporaryDirectory(prefix="raw03a-stage-") as tmp:
            raw = np.full((4, 6), 10000, dtype=np.uint16)
            meta = synth.default_meta(raw, headroom=False)
            demosaic = np.full((4, 6, 3), 0.25, dtype=np.float32)
            path = {
                "stage": "path", "call": 1, "process_version": 1,
                "working_linear": False, "export_intent": False, "no_film": True,
                "rgba16": False, "linear_output": False, "proof_long_edge": 0,
                "target_space": "sRGB", "source_color_space": "ProPhoto RGB",
                "target_color_space": "sRGB", "grade_kernel": "spk_view_grade_float",
                "matrix_applied": True, "gamut_applied": False, "source_linear": False,
                "gamut_algorithm": "off", "lightness_compression_active": False,
                "adjustments_enabled": True, "geometry_steps": 0,
                "print_w": 6, "print_h": 4, "print_c": 3, "w": 6, "h": 4,
                "output_channels": 3, "bits": 16, "encode_mode": 0,
            }
            synth.write_stage_dir(tmp, raw=raw, meta=meta, headroom=False, rcd=False,
                                  demosaic=demosaic, print_rgb=demosaic,
                                  grade_rgb=demosaic, matrix_rgb=demosaic,
                                  cam16_rgb=None, pack_mode=0, path=path)
            self.assertTrue((Path(tmp) / "raw_bayer.u16").is_file())
            self.assertTrue((Path(tmp) / "packed.u16").is_file())
            self.assertTrue((Path(tmp) / "print.json").is_file())
            self.assertFalse((Path(tmp) / "cam16.json").exists())

    def test_write_cases(self):
        with tempfile.TemporaryDirectory(prefix="raw03a-cases-") as tmp:
            written = synth.write_cases(Path(tmp))
            self.assertEqual(len(written), 4)
            for path in written:
                self.assertTrue(path.is_file())
                self.assertGreater(path.stat().st_size, 100)


if __name__ == "__main__":
    unittest.main()
