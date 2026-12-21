"""Synthetic adversarial checks for the offline desktop receipt boundary."""

import unittest

import exercise_replay as replay
from raw_checks import Reject


def mixed_run():
    metrics = dict.fromkeys(replay.COUNTS.split(), 0)
    metrics.update(
        edits=400,
        switches=72,
        history=72,
        library=12,
        drags=12,
        overlap=96,
        reads=720,
        concurrent=31,
        maxReads=3,
        maxEmbedded=2,
        prefetch=20,
        readOverlap=15,
        fulls=405,
        observed=500,
        requests=500,
        aborted=12,
        discards=80,
        urls=80,
        releases=80,
    )
    traces = [[i * 3000, 80000, 670000] for i in range(1200)]
    points = []
    for i in range(13):
        p = dict.fromkeys(replay.MEMORY, 100)
        p.update(
            t_s=300 * i,
            wall_s=300 * i,
            active_s=300 * i,
            drain_ms=300,
            host_vram_mib=800,
            js_heap_mib=60,
        )
        points.append(p)
    points[0]["warmup"] = {"duration_s": 305, "cycles": 4}
    samples = [{"wall_s": 2 * i} for i in range(1, 1800)]
    end = {"metrics": metrics, "active_s": 3600, "maxGap": 3200}
    return points, samples, traces, end


class Exercise(unittest.TestCase):
    def test_boundaries(self):
        p, s, t, end = mixed_run()
        result = replay.evaluate(p, s, t, end)
        self.assertEqual(result["failed"], [])
        self.assertEqual(
            result["trend"]["desktop_private_mib"], [100, 100, 100, 0, 0, 0]
        )
        for i, r in enumerate(p):
            r["desktop_private_mib"] += i / 4
            r["host_private_mib"] += i * 2
            r["webview2_private_mib"] += i * 3
            r["host_vram_mib"] += i * 4
            r["js_heap_mib"] += i * 2
        s[43]["webview2_private_mib"] = 500
        p[11]["drain_ms"] = 5000
        end["metrics"]["history"] = 59
        t[-120:] = [[row[0], 510000, 1200000] for row in t[-120:]]
        s[3]["wall_s"] = 12
        end["maxGap"] = 5001
        result = replay.evaluate(p, s, t, end)
        self.assertEqual(
            set(result["failed"]),
            {
                "desktop_private_mib/slope",
                "desktop_private_mib/ols",
                "host_private_mib/slope",
                "webview2_private_mib/slope",
                "webview2_private_mib/peak",
                "host_vram_mib/slope",
                "js_heap_mib/slope",
                "drain",
                "activity",
                "sampling",
                "gap",
                "drift1",
                "drift2",
                "long stall",
            },
        )

    def test_pointer(self):
        for valid in [[900, 60, 1, 30, 24, 0, 1, 0], [900, 60, 1, 31, 0, 30, 1, 0]]:
            replay.drag([valid])
        for bad in [
            [900, 50, 1, 0, 0, 1, 0, 0],
            [901, 3, 1, 32, 0, 1, 1, 0],
            [700, 60, 0, 32, 0, 1, 1, 0],
            [900, 60, 1, 16, 0, 45, 1, 0],
            [990, 70, 1, 30, 10, 1, 1, 0],
            [900, 60, 1, 30, 0, 22, 1, 300],
        ]:
            with self.assertRaises(Reject):
                replay.drag([bad])

    def test_closed_schema(self):
        *_, end = mixed_run()
        m = end["metrics"]
        gestures = [[900, 70, 1, 36, 29, 0, 1, 0]] * 12
        replay.counts(m, gestures)
        for field, bad in [
            ("wrong", 1),
            ("urls", 81),
            ("maxReads", 4),
            ("maxEmbedded", 3),
            ("requests", 0),
            ("drags", 0),
            ("library", 0),
            ("unknown", 1),
            ("reads", "text"),
        ]:
            with self.subTest(field=field), self.assertRaises(Reject):
                replay.counts(dict(m, **{field: bad}), gestures)
