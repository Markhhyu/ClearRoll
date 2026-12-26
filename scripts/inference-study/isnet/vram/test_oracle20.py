"""DIR-20 independent synthetic oracles against 3d53288.

No launch or identity authority. Use in addition to the DIR-19 campaign,
in-place double-lock, identity, signature, exit and sampler checks. Never
infer application identity across points or modify a floor from ownership.
"""
from copy import deepcopy
from io import BytesIO
from math import ceil
import unittest
from unittest.mock import Mock, patch

from test_dir09_oracle import check, flags, number, SMALL, LARGE
from test_oracle13 import segment_ms
from test_attribution19 import _groups
import test_oracle19 as prior


high_floor, pilot_floor, coverage = prior.high_floor, prior.pilot_floor, prior.coverage
quiet, locked, retry = prior.quiet, prior.locked, prior.retry
PROOFS = ("distinctInputs", "continuous", "defaultTimeout", "pressureClear", "preview",
          "tiff16", "orientation", "icc", "isnet", "syncVulkan", "noCache", "noFallback")


def owner(panel, parts, annotations, proofs):
    """One control. A positive result concerns memory in one snapshot only.
    proof = [local application match, unique eligible item, counted once].
    Missing channels invalidate the point. Overflows invalidate utilization
    voting over the entire window, independently of the memory counters.
    """
    check(panel["closed"] is True and "fault" not in panel, "query")
    number(panel["retries"], 0, 97, True)
    rows, side = panel["samples"], panel["side"]
    control = prior.probe(rows, prior.details(rows, side))
    check(len(parts) == len(annotations) == len(proofs) == 24, "coverage")
    excluded, large = [], []
    for i,(s,d,p,r,proof) in enumerate(zip(rows,side,parts,annotations,proofs,strict=True),1):
        check(s["stage"] == "baseline", "control only")
        free,busy,temp,ac,disk,clear,cpu = s["source"]
        check(ac is disk is clear is True, "hard stop")
        number(free,1536,8192,True)
        number(busy,0,100,True)
        number(temp,1,84,True)
        number(cpu,0,100)
        _groups(p,15,d["detail"][13])
        check(set(r)=={"own","parent","sizes"}, "anonymous groups")
        for k in r:
            _groups(r[k],5 if k=="sizes" else 13,p[14])
        for (x,_,n),lo,hi in zip(r["sizes"],(0,64,256,512,1024),
                                  (64,256,512,1024,2**30),strict=True):
            check(n==0 or lo*n*2**20<=x<hi*n*2**20, "size")
        large.append(r["sizes"][-1])
        check(type(proof) is list and len(proof)==3 and all(type(x) is bool for x in proof),
              "anonymous flags")
        if large[-1][2]!=1 or not all(proof) or i in control["incomplete"]:
            excluded.append(i)
    return dict(points=24,eligible=24-len(excluded),excluded=excluded,large=large)


def owners(records, receipts):
    prior.pair(receipts)
    check(len(records)==2, "two windows")
    reports = []
    for r,receipt in zip(records,receipts,strict=True):
        check(r["passed"] is True and r["label"]==receipt["label"], "control")
        number(r["hosts"],0,0,True)
        reports.append(owner(r["panel"],r["parts"],r["annotations"],r["proofs"]))
    check(records[0]["label"]!=records[1]["label"] and
          records[0]["panel"]["samples"]!=records[1]["panel"]["samples"], "replayed window")
    return reports


def host(row, startup, timing):
    """One fresh synthetic ARRA process. Check against the original row and
    the two independent observer records. Use results18.life and durations
    as well for all segments, monitoring, signatures and response details.
    """
    arm = row["arm"]
    check(arm in ("A","R") and row["raw"] is False and row["acPower"] is True, "recipe")
    flags(row["verified"],PROOFS)
    for k in ("cacheHits","cpuFallbacks","restarts","exitCode"):
        number(row[k],0,0,True)
    number(row["directmlInferences"],3,3,True)
    number(row["timeoutSec"],90,90,True)
    expected = "011100010" if arm=="R" else "000000000"
    check(len(row["states"])==9 and all(x is (b=="1") for x,b in
          zip(row["states"],expected,strict=True)), "retention")
    duration = number(row["elapsedSec"],.001,240)*1000
    check(set(startup)=={"constructorMs","helloMs"}, "startup")
    hello = number(startup["helloMs"],number(startup["constructorMs"],.001,duration),duration)
    check(set(timing)=={"shutdownMs","render_view","export_frame"}, "exit coverage")
    cost = number(timing["shutdownMs"],.000001,duration)
    check(len(row["rounds"])==len(row["stages"])==3 and len(row["unload"])==2,
          "three opens and two releases")
    for trial,stages in zip(row["rounds"],row["stages"],strict=True):
        segment_ms(stages,trial["maskMs"])
        check(stages[1]>0, "new Run")
        cost += number(trial["openMs"],.000001,duration)+trial["maskMs"]
    for count,ms in row["unload"]:
        number(count,int(arm=="R"),int(arm=="R"),True)
        cost += number(ms,.000001,duration)
    export,printed,encoded = row["exportMs"]
    view = number(row["viewMs"],.000001,duration)
    cost += view + number(export,.000001,duration)
    for key,limit,phase in (("render_view",view,"render"),("export_frame",export,"encode_write")):
        sub = timing[key]
        check(set(sub)=={"print","post","readback","total",phase}, "response")
        total = number(sub["total"],.000001,limit+.01)
        for part in ("print","post","readback",phase):
            number(sub[part],0,total+.001)
    check((printed,encoded)==(sub["print"],sub["encode_write"]), "export")
    # The first reply precedes the first wait. Do not add hello to open RPCs.
    check(len(row["windows"])==14 and cost+2000+13*1450<=duration+1 and
          hello+2000+13*1450+timing["shutdownMs"]<=duration+1, "through shutdown")
    return dict(warnings=coverage(row["first"],row["gapMs"]),demand=prior.budget(row))


