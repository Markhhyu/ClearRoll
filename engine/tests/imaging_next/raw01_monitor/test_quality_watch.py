"""Deterministic synthetic sensor sequences, no device use."""
import itertools
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from quality_watch import QualityWatch
from resource_watch import Stop, Watch


class Done:
    @staticmethod
    def poll():
        return 0


class Admission(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.log = Path(temp.name) / "observations"
        self.sleep = patch("time.sleep")
        self.sleep.start()
        self.addCleanup(self.sleep.stop)

    def run_batch(self, *, monitor=QualityWatch, sample=None, empty=True, drain=True):
        steady = ("60,5,3000,8192", True, 45.3125)
        readings = iter(sample or [])
        with monitor(self.log, "host", read=lambda: next(readings, steady),
                     clock=itertools.count(0, .125).__next__) as w:
            w.admit(2560, exclusive=True, clear=True)
            w.follow(Done(), lambda: "close", 119)
            if drain:
                w.drain(lambda: empty)
            w.finish(lambda: empty)

    def rows(self):
        return [json.loads(s) for s in self.log.read_text().splitlines()]

    def test_timing_still_rejects(self):
        with self.assertRaisesRegex(Stop, "cpu_load_breach"):
            self.run_batch(monitor=Watch)

    def test_cpu_is_recorded_and_drain_restarts(self):
        self.run_batch(sample=[(f"60,5,{used},8192", True, 89)
                               for used in [3100, 3000, 3050, 3100, 3000, 4100, 3400, 3200, 3229]])
        rows = self.rows()
        self.assertEqual(len(rows), 12)
        self.assertEqual(rows[0]["cpu_load_pct"], 89)
        self.assertEqual(rows[5]["ceiling_mib"], 5660)
        self.assertTrue(all(r["campaign_kind"] == "quality_only"
                            and r["timing_claims_allowed"] is False for r in rows))
        self.assertTrue(rows[-1]["complete"])

    def test_failure_is_terminal(self):
        with QualityWatch(self.log, "host", read=lambda: ("85,0,3000,8192", True, 0)) as w:
            with self.assertRaisesRegex(Stop, "temp_breach"):
                w.admit(2560, exclusive=True, clear=True)
            with self.assertRaisesRegex(Stop, "closed"):
                w.drain(lambda: True)
            self.assertEqual(len(self.rows()), 1)

    def test_missing_sensor(self):
        with self.assertRaisesRegex(Stop, "cpu_missing"):
            self.run_batch(sample=[("60,0,3000,8192", True, float("nan"))])

    def test_capacity(self):
        with self.assertRaisesRegex(Stop, "headroom"):
            self.run_batch(sample=[("60,5,3420,8192", True, 10)])

    def test_drain_required(self):
        with self.assertRaisesRegex(Stop, "incomplete"):
            self.run_batch(drain=False)

    def test_live_process(self):
        with self.assertRaisesRegex(Stop, "residual"):
            self.run_batch(empty=False)

    def test_memory_not_reclaimed(self):
        with self.assertRaisesRegex(Stop, "residual"):
            self.run_batch(sample=[("60,0,2800,8192", True, 1)] * 5)
