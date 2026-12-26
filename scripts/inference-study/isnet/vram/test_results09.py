"""Negative controls on the actual redacted schema."""
from copy import deepcopy
import unittest

import launch09
import results09
import replay09 as r


class Evidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = r.L.read(r.L.HERE/"dir09.json")

    def test_cold(self):
        for t in "OC":
            k = "cold"+t
            src = self.data[k]
            self.assertEqual(launch09.failed_start(src, k)["accepted"], 0)
            for path, value in ((("done",), 1), (("timing","marks","loop"), 1),
                                (("diagnostic","preOpenSec"), .5), (("clean",), False)):
                bad = deepcopy(src)
                p = bad
                for part in path[:-1]:
                    p = p[part]
                p[path[-1]] = value
                with self.assertRaises(ValueError):
                    launch09.failed_start(bad, k)
            k = "reg"+t
            bad = deepcopy(self.data[k])
            launch09.deployment(bad, k)
            bad["creation"][0][0] = 10**10
            with self.assertRaises(ValueError):
                launch09.deployment(bad, k)

    def test_measurement(self):
        for kind in ("probe", "sync", "budget"):
            g = self.data[kind+"12"]
            report = r.report(g, kind, r.rule.SMALL, 4096)
            self.assertTrue(all(v == 144000000 for v in report["drops"]))
            for frame in report["frames"]:
                for item in frame["life"]:
                    if item["reused"]:
                        self.assertLess(item["lastRead"], item["release"])
                        self.assertLess(item["release"], item["allocation"])
            for field, value in (("clean", False), ("batch", "probe24"),
                                 ("entries", g["entries"][:-1]), ("match", False)):
                with self.assertRaises(ValueError):
                    r.report(dict(g, **{field:value}), kind, r.rule.SMALL, 4096)
            for index in (0, 1):
                bad = deepcopy(g)
                bad["entries"][index]["entry"]["nodes"]["frame"][0][2] += 1
                with self.assertRaises(ValueError):
                    r.report(bad, kind, r.rule.SMALL, 4096)

    def test_relabel(self):
        with self.assertRaisesRegex(ValueError, "batch identity"):
            results09.replay(dict(self.data, strong12=self.data["float12"]))

    def test_diagnostic(self):
        verdict = results09.replay(self.data)
        self.assertEqual(verdict["strong12"], dict(accepted=0, reason="preselection"))
        self.assertEqual(verdict["diagnostic24"]["over"], [0, 0])
        self.assertTrue(verdict["diagnostic24"]["stable"])
        g = self.data["diagnostic24"]
        arms = results09.clock_parts(g["entries"], overlapping=False)
        self.assertEqual([len(group) for group in arms],
                         [e["coverage"][0] for i,e in enumerate(g["entries"]) if i in (1,2,4,7)])
        worst = [max(s, key=lambda x:x["cycle"]) for s in arms]
        self.assertEqual([s["startVsRpcEnd"] > 0 for s in worst], [True, True, False, True])
        for index in (0, 1):
            bad = deepcopy(g)
            detail = bad["entries"][index]["detail"]
            detail["cycles"][0] = 1
            with self.assertRaises(ValueError):
                r.report(bad, "diagnostic", r.rule.LARGE, 4507)
        for shift in (-5000000000, 3000000000):
            bad = deepcopy(g)
            b = bad["entries"][1]["detail"]
            b["export"] = [t + shift for t in b["export"]]
            with self.assertRaisesRegex(ValueError, "export alignment"):
                r.report(bad, "diagnostic", r.rule.LARGE, 4507)
        for change in (dict(floor=4506), dict(batch="diagnostic12")):
            with self.assertRaises(ValueError):
                r.report(dict(g, **change), "diagnostic", r.rule.LARGE, 4507)

    def test_stop(self):
        g = self.data["float12"]
        self.assertEqual(r.report(g,"float",r.rule.SMALL,4096)["accepted"], 0)
        for change in (dict(pre=g["pre"]-1), dict(low=1536), dict(done=1),
                       dict(checks=[]), dict(entries=[]), dict(floor=4095)):
            with self.assertRaises(ValueError):
                r.report(dict(g, **change), "float", r.rule.SMALL, 4096)
