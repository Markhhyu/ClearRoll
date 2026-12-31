"""Counterexamples for the W21 evidence reader; no private files or device."""
from copy import deepcopy
import unittest

from crash_draft.return_report import check


def sample(edit=False):
    events=[]
    def add(k,t,n=None,value=None):
        events.append([k,t,n,value,"A","initial"])
    add("queued",0,7,1)
    add("held",200,7,1)
    add("downHold",200,1,1)
    add("go",700)
    add("cancel",701)
    add("transfer",702,7,1)
    add("park",702,7,2)
    add("receipt",715)
    add("read",749)
    add("outcome",750,1,1)
    add("resume",750,7,2)
    add("queued",750,7,3)
    add("done",751)
    add("fullOn",1150,7)
    if not edit:
        add("published",1291,7,1)
    add("fullOff",1310,7)
    d=dict(history=[2,1],owners=True,error=True,before=["live",1080,720],print=["full",1587,1059],
           frames=[["full",1587,1059,"presented",1290,4]],delay=[750,7,400],outcome=750,
           settled=2700,mode="watch",endHistory=[2,1],moves=[],final=.6875)
    end=dict(hasEngine=True,full=True,conflict=False,same=True)
    path=list(range(11,36))
    if edit:
        add("queued",1700,8,4)
        add("fullOn",2100,8)
        add("published",2251,8,1)
        add("fullOff",2280,8)
        end["same"]=False
        d.update(mode="edit",held=False,frames=[["full",1587,1059,"stale",1290,None],
                 ["live",1080,720,"presented",1400,5],["full",1587,1059,"presented",2250,4]],
                 endHistory=[3,0],extra=[.6875],final=6*(11-10)/100-3,linear=[[700,4]],
                 knobs=[[1203,6*.25-3],[1586,6*.01-3]],attempts=[[700,"ok"],[1202,"busy"]])
        for i,x in enumerate([*reversed(path),path[0]]):
            k="pointerdown" if not i else "pointerup" if i==25 else "pointermove"
            d["moves"].append([k,1200+16*i,1201+16*i,x,1,int(i<25),True])
    return dict(follow=d,switch=dict(policy="fence",route="fail",events=events,end=end),
                drag=dict(rect=[10,100]),path=path,initial=.6875,history=[[2,1,.6875]])


class Evidence(unittest.TestCase):
    def test_no_badge_only_or_wrong_owner(self):
        m=sample()
        self.assertEqual(check(m,"fail","watch")["full_ms"],544)
        for field,value in [("owners",False),("delay",[750,7,0]),("endHistory",[3,0]),
                            ("frames",[]),("frames",[["full",1587,1059,"stale",1290,None]])]:
            bad=deepcopy(m)
            bad["follow"][field]=value
            with self.assertRaises(AssertionError):
                check(bad,"fail","watch")
        for col,value in [(2,9),(3,0),(4,"B"),(5,"other")]:
            bad=deepcopy(m)
            bad["switch"]["events"][-2][col]=value
            with self.assertRaises(AssertionError):
                check(bad,"fail","watch")

    def test_reject_late_old_and_wrong_edit(self):
        for scenario in ("publication","stale","position","input","render","held"):
            m=sample(True)
            d=m["follow"]
            if scenario=="publication":
                m["switch"]["events"].insert(14,["published",1291,7,1,"A","initial"])
                d["frames"][0][3:]=["presented",1290,3]
            if scenario=="stale":
                d["frames"][-1][3]="stale"
            if scenario=="position":
                d["final"]=.6875
            if scenario=="input":
                d["moves"][-1][-1]=False
            if scenario=="render":
                m["switch"]["events"][-2][2]=7
            if scenario=="held":
                d["held"]=True
            with self.assertRaises(AssertionError,msg=scenario):
                check(m,"fail","edit")

    def test_only_draws_for_the_new_inputs(self):
        m=sample(True)
        d=m["follow"]
        d["linear"].append([1220,4])
        d["attempts"].append([1218,"ok"])
        self.assertEqual(check(m,"fail","edit")["linear"],1)
        for field,wrong in [("linear",[[1220,600]]),("knobs",[[1203,0]])]:
            bad=deepcopy(m)
            bad["follow"][field]=wrong
            with self.assertRaises(AssertionError):
                check(bad,"fail","edit")

    def test_missing_frame_requires_independent_supersession_evidence(self):
        m=sample(True)
        d=m["follow"]
        del d["frames"][0]
        d["epoch"]=0
        log="[1970-01-01][00:00:01][webview][INFO] session: full render superseded after 160 ms\n"
        self.assertEqual(check(m,"fail","edit",log)["initial"],"superseded")
        for bad in ("",log*2,log.replace("160","62"),log.replace("00:01","00:02")):
            with self.assertRaises(AssertionError):
                check(m,"fail","edit",bad)
        d["attempts"][-1][1]="stale"
        with self.assertRaises(AssertionError):
            check(m,"fail","edit",log)

    def test_busy_after_full_off_is_not_overlap(self):
        m=sample(True)
        self.assertTrue(check(m,"fail","edit")["overlap"])
        m["follow"]["attempts"][-1][0]=1311
        self.assertFalse(check(m,"fail","edit")["overlap"])

    def test_history_split_is_failure_even_if_last_value_matches(self):
        m=sample(True)
        r=check(m,"fail","edit")
        self.assertTrue(r["historyPass"])
        self.assertEqual((r["first_ms"],r["linear"],r["ordinary"]),(204,0,1))
        m["follow"].update(extra=[.6875,.25],endHistory=[4,0])
        self.assertFalse(check(m,"fail","edit")["historyPass"])
