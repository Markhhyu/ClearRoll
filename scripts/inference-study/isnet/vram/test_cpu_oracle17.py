"""DIR-17 offline CPU witnesses. No file, subprocess or device access.

The caller binds the locked IIR15 mixed-2026 reference and input before
each invocation. The implementation under test must never see reference
output or call the full-plane implementation. Comparisons use raw little
endian binary32 RGB bytes after both passes and the old accumulation.
"""
import math
import struct
import unittest

from test_dir09_oracle import check, number
from test_oracle17 import TIERS


X_STEP = 128
STRIPS = (128, 167)
RESET_TIERS = ((1024, 1024), (1025, 1024), (1024, 1025))
FAULTS = ("reset_x", "reset_y")


def schedule():
    good = [(w, h, b, None) for w, h in TIERS for b in STRIPS]
    bad = [(w, h, b, fault) for w, h in RESET_TIERS for b in STRIPS for fault in FAULTS]
    return tuple(good + bad)


def _scope(w, h, b, fault):
    check(type(w) is type(h) is type(b) is int and
          (fault is None or type(fault) is str) and (w, h, b, fault) in schedule(), "case")


def _finite(data, n):
    check(type(data) is bytes and len(data) == 4*n, "binary32 plane size")
    check(all(math.isfinite(x) for x, in struct.iter_unpack("<f", data)), "nonfinite")


def _ranges(length, step):
    # Half-open pixel coordinates. Keep both sides of each seam separate.
    yield 0, 1
    yield length-1, length
    yield ((length-1)//step)*step, length
    for s in range(step, length, step):
        yield s-1, s
        yield s, s+1


def _axis(counts, step, line_words):
    return [[lo, hi, (hi-lo)*line_words, sum(counts[lo:hi])]
            for lo, hi in _ranges(len(counts), step)]


def _validate(report, case):
    w, h, b, fault = case
    n = 3*w*h
    check(type(report) is dict and set(report) == {"case", "words", "different", "x", "y"}
          and type(report["case"]) is list and tuple(report["case"]) == case, "order")
    _scope(*report["case"])
    number(report["words"], n, n, True)
    different = number(report["different"], int(fault is not None), n if fault else 0, True)
    for axis, length, step, line in (("x", w, X_STEP, 3*h), ("y", h, b, 3*w)):
        regions = report[axis]
        bounds = list(_ranges(length, step))
        check(type(regions) is list and len(regions) == len(bounds), "coverage")
        for entry, (lo, hi) in zip(regions, bounds, strict=True):
            size = (hi-lo)*line
            check(type(entry) is list and len(entry) == 4, "region")
            for val, ref in zip(entry[:3], (lo, hi, size), strict=True):
                number(val, ref, ref, True)
            number(entry[3], max(0, different-(n-size)), min(size, different), True)
        # If the final tile is one pixel wide/high, the endpoint, last
        # seam's right side and tail are the very same set of words.
        if bounds[2] == bounds[1]:
            check(regions[2] == regions[1] == regions[-1], "one pixel tail")
        else:
            check(regions[2][3] >= regions[1][3]+regions[-1][3], "tail")
        check(sum(r[3] for r in regions[3:]) <= different, "disjoint seam words")
        if fault == "reset_"+axis:
            for i in range(3, len(regions), 2):
                check(regions[i][3]+regions[i+1][3] > 0, "undetected seam reset")
    return different


def verify(expected, actual, width, height, strip, fault=None):
    """Return counts only. A reset must be visible at every affected seam."""
    case = (width, height, strip, fault)
    _scope(*case)
    n = 3*width*height
    _finite(expected, n)
    check(type(actual) is bytes and len(actual) == 4*n, "output size")
    columns, rows = [0]*width, [0]*height
    if fault is None:
        # Exact byte identity implies finiteness and covers every region.
        check(actual == expected, "tiled mismatch")
    else:
        _finite(actual, n)
        check(actual != expected, "ineffective reset")
        # Compare the bits, including signed zero. Counts are in RGB words.
        for index, ((a,), (b,)) in enumerate(zip(struct.iter_unpack("<I", expected),
                                                struct.iter_unpack("<I", actual), strict=True)):
            if a != b:
                y, x = divmod(index//3, width)
                columns[x] += 1
                rows[y] += 1
    report = dict(case=list(case), words=n, different=sum(columns),
                  x=_axis(columns, X_STEP, 3*height), y=_axis(rows, strip, 3*width))
    _validate(report, case)
    return report


def campaign(reports):
    """Require the full, ordered batch. Never credit fault runs as parity."""
    order = schedule()
    check(type(reports) in (list, tuple) and len(reports) == len(order), "batch")
    count = 0
    for report, case in zip(reports, order, strict=True):
        _validate(report, case)
        if case[-1] is None:
            count += report["words"]
    return dict(exact=14, reset=12, words=count)


class CpuOracle17(unittest.TestCase):
    def test_geometry(self):
        self.assertEqual(len(set(schedule())), 26)
        self.assertEqual([r[2] for r in _axis([0]*1025, 128, 3072)][:3], [3072]*3)
        self.assertEqual(list(_ranges(1024, 128))[2], (896, 1024))
        self.assertEqual(list(_ranges(1024, 167))[2], (1002, 1024))
        for args in ((1023, 1023, 128, None), (1024, 1024, 128., None),
                     (1024, 1024, 127, None), (1024, 1024, 128, False),
                     (1031, 1024, 167, "reset_x")):
            self.assertRaises(ValueError, _scope, *args)

    def test_bad_words(self):
        for invalid in (b"", bytes(5), bytearray(4), True, None,
                        *(struct.pack("<f", v) for v in (math.inf, -math.inf, math.nan))):
            self.assertRaises(ValueError, _finite, invalid, 1)

    def test_sign_and_axis(self):
        case = (1025, 1024, 167)
        plane = bytes(12*case[0]*case[1])
        result = verify(plane, plane, *case)
        self.assertEqual(result["different"], 0)
        self.assertRaises(ValueError, verify, plane, plane, *case, "reset_x")
        changed = bytearray(plane)
        for x in range(128, case[0], 128):
            changed[12*x+3] = 128
        bad = bytes(changed)
        self.assertRaises(ValueError, verify, plane, bad, *case)
        report = verify(plane, bad, *case, "reset_x")
        self.assertEqual(report["different"], 8)
        self.assertEqual(report["x"][2], [1024, 1025, 3072, 1])
        self.assertEqual(report["y"][0][-1], 8)
        report["case"][-1] = "reset_y"
        self.assertRaises(ValueError, _validate, report, tuple(report["case"]))

    def test_schedule_coverage(self):
        reports = []
        for w, h, b, fault in schedule():
            count = 3*w*h
            # All words different is a valid finite reset count fixture.
            columns = [3*h if fault else 0]*w
            rows = [3*w if fault else 0]*h
            reports.append(dict(case=[w, h, b, fault], words=count,
                                different=count if fault else 0,
                                x=_axis(columns, 128, 3*h), y=_axis(rows, b, 3*w)))
        self.assertEqual(campaign(reports), dict(exact=14, reset=12,
                                                words=6*1024*(7*1024+14)))
        self.assertRaises(ValueError, campaign, reports[:-1])
        self.assertRaises(ValueError, campaign, reports[::-1])
        reports[0]["x"][3][-1] = True
        self.assertRaises(ValueError, campaign, reports)
