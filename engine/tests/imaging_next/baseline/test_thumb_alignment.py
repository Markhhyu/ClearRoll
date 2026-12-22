"""Synthetic counterexamples and fixed public-receipt checks for thumb_alignment."""

import math
import tempfile
import unittest
from pathlib import Path

import desktop_records as dr
import thumb_alignment as ta
from raw_checks import Reject

HERE = Path(__file__).parent
TOL = 1e-9


def close(test, got, expected, tol=TOL):
    test.assertIsInstance(got, (int, float))
    test.assertTrue(math.isfinite(got), (got, expected))
    test.assertLessEqual(abs(got - expected), tol, (got, expected))


def close_list(test, got, expected, tol=TOL):
    test.assertEqual(len(got), len(expected))
    for a, b in zip(got, expected, strict=True):
        close(test, a, b, tol)


def synthetic_points():
    return [
        {
            "t_s": 0.0,
            "wall_s": 100.0,
            "active_s": 0.0,
            "desktop_private_mib": 50.0,
            "host_private_mib": 1000.0,
            "webview2_private_mib": 500.0,
            "host_vram_mib": 900.0,
            "js_heap_mib": 200.0,
        },
        {
            "t_s": 100.0,
            "wall_s": 200.02,
            "active_s": 100.0,
            "desktop_private_mib": 52.0,
            "host_private_mib": 1010.0,
            "webview2_private_mib": 505.0,
            "host_vram_mib": 900.0,
            "js_heap_mib": 201.0,
            "latencies": [
                [10000, 20000, 500000],
                [14000, 20000, 500000],
                [24000, 30000, 600000],
                [54000, 10000, 400000],
            ],
        },
        {
            "t_s": 300.0,
            "wall_s": 400.03,
            "active_s": 300.0,
            "desktop_private_mib": 56.0,
            "host_private_mib": 1030.0,
            "webview2_private_mib": 515.0,
            "host_vram_mib": 900.0,
            "js_heap_mib": 203.0,
            "latencies": [
                [150000, 10000, 200000],
                [190000, 10000, 200000],
            ],
        },
    ]


SAMPLE_TIMES = [138.00, 140.10, 141.80, 143.50, 145.20, 146.90, 148.60, 150.30, 151.99, 153.72, 155.42]
SAMPLE_DESKTOP = [60.0, 70.0, 190.0, 45.0, 55.0, 60.0, 65.0, 62.0, 60.0, 65.0, 62.0]
SAMPLE_HOST = [1200.0, 1600.0, 1400.0, 1700.0, 1000.0, 1100.0, 1050.0, 980.0, 1800.0, 900.0, 1250.0]
SAMPLE_WEBVIEW = [480.0, 600.0, 450.0, 510.0, 490.0, 505.0, 495.0, 500.0, 520.0, 470.0, 530.0]


def synthetic_samples():
    return [
        {
            "wall_s": wall,
            "desktop_private_mib": desktop,
            "host_private_mib": host,
            "webview2_private_mib": webview,
        }
        for wall, desktop, host, webview in zip(
            SAMPLE_TIMES, SAMPLE_DESKTOP, SAMPLE_HOST, SAMPLE_WEBVIEW, strict=True
        )
    ]


def synthetic_soak():
    points = synthetic_points()
    samples = synthetic_samples()
    align = ta.alignment(points)
    windows = ta.late_windows(points, align)
    intervals = ta.sample_intervals(samples, "soak")
    return points, samples, align, windows, intervals


