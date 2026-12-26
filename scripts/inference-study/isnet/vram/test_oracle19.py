"""DIR-19 independent synthetic controls against 2c0513c.

No device, file, process or launch authority. Keep all DIR-18 exclusions.
Admission, diagnostic attribution, correctness and timing have separate
verdicts. The owner retains original protections and verifies identities,
double locks, read-only inputs, host exits and byte comparisons in place.
"""
from collections import Counter
from copy import deepcopy
from fractions import Fraction
from statistics import median
import unittest

from test_dir09_oracle import check, flags, number
import test_oracle17 as base
import test_oracle18 as prev


quiet, locked, retry = prev.quiet, prev.locked, prev.retry
life = prev.life
calibration, holdout = prev.calibration, prev.holdout
TYPES = ("3d", "compute", "copy", "videodecode", "videoencode", "videoprocessing", "other")
GROUPS = ("desktop", "browser", "shell", "study", "other")


def high_floor(d24):
    """Historical maximum 2813 MiB. No reduction after a smaller observation."""
    return max(5630, prev.high_floor(d24))


def pilot_floor(d24, demands):
    return max(high_floor(d24), prev.pilot_floor(d24, demands))


def budget(row):
    pre = number(row["preflightFree"], 4096, 8192, True)
    low = number(row["free"], 1536, pre, True)
    peak = number(row["peak"], .001, 6144)
    number(row["shared"], 0, 2048)
    number(row["working"], .001, 6144)
    number(row["heap"], .001, peak+512)
    check(abs(pre-low-peak) <= 512, "inconsistent demand")
    return max(pre-low, peak)


def coverage(first_ms, gap_ms):
    """Separate first and gap warnings. Existing A/A limits use only gaps."""
    return (number(first_ms, .000001, 1000) > 250,
            number(gap_ms, .000001, 1000) > 250)


def spacer(kind, accepted, **proofs):
    check(kind in ("ar24","idle"), "DIR-19 spacer")
    return prev.spacer(kind, accepted, **proofs)


def clocks(early, late, middle, order):
    """Already verified ABBABAAB batches, distinct intervening receipt.
    Times in ns: calibration release, freeze, spacer request, spacer release,
    independent review, holdout request. No re-fitting on holdout.
    """
    check(len(order) == 6, "sequence")
    last = 0
    for i, stamp in enumerate(order):
        last = number(stamp, last+int(i == 3), 10**16, True)
    spacer(**middle)
    return calibration(early), calibration(late), holdout(early, late)


def _engines(rows):
    """Each row describes a single physical winning node. Group rates
    are rounded to four decimals. Compare the recorded values exactly.
    """
    check(type(rows) is list and len(rows) == 7, "engine types")
    ranked, invalid = [], []
    for kind, row in zip(TYPES, rows, strict=True):
        if row is None:
            continue
        check(type(row) is list and len(row) == 7, "node")
        rates = [Fraction(str(number(x, 0, 10**50))) for x in row[:6]]
        total, ticks = sum(rates[:5]), rates[5]
        if max(total, ticks) > 100:
            invalid.append(kind)
        ties = number(row[6], 1, 256, True)
        ranked.append((total, kind, ticks, ties, rates[:5]))
    ranked.sort(reverse=True)
    return ranked, invalid


def _memory(rows, count_expected=5):
    check(type(rows) is list and len(rows) == count_expected, "process groups")
    for item in rows:
        check(type(item) is list and len(item) == 3, "group")
        dedicated, shared, count = [number(x, 0, 2**50, True) for x in item]
        check(bool(count) == bool(dedicated or shared), "empty accounting")
    return rows


