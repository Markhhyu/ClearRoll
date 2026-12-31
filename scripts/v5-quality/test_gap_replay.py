"""Independent failure cases for the real RAW timing study."""
import unittest

from crash_draft.gap_report import identify, native, partition


class Attribution(unittest.TestCase):
    def test_clip_at_first_press(self):
        full,inside = partition(dict(undo=10,call=70,response=130,draw=136),100)
        self.assertEqual(full,dict(call=60,response=60,draw=6))
        self.assertEqual(inside,dict(call=0,response=30,draw=6))
        with self.assertRaises(AssertionError):
            partition(dict(undo=10,call=70,response=69,draw=136),50)

    def test_do_not_select_a_stale_registration(self):
        rows = [["prepare",15,2],["register",45,2],["normal",50,2],["linear",54,2]]
        self.assertEqual(identify(rows,10,35,65,1)[1],54)
        self.assertIsNone(identify(rows[:-1],10,35,65,0)[1])
        for wrong in ([*rows[:3],["linear",54,1]], [rows[0],["register",32,1],*rows[1:]],
                      [*rows,["linear",55,3]]):
            with self.assertRaises((ValueError,AssertionError)):
                identify(wrong,10,35,65,sum(r[0]=="linear" for r in wrong))

    def test_match_shared_memory_and_exact_reference(self):
        lines = ["W16body 1 0 1 false","W16take 3 20 30 0 false 1000","W16id 5 8",
                 "W16body 8 0 0 true","W16rpc render_linear_print 17 8 1000 500 600",
                 "W16take 5 24 36 3 true 1","W16body 1 0 1 false","W16body 1 0 1 false"]
        self.assertEqual(native(lines,5,17,3,1000,1,True)["request"],.5)
        for i,replace in [(5,"W16take 5 24 36 2 true 1"),(5,"W16take 5 24 36 3 false 1"),
                          (3,"W16body 8 0 0 false"),(4,"W16rpc render_linear_print 16 8 1000 500 600")]:
            with self.assertRaises((ValueError,AssertionError)):
                native(lines[:i]+[replace]+lines[i+1:],5,17,3,1000,1,True)
        with self.assertRaises(AssertionError):
            native(lines,5,17,3,1000,1,False)
