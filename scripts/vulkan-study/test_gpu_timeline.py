"""Adversarial scope, overlap and clock controls for the live collector."""

import tempfile
import unittest
from pathlib import Path

import gpu_nodes
import gpu_timeline as timeline
from raw_pairs import Reject
from test_gpu_trace import make_cal, make_cap, make_counters, make_ker, make_sub, make_xfer, snapshot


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

    def test_mapped_print_scope_and_source_drift(self):
        path = gpu_nodes.PIPELINE / "engine.cpp"
        source = (gpu_nodes.ROOT / path).read_text(encoding="utf8")
        render = gpu_nodes.sources()[path].split("bool spk::view::render(", 1)[1]
        # The mapping test precedes the miss branch. A hit must bypass all
        # three miss-only labels, including the print-side grid attachment.
        markers = (
            'cr_study::Scope trace_frame("other");',
            "result.print_cached = mapping == state.view_print_geometry;",
            "else if (!result.print_cached) {",
            'cr_study::stage = "film";',
            "if (!negative_for(session,",
            'cr_study::stage = "print";',
            "session->pipeline->set_print_exposure_map(",
            "!run_print_for(session,",
            'cr_study::stage = "pack";',
            "state.view_print_geometry = mapping;",
            "print = state.view_print;",
            'cr_study::stage = "view";',
            "if (request.sample_linear_print) {",
            "if (request.capture_linear_print) {",
        )
        offsets = [render.index(marker) for marker in markers]
        self.assertEqual(offsets, sorted(offsets))
        # All insertion anchors still match after this semantic change.
        mutated = source.replace(
            "mapping == state.view_print_geometry", "mapping != state.view_print_geometry"
        )
        self.assertNotEqual(source, mutated)
        with self.assertRaisesRegex(Reject, "pipeline source drift"):
            gpu_nodes.annotate(path.name, mutated)

    def test_subject_packing_stays_in_view_scope(self):
        path = gpu_nodes.PIPELINE / "view_process.cpp"
        view = gpu_nodes.sources()[path]
        markers = (
            'cr_study::Scope trace_view("view");',
            "pack_local_layers(req.local_layers, working_linear)",
            '"spk_view_local_linear"',
            "result.local_ms=ms(local_started);",
            'cr_study::stage = "pack";',
            "result.pack_ms += ms(pack_started);",
        )
        offsets = [view.index(marker) for marker in markers]
        self.assertEqual(offsets, sorted(offsets))
        source = (gpu_nodes.ROOT / path).read_text(encoding="utf8")
        mutated = source.replace("l.refinements", "{}", 1)
        self.assertNotEqual(source, mutated)
        with self.assertRaisesRegex(Reject, "pipeline source drift"):
            gpu_nodes.annotate(path.name, mutated)

    def test_union_does_not_count_overlap_twice(self):
        self.assertEqual(timeline.union([(3, 8), (1, 4), (2, 3), (10, 16), (16, 16)]), 13)
        with self.assertRaises(Reject):
            timeline.union([(4, 3)])

    def test_copy_drain_shares_the_event_lock_and_logs_after_unlock(self):
        inc = gpu_nodes.sources()[Path("engine/src/gpu/gpu_trace.inc")]
        record = inc.split("void copy_to_host(", 1)[1].split("copies_[copy_count_++]", 1)[0]
        self.assertLess(record.index("std::memcpy"), record.index("lock(pending_mutex_)"))
        drain = inc.split("void emit_snapshot()", 1)[1].split("lock(pending_mutex_)", 1)[1]
        locked, unlocked = drain.split("\n        }", 1)
        for marker in ("kernels.swap", "reads.assign", "copy_count_ = 0"):
            self.assertIn(marker, locked)
        self.assertNotIn("fprintf", locked)
        self.assertIn("CRREAD", unlocked)

    def test_calibration_jitter_can_precede_device_anchor(self):
        aligned = timeline.correlate(
            [999, 10, 1001, 10_000_000],
            make_cal(device_time=1000, host_time=10, available=True),
            make_cap(queue_valid_bits=64),
            [make_sub(gpu={"start_tick": 995, "end_tick": 1010})],
        )
        self.assertEqual(aligned["status"], "estimated")
        self.assertEqual(aligned["outside_ns"], 5)

    def test_hit_rejects_unassigned_kernel_and_malformed_copy(self):
        def run(stages, reads):
            n = len(stages)
            before = make_counters(dispatches=1, submits=1)
            after = make_counters(dispatches=1 + n, submits=2)
            submit = make_sub(
                bid=1,
                dispatches=n,
                threads=128 * n,
                mixed=True,
                xfer=make_xfer(readback={"ops": 1, "bytes": 32}),
            )
            events = [
                submit,
                *[make_ker(bid=1, name=s + "__spk_mul", qstart=2 * i + 2) for i, s in enumerate(stages)],
            ]
            t = timeline.Timeline()
            t.seq = 1
            return t.read(
                snapshot(after, events), after, before, "hit", [3000, 30, 3000, 10_000_000], reads
            )

        copies = [[2010, 2030, 32]]
        self.assertEqual(run(["view", "pack"], copies)["cpu"]["copy_ns"], 20)
        with self.assertRaisesRegex(Reject, "unexpected stage"):
            run(["view", "pack", "other"], copies)
        for malformed in ([[1, 2]], [True], [[3, 4, 32, 1]], [[1, 2, True]]):
            with self.assertRaisesRegex(Reject, "invalid readback record"):
                run(["view", "pack"], malformed)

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
