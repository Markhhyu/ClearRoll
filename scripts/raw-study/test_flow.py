"""Synthetic inputs only. Pass the absolute path to the research executable."""

import hashlib
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from flow import ARMS, collect, plan, quantiles, run, summarize, unique, validate

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "engine/tests"))
from host_smoke import write_dng_without_preview

EXE = None


def sample(i, arm):
    return dict(arm=arm, opens=ARMS[arm], read_ms=int(arm == "C"), probe_ms=1,
                open_ms=1, unpack_ms=3, convert_ms=1, total_ms=10 if arm == "A" else 8,
                width=128, height=96, pixels=f"{i:064x}", metadata="f" * 64)


class Evidence(unittest.TestCase):
    def test_stop_at_wrong_image(self):
        with tempfile.TemporaryDirectory() as temp:
            copies = [Path(temp) / str(i) for i in range(8)]
            for i, path in enumerate(copies):
                path.write_bytes(bytes([i]))
            with patch("flow.run", side_effect=[sample(0, "A"), sample(1, "B")]) as child:
                with self.assertRaises(ValueError):
                    collect(None, copies, lambda: None)
                self.assertEqual(child.call_count, 2)

    def test_stages(self):
        a = sample(0, "A")
        c = sample(0, "C")
        validate(c, "C", a)
        for key, value in (("width", True), ("height", 12), ("pixels", "a" * 64),
                           ("metadata", "0" * 64), ("read_ms", 0), ("arm", "B"),
                           ("unpack_ms", -1), ("total_ms", float("inf")),
                           ("total_ms", 6.9), ("probe_ms", float("nan")),
                           ("opens", 3), ("open_ms", False), ("extra", "")):
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate({**c, key: value}, "C", a)
        with self.assertRaises(ValueError):
            unique([("arm", "A"), ("arm", "B")])

    def test_blocks(self):
        rows = [(key, sample(key[0], key[2])) for key in plan()]
        self.assertEqual(len(rows), 48)
        result = summarize(rows)
        lo, hi = result["changes"]["AB"]["p50_interval"]
        self.assertAlmostEqual(lo, -20)
        self.assertAlmostEqual(hi, -20)
        self.assertEqual(quantiles(range(1, 39)), [19.5, 37])
        bad = list(rows)
        bad[1] = bad[1][0], sample(1, "B")
        for attempt in (bad, rows[:-1], rows + rows[:1], rows[::-1]):
            with self.assertRaises(ValueError):
                summarize(attempt)


def change_tag(path, number, data, indirect=False):
    buf = bytearray(path.read_bytes())
    for i in range(struct.unpack_from("<H", buf, 8)[0]):
        j = 10 + i * 12
        if struct.unpack_from("<H", buf, j)[0] == number:
            at = struct.unpack_from("<I", buf, j + 8)[0] if indirect else j + 8
            buf[at:at + len(data)] = data
            path.write_bytes(buf)
            return
    raise AssertionError(number)


class Native(unittest.TestCase):
    def test_schedule(self):
        with tempfile.TemporaryDirectory() as temp:
            copies = [Path(temp) / f"{i}.dng" for i in range(8)]
            for i, path in enumerate(copies):
                write_dng_without_preview(path, 256, 192, sample=lambda x, y: 8000 + x + y + i)
            visits = []
            aggregate = collect(EXE, copies, lambda: visits.append(True))
            self.assertEqual(len(visits), 48)
            for arm in ARMS:
                median, tail = aggregate["metrics"][arm]["total_ms"]
                self.assertGreater(median, 0)
                self.assertGreaterEqual(tail, median)

    def test_bayer(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "input.dng"
            write_dng_without_preview(path, 1200, 192)
            original = path.read_bytes()
            a = run(EXE, "A", path)
            self.assertEqual((a["width"], a["height"]), (1200, 192))
            self.assertEqual(a["pixels"], hashlib.sha256(original[-1200 * 192 * 2:]).hexdigest())
            for tag, data, indirect in (
                (None, None, False), (274, b"\x06", False), (50714, b"\x40", False),
                (50717, b"\xff\x3f", False), (33422, bytes([2, 1, 1, 0]), False),
                (50728, b"\x02", True), (50721, b"\x02", True),
            ):
                with self.subTest(tag=tag):
                    path.write_bytes(original)
                    if tag:
                        change_tag(path, tag, data, indirect)
                    ref = run(EXE, "A", path)
                    self.assertEqual(ref["pixels"], a["pixels"])
                    if tag:
                        self.assertNotEqual(ref["metadata"], a["metadata"])
                        with self.assertRaises(ValueError):
                            validate(ref, "A", a)
                    run(EXE, "B", path, ref)
                    run(EXE, "C", path, ref)

            path.write_bytes(original[:-2] + b"\x00\x00")
            other = run(EXE, "C", path)
            self.assertNotEqual(other["pixels"], a["pixels"])
            with self.assertRaises(ValueError):
                validate(other, "C", a)
            path.write_bytes(original[:16])
            for arm in ARMS:
                with self.assertRaises(ValueError):
                    run(EXE, arm, path)


if __name__ == "__main__":
    EXE = Path(sys.argv.pop(1)).resolve(strict=True)
    unittest.main()
