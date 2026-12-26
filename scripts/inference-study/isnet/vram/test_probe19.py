import unittest
from unittest.mock import Mock

from ladder import HERE, read
import probe19 as p
import test_oracle19 as q


class TestProbe(unittest.TestCase):
    def test_retry(self):
        for code in ("empty buffer","buffer resize limit"):
            src = Mock()
            log = {"retries":0}
            src.read_array.side_effect = [({},code),({"instance":0},None)]
            self.assertEqual(p.array(src,"use",log),{"instance":0})
            self.assertEqual(log,{"retries":1})
            src.collect.assert_not_called()
        src.read_array.side_effect = [({},"empty buffer"),({},"empty buffer")]
        self.assertRaises(ValueError,p.array,src,"use",log)
        self.assertEqual(log["fault"],["use","resize"])
        src.read_array.side_effect = [({},"PDH_STATUS 0xc0000bb8")]
        self.assertRaises(ValueError,p.array,src,"use",log)
        self.assertEqual(log["fault"],["use","0xc0000bb8"])

    def test_history(self):
        old = read(HERE/"dir18.json")["vk37-1"]["trace"]["panels"]
        r = q.summarize(old[0]["samples"])
        self.assertEqual((r["high"],r["votes"],r["engine"]),(6,{},None))
        self.assertIn(101,[i for i,kinds in r["overflow"]])
        self.assertEqual(len(q.summarize(old[1]["samples"])["jumps"]),2)

    def test_splits(self):
        self.assertEqual([p.group(n+".exe") for n in ("msedge","msedgewebview2","orca","code")],
                         [1,2,5,6])
        keys = [(0,i,"3d",i) for i in (1,2)]
        sample, side = p.panel({1:99,2:10},{1:5,2:15},dict(zip(keys,[65,30])),
                               dict(zip(keys,[6500000,12000000])),dict.fromkeys(keys,0),1,lambda pid:pid)
        self.assertEqual(sample["memory"][1],[109,20,2])
        self.assertEqual(q.details([sample],[side]),1)
        side["detail"][1][0] -= 1
        self.assertRaises(ValueError,q.details,[sample],[side])

    def test_controls(self):
        import results19 as r
        controls = read(HERE/"controls19.json")
        self.assertEqual([x["high"] for x in r.controls(controls)],[0,0])
        panel = controls[0]["panel"]
        self.assertEqual(len(r.diagnostics(panel,False)),24)
        self.assertRaises(ValueError,r.diagnostics,panel,True)
        self.assertRaises(ValueError,r.controls,controls[::-1])

    def test_three_opens(self):
        from clocks19 import startup
        from time import perf_counter

        class Host:
            def __init__(self):
                self.start = perf_counter()-.01
                self.calls = 0

            def rpc(self,method):
                self.calls += 1
                return self.calls

        log = []
        with startup(Host,log):
            host = Host()
            for i in range(3):
                self.assertEqual(host.rpc("hello"),1+i*2)
                self.assertEqual(host.rpc("open"),2+i*2)
                if i==0:
                    original = log[0].copy()
                self.assertEqual(log,[original])
        self.assertGreaterEqual(log[0]["helloMs"],log[0]["constructorMs"])
