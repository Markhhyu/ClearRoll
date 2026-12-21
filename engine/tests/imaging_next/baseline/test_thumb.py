"""Anonymous replay and decision counterexamples. Never access a private capture."""

import copy
import json
import unittest
from itertools import islice
from pathlib import Path
from types import SimpleNamespace

import thumb_plan as plan
import thumb_summary as ts
from raw_checks import Reject

HERE = Path(__file__).parent


def fixture():
    # Borrow only the old schema and timing shapes. These are not experimental data.
    rows = ts.ref.read_records(HERE / "pipe_main.jsonl")
    for r in rows:
        if "mode" in r:
            b = int(r["mode"] == "B")
        if "arm" not in r:
            continue
        r["receipts"] = [
            {
                "mode": b,
                "slow_inject": False,
                "jpeg": [1050, 320, 213, 0, 0, 1],
                "excess": [0] * 23,
                "wall": 50000000,
                "drain": 600,
                "thumb": [23, 23, 23, 0, 0, 0, 0, 1, 0, 1, 23, 0, 0, 0, 8200, 500, 23 * b],
            }
        ]
    return rows


class Thumb(unittest.TestCase):
    def test_replay(self):
        for phase, n in (("synthetic", 1), ("pilot", 4), ("main", 24)):
            rows = ts.ref.read_records(HERE / f"thumb_{phase}.jsonl")
            blocks = ts.parse(rows, phase)
            self.assertEqual(len(blocks), n)
        report = ts.aggregate(blocks)
        self.assertEqual(report["rates"]["O128"]["count"], [52, 0])
        self.assertEqual(report["decision"]["verdict"], "adopt_tail_spike_relief")
        self.assertFalse(report["decision"]["p50"])
        self.assertEqual(report["timing"]["first"]["O128"]["p50"]["ms"][0], -20.3625)
        self.assertEqual(report["costs"]["O128"]["wall"]["ms"][0], ts.F(-6018, 5))

    def test_quarantine(self):
        # Preserve the failed attempt, including the next header. Never
        # pass any of its blocks to the estimator, even complete ones.
        stops = json.loads((HERE / "thumb_stops.json").read_text())
        ts.pipe.stops(stops, 1)
        self.assertEqual(stops, [[1, 2, 2, 9]])
        rows = ts.ref.read_records(HERE / "thumb_halted.jsonl")
        with self.assertRaises(Reject):
            ts.parse(rows, "main")
        header, inventory, empty, stop = rows[-4:]
        self.assertEqual(stop, {"stop": "paired pixels"})
        ts.ref.public(header, "mode batch sample admission binary_match attempt position")
        ts.wire.gates.boundary(header["admission"], True)
        self.assertEqual(header, dict(rows[-14], mode="A", position=1, admission=header["admission"]))
        prefix = SimpleNamespace(
            schedule=lambda phase: islice(plan.schedule(phase), 9),
            receipt=plan.receipt,
            compare=plan.compare,
            thumb=True,
        )
        partial = ts.wire.parse(rows[:-4] + [inventory, empty], "main", prefix, pipe=True)
        self.assertEqual(list(map(len, partial)), [4, 4, 1])
        for block in partial:
            for process in block.values():
                for arm in plan.ARMS:
                    plan.bind(process[arm])

    def test_complete(self):
        rows = fixture()
        self.assertEqual(len(ts.parse(rows, "main")), 24)
        first = next(i for i, row in enumerate(rows) if "arm" in row)
        second = next(i for i, row in enumerate(rows) if i and "mode" in row)
        for key, value in (
            ("position", 0),
            ("batch", 1),
            ("attempt", -1),
            ("mode", "A"),
            ("sample", 1),
            ("admission", [99, 0, 1000]),
        ):
            bad = copy.deepcopy(rows)
            bad[second][key] = value
            with self.subTest(key=key), self.assertRaises(Reject):
                ts.parse(bad, "main")
        for bad in (rows[:-1], rows[1:], rows + [{}], rows[:-2] + [{"inventory": False}, rows[-1]]):
            with self.assertRaises(Reject):
                ts.parse(bad, "main")
        for key, value in (("stale", [1, 0, 0]), ("rows", []), ("aux", 0), ("unexpected", 0)):
            bad = rows.copy()
            bad[first] = dict(rows[first], **{key: value})
            with self.assertRaises(Reject):
                ts.parse(bad, "main")

    def test_receipt(self):
        data = next(r for r in fixture() if "arm" in r)["receipts"][0]
        for key, index, value in (
            ("jpeg", 3, 1),
            ("jpeg", 5, 0),
            ("excess", 0, -2001),
            ("thumb", 7, 2),
            ("thumb", 8, 2),
            ("thumb", 9, 0),
            ("thumb", 6, 1),
            ("thumb", 5, 1),
            ("thumb", 10, 22),
            ("thumb", 2, 0),
            ("thumb", 16, 4),
        ):
            bad = copy.deepcopy(data)
            bad[key][index] = value
            with self.subTest(index=index), self.assertRaises(Reject):
                plan.receipt(bad, "B" if data["mode"] else "A", 23, False)
        for key, value in (("slow_inject", True), ("fingerprint", 0), ("drain", 15000000), ("wall", 1)):
            with self.assertRaises(Reject):
                plan.receipt(dict(data, **{key: value}), "B" if data["mode"] else "A", 23, False)

    def test_spikes(self):
        blocks = ts.parse(fixture(), "main")
        for block in blocks:
            for (m, _), side in block.items():
                side["O128"]["rows"] = [[500000 if m == "A" else 499999, 1000000]] * 20
        result = ts.spikes(blocks, "O128")
        self.assertEqual(result["count"], [960, 0])
        self.assertEqual(result["delta_ci"], [-1, -1])
        self.assertEqual(result["reduction_ci"], [1, 1])
        for block in blocks:
            for d in block.values():
                d["O128"]["rows"] = [[499999, 1000000]] * 20
        result = ts.spikes(blocks, "O128")
        self.assertIsNone(result["reduction_ci"])
        self.assertEqual(result["zero"], 10000)

    def test_stops(self):
        with self.assertRaises(Reject):
            ts.pipe.stops([[1, 0, 1, 0], [2, 0, 1, 1]], 2)


if __name__ == "__main__":
    unittest.main()
