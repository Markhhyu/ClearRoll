"""Independent DIR-21 checks for anonymous auxiliary PDH rate accounting.

Do not use this to restore attribution. Each audit covers one unmodified
panel. The acquisition record and all separate safety, admission, device
and output checks still need their own proof. These examples are synthetic.
"""
from copy import deepcopy
import json
import math
import sys
import unittest

import rates21
import test_oracle19 as legacy


LARGE = 302955828126875.3
TICKS = 302653469016760.4


def panel():
    samples = legacy._samples(8)
    side = []
    for s in samples:
        s.update(stage="regular", source=[5000,15,65,True,True,True,5.0], threadMs=10.0,
                 engines=[[1.0,16.0,0.0,0.0,0.0,17.0,1]]+[None]*6)
        side.append(dict(invalidNodes=0, detail=[[0,0,0],[300<<20,0,1],[100<<20,2<<20,2]]
                         +[[0,0,0] for _ in range(12)],
                         detailEngines=[[1.0,7.0,9.0]+[0.0]*12]+[None]*6))
    return dict(samples=samples,side=side,retries=0,warmMs=1.0,closeMs=1.0,closed=True)


def collision(i=5,j=0):
    # Child categories 5 and 6 both map to parent 4.
    p = panel()
    p["samples"][i]["engines"][j] = [0.0]*4+[LARGE,TICKS,1]
    extra = p["side"][i]
    extra["detailEngines"][j] = [0.0]*5+[LARGE,.0177]+[0.0]*8
    extra["invalidNodes"] = 1
    return p


