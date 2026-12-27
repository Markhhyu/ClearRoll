"""Isolated test data. Product references are identifiers, never opened by these tests."""

import unittest
from copy import deepcopy

import material_manifest as p
from material_slots import S, W, compact


def doc():
    pairs = {}
    for link in p.links():
        entry = {
            "side": 65,
            "file": link.file,
            "calibration_space": link.calibration,
            "look_retention": 1,
            "hash": "aaa",
        }
        if link.pair != p.SPLIT:
            entry["dtype"] = "float16"
        pairs.setdefault(link.pair, {})[link.space] = entry
    return {"version": 1, "pairs": pairs}


def encode(data):
    return compact(data).encode()


def make_report(n):
    return {
        "policy": "both",
        "exit_code": int(n > 0),
        "catalog": {
            "checked": True,
            "pairs": 11,
            "entries": 22,
            "table_references": 22,
            "unique_tables": 12,
            "profile_references": 44,
            "unique_profiles": 14,
            "direct_profile_references": 44,
            "base_profile_references": 0,
            "shared_tables": list(range(10)),
            "profile_classifications": {
                "direct": {"newline-only": n, "raw-match": 44 - n},
                "base": {"raw-match": 0},
            },
        },
        "policies": {
            "strict": {
                "problem_count": n,
                "passed": n == 0,
                "problems": [{"code": "profile-newline-only"}] * n,
            },
            "newline": {"problem_count": 0, "passed": True, "problems": []},
        },
    }


class ManifestControls(unittest.TestCase):
    def test_assignment(self):
        p.check_index(encode(doc()))
        expected = list(p.links())
        self.assertEqual(len(expected), 22)
        self.assertEqual(sum(x.dtype == "omitted" for x in expected), 2)
        self.assertEqual(sum(x.calibration == S for x in expected), 1)
        self.assertEqual(len({x.file for x in expected}), 12)
        self.assertEqual(sum(x.space == W for x in expected), 11)

    def test_calibration_swap_or_duplicate_pair(self):
        for slot, key, value in [
            (p.SPLIT, "dtype", "omitted"),
            (p.SPLIT, "look_retention", True),
            (p.SPLIT, "calibration_space", W),
            (p.SPLIT, "file", "abc.lut3d"),
            (p.PAIRS[1], "film_base_hash", "aaa"),
            (p.PAIRS[1], "hash", "xyz"),
        ]:
            obj = doc()
            obj["pairs"][slot][S][key] = value
            with self.assertRaises(ValueError):
                p.check_index(encode(obj))
        with self.assertRaises(ValueError):
            p.check_index(encode(doc()).replace(p.SPLIT.encode(), p.PAIRS[1].encode()))

    def test_direct_role(self):
        profiles = {}
        for link in p.links():
            film, print_id = link.pair.split("|")
            profiles[film] = {"info": {"stock": film, "stage": "filming", "support": "film"}}
            profiles[print_id] = {
                "info": {
                    "stock": print_id,
                    "stage": "printing",
                    "support": "paper" if print_id != "kodak_2383" else "film",
                }
            }

        def run(items):
            p.check_roles({k: encode(v) for k, v in items.items()})

        run(profiles)
        for field, value in (("stock", "other"), ("stage", "filming"), ("support", "paper")):
            bad = deepcopy(profiles)
            bad["kodak_2383"]["info"][field] = value
            with self.assertRaises(ValueError):
                run(bad)
        profiles["kodak_2383"]["derived_from"] = "base"
        with self.assertRaises(ValueError):
            run(profiles)

    def test_pins_only_line_endings(self):
        for n in (0, 22, 44):
            self.assertEqual(p.check_audit(make_report(n)), {"raw": 44 - n, "alternate_newline": n})
        for key, value in (("unique_profiles", 15), ("pairs", 10), ("checked", False)):
            report = make_report(0)
            report["catalog"][key] = value
            with self.assertRaises(ValueError):
                p.check_audit(report)
        report = make_report(1)
        report["policies"]["strict"]["problems"][0]["code"] = "table-hash"
        with self.assertRaises(ValueError):
            p.check_audit(report)
        report = make_report(0)
        report["policies"]["newline"]["passed"] = False
        with self.assertRaises(ValueError):
            p.check_audit(report)
