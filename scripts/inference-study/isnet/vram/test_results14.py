"""Reject incomplete campaigns, changed evidence and clock inversions."""
from copy import deepcopy
import unittest

from ladder import HERE, read
import results14 as report


class Replay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bundle = read(HERE/"dir14.json")

    def test_replay(self):
        result = report.replay(self.bundle)
        self.assertEqual(result["aa24-1"]["warnings"], 0)
        self.assertGreater(result["bind14-1"]["first"], 1000)
        self.assertEqual(result["reg14-1"]["accepted"], 0)
        self.assertEqual(result["vk14-1"]["accepted"], 12)

    def test_tampering(self):
        for label, keys, value in (
                ("aa24-1", ("data", "entries", 2, "entry", "sample", "row", "cacheHits"), 1),
                ("aa24-1", ("registered", 1, "matched"), False),
                ("bind14-1", ("data", "timing", "marks", "created"), 700),
                ("reg14-1", ("data", "hosts"), 1),
                ("reg14-1", ("handoff", "rows", -1, 2), 0),
                ("vk14-1", ("data", "limit"), 16384),
                ("vk14-1", ("data", "entries", 1, "stats", "commands"), 15),
                ("vk14-1", ("data", "entries", 11, "stats", "barriers"), 99),
                ("vk14-1", ("data", "entries", 2, "exact"), False),
                ("vk14-1", ("data", "entries", 2, "proof", 1), 4096),
                ("vk14-1", ("data", "entries", 2, "row", "wallMs"), .001),
                ("vk14-1", ("data", "elapsed"), 50),
                ("vk14-1", ("receipt", 1), 1),
                ("graph24-1", ("data", "diagnostic", "registration", 0), 900),
                ("observe24-1", ("data", "diagnostic", "costs", "cycle", 0), 80),
                ("api14-1", ("data", "timing", "arms", 2, "role"), "F"),
                ("api14-1", ("data", "timing", "arms", 7, "events", 0, 1), 99999999),
                ("api14-1", ("data", "timing", "before", 0), 2),
                ("api14-1", ("data", "timing", "coverage", 2), 17)):
            with self.subTest(keys=keys):
                data = deepcopy(self.bundle)
                item = data[label]
                for key in keys[:-1]:
                    item = item[key]
                item[keys[-1]] = value
                self.assertRaises(ValueError, report.replay, data)

    def test_perturbation(self):
        data = read(HERE/"dry14.json")
        self.assertTrue(report.disturbance(data)["stable"])
        data["rows"][1]["detail"][0][1][0] += data["hz"]
        self.assertRaises(ValueError, report.disturbance, data)

    def test_direct_rejects_reused_sessions(self):
        for i in range(8):
            packet = deepcopy(self.bundle["api14-1"])
            arms = packet["data"]["timing"]["arms"]
            arms[i]["role"] = "F" if arms[i]["role"] == "M" else "M"
            self.assertRaises(ValueError, report.direct, packet)
        packet = deepcopy(self.bundle["api14-1"])
        t = packet["data"]["timing"]
        t["first"] = 1000.1
        self.assertRaises(ValueError, report.direct, packet)
        packet = deepcopy(self.bundle["api14-1"])
        times = packet["data"]["timing"]["arms"][1]["clocks"]
        times[6] = times[4]
        self.assertRaises(ValueError, report.direct, packet)
        packet = deepcopy(self.bundle["api14-1"])
        arms = packet["data"]["timing"]["arms"]
        arms[0] = deepcopy(arms[3])
        self.assertRaises(ValueError, report.direct, packet)
