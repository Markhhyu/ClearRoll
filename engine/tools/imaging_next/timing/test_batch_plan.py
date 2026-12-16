"""Black-box CLI regression and negative-control suite for batch_plan.py."""

import copy
import json
import math
from pathlib import Path
import subprocess
import sys
import unittest

SCRIPT = Path(__file__).resolve().parent / "batch_plan.py"
TIMEOUT_S = 5.0
DELETE = object()
FORBIDDEN = ("pass", "fail", "verdict", "significant", "power", "median",
             "p50", "p95", "release", "approve", "faster", "speedup")


def batch(bid, ab_a, ab_b, ba_a, ba_b):
    return {"id": bid, "ab": {"a_us": ab_a, "b_us": ab_b}, "ba": {"a_us": ba_a, "b_us": ba_b}}


def from_diffs(diffs, base=1000, ids=None):
    """One scalar uses the same B-A twice. A tuple gives separate AB and BA differences."""
    rows = []
    for i, diff in enumerate(diffs):
        ab, ba = diff if isinstance(diff, tuple) else (diff, diff)
        ident = ids[i] if ids else f"r{i + 1}"
        rows.append(batch(ident, base, base + ab, base, base + ba))
    return rows


def payload(batches, half_width_us=2, scenario="switch", unit="independent_batch"):
    return {"scenario": scenario, "unit": unit, "half_width_us": half_width_us, "batches": batches}


def parse_strict_json(text):
    def unique_pairs(pairs):
        out = dict(pairs)
        if len(out) != len(pairs):
            raise ValueError("duplicate output key")
        return out

    def reject_const(token):
        raise ValueError(f"non-finite output constant: {token}")

    return json.loads(text, object_pairs_hook=unique_pairs, parse_constant=reject_const)


