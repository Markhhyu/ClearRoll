"""Counterexamples. No real process, counter, camera file or device is opened."""
from itertools import count
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from cell import Stop
from guarded import QualityWatch
from memory_guard import with_memory
from recovery_study import comparison, margin, summarize
from replay import samples
from resource_watch import Stop as WatchStop
from test_replay import rows
from vram_trace import drain


class Separation(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.ids = count()
        sleep = patch("time.sleep")
        sleep.start()
        self.addCleanup(sleep.stop)

    def cycle(self, entry, post, *, free=True, power=True, gpu=0, memory=20000,
              exclusive=True, clear=True, total=8188):
        """Drive the existing quality monitor with scripted readings, including two exit rows."""
        used = iter(list(entry) + [2000, 2000])
        def read():
            return (f"60,{gpu},{next(used, post)},{total}", power, 55)
        monitor = with_memory(QualityWatch, lambda: (memory, memory))
        with monitor(self.root / str(next(self.ids)), "host", read=read,
                     clock=count(0, .125).__next__) as watch:
            watch.admit(3100, exclusive=exclusive, clear=clear)
            watch.follow(Mock(poll=lambda: 0), lambda: "drain", 119)
            watch.drain(lambda: free)
            watch.tick("drain")
            watch.finish(lambda: free)

    def test_strict_rounded_boundary(self):
        self.assertEqual([margin(8188, x) for x in (2875, 2876, 2877)], [1, 0, -1])
        self.cycle([2875]*5, 2875)
        # The unrounded expression still leaves 1.24 MiB when x=2876.
        with self.assertRaisesRegex(WatchStop, "headroom"):
            self.cycle([2000, 2000, 2876, 2000, 2000], 2000)
        for bad in (None, True, -1, 8189, float("nan"), float("inf")):
            with self.subTest(bad=bad), self.assertRaises((Stop, ValueError)):
                margin(8188, bad)

    def test_two_directions_with_independent_five_point_sequences(self):
        # A separate synthetic cycle is a counterexample, never a continuation of a failure.
        self.assertEqual(comparison(8188, 2358, 2487),
                         dict(relative_slack=-1, hypothetical_slack=389))
        with self.assertRaisesRegex(WatchStop, "residual"):
            self.cycle([2358]*5, 2487)
        self.cycle([2487]*5, 2487)
        self.assertEqual(comparison(8188, 2800, 2928),
                         dict(relative_slack=0, hypothetical_slack=-52))
        self.cycle([2800]*5, 2928)
        with self.assertRaisesRegex(WatchStop, "headroom"):
            self.cycle([2928]*5, 2928)
        self.assertEqual(comparison(8188, 2747, 2875)["hypothetical_slack"], 1)
        self.assertEqual(comparison(8188, 2748, 2876)["hypothetical_slack"], 0)

    def test_successive_relative_checks_can_hide_a_rising_baseline(self):
        # Each simulated cycle takes a separate five-point entry. No counters are reused.
        for baseline in range(2358, 2958, 100):
            with self.subTest(entry=baseline):
                self.cycle([baseline]*5, baseline+100)
        self.assertEqual(margin(8188, 2858), 18)
        self.assertEqual(margin(8188, 2958), -82)
        with self.assertRaisesRegex(WatchStop, "headroom"):
            self.cycle([2958]*5, 2958)

    def test_both_memory_conditions_can_hold_while_processes_are_busy(self):
        self.assertEqual(comparison(8188, 2358, 2358),
                         dict(relative_slack=128, hypothetical_slack=518))
        with self.assertRaisesRegex(WatchStop, "residual"):
            self.cycle([2358]*5, 2358, free=False)
        for kwargs in [dict(gpu=40), dict(power=False), dict(memory=16384),
                       dict(exclusive=False), dict(clear=False)]:
            with self.subTest(kwargs=kwargs), self.assertRaises(WatchStop):
                self.cycle([2358]*5, 2358, **kwargs)

    def test_late_reading_marker_and_exit_codes_cannot_supply_slack(self):
        trace = rows()
        for i in (8, 9):
            trace[i]["vram_used_mib"] = 2500
        trace[-3]["vram_used_mib"] = 2656
        trace[-2]["vram_used_mib"] = 2700
        trace[-1].update(ts_mono_s=trace[8]["ts_mono_s"]+5, vram_used_mib=2200)
        stats = summarize(trace, 8188)
        self.assertEqual((stats["fresh"], stats["late"]), (2, 1))
        self.assertEqual(stats["relative_slack_range"], [-72, -28])
        self.assertEqual(stats["hypothetical_slack_range"], [176, 220])
        trace[-1] = dict(breach_flags=["residual", "drain_time"])
        self.assertEqual(summarize(trace, 8188), dict(stats, late=0))
        trace[9]["exit_code"] = None
        with self.assertRaisesRegex(Stop, "exits"):
            summarize(trace, 8188)

    def test_final_checks_are_distinct_from_the_numeric_comparison(self):
        trace = rows()
        trace.insert(-1, dict(trace[-2]))
        for i, r in enumerate(trace, 1):
            r.update(seq=i, ts_mono_s=1+i/4, elapsed_s=i/4, idle_cpu_limit_pct=None,
                     accounts={k: dict(after=False) for k in ("worker", "target")})
        scans = [[.8, True]] + [[r["ts_mono_s"]+.01, True] for r in trace[-4:-1]]
        self.assertEqual(drain(trace, scans)["tail"], [128]*4)
        for index in range(-4, 0):
            trace[index]["vram_used_mib"] += 1
            with self.subTest(index=index), self.assertRaises(Stop):
                drain(trace, scans)
            trace[index]["vram_used_mib"] -= 1
        with self.assertRaises(Stop):
            drain(trace[:-1], scans[:-1])
        for key in ("worker", "target"):
            trace[-1]["accounts"][key]["after"] = True
            with self.subTest(key=key), self.assertRaises(Stop):
                drain(trace, scans)
            trace[-1]["accounts"][key]["after"] = False
        trace[-1]["ts_mono_s"] = trace[8]["ts_mono_s"]+5
        with self.assertRaisesRegex(Stop, "recovery"):
            drain(trace, scans)

    def test_do_not_reuse_old_points_for_new_entry(self):
        trace = [dict(r, idle_cpu_limit_pct=None) for r in rows()]
        samples(trace, 0, 8188, observe_cpu=True)
        with self.assertRaisesRegex(ValueError, "cell_order"):
            samples(trace, trace[-1]["ts_mono_s"], 8188, observe_cpu=True)
        for bad in (trace[1:], trace[-4:]+trace[4:], trace[:4]+trace[5:]):
            with self.assertRaises(ValueError):
                samples(bad, 0, 8188, observe_cpu=True)
        for update in (dict(gap_s=1.01), dict(vram_total_mib=8192),
                       dict(breach_flags=["ownership"]), dict(commit_mib=16384)):
            changed = trace.copy()
            changed[2] = dict(changed[2], **update)
            with self.subTest(update=update), self.assertRaises(ValueError):
                samples(changed, 0, 8188, observe_cpu=True)
