"""Offline rejection cases for same-adapter readings and complete campaign receipts."""
from copy import deepcopy
import unittest

from ladder import HERE, read
import load16 as meter
import results16 as results


def node(pid, card, engine, kind="3D"):
    return f"pid_{pid}_luid_0x00000000_0x{card:08x}_phys_0_eng_{engine}_engtype_{kind}"


class Diagnostic(unittest.TestCase):
    def test_nodes(self):
        def combine(values):
            one = meter.join(values,1)
            return meter.summarize(one,{k:x*100000 for k,x in one.items()},
                                   dict.fromkeys(one,0),1,lambda _: "other")
        keys = {node(1,1,1):9,node(1,1,2):9,node(1,2,1):99}
        result = combine(keys)
        self.assertEqual(result["busy"],9)
        self.assertFalse(result["unique"])
        keys[node(2,1,1)] = 8
        result = combine(keys)
        self.assertEqual((result["busy"],result["delta"],result["largest"]),(17,17,9))
        self.assertTrue(result["unique"])
        self.assertRaises(ValueError, combine, {node(2,2,1):7})
        self.assertRaises(ValueError, combine, dict(keys, **{node(1,1,1).upper():9}))

    def test_churn(self):
        one = (0,1,"3d",1)
        two = (0,1,"3d",2)
        def run(values):
            return meter.summarize({one:20},{one:2000000},values,1,lambda _: "other")
        self.assertEqual(run({one:0,two:20})["unmatched"],1)
        self.assertRaises(ValueError, run,{one:2000001})
        self.assertRaises(ValueError, run,{two:20})

    def test_panel(self):
        rows = read(HERE/"load16.json")
        self.assertEqual(results.panel(rows)["association"],dict(high=0,winner=None,votes={}))
        for field,value in (("role","A"),("cpu",-1),("free",4506),("index",True),("stamp",0)):
            bad = deepcopy(rows)
            bad[6][field]=value
            self.assertRaises(ValueError,results.panel,bad)
        for field,value in (("group","path"),("interval",10),("unmatched",-1),("pid",1)):
            bad = deepcopy(rows)
            bad[6]["panel"][field]=value
            self.assertRaises(ValueError,results.panel,bad)


    def test_reader(self):
        import sampler16
        def fixture():
            rows = []
            for i in range(96):
                role = meter.ORDER[i//12]
                p = dict(kind="3d",group="other",busy=15,delta=15,largest=10,unique=True,
                         unmatched=int(i>=3),byType=[15]+[0]*6,interval=1,skew=.001)
                rows.append(dict(i=i,role=role,stamp=i+1,free=5000,gpu=15 if i<6 else 0,
                                 temp=60,cpu=12,mhz=700,mw=21000,panel=p,cpuNs=0,wallNs=100,
                                 cli=[5000,1,60] if role=="B" else None))
            return rows
        rows = fixture()
        self.assertIsNone(sampler16.replay(rows)["A"]["winner"])
        rows[3]["panel"]["unmatched"] = 0
        self.assertEqual(sampler16.replay(rows)["A"]["winner"],"3d")
        for key,value in (("cli",[5000,0,50]),("stamp",4.1),("mw",None),("mhz",0)):
            bad = fixture()
            bad[3][key] = value
            self.assertRaises(ValueError,sampler16.replay,bad)
        for key,value in (("byType",[15,15]+[0]*5),("delta",101),("busy",True),
                          ("interval",3),("skew",-.002)):
            bad = fixture()
            bad[1]["panel"][key] = value
            self.assertRaises(ValueError,sampler16.validate_read,bad[1]["panel"],750,21000)
            self.assertRaises(ValueError,sampler16.replay,bad)
        rows[0]["panel"]["unique"]=False
        self.assertIsNone(sampler16.replay(rows)["A"]["winner"])
        rows[0]["panel"].update(unique=True,busy=0,delta=0,largest=0,byType=[0]*7)
        self.assertIsNone(sampler16.replay(rows)["A"]["winner"])


class Campaign(unittest.TestCase):
    def test_native_samples(self):
        import sampler16
        r = sampler16.replay(read(HERE/"sampler16.json"))
        self.assertEqual((r["A"]["high"],r["B"]["high"]),(0,1))
        self.assertEqual(r["difference"],[0,0.,0])
        self.assertEqual(results.panel(read(HERE/"adjacent16.json"))["association"]["high"],0)

    def test_campaign(self):
        bundle = read(HERE/"dir16.json")
        report = results.replay(bundle)
        self.assertTrue(report["aa24-3"]["holdout"]["reproduced"])
        self.assertEqual(report["aa24-1"]["bounds"]["limits"],(2373,1240,0))
        self.assertEqual(report["aa24-3"]["bounds"]["limits"],(1323,885,0))
        for phase in ("aa24-1","aa24-3"):
            self.assertFalse(report[phase]["bounds"]["within_fixed"])
        for effect in report["life24-1"]["changes"]["R-B"]:
            self.assertAlmostEqual(effect[5],-1081.4805)
        for effect in report["run15-1"]["changes"]["S-F"]:
            self.assertLess(effect[3],-500)
        self.assertEqual(report["api15-1"]["accepted"],8)
        for key in bundle:
            self.assertRaises(ValueError,results.replay,{k:v for k,v in bundle.items() if k!=key})
        self.assertRaises(ValueError,results.replay,dict(reversed(list(bundle.items()))))

    def test_mutations(self):
        bundle = read(HERE/"dir16.json")
        duplicate = deepcopy(bundle)
        held = duplicate["aa24-3"]
        for series in (held["data"]["entries"],held["checks"],held["registered"],held["notes"]):
            series[3] = deepcopy(series[2])
        with self.assertRaisesRegex(ValueError,"duplicate A/A host"):
            results.replay(duplicate)
        seen = set()
        results.aa(bundle["aa24-1"], seen)
        with self.assertRaisesRegex(ValueError,"duplicate A/A host"):
            results.aa(deepcopy(bundle["aa24-1"]), seen)
        for key,fields,value in (
                ("aa24-3",("receipt",0),1),
                ("aa24-3",("data","entries",1,"entry","sample","row","cacheHits"),1),
                ("life24-1",("data","entries",1,"unload",0,0),0),
                ("life24-1",("data","entries",2,"states",4),True),
                ("life24-1",("data","entries",0,"windows",1,1),540),
                ("life24-1",("data","entries",1,"rounds",1,"maskMs"),.01),
                ("life24-1",("data","entries",1,"exportPeak"),1),
                ("life24-1",("data","entries",2,"renderPeak"),1),
                ("life24-1",("data","entries",1,"rounds",0,"peak"),1),
                ("life24-1",("data","entries",1,"segments",1,1),1000),
                ("life24-1",("data","match"),1),
                ("api15-1",("data","entries",1,"arms",0,"step"),False),
                ("api15-1",("data","entries",1,"sample","adapters"),True),
                ("run15-1",("data","entries",1,"arms",1,"events","calls"),[]),
                ("run15-1",("data","entries",1,"arms",1,"events","dml"),[]),
                ("run15-1",("data","entries",1,"arms",0,"events"),{})):
            with self.subTest(key=key,path=fields):
                p = deepcopy(bundle)
                obj = p[key]
                for part in fields[:-1]:
                    obj = obj[part]
                obj[fields[-1]] = value
                self.assertRaises(ValueError,results.replay,p)


    def test_qualified_tier(self):
        bundle = read(HERE/"dir16.json")
        for key,p in bundle.items():
            if not key.startswith("vk") or p["data"]["state"]!="passed":
                continue
            side = int(key.split("-")[0][2:])
            self.assertEqual(results.tier(p,side)["accepted"],12)
            for path,value in (
                    (("boundaries",4,1),0),
                    (("boundaries",5,3,0,0),97),
                    (("data","entries",1,"row","sample","free"),1535),
                    (("data","entries",0,"stats","submissions"),2),
                    (("data","entries",1,"exact"),1),
                    (("data","caps","max_storage_buffer_range"),12*side**2-1),
                    (("data","entries",2,"row","submitMs"),1)):
                bad = deepcopy(p)
                subject = bad
                for k in path[:-1]:
                    subject = subject[k]
                subject[path[-1]]=value
                self.assertRaises(ValueError,results.tier,bad,side)
            bad = deepcopy(p)
            bad["data"]["entries"][6:] = bad["data"]["entries"][:6]
            self.assertRaises(ValueError,results.tier,bad,side)