def summarize(samples, invalidNodes=0):
    """Single contiguous query, one-based indices. Keep >128 MiB jumps even
    with unusable endpoints. Compare bytes separately for each process group.
    Stable counts do not imply identical membership or a causal effect.
    """
    check(type(samples) is list and samples, "empty")
    votes, peaks = Counter(), Counter()
    high, overflow, incomplete, jumps = [], [], [], []
    previous = None
    for i, s in enumerate(samples, 1):
        stamp = number(s["stamp"], 0, 10**6)
        paired = stamp + number(s["skew"], 0, .1)
        interval = number(s["interval"], .01, 10)
        check(number(s["wallMs"], .000001, 250) < 250, "probe")
        number(s["temp"], 1, 84, True)
        number(s["mhz"], 1, 6000, True)
        number(s["mw"], 1, 500000, True)
        free = number(s["free"], 1536, 8192, True)
        busy = number(s["gpu"], 0, 100, True)
        mem = _memory(s["memory"])
        ranked, bad = _engines(s["engines"])
        if bad:
            overflow.append((i, tuple(bad)))
        missing = bool(number(s["missing"], 0, 100000, True)) or not ranked
        if missing:
            incomplete.append(i)
        if previous is not None:
            check(stamp > previous["stamp"] and
                  abs(paired-previous["stamp"]-previous["skew"]-interval) < 1e-6, "clock")
            delta = free-previous["free"]
            if abs(delta) > 128:
                pairs = list(zip(mem, previous["memory"], strict=True))
                changed = any(a[2] != b[2] for a,b in pairs)
                jumps.append(dict(index=i, free=delta, low=max(previous["gpu"],busy) < 15,
                                  countChanged=changed, incomplete=missing or i-1 in incomplete,
                                  deltaBytes=[[a[0]-b[0],a[1]-b[1]] for a,b in pairs]))
        previous = s
        if busy < 15:
            continue
        high.append(i)
        if missing or bad or not .5 <= interval <= 2:
            continue
        rate, kind, ticks, ties, values = ranked[0]
        if (ties == 1 and min(rate,ticks) >= 15 and abs(rate-ticks) <= 2
                and (len(ranked) == 1 or ranked[1][0] < rate)):
            votes[kind] += 1
            if 2*max(values) > rate:
                peaks[GROUPS[values.index(max(values))]] += 1
    if number(invalidNodes, 0, 10**8, True) or overflow:
        votes.clear()
        peaks.clear()
    winner = next((k for k,v in votes.items() if len(high) >= 6 and 2*v > len(high)), None)
    return dict(n=len(samples), high=len(high), highAt=high, overflow=overflow,
                incomplete=incomplete, invalidNodes=invalidNodes, votes=dict(votes), peaks=dict(peaks),
                engine=winner, jumps=jumps)



PARENTS = (0,1,1,2,3,4,4,4,4,4,4,4,4,4,4)


def details(samples, side, parents=PARENTS):
    """Recombine bytes and counts exactly. Rates are rounded before summing.
    Invalid nonwinning nodes are visible only in the parallel side table.
    """
    check(tuple(parents) == PARENTS and all(type(k) is int for k in parents), "mapping")
    check(len(samples) == len(side) > 0, "side coverage")
    invalid = 0
    for s, extra in zip(samples, side, strict=True):
        check(set(extra) == {"detail","detailEngines","invalidNodes"}, "side keys")
        invalid += number(extra["invalidNodes"], 0, 100000, True)
        totals = [[0,0,0] for _ in GROUPS]
        for row, index in zip(_memory(extra["detail"], len(PARENTS)), parents, strict=True):
            for k,x in enumerate(row):
                totals[index][k] += x
        check(totals == _memory(s["memory"]), "group accounting")
        _engines(s["engines"])
        for old, new in zip(s["engines"], extra["detailEngines"], strict=True):
            if old is None:
                check(new is None, "unobserved node")
                continue
            check(type(new) is list and len(new) == len(PARENTS), "winner detail")
            rates = [Fraction(0)]*len(GROUPS)
            for x,index in zip(new, parents, strict=True):
                rates[index] += Fraction(str(number(x, 0, 10**50)))
            for x,y in zip(rates, old[:5], strict=True):
                check(abs(x-Fraction(str(y))) <= Fraction(2,1000), "winner accounting")
    return invalid

def probe(samples, invalidNodes=0):
    """One no-workload control. Do not require low utilization or fit any
    schedule. Hardware, sample pairs and incremental cost must remain valid.
    """
    check(len(samples) == 24, "probe count")
    report = summarize(samples, invalidNodes)
    for s in samples:
        number(s["interval"], .5, 2)
    check(median(s["wallMs"] for s in samples) < 100, "median")
    return report


