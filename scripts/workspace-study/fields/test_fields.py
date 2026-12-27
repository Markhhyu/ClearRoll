"""Synthetic canaries for collateral edits. No storage or host launch."""

import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

import fields_read as live
import fields_read_a as ref
import fields_source as source


def data(arm, route, kind, fail):
    src = ref.q4.recipe(0.75, pv=None)
    obj = ref._before(kind)
    out = ref._edited(obj)
    if fail and route != "library" and kind != "same":
        out = ref._isolated_failure(out, kind)
    return {
        "arm": arm,
        "route": route,
        "kind": kind,
        "loads": ["A", "B"],
        "rpc": 16,
        "source": src,
        "origin": src,
        "before": obj,
        "writes": [deepcopy(out)],
        "after": out,
        "reopened": deepcopy(out),
        "verified": True,
        "permitted": True,
    }


def make(root, fail):
    for arm in "MR":
        area = root / arm
        area.mkdir()
        for route in ref.q4.ROUTES:
            for kind in ref.KINDS:
                (area / f"{route}-{kind}.json").write_text(
                    json.dumps(data(arm, route, kind, fail)), encoding="utf8"
                )


class Fields(unittest.TestCase):
    def test_generated(self):
        raw = source.generate()
        self.assertIn(b"expect(['M','R']).toContain(arm)", raw)
        self.assertIn(b"shared.canSyncRecipe(basic.decodeSidecar(pack(before)), [1,2])", raw)
        self.assertIn(b"session.pasteSettings()", raw)
        self.assertIn(b"session.syncSettings()", raw)
        self.assertIn(b"lib.syncDevelopSettings([B, A])", raw)
        self.assertNotIn(b"const suspect", raw)
        self.assertNotIn(b"answer(kind,", raw)

    def test_not_predetermined(self):
        for failure in (False, True):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp).resolve()
                make(root, failure)
                verdict = ref.inspect(root)
                self.assertEqual(verdict, live.cross(root))
                self.assertEqual(len(verdict["rows"]), 36)
                self.assertEqual(list(verdict["rows"].values()).count("kept"), 16 if failure else 36)

    def test_drift(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            make(root, True)
            file = root / "M" / "library-mask.json"
            for key, mutation in (
                ("rpc", True),
                ("permitted", False),
                ("loads", ["B", "B"]),
                ("verified", 0),
            ):
                with self.subTest(key=key):
                    example = data("M", "library", "mask", False)
                    example[key] = mutation
                    file.write_text(json.dumps(example), encoding="utf8")
                    for read in (live.cross, ref.inspect):
                        with self.assertRaises(ValueError):
                            read(root)

    def test_hidden_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            make(root, True)
            file = root / "M" / "sync-mask.json"
            for fault in ("one", "other", "different", "extra", "reopen"):
                with self.subTest(fault=fault):
                    row = data("M", "sync", "mask", False)
                    saved = row["after"]
                    if fault == "one":
                        saved["adjustments"]["local"] = []
                    if fault == "other":
                        saved["variants"][0]["name"] = "changed"
                    if fault == "different":
                        saved["snapshots"][0]["recipe"]["adjustments"]["exposure"] = 0.75
                    if fault == "extra":
                        saved["extra"] = 1
                    row["writes"] = [saved]
                    row["reopened"] = saved if fault != "reopen" else row["before"]
                    file.write_text(json.dumps(row), encoding="utf8")
                    for read in (live.cross, ref.inspect):
                        with self.assertRaises(ValueError):
                            read(root)
