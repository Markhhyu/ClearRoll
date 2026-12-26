"""DIR-21 synthetic independent guardrails on 030c003.

No filesystem, external application, device, timing calls or launches.
Admission still requires the original full trace checks and local review.
A new gate is never a continuation of an interrupted trace.
"""
from copy import deepcopy
import unittest

from test_dir09_oracle import check, flags, number
import test_oracle18 as admission
import test_oracle19 as controls
import test_oracle20 as previous

NS = 10**9
quiet, locked = previous.quiet, previous.locked
coverage, high_floor, pilot_floor = previous.coverage, previous.high_floor, previous.pilot_floor
batch, next_floor = previous.batch, previous.next_floor


def intervention(proofs):
    """An anonymous local attestation only. Never derives reclaimable bytes."""
    fields = ("acted","trustedIdle","independent","reversible","limited","finallyChecked","restored")
    check(set(proofs)==set(fields) and all(type(proofs[k]) is bool for k in fields),
          "anonymous flags only")
    if proofs["acted"]:
        flags(proofs,fields)
    return proofs["acted"]


def _recovery(proof, after, before):
    check(proof["diagnosed"] is True, "diagnose first")
    pair = proof["receipts"]
    controls.pair(pair)
    check(pair[0]["receipt"][0]>=after, "stale controls")
    number(proof["reviewNs"], pair[1]["receipt"][2], before, True)


def attempts(records):
    """One stage on a single ns axis. Validate *after* independently deriving
    kind/site from each full attempt. A complete stop record may have zero
    observations accepted. Local review must verify fresh, disjoint samples.
    """
    check(type(records) is list and 1<=len(records)<=3, "attempt count")
    stage = records[0]["stage"]
    check(type(stage) is str and stage, "stage")
    begin = last = 0
    for i,r in enumerate(records):
        check(r["stage"]==stage, "single stage")
        kind = r["kind"]
        check(kind in ("passed","resource","meter","hard"), "outcome")
        for k in ("released","clean","protected","reviewed","fresh","complete"):
            check(type(r[k]) is bool,"attestation")
        flags(r,("reviewed","fresh","complete"))
        request,start,end,code = r["receipt"]
        number(request,last+61*NS if i else 0,10**16,True)
        number(start,request,10**16,True)
        last = number(end,start+1,10**16,True)
        number(code,int(kind!="passed"),int(kind!="passed"),True)
        if i==0:
            begin = request
        check(end-begin<=2400*NS, "stage deadline")
        launches = number(r["hosts"],0,1000,True)
        done = number(r["done"],0,launches,True)
        if kind!="hard":
            flags(r,("protected","released","clean"))
        if kind=="passed":
            check(done==launches, "partial result")
            if stage in ("ar12","ar24"):
                check(done==4, "incomplete ARRA")
        if kind=="resource":
            check(launches==0 and r["site"] in ("quiet","dense","triplet","transition"),
                  "resource exclusion")
        again = i+1<len(records)
        if again:
            check(kind in ("resource","meter") and launches==0, "sealed")
        if kind=="meter" and again:
            check(i+2==len(records) and "recovery" in r, "one new gate")
            _recovery(r["recovery"],end,records[i+1]["receipt"][0])
        else:
            check("recovery" not in r, "unexpected controls")
    return dict(attempts=len(records),elapsedNs=last-begin,accepted=done if kind=="passed" else 0,
                promote=kind=="passed")


STAMP_KEYS = ("sleepStart","wake","lockStart","lockEnd","readStart",
              "readEnd","diagStart","diagEnd")


