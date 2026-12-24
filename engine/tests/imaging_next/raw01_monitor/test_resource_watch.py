"""Offline counterexamples, including loss of the writer before context exit."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from resource_watch import Stop, Watch, parse

GOOD = ("62.5,39.9,3000,8000", True, 12.5)


class WatchTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "samples"

    def rows(self):
        return [json.loads(x) for x in self.path.read_text().splitlines()]

    def test_abort(self):
        script = """
import os, sys
from resource_watch import Watch, Stop
sensor = iter([("60,0,100,1000",True,0),("85,90,780,1000",False,90)])
w = Watch(sys.argv[1], "host", read=lambda:next(sensor))
w.tick("open")
try:
    w.tick("source")
except Stop:
    os._exit(7)
"""
        child = subprocess.run([sys.executable, "-B", "-c", script, self.path],
                               cwd=Path(__file__).parent, timeout=15, check=False)
        self.assertEqual(child.returncode, 7)
        a, b = self.rows()
        self.assertTrue(a["sampled_peak_is_lower_bound"])
        self.assertEqual(set(b["breach_flags"]), {"temp_breach", "vram_breach", "ac_lost"})
        self.assertEqual(b["vram_pct"], 78)

    def test_missing(self):
        for value in ("", "N/A", "nan", "-1", "inf", "1,0"):
            with self.assertRaises(ValueError):
                parse(f"{value},4,100,1000")
        with self.assertRaises(Stop), Watch(self.path, "host", read=lambda: (None, True, 0)) as w:
            w.tick("preview", exit_code=2, timeout=True)
        self.assertEqual(self.rows()[0]["breach_flags"], ["missing", "watchdog_timeout", "exit"])

    @patch("resource_watch.time.sleep")
    def test_admit(self, _):
        with Watch(self.path, "host", read=lambda: GOOD) as w:
            rows = w.admit(2500, exclusive=True, clear=True)
            self.assertEqual(len(self.rows()), 5)
            self.assertEqual(rows[-1]["remaining_mib"], 340)
            self.assertEqual(w.ceiling, 5500)
            w.finish()
        self.assertTrue(self.rows()[-1]["complete"])
        with self.assertRaises(FileExistsError):
            Watch(self.path, "host")

    @patch("resource_watch.time.sleep")
    def test_deny(self, _):
        for reason, sample in [
            ("gpu_load_breach", ("60,40,3000,8000", True, 10)),
            ("cpu_load_breach", (GOOD[0], True, 40)),
            ("cpu_missing", (GOOD[0], True, float("nan"))),
            ("ac_lost", (GOOD[0], None, 0)),
            ("headroom", ("60,0,3400,8000", True, 0)),
            ("ownership", GOOD), ("occupancy", GOOD),
        ]:
            data = iter([GOOD, sample])
            with self.assertRaisesRegex(Stop, reason), Watch(
                self.path, "host", read=lambda data=data: next(data)
            ) as w:
                w.admit(2500, exclusive=reason != "ownership", clear=reason != "occupancy")
            self.path.unlink()

    def test_stale(self):
        for delta in (0, -1, 1.1):
            clock = iter([10, 10+delta])
            with self.assertRaisesRegex(Stop, "stale"), Watch(
                self.path, "desktop", read=lambda: GOOD, clock=lambda clock=clock: next(clock)
            ) as w:
                w.tick("open")
            self.path.unlink()

    @patch("resource_watch.time.sleep")
    def test_budget_and_timeout_type(self, _):
        for seconds, reason in ((True, "admission"), (121, "admission"), (60, "stage_budget")):
            proc = unittest.mock.Mock()
            proc.poll.return_value = 0
            with self.assertRaisesRegex(Stop, reason), Watch(
                self.path, "host", read=lambda: GOOD
            ) as w:
                w.admit(100, exclusive=True, clear=True)
                w.read = lambda: ("62.5,12,3101,8000", True, 1)
                w.follow(proc, lambda: "open", seconds)
            self.path.unlink()

    def test_decimal_cap(self):
        with self.assertRaisesRegex(Stop, "vram_breach"), Watch(
            self.path, "host", read=lambda: ("61.2,1,6386.64,8188", True, 1)
        ) as w:
            w.tick("open")

    def test_exception(self):
        with self.assertRaises(RuntimeError), Watch(self.path, "host", read=lambda: GOOD) as w:
            w.tick("startup")
            raise RuntimeError("private")
        self.assertEqual(self.rows()[-1]["breach_flags"], ["exception"])
        self.assertNotIn("private", self.path.read_text())


if __name__ == "__main__":
    unittest.main()