class StrictParsing(unittest.TestCase):
    def _records(self, text):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "input.jsonl"
            path.write_text(text, encoding="utf-8")
            return ta.read_strict(path)

    def test_duplicate_keys_rejected(self):
        with self.assertRaises(Reject):
            self._records('{"a":1,"a":2}\n')
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "stops.json"
            path.write_text('[[1,1,0,0],[2,1,2,1]]', encoding="utf-8")
            self.assertEqual(ta.read_json_strict(path), [[1, 1, 0, 0], [2, 1, 2, 1]])
            path.write_text('{"a":1,"a":2}', encoding="utf-8")
            with self.assertRaises(Reject):
                ta.read_json_strict(path)

    def test_non_finite_and_malformed_rejected(self):
        for text in ('{"a":NaN}\n', '{"a":Infinity}\n', '{"a":-Infinity}\n', '{"a":1e400}\n', '{"a":\n'):
            with self.subTest(text=text), self.assertRaises(Reject):
                self._records(text)
        with self.assertRaises(Reject):
            ta.alignment([{"t_s": 0.0, "wall_s": float("nan")}, {"t_s": 1.0, "wall_s": 2.0}])
        with self.assertRaises(Reject):
            ta.alignment([{"t_s": 10**30, "wall_s": 1.0}, {"t_s": 1.0, "wall_s": 2.0}])
        with self.assertRaises(Reject):
            self._records('{"a":' * 100 + "1" + "}" * 100 + "\n")
        with self.assertRaises(Reject):
            self._records('{"a":' * 2000 + "1" + "}" * 2000 + "\n")
        with self.assertRaises(Reject):
            self._records('{"a":' + "9" * 4301 + "}\n")

    def test_boolean_not_numeric(self):
        with self.assertRaises(Reject):
            ta.alignment([{"t_s": True, "wall_s": 1.0}, {"t_s": 1.0, "wall_s": 2.0}])
        points = synthetic_points()
        points[1]["latencies"][0][0] = True
        with self.assertRaises(Reject):
            ta.gaps(points)
        with self.assertRaises(Reject):
            ta.sample_intervals([{"wall_s": True}], "soak")


class SyntheticAlignmentAndGaps(unittest.TestCase):
    def test_alignment(self):
        out = ta.alignment(synthetic_points())
        self.assertEqual(set(out), set(ta.ALIGN_FIELDS))
        self.assertEqual(out["points"], 3)
        close(self, out["offset_lo_s"], 99.9995)
        close(self, out["offset_hi_s"], 100.0305)
        close(self, out["drift_s"], 0.031)
        close(self, out["point_offset_s"], 100.02)
        close(self, out["first_wall_s"], 100.0)
        close(self, out["last_wall_s"], 400.03)

    def test_alignment_rejects_clock_reversal_and_anchor_order(self):
        points = synthetic_points()
        points[2]["t_s"] = 50.0
        with self.assertRaises(Reject):
            ta.alignment(points)
        points = synthetic_points()
        points[0]["wall_s"] = 100.05
        with self.assertRaises(Reject):
            ta.alignment(points)

    def test_gaps_and_decomposition(self):
        gaps = ta.gaps(synthetic_points())
        self.assertEqual(len(gaps), 4)
        expected = [
            (1, 0, 1, 4000, 20.0, 500.0, 3500.0, 0),
            (1, 1, 2, 10000, 20.0, 500.0, 9500.0, 1),
            (1, 2, 3, 30000, 30.0, 600.0, 29400.0, 1),
            (2, 0, 1, 40000, 10.0, 200.0, 39800.0, 1),
        ]
        for gap, values in zip(gaps, expected, strict=True):
            self.assertEqual(set(gap), set(ta.GAP_FIELDS))
            seg, before, after, total, live, bounded, unknown, over = values
            self.assertEqual((gap["segment"], gap["before"], gap["after"]), (seg, before, after))
            self.assertEqual(gap["gap_ms"], total)
            self.assertEqual(gap["over"], over)
            close(self, gap["live_ms"], live)
            close(self, gap["bounded_ms"], bounded)
            close(self, gap["unknown_ms"], unknown)
            close(self, gap["gap_lo_ms"], total - 1.0)
            close(self, gap["gap_hi_ms"], total + 1.0)
            close(self, gap["bounded_lo_ms"], bounded - 0.0005)
            close(self, gap["bounded_hi_ms"], bounded + 0.0005)
            close(self, gap["unknown_lo_ms"], max(0.0, total - 1.0 - (bounded + 0.0005)))
            close(self, gap["unknown_hi_ms"], total + 1.0 - (bounded - 0.0005))
        target = gaps[1]
        self.assertEqual(target["gap_ms"], 10000)
        close(self, target["bounded_ms"], 500.0)
        close(self, target["unknown_ms"], 9500.0)
        close(self, target["unknown_lo_ms"], 9498.9995)
        close(self, target["unknown_hi_ms"], 9501.0005)
        near = synthetic_points()[:2]
        near[1]["latencies"] = [[10000, 10000, 100000], [15000, 10000, 200000]]
        threshold = ta.gaps(near)[0]
        self.assertEqual(threshold["gap_ms"], 5000)
        self.assertEqual(threshold["over"], 2)
        rounded = synthetic_points()[:2]
        rounded[1]["latencies"] = [[10000, 10000, 500400], [10500, 10000, 600000]]
        accepted = ta.gaps(rounded)[0]
        self.assertEqual(accepted["gap_ms"], 500)
        close(self, accepted["bounded_ms"], 500.4)
        close(self, accepted["unknown_ms"], 0.0)
        close(self, accepted["unknown_hi_ms"], 0.6005)

    def test_gap_rejections(self):
        points = synthetic_points()
        points[1]["latencies"] = [[10000, 20000, 500000], [10400, 20000, 500000]]
        with self.assertRaises(Reject):
            ta.gaps(points)
        points = synthetic_points()
        points[1]["latencies"] = [[10000, 20000, 502000], [10500, 20000, 600000]]
        with self.assertRaises(Reject):
            ta.gaps(points)
        points = synthetic_points()
        points[1]["latencies"][0][0] = 100001
        with self.assertRaises(Reject):
            ta.gaps(points)
        points = synthetic_points()
        points[1]["latencies"][1][0] = 10000
        with self.assertRaises(Reject):
            ta.gaps(points)


