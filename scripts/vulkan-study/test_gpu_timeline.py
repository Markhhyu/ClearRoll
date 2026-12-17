"""Adversarial scope, overlap and clock controls for the live collector."""

import tempfile
import unittest
from pathlib import Path

import gpu_nodes
import gpu_timeline as timeline
from raw_pairs import Reject
from test_gpu_trace import make_cal, make_cap, make_counters, make_ker, make_sub, snapshot


class Controls(unittest.TestCase):
    def test_real_scope_boundaries_and_exclusive_output(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "overlay"
            result = gpu_nodes.write(out)
            self.assertEqual(len(result), 5)
            engine = (out / gpu_nodes.PIPELINE / "engine.cpp").read_text(encoding="utf8")
            self.assertLess(engine.index('stage = "film"'), engine.index("const auto print_started"))
            self.assertLess(engine.index('stage = "print"'), engine.index("const auto pack_started"))
            self.assertLess(engine.index('stage = "pack"'), engine.index('view_stamp("print_total")'))
            with self.assertRaises(Reject):
                gpu_nodes.write(out)
        with self.assertRaises(Reject):
            gpu_nodes.write(gpu_nodes.ROOT / "invalid")
        with self.assertRaises(Reject):
            gpu_nodes.annotate("engine.cpp", "stale")

    def test_union_does_not_count_overlap_twice(self):
        self.assertEqual(timeline.union([(3, 8), (1, 4), (2, 3), (10, 16), (16, 16)]), 13)
        with self.assertRaises(Reject):
            timeline.union([(4, 3)])

    def test_scope_follows_recording_not_reused_kernel_name(self):
        cap = {"queue_valid_bits": 36, "period_ns": 2, "supported": True}
        first = (1 << 36) - 8
        rows = [make_sub(gpu={"start_tick": first, "end_tick": 30, "queries": 8})]
        for stage, start, end in (("film", first, 2), ("film", 1, 5), ("print", 6, 12)):
            rows.append(make_ker(name=stage + "__spk_mul", gpu={"start_tick": start, "end_tick": end}))
        nodes = timeline.node_windows(rows, cap)
        self.assertEqual(nodes["film"]["gpu_ns"], 26)
        self.assertEqual(nodes["print"]["gpu_ns"], 12)
        rows[1]["name"] = "spk_mul"
        with self.assertRaises(Reject):
            timeline.node_windows(rows, cap)

    def test_missing_clock_and_ambiguous_epoch(self):
        sample = [1000, 10, 1002, 10_000_000]
        absent = timeline.correlate(sample, {"available": False, "reason": "unsupported"}, {}, [])
        self.assertNotIn("intersection_ns", absent)
        cal = make_cal(host_time=10, available=True)
        with self.assertRaises(Reject):
            timeline.correlate([100, 10, 99, 10_000_000], cal, {}, [])
        cap = make_cap(queue_valid_bits=36)
        ambiguous = timeline.correlate([1000, 10**9, 1002, 10_000_000], cal, cap, [])
        self.assertEqual(ambiguous["reason"], "ambiguous_epoch")

    def test_calibrated_intersection_excludes_transfer_retirement(self):
        # device tick 100 coincides with CPU time 1000.
        cal = make_cal(device_time=100, host_time=10, available=True)
        cap = make_cap(queue_valid_bits=64)
        overlap = timeline.correlate(
            [999, 10, 1001, 10_000_000],
            cal,
            cap,
            [make_sub(gpu={"start_tick": 130, "end_tick": 400}), make_sub(queue="transfer")],
        )
        self.assertEqual(overlap["intersection_ns"], 200)
        self.assertEqual(overlap["compute_ns"], 270)
        self.assertEqual(overlap["compute_wait_ns"], 900)

    def test_sequence_query_and_stale_submit(self):
        def read(seq=0, bid=0, extra=0):
            counters = make_counters(dispatches=1, submits=1)
            events = snapshot(
                counters,
                [make_sub(bid=bid), make_ker(bid=bid, name="other__spk_mul")],
                cap=make_cap(queue_valid_bits=64, transfer_valid_bits=64),
                seq=seq,
                cal=make_cal(device_time=100, host_time=10),
            )
            events[0]["totals"]["queries"] += extra
            return timeline.Timeline().read(events, counters, None, "initial", [3000, 30, 3000, 10_000_000])

        self.assertIn("other", read()["nodes"])
        for kw in ({"seq": 1}, {"bid": 1}, {"extra": 2}):
            with self.assertRaises(Reject):
                read(**kw)


if __name__ == "__main__":
    unittest.main()
