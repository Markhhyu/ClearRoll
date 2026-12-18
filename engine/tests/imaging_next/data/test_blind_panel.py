"""Synthetic records only. Run directly with python -B test_blind_panel.py."""

import hashlib
import itertools
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

if "." in __name__:
    from . import blind_panel
else:
    import blind_panel

SCRIPT = Path(__file__).with_name("blind_panel.py").resolve()
KEYS = ("cast", "skin", "highlights", "grain", "artifacts", "overall")
INVALID = {"status": "invalid", "product_eligible": False}
FLAG = "--plan-sha256"


def block(key, observer="O1", scene="S1", group="G", left="A", control="good"):
    return {
        "id": key,
        "observer": observer,
        "scene": scene,
        "group": group,
        "primary_left": left,
        "control_left": control,
    }


def plan(*blocks):
    return {
        "schema": 1,
        "min_observers": 1,
        "min_scenes": 1,
        "required_groups": ["G"],
        "aa_max_bp": 2500,
        "swap_min_bp": 7500,
        "control_min_bp": 7500,
        "blocks": list(blocks) or [block("x")],
    }


def answer(key, kind, overall, *others):
    # Different non-overall responses expose accidentally pooling control dimensions.
    scores = dict.fromkeys(KEYS, "unsure")
    scores.update(zip(KEYS[:-1], others))
    scores["overall"] = overall
    return {"id": key, "kind": kind, "scores": scores}


def complete(key):
    return [
        answer(key, "primary", "left"),
        answer(key, "swap", "right"),
        answer(key, "aa", "same"),
        answer(key, "control", "left"),
    ]


def fixture():
    spec = plan(
        block("a"),
        block("b", left="B", control="bad"),
        block("c", scene="S2", left="B", control="bad"),
        block("d", observer="O2"),
    )
    spec.update(min_observers=2, min_scenes=2)
    rows = [
        answer("a", "primary", "left", "left", "right", "same", "unsure", "left"),
        answer("b", "primary", "right", "right", "left", "same", "unsure", "right"),
        answer("c", "primary", "same", "right", "same", "left", "same", "unsure"),
        answer("d", "primary", "unsure", "left", "unsure", "left", "unsure", "left"),
    ]
    for kind, choices in (
        ("swap", ["right", "left", "same", "unsure"]),
        ("aa", ["left", "left", "right", "unsure"]),
        ("control", ["left", "right", "right", "same"]),
    ):
        rows.extend(answer(key, kind, choice) for key, choice in zip("abcd", choices))
    return spec, rows


def expected():
    return {
        "status": "reviewable",
        "product_eligible": False,
        "coverage": {
            "planned": 4,
            "complete": 4,
            "observers": 2,
            "scenes": 2,
            "pairs": 3,
            "missing": 0,
            "groups_short": 0,
        },
        "controls": {
            "aa": {"left": 2, "right": 1, "same": 0, "unsure": 1},
            "swap": {"consistent": 3, "total": 4},
            "degraded": {"detected": 3, "total": 4},
        },
        "dimensions": {
            "cast": {"A": 4, "B": 0, "same": 0, "unsure": 0},
            "skin": {"A": 0, "B": 2, "same": 1, "unsure": 1},
            "highlights": {"A": 1, "B": 1, "same": 2, "unsure": 0},
            "grain": {"A": 0, "B": 0, "same": 1, "unsure": 3},
            "artifacts": {"A": 3, "B": 0, "same": 0, "unsure": 1},
            "overall": {"A": 2, "B": 0, "same": 1, "unsure": 1},
        },
        "issues": [],
    }


def encode(obj):
    return json.dumps(obj, separators=(",", ":")).encode()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def responses(data, rows):
    return {"schema": 1, "plan_sha256": digest(data), "answers": rows}


def audit(spec, rows):
    data = encode(spec)
    return blind_panel.audit(data, encode(responses(data, rows)), digest(data))


