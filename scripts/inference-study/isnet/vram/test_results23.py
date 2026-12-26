"""Anonymous replay tests. None of these checks grant launch authority."""
from copy import deepcopy
import unittest

import results23 as r
from ladder import HERE, read


class IndependentGroups(unittest.TestCase):
    def test_old_split(self):
        rows = read(HERE/"controlStops22.json")
        data = [r.utilization(x["record"]["panels"][0]) for x in rows]
        self.assertEqual([p["oldBusy"] for p in data], [142,158,139])
        self.assertEqual([p["secondBusy"] for p in data], [144,158,139])
        self.assertEqual([p["strata"]["lowClockBusy"] for p in data], [130,150,110])
        for p in data:
            self.assertEqual(sum(p["strata"].values()),p["n"])
            self.assertLess(p["lowClockBusy"]["node"][1],15)

    def test_full_gate_is_not_one_quiet_period(self):
        data = read(HERE/"full23.json")
        self.assertEqual(len(r.prior.controls(data)),2)
        for mutate in (lambda d:d["records"].pop(),
                       lambda d:d["records"][0]["scan"]["dense"].pop(),
                       lambda d:d["receipts"][1].update(released=False),
                       lambda d:d["records"][1]["checks"]["interim"].pop()):
            bad = deepcopy(data)
            mutate(bad)
            with self.assertRaises(ValueError):
                r.prior.controls(bad)

    def test_no_early_summary(self):
        self.assertIsNone(r.lifecycle({}, {}, "ar24")["summary"])
        with self.assertRaises(ValueError):
            r.lifecycle({"ar24b-1":{}}, {"ar24b-1":{"accepted":4}}, "ar24")

    def test_switches_are_not_workload_measurements(self):
        packets = read(HERE/"passive23.json")
        series, flag = r.observer(packets)
        self.assertFalse(flag)
        self.assertEqual([d["delta"]["gpu"] for d in series],
                         [[.5,-.5,0,-.5],[.5,0,.5,-1]])
        for mutate in (lambda p:p[0]["blocks"][1].update(arm="A"),
                       lambda p:p[1]["receipt"].__setitem__(0,0),
                       lambda p:p[1]["receipt"].__setitem__(3,False),
                       lambda p:p[0]["blocks"][1].update(close=-1),
                       lambda p:p[1]["blocks"][1]["points"][1].update(end=0),
                       lambda p:p[0]["blocks"][2]["points"][0]["cost"].__setitem__(3,float("nan")),
                       lambda p:p[0]["blocks"][1]["panel"]["samples"][1]["source"].__setitem__(1,55),
                       lambda p:p[1].update(blocks=p[0]["blocks"])):
            bad = deepcopy(packets)
            mutate(bad)
            with self.assertRaises(ValueError):
                r.observer(bad)

    def test_diagnostic_separation(self):
        data = read(HERE/"probe23.json")
        reports = r.probes(data)
        self.assertTrue(reports["sample"]["legacy"])
        self.assertFalse(reports["sample"]["screen"])
        for k in ("sensitivity1","sensitivity2"):
            self.assertEqual(reports[k]["verdict"],"queued_only")
            self.assertEqual(sum(x>5 for x in reports[k]["changesPct"]),4)
        for mutate in (lambda p:p["sample"]["entries"].pop(),
                       lambda p:p["sample"]["entries"][0]["pre"][0]["source"].__setitem__(1,15),
                       lambda p:p["sample"]["entries"][1]["panel"]["samples"][0].update(missing=1),
                       lambda p:p["sensitivity2"].update(entries=p["sensitivity1"]["entries"]),
                       lambda p:p["sample"]["entries"][0]["diagnostic"]["fences"].update(fg_wait_ms=1)):
            bad = deepcopy(data)
            mutate(bad)
            with self.assertRaises(ValueError):
                r.probes(bad)

    def test_shifted_clock_is_not_a_join(self):
        data = read(HERE/"probe23.json")
        arm = data["sample"]["entries"][1]
        for i,sample in enumerate(arm["panel"]["samples"]):
            sample.update(stamp=50+1.1*i,interval=1.1,skew=.001)
        with self.assertRaises(ValueError):
            r.check_probe(arm,"B")
