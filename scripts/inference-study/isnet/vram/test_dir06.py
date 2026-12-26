"""Synthetic controls only. No device or native application dependency."""
import copy
import json
import unittest

import dir_nodes as n
import dir_overlay
import ladder as L
import replay_dir06 as replay


def synthetic(dims=(4000, 3000)):
    """Illustrative ledger, not a measured dispatch trace."""
    f = 12 * dims[0] * dims[1]
    points = []
    edges = []
    for j, planes in enumerate((5, 7, 8, 7, 6, 8, 7, 6, 3, 3, 1, 2)):
        requested = planes * f + (144 if j in (2, 5) else 0)
        capacity = requested + 256
        resident = capacity + 4096
        points.append([j, 0, 10*j+2, j+1, requested, capacity, 1024, 512, 512,
                       resident, resident, 9*f, f, 1, 0])
        if j in (2, 5):
            # One incoming loan, a read, then final release.
            edges.extend([[10*j+3, j, 0, 3, j, j, 1, 1, 1, 0, 10*j+3],
                          [10*j+4, j, 0, 4, j, j, 1, 1, 1, 0, 10*j+3]])
    trace = [dict(peaks=[p[4], p[4], p[5], p[9]]) for p in (points[2], points[9], points[11])]
    data = {k: copy.deepcopy(points) for k in n.KEYS}
    data.update(edge=edges, frame=[[f, len(edges), 1, 2]])
    return dict(nodes=data, sample=dict(trace=trace))


class OverlayTests(unittest.TestCase):
    def test_copy_and_isolation(self):
        src = L.HERE.parents[3] / "engine/src"
        stock = dir_overlay.overlay(src)
        self.assertEqual(stock, {f: (src / f).read_text(encoding="utf8") for f in dir_overlay.SOURCES})
        for trace in (True, False):
            for candidate in (True, False):
                tree = dir_overlay.overlay(src, trace=trace, candidate=candidate)
                self.assertEqual("dir_observe.hpp" in tree, trace)
                text = "\n".join(tree.values())
                self.assertEqual("dir06::ledger" in text, trace)
                self.assertEqual("mixture_single_fir_consume" in text, candidate)
                if trace:
                    for i in range(1, 8):
                        self.assertEqual(text.count(f"dir06::ledger.enter({i});"), 1)
                gpu = tree["gpu/vulkan_gpu.cpp"]
                for marker in ("vkQueueSubmit", "vkWaitForFences", "vkCmdPipelineBarrier",
                               "flush(", "node_barrier(", "barriers_for("):
                    self.assertEqual(gpu.count(marker), stock["gpu/vulkan_gpu.cpp"].count(marker))

    def test_source_drift(self):
        for text in ("", "abcabc"):
            with self.assertRaises(ValueError):
                dir_overlay.replace(text, "abc", "replacement")


