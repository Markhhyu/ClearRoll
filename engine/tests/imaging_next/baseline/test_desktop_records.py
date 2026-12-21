"""The retained failure and its counterexamples are part of the regression suite."""

import unittest
from pathlib import Path

import desktop_quality as quality
import desktop_records as dr
import navigation_halt as stop
from raw_checks import Reject

HERE = Path(__file__).parent


def receipt(phase):
    return dr.unpack(dr.read_records(HERE / f"desktop_{phase}.jsonl"), phase)


class DesktopRecords(unittest.TestCase):
    def test_primary_failure(self):
        rows = receipt("soak")
        self.assertEqual(dr.unpack(list(dr.compact(rows, "soak")), "soak"), rows)
        result = dr.audit(rows, "soak")
        self.assertEqual(result["checks"], 13)
        self.assertEqual(result["performance"][:2], [2550, 0])
        self.assertEqual(result["gap"], 7482)
        self.assertEqual(
            result["failed"],
            [
                "gap",
                "desktop_private_mib/slope",
                "desktop_private_mib/ols",
                "desktop_private_mib/peak",
                "host_private_mib/peak",
            ],
        )
        self.assertAlmostEqual(result["trend"]["host_private_mib"][2], 3770.29296875)
        self.assertEqual(result["metrics"]["wrong"], 0)
        self.assertEqual(result["cal"]["comparisons"], 16)
        with self.assertRaises(Reject):
            dr.audit(rows, "sync")
        with self.assertRaises(Reject):
            dr.audit(rows[:-1], "soak")

    def test_after_checkpoint_is_still_a_peak(self):
        rows = receipt("soak")
        end = next(i for i, row in enumerate(rows) if "end" in row)
        sample = next(row["sample"] for row in reversed(rows) if "sample" in row)
        clock = rows[end - 1]["point"]["wall_s"]
        rows.insert(
            end,
            {"sample": dict(sample, webview2_private_mib=1600, wall_s=clock + 0.01)},
        )
        result = dr.audit(rows, "soak")
        self.assertEqual(result["extra_samples"], 1)
        self.assertIn("webview2_private_mib/peak", result["failed"])

    def test_corruption(self):
        rows = receipt("soak")
        points = [x["point"] for x in rows if "point" in x]
        for key, v in [
            ("lane_errors", 1),
            ("host_active_sessions", 2),
            ("queue", 1),
            ("active", 1),
            ("stale_urls", 999),
            ("live_print_urls", 5),
            ("discarded", 0),
            ("host_private_mib", float("nan")),
        ]:
            point = points[6]
            with self.subTest(key=key):
                old = point[key]
                point[key] = v
                with self.assertRaises(Reject):
                    dr.audit(rows, "soak")
                point[key] = old

    def test_isolated_run(self):
        packed = dr.read_records(HERE / "desktop_halted.jsonl")
        rows = stop.restore(packed)
        self.assertEqual(list(stop.archive(rows)), packed)
        evidence = stop.halt(rows)
        self.assertEqual(set(evidence), {"O", "A"})
        self.assertAlmostEqual(evidence["O"]["repeat"]["busy"][3], 3805.92578125)
        for mutation in (
            "missing",
            "zeros",
            "gap",
            "oversubmit",
            "live",
            "drops",
            "template",
            "mix",
        ):
            with self.subTest(mutation=mutation):
                trial = stop.restore(dr.read_records(HERE / "desktop_halted.jsonl"))
                series = trial[9]["interrupted"]
                report = trial[5]["report"]
                if mutation == "zeros":
                    for row in series:
                        row["wall_s"] = row["through"] = 0
                elif mutation == "gap":
                    for row in series[300:]:
                        row["wall_s"] += 10
                        row["through"] += 10
                elif mutation == "missing":
                    for row in series:
                        row.pop("host_vram_mib", None)
                elif mutation == "oversubmit":
                    report["rests"][-1][7] += 1
                    report["rests"][-1][9] += 1
                elif mutation == "live":
                    report["rows"][-1][4] = -1
                elif mutation == "drops":
                    report["rests"][-1][7] -= 53
                    report["rests"][-1][8] += 53
                elif mutation == "template":
                    report["series"][6] = 2
                else:
                    trial[9] = trial[5]
                with self.assertRaises(Reject):
                    stop.halt(trial)

    def test_diagnostic_is_not_a_main_result(self):
        records = dr.read_records(HERE / "desktop_diagnostic.jsonl")
        result = quality.diagnostic(records)
        self.assertTrue(result["diagnostic_only"])
        self.assertEqual(
            [result[k] for k in ("processes", "matched", "edits", "exports", "jpeg")],
            [8, 508, 464, 24, 100],
        )
        self.assertEqual(result["groups"]["O128B"]["thumb"][-1], 20)
        with self.assertRaises(Reject):
            quality.live.parse(records, "main")
        records = dr.read_records(HERE / "desktop_synthetic.jsonl")
        self.assertEqual(len(quality.live.parse(records, "synthetic")), 1)
        row = next(r for r in records if "arm" in r)
        row["desktop"][0][1] = 1
        with self.assertRaises(Reject):
            quality.live.parse(records, "synthetic")

    def test_shape_and_startup_controls(self):
        for name, phase in [("synthetic", "synthetic"), ("diagnostic", "pilot")]:
            path = HERE / f"desktop_{name}.jsonl"
            for fault in ("jpeg", "stale", "pixels"):
                rows = dr.read_records(path)
                for row in rows:
                    if fault == "jpeg" and "arm" in row:
                        for proof in row["receipts"]:
                            proof["jpeg"][1:3] = [320, 1]
                    if row.get("setup") == "R0":
                        if fault == "stale":
                            row["metrics"]["stale"] = row["metrics"]["renders"]
                        if fault == "pixels":
                            row["metrics"]["0"]["pixels"] = 0
                with self.subTest(phase=phase, fault=fault), self.assertRaises(Reject):
                    quality.live.parse(rows, phase)

    def test_restored_default_and_interaction(self):
        rows = dr.read_records(HERE / "desktop_rollback.jsonl")
        marks = [m for row in rows for m in row.get("desktop", [])]
        self.assertEqual(marks, [[1, 0, 0, 0]] * 25)
        self.assertEqual(len(quality.live.parse(rows, "synthetic")), 1)
        marks[-1].pop()
        with self.assertRaises(Reject):
            quality.live.parse(rows, "synthetic")
        result = dr.er.replay(
            dr.read_records(HERE / "desktop_interaction.jsonl"), "synthetic"
        )
        self.assertEqual(result["cal"]["comparisons"], 16)
        self.assertEqual(result["metrics"]["wrong"], 0)

    def test_original_stop_is_quarantined(self):
        rows = dr.read_records(HERE / "desktop_p03.jsonl")
        self.assertEqual(sum("done" in r for r in rows), 1)
        self.assertEqual(rows[-4]["export"], "D128")
        self.assertEqual(
            rows[-3:],
            [{"inventory": True}, {"empty": True}, {"stop": "driver step", "line": 3}],
        )
        self.assertFalse(any("desktop" in row for row in rows))
        with self.assertRaises(Reject):
            quality.live.parse(rows, "pilot")
        index = dr.read_records(HERE / "desktop_stops.json")[0]
        quality.live.history.pipe.stops(index, 2)
        self.assertEqual(index, [[1, 1, 0, 0], [2, 1, 2, 1]])
