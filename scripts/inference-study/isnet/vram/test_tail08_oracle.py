"""DIR-08 independent precommit, 018ca55. Pure synthetic, no acquisition or I/O.

Normalized evidence uses unrounded wall ms relative to each arm start. A tick
ends after the read. Each census has outer [begin,end] and, only for fine,
inner durations [snapshot,walk+match,close]. The second clock contrast has
the same outer clock as the first. Never pool either native07 arm across runs.

The 5/25 ms disturbance screens are 2%/10% of the 250 ms limit, chosen before
measurement. They are symmetric: speeding up can also hide a tail. These
descriptive guards do not establish equivalence, causation or render fitness.
"""

import copy
import math
import statistics
import unittest
from fractions import Fraction


ORDER = ("AB", "BA", "BA", "AB")
ARMS = {"implementation": ("python", "native07"), "clock": ("native07", "fine")}
BLOCKED = ("clearroll-host.exe", "probe.exe", "cc1plus.exe", "spk_segment_bench.exe")
POLICY = dict(wait=80, extraAfter=500, everyTick=True, cached=False, blocked=BLOCKED,
              allowedPids=0, hosts=0, raw=False, render=False, gate=True, dualLock=True,
              outerClock="same", guardEveryTick=True, readEveryTick=True)


def require(ok, why):
    if not ok:
        raise ValueError(why)


def duration(value):
    """Preserve exact Fraction(ns, 10**6) offsets through boundary decisions."""
    require(type(value) in (int, float, Fraction) and 0 <= value <= 900000
            and (type(value) is not float or math.isfinite(value)),
            "invalid time")
    return value


def call(record, fine, earliest, end):
    require(type(record) is dict and set(record) == {"begin", "end", "inner", "clear"},
            "missing census")
    begin, finish = duration(record["begin"]), duration(record["end"])
    require(record["clear"] is True and earliest <= begin < finish <= end, "census failed")
    parts = record["inner"]
    if fine:
        require(type(parts) is list and len(parts) == 3, "incomplete clock")
        require(sum(map(duration, parts)) <= finish - begin + Fraction(1, 1000), "nested clock")
    else:
        require(parts is None, "unexpected clock")
    return finish - begin


def arm(rows, variant):
    """Charge all gaps between successive observations, including per-tick overhead."""
    require(variant in ("python", "native07", "fine"), "variant")
    require(type(rows) is list and len(rows) == 16, "incomplete arm")
    fine = variant == "fine"
    previous, last_extra = 0, None
    results = []
    for row in rows:
        require(set(row) == {"start", "wake", "extra", "regular", "end", "healthy"}
                and row["healthy"] is True, "stop batch")
        start, wake, end = (duration(row[key]) for key in ("start", "wake", "end"))
        cycle = end - previous
        require(previous <= start < wake < end and 0 < cycle <= 1000, "clock or stop")
        due = last_extra is None or wake - last_extra > 500
        extra = row["extra"]
        require((extra is not None) == due, "duplicate cadence")
        extra_ms = 0
        if due:
            extra_ms = call(extra, fine, wake, end)
            last_extra = extra["end"]
        regular_ms = call(row["regular"], fine, last_extra if due else wake, end)
        wait = wake - start
        # Excess wait includes timer resolution and wakeup delay. It is signed
        # and already inside wait. Wall time alone cannot isolate scheduling.
        result = dict(cycle=cycle, wait=wait, excessWait=wait - 80, extra=extra_ms,
                      regular=regular_ms, other=cycle - wait - regular_ms - extra_ms,
                      parts=None, outsideInner=None)
        if fine:
            calls = [row["regular"]] + ([extra] if due else [])
            parts = [sum(c["inner"][i] for c in calls) for i in range(3)]
            result.update(parts=parts, outsideInner=regular_ms + extra_ms - sum(parts))
        results.append(result)
        previous = end
    tail = [r["end"] for r in rows if previous - r["end"] <= 1000]
    width = tail[-1] - tail[0]
    cycles = [r["cycle"] for r in results]
    return dict(median=statistics.median(cycles), worst=max(cycles),
                over=sum(x > 250 for x in cycles), short=len(tail) < 5 or width < 550,
                count=len(tail), span=width, ticks=results)


