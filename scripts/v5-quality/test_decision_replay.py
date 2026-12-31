"""W13 negative oracles. A label, a committed record and a receipt are different events."""
from copy import deepcopy
import unittest

from crash_draft.decision_report import signals, sequenced


def sample():
    path = [8+int(i*45/22+.5) for i in range(23)]+[56,54]
    ev = [x*6/64-3 for x in path]
    rows = [["pointerdown" if i == 0 else "pointermove",x,16*i,16*i+1,1,1,True]
            for i,x in enumerate(path)]
    rows.append(["pointerup",54,400,401,1,0,True])
    values = [[16*i+2,x] for i,x in enumerate(ev)]
    h = [3,0,ev[-1]]
    return dict(edits=[dict(kind="up",n=1,parent=4,seq=5,input=400,t=404,history=h)],
                events=[["label",1,405,"pending"],["submit",1,406,None],
                        ["receipt",1,410,[1,"up",5]],["label",1,411,"saved"],["frame",1,435,"saved"]],
                failed=False,label="可恢复 · 1",visible=dict(state="saved",n=1),history=h,pointer=rows,
                moves=[dict(n=1,history=[2,0,.6875],value=.6875,fit=True,ready=True,pv=2,start=1,
                            end=402,draws=25,samples=values,sameHistory=True,outcome="up")],
                changes=[[403,ev[-1]]], knob=[[t+2,v] for t,v in values])


class Decisions(unittest.TestCase):
    def setUp(self):
        self.web = sample()

    def motion(self, web):
        return sequenced(web,"up","ack",dict(x=0,width=64),False)

    def test_coordinates(self):
        gaps, response, previews = self.motion(self.web)
        self.assertEqual((gaps,response,previews),([16]*24,[4]*25,[25]))
        for i,value in ((1,30),(6,False),(5,0)):
            w = deepcopy(self.web)
            w["pointer"][1][i] = value
            with self.assertRaises(AssertionError):
                self.motion(w)

    def test_no_fallback_or_history_pollution(self):
        for changes in (dict(pv=1),dict(draws=24),dict(sameHistory=False),dict(ready=False)):
            w = deepcopy(self.web)
            w["moves"][0].update(changes)
            with self.assertRaises(AssertionError):
                self.motion(w)

    def test_wrong_final_coordinate(self):
        self.web["edits"][0]["history"][-1] += .001
        with self.assertRaises(AssertionError):
            self.motion(self.web)

    def test_receipt_bound_to_decision(self):
        self.assertEqual(signals(self.web,"ack",1),([10],[35],None))
        for receipt in ([0,"up",5],[1,"undo",5],[1,"up",4]):
            self.web["events"][2][3] = receipt
            with self.assertRaises(AssertionError):
                signals(self.web,"ack",1)

    def test_unacknowledged_or_failed(self):
        for point in ("send","commit","reply","fail"):
            with self.assertRaises(AssertionError):
                signals(self.web,point,1)

    def test_early_or_invisible(self):
        self.web["events"][3][2] = 409
        with self.assertRaises(AssertionError):
            signals(self.web,"ack",1)
        self.web = sample()
        self.web["events"].pop()
        with self.assertRaises(AssertionError):
            signals(self.web,"ack",1)

    def test_not_pending_after_rollback(self):
        w = self.web
        w.update(failed=True,label="未确认，请勿退出 · 1",visible=dict(n=1,state="failed"))
        w["events"][2:] = [["error",1,411,None],["label",1,412,"failed"],["frame",1,422,"failed"]]
        self.assertEqual(signals(w,"fail",1),([],[],None))
        w["events"][3][-1] = "saved"
        with self.assertRaises(AssertionError):
            signals(w,"fail",1)
