"""An old overlay recording cannot pass as evidence for the desktop implementation."""

import unittest
from pathlib import Path

import thumb_live as live
from raw_checks import Reject

HERE = Path(__file__).parent


class Deployment(unittest.TestCase):
    def test_history_is_only_history(self):
        for phase in ("synthetic", "pilot", "main"):
            with self.subTest(phase=phase):
                rows = live.history.ref.read_records(HERE / f"thumb_{phase}.jsonl")
                with self.assertRaises(Reject):
                    live.parse(rows, phase)

    def test_drain_witness(self):
        rows = live.history.ref.read_records(HERE / "thumb_synthetic.jsonl")
        # Exercise the parser only. These are invented marks, never measurements.
        for row in rows:
            if "arm" in row:
                row["desktop"] = [[1, 0, 0] for _ in row["receipts"]]
                if len(row["desktop"]) == 4:
                    group = row
        self.assertEqual(len(live.parse(rows, "synthetic")), 1)
        for bad in ([True, 0, 0], [0, 0, 0], [1, 1, 0], [1, 0, 1], [1, 0, 0, 0]):
            group["desktop"][-1] = bad
            with self.subTest(mark=bad), self.assertRaises(Reject):
                live.parse(rows, "synthetic")
        for row in rows:
            if "arm" in row:
                row["desktop"] = [[1, 0, 0, 0] for _ in row["receipts"]]
        self.assertEqual(len(live.parse(rows, "synthetic")), 1)
        group["desktop"][-1][-1] = 1
        with self.assertRaises(Reject):
            live.parse(rows, "synthetic")
        group["desktop"].pop()
        with self.assertRaises(Reject):
            live.parse(rows, "synthetic")
