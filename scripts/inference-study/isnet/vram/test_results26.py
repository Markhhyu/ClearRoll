import unittest

import ladder
import results26 as r


class Replay26(unittest.TestCase):
    def fixture(self):
        return ladder.read(ladder.HERE / "results26.json")

    def test_reviewed_prefix(self):
        data = self.fixture()
        modes, tiers = r.replay(data)
        self.assertEqual(set(modes), {"default", "budget", "sync"})
        for comparisons in modes.values():
            e, trim = comparisons["E"], comparisons["T"]
            self.assertTrue(e["capacity"] and e["headroom"] and e["export"])
            self.assertFalse(trim["capacity"] or trim["headroom"] or trim["speed"] or e["speed"])
            self.assertTrue(trim["export"])
            for gains in e["gains"]:
                self.assertEqual(gains["capacity"], 288000000 - 60)
                self.assertEqual((gains["heap"], gains["dedicated"]), (288000000, 288034816))
                self.assertEqual((gains["drop"], gains["reserve"]), (275, 275))
        self.assertEqual(len(tiers), 4)
        self.assertEqual(sum(t["valid"] for t in data["tiers"]), 84)
        self.assertFalse(any(s["both5"] for t in tiers for s in t.values()))
        self.assertEqual(set(tiers[-1]), {"host-20"})

    def test_missing_or_reclassified(self):
        for name, value in (("maxMs", [1001, 10, 1]), ("warn", [True, 0, 0]),
                            ("before", [1, -1]), ("checks", 1), ("minWindow", [4, 900])):
            data = self.fixture()
            data["startup"][name] = value
            with self.assertRaises(ValueError):
                r.replay(data)

    def test_false_cost(self):
        for k, value in (("actual", 1), ("upload", 0), ("request", 0), ("ready", 8001),
                         ("drainedWait", 3001), ("phaseA", 50000), ("phaseB", 0), ("side", "reverse"),
                         ("summary", 1), ("process", 1), ("drain", 50000)):
            tier = self.fixture()["tiers"][1]
            tier["normal"]["host"][0][k] = value
            with self.assertRaises(ValueError):
                r.iir(1, tier)

    def test_wrong_screen(self):
        tier = self.fixture()["tiers"][3]
        tier["whole"]["host-20"]["both5"] = True
        with self.assertRaisesRegex(ValueError, "5%"):
            r.iir(3, tier)
        tier = self.fixture()["tiers"][0]
        tier["aa"]["host"]["warning"] = False
        with self.assertRaisesRegex(ValueError, "A/A"):
            r.iir(0, tier)

    def test_stopped_batch(self):
        for key, value in (("valid", 2), ("hosts", 3), ("spread", 256), ("clean", False),
                           ("interimCount", 39), ("interimRange", [4953, 5076])):
            with self.assertRaises(ValueError):
                r.exclusion(dict(self.fixture()["stop"], **{key: value}))


    def test_closed_groups(self):
        for key in ("quiet", "screen", "default", "budget", "sync"):
            data = self.fixture()
            del (data if key in ("screen", "quiet") else data["modes"])[key]
            with self.assertRaises(ValueError):
                r.replay(data)
        data = self.fixture()
        data["quiet"]["free"][0] -= 129
        with self.assertRaisesRegex(ValueError, "quiet"):
            r.replay(data)

    def test_loan_and_end(self):
        for key in ("frame", "endUs", "loans"):
            data = self.fixture()
            e = data["modes"]["default"]["pair"]["rows"][1]
            if key == "frame":
                e[key][1] += 1
            elif key == "endUs":
                e[key][-1] = e[key][0]
            else:
                e[key][0]["queued"] = 0
            with self.assertRaises(ValueError):
                r.replay(data)


    def test_one_byte_and_occupancy(self):
        data = self.fixture()
        data["modes"]["budget"]["pair"]["rows"][1]["heap"] += 1
        with self.assertRaisesRegex(ValueError, "physical peaks"):
            r.replay(data)
        data = self.fixture()
        data["screen"]["occupied"] = 1
        with self.assertRaisesRegex(ValueError, "screen"):
            r.replay(data)
