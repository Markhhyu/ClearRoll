"""Tamper controls for the archived no-render batches."""
import copy
import unittest

import ladder
import replay_cont1 as replay


class Records(unittest.TestCase):
    def setUp(self):
        self.bundle = ladder.read(ladder.HERE/"cont1.json")

    def test_preserve_separate_denials(self):
        report = replay.replay(self.bundle)
        self.assertEqual(report["C1-split01"]["pairs"], 0)
        for name, over in (("C1-low01", (4, 4)), ("C1-split02", (4, 7))):
            row = report[name]
            self.assertEqual(row["pairs"], 4)
            self.assertEqual(row["decision"]["over"], over)
            self.assertFalse(row["decision"]["meetsScreen"])
            self.assertFalse(row["renderAllowed"])

    def test_reject_lost_or_stale_data(self):
        for name, edit in (
            ("C1-low01", lambda g: g.update(raw=True)),
            ("C1-low01", lambda g: g["blocks"][1]["rows"][0][2].pop()),
            ("C1-low01", lambda g: g["blocks"][1]["rows"][0][3][2].__setitem__(0, 10**10)),
            ("C1-split01", lambda g: g.update(done=1)),
            ("C1-split01", lambda g: g["checks"][-1].__setitem__(2, 29)),
            ("C1-split02", lambda g: g["lead"][-1].__setitem__(2, 15)),
            ("C1-split02", lambda g: g.update(low=1535)),
            ("C1-split02", lambda g: g["blocks"][1]["acks"].pop()),
            ("C1-split02", lambda g: g["blocks"][1]["acks"][0].__setitem__(0, 0)),
            ("C1-split02", lambda g: g["blocks"][1].update(drained=False)),
            ("C1-split02", lambda g: g.update(elapsed=1)),
        ):
            g = copy.deepcopy(self.bundle[name])
            edit(g)
            with self.subTest(label=name), self.assertRaises(ValueError):
                replay.group(name, g)
