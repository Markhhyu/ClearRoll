"""Receipt mutation and negative controls. Pass the raw formal and pilot JSON files."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest

from motion_stats import metrics, summarize


class Receipts(unittest.TestCase):
    def test_real(self):
        stats,_,rows,trace = summarize(batch,pilot)
        self.assertEqual(len(rows),54)
        self.assertEqual(len(trace),54*91)
        self.assertEqual(stats["checks"],333)

    def test_batch(self):
        for fault in ["pilot","swap","missing","binary","frequency","missing check"]:
            with self.subTest(fault=fault),self.assertRaises(ValueError):
                r=dict(batch,rows=batch["rows"].copy())
                p=deepcopy(pilot)
                if fault=="pilot":
                    r["pilot"]=True
                if fault=="swap":
                    r["rows"][0],r["rows"][1]=r["rows"][1],r["rows"][0]
                if fault=="missing":
                    r["rows"].pop()
                if fault=="binary":
                    p["binary"]["host"]="wrong"
                if fault=="frequency":
                    p["hz"]+=1
                if fault=="missing check":
                    p["rows"][0]["checks"].pop("switch-Cfull")
                summarize(r,p)

    def test_gesture(self):
        for fault in ["no release","late small","late duplicate","cache","no timestamp","early",
                      "overlap","generation","no branch","count","wrong alpha"]:
            with self.subTest(fault=fault),self.assertRaises(ValueError):
                r=deepcopy(next(r for r in batch["rows"] if r["policy"]=="L"))
                g=r["gesture"]
                f=g["frames"]
                if fault=="no release":
                    f.pop()
                if fault=="late small":
                    f[-1]["width"]=960
                if fault=="late duplicate":
                    f[4]["i"]=f[3]["i"]
                if fault=="cache":
                    f[5]["cached"]=True
                if fault=="no timestamp":
                    g["arrivals"][1]=float("nan")
                if fault=="early":
                    g["full"]=g["release"]-1
                if fault=="overlap":
                    f[6]["end"]=f[6]["begin"]+1
                if fault=="generation":
                    f[2]["generation"]+=1
                if fault=="no branch":
                    r["hits"]=0
                if fault=="count":
                    r["counts"]["expanded"]=0
                if fault=="wrong alpha":
                    r["checks"]["Afull"]=2
                metrics(r)

    def test_coalescing(self):
        r=next(r for r in batch["rows"] if r["policy"]=="C")
        m,trace=metrics(r)
        self.assertEqual(len(trace),91)
        self.assertEqual(sum(z[2]==z[0] for z in trace),m["rendered"])
        for i,t,j,end,wait,*_ in trace:
            first=next(f for f in r["gesture"]["frames"] if f["i"]>=i)
            self.assertEqual(first["i"],j)
            self.assertAlmostEqual(wait,first["end"]-t)
            self.assertEqual(end,first["end"])

    def test_switch(self):
        for fault in ["no event","old A","late","wrong prediction","debt","no close",
                      "fast forward","wrong target","unearned hit","hidden time","not queued"]:
            with self.subTest(fault=fault),self.assertRaises(ValueError):
                r=deepcopy(next(r for r in batch["rows"] if r["policy"]=="L"))
                a,b=r["bursts"]
                if fault=="no event":
                    a["arrivals"].pop()
                if fault=="old A":
                    a["seen"][-1]["render"]=False
                if fault=="late":
                    b["seen"][0]["abandoned"]=False
                if fault=="wrong prediction":
                    r["sw"]["steps"][1]["prediction"]="A"
                if fault=="debt":
                    r["idle"]["in_flight"]=True
                if fault=="no close":
                    r["counts"]["closes"]-=1
                if fault=="fast forward":
                    b["latency"]-=50
                if fault=="wrong target":
                    b["seen"][-1]["photo"]="A"
                if fault=="not queued":
                    r["sw"]["steps"][0]["queued"]=0
                    r["sw"]["steps"][1]["hit"]=True
                if fault=="unearned hit":
                    r["sw"]["steps"][2]["hit"]=True
                if fault=="hidden time":
                    r["sw"]["total"]=0
                metrics(r)


if __name__=="__main__":
    batch=json.loads(Path(sys.argv.pop(1)).read_text())
    pilot=json.loads(Path(sys.argv.pop(1)).read_text())
    unittest.main()
