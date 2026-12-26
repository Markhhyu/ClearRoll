"""Regression tests for the sealed campaign. These do not open a device."""
from copy import deepcopy
import unittest

from ladder import HERE,read
import results20 as r


class Review(unittest.TestCase):
    def test_identity(self):
        data = read(HERE/"owner20.json")
        full = read(HERE/"full20.json")
        a,b = r.controls(data,full)
        self.assertEqual([x["eligible"] for x in a],[24,24])
        self.assertEqual([x["delta"] for x in b],[0,0])
        bad = deepcopy(data)
        bad["records"][1]["proofs"][-1][0] = False
        self.assertEqual(r.controls(bad,full)[0][1]["eligible"],23)
        bad = deepcopy(data)
        bad["records"][0]["annotations"][1]["sizes"][-1][0] -= 1
        self.assertRaises(ValueError,r.controls,bad,full)
        data["receipts"][1]["receipt"][0] = 0
        self.assertRaises(ValueError,r.controls,data,full)

    def test_interrupted(self):
        key = "ar12-1"
        p = read(HERE/"dir20.json")[key]
        self.assertEqual(r.replay({key:p})[key]["accepted"],0)
        for k,value in (("hosts",1),("done",1),("reason","jitter"),("clean",False)):
            bad = deepcopy(p)
            bad["data"][k] = value
            self.assertRaises(ValueError,r.replay,{key:bad})
        for label,reason in (("ar24-1","prior 12 MP"),("ar12-2","no restart")):
            following = deepcopy(p)
            following["data"]["batch"] = following["trace"]["label"] = label
            t = p["receipt"][2]+61*10**9
            following["receipt"][:3] = [v+t for v in p["receipt"][:3]]
            self.assertRaisesRegex(ValueError,reason,r.replay,{key:p,label:following})

    def test_target(self):
        a = read(HERE/"target20.json")
        b = read(HERE/"dir19.json")
        self.assertEqual(r.prior.target(a,b)["required"],5630)
        a["required"] -= 1
        self.assertRaises(ValueError,r.prior.target,a,b)

    def test_reference_seams(self):
        tables = read(HERE/"refs20.json")
        r.references(tables)
        for axis in ("x","y"):
            altered = deepcopy(tables)
            reset = altered["512"]["reset-"+axis]
            reset[axis][3][3] = reset[axis][4][3] = 0
            self.assertRaises(ValueError,r.references,altered)
        tables["512"]["exact"]["different"] = 1
        self.assertRaises(ValueError,r.references,tables)

    def test_campaign(self):
        tables = r.references(read(HERE/"refs20.json"))
        db = read(HERE/"dir20.json")
        reports = r.replay(db,tables)
        self.assertIn("batch37-1",reports)
        self.assertIn("vk512-1",reports)
        for label,report in reports.items():
            stage = label.split("-")[0]
            if stage not in r.GPU:
                continue
            packet = db[label]
            if report["accepted"]:
                self.assertEqual(report["accepted"],6)
                self.assertEqual([x["mode"] for x in report["rows"]],
                                 ["exact","reset-x","reset-y","reset-y","reset-x","exact"])
                changed = deepcopy(packet)
                changed["data"]["entries"][1]["proof"]["different"] = 0
                self.assertRaises(ValueError,r.replay,{**db,label:changed},tables)
            else:
                self.assertEqual(packet["data"]["done"],0)
            if stage in ("batch512","stream512"):
                required = ["vk512"] if stage=="stream512" else ["batch37","stream512"]
                for pre in required:
                    filtered = {k:v for k,v in db.items() if not k.startswith(pre+"-")}
                    error = "new tier" if pre=="batch37" else "comparison order"
                    self.assertRaisesRegex(ValueError,error,r.replay,filtered,tables)

    def test_timing_stop_cannot_promote(self):
        key = "stream512-1"
        db = read(HERE/"dir20.json")
        refs = r.references(read(HERE/"refs20.json"))
        report = r.replay(db,refs)[key]
        self.assertEqual(report["gapNs"],8783676700)
        self.assertNotIn("retry",report)
        for label,error in (("stream512-2","no restart"),("batch512-1","comparison order")):
            next_packet = deepcopy(db[key])
            next_packet["trace"]["label"] = next_packet["data"]["batch"] = label
            receipt = next_packet["receipt"]
            offset = receipt[2]-receipt[0]+61*10**9
            receipt[:3] = [t+offset for t in receipt[:3]]
            self.assertEqual(receipt[0]-db[key]["receipt"][2],61*10**9)
            self.assertRaisesRegex(ValueError,error,r.replay,{**db,label:next_packet},refs)
        for mutate in (lambda p:p["data"].update(hosts=1),
                       lambda p:p["trace"]["scan"]["quiet"][-1].__setitem__(0,10**10),
                       lambda p:p["trace"]["scan"]["quiet"].pop(),
                       lambda p:p.update(site=[]),
                       lambda p:p.update(excluded=[])):
            bad = deepcopy(db[key])
            mutate(bad)
            self.assertRaises(ValueError,r.replay,{**db,key:bad},refs)
