"""End-to-end S3 diagnostics, using only fictional B3 records."""

import itertools
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import audit_routes
from audit_strata import Invalid, audit, maximum_coverage, read_local
from test_audit_routes import digest, encode, event, fixture
from test_check_splits import manifest, sample, token

HERE = Path(__file__).resolve().parent
L, T, P = "L0001", "T0001", "P0001"


def assignment(row, codes):
    return {"sample": row["sample"], "sha256": row["sha256"], "strata": list(codes)}


def scenario(*choices, mode="distinct", required=None):
    rows, plan = fixture()
    assignments = []
    for index, codes in enumerate(choices):
        if index == 0:
            row = rows[2]
        else:
            row = sample(6 + index, "validation")
            rows.append(row)
            plan["uses"].append(dict(plan["uses"][2], sample=row["sample"]))
        assignments.append(assignment(row, codes))
    if not choices:
        plan["uses"][2]["route"] = "D3"
    spec = {
        "format": "b3-s3-strata-v1",
        "mode": mode,
        "required": required if required is not None else {L: 1, T: 1},
        "assignments": assignments,
    }
    return rows, plan, spec


def inputs(rows, plan, spec):
    data = manifest(rows)
    raw = encode(data, plan)
    strata = json.dumps(dict(spec, plan_sha256=digest(raw))).encode()
    return data, raw, digest(raw), strata, digest(strata)


def evaluate(*case):
    return audit(*inputs(*case))


