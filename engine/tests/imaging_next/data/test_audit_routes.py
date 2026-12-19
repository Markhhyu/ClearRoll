"""B3 integration and command-line checks using fictional records only."""

import hashlib
import io
import itertools
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from audit_routes import Invalid, audit
from check_splits import check
from test_check_splits import manifest, sample, token

HERE = Path(__file__).resolve().parent
ROUTES = ("S3", "C3_single", "C3_combo", "D3")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def event(n, action="seen", **changes):
    row = sample(n, "explore")
    for key in ("split", "approved", "history", "training"):
        del row[key]
    return dict(row, event=action, **changes)


def fixture():
    rows = [sample(1, "explore"), sample(2, "sealed")]
    rows.extend(sample(i, "validation") for i in range(3, 7))
    purposes = ["research", "reserve"] + ["review_once"] * 4
    uses = [dict(sample=row["sample"], route=route, purpose=purpose, grant="approved")
            for row, route, purpose in zip(rows, (None, None, *ROUTES), purposes)]
    return rows, dict(format="b3-routes-v1", uses=uses, history=[], required=dict.fromkeys(ROUTES, 1))


def encode(data, plan):
    return json.dumps(dict(plan, manifest_sha256=digest(data))).encode()


def evaluate(rows, plan):
    data = manifest(rows)
    raw = encode(data, plan)
    return audit(data, raw, digest(raw))