class SyntheticIntervalsWindowsAndGroups(unittest.TestCase):
    def test_sample_intervals_soak_and_control(self):
        _, _, _, _, intervals = synthetic_soak()
        expected = [
            [137.9995, 138.4505],
            [140.0995, 140.1505],
            [141.7995, 141.8505],
            [143.4995, 143.5505],
            [145.1995, 145.2505],
            [146.8995, 146.9505],
            [148.5995, 148.6505],
            [150.2995, 150.3405],
            [151.9895, 152.0705],
            [153.7195, 153.7705],
            [155.4195, None],
        ]
        self.assertEqual(len(intervals), len(expected))
        for got, want in zip(intervals, expected, strict=True):
            close(self, got[0], want[0])
            if want[1] is None:
                self.assertIsNone(got[1])
            else:
                close(self, got[1], want[1])
        control = ta.sample_intervals(
            [{"wall_s": 1.0, "through": 1.2}, {"wall_s": 2.7, "through": 2.9}], "control"
        )
        close_list(self, control[0], [0.9995, 1.2005])
        close_list(self, control[1], [2.6995, 2.9005])

    def test_sample_interval_rejections(self):
        with self.assertRaises(Reject):
            ta.sample_intervals([{"wall_s": 1.0}, {"wall_s": 2.6}], "soak")
        with self.assertRaises(Reject):
            ta.sample_intervals([{"wall_s": 1.0, "through": 6.5}], "control")
        with self.assertRaises(Reject):
            ta.sample_intervals([{"wall_s": 1.0, "through": 0.5}], "control")

    def test_late_windows(self):
        _, _, _, windows, _ = synthetic_soak()
        self.assertEqual(len(windows), 2)
        self.assertEqual(set(windows[0]), set(ta.WINDOW_FIELDS))
        close_list(
            self,
            [windows[0][key] for key in ("start_lo_s", "start_hi_s", "end_lo_s", "end_hi_s")],
            [139.999, 140.031, 151.999, 152.031],
        )
        close(self, windows[0]["point_start_s"], 140.02)
        close(self, windows[0]["point_end_s"], 152.02)
        close_list(
            self,
            [windows[1][key] for key in ("start_lo_s", "start_hi_s", "end_lo_s", "end_hi_s")],
            [279.999, 280.031, 287.999, 288.031],
        )
        short = synthetic_points()[:2]
        short[1]["latencies"] = [[10000, 20000, 500000], [20000, 20000, 500000]]
        with self.assertRaises(Reject):
            ta.late_windows(short, ta.alignment(short))

    def test_classify_point_clock_vs_interval(self):
        points, samples, _, windows, intervals = synthetic_soak()
        out = ta.classify(samples, intervals, windows, points)
        self.assertEqual(set(out), {"point_clock", "interval"})
        point = out["point_clock"]
        interval = out["interval"]
        self.assertEqual(point["counts"], [8, 0, 3])
        self.assertEqual(interval["counts"], [7, 2, 2])
        self.assertEqual(point["exceed"]["host"], [3, 0, 0])
        self.assertEqual(point["exceed"]["desktop"], [1, 0, 0])
        self.assertEqual(interval["exceed"]["host"], [2, 1, 0])
        self.assertEqual(interval["exceed"]["desktop"], [1, 0, 0])
        close_list(self, point["peaks"]["host_private_mib"][0], [1800.0, 151.99])
        close_list(self, point["peaks"]["host_private_mib"][2], [1250.0, 155.42])
        close_list(self, interval["peaks"]["host_private_mib"][0], [1700.0, 143.50])
        close_list(self, interval["peaks"]["host_private_mib"][1], [1800.0, 151.99])
        close_list(self, interval["peaks"]["host_private_mib"][2], [1200.0, 138.00])
        close_list(self, interval["peaks"]["desktop_private_mib"][1], [62.0, 155.42])
        close_list(self, interval["peaks"]["desktop_private_mib"][2], [65.0, 153.72])
        with self.assertRaises(Reject):
            ta.classify(samples, intervals[:-1], windows, points)

    def test_rest_trend_and_group_clock_split(self):
        points, samples, align, windows, _ = synthetic_soak()
        out = ta.rest(points, samples, align, windows)
        self.assertEqual(set(out), {"count", "point_clock_groups", "interval_groups", "metrics"})
        self.assertEqual(out["count"], 3)
        self.assertEqual(out["point_clock_groups"], [0, 0, 3])
        self.assertEqual(out["interval_groups"], [0, 1, 2])
        expected = {
            "desktop_private_mib": [50.0, 56.0, 56.0, 190.0, 72.0, 72.0, 0.0],
            "host_private_mib": [1000.0, 1030.0, 1030.0, 1800.0, 360.0, 360.0, 0.0],
            "webview2_private_mib": [500.0, 515.0, 515.0, 600.0, 180.0, 180.0, 0.0],
            "host_vram_mib": [900.0, 900.0, 900.0, None, 0.0, 0.0, 0.0],
            "js_heap_mib": [200.0, 203.0, 203.0, None, 36.0, 36.0, 0.0],
        }
        for name, values in expected.items():
            row = out["metrics"][name]
            self.assertEqual(set(row), set(ta.REST_FIELDS))
            for key, value in zip(ta.REST_FIELDS, values, strict=True):
                if value is None:
                    self.assertIsNone(row[key])
                else:
                    close(self, row[key], value)
        empty = ta.rest(points, [], align, windows)
        for metric in ta.METRICS:
            self.assertIsNone(empty["metrics"][metric]["sample_top"])
        points[1]["js_heap_mib"] = None
        with self.assertRaises(Reject):
            ta.rest(points, samples, align, windows)

    def test_recovery_and_unknown_upper_bound(self):
        points, samples, _, _, intervals = synthetic_soak()
        baseline = {metric: points[0][metric] for metric in ta.METRICS}
        out = ta.recovery(samples, intervals, baseline)
        expected = {
            "desktop_private_mib": {
                "peak": [190.0, 141.80],
                "peak_window": [141.7995, 141.8505],
                "next": [45.0, 143.50],
                "base": 50.0,
                "state": 3,
                "return_index": 3,
                "return_wall_s": 143.50,
                "return_lag_s": 1.70,
                "lag_lo_s": 1.649,
                "lag_hi_s": 1.751,
                "min_after": [45.0, 143.50],
                "tail": 62.0,
            },
            "host_private_mib": {
                "peak": [1800.0, 151.99],
                "peak_window": [151.9895, 152.0705],
                "next": [900.0, 153.72],
                "base": 1000.0,
                "state": 3,
                "return_index": 9,
                "return_wall_s": 153.72,
                "return_lag_s": 1.73,
                "lag_lo_s": 1.649,
                "lag_hi_s": 1.781,
                "min_after": [900.0, 153.72],
                "tail": 1250.0,
            },
            "webview2_private_mib": {
                "peak": [600.0, 140.10],
                "peak_window": [140.0995, 140.1505],
                "next": [450.0, 141.80],
                "base": 500.0,
                "state": 3,
                "return_index": 2,
                "return_wall_s": 141.80,
                "return_lag_s": 1.70,
                "lag_lo_s": 1.649,
                "lag_hi_s": 1.751,
                "min_after": [450.0, 141.80],
                "tail": 520.0,
            },
        }
        for name, want in expected.items():
            row = out[name]
            self.assertEqual(set(row), set(ta.RECOVERY_FIELDS))
            for key in ("peak", "peak_window", "next", "min_after"):
                close_list(self, row[key], want[key])
            for key in ("base", "return_wall_s", "return_lag_s", "lag_lo_s", "lag_hi_s", "tail"):
                close(self, row[key], want[key])
            self.assertEqual(row["state"], want["state"])
            self.assertEqual(row["return_index"], want["return_index"])
        zero = {metric: 0.0 for metric in ta.METRICS}
        unrecovered = ta.recovery(samples, intervals, zero)
        for row in unrecovered.values():
            self.assertEqual(row["state"], 2)
            self.assertEqual(row["return_index"], -1)
            close(self, row["return_wall_s"], -1.0)
            close(self, row["return_lag_s"], -1.0)
            close(self, row["lag_lo_s"], -1.0)
            close(self, row["lag_hi_s"], -1.0)
        short = [
            {"wall_s": 1.0, "desktop_private_mib": 5.0, "host_private_mib": 5.0, "webview2_private_mib": 5.0},
            {"wall_s": 2.7, "desktop_private_mib": 20.0, "host_private_mib": 20.0, "webview2_private_mib": 20.0},
            {"wall_s": 4.4, "desktop_private_mib": 1.0, "host_private_mib": 1.0, "webview2_private_mib": 1.0},
        ]
        intervals = ta.sample_intervals(short, "soak")
        unknown_baseline = {metric: 2.0 for metric in ta.METRICS}
        unknown = ta.recovery(short, intervals, unknown_baseline)
        for row in unknown.values():
            self.assertEqual(row["state"], 1)
            self.assertEqual(row["return_index"], 2)
            close(self, row["lag_lo_s"], 1.649)
            self.assertIsNone(row["lag_hi_s"])
        never = ta.recovery(short, intervals, {metric: 100.0 for metric in ta.METRICS})
        for row in never.values():
            self.assertEqual(row["state"], 0)
            self.assertEqual(row["return_index"], -1)
        two = short[:2]
        two_intervals = ta.sample_intervals(two, "soak")
        two_out = ta.recovery(two, two_intervals, unknown_baseline)
        for row in two_out.values():
            self.assertEqual(row["state"], 2)
            self.assertIsNone(row["tail"])