class NodeTests(unittest.TestCase):
    def test_wire(self):
        expected = synthetic()["nodes"]
        log = "".join(f"dir06 {name} {' '.join(map(str, row))}\n"
                      for name, rows in expected.items() for row in rows).encode()
        self.assertEqual(n.parse(log, True), expected)
        self.assertIsNone(n.parse(b"unrelated", False))
        with self.assertRaises(ValueError):
            n.parse(log, False)
        with self.assertRaises(ValueError):
            n.parse(b"dir06 private 2", True)

    def test_ties_and_external(self):
        e = synthetic()
        self.assertTrue(replay.node_gate(e, L.DIMS[0]))
        r = e["nodes"]["req"]
        r[5][4] -= 1
        self.assertFalse(replay.node_gate(e, L.DIMS[0]))
        r[5][4] += 1
        r[8] = [8, *r[2][1:]]
        r[8][4] += 1
        self.assertFalse(replay.node_gate(e, L.DIMS[0]))

    def test_refuse_missing_or_impossible(self):
        for field, idx, value in (("req", 4, True), ("cap", 5, 0), ("reg", 6, 100000),
                                  ("heap", 10, 1 << 32), ("edge", 7, 2), ("frame", 1, 513)):
            e = synthetic()
            e["nodes"][field][0][idx] = value
            with self.assertRaises(ValueError):
                replay.node_gate(e, L.DIMS[0])
        e = synthetic()
        e["sample"]["trace"][1]["peaks"][1] += 1
        with self.assertRaisesRegex(ValueError, "stage mismatch"):
            replay.node_gate(e, L.DIMS[0])
        e = synthetic()
        e["nodes"]["cap"].pop(3)
        with self.assertRaisesRegex(ValueError, "incomplete"):
            replay.node_gate(e, L.DIMS[0])

    def test_reader_release_reuse(self):
        d = synthetic()["nodes"]
        self.assertIsNone(n.lifetime(d, 2)["nextAlloc"])
        d["edge"].insert(2, [25, 2, 0, 2, 2, 8, 1, 1, 1, 0, 0])
        self.assertTrue(n.lifetime(d, 2)["reused"])
        d["edge"][2][4] = 3
        self.assertFalse(n.lifetime(d, 2)["reused"])
        for i, val in ((6, 2), (10, 0)):
            altered = copy.deepcopy(d)
            altered["edge"][1][i] = val
            with self.assertRaises(ValueError):
                n.lifetime(altered, 2)
        d["edge"].append([60, 0, 0, 3, 2, 2, 1, 1, 1, 0, 60])
        with self.assertRaisesRegex(ValueError, "later reader"):
            n.lifetime(d, 2)

    def test_registration(self):
        row = dict(peak=200, gapMs=250, open=80)
        replay.registration([1000, 5, 550, 79], row, True)
        for i, val in enumerate((1000.001, 4, 549.999, 80)):
            values = [1000, 5, 550, 79]
            values[i] = val
            with self.assertRaises(ValueError):
                replay.registration(values, row, True)
        with self.assertRaises(ValueError):
            replay.registration([10, 6, 600, 20], dict(row, gapMs=250.001), True)


class ModelTests(unittest.TestCase):
    def test_planes_exclude_persistent_and_kernel_parameters(self):
        import dir_model
        for i, dims in enumerate(dir_model.SIZES):
            ctrl = dir_model.model(dims)
            cand = dir_model.model(dims, True)
            self.assertEqual(ctrl["planes"], 8 if i < 3 else 7)
            self.assertEqual(len(ctrl["tied"]), 2 if i < 3 else 5)
            self.assertEqual(cand["planes"], 7)
            self.assertEqual(cand["tied"], ["apply1", "inter1", "inter2", "same1", "same2"])
            if i >= 3:
                self.assertEqual(ctrl, cand)
            peaks = ctrl["snapshots"]
            self.assertEqual([len(peaks[f"apply{j}"]) for j in (1, 2, 3)], [7, 6, 6])
            self.assertEqual(len(peaks["finish"]), 5)
        with self.assertRaisesRegex(ValueError, "scope"):
            dir_model.model((1200, 800))

    def test_block_counterexamples(self):
        from dir_model import pool_case
        controls = dict(refs=0, queued=True, sync=False, barrier=True, existing_blocks=8)
        self.assertEqual(pool_case(**controls), dict(reuse=True, blocks=8, destroy=False))
        for change in (dict(refs=1), dict(persistent=True), dict(sync=True)):
            self.assertEqual(pool_case(**(controls | change)), dict(reuse=False, blocks=9, destroy=False))
        with self.assertRaisesRegex(ValueError, "missing dependency"):
            pool_case(**(controls | dict(barrier=False)))


class StopTests(unittest.TestCase):
    def setUp(self):
        self.data = L.read(L.HERE / "dir06.json")

    def test_no_survivors(self):
        summary = replay.replay(self.data)
        self.assertEqual(summary["pairs"], 0)
        self.assertFalse(summary["candidateAllowed"])
        self.assertEqual(summary["nativeA"], 0)

    def test_reject_mutations(self):
        for key, value in (("path", "private"), ("done", 1), ("entries", []), ("clean", False),
                           ("rawAccess", True), ("floor", 4095), ("low", 1535),
                           ("reason", "pressure"), ("state", "passed"), ("hosts", True)):
            altered = copy.deepcopy(self.data)
            altered["groups"][3]["result"][key] = value
            with self.assertRaises(ValueError, msg=key):
                replay.replay(altered)
        for data, key, value in ((self.data["target"], "hosts", 1),
                                 (self.data["target"], "floor", 5495),
                                 (self.data["target"], "points", []),
                                 (self.data["survey"], "near", 1),
                                 (self.data["survey"], "unchanged", False),
                                 (self.data["groups"][-1], "registration", [1001, 5, 600, 2])):
            old = data[key]
            data[key] = value
            with self.assertRaises(ValueError):
                replay.replay(self.data)
            data[key] = old
        with self.assertRaises(ValueError):
            json.loads('{"done":0,"done":1}', object_pairs_hook=L.unique)
        self.data["groups"].pop()
        with self.assertRaises(ValueError):
            replay.replay(self.data)


