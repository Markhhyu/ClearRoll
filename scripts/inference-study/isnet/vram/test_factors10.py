"""Synthetic amendments on anonymized prior shapes only, never new data."""
from copy import deepcopy
import unittest

import factors10 as f
import ladder as L
import results10
import repeat10


class Diag(unittest.TestCase):
    def setUp(self):
        self.base = L.read(L.HERE/"dir09c1.json")["diagnostic12-1"]["data"]
        self.base["batch"] = "diag12-1"

    def test_controls(self):
        self.assertEqual(f.replay(self.base, "diag12")["accepted"], 8)
        self.base["entries"][1]["detail"]["cycles"].pop()
        self.assertRaises(ValueError, f.replay, self.base, "diag12")

    def test_factor_only(self):
        minimal = self.base["entries"][0]
        for name, fields, bad in (("submit12", {"submissions":[2, 4]}, {"submissions":[0]}),
                                   ("idle12", {"idleNs":10**10}, {"idleNs":1})):
            f.arm(name, "A", dict(minimal, extra={}))
            f.arm(name, "B", dict(minimal, extra=fields))
            self.assertRaises(ValueError, f.arm, name, "B", dict(minimal, extra=bad))
            self.assertRaises(ValueError, f.arm, name, "A", dict(minimal, extra=fields))

    def test_repeat_protection(self):
        rec = self.base["entries"][0]
        row = rec["entry"]["sample"]["row"]
        row["elapsedSec"] = 50
        rec["diagnostic"]["segments"]["tail"]["samples"] = 140
        x = dict(checks=[[t,4353,1,60,True,True,True,9] for t in (0,5500,11000,11600)],
                 final=[4097,1,60,True,True,True,9], ready=[50,100,row["free"]],
                 windows=[[6,555]]*8, marks=[[2*i,12*i] for i in range(1,9)],
                 distinctSessions=True, seconds=20, heapPeak=100, aiMs=[1,2,3],
                 row=dict(opens=1, **{k:row[k] for k in L.LOCAL}), rpcMs=row["rpcMs"])
        repeat10.validate(x, rec)
        for k, v in (("final",[4096,1,60,True,True,True,9]), ("distinctSessions",False),
                     ("marks",[[3,7]]*8), ("ready",[1001,1,row["free"]]),
                     ("windows",[[6,549.99]]*8), ("rpcMs",dict(row["rpcMs"], open=0))):
            self.assertRaises(ValueError, repeat10.validate, dict(x, **{k:v}), rec)
        rec["diagnostic"]["segments"]["tail"]["samples"] = 95
        self.assertRaises(ValueError, repeat10.validate, x, rec)

    def test_late_first_point_is_not_a_pass(self):
        group = L.read(L.HERE/"dir10.json")["submit12-1"]
        self.assertEqual(results10.replay({"submit12-1":group})["submit12-1"]["reason"],
                         "registration")
        for key, value in (("floor",4095), ("hosts",0), ("done",1)):
            bad = deepcopy(group)
            bad["data"][key] = value
            self.assertRaises(ValueError, results10.replay, {"submit12-1":bad})
        group["data"]["diagnostic"]["registration"][0] = 1000
        self.assertRaises(ValueError, results10.replay, {"submit12-1":group})

    def test_idle_stop_preserves_preopen_checks(self):
        pkt = L.read(L.HERE/"dir10.json")["idle12-1"]
        g = pkt["data"]
        self.assertEqual(results10.replay({"idle12-1":pkt})["idle12-1"]["accepted"],0)
        start = pkt["receipt"][1]
        short = deepcopy(pkt)
        short["receipt"][2] = start + g["dense"][-1][0] + (
            g["points"][-1][0]+g["checks"][-1][0]+1000)*1000000
        self.assertRaises(ValueError,results10.replay,{"idle12-1":short})
        g["diagnostic"]["registration"][0] = 1000.01
        self.assertRaises(ValueError,results10.replay,{"idle12-1":pkt})

    def test_jitter_not_retryable(self):
        group = L.read(L.HERE/"dir10.json")["default12-1"]
        self.assertEqual(results10.replay({"default12-1":group})["default12-1"]["reason"], "jitter")
        other = deepcopy(group)
        other["data"]["checks"][0][1] -= 14
        self.assertRaises(ValueError, results10.replay, {"default12-1":other})