class EvidenceBoundary(unittest.TestCase):
    def test_halt_boundary_synthetic(self):
        series = [{"wall_s": 1.0, "through": 1.1}, {"wall_s": 2.7, "through": 2.8}]
        rows = [{}] * 9 + [{"interrupted": series}] + [{}, {}] + [{"stop": "adapter", "used": 7042, "temp": 58}]
        evidence = {"O": {"repeat": {"curves": {"host_private_mib": list(range(11))}}}, "A": {}}
        out = ta.halt_boundary(rows, evidence)
        self.assertEqual(set(out), set(ta.HALT_FIELDS))
        self.assertEqual(
            (out["complete"], out["interrupted"], out["samples"], out["stop_used"], out["stop_temp"]),
            (2, 1, 2, 7042, 58),
        )
        close(self, out["last_wall_s"], 2.7)
        close(self, out["last_through_s"], 2.8)
        self.assertEqual(
            (out["same_time_host"], out["splice"], out["recovery_windows"], out["recovery_arms"]),
            (0, 0, 5, 2),
        )

    def test_halt_boundary_rejects_splice_and_backfill(self):
        series = [{"wall_s": 1.0, "through": 1.1}]
        rows = [{}] * 9 + [{"interrupted": series}] + [{}, {}] + [{"stop": "adapter", "used": 7042, "temp": 58}]
        evidence = {"O": {"repeat": {"curves": {"host_private_mib": list(range(11))}}}, "A": {}}
        with self.assertRaises(Reject):
            ta.halt_boundary(rows[:-1], evidence)
        with self.assertRaises(Reject):
            ta.halt_boundary(rows[:-1] + [{"stop": "adapter", "used": 7042, "temp": 58, "reason": 3}], evidence)
        with self.assertRaises(Reject):
            ta.halt_boundary(rows, dict(evidence, B={}))
        bad = list(rows)
        bad[-1] = {"stop": "adapter", "used": -1, "temp": 58}
        with self.assertRaises(Reject):
            ta.halt_boundary(bad, evidence)

    def test_p03_identity_and_fake_truncation(self):
        p03_path = HERE / "desktop_p03.jsonl"
        stops_path = HERE / "desktop_stops.json"
        out = ta.p03(p03_path, stops_path)
        self.assertEqual(
            out,
            {
                "done": 1,
                "desktop_marks": 0,
                "stop_line": 3,
                "stop_index_reason": 2,
                "cause_known": 0,
                "pilot_rejected": 1,
                "quarantined": 1,
            },
        )
        raw = p03_path.read_text(encoding="utf-8").splitlines()
        with self.assertRaises(Reject):
            ta.p03(ta.read_strict(p03_path), [[1, 1, 0, 0], [2, 1, 2, 1]])
        with self.assertRaises(Reject):
            ta.p03(p03_path, [[1, 1, 0, 0], [2, 1, 2, 1]])
        ta._check_export({"export": "D128", "zones": [10048, 2127027, 4062578, 3106874]}, "D128")
        for bad in (
            {"export": "D128"},
            {"export": "D128", "zones": [1, 2, 3]},
            {"export": "D128", "zones": [1, 2, 3, -1]},
            {"export": "D128", "zones": [1, 2, 3, True]},
            {"export": "O128", "zones": [1, 2, 3, 4], "extra": 1},
        ):
            with self.subTest(bad=bad), self.assertRaises(Reject):
                ta._check_export(bad, "D128")
        with tempfile.TemporaryDirectory() as folder:
            fake = Path(folder) / "desktop_p03.jsonl"
            fake.write_text("\n".join(raw[-4:]) + "\n", encoding="utf-8")
            with self.assertRaises(Reject):
                ta.p03(fake, stops_path)
            mutated = list(raw)
            mutated[30] = mutated[30].replace('"matched":0', '"matched":1')
            fake.write_text("\n".join(mutated) + "\n", encoding="utf-8")
            with self.assertRaises(Reject):
                ta.p03(fake, stops_path)
            empty_metrics = list(raw)
            empty_metrics[1] = '{"setup":"B0","metrics":{}}'
            fake.write_text("\n".join(empty_metrics) + "\n", encoding="utf-8")
            with self.assertRaises(Reject):
                ta.p03(fake, stops_path)
            bad_stops = Path(folder) / "stops.json"
            bad_stops.write_text("[[1,1,0,0],[2,1,2,1],[3,1,0,0]]", encoding="utf-8")
            with self.assertRaises(Reject):
                ta.p03(p03_path, bad_stops)
            crlf_rows = Path(folder) / "p03-crlf.jsonl"
            crlf_rows.write_bytes(
                p03_path.read_text(encoding="utf-8").replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r\n").encode("utf-8")
            )
            crlf_stops = Path(folder) / "stops-crlf.json"
            crlf_stops.write_bytes(
                stops_path.read_text(encoding="utf-8").replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r\n").encode("utf-8")
            )
            self.assertEqual(ta.p03(crlf_rows, crlf_stops), out)


