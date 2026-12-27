"""Counterexamples for the read-only RGB16 replay. No archived data needed."""

from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path

TOOL = Path(__file__).resolve().parents[3] / "tools/imaging_next/white_host/replay.py"
spec = importlib.util.spec_from_file_location("white_rgb16_replay", TOOL)
replay = importlib.util.module_from_spec(spec)
spec.loader.exec_module(replay)


class ReplayControls(unittest.TestCase):
    def test_three_components_in_one_pixel_and_a_second_pixel(self):
        target = bytes(128 * 96 * 6)
        frame = b"\x00\x01\x02\x00\x03\x00" + target[6:-2] + b"\xff\xff"
        self.assertEqual(replay.check(frame, target, bytes([1]) * len(frame), True), (4, 2, 65535))
        self.assertEqual(replay.check(target, target, None, False), (0, 0, 0))
        with self.assertRaisesRegex(ValueError, "length"):
            replay.delta(frame[:-1], target)

    def test_no_normal_drift_missing_failure_or_copied_predecessor(self):
        target = bytes(128 * 96 * 6)
        old = bytes([2]) * len(target)
        for frame, expected in ((old, False), (target, True), (old, True)):
            with self.assertRaises(ValueError):
                replay.check(frame, target, old, expected)

    def test_reject_unbound_archive_before_unzipping(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "invalid.zip"
            file.write_bytes(b"data")
            with self.assertRaisesRegex(ValueError, "size"):
                replay.bound_zip(file)
            with file.open("r+b") as stream:
                stream.truncate(replay.LENGTH)
            with self.assertRaisesRegex(ValueError, "unknown"):
                replay.bound_zip(file)
