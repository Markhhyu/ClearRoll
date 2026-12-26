"""Pure synthetic offline tests for tail08.analyze (no I/O or device)."""

from __future__ import annotations

import copy
import json
import math
import os
import statistics
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import tail08  # noqa: E402


def make_check(total=12.0, parts=None):
    return {"total": total, "parts": None if parts is None else list(parts)}


def make_tick(*, cycle=140.0, wait=82.0, cpu=46.0, free=1.0, pdh=2.0,
              dup_total=12.0, has_dup=False, fine=False,
              main_total=12.0, parts=(5.0, 4.0, 2.0)):
    return {
        "cycle": cycle,
        "wait": wait,
        "cpu": cpu,
        "free": free,
        "pdh": pdh,
        "dup": (make_check(dup_total, parts if fine else None)
                if has_dup else None),
        "main": make_check(main_total, parts if fine else None),
    }


def make_blocks(arms, *, period_a=140.0, period_b=136.0, wait=82.0,
                cpu=46.0, free=1.0, pdh=2.0, main_total=12.0,
                dup_total=12.0, dup_ticks=(0, 8), parts=(5.0, 4.0, 2.0),
                cycles_by_block=None):
    if arms not in ("PN", "NI"):
        raise ValueError("bad fixture arms")
    blocks = []
    for index, tag in enumerate(tail08.ORDER):
        char = arms[0] if tag == "A" else arms[1]
        fine = char == "I"
        period = period_a if tag == "A" else period_b
        cycles = (list(cycles_by_block[index]) if cycles_by_block is not None
                  else [period] * 16)
        ticks = [
            make_tick(
                cycle=cycles[tick],
                wait=wait, cpu=cpu, free=free, pdh=pdh,
                dup_total=dup_total, has_dup=tick in dup_ticks, fine=fine,
                main_total=main_total, parts=parts,
            )
            for tick in range(16)
        ]
        blocks.append({"arm": char, "ticks": ticks})
    return blocks


