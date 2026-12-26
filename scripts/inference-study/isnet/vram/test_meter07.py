"""CPU-only controls. No device binding or access to user inputs."""
import copy
import unittest

import dir_windows
import meter07 as m
import test_meter07_oracle as oracle


class MetrologyTests(unittest.TestCase):
    def test_split_and_segments(self):
        for times, cause in (([0, .1, .3, .55, .9], "none"), ([0, .3, .5, .9], "count"),
                             ([0, .1, .2, .3, .5], "span"), ([], "both")):
            rows = [(x, 100) for x in times]
            w = dir_windows.settled_window(rows, 1)
            data = m.summarize(rows, [], {"open": 1}, None, [w])
            self.assertEqual(data["segments"]["open"]["missingCause"], cause)
            self.assertEqual(oracle.classify_settled_segment(rows, 1, 100)["missingCause"], cause)
            self.assertEqual(data["segments"]["mask"]["missingCause"], "unreached")
            self.assertIsNone(data["segments"]["mask"]["gapMs"])

    def test_gap_crosses_boundary(self):
        rows = [(1., 2), (1.27, 4)]
        d = m.summarize(rows, [(1.1, "no-instance", [0]*7)], {"registration": 1, "open": 2},
                        [80, 6, 600, 2], [dir_windows.settled_window(rows, 2)])
        self.assertAlmostEqual(d["gapMs"], 270)
        self.assertAlmostEqual(d["segments"]["open"]["gapMs"], 270)
        self.assertEqual(d["segments"]["open"]["invalid"], {"no-instance": 1})

    def test_combined_stop(self):
        for gap in (250, 250.001):
            for pre in (10, 11):
                verdict = oracle.validate_calibration_split(gap, pre, 11)
                ours = dir_windows.calibration(gap, pre, 11)
                self.assertEqual(verdict["passed"], not (ours["gapExceeded"] or ours["preOpenNotLower"]))


