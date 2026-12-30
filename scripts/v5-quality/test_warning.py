"""No driver, host or gate needed. Scripted readings reach the research guard."""
import ctypes
from itertools import count
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from cell import Stop
from cross_cell import signature
from cross_run import Guard
from recovery_study import margin
from resource_watch import Stop as WatchStop
from warning_review import intervention, owners


class Exposure(unittest.TestCase):
    def setUp(self):
        self.bridge = [dict(accounts=dict(start=i/2, end=i/2+.1), vram_used_mib=2518)
                       for i in range(61)]
        self.local = [210]*61
        self.arms = [dict(owner=[50, 50], idle=2358),
                     dict(owner=[210, 210], entry=[2518]*5),
                     dict(owner=[50, 50], entry=[2358]*5)]

    def result(self):
        return intervention(self.arms, self.bridge, self.local)

    def test_five_seconds_and_next_five_points_are_distinct(self):
        self.assertTrue(self.result()["hit"])
        self.bridge[11]["vram_used_mib"] = 2486
        self.assertFalse(self.result()["hit"])
        self.bridge[11]["vram_used_mib"] = 2487
        self.assertTrue(self.result()["hit"])
        self.arms[1]["entry"][-1] = 2486
        self.assertFalse(self.result()["hit"])

    def test_unobserved_or_unreleased_allocation(self):
        for series, bad in [(self.local, 193), (self.arms[1]["owner"], 227),
                            (self.arms[2]["owner"], 67)]:
            before = series[-1]
            series[-1] = bad
            with self.assertRaisesRegex(Stop, "intervention"):
                self.result()
            series[-1] = before
        self.arms[2]["entry"][0] = 2487
        self.assertFalse(self.result()["card_restored"])

    def test_owner_binding(self):
        owner = dict(pid=5, birth=17)
        m = dict(owner=owner, luid=1)
        row = dict(owner_mib=50, accounts=dict(pdh=7), vram_total_mib=8188,
                   owner_binding=signature([owner, 1, 7, 50]))
        self.assertEqual(owners([row], m), [50])
        for change in (dict(luid=2), dict(owner=dict(pid=5, birth=18))):
            with self.assertRaises(Stop):
                owners([row], dict(m, **change))
        with self.assertRaises(Stop):
            owners([dict(row, accounts=dict(pdh=8))], m)


class Shadow(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root, self.ids = Path(tmp.name), count()
        self.physical = self.commit = 20000

        # Guard bound available_mib at import. Replace only its Win32 dependency.
        def read(status):
            ctypes.c_uint64.from_buffer(status, 16).value = self.physical << 20
            ctypes.c_uint64.from_buffer(status, 32).value = self.commit << 20
            return 1

        kernel = SimpleNamespace(GlobalMemoryStatusEx=read)
        api = SimpleNamespace(create_string_buffer=ctypes.create_string_buffer,
                              c_uint32=ctypes.c_uint32, c_uint64=ctypes.c_uint64,
                              windll=SimpleNamespace(kernel32=kernel))
        for mock in (patch("time.sleep"), patch("cross_run.owns_gate", return_value=True),
                     patch("memory_guard.ctypes", api)):
            mock.start()
            self.addCleanup(mock.stop)

    def cycle(self, entry, end, *, empty=True, gpu=0):
        # Each call uses a different watch, fresh five-point entry and independent log.
        with Guard(self.root/str(next(self.ids)), "shadow", None, 8188) as watch:
            tick = count(0, .125).__next__
            watch.clock, watch.zero, watch.last = tick, 0, tick()
            readings = iter(entry)
            watch.read = lambda: (f"60,{gpu},{next(readings, end)},8188", True, 55)
            watch.admit(3100, exclusive=True, clear=True)
            watch.follow(Mock(poll=lambda: 0), lambda: "drain", 119)
            watch.drain(lambda: empty)
            watch.tick("drain")
            watch.finish(lambda: empty)

    def test_memory_is_scripted_and_both_floors_still_apply(self):
        self.physical = 16384
        with self.assertRaisesRegex(WatchStop, "sys_mem_breach"):
            self.cycle([2518]*5, 2518)
        self.physical, self.commit = 20000, 16384
        with self.assertRaisesRegex(WatchStop, "commit_breach"):
            self.cycle([2518]*5, 2518)
        self.physical = self.commit = 16385
        self.cycle([2518]*5, 2518)

    def test_same_total_different_owners(self):
        # Hidden truth is intentionally unavailable to the card sensor. Both plateaus
        # have the same exit and next entry. A permissive rule masks the second cause.
        for background, retained in ((160, 0), (0, 160), (80, 80)):
            level = 2358 + background + retained
            with self.assertRaisesRegex(WatchStop, "drain_time"):
                self.cycle([2358]*5, level)
            self.cycle([level]*5, level)
        with self.assertRaisesRegex(WatchStop, "drain_time"):
            self.cycle([2518]*5, 2518, empty=False)

    def test_fresh_admission_still_rejects(self):
        for points, gpu, flag in (([2518, 2518, 2876, 2518, 2518], 0, "headroom"),
                                  ([2518]*5, 40, "gpu_load_breach")):
            with self.assertRaisesRegex(WatchStop, flag):
                self.cycle(points, 2518, gpu=gpu)

    def test_rising_floor_with_and_without_warnings(self):
        for step, expected in [(160, [358, 198, 38, -122]),
                               (100, [418, 318, 218, 118, 18, -82])]:
            base = 2358
            for slack in expected:
                level = base + step
                self.assertEqual(margin(8188, level), slack)
                if step > 128:
                    with self.assertRaisesRegex(WatchStop, "drain_time"):
                        self.cycle([base]*5, level)
                else:
                    self.cycle([base]*5, level)
                if slack > 0:
                    self.cycle([level]*5, level)
                else:
                    with self.assertRaisesRegex(WatchStop, "headroom"):
                        self.cycle([level]*5, level)
                base = level


if __name__ == "__main__":
    unittest.main()