def pair(receipts):
    """Two independent complete gates in chronological order. Call once
    for the diagnostic control and separately for the full-path trials.
    """
    check(len(receipts) == 2, "two controls")
    last = 0
    for r in receipts:
        flags(r, ("sameVersion", "sameAdapter", "protected", "closed", "complete",
                  "released", "clean", "reviewed"))
        number(r["hosts"], 0, 0, True)
        request, start, end, code = r["receipt"]
        number(request, last, 10**16, True)
        number(start, request, 10**16, True)
        last = number(end, start+1, 10**16, True)
        number(code, 0, 0, True)
    return True


def _samples(n=24):
    return [dict(stamp=i+1, interval=1, skew=.001, wallMs=20, temp=65, mhz=2100,
                 mw=20000, free=5000, gpu=15, missing=0,
                 memory=[[0,0,0],[400 << 20,2 << 20,3],[0,0,0],[0,0,0],[0,0,0]],
                 engines=[[1,16,0,0,0,15,1]]+[None]*6) for i in range(n)]


class Diagnostics19(unittest.TestCase):
    def test_disjoint_gates(self):
        a = dict(sameVersion=True,sameAdapter=True,protected=True,closed=True,
                 complete=True,released=True,clean=True,reviewed=True,
                 hosts=0,receipt=[1,2,30,0])
        b = dict(a,receipt=[30,31,60,0])
        self.assertTrue(pair([a,b]))
        for batch in ([a], [a,a], [a,b,b], [b,a]):
            self.assertRaises(ValueError, pair, batch)
        for change in (dict(hosts=1), dict(closed=False), dict(complete=1),
                       dict(released=False), dict(protected=False), dict(clean=False),
                       dict(receipt=[29,35,60,0]), dict(receipt=[30,35,60,1])):
            self.assertRaises(ValueError, pair, [a,dict(b,**change)])

    def test_no_workload(self):
        data = _samples()
        data[0].update(gpu=100, free=1536, temp=84)
        self.assertEqual(probe(data)["high"], 24)
        self.assertRaises(ValueError, probe, data[:-1])
        for key,value in (("stamp",1), ("free",1535), ("skew",.1001), ("wallMs",250),
                          ("temp",85), ("mhz",0), ("mw",0), ("gpu",True), ("missing",-1)):
            bad = deepcopy(data)
            bad[-1][key] = value
            self.assertRaises(ValueError, probe, bad)
        for k,x in (("interval",.49), ("interval",2.01), ("wallMs",100)):
            rows = [dict(r, **{k:x}) for r in data]
            if k=="interval":
                for i,r in enumerate(rows):
                    r["stamp"] = (i+1)*x
            self.assertRaises(ValueError, probe, rows)

    def test_invalid_window(self):
        data = _samples(7)
        data[-1]["gpu"] = 2
        clean = summarize(data)
        self.assertEqual((clean["high"],clean["engine"],clean["peaks"]), (6,"3d",{"browser":6}))
        for row in ([.0452,0,.0035,0,2945.4024,2948.3254,1],
                    [50,50.0001,0,0,0,99,1], [0,0,0,0,1,100.0001,1]):
            bad = deepcopy(data)
            bad[-1]["engines"][0] = row
            out = summarize(bad)
            self.assertEqual(out["overflow"], [(7,("3d",))])
            self.assertEqual((out["votes"],out["peaks"],out["engine"]), ({},{},None))
        self.assertEqual(summarize(data,1)["votes"], {})
        for invalid in (-1, True, 1.5):
            self.assertRaises(ValueError, summarize, data, invalid)
        for invalid in (-1, True, float("nan"), float("inf")):
            bad = deepcopy(data)
            bad[1]["engines"][0][0] = invalid
            self.assertRaises(ValueError, summarize, bad)

    def test_high_denominator(self):
        data = _samples(6)
        self.assertIsNone(summarize(data[:-1])["engine"])
        for p in data[:3]:
            p["missing"] = 1
        self.assertIsNone(summarize(data)["engine"])
        data[2]["missing"] = 0
        self.assertEqual(summarize(data)["engine"], "3d")
        for index,row in ((0,[1,16,0,0,0,14,1]), (0,[1,16,0,0,0,15,2]),
                          (0,[1,17,0,0,0,15,1]), (1,[0,17,0,0,0,17,1])):
            bad = deepcopy(data)
            bad[2]["engines"][index] = row
            self.assertIsNone(summarize(bad)["engine"])
        data[2]["engines"] = [None]*7
        self.assertEqual(summarize(data)["incomplete"], [1,2,3])

    def test_quiet_jump(self):
        data = _samples(4)
        for r,x in zip(data,(0,128,257,-1),strict=True):
            r.update(gpu=14,free=5000-x)
            r["memory"][1][0] += x << 20
        data[2]["missing"] = 2
        data[3]["memory"][1][2] = 4
        result = summarize(data)
        self.assertEqual(result["high"],0)
        a,b = result["jumps"]
        self.assertEqual((a["free"],b["free"]),(-129,258))
        self.assertTrue(a["low"] and b["low"] and a["incomplete"] and b["incomplete"])
        self.assertEqual(a["deltaBytes"][1],[129 << 20,0])
        self.assertTrue(b["countChanged"] and not a["countChanged"])
        data[0]["memory"][1][2] = 0
        self.assertRaises(ValueError, summarize, data)

    def test_recombine(self):
        data = _samples(1)
        side = [dict(invalidNodes=2, detail=[[0,0,0],[300 << 20,0,1],[100 << 20,2 << 20,2]]
                     +[[0,0,0] for _ in range(12)],
                     detailEngines=[[1,7,9.002]+[0]*12]+[None]*6)]
        self.assertEqual(details(data,side),2)
        self.assertEqual(summarize(data,details(data,side))["votes"],{})
        self.assertRaises(ValueError,details,data,[])
        for key in range(3):
            bad = deepcopy(side)
            bad[0]["detail"][2][key] += 1
            self.assertRaises(ValueError,details,data,bad)
        for key,value in (("invalidNodes",True),("detailEngines",[None]*7),
                          ("detail",side[0]["detail"][:-1])):
            self.assertRaises(ValueError,details,data,[dict(side[0], **{key:value})])
        bad = deepcopy(side)
        bad[0]["detailEngines"][0][2] = 9.0021
        self.assertRaises(ValueError, details, data, bad)


