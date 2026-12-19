from __future__ import annotations

from fractions import Fraction
import hashlib
import json
import math
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest


TIMING_DIR = Path(__file__).resolve().parent
TOOL_PATH = TIMING_DIR / "paired_latency.py"
SAMPLE_PLAN = TIMING_DIR / "paired-plan.json"
SAMPLE_RUNS = TIMING_DIR / "paired-runs.json"
TIMEOUT_S = 30
DRAWS = 10_000


def exact_median(values: list[Fraction]) -> Fraction:
    ordered = sorted(values)
    n = len(ordered)
    return (ordered[(n - 1) // 2] + ordered[n // 2]) / 2


def oracle_evaluate(plan: dict, runs_doc: dict) -> dict:
    """Independent ground-truth evaluator from docs/imaging-next/R5-03.md."""
    by_bp = {(r["batch"], r["position"]): r for r in runs_doc["runs"]}
    ab, ba, all_rel, pairs = [], [], [], []
    for b in range(1, plan["batches"] + 1):
        base_r, cand_r = (by_bp[b, 1], by_bp[b, 2]) if b % 2 else (by_bp[b, 2], by_bp[b, 1])
        med_a = exact_median([Fraction(x) for x in base_r["latency_us"]])
        med_b = exact_median([Fraction(x) for x in cand_r["latency_us"]])
        rel = Fraction(100) * (med_b - med_a) / med_a
        pairs.append({
            "batch": b, "baseline_run": base_r["run"], "candidate_run": cand_r["run"],
            "baseline_p50_us": float(med_a), "candidate_p50_us": float(med_b), "change_pct": float(rel),
        })
        all_rel.append(rel)
        (ab if b % 2 else ba).append(rel)

    rng = random.Random(plan["seed"])
    half = plan["batches"] // 2
    boots = sorted(
        exact_median([ab[rng.randrange(half)] for _ in range(half)] + [ba[rng.randrange(half)] for _ in range(half)])
        for _ in range(DRAWS)
    )
    lo, hi = boots[249], boots[9749]
    verdict = "supported" if hi < Fraction(-plan["delta_bp"], 100) else "unconfirmed"
    return {"verdict": verdict, "estimate": exact_median(all_rel), "ci_low": lo, "ci_high": hi, "pairs": pairs}


def make_plan(**overrides: object) -> dict:
    return {
        "format": "paired-latency-v1", "scene": "scene-alpha", "device": "dev-01",
        "baseline": "base-build", "candidate": "cand-build", "batches": 8,
        "switches": 3, "baseline_floor_us": 100, "delta_bp": 500, "seed": 503, **overrides,
    }


def make_runs(plan: dict, batch_pairs: list[tuple[list[int], list[int]]], plan_bytes: bytes) -> dict:
    runs = []
    for b, (base_lat, cand_lat) in enumerate(batch_pairs, start=1):
        arms = ((1, plan["baseline"], base_lat), (2, plan["candidate"], cand_lat)) if b % 2 else (
            (1, plan["candidate"], cand_lat), (2, plan["baseline"], base_lat)
        )
        for pos, build, lat in arms:
            runs.append({
                "batch": b, "position": pos, "run": f"b{b}_p{pos}", "scene": plan["scene"],
                "device": plan["device"], "build": build, "status": "ok", "latency_us": list(lat),
            })
    return {"plan_sha256": hashlib.sha256(plan_bytes).hexdigest(), "endpoint": "switch_to_correct_full_frame", "runs": runs}


class PairedLatencyTests(unittest.TestCase):
    def run_cli(self, *args: str | Path) -> tuple[int, dict]:
        proc = subprocess.run(
            [sys.executable, "-B", str(TOOL_PATH), *[str(a) for a in args]],
            capture_output=True, text=True, encoding="utf-8", timeout=TIMEOUT_S, check=False,
        )
        self.assertTrue(proc.stdout.strip(), f"empty stdout (rc={proc.returncode}, stderr={proc.stderr!r})")
        payload = json.loads(proc.stdout)
        self.assertIsInstance(payload, dict)
        return proc.returncode, payload

    def run_pair(self, plan: dict | bytes, runs: dict | bytes) -> tuple[int, dict]:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            plan_path, runs_path = tmp / "plan.json", tmp / "runs.json"
            plan_path.write_bytes(plan if isinstance(plan, bytes) else json.dumps(plan).encode("utf-8"))
            runs_path.write_bytes(runs if isinstance(runs, bytes) else json.dumps(runs).encode("utf-8"))
            return self.run_cli(plan_path, runs_path)

    def assert_oracle(self, rc: int, pay: dict, oracle: dict) -> None:
        self.assertEqual(rc, 0 if oracle["verdict"] == "supported" else 1, pay)
        self.assertEqual((pay["verdict"], pay["product_eligible"], pay["draws"]), (oracle["verdict"], False, DRAWS))
        self.assertEqual(pay["estimate_pct_exact"], str(oracle["estimate"]))
        self.assertTrue(math.isclose(pay["estimate_pct"], float(oracle["estimate"]), rel_tol=0.0, abs_tol=1e-12))
        self.assertEqual(pay["ci95_pct_exact"], [str(oracle["ci_low"]), str(oracle["ci_high"])])
        for got_f, exp_q in zip(pay["ci95_pct"], (oracle["ci_low"], oracle["ci_high"])):
            self.assertTrue(math.isclose(got_f, float(exp_q), rel_tol=0.0, abs_tol=1e-12))
        self.assertEqual(len(pay["pairs"]), len(oracle["pairs"]))
        for got, exp in zip(pay["pairs"], oracle["pairs"]):
            for key in ("batch", "baseline_run", "candidate_run", "baseline_p50_us", "candidate_p50_us"):
                self.assertEqual(got[key], exp[key])
            self.assertTrue(math.isclose(got["change_pct"], exp["change_pct"], rel_tol=0.0, abs_tol=1e-12))
        self.assertEqual(pay["issues"], [] if oracle["verdict"] == "supported" else [{"reason": "upper_bound_not_below_target"}])

    def check_case(self, plan: dict, batch_pairs: list[tuple[list[int], list[int]]]) -> tuple[dict, dict]:
        pb = json.dumps(plan).encode("utf-8")
        rd = make_runs(plan, batch_pairs, pb)
        orc = oracle_evaluate(plan, rd)
        rc, pay = self.run_pair(pb, rd)
        self.assert_oracle(rc, pay, orc)
        return orc, pay

    def assert_no_estimate(self, pay: dict) -> None:
        self.assertEqual(pay.get("draws", 0), 0)
        for key in ("estimate_pct", "estimate_pct_exact", "ci95_pct", "ci95_pct_exact"):
            self.assertNotIn(key, pay)

    def assert_invalid(self, rc: int, pay: dict) -> None:
        self.assertEqual((rc, pay["verdict"], pay["product_eligible"]), (2, "invalid", False), pay)
        self.assertTrue(pay["issues"])
        self.assert_no_estimate(pay)

    def _winning_fixture(self, batches: int = 8, switches: int = 3, floor: int = 100):
        plan = make_plan(batches=batches, switches=switches, baseline_floor_us=floor)
        pbytes = json.dumps(plan).encode("utf-8")
        return plan, pbytes, make_runs(plan, [([10_000] * switches, [8000] * switches) for _ in range(batches)], pbytes)

    def test_sample_rerun_shuffle_invariance_and_reversed_pairing(self) -> None:
        plan = json.loads(SAMPLE_PLAN.read_text(encoding="utf-8"))
        runs = json.loads(SAMPLE_RUNS.read_text(encoding="utf-8"))
        oracle = oracle_evaluate(plan, runs)
        self.assertEqual((oracle["estimate"], oracle["ci_low"], oracle["ci_high"]), (Fraction(-15, 2), Fraction(-9), Fraction(-6)))
        self.assert_oracle(*self.run_cli(SAMPLE_PLAN, SAMPLE_RUNS), oracle)

        shuffled = {**runs, "runs": list(runs["runs"])}
        random.Random(999).shuffle(shuffled["runs"])
        self.assert_oracle(*self.run_pair(SAMPLE_PLAN.read_bytes(), shuffled), oracle)

        # Reversing candidate arm latencies across batches breaks pairing -> unconfirmed.
        rev_rows = [dict(r) for r in runs["runs"]]
        cand_rows = sorted((r for r in rev_rows if r["build"] == plan["candidate"]), key=lambda r: r["batch"])
        for row, lat in zip(cand_rows, reversed([list(r["latency_us"]) for r in cand_rows])):
            row["latency_us"] = lat
        rev_doc = {**runs, "runs": rev_rows}
        rev_oracle = oracle_evaluate(plan, rev_doc)
        self.assertEqual(rev_oracle["verdict"], "unconfirmed")
        self.assert_oracle(*self.run_pair(SAMPLE_PLAN.read_bytes(), rev_doc), rev_oracle)

    def test_stratified_bootstrap_order_ties_and_max_half_integer(self) -> None:
        # Pure stratum separation: AB=-10%, BA=-2% -> stratified [-6,-6] supported (unstratified fails).
        orc_sep, _ = self.check_case(make_plan(switches=2, seed=7), [([1000]*2, [900]*2) if b % 2 else ([1000]*2, [980]*2) for b in range(1, 9)])
        self.assertEqual((orc_sep["verdict"], orc_sep["ci_low"], orc_sep["ci_high"]), ("supported", Fraction(-6), Fraction(-6)))

        # Fixed seed=28 distinguishes AB-first ([-15, -5/2]) from BA-first ([-15, -3/2]) and is deterministic.
        ord_pairs = [([1000]*2, [1000 + 10 * rel] * 2) for pair in zip((-17, -11, -4, 3), (-15, -9, -6, -1)) for rel in pair]
        orc_ord, pay1 = self.check_case(make_plan(switches=2, seed=28), ord_pairs)
        _, pay2 = self.check_case(make_plan(switches=2, seed=28), ord_pairs)
        self.assertEqual((orc_ord["ci_low"], orc_ord["ci_high"]), (Fraction(-15), Fraction(-5, 2)))
        self.assertEqual(pay1["ci95_pct_exact"], pay2["ci95_pct_exact"])

        # 16-batch heavy cross-stratum ties + near-MAX_US half-integer median + extreme valid seeds 0 and 2**32-1.
        max_pair = ([10**12 - 1, 10**12], [900_000_000_000 - 1, 900_000_000_000])
        tie_b = (None, 9200, 9200, 9400, 9200, None, 9400, 9600, 9400, 9400, 9000, 9200, 9400, 9000, 9600, 9200)
        tie_pairs = [max_pair if b is None else ([10_000, 10_000], [b, b]) for b in tie_b]
        for seed in (0, 2**32 - 1):
            orc_t, _ = self.check_case(make_plan(batches=16, switches=2, baseline_floor_us=1, seed=seed), tie_pairs)
            self.assertLess(orc_t["ci_low"], orc_t["ci_high"])

    def test_pairing_equal_weight_and_consecutive_frame_correlation(self) -> None:
        # 1. Raw pairing blocks sorted-marginal false pass: AB +70%, BA -60% -> +5% unconfirmed (sorted: -17.5%).
        o1, _ = self.check_case(make_plan(seed=42), [([2000]*3, [3400]*3) if b % 2 else ([4000]*3, [1600]*3) for b in range(1, 9)])
        self.assertEqual((o1["verdict"], o1["estimate"]), ("unconfirmed", Fraction(5)))

        # 2. Large between-batch drift preserves -7%..-10% gain; equal-weight rejects sum-ratio bias (-9.88% vs -4%).
        drift = ((10_000, 9), (900_000, 8), (25_000, 10), (400_000, 7), (15_000, 8), (750_000, 9), (60_000, 7), (200_000, 10))
        o2, _ = self.check_case(make_plan(seed=77), [([a - 50, a, a + 50], [a * (100 - d) // 100 + k for k in (-50, 0, 50)]) for a, d in drift])
        self.assertEqual(o2["verdict"], "supported")

        o3, _ = self.check_case(make_plan(seed=19), [([1000]*3, [1020]*3) if b % 2 else ([100_000]*3, [90_000]*3) for b in range(1, 9)])
        self.assertEqual((o3["verdict"], o3["estimate"]), ("unconfirmed", Fraction(-4)))

        # 3. Consecutive frame correlation (8x40 switches): estimate -9%, batch CI upper > -5% -> unconfirmed.
        corr = [([10_000 + (k % 3) - 1 for k in range(40)], [bv + (k % 3) - 1 for k in range(40)]) for bv in (8800, 9000, 9200, 10_200) for _ in range(2)]
        o4, _ = self.check_case(make_plan(switches=40, seed=503), corr)
        self.assertEqual((o4["verdict"], o4["estimate"]), ("unconfirmed", Fraction(-9)))
        self.assertGreater(o4["ci_high"], Fraction(-5))

    def test_strict_threshold_touch_and_sub_ulp_rational_precision(self) -> None:
        cases = (
            ("touch_deg", [([10_000]*2, [9500]*2)] * 8, "unconfirmed"),
            ("touch_nondeg", [([10_000]*2, [9000]*2)] * 4 + [([10_000]*2, [9500]*2)] * 4, "unconfirmed"),
            ("1e-6_below", [([100_000_000]*2, [94_999_999]*2)] * 8, "supported"),
            ("1e-6_above", [([100_000_000]*2, [95_000_001]*2)] * 8, "unconfirmed"),
            # Both sub-ULP pairs have float(ci_high) == -5.0, differing from -5 by +-2.5e-18.
            ("sub_ulp_below", [([20_000_000_000]*2, [18_999_999_999]*2) if b % 2 else ([20_000_000_020]*2, [19_000_000_020]*2) for b in range(1, 9)], "supported"),
            ("sub_ulp_above", [([20_000_000_000]*2, [19_000_000_001]*2) if b % 2 else ([20_000_000_020]*2, [19_000_000_018]*2) for b in range(1, 9)], "unconfirmed"),
        )
        for label, pairs, expected in cases:
            with self.subTest(case=label):
                orc, _ = self.check_case(make_plan(switches=2, delta_bp=500, seed=503), pairs)
                self.assertEqual(orc["verdict"], expected)
                if label.startswith("sub_ulp_"):
                    self.assertEqual(float(orc["ci_high"]), -5.0)

    def test_missing_evidence_floor_position_and_hard_failure_precedence(self) -> None:
        # Half-microsecond above baseline_floor_us=100 ([100, 101] -> 100.5 > 100) is supported.
        o_ok, _ = self.check_case(make_plan(switches=2, baseline_floor_us=100), [([100, 101], [90, 91])] * 8)
        self.assertEqual(o_ok["verdict"], "supported")

        unconfirmed_specs = (
            ("missing_batch", {}, lambda d: d.__setitem__("runs", [r for r in d["runs"] if r["batch"] != 8]), {"batch": 8, "position": 1, "reason": "missing_run"}),
            ("missing_arm", {}, lambda d: d.__setitem__("runs", [r for r in d["runs"] if (r["batch"], r["position"]) != (4, 2)]), {"batch": 4, "position": 2, "reason": "missing_run"}),
            ("short_ok", {"switches": 4}, lambda d: d["runs"][0].__setitem__("latency_us", [10_000] * 3), {"batch": 1, "position": 1, "run": "b1_p1", "reason": "short_run"}),
            ("missing_empty", {}, lambda d: d["runs"][3].update(status="missing", latency_us=[]), {"batch": 2, "position": 2, "run": "b2_p2", "reason": "missing"}),
            ("missing_prefix", {}, lambda d: d["runs"][3].update(status="missing", latency_us=[10_000]), {"batch": 2, "position": 2, "run": "b2_p2", "reason": "missing"}),
            ("floor_odd_eq", {"floor": 100}, lambda d: d["runs"][4].__setitem__("latency_us", [100] * 3), {"batch": 3, "position": 1, "run": "b3_p1", "reason": "baseline_too_small"}),
            ("floor_even_eq", {"switches": 2, "floor": 100}, lambda d: d["runs"][7].__setitem__("latency_us", [99, 101]), {"batch": 4, "position": 2, "run": "b4_p2", "reason": "baseline_too_small"}),
            ("too_few_2", {"batches": 2}, lambda d: None, {"reason": "too_few_batches"}),
            ("too_few_6", {"batches": 6}, lambda d: None, {"reason": "too_few_batches"}),
        )
        for label, kw, mutate, expected_issue in unconfirmed_specs:
            with self.subTest(unconfirmed=label):
                _, pb, rd = self._winning_fixture(**kw)
                mutate(rd)
                rc, pay = self.run_pair(pb, rd)
                self.assertEqual((rc, pay["verdict"], pay["product_eligible"]), (1, "unconfirmed", False))
                self.assert_no_estimate(pay)
                self.assertIn(expected_issue, pay["issues"])

        for status in ("timeout", "wrong_frame", "device_lost", "error"):
            with self.subTest(hard_failure=status):
                _, pb, rd = self._winning_fixture()
                rd["runs"][9].update(status=status, latency_us=[] if status == "device_lost" else [8000])
                rc, pay = self.run_pair(pb, rd)
                self.assertEqual((rc, pay["verdict"], pay["product_eligible"]), (1, "hard_failure", False))
                self.assert_no_estimate(pay)
                self.assertIn({"batch": 5, "position": 2, "run": "b5_p2", "reason": status}, pay["issues"])

        # Multiple hard failures beat unconfirmed; contract error on later row/SHA/over-plan beats hard_failure.
        _, pb, rd = self._winning_fixture(batches=6, floor=10_000)
        rd["runs"] = [r for r in rd["runs"] if r["batch"] != 6]
        rd["runs"][0].update(status="missing", latency_us=[])
        rd["runs"][2].update(status="device_lost", latency_us=[])
        rd["runs"][5].update(status="timeout", latency_us=[9000])
        rc, pay = self.run_pair(pb, rd)
        self.assertEqual((rc, pay["verdict"], pay["product_eligible"]), (1, "hard_failure", False))
        self.assert_no_estimate(pay)
        self.assertIn({"batch": 2, "position": 1, "run": "b2_p1", "reason": "device_lost"}, pay["issues"])
        self.assertIn({"batch": 3, "position": 2, "run": "b3_p2", "reason": "timeout"}, pay["issues"])

        for label, mutate in (
            ("later_bad_build", lambda d: d["runs"][-1].__setitem__("build", "wrong-build")),
            ("over_plan_frames", lambda d: d["runs"][0].__setitem__("latency_us", [1000] * 4)),
            ("sha_mismatch", lambda d: d.__setitem__("plan_sha256", "0" * 64)),
        ):
            with self.subTest(invalid_beats_hf=label):
                _, pb, rd = self._winning_fixture()
                rd["runs"][0].update(status="device_lost", latency_us=[])
                mutate(rd)
                self.assert_invalid(*self.run_pair(pb, rd))

    def test_contract_validation_cli_arg_errors_and_bom_support(self) -> None:
        # 1. Missing/extra/unknown CLI args MUST return invalid JSON and rc=2.
        for label, args in (("no_args", ()), ("too_few", (SAMPLE_PLAN,)), ("too_many", (SAMPLE_PLAN, SAMPLE_RUNS, SAMPLE_RUNS)), ("bad_flag", ("--bad", SAMPLE_PLAN, SAMPLE_RUNS))):
            with self.subTest(cli=label):
                self.assert_invalid(*self.run_cli(*args))

        # 2. Plan & runs contract violations, duplicate keys, NaN, and raw-byte SHA.
        bad_plans = (
            make_plan(format="paired-latency-v2"), {**make_plan(), "extra": 1},
            {k: v for k, v in make_plan().items() if k != "seed"}, make_plan(baseline="dup", candidate="dup"),
            make_plan(scene=""), make_plan(scene="a" * 65), make_plan(device="-dev"), make_plan(scene="场景1"),
            make_plan(batches=9), make_plan(batches=514), make_plan(switches=1), make_plan(switches=1025),
            make_plan(baseline_floor_us=0), make_plan(delta_bp=10_000), make_plan(seed=-1), make_plan(seed=2**32),
            make_plan(seed=True), make_plan(batches=8.0), make_plan(delta_bp="500"),
        )
        for idx, bad_plan in enumerate(bad_plans):
            with self.subTest(bad_plan=idx):
                pb = json.dumps(bad_plan).encode("utf-8")
                self.assert_invalid(*self.run_pair(pb, {"plan_sha256": hashlib.sha256(pb).hexdigest(), "endpoint": "switch_to_correct_full_frame", "runs": []}))

        run_mutators = (
            ("sha_upper", lambda d: d.__setitem__("plan_sha256", d["plan_sha256"].upper())),
            ("endpoint", lambda d: d.__setitem__("endpoint", "other")),
            ("extra_top", lambda d: d.__setitem__("extra", 1)),
            ("runs_dict", lambda d: d.__setitem__("runs", {})),
            ("batch_over", lambda d: d["runs"][0].__setitem__("batch", 9)),
            ("pos_bool", lambda d: d["runs"][0].__setitem__("position", True)),
            ("dup_bp", lambda d: d["runs"][1].__setitem__("position", 1)),
            ("dup_run", lambda d: d["runs"][1].__setitem__("run", d["runs"][0]["run"])),
            ("run_newline", lambda d: d["runs"][0].__setitem__("run", "r1\n")),
            ("odd_wrong_arm", lambda d: d["runs"][0].__setitem__("build", "cand-build")),
            ("even_wrong_arm", lambda d: d["runs"][2].__setitem__("build", "base-build")),
            ("case_build", lambda d: d["runs"][0].__setitem__("build", "Base-Build")),
            ("wrong_scene", lambda d: d["runs"][0].__setitem__("scene", "other")),
            ("bad_status", lambda d: d["runs"][0].__setitem__("status", ["ok"])),
            ("lat_zero", lambda d: d["runs"][0].__setitem__("latency_us", [0, 1000, 1000])),
            ("lat_max", lambda d: d["runs"][0].__setitem__("latency_us", [10**12 + 1, 1000, 1000])),
            ("lat_bool", lambda d: d["runs"][0].__setitem__("latency_us", [True, 1000, 1000])),
            ("lat_over_missing", lambda d: d["runs"][0].update(status="missing", latency_us=[1000] * 4)),
        )
        for label, fn in run_mutators:
            with self.subTest(runs=label):
                _, pb, rd = self._winning_fixture()
                fn(rd)
                self.assert_invalid(*self.run_pair(pb, rd))

        _, pb, rd = self._winning_fixture()
        dup_pb = pb.decode("utf-8").replace('"seed": 503', '"seed": 503, "seed": 503').encode("utf-8")
        self.assert_invalid(*self.run_pair(dup_pb, {**rd, "plan_sha256": hashlib.sha256(dup_pb).hexdigest()}))
        self.assert_invalid(*self.run_pair(pb, json.dumps(rd).replace('"status": "ok"', '"status": "ok", "status": "ok"', 1).encode("utf-8")))
        self.assert_invalid(*self.run_pair(pb, json.dumps(rd).replace("10000", "NaN", 1).encode("utf-8")))
        self.assert_invalid(*self.run_pair(pb + b"\n", rd))

        # 3. File/UTF-8/JSON errors -> invalid JSON + rc=2; valid UTF-8 BOM + 64-char id + MAX_US -> supported.
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            (tmp / "bad_utf8.json").write_bytes(b"\xff\xfe{}")
            (tmp / "bad.json").write_text("{bad", encoding="utf-8")
            (tmp / "list.json").write_text("[]", encoding="utf-8")
            for label, args in (
                ("missing", (tmp / "none.json", SAMPLE_RUNS)), ("dir", (tmp, SAMPLE_RUNS)),
                ("bad_utf8", (tmp / "bad_utf8.json", SAMPLE_RUNS)), ("bad_json", (tmp / "bad.json", SAMPLE_RUNS)),
                ("non_obj", (tmp / "list.json", SAMPLE_RUNS)), ("swapped", (SAMPLE_RUNS, SAMPLE_PLAN)),
            ):
                with self.subTest(io=label):
                    self.assert_invalid(*self.run_cli(*args))

        plan_bom = make_plan(scene="A0" + "._-z" * 15 + "99", baseline="Base", candidate="base", switches=2, baseline_floor_us=1, delta_bp=9999, seed=0)
        pb_bom = b"\xef\xbb\xbf" + json.dumps(plan_bom).encode("utf-8")
        rd_bom = make_runs(plan_bom, [([10**12, 10**12], [1, 1])] * 8, pb_bom)
        self.assert_oracle(*self.run_pair(pb_bom, b"\xef\xbb\xbf" + json.dumps(rd_bom).encode("utf-8")), oracle_evaluate(plan_bom, rd_bom))


if __name__ == "__main__":
    unittest.main()