class FixedReceipts(unittest.TestCase):
    def test_long04(self):
        out = ta.soak_archive(HERE / "desktop_soak.jsonl")
        history = out["history"]
        self.assertEqual(history["checks"], 13)
        self.assertEqual(history["samples"], 2088)
        self.assertEqual(history["extra_samples"], 0)
        self.assertEqual(history["gap_ms"], 7482)
        self.assertEqual(history["failed_count"], 5)
        self.assertEqual(
            history["failed"],
            [
                "desktop_private_mib/ols",
                "desktop_private_mib/peak",
                "desktop_private_mib/slope",
                "gap",
                "host_private_mib/peak",
            ],
        )
        self.assertEqual(out["samples"], 2088)
        self.assertEqual(out["extra"], 0)
        self.assertEqual(out["windows"], 12)
        self.assertEqual(out["boundary"], {"reason_backfilled": 0, "through_known": 0})
        align = out["align"]
        close(self, align["offset_lo_s"], 462.4645)
        close(self, align["offset_hi_s"], 462.5467999999527, 1e-6)
        close(self, align["point_offset_s"], 462.5455, 1e-6)
        gaps = out["gaps"]
        self.assertEqual(gaps["count"], 2538)
        self.assertEqual(gaps["uncertain"], [])
        long_gaps = gaps["long"]
        self.assertEqual(len(long_gaps), 2)
        first, second = long_gaps
        self.assertEqual((first["segment"], first["before"], first["after"]), (12, 2, 3))
        self.assertEqual(first["gap_ms"], 7383)
        close(self, first["live_ms"], 20.6)
        close(self, first["bounded_ms"], 571.8)
        close(self, first["unknown_ms"], 6811.2)
        self.assertEqual((second["segment"], second["before"], second["after"]), (12, 62, 63))
        self.assertEqual(second["gap_ms"], 7482)
        close(self, second["live_ms"], 67.8)
        close(self, second["bounded_ms"], 661.7)
        close(self, second["unknown_ms"], 6820.3)
        point = out["classify"]["point_clock"]
        interval = out["classify"]["interval"]
        self.assertEqual(point["counts"], [1627, 0, 461])
        self.assertEqual(interval["counts"], [1626, 2, 460])
        self.assertEqual(point["exceed"]["host"], [265, 0, 118])
        self.assertEqual(interval["exceed"]["host"], [265, 1, 117])
        self.assertEqual(point["exceed"]["desktop"], [3, 0, 0])
        self.assertEqual(interval["exceed"]["desktop"], [3, 0, 0])
        rest = out["rest"]["metrics"]
        close(self, rest["desktop_private_mib"]["first"], 63.98828125)
        close(self, rest["desktop_private_mib"]["last"], 68.77734375)
        close(self, rest["desktop_private_mib"]["rest_top"], 68.77734375)
        close(self, rest["desktop_private_mib"]["sample_top"], 207.29296875)
        close(self, rest["desktop_private_mib"]["ts"], 3.74, 0.01)
        close(self, rest["desktop_private_mib"]["ols"], 2.69, 0.01)
        close(self, rest["desktop_private_mib"]["net"], 2.75, 0.01)
        close(self, rest["host_private_mib"]["sample_top"], 3770.29296875)
        close(self, rest["host_private_mib"]["ts"], 3.78, 0.01)
        close(self, rest["host_private_mib"]["ols"], 21.13, 0.01)
        close(self, rest["host_private_mib"]["net"], 3.13, 0.01)
        close(self, rest["webview2_private_mib"]["ts"], -100.40, 0.01)
        close(self, rest["webview2_private_mib"]["ols"], -92.88, 0.01)
        close(self, rest["webview2_private_mib"]["net"], -86.63, 0.01)
        close(self, rest["host_vram_mib"]["rest_top"], 1529.69921875)
        self.assertIsNone(rest["host_vram_mib"]["sample_top"])
        close(self, rest["host_vram_mib"]["ts"], 0.0)
        close(self, rest["host_vram_mib"]["ols"], 12.22, 0.01)
        self.assertIsNone(rest["js_heap_mib"]["sample_top"])
        close(self, rest["js_heap_mib"]["ts"], -2.39, 0.01)
        close(self, rest["js_heap_mib"]["ols"], -24.92, 0.01)
        close(self, rest["js_heap_mib"]["net"], -21.45, 0.01)
        recovery = out["recovery"]
        close(self, recovery["desktop_private_mib"]["peak"][0], 207.29296875)
        close(self, recovery["desktop_private_mib"]["peak"][1], 1479.556)
        self.assertEqual(recovery["desktop_private_mib"]["state"], 3)
        close(self, recovery["desktop_private_mib"]["return_lag_s"], 16.156, 0.002)
        close(self, recovery["host_private_mib"]["peak"][0], 3770.29296875)
        close(self, recovery["host_private_mib"]["peak"][1], 2957.336)
        self.assertEqual(recovery["host_private_mib"]["state"], 3)
        close(self, recovery["host_private_mib"]["return_lag_s"], 10.651, 0.002)
        close(self, recovery["webview2_private_mib"]["peak"][0], 1322.82421875)
        close(self, recovery["webview2_private_mib"]["peak"][1], 793.382)
        self.assertEqual(recovery["webview2_private_mib"]["state"], 3)
        close(self, recovery["webview2_private_mib"]["return_lag_s"], 8.889, 0.002)

    def test_soak_keeps_post_checkpoint_dynamic_sample(self):
        rows = dr.unpack(ta.read_strict(HERE / "desktop_soak.jsonl"), "soak")
        last_point = max(index for index, row in enumerate(rows) if "point" in row)
        end = next(index for index, row in enumerate(rows) if "end" in row)
        template = next(row["sample"] for row in reversed(rows[:last_point]) if "sample" in row)
        extra = dict(template)
        last_wall = rows[last_point]["point"]["wall_s"]
        extra["wall_s"] = last_wall + 1.0
        extra["desktop_private_mib"] = 999.0
        rows.insert(end, {"sample": extra})
        out = ta.soak(rows)
        self.assertEqual(out["extra"], 1)
        self.assertEqual(out["history"]["extra_samples"], 1)
        self.assertEqual(out["samples"], 2089)
        self.assertEqual(out["rest"]["metrics"]["desktop_private_mib"]["sample_top"], 999.0)
        self.assertEqual(out["recovery"]["desktop_private_mib"]["peak"], [999.0, last_wall + 1.0])
        self.assertEqual(sum(out["classify"]["interval"]["counts"]), 2089)

    def test_soak_rejects_splice_backfill_and_bool(self):
        rows = dr.unpack(ta.read_strict(HERE / "desktop_soak.jsonl"), "soak")
        sample = next(row["sample"] for row in rows if "sample" in row)
        sample["reason"] = "gap"
        with self.assertRaises(Reject):
            ta.soak(rows)
        rows = dr.unpack(ta.read_strict(HERE / "desktop_soak.jsonl"), "soak")
        sample = next(row["sample"] for row in rows if "sample" in row)
        sample["desktop_private_mib"] = True
        with self.assertRaises(Reject):
            ta.soak(rows)
        rows = dr.unpack(ta.read_strict(HERE / "desktop_soak.jsonl"), "soak")
        points = [index for index, row in enumerate(rows) if "point" in row]
        rows[points[1]], rows[points[2]] = rows[points[2]], rows[points[1]]
        with self.assertRaises(Reject):
            ta.soak(rows)

    def test_n02(self):
        out = ta.halted_archive(HERE / "desktop_halted.jsonl")
        boundary = out["boundary"]
        self.assertEqual(set(boundary), set(ta.HALT_FIELDS))
        self.assertEqual(
            (boundary["complete"], boundary["interrupted"], boundary["samples"], boundary["stop_used"], boundary["stop_temp"]),
            (2, 1, 429, 7042, 58),
        )
        close(self, boundary["last_wall_s"], 428.0457915506922, 1e-6)
        close(self, boundary["last_through_s"], 428.0938135506585, 1e-6)
        self.assertEqual(
            (boundary["same_time_host"], boundary["splice"], boundary["recovery_windows"], boundary["recovery_arms"]),
            (0, 0, 5, 2),
        )
        self.assertEqual(set(out["recovery"]), {"O", "A"})
        close(self, out["recovery"]["O"]["repeat"]["host_private_mib"][1], 3805.92578125, 1e-6)

    def test_archive_identity_rejects_mutation(self):
        for name, fn in (
            ("desktop_soak.jsonl", ta.soak_archive),
            ("desktop_halted.jsonl", ta.halted_archive),
        ):
            raw = (HERE / name).read_bytes()
            with tempfile.TemporaryDirectory() as folder:
                bad = Path(folder) / name
                bad.write_bytes(raw[:-2] + b"\n")
                with self.subTest(name=name), self.assertRaises(Reject):
                    fn(bad)


if __name__ == "__main__":
    unittest.main()
