import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import screen12 as s


def light():
    return [5000, 1, 60, True, True, True, 10, True]


class TestScreen(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)/"trial"

    def run_case(self, ticks, read=light, **kw):
        return s.record(read, self.path, clock=iter(ticks).__next__, pause=lambda _: None, **kw)

    def test_atomic(self):
        marks = range(0, 13*s.NS, s.NS)
        out = self.run_case(marks)
        self.assertEqual(json.loads(self.path.read_bytes()), out)
        self.assertEqual(out["state"], "eligible")
        with self.assertRaises(FileExistsError) as ctx:
            self.run_case(marks)
        self.assertTrue(ctx.exception.quarantine)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])
        self.assertEqual(json.loads(self.path.read_bytes()), out)

    def test_bad_interval(self):
        for dt in (s.NS-1, 2*s.NS+1):
            with self.assertRaises(ValueError) as ctx:
                self.run_case([0, s.NS, s.NS+dt])
            out = json.loads(self.path.read_bytes())
            self.assertEqual(ctx.exception.screen, out)
            self.assertEqual(out["stage"], "validate")
            self.assertEqual(out["ns"], s.NS+dt)
            self.assertEqual(out["rows"], [[s.NS,*light()], [s.NS+dt,*light()]])
            self.path.unlink()

    def test_bad_sensor(self):
        exc = OSError("private")
        with self.assertRaises(OSError) as ctx:
            self.run_case([0, 1, 2], unittest.mock.Mock(side_effect=[light(), exc]))
        self.assertIs(ctx.exception, exc)
        self.assertEqual(json.loads(self.path.read_bytes()), dict(
            rows=[[1,*light()]], state="failed", stage="query", error="OSError", ns=2))

    def test_clock(self):
        with self.assertRaises(StopIteration):
            self.run_case([0])
        out = json.loads(self.path.read_bytes())
        self.assertEqual((out["rows"], out["stage"], out["ns"]), ([], "clock", None))

    def test_first_error(self):
        failure = OSError()
        with patch.object(s.os, "link", side_effect=failure), self.assertRaises(ValueError) as ctx:
            self.run_case([0, 1, 2])
        self.assertTrue(ctx.exception.quarantine)
        self.assertEqual(ctx.exception.secondary, (failure,))
        self.assertEqual(ctx.exception.screen["rows"][-1][0], 2)
        self.assertFalse(self.path.exists())

    def test_publish_cleanup(self):
        one, two = OSError(), PermissionError()
        with patch.object(s.os, "link", side_effect=one), patch.object(Path, "unlink", side_effect=two):
            with self.assertRaises(ValueError) as ctx:
                self.run_case([0, 1, 2])
            self.assertEqual(ctx.exception.secondary, (one, two))
            self.assertFalse(self.path.exists())

    def test_handoff(self):
        rows = [[i*5*s.NS,*light()] for i in range(5)]
        self.assertEqual(s.transition(rows, 4608), ("eligible", 3))
        rows[-1][0] += 2*s.NS+1
        with self.assertRaises(ValueError):
            s.transition(rows, 4608)
        rows.pop()
        rows[-1][1] -= 257
        self.assertEqual(s.transition(rows, 4608), ("transition", 3))
        rows.pop()
        rows[0][7] = 30
        self.assertEqual(s.transition(rows, 4608), ("transition", 3))

    def test_perturbation(self):
        rows = [dict(role=x, ns=[1]*16) for x in "ABBABAAB"]
        rows[1]["ns"][0] += 25000000
        s.cost(rows)
        rows[1]["ns"][0] += 1
        with self.assertRaises(ValueError):
            s.cost(rows)


if __name__ == "__main__":
    unittest.main()
