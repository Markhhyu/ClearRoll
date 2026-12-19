"""Negative controls for the final (already differenced) scene reports."""
import copy
import json
import unittest

from audit_frames import SCENES, STAGES, audit


def stats(lo, hi):
    return dict(samples=2, p50_ms=lo, p95_ms=hi)


class Evidence(unittest.TestCase):
    def setUp(self):
        scenes = [dict(name=name, frames=[], groups=[], discarded=0, drawCount=1) for name in SCENES]
        self.report = {"perfMetrics": {"render_scenarios": scenes}}
        base = dict(tier="live", width=100, height=50, format="rgba8")
        common = dict(**base, reprinted=False, status="presented", present_ms=0, schedule_ms=1,
                      engine_stages_ms={k: 0 for k in STAGES}, ms=10)
        self.f = dict(**common, traceId="private A", engine_ms=2, transport_ms=8)
        other = dict(**common, traceId="private B", engine_ms=9, transport_ms=1)
        self.g = dict(**base, printCache="miss", presented=2, total=stats(11, 11),
                      timings=dict(schedule_ms=stats(1, 1), engine_ms=stats(2, 9),
                                   transport_ms=stats(1, 8), present_ms=stats(0, 0)),
                      engineStages={k: stats(0, 0) for k in STAGES})
        self.scenes = scenes
        for index in range(3):
            group = copy.deepcopy(self.g)
            group.update(presented=16)
            for field in [group["total"], *group["timings"].values(), *group["engineStages"].values()]:
                field["samples"] = 16
            frames = [dict(copy.deepcopy((self.f, other)[i % 2]), traceId=f"{index}/{i}") for i in range(16)]
            scenes[index].update(frames=frames, groups=[group], edits=20, drawCount=16)
        scenes[5].update(opens=2)
        scenes[3].update(frames=[self.f, other, dict(traceId="private C", status="stale")],
                         discarded=1, groups=[self.g])

    def test_paired_total_and_stale_exclusion(self):
        results = audit(self.report)
        self.assertNotIn("private", json.dumps(results))
        group = results[3]["groups"][0]
        self.assertEqual((group["total"]["p95_ms"], group["n"], group["residual_gt_engine"]), (11, 2, 1))
        self.assertEqual(results[4]["groups"], [])

    def test_reject_invalid_samples_or_conflated_cache(self):
        for field, value in (("engine_ms", True), ("present_ms", float("inf")), ("schedule_ms", -1),
                             ("transport_ms", 0), ("ms", None), ("traceId", ""), ("reprinted", True),
                             ("reprinted", 0), ("status", "pending")):
            with self.subTest(field=field), self.assertRaises((ValueError, KeyError)):
                bad = copy.deepcopy(self.report)
                bad["perfMetrics"]["render_scenarios"][3]["frames"][0][field] = value
                audit(bad)

    def test_duplicate_across_scenarios(self):
        self.scenes[4].update(frames=[dict(traceId="private A", status="stale")], discarded=1)
        with self.assertRaises(ValueError):
            audit(self.report)

    def test_not_sum_of_percentiles(self):
        self.g["total"]["p95_ms"] = 18
        with self.assertRaises(ValueError):
            audit(self.report)

    def test_clipped_residual(self):
        self.f.update(engine_ms=11, transport_ms=0)
        self.g["timings"].update(engine_ms=stats(9, 11), transport_ms=stats(0, 1))
        self.g.update(total=stats(11, 12))
        group = audit(self.report)[3]["groups"][0]
        self.assertEqual(group["clipped"], 1)
        self.assertIsNone(group["residual_gt_engine"])

    def test_null_rollups(self):
        for obj, field in ((self.g, "total"), (self.g["timings"], "engine_ms"),
                           (self.g["engineStages"], "view")):
            saved, obj[field] = obj[field], None
            with self.subTest(field=field), self.assertRaises(ValueError):
                audit(self.report)
            obj[field] = saved

    def test_missing_scenario_evidence(self):
        for index, change in ((0, dict(groups=[], frames=[])), (1, dict(edits=1)),
                              (4, dict(drawCount=0)), (5, dict(opens=0))):
            bad = copy.deepcopy(self.report)
            bad["perfMetrics"]["render_scenarios"][index].update(change)
            with self.subTest(index=index), self.assertRaises(ValueError):
                audit(bad)

    def test_missing_group_or_stage(self):
        del self.f["engine_stages_ms"]["readback"]
        with self.assertRaises(KeyError):
            audit(self.report)
        self.f["engine_stages_ms"]["readback"] = 0
        self.scenes[3]["groups"] = []
        with self.assertRaises(ValueError):
            audit(self.report)


if __name__ == "__main__":
    unittest.main()