class StrataTests(unittest.TestCase):
    def test_union_once_per_component_and_stratum(self):
        rows, plan, spec = scenario([L], [L, T], [T], [T])
        rows[6]["family"] = rows[2]["family"]
        rows[7]["subjects"].append(rows[6]["subjects"][0])
        plan["required"]["S3"] = 3
        result = evaluate(rows, plan, spec)
        b3 = audit_routes.audit(*inputs(rows, plan, spec)[:3])
        self.assertEqual(result["b3"]["status"], b3["status"])
        self.assertEqual(result["b3"]["routes"], b3["routes"])
        self.assertEqual(result["status"], "insufficient")
        s3 = result["s3"]
        self.assertEqual(s3["independent"], 2)
        self.assertEqual(s3["strata"][L]["independent"], 1)
        self.assertEqual(s3["strata"][T]["independent"], 2)
        self.assertEqual(s3["joint"]["maximum"], 2)
        # The same group can cover both L and T, but only one distinct seat.
        rows[8]["session"] = rows[7]["session"]
        s3 = evaluate(rows, plan, spec)["s3"]
        self.assertEqual((s3["independent"], s3["joint"]["maximum"]), (1, 1))

    def test_history_bridge_and_reordering(self):
        rows, plan, spec = scenario([L], [L, T], [T])
        plan["history"] = [
            event(20, source=rows[2]["source"], subjects=[token(800)]),
            event(21, "revoked", sha256=rows[6]["sha256"], subjects=[token(800)]),
        ]
        result = evaluate(rows, plan, spec)
        self.assertEqual(result["status"], "blocked")
        s3 = result["s3"]
        self.assertEqual((s3["independent"], s3["excluded"]), (1, 1))
        self.assertEqual(s3["excluded_by_reason"], {"prior_use": 1, "revoked": 1})
        self.assertEqual(
            s3["strata"][L],
            {"required": 1, "independent": 0, "excluded": 1, "shortfall": 1},
        )
        self.assertEqual(
            s3["strata"][T],
            {"required": 1, "independent": 1, "excluded": 1, "shortfall": 0},
        )
        self.assertEqual(s3["joint"]["maximum"], 1)
        for sequence in (rows, plan["uses"], plan["history"], spec["assignments"]):
            sequence.reverse()
            self.assertEqual(evaluate(rows, plan, spec), result)
        spec["assignments"][1]["strata"].reverse()
        spec["required"] = {T: 1, L: 1}
        self.assertEqual(evaluate(rows, plan, spec), result)

    def test_split_route_and_grant_exclusions_do_not_leak_seats(self):
        for index in (0, 1, 3, 4, 5):
            rows, plan, spec = scenario([L, T])
            rows[index]["source"] = rows[2]["source"]
            result = evaluate(rows, plan, spec)
            self.assertEqual(result["status"], "blocked")
            reason = "split_overlap" if index < 2 else "route_overlap"
            self.assertEqual(result["s3"]["excluded_by_reason"], {reason: 1})
            self.assertEqual(result["s3"]["joint"]["maximum"], 0)
        rows, plan, spec = scenario([L], [T], [L], [T])
        rows[2]["session"] = rows[6]["session"]
        plan["uses"][6]["grant"] = "unknown"
        result = evaluate(rows, plan, spec)
        self.assertEqual(result["status"], "insufficient")
        self.assertEqual(result["s3"]["independent"], 2)
        self.assertEqual(result["s3"]["excluded_by_reason"], {"grant_unknown": 1})
        self.assertEqual(result["s3"]["joint"]["shortfall"], 0)
        plan["uses"][2]["grant"] = "denied"
        result = evaluate(rows, plan, spec)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["s3"]["excluded"], 1)
        self.assertEqual(
            result["b3"]["excluded_by_reason"], {"grant_unknown": 1, "use_denied": 1}
        )

    def test_other_routes_and_no_s3(self):
        rows, plan, spec = scenario([L], [T])
        plan["uses"][3]["grant"] = "denied"
        result = evaluate(rows, plan, spec)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["b3"]["routes"]["C3_single"]["shortfall"], 1)
        self.assertEqual(result["s3"]["excluded_by_reason"], {})
        self.assertEqual(result["s3"]["joint"]["maximum"], 2)
        empty = evaluate(*scenario())
        self.assertEqual(empty["status"], "insufficient")
        self.assertEqual(
            empty["s3"]["joint"], {"required": 2, "maximum": 0, "shortfall": 2}
        )
        self.assertEqual(empty["b3"]["routes"]["D3"]["independent"], 2)

    def test_distinct_can_fail_despite_all_margins_and_enough_groups(self):
        rows, plan, spec = scenario([L, T], [P], [P], required={L: 1, T: 1, P: 1})
        plan["required"]["S3"] = 3
        result = evaluate(rows, plan, spec)
        self.assertEqual(result["b3"]["status"], "clear")
        self.assertEqual(result["status"], "insufficient")
        self.assertTrue(
            all(item["shortfall"] == 0 for item in result["s3"]["strata"].values())
        )
        self.assertEqual(
            result["s3"]["joint"], {"required": 3, "maximum": 2, "shortfall": 1}
        )
        spec["mode"] = "overlap"
        result = evaluate(rows, plan, spec)
        self.assertEqual(result["status"], "diagnostic")
        self.assertIsNone(result["s3"]["joint"])
        spec["required"][L] = 2
        self.assertEqual(evaluate(rows, plan, spec)["status"], "insufficient")

    def test_reroute_beats_first_fit(self):
        result = evaluate(*scenario([L, T], [L]))
        self.assertEqual(result["status"], "diagnostic")
        self.assertEqual(
            result["s3"]["joint"], {"required": 2, "maximum": 2, "shortfall": 0}
        )

    def test_unconfirmed_demand_never_means_zero(self):
        for mode in ("overlap", "distinct"):
            result = evaluate(
                *scenario([L, T], [L], mode=mode, required={L: 1, T: None})
            )
            self.assertEqual(result["b3"]["status"], "clear")
            self.assertEqual(result["status"], "insufficient")
            s3 = result["s3"]
            self.assertEqual(
                s3["strata"][T],
                {"required": None, "independent": 1, "shortfall": None, "excluded": 0},
            )
            self.assertEqual(s3["strata"][L]["shortfall"], 0)
            if mode == "distinct":
                self.assertEqual(
                    s3["joint"], {"required": None, "maximum": None, "shortfall": None}
                )
            else:
                self.assertIsNone(s3["joint"])

    def test_capacity_stays_scalar_and_total_can_exceed_int32(self):
        n = 2**31 - 1
        result = evaluate(*scenario([L, T], [T], required={L: n, T: n, P: n}))
        self.assertEqual(
            result["s3"]["joint"],
            {"required": 3 * n, "maximum": 2, "shortfall": 3 * n - 2},
        )
        self.assertEqual(result["s3"]["strata"][P]["shortfall"], n)

    def test_long_alternating_path(self):
        codes = [f"P{i:04d}" for i in range(3000)]
        graph = list(itertools.pairwise(codes)) + [(codes[0],)]
        self.assertEqual(maximum_coverage(graph, dict.fromkeys(codes, 1)), len(codes))

    def test_exhaustive_tiny_graphs_against_all_allocations(self):
        codes = (L, T, P)
        subsets = [s for n in (1, 2, 3) for s in itertools.combinations(codes, n)]
        for size in range(4):
            for graph in itertools.product(subsets, repeat=size):
                for quotas in itertools.product((1, 2), repeat=3):
                    required = dict(zip(codes, quotas))
                    # Enumerate actual choices, including leaving any group unused.
                    allocations = itertools.product(*[(None, *s) for s in graph])
                    expected = max(
                        size - a.count(None)
                        for a in allocations
                        if all(a.count(code) <= required[code] for code in codes)
                    )
                    self.assertEqual(
                        maximum_coverage(graph, required), expected, (graph, quotas)
                    )