def timeline(rows,samples,clocks):
    """Quiet prefix only. All sidecar durations in ns. An out-of-range
    gap is retained solely to explain a terminal failure. Original quiet()
    and the full diagnostic validation still govern admission.
    """
    check(1<=len(rows)==len(samples)==len(clocks)<=181, "clock coverage")
    previous_end = 0
    lower, upper = -10**16, 10**16
    result = []
    prior_collect = None
    for i,(row,s,t) in enumerate(zip(rows,samples,clocks,strict=True)):
        check(admission._point(row), "unsafe")
        check(s["stage"]=="quiet" and s["source"]==row[1:-1], "same observation")
        check(set(t)==set(STAMP_KEYS)|{"plan","readThread"}, "clock fields")
        plan = 550000000 if i else 0
        number(t["plan"],plan,plan,True)
        end = row[0]
        cursor = previous_end
        for key in STAMP_KEYS:
            cursor = number(t[key],cursor,end,True)
        check(i or t["wake"]==0, "first read")
        sleep = t["wake"]-t["sleepStart"]
        lock = t["lockEnd"]-t["lockStart"]
        system = t["readEnd"]-t["readStart"]
        thread = number(t["readThread"],0,system+32000000,True)
        diagnostic = t["diagEnd"]-t["diagStart"]
        check(system>0 and diagnostic>0, "empty measurement")
        wall = number(s["wallMs"],.000001,250)*10**6
        check(wall<250000000 and wall<=diagnostic+1000, "diagnostic wall")
        stamp = round(number(s["stamp"],0,10**6)*NS)
        skew = round(number(s["skew"],0,.1)*NS)
        collect = stamp+skew
        delta = number(s["interval"],.000001,10**6)*NS
        if prior_collect is not None:
            check(abs(collect-prior_collect-delta)<=1000, "second clock")
        prior_collect = collect
        # PDH and quiet have distinct origins. A single translation must
        # put each paired stamp inside its enclosing diagnostic interval.
        lower = max(lower,t["diagStart"]-stamp-1000)
        upper = min(upper,t["diagEnd"]-collect+1000)
        check(lower<=upper, "clock origin")
        gap = end-previous_end
        other = gap-sleep-lock-system-diagnostic
        fault = not ((NS if i else 0)<=gap<=2*NS)
        check(not fault or i==len(rows)-1, "after timing fault")
        result.append(dict(gap=gap,sleep=sleep,late=max(0,sleep-plan),lock=lock,
                           system=system,thread=thread,diagnostic=diagnostic,
                           other=other,gapFault=fault))
        previous_end = end
    return result


def _quiet(gaps):
    samples = controls._samples(len(gaps))
    rows,clock = [],[]
    last = 0
    for i,gap in enumerate(gaps):
        plan = 550000000 if i else 0
        end = last+gap
        rows.append([end,5000,2,55,True,True,True,7,True])
        clock.append(dict(plan=plan,sleepStart=last,wake=last+plan,
                          lockStart=last+plan,lockEnd=last+plan+1000000,
                          readStart=last+plan+1000000,readEnd=end-25000000,
                          readThread=15625000,diagStart=end-23000000,diagEnd=end-2000000))
        samples[i].update(stage="quiet",stamp=end/NS-.022,skew=.001,interval=gap/NS,
                          gpu=2,source=rows[-1][1:-1])
        last = end
    return rows,samples,clock


def _attempt(kind,start,seconds=10):
    n = 4 if kind=="passed" else 0
    return dict(stage="ar12",kind=kind,receipt=[start*NS,start*NS+1,(start+seconds)*NS,
                int(kind!="passed")],hosts=n,done=n,released=True,clean=True,protected=True,
                reviewed=True,fresh=True,complete=True,site="transition")


def _proof():
    return dict(diagnosed=True, reviewNs=180*NS, receipts=[
        dict(sameVersion=True,sameAdapter=True,protected=True,closed=True,complete=True,
             released=True,clean=True,reviewed=True,hosts=0,receipt=[t*NS,t*NS+1,(t+80)*NS,0])
        for t in (11,95)])