class DiagnosticTests(unittest.TestCase):
    def test_short_and_sparse_are_different(self):
        import dir_windows as w
        for count, span, short, sparse in ((5, .55, False, False), (4, .7, False, True),
                                           (6, .54, True, False), (2, .1, True, True)):
            times = [-.1] + [span * i/(count-1) for i in range(count)] + [1.1]
            result = w.settled_window([(x,) for x in times], 1)
            self.assertEqual(result["count"], count)
            self.assertEqual(result["insufficientSpan"], short)
            self.assertEqual(result["insufficientCount"], sparse)

    def test_combined_stop_keeps_both_causes(self):
        import dir_windows as w
        for gap in (250, 250.01):
            for pre in (9, 10):
                d = w.calibration(gap, pre, 10)
                self.assertEqual(d["gapExceeded"], gap > 250)
                self.assertEqual(d["preOpenNotLower"], pre >= 10)
        for missing in (None, True, 0, float("nan")):
            with self.assertRaises(ValueError):
                w.calibration(missing, 10, 11)

    def test_future_probe_retains_failure_locally(self):
        import sys
        from types import SimpleNamespace
        from unittest.mock import patch
        import dir_windows as w

        class Fake:
            def summary(self):
                return {"gapMs": 251}

        def require(ok, reason):
            if not ok:
                raise RuntimeError(reason)

        guard = SimpleNamespace(registration=[100, 7, 700, 10])
        cap = SimpleNamespace(Samples=Fake)
        pc = SimpleNamespace(cap=cap, c=SimpleNamespace(clock=lambda: 1, require=require))

        def measure(rows, *args):
            obs = cap.Samples()
            obs.rows = rows
            obs.settled()
            obs.summary()
            require(False, "calibration")

        module = SimpleNamespace(capture=SimpleNamespace(pc=pc), one=measure)
        with patch.dict(sys.modules, dir_ready=module), patch("time.sleep") as sleep:
            with self.assertRaisesRegex(RuntimeError, "short-window"):
                w.one_diagnostic([(0, 5)], guard, None, (2400, 1668), "D")
            self.assertTrue(guard.windows[0]["insufficientCount"])
            self.assertIsNone(guard.calibration)
            with self.assertRaisesRegex(RuntimeError, "calibration"):
                w.one_diagnostic([(i/10, 10) for i in range(10)], guard, None, (2400, 1668), "D")
            self.assertEqual(guard.calibration, w.calibration(251, 10, 10))
            self.assertIs(cap.Samples, Fake)
            self.assertEqual(sleep.call_count, 2)
            sleep.assert_called_with(1.45)


def mock_group(order, name, loss=144000000):
    """Fully synthetic. No dependency on the sealed device samples."""
    points = [[ms, 5000, 1, 50, True, True, True, 10] for ms in (500, 6000, 11500, 12100)]
    entries = []
    for variant in order:
        candidate = variant in "CO"
        instrumented = variant in "TO"
        peak = 1600 if candidate else 1700
        row = dict(L.COUNTS, **dict.fromkeys(L.LOCAL, 500), arm="A", raw=False, verified=True,
                   printCached=False, dims=list(L.DIMS[0]), checks=points, floor=4096,
                   preflightFree=5000, free=5000-peak, peak=peak, shared=8, working=512,
                   samples=100, gapMs=125, elapsedSec=20, acPower=True, extCpuBusyPct=5,
                   heapPeak=peak-50, printMs=400, encodeMs=100, jitter=256, kind="png",
                   pidDedicatedSuspect=False,
                   rpcMs=dict(open=10, mask_preview=2000, render_view=300,
                              export_frame=1050 if candidate else 1000))
        trace, nodes = [], None
        if instrumented:
            x = synthetic()
            trace, nodes = x["sample"]["trace"], x["nodes"]
            if candidate:
                for site in (2, 5):
                    for k in n.KEYS:
                        nodes[k][site][4] -= loss
                    nodes["edge"].extend([
                        [site*10+5, site, 0, 2, site, site+10, 1, 1, 1, 0, 0],
                        [site*10+6, site, 0, 5, site, site+10, 1, 1, 1, 0, 0]])
                nodes["edge"].sort()
                nodes["frame"][0][1] = len(nodes["edge"])
                trace[0]["peaks"][0] -= loss
                trace[0]["peaks"][1] -= loss
            for i, stage in enumerate(trace):
                stage.update(stage=replay.phase.STAGES[i], available=True, miss=True, ok=True,
                             dims=list(L.DIMS[0]), estimated=i < 2, begin=[0]*4, end=[0]*4,
                             payload=72000000 if i == 2 else None,
                             estimate=(720000000, 432000000, None)[i])
        sample = dict(mode="T" if instrumented else "D", row=row, trace=trace, shared=[8]*3,
                      free=[row["free"]]*3, after=[20, 0, 20, 0, 10], aiMs=[2, 1000, 5])
        entries.append(dict(variant=variant, sample=sample, execution="default", nodes=nodes,
                            batches=[5] if instrumented else [], ready=[250, 8, 750, 15]))
    return dict(batch="dir06-"+name, floor=4096, hosts=len(entries), done=len(entries)//2,
                rawAccess=False, state="passed", points=[p+[True] for p in points[:3]], clean=True,
                entries=entries, match=True, elapsed=350)


