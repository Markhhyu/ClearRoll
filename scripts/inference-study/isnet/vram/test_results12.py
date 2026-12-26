"""Challenge revision gates with copies of the sealed evidence, never partial arms."""
from copy import deepcopy
import unittest

import results12 as r


class Replay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bundle = r.read(r.HERE/"dir12.json")
        cls.demand = r.replay10.baseline()

    def test_sealed(self):
        r.disturbance()
        reports = r.campaign(self.bundle)
        for name, result in reports.items():
            if self.bundle[name]["data"]["state"] != "passed":
                self.assertEqual(result["accepted"], 0)
                self.assertNotIn("pairs", result)

    def test_receipts(self):
        label = next(iter(self.bundle))
        for rc, start in [(0, 0), (1, -1)]:
            bad = deepcopy(self.bundle[label])
            bad["receipt"] = [0, start, 1, rc]
            with self.assertRaises(ValueError):
                r.replay({label: bad})

    def test_missing_locked_time(self):
        key = "repeat24-1"
        packet = deepcopy(self.bundle[key])
        g = packet["data"]
        polls = (g["dense"][-1][0] + packet["handoff"]["rows"][-1][0]
                 + g["checks"][-1][0]*10**6)
        packet["receipt"][2] = packet["receipt"][1] + polls
        with self.assertRaisesRegex(ValueError, "coverage"):
            r.replay({key: packet})
        key = "cross24-1"
        packet = deepcopy(self.bundle[key])
        g = packet["data"]
        g["elapsed"] = sum(e["entry"]["sample"]["row"]["elapsedSec"] for e in g["entries"])
        with self.assertRaises(ValueError):
            r.replay({key: packet})

    def test_sealed_screens(self):
        for key, original in self.bundle.items():
            for change in ("attempt", "dense", "arm", "seal", "handoff", "tier"):
                bad = deepcopy(original)
                g = bad["data"]
                if change == "dense":
                    g["dense"][-1][0] += 1
                elif change == "handoff":
                    if "handoff" not in bad:
                        continue
                    bad["handoff"]["rows"][0][0] += 10**9
                elif change == "arm":
                    g["done"] += 1
                elif change == "tier":
                    g["floor"] -= 1
                elif change == "attempt":
                    g["raw"] = True
                else:
                    g["clean"] = False
                with self.subTest(key=key, change=change), self.assertRaises(ValueError):
                    r.evaluate(bad, key.split("-")[0], self.demand)

    def test_no_adoption_by_speed_alone(self):
        rows = []
        for tag in r.replay10.PLAIN:
            candidate = tag == "C"
            rows.append(dict(peak=900-candidate, heapPeak=800-candidate, shared=5,
                             free=3000+candidate, released=12, closed=10, elapsedSec=17,
                             rpcMs={"export_frame": 105 if candidate else 100}))
        self.assertTrue(r.replay10.benefit(rows)["benefit"])
        rows[1]["rpcMs"]["export_frame"] = 105.000001
        self.assertFalse(r.replay10.benefit(rows)["benefit"])
        rows[1]["rpcMs"]["export_frame"] = 80
        for key in ("peak", "heapPeak", "free"):
            bad = deepcopy(rows)
            bad[2][key] = bad[3][key]
            self.assertFalse(r.replay10.benefit(bad)["benefit"])

    def test_symmetric_counterfactual(self):
        g = deepcopy(r.read(r.HERE/"dir11.json")["sync24-1"]["data"])
        for arm in g["entries"]:
            arm["entry"]["variant"] = "D"
        # Same-arm mock concerns only pairing and clock handling.
        g["batch"] = "same24-1"
        diff = r.order(g, "same24", self.demand, None)["secondMinusFirst"]
        self.assertTrue(all(e[0] < 0 and e[2] < 0 and e[4] > 0 for e in diff))
        g.update(batch="repeat24-1", entries=g["entries"][:4], done=4, hosts=4)
        repeat = [dict(rpc=100, print=35, encode=25, exact=True, uncached=True) for _ in range(4)]
        self.assertEqual(len(r.order(g, "repeat24", self.demand, repeat)["secondMinusFirst"]), 4)
        for key in ("exact", "uncached", "rpc"):
            with self.assertRaises(ValueError):
                r.order(g, "repeat24", self.demand, [dict(repeat[0], **{key:False})]*4)


if __name__ == "__main__":
    unittest.main()
