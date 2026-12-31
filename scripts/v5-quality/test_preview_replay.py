"""W12 counterexamples independent of the desktop and the writer."""
import unittest

from crash_draft.preview_report import boundary, classify, order, receipts


class Preview(unittest.TestCase):
    def setUp(self):
        self.photo = dict(samples=[[1, .5], [2, 1.5], [3, 1]],
                          events=[["sent", 1, 1], ["replaced", 2, 3], ["ack", 1, 4], ["sent", 3, 5]])
        self.drag = dict(photo=self.photo, up=dict(ack=4, last=5))
        self.m = dict(parent=4, initial=.6875, drag=self.drag)
        self.values = [0]*22 + [.5, 1.5, 1]

    def result(self, **row):
        return classify(self.m, row, self.values, True)

    def test_equal_value_does_not_prove_release(self):
        self.assertEqual(self.result(seq=4, tick=3, ev=1), ("preview", 0))
        self.assertEqual(self.result(seq=5, ev=1), ("confirmed", 0))
        self.assertEqual(self.result(seq=4, tick=1, ev=.5), ("preview", 2))

    def test_replaced_or_unissued(self):
        for tick, ev in ((2, 1.5), (4, 1), (1, 1)):
            with self.assertRaises(AssertionError):
                self.result(seq=4, tick=tick, ev=ev)

    def test_stale_after_ack(self):
        with self.assertRaises(AssertionError):
            self.result(seq=4, ev=.6875)
        self.photo["events"].append(["ack", 3, 6])
        with self.assertRaises(AssertionError):
            self.result(seq=4, tick=1, ev=.5)
        self.drag["up"]["ack"] = 5
        with self.assertRaises(AssertionError):
            self.result(seq=4, tick=3, ev=1)

    def test_no_early_ack_or_double_send(self):
        for kind in ("ack", "sent", "replaced"):
            with self.assertRaises(AssertionError):
                receipts(dict(self.photo, events=self.photo["events"] + [[kind, 2, 6]]))

    def test_unaccounted_intermediate(self):
        self.photo["events"].pop(1)
        with self.assertRaises(AssertionError):
            receipts(self.photo)

    def test_cancellation_barrier(self):
        prior = [2, 1, .6875]
        events = [["sent", 1, 1], ["ack", 1, 2], *[["replaced", i, i+1] for i in range(2,6)], ["sent", 6, 7]]
        photo = dict(prior=prior, history=prior, active=True, samples=[[i, 1] for i in range(1, 7)],
                     events=events)
        done = dict(active=False, fault=False, events=events+[
            ["escape", 6, 8], ["discarded", -1, 9], ["stale", 6, 10]])
        m = dict(parent=6, initial=.6875, sameHistory=True, history=[prior], drag=dict(photo=photo),
                 ended=dict(photo=done, captures=[], changes=[], events=[]))
        steps = [None]*3 + [dict(n="delayed", tick=1, history=prior),
                           dict(rejected=6, action="escape", parent=6, seq=6, history=[prior]),
                           dict(draft=dict(seq=6, ev=.6875))]
        boundary(m, "escape", steps, [])
        for change in (dict(sameHistory=False), dict(history=[[2,0,.6875]])):
            with self.assertRaises(AssertionError):
                boundary(dict(m, **change), "escape", steps, [])
        for index, kind in ((-3, "same"), (-2, "paused"), (-1, "ack")):
            before = done["events"][index][0]
            done["events"][index][0] = kind
            with self.assertRaises(AssertionError):
                boundary(m, "escape", steps, [])
            done["events"][index][0] = before

    def test_paired_order(self):
        modes = ["temp_up", "base_up", "base_up", "temp_up"]
        parts = [dict(mode=mode, inputs=[1], rect=[1], start=i, end=i+.5) for i,mode in enumerate(modes)]
        order(parts)
        for change in (dict(inputs=[2]), dict(rect=[2]), dict(mode="temp_move"), dict(start=0)):
            with self.assertRaises(AssertionError):
                order(parts[:2]+[dict(parts[2], **change)]+parts[3:])
