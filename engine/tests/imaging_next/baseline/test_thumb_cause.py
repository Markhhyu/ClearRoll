"""Closed numeric controls. No live process, adapter, desktop or file source."""

import subprocess
import unittest
from unittest.mock import patch

import exercise_system as system
import thumb_cause as cause
from raw_checks import Reject
from thumb_fault import witness


class Cause(unittest.TestCase):
    def test_rounded_anchors(self):
        points = [
            {"warmup": {"cycles": 4}},
            {"latencies": [[500 * i, 10000, 500400] for i in range(6)]},
        ]
        cases = list(cause.transitions(points))
        self.assertEqual(len(cases), 5)
        self.assertEqual(cases[0]["post"], 0)
        points[1]["latencies"][0][2] = 501001
        with self.assertRaises(Reject):
            list(cause.transitions(points))
        points[1]["latencies"][0][2] = 500400
        self.assertEqual((cases[2]["template"], cases[2]["step"]), (1, 3))
        points[1]["latencies"].pop()
        with self.assertRaises(Reject):
            list(cause.transitions(points))

    def test_crossings_and_unknown_end_never_count(self):
        rows = [
            dict.fromkeys(cause.FIELDS, 1) | {"wall_s": t} for t in (1, 2, 3, 4, 5, 6)
        ]
        gap = {"start": 0, "gap": 5000, "full": 1000}
        self.assertEqual(
            [s[0] for s in cause.covered(rows, [0, 0.01], gap, 0.001)], [2, 3]
        )
        self.assertFalse(cause.covered(rows, [0, 0.01], gap, 1.001))
        self.assertFalse(cause.covered(rows[-1:], [0, 0.01], dict(gap, gap=8000), 0))

    def test_archive(self):
        report = cause.archive()
        self.assertEqual(set(report["n02"]), {"O", "A"})
        result = report["long04"]
        self.assertEqual(len(result["original_failures"]), 5)
        self.assertEqual(result["adjacent"], 2550 - 12)
        a, b = result["cases"]
        for i, c in enumerate([a, b]):
            self.assertEqual(
                [c[k] for k in ("index", "segment", "template", "step")],
                [2355 + 60 * i, 12, i, 3],
            )
            self.assertEqual(c["all_peers"]["n"], 140 + i)
            self.assertEqual(c["segment_peers"]["n"], 10)
            self.assertEqual([len(v) for v in c["covered"]], [3, 1+i])
            self.assertEqual(c["all_peers"]["post"][-1], [1128.2, 1116.6][i])
        self.assertEqual([a["post"], b["post"]], [6811.2, 6820.3])

    def test_first_check(self):
        row = {
            "stage": "private", "sequence": 7, "arm": 11, "phase": 1, "step": 1,
            "fault": 3, "category": 2, "source": 2, "line": 91,
        }
        key = (12345, 0, 1)
        result = witness(row, key)
        self.assertNotIn("stage", result)
        self.assertEqual(
            [result[x] for x in ("attempt", "block", "position", "fault")], [*key, 3]
        )
        for change in [
            {"fault": True},
            {"extra": 2},
            {"source": 0},
            {"phase": 5},
            {"category": 9},
        ]:
            self.assertEqual(witness(row | change, key)["fault"], 0)
        self.assertEqual(witness(None, key)["fault"], 0)

    @patch.object(subprocess, "CREATE_NO_WINDOW", 0, create=True)
    @patch.object(system, "dedicated", return_value=1470)
    @patch.object(system, "counters", return_value=(1048576, 2, 3, 4))
    @patch.object(
        system,
        "tree",
        return_value={
            1: "clearroll.exe",
            2: "clearroll-host.exe",
            3: "msedgewebview2.exe",
            4: "msedgewebview2.exe",
        },
    )
    @patch.object(subprocess, "check_output")
    def test_stop_row_is_not_previous_good_row(self, query, *_):
        monitor = system.Monitor(1)
        query.return_value = b"85,100,84,20"
        self.assertEqual(monitor.sample()["adapter_vram_pct"], 85)
        query.return_value = b"7042,8188,58,15"
        with self.assertRaises(Reject) as stop:
            monitor.sample(True)
        info = stop.exception.numbers
        self.assertEqual([info[k] for k in ("used", "total", "temp")], [7042, 8188, 58])
        failed = info["failed_sample"]
        self.assertEqual(failed["host_vram_mib"], 1470)
        self.assertAlmostEqual(failed["adapter_vram_pct"], 100 * 7042 / 8188)
        self.assertGreaterEqual(failed["through"] + 0.0005, failed["wall_s"])
        with self.assertRaises(Reject) as early:
            monitor.sample(False)
        self.assertNotIn("host_vram_mib", early.exception.numbers["failed_sample"])
        query.return_value = b"10,100,85,5"
        with self.assertRaisesRegex(Reject, "^adapter$"):
            monitor.sample()
        for invalid in (b"unavailable", b"0,0,50,0", b"-1,100,20,50"):
            query.return_value = invalid
            with self.assertRaisesRegex(Reject, "adapter query") as error:
                monitor.sample(True)
            self.assertNotIn(
                "adapter_vram_pct", error.exception.numbers["partial_sample"]
            )
