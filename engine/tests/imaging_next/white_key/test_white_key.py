"""Portable, synthetic controls only. No compiler, host, external photos or GPU."""
from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[4]
TOOLS = ROOT / "engine/tools/imaging_next/white_key"
path = list(sys.path)
try:
    sys.path.insert(0, str(TOOLS))
    import histories
    import key_check as check
    import variant
    # catalog_native's runner already has a top-level module named study.
    spec = importlib.util.spec_from_file_location("white_key_study", TOOLS / "study.py")
    study = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(study)
finally:
    sys.path[:] = path


class TestVariant(unittest.TestCase):
    def setUp(self):
        self.src = (ROOT / "engine/src/core/setup_cache.cpp").read_bytes().replace(b"\r\n", b"\n")

    def test_pinned_source_including_checkout_line_endings(self):
        windows = self.src.replace(b"\n", b"\r\n")
        for arm in variant.ARMS:
            lf = variant.render(self.src, arm)
            self.assertEqual(variant.render(windows, arm), lf.replace(b"\n", b"\r\n"))
        self.assertEqual(variant.render(self.src, "base"), self.src)

    def test_no_loose_patch(self):
        for bad in (b"", self.src[:-1], self.src + b"\n", self.src.replace(b"\n", b"\r\n", 1)):
            with self.assertRaises(ValueError):
                variant.render(bad, "effective")
        with self.assertRaises(ValueError):
            variant.render(self.src, "unknown")

    def test_interventions_stay_separate(self):
        name, light, fields = (variant.render(self.src, arm) for arm in variant.ARMS[1:])
        self.assertNotIn(b"standard_illuminant(", name)
        self.assertIn(b"|name:", name)
        self.assertNotIn(b"|name:", light)
        self.assertNotIn(b"|window:", light)
        self.assertIn(b"|window:", fields)
        self.assertIn(b"|surface:", fields)
        marker = b"bool SetupCache::tc_lut("
        self.assertEqual(light.split(marker)[1], fields.split(marker)[1])
        for data in (name, light, fields):
            self.assertEqual(data.split(b"    LutEntry entry;")[1], self.src.split(b"    LutEntry entry;")[1])


class TestControls(unittest.TestCase):
    def test_distinct_study_module(self):
        self.assertIsNot(sys.modules.get("study"), study)
        self.assertEqual(Path(study.__file__).resolve(), TOOLS / "study.py")

    def test_only_compiler_streams_must_be_empty_and_hash_bound(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "build/base-compile.stdout"
            log.parent.mkdir()
            source = Path(tmp) / "setup_cache.cpp"
            log.touch()
            source.touch()
            sha = study.digest(log)
            study.verify_file(log, sha)
            with self.assertRaises(ValueError):
                study.verify_file(log, "0"*64)
            with self.assertRaises(ValueError):
                study.verify_file(source, sha)
            other = log.with_name("unexpected.stdout")
            other.touch()
            with self.assertRaises(ValueError):
                study.verify_file(other, sha)
            log.write_bytes(b"unexpected")
            with self.assertRaises(ValueError):
                study.verify_file(log, study.digest(log))

    def test_schedule_and_failure_separation(self):
        cases = {c["id"]: c["steps"] for c in histories.schedule()}
        self.assertEqual(len(cases), 30)
        self.assertEqual(sum(map(len, cases.values())), 112)
        self.assertEqual([s["token"] for s in cases["WAWBOBOA"]], ["WA", "WB", "OB", "OA"])
        self.assertEqual(cases["full_unknown"][4]["stock"], "custom_z")
        self.assertEqual(cases["unknown"][2]["stock"], "custom")
        self.assertTrue(all(s["mode"] == "normal" for s in cases["XYX"]))

    def test_same_values_can_have_different_shapes_and_roles(self):
        w, s = histories.WINDOW, histories.SURFACE
        source = {"info": {}, "data": {w: [1, 2, 3, 4], s: [list(range(15)) for _ in range(3)]}}
        def data(design):
            return histories.derived(source, dict(design=design, stock="custom", white="D55",
                                                 default=False))["data"]
        self.assertNotIn(w, data("Y"))
        self.assertEqual(data("X")[w], data("Y")[s][0])
        self.assertEqual(data("V")[s][0], sum(data("U")[s], []))
        self.assertEqual(len(source["data"][s]), 3)

    def test_real_read_conditions(self):
        off = dict(compress=False, f4=[0], window=True, window_values=[], surface=True, rows=1)
        self.assertFalse(check.dependency(off))
        for change in ({"compress": True}, {"f4": [.85]}, {"rows": 3}, {"window_values": [1]*4}):
            self.assertTrue(check.dependency({**off, **change}))

    def test_owner_not_just_table_equality(self):
        model = check.Model()
        model.advance("a", "same")
        stats, _ = model.advance("b", "same")
        self.assertEqual(stats["owners"], [False])
        stats, _ = model.advance("a", "same")
        self.assertEqual(stats["owners"], [True, False])

    def test_four_slots_and_failed_insertion(self):
        model = check.Model()
        for letter in "abcd":
            model.advance(letter, letter)
        stats, observed = model.advance("invalid", None)
        self.assertEqual((stats["slots"], stats["misses"], observed), (4, 5, None))
        for letter in "aea":
            model.advance(letter, letter)
        stats, _ = model.advance("b", "b")
        self.assertEqual((stats["hits"], stats["misses"]), (2, 7))
        self.assertFalse(any(stats["owners"]))
        self.assertFalse(stats["alive"][1])

    def test_return_step_is_a_control(self):
        files = dict(actual="old", target="new")
        self.assertEqual(check.verdict({"group": "fields"}, "effective", 1, files, True), "wrong_table")
        for arm, i in (("effective", 2), ("fields", 1)):
            with self.assertRaises(ValueError):
                check.verdict({"group": "fields"}, arm, i, files, True)

    def test_bitwise_metrics_include_zero_and_sign_bit(self):
        a = np.array([0., 3., 0., 0., 3., 0.], "<f8")
        b = np.zeros_like(a)
        b[0] = -0.
        d = check.difference(a.tobytes(), b.tobytes())
        self.assertEqual(d, dict(elements=3, points=2, first=0, peak_index=1, mean=1., p95=3., peak=3.))
        b[0] = np.nan
        with self.assertRaises(ValueError):
            check.difference(a.tobytes(), b.tobytes())

    def test_store_rejects_mutation_before_removing_scratch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = root / "store"
            store.mkdir()
            src = root / "0.actual"
            src.write_bytes(b"\0"*24)
            name = check.retain(store, src, 3)
            (store / name).write_bytes(b"x"*24)
            src.write_bytes(b"\0"*24)
            with self.assertRaises(ValueError):
                check.retain(store, src, 3)
            self.assertTrue(src.exists())
