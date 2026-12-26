"""Counterexamples for the recorded DIR-21 controls and new batches."""
import unittest
from copy import deepcopy

from ladder import HERE, read
import results21 as r


class Replay(unittest.TestCase):
    def test_controls(self):
        a = read(HERE/"full21.json")
        result = r.controls(a)
        self.assertEqual([x["counts"]["quiet"] for x in result],[77,24])
        for change in (lambda row:row["clocks"][1].update(plan=549999999),
                       lambda row:row["clocks"][2].update(diagEnd=0),
                       lambda row:row["clocks"].pop()):
            bad = deepcopy(a)
            change(bad["records"][0])
            self.assertRaises(ValueError,r.controls,bad)
        record = a["records"][0]
        receipt = a["receipts"][0]["receipt"]
        receipt[2] = receipt[1]+sum(x[-1][0] for x in record["scan"].values())+10**9
        self.assertRaisesRegex(ValueError,"duration",r.controls,a)

    def test_life(self):
        db = read(HERE/"dir21.json")
        pair = {k:db[k] for k in ("ar12-1","ar24-1")}
        result = r.replay(pair)
        self.assertEqual([item["accepted"] for item in result.values()],[4,4])
        self.assertEqual(r.budget(pair)[1],5630)
        self.assertRaisesRegex(ValueError,"prior 12 MP",r.replay,{"ar24-1":pair["ar24-1"]})
        for bad in (lambda p:p.update(fault={}),
                    lambda p:p["handoff"].update(state="transition"),
                    lambda p:p["trace"]["hellos"][1].__setitem__(1,201),
                    lambda p:p["data"]["entries"][2].update(cacheHits=1),
                    lambda p:p["data"].update(match=False),
                    lambda p:p["trace"]["timings"][3].update(shutdownMs=0)):
            changed = deepcopy(pair)
            bad(changed["ar12-1"])
            self.assertRaises(ValueError,r.replay,changed)

    def test_screen(self):
        db = read(HERE/"dir21.json")
        for key in ("ar12-1","ar24-1"):
            stats = r.performance(db[key]["data"]["entries"])
            self.assertFalse(stats["exportScreen"])
            self.assertFalse(stats["conclusive"])
            self.assertTrue(all(x<0 for x in stats["changes"]["total"]["deltaMs"]))
            self.assertEqual(stats["changes"]["total"]["medianRangeCoverage"],.5)
        record = read(HERE/"target21.json")
        self.assertEqual(r.target(record,db)["required"],5630)
        self.assertRaises(ValueError,r.target,dict(record,gateMs=600144),db)
        record["hosts"] = False
        self.assertRaises(ValueError,r.target,record,db)
        record["hosts"] = 0
        record["required"] -= 1
        self.assertRaises(ValueError,r.target,record,db)

    def test_sealed(self):
        db = read(HERE/"dir21.json")
        base = db["vk512-1"]
        stopped = db["stream512-1"]
        report = r.replay(db)
        self.assertEqual(report["vk512-1"]["accepted"],6)
        self.assertEqual(report["stream512-1"]["kind"],"hard")
        self.assertEqual(report["stream512-1"]["spread"],293)
        self.assertEqual(report["stream512-1"]["accepted"],0)
        self.assertEqual(sum(x["checked"] for x in report["vk512-1"]["counters"]),3125)
        self.assertEqual(report["vk512-1"]["counters"][4]["legacyConflicts"],[(6,0,4)])
        for label,error in (("batch512-1","comparison order"),("stream512-2","sealed")):
            later = deepcopy(stopped)
            later["data"]["batch"] = later["trace"]["label"] = label
            times = later["receipt"]
            dt = times[2]-times[0]+61*10**9
            times[:3] = [x+dt for x in times[:3]]
            self.assertRaisesRegex(ValueError,error,r.replay,{**db,label:later})
        for change in (lambda p:p.pop("excluded"),
                       lambda p:p["site"].pop(),
                       lambda p:p["data"].update(low=True),
                       lambda p:p["data"]["checks"][-1].__setitem__(1,4000),
                       lambda p:p["excluded"][0]["row"]["checks"][0].__setitem__(1,5000)):
            bad = deepcopy(stopped)
            change(bad)
            self.assertRaises(ValueError,r.replay,{"vk512-1":base,"stream512-1":bad})
        damaged = deepcopy(base)
        damaged["data"]["entries"][1]["proof"]["different"] = 0
        self.assertRaises(ValueError,r.replay,{"vk512-1":damaged})

    def test_meter(self):
        from test_rates21 import panel
        from test_oracle21 import _quiet
        p = deepcopy(read(HERE/"dir21.json")["ar12-1"])
        rows,samples,clocks = _quiet([600000000]+[1150000000]*6+[3000000000])
        log = panel()
        for s,update in zip(log["samples"],samples,strict=True):
            for k in ("source","stage","stamp","interval","skew"):
                s[k] = update[k]
        p["trace"] = dict(label="ar12-1",panels=[log],scan=dict(quiet=rows),clocks=clocks)
        p["checks"] = []
        p["data"] = dict(batch="ar12-1",floor=4507,hosts=0,done=0,state="stopped",
                         raw=False,clean=True,reason="other",low=None,checks=[])
        p["site"] = [[f,1] for f in ("inspect18","screen","window","number","check")]
        p["receipt"] = [0,1,12*10**9,1]
        del p["lead"],p["handoff"]
        result = r.replay({"ar12-1":p})["ar12-1"]
        self.assertEqual((result["kind"],result["accepted"]),("meter",0))
        p["data"]["hosts"] = 1
        self.assertRaisesRegex(ValueError,"meter stop",r.replay,{"ar12-1":p})