class Tail08AnalyzeTest(unittest.TestCase):
    def test_pn_two_arm_segments_slowest_and_paired_diffs(self):
        blocks = make_blocks("PN")
        original = copy.deepcopy(blocks)
        result = tail08.analyze(blocks, "PN")
        self.assertEqual(blocks, original)
        self.assertEqual(set(result), {
            "arms", "order", "ticksPerBlock", "perArm", "pairs", "limits"})
        self.assertEqual(result["arms"], {"A": "P", "B": "N"})
        self.assertEqual(result["order"], "ABBABAAB")
        self.assertEqual(result["ticksPerBlock"], 16)
        self.assertTrue(result["limits"]["descriptiveOnly"])
        self.assertTrue(result["limits"]["cpuOverlapsWall"])
        self.assertNotIn("allowRender", result)
        self.assertEqual(
            json.loads(json.dumps(result, allow_nan=False)), result)

        arm_a = result["perArm"]["A"]
        arm_b = result["perArm"]["B"]
        self.assertEqual(arm_a["arm"], "P")
        self.assertEqual(arm_a["blocks"], [0, 3, 5, 6])
        self.assertEqual(arm_b["arm"], "N")
        self.assertEqual(arm_b["blocks"], [1, 2, 4, 7])
        self.assertEqual(arm_a["n"], 64)
        self.assertEqual(arm_b["n"], 64)
        self.assertEqual(arm_a["metrics"]["cycle"], {
            "n": 64, "median": 140.0, "p95": 140.0, "max": 140.0})
        self.assertEqual(arm_b["metrics"]["cycle"], {
            "n": 64, "median": 136.0, "p95": 136.0, "max": 136.0})
        self.assertEqual(arm_a["metrics"]["wait"], {
            "n": 64, "median": 82.0, "p95": 82.0, "max": 82.0})
        self.assertEqual(arm_a["metrics"]["excessWait"], {
            "n": 64, "median": 2.0, "p95": 2.0, "max": 2.0})
        self.assertEqual(arm_a["metrics"]["cpu"]["max"], 46.0)
        self.assertEqual(arm_a["metrics"]["free"]["max"], 1.0)
        self.assertEqual(arm_a["metrics"]["pdh"]["max"], 2.0)
        self.assertEqual(arm_a["metrics"]["main"], {
            "n": 64, "median": 12.0, "p95": 12.0, "max": 12.0})
        # dup is summarized over actual calls only (2 per block * 4 blocks).
        self.assertEqual(arm_a["metrics"]["dup"], {
            "n": 8, "median": 12.0, "p95": 12.0, "max": 12.0})
        # other = cycle - wait - free - pdh - main - dup:
        # P: 31 with dup (8), 43 without dup (56) -> median/p95 43.
        self.assertEqual(arm_a["metrics"]["other"], {
            "n": 64, "median": 43.0, "p95": 43.0, "max": 43.0})
        # N: 27 with dup, 39 without dup.
        self.assertEqual(arm_b["metrics"]["other"], {
            "n": 64, "median": 39.0, "p95": 39.0, "max": 39.0})
        for key in ("createMs", "walkMatchMs", "closeMs", "outsideInner"):
            self.assertIsNone(arm_a["metrics"][key])
            self.assertIsNone(arm_b["metrics"][key])
        self.assertEqual(arm_a["over250"], 0)
        self.assertEqual(arm_b["over250"], 0)
        self.assertEqual(arm_a["shortWindows"], 0)
        self.assertEqual(arm_b["shortWindows"], 0)
        self.assertEqual(arm_a["lastSecond"], [
            {"block": index, "count": 8, "spanMs": 980.0, "short": False}
            for index in (0, 3, 5, 6)
        ])
        self.assertEqual(arm_b["lastSecond"], [
            {"block": index, "count": 8, "spanMs": 952.0, "short": False}
            for index in (1, 2, 4, 7)
        ])
        self.assertEqual(arm_a["slowest"], {
            "block": 0, "tick": 0, "cycle": 140.0, "wait": 82.0,
            "excessWait": 2.0, "cpu": 46.0, "free": 1.0, "pdh": 2.0,
            "dup": 12.0, "main": 12.0, "other": 31.0,
            "createMs": None, "walkMatchMs": None, "closeMs": None,
            "outsideInner": None,
        })
        self.assertEqual(arm_b["slowest"]["block"], 1)
        self.assertEqual(arm_b["slowest"]["tick"], 0)
        self.assertEqual(arm_b["slowest"]["cycle"], 136.0)
        self.assertEqual(arm_b["slowest"]["other"], 27.0)
        self.assertEqual(result["pairs"], [
            {"pair": 1, "order": "AB", "aBlock": 0, "bBlock": 1,
             "medianDiffMs": -4.0, "p95DiffMs": -4.0, "maxDiffMs": -4.0},
            {"pair": 2, "order": "BA", "aBlock": 3, "bBlock": 2,
             "medianDiffMs": -4.0, "p95DiffMs": -4.0, "maxDiffMs": -4.0},
            {"pair": 3, "order": "BA", "aBlock": 5, "bBlock": 4,
             "medianDiffMs": -4.0, "p95DiffMs": -4.0, "maxDiffMs": -4.0},
            {"pair": 4, "order": "AB", "aBlock": 6, "bBlock": 7,
             "medianDiffMs": -4.0, "p95DiffMs": -4.0, "maxDiffMs": -4.0},
        ])

    def test_ni_itemized_parts_and_sign_of_paired_difference(self):
        blocks = make_blocks("NI", period_a=136.0, period_b=140.0)
        result = tail08.analyze(blocks, "NI")
        self.assertEqual(result["arms"], {"A": "N", "B": "I"})
        arm_a, arm_b = result["perArm"]["A"], result["perArm"]["B"]
        self.assertEqual(arm_a["arm"], "N")
        self.assertEqual(arm_b["arm"], "I")
        for key in ("createMs", "walkMatchMs", "closeMs", "outsideInner"):
            self.assertIsNone(arm_a["metrics"][key])
        self.assertEqual(arm_b["metrics"]["cycle"]["median"], 140.0)
        self.assertEqual(arm_b["metrics"]["dup"], {
            "n": 8, "median": 12.0, "p95": 12.0, "max": 12.0})
        # 8 dup ticks add two checks: parts [10,8,4], outside=24-22=2;
        # 56 ticks only main: parts [5,4,2], outside=12-11=1.
        self.assertEqual(arm_b["metrics"]["createMs"], {
            "n": 64, "median": 5.0, "p95": 10.0, "max": 10.0})
        self.assertEqual(arm_b["metrics"]["walkMatchMs"], {
            "n": 64, "median": 4.0, "p95": 8.0, "max": 8.0})
        self.assertEqual(arm_b["metrics"]["closeMs"], {
            "n": 64, "median": 2.0, "p95": 4.0, "max": 4.0})
        self.assertEqual(arm_b["metrics"]["outsideInner"], {
            "n": 64, "median": 1.0, "p95": 2.0, "max": 2.0})
        self.assertEqual(arm_b["metrics"]["other"], {
            "n": 64, "median": 43.0, "p95": 43.0, "max": 43.0})
        self.assertEqual(arm_b["slowest"], {
            "block": 1, "tick": 0, "cycle": 140.0, "wait": 82.0,
            "excessWait": 2.0, "cpu": 46.0, "free": 1.0, "pdh": 2.0,
            "dup": 12.0, "main": 12.0, "other": 31.0,
            "createMs": 10.0, "walkMatchMs": 8.0, "closeMs": 4.0,
            "outsideInner": 2.0,
        })
        self.assertEqual(arm_a["slowest"]["createMs"], None)
        self.assertEqual([p["medianDiffMs"] for p in result["pairs"]],
                         [4.0, 4.0, 4.0, 4.0])
        self.assertEqual([p["p95DiffMs"] for p in result["pairs"]],
                         [4.0, 4.0, 4.0, 4.0])
        self.assertEqual([p["maxDiffMs"] for p in result["pairs"]],
                         [4.0, 4.0, 4.0, 4.0])
        self.assertEqual([(p["order"], p["aBlock"], p["bBlock"])
                          for p in result["pairs"]],
                         [("AB", 0, 1), ("BA", 3, 2), ("BA", 5, 4), ("AB", 6, 7)])

    def test_short_windows_and_over_250_are_reported_not_dropped(self):
        blocks = make_blocks("PN", period_a=300.0, period_b=300.0,
                             dup_ticks=(0,))
        result = tail08.analyze(blocks, "PN")
        for side in ("A", "B"):
            arm = result["perArm"][side]
            self.assertEqual(arm["over250"], 64)
            self.assertEqual(arm["shortWindows"], 4)
            self.assertEqual(arm["metrics"]["cycle"]["median"], 300.0)
            self.assertEqual(arm["metrics"]["dup"]["n"], 4)
            self.assertEqual(
                [(w["count"], w["spanMs"], w["short"])
                 for w in arm["lastSecond"]],
                [(4, 900.0, True)] * 4)
            self.assertEqual(arm["metrics"]["other"]["median"], 203.0)

    def test_last_second_window_boundary_550ms_and_549_9ms(self):
        base = [100.0] * 11 + [500.0, 100.0, 150.0, 150.0, 150.0]
        blocks = make_blocks(
            "PN", cycles_by_block=[base] * 8, wait=50.0, free=1.0, pdh=1.0,
            main_total=10.0, dup_total=10.0, dup_ticks=(0,))
        result = tail08.analyze(blocks, "PN")
        for side in ("A", "B"):
            arm = result["perArm"][side]
            self.assertEqual(
                [(w["count"], w["spanMs"], w["short"])
                 for w in arm["lastSecond"]],
                [(5, 550.0, False)] * 4)
            self.assertEqual(arm["over250"], 4)  # one 500 ms tick per block
        just_short = [100.0] * 11 + [500.0, 100.0, 149.9, 150.0, 150.0]
        blocks = make_blocks(
            "PN", cycles_by_block=[just_short] * 8, wait=50.0, free=1.0,
            pdh=1.0, main_total=10.0, dup_total=10.0, dup_ticks=(0,))
        result = tail08.analyze(blocks, "PN")
        for side in ("A", "B"):
            arm = result["perArm"][side]
            self.assertEqual(arm["shortWindows"], 4)
            for window in arm["lastSecond"]:
                self.assertEqual(window["count"], 5)
                self.assertAlmostEqual(window["spanMs"], 549.9, places=9)
                self.assertTrue(window["short"])

    def test_cycle_1000_boundary_and_cpu_overlap_not_added(self):
        blocks = make_blocks(
            "PN", period_a=1000.0, period_b=1000.0, cpu=5000.0,
            dup_ticks=(0,))
        result = tail08.analyze(blocks, "PN")
        for side in ("A", "B"):
            arm = result["perArm"][side]
            self.assertEqual(arm["metrics"]["cycle"]["max"], 1000.0)
            self.assertEqual(arm["metrics"]["cpu"]["max"], 5000.0)
            self.assertEqual(arm["metrics"]["other"]["median"], 903.0)
            self.assertEqual(arm["over250"], 64)
            self.assertEqual(arm["shortWindows"], 4)
            self.assertTrue(all(w["count"] == 2 for w in arm["lastSecond"]))
        bad = make_blocks("PN")
        bad[0]["ticks"][0]["cycle"] = 1000.001
        with self.assertRaises(ValueError):
            tail08.analyze(bad, "PN")

    def test_decimal_start_exact_550_1000_boundaries_and_one_ns(self):
        common = dict(
            wait=0.0, free=0.0, pdh=0.0, main_total=0.0,
            dup_total=0.0, dup_ticks=(0,), parts=(0.0, 0.0, 0.0))

        def all_windows(cycles):
            blocks = make_blocks(
                "PN", cycles_by_block=[list(cycles)] * 8, **common)
            result = tail08.analyze(blocks, "PN")
            return (result["perArm"]["A"]["lastSecond"],
                    result["perArm"]["B"]["lastSecond"])

        # Decimal base cycles (0.1 ms) plus decimal tails; exact Fraction
        # accumulation keeps the 550 ms span boundary and +-1 ns (0.000001 ms)
        # from flipping on binary float accumulation error.
        base_550 = [0.1] * 11 + [500.0, 137.1, 137.2, 137.3, 138.4]
        windows_a, windows_b = all_windows(base_550)
        for windows in (windows_a, windows_b):
            for window in windows:
                self.assertEqual(window["count"], 5)
                self.assertAlmostEqual(window["spanMs"], 550.0, places=9)
                self.assertFalse(window["short"])
        plus_550 = [0.1] * 11 + [500.0, 137.1, 137.2, 137.3, 138.400001]
        minus_550 = [0.1] * 11 + [500.0, 137.1, 137.2, 137.3, 138.399999]
        for cycles, expected, is_short in (
                (plus_550, 550.000001, False),
                (minus_550, 549.999999, True)):
            windows_a, _ = all_windows(cycles)
            for window in windows_a:
                self.assertEqual(window["count"], 5)
                self.assertAlmostEqual(window["spanMs"], expected, places=9)
                self.assertEqual(window["short"], is_short)

        # At exactly 1000 ms the oldest point is included (6 points); +1 ns
        # excludes it (5 points), while -1 ns keeps it and 999.999999 ms span.
        base_1000 = [0.1] * 11 + [400.0, 150.1, 149.9, 150.0, 150.0]
        windows_a, windows_b = all_windows(base_1000)
        for windows in (windows_a, windows_b):
            for window in windows:
                self.assertEqual(window["count"], 6)
                self.assertAlmostEqual(window["spanMs"], 1000.0, places=9)
                self.assertFalse(window["short"])
        plus_1000 = [0.1] * 11 + [400.0, 150.1, 149.9, 150.0, 150.000001]
        minus_1000 = [0.1] * 11 + [400.0, 150.1, 149.9, 150.0, 149.999999]
        windows_a, _ = all_windows(plus_1000)
        for window in windows_a:
            self.assertEqual(window["count"], 5)
            self.assertAlmostEqual(window["spanMs"], 600.000001, places=9)
            self.assertFalse(window["short"])
        windows_a, _ = all_windows(minus_1000)
        for window in windows_a:
            self.assertEqual(window["count"], 6)
            self.assertAlmostEqual(window["spanMs"], 999.999999, places=9)
            self.assertFalse(window["short"])

    def test_null_dup_not_zero_filled_and_slowest_attribution(self):
        blocks = make_blocks("PN", dup_ticks=(0,))
        blocks[0]["ticks"][15]["cycle"] = 300.0
        result = tail08.analyze(blocks, "PN")
        arm_a = result["perArm"]["A"]
        self.assertEqual(arm_a["metrics"]["dup"], {
            "n": 4, "median": 12.0, "p95": 12.0, "max": 12.0})
        self.assertEqual(arm_a["slowest"]["block"], 0)
        self.assertEqual(arm_a["slowest"]["tick"], 15)
        self.assertEqual(arm_a["slowest"]["cycle"], 300.0)
        self.assertIsNone(arm_a["slowest"]["dup"])
        self.assertEqual(arm_a["slowest"]["other"], 203.0)
        self.assertEqual(arm_a["over250"], 1)

    def test_validation_rejects_schema_order_clock_and_nested_parts(self):
        bad_arms = ("NP", "NN", "PX", "pn", "PNI", "", None)
        for arms in bad_arms:
            with self.subTest(bad_arms=arms), self.assertRaises(ValueError):
                tail08.analyze(make_blocks("PN"), arms)
        with self.assertRaises(ValueError):
            tail08.analyze(make_blocks("PN"), "NI")

        def invalid(mutator, arms="PN"):
            blocks = make_blocks(arms)
            mutator(blocks)
            with self.assertRaises(ValueError):
                tail08.analyze(blocks, arms)

        invalid(lambda b: b.pop())
        invalid(lambda b: b.append(copy.deepcopy(b[0])))
        invalid(lambda b: b.__setitem__(0, tuple(b[0])))
        invalid(lambda b: b[0].__setitem__("extra", 1))
        invalid(lambda b: b[0].pop("ticks"))
        invalid(lambda b: b[0].__setitem__("arm", "X"))
        invalid(lambda b: b.__setitem__(0, dict(b[0], ticks=b[0]["ticks"][:-1])))
        invalid(lambda b: b[0].__setitem__("ticks", tuple(b[0]["ticks"])))
        invalid(lambda b: b[0]["ticks"].__setitem__(0, tuple(b[0]["ticks"][0])))
        invalid(lambda b: b[0]["ticks"][0].__setitem__("extra", 1))
        invalid(lambda b: b[0]["ticks"][0].pop("pdh"))

        for field, value in (
            ("cycle", True), ("wait", "82"), ("cpu", None),
            ("free", float("nan")), ("pdh", float("inf")),
            ("wait", -1.0), ("cycle", 0.0),
        ):
            invalid(lambda b, f=field, v=value: b[0]["ticks"][0].__setitem__(f, v))
        invalid(lambda b: b[0]["ticks"][0].__setitem__("wait", 130.0))
        invalid(lambda b: b[0]["ticks"][0].__setitem__("free", 50.0))
        invalid(lambda b: b[0]["ticks"][0].__setitem__("dup", None))
        invalid(lambda b: b[1]["ticks"][0].__setitem__("dup", None))
        invalid(lambda b: b[0]["ticks"][0].__setitem__("main", None))
        invalid(lambda b: b[0]["ticks"][0]["main"].pop("parts"))
        invalid(lambda b: b[0]["ticks"][0]["main"].__setitem__("extra", 1))
        invalid(lambda b: b[0]["ticks"][0]["main"].__setitem__("parts", [1, 2, 3]))
        invalid(lambda b: b[0]["ticks"][0]["dup"].__setitem__("parts", [1, 2, 3]))
        invalid(lambda b: b[0]["ticks"][0]["main"].__setitem__("total", -1.0))
        invalid(lambda b: b[0]["ticks"][0]["main"].__setitem__("total", True))
        invalid(lambda b: b[0]["ticks"][0]["dup"].__setitem__("extra", 1))

        def fine(field, value):
            def mutate(blocks):
                blocks[1]["ticks"][0][field]["parts"] = value
            return mutate

        invalid(fine("main", None), "NI")
        invalid(fine("dup", None), "NI")
        invalid(fine("main", [1.0, 2.0]), "NI")
        invalid(fine("main", [1.0, 2.0, 3.0, 4.0]), "NI")
        invalid(fine("main", [6.0, 4.0, 3.0]), "NI")  # 13 > total 12
        invalid(fine("main", [5.0, 4.0, -1.0]), "NI")
        invalid(fine("main", [5.0, 4.0, True]), "NI")
        invalid(lambda b: b[1]["ticks"][0]["main"].__setitem__("total", float("nan")), "NI")

        # Exactly within the 0.001 ms nesting tolerance is accepted.
        blocks = make_blocks("NI")
        blocks[1]["ticks"][0]["main"]["parts"] = [5.0, 4.0, 3.0005]
        result = tail08.analyze(blocks, "NI")
        self.assertEqual(result["perArm"]["B"]["arm"], "I")


if __name__ == "__main__":
    unittest.main()