def decide(pairs):
    """Per-contrast verdicts. Structural failure raises before any partial result."""
    require(len(pairs) == 4, "four pairs")
    a, b = zip(*pairs, strict=True)
    worst_a, worst_b = (max(x["worst"] for x in side) for side in (a, b))
    short_a, short_b = (sum(x["short"] for x in side) for side in (a, b))
    over_a, over_b = (sum(x["over"] for x in side) for side in (a, b))
    medians = [y["median"] - x["median"] for x, y in pairs]
    worst = [y["worst"] - x["worst"] for x, y in pairs]
    clean = worst_b <= 250 and over_b == 0 and short_b == 0
    improved = worst_b < worst_a or short_b < short_a
    stable = (all(abs(x) <= 5 for x in medians) and abs(worst_b - worst_a) <= 25
              and over_a == over_b and short_a == short_b)
    return dict(medianDelta=medians, worstDelta=worst, maxMs=(worst_a, worst_b),
                over=(over_a, over_b), short=(short_a, short_b),
                strictB=clean and improved, disturbanceScreen=stable)


def contrast(name, study):
    require(name in ARMS and set(study) == {"state", "policy", "blocks"}, "contrast")
    policy = study["policy"]
    require(policy == POLICY and all(type(policy[k]) is type(v) for k, v in POLICY.items()),
            "changed policy")
    blocks = study["blocks"]
    require(study["state"] == "complete" and type(blocks) is list and len(blocks) == 8,
            "unadmitted, stopped or missing")
    pairs = []
    for i, order in enumerate(ORDER):
        pair = {}
        for j, tag in enumerate(order):
            block = blocks[2*i + j]
            require(set(block) == {"variant", "rows", "index"} and type(block["index"]) is int
                    and block["index"] == 2*i + j
                    and block["variant"] == ARMS[name]["AB".index(tag)], "order")
            pair[tag] = arm(block["rows"], block["variant"])
        pairs.append((pair["A"], pair["B"]))
    result = decide(pairs)
    result["scope"] = ("native07 descriptive comparison"
                       if name == "clock" and result["disturbanceScreen"]
                       else "observed arms only")
    result["allowRender"] = False
    return result


def fixture(name, a=140, b=136):
    def census(begin, fine):
        return dict(begin=begin, end=begin + 12, clear=True, inner=[6, 4, 1] if fine else None)

    blocks = []
    for index, tag in enumerate("ABBABAAB"):
        variant = ARMS[name][int(tag == "B")]
        fine = variant == "fine"
        period = a if tag == "A" else b
        rows = []
        last = -1000
        for j in range(16):
            start = j * period
            wake = start + 82
            extra = None
            if wake > last + 500:
                extra = census(wake, fine)
                last = extra["end"]
            regular = census(max(wake, last), fine)
            rows.append(dict(start=start, wake=wake, extra=extra, regular=regular,
                             end=start + period, healthy=True))
        blocks.append(dict(variant=variant, rows=rows, index=index))
    return dict(state="complete", policy=copy.deepcopy(POLICY), blocks=blocks)


