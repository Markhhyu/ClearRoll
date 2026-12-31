"""Independent counterexamples for W18 branch attribution."""
import unittest
from crash_draft.register_report import check_knobs, require_complete, verify_point


class EntryIdentity(unittest.TestCase):
    def test_same_knob_count_cannot_hide_missing_or_duplicate_positions(self):
        web = dict(moves=[dict(start=1,end=4,samples=[(1,2),(3,4)]),
                          dict(start=7,end=10,samples=[(7,4),(9,2)])],
                   knob=[(1,2),(3,4),(6,0),(7,4),(9,2)])
        check_knobs(web)
        for i,bad in ((0,(1,4)),(3,(7,2)),(4,(11,2))):
            values = web["knob"].copy()
            values[i] = bad
            with self.assertRaises(AssertionError):
                check_knobs({**web,"knob":values})

    def test_missing_first_release_fails_even_with_full_reverse_drag(self):
        points = [["pointerdown"]] + [["pointermove"]]*24 + [["pointerup"]]
        web = dict(moves=[dict(samples=list(range(25))) for _ in range(2)],
                   pointer=points*2,edits=[dict(input=t) for t in range(3)])
        require_complete(web)
        for key,bad in (("pointer",points[:-1]+points),
                        ("moves",[dict(samples=list(range(9))),web["moves"][1]]),
                        ("edits",[{},*web["edits"][1:]])):
            with self.assertRaises(AssertionError):
                require_complete({**web,key:bad})

    def test_same_or_unclaimed(self):
        self.assertEqual(verify_point("ok",2,0,0,0,1),2)
        self.assertEqual(verify_point("ok",2,2,0,2,1),2)
        self.assertEqual(verify_point("owner",2,1,0,1,0),1)
        for bad in (("owner",2,0,0,0,0),("owner",2,2,0,2,0),("ok",2,1,0,1,1),
                    ("ok",2,2,0,1,1),("ok",2,0,0,0,0),("draw",2,0,0,0,1)):
            with self.assertRaises(AssertionError):
                verify_point(*bad)

    def test_first_failure_not_all_overlapping_flags(self):
        self.assertEqual(verify_point("busy",2,1,1,1,0),1)
        self.assertEqual(verify_point("stale",2,1,1,1,0),1)
        self.assertEqual(verify_point("absent",0,0,1,0,0),0)
        for bad in (("owner",2,1,1,1,0),("stale",0,0,1,0,0),("busy",1,0,0,0,0),
                    ("absent",1,0,0,0,0),("unknown",1,0,1,0,0),("busy",0,0,1,0,0)):
            with self.assertRaises(AssertionError):
                verify_point(*bad)