class InputTests(unittest.TestCase):
    def test_required_codes_mode_and_format_are_strict(self):
        rows, plan, spec = scenario([L])
        for value in (
            True,
            False,
            -1,
            0,
            1.0,
            "1",
            [],
            {},
            2**31,
            float("nan"),
            float("inf"),
        ):
            with self.assertRaises(Invalid):
                evaluate(rows, plan, dict(spec, required={L: value}))
        for code in ("PRIVATE", "L00001", "T0001\n", "P１２３４", "p0000", "X0000"):
            with self.assertRaises(Invalid):
                evaluate(rows, plan, dict(spec, required={L: 1, code: 1}))
        for change in (
            {"required": []},
            {"required": {}},
            {"mode": None},
            {"mode": "auto"},
            {"format": "v2"},
            {"path": "PRIVATE"},
            {"assignments": {}},
        ):
            with self.assertRaises(Invalid):
                evaluate(rows, plan, dict(spec, **change))

    def test_exact_assignments_even_when_blocked(self):
        rows, plan, spec = scenario([L], [T])
        plan["uses"][2]["grant"] = "denied"
        first, second = spec["assignments"]
        wrong = [
            dict(first, sample=[]),
            dict(first, sha256=second["sha256"]),
            dict(first, extra="PRIVATE"),
            dict(first, sample=token(88)),
            dict(first, strata=[]),
            dict(first, strata=L),
            dict(first, strata=[L, L]),
            dict(first, strata=[P]),
            dict(first, strata=[{}]),
        ]
        wrong.extend(assignment(rows[i], [L]) for i in (0, 1, 3, 4, 5))
        for entries in (
            [second],
            [first, second, first],
            *([bad, second] for bad in wrong),
        ):
            with self.assertRaises(Invalid):
                evaluate(rows, plan, dict(spec, assignments=entries))

    def test_pinned_bytes_and_plan_binding(self):
        data, plan, pin, spec, sp = inputs(*scenario([L], [T]))
        for args in (
            (data.replace(b"\n", b"\r\n"), plan, pin, spec, sp),
            (data, plan + b" ", pin, spec, sp),
            (data, plan + b" ", digest(plan + b" "), spec, sp),
            (data, plan, pin, spec + b"\n", sp),
        ):
            with self.assertRaises(Invalid):
                audit(*args)

    def test_malformed_json_and_duplicate_keys_with_fresh_pins(self):
        rows, plan, spec = scenario([L])
        data, raw, pin, strata, _sp = inputs(rows, plan, spec)
        for bad in (
            b"\xef\xbb\xbf" + strata,
            b"\xff",
            b"[" * 5000,
            strata + b"{}",
            strata.replace(b"{", b'{"mode":"distinct",', 1),
            strata.replace(b'"L0001":', b'"\\u004c0001": 2, "L0001":'),
            strata.replace(b'"sample":', b'"sample":"PRIVATE", "sample":'),
        ):
            with self.assertRaises(Invalid):
                audit(data, raw, pin, bad, digest(bad))
        for bad in (b"\n" + data, data.replace(b"{", b'{"sample":"PRIVATE",', 1)):
            new_plan = encode(bad, plan)
            new_spec = json.dumps(dict(spec, plan_sha256=digest(new_plan))).encode()
            with self.assertRaisesRegex(Invalid, "^invalid metadata or digest$"):
                audit(bad, new_plan, digest(new_plan), new_spec, digest(new_spec))
        bad = raw.replace(b'"grant":', b'"grant":"denied","grant":')
        new_spec = json.dumps(dict(spec, plan_sha256=digest(bad))).encode()
        with self.assertRaises(Invalid):
            audit(data, bad, digest(bad), new_spec, digest(new_spec))

    def test_local_regular_files_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            names = [tmp, "//PRIVATE/metadata", r"\\PRIVATE\metadata", r"\\.\PRIVATE"]
            if os.name == "posix":
                os.mkfifo(folder / "fifo")
                (folder / "metadata").write_bytes(b"{}")
                (folder / "link").symlink_to(folder)
                names.extend([str(folder / "fifo"), str(folder / "link" / "metadata")])
            else:
                names.extend([str(folder / "NUL"), str(folder / "PRIVATE:stream")])
            for name in names:
                with self.assertRaises(OSError):
                    read_local(name)


