"""Offline checks for the synthetic DNG writer, replay and failure boundaries."""

from copy import deepcopy
from hashlib import sha256
from itertools import product
from pathlib import Path
from struct import unpack_from
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
TOOLS = HERE.parents[2] / "tools/imaging_next"
# The combined offline suite already has baseline/capture.py under the top-level name.
with patch.object(sys, "path", [str(TOOLS / "raw_phase"), str(TOOLS), *sys.path]):
    import analyze as a
    import phase_fixture as f
    import pins
    from raw_phase import capture

RECORDS = HERE / "observations.jsonl"


def integers(data, number):
    """A direct directory reader independent of the fixture's TIFF construction."""
    for i in range(unpack_from("<H", data, 8)[0]):
        entry = 10 + 12 * i
        tag, kind, count, offset = unpack_from("<HHII", data, entry)
        if tag == number:
            size, char = {1: (1, "B"), 3: (2, "H"), 4: (4, "I")}[kind]
            return unpack_from(f"<{count}{char}", data, entry + 8 if size * count <= 4 else offset)
    raise AssertionError(number)


class PhaseInputs(unittest.TestCase):
    def test_matrix_and_products(self):
        pins.check_product()
        expected = set(
            product(
                ("RGGB", "BGGR", "GRBG", "GBRG"),
                ((0, 0), (2, 2), (1, 2), (2, 1), (1, 1)),
                ((40, 32), (39, 31)),
                ((512,), (512, 576, 704, 960)),
            )
        )
        self.assertEqual(expected, {(c.phase, c.start, c.size, c.black) for c in f.CASES})
        self.assertEqual(len({c.key for c in f.CASES}), len(f.CASES))
        self.assertEqual(len(f.CASES), 80)

    def test_tags_and_codes(self):
        for c in f.CASES:
            data = f.dng(c)
            self.assertEqual(data[:8], b"II*\0\x08\0\0\0")
            self.assertLess(len(data), 5000)
            self.assertEqual(integers(data, 256) + integers(data, 257), (48, 40))
            self.assertEqual(integers(data, 258) + integers(data, 259) + integers(data, 277), (16, 1, 1))
            self.assertEqual(integers(data, 274), (1,))
            self.assertEqual(integers(data, 33421), (2, 2))
            self.assertEqual("".join("RGB"[v] for v in integers(data, 33422)), c.phase)
            self.assertEqual(integers(data, 50713), (1, 1) if len(c.black) == 1 else (2, 2))
            self.assertEqual(integers(data, 50714), c.black)
            self.assertEqual(integers(data, 50717), (32767,))
            self.assertEqual(integers(data, 50719), (0, 0))
            self.assertEqual(integers(data, 50720), c.size)
            y, x = c.start
            w, h = c.size
            self.assertEqual(integers(data, 50829), (y, x, y + h, x + w))
            offset = integers(data, 273)[0]
            self.assertEqual(integers(data, 279), (3840,))
            self.assertEqual(len(data) - offset, 3840)
            pixels = unpack_from("<1920H", data, offset)
            self.assertEqual(pixels[-1], 51919)
            self.assertEqual(sum(code >= 50000 for code in pixels), 1920 - w * h)
            for i in range(4):
                p = (y + i // 2) * 48 + x + i % 2
                self.assertEqual(pixels[p], p + 2048 + a.channels(c.phase)[i] * 4096)
                k = ((8 - y + i // 2) % 2) * 2 + (8 - x + i % 2) % 2
                self.assertEqual(pixels[(8 + i // 2) * 48 + 8 + i % 2], c.black[k % len(c.black)])
            for left, n in ((12, 4), (16, 3), (20, 1)):
                patch = [pixels[r * 48 + col] for r in (8, 9) for col in (left, left + 1)]
                self.assertEqual(sum(code >= 32767 for code in patch), n)

    def test_reverse_filter_and_green_controls(self):
        self.assertEqual(a.channels("GRBG"), [1, 0, 2, 3])
        self.assertEqual(a.channels("GBRG"), [3, 2, 0, 1])
        for c in f.CASES:
            tile = a.channels(c.phase)
            shifted = a.shift(tile, *c.start)
            self.assertEqual(a.shift(shifted, *c.start), tile)
            self.assertEqual(tile != shifted, any(v % 2 for v in c.start))
            self.assertEqual(a.shift(shifted, *a.geometry(c)[2:4]), shifted)

    def test_fresh_output_and_reject_reuse(self):
        with tempfile.TemporaryDirectory() as temp:
            path = capture.fresh(Path(temp) / "one")
            with self.assertRaises(FileExistsError):
                capture.fresh(path)
        with self.assertRaises(TimeoutError):
            capture.remaining(-1)

    def test_reject_bad_encoding_and_duplicate_fields(self):
        with self.assertRaisesRegex(ValueError, "duplicate"):
            a.parse('{"x":0,"x":1}')
        for v in (True, 1.0, None, -1, 65536):
            with self.assertRaises(ValueError):
                a.encode_plane([v], [0])
        original = [0, 511, 32767, 65535]
        encoded = a.encode_plane(original, [1] * 4)
        self.assertEqual(a.decode_plane(encoded, [1] * 4), original)
        with self.assertRaisesRegex(ValueError, "digest"):
            a.decode_plane(encoded, [0] * 4)
        with self.assertRaisesRegex(ValueError, "compressed"):
            a.decode_plane(encoded, [1] * 3)

    def test_busy_lock_and_stop_on_worker_error(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(capture.subprocess, "run") as run:
            probe = Path(temp) / "raw_phase"
            probe.touch()
            out = probe.with_name("new")
            lock = probe.with_name("raw-phase.running")
            lock.touch()
            with self.assertRaises(FileExistsError):
                capture.capture(probe, out)
            self.assertTrue(lock.exists())
            self.assertFalse(out.exists())
            run.assert_not_called()
            lock.unlink()
            run.side_effect = TimeoutError("controlled offline failure")
            with self.assertRaises(TimeoutError):
                capture.capture(probe, out)
            run.assert_called_once()
            self.assertFalse(lock.exists())
            self.assertFalse((out / "summary.json").exists())
            self.assertIn("STOP TimeoutError", (out / "stderr.log").read_text(encoding="ascii"))
            self.assertEqual((out / "observations.jsonl").read_bytes(), b"")


class PhaseReplay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = list(a.read(RECORDS))

    def test_coverage(self):
        self.assertEqual(
            sha256(RECORDS.read_bytes().replace(b"\r\n", b"\n")).hexdigest(),
            "8cd2b44ae64c992d7cd9820c84e13fa18c30957493adf628cfdd784488653391",
        )
        summary = a.summarize(self.rows)
        expected = {
            "cases": 80,
            "odd_requested_origin": 48,
            "odd_landed_origin": 0,
            "odd_landed_size": 56,
            "effective_phases": {"RGGB": 20, "GRBG": 20, "BGGR": 20, "GBRG": 20},
            "wrong_if_request_readded": 48,
            "checked_sensor_codes": 153600,
            "checked_guard_codes": 54040,
            "checked_active_codes": 97304,
            "checked_fc_entries_per_stage": 1280,
            "checked_clip_bits_including_padding": 97792,
            "clipped_pixels": 320,
            "black_mismatch_cases": 24,
            "black_mismatch_slots": 96,
            "black_mismatch_pixels": 28740,
            "black_max_abs_dn": 448,
        }
        for key, value in expected.items():
            self.assertEqual(summary[key], value, key)
        self.assertIs(summary["real_error_signed"], False)
        self.assertIs(summary["nomination_allowed"], False)
        self.assertIs(summary["black_aligned"], False)

    def test_black_level_alignment_independent_of_pack_arithmetic(self):
        shifts = {
            (1, 2): ([704, 960, 512, 576], [192, 384, -192, -384]),
            (2, 1): ([576, 512, 960, 704], [64, -64, 256, -256]),
            (1, 1): ([960, 704, 576, 512], [448, 128, -128, -448]),
        }
        for c, row in zip(f.CASES, self.rows, strict=True):
            result = a.inspect(c, row)
            self.assertIs(result["black"]["as_declared"], True)
            if len(c.black) == 1 or c.start not in shifts:
                self.assertEqual(result["black"]["residual"], [0] * 4)
                continue
            truth, residual = shifts[c.start]
            self.assertEqual(result["black"]["truth"], truth)
            self.assertEqual(result["black"]["residual"], residual)
            # A synthetic positive control moves only the black pattern at both API boundaries.
            fixed = deepcopy(row)
            for state in ("open", "unpack"):
                fixed["libraw"][state]["cblack"][6:] = truth
            fixed["production"]["pattern"] = fixed["production"]["black"] = truth
            self.assertEqual(a.inspect(c, fixed)["mismatched_pixels"], 0)

    def test_missing_duplicate_and_wrong_source(self):
        for rows in ([], self.rows[:1], [self.rows[0]] * 2, list(reversed(self.rows))):
            with self.assertRaises(ValueError):
                a.summarize(rows)
        self.assertRaises(ValueError, a.inspect, f.CASES[0], dict(self.rows[0], input_sha256="0" * 64))
        self.assertRaises(ValueError, a.inspect, f.CASES[0], dict(self.rows[0], real=True))

    def test_shift_and_green_swap_even_when_rgb_agrees(self):
        for tile in ([1, 0, 2, 3], [3, 2, 0, 1], [0, 3, 1, 2]):
            row = deepcopy(self.rows[0])
            state = row["libraw"]["unpack"]
            state["fc"] = tile * 4
            state["filters"] = sum(p << (2 * i) for i, p in enumerate(state["fc"]))
            with self.assertRaisesRegex(ValueError, "FC vs physical"):
                a.inspect(f.CASES[0], row)
        row = deepcopy(self.rows[0])
        scales = row["production"]["scale_bits"]
        scales[1], scales[2] = scales[2], scales[1]
        with self.assertRaisesRegex(ValueError, "WB/green"):
            a.inspect(f.CASES[0], row)

    def test_metadata_and_mask_drift(self):
        for field, index in (
            ("geometry", 2), ("output", 5), ("black", 1), ("white", 2), ("cfa", 0), ("clipped", 0),
            ("clipped", -1), ("channels", 1), ("linear_max", 3), ("wb_bits", 3), ("scale_bits", 2),
        ):
            row = deepcopy(self.rows[2])
            row["production"][field][index] ^= 1
            with self.assertRaises(ValueError, msg=field):
                a.inspect(f.CASES[2], row)
        for field, value in (("supported", True), ("workers", 0), ("decoder", "other"), ("inv_span_bits", 0)):
            row = deepcopy(self.rows[0])
            row["production"][field] = value
            with self.assertRaises(ValueError, msg=field):
                a.inspect(f.CASES[0], row)
        row = deepcopy(self.rows[2])
        row["production"]["clipped"][-1] |= 1 << 31
        with self.assertRaisesRegex(ValueError, "padding"):
            a.inspect(f.CASES[2], row)

    def test_raw_state_drift(self):
        for key in ("geometry", "fc_request", "fc_landed", "fc", "cblack"):
            row = deepcopy(self.rows[-1])
            row["libraw"]["open"][key][-1] ^= 1
            with self.assertRaises(ValueError, msg=key):
                a.inspect(f.CASES[-1], row)

    def test_positions_including_last_odd_pixel_and_guard(self):
        case = f.CASES[2]
        sensor, active = a.planes(case)
        for arm, field, ref, value, reason in (
            ("libraw", "sensor", sensor, sensor[-1] ^ 1, "sensor codes"),
            ("production", "bayer", active, active[-1] ^ 1, "active Bayer"),
            ("production", "bayer", active, sensor[-1], "guard leak"),
        ):
            row = deepcopy(self.rows[2])
            row[arm][field] = a.encode_plane([*ref[:-1], value], ref)
            with self.assertRaisesRegex(ValueError, reason):
                a.inspect(case, row)


if __name__ == "__main__":
    unittest.main()
