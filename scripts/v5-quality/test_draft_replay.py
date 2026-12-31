"""Offline counterexamples for the timing replay. No hardware or image required."""
from copy import deepcopy
import unittest

from crash_draft.analyze import check_plan, check_queue


class DraftReplay(unittest.TestCase):
    def test_two_pending_cannot_both_be_sent(self):
        events = [["input", 1], ["sent", 1], ["input", 2], ["input", 3], ["ack", 1],
                  ["sent", 2], ["ack", 2], ["sent", 3], ["ack", 3]]
        q = dict(events=[[*v, i] for i, v in enumerate(events)], ack=3, depth=0, failed=False, peak=3)
        check_queue(q, "each", 1, 3)
        q["peak"] = 2
        with self.assertRaises(AssertionError):
            check_queue(q, "merge", 1, 3)
        q["events"][4:7] = [["replaced", 2, 4], ["ack", 1, 5]]
        check_queue(q, "merge", 1, 3)
        rows = [dict(seq=i, sent=1, ack=0) for i in (1, 2, 3)]
        check_queue(q, "merge", 1, 3, rows)
        rows[-1]["ack"] = 3
        with self.assertRaises(AssertionError):
            check_queue(q, "merge", 1, 3, rows)

    def test_wrong_stop_or_active_capture_in_control(self):
        m = dict(turned=dict(ack=3), off=dict(base=4, rows=[{}]), on=dict(base=29),
                 kill=dict(base=54, stopMs=[.01, 4]))
        check_plan(m, "0")
        for key, change in (("off", dict(rows=[dict(seq=5)])), ("kill", dict(stopMs=[100, 105])),
                            ("on", dict(base=4))):
            wrong = deepcopy(m)
            wrong[key].update(change)
            with self.assertRaises(AssertionError):
                check_plan(wrong, "0")
        m["off"]["base"], m["on"]["base"] = 29, 4
        with self.assertRaises(AssertionError):
            check_plan(m, "100")
        m["kill"]["stopMs"] = [101, 105]
        check_plan(m, "100")
