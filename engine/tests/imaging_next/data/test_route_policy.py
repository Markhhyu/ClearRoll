"""In-memory synthetic records only. No media, private manifests or network."""

import copy
import hashlib
import types
import unittest

from route_policy import MAX_REQUIRED, ROUTES, assess, validate_required


def token(value):
    return f"{value:032x}"


def current_row(n, split="validation", route="S3", grant="approved", roll=None):
    return {
        "sample": token(n),
        "sha256": hashlib.sha256(token(n).encode()).hexdigest(),
        "source": token(100 + n),
        "session": token(200 + n),
        "family": token(300 + n),
        "roll": roll,
        "subjects": [token(400 + n)],
        "kind": "synthetic",
        "split": split,
        "approved": True,
        "history": "unseen",
        "training": "excluded",
        "route": route if split == "validation" else None,
        "purpose": split,
        "grant": grant,
        "event": None,
    }


def history_row(n, event="seen", include_unused=False):
    row = {
        "sample": token(n),
        "sha256": hashlib.sha256(f"hist-{n}".encode()).hexdigest(),
        "source": token(500 + n),
        "session": token(600 + n),
        "family": token(700 + n),
        "roll": None,
        "subjects": [token(800 + n)],
        "split": None,
        "event": event,
    }
    if include_unused:
        row.update(route=None, purpose=None, grant=None)
    return row


def quotas(s3=2, c3_single=2, c3_combo=2, d3=2):
    return {
        "S3": s3,
        "C3_single": c3_single,
        "C3_combo": c3_combo,
        "D3": d3,
    }


