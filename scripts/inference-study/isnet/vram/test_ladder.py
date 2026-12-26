"""Fictitious records. Deliberately independent of the recorded stopping tier."""

import unittest
from unittest.mock import patch

import ladder as L
from replay_staged import replay


def point(ms, free=6500):
    return [ms, free, 29, 84, True, True, True, 39.9]


def example(i, demand, floor):
    free = 6500 - demand
    return dict(
        L.COUNTS, arm="A", raw=i >= 3, kind="native" if i == 4 else ("png" if i < 3 else "dng"),
        dims=list(L.DIMS[min(i, 3)]), verified=True, printCached=False, floor=floor,
        preflightFree=6500, free=free, pidDedicatedSuspect=False,
        checks=[point(t) for t in (550, 6050, 11550, 12100)], jitter=256,
        elapsedSec=15, rpcMs=dict(open=120, mask_preview=1500, render_view=400, export_frame=800),
        printMs=520, encodeMs=100, open=150, mask=420, beforeView=420, render=610,
        export=920, released=920, closed=24, inferPeak=1400, renderPeak=1100,
        exportPeak=demand, peak=demand, heapPeak=demand-10,
        samples=130, gapMs=140, shared=420, working=740, acPower=True, extCpuBusyPct=22,
    )


def tiers():
    return [example(i, d, floor) for i, (d, floor) in enumerate(
        ((1524, 4096), (2715, 4488), (3500, 5384), (3700, 5804), (3750, 5748)))]


def fixture():
    return dict(batch="png-a-01", baseline="ce6890832dbf1bdc96f3c52fd4a179d84ebc9e3b",
                state="passed", done=1, tiers=[
                    dict(label=L.LABELS[i], state="passed", clean=True, row=row, floor=row["floor"],
                         window=[point(t) for t in (500, 5500, 10500)])
                    for i, row in enumerate(tiers()[:3])])


class Gates(unittest.TestCase):
    def test_order_and_no_clamp(self):
        rows = tiers()
        self.assertEqual([L.required(rows[:i]) for i in range(4)], [4096, 4488, 5384, 5804])
        self.assertEqual(L.raw_floor(rows[:4]), 5748)
        real = dict(batch="raw-a-01", clean=True, unchanged=True, row=rows[4])
        self.assertEqual(L.comparison_floor(rows[:4], real), 6623)
        for edit in (dict(batch="png-a-01"), dict(clean=False), dict(unchanged=1),
                     dict(row=rows[3]), dict(row=rows[4] | dict(raw=False))):
            self.assertRaises(ValueError, L.comparison_floor, rows[:4], real | edit)
        self.assertRaises(ValueError, L.raw_floor, rows[:3])
        rows[3]["dims"] = [6000, 4000]
        self.assertRaises(ValueError, L.raw_floor, rows[:4])
        self.assertEqual(L.required([example(0, 2726, 4096)]), 4518)
        self.assertEqual(L.required([], 640), 4224)
        self.assertRaises(ValueError, L.required, [], 255)

    def test_edges(self):
        row = example(0, 2560, 4096)
        row.update(free=1536, preflightFree=4096, gapMs=250)
        for p in row["checks"]:
            p[1] = 4096
        self.assertEqual(L.required([row]), 4488)
        for mutation in (
            dict(free=1535), dict(free=1023), dict(preflightFree=4095), dict(gapMs=1000.001),
            dict(raw=True), dict(kind="dng"), dict(arm="B"), dict(pidDedicatedSuspect=True),
            dict(printCached=True), dict(verified=1), dict(cacheHits=1), dict(cpuFallbacks=1),
            dict(peak=6145), dict(shared=2048.01), dict(working=6144.01), dict(exitCode=1),
            dict(peak=3100), dict(inferPeak=3000), dict(samples=29), dict(heapPeak=3073),
            dict(heapPeak=float("nan")), dict(rpcMs={}), dict(path="x"), dict(jitter=True),
            dict(jitter=257), dict(jitter=255),
        ):
            self.assertRaises(ValueError, L.required, [row | mutation])
        self.assertEqual(L.spike((4000, 3000), 250), 256)
        self.assertEqual(L.spike((4000, 3000), 250.001), 512)
        self.assertEqual(L.spike((6000, 4000), 100), 512)

    def test_cadence_and_jitter(self):
        data = fixture()
        first = data["tiers"][0]
        row = first["row"]
        row["checks"][-1][0] = row["checks"][2][0] + 7000
        row.update(preflightFree=6244, free=4720)
        first["window"] = [point(t) for t in (0, 5000, 12000)]
        self.assertEqual(replay(data)["done"], 1)
        for delta in (4500, 4999, 7001):
            first["window"] = [point(t) for t in (0, delta, delta + 5000)]
            self.assertRaises(ValueError, replay, data)
        first["window"] = [point(t) for t in (0, 5000, 10000)]
        row["checks"][-1][0] += 1
        self.assertRaises(ValueError, replay, data)
        row["checks"][-1][0] -= 1
        row.update(preflightFree=6243, free=4719)
        self.assertRaisesRegex(ValueError, "jitter", replay, data)

    def test_sealed_history(self):
        read = L.read
        for name in ("evidence3.json", "survey-a.json"):
            with patch.object(L, "read", lambda p: {} if p.name == name else read(p)):
                self.assertRaisesRegex(ValueError, "history changed", replay, fixture())

    def test_no_survivor_statistics(self):
        data = fixture()
        self.assertEqual(replay(data)["dngFloor"], 5804)
        last = data["tiers"][-1]
        last.pop("row")
        last.update(state="unadmitted", window=[point(i * 5000, 5383) for i in range(37)])
        self.assertRaises(ValueError, replay, data)
        data.update(done=0, state="stopped")
        result = replay(data)
        self.assertFalse(result["dngEligible"])
        self.assertEqual(result["done"], 0)
        for change in (dict(done=True), dict(tiers=data["tiers"][:2]),
                       dict(tiers=data["tiers"][1:]), dict(tiers=data["tiers"] * 2)):
            self.assertRaises(ValueError, replay, data | change)
        last["window"][-1][0] = 179999
        self.assertRaises(ValueError, replay, data)
        last.update(state="stopped", reason="ladder-reserve", pre=6000, low=1535,
                    window=[point(t) for t in (500, 5500, 10500)])
        self.assertEqual(replay(data)["done"], 0)
        last.update(low=1536)
        self.assertRaises(ValueError, replay, data)

    def test_guards(self):
        for index, value in enumerate((50000, 4095, 30, 85, 1, False, False, 40)):
            for field in ("checks", "window"):
                data = fixture()
                record = data["tiers"][0]
                points = record["row"]["checks"] if field == "checks" else record["window"]
                points[1][index] = value
                self.assertRaises(ValueError, replay, data)
        self.assertRaises(ValueError, L.unique, [("floor", 4096), ("floor", 1)])