class Restore21(unittest.TestCase):
    def test_legacy_interruption(self):
        rows,samples,clock = _quiet([590000000]+[1150000000]*7+[8783676700])
        self.assertEqual(quiet(rows[:-1],4608),"pending")
        self.assertRaises(ValueError,quiet,rows,4608)
        slow = timeline(rows,samples,clock)[-1]
        self.assertTrue(slow["gapFault"])
        self.assertEqual(slow["gap"],8783676700)
        self.assertEqual(slow["late"],0)
        for k in ("wake","lockStart","lockEnd","readStart"):
            clock[-1][k] += 7*NS
        woke = timeline(rows,samples,clock)[-1]
        self.assertEqual(woke["late"],7*NS)
        self.assertEqual(woke["system"]+woke["late"],slow["system"])
        self.assertRaises(ValueError,timeline,*_quiet([NS,2*NS+1,NS]))

    def test_coverage(self):
        rows,samples,clock = _quiet([NS]*23+[2*NS])
        self.assertEqual(quiet(rows,4507),"eligible")
        report = timeline(rows,samples,clock)
        self.assertFalse(any(p["gapFault"] for p in report))
        for p in report:
            self.assertEqual(sum(p[k] for k in ("sleep","lock","system","diagnostic","other")),
                             p["gap"])
        self.assertRaises(ValueError,timeline,rows,samples,clock[:-1])
        for k,v in (("wake",1),("plan",0),("readThread",True),("lockStart",-1),
                    ("diagEnd",rows[-1][0]-5000000)):
            bad = deepcopy(clock)
            bad[-1][k] = v
            self.assertRaises(ValueError,timeline,rows,samples,bad)
        for k,v in (("source",[]),("stamp",66),("interval",1),("wallMs",250)):
            bad = deepcopy(samples)
            bad[-1][k] = v
            self.assertRaises(ValueError,timeline,rows,bad,clock)
        rows[-1][8] = False
        self.assertRaises(ValueError,timeline,rows,samples,clock)

    def test_resource_reentry(self):
        a,b,c = _attempt("resource",0),_attempt("resource",71),_attempt("passed",2390)
        result = attempts([a,b,c])
        self.assertEqual((result["attempts"],result["elapsedNs"],result["accepted"]),
                         (3,2400*NS,4))
        self.assertRaises(ValueError,attempts,[a,b,_attempt("resource",150),c])
        self.assertRaises(ValueError,attempts,[a,b,_attempt("passed",2391)])
        self.assertRaises(ValueError,attempts,[a,_attempt("passed",70)])
        for k,v in (("site","locked"),("hosts",1),("reviewed",False),("clean",False),
                    ("released",False),("protected",False),("kind","hard"),("fresh",False),
                    ("complete",False),("stage","ar24")):
            self.assertRaises(ValueError,attempts,[dict(a,**{k:v}),c])

    def test_meter_requires_two_controls(self):
        a,c = _attempt("meter",0),_attempt("passed",181)
        self.assertFalse(attempts([a])["promote"])
        self.assertRaises(ValueError,attempts,[a,c])
        a["recovery"] = _proof()
        self.assertTrue(attempts([a,c])["promote"])
        self.assertRaises(ValueError,attempts,[a,_attempt("resource",181),_attempt("passed",252)])
        for key,value in (("diagnosed",False),("reviewNs",182*NS),("reviewNs",150*NS),
                          ("receipts",_proof()["receipts"][:1])):
            self.assertRaises(ValueError,attempts,[dict(a,recovery=dict(_proof(),**{key:value})),c])
        a["recovery"]["receipts"][0]["receipt"][0] = 0
        self.assertRaises(ValueError,attempts,[a,c])

    def test_anonymous_intervention(self):
        proof = dict(acted=True,trustedIdle=True,independent=True,reversible=True,
                     limited=True,finallyChecked=True,restored=True)
        self.assertTrue(intervention(proof))
        self.assertFalse(intervention(dict.fromkeys(proof,False)))
        for k in proof:
            self.assertRaises(ValueError,intervention,dict(proof,**{k:1}))
            if k!="acted":
                self.assertRaises(ValueError,intervention,dict(proof,**{k:False}))
        self.assertRaises(ValueError,intervention,dict(proof,name="synthetic"))
