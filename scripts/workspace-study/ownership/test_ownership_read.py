"""Synthetic faults for the two offline checks. No desktop or files outside tmp."""

import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

import ownership_read as check
import ownership_read_a as second


def record(arm, route, kind, *, old=False):
    source = second.recipe(0.75, pv=None)
    before = second.target(kind)
    write = kind in check.OK or (old and arm in "MR" and route != "library" and kind in check.DEFECT)
    after = second.predicted_write(before, kind, True) if write else before
    return deepcopy(
        {
            "arm": arm,
            "route": route,
            "kind": kind,
            "source": source,
            "before": before,
            "writes": [deepcopy(after)] if write else [],
            "after": after,
            "reopened": deepcopy(after),
            "origin": deepcopy(source),
            "loads": ["A", "B"],
            "verified": True,
            "rpc": 15 + int(write),
        }
    )


def build(root, arms, old):
    for arm in arms:
        folder = root / arm
        folder.mkdir()
        for route in check.ROUTES:
            for kind in check.SAMPLES:
                row = record(arm, route, kind, old=old)
                (folder / f"{route}-{kind}.json").write_text(json.dumps(row), encoding="utf8")


class Offline(unittest.TestCase):
    def test_originals_not_forced_to_fail(self):
        with tempfile.TemporaryDirectory() as base:
            root = Path(base).resolve()
            build(root, "MR", False)
            report = check.cross(root)
            self.assertEqual(second.inspect(root), report)
            self.assertEqual(len(report["rows"]), 72)
            self.assertEqual(list(report["rows"].values()).count("blocked"), 42)

    def test_intervention(self):
        with tempfile.TemporaryDirectory() as base:
            root = Path(base).resolve()
            build(root, "MRWX", True)
            result = check.cross(root)
            self.assertEqual(second.inspect(root), result)
            labels = list(result["rows"].values())
            self.assertEqual(len(labels), 144)
            self.assertEqual(labels.count("ok_write"), 60)
            for label in check.DEFECT.values():
                self.assertEqual(labels.count(label), 4)

    def reject(self, root):
        with self.assertRaises((ValueError, KeyError, TypeError)):
            check.cross(root)
        self.assertIn("error", second.inspect(root))

    def test_corruption(self):
        with tempfile.TemporaryDirectory() as base:
            root = Path(base).resolve()
            build(root, "MRWX", True)
            file = root / "M" / "library-active.json"
            pristine = file.read_text("utf8")
            for name in ("after", "origin", "reopened", "source", "before"):
                with self.subTest(field=name):
                    row = json.loads(pristine)
                    row[name]["adjustments"]["exposure"] = -1
                    file.write_text(json.dumps(row), encoding="utf8")
                    self.reject(root)
            for name, value in (
                ("verified", 1),
                ("rpc", 15),
                ("loads", ["B", "A"]),
                ("arm", "X"),
                ("writes", []),
            ):
                with self.subTest(field=name):
                    file.write_text(json.dumps({**json.loads(pristine), name: value}), encoding="utf8")
                    self.reject(root)
            file.write_text('{"rpc":16,' + pristine[1:], encoding="utf8")
            self.reject(root)
            file.write_text(pristine, encoding="utf8")
            (root / "X" / "extra").touch()
            self.reject(root)

    def test_all_recorded_copies_wrong(self):
        for target in ("snapshot", "other", "future", "redirect", "duplicate", "metadata", "fallback"):
            with self.subTest(target=target):
                row = record("M", "sync", "active-schema", old=True)
                changed = row["after"]
                if target == "snapshot":
                    changed["snapshots"][0]["recipe"]["processVersion"] = 1
                elif target == "other":
                    changed["variants"][0]["recipe"]["state"] = {}
                elif target == "future":
                    changed["variants"][1]["recipe"]["futureOnly"] = True
                elif target == "redirect":
                    changed["activeVariantId"] = "first"
                elif target == "duplicate":
                    row["writes"].append(changed)
                    row["rpc"] += 1
                elif target == "metadata":
                    changed["_spkRevision"] = {}
                else:
                    row["arm"] = "W"
                row["writes"][0] = row["reopened"] = changed
                with tempfile.TemporaryDirectory() as base:
                    root = Path(base).resolve()
                    build(root, "MRWX", True)
                    (root / row["arm"] / "sync-active-schema.json").write_text(
                        json.dumps(row), encoding="utf8"
                    )
                    self.reject(root)
