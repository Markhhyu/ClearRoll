"""Fault injection for the two-slot check. No native build or material access required."""

import json
import unittest
from copy import deepcopy

import material_slots as m


def entry(n):
    return {
        "file": f"{n}.lut3d",
        "hash": f"{n:016x}",
        "side": 65,
        "film_hash": "abc",
        "calibration_space": m.S,
    }


SEED = m.compact(
    {
        "version": 1,
        "pairs": {
            m.PAIR: {m.S: entry(1), m.W: entry(2)},
            "F1|P": {m.S: entry(3), m.W: dict(entry(3), film_hash="other")},
        },
    }
).encode()


def policy(case):
    codes = [{"code": case.audit}] if case.audit else []
    p = {"passed": not codes, "problems": codes, "problem_count": len(codes)}
    return {
        "policy": "both",
        "catalog": {"checked": case.audit not in {"duplicate-key", "index-schema"}},
        "policies": {"strict": p, "newline": deepcopy(p)},
        "exit_code": int(bool(codes)),
    }


def scenario(case):
    return {
        "name": case.name,
        "raw": m.index(SEED, case.name),
        "audit": policy(case),
        "reads": [
            m.expectation(case.film, space, k) for k, space in zip(case.native, m.SPACES, strict=True)
        ],
    }


class MaterialSlots(unittest.TestCase):
    def test_counts(self):
        rows = list(map(scenario, m.CASES))
        result = m.summarize(SEED, rows)
        self.assertEqual(result["stages"], {"selected": 31, "load": 5, "empty": 9, "init": 3})
        self.assertEqual(len(result["changed_vs_seed"]), 16)
        self.assertEqual(len(result["audit_clean_changes"]), 5)
        self.assertEqual(len(result["blocked_by_shape"]), 14)
        self.assertEqual(
            [ref for ref in result["changed_vs_seed"] if ref not in result["blocked_by_shape"]],
            [["active_w3", m.W], ["active_w3", m.D]],
        )

    def test_missing_or_duplicated_receipts(self):
        rows = list(map(scenario, m.CASES))
        for bad in (
            rows[1:],
            rows * 2,
            rows[:1] + rows[:-1],
            [dict(rows[0], reads=rows[0]["reads"][:2])] + rows[1:],
            [dict(rows[0], raw=rows[1]["raw"])] + rows[1:],
        ):
            with self.assertRaises(ValueError):
                m.summarize(SEED, bad)

    def test_dependent_space(self):
        case = m.CASES[3]
        doc = m.strict(m.index(SEED, case.name))
        slots = doc["pairs"][m.PAIR]
        self.assertEqual(set(slots), set(m.SPACES))
        self.assertEqual(slots[m.D], entry(3))
        self.assertEqual(slots[m.W], entry(2))
        with self.assertRaises(ValueError):
            m.check_observation(case, 2, m.expectation("F0", m.D, "3"))

    def test_last_key_and_bad_types(self):
        for name, valid in (("pair_first_null", True), ("pair_last_null", False)):
            raw = m.index(SEED, name)
            self.assertEqual(m.shape(raw), "duplicate")
            self.assertEqual(isinstance(json.loads(raw)["pairs"][m.PAIR], dict), valid)
        for wrong in [
            b"null",
            b"{}",
            b"{",
            b"\xff",
            b'{"version":NaN}',
            b'{"version":1e999}',
            SEED.replace(b'"version":1', b'"version":true'),
            SEED.replace(b'"version":1', b'"version":1.0'),
            SEED.replace(b'"side":65', b'"side":65.0'),
            SEED.replace(b'"side":65', b'"side":65,"side":65'),
            SEED.replace(b"F0|P", b"../F0|P"),
            SEED.replace(b"F0|P", b"|P"),
        ]:
            self.assertNotEqual(m.shape(wrong), "ok")

    def test_missing_policy_not_evidence(self):
        case = m.CASES[1]
        for key, value in (("problem_count", 1), ("passed", False), ("problems", [{"code": "unknown"}])):
            record = policy(case)
            record["policies"]["strict"][key] = value
            with self.assertRaises(ValueError):
                m.check_index(case, m.index(SEED, case.name), record)

    def test_checked_not_interchangeable_with_pass(self):
        case = m.CASES[-1]
        result = policy(case)
        result["catalog"]["checked"] = True
        with self.assertRaises(ValueError):
            m.check_index(case, m.index(SEED, case.name), result)

    def test_lookup_side_density_and_marker(self):
        case = m.CASES[0]
        row = m.expectation("F0", m.S, "1")
        for change in (
            {"marker": True},
            {"output": m.D},
            {"lookup": "F1|P"},
            {"request": "F1|P"},
            {"base": "FA"},
            {"side": 0},
            {"film_density40": 0.14},
            {"paper_density": 0.16},
            {"stage": "empty"},
            {"marker": None},
            {"extra": 1},
        ):
            with self.assertRaises(ValueError):
                m.check_observation(case, 0, dict(row, **change))

    def test_empty_is_not_a_pass_for_a_listed_request(self):
        row = m.expectation("F0", m.S, "E")
        self.assertTrue(m.check_observation(m.CASES[6], 0, row))
        with self.assertRaises(ValueError):
            m.check_observation(m.CASES[5], 0, row)
        with self.assertRaises(ValueError):
            m.check_observation(m.CASES[0], 0, row)