class Hosts19(unittest.TestCase):
    def test_budget(self):
        self.assertEqual(high_floor(2715),5630)
        self.assertEqual(high_floor(2813),5630)
        self.assertGreater(high_floor(2814),5630)
        self.assertEqual(pilot_floor(2813,[1750,2813,4000]),6304)
        self.assertRaises(ValueError,pilot_floor,2813,[1750,2813])
        r = dict(preflightFree=4507,free=1536,peak=2970,heap=3000,shared=500,working=1400)
        self.assertEqual(budget(r),2971)
        for key,value in (("free",1535),("shared",2049),("peak",2458),("heap",3483),
                          ("working",6145),("preflightFree",True)):
            self.assertRaises(ValueError, budget, dict(r, **{key:value}))
        self.assertEqual(coverage(1000,250),(True,False))
        self.assertEqual(coverage(250,1000),(False,True))
        for times in ((1000.01,10), (10,1001), (0,1), (1,float("nan"))):
            self.assertRaises(ValueError, coverage, *times)

    def test_sealed(self):
        t = dict(stage="dense", state="unadmitted", launches=0, done=0,
                 resource=True, released=True, cooldown_ns=60*10**9, attempt=2)
        self.assertTrue(retry(**t))
        for change in (dict(stage="transition"), dict(stage="locked"), dict(resource=False),
                       dict(launches=1), dict(released=False), dict(cooldown_ns=60*10**9-1)):
            self.assertRaises(ValueError, retry, **dict(t, **change))

    def test_freeze(self):
        a = [[1200,50,900,600,20000,100] for _ in range(8)]
        b = deepcopy(a)
        b[0][3] += 1
        middle = dict(kind="ar24", accepted=4, protected=True, released=True,
                      reviewed=True, sameVersion=True, complete=True)
        times = [1,2,3,4,5,6]
        _,old,new = clocks(a,b,middle,times)
        self.assertTrue(old["export"]["within_fixed"])
        self.assertFalse(new["export"]["reproduced"])
        self.assertRaises(ValueError, clocks,a,b[:-1],middle,times)
        self.assertRaises(ValueError, clocks,a,b,middle,[1,3,2,4,5,6])
        self.assertRaises(ValueError, clocks,a,b,dict(middle,accepted=3),times)
        self.assertRaises(ValueError, clocks,a,b,dict(middle,reviewed=False),times)
        self.assertRaises(ValueError, clocks,a,b,dict(middle,kind="iq12",accepted=2),times)
