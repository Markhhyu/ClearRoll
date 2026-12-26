"""Independent controls are in test_oracle17. These test collection and replay."""
from copy import deepcopy
import unittest

from ladder import HERE, read
import results17 as r
import life17


class Preflight(unittest.TestCase):
    def test_history(self):
        data = read(HERE/"dir16.json")
        for label in ("aa24-1","aa24-3"):
            g = data[label]["data"]
            clocks = r.clocks(g)
            self.assertEqual(len(clocks), 8)
            self.assertAlmostEqual(r.qa.calibration(clocks)["export"]["center"],
                                   r.breakdown(g)["middle"][0])
            for field in ("printMs","encodeMs"):
                bad = deepcopy(g)
                bad["entries"][0]["entry"]["sample"]["row"][field] = 300000
                self.assertRaises(ValueError,r.breakdown,bad)

    def test_decision(self):
        for pre, free in ((6101,5019), (6100,5019), (6101,5018), (6250,5200), (4507,1536)):
            self.assertIs(life17.budget(pre,free),r.qa.release_for_budget(pre,free))
        for pre, free in ((True,6000), (4506,5000), (6000,1535), (7500,9000)):
            self.assertRaises(ValueError,life17.budget,pre,free)

    def test_trigger(self):
        item = dict(free=5555, gpu=25, temp=50, mhz=300, mw=1000, cpu=1, wall=5,
                    panel=dict(unique=True,kind="3d",group="other",largest=21,unmatched=0,
                               busy=21,delta=21,byType=[21]+[0]*6,skew=.001,interval=1))
        def build(n):
            return dict(rows=[deepcopy(item) for _ in range(n)],elapsed=n+.1)
        self.assertIsNone(r.burst(build(3),3)["winner"])
        self.assertEqual(r.burst(build(6),6)["winner"],"3d")
        for field,value in (("unmatched",1),("delta",14),("unique",False),("skew",.101)):
            bad = build(6)
            for row in bad["rows"][:3]:
                row["panel"][field]=value
            self.assertIsNone(r.burst(bad,6)["winner"])
        for field,value in (("name","other"),("group","unknown"),("busy",True)):
            bad=build(3)
            bad["rows"][0]["panel"][field]=value
            self.assertRaises(ValueError,r.burst,bad,3)


class Evidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.current = read(HERE/"dir17.json")

    def test_admission(self):
        old = read(HERE/"dir16.json")
        data = read(HERE/"admission17.json")
        report = r.target(data,old)
        self.assertEqual((report["state"],report["required"],report["count"],report["longest"]),
                         ("unadmitted",5509,109,0))
        for field,value in (("high",5496), ("points",data["points"][:-1]),
                            ("state","eligible"), ("burst",dict(index=0))):
            self.assertRaises(ValueError,r.target,dict(data,**{field:value}),old)
        window = read(HERE/"live17.json")
        self.assertIsNone(r.live(window)["triggered"])
        self.assertRaises(ValueError,r.live,dict(window,points=window["points"][:-1]))
        changed = deepcopy(window)
        changed["points"][0][2] = 17
        self.assertRaises(ValueError,r.live,changed)

    def test_reject_edits(self):
        bundle = self.current
        for field in ("exitCode","done"):
            pkt = deepcopy(bundle["life12-1"])
            (pkt["data"] if field=="done" else pkt["excluded"][0])[field] = False
            self.assertRaises(ValueError,r.stopped_life,pkt,"eligible")
        first = next(iter(bundle))
        for path,value in ((("receipt",3),True), (("binding","stable"),1),
                           (("data","clean"),False), (("data","raw"),True)):
            p = deepcopy(bundle[first])
            target = p
            for key in path[:-1]:
                target = target[key]
            target[path[-1]] = value
            self.assertRaises(ValueError,r.campaign,{first:p})
        for label,p in bundle.items():
            if p["data"]["state"] != "passed":
                continue
            if label.startswith("vk"):
                dims = tuple(map(int,label[2:].split("-")[0].split("x")))
                for field,value in (("exact",1),("edges",[]),("seams",[]),("role","P128")):
                    bad = deepcopy(p)
                    bad["data"]["entries"][0][field] = value
                    self.assertRaises(ValueError,r.tier,bad,*dims)
            elif label.startswith("life"):
                bad = deepcopy(p)
                del bad["data"]["entries"][0]["verified"]["defaultTimeout"]
                self.assertRaises(ValueError,r.life,bad)
            elif label.startswith("iq"):
                for field,value in (("restored",3799), ("idleRpcs",1), ("eventCount",2),
                                    ("exportMs",[10,4,8]), ("early",False)):
                    bad = deepcopy(p)
                    bad["data"]["entries"][0][field] = value
                    self.assertRaises(ValueError,r.controls,bad)
            elif label.startswith("aa"):
                bad = deepcopy(p)
                rows = bad["data"]["entries"]
                rows[0]["entry"]["sample"]["row"]["cacheHits"] = 1
                self.assertRaises(ValueError,r.aa,bad,set())
                seen = set()
                r.aa(p,seen)
                self.assertRaises(ValueError,r.aa,p,seen)

    def test_sealed_batches(self):
        result = r.replay(self.current)
        self.assertEqual([x["accepted"] for x in result.values()], [8,0,0,0])
        self.assertEqual([result[k]["spread"] for k in r.SEALED[1:]], [291,306,269])
        self.assertRaises(ValueError,r.replay,dict(reversed(list(self.current.items()))))
        self.assertRaises(ValueError,r.replay,dict(list(self.current.items())[:-1]))
        for label in r.SEALED[2:]:
            for key,value in (("hosts",False),("done",1),("state","unadmitted")):
                pkt = deepcopy(self.current[label])
                pkt["data"][key] = value
                self.assertRaises(ValueError,r.campaign,{label:dict(pkt,receipt=[0,*pkt["receipt"][1:]])})
        changed = deepcopy(self.current)
        changed["vk1024x1024-1"]["handoff"]["rows"][-1][1] -= 13
        self.assertRaises(ValueError,r.replay,changed)
        missing = deepcopy(self.current)
        later = deepcopy(missing["aa24-1"])
        later["data"]["batch"] = "aa24-3"
        later["receipt"] = [x+10**13 for x in later["receipt"][:3]]+[0]
        missing["aa24-3"] = later
        self.assertRaisesRegex(ValueError, "independent",r.campaign,missing)

    def test_chunk_model(self):
        b = r.budgets()
        self.assertIsNone(b["4096x4096"])
        self.assertIsNone(b["8192x512"])
        self.assertEqual(b["2048x2048"],dict(count=4,carry=147456,requested=64573632,
                         all_tiles=258294528,full=257704128,width=512,height=2048,strip=167))

    def test_cpu_witnesses(self):
        import test_cpu_oracle17 as cpu
        reports = read(HERE/"cpu17.json")
        self.assertEqual(cpu.campaign(reports), dict(exact=14,reset=12,words=44126208))
        self.assertEqual([r["different"] for r in reports[14:]],
                         [2354705,2353119,2354705,2111524,2458307,2355382,
                          2458307,2115187,2357033,2454231,2357033,2114580])
        for i in (0,14,15):
            bad = deepcopy(reports)
            bad[i]["different"] = int(i==0)
            self.assertRaises(ValueError,cpu.campaign,bad)
