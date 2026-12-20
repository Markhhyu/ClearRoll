"""Independent contract tests for the six-scene request interval audit."""
import copy
from fractions import Fraction
import json
from math import ceil
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import audit_frames
import test_audit_frames
from trace_bounds import analyze


def rollup(values):
    ordered = sorted(values)
    n = len(values)
    return dict(samples=n, p50_ms=ordered[ceil(n / 2) - 1], p95_ms=ordered[ceil(n * .95) - 1])


def make_group(frames):
    first = frames[0]
    return dict(tier=first["tier"], width=first["width"], height=first["height"], format=first["format"],
                printCache="hit" if first["reprinted"] else "miss", presented=len(frames),
                timings={p: rollup([f[p] for f in frames]) for p in audit_frames.PHASES},
                engineStages={k: rollup([f["engine_stages_ms"][k] for f in frames]) for k in audit_frames.STAGES},
                total=rollup([sum(f[p] for p in audit_frames.PHASES) for f in frames]))


class TraceBounds(unittest.TestCase):
    def setUp(self):
        fixture = test_audit_frames.Evidence()
        fixture.setUp()
        self.report = fixture.report
        self.scenes = fixture.scenes
        self.zoom = self.scenes[3]
        for scene in self.scenes:
            for frame in scene["frames"]:
                if frame["status"] == "presented":
                    frame["requestMs"] = 10

    def series(self, specs, engine=2):
        frames = [dict(self.zoom["frames"][0], traceId=f"private-{i}", ms=m, requestMs=r,
                       schedule_ms=s, present_ms=p, engine_ms=engine, transport_ms=max(0, m - engine))
                  for i, (m, r, s, p) in enumerate(specs)]
        self.zoom.update(frames=frames, groups=[make_group(frames)], discarded=0, drawCount=len(frames))
        return analyze(self.report)[3]["groups"][0]

    def test_schema_and_empty_pan(self):
        original = copy.deepcopy(self.report)
        result = analyze(self.report)
        self.assertEqual(original, self.report)
        self.assertEqual(result[4]["groups"], [])
        for scene in result:
            for g in scene["groups"]:
                for field in ("outer_gap_ms", "to_submit_ms", "positive_gap"):
                    del g[field]
        self.assertEqual(result, audit_frames.audit(original))

    def test_stale_frames_are_ignored(self):
        self.zoom["frames"][-1].update(self.zoom["frames"][0], traceId="stale", status="stale", requestMs=999)
        scene = analyze(self.report)[3]
        self.assertEqual((scene["stale"], scene["groups"][0]["positive_gap"]), (1, 0))

    def test_group_identity_and_order(self):
        a, b = self.zoom["frames"][:2]
        b.update(reprinted=True, requestMs=12)
        c = dict(a, traceId="third", tier="full", width=200, format="rgba16", requestMs=15)
        self.zoom["frames"].append(c)
        self.zoom["groups"] = [make_group([f]) for f in (c, b, a)]
        groups = analyze(self.report)[3]["groups"]
        self.assertEqual([g["outer_gap_ms"]["lower"]["max_ms"] for g in groups], [4.5, 1.5, 0])

    def test_boundaries_and_positive_gap(self):
        for m, r, lo, hi in [(10.25, 10, 0, .25), (.25, 0, 0, .25), (10, 10, 0, .5),
                             (9.5, 10, 0, 1), (9.25, 10, .25, 1.25)]:
            with self.subTest(m=m):
                g = self.series([(m, r, 1, .5)], engine=.125)
                self.assertEqual(g["positive_gap"], int(lo > 0))
                for side, gap in (("lower", lo), ("upper", hi)):
                    self.assertEqual(g["outer_gap_ms"][side]["max_ms"], gap)
                    self.assertEqual(g["to_submit_ms"][side]["max_ms"], m + gap + 1.5)

    def test_independent_ranks_and_same_frame_pairing(self):
        # At p50 and p95 the two endpoints come from different frames.
        specs = [(5 + i / 2, 5 + (i + 1) // 2, 3, 0) for i in range(9)]
        specs += [(10.375, 10, 3, 0), (10, 10, .25, 3)]
        specs += [(12 + i, 14 + i + i // 2, 0, 3) for i in range(7)]
        specs += [(30.375, 30, 0, 3), (30, 30, 3.25, 0)]
        g = self.series([specs[(i * 7 + 3) % 20] for i in range(20)])
        self.assertEqual(g["positive_gap"], 7)
        for key, lower, upper in (("outer_gap_ms", (0, 3.5, 4.5), (1, 4.5, 5.5)),
                                  ("to_submit_ms", (13.25, 33.25, 33.375), (13.5, 33.5, 33.75))):
            for side, expected in (("lower", lower), ("upper", upper)):
                self.assertEqual(g[key][side], dict(zip(("p50_ms", "p95_ms", "max_ms"), expected)))

    def test_clipped_preserves_original_total(self):
        g = self.series([(10, 10, 1, 2), (10, 12, 1, 2)], engine=13)
        self.assertEqual(g["clipped"], 2)
        self.assertIsNone(g["residual_gt_engine"])
        self.assertEqual(g["total"]["p95_ms"], 16)
        self.assertEqual(g["to_submit_ms"]["upper"]["p95_ms"], 15.5)

    def test_original_audit_still_required(self):
        self.zoom["groups"][0]["total"]["p95_ms"] = 18
        with self.assertRaises(ValueError):
            analyze(self.report)

    def test_invalid_or_missing_request(self):
        f = self.zoom["frames"][0]
        del f["requestMs"]
        with self.assertRaises(ValueError):
            analyze(self.report)
        for value in (True, False, None, "10", 10.0, -1, 1 << 52, 10**400, float("inf"), float("nan")):
            f["requestMs"] = value
            with self.subTest(value=value), self.assertRaises(ValueError):
                analyze(self.report)

    def test_upper_endpoint_is_exclusive(self):
        for m in (10.5, 11):
            with self.subTest(m=m), self.assertRaises(ValueError):
                self.series([(m, 10, 0, 0)])

    def test_reject_lost_submission_precision(self):
        # The interval still has width, but the upper bound loses 0.125 ms.
        with self.assertRaises(ValueError):
            self.series([(1, 2, 2**51, .125)], engine=1)

    def test_round_decimal_endpoints_outward(self):
        bounds = self.series([(1, 2, .1, .2)], engine=1)["to_submit_ms"]
        overhead = Fraction(.1) + Fraction(.2)
        self.assertLessEqual(bounds["lower"]["max_ms"], overhead + Fraction(3, 2))
        self.assertGreaterEqual(bounds["upper"]["max_ms"], overhead + Fraction(5, 2))

    def cli(self, *args):
        script = Path(__file__).with_name("trace_bounds.py")
        return subprocess.run([sys.executable, "-B", str(script), *args], capture_output=True, timeout=10)

    def check_rejected(self, *args):
        result = self.cli(*args)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, b"")
        for sentinel in (b"private", b"Traceback", b"raw-secret", b"report-secret"):
            self.assertNotIn(sentinel, result.stderr)

    def test_cli_utf8_and_bom(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "report-secret.json"
            expected = json.loads(json.dumps(analyze(self.report)))
            for encoding in ("utf-8", "utf-8-sig"):
                path.write_text(json.dumps(self.report), encoding=encoding)
                result = self.cli(path)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stderr, b"")
                self.assertEqual(json.loads(result.stdout), expected)
                self.assertNotIn(b"private", result.stdout)

    def test_cli_usage_and_missing_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "report-secret.json"
            self.check_rejected()
            self.check_rejected(missing)
            self.check_rejected(missing, missing)

    def reject_payloads(self, payloads):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "report-secret.json"
            for i, payload in enumerate(payloads):
                with self.subTest(case=i):
                    path.write_bytes(payload)
                    self.check_rejected(path)

    def test_cli_malformed_and_bad_encoding(self):
        self.reject_payloads([b'{"raw-secret":', b'\xff'])

    def test_cli_duplicate_keys(self):
        valid = json.dumps(self.report)
        self.reject_payloads([valid.replace('"requestMs": 10', '"requestMs": 10, "requestMs": 10', 1).encode()])

    def test_cli_nonfinite_even_in_unused_fields(self):
        valid = json.dumps(self.report)
        self.reject_payloads([('{"raw-secret":' + token + ',' + valid[1:]).encode()
                              for token in ("NaN", "Infinity", "-Infinity", "1e999")])

    def test_cli_reject_empty_non_array_pan_fields(self):
        pan = self.scenes[4]
        cases = []
        for key in ("frames", "groups"):
            for value in ({}, ""):
                pan[key] = value
                cases.append(json.dumps(self.report).encode())
            pan[key] = []
        self.reject_payloads(cases)

    def test_cli_semantic_failure(self):
        self.zoom["frames"][0]["requestMs"] = 9
        self.reject_payloads([json.dumps(self.report).encode()])


if __name__ == "__main__":
    unittest.main()