class PanelTests(unittest.TestCase):
    def test_full_report_reordering_and_exact_cutoffs(self):
        spec, rows = fixture()
        self.assertEqual(audit(spec, rows), expected())
        spec["blocks"].reverse()
        rows.reverse()
        self.assertEqual(audit(spec, rows), expected())
        spec.update(aa_max_bp=2499, swap_min_bp=7501, control_min_bp=7501)
        self.assertEqual(
            audit(spec, rows),
            dict(expected(), status="blocked", issues=["aa_bias", "control_weak", "swap_inconsistent"]),
        )

    def test_crops_and_partial_primary(self):
        spec, rows = fixture()
        spec["required_groups"].append("empty")
        spec["blocks"].append(block("e", "O3", "S3"))
        rows += [
            answer("e", "primary", "right", *(["right"] * 5)),
            answer("e", "swap", "right"),
            answer("e", "control", "left"),
        ]
        want = expected()
        want.update(status="blocked", issues=["groups_short", "missing_answers", "swap_inconsistent"])
        want["coverage"].update(planned=5, missing=1, groups_short=1)
        for counts in want["dimensions"].values():
            counts["B"] += 1
        want["controls"].update(swap={"consistent": 3, "total": 5}, degraded={"detected": 4, "total": 5})
        self.assertEqual(audit(spec, rows), want)

    def test_group_quotas_are_separate_from_global_quotas(self):
        spec = plan(
            block("a"),
            block("b", scene="S2"),
            block("c", "O1", "S3", "g"),
            block("d", "O2", "S3", "g"),
        )
        spec.update(min_observers=2, min_scenes=2, required_groups=["G", "g", "absent"])
        rows = [row for key in "abcd" for row in complete(key)]
        result = audit(spec, rows)
        self.assertEqual(result["issues"], ["groups_short"])
        self.assertEqual(result["coverage"]["groups_short"], 3)
        self.assertEqual(result["coverage"]["observers"], 2)
        spec["min_observers"] = 1
        self.assertEqual(audit(spec, rows)["coverage"]["groups_short"], 2)
        spec.update(min_observers=2, min_scenes=1)
        self.assertEqual(audit(spec, rows)["coverage"]["groups_short"], 2)

    def test_disjoint_partial_answers_and_orphan_swap(self):
        spec = plan(*(block(k) for k in "abcd"))
        rows = [
            answer("a", "primary", "left"),
            answer("a", "swap", "left"),
            answer("b", "aa", "right"),
            answer("c", "control", "unsure"),
            answer("d", "swap", "right"),
        ]
        result = audit(spec, rows)
        self.assertEqual(
            result["coverage"],
            {
                "planned": 4,
                "complete": 0,
                "observers": 0,
                "scenes": 0,
                "pairs": 0,
                "missing": 11,
                "groups_short": 1,
            },
        )
        self.assertEqual(
            result["controls"],
            {
                "aa": {"left": 0, "right": 1, "same": 0, "unsure": 0},
                "swap": {"consistent": 0, "total": 1},
                "degraded": {"detected": 0, "total": 1},
            },
        )
        self.assertEqual(
            result["issues"],
            [
                "aa_bias",
                "control_weak",
                "groups_short",
                "missing_answers",
                "observers_short",
                "scenes_short",
                "swap_inconsistent",
            ],
        )
        self.assertEqual(result["dimensions"]["overall"], {"A": 1, "B": 0, "same": 0, "unsure": 0})

    def test_no_forms_and_zero_denominators(self):
        spec = plan()
        spec.update(aa_max_bp=10000, swap_min_bp=0, control_min_bp=0)
        result = audit(spec, [])
        self.assertEqual(result["coverage"]["missing"], 4)
        self.assertEqual(result["dimensions"], {k: {"A": 0, "B": 0, "same": 0, "unsure": 0} for k in KEYS})
        self.assertEqual(
            result["issues"],
            [
                "aa_absent",
                "control_absent",
                "groups_short",
                "missing_answers",
                "observers_short",
                "scenes_short",
                "swap_absent",
            ],
        )
        rows = complete("x")
        for row in rows:
            row["scores"]["overall"] = "right"
        self.assertEqual(audit(spec, rows)["issues"], [])
        for row, issue in zip(rows, ("swap_absent", "swap_absent", "aa_absent", "control_absent")):
            absent = [
                code
                for code in audit(spec, [r for r in rows if r != row])["issues"]
                if code.endswith("_absent")
            ]
            self.assertEqual(absent, [issue])

    def test_every_swap_combination_against_identities(self):
        choices = ("left", "right", "same", "unsure")
        for left, right in (("A", "B"), ("B", "A")):
            spec = plan(block("x", left=left))
            first = dict(zip(choices, (left, right, "same", "unsure")))
            second = dict(zip(choices, (right, left, "same", "unsure")))
            for a, b in itertools.product(choices, repeat=2):
                result = audit(spec, [answer("x", "primary", a), answer("x", "swap", b)])
                matches = int(first[a] == second[b] and first[a] != "unsure")
                self.assertEqual(
                    result["controls"]["swap"], {"total": 1, "consistent": matches}, (left, a, b)
                )
                self.assertEqual(result["dimensions"]["overall"][first[a]], 1)

    def test_aa_exactly_seven_percent_is_not_above_700_bp(self):
        # (7 / 100) * 10_000 rounds above 700 in binary floating point.
        keys = [str(i) for i in range(100)]
        spec = plan(*(block(k) for k in keys))
        rows = []
        for i, key in enumerate(keys):
            for row in complete(key):
                if row["kind"] == "aa" and i < 7:
                    row["scores"]["overall"] = "right"
                rows.append(row)
        spec["aa_max_bp"] = 700
        self.assertEqual(audit(spec, rows)["issues"], [])
        spec["aa_max_bp"] = 699
        self.assertEqual(audit(spec, rows)["issues"], ["aa_bias"])

    def test_no_rounding_to_nearest_basis_point(self):
        spec = plan(*(block(k) for k in "abc"))
        rows = (
            complete("a")
            + complete("b")
            + [
                answer("c", "primary", "left"),
                answer("c", "swap", "same"),
                answer("c", "aa", "right"),
                answer("c", "control", "right"),
            ]
        )
        spec.update(aa_max_bp=3333, swap_min_bp=6667, control_min_bp=6667)
        self.assertEqual(audit(spec, rows)["issues"], ["aa_bias", "control_weak", "swap_inconsistent"])
        spec.update(aa_max_bp=3334, swap_min_bp=6666, control_min_bp=6666)
        self.assertEqual(audit(spec, rows)["issues"], [])


