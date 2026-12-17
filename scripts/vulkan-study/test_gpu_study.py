"""Synthetic host boundary and crossover checks. No device, RAW library or Windows required."""

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import gpu_smoke
import gpu_study as study
from raw_pairs import SCHEDULE, Reject
from test_raw_study import gpu


def example():
    rows = []
    for group, order, arm in SCHEDULE:
        work = {}
        if arm != "A":
            for phase in study.PHASES[1:]:
                n = 6 if phase == "switch" else 2
                work[phase] = {k: gpu("C", n)[k] for k in study.CALLS}
        rows.append(
            {
                "group": group,
                "order": order,
                "arm": arm,
                "work": work,
                "counters": gpu("C", 40) if work else None,
                "metrics": dict.fromkeys(
                    study.METRICS, (100 if arm != "B" else 110 if order == "AB" else 94)
                ),
                "exit_code": 0,
                "matched": True,
                "state": {"free_mib": 4000, "busy_pct": 10, "temp_c": 68},
            }
        )
    return rows


class Cases(unittest.TestCase):
    def test_smoke_rejects_validation_and_hot_path_output(self):
        def capture(last_submits):
            return "".join(
                "snapshot begin\nCRVK "
                + json.dumps(gpu("C", n) | {"submits": count})
                + "\nCRGPU {}\nsnapshot end\n"
                for n, count in enumerate((3, 5, 7, last_submits), 3)
            )

        stream = capture(9)
        self.assertEqual(len(gpu_smoke.parse(stream, True)), 4)
        for count in (8, 10, 11):
            with self.subTest(submits=count), self.assertRaisesRegex(Reject, "split fill batch"):
                gpu_smoke.parse(capture(count), True)
        with self.assertRaises(Reject):
            gpu_smoke.parse(stream[: stream.rindex("snapshot begin")], True)
        for prefix in ("CRGPU {}\n", "SYNC-HAZARD\n", "VUID-foo\n", "validation error\n"):
            with self.subTest(prefix=prefix), self.assertRaises(Reject):
                gpu_smoke.parse(prefix + stream, True)

    def test_paired_and_order(self):
        result = study.summarize(example())
        self.assertEqual([result[a]["processes"] for a in "ABC"], [16, 16, 8])
        self.assertNotIn("calls", result["A"])
        self.assertEqual(result["B"]["calls"]["switch"]["dispatches"], 96)
        pct = result["overhead"]["switch"]["pct"]
        self.assertEqual(pct["equal_group_median"], 2)
        self.assertEqual(pct["orders"]["AB"]["p50"], 10)
        self.assertEqual(pct["orders"]["BA"]["p50"], -6)
        self.assertEqual(pct["pairs"]["p95"], 10)

    def test_hard_failure_stops_batch(self):
        for key, value in (("exit_code", 3), ("matched", False), ("arm", "C"), ("group", True)):
            rows = example()
            rows[0][key] = value
            with self.subTest(key=key), self.assertRaises(Reject):
                study.summarize(rows)
        with self.assertRaises(Reject):
            study.summarize(example()[:-1])

    def test_invalid_clock(self):
        for n in (False, float("nan"), float("inf"), 0, -1):
            rows = example()
            rows[2]["metrics"]["switch"] = n
            with self.assertRaises(Reject):
                study.summarize(rows)

    def test_missing_or_different_calls(self):
        for k in ("hit", "switch", "export", "photo_open", "photo_first"):
            rows = example()
            rows[-1]["work"][k]["submits"] += 1
            with self.subTest(phase=k), self.assertRaises(Reject):
                study.summarize(rows)
        rows = example()
        rows[1]["work"]["switch"] = rows[1]["work"]["hit"]
        with self.assertRaises(Reject):
            study.summarize(rows)

    def test_clean_environment(self):
        with patch.dict("os.environ", {"CLEARROLL_GPU_TRACE": "1", "SPEKTRAFILM_NODE_TIMINGS": "1"}):
            a, b, c = (study.capture_env("sandbox", arm) for arm in "ABC")
        self.assertNotIn("CLEARROLL_GPU_TRACE", a)
        self.assertNotIn("CLEARROLL_RESEARCH_ARM", a)
        self.assertNotIn("CLEARROLL_GPU_TRACE", c)
        self.assertEqual(b.pop("CLEARROLL_GPU_TRACE"), "1")
        self.assertEqual(b, c)
        self.assertEqual(b["CLEARROLL_RESEARCH_ARM"], "C")
        self.assertNotIn("SPEKTRAFILM_NODE_TIMINGS", b)

    def test_missing_duplicate_and_wrong_markers(self):
        counter = b"CRVK " + json.dumps(gpu("C", 20)).encode() + b"\n"
        trace = b"CRGPU {}\n"
        self.assertEqual(study.markers(counter + trace, "B")[1], [{}])
        for data, arm in (
            (counter, "A"),
            (counter, "B"),
            (counter + trace, "C"),
            (counter * 2 + trace, "B"),
            (trace, "B"),
            (counter + b'CRGPU {"a":1,"a":2}', "B"),
        ):
            with self.assertRaises(Reject):
                study.markers(data, arm)

    def test_wrong_cache_generation_and_partial_body(self):
        image = {
            "width": 1200,
            "height": 2,
            "processed": True,
            "row_bytes": 9600,
            "format": "rgba16",
            "color_space": "sRGB",
        }
        frame = {
            "tier": "full",
            "trace_id": "hit",
            "generation": 2,
            "print_cached": True,
            "process_version": 2,
            "image": image,
        }

        def verify(**overrides):
            study.verify_frame({**frame, **overrides}, bytes(19200), "hit", 2, (1200, 2))

        verify()
        for kw in (
            {"generation": 3},
            {"trace_id": "switch"},
            {"print_cached": False},
            {"image": {**image, "height": 3}},
        ):
            with self.assertRaises((Reject, study.replay.ReplayError)):
                verify(**kw)

    def test_paths_are_disjoint(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            args = SimpleNamespace(**{k: root / k for k in (*study.ARMS, "copies", "out")})
            for p in (args.plain, args.trace, args.counts, args.copies):
                p.mkdir()
            for i in range(8):
                (args.copies / f"{i}.ARW").touch()
            self.assertEqual(len(study.paths(args)[1]), 8)
            for path in (args.trace, args.copies / "child", study.raw.ROOT / "tmp"):
                args.out = path
                with self.assertRaises(Reject):
                    study.paths(args)

    def test_redirected_output_parent(self):
        out = Path("redirected") / "run"
        with (
            patch.object(Path, "is_junction", autospec=True, side_effect=lambda p: p.name == "redirected"),
            self.assertRaisesRegex(Reject, "redirected output"),
        ):
            study.paths(SimpleNamespace(out=out))

    def test_second_copy_removed_before_cache_cleanup_after_error(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            folder = root / "run"
            folder.mkdir()
            with patch.object(study.raw, "scratch") as fake, self.assertRaises(Reject):
                fake.return_value.__enter__.return_value = folder
                with study.scratch(root) as tmp:
                    (tmp / "other.arw").touch()
                    raise Reject("injected failure")
            self.assertFalse((folder / "other.arw").exists())

    def test_failure_does_not_disclose_path(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "run"
            with (
                patch.object(study, "paths", return_value=({}, [Path("x")], out)),
                patch.object(study, "sha", side_effect=OSError("PRIVATE-MARKER")),
                self.assertRaises(OSError),
            ):
                study.run(None)
            self.assertNotIn("PRIVATE-MARKER", (out / "failure.json").read_text())
            self.assertFalse((out / "report.json").exists())


if __name__ == "__main__":
    unittest.main()
