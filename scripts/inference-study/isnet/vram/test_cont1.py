"""Local synthetic tests. No Windows API, clock sleep or host."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import capture_cont1 as c
import test_cont1_oracle as independent


class Synthetic(unittest.TestCase):
    def setUp(self):
        self.t = 0
        self.guard = SimpleNamespace(deadline=900, free=lambda: self.step(1))
        self.read = Mock(side_effect=lambda: self.step(2))
        self.native = Mock(side_effect=lambda: self.step(10))
        self.partial = {}
        self.stage = {}
        self.table = object.__new__(c.ClockTable)
        self.table.hz = 1000

        def count():
            self.native()
            return 9

        def drain(dest, count):
            dest[:] = [4, 3, 2]*count
            return 0

        self.table.collect = count
        self.table.drain = drain
        self.enterContext(patch.object(c, "now", self.clock))

    def step(self, ms):
        self.t += ms*1_000_000

    def clock(self):
        self.t += 1000
        return self.t

    def wait(self, seconds):
        self.assertEqual(seconds, .08)
        self.step(80)

    def arm(self, arm):
        return c.block(arm, self.native, self.table, self.guard, self.read,
                       lambda: None, self.stage, self.partial, wait=self.wait)[0]

    def test_basic_fail_closed(self):
        table = object.__new__(c.Basic)
        table.hz = 10**7
        table.rows = []
        for error in (-2, -1, 1, 9):
            table.probe = Mock(return_value=error)
            with self.assertRaises(RuntimeError):
                table.plain()
            table.probe.assert_called_once_with(0, None)
            with self.assertRaises(RuntimeError):
                table.check()
            self.assertFalse(table.rows)
        def fake(pid, parts):
            self.assertEqual(pid, 0)
            if parts is not None:
                parts[:] = [100, 200, 300]
            return 0

        table.probe = fake
        self.assertIsNone(table.plain())
        self.assertEqual(table.check(), 600)
        with self.assertRaises(RuntimeError):
            table.read([[0, 58000, 600]])
        calls = [[0, 60000, 600]]
        table.read(calls)
        self.assertEqual(calls[0][2], [100, 200, 300])
        self.assertFalse(table.rows)

    def test_quiet_lead_in(self):
        from quiet_cont1 import quiet
        rows = [[i*5000, 4096, 14, 84, True, True, True, 29.9, True] for i in range(37)]
        self.assertEqual(quiet(rows[:5]), "pending")
        self.assertEqual(quiet(rows[:6]), "eligible")
        with self.assertRaises(ValueError):
            quiet(rows[:7])
        for k, bad in [(1, 4095), (1, 4353), (2, 15), (3, 85), (4, False),
                       (5, False), (6, False), (7, 30), (8, False)]:
            sample = [r[:] for r in rows]
            sample[3][k] = bad
            self.assertEqual(quiet(sample[:6]), "pending")
        for row in rows:
            row[2] = 32
        self.assertEqual(quiet(rows), "unadmitted")

    def test_dense_before_original_preflight(self):
        from quiet_cont1 import dense
        rows = [[i*10**9, 4096, 14, 84, True, True, True, 29.9, True] for i in range(181)]
        self.assertEqual(dense(rows[:11]), "pending")
        self.assertEqual(dense(rows[:12]), "eligible")
        for ns in (11*10**9-1, 12*10**9+1):
            with self.assertRaises(ValueError):
                dense(rows[:11]+[[ns, *rows[11][1:]]])
        exact = [r[:] for r in rows]
        for r in exact[:-12]:
            r[2] = 15
        self.assertEqual(dense(exact), "eligible")
        exact[-1][0] += 1
        self.assertEqual(dense(exact), "unadmitted")
        rows[6][2] = 15
        self.assertEqual(dense(rows[:18]), "pending")
        self.assertEqual(dense(rows[:19]), "eligible")
        for row in rows:
            row[2] = 30
        self.assertEqual(dense(rows), "unadmitted")

    def test_crossovers(self):
        for factor in ("NL", "NS"):
            data = [self.arm(factor[int(tag == "B")]) for tag in "ABBABAAB"]
            self.assertTrue(independent.review(factor, data, 1000)["bothClean"])
            self.assertEqual(self.read.call_count, 128)
            self.assertEqual(self.native.call_count, sum(1+(r[2] is not None)
                             for b in data for r in b["rows"]))
            self.native.reset_mock()
            self.read.reset_mock()

    def test_online_clock_failure(self):
        for ticks in (-1, -2, -3, -4, 100):
            self.table.collect = lambda: ticks
            with self.assertRaises(RuntimeError):
                self.arm("L")
            self.read.assert_not_called()

    def test_failed_readback(self):
        for value in (0, -1):
            self.table.drain = lambda *_: value
            with self.assertRaises(RuntimeError):
                self.arm("L")
            self.assertEqual(len(self.partial["rows"]), 16)

    def test_no_read_after_check_failure(self):
        for arm in "NSL":
            for fail_at in (1, 2):
                self.native.reset_mock()

                def crash():
                    if self.native.call_count == fail_at:
                        raise RuntimeError("external-load")
                    self.step(10)

                self.native.side_effect = crash
                with self.assertRaisesRegex(RuntimeError, "external-load"):
                    self.arm(arm)
                self.assertEqual(self.native.call_count, fail_at)
                self.read.assert_not_called()

    def test_deadline_precedes_guard_and_pdh(self):
        for arm in "NSL":
            self.native.side_effect = lambda: self.step(470)
            with self.assertRaises((RuntimeError, TimeoutError)):
                self.arm(arm)
            self.read.assert_not_called()
        self.guard.deadline = self.t/1e9+.06
        with self.assertRaisesRegex(RuntimeError, "late"):
            self.arm("S")
        self.read.assert_not_called()

    def test_stale_ack_and_join(self):
        with patch.object(c.Channel, "work", lambda *_: (0, 1, 2)):
            with self.assertRaisesRegex(RuntimeError, "ack"):
                self.arm("S")
            self.read.assert_not_called()
        channel = c.Channel(self.native)
        channel.check(0, self.t+10**9)
        channel.close()
        self.assertFalse(channel.worker.is_alive())
        with self.assertRaises(RuntimeError):
            channel.check(0, self.t+10**9)

    def test_reversal_between_phases(self):
        for arm in "NLS":
            for fault in ("wake", "main", "free", "pdh"):
                stage = {}
                guard = SimpleNamespace(deadline=900, free=Mock(side_effect=lambda: self.step(1)))

                def backwards():
                    bad = {"wake": "wait", "main": "regular", "free": "free", "pdh": "pdh"}[fault]
                    if stage.get("stage") == bad:
                        stage["seen"] = stage.get("seen", 0)+1
                        if stage["seen"] == (2 if fault in ("free", "wake") else 1):
                            self.step(-100)
                    return self.clock()

                with patch.object(c, "now", backwards), self.assertRaises(RuntimeError):
                    c.block(arm, self.native, self.table, guard, self.read, lambda: None,
                            stage, {}, wait=self.wait)
                if fault in ("wake", "main"):
                    guard.free.assert_not_called()
                self.read.assert_not_called()

    def test_outer_timeout_quarantines(self):
        import os
        import subprocess
        from pathlib import Path
        from unittest.mock import mock_open
        marker = mock_open()
        with patch.dict(os.environ, ORCA_EXPERIMENT_ACTIVE="DIR08-CONT1-C1-split01"), \
                patch.object(Path, "exists", return_value=False), \
                patch.object(Path, "open", marker), \
                patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired("own", 880)) as run:
            with self.assertRaises(subprocess.TimeoutExpired):
                c.supervised(Path("driver.py"), "build", "C1-split01")
            self.assertEqual(run.call_args.kwargs["timeout"], 880)
            marker().write.assert_called_once_with("C1-split01")
        with patch.dict(os.environ, ORCA_EXPERIMENT_ACTIVE="DIR08-CONT1-C1-low01"), \
                patch.object(Path, "exists", return_value=True), patch.object(subprocess, "run") as run:
            with self.assertRaisesRegex(RuntimeError, "quarantine"):
                c.supervised(Path("driver.py"), "build", "C1-low01")
            run.assert_not_called()

    def test_protection_failure(self):
        for arm in "NSL":
            self.guard.free = Mock(side_effect=RuntimeError("ladder-reserve"))
            with self.assertRaisesRegex(RuntimeError, "ladder-reserve"):
                self.arm(arm)
            self.read.assert_not_called()


if __name__ == "__main__":
    unittest.main()
