from copy import deepcopy
import unittest

import api14


class Direct(unittest.TestCase):
    def test_native_events(self):
        for role, event in (("F", "model_loading_uri"), ("M", "model_loading_array")):
            pair = [dict(cat="Session", pid=7, ph="X", dur=800, ts=10, name=event),
                    dict(cat="Session", pid=7, ph="X", dur=1500, ts=850,
                         name="session_initialization")]
            self.assertEqual(api14.events(pair, role, 7, 2_500_000), [[10,800], [850,1500]])
            for change in (dict(name="model_run"), dict(ph="B"), dict(cat="Node"), dict(pid=1), dict(pid=7.0),
                           dict(ts=809), dict(dur=5000), dict(dur=True)):
                data = deepcopy(pair)
                data[1].update(change)
                self.assertRaises(ValueError, api14.events, data, role, 7, 2_500_000)
            for bad in ([], pair[:1], pair+pair, pair[::-1]):
                self.assertRaises(ValueError, api14.events, bad, role, 7, 2_500_000)

    def test_clocks(self):
        values = [0, 0, 1_000_000, 0, 2_000_000, 15_625_000]
        self.assertEqual(api14.durations(values, 3)[1], [0, 15_625_000])
        self.assertRaises(ValueError, api14.durations, [0]*10, 5, "L")
        self.assertRaises(ValueError, api14.durations, [0]*16, 8, "M")
        for bad in (values[:-1], values[:4]+[10,0], values[:5]+[1], values[:5]+[40_000_000]):
            self.assertRaises(ValueError, api14.durations, bad, 3)

    def test_continuity(self):
        api14.continuity(1, [], 1.2, False)
        api14.continuity(1, [2, 3, 4], 5, True)
        for points, now, required in (([], 2.01, False), ([], 1.1, True), ([2.01], 2.1, True),
                                      ([1.1, 2.2, 2.3], 2.4, True), ([1.1], 2.2, True)):
            self.assertRaises(ValueError, api14.continuity, 1, points, now, required)
