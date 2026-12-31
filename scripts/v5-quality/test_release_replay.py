"""The application's own readiness signal cannot prove these external controls."""
import unittest

from crash_draft.release_report import coverage, launches, messages, route
from crash_draft.refresh_report import screen


class Controls(unittest.TestCase):
    def test_no_frame_fallback_cannot_pass_as_a_frame(self):
        samples = [[300+i*30,i] for i in range(25)]
        move = dict(start=300,end=1040,draws=0,samples=samples,missing=list(range(1,26)))
        points = [[None,None,t,t] for t,_ in samples]
        web = dict(moves=[None,move],pointer=points+[None]+points,knob=samples,
                   edits=[None,dict(input=50,t=54),dict(t=1042)],events=[["drain",3,1100,None]])
        info = dict(undo=52,timing=[["delay",60,0],["ready",500]],draws=[],repairs=[1041])
        with self.assertRaises(AssertionError):
            screen(web,info,"time",True)
        result = screen(web,info,"time",True,missed_release=True)
        self.assertIsNone(result["first"])
        self.assertEqual(result["longest"],740)
        for invalid in ([],[1039],[1043],[1040,1041]):
            with self.assertRaises((ValueError,AssertionError)):
                screen(web,dict(info,repairs=invalid),"time",True,missed_release=True)

    def test_missing_window_points_remain_missing(self):
        rect = dict(x=0,width=54,y=1,height=18)
        xs = [51,49,47,45,43,41,39,37,35,33,31,28,26,24,22,20,18,16,14,12,10,8,6,3,5]
        window = dict(xs=xs,y=10,view=[70,20,1.75])
        rows = [[None,round(x*1.75)/1.75] for x in xs]
        subset = rows[:3]+rows[6:]
        self.assertEqual(route(rect,window,subset)[1],[1,2,3,*range(7,26)])
        for wrong in (rows[1:],rows[:-1],rows[:-2]+rows[-1:],rows+rows[-1:],
                      rows[:3]+rows[2:0:-1]+rows[3:],[[None,51],*rows[1:]]):
            with self.assertRaises((ValueError,AssertionError)):
                route(rect,window,wrong)

    def test_wrong_or_repeated_binary(self):
        rows = [dict(pid=i,profile="release",identity="a") for i in range(3)]
        launches(rows,"release","a")
        for bad in (dict(pid=1),dict(profile="debug"),dict(identity="b")):
            with self.assertRaises(AssertionError):
                launches([*rows[:2],dict(rows[2],**bad)],"release","a")

    def test_disconnect_must_cover_gesture_and_drain(self):
        clocks = [[100,0,102],[300,200,302]]
        w = dict(begin=120,end=265,status=dict(drained=160,errors=0,focus=[True]*3))
        coverage(clocks,w,30,150)
        for bad in (dict(begin=130),dict(end=261),dict(status=dict(w["status"],focus=[True,False,True]))):
            with self.assertRaises(AssertionError):
                coverage(clocks,dict(w,**bad),30,150)
        with self.assertRaises(AssertionError):
            coverage([[100,0,122],clocks[1]],w,30,150)

    def test_window_driver_pauses_are_not_application_stalls(self):
        for offsets in (list(range(0,720,30)),list(range(0,1250,50)),list(range(25))):
            with self.assertRaises(AssertionError):
                messages({"window":{"calls":offsets},"web":{}},0)
