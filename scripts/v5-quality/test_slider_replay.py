"""Counterexamples for W11 replay, independent of a running desktop."""
from copy import deepcopy
import unittest

from crash_draft.slide_report import check_loss, first_host, gesture


def release():
    events = []
    path = [8 + int(i*45/22+.5) for i in range(23)] + [56, 54]
    for i, x in enumerate(path):
        events.append(["pointermove" if i else "pointerdown", i*17, i*17+1, x, 7, 1, True])
    events.append(["pointerup", 412, 413, 54, 7, 0, True])
    value = 54*6/64-3
    return dict(enabled=True, fit=True, ready=True, zoom=1, pv=2, base=4, start=.6875,
                rect=[0, 64, 20, 18], events=events, calls=[[17*i, 17*i+3] for i in range(25)],
                up=dict(t=415, held=True, failed=False, ack=4, last=5, peak=1, ev=value),
                changes=[[414, value]], captures=[[5, value, 414.1]], lost=1,
                queue=[["input", 5, 414.2], ["sent", 5, 414.3]], motion=[.01, 5],
                stop=[.01, 6], invoke=.3)


class SliderReplay(unittest.TestCase):
    def test_genuine_up_and_one_final_edit(self):
        valid = release()
        gesture(valid, "fit", "kill")
        for ix, field, change in ((0, 6, False), (-1, 0, "pointercancel"), (8, 4, 8),
                                  (9, 5, 0), (-2, 3, 56), (-1, 1, 500)):
            bad = deepcopy(valid)
            bad["events"][ix][field] = change
            with self.assertRaises(AssertionError):
                gesture(bad, "fit", "kill")
        for field, value in (("stop", [0, 100]), ("ready", False), ("fit", False),
                             ("changes", [[409, valid["up"]["ev"]]]), ("captures", [])):
            with self.assertRaises(AssertionError):
                gesture({**valid, field: value}, "fit", "kill")

    def test_first_host_is_the_earliest_in_window(self):
        m = release()
        m["host"] = [412, 1114, 503, 460]
        self.assertEqual(first_host(m), 47)
        m["host"] = [412, 1114]
        self.assertIsNone(first_host(m))

    def test_elapsed_cadence_must_match_view(self):
        m = release()
        m.update(fit=False, zoom=2, ready=False)
        first = 8*6/64-3
        m["changes"].insert(0, [2, first])
        m["captures"].insert(0, [5, first, 3])
        m["captures"][-1][0] = 6
        m["up"].update(last=6, ack=5)
        m["queue"] = [["input", 5, 3], ["sent", 5, 4], ["ack", 5, 20],
                      ["input", 6, 414.1], ["sent", 6, 414.2]]
        gesture(m, "zoom", "kill")
        with self.assertRaises(AssertionError):
            gesture(m, "paced", "kill")
        m["calls"] = [[80*i, 80*i+3] for i in range(25)]
        with self.assertRaises(AssertionError):
            gesture(m, "paced", "kill")
        with self.assertRaises(AssertionError):
            gesture(m, "zoom", "kill")

    def test_no_credit_for_pending_or_replaced_generations(self):
        m = release()
        row = dict(q=2, seq=4, ev=.6875)
        check_loss(m, row)
        with self.assertRaises(AssertionError):
            check_loss(m, {**row, "ev": m["up"]["ev"]})
        m["up"]["ack"] = 5
        with self.assertRaises(AssertionError):
            check_loss(m, row)
        m["queue"].append(["replaced", 5, 415])
        with self.assertRaises(AssertionError):
            check_loss({**m, "lost": 0}, dict(q=2, seq=5, ev=m["up"]["ev"]))

    def test_one_inflight_and_one_replaced_is_not_three_commits(self):
        from crash_draft.analyze import check_queue
        q = dict(failed=False, peak=2, ack=4, events=[
            ["input", 5, 0], ["sent", 5, 0], ["input", 6, 1], ["input", 7, 2], ["replaced", 6, 2]])
        check_queue(q, "merge", 5, 3, at_release=True)
        with self.assertRaises(AssertionError):
            check_queue({**q, "ack": 7}, "merge", 5, 3, at_release=True)
        with self.assertRaises(AssertionError):
            check_queue({**q, "events": q["events"][:-1]}, "merge", 5, 3, at_release=True)
