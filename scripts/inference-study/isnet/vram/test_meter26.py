import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from meter26 import Owner, gaps, reading


class Meter(unittest.TestCase):
    def test_boundaries(self):
        self.assertEqual(gaps([.25, .5, 1.5], 2.5)[1], [False, True, True])
        for pts, end in [([1.000000001, 1.5], 2), ([.5, 1.500000001], 2),
                         ([.5, 1], 2.000000001), ([.5, .5], 1), ([.5], 1),
                         ([.5, 1], float("nan"))]:
            with self.assertRaises(RuntimeError):
                gaps(pts, end)

    def test_missing(self):
        self.assertEqual(reading({}, 1, False), "no-instance")
        self.assertEqual(reading({1: {"local": 0, "shared": 0}}, 1, False), "no-positive-local")
        good = dict(local=1, shared=0)
        self.assertEqual(reading({1: good}, 1, True), (1, 0))
        for values in ({}, {1: {}}, {1: dict(local=float("nan"), shared=0)}, {2: good}, {1: good, 2: good},
                       {1: dict(local=6145, shared=0)}):
            with self.assertRaises(RuntimeError):
                reading(values, 1, True)

    def test_change_between_checks(self):
        for field, value, kind in [("pid", 2, "pid"), ("_handle", 9, "handle"),
                                   ("args", ["other"], "image"), ("poll", lambda: 0, "alive"),
                                   ("poll", lambda: 1, "alive"), ("child", None, "child")]:
            basic = Mock()
            token = Owner(basic, Mock(), Path("a"), lambda p: 1)
            token.child = SimpleNamespace(pid=1, args=["a"], poll=lambda: None, _handle=2)
            basic.probe.side_effect = lambda *_: setattr(
                token if field == "child" else token.child, field, value)
            with self.assertRaises(RuntimeError):
                token.guard(1)
            self.assertEqual((token.failure, token.count), ("after-" + kind, 0))

    def test_join_before_shutdown(self):
        from meter26 import Acquisition, instrument
        from reliable11 import sampler_exit
        from threading import Event, Thread
        from time import perf_counter

        class Host:
            def __init__(self):
                self.start = perf_counter()
                self.proc = Mock()
                self.proc.poll.return_value = None

            def rpc(self, method):
                self.proc.wait(timeout=10)

        class Base:
            __exit__ = sampler_exit

        class Observed(Acquisition, Base):
            pass

        for fault in ("ok", "early", "failed", "blocked"):
            token = Mock(failure=None)
            guard, log = SimpleNamespace(), {}
            with instrument(Host, guard, token, log):
                obs = Observed()
                obs.h, obs.guard = Host(), guard
                with self.assertRaisesRegex(RuntimeError, "sampler-running"):
                    obs.h.rpc("shutdown")
                obs.done = Event()
                obs.failure = None

                def work():
                    obs.done.wait(1)
                    if fault == "failed":
                        obs.failure = RuntimeError("late-error")

                obs.thread = Thread(target=work)
                obs.thread.start()
                if fault == "early":
                    obs.h.proc.poll.return_value = 0
                if fault == "blocked":
                    obs.thread.join(0)
                    obs.done.set()
                    obs.thread.join(1)
                    obs.thread = Mock()
                    obs.thread.is_alive.return_value = True
                if fault == "ok":
                    obs.__exit__(None, None, None)
                    obs.h.rpc("shutdown")
                    self.assertTrue(log["joined"] <= log["shutdown"] <= log["exit"])
                else:
                    with self.assertRaises(RuntimeError):
                        obs.__exit__(None, None, None)
                    self.assertNotIn("shutdown", log)

    def test_before_filter(self):
        from meter26 import StrictQuery
        import re
        target = "pid_4_luid_0x0_0x1_"
        source = Mock()
        token = SimpleNamespace(child=SimpleNamespace(pid=4))
        checked = StrictQuery(source, token, 1, re.compile(r"pid_(\d+)_luid_0x(\d+)_0x(\d+)_"))
        for value in (None, -1, float("nan"), float("inf"), True):
            source.read_array.return_value = ({target: value}, None)
            with self.assertRaises(RuntimeError):
                checked.read_array("local")
        source.read_array.return_value = ({target.replace("0x1", "0x2"): 0}, None)
        with self.assertRaises(RuntimeError):
            checked.read_array("local")
        source.read_array.return_value = ({target.replace("pid_4", "pid_5"): None}, None)
        self.assertEqual(checked.read_array("local"), source.read_array.return_value)
