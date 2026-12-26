"""Replay checks for sealed experiments and independent holdouts."""
from copy import deepcopy
import unittest
from ladder import HERE, read
import results18 as replay


class Results18(unittest.TestCase):
    def test_fault(self):
        data = read(HERE/"target18.json")
        self.assertEqual(replay.target(data)["eligible"],0)
        for field,value in (("hosts",1),("required",5509),("state","passed"),
                            ("fault",dict(data["fault"],index=100))):
            self.assertRaises(ValueError,replay.target,dict(data,**{field:value}))

    def test_no_credit(self):
        packet = read(HERE/"dir18.json")["ar12-1"]
        def check(p):
            return replay.campaign({"ar12-1":p})["ar12-1"]["accepted"]
        self.assertEqual(check(packet),0)
        self.assertRaises(ValueError,check,dict(packet,site=[]))
        for key,value in (("hosts",0),("done",1),("clean",False),("entries",[])):
            bad = deepcopy(packet)
            bad["data"][key] = value
            self.assertRaises(ValueError,check,bad)

    def test_idle(self):
        for trace in read(HERE/"trial18.json").values():
            fake = dict(trace,owned=True,sameVersion=True)
            self.assertRaises(ValueError,replay.idle,dict(trace=fake,receipt=[0,1,10**12,0]),0)
        self.assertRaises(ValueError,replay.idle,dict(receipt=[10,11,10**12,0]),12)

    def test_interval(self):
        control = dict(kind="iq12",accepted=2,protected=True,released=True,
                       reviewed=True,sameVersion=True,complete=True)
        ticket = dict(label="iq12-1",after="aa24-1",check=control,frozenNs=11,reviewNs=25)
        records = {"aa24-1":dict(receipt=[0,1,10,0]),"iq12-1":dict(receipt=[12,13,24,0])}
        args = "aa24-1", {"iq12-1":dict(accepted=2)}, records, 30
        replay.interval(ticket,*args)
        for key,value in (("frozenNs",13),("reviewNs",31),("reviewNs",23),
                          ("check",dict(control,reviewed=False)),("label","old")):
            self.assertRaises(ValueError,replay.interval,dict(ticket,**{key:value}),*args)

    def test_host_and_tier_outcomes(self):
        packets = read(HERE/"dir18.json")
        report = replay.campaign(packets)
        self.assertEqual(list(report),["ar12-1","aa24-1","iq12-1","vk37-1"])
        self.assertEqual([r["accepted"] for r in report.values()],[0,0,2,0])
        self.assertEqual(report["vk37-1"]["spread"],300)
        self.assertEqual(report["iq12-1"]["warnings"],0)
        self.assertEqual(report["aa24-1"]["stop"],"registration")
        with self.assertRaises(ValueError):
            replay.diagnose(packets["vk37-1"]["trace"]["panels"][0])

        def bad(label, *edits):
            p = deepcopy(packets[label])
            for path,value in edits:
                item = p
                keys = path.split(".")
                for k in keys[:-1]:
                    item = item[int(k) if k.isdigit() else k]
                item[int(keys[-1]) if keys[-1].isdigit() else keys[-1]] = value
            with self.subTest(edits=edits), self.assertRaises(ValueError):
                replay.campaign({label:p})

        for path,value in (("fault.first.matched",False),("fault.first.before.no-instance",0),
                           ("fault.quarantine",True),("data.done",1),("data.pre",5600),
                           ("data.diagnostic.gapMs",0),("data.diagnostic.calibration",1)):
            bad("aa24-1",(path,value))
        bad("aa24-1",("fault.first.firstMs",1000),("data.diagnostic.registration",
            [1000,*packets["aa24-1"]["data"]["diagnostic"]["registration"][1:]]))
        for next_key in ("aa24-2","aa24-3"):
            trial = deepcopy(packets["aa24-1"])
            trial["data"]["batch"] = trial["trace"]["label"] = next_key
            trial["receipt"] = [10**14,10**14+1,10**15,1]
            trial["spacer"] = {}
            self.assertRaises(ValueError,replay.campaign,dict(packets,**{next_key:trial}))
        rows = packets["iq12-1"]["data"]["entries"]
        for shape in (rows[:1],rows[::-1]):
            bad("iq12-1",("data.entries",shape))
        for path,value in (("0.idleRpcs",1),("0.eventCount",0),("1.early",False),
                           ("1.restored",3799),("1.verified.noCache",1),("1.eventCount",1),
                           ("0.idle",[92,91])):
            bad("iq12-1",("data.entries."+path,value))
        for path,value in (("0.render_view",{}),("0.render_view.render",10000),
                           ("1.export_frame.total",float("nan")),("1.shutdownMs",21000)):
            bad("iq12-1",("trace.timings."+path,value))
        bad("vk37-1",("data.hosts",1))
        bad("vk37-1",("data.reason","transition"))

        bad("vk37-1",("trace.panels.0.samples.100.engines.0",[0.]*6+[1]))
        bad("vk37-1",("trace.panels.1.samples.1.source",[4096]))
        bad("vk37-1",("checks.0.interim.0",[1,1,100,5000,None]))
        panel = packets["vk37-1"]["trace"]["panels"][0]
        summary = replay.changes(panel,sealed=True)
        self.assertEqual([summary[k] for k in ("votes","peaks","engine","high")],[{},{},None,6])

    def test_seams(self):
        tables = replay.references(read(HERE/"refs18.json"))
        tables["512"]["reset-y"]["y"][3][-1] = 0
        tables["512"]["reset-y"]["y"][4][-1] = 0
        self.assertRaises(ValueError,replay.references,tables)