class ReviewRegressions(unittest.TestCase):
    def test_queue_order_and_serial(self):
        src = L.HERE.parents[3] / "engine/src"
        gpu = dir_overlay.overlay(src, trace=True)["gpu/vulkan_gpu.cpp"]
        marker = gpu.index("b->queued = true;")
        self.assertLess(gpu.index("lock(buffers_mutex_);", gpu.index("void mark_queued")), marker)
        for action in (3, 5):
            self.assertLess(marker, gpu.index(f"dir06::ledger.event(b, {action},"))
        self.assertNotIn("batch_serial_", gpu[gpu.index("void release(Buffer*"):gpu.index("void* contents(")])
        self.assertIn("mark_queued(bound[i].buffer, bound[i].access);", gpu)
        self.assertEqual(gpu.count("batch_serial_"), (src/"gpu/vulkan_gpu.cpp").read_text(
            encoding="utf8").count("batch_serial_")+1)
        e = synthetic()
        e["nodes"]["edge"][0][7] = 0
        with self.assertRaisesRegex(ValueError, "access before queue mark"):
            replay.node_gate(e, L.DIMS[0])

    def test_pre_upper_bound_in_standalone_group(self):
        g = L.read(L.HERE / "dir06.json")["groups"][0]["result"]
        g["pre"] = g["checks"][-1][1] + 1
        with self.assertRaises(ValueError):
            replay.group(g, "dt12", L.DIMS[0], 4096, replay.phase.ORDER)

    def test_matched_probe_drop_boundary(self):
        minimum = 144000000 - 4096

        def evaluate(g):
            return replay.group(g, "probe12", L.DIMS[0], 4096, "TOOT")

        valid = mock_group("TOOT", "probe12", minimum)
        self.assertEqual(evaluate(valid)["requestDropBytes"], [minimum, minimum])
        with self.assertRaisesRegex(ValueError, "drop"):
            evaluate(mock_group("TOOT", "probe12", minimum-1))
        valid["entries"][2]["nodes"]["edge"][2][3] = 5
        with self.assertRaisesRegex(ValueError, "early release"):
            evaluate(valid)

    def test_four_pairs_and_tail(self):
        def evaluate(g):
            return replay.group(g, "plain12", L.DIMS[0], 4096, "DCCDDCCD")

        g = mock_group("DCCDDCCD", "plain12")
        self.assertTrue(evaluate(g)["deviceBenefit"])
        for key in ("heapPeak", "peak", "free"):
            changed = copy.deepcopy(g)
            changed["entries"][6]["sample"]["row"][key] = g["entries"][7]["sample"]["row"][key]
            if key == "free":
                changed["entries"][6]["sample"]["free"] = [changed["entries"][6]["sample"]["row"][key]]*3
            self.assertFalse(evaluate(changed)["deviceBenefit"])
        g["entries"][1]["sample"]["row"]["rpcMs"]["export_frame"] = 1050.01
        self.assertFalse(evaluate(g)["deviceBenefit"])
        g["match"] = False
        with self.assertRaises(ValueError):
            evaluate(g)