class StrataCliTests(unittest.TestCase):
    def invoke(self, code, *args):
        proc = subprocess.run(
            [sys.executable, "-B", str(HERE / "audit_strata.py"), *args],
            check=False,
            capture_output=True,
            timeout=15,
        )
        output = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, code, output)
        self.assertNotRegex(
            output,
            rb'PRIVATE|Traceback|[0-9a-f]{32}|"(lines?|history|sample|path|sha256)"',
        )
        return json.loads(output)

    def test_documented_pins(self):
        folder = HERE.parents[3] / "docs/imaging-next/data"
        result = self.invoke(
            3,
            folder / "example.jsonl",
            folder / "routes.example.json",
            folder / "strata.example.json",
            "--plan-sha256",
            "84c4bd62f192f0599798ba10f844b8ca1b466de546af895d22d291640e99045c",
            "--strata-sha256",
            "eee633dc2373621887c4ecc1d4c2bc12d0a51c88930b138b830cec86ccf5384d",
        )
        self.assertEqual(result["b3"]["status"], "insufficient")
        self.assertEqual(
            result["s3"]["joint"], {"required": 4, "maximum": 1, "shortfall": 3}
        )

    def test_private_arguments_and_read_only_reports(self):
        with tempfile.TemporaryDirectory(prefix="PRIVATE") as tmp:
            paths = [Path(tmp) / f"PRIVATE{i}" for i in range(3)]
            rows, plan, spec = scenario([L], [T])
            for code, history in ((0, []), (1, [event(3)])):
                plan["history"] = history
                data, raw, pin, strata, sp = inputs(rows, plan, spec)
                original = [data, raw, strata]
                for path, content in zip(paths, original):
                    path.write_bytes(content)
                args = [*paths, "--plan-sha256", pin, "--strata-sha256", sp]
                result = self.invoke(code, *args)
                self.assertEqual(result, evaluate(rows, plan, spec))
                self.assertEqual([p.read_bytes() for p in paths], original)
                self.assertEqual(set(Path(tmp).iterdir()), set(paths))
            for broken in (
                args[:-2],
                [*args, "--PRIVATE"],
                [*args, "--strata-sha256", sp],
                [*args, "--plan-sha256", pin],
                [*args[:-1], "PRIVATE"],
                [*args[:-1], "A" * 64],
                [*args[:-2], "--strata-sha", sp],
            ):
                self.assertEqual(self.invoke(2, *broken)["reason"], "invalid arguments")
            paths[2].write_bytes(b"PRIVATE")
            result = self.invoke(1, *args[:-1], digest(b"PRIVATE"))
            self.assertEqual(
                result, {"status": "blocked", "reason": "invalid metadata or digest"}
            )
            paths[2].unlink()
            self.assertEqual(
                self.invoke(2, *args)["reason"], "cannot read local metadata"
            )


if __name__ == "__main__":
    unittest.main()
