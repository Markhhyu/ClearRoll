"""Negative controls for admission and same-snapshot joins."""
from copy import deepcopy
from unittest.mock import patch
import unittest

from ladder import HERE, read
import results22 as r


class Replay(unittest.TestCase):
    def test_stops(self):
        records = read(HERE/"controlStops22.json")
        self.assertEqual(len(r.stopped_controls(records)),len(records))
        for mutate in (
            lambda p:p["clocks"].pop(),
            lambda p:p["panels"][0]["side"].pop(),
            lambda p:p["panels"][0]["browser"][0][0].__setitem__(1,True),
            lambda p:p["scan"]["quiet"][0].__setitem__(1,1535),
            lambda p:p.update(hosts=1),
            lambda p:p.update(passed=True),
        ):
            bad = deepcopy(records[:1])
            mutate(bad[0]["record"])
            with self.assertRaises(ValueError):
                r.stopped_controls(bad)
        with self.assertRaises(ValueError):
            r.stopped_controls(records[:1]*2)
        for invalid in ([],records*2):
            with self.assertRaises(ValueError):
                r.stopped_controls(invalid)
        duplicate = deepcopy(records)
        duplicate[1]["record"] = duplicate[0]["record"]
        with self.assertRaises(ValueError):
            r.stopped_controls(duplicate)
        other = deepcopy(records[:1])
        other[0]["record"]["label"] = other[0]["key"] = "full2"
        with self.assertRaises(ValueError):
            r.stopped_controls(other)

    def test_target_cold(self):
        # Only the target *check* is stubbed. Computing history must not call
        # the DIR-22 budget recursively or inherit an in-memory prior result.
        r.history.cache_clear()
        with patch.object(r.browser22,"review"), patch.object(
                r.previous,"target",side_effect=lambda record,db:r.previous.budget(db)):
            demand,high = r.target({"panel":{}},{})
        self.assertEqual((demand,high),(2813,5630))

    def test_tiles(self):
        self.assertEqual(tuple(r.prior_tiles()),tuple(r.tile.STAGES))

    def test_baseline(self):
        clocks = r.baseline()
        self.assertEqual([x["unpackCalls"] for x in clocks],[1,1])
        self.assertEqual([x["transfer"] for x in clocks],[9437280]*2)
        self.assertEqual([x[0] for x in r.plans().values()],[1,100,14])

    def test_timing(self):
        r.idle_hello([40,110000],39,130000)
        for times in ([40],[40,40],[40,131000],[40,110000,120000]):
            with self.assertRaises(ValueError):
                r.idle_hello(times,39,130000)
