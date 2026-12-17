"""Adversarial traces independent of the candidate generator."""

import tempfile
import unittest
from pathlib import Path

import dir_overlay
import dir_study
import dir_trace as trace
from raw_pairs import Reject


class Contract(unittest.TestCase):
    def setUp(self):
        self.cap = {"supported": True, "queue_valid_bits": 36, "period_ns": 2}
        self.parents = {1: {"gpu": {"start_tick": 2**36 - 10, "end_tick": 105}, "queue": "compute"}}
        self.prefix = ["film__spk_upsample_expose_image_push", "film__spk_log_curves_push"]
        self.tail = ["print__spk_lincomb3_push"]
        self.names = (
            self.prefix
            + [f"film__{scope}__{kernel}" for scope, kernel in trace.expected(False)]
            + self.tail
        )
        self.rows = [
            {"name": k, "bid": 1, "gpu": {"start_tick": (i - 10) % 2**36, "end_tick": (i - 4) % 2**36}}
            for i, k in enumerate(self.names)
        ]

    def run_trace(self):
        return trace.windows(self.rows, self.parents, self.cap, False, True)

    def test_wrapped_union(self):
        result = self.run_trace()
        self.assertEqual(result["dir"], 41 * 2 / 1e6)
        self.assertEqual(result["edge"], 7 * 2 / 1e6)
        self.assertEqual(self.names.count("film__dual__" + trace.L), 9)
        self.assertEqual(sum(n.endswith(trace.H) for n in self.names), 10)
        self.assertEqual(trace.classify(self.prefix + self.tail, False, False), [])

    def test_wrong_source_or_order(self):
        for name in ("film__halation__" + trace.H, "film__" + trace.H, "film__same_0__" + trace.V):
            with self.subTest(name=name), self.assertRaises(Reject):
                self.rows[7]["name"] = name
                self.run_trace()
        for names in (self.names[:-1], self.names[:8] + self.names[9:], self.names + self.tail):
            with self.assertRaises(Reject):
                trace.classify(names, False, True)
        with self.assertRaises(Reject):
            trace.classify(self.names, False, False)
        with self.assertRaises(Reject):
            trace.classify(self.names, True, True)

    def test_invalid_windows(self):
        for stamp in (None, {"start_tick": 1, "end_tick": 106}, {"start_tick": 4, "end_tick": 3}):
            with self.assertRaises(Reject):
                self.rows[4]["gpu"] = stamp
                self.run_trace()
        self.cap["supported"] = False
        with self.assertRaises(Reject):
            self.run_trace()

    def test_fused_window(self):
        names = (
            self.prefix + [f"film__{scope}__{kernel}" for scope, kernel in trace.expected(True)] + self.tail
        )
        rows = [
            {"name": name, "bid": 1, "gpu": {"start_tick": 2 * i, "end_tick": 2 * i + 1}}
            for i, name in enumerate(names)
        ]
        result = trace.windows(rows, self.parents, self.cap, True, True)
        self.assertEqual(result["iir_and_combinations"], 28 * 2 / 1e6)
        self.assertEqual(result["edge"], result[trace.F])

    def test_invalid_capability(self):
        for key, value in (("period_ns", float("inf")), ("period_ns", True), ("queue_valid_bits", 35)):
            with self.assertRaises(Reject):
                trace.windows(self.rows, self.parents, {**self.cap, key: value}, False, True)
        self.rows[7]["gpu"]["start_tick"] += 2**36
        with self.assertRaises(Reject):
            self.run_trace()

    def test_late_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "overlay"
            with self.assertRaises(Reject):
                dir_overlay.generate(out, True, "bad")
            self.assertFalse(out.exists())

    def test_pairing(self):
        self.assertEqual(len(dir_study.PLAN), 64)
        rows = [
            (
                g,
                o,
                k,
                {
                    "switch": 2 if k in "AT" else 1,
                    "dir": 1,
                    "heap_mib": 3,
                    "rss_mib": 4,
                    "edge": 1,
                    "iir_and_combinations": 1,
                    "submits": 10,
                    "dispatches": 50 - int(k == "U"),
                },
            )
            for g, o, k in dir_study.PLAN
        ]
        for broken in (rows[:-1], list(reversed(rows)), rows + [rows[0]]):
            with self.assertRaises(Reject):
                dir_study.summarize(broken)
        self.assertEqual(dir_study.summarize(rows)["AB"]["switch"]["paired"]["pct"]["interval"], [-50, -50])
        for value in (-3, float("nan"), True, 0):
            rows[0][3]["switch"] = value
            with self.assertRaises(Reject):
                dir_study.summarize(rows)

    def test_second_open(self):
        host = object.__new__(dir_study.Host)
        host.sessions = ["already opened"]
        with self.assertRaises(Reject):
            host.request("open")

    def test_build_separation(self):
        with tempfile.TemporaryDirectory() as tmp:
            for candidate in (False, True):
                for mode in ("trace", "plain", "chart"):
                    out = Path(tmp) / f"{candidate}-{mode}"
                    dir_overlay.generate(out, candidate, mode)
                    pipe = (out / dir_overlay.PIPE).read_text("utf8")
                    self.assertEqual("chart.f32" in pipe, mode == "chart")
                    self.assertEqual("film__dual" in pipe, mode == "trace")
                    self.assertEqual((out / dir_overlay.SHADER).exists(), candidate)
                    self.assertEqual('dispatch("spk_dir_eff"' in pipe, candidate)
                    self.assertEqual(
                        "SPK_PUSH_spk_dir_eff" in (out / dir_overlay.BIND).read_text("utf8"), candidate
                    )
                    with self.assertRaises(Reject):
                        dir_overlay.generate(out, candidate, mode)


if __name__ == "__main__":
    unittest.main()