class RoutePolicyTests(unittest.TestCase):
    def test_routes_constant(self):
        self.assertEqual(ROUTES, ("S3", "C3_single", "C3_combo", "D3"))

    def test_duplicate_rows_count_once_and_non_validation_excluded(self):
        rows = [
            current_row(1, "validation", "S3"),
            current_row(2, "validation", "S3"),
            current_row(3, "validation", "S3"),
            current_row(4, "validation", "S3"),
            current_row(5, "explore", None),
            current_row(6, "explore", None),
            current_row(7, "sealed", None),
            current_row(8, "sealed", None),
        ]
        groups = [(0, 1, 2), (3,), (4, 5), (6, 7)]
        counts, problems = assess(rows, groups, {}, quotas(s3=3, c3_single=1, c3_combo=1, d3=1))

        self.assertEqual(problems, {})
        self.assertEqual(counts["S3"], {"required": 3, "independent": 2, "shortfall": 1})
        self.assertEqual(counts["C3_single"], {"required": 1, "independent": 0, "shortfall": 1})
        self.assertEqual(counts["C3_combo"], {"required": 1, "independent": 0, "shortfall": 1})
        self.assertEqual(counts["D3"], {"required": 1, "independent": 0, "shortfall": 1})

    def test_quota_boundaries_below_exact_above_and_empty(self):
        rows = [
            current_row(1, "validation", "C3_single"),
            current_row(2, "validation", "C3_combo"),
            current_row(3, "validation", "C3_combo"),
            current_row(4, "validation", "D3"),
            current_row(5, "validation", "D3"),
            current_row(6, "validation", "D3"),
        ]
        groups = [(i,) for i in range(len(rows))]
        counts, problems = assess(rows, groups, {}, quotas(s3=2, c3_single=2, c3_combo=2, d3=1))

        self.assertEqual(problems, {})
        self.assertEqual(
            counts,
            {
                "S3": {"required": 2, "independent": 0, "shortfall": 2},
                "C3_single": {"required": 2, "independent": 1, "shortfall": 1},
                "C3_combo": {"required": 2, "independent": 2, "shortfall": 0},
                "D3": {"required": 1, "independent": 3, "shortfall": 0},
            },
        )

        empty_counts, empty_problems = assess([], [], {}, quotas(s3=1, c3_single=2, c3_combo=3, d3=4))
        self.assertEqual(empty_problems, {})
        self.assertEqual(
            empty_counts,
            {
                "S3": {"required": 1, "independent": 0, "shortfall": 1},
                "C3_single": {"required": 2, "independent": 0, "shortfall": 2},
                "C3_combo": {"required": 3, "independent": 0, "shortfall": 3},
                "D3": {"required": 4, "independent": 0, "shortfall": 4},
            },
        )

    def test_history_only_groups_are_ignored(self):
        rows = [
            history_row(1, "seen"),
            history_row(2, "revoked"),
            history_row(3, "seen", include_unused=True),
            history_row(4, "revoked", include_unused=True),
            current_row(5, "validation", "D3"),
        ]
        groups = [(0,), (1,), (2, 3), (4,)]
        counts, problems = assess(rows, groups, {}, quotas(s3=1, c3_single=1, c3_combo=1, d3=1))

        self.assertEqual(problems, {})
        self.assertEqual(counts["D3"], {"required": 1, "independent": 1, "shortfall": 0})

    def test_history_seen_allows_explore_only_and_blocks_holdouts(self):
        rows = [
            history_row(1, "seen"),
            current_row(2, "explore", None),
            history_row(3, "seen"),
            current_row(4, "validation", "S3"),
            current_row(5, "sealed", None),
            history_row(6, "seen"),
        ]
        groups = [(0, 1), (2, 3), (4, 5)]
        counts, problems = assess(rows, groups, {}, quotas(s3=1, c3_single=1, c3_combo=1, d3=1))

        self.assertEqual(problems, {2: ("prior_use",), 4: ("prior_use",)})
        self.assertEqual(counts["S3"], {"required": 1, "independent": 0, "shortfall": 1})

    def test_history_revoked_blocks_any_current_split(self):
        rows = [
            history_row(1, "revoked"),
            current_row(2, "explore", None),
            current_row(3, "validation", "C3_single"),
            history_row(4, "revoked"),
            history_row(5, "revoked"),
            current_row(6, "sealed", None),
            history_row(7, "seen"),
            history_row(8, "revoked"),
            current_row(9, "explore", None),
            history_row(10, "seen"),
            history_row(11, "revoked"),
            current_row(12, "validation", "C3_combo"),
        ]
        groups = [(0, 1), (2, 3), (4, 5), (6, 7, 8), (9, 10, 11)]
        counts, problems = assess(rows, groups, {}, quotas(s3=1, c3_single=1, c3_combo=1, d3=1))

        self.assertEqual(
            problems,
            {
                0: ("revoked",),
                2: ("revoked",),
                4: ("revoked",),
                6: ("revoked",),
                9: ("revoked", "prior_use"),
            },
        )
        self.assertEqual(counts["C3_single"]["independent"], 0)
        self.assertEqual(counts["C3_combo"]["independent"], 0)

    def test_grant_denied_and_unknown_propagate_to_whole_group(self):
        rows = [
            current_row(1, "validation", "S3", grant="approved"),
            current_row(2, "validation", "S3", grant="denied"),
            current_row(3, "validation", "C3_single", grant="approved"),
            current_row(4, "validation", "C3_single", grant="unknown"),
            current_row(5, "validation", "C3_combo", grant="denied"),
            current_row(6, "validation", "C3_combo", grant="unknown"),
            current_row(7, "explore", None, grant="denied"),
            current_row(8, "explore", None, grant="unknown"),
            current_row(9, "sealed", None, grant="denied"),
            current_row(10, "sealed", None, grant="unknown"),
        ]
        groups = [(0, 1), (2, 3), (4, 5), (6,), (7,), (8,), (9,)]
        counts, problems = assess(rows, groups, {}, quotas(s3=1, c3_single=1, c3_combo=1, d3=1))

        self.assertEqual(
            problems,
            {
                0: ("use_denied",),
                2: ("grant_unknown",),
                4: ("use_denied", "grant_unknown"),
                6: ("use_denied",),
                7: ("grant_unknown",),
                8: ("use_denied",),
                9: ("grant_unknown",),
            },
        )
        for route in ROUTES:
            self.assertEqual(counts[route]["independent"], 0)

    def test_conflicts_preserved_and_combined_without_counting(self):
        rows = [
            current_row(1, "explore", None),
            current_row(2, "validation", "S3"),
            current_row(3, "validation", "C3_single"),
            current_row(4, "validation", "C3_combo"),
            history_row(5, "revoked"),
            history_row(6, "seen"),
            current_row(7, "validation", "D3", grant="denied"),
            current_row(8, "sealed", None, grant="unknown"),
            current_row(9, "validation", "D3", grant="approved"),
        ]
        groups = [(0, 1), (2, 3), (4, 5, 6, 7), (8,)]
        conflicts = {
            0: ("split_overlap",),
            2: ("route_overlap",),
            4: ("split_overlap", "route_overlap"),
        }
        counts, problems = assess(rows, groups, conflicts, quotas(s3=1, c3_single=1, c3_combo=1, d3=1))

        self.assertEqual(
            problems,
            {
                0: ("split_overlap",),
                2: ("route_overlap",),
                4: ("split_overlap", "route_overlap", "revoked", "prior_use", "use_denied", "grant_unknown"),
            },
        )
        self.assertEqual(counts["S3"]["independent"], 0)
        self.assertEqual(counts["C3_single"]["independent"], 0)
        self.assertEqual(counts["C3_combo"]["independent"], 0)
        self.assertEqual(counts["D3"], {"required": 1, "independent": 1, "shortfall": 0})

    def test_sealed_combinations(self):
        rows = [
            current_row(1, "sealed", None, grant="approved"),
            current_row(2, "sealed", None, grant="approved"),
            history_row(3, "seen"),
            current_row(4, "sealed", None, grant="approved"),
            history_row(5, "revoked"),
            current_row(6, "sealed", None, grant="approved"),
            current_row(7, "explore", None, grant="approved"),
        ]
        groups = [(0,), (1, 2), (3, 4), (5, 6)]
        conflicts = {5: ("split_overlap",)}
        counts, problems = assess(rows, groups, conflicts, quotas(s3=1, c3_single=1, c3_combo=1, d3=1))

        self.assertEqual(problems, {1: ("prior_use",), 3: ("revoked",), 5: ("split_overlap",)})
        for route in ROUTES:
            self.assertEqual(counts[route]["independent"], 0)

    def test_inputs_not_mutated_and_readonly_mappings_supported(self):
        rows = [
            history_row(1, "seen"),
            current_row(2, "validation", "S3", grant="unknown"),
            current_row(3, "validation", "D3", grant="approved"),
        ]
        groups = [(0, 1), (2,)]
        conflicts = {0: ("split_overlap",)}
        req = quotas(s3=2, c3_single=1, c3_combo=1, d3=1)

        snap_rows = copy.deepcopy(rows)
        snap_groups = copy.deepcopy(groups)
        snap_conflicts = copy.deepcopy(conflicts)
        snap_req = copy.deepcopy(req)

        counts, problems = assess(rows, groups, conflicts, req)
        self.assertEqual(rows, snap_rows)
        self.assertEqual(groups, snap_groups)
        self.assertEqual(conflicts, snap_conflicts)
        self.assertEqual(req, snap_req)

        counts["S3"]["independent"] = 99
        problems[0] = ("mutated",)
        self.assertEqual(req, snap_req)
        self.assertEqual(conflicts, snap_conflicts)

        ro_counts, ro_problems = assess(
            tuple(rows),
            tuple(groups),
            types.MappingProxyType(conflicts),
            types.MappingProxyType(req),
        )
        self.assertEqual(ro_problems, {0: ("split_overlap", "prior_use", "grant_unknown")})
        self.assertEqual(ro_counts["D3"], {"required": 1, "independent": 1, "shortfall": 0})

    def test_validate_required_bounds_and_rejections(self):
        self.assertEqual(MAX_REQUIRED, 2**31 - 1)
        valid_max = quotas(s3=2**31 - 1, c3_single=1, c3_combo=1, d3=1)
        validate_required(valid_max)
        validate_required(types.MappingProxyType(valid_max))

        counts, problems = assess([current_row(1, "validation", "S3")], [(0,)], {}, valid_max)
        self.assertEqual(problems, {})
        self.assertEqual(
            counts["S3"],
            {"required": 2**31 - 1, "independent": 1, "shortfall": 2**31 - 2},
        )

        empty_counts, empty_problems = assess([], [], {}, valid_max)
        self.assertEqual(empty_problems, {})
        self.assertEqual(
            empty_counts["S3"],
            {"required": 2**31 - 1, "independent": 0, "shortfall": 2**31 - 1},
        )

        bad_quotas = [
            None,
            [],
            "PRIVATE",
            {"S3": 1, "C3_single": 1, "C3_combo": 1},
            {"S3": 1, "C3_single": 1, "C3_combo": 1, "D3": 1, "PRIVATE": 1},
            quotas(s3=0),
            quotas(c3_single=-1),
            quotas(s3=2**31),
            quotas(d3=2**31 + 1),
            quotas(c3_combo=2**63),
            quotas(c3_combo=True),
            quotas(d3=False),
            quotas(s3=1.5),
            quotas(d3="PRIVATE"),
        ]
        for bad in bad_quotas:
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError) as direct_err:
                    validate_required(bad)
                self.assertNotIn("PRIVATE", str(direct_err.exception))
                with self.assertRaises(ValueError) as assess_err:
                    assess([], [], {}, bad)
                self.assertEqual(str(assess_err.exception), str(direct_err.exception))


if __name__ == "__main__":
    unittest.main()