def batch(rows, startup, timings, dims, floor=4507):
    check(tuple(dims) in (SMALL,LARGE) and len(rows)==len(startup)==len(timings)==4,
          "whole ARRA")
    number(floor,4507,8192,True)
    reports = []
    for r,s,t,arm in zip(rows,startup,timings,"ARRA",strict=True):
        check(r["arm"]==arm, "order")
        number(r["preflightFree"],floor,8192,True)
        reports.append(host(r,s,t))
    check(len({tuple(x["maskMs"] for x in r["rounds"]) for r in rows})==4, "duplicate host")
    return reports


def next_floor(reports):
    """Require a complete independently accepted 12 MP control before use."""
    check(len(reports)==4, "complete ARRA")
    return max(4507,ceil(1792+max(number(r["demand"],.001,8192) for r in reports)))


def _window():
    rows, side, parts, ranks = prior._samples(), [], [], []
    group = [1024 << 20, 100, 1]

    def bins(size,index):
        g = [[0,0,0] for _ in range(size)]
        g[index] = list(group)
        return g

    for s in rows:
        s.update(stage="baseline",source=[5000,15,65,True,True,True,5],memory=bins(5,4))
        side.append(dict(detail=bins(15,13),invalidNodes=0,
                         detailEngines=[[1,16]+[0]*13]+[None]*6))
        parts.append(bins(15,14))
        ranks.append(dict(own=bins(13,0),parent=bins(13,0),sizes=bins(5,4)))
    return (dict(samples=rows,side=side,retries=0,closed=True),parts,ranks,
            [[True]*3 for _ in rows])


def _case(i):
    arm = "ARRA"[i]
    row = dict(arm=arm,raw=False,acPower=True,verified=dict.fromkeys(PROOFS,True),
               directmlInferences=3,timeoutSec=90,exitCode=0,cacheHits=0,restarts=0,cpuFallbacks=0,
               states=[x=="1" for x in ("011100010" if arm=="R" else "000000000")],
               unload=[[int(arm=="R"),10] for _ in range(2)],viewMs=600,exportMs=[400,240,60],
               stages=[[1000,50,100] for _ in range(3)],
               rounds=[dict(openMs=100,maskMs=1200+i) for _ in range(3)],elapsedSec=30,
               preflightFree=5000,free=2200,peak=2800,working=1000,shared=300,heap=2600,
               first=250,gapMs=251,windows=[[10,800] for _ in range(14)])
    sub = dict(print=240,readback=10,post=20,total=380)
    return (row,dict(constructorMs=5,helloMs=200),
            dict(shutdownMs=80,render_view=dict(sub,render=380),export_frame=dict(sub,encode_write=60)))


class Owner20(unittest.TestCase):
    def test_snapshot(self):
        p,a,b,c = _window()
        self.assertEqual(owner(p,a,b,c)["eligible"],24)
        p["samples"][0]["missing"] = 1
        for i in range(3):
            c[i+1][i] = False
        p["side"][6]["invalidNodes"] = 1
        self.assertEqual(owner(p,a,b,c)["excluded"],[1,2,3,4])
        for row in (p["samples"][4]["memory"][4],p["side"][4]["detail"][13],a[4][14],
                    b[4]["sizes"][4],b[4]["parent"][0],b[4]["own"][0]):
            row[0] *= 2
            row[2] = 2
        self.assertEqual(owner(p,a,b,c)["excluded"],[1,2,3,4,5])
        b[4]["sizes"][4][2] = 1
        self.assertRaises(ValueError,owner,p,a,b,c)

    def test_disjoint_and_private(self):
        panel,parts,annotations,proofs = _window()
        a = dict(panel=panel,parts=parts,annotations=annotations,proofs=proofs,
                 hosts=0,passed=True,label="one")
        b = deepcopy(a)
        b["label"] = "two"
        proof = dict(sameVersion=True,sameAdapter=True,protected=True,closed=True,complete=True,
                     released=True,clean=True,reviewed=True,hosts=0,label="one",receipt=[1,2,30,0])
        gates = [proof,dict(proof,label="two",receipt=[31,32,60,0])]
        self.assertRaises(ValueError,owners,[a,b],gates)
        b["panel"]["samples"][0]["wallMs"] += 1
        self.assertEqual([x["eligible"] for x in owners([a,b],gates)],[24,24])
        for bad in ([True,True,1], [True]*4, [True,True,"text"]):
            self.assertRaises(ValueError,owner,panel,parts,annotations,proofs[:-1]+[bad])
        self.assertRaises(ValueError,owner,panel,parts,annotations,proofs[:-1])
        panel["samples"][0]["source"][3] = False
        self.assertRaises(ValueError,owners,[a,b],gates)