class Rates21(unittest.TestCase):
    def expect(self,p,coordinates):
        saved = json.dumps(p,sort_keys=True)
        got = rates21.audit(p)
        self.assertEqual(json.dumps(p,sort_keys=True),saved)
        self.assertEqual(got,coordinates)
        self.assertIs(type(got),list)
        for row in got:
            self.assertIs(type(row),tuple)
            self.assertTrue(all(type(x) is int for x in row))

    def reject(self,p):
        saved = json.dumps(p,sort_keys=True)
        with self.assertRaises(ValueError):
            rates21.audit(p)
        self.assertEqual(json.dumps(p,sort_keys=True),saved)

    def test_legacy_failure_and_window_veto(self):
        clean = panel()
        self.expect(clean,[])
        self.assertEqual(legacy.details(clean["samples"],clean["side"]),0)
        self.assertEqual(legacy.summarize(clean["samples"])["engine"],"3d")
        p = collision()
        self.assertEqual(math.ulp(LARGE),.0625)
        self.assertLess(.0177,math.ulp(LARGE)/2)
        self.assertEqual((LARGE+.0177).hex(),LARGE.hex())
        with self.assertRaisesRegex(ValueError,"winner accounting"):
            legacy.details(p["samples"],p["side"])
        self.expect(p,[(5,0,4)])
        out = legacy.summarize(p["samples"],sum(s["invalidNodes"] for s in p["side"]))
        self.assertEqual(out["overflow"],[(6,("3d",))])
        self.assertEqual((out["votes"],out["peaks"],out["engine"]),({},{},None))

    def test_exact_replay_for_all_parents(self):
        for p in (panel(),collision()):
            # Even a change below the old decimal tolerance must fail.
            for parent in range(5):
                bad = deepcopy(p)
                bad["samples"][-1]["engines"][0][parent] += .0001
                self.reject(bad)
        p = collision()
        p["samples"][5]["engines"][0][4] = math.nextafter(LARGE,math.inf)
        self.reject(p)
        p = collision()
        p["side"][5]["detailEngines"][0][6] = .0313
        self.reject(p)

    def test_requires_own_invalid_sample(self):
        p = collision()
        p["side"][5]["invalidNodes"] = 0
        p["side"][6]["invalidNodes"] = 1
        self.reject(p)
        p = collision()
        p["samples"][5]["engines"][1] = [1.0,16.0,0.0,0.0,0.0,17.0,1]
        p["side"][5]["detailEngines"][1] = [1.0,7.0,9.0001]+[0.0]*12
        self.reject(p)
        p = collision()
        p["samples"][5]["engines"][0][1] = .0001
        self.reject(p)
        # An overflow alone does not imply any representation discrepancy.
        p = collision()
        p["side"][5]["detailEngines"][0][6] = 0.0
        self.assertEqual(legacy.details(p["samples"],p["side"]),1)
        self.expect(p,[])

    def test_coordinates_and_no_quota(self):
        p = collision(6,3)
        p["samples"][2]["engines"][0] = [0.0,LARGE,0.0,0.0,0.0,TICKS,1]
        p["side"][2]["detailEngines"][0] = [0.0,.0177,LARGE]+[0.0]*12
        p["side"][2]["invalidNodes"] = 1
        self.expect(p,[(2,0,1),(6,3,4)])

    @unittest.skipUnless(sys.version_info >= (3,12),"requires acquisition float summation")
    def test_compensated_sum(self):
        # At 2**40 two individually sub-half-ulp rates together cross
        # the midpoint. A naive loop loses both and cannot replay the panel.
        p = collision()
        big = float(1<<40)
        parts = [big,.0001,.0001]
        self.assertEqual((big+.0001)+.0001,big)
        parent = math.nextafter(big,math.inf)
        self.assertEqual(round(sum(parts),4),parent)
        p["samples"][5]["engines"][0][4:6] = [parent,big]
        p["side"][5]["detailEngines"][0][5:8] = parts
        self.expect(p,[])
        p["samples"][5]["engines"][0][4] = big
        self.reject(p)

    def test_no_structural_or_memory_exemption(self):
        for value in (-1,True,float("inf"),float("nan")):
            p = collision()
            p["side"][5]["detailEngines"][0][6] = value
            self.reject(p)
        for key in range(3):
            p = collision()
            p["side"][5]["detail"][2][key] += 1
            self.reject(p)
        for key,value in (("invalidNodes",True),("detailEngines",[None]*7)):
            p = collision()
            p["side"][5][key] = value
            self.reject(p)
        p = collision()
        p["side"][5]["detailEngines"][0].pop()
        self.reject(p)
        p = collision()
        p["side"][5]["detailEngines"][1] = [0.0]*15
        self.reject(p)
        p = collision()
        p["side"].pop()
        self.reject(p)

    def test_binary_match_alone_is_insufficient(self):
        # After crossing the midpoint, shortest decimal representations
        # differ by more than half the recorded parent's ulp. Fail closed.
        p = collision()
        p["side"][5]["detailEngines"][0][6] = .0313
        p["samples"][5]["engines"][0][4] = math.nextafter(LARGE,math.inf)
        self.reject(p)
        p = collision()
        p["samples"][5]["engines"][0][1] = -0.0
        self.reject(p)

    def test_no_clock_or_safety_exemption(self):
        for key,value in (("free",1535),("temp",85),("wallMs",250),("skew",.1001),
                          ("interval",1.1),("stamp",0),("gpu",True),("mhz",0)):
            p = collision()
            p["samples"][5][key] = value
            self.reject(p)
        for key,value in (("fault",None),("closed",False)):
            self.reject(dict(collision(),**{key:value}))

    def test_diagnostic_consumer(self):
        for p,errors in ((panel(),[]),(collision(),[(5,0,4)])):
            saved = deepcopy(p)
            self.assertEqual(rates21.diagnostics(p),saved["samples"])
            self.assertEqual(p,saved)
            self.assertEqual(rates21.report(p),dict(checked=40,invalid=len(errors),
                                                    legacyConflicts=errors))
            self.assertRaises(ValueError,rates21.diagnostics,p,True)
            for key,value in (("retries",34),("closeMs",2001),("warmMs",-1)):
                self.assertRaises(ValueError,rates21.diagnostics,dict(p,**{key:value}))
            for key,value in (("threadMs",53),("unexpected",1)):
                bad = deepcopy(p)
                bad["samples"][5][key] = value
                self.assertRaises(ValueError,rates21.diagnostics,bad)
