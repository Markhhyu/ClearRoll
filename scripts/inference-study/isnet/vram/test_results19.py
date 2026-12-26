"""Offline only. Mutating anonymous records never launches a child."""
from copy import deepcopy
import unittest

import results19 as r
import vulkan19
from ladder import HERE,read


class TestResults19(unittest.TestCase):
    def test_hooks(self):
        for name in ("iir18","iir19"):
            source = (HERE/name/(name+"_vulkan.cpp")).read_text(encoding="utf8")
            built = vulkan19.instrument(source)
            self.assertEqual(built.count("origin19=std::chrono::steady_clock::now()"),1)
            self.assertEqual(built.count("deviceStart19=elapsed19()"),1)
            self.assertEqual(built.count("firstAllocation19=elapsed19()"),1)
            self.assertEqual(built.count("startup_ms"),1)
            self.assertRaises(ValueError,vulkan19.instrument,source+source)

    def test_trials(self):
        docs = read(HERE/"full19.json")
        self.assertEqual([x["delta"] for x in r.full(docs)],[0,28])
        for field in ("owned","passed","sameVersion"):
            self.assertRaises(ValueError,r.full,[docs[0],dict(docs[1],**{field:False})])
        docs[1]["panels"][1]["samples"][1]["source"][0] += 1
        self.assertRaises(ValueError,r.full,docs)

    def test_apps(self):
        import detail19
        import ranks19
        for record in read(HERE/"detail19.json"):
            assert record["hosts"]==0 and record["passed"] is True
            detail19.verify(record["panel"],record["parts"])
            record["parts"][-1][0][0]+=1
            self.assertRaises(ValueError,detail19.verify,record["panel"],record["parts"])
        self.assertEqual(detail19.classify("tim.exe"),3)
        self.assertNotEqual(detail19.classify("runtime.exe"),3)
        self.assertEqual(detail19.classify("lmstudio.exe"),12)
        self.assertEqual(ranks19.family("msedge.exe"),6)

    def test_stop(self):
        data = read(HERE/"dir19.json")["ar12-1"]
        self.assertEqual(r.campaign({"ar12-1":data})["ar12-1"]["accepted"],0)
        for key,value in (("hosts",0),("done",1),("low",1535),("reason","load")):
            bad = deepcopy(data)
            bad["data"][key] = value
            self.assertRaises(ValueError,r.campaign,{"ar12-1":bad})
        self.assertEqual(r.budget({}),(2813,5630))


    def test_nested_capture(self):
        from unittest.mock import patch
        import ranks19, detail19, probe19

        def fake(pids, bins):
            result = {}
            for p in sorted(pids, reverse=True):
                result[p] = probe19.group("unrecognized.exe")
                bins[p] = (1, 3)
            return result

        mib = 2**20
        dedicated = {i:x*mib for i,x in enumerate([0,64,256,512,1024])}
        shared = {i:9 for i in dedicated}
        parts, annotations = [], []
        engine = (0,1,probe19.load16.TYPES[0],1)
        with patch.object(ranks19,"snapshot",fake), ranks19.ranked(annotations), detail19.refined(parts):
            groups = probe19.categories(set(dedicated))
            probe19.panel(dedicated, shared, {engine:1}, {engine:100000}, {engine:0}, 1., groups.get)
        self.assertEqual(parts[0][14],[1856*mib,45,5])
        self.assertEqual(annotations[0]["own"][1],parts[0][14])
        self.assertEqual(annotations[0]["parent"][3],parts[0][14])
        self.assertEqual(annotations[0]["sizes"],[[x,9,1] for x in dedicated.values()])


    def test_calibration_and_holdout(self):
        packets = read(HERE/"dir19.json")
        data = {k:packets[k] for k in ("aa24-1","idle","aa24-3")}
        report = r.campaign(data)
        self.assertEqual([k for k,v in report["aa24-3"]["holdout"].items() if v["reproduced"]],
                         ["prepare","total"])
        for field in ("reviewNs","frozenNs"):
            bad = deepcopy(data)
            bad["aa24-3"]["spacer"][field] = 0
            self.assertRaises(ValueError,r.campaign,bad)
        for field in ("timings","startup","panels"):
            bad = deepcopy(data)
            bad["aa24-3"]["trace"][field].pop()
            self.assertRaises(ValueError,r.campaign,bad)
        for field in ("constructorMs","helloMs"):
            bad = deepcopy(data)
            bad["aa24-1"]["trace"]["startup"][0][field] = 0
            self.assertRaises(ValueError,r.campaign,bad)

    def test_gpu_proofs(self):
        packets = read(HERE/"dir19.json")
        refs = r.prior.references(read(HERE/"refs18.json"))
        for label,packet in packets.items():
            if not label.startswith(("vk","stream")) or packet["data"]["state"]!="passed":
                continue
            stage = label.split("-")[0]
            self.assertEqual(r.tile(packet,stage,refs)["accepted"],6)
            for field in ("first","startup_ms","different","partial"):
                bad = deepcopy(packet)
                entries = bad["data"]["entries"]
                if field=="first":
                    entries[0]["row"]["first"] = 1001.
                elif field=="startup_ms":
                    entries[0]["stats"][field][0] = 1e7
                elif field=="different":
                    entries[1]["proof"][field] = 0
                else:
                    entries.pop()
                self.assertRaises(ValueError,r.tile,bad,stage,refs)


    def test_node_limits(self):
        def sample(rate,ticks):
            return dict(engines=[[rate,0,0,0,0,ticks,1]]+[None]*6)
        rows = [sample(100,100),sample(100.001,100),sample(0,101),sample(103,102)]
        self.assertEqual(r.node_limits(rows),{"3d":dict(rateOnly=1,ticksOnly=1,both=1,
                                                      maxRate=103.,maxTicks=102.)})

    def test_required_tiers(self):
        packets = read(HERE/"dir19.json")
        refs = r.prior.references(read(HERE/"refs18.json"))
        gpu = {k:v for k,v in packets.items() if k.startswith(("vk","stream"))}
        self.assertEqual(list(gpu),["vk37-1","stream37-1","vk512-1","stream512-1"])
        self.assertEqual([s["accepted"] for s in r.campaign(gpu,refs).values()],[6]*4)
        for label in ("vk37-1","stream37-1"):
            self.assertRaises(ValueError,r.campaign,{k:v for k,v in gpu.items() if k!=label},refs)
        for variant in ("order","budget","implementation"):
            packet = deepcopy(gpu["stream512-1"])
            stats = packet["data"]["entries"][0]["stats"]
            if variant=="order":
                stats["timing"]["stream_wall_ms"] = stats["timing"]["elapsed_ms"]/2
            elif variant=="implementation":
                packet["data"]["entries"] = gpu["vk512-1"]["data"]["entries"]
            else:
                staging = stats["allocs"][-1]
                self.assertIs(staging["device_local"],False)
                staging["allocation_bytes"] = 4<<20
            self.assertRaises((ValueError,KeyError),r.tile,packet,"stream512",refs)

    def test_auxiliary_protection(self):
        for label in ("detail","ranks"):
            data = read(HERE/(label+"19.json"))
            ranked = label=="ranks"
            r.auxiliary(data,ranked)
            data[1]["panel"]["samples"][-1]["source"][3] = False
            self.assertRaises(ValueError,r.auxiliary,data,ranked)
