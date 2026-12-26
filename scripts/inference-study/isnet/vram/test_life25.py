"""Do not promote stopped modes or substitute simulated lifecycle observations."""
import unittest

import ladder as L
import life25 as life


class Life(unittest.TestCase):
    def setUp(self):
        self.packet = L.read(L.HERE / "life25.json")

    def test_replay(self):
        outcomes = life.sealed(self.packet)
        self.assertNotIn("default", outcomes)
        self.assertNotIn("budget", outcomes)

    def test_registration(self):
        x = self.packet["budget"]["quality"]
        stop = x["meters"][-1]
        st = stop["status"]
        for field, key, replacement in (
                (x, "execution", "sync"), (x, "hosts", 1), (x, "valid", 1),
                (x, "reason", "other"), (x, "released", False), (st, "closed", False),
                (st, "joined", False), (st, "exit", 0), (st, "quarantine", True),
                (stop["locked"], "regular", stop["locked"]["regular"][:3]),
                (stop["locked"], "interim", stop["locked"]["interim"][:-1]),
                (x, "instant", x["instant"][:1]), (st, "registration", None),
                (self.packet["default"]["quality"], "registration", [1, 5, 800, 1]),
                (self.packet["budget"], "life", self.packet["sync"]["quality"])):
            old, field[key] = field[key], replacement
            try:
                with self.subTest(key=key), self.assertRaises((ValueError, KeyError)):
                    life.sealed(self.packet)
            finally:
                field[key] = old
        st["registration"][0] = x["registration"][0] = 1000
        with self.assertRaises(ValueError):
            life.sealed(self.packet)

    def test_whole_plane(self):
        base = [0, 0, 0, life.P, life.P, 2000, 100, 20, 100, 20, 1, 2]
        low = [0, 0, 0, 0, 0, 2100, 106, 21, 110, 20, 1, 2]
        trial = life.compare([base, low, base, base, low, base])
        self.assertTrue(trial["E"]["wholePlane"])
        self.assertFalse(trial["E"]["exportOK"])
        self.assertFalse(trial["T"]["wholePlane"])
        self.assertTrue(trial["E"]["reserveUp"])
        self.assertEqual(trial["E"]["cardDropSavedMiB"], [-10, -10])
        one_short = low.copy()
        one_short[3] += 1
        trial = life.compare([base, low, base, base, one_short, base])
        self.assertFalse(trial["E"]["wholePlane"])
