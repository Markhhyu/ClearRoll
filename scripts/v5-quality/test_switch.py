"""Independent false-positive checks for W20's publication and selection evidence."""
from copy import deepcopy
import unittest

from crash_draft.switch_report import check


def fixture(target):
    events = []
    def event(tag,gen=None,serial=None):
        events.append([tag,len(events)*100,gen,serial,"A","initial"])
    event("held",9,3)
    event("downHold",1,1)
    event("go")
    event("cancel")
    event("transfer",9,3)
    event("park",9,4)
    if not target:
        event("back")
    for _ in range(4):
        event("active")
    event("receipt")
    if target:
        event("read")
        event("select")
    event("outcome",1 if target else 2,int(not target))
    if not target:
        event("resume",9,4)
    gen = 10 if target else 9
    event("queued",gen,5)
    event("done")
    event("fullOn",gen)
    event("published",gen,1)
    event("fullOff",gen)
    if target:
        for e in events[events.index(next(e for e in events if e[0]=="select")):]:
            e[4:] = ["B","other"]
    return dict(events=events,policy="fence",route="next" if target else "back",
                end=dict(full=True,hasEngine=True,same=not target,error=False,conflict=False))


class Switch(unittest.TestCase):
    def test_reject_missing_or_duplicate(self):
        for target in (True,False):
            data = fixture(target)
            report = check(data,"fence",data["route"])
            self.assertEqual(report["published"],["B" if target else "A"])
            for i,e in enumerate(data["events"]):
                if e[0]=="active":
                    continue
                if e[0]=="queued":
                    bad=deepcopy(data)
                    bad["events"].pop(i)
                    with self.assertRaises(AssertionError):
                        check(bad,"fence",data["route"])
                    continue
                for n in (0,2):
                    bad = deepcopy(data)
                    bad["events"][i:i+1] = [e]*n
                    with self.assertRaises((AssertionError,ValueError),msg=e[0]):
                        check(bad,"fence",data["route"])

    def test_reject_wrong_owner_and_early_queue(self):
        for target in (True,False):
            data = fixture(target)
            for tag,col,value in (("published",2,5),("published",3,0),
                                  ("fullOn",4,"?"),("published",5,"-"),
                                  ("park",2,55),("transfer",3,55),("outcome",2,77),
                                  ("outcome",3,int(target)),("done",4,"?")):
                bad = deepcopy(data)
                next(e for e in bad["events"] if e[0]==tag)[col] = value
                with self.assertRaises(AssertionError):
                    check(bad,"fence",data["route"])
            data["events"].insert(6,["queued",510,9,5,"A","initial"])
            with self.assertRaises(AssertionError):
                check(data,"fence",data["route"])
