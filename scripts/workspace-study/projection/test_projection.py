"""Synthetic positives and coordinated negative controls. No executable client imports."""

import json
import unittest
from collections import Counter
from pathlib import Path

import projection_read as own
import projection_read_a as peer
import projection_source as bundle


class Projection(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.q4 = own.prior("ownership_read_a")
        cls.rows = [peer._expected(cls.q4, *case)[1] for case in own.ORDER]

    def example(self, kind, arm="W"):
        i = own.ORDER.index((arm, "sync", kind))
        return i, json.loads(json.dumps(self.rows[i]))

    def reject(self, i, row):
        with self.assertRaises(ValueError):
            own.analyze(row, *own.ORDER[i])
        with self.assertRaises(ValueError):
            peer.inspect(self.rows[:i] + [row] + self.rows[i + 1 :], self.q4)

    def test_full_plan(self):
        a = own.reconcile(self.rows)
        self.assertEqual(a, peer.inspect(self.rows, self.q4))
        self.assertEqual(
            Counter(a.values()),
            Counter(
                kept=80,
                skipped=36,
                unsafe=20,
                loss=20,
                miss=4,
                stale=4,
                unchanged=8,
                overwrite=4,
                conflict=12,
                acquired=8,
                **{"white-loss": 4},
            ),
        )

    def test_count_and_order(self):
        for altered in (self.rows[1:], self.rows[::-1], [*self.rows, self.rows[0]]):
            with self.assertRaises(ValueError):
                own.reconcile(altered)
            with self.assertRaises(ValueError):
                peer.inspect(altered, self.q4)

    def test_fields(self):
        i, row = self.example("plain", "M")
        for k in row:
            with self.subTest(k=k):
                self.reject(i, dict(row, **{k: None}))

    def test_invented_permission(self):
        i, r = self.example("missing")
        r["guard"] = [True]
        self.reject(i, r)
        i, r = self.example("noChange")
        r["rpc"] = 15.0
        self.reject(i, r)

    def test_mutate_full_story(self):
        for kind in ("older", "newer", "white", "pin", "mask", "turn", "activeOnly", "rootOnly"):
            i, r = self.example(kind)
            for doc in [*r["attempts"], *r["writes"], r["after"], r["reopened"]]:
                alt = own.second(doc)
                if kind == "older":
                    alt["processVersion"] = 2
                elif kind == "newer":
                    doc["processVersion"] = 2
                elif kind == "white":
                    alt["adjustments"]["temperature"] = 6200
                elif kind == "pin":
                    alt["packs"]["lut"]["id"] = "other"
                elif kind == "mask":
                    alt["adjustments"]["local"] = []
                elif kind == "turn":
                    alt["geometry"]["quarterTurns"] = 0
                elif kind == "activeOnly":
                    doc["state"] = {"stale": {}}
                else:
                    alt["state"] = {"stale": {}}
            with self.subTest(kind=kind):
                self.reject(i, r)

    def test_overshadowed_change(self):
        i, r = self.example("activeOnly")
        r.update(attempts=[], writes=[], after=r["before"], reopened=r["before"], rpc=15)
        self.reject(i, r)

    def test_stale_and_acquired(self):
        i, r = self.example("conflict")
        r.update(after=r["before"], reopened=r["before"])
        self.reject(i, r)
        i, r = self.example("conflict")
        r.update(writes=r["attempts"])
        self.reject(i, r)
        i, r = self.example("shared", "M")
        _, other = self.example("shared", "X")
        self.reject(i, {**other, "arm": r["arm"]})
        i, r = self.example("shared", "X")
        _, other = self.example("shared", "W")
        self.reject(i, {**other, "arm": r["arm"]})
        i, r = self.example("acquired")
        r.update(guard=[False])
        self.reject(i, r)

    def test_two_errors_not_allowed_to_cancel(self):
        i, r = self.example("mask")
        for name in ("origin", "source"):
            r[name]["adjustments"]["accidental"] = True
        self.reject(i, r)

    def test_original_must_demonstrate_failure(self):
        i, r = self.example("extra", "R")
        _, good = self.example("extra", "X")
        self.reject(i, {**good, "arm": r["arm"]})

    def test_fixture_and_copy(self):
        generated = bundle.generate()
        self.assertEqual(generated.count(b"function checkCase("), 1)
        self.assertIn(b"wire.ask('save',input)", generated)
        self.assertNotIn(b"const routes = ['library'", generated)
        with self.assertRaises(ValueError):
            bundle.patch((Path(__file__).parent / "projection.ts").read_bytes())