class Hosts20(unittest.TestCase):
    def test_observers(self):
        # Synthetic RPCs exercise the two original wrappers, including the
        # late binding of reliable11.host_exit inside the protected context.
        import clocks19
        import life18
        import reliable11

        class Host:
            def __init__(self,code):
                self.start = 0
                self.calls = []
                self.sid = None
                self.proc = Mock(stdin=BytesIO(),stdout=BytesIO(),stderr=BytesIO())
                self.proc.wait.return_value = self.proc.poll.return_value = code
                self.watch,self.reader = Mock(),Mock()
                self.watch.is_alive.return_value = self.reader.is_alive.return_value = False

            def rpc(self,method,**kwargs):
                self.calls.append((method,kwargs))
                t = _case(0)[2].get(method,{})
                return (dict(timings_ms=t),None,len(self.calls))

        for code in (0,1):
            starts,times = [],[]
            with patch.object(clocks19,"perf_counter",side_effect=[.005,.2,4.,10.]), \
                    patch.object(life18,"perf_counter",side_effect=[29.,29.125]):
                try:
                    with clocks19.startup(Host,starts),life18.timings(Host,times):
                        h = Host(code)
                        for i in range(3):
                            self.assertEqual(h.rpc("hello")[2],len(h.calls))
                            h.rpc("open",image=i)
                            if i==1:
                                h.rpc("render_view")
                                h.rpc("export_frame")
                        reliable11.host_exit(h,None,None,None)
                except RuntimeError as error:
                    self.assertEqual((code,str(error)),(1,"shutdown"))
                else:
                    self.assertEqual(code,0)
            self.assertEqual(starts,[dict(constructorMs=5,helloMs=200)])
            self.assertEqual(times,[] if code else [dict(_case(0)[2],shutdownMs=125)])
            self.assertEqual([m for m,_ in h.calls],
                             "hello open hello open render_view export_frame hello open shutdown".split())
            self.assertEqual([k["image"] for m,k in h.calls if m=="open"],[0,1,2])
            self.assertTrue(all(f.closed for f in (h.proc.stdin,h.proc.stdout,h.proc.stderr)))
            h.proc.kill.assert_not_called()
            h.watch.join.assert_called_once_with(2)
            h.reader.join.assert_called_once_with(2)

    def test_arra(self):
        rows,starts,times = map(list,zip(*[_case(i) for i in range(4)]))
        reports = batch(rows,starts,times,SMALL)
        self.assertEqual(next_floor(reports),4592)
        self.assertEqual(reports[0]["warnings"],(False,True))
        self.assertEqual(batch(rows,starts,times,LARGE,4592),reports)
        self.assertRaises(ValueError,batch,rows,starts,times,LARGE,5001)
        self.assertRaises(ValueError,batch,rows,starts,times[:-1],SMALL)
        self.assertRaises(ValueError,batch,rows[1:]+rows[:1],starts,times,SMALL)
        self.assertRaises(ValueError,next_floor,reports[:-1])
        self.assertEqual(high_floor(2712.59),5630)
        self.assertGreater(high_floor(2814),5630)
        self.assertRaises(ValueError,pilot_floor,2813,[1200,2700])

    def test_stops(self):
        r,s,t = _case(1)
        for k,value in (("cpuFallbacks",1),("cacheHits",1),("exitCode",1),("first",1001),
                        ("gapMs",1000.01),("shared",2049),("free",1535),("directmlInferences",2),
                        ("unload",[[0,5],[1,10]]),("states",[False]*9),("rounds",r["rounds"][:2]),
                        ("verified",dict(r["verified"],icc=False)),("windows",r["windows"][:-1])):
            self.assertRaises(ValueError,host,dict(r,**{k:value}),s,t)
        for ms in (0,False,10000,float("nan")):
            self.assertRaises(ValueError,host,r,s,dict(t,shutdownMs=ms))
        self.assertRaises(ValueError,host,r,dict(s,helloMs=4),t)
        self.assertRaises(ValueError,host,r,s,dict(t,export_frame=dict(t["export_frame"],print=241)))