class ReplayTests(unittest.TestCase):
    @staticmethod
    def example(a=300, b=250):
        import replay07 as r
        data = r.L.read(r.L.HERE / "cost07.json")
        data.update(batch="census07", done=1)
        rows = []
        for tag in m.ORDER:
            rows.append(dict(cycles=[a if tag == "A" else b] + [100]*15,
                             components=[[80, 0, 1, 1, 1, 0]]*16, spanMs=1000, count=11))
        data["blocks"] = {"exclusive": rows}
        return data

    def test_strict_gate(self):
        import replay07 as r
        for a, b, passed in ((251, 250, True), (300, 250.00001, False),
                             (250, 250, False), (90, 95, False)):
            self.assertIs(r.compare(self.example(a, b))["supportsRevision"], passed)
        data = self.example()
        data["blocks"]["exclusive"][1].update(cycles=[300]*16, count=4, spanMs=900)
        self.assertFalse(r.compare(data)["supportsRevision"])

    def test_negative_controls(self):
        import replay07 as r
        for field, value in (("rawAccess", True), ("hosts", 1), ("pre", 9000),
                             ("low", 1535), ("maxCpu", 40), ("path", "x")):
            with self.assertRaises(ValueError):
                r.compare(dict(self.example(), **{field: value}))
        for field, value in (("count", 10), ("spanMs", 999),
                             ("components", [[80, 90, 0, 0, 0, 0]]*16)):
            d = self.example()
            d["blocks"]["exclusive"][0][field] = value
            with self.assertRaises(ValueError):
                r.compare(d)

    def test_seal(self):
        import replay07 as r
        from unittest.mock import patch
        with patch.object(r, "PRIOR", "0"*64), self.assertRaises(ValueError):
            r.history()

    def test_floor(self):
        import replay07 as r
        self.assertEqual(r.budgets(), dict(low=4096, medium=4507, high=5496))
        self.assertEqual(r.budgets(2800, 1768, 2800)["high"], 5612)
        self.assertEqual(r.budgets(2800)["medium"], 4592)

    def test_no_survivors(self):
        import replay07 as r
        bundle = r.L.read(r.L.HERE / "dir07.json")
        report = r.replay(bundle)
        self.assertEqual(report["ready07"]["accepted"], 0)
        self.assertFalse(report["census"]["supportsRevision"])
        self.assertEqual(report["census"]["crossover"]["B"]["above250"], 4)
        bad = copy.deepcopy(bundle)
        bad["groups"][0]["hosts"] = 1
        with self.assertRaises(ValueError):
            r.replay(bad)
        bundle["groups"].append(copy.deepcopy(bundle["groups"][0]))
        with self.assertRaises(ValueError):
            r.replay(bundle)

    def test_diagnostic(self):
        import replay07 as r
        rows = [(i/8, 15 if i <= 16 else 100) for i in range(1, 129)]
        ends = {name: 2*i for i, name in enumerate(("registration", *m.STAGES), 1)}
        ends["tail"] = 16.125
        reg = [125, 9, 1000, 15]
        win = [dict(dir_windows.settled_window(rows, ends[k]), settledMiB=100) for k in m.STAGES]
        d = m.summarize(rows, [(t, None, [125, 80, 0, 42, 1, 1, 32]) for t, _ in rows], ends, reg, win)
        d.update(registration=reg, calibration=dir_windows.calibration(125, 15, 100),
                 preOpenSec=2, preOpenMinFree=1536, observedOpenMiB=100, samplerError=None, failedCycle=None)
        r.diagnostic(d, True)
        from test_phase import group
        g = group(0)
        sample = g.pop("samples")[0]
        sample["row"].update(dims=list(oracle.DIMS_4), gapMs=125, samples=128, elapsedSec=17,
                             **dict.fromkeys(m.STAGES, 100))
        arm = dict(variant="D", sample=sample, execution="default", nodes=None, batches=[],
                   diagnostic=d, ready=reg)
        g.pop("required")
        g.update(batch="cal07", hosts=2, done=2, entries=[arm, copy.deepcopy(arm)],
                 duplicate=True, floor=4096)
        args = (g, "cal07", "DD", oracle.DIMS_4, 4096)
        self.assertEqual(r.render_group(*args)["accepted"], 2)
        sample["row"]["samples"] = 30
        with self.assertRaises(ValueError):
            r.render_group(*args)
        for key, value in (("preOpenMinFree", 1535), ("observedOpenMiB", 99), ("gapMs", 124)):
            with self.assertRaises(ValueError):
                r.diagnostic(dict(d, **{key: value}), True)
        bad = copy.deepcopy(d)
        bad["segments"]["open"]["gapMs"] = None
        with self.assertRaises(ValueError):
            r.diagnostic(bad, True)
        bad = copy.deepcopy(d)
        bad["slowest"][1] = 200
        bad["costs"]["wait"] = [200]*3
        with self.assertRaises(ValueError):
            r.diagnostic(bad, True)
        d["segments"]["mask"].update(count=4, missingCause="count", settledMiB=None)
        r.diagnostic(d, False)
        with self.assertRaises(ValueError):
            r.diagnostic(d, True)

    def test_empty_registration_and_failure_clock(self):
        import replay07 as r
        reg = [None, 0, 0, None]
        d = m.summarize([], [], {"registration": 2, "tail": 2}, reg, [])
        stamps = dict(start=1, wake=1.08, base=1.11, measured=1.12, read=1.14)
        for n, stage in enumerate(("wait", "duplicate", "guard", "pdh", "process")):
            failed = m.partial(stage, 1.15, stamps)
            self.assertEqual(failed["completedMs"][n:], [None]*(4-n))
            d.update(registration=reg, calibration=None, preOpenSec=2, preOpenMinFree=None,
                     observedOpenMiB=None, samplerError=stage, failedCycle=failed)
            r.diagnostic(d, False)
            with self.assertRaises(ValueError):
                r.diagnostic(dict(d, registration=[None, 0, 0, 0]), False)
        d["failedCycle"]["elapsedMs"] = 1
        with self.assertRaises(ValueError):
            r.diagnostic(d, False)

    def test_failed_sampler_with_synthetic_bindings(self):
        import runpy
        import sys
        from types import SimpleNamespace as Obj
        from unittest.mock import patch
        import replay07 as r

        class Base:
            def __init__(self):
                self.h = Obj(proc=Obj(pid=2, poll=lambda: None, kill=lambda: stopped.append(True)),
                             start=0)
                self.mon = Obj(query=None)
                self.rows, self.background, self.min_free = [], (), 5000
                self.done = Obj(wait=lambda _: False)
                self.device = Obj(free=lambda: guard.free())

        def fail(*args):
            raise RuntimeError("invalid counter")

        def simulate(*args, **kw):
            guard.windows, guard.calibration = [], None
            sampler = pc.cap.Samples()
            sampler.sample()
            guard.registration = [None, 0, 0, 0]
            raise sampler.failure

        stopped = []
        ticks = iter((1, 1, 1.08, 1.08, 1.09, 1.09, 1.09, 1.12, 1.13, 1.14, 2, 2))
        guard = Obj(free=lambda: 4300, observed_open=42, registration_low=4900)
        pc = Obj(tm=Obj(readings=fail, exclusive=lambda *_: None),
                 c=Obj(clock=lambda: next(ticks), require=r.check), cap=Obj(Samples=Base),
                 m=Obj(host=Obj(Host=Obj(rpc=None))))
        with patch.dict(sys.modules, dir_ready=Obj(capture=Obj(pc=pc))), patch.object(
                dir_windows, "one_diagnostic", simulate):
            run = runpy.run_path(str(r.L.HERE / "capture07.py"))["one"]
            with self.assertRaisesRegex(RuntimeError, "invalid counter"):
                run(None, guard, None, oracle.DIMS_4, "D")
        self.assertEqual(stopped, [True])
        d = guard.diagnostic
        self.assertEqual(d["samplerError"], "pdh")
        self.assertIsNone(d["failedCycle"]["completedMs"][-1])
        self.assertEqual(d["registration"], [None, 0, 0, None])
        self.assertIsNone(d["observedOpenMiB"])
        self.assertIsNone(d["preOpenMinFree"])
        r.diagnostic(d, False)

        # Failure before the first wait still has an origin and closes the mock host.
        ticks = iter((1, 1, 1.01, 2, 2))
        with patch.object(dir_windows, "one_diagnostic", simulate), patch(
                "time.thread_time", side_effect=RuntimeError("thread clock")):
            with self.assertRaisesRegex(RuntimeError, "thread clock"):
                run(None, guard, None, oracle.DIMS_4, "D")
        self.assertEqual(stopped, [True, True])
        self.assertEqual(guard.diagnostic["samplerError"], "wait")
        self.assertEqual(guard.diagnostic["failedCycle"]["completedMs"], [None]*4)
        r.diagnostic(guard.diagnostic, False)
