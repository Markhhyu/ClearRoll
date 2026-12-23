"""DIR-22 independent rules frozen against 1364cb0. Pure synthetic checks.

Data packets require full trace replay, device/signature/lock review in
place, and fresh, independent gates. Nothing here launches or resumes one.
"""
from copy import deepcopy
from fractions import Fraction
from math import comb
from statistics import median
import unittest

from test_dir09_oracle import check, flags, number
import test_oracle21 as prior


NS = prior.NS
quiet, locked, timeline = prior.quiet, prior.locked, prior.timeline
coverage, intervention = prior.coverage, prior.intervention
batch, next_floor = prior.batch, prior.next_floor
high_floor, pilot_floor = prior.high_floor, prior.pilot_floor


def attempts(records, expected):
    """One stage only. Call *after* deriving kind and site from full evidence.
    A stopped record counts no observations even if a process had exited.
    """
    number(expected,0,1000,True)
    result = prior.attempts(records)
    stage = records[0]["stage"]
    if stage.startswith(("ar12","ar24")):
        check(expected==4, "ARRA cardinality")
    if stage in ("vk512","stream512","batch512"):
        check(expected==6, "IIR cardinality")
    for r in records:
        check(r["hosts"]<=expected, "extra launches")
        if r["kind"]=="passed":
            check(r["hosts"]==r["done"]==expected, "partial group")
        else:
            check(r["done"]==0, "sealed group")
    return result


def _arra(rows):
    check(len(rows)==4 and [r["arm"] for r in rows]==list("ARRA"), "whole ARRA")
    for r in rows:
        check(r["raw"] is False and r["acPower"] is True, "synthetic")
        flags(r["verified"], prior.previous.PROOFS)
        number(r["directmlInferences"],3,3,True)
        for key in ("cpuFallbacks","restarts","cacheHits","exitCode"):
            number(r[key],0,0,True)
        prior.controls.budget(r)


def qualification(reports, db):
    """Use results21.replay(db) as the prerequisite, never pool old pairs."""
    floor = 4507
    for key in ("ar12-1","ar24-1"):
        report, d = reports[key], db[key]["data"]
        check(report["kind"]=="passed" and report["accepted"]==4 and
              d["hosts"]==d["done"]==4 and d["match"] is True and
              d["batch"]==key and d["floor"]==floor, "previous qualification")
        _arra(d["entries"])
        need = next_floor([dict(demand=prior.controls.budget(r)) for r in d["entries"]])
        check(need==report["floorNext"], "previous high water")
        if key=="ar12-1":
            floor = need
    stopped = db["stream512-1"]["data"]
    check(stopped["hosts"]==1 and stopped["done"]==0 and stopped["reason"]=="jitter" and
          reports["stream512-1"]["accepted"]==0 and
          reports["stream512-1"]["kind"]=="hard", "prior exclusion")
    return floor


def budget(previous, groups):
    """Previously replayed (d24, floor), then only complete current 24 MP groups.
    A target screen is never authorization for a target workload.
    """
    demand, floor = previous
    number(demand,2813,8192)
    number(floor,high_floor(demand),20000,True)
    check(len(groups)<=4, "size cap")
    for rows in groups:
        _arra(rows)
        demand = max(demand, *(prior.controls.budget(r) for r in rows))
    return demand, max(floor,high_floor(demand))


def _sign(values, center):
    below = sum(x<center for x in values)
    above = sum(x>center for x in values)
    n = below+above
    tails = sum(comb(n,i) for i in range(min(below,above)+1))
    return dict(below=below,above=above,ties=len(values)-n,
                twoSidedP=min(1.,2*tails/2**n),minimumP=min(1.,2**(1-n)))


