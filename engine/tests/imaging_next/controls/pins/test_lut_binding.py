"""Self-tests for the independent B2 synthetic Minilab binding checker.

Each class run uses one unique temporary directory under ``B2_LUT_TMP`` when
that explicit dedicated base is set, otherwise under the system temp dir.  A
failed run preserves that directory and prints its path for evidence; a
successful run removes it and does not ignore cleanup failures.
"""
from __future__ import annotations

import os
import shutil
import struct
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import lut_binding
import verify_fixtures as fixtures
import verify_selection as verify

S, W, D = "sRGB", "ProPhoto RGB", "Display P3"
F0 = "profiles/F0.json"
INDEX = "minilab/index.json"


def _temp_base():
    override = os.environ.get("B2_LUT_TMP")
    if not override:
        return None
    base = Path(override)
    base.mkdir(parents=True, exist_ok=True)
    return base


def _cleanup_temp(path, failed):
    if failed:
        print(f"\nPreserving failed test directory: {path}", flush=True)
        return
    try:
        shutil.rmtree(path)
    except OSError as exc:
        print(f"\nFailed to clean temporary test directory: {path}: {exc}",
              file=sys.stderr, flush=True)
        raise


def obs(request, output, lookup, declared, *, stage="selected", error="", side=65,
        marker=None, film_density=.11, film_density40=.15, paper_density=.15, base=""):
    return {
        "request": request,
        "output": output,
        "lookup": lookup,
        "declared": declared,
        "stage": stage,
        "error": error,
        "side": side,
        "marker": marker,
        "film_density": film_density,
        "film_density40": film_density40,
        "paper_density": paper_density,
        "base": base,
    }


def row_for(case, film, space, lookup, marker, cause):
    stage = "selected" if marker is not None else (
        "empty" if cause in ("unlisted", "M06-bypass") else "load")
    error = {
        "profile-pin": verify.STALE,
        "table-unavailable": verify.BAD_TABLE,
        "nonfinite": "minilab: nonfinite payload",
    }.get(cause, "")
    side = 65 if stage == "selected" or cause == "nonfinite" else 0
    if film == "F1":
        d0, d40 = .12, .16
    elif case in ("numeric", "refresh"):
        d0, d40 = .11, .25
    else:
        d0, d40 = .11, .15
    return obs(
        f"{film}|P", space, lookup,
        "F1|P" if case == "alias" else lookup,
        stage=stage, error=error, side=side, marker=marker,
        film_density=d0, film_density40=d40,
        base="F0" if film == "FA" else "",
    )


_NATIVE_REJECT = {
    "profile-pin", "table-unavailable", "nonfinite",
    "M06-redirect", "M06-bypass", "M06-unexpected-hit",
}


def expected_for(cause):
    if cause == "matched":
        return "match", "unbound"
    if cause == "unlisted":
        return "empty", "unbound"
    if cause in _NATIVE_REJECT:
        return "reject", "reject"
    return "reject", "unbound"


class _ResultTracker:
    """Forward the unittest result protocol without reading optional lists."""

    def __init__(self, result):
        self._result = result
        self.failed = False

    def __getattr__(self, name):
        return getattr(self._result, name)

    def addFailure(self, test, err):
        self.failed = True
        return self._result.addFailure(test, err)

    def addError(self, test, err):
        self.failed = True
        return self._result.addError(test, err)

    def addSubTest(self, test, subtest, err):
        if err is not None:
            self.failed = True
        add = getattr(self._result, "addSubTest", None)
        if add is not None:
            return add(test, subtest, err)
        if err is not None:
            return self._result.addFailure(subtest, err)
        return None


