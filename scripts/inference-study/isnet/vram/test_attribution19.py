"""DIR-19 point-local counter diagnostics. Only anonymous aggregates.

No identifiers, raw instance rows, files, clocks or device access. An
overflow is a diagnostic failure, not utilization. A point-local link is
neither an identity across reads nor evidence about causation. Never use
this extra window for admission, threshold changes, or engine voting.
"""
from collections import Counter
from copy import deepcopy
from fractions import Fraction
import unittest

from test_dir09_oracle import check, number
import test_oracle19 as prior


MIB = 1 << 20
NODE = {"kind","winner","count","rate","ticks","over","link"}
LINK = ("unknown","absent","normal","rate","ticks","both")
TOL = Fraction(2,1000)


def _groups(rows, length, total):
    check(type(rows) is list and len(rows)==length, "anonymous categories")
    for row in rows:
        check(type(row) is list and len(row)==3, "memory row")
        a,b,n = [number(v,0,2**50,True) for v in row]
        check(bool(a or b)==bool(n), "nonempty group")
    check(list(map(sum,zip(*rows,strict=True)))==total, "memory reconciliation")


def _memory(side, parts, ranks, large):
    _groups(parts,15,side["detail"][13])
    check(set(ranks)=={"sizes","own","parent"}, "coarse labels")
    for k in ranks:
        _groups(ranks[k],5 if k=="sizes" else 13,parts[14])
    sizes = ranks["sizes"]
    for (x,_,n),lo,hi in zip(sizes,(0,64,256,512,1024),(64,256,512,1024,2**31),strict=True):
        check(n==0 or lo*n*MIB<=x<hi*n*MIB,"size range")
    _groups(large,16,sizes[-1])
    check(all(x>=n*1024*MIB for x,_,n in large),"large class")
    return sizes[-1][-1]


def _decimal(v):
    return Fraction(str(number(v,0,10**50)))


def _point(s, side, nodes, unique):
    """Validate winner agreement, nonwinning overflows, instance bounds,
    and whether a unique large item is eligible for a point-local match.
    The coarse rates have four-decimal per-category rounding. All decisions
    about the supplementary totals use the unrounded node values.
    """
    check(type(nodes) is list and len(nodes)==side["invalidNodes"], "all invalid nodes")
    winners = {}
    for rec in nodes:
        check(type(rec) is dict and set(rec)==NODE, "node schema")
        k = rec["kind"]
        check(k in prior.TYPES and type(rec["winner"]) is bool, "kind")
        old = s["engines"][prior.TYPES.index(k)]
        check(old is not None, "unobserved type")
        a,b = _decimal(rec["rate"]),_decimal(rec["ticks"])
        check(max(a,b)>100, "not over limit")
        rate = sum(map(_decimal,old[:5]))
        if rec["winner"]:
            check(k not in winners and abs(a-rate)<=TOL and abs(b-_decimal(old[5]))<=TOL,
                  "winning node")
            winners[k] = a
        else:
            check(a<=rate+TOL, "hidden higher rate")
        n = number(rec["count"],1,10**6,True)
        over = rec["over"]
        check(type(over) is list and len(over)==3,"exclusive counts")
        r,t,both = [number(x,0,n,True) for x in over]
        check(r+t+both<=n,"double count")
        for value,count in ((a,r+both),(b,t+both)):
            check(value>100*count if count else value<=100*n, "instance bounds")
        link = rec["link"]
        check(link in LINK and (link=="unknown")==bool(s["missing"] or not unique),
              "unresolved")
        available = {"rate":r,"ticks":t,"both":both,"normal":n-sum(over)}
        if link in available:
            check(available[link]>0, "incompatible match")
    for k,row in zip(prior.TYPES,s["engines"],strict=True):
        if row is None:
            continue
        others = [_decimal(x["rate"]) for x in nodes if x["kind"]==k and not x["winner"]]
        if k in winners:
            check(all(v<=winners[k] for v in others) and
                  1+others.count(winners[k])<=row[6], "winner ties")
        else:
            check(max(sum(map(_decimal,row[:5])),_decimal(row[5]))<=100+TOL
                  and all(v<=100 for v in others), "missing overflow winner")