def _distribution(pairs):
    values = [b-a for a,b in pairs]
    pct = [100*(b-a)/a for a,b in pairs]
    block = [(x+y)/2 for x,y in zip(pct[::2],pct[1::2],strict=True)]
    return dict(deltaMs=list(map(float,values)),deltaPct=list(map(float,pct)),
                medianMs=float(median(values)),medianPct=float(median(pct)),
                rangeMs=[float(min(values)),float(max(values))],
                rangePct=[float(min(pct)),float(max(pct))],
                byOrderPct=dict(AR=list(map(float,pct[::2])),RA=list(map(float,pct[1::2]))),
                batchMedianPct=list(map(float,block)),
                zero=_sign(pct,0),zeroByBatch=_sign(block,0),
                five=_sign(pct,-5),fiveByBatch=_sign(block,-5))


def _ms(x):
    return Fraction(str(number(x,.000001,240000)))


def paired(groups):
    """One size. Four reviewed batches in gate order, no substitutions.
    Pair sign tests assume independent paired differences. Block sensitivity
    treats each batch median as one observation. Neither implies causality.
    """
    check(len(groups)==4, "four complete groups")
    ratios, pairs, seen = [], [], set()
    for rows in groups:
        _arra(rows)
        for r in rows:
            key = tuple(_ms(x["maskMs"]) for x in r["rounds"])
            check(len(key)==3 and key not in seen, "reused process")
            seen.add(key)
            check(len(r["unload"])==2, "release coverage")
            number(r["elapsedSec"],.001,240)
        export = [_ms(r["exportMs"][0]) for r in rows]
        ratios.append(max(export[1:3])/max(export[::3]))
        pairs.extend(((rows[0],rows[1]),(rows[3],rows[2])))
    changes = {}
    for name,field in {
        "total":lambda r:1000*_ms(r["elapsedSec"]),
        "secondMask":lambda r:_ms(r["rounds"][1]["maskMs"]),
        "masks":lambda r:sum(_ms(x["maskMs"]) for x in r["rounds"]),
        "unloads":lambda r:sum(_ms(x[1]) for x in r["unload"]),
        "preview":lambda r:_ms(r["viewMs"]),
        "export":lambda r:_ms(r["exportMs"][0]),
    }.items():
        changes[name] = _distribution([(field(a),field(b)) for a,b in pairs])
    screen = all(x<=Fraction(21,20) for x in ratios)
    return dict(changes=changes,exportRatios=list(map(float,ratios)),exportScreen=screen,
                candidate=screen and changes["total"]["five"]["above"]==0,
                pairRangeCoverage=127/128,batchRangeCoverage=7/8,conclusive=False)


def _groups():
    groups = []
    for i in range(4):
        rows = [prior.previous._case(j)[0] for j in range(4)]
        for r in rows:
            r["elapsedSec"] = 38 if r["arm"]=="R" else 40
            r["rounds"][1]["maskMs"] += 10*i
        groups.append(rows)
    return groups


