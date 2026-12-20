"""Offline counterexamples for the target pre-screen and allocation scenarios."""

import unittest
from unittest.mock import Mock, mock_open, patch

import allocation_model as model
import target_screen as T


def point(ms, free=5496):
    return [ms, free, 29, 84, True, True, True, 39.99, True]


def record():
    return dict(batch="png-a-02", baseline="c5aa873", required=5496, hosts=0, rawAccess=False,
                done=0, points=[point(t) for t in (0, 5000, 12000)], state="eligible")


class Screen(unittest.TestCase):
    def test_threshold(self):
        data = record()
        self.assertEqual(T.floor(), 5496)
        self.assertEqual(T.replay(data)["eligible"], 3)
        self.assertEqual(T.evaluate(data["points"], 5500)["state"], "pending")
        for i, value in enumerate((7001, 5495, 30, 85, False, False, False, 40, False)):
            rows = record()["points"]
            rows[1][i] = value
            if i == 0:
                self.assertRaises(ValueError, T.evaluate, rows, 5496)
            else:
                self.assertEqual(T.evaluate(rows, 5496)["longest"], 1)
                self.assertRaises(ValueError, T.replay, data | dict(points=rows))

    def test_first_decision(self):
        rows = [point(i * 5000, 5384) for i in range(121)]
        stopped = record() | dict(state="unadmitted", points=rows)
        self.assertEqual(T.replay(stopped)["below"], 121)
        for points in (rows[:-1], rows + [point(605000)], record()["points"] + [point(17000)],
                       [point(7001)], [point(0), point(4999)], [point(0), point(7001)]):
            self.assertRaises(ValueError, T.replay, stopped | dict(points=points))
        rows[-3:] = [point(t) for t in (590000, 595000, 600000)]
        self.assertRaises(ValueError, T.replay, stopped)
        self.assertEqual(T.replay(stopped | dict(state="eligible"))["longest"], 3)

    def test_no_claims(self):
        for edit in (dict(required=5384), dict(required=8193), dict(done=1), dict(done=False),
                     dict(hosts=1), dict(rawAccess=0), dict(rawAccess=True), dict(state="pending"),
                     dict(batch="png-a-01"), dict(baseline="drift"), dict(path="private"),
                     dict(allow_br=True), dict(points=[])):
            self.assertRaises(ValueError, T.replay, record() | edit)
        for i, value in enumerate((True, 5496.0, -1, 151, 1, 0, None, float("nan"), 1)):
            data = record()
            data["points"][0][i] = value
            self.assertRaises(ValueError, T.replay, data)
        with patch.object(T.L, "read", return_value={}):
            self.assertRaisesRegex(ValueError, "history", T.replay, record())
        read = T.L.read
        for name in ("evidence3.json", "survey-a.json"):
            with patch.object(T.L, "read", lambda p: {} if p.name == name else read(p)):
                self.assertRaisesRegex(ValueError, "history", T.replay, record())

    def test_fast_sensor_and_higher_floor(self):
        clock = 0

        def sleep(seconds):
            nonlocal clock
            clock += int(seconds * 1e9)

        log = Mock(open=mock_open())
        with patch.object(T.time, "monotonic_ns", lambda: clock), patch.object(T.time, "sleep", sleep):
            data = T.collect(lambda: point(0, 5600)[1:], log, 5600)
            self.assertEqual(T.replay(data)["elapsedMs"], 10000)
            self.assertEqual(data["required"], 5600)
            denied = T.collect(lambda: point(0, 5599)[1:], log, 5600)
            self.assertEqual(T.replay(denied)["state"], "unadmitted")
            self.assertRaises(ValueError, T.collect, None, log, 5495)


class Allocation(unittest.TestCase):
    def test_full_tier_and_pack(self):
        r = model.frame(6000, 4000)
        self.assertEqual(r["previewSource"], 3400 * 2266 * 12)
        self.assertEqual(r["plane"], 288000000)
        self.assertEqual(r["meterSource"], 1600 * 1066 * 12)
        sources = r["previewSource"] + r["meterSource"]
        self.assertEqual(r["pack"] - sources, 54 * 24000000)
        self.assertEqual(r["viewPair"] - sources, 60 * 24000000)
        self.assertEqual(model.frame(1600, 1200)["meterSource"], 0)
        self.assertEqual(model.frame(99, 101)["packed"], 60000 - 4)
        self.assertEqual(model.frame(3400, 2000)["previewSource"], 0)
        self.assertRaises(ValueError, model.frame, True, 100)

    def test_dir_switch(self):
        self.assertEqual(model.frame(6562, 4000)["dirPlanes"], 9)
        self.assertEqual(model.frame(6563, 4000)["dirPlanes"], 8)
        all_rows = model.scenarios()
        self.assertEqual(all_rows["png24"]["heapMinusScenario"], 144 - 1600 * 1066 * 12 / model.MIB)
        self.assertNotIn("oldHeap", all_rows["png33"])
        self.assertEqual(all_rows["png33"]["dirPayload"] * model.MIB,
                         8 * 12 * 7008 * 4672 + 12 * (3400 * 2266 + 1600 * 1066))

    def test_sensor_order_and_guide(self):
        base = model.bayer(7008, 4672, False)
        guided = model.bayer(7008, 4672, True)
        self.assertEqual(base["mosaic"], 65482752)
        self.assertEqual(base["strip"], 7008 * (260 * 12 + 272 * 16))
        self.assertEqual(base["recoveryWithGuide"], 7008 * 280 * 4)
        self.assertEqual(guided["guideSolve"], (3 * 1752 * 1168 + 876 * 584) * 16)
        self.assertEqual(guided["openPayload"] - base["openPayload"],
                         guided["guideSolve"] - base["recoveryWithGuide"])
        self.assertNotEqual(base["strip"], model.bayer(4672, 7008, False)["strip"])
        self.assertEqual(model.bayer(11, 9, True)["mosaic"], 200)
        self.assertRaises(ValueError, model.bayer, 7008, 4672, 1)

    def test_persistent_is_not_pool(self):
        rows = model.scenarios()
        for key, count in (("png12", 8), ("png24", 8), ("png33", 7)):
            r = rows[key]
            sources = r["plane"] + r["previewSource"] + r["meterSource"]
            self.assertEqual(r["dirPool"], count * r["plane"])
            self.assertEqual(r["dirPayload"] - r["dirPool"], sources)
            self.assertEqual(r["previewDir"] - sources, 8 * r["previewSource"])
            self.assertEqual(r["retained"] - sources, 2 * r["plane"])
        self.assertEqual(round(rows["png24"]["retained"], 2), 931.66)
        self.assertNotIn("oldExportSettled", rows["png33"])
