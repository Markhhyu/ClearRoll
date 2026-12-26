from copy import deepcopy
import unittest
import audit10
import ladder as L
import results10


class Evidence(unittest.TestCase):
    def test_chronology(self):
        bundle = L.read(L.HERE/"dir10.json")
        reports = results10.campaign(bundle)
        self.assertEqual(reports["edge12-1"]["accepted"],4)
        self.assertEqual(reports["idle12-1"]["accepted"],0)
        process = reports["process12-1"]["timing"]
        self.assertEqual([round(t,2) for t in process["maxExport"]],[485.04,415.86])
        self.assertEqual(len(process["changes"]),4)
        self.assertTrue(all(r[0]<0 and r[5]<0 and r[6]<0 for r in process["changes"]))
        self.assertFalse(process["causal"])
        bundle.pop("idle12-1")
        self.assertRaises(ValueError, results10.campaign, bundle)

    def test_recorded_component(self):
        group = L.read(L.HERE/"dir10.json")["vkSmall-1"]["data"]
        first, second = audit10.summary(group)
        self.assertEqual([first["stream"]["commands"],second["stream"]["commands"]], [15,30])
        self.assertEqual(first["full"]["debug"],302816)
        for field, wrong in [("mode","full"),("rows",64),("local",1),("first",1001),
                             ("windows",[[200,850]]*2), ("coverage",[99,20])]:
            bad = deepcopy(group)
            bad["entries"][1][field] = wrong
            with self.assertRaises(ValueError):
                list(audit10.summary(bad))
        group["entries"][0]["allocations"][1][0] -= 1
        with self.assertRaises(ValueError):
            list(audit10.summary(group))

    def test_tampered_layout_cannot_enter_main_report(self):
        packet = L.read(L.HERE/"dir10.json")["vkSmall-1"]
        group = packet["data"]
        group["entries"][0]["allocations"][0][0] = 95
        with self.assertRaisesRegex(ValueError, "buffer accounting"):
            results10.replay({"vkSmall-1":packet})

    def test_real_quality(self):
        data = L.read(L.HERE/"dir10.json")
        subset = {k:data[k] for k in ("edge12-1","effects12-1")}
        outcomes = results10.replay(subset)
        for k, drop in (("edge12-1",144000000),("effects12-1",143999900)):
            t,o = outcomes[k]["frames"]
            self.assertEqual(t["peak"]-o["peak"],drop)
            self.assertTrue(all(x["reused"] for x in o["life"]))
        subset["effects12-1"]["data"]["regions"]["edge"][2] = 91
        with self.assertRaises(ValueError):
            results10.replay(subset)