class SchemaTests(unittest.TestCase):
    def test_exact_fields_at_every_level(self):
        spec, rows = fixture()
        result = responses(encode(spec), rows)
        for obj in (spec, spec["blocks"][-1], result, rows[-1], rows[-1]["scores"]):
            for key in list(obj):
                value = obj.pop(key)
                self.check_bad_fields(spec, result)
                obj[key] = value
            obj["extra"] = "private"
            self.check_bad_fields(spec, result)
            del obj["extra"]

    def check_bad_fields(self, spec, result):
        data = encode(spec)
        if "plan_sha256" in result:
            result["plan_sha256"] = digest(data)
        with self.assertRaises(ValueError):
            blind_panel.audit(data, encode(result), digest(data))

    def test_integer_types_limits_and_container_shapes(self):
        spec = plan()
        for key, lo, hi in (
            ("schema", 1, 1),
            ("min_observers", 1, 1_000_000),
            ("min_scenes", 1, 1_000_000),
            ("aa_max_bp", 0, 10_000),
            ("control_min_bp", 0, 10_000),
            ("swap_min_bp", 0, 10_000),
        ):
            for value in (lo - 1, hi + 1, True, False, 1.0, "1", None, {}, []):
                with self.assertRaises(ValueError):
                    audit(dict(spec, **{key: value}), [])
            for value in (lo, hi):
                self.assertEqual(audit(dict(spec, **{key: value}), [])["status"], "blocked")
        for value in ([], {}, None, "G", [1], [[]], [None]):
            for key in ("required_groups", "blocks"):
                with self.assertRaises(ValueError):
                    audit(dict(spec, **{key: value}), [])

    def test_identifiers_membership_and_side_enums(self):
        longest = "aZ_-" * 10
        spec = plan(block(longest, longest, longest, longest), block("X"), block("x"))
        spec["required_groups"].append(longest)
        self.assertEqual(audit(spec, complete(longest) + complete("X") + complete("x"))["issues"], [])
        for bad in ("", "x\n", "a b", "é", "a.", longest + "1", [], 2, None):
            for key in ("id", "observer", "scene", "group"):
                row = dict(block("x"), **{key: bad})
                with self.assertRaises(ValueError):
                    audit(plan(row), [])
            with self.assertRaises(ValueError):
                audit(dict(plan(), required_groups=["G", bad]), [])
        for bad in (
            plan(block("x"), block("x")),
            plan(block("x", group="g")),
            dict(plan(), required_groups=["G", "G"]),
            dict(plan(block("x"), block("y", group="g")), required_groups=["G", "g"]),
            plan(block("x", left="a")),
            plan(block("x", control="A")),
            plan(block("x", left=[])),
            plan(block("x", control={})),
        ):
            with self.assertRaises(ValueError):
                audit(bad, [])

    def test_response_shape_and_binding_even_after_valid_rows(self):
        spec, rows = fixture()
        data = encode(spec)
        good = responses(data, rows)
        for change in (
            {"schema": True},
            {"schema": 1.0},
            {"schema": 2},
            {"plan_sha256": digest(data).upper()},
            {"plan_sha256": []},
            {"answers": None},
            {"answers": {}},
            {"answers": "[]"},
        ):
            with self.assertRaises(ValueError):
                blind_panel.audit(data, encode(dict(good, **change)), digest(data))
        for last in (
            rows[0],
            dict(rows[0], id="A"),
            dict(rows[0], id=[]),
            dict(rows[0], kind="AA"),
            dict(rows[0], kind=[]),
            None,
            [],
            dict(rows[0], scores=None),
        ):
            with self.assertRaises(ValueError):
                audit(spec, [*rows, last])
        for kind in ("primary", "aa", "swap", "control"):
            for key in KEYS:
                for bad in (None, "A", "LEFT", [], {}, False):
                    row = answer("x", kind, "left")
                    row["scores"][key] = bad
                    with self.assertRaises(ValueError):
                        audit(plan(), [row])


class FileTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.p = self.root / "Private plan.json"
        self.r = self.root / "Private responses.json"
        self.spec, self.rows = fixture()
        self.raw = encode(self.spec)
        self.pin = digest(self.raw)
        self.reply = encode(responses(self.raw, self.rows))
        self.p.write_bytes(self.raw)
        self.r.write_bytes(self.reply)
        self.args = [str(self.p), str(self.r), FLAG, self.pin]

    def invoke(self, code, want, *args):
        proc = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), *args],
            check=False,
            cwd=self.root,
            capture_output=True,
            timeout=10,
            env={**os.environ, "PYTHONIOENCODING": "utf-16"},
        )
        self.assertEqual(proc.returncode, code)
        self.assertEqual(proc.stderr, b"")
        actual = json.loads(proc.stdout.decode("utf-8"))
        self.assertEqual(json.dumps(actual, sort_keys=True), json.dumps(want, sort_keys=True))

    def test_cli_exact_output_from_other_cwd_and_no_writes(self):
        self.invoke(0, expected(), self.p.name, self.r.name, FLAG, self.pin)
        self.assertEqual(self.p.read_bytes(), self.raw)
        self.assertEqual(self.r.read_bytes(), self.reply)
        self.assertEqual(set(self.root.iterdir()), {self.p, self.r})
        self.p.write_bytes(self.raw + b"\n")
        self.invoke(2, INVALID, *self.args)
        self.pin = digest(self.p.read_bytes())
        self.invoke(2, INVALID, self.p, self.r, FLAG, self.pin)
        self.r.write_bytes(encode(responses(self.p.read_bytes(), [])))
        self.invoke(
            1,
            {
                "status": "blocked",
                "product_eligible": False,
                "coverage": {
                    "planned": 4,
                    "complete": 0,
                    "observers": 0,
                    "scenes": 0,
                    "pairs": 0,
                    "missing": 16,
                    "groups_short": 1,
                },
                "controls": {
                    "aa": {"left": 0, "right": 0, "same": 0, "unsure": 0},
                    "swap": {"consistent": 0, "total": 0},
                    "degraded": {"detected": 0, "total": 0},
                },
                "dimensions": {key: {"A": 0, "B": 0, "same": 0, "unsure": 0} for key in KEYS},
                "issues": [
                    "aa_absent",
                    "control_absent",
                    "groups_short",
                    "missing_answers",
                    "observers_short",
                    "scenes_short",
                    "swap_absent",
                ],
            },
            self.p,
            self.r,
            FLAG,
            self.pin,
        )
        self.r.write_bytes(encode(responses(self.p.read_bytes(), [*self.rows, {"Private": True}])))
        self.invoke(2, INVALID, self.p, self.r, FLAG, self.pin)

    def test_cli_silent_parameter_and_read_failures(self):
        self.invoke(2, INVALID, "--help")
        self.invoke(2, INVALID, *self.args, FLAG, self.pin)
        self.invoke(2, INVALID, self.p, self.r, "--plan-sha", self.pin)
        self.invoke(2, INVALID, "Private missing.json", self.r, FLAG, self.pin)
        for argv in (
            [],
            self.args[:2],
            self.args[:3],
            [*self.args, "private"],
            [*self.args, FLAG + "=" + self.pin],
            [*self.args[:3], self.pin.upper()],
            [*self.args[:3], self.pin + "\n"],
            [*self.args[:3], "0" * 64],
            [*self.args[:3], self.pin[:-1]],
            [self.args[0], str(self.root), FLAG, self.pin],
        ):
            self.assertEqual(blind_panel.run(argv), INVALID)

    def test_strict_json_and_duplicate_decoded_keys(self):
        for data in (self.raw, self.reply):
            bad_inputs = [
                b"\xef\xbb\xbf" + data,
                data.decode().encode("utf-16"),
                data + b"\xff",
                data + b"{}",
                data[:-1] + b",}",
                b"[]",
                b"null",
                b"[ " * 5000 + b"]" * 5000,
                data.replace(b'"schema":1', b'"schema":1,"sche\\u006da":1'),
            ]
            for value in (b"NaN", b"Infinity", b"-Infinity", b"1e999", b"1.0", b"1" * 5000):
                bad_inputs.append(data.replace(b'"schema":1', b'"schema":' + value))
            if data == self.raw:
                bad_inputs.append(data.replace(b'"id":"a"', b'"id":"a","id":"a"'))
            else:
                bad_inputs.append(data.replace(b'"cast":"left"', b'"cast":"left","cast":"left"'))
            for bad in bad_inputs:
                self.assertNotEqual(data, bad)
                if data == self.raw:
                    self.p.write_bytes(bad)
                    self.r.write_bytes(encode(responses(bad, self.rows)))
                else:
                    self.p.write_bytes(self.raw)
                    self.r.write_bytes(bad)
                self.assertEqual(blind_panel.run([*self.args[:3], digest(self.p.read_bytes())]), INVALID)

    def test_each_size_limit_is_inclusive_and_digest_covers_whitespace(self):
        size = 2 * 1024 * 1024
        for plan_size, reply_size in ((size, size), (size + 1, size), (size, size + 1)):
            data = self.raw.ljust(plan_size)
            self.p.write_bytes(data)
            self.r.write_bytes(encode(responses(data, self.rows)).ljust(reply_size))
            want = expected() if max(plan_size, reply_size) == size else INVALID
            self.assertEqual(blind_panel.run([*self.args[:3], digest(data)]), want)

    def test_explicit_network_names_never_reach_filesystem(self):
        with patch.object(Path, "absolute", side_effect=AssertionError):
            for name in (
                "//invalid/share",
                r"\\invalid\share",
                r"\/invalid/share",
                r"\\?\UNC\invalid\share",
            ):
                self.assertEqual(blind_panel.run([name, *self.args[1:]]), INVALID)

    def test_refuse_links_and_special_files_before_opening(self):
        folder = self.root / "folder"
        folder.mkdir()
        linked = self.root / "alias"
        target = folder / self.p.name
        target.write_bytes(self.raw)
        hard = self.root / "hard"
        source = self.root / "source"
        source.write_bytes(self.raw)
        hard.hardlink_to(source)
        bad = [hard, self.root, linked / self.p.name, linked / ".." / self.p.name]
        if os.name == "nt":
            import _winapi

            _winapi.CreateJunction(str(folder), str(linked))
            bad.extend([self.root / "NUL", self.root / "file:stream"])
        else:
            linked.symlink_to(folder, target_is_directory=True)
            (self.root / "alias_file").symlink_to(target)
            os.mkfifo(self.root / "fifo")
            bad.extend([self.root / "alias_file", self.root / "fifo"])
        with patch("builtins.open", side_effect=AssertionError):
            for name in bad:
                self.assertEqual(blind_panel.run([str(name), *self.args[1:]]), INVALID)


if __name__ == "__main__":
    unittest.main()
