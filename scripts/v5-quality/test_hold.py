"""Independent counterexamples to accepting a scheduled-only or wrong full frame."""
from copy import deepcopy
import unittest
from crash_draft.hold_report import terminal
from crash_draft.drag_report import signature


class Full(unittest.TestCase):
    def test_must_publish_and_retire_the_new_generation_once(self):
        names = ("requestOn","replacePrint","requestOff","queued","fullOn",
                 "replacePrint","thumbOn","thumbOff","fullOff")
        events = [[name,10+i,None if name=="replacePrint" else 9,0] for i,name in enumerate(names)]
        self.assertEqual(terminal(events,8,10),[1,3,5,8])
        for bad in (events[:4],events[:-1],events+events[4:],events[:5]+events[6:],
                    events[:4]+[["rearm",14,8,1]]+events[4:]):
            with self.assertRaises((AssertionError,ValueError)):
                terminal(bad,8,10)
        for i in (0,2,3,4,6,7,8):
            bad = deepcopy(events)
            bad[i][2]=8
            with self.assertRaises(AssertionError):
                terminal(bad,8,10)


class Capture(unittest.TestCase):
    def test_actual_up_cannot_be_inferred_from_outcome(self):
        rows = [["pointerdown",1,1,1,1,True,True,False,True,1],["begin",2,1],
                ["gotpointercapture",3,1],["lostpointercapture",4,1,1,1,True,True,False],
                ["finish",5,1,9,"lostpointercapture",True],["pointerup",20,1,1,0,True]]
        web = dict(moves=[dict(samples=[0]*9,end=6,outcome="up")],edits=[dict(t=7,kind="up")])
        data = dict(web=web,capture=rows)
        self.assertEqual(signature(data,0)["kind"],"lostpointercapture")
        for i,j,v in ((4,4,"pointerup"),(4,5,False),(3,3,2),(3,5,False)):
            bad = deepcopy(data)
            bad["capture"][i][j]=v
            with self.assertRaises(AssertionError):
                signature(bad,0)
        web["edits"][0]["input"]=20
        with self.assertRaises(AssertionError):
            signature(data,0)