def audit(panel,parts,annotations,extra):
    """One 24-point gate. Require two independently reviewed gates before
    describing a repeated pattern. Counts refer to nodes unless named points.
    Repeated links within one point contribute once to each linkPoints bin.
    """
    check(panel["closed"] is True and "fault" not in panel, "query close")
    number(panel["retries"],0,97,True)
    samples,side = panel["samples"],panel["side"]
    invalid = prior.details(samples,side)
    result = prior.probe(samples,invalid)
    check(len(parts)==len(annotations)==len(extra)==24, "coverage")
    metrics = Counter()
    kinds,links,matched = Counter(),Counter(),Counter()
    for s,detail,p,a,e in zip(samples,side,parts,annotations,extra,strict=True):
        check(s["stage"]=="baseline", "control only")
        free,gpu,temp,ac,disk,clear,cpu = s["source"]
        check(ac is disk is clear is True,"safety")
        number(free,1536,8192,True)
        number(gpu,0,100,True)
        number(temp,1,84,True)
        number(cpu,0,100)
        check(type(e) is dict and set(e)=={"large","nodes"},"anonymous only")
        unique = _memory(detail,p,a,e["large"])==1
        nodes = e["nodes"]
        _point(s,detail,nodes,unique)
        metrics["uniqueLargePoints"] += unique
        metrics["invalidPoints"] += bool(nodes)
        metrics["completeInvalidPoints"] += bool(nodes) and not s["missing"]
        matched.update(set(n["link"] for n in nodes))
        for node in nodes:
            kinds[node["kind"]] += 1
            links[node["link"]] += 1
            r,t,both = node["over"]
            a,b = node["rate"]>100,node["ticks"]>100
            metrics["winners"] += node["winner"]
            metrics["nodeBoth"] += a and b
            metrics["singleRate"] += bool(r or both)
            metrics["singleTicks"] += bool(t or both)
            metrics["sameBoth"] += bool(both)
            metrics["splitBoth"] += bool(r and t and not both)
            metrics["sumOnly"] += not (r or t or both)
            metrics["rateSumOnly"] += a and not (r or both)
            metrics["ticksSumOnly"] += b and not (t or both)
    check(not invalid or (result["engine"] is None and not result["votes"]), "no votes")
    fields = ("uniqueLargePoints invalidPoints completeInvalidPoints winners nodeBoth singleRate "
              "singleTicks sameBoth splitBoth sumOnly rateSumOnly ticksSumOnly").split()
    return dict(n=24,high=result["high"],missing=len(result["incomplete"]),nodes=invalid,
                kinds=dict(kinds),link=dict(links),linkPoints=dict(matched),
                **{k:metrics[k] for k in fields})


def _fixture():
    def cells(n, index):
        rows = [[0,0,0] for _ in range(n)]
        rows[index] = [1024*MIB,4096,1]
        return rows

    samples = prior._samples()
    sides,parts,annotations,extra = [],[],[],[]
    for s in samples:
        s.update(stage="baseline",source=[5000,0,55,True,True,True,5],
                 gpu=0,memory=cells(5,4),engines=[[0,0,0,0,40,40,1]]+[None]*6)
        sides.append(dict(detail=cells(15,13),detailEngines=[[0]*13+[40,0]]+[None]*6,
                          invalidNodes=0))
        parts.append(cells(15,14))
        annotations.append(dict(sizes=cells(5,4),own=cells(13,0),parent=cells(13,0)))
        extra.append(dict(large=cells(16,15),nodes=[]))
    panel = dict(samples=samples,side=sides,closed=True,retries=0)
    return panel,parts,annotations,extra


