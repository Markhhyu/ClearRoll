"""Offline clock, eligibility and strict placement controls."""
from copy import deepcopy
import unittest
import struct

import api15
import infer15
import life15
from ladder import HERE, read
import results15 as r


def timing(count, holes):
    t = 0
    result = [0, 0]
    for i in range(count):
        if i not in holes:
            t += 1_000_000
        result.extend([t, 0])
    return result


class Evidence(unittest.TestCase):
    def test_cadence(self):
        ticks = [77_117_800]+[90_000_000]*30
        self.assertEqual(r.integrity(ticks, [], 31, 80, 90, 3), dict(short=1, warning=False))
        self.assertTrue(r.integrity(ticks+[80_000_000], [3,4], 30, 1000, 270, 4)["warning"])
        for detail in (([], 30, 100, 90, 3), ([], 31, 1000.01, 90, 3),
                       ([], 31, 100, 89, 3), ([30], 30, 100, 90, 1)):
            self.assertRaises(ValueError, r.integrity, ticks, *detail)
        for bad in (0, -1, 1_000_000_001, True):
            self.assertRaises(ValueError, r.integrity, [bad]+ticks[1:], [], 31, 100, 90, 4)

    def test_calibration(self):
        old = r.historical()
        self.assertEqual(r.environment(old)["longest"][-1], max(r.clocks(old)[1]))
        limits = r.independent.calibration(*r.clocks(old))
        self.assertEqual(limits["limits"], (5937,4165,0))
        self.assertEqual(life15.ORDER, r.independent.HOSTS)
        self.assertEqual(life15.STATES, r.independent.LOADED)

    def test_rebuild(self):
        for role, first, second in (("F",{2},{2}), ("E",{2},{0,2}),
                                    ("N",set(),{0}), ("K",set(),{0,2})):
            for step, skip in enumerate([first,second,first]):
                api15.split(timing(8, skip), role, step)
                self.assertRaises(ValueError, api15.split, timing(8, skip|{4}), role, step)
        for role in "FS":
            for step, skip in enumerate(([{6},{0,1},set()] if role == "S" else [set()]*3)):
                infer15.intervals(timing(7, skip), role, step)
                self.assertRaises(ValueError, infer15.intervals, timing(7, skip|{3}), role, step)
        self.assertRaises(ValueError, infer15.intervals, timing(7,{0,1}), "S", 2)
        self.assertRaises(ValueError, api15.split, timing(8,{0,2}), "K", 2)

    def test_source(self):
        base = (HERE/"session15.cpp").read_text(encoding="utf8")
        block = (HERE/"run15.inc").read_text(encoding="utf8")
        text = infer15.source(base, block)
        self.assertEqual(text.count("api->Run("), 1)
        self.assertIn("session.disable_cpu_ep_fallback", text)
        self.assertIn("GetSessionConfigEntry", text)
        self.assertRaises(ValueError, infer15.source, base+base, block)

    def test_process_types(self):
        entry = read(HERE/"dir15.json")["api15-1"]["excluded"][0]
        self.assertEqual(len(r.sessions(entry, "F", False)["rows"]),3)
        level = entry["sample"]["preflightFree"]
        limit = deepcopy(entry)
        limit["sample"]["preflightFree"] = level-256
        self.assertEqual(len(r.sessions(limit, "F", False)["rows"]),3)
        for field,value in (("adapters", True), ("preflightFree", level-257), ("samples", True)):
            changed = deepcopy(entry)
            changed["sample"][field] = value
            self.assertRaises(ValueError, r.sessions, changed, "F", False)
        entry["arms"][0]["step"] = False
        self.assertRaises(ValueError, r.sessions, entry, "F", False)

    def test_placement(self):
        def event(t, dt, name):
            return dict(pid=12, ph="X", cat="Session", name=name, ts=t, dur=dt)
        data = [event(0,10,"model_loading_uri"),event(11,300,"session_initialization")]
        for t in (400,600):
            data += [dict(event(t+3,50,"DmlFusedNode_kernel_time"),cat="Node",
                          args=dict(op_name="DmlFusedNode",provider="DmlExecutionProvider",
                                    node_index="0")),event(t,80,"model_run")]
        def verify(records):
            return infer15.profile(records, 12, 320_000, [90_000]*2)
        self.assertEqual(len(verify(data)["calls"]), 2)
        for index, key, value in ((0,"pid",13),(3,"ts",3999),(4,"ts",403),(5,"dur",100)):
            bad = deepcopy(data)
            bad[index][key] = value
            self.assertRaises(ValueError, verify, bad)
        for field, value in (("provider","CPUExecutionProvider"),("node_index","1"),("op_name","Identity")):
            bad = deepcopy(data)
            bad[4]["args"][field] = value
            self.assertRaises(ValueError, verify, bad)
        self.assertRaises(ValueError, verify, data[:-1])
        bad = deepcopy(data)
        bad[2]["name"] = "DmlFusedNode_fence_before"
        self.assertRaises(ValueError, verify, bad)

    def test_mask(self):
        for value in (-0.0, float("inf"), float("nan")):
            self.assertRaises(ValueError, infer15.check_plane, struct.pack("<ff",0,value)*524288)
        infer15.check_plane(struct.pack("<ff",0,1)*524288)

    def test_wait_windows(self):
        import wait15
        self.assertEqual(wait15.validate(read(HERE/"wait15.json"))["count"],128)
        blocks = []
        for i in range(8):
            t = i*2_000_000_000
            rows = [[t+80_000_000*j, t+80_000_000*(j+1), 0, 0, False] for j in range(16)]
            blocks.append([t,rows,t+1_280_000_001,[1_280_000_000,0,1]])
        self.assertEqual(wait15.validate(blocks)["cycle"]["early"],0)
        for k, v in ((0, -1), (1, 2.0), (2, -1), (3, 500000000), (4, True)):
            bad = deepcopy(blocks)
            bad[0][1][0][k] = v
            self.assertRaises(ValueError,wait15.validate,bad)
        bad = deepcopy(blocks)
        bad[0][3][0] -= 1
        self.assertRaises(ValueError,wait15.validate,bad)
        blocks[0][1].pop()
        self.assertRaises(ValueError,wait15.validate,blocks)

    def test_reference(self):
        rows = read(HERE/"reference15.json")
        self.assertEqual(r.references(rows),49_545_216)
        self.assertRaises(ValueError,r.references,rows[:6])
        for i,x in ((1,1),(2,True),(3,45),(4,13)):
            bad = deepcopy(rows)
            bad[-1][i] = x
            self.assertRaises(ValueError,r.references,bad)

    def test_campaign(self):
        packet = read(HERE/"dir15.json")
        for bad in ({}, dict(reversed(list(packet.items()))), dict(packet, unknown=packet["aa24-1"])):
            self.assertRaises(ValueError,r.replay,bad)
        for label in packet:
            self.assertRaises(ValueError,r.replay,{k:p for k,p in packet.items() if k != label})
        fake = deepcopy(packet["life24-1"])
        self.assertEqual(r.blocked(fake, "eligible")["stop"], "locked load")
        fake["data"]["batch"] = "vk1024-1"
        self.assertRaises(ValueError,r.blocked,fake,"eligible")
        fake["data"]["batch"] = "life24-1"
        fake["data"]["checks"][0][2] = fake["checks"][0]["regular"][0][2] = 35
        self.assertRaises(ValueError,r.blocked,fake,"eligible")
        found = r.replay(packet)
        self.assertEqual(sum(row["accepted"] for row in found.values()),12)
        self.assertEqual(found["vk1024-1"]["stop"],"handoff")
        self.assertEqual(found["api15-1"]["accepted"],0)
        self.assertEqual(len(found["api15-1"]["excluded"]["rows"]),3)
        for pair in found["vk512-2"]["differences"]:
            self.assertAlmostEqual(pair["P128-H128"][0],27.87890625,places=5)
            self.assertAlmostEqual(pair["P96-H96"][0],21.1328125,places=5)

    def test_admission(self):
        packet = read(HERE/"dir15.json")
        records = r.replay(packet)
        self.assertEqual(records["life24-1"]["stop"],"locked load")
        self.assertEqual(records["run15-1"]["spread"],301)
        self.assertTrue(records["vk512-1"]["resource"])
        for label, fields, bad in (
                ("aa24-1", ("receipt",0), 1),
                ("aa24-1", ("data","hosts"), 1),
                ("aa24-2", ("receipt",0), packet["aa24-1"]["receipt"][2]+59*r.NS),
                ("aa24-3", ("binding","logical"), 1),
                ("vk512-1", ("data","dense",0,2), 1000),
                ("life24-1", ("site",0,1), 13),
                ("run15-1", ("data","low"), 6003),
                ("run15-1", ("site",2,0), "stable"),
                ("run15-1", ("checks",0,"regular",3,1), 6003),
                ("vk512-2", ("boundaries",7,3,1,0), 193),
                ("vk512-2", ("data","entries",1,"stats","barriers"),18),
                ("vk512-2", ("data","entries",1,"row","sample","adapters"),True),
                ("vk512-2", ("data","entries",2,"exact"),1),
                ("api15-1", ("data","done"),1),
                ("api15-1", ("excluded",0,"arms",0,"step"),False),
                ("api15-1", ("excluded",0,"arms",0,"events",1,1),9999999),
                ("api15-1", ("checks",1,"interim",19,2),7000000000),
                ("vk1024-1", ("data","state"),"unadmitted"),
                ("vk1024-1", ("site",1,1),144),
                ("life24-1", ("data","clean"), False)):
            copy = deepcopy(packet)
            row = copy[label]
            for k in fields[:-1]:
                row = row[k]
            row[fields[-1]] = bad
            self.assertRaises(ValueError, r.replay, copy)
        bad = deepcopy(packet)
        p = bad["life24-1"]
        p["receipt"][2] = p["receipt"][1]+p["lead"]["rows"][-1][0]+p["handoff"]["rows"][-1][0]
        self.assertRaises(ValueError, r.replay, bad)