class RouteAuditTests(unittest.TestCase):
    def test_all_route_pairs_and_links_inside_validation(self):
        for (i, j), key in itertools.product(itertools.combinations(range(2, 6), 2),
                                             ("source", "session", "family", "roll", "subjects")):
            with self.subTest(i=i, j=j, key=key):
                rows, plan = fixture()
                if key == "subjects":
                    rows[j][key].append(rows[i][key][0])
                else:
                    if key == "roll":
                        rows[i][key] = token(88)
                    rows[j][key] = rows[i][key]
                self.assertEqual(check(io.BytesIO(manifest(rows)))["rows"]["validation"], 4)
                plan["uses"].reverse()
                report = evaluate(rows, plan)
                self.assertEqual(report["status"], "blocked")
                self.assertEqual(report["findings"], [
                    dict(lines=[i + 1, j + 1], history=[], reasons=["route_overlap"])
                ])
                for index, route in enumerate(ROUTES, 2):
                    self.assertEqual(report["routes"][route]["independent"], int(index not in (i, j)))

    def test_cross_batch_bridge_disqualifies_both_routes(self):
        rows, plan = fixture()
        rows[5]["roll"] = token(70)
        plan["history"] = [
            event(7, session=rows[2]["session"], subjects=[token(81), token(82)]),
            event(8, "revoked", subjects=[token(83), token(82)], roll=token(70)),
        ]
        for _ in range(2):
            report = evaluate(rows, plan)
            self.assertEqual(report["status"], "blocked")
            self.assertEqual(report["findings"], [
                dict(lines=[3, 6], history=[1, 2], reasons=["prior_use", "revoked", "route_overlap"])
            ])
            self.assertEqual([report["routes"][k]["shortfall"] for k in ROUTES], [1, 0, 0, 1])
            plan["history"].reverse()

    def test_current_and_historical_sealed_boundaries(self):
        rows, plan = fixture()
        rows[1]["family"] = rows[2]["family"]
        self.assertEqual(evaluate(rows, plan)["findings"][0]["reasons"], ["split_overlap"])
        rows, plan = fixture()
        plan["history"] = [event(7, source=rows[1]["source"], sha256=rows[2]["sha256"])]
        report = evaluate(rows, plan)
        self.assertEqual(report["findings"], [
            dict(lines=[2, 3], history=[1], reasons=["prior_use", "split_overlap"])
        ])
        self.assertEqual(report["routes"]["S3"]["independent"], 0)

    def test_seen_explore_allowed_revocation_blocks_even_without_shortfall(self):
        rows, plan = fixture()
        rows[0].update(history="selected", training="unknown")
        plan["history"] = [event(1), event(7, "revoked")]
        self.assertEqual(evaluate(rows, plan)["status"], "clear")
        plan["history"].append(event(8, "revoked", sample=rows[0]["sample"]))
        report = evaluate(rows, plan)
        self.assertEqual(report["status"], "blocked")
        self.assertEqual(report["findings"], [dict(lines=[1], history=[1, 3], reasons=["revoked"])])
        self.assertFalse(any(c["shortfall"] for c in report["routes"].values()))

    def test_same_route_group_and_unknown_grant(self):
        rows, plan = fixture()
        rows.append(dict(sample(7, "validation"), session=rows[2]["session"]))
        plan["uses"].append(dict(plan["uses"][2], sample=rows[-1]["sample"]))
        plan["required"]["S3"] = 2
        report = evaluate(rows, plan)
        self.assertEqual(report["status"], "insufficient")
        self.assertEqual(report["routes"]["S3"], dict(required=2, independent=1, shortfall=1))
        plan["uses"][-1]["grant"] = "unknown"
        report = evaluate(rows, plan)
        self.assertEqual(report["status"], "insufficient")
        self.assertEqual(report["routes"]["S3"]["independent"], 0)
        self.assertEqual(report["findings"][0]["reasons"], ["grant_unknown"])
        plan["uses"][2]["grant"] = "denied"
        report = evaluate(rows, plan)
        self.assertEqual(report["status"], "blocked")
        self.assertEqual(report["findings"][0]["reasons"], ["grant_unknown", "use_denied"])

    def test_bad_assignments_history_and_plan(self):
        rows, plan = fixture()
        uses = plan["uses"]
        for bad in (uses[:-1], uses + [uses[0]], [dict(uses[0], sample=token(90)), *uses[1:]]):
            with self.assertRaises(Invalid):
                evaluate(rows, dict(plan, uses=bad))
        for i, change in ((0, dict(route="D3")), (1, dict(purpose="review_once")), (1, dict(route="S3")),
                          (2, dict(route=None)), (3, dict(route="C3")), (4, dict(grant=True)),
                          (5, dict(sample=[])), (5, dict(path="private"))):
            modified = uses.copy()
            modified[i] = dict(uses[i], **change)
            with self.assertRaises(Invalid):
                evaluate(rows, dict(plan, uses=modified))
        for change in (dict(event="unknown"), dict(kind="film"), dict(kind="bad"), dict(path="private"),
                       dict(subjects=[token(2)] * 2), dict(roll=[]), dict(sha256=False)):
            with self.assertRaises(Invalid):
                evaluate(rows, dict(plan, history=[dict(event(8), **change)]))
        for n in (True, 0, -1, 1.0, 2**31, None, "1"):
            with self.assertRaises(Invalid):
                evaluate(rows, dict(plan, required=dict(plan["required"], S3=n)))
        for change in (dict(format=1), dict(history=None), dict(uses={}), dict(required={}), dict(extra=[])):
            with self.assertRaises(Invalid):
                evaluate(rows, dict(plan, **change))

    def test_old_rejections_apply_to_new_audit(self):
        rows, plan = fixture()
        for change in (dict(history="opened"), dict(training="unknown"), dict(approved=1),
                       dict(sample=token(1)), dict(sha256=rows[1]["sha256"]), dict(source="private")):
            with self.assertRaisesRegex(Invalid, "manifest: line"):
                evaluate([*rows[:-1], dict(rows[-1], **change)], plan)
        with self.assertRaisesRegex(Invalid, "every split"):
            evaluate(rows[1:], plan)

    def test_digest_pins_both_files_including_order_and_line_endings(self):
        rows, plan = fixture()
        data = manifest(rows)
        raw = encode(data, plan)
        for changed in (manifest(rows[::-1]), data.replace(b"\n", b"\r\n")):
            with self.assertRaisesRegex(Invalid, "manifest: digest mismatch"):
                audit(changed, raw, digest(raw))
        for changed in (raw + b"\n", raw.replace(b'"S3": 1', b'"S3": 2'),
                        raw.replace(b'"approved"', b'"unknown"'), encode(data, dict(plan, history=[event(3)]))):
            with self.assertRaisesRegex(Invalid, "plan: digest mismatch"):
                audit(data, changed, digest(raw))