class BatchPlanCLITests(unittest.TestCase):
    def _run(self, raw, *args):
        data = raw if isinstance(raw, (bytes, bytearray)) else raw.encode("utf-8")
        return subprocess.run(
            [sys.executable, "-B", str(SCRIPT), *args],
            input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=TIMEOUT_S, check=False,
        )

    def _assert_ok(self, data, mean, var, planned):
        proc = self._run(json.dumps(data, allow_nan=False))
        err = proc.stderr.decode("utf-8", errors="replace")
        self.assertEqual(proc.returncode, 0, f"exit={proc.returncode}, stderr={err!r}")
        self.assertEqual(proc.stderr, b"", f"unexpected stderr: {err!r}")
        raw_out = proc.stdout.decode("utf-8")
        out = parse_strict_json(raw_out)
        self.assertIsInstance(out, dict)
        exact = {
            "status": "planning_only", "scenario": data["scenario"], "unit": "independent_batch",
            "half_width_us": data["half_width_us"], "pilot_batches": len(data["batches"]),
            "z": 1.96, "planned_batches": planned,
        }
        self.assertEqual(set(out), set(exact) | {"mean_diff_us", "sample_variance_us2"})
        for key, expected in exact.items():
            self.assertIs(type(out[key]), type(expected), key)
            self.assertEqual(out[key], expected, key)
        for key, expected in (("mean_diff_us", mean), ("sample_variance_us2", var)):
            self.assertIn(type(out[key]), (int, float), key)
            self.assertTrue(math.isfinite(out[key]) and math.isclose(out[key], expected, rel_tol=1e-12, abs_tol=1e-9),
                            f"{key}={out[key]!r} != {expected!r}")
        return raw_out

    def _assert_rejected(self, raw_or_obj, *args):
        raw = raw_or_obj if isinstance(raw_or_obj, (bytes, bytearray, str)) else json.dumps(
            raw_or_obj, allow_nan=False, ensure_ascii=False)
        proc = self._run(raw, *args)
        err = proc.stderr.decode("utf-8", errors="replace")
        self.assertEqual(proc.returncode, 2, f"exit={proc.returncode}, stdout={proc.stdout!r}, stderr={err!r}")
        self.assertEqual(proc.stdout, b"")
        self.assertTrue(err.strip(), "stderr must briefly explain rejection")
        self.assertEqual(len(err.splitlines()), 1)
        self.assertNotIn("traceback", err.lower())

    def test_valid_planning_cases(self):
        long_s, long_id = "S" + "aZ09_-" * 10 + "xyz", "I" + "9zA_-" * 12 + "abc"
        self.assertEqual((len(long_s), len(long_id)), (64, 64))
        base50, base100 = from_diffs([0, 50, 100]), from_diffs([0, 100, 200])
        extreme = [batch("x1", 1, 1_000_000_000, 1, 1_000_000_000),
                   batch("x2", 1_000_000_000, 1, 1_000_000_000, 1), batch("x3", 1, 1, 1, 1)]
        near = from_diffs([-219_257_425, 0, 219_257_425], 500_000_000)
        drift = [batch("s1", 100, 100, 100, 104), batch("s2", 1000, 1100, 1100, 1008),
                 batch("s3", 100000, 100006, 100000, 100006)]
        drop = from_diffs([-5010, -5005, -5000, -4995, -4990], 10_000)
        # Name, input, expected mean and sample variance across batches, budget for fresh batches.
        cases = [
            # Direction (b-a), BA label sign, half-integer d_i, and valid zero-mean A/A (s^2 > 0).
            ("pos_asym_ba", payload(from_diffs([(2, 2), (4, 6), (6, 10)], 100), 2), 5.0, 9.0, 9),
            ("neg_half_int", payload(from_diffs([(-1, 0), (-2, -1), (-4, -4)], 100), 1), -2.0, 3.25, 13),
            ("aa_zero_mean", payload(from_diffs([-1, 0, 1], 100), 1, "aa_zero_mean"), 0.0, 1.0, 4),
            # Equal batch weight (100/1000/100000 baselines), cancelling AB/BA drift (+100/-92), m-1 denom.
            ("equal_weight_drift", payload(drift, 2), 4.0, 4.0, 4),
            ("denom_m4", payload(from_diffs([0, 0, 6, 6], 500), 2), 3.0, 12.0, 12),
            # Exact ceilings: R=4 vs 4+301/7500; exact 75; 11+5/129572858^2 -> 12; >2^53 (rem 526/625).
            ("ceil_exact_4", payload(base50, 49), 50.0, 2500.0, 4),
            ("ceil_above_4", payload(from_diffs([0, 50, (100, 101)]), 49), 301 / 6, 30301 / 12, 5),
            ("ceil_exact_75", payload(from_diffs([0, 0, 112_500]), 14_700), 37_500.0, 4_218_750_000.0, 75),
            ("ceil_near_11_must_12", payload(near, 129_572_858), 0.0, float(219_257_425 ** 2), 12),
            ("endpoints_h1e9", payload(extreme, 1_000_000_000), 0.0, float(999_999_999 ** 2), 4),
            ("endpoints_over_2p53", payload(extreme, 1), 0.0, float(999_999_999 ** 2), 3_841_599_992_316_800_004),
            # Precision (half_width_us) and variance scaling; no pilot subtraction; minimum floor 2.
            ("scale_h24", payload(base50, 24), 50.0, 2500.0, 17),
            ("scale_2d_h49", payload(base100, 49), 100.0, 10_000.0, 16),
            ("scale_2d_h98", payload(base100, 98), 100.0, 10_000.0, 4),
            ("no_sub_n_lt_m", payload(from_diffs([0, 0, 50, 100, 100]), 49), 50.0, 2500.0, 4),
            ("no_sub_n_gt_m", payload(from_diffs([0, 0, 100, 200, 200]), 49), 100.0, 10_000.0, 16),
            ("floor_tiny", payload(from_diffs([0, 1, 2], 100), 100), 1.0, 1.0, 2),
            ("floor_exact_1", payload(from_diffs([0, 25, 50], 100), 49), 25.0, 625.0, 2),
            ("floor_exact_2", payload(from_diffs([-50, 0, 0, 0, 50], 200), 49), 0.0, 1250.0, 2),
            ("floor_above_2", payload(from_diffs([-50, 0, 0, 0, (50, 51)], 200), 49), 0.1, 1262.55, 3),
            # Valid 1/64-char ASCII IDs, case-sensitive IDs, non-switch echo, and planning_only no-conclusion guard.
            ("id_bounds_case", payload(from_diffs([2, 4, 6], 100, ["a", "A", long_id]), 2, long_s), 4.0, 4.0, 4),
            ("no_conclusions", payload(drop, 10, "ab_budget"), -5000.0, 62.5, 3),
        ]
        for name, data, mean, var, planned in cases:
            with self.subTest(case=name):
                raw_out = self._assert_ok(data, mean, var, planned)
                if name == "no_conclusions":
                    for word in FORBIDDEN:
                        self.assertNotIn(word, raw_out.lower())

    def test_reject_raw_json_nonfinite_and_duplicate_keys(self):
        valid = json.dumps(payload(from_diffs([2, 4, 6], 100)), allow_nan=False)
        swaps = (
            ("nan_h", '"half_width_us": 2', '"half_width_us": NaN'),
            ("inf_h", '"half_width_us": 2', '"half_width_us": Infinity'),
            ("neg_inf_a", '"a_us": 100', '"a_us": -Infinity'),
            ("sci_float_h", '"half_width_us": 2', '"half_width_us": 1e2'),
            ("sci_float_a", '"a_us": 100', '"a_us": 1e2'),
            ("dup_top", '"scenario": "switch"', '"scenario": "x", "scenario": "switch"'),
            ("dup_batch", '"id": "r1"', '"id": "x", "id": "r1"'),
            ("dup_pair", '"a_us": 100', '"a_us": 99, "a_us": 100'),
            ("dup_escaped", '"a_us": 100', r'"\u0061_us": 99, "a_us": 100'),
        )
        for name, before, after in swaps:
            with self.subTest(case=name):
                self.assertIn(before, valid)
                self._assert_rejected(valid.replace(before, after, 1))
        for raw in (b"", b"\xff\xfe", "{bad", valid + valid, "[]", "null"):
            with self.subTest(raw=raw):
                self._assert_rejected(raw)
        with self.subTest(case="unexpected_argument"):
            self._assert_rejected(valid, "--unknown")

    def test_reject_schema_and_pseudo_replication(self):
        base = payload(from_diffs([2, 4, 6], 100))
        bad_tokens = ("", "a" * 65, "r1\n", "r 1", "r.1", "a/b", "caf\u00e9", "r\uff11", 123, True, None)
        bad_us = (0, -1, 1_000_000_001, True, False, 2.0, 2.5, "2", None)

        def reject_at(path, *values):
            for value in values:
                obj = copy.deepcopy(base)
                cur = obj
                for step in path[:-1]:
                    cur = cur[step]
                if value is DELETE:
                    del cur[path[-1]]
                else:
                    cur[path[-1]] = value
                with self.subTest(path=path, value="missing" if value is DELETE else value):
                    self._assert_rejected(obj)

        for key in base:
            reject_at((key,), DELETE)
        reject_at(("extra",), 1)
        reject_at(("frames",), [100, 102])
        reject_at(("alpha",), 0.05)
        reject_at(("unit",), "frame", "frames", "pair", "pixel", "INDEPENDENT_BATCH", "", None, 1)
        reject_at(("batches",), {}, "r1", None, [], from_diffs([2]), from_diffs([2, 4]))
        reject_at(("scenario",), *bad_tokens)
        reject_at(("half_width_us",), *bad_us)
        reject_at(("batches", 0), [100, 102])
        reject_at(("batches", 0, "frames"), [100, 102])
        reject_at(("batches", 0, "weight"), 2)
        reject_at(("batches", 0, "id"), DELETE, *bad_tokens)
        reject_at(("batches", 1, "id"), "r1")
        for order in ("ab", "ba"):
            pair = ("batches", 0, order)
            reject_at(pair, DELETE, None)
            reject_at(pair + ("frames",), [100, 102])
            reject_at(pair + ("a_us",), DELETE, [100, 101], *bad_us)
            reject_at(pair + ("b_us",), DELETE, *bad_us)

    def test_zero_variance_and_invalid_last_batch(self):
        # Even varying raw times can give a constant batch difference of 4.
        for diffs in ([0, 0, 0], [(2, 6), (4, 4), (8, 0)]):
            with self.subTest(diffs=diffs):
                self._assert_rejected(payload(from_diffs(diffs)))

        # Dropping the fourth row would leave a valid pilot.
        for row in (
            batch("r1", 100, 108, 100, 108),
            batch("r4", 100, 0, 100, 108),
            batch("r4", 100.0, 108, 100, 108),
            {"id": "r4", "ab": {"a_us": 100, "b_us": 108}},
            {**batch("r4", 100, 108, 100, 108), "extra": 1},
            batch("r 4", 100, 108, 100, 108),
        ):
            with self.subTest(last_row=row):
                self._assert_rejected(payload(from_diffs([2, 4, 6], 100) + [row]))


if __name__ == "__main__":
    unittest.main()
