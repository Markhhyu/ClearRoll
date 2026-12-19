"""In-memory synthetic rows only. No media, private manifests or network."""

import copy
import hashlib
import itertools
import unittest

from route_groups import build_groups

ROUTES = ("S3", "C3_single", "C3_combo", "D3")


def token(value):
    return f"{value:032x}"


def row(n, **overrides):
    record = dict(
        sample=token(100 + n),
        sha256=hashlib.sha256(token(100 + n).encode()).hexdigest(),
        source=token(200 + n),
        session=token(300 + n),
        family=token(400 + n),
        roll=None,
        subjects=[token(500 + n)],
        split="explore",
        route=None,
        purpose="explore",
        grant="approved",
        event=None,
    )
    record.update(overrides)
    return record


def history(n, event="seen", **overrides):
    record = row(n, split=None, route=None, purpose=None, grant="denied", event=event)
    record.update(overrides)
    return record


def with_route(n, route, split="validation"):
    return row(n, split=split, route=route, purpose=split)


class GroupingTests(unittest.TestCase):
    def test_empty_input(self):
        self.assertEqual(build_groups([]), ([], {}))

    def test_each_field_links(self):
        for key in ("sample", "sha256", "source", "session", "family", "roll"):
            with self.subTest(key=key):
                first, second = row(0), row(1)
                if key == "roll":
                    first["roll"] = second["roll"] = token(900)
                else:
                    second[key] = first[key]
                self.assertEqual(build_groups([first, second]), ([(0, 1)], {}))

    def test_each_subject_links(self):
        first, second = row(0), row(1)
        second["subjects"] = [second["subjects"][0], first["subjects"][0]]
        self.assertEqual(build_groups([first, second]), ([(0, 1)], {}))

    def test_multi_subject_bridge(self):
        bridge = token(600)
        rows = [row(0, subjects=[token(500), bridge]), row(1, subjects=[bridge, token(501)]), row(2, subjects=[token(501)])]
        self.assertEqual(build_groups(rows), ([(0, 1, 2)], {}))

    def test_transitive_chain_through_history(self):
        rows = [
            row(0),                                      # current
            history(1, sample=token(100), roll=token(700)),
            history(2, event="revoked", roll=token(700), family=token(701)),
            row(3),                                      # current
        ]
        rows[3]["family"] = token(701)
        groups, conflicts = build_groups(rows)
        self.assertEqual(groups, [(0, 1, 2, 3)])
        self.assertEqual(conflicts, {})

    def test_history_shares_sample_or_sha256_with_current(self):
        for key in ("sample", "sha256"):
            with self.subTest(key=key):
                current, old = row(0), history(1)
                old[key] = current[key]
                self.assertEqual(build_groups([old, current]), ([(0, 1)], {}))

    def test_history_links_only_history(self):
        rows = [history(0, event="seen"), history(1, event="revoked")]
        rows[1]["source"] = rows[0]["source"]
        self.assertEqual(build_groups(rows), ([(0, 1)], {}))

    def test_split_overlap(self):
        for left, right in itertools.combinations(("explore", "validation", "sealed"), 2):
            with self.subTest(left=left, right=right):
                first = row(0, split=left, purpose=left)
                second = row(1, split=right, purpose=right)
                for item in (first, second):
                    if item["split"] == "validation":
                        item["route"] = "S3"
                second["source"] = first["source"]
                self.assertEqual(build_groups([first, second]), ([(0, 1)], {0: ("split_overlap",)}))

    def test_same_split_is_not_overlap(self):
        for split in ("explore", "validation", "sealed"):
            with self.subTest(split=split):
                first = row(0, split=split, purpose=split)
                second = row(1, split=split, purpose=split)
                if split == "validation":
                    first["route"] = second["route"] = "D3"
                second["session"] = first["session"]
                self.assertEqual(build_groups([first, second]), ([(0, 1)], {}))

    def test_route_overlap_pairs(self):
        for left, right in itertools.combinations(ROUTES, 2):
            with self.subTest(left=left, right=right):
                first, second = with_route(0, left), with_route(1, right)
                second["source"] = first["source"]
                self.assertEqual(build_groups([first, second]), ([(0, 1)], {0: ("route_overlap",)}))

    def test_all_four_routes_in_one_group(self):
        rows = [with_route(n, route) for n, route in enumerate(ROUTES)]
        for item in rows[1:]:
            item["session"] = rows[0]["session"]
        self.assertEqual(build_groups(rows), ([(0, 1, 2, 3)], {0: ("route_overlap",)}))

    def test_route_only_differs_without_link(self):
        first, second = with_route(0, "S3"), with_route(1, "C3_combo")
        self.assertEqual(build_groups([first, second]), ([(0,), (1,)], {}))

    def test_split_or_route_alone_does_not_link(self):
        rows = [row(0), row(1, split="validation", purpose="validation", route="S3")]
        self.assertEqual(build_groups(rows), ([(0,), (1,)], {}))

    def test_both_conflicts_coexist(self):
        rows = [
            with_route(0, "S3"),
            with_route(1, "C3_combo"),
            row(2, split="explore", purpose="explore"),
        ]
        rows[1]["family"] = rows[0]["family"]
        rows[2]["family"] = rows[0]["family"]
        self.assertEqual(build_groups(rows), ([(0, 1, 2)], {0: ("split_overlap", "route_overlap")}))

    def test_history_ignored_for_conflict_judgement(self):
        rows = [
            row(0, split="validation", purpose="validation", route="S3"),
            history(1, event="seen", split=None, route="C3_single"),
            history(2, event="revoked", route="D3"),
            row(3, split="validation", purpose="validation", route="S3"),
        ]
        for item in rows[1:]:
            item["source"] = rows[0]["source"]
        self.assertEqual(build_groups(rows), ([(0, 1, 2, 3)], {}))

    def test_grant_and_history_purpose_not_judged(self):
        first = row(0, split="validation", purpose="validation", route="S3", grant="denied")
        second = row(1, split="validation", purpose="validation", route="S3", grant="unknown")
        second["sample"] = first["sample"]
        self.assertEqual(build_groups([first, second]), ([(0, 1)], {}))

    def test_null_roll_does_not_link(self):
        rows = [row(0, roll=None), row(1, roll=None)]
        self.assertEqual(build_groups(rows), ([(0,), (1,)], {}))

    def test_field_domains_are_separate(self):
        shared = token(800)
        cases = (
            ("sample", "source"),
            ("sample", "subjects"),
            ("source", "session"),
            ("family", "subjects"),
            ("roll", "family"),
            ("sha256", "sample"),
        )
        for left, right in cases:
            with self.subTest(left=left, right=right):
                first, second = row(0), row(1)
                if right == "subjects":
                    second["subjects"] = [shared]
                else:
                    second[right] = shared
                if left == "subjects":
                    first["subjects"] = [shared]
                else:
                    first[left] = shared
                self.assertEqual(build_groups([first, second]), ([(0,), (1,)], {}))

    def test_order_and_first_index_keys(self):
        rows = [
            row(0),
            row(1),
            row(2),
            row(3),
            row(4),
        ]
        rows[1]["sample"] = rows[4]["sample"]
        rows[4]["split"] = "validation"
        rows[4]["route"] = "S3"
        rows[4]["purpose"] = "validation"
        rows[2]["sha256"] = rows[3]["sha256"]
        groups, conflicts = build_groups(rows)
        self.assertEqual(groups, [(0,), (1, 4), (2, 3)])
        self.assertEqual(conflicts, {1: ("split_overlap",)})

    def test_conflict_never_reports_non_first_index(self):
        rows = [row(0), row(1), row(2)]
        rows[2]["split"] = "sealed"
        rows[2]["purpose"] = "sealed"
        rows[1]["subjects"] = rows[2]["subjects"]
        groups, conflicts = build_groups(rows)
        self.assertEqual(groups, [(0,), (1, 2)])
        self.assertEqual(conflicts, {1: ("split_overlap",)})

    def test_input_is_not_modified(self):
        rows = [
            with_route(0, "S3"),
            with_route(1, "C3_single"),
            history(2, event="seen"),
        ]
        rows[1]["roll"] = rows[2]["roll"] = token(901)
        rows[2]["source"] = rows[0]["source"]
        before = copy.deepcopy(rows)
        build_groups(rows)
        self.assertEqual(rows, before)


if __name__ == "__main__":
    unittest.main()