class CliTests(unittest.TestCase):
    def test_legacy_usage_error_does_not_echo_arguments(self):
        proc = subprocess.run([sys.executable, "-B", str(HERE / "check_splits.py"),
                               "PRIVATE.jsonl", "--PRIVATE"], capture_output=True, timeout=15)
        self.assertEqual(proc.returncode, 2)
        self.assertFalse(proc.stdout)
        self.assertNotIn(b"PRIVATE", proc.stderr)
        self.assertIn(b"invalid arguments", proc.stderr)

    def invoke(self, script, code, *args):
        proc = subprocess.run([sys.executable, "-B", str(HERE / script), *args],
                              capture_output=True, timeout=15)
        self.assertEqual(proc.returncode, code, proc.stderr)
        output = proc.stdout + proc.stderr
        self.assertNotIn(b"PRIVATE", output)
        self.assertNotIn(b"Traceback", output)
        if script == "audit_routes.py":
            self.assertNotRegex(output, rb"[0-9a-f]{32}")
        return json.loads(output)

    def test_documented_example_and_legacy_cli(self):
        folder = HERE.parents[3] / "docs/imaging-next/data"
        path = folder / "example.jsonl"
        result = self.invoke("check_splits.py", 0, path)
        self.assertEqual(result, dict(rows=dict(explore=1, validation=1, sealed=1),
                                      manifest_sha256=digest(path.read_bytes())))
        result = self.invoke("audit_routes.py", 3, path, folder / "routes.example.json", "--plan-sha256",
                             "84c4bd62f192f0599798ba10f844b8ca1b466de546af895d22d291640e99045c")
        self.assertEqual(result["status"], "insufficient")
        self.assertEqual([result["routes"][k]["shortfall"] for k in ROUTES], [1, 1, 1, 1])

    def test_success_blocked_and_malformed_never_echo_inputs(self):
        rows, plan = fixture()
        data = manifest(rows)
        raw = encode(data, plan)
        with tempfile.TemporaryDirectory(prefix="PRIVATE") as tmp:
            first, second = Path(tmp) / "PRIVATE.jsonl", Path(tmp) / "PRIVATE.json"

            def run(code, contents, metadata, pin=None):
                first.write_bytes(contents)
                second.write_bytes(metadata)
                result = self.invoke("audit_routes.py", code, first, second, "--plan-sha256", pin or digest(metadata))
                self.assertEqual((first.read_bytes(), second.read_bytes()), (contents, metadata))
                self.assertEqual(set(Path(tmp).iterdir()), {first, second})
                return result

            missing = self.invoke("audit_routes.py", 2, first, second, "--plan-sha256", digest(raw))
            self.assertEqual(missing["reason"], "cannot read local metadata")
            self.invoke("audit_routes.py", 2, "--PRIVATE")
            self.assertEqual(run(0, data, raw)["status"], "clear")
            for pin in ("PRIVATE", "0" * 63, "A" * 64, "g" * 64):
                self.assertEqual(run(2, data, raw, pin)["reason"], "invalid arguments")
            self.invoke("audit_routes.py", 2, first, second, "--plan-sha256", digest(raw),
                        "--plan-sha256", digest(raw))
            deny = encode(data, dict(plan, history=[event(3, "revoked")]))
            self.assertEqual(run(1, data, deny)["findings"][0]["reasons"], ["revoked"])
            self.assertEqual(run(1, data, deny, digest(raw))["reason"], "plan: digest mismatch")
            for bad in (b"\xffPRIVATE", b"\xef\xbb\xbf" + raw, b"[" * 5000,
                        raw.replace(b'"S3": 1', b'"S3": 1, "S3": 1'),
                        raw.replace(b'"approved"', b'"PRIVATE"'), raw.replace(b'"format"', b'"PRIVATE"')):
                self.assertEqual(run(1, data, bad)["status"], "blocked")
            for bad in (b"\xffPRIVATE", b"\n", data.replace(b"{", b'{"sample":"PRIVATE",', 1)):
                self.assertEqual(run(1, bad, encode(bad, plan))["status"], "blocked")


if __name__ == "__main__":
    unittest.main()
