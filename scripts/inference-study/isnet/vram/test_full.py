"""Fictitious telemetry only. No files, photos, model, host or GPU required."""

import json
import sys
import unittest
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock, patch

import admission as a
import replay3 as r
from replay import unique
from test_replay2 import fixture

# Reuse the earlier CPU-only substitution at the OS boundary.
import test_export2 as export_tests
from test_export2 import Simulated, probe

with patch.dict(sys.modules, capture2=probe), patch.object(probe.m, "current_ws", Mock(), create=True):
    import full_export as driver


def points(*values):
    return [[5000 * i, value, 29, 84, True, True, True, 39.99] for i, value in enumerate(values)]


def batch():
    # Hypothetical completed RAW envelope, for validator tests only.
    result = fixture("fullExport")
    result["batchId"] = "full-01"
    for i, group in enumerate(result["groups"]):
        for row in group:
            delta = 1081 if row["arm"] == "B" else 0
            row.update(preflightFree=5200 - 20 * i, free=2200 - 50 * i - (600 if delta else 0),
                       inferPeak=1540 if row["arm"] == "A" else 1911,
                       render=985 - 65 * i + delta, renderPeak=1514 + delta,
                       export=1420 - 70 * i + delta, released=985 - 65 * i,
                       exportPeak=2200 - 80 * i + delta, peak=2200 - 80 * i + delta,
                       gapMs=140, elapsedSec=21)
    return result


def complete():
    b = batch()
    records = {}
    for mode, count in (("pilot", 1), ("raw", 2)):
        groups = deepcopy(b["groups"][:count])
        if mode == "pilot":
            for row in groups[0]:
                row["raw"] = False
        trace = points(*([5200] * (3 + count * 3)))
        records[mode] = dict(groups=groups, duration=180, stability=trace[:3], checks=trace[3:])
    flags = {k: v for k, v in b.items() if v is True}
    return dict(records, state="passed", done=2, batchId="full-01", baseline=r.BASELINE,
                window=points(5100, 5104, 5100), verification=flags)