class LutBindingTests(unittest.TestCase):
    _failed = False

    def run(self, result=None):
        if result is None:
            result = self.defaultTestResult()
        tracker = _ResultTracker(result)
        super().run(tracker)
        if tracker.failed:
            type(self)._failed = True
        return result

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="b2-lut-binding-", dir=_temp_base()))
        try:
            cls.seed = cls.tmp / "seed"
            verify.seed(cls.seed)
            cls.seed_snapshot = verify.snapshot(cls.seed)
            cls.roots = {}
            for name in verify.CASES:
                root = cls.tmp / name
                shutil.copytree(cls.seed, root)
                if name == "refresh":
                    verify.mutate(root, "numeric")
                    index = verify.pinned(verify.read(root / INDEX), "F0",
                                          (root / F0).read_bytes())
                    (root / INDEX).write_bytes(verify.encode(index))
                else:
                    verify.mutate(root, name)
                cls.roots[name] = root
        except BaseException:
            print(f"\nPreserving failed test directory: {cls.tmp}", flush=True)
            raise

    @classmethod
    def tearDownClass(cls):
        _cleanup_temp(cls.tmp, cls._failed)

    def fresh(self):
        parent = Path(tempfile.mkdtemp(prefix="extra-", dir=self.tmp))
        dest = parent / "root"
        shutil.copytree(self.seed, dest)
        return dest

    def call(self, root, row, *, trusted=True):
        before_root = verify.snapshot(root)
        before_row = deepcopy(row)
        result = lut_binding.check(root, row, trusted=trusted)
        self.assertIsInstance(result, tuple)
        self.assertEqual(len(result), 2)
        status, reason = result
        self.assertIn(status, ("match", "empty", "reject", "unbound"))
        self.assertIsInstance(reason, str)
        self.assertTrue(reason.strip())
        self.assertEqual(verify.snapshot(root), before_root)
        self.assertEqual(row, before_row)
        return status, reason

    def profile_root(self, mutator, stock="F0"):
        root = self.fresh()
        path = root / "profiles" / f"{stock}.json"
        doc = verify.read(path)
        mutator(doc)
        path.write_bytes(verify.encode(doc))
        index = verify.pinned(verify.read(root / INDEX), stock, path.read_bytes())
        (root / INDEX).write_bytes(verify.encode(index))
        return root

    def test_cases_both_trust_modes_and_zero_mutation(self):
        counts = {"match": 0, "empty": 0, "reject": 0, "unbound": 0}
        rows = 0
        for case, targets in verify.CASES.items():
            root = self.roots[case]
            for film, space, lookup, marker, cause in targets:
                rows += 1
                row = row_for(case, film, space, lookup, marker, cause)
                exp_t, exp_u = expected_for(cause)
                for trusted, expected in ((True, exp_t), (False, exp_u)):
                    with self.subTest(case=case, request=row["request"],
                                      output=space, trusted=trusted):
                        status, reason = self.call(root, row, trusted=trusted)
                        self.assertEqual(status, expected, (case, row, trusted, reason))
                        counts[status] += 1
        self.assertEqual(rows, 25)
        self.assertEqual(counts, {"match": 9, "empty": 1, "reject": 24, "unbound": 16})
        self.assertEqual(verify.snapshot(self.seed), self.seed_snapshot)

    def test_semantic_json_equivalence_and_duplicate_keys(self):
        anchor = obs("F0|P", S, "F0|P", "F0|P", marker=1)
        fa = obs("FA|P", S, "FA|P", "FA|P", marker=3, base="F0")

        root = self.fresh()
        path = root / F0
        path.write_bytes(b"  \n" + path.read_bytes())
        index = verify.pinned(verify.read(root / INDEX), "F0", path.read_bytes())
        (root / INDEX).write_bytes(verify.encode(index))
        for row in (anchor, fa):
            self.assertEqual(self.call(root, row, trusted=True)[0], "match")
            self.assertEqual(self.call(root, row, trusted=False)[0], "unbound")

        root = self.fresh()
        path = root / F0
        text = path.read_text().replace(
            '"stock": "F0",', '"stock": "F0",\n    "stock": "F0",', 1)
        path.write_bytes(text.encode())
        index = verify.pinned(verify.read(root / INDEX), "F0", path.read_bytes())
        (root / INDEX).write_bytes(verify.encode(index))
        for trusted in (True, False):
            self.assertEqual(self.call(root, anchor, trusted=trusted)[0], "reject")

        root = self.fresh()
        text = (root / INDEX).read_text().replace(
            '"side": 65,', '"side": 65,\n        "side": 65,', 1)
        (root / INDEX).write_bytes(text.encode())
        for trusted in (True, False):
            self.assertEqual(self.call(root, anchor, trusted=trusted)[0], "reject")

        root = self.fresh()
        fa_path = root / "profiles/FA.json"
        doc = verify.read(fa_path)
        doc["info"]["log_sensitivity_density_over_min"] = True
        fa_path.write_bytes(verify.encode(doc))
        digest = fixtures.fnv1a64(fa_path.read_bytes())
        index = verify.read(root / INDEX)
        for entry in index["pairs"]["FA|P"].values():
            entry["film_hash"] = digest
        (root / INDEX).write_bytes(verify.encode(index))
        for trusted in (True, False):
            self.assertEqual(self.call(root, fa, trusted=trusted)[0], "reject")

    def test_trusted_anchor_binds_file_calibration_content_and_domains(self):
        anchor = obs("F0|P", S, "F0|P", "F0|P", marker=1)

        root = self.fresh()
        path = root / "minilab/f0_p_srgb.lut3d"
        raw = bytearray(path.read_bytes())
        raw[-1] ^= 1
        path.write_bytes(bytes(raw))
        index = verify.read(root / INDEX)
        index["pairs"]["F0|P"][S]["hash"] = fixtures.fnv1a64(bytes(raw))
        (root / INDEX).write_bytes(verify.encode(index))
        self.assertEqual(self.call(root, anchor, trusted=True)[0], "reject")
        self.assertEqual(self.call(root, anchor, trusted=False)[0], "unbound")

        root = self.fresh()
        path = root / "minilab/f0_p_srgb.lut3d"
        raw = bytearray(path.read_bytes())
        struct.pack_into("<f", raw, 4, -2.0)
        path.write_bytes(bytes(raw))
        index = verify.read(root / INDEX)
        index["pairs"]["F0|P"][S]["hash"] = fixtures.fnv1a64(bytes(raw))
        (root / INDEX).write_bytes(verify.encode(index))
        self.assertEqual(self.call(root, anchor, trusted=True)[0], "reject")
        self.assertEqual(self.call(root, anchor, trusted=False)[0], "unbound")

        root = self.fresh()
        old = root / "minilab/f0_p_srgb.lut3d"
        new = root / "minilab/f0_p_srgb_renamed.lut3d"
        old.rename(new)
        index = verify.read(root / INDEX)
        index["pairs"]["F0|P"][S]["file"] = "f0_p_srgb_renamed.lut3d"
        (root / INDEX).write_bytes(verify.encode(index))
        self.assertEqual(self.call(root, anchor, trusted=True)[0], "reject")
        self.assertEqual(self.call(root, anchor, trusted=False)[0], "unbound")

        root = self.fresh()
        index = verify.read(root / INDEX)
        index["pairs"]["F0|P"][S]["calibration_space"] = W
        (root / INDEX).write_bytes(verify.encode(index))
        self.assertEqual(self.call(root, anchor, trusted=True)[0], "reject")
        self.assertEqual(self.call(root, anchor, trusted=False)[0], "unbound")

        for bad in (D, "Adobe RGB", "", True, 1, None, []):
            root = self.fresh()
            index = verify.read(root / INDEX)
            index["pairs"]["F0|P"][S]["calibration_space"] = bad
            (root / INDEX).write_bytes(verify.encode(index))
            for trusted in (True, False):
                self.assertEqual(self.call(root, anchor, trusted=trusted)[0], "reject", bad)

        for legal in (0, 0.5):
            root = self.fresh()
            index = verify.read(root / INDEX)
            index["pairs"]["F0|P"][S]["look_retention"] = legal
            (root / INDEX).write_bytes(verify.encode(index))
            self.assertEqual(self.call(root, anchor, trusted=True)[0], "reject", legal)
            self.assertEqual(self.call(root, anchor, trusted=False)[0], "unbound", legal)

        root = self.fresh()
        index = verify.read(root / INDEX)
        index["pairs"]["F0|P"][S]["look_retention"] = 1.0
        (root / INDEX).write_bytes(verify.encode(index))
        self.assertEqual(self.call(root, anchor, trusted=True)[0], "match")
        self.assertEqual(self.call(root, anchor, trusted=False)[0], "unbound")

        for bad in (-0.1, 1.1, 2, True, "1", None):
            root = self.fresh()
            index = verify.read(root / INDEX)
            index["pairs"]["F0|P"][S]["look_retention"] = bad
            (root / INDEX).write_bytes(verify.encode(index))
            for trusted in (True, False):
                self.assertEqual(self.call(root, anchor, trusted=trusted)[0], "reject", bad)

    def test_marker_non_integer_and_exact_numbers(self):
        root = self.fresh()
        path = root / "minilab/f0_p_srgb.lut3d"
        raw = bytearray(path.read_bytes())
        struct.pack_into("<e", raw, 28, 0.5)
        path.write_bytes(bytes(raw))
        index = verify.read(root / INDEX)
        index["pairs"]["F0|P"][S]["hash"] = fixtures.fnv1a64(bytes(raw))
        (root / INDEX).write_bytes(verify.encode(index))
        row = obs("F0|P", S, "F0|P", "F0|P", marker=0.5)
        self.assertEqual(self.call(root, row, trusted=True)[0], "reject")
        self.assertEqual(self.call(root, row, trusted=False)[0], "unbound")

        row = obs("F0|P", S, "F0|P", "F0|P", marker=1.0)
        self.assertEqual(self.call(self.roots["anchor"], row, trusted=True)[0], "match")
        self.assertEqual(self.call(self.roots["anchor"], row, trusted=False)[0], "unbound")

        for bad in (True, "1", [], None):
            row = obs("F0|P", S, "F0|P", "F0|P", marker=bad)
            for trusted in (True, False):
                self.assertEqual(self.call(self.roots["anchor"], row,
                                           trusted=trusted)[0], "reject", bad)

        for key in ("film_density", "film_density40", "paper_density"):
            row = obs("F0|P", S, "F0|P", "F0|P", marker=1)
            row[key] = .1500000000005
            for trusted in (True, False):
                self.assertEqual(self.call(self.roots["anchor"], row,
                                           trusted=trusted)[0], "reject", key)
        row = obs("F0|P", S, "F0|P", "F0|P", marker=1.0000000000005)
        for trusted in (True, False):
            self.assertEqual(self.call(self.roots["anchor"], row,
                                       trusted=trusted)[0], "reject")

    def test_index_and_profile_type_confusion(self):
        anchor = obs("F0|P", S, "F0|P", "F0|P", marker=1)

        def index_root(mutator):
            root = self.fresh()
            index = verify.read(root / INDEX)
            mutator(index)
            (root / INDEX).write_bytes(verify.encode(index))
            return root

        mutations = [
            lambda i: i.__setitem__("version", True),
            lambda i: i.__setitem__("version", 1.0),
            lambda i: i.__setitem__("pairs", []),
            lambda i: i["pairs"]["F0|P"][S].__setitem__("side", 65.0),
            lambda i: i["pairs"]["F0|P"][S].__setitem__("side", True),
            lambda i: i["pairs"]["F0|P"][S].__setitem__("dtype", True),
            lambda i: i["pairs"]["F0|P"][S].__setitem__("dtype", "float32"),
            lambda i: i["pairs"]["F0|P"][S].__setitem__("look_retention", True),
            lambda i: i["pairs"]["F0|P"][S].pop("look_retention"),
            lambda i: i["pairs"]["F0|P"][S].__setitem__("file", "../evil.lut3d"),
            lambda i: i["pairs"]["F0|P"][S].__setitem__(
                "hash", i["pairs"]["F0|P"][S]["hash"].upper()),
            lambda i: i["pairs"]["F0|P"][S].__setitem__("hash", 123),
            lambda i: i["pairs"]["F0|P"][S].__setitem__("film_hash", True),
            lambda i: i["pairs"]["F0|P"][S].__setitem__("calibration_space", True),
            lambda i: i["pairs"]["F0|P"][S].__setitem__("calibration_space", ""),
            lambda i: i["pairs"]["F0|P"].__setitem__(S, []),
        ]
        for number, mutator in enumerate(mutations):
            root = index_root(mutator)
            for trusted in (True, False):
                with self.subTest(index_case=number, trusted=trusted):
                    self.assertEqual(self.call(root, anchor, trusted=trusted)[0], "reject")

        root = self.fresh()
        (root / INDEX).write_bytes(b'{"version": 1, "pairs": NaN}\n')
        for trusted in (True, False):
            self.assertEqual(self.call(root, anchor, trusted=trusted)[0], "reject")

        profile_cases = [
            lambda d: d["info"].__setitem__("stock", 1),
            lambda d: (d["info"].__setitem__("support", "paper"),
                       d["info"].__setitem__("stage", "printing")),
            lambda d: d.pop("data"),
            lambda d: d["data"]["base_density"].__setitem__(40, True),
        ]
        for mutator in profile_cases:
            root = self.profile_root(mutator)
            for trusted in (True, False):
                self.assertEqual(self.call(root, anchor, trusted=trusted)[0], "reject")

    def test_seed_profile_shape_mutations_reject_both_modes(self):
        anchor = obs("F0|P", S, "F0|P", "F0|P", marker=1)
        mutations = [
            lambda d: d["data"].pop("wavelengths"),
            lambda d: d["data"].__setitem__("channel_density", []),
            lambda d: d["data"].__setitem__(
                "base_density", d["data"]["base_density"][:41]),
        ]
        for number, mutator in enumerate(mutations):
            root = self.profile_root(mutator)
            for trusted in (True, False):
                with self.subTest(shape_case=number, trusted=trusted):
                    self.assertEqual(self.call(root, anchor, trusted=trusted)[0],
                                     "reject")

    def test_alias_base_and_spectral_binding(self):
        fa = obs("FA|P", S, "FA|P", "FA|P", marker=3, base="F0")

        root = self.fresh()
        fa_path = root / "profiles/FA.json"
        doc = verify.read(fa_path)
        doc["derived_from"] = "F1"
        fa_path.write_bytes(verify.encode(doc))
        fa_digest = fixtures.fnv1a64(fa_path.read_bytes())
        f1_digest = fixtures.fnv1a64((root / "profiles/F1.json").read_bytes())
        index = verify.read(root / INDEX)
        for entry in index["pairs"]["FA|P"].values():
            entry["film_hash"] = fa_digest
            entry["film_base_hash"] = f1_digest
        (root / INDEX).write_bytes(verify.encode(index))
        row = obs("FA|P", S, "FA|P", "FA|P", marker=3, film_density=.12,
                  film_density40=.16, base="F1")
        self.assertEqual(self.call(root, row, trusted=True)[0], "reject")
        self.assertEqual(self.call(root, row, trusted=False)[0], "unbound")
        index["pairs"]["FA|P"][S]["film_base_hash"] = fixtures.fnv1a64(
            (root / F0).read_bytes())
        (root / INDEX).write_bytes(verify.encode(index))
        self.assertEqual(self.call(root, row, trusted=False)[0], "reject")

        root = self.fresh()
        fa_path = root / "profiles/FA.json"
        doc = verify.read(fa_path)
        doc["data"] = {}
        fa_path.write_bytes(verify.encode(doc))
        digest = fixtures.fnv1a64(fa_path.read_bytes())
        index = verify.read(root / INDEX)
        for entry in index["pairs"]["FA|P"].values():
            entry["film_hash"] = digest
        (root / INDEX).write_bytes(verify.encode(index))
        for trusted in (True, False):
            self.assertEqual(self.call(root, fa, trusted=trusted)[0], "reject")

        root = self.fresh()
        f0_path = root / F0
        doc = verify.read(f0_path)
        doc["data"]["log_sensitivity"][0][0] += 0.01
        f0_path.write_bytes(verify.encode(doc))
        index = verify.pinned(verify.read(root / INDEX), "F0", f0_path.read_bytes())
        (root / INDEX).write_bytes(verify.encode(index))
        self.assertEqual(self.call(root, fa, trusted=True)[0], "reject")
        self.assertEqual(self.call(root, fa, trusted=False)[0], "unbound")

        root = self.fresh()
        p_path = root / "profiles/P.json"
        doc = verify.read(p_path)
        doc["data"]["log_sensitivity"][0][0] += 0.01
        p_path.write_bytes(verify.encode(doc))
        digest = fixtures.fnv1a64(p_path.read_bytes())
        index = verify.read(root / INDEX)
        for slots in index["pairs"].values():
            for entry in slots.values():
                entry["paper_hash"] = digest
        (root / INDEX).write_bytes(verify.encode(index))
        anchor = obs("F0|P", S, "F0|P", "F0|P", marker=1)
        self.assertEqual(self.call(root, anchor, trusted=True)[0], "reject")
        self.assertEqual(self.call(root, anchor, trusted=False)[0], "unbound")

    def test_unlisted_removed_and_shared_alias_wide_slots(self):
        root = self.fresh()
        index = verify.read(root / INDEX)
        del index["pairs"]["F1|P"]
        (root / INDEX).write_bytes(verify.encode(index))
        row = obs("F1|P", S, "F1|P", "F1|P", stage="empty", side=0, marker=None,
                  film_density=.12, film_density40=.16)
        self.assertEqual(self.call(root, row, trusted=True)[0], "reject")
        self.assertEqual(self.call(root, row, trusted=False)[0], "unbound")

        root = self.fresh()
        index = verify.read(root / INDEX)
        entry = deepcopy(index["pairs"]["F1|P"][S])
        entry["film_hash"] = fixtures.fnv1a64((root / "profiles/X.json").read_bytes())
        entry["paper_hash"] = fixtures.fnv1a64((root / "profiles/P.json").read_bytes())
        index["pairs"]["X|P"] = {S: deepcopy(entry), W: deepcopy(entry)}
        (root / INDEX).write_bytes(verify.encode(index))
        row = obs("X|P", S, "X|P", "X|P", marker=3)
        self.assertEqual(self.call(root, row, trusted=True)[0], "reject")
        self.assertEqual(self.call(root, row, trusted=False)[0], "unbound")

        for output in (W, D):
            row = obs("FA|P", output, "FA|P", "FA|P", marker=3, base="F0")
            self.assertEqual(self.call(self.roots["anchor"], row, trusted=True)[0], "match")
            self.assertEqual(self.call(self.roots["anchor"], row, trusted=False)[0], "unbound")
        row = obs("FA|P", W, "FA|P", "F1|P", marker=3, base="F0")
        self.assertEqual(self.call(self.roots["alias"], row, trusted=True)[0], "match")

    def test_missing_every_observation_field_rejects_both_modes(self):
        base = obs("F0|P", S, "F0|P", "F0|P", marker=1)
        fields = ("request", "output", "stage", "error", "side", "marker",
                  "film_density", "film_density40", "paper_density", "base",
                  "lookup", "declared")
        self.assertEqual(set(base), set(fields))
        for field in fields:
            row = deepcopy(base)
            del row[field]
            for trusted in (True, False):
                with self.subTest(field=field, trusted=trusted):
                    self.assertEqual(self.call(self.roots["anchor"], row,
                                               trusted=trusted)[0], "reject")

    def test_forged_and_type_confused_rows_reject(self):
        base = obs("F0|P", S, "F0|P", "F0|P", marker=1)
        for bad in (None, [], "row", 1, True):
            for trusted in (True, False):
                result = lut_binding.check(self.roots["anchor"], bad, trusted=trusted)
                self.assertIsInstance(result, tuple)
                self.assertEqual(result[0], "reject")
                self.assertTrue(isinstance(result[1], str) and result[1].strip())

        bad_values = {
            "request": [123, True, "F0", "F0|P|X", "F0|", "|P", "F0|../P", "F0 |P"],
            "output": [123, True, "", "Adobe RGB", None],
            "stage": [123, True, "bogus", "", None],
            "error": [None, 123, True, [], "forged"],
            "side": [True, "65", 65.0, 64, -1, None],
            "marker": [True, "1", 2, None],
            "film_density": [True, "0.11", float("nan"), float("inf"), None, .12],
            "film_density40": [True, "0.15", float("nan"), float("inf"), None, .25],
            "paper_density": [True, "0.15", float("nan"), float("inf"), None, .16],
            "base": [123, True, None, "F/0", "BAD SPACE", "F1"],
            "lookup": [123, True, "F0", "F0|P|X", "F1|P"],
            "declared": [123, True, "F0", "F1|P"],
        }
        for field, values in bad_values.items():
            for value in values:
                row = deepcopy(base)
                row[field] = value
                for trusted in (True, False):
                    with self.subTest(field=field, value=repr(value), trusted=trusted):
                        self.assertEqual(self.call(self.roots["anchor"], row,
                                                   trusted=trusted)[0], "reject")

        empty = obs("X|P", S, "X|P", "X|P", stage="empty", side=0, marker=None)
        for delta in ({"side": 65}, {"marker": 1}, {"error": "x"},
                      {"lookup": "F0|P", "declared": "F0|P"}):
            row = dict(empty, **delta)
            for trusted in (True, False):
                self.assertEqual(self.call(self.roots["anchor"], row,
                                           trusted=trusted)[0], "reject")
        listed_empty = obs("F0|P", S, "F0|P", "F0|P", stage="empty", side=0, marker=None)
        for trusted in (True, False):
            self.assertEqual(self.call(self.roots["anchor"], listed_empty,
                                       trusted=trusted)[0], "reject")
        forged_error = dict(base, stage="load", error="forged", side=0, marker=None)
        for trusted in (True, False):
            self.assertEqual(self.call(self.roots["anchor"], forged_error,
                                       trusted=trusted)[0], "reject")

    def test_argument_types_and_internal_errors(self):
        row = obs("F0|P", S, "F0|P", "F0|P", marker=1)
        for bad in (1, 0, "True", None, []):
            result = lut_binding.check(self.roots["anchor"], row, trusted=bad)
            self.assertIsInstance(result, tuple)
            self.assertEqual(result[0], "reject", (bad, result))
            self.assertTrue(isinstance(result[1], str) and result[1].strip())
        for bad_root in ("path", 123, None, self.tmp / "missing-root"):
            result = lut_binding.check(bad_root, row, trusted=True)
            self.assertIsInstance(result, tuple)
            self.assertEqual(result[0], "reject", (bad_root, result))
            self.assertTrue(isinstance(result[1], str) and result[1].strip())
        with patch.object(lut_binding, "_check", side_effect=RuntimeError("internal bug")):
            with self.assertRaises(RuntimeError):
                lut_binding.check(self.roots["anchor"], row, trusted=True)

    def test_temp_isolation_and_cleanup_behavior(self):
        target = self.tmp / "env-base"
        with patch.dict(os.environ, {"B2_LUT_TMP": str(target)}):
            self.assertEqual(_temp_base(), target)
            self.assertTrue(target.is_dir())
        with patch.dict(os.environ, {"B2_LUT_TMP": ""}):
            self.assertIsNone(_temp_base())
        ok = self.tmp / "cleanup-ok"
        ok.mkdir()
        (ok / "x").write_text("x")
        with patch("builtins.print") as printed:
            _cleanup_temp(ok, failed=False)
        printed.assert_not_called()
        self.assertFalse(ok.exists())
        keep = self.tmp / "cleanup-keep"
        keep.mkdir()
        (keep / "x").write_text("x")
        with patch("builtins.print") as printed:
            _cleanup_temp(keep, failed=True)
        printed.assert_called_once()
        message = printed.call_args[0][0]
        self.assertIn("Preserving failed test directory", message)
        self.assertIn(str(keep), message)
        self.assertTrue((keep / "x").is_file())
        shutil.rmtree(keep)
        with patch("builtins.print") as printed:
            with self.assertRaises(OSError):
                _cleanup_temp(self.tmp / "missing-dir", failed=False)
        printed.assert_called_once()
        self.assertIn("Failed to clean temporary test directory",
                      printed.call_args[0][0])


if __name__ == "__main__":
    unittest.main()
