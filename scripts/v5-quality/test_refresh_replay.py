"""Counterexamples for W14 frame identification and attribution."""
import base64
import unittest

from crash_draft.refresh_report import no_linear, pixels, preview_receipt, zoom_release


def item(t,code,ev=None,reference=False):
    return dict(t=t,exposure=ev,reference=reference,view=[128,80,"bgra8unorm"],
                pixels=base64.b64encode(bytes([code])*2048).decode())


def fixture():
    return [item(2,50,1),item(4,60,2),item(7,59),item(9,30,.6875,True),
            item(10,50,1,True),item(11,60,2,True)]


def check(draws):
    return pixels(draws,[[2,1],[4,2]],1,5)


class Frames(unittest.TestCase):
    def test_negative_control_is_not_pixel_success(self):
        rows = [item(3,30),*fixture()[2:]]
        with self.assertRaises(AssertionError):
            check(rows)
        self.assertEqual(no_linear(rows,[[2,1],[4,2]],1,5)["failure"],"no linear draws")
        for invalid in (fixture(),[item(7,30),*fixture()[3:]]):
            with self.assertRaises(AssertionError):
                no_linear(invalid,[[2,1],[4,2]],1,5)

    def test_final_is_closest(self):
        self.assertEqual(check(fixture())["closest"],2)

    def test_late_reversion_to_undo(self):
        rows = fixture()
        rows.insert(3,item(8,30))
        with self.assertRaises(AssertionError):
            check(rows)

    def test_old_canvas_between_updates(self):
        rows = fixture()
        rows.insert(1,item(3,30))
        with self.assertRaises(AssertionError):
            check(rows)

    def test_late_linear_draw_after_host_settles(self):
        rows = fixture()
        rows.insert(3,item(8,50,1))
        with self.assertRaises(AssertionError):
            check(rows)

    def test_host_draw_tied_with_first_input(self):
        rows = fixture()
        rows.insert(1,item(2,30))
        with self.assertRaises(AssertionError):
            check(rows)

    def test_wrong_exposure_in_right_draw(self):
        rows = fixture()
        rows[0]["pixels"] = rows[1]["pixels"]
        with self.assertRaises(AssertionError):
            check(rows)

    def test_no_discrimination(self):
        rows = fixture()
        rows[1]["pixels"] = rows[5]["pixels"] = rows[0]["pixels"]
        with self.assertRaises(AssertionError):
            check(rows)

    def test_missing_or_tied_settled(self):
        for middle in ([],[item(7,55)]):
            rows = fixture()
            with self.assertRaises(AssertionError):
                check(rows[:2]+middle+rows[3:])

    def test_preview_must_have_been_sent(self):
        events = [["sent",3,0,25],["preview",3,1,25]]
        preview_receipt({"events":events},25)
        for bad in (events[1:], events[:1], [["replace",3,0,25],*events]):
            with self.assertRaises(AssertionError):
                preview_receipt({"events":bad},25)


class Zoom(unittest.TestCase):
    def setUp(self):
        self.z = dict(before=[True,20,0],after=[False,2],t=20.5)
        self.move = dict(start=0,end=26,samples=[[i,i] for i in range(1,26)],
                         missing=list(range(21,26)))
        self.info = dict(releaseView=[False,2],repairs=[27],draws=[item(20,50,1)])

    def test_release_in_zoom(self):
        zoom_release(self.z,self.move,self.info,True)
        zoom_release(self.z,self.move,dict(self.info,repairs=[]),False)

    def test_wrong_position_or_incomplete_failure(self):
        with self.assertRaises(AssertionError):
            zoom_release(dict(self.z,t=19),self.move,self.info,True)
        with self.assertRaises(AssertionError):
            zoom_release(self.z,dict(self.move,missing=[25]),self.info,True)

    def test_reverted_view_or_stale_frame_or_early_repair(self):
        for change in (dict(releaseView=[True,1]),dict(draws=[item(22,50,1)]),
                       dict(draws=[]),dict(repairs=[25])):
            with self.assertRaises(AssertionError):
                zoom_release(self.z,self.move,dict(self.info,**change),True)