class Tail08Oracle(unittest.TestCase):
    def test_complete_pairs_and_nested_timing(self):
        for name in ARMS:
            study = fixture(name)
            result = contrast(name, study)
            self.assertEqual(result["medianDelta"], [-4]*4)
            self.assertTrue(result["strictB"])
            self.assertFalse(result["allowRender"])
        first = arm(study["blocks"][1]["rows"], "fine")["ticks"][0]
        self.assertEqual((first["parts"], first["outsideInner"]), ([12, 8, 2], 2))
        self.assertEqual((first["wait"], first["excessWait"], first["other"]), (82, 2, 30))
        self.assertEqual(first["wait"] + sum(first["parts"]) + first["outsideInner"]
                         + first["other"], first["cycle"])
        self.assertIsNone(arm(study["blocks"][0]["rows"], "native07")["ticks"][0]["parts"])

    def test_stop_and_integrity(self):
        for change in (dict(cached=True), dict(everyTick=False), dict(wait=81),
                       dict(extraAfter=501), dict(blocked=BLOCKED[:-1]), dict(dualLock=False),
                       dict(hosts=1), dict(raw=True), dict(render=True), dict(allowedPids=1)):
            study = fixture("clock")
            study["policy"].update(change)
            self.assertRaises(ValueError, contrast, "clock", study)
        for edit in (lambda x: x.update(state="unadmitted"), lambda x: x.update(state="stopped"),
                     lambda x: x["blocks"].pop(), lambda x: x["blocks"].reverse(),
                     lambda x: x["blocks"][3].update(variant="python"),
                     lambda x: x["blocks"][7]["rows"].pop()):
            study = fixture("clock")
            edit(study)
            self.assertRaises(ValueError, contrast, "clock", study)
        for edit in (lambda r: r.update(healthy=False), lambda r: r.update(extra=None),
                     lambda r: r.update(regular=None), lambda r: r.update(end=1000.000001),
                     lambda r: r["extra"].update(clear=False), lambda r: r["regular"].update(clear=1),
                     lambda r: r["regular"].update(begin=82),
                     lambda r: r["regular"].update(inner=[6, 4, 3]),
                     lambda r: r["extra"].update(inner=[6, 4, None]),
                     lambda r: r["extra"].update(inner=[6, 4, float("nan")])):
            study = fixture("clock")
            edit(study["blocks"][7]["rows"][0])
            self.assertRaises(ValueError, contrast, "clock", study)

    def test_duplicate_boundary(self):
        study = fixture("clock", 128, 128)
        rows = study["blocks"][1]["rows"]
        self.assertEqual(rows[4]["wake"] - rows[0]["extra"]["end"], 500)
        self.assertIsNone(rows[4]["extra"])
        contrast("clock", study)
        rows[4]["wake"] += .00001
        self.assertRaises(ValueError, contrast, "clock", study)

    def test_exact_offset_boundaries(self):
        ns = Fraction(1, 1_000_000)

        def timeline(periods):
            # The first observation is offset by 0.1 ms. All later gaps
            # are exact even when the absolute timestamps are non-binary.
            rows = []
            previous = Fraction(1, 10)
            last = None
            for period in periods:
                wake = previous + 80
                extra = None
                if last is None or wake > last + 500:
                    last = wake + 12
                    extra = dict(begin=wake, end=last, inner=None, clear=True)
                regular = dict(begin=wake+13, end=wake+24, inner=None, clear=True)
                rows.append(dict(start=previous, wake=wake, end=previous+period,
                                 regular=regular, extra=extra, healthy=True))
                previous += period
            return rows

        rows = timeline([128]*16)
        self.assertEqual(rows[4]["wake"] - rows[0]["extra"]["end"], 500)
        self.assertIsNone(rows[4]["extra"])
        self.assertIsInstance(arm(rows, "native07")["median"], Fraction)
        rows[4]["wake"] += ns
        self.assertRaises(ValueError, arm, rows, "native07")

        rows = timeline([128]*12 + [250]*4)
        d = arm(rows, "native07")
        self.assertEqual((d["over"], d["count"], d["span"], d["short"]), (0, 5, 1000, False))
        rows[-1]["end"] += ns
        d = arm(rows, "native07")
        self.assertEqual((d["over"], d["count"], d["short"]), (1, 4, True))

        rows = timeline([128]*11 + [460] + [Fraction(275, 2)]*4)
        d = arm(rows, "native07")
        self.assertEqual((d["count"], d["span"], d["short"]), (5, 550, False))
        rows[-1]["end"] -= ns
        self.assertTrue(arm(rows, "native07")["short"])

        rows = timeline([128]*15 + [1000])
        self.assertEqual(arm(rows, "native07")["worst"], 1000)
        rows[-1]["end"] += ns
        self.assertRaises(ValueError, arm, rows, "native07")

    def test_strict_b_and_disturbance_are_independent(self):
        for a, b, strict, stable in ((251, 250, True, False), (250, 250, False, True),
                                     (250, 245, True, True), (250, 244, True, False),
                                     (245, 251, False, False), (300, 295, False, True)):
            d = contrast("clock", fixture("clock", a, b))
            self.assertEqual((d["strictB"], d["disturbanceScreen"]), (strict, stable))
        study = fixture("clock", 250, 250)
        study["blocks"][1]["rows"][-1]["end"] += .000001
        self.assertEqual(contrast("clock", study)["over"], (0, 1))
        for delta in (25, 25.00001):
            study = fixture("clock", 150, 150)
            study["blocks"][3]["rows"][-1]["end"] += delta
            self.assertEqual(contrast("clock", study)["disturbanceScreen"], delta == 25)


if __name__ == "__main__":
    unittest.main()
