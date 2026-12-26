"""Offline protection tests and a generated multi-strip RGB16 control."""

import hashlib
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from budget_a import assess, read
from test_export2 import tiff

ROOT = Path(__file__).resolve().parents[4]
with patch.object(sys, "path", sys.path.copy()):
    sys.path.insert(0, str(ROOT / "engine/tools/imaging_next"))
    from raw_replay import rgb_digest


class BudgetTests(unittest.TestCase):
    def setUp(self):
        self.data = read("survey-a.json")
        self.old = read("evidence3.json")
        self.native = read("evidence2.json")

    def test_accounting(self):
        report = assess(self.data, self.old, self.native)
        self.assertTrue(report["processDedicatedSuspect"])
        self.assertTrue(report["belowExistingFloorAtEveryPoint"])
        self.assertEqual(report["deficitAtBestMiB"], 299)
        self.assertEqual(report["headroomAfterReserveMiB"], 3775)
        self.assertEqual(report["sensitivityMiB"], [5000, 5256])
        self.assertFalse(report["launchAuthorized"])
        self.assertEqual(report["rawPairs"], 0)

    def test_reject(self):
        for change in [
            dict(count=30), dict(adapterMatched=1), dict(locked=False), dict(clear=2),
            dict(overCapacitySamples=32), dict(intervalMs=[0, 2000, 2001]),
            dict(elapsedMs=1), dict(maxDrop=3), dict(used=[3000] * 3),
            dict(sumMinusAdapterLocal=[0] * 3), dict(budget=[float("nan")] * 3),
            dict(free=[4800, 4700, 4900]), dict(process="private"),
        ]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                assess(self.data | change, self.old, self.native)
        self.assertRaises(ValueError, assess, self.data, self.old | dict(done=1), self.native)
        self.assertRaises(ValueError, assess, self.data, self.old, self.native | dict(changed=True))

    def test_no_launch_even_if_idle(self):
        idle = self.data | dict(free=[5100] * 3, used=[2848] * 3, maxDrop=0, locked=0,
                                nonexclusive=0, clear=31, overCapacitySamples=0,
                                dedicatedMinusUsed=[310, 311, 311])
        report = assess(idle, self.old, self.native)
        self.assertFalse(report["belowExistingFloorAtEveryPoint"])
        self.assertFalse(report["launchAuthorized"])


def synthetic_strips(path, width, height, profile):
    """Reuse the small fixture header. Stream 64-row strips with a distinct last pixel."""
    header = bytearray(tiff(profile)[:-12])
    rows = 64
    size = width * rows * 6
    n = (height + rows - 1) // rows
    start = len(header) + 8 * n
    lengths = [width * min(rows, height - i * rows) * 6 for i in range(n)]
    offsets = [start + size * i for i in range(n)]
    for i in range(13):
        pos = 10 + 12 * i
        tag = struct.unpack_from("<H", header, pos)[0]
        if tag in (256, 257, 278):
            struct.pack_into("<I", header, pos + 8, {256: width, 257: height, 278: rows}[tag])
        if tag in (273, 279):
            struct.pack_into("<II", header, pos + 4, n, len(header) + (4 * n if tag == 279 else 0))
    with path.open("xb") as out:
        out.write(header)
        out.write(struct.pack(f"<{2*n}I", *offsets, *lengths))
        for i, length in enumerate(lengths):
            out.write(struct.pack("<3H", i, 1000, 5000) * (length // 6 - 1))
            out.write(struct.pack("<3H", i, 65535, 1))
    return start


class ReaderTests(unittest.TestCase):
    def test_full_size_synthetic_reader(self):
        profile = (ROOT / "engine/resources/io/sRGB.icc").read_bytes()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fixture.tif"
            w, h = 7008, 4672
            start = synthetic_strips(path, w, h, profile)
            expected = hashlib.sha256()
            with path.open("rb") as stream:
                stream.seek(start)
                while block := stream.read(1 << 20):
                    expected.update(block)
            self.assertEqual(path.stat().st_size - start, w * h * 6)
            self.assertEqual(rgb_digest(path, w, h),
                             (expected.hexdigest(), hashlib.sha256(profile).hexdigest()))
            with path.open("rb+") as out:
                out.truncate(path.stat().st_size - 1)
            with self.assertRaisesRegex((ValueError, RuntimeError), "truncated"):
                rgb_digest(path, w, h)
