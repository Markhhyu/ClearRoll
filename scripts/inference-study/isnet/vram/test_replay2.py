"""CPU-only controls, independent of which batches the device could admit."""

import json
import unittest

import replay2 as r


def fixture(layer):
    name, floor, orders = r.PLAN[layer]
    batch = {
        "layer": layer,
        "batchId": name,
        "background": False,
        "clean": True,
        "unchanged": True,
        "state": "passed",
        "stage": "verified",
        "maskMatch": True,
    }
    switch = layer == "switchTrend"
    full = layer == "fullExport"

    def row(arm):
        delta = 1081 if arm == "B" else 0
        item = {
            "arm": arm,
            "raw": not switch,
            "acPower": True,
            "peak": 1800,
            "shared": 300,
            "working": 690,
            "gapMs": 135,
            "samples": 1300,
            "elapsedSec": 160,
            "preflightFree": floor,
            "free": 1200,
            "adapters": 1,
            "exitCode": 0,
            "cacheHits": 0,
            "restarts": 0,
            "cpuFallbacks": 0,
            "extCpuBusyPct": 10,
            "directmlInferences": 28 if switch else 1,
        }
        if switch:
            return dict(
                item,
                embeddedNoMetadata=True,
                timeoutSec=240,
                rounds=[
                    {
                        "photoIdx": i,
                        "live": 120 + delta,
                        "after": 120,
                        "closed": 23,
                        "roundPeak": 1500,
                        "roundFree": 1400,
                    }
                    for i in r.SEQUENCE
                ],
            )
        item.update(
            opens=1,
            open=100,
            mask=120 if arm == "A" else 1201,
            beforeView=120 + delta,
            render=180 + delta,
            released=180,
            closed=23,
            inferPeak=1300,
            renderPeak=200 + delta,
        )
        if full:
            item.update(export=300 + delta, exportPeak=500 + delta)
        return item

    if switch:
        return dict(
            batch,
            done=1,
            roundsCount=28,
            distinctPhotos=4,
            revisitMaskMatch=True,
            arms=[row(a) for a in "AB"],
        )
    if full:
        batch.update(orientedDimsMatch=True, iccMatch=True)
    return dict(
        batch,
        done=len(orders),
        distinctPhotos=True,
        pixelMatch=True,
        groups=[[row(a) for a in order] for order in orders],
    )


class Controls(unittest.TestCase):
    def test_frozen_bundle(self):
        prior = r.read("evidence.json")
        bundle = r.read("evidence2.json")
        r.replay(bundle, prior)
        self.assertRaises(ValueError, r.replay, bundle, prior | {"primary": {}})
        for change in (
            {"schemaVersion": "other"},
            {"baselineCommit": "other"},
            {"priorSnapshotSha256": "0" * 64},
            {"unknown": 1},
            {"nativeRaw": bundle["fullExport"]},
        ):
            self.assertRaises(ValueError, r.replay, bundle | change, prior)
        del bundle["switchTrend"]
        self.assertRaises(ValueError, r.replay, bundle, prior)

    def test_positive(self):
        for layer in r.PLAN:
            self.assertTrue(r.summarize(layer, fixture(layer))["criterionPass"])

    def test_free_stops(self):
        for layer, (name, floor, _) in r.PLAN.items():
            d = {
                "layer": layer,
                "batchId": name,
                "state": "stopped",
                "stage": "preflight",
                "done": 0,
                "reason": "preflight-free",
                "preflightFree": floor - 1,
                "minFree": None,
                "background": False,
                "clean": True,
                "unchanged": True,
            }
            self.assertIn("stopped", r.summarize(layer, d))
            d.update(preflightFree=floor)
            self.assertRaises(ValueError, r.summarize, layer, d)
            d.update(reason="free-memory", stage="runtime", minFree=1023)
            self.assertIn("stopped", r.summarize(layer, d))
            for field in [{"minFree": 1024}, {"done": 1}, {"groups": []}, {"clean": False}]:
                self.assertRaises(ValueError, r.summarize, layer, d | field)

    def test_redaction(self):
        self.assertRaises(ValueError, json.loads, '{"a":1,"a":1}', object_pairs_hook=r.unique)
        for layer in r.PLAN:
            for field in [{"path": "x"}, {"done": True}, {"batchId": "old"}, {"unchanged": False}]:
                self.assertRaises(ValueError, r.summarize, layer, fixture(layer) | field)

    def test_guards(self):
        for layer in r.PLAN:
            for field in [
                {"adapters": True},
                {"cacheHits": 1},
                {"cpuFallbacks": 1},
                {"restarts": 1},
                {"free": 1023},
                {"peak": 6145},
                {"shared": 2049},
                {"working": 6145},
                {"extCpuBusyPct": 40},
                {"gapMs": 1001},
                {"samples": 0},
                {"acPower": 1},
                {"elapsedSec": 241},
                {"peak": float("nan")},
                {"shared": float("inf")},
                {"preflightFree": r.PLAN[layer][1] - 1},
                {"directmlInferences": 0},
            ]:
                b = fixture(layer)
                row = b["arms"][0] if layer == "switchTrend" else b["groups"][0][0]
                row.update(field)
                self.assertRaises(ValueError, r.summarize, layer, b)

    def test_export(self):
        layer = "fullExport"
        for field in ("iccMatch", "pixelMatch", "orientedDimsMatch"):
            self.assertRaises(ValueError, r.summarize, layer, fixture(layer) | {field: False})
        b = fixture(layer)
        b["groups"][0][1]["export"] = 812
        self.assertFalse(r.summarize(layer, b)["criterionPass"])
        b["groups"][0][1]["exportPeak"] = 811
        self.assertRaises(ValueError, r.summarize, layer, b)

    def test_order_and_reversibility(self):
        layer = "nativeRaw"
        b = fixture(layer)
        b["groups"][0][2]["renderPeak"] = 400
        b["groups"][0][2]["render"] += 128
        self.assertTrue(r.summarize(layer, b)["criterionPass"])
        b["groups"][0][2]["render"] += 1
        self.assertFalse(r.summarize(layer, b)["criterionPass"])
        b["groups"].reverse()
        self.assertRaises(ValueError, r.summarize, layer, b)

    def test_continuity(self):
        layer = "switchTrend"
        for field in [
            {"raw": True},
            {"timeoutSec": 241},
            {"elapsedSec": 119},
            {"embeddedNoMetadata": False},
        ]:
            b = fixture(layer)
            b["arms"][1].update(field)
            self.assertRaises(ValueError, r.summarize, layer, b)
        for field in [{"photoIdx": 1}, {"roundFree": 1023}, {"roundPeak": 1}, {"closed": False}]:
            b = fixture(layer)
            b["arms"][0]["rounds"][0].update(field)
            self.assertRaises(ValueError, r.summarize, layer, b)

    def test_transient_growth_and_drift(self):
        for indices, delta in [([12], 129), ([-1], 65), (range(21, 27), 65)]:
            b = fixture("switchTrend")
            for arm in b["arms"]:
                for index in indices:
                    arm["rounds"][index]["after"] += delta
            self.assertFalse(r.summarize("switchTrend", b)["criterionPass"])
