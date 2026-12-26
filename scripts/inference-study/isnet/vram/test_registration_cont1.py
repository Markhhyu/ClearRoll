"""Counterexamples for unordered hello, registration gaps and stale clocks."""
import unittest
from copy import deepcopy

from replay_host_cont1 import chronology


class Timeline(unittest.TestCase):
    def test_crossing(self):
        marks = dict(start=0, create=1, created=50, constructed=51, init=52, check=53,
                     checked=54, thread=55, hello=65, helloEnd=100, registered=2100,
                     shutdown=2110, shutdownEnd=2120, exit=2200)
        points = list(range(300, 2100, 100))
        reg = [300, 10, 900, 15]
        timing = dict(marks=marks, polls=[[199, False]] + [[p-1, True] for p in points],
                      points=points, calls=24)
        for loop in (60, 101):
            marks["loop"] = loop
            self.assertEqual(chronology(timing, reg, 100)["valid"], 18)
        for key, value in (("loop", 20), ("registered", 2099), ("shutdown", 500),
                           ("created", -1), ("checked", 100)):
            with self.assertRaises(ValueError):
                chronology(dict(timing, marks=dict(marks, **{key: value})), reg, 100)
        for change in (lambda t: t["marks"].pop("init"), lambda t: t["points"].pop(),
                       lambda t: t["polls"][0].__setitem__(1, True),
                       lambda t: t["polls"][4].__setitem__(0, 1),
                       lambda t: t.update(calls=20)):
            bad = deepcopy(timing)
            change(bad)
            with self.assertRaises(ValueError):
                chronology(bad, reg, 100)
        for bad, gap in ((reg, 251), ([1001, 10, 900, 15], 100),
                         ([300, 9, 900, 15], 100), ([300, 10, 890, 15], 100)):
            with self.assertRaises(ValueError):
                chronology(timing, bad, gap)
