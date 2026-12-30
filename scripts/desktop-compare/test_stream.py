"""Regression checks using this experiment's own held-out receipts."""
import copy
import json
from pathlib import Path
import sys
import unittest

from stream_stats import analyze, measure, validate_drag


class Evidence(unittest.TestCase):
    def test_valid(self):
        out=analyze(report,ref)
        self.assertEqual(len(out["rows"]["T"]),6)
        self.assertGreaterEqual(out["checks"],18*14)

    def test_invalid_receipts(self):
        for key,value in (("control","exposure_compensation_ev"), ("pilot","all"),
                          ("seconds",0), ("rows",report["rows"][1:]), ("loads",[])):
            with self.subTest(key=key),self.assertRaises(ValueError):
                analyze(dict(report,**{key:value}),ref)

    def test_reject_bad_drag(self):
        for case in ("late","age","missing","stale","repeat","nan"):
            with self.subTest(case=case),self.assertRaises(ValueError):
                drag=copy.deepcopy(report["rows"][0]["post"])
                f=drag["frames"]
                if case=="late":
                    drag["drain"]+=1
                if case=="age":
                    f[2]["age"]=0
                if case=="missing":
                    f.pop()
                if case=="stale":
                    f[1]["i"]=f[0]["i"]
                if case=="repeat":
                    f[2]["gen"]=f[1]["gen"]
                if case=="nan":
                    drag["arrivals"][5]=float("nan")
                validate_drag(drag,121,5)

    def test_reference(self):
        for case in ("fallback","export","label","old_a","lost_slot","no_request","old_generation","out_of_order","pixels"):
            with self.subTest(case=case),self.assertRaises(ValueError):
                r=copy.deepcopy(report["rows"][0])
                if case=="fallback":
                    r["fallback"]=1
                if case=="export":
                    r["output"]="prior"
                if case=="label":
                    r["checks"]["open"]["photo"]="C"
                if case=="old_a":
                    r["checks"]["rapid-A"]["expected"]=r["checks"]["switch-A"]["expected"]
                if case=="lost_slot":
                    r["sent"]-=1
                if case=="no_request":
                    r["rapid"]["arrivals"]=[0,160]
                if case=="old_generation":
                    r["checks"]["rapid-A"]["generation"]-=1
                if case=="out_of_order":
                    r["rapid"]["seen"][0]["end"]=r["rapid"]["seen"][-1]["end"]+1
                if case=="pixels":
                    r["checks"]["finish"]["maximum"]=2
                measure(r,ref)


if __name__=="__main__":
    report=json.loads(Path(sys.argv.pop(1)).read_text())
    ref=json.loads(Path(sys.argv.pop(1)).read_text())
    unittest.main()