def _insert(data,i,rate,ticks,over,link,count=2,winner=True):
    panel,_,_,extra = data
    if winner:
        panel["samples"][i]["engines"][0] = [0,0,0,0,round(rate,4),round(ticks,4),1]
        panel["side"][i]["detailEngines"][0][13] = round(rate,4)
    panel["side"][i]["invalidNodes"] += 1
    extra[i]["nodes"].append(dict(kind="3d",winner=winner,count=count,rate=rate,
                                  ticks=ticks,over=over,link=link))


class Attribution19(unittest.TestCase):
    def test_mechanisms(self):
        data = _fixture()
        _insert(data,0,150,150,[0,0,1],"both")
        _insert(data,1,150,150,[1,1,0],"ticks")
        _insert(data,2,150,150,[0,0,0],"normal")
        _insert(data,3,150,100,[1,0,0],"rate")
        _insert(data,4,100,150,[0,1,0],"absent")
        _insert(data,5,100.00001,100,[1,0,0],"normal")
        _insert(data,6,100,180,[0,1,0],"unknown")
        data[0]["samples"][6]["missing"] = 1
        # A second node of the same type below the winning rate.
        _insert(data,0,80,120,[0,1,0],"absent",winner=False)
        out = audit(*data)
        self.assertEqual((out["nodes"],out["winners"],out["invalidPoints"]),(8,7,7))
        self.assertEqual((out["sameBoth"],out["splitBoth"],out["sumOnly"]),(1,1,1))
        self.assertEqual((out["link"]["both"],out["link"]["unknown"]),(1,1))
        self.assertEqual(out["completeInvalidPoints"],6)

    def test_no_false_match(self):
        data = _fixture()
        _insert(data,0,175,160,[1,1,0],"rate")
        self.assertEqual(audit(*data)["splitBoth"],1)
        for field,value in (("link","both"),("link","unknown"),("link","normal"),
                            ("count",1),("winner",1),("winner",False),("kind","copy"),
                            ("rate",100),("ticks",float("nan")),("over",[2,0,0]),
                            ("over",[True,0,0]),("unrequested",0)):
            bad = deepcopy(data)
            bad[3][0]["nodes"][0][field] = value
            self.assertRaises(ValueError,audit,*bad)
        data[0]["samples"][0]["missing"] = 1
        self.assertRaises(ValueError,audit,*data)
        data[3][0]["nodes"][0]["link"] = "unknown"
        self.assertEqual(audit(*data)["completeInvalidPoints"],0)

    def test_cutoffs_and_missing_rows(self):
        data = _fixture()
        self.assertEqual(audit(*data)["nodes"],0)
        for i in (1,2,3):
            bad = deepcopy(data)
            bad[i].pop()
            self.assertRaises(ValueError,audit,*bad)
        for rate,ticks,over in ((100,100,[0,0,0]), (200,101,[2,0,0]), (201,130,[0,0,0])):
            bad = deepcopy(data)
            _insert(bad,0,rate,ticks,over,"absent")
            self.assertRaises(ValueError,audit,*bad)
        _insert(data,0,180,180,[0,0,1],"both")
        for bad in (dict(nodes=[]),dict(large=[[0,0,0]]*16),dict(extra=[])):
            edited = deepcopy(data)
            edited[3][0].update(bad)
            self.assertRaises(ValueError,audit,*edited)
        data[0]["samples"][0]["source"][3] = False
        self.assertRaises(ValueError,audit,*data)

    def test_no_unique_large(self):
        for n in (0,2):
            data = _fixture()
            panel,parts,labels,extra = data
            amount = [n*1024*MIB,0,n]
            panel["samples"][0]["memory"][4] = amount
            panel["side"][0]["detail"][13] = amount
            parts[0][14] = amount
            for k,j in (("sizes",4),("own",0),("parent",0)):
                labels[0][k][j] = amount
            extra[0]["large"][15] = amount
            _insert(data,0,115,120,[0,0,1],"both")
            self.assertRaises(ValueError,audit,*data)
            extra[0]["nodes"][0]["link"] = "unknown"
            self.assertEqual(audit(*data)["uniqueLargePoints"],23)
