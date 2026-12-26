"""Rejection witnesses for the excluded Vulkan qualification group."""
import unittest

import ladder as L
import measurements24 as m


def packet():
    return L.read(L.HERE / "measurements24.json")


class Stopped(unittest.TestCase):
    def test_no_performance(self):
        result = m.replay_stopped(packet())
        self.assertFalse(result["promoted"])
        self.assertEqual(result["rangeAtLeastMiB"], 358)
        self.assertEqual(result["completedPairs"], 0)
        self.assertEqual(result["firstLate"], 13)

    def test_stop(self):
        for key, value in (("passed", True), ("hosts", 12), ("exit", 0),
                           ("released", False), ("gateSeconds", 99), ("index", 1),
                           ("lastFree", [5256, 5256, 5000, 5001])):
            with self.subTest(key=key), self.assertRaises(ValueError):
                m.replay_stopped({**packet(), key: value})

    def test_rows(self):
        for key, value in (("pidPeak", None), ("drainMs", None), ("arm", "20"),
                           ("gap", 1001), ("upload", 0), ("read", 0), ("total", 4194305),
                           ("serialization", 0), ("external", 0), ("waitMs", 300),
                           ("unpackCalls", 0), ("unpackBytes", 0), ("processMs", 7450)):
            g = packet()
            g["rows"][9][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                m.replay_stopped(g)

    def test_cumulative(self):
        g = packet()
        row = g["rows"][6]
        row["alloc"].append([1, (4 << 20) + 1 - row["total"]])
        row["total"] = (4 << 20) + 1
        with self.assertRaisesRegex(ValueError, "budget"):
            m.replay_stopped(g)

    def test_peak_and_timing(self):
        g = packet()
        row = g["rows"][12]
        row["alloc"][-1][1] += 16
        row["total"] += 16
        row["packMs"] = 1000  # V18 pack is outside the G window
        self.assertEqual(m.replay_stopped(g)["peakAllocationBytes"]["18"], row["total"])
        for i, key in ((0, "unpackMs"), (3, "packMs"), (6, "drainMs"), (9, "submitMs")):
            g = packet()
            r = g["rows"][i]
            r[key] = r["wallMs"] - 0.01
            with self.subTest(i=i), self.assertRaisesRegex(ValueError, "covered"):
                m.replay_stopped(g)

    def test_controls(self):
        for i in (1, 2):
            g = packet()
            for row in g["rows"][i:12:3]:
                row["proof"]["xy"[i-1]]["minChangedSides"] = 0
            with self.assertRaisesRegex(ValueError, "inactive"):
                m.replay_stopped(g)

    def test_missing(self):
        for k in ("waitMs", "local", "proof", "drainMs"):
            g = packet()
            del g["rows"][0][k]
            with self.assertRaisesRegex(ValueError, "fields"):
                m.replay_stopped(g)


if __name__ == "__main__":
    unittest.main()