class Restore22(unittest.TestCase):
    def test_fresh_only(self):
        a,b,c = (dict(prior._attempt(k,t),stage="ar24a") for k,t in
                 (("resource",0),("resource",71),("passed",2390)))
        self.assertEqual(attempts([a,b,c],4)["elapsedNs"],2400*NS)
        self.assertRaises(ValueError,attempts,[a,b,c],6)
        self.assertRaises(ValueError,attempts,[dict(c,done=3,hosts=3)],4)
        self.assertRaises(ValueError,attempts,[dict(b,stage="ar24b"),c],4)
        self.assertRaises(ValueError,attempts,[a,dict(b,receipt=[71*NS-1,*b["receipt"][1:]])],4)
        self.assertRaises(ValueError,attempts,[a,dict(c,receipt=[*c["receipt"][:2],2400*NS+1,0])],4)
        self.assertRaises(ValueError,attempts,[a,b,dict(b,receipt=[150*NS,151*NS,152*NS,1]),c],4)
        for key,val in (("hosts",1),("complete",False),("reviewed",False),("site","locked"),
                        ("protected",False),("clean",False),("released",False),("fresh",False)):
            self.assertRaises(ValueError,attempts,[dict(a,**{key:val}),b],4)

    def test_launched_is_sealed(self):
        stopped = dict(prior._attempt("hard",0),stage="stream512",hosts=1)
        good = dict(prior._attempt("passed",80),stage="stream512",hosts=6,done=6)
        self.assertEqual(attempts([stopped],6)["accepted"],0)
        self.assertRaises(ValueError,attempts,[stopped,good],6)
        self.assertRaises(ValueError,attempts,[dict(stopped,done=1)],6)
        self.assertRaises(ValueError,attempts,[dict(good,hosts=5,done=5)],6)
        self.assertTrue(attempts([good],6)["promote"])

    def test_meter(self):
        failure = prior._attempt("meter",0)
        fresh = prior._attempt("passed",181)
        self.assertRaises(ValueError,attempts,[failure,fresh],4)
        proof = prior._proof()
        failure["recovery"] = proof
        self.assertTrue(attempts([failure,fresh],4)["promote"])
        self.assertRaises(ValueError,attempts,[failure,prior._attempt("resource",181),
                                               prior._attempt("passed",252)],4)
        for k in ("complete","released","clean","sameAdapter","sameVersion","reviewed"):
            bad = deepcopy(failure)
            bad["recovery"]["receipts"][1][k] = False
            self.assertRaises(ValueError,attempts,[bad,fresh],4)
        proof["receipts"][0]["receipt"][0] = 10*NS-1
        self.assertRaises(ValueError,attempts,[failure,fresh],4)

    def test_previous_and_high_water(self):
        rows = _groups()
        reports,db = {},{}
        for i,k in enumerate(("ar12-1","ar24-1")):
            reports[k] = dict(kind="passed",accepted=4,floorNext=4592)
            db[k] = dict(data=dict(entries=rows[i],match=True,done=4,hosts=4,batch=k,
                                   floor=4592 if i else 4507))
        db["stream512-1"] = dict(data=dict(hosts=1,done=0,reason="jitter"))
        reports["stream512-1"] = dict(kind="hard",accepted=0)
        self.assertEqual(qualification(reports,db),4592)
        reports["stream512-1"]["accepted"] = 1
        self.assertRaises(ValueError,qualification,reports,db)
        self.assertEqual(budget((2813,5630),rows),(2813,5630))
        rows[2][3]["free"] = 2000
        self.assertEqual(budget((2813,5630),rows),(3000,5885))
        rows[3][0]["peak"] = 3100
        self.assertEqual(budget((2813,6500),rows),(3100,6500))
        self.assertRaises(ValueError,budget,(2813,5629),rows)
        self.assertRaises(ValueError,budget,(2813,5630),[rows[0][:3]])

    def test_effect(self):
        rows = _groups()
        result = paired(rows)
        self.assertTrue(result["candidate"])
        self.assertFalse(result["conclusive"])
        total = result["changes"]["total"]
        self.assertEqual(total["deltaMs"],[-2000]*8)
        self.assertEqual(total["five"]["ties"],8)
        self.assertEqual(total["five"]["twoSidedP"],1)
        self.assertEqual(total["zero"]["twoSidedP"],1/128)
        self.assertEqual(total["zeroByBatch"]["twoSidedP"],1/8)
        rows[0][2]["elapsedSec"] = 39
        result = paired(rows)
        self.assertFalse(result["candidate"])
        self.assertEqual(result["changes"]["total"]["byOrderPct"]["RA"],[-2.5,-5,-5,-5])
        self.assertEqual(result["changes"]["total"]["five"]["ties"],7)

    def test_no_pooling(self):
        rows = _groups()
        rows[2][1]["exportMs"][0] = 420
        rows[3][0]["exportMs"][0] = 600
        self.assertTrue(paired(rows)["candidate"])
        rows[2][1]["exportMs"][0] = 420.00001
        self.assertFalse(paired(rows)["exportScreen"])
        self.assertRaises(ValueError,paired,rows[:3])
        self.assertRaises(ValueError,paired,rows[:3]+[deepcopy(rows[1])])
        rows[3][2]["arm"] = "A"
        self.assertRaises(ValueError,paired,rows)