class Controls(unittest.TestCase):
    def test_stability_and_load(self):
        self.assertTrue(a.stable(points(5100, 5104, 5100)))
        self.assertFalse(a.stable(points(5120, 5099, 5130)))
        self.assertEqual([a.band(x) for x in (5099, 5100, 6143, 6144)],
                         ["blocked", "tight", "tight", "wide"])
        for index, bad in enumerate((5099, 30, 85, False, False, False, 40), 1):
            p = points(5100, 5100, 5100)
            p[1][index] = bad
            self.assertFalse(a.stable(p))
        self.assertFalse(a.stable([*points(5100, 5100), [12001, *points(5100)[0][1:]]]))

    def test_window_rejections(self):
        record = dict(baseline=r.BASELINE, batchId="full-01", state="unadmitted",
                      done=0, window=points(*([5099] * 181)))
        self.assertEqual(r.replay(record)["pairs"], 0)
        self.assertRaisesRegex(ValueError, "previous batch", r.replay, record, {"changed": True})
        self.assertRaisesRegex(ValueError, "cadence", r.replay,
                               record | dict(window=record["window"][::180]))
        for change in (dict(window=points(5099)), dict(window=points(5100, 5100, 5100, 5099)),
                       dict(window=points(5100, 5100, 5100)), dict(groups=[]), dict(done=False),
                       dict(raw={}), dict(state="passed"), dict(batchId="vram2-full-01")):
            self.assertRaises(ValueError, r.replay, record | change)
        for value in (True, "5100", float("nan"), float("inf"), 8193, 5100.0):
            record["window"][1][1] = value
            self.assertRaises(ValueError, r.replay, record)
        self.assertRaises(ValueError, json.loads, '{"done":0,"done":1}', object_pairs_hook=unique)

    def test_pairs_and_pressure(self):
        result = r.replay(complete())["measured"]
        self.assertTrue(result["criterionPass"])
        self.assertEqual(result["minFree"], 1550)
        self.assertEqual(result["differences"]["inferPeak.R-A"], [371] * 3)
        self.assertEqual(result["differences"]["exportPeak.B-A"], [1081] * 3)
        self.assertTrue(all(p["signal"] for p in result["pairs"]))
        for edits in ({"free": 2048}, {"preflightFree": 6144}):
            b = batch()
            b["groups"][0][1].update(edits)
            self.assertFalse(r.paired(b)["pairs"][0]["signal"])

    def test_unrounded_per_photo(self):
        for key, index, delta, passes in [
            ("render", 1, 512, False), ("export", 1, 512, False),
            ("export", 1, 512.004, True), ("render", 2, 128, True),
            ("export", 2, -128, True), ("export", 2, 128.004, False),
            ("render", 2, -128.01, False), ("released", 1, 128.01, False),
        ]:
            b = batch()
            first = b["groups"][0]
            first[index][key] = first[0][key] + delta
            self.assertIs(r.paired(b)["criterionPass"], passes)
        b = batch()
        for group, delta in zip(b["groups"], (1500, 500)):
            group[1]["export"] = next(x["export"] for x in group if x["arm"] == "A") + delta
        self.assertFalse(r.paired(b)["criterionPass"])

    def test_stop(self):
        st = dict(baseline=r.BASELINE, batchId="full-01", state="stopped", stage="raw",
                  window=points(5100, 5100, 5100), done=0, preflightFree=5099, minFree=None,
                  reason="preflight-free", clean=True, unchanged=True)
        self.assertEqual(r.replay(st)["pairs"], 0)
        self.assertRaises(ValueError, r.replay, st | dict(preflightFree=5100))
        st.update(reason="free-memory", preflightFree=5100, minFree=1023)
        self.assertEqual(r.replay(st)["pairs"], 0)
        for change in (dict(minFree=1024), dict(done=1), dict(groups=[]), dict(raw={})):
            self.assertRaises(ValueError, r.replay, st | change)
        for reason in ("working-budget", "preflight", "unstable", "external-load", "stop", "deadline", "pair"):
            stopped = st | dict(reason=reason, minFree=1300)
            self.assertEqual(r.replay(stopped)["pairs"], 0)
            for change in (dict(clean=False), dict(unchanged=1), dict(unchanged=None), dict(reason="x")):
                self.assertRaises(ValueError, r.replay, stopped | change)
            for missing in ("clean", "unchanged"):
                self.assertRaises(ValueError, r.replay, {k:v for k,v in stopped.items() if k != missing})
        pilot = st | dict(stage="pilot", unchanged=None)
        self.assertEqual(r.replay(pilot)["pairs"], 0)
        self.assertRaises(ValueError, r.replay, pilot | dict(stage="before-input"))

    def test_arm_cpu_resets_after_previous_host(self):
        guard = driver.Guard(Mock(), Mock())
        guard.device.free.return_value = 5200
        guard.stop.exists.return_value = False
        # First 0.5 s idle, previous export busy 80% for 30 s, next 0.5 s idle.
        def sample(ticks, idle):
            return (0, ticks, idle, 1)

        with (patch.object(a.time, "sleep"), patch.object(a.shutil, "disk_usage") as disk,
              patch.object(a.subprocess, "check_output", return_value="5200,0,60"),
              patch.object(probe.tm.launch, "sample") as cpu):
            disk.return_value.free = 7 << 30
            cpu.side_effect = [sample(0, 0), sample(50, 50), sample(3050, 650), sample(3100, 700),
                               sample(3100, 700), sample(3100, 700)]
            self.assertEqual(guard.read()[-1], 0)
            self.assertEqual(guard.read()[-1], 0)
            self.assertRaisesRegex(RuntimeError, "system-clock", guard.read)

    def test_budgets(self):
        for edit in (dict(preflightFree=5099), dict(free=1023), dict(free=5201), dict(peak=6144.01),
                     dict(shared=2048.01), dict(working=6144.01), dict(extCpuBusyPct=40),
                     dict(gapMs=1000.001), dict(samples=29), dict(elapsedSec=240.001), dict(acPower=1),
                     dict(cacheHits=1), dict(cpuFallbacks=1), dict(restarts=1), dict(directmlInferences=2),
                     dict(exitCode=1), dict(export=5000), dict(exportPeak=5000), dict(path="x"),
                     dict(export=float("nan"))):
            for mode in ("pilot", "raw"):
                record = complete()
                record[mode]["groups"][0][1].update(edit)
                self.assertRaises(ValueError, r.replay, record)
        for mode in ("pilot", "raw"):
            for key in ("checks", "stability"):
                record = complete()
                record[mode][key][-1][1] = 5099
                self.assertRaises(ValueError, r.replay, record)
            record = complete()
            record[mode]["duration"] = 900
            self.assertRaises(ValueError, r.replay, record)
            record = complete()
            record[mode]["groups"][0][1]["raw"] = mode == "pilot"
            self.assertRaises(ValueError, r.replay, record)
        for flag in complete()["verification"]:
            record = complete()
            record["verification"][flag] = False
            self.assertRaises(ValueError, r.replay, record)

    def test_sampling(self):
        for gap, warning in ((250, False), (250.001, True), (1000, True)):
            b = batch()
            b["groups"][0][0].update(gapMs=gap, peak=6144, working=6144, shared=2048,
                                    samples=30, free=1024, elapsedSec=240)
            self.assertIs(r.paired(b)["warning"], warning)

    def test_live_checks(self):
        for value in (0, 6144.01):
            with patch.object(driver, "_working_set", return_value=value):
                self.assertRaisesRegex(RuntimeError, "working-budget", driver.checked_working_set, None)
        for n, span in ((4, 0.55), (5, 0.549), (5, 0.55)):
            rows = [(span * i / (n - 1), 512.004) for i in range(n)]
            with patch.object(probe, "clock", return_value=1), patch.object(driver.time, "sleep"):
                obj = SimpleNamespace(rows=rows)
                if n == 5 and span >= 0.55:
                    self.assertEqual(driver.Observation.settled(obj), 512.004)
                else:
                    self.assertRaises(RuntimeError, driver.Observation.settled, obj)

    def test_arm_abort(self):
        obj = object.__new__(driver.Guard)
        obj.started, obj.prechecks, obj.deadline, obj.stop = 0, [], 900, Mock()
        obj.stop.exists.return_value = False
        obj.read = Mock(side_effect=[points(5100)[0][1:], points(5099)[0][1:]])
        with patch.object(driver.time, "sleep"), patch.object(probe.Guard, "admit") as launch:
            obj.admit(5100)
            self.assertRaisesRegex(RuntimeError, "preflight-free", obj.admit, 5100)
            self.assertEqual(launch.call_count, 1)
            self.assertIsNone(obj.low)

    def test_real_guard_with_simulated_device(self):
        device, stop = Mock(), Mock()
        stop.exists.return_value = False
        guard = probe.Guard(device, stop)
        with (patch.object(probe.shutil, "disk_usage") as disk,
              patch.object(probe.subprocess, "check_output") as smi):
            disk.return_value.free = (6 << 30) + 1
            device.free.return_value = 5100
            for reading in ("5099,0,50", "5100,30,50", "5100,0,85"):
                smi.return_value = reading
                self.assertRaises(RuntimeError, guard.admit, 5100)
            smi.return_value = "5200,29,84"
            disk.return_value.free -= 1
            self.assertRaisesRegex(RuntimeError, "disk", guard.admit, 5100)
            disk.return_value.free += 1
            guard.admit(5100)
            self.assertEqual(guard.pre, 5100)
            device.free.side_effect = [1024, 1023]
            self.assertEqual(guard.free(), 1024)
            self.assertRaisesRegex(RuntimeError, "free-memory", guard.free)
            self.assertEqual(guard.low, 1023)
            with patch.object(probe, "clock", return_value=guard.deadline):
                self.assertRaisesRegex(RuntimeError, "stop", guard.admit, 5100)
            stop.exists.return_value = True
            self.assertRaisesRegex(RuntimeError, "stop", guard.admit, 5100)

    def test_no_second_photo_after_failure(self):
        with (patch.object(driver, "confirm", return_value=[]),
              patch.object(probe.m, "KEEP", "UNSET_STUDY_TEST", create=True),
              patch.object(probe.m, "current_ws", create=True),
              patch.object(probe, "single", side_effect=RuntimeError("pair")) as single):
            self.assertRaisesRegex(RuntimeError, "pair", driver.collect,
                                   None, None, None, None, Mock(), ["fixture1", "fixture2"])
            self.assertEqual(single.call_count, 1)

    def test_export_response(self):
        original = Simulated.rpc

        def mutate(host, method, **params):
            result = original(host, method, **params)
            if method == "export_frame":
                reply = result[0]
                self.assertEqual(params["color_space"], "sRGB")
                self.assertEqual(params["process_version"], 2)
                if mutation == "source":
                    reply["timings_ms"]["source"] = 0
                elif mutation == "bytes":
                    reply["bytes"] += 1
                else:
                    reply["color_space"] = "other"
            return result

        with patch.object(Simulated, "rpc", mutate):
            for mutation in ("source", "bytes", "color"):
                with self.subTest(mutation=mutation), self.assertRaisesRegex(RuntimeError, "export"):
                    export_tests.ExportControls().run_pair()
